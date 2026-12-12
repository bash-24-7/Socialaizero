"""Secret-free diagnostics for the Termux supervisor and device gates.

This module never prints environment variables, API keys, tokens, cookies or
raw command output. It reads the whitelisted heartbeat and the durable
scheduler state, then probes only safe device preconditions.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import automation_policy


BASE_DIR = automation_policy.BASE_DIR
_DEFAULT_STATE_PATH = BASE_DIR / "output" / "analysis" / "automation_scheduler_state.json"
_DUE_STATUSES = {"PLANNED", "INTERRUPTED"}


def _utcnow():
    return datetime.now(timezone.utc).isoformat()


def _safe_heartbeat(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"status": "NOT_RUNNING"}
    if not isinstance(payload, dict):
        return {"status": "INVALID_HEARTBEAT"}
    allowed = (
        "schema_version", "instance_id", "pid", "boot_id", "status",
        "started_at", "startup_at", "last_heartbeat_at", "last_poll_at",
        "last_cycle_at", "last_run_id", "last_would_execute",
        "cycles_executed", "last_cycle_result", "probe_only",
        "probe_device", "recovered_from", "stopped_at",
        "last_wake_attempt", "last_readiness",
    )
    return {key: payload.get(key) for key in allowed}


def _next_session(state_path, now):
    path = Path(state_path or _DEFAULT_STATE_PATH)
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"status": "SCHEDULER_STATE_UNAVAILABLE"}
    runs = state.get("runs") if isinstance(state, dict) else None
    if not isinstance(runs, dict):
        return {"status": "SCHEDULER_STATE_INVALID"}
    candidates = []
    now_text = str(now)
    for run in runs.values():
        if not isinstance(run, dict):
            continue
        if run.get("status") not in _DUE_STATUSES:
            continue
        scheduled = run.get("scheduled_at")
        if not isinstance(scheduled, str) or scheduled <= now_text:
            continue
        candidates.append(run)
    candidates.sort(key=lambda item: str(item.get("scheduled_at")))
    if not candidates:
        return {"status": "NO_UPCOMING_SESSION"}
    run = candidates[0]
    return {
        "status": "SCHEDULED",
        "run_id": run.get("run_id"),
        "day": run.get("day"),
        "session_id": run.get("session_id"),
        "scheduled_at": run.get("scheduled_at"),
        "timezone": run.get("timezone"),
    }


def _safe_autox(autox):
    if not isinstance(autox, dict):
        return {"ok": False, "error_code": "AUTOX_DETECTION_UNAVAILABLE"}
    return {
        "ok": bool(autox.get("ok")),
        "errors": autox.get("errors"),
        "accessibility_enabled": autox.get("accessibility_enabled"),
        "service_bound": autox.get("service_bound"),
        "api_ok": bool((autox.get("api") or {}).get("ok")),
    }


def collect(
    *,
    heartbeat_path=None,
    state_path=None,
    env=None,
    transport_probe=None,
    shizuku_probe=None,
    autox_detector=None,
    now_fn=None,
):
    """Return a safe, structured snapshot for operators."""
    now = (now_fn or _utcnow)()
    envelope = dict(os.environ if env is None else env)
    state_path = state_path or envelope.get(
        "SOCIALAI_SCHEDULE_STATE_PATH", str(_DEFAULT_STATE_PATH)
    )
    heartbeat_path = heartbeat_path or BASE_DIR / "output" / "analysis" / "supervisor_heartbeat.json"

    heartbeat = _safe_heartbeat(heartbeat_path)
    if transport_probe is None:
        transport_probe = shizuku_probe
    if transport_probe is None:
        from android.device_wake_controller import DeviceWakeController

        transport_probe = DeviceWakeController().probe_transport
    if autox_detector is None:
        from android import device_readiness

        def autox_detector():
            return device_readiness._default_autox_detector()

    try:
        transport = transport_probe()
    except Exception:
        transport = {"ok": False, "error_code": "AUTOX_UNAVAILABLE"}
    try:
        autox = _safe_autox(autox_detector())
    except Exception:
        autox = {"ok": False, "error_code": "AUTOX_DETECTION_UNAVAILABLE"}

    return {
        "generated_at": now,
        "supervisor": heartbeat,
        "last_wake_attempt": heartbeat.get("last_wake_attempt"),
        "last_readiness": heartbeat.get("last_readiness"),
        "transport": {
            key: transport.get(key)
            for key in ("ok", "error_code", "transport")
            if isinstance(transport, dict)
        },
        "shizuku": {
            key: transport.get(key)
            for key in ("ok", "error_code", "transport")
            if isinstance(transport, dict)
        },
        "autox": autox,
        "next_session": _next_session(state_path, now),
        "commands": {
            "supervisor_status": f"python supervisor.py --status --heartbeat-path {heartbeat_path}",
            "full_diagnostics": f"python supervisor.py --diagnostics --heartbeat-path {heartbeat_path}",
            "last_wake_attempt": "python supervisor.py --diagnostics (field: last_wake_attempt)",
            "last_readiness": "python supervisor.py --diagnostics (field: last_readiness)",
            "graceful_stop": "python supervisor.py --stop --heartbeat-path {0}".format(
                heartbeat_path
            ),
            "safe_probe": (
                "python supervisor.py --once --probe-only --probe-device "
                "--dry-run --state-path <TEMP_STATE> "
                "--heartbeat-path <TEMP_HEARTBEAT> --lock-path <TEMP_LOCK>"
            ),
        },
    }


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Safe SocialAI Zero diagnostics")
    parser.add_argument("--heartbeat-path", default=None)
    parser.add_argument("--state-path", default=None)
    args = parser.parse_args(argv)
    print(json.dumps(
        collect(heartbeat_path=args.heartbeat_path, state_path=args.state_path),
        indent=2, ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
