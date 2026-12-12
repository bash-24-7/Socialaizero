"""Boot/recovery metadata for the Termux:Boot handoff.

This module records only whitelisted, secret-free boot metadata. It never
publishes, never executes a missed trigger, and never starts a second
supervisor. The supervisor remains responsible for startup grace and
no-catch-up behavior.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_BOOT_METADATA_PATH = (
    Path(__file__).resolve().parents[1]
    / "output"
    / "analysis"
    / "termux_boot_metadata.json"
)


def _utcnow():
    return datetime.now(timezone.utc).isoformat()


def _boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(
            encoding="utf-8"
        ).strip() or "unknown"
    except OSError:
        return "unknown"


def load(path=DEFAULT_BOOT_METADATA_PATH):
    path = Path(path)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def record(*, path=DEFAULT_BOOT_METADATA_PATH, status, reason, detail=None,
           boot_id=None, now_fn=None):
    path = Path(path)
    previous = load(path)
    current_boot = boot_id or _boot_id()
    now = (now_fn or _utcnow)()
    reason_value = reason
    if previous and previous.get("boot_id") == current_boot and status == "BOOT_HANDOFF_STARTED":
        # Idempotent same-boot invocation: do not overwrite the first boot
        # recovery reason, but record that another invocation was observed.
        reason_value = previous.get("reason") or reason
    payload = {
        "schema_version": 1,
        "status": status,
        "reason": reason_value,
        "detail": None if detail is None else str(detail)[:300],
        "boot_id": current_boot,
        "recorded_at": now,
        "previous_boot_id": (previous or {}).get("boot_id"),
        "previous_status": (previous or {}).get("status"),
        "previous_recorded_at": (previous or {}).get("recorded_at"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return payload
