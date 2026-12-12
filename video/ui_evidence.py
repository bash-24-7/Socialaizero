"""Operator-guided, submission-free Android UI evidence collection."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from autox.device_agent import AutoXDeviceAgent

APPS = {
    "meta": "com.facebook.pages.app",
    "youtube": "com.google.android.youtube",
    "studio": "com.google.android.apps.youtube.creator",
}
CAPTURE_DEVICE_PATH = "/sdcard/Download/socialai_autox_readiness_screen.png"
CAPTURE_SHARED_PATH = (
    Path.home() / "storage" / "shared" / "Download"
    / "socialai_autox_readiness_screen.png"
)
DEFAULT_OUTPUT_ROOT = (
    Path(__file__).resolve().parent.parent / "output" / "ui_evidence"
)


class UIEvidenceError(RuntimeError):
    pass


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _atomic_json(path, value):
    temporary = Path(path).with_name(Path(path).name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    os.replace(temporary, path)


def _step_slug(value):
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value).strip().lower()).strip("-")
    if not normalized:
        raise UIEvidenceError("step_name_empty")
    if len(normalized) > 60:
        raise UIEvidenceError("step_name_too_long")
    return normalized


class GuidedUIEvidenceRecorder:
    """Capture operator-selected screens without performing in-app actions."""

    def __init__(
        self, app, *, output_root=None, agent=None, shared_capture_path=None,
        input_fn=None, sleep_fn=None, session_id=None,
    ):
        if app not in APPS:
            raise UIEvidenceError("unsupported_app")
        self.app = app
        self.package = APPS[app]
        self.agent = agent or AutoXDeviceAgent()
        self.shared_capture_path = Path(shared_capture_path or CAPTURE_SHARED_PATH)
        self.input_fn = input_fn or input
        self.sleep_fn = sleep_fn or time.sleep
        self.session_id = session_id or (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            + "-" + uuid.uuid4().hex[:8]
        )
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", self.session_id):
            raise UIEvidenceError("session_id_invalid")
        root = Path(output_root) if output_root is not None else DEFAULT_OUTPUT_ROOT
        self.output_dir = root / app / self.session_id
        self.manifest_path = self.output_dir / "manifest.json"
        self.manifest = {
            "schema_version": 1,
            "app": app,
            "package": self.package,
            "session_id": self.session_id,
            "started_at": _now_iso(),
            "finished_at": None,
            "status": "STARTING",
            "operator_navigation": True,
            "automated_actions": ["package_info", "launch_app", "ui_hierarchy", "capture_screen"],
            "submission_actions_performed": False,
            "steps": [],
        }

    def _save(self):
        _atomic_json(self.manifest_path, self.manifest)

    def _finish(self, status):
        self.manifest["status"] = status
        self.manifest["finished_at"] = _now_iso()
        self._save()
        return dict(self.manifest)

    def start(self):
        if self.output_dir.exists():
            raise UIEvidenceError("evidence_session_already_exists")
        self.output_dir.mkdir(parents=True)
        self._save()
        installed = self.agent.package_info(self.package)
        data = installed.get("data") or {}
        if not installed.get("ok") or data.get("installed") is not True:
            self.manifest["error_code"] = "APP_NOT_INSTALLED"
            return self._finish("APP_NOT_INSTALLED")
        launched = self.agent.launch_app(self.package)
        if not launched.get("ok"):
            self.manifest["error_code"] = launched.get("error_code") or "APP_LAUNCH_FAILED"
            return self._finish("APP_LAUNCH_FAILED")
        self.sleep_fn(1)
        self.capture_step("app home")
        self.manifest["status"] = "IN_PROGRESS"
        self._save()
        return dict(self.manifest)

    def _relaunch_for_capture(self):
        launched = self.agent.launch_app(self.package)
        if launched.get("ok"):
            self.sleep_fn(1)
        return launched


    def capture_step(self, label):
        if self.manifest["status"] not in {"STARTING", "IN_PROGRESS", "REVIEW_REQUIRED"}:
            raise UIEvidenceError("evidence_session_not_active")
        slug = _step_slug(label)
        index = len(self.manifest["steps"]) + 1
        step_dir = self.output_dir / f"{index:02d}-{slug}"
        step_dir.mkdir()
        relaunched = self._relaunch_for_capture() if index > 1 else {"ok": True}

        hierarchy = self.agent.ui_hierarchy()
        hierarchy_data = hierarchy.get("data") or {}
        xml = hierarchy_data.get("xml")
        if hierarchy.get("ok") and isinstance(xml, str) and xml.strip():
            (step_dir / "hierarchy.xml").write_text(xml, encoding="utf-8")

        captured = self.agent.capture_screen(CAPTURE_DEVICE_PATH)
        screenshot_error = None
        if captured.get("ok"):
            try:
                shutil.copyfile(self.shared_capture_path, step_dir / "screen.png")
            except OSError as error:
                screenshot_error = type(error).__name__
        else:
            screenshot_error = captured.get("error_code") or "SCREENSHOT_FAILED"

        foreground = hierarchy_data.get("foreground") or {}
        checks = {
            "app_relaunched": relaunched.get("ok") is True,
            "hierarchy_captured": (step_dir / "hierarchy.xml").is_file(),
            "screenshot_captured": (step_dir / "screen.png").is_file(),
            "foreground_verified": foreground.get("package") == self.package,
        }
        record = {
            "index": index,
            "label": str(label).strip(),
            "captured_at": _now_iso(),
            "status": "CAPTURED" if all(checks.values()) else "REVIEW_REQUIRED",
            "checks": checks,
            "foreground": {
                "package": foreground.get("package"),
                "activity": foreground.get("activity"),
            },
            "artifacts": {},
        }
        if screenshot_error:
            record["screenshot_error"] = screenshot_error
        for name in ("hierarchy.xml", "screen.png"):
            path = step_dir / name
            if path.is_file():
                record["artifacts"][name] = {
                    "path": str(path.relative_to(self.output_dir)),
                    "sha256": _sha256(path),
                    "size": path.stat().st_size,
                }
        self.manifest["steps"].append(record)
        if record["status"] != "CAPTURED":
            self.manifest["status"] = "REVIEW_REQUIRED"
        self._save()
        return record

    def finish(self, *, aborted=False):
        if aborted:
            return self._finish("ABORTED")
        captured = self.manifest["steps"] and all(
            step["status"] == "CAPTURED" for step in self.manifest["steps"]
        )
        return self._finish("COMPLETED" if captured else "REVIEW_REQUIRED")

    def run(self):
        started = self.start()
        if started["status"] not in {"IN_PROGRESS", "REVIEW_REQUIRED"}:
            return started
        print(
            "Navigate manually in the app. Do not activate Publish, Share, or Upload. "
            "Return to Termux after each screen, enter a short step name, and press Enter. "
            "Enter 'done' to finish or 'quit' to abort."
        )
        aborted = False
        try:
            while True:
                answer = self.input_fn("Evidence step [done/quit]: ")
                command = answer.strip().lower()
                if command == "done":
                    break
                if command == "quit":
                    aborted = True
                    break
                if not answer.strip():
                    continue
                record = self.capture_step(answer)
                print(json.dumps({
                    "step": record["label"], "status": record["status"],
                    "checks": record["checks"],
                }))
        except (EOFError, KeyboardInterrupt):
            aborted = True
        return self.finish(aborted=aborted)
