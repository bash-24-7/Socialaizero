"""Bounded boot-time hybrid readiness wait used by the Termux:Boot script.

This is a one-shot startup wait, not a scheduler. It never publishes and never
starts a second supervisor. Both Shizuku/rish and AutoX accessibility must be
ready; otherwise it returns a safe blocker and the caller must not start the
supervisor. Shizuku is never started or authorized here.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


ERROR_BOOT_DEVICE_NOT_READY = "BOOT_DEVICE_NOT_READY"
ERROR_TRANSPORT_UNAVAILABLE = "SHIZUKU_UNAVAILABLE"
ERROR_AUTOX_UNAVAILABLE = "AUTOX_UNAVAILABLE"
HYBRID_TRANSPORT = "hybrid_shizuku_autox"


def _boot_id(now_fn=None):
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def wait_for_transport(
    prober, *, attempts=20, delay_seconds=15, sleep=None, now_fn=None
):
    """Wait a bounded number of attempts for both hybrid transports."""
    sleeper = sleep or time.sleep
    attempts = max(1, int(attempts))
    delay_seconds = max(0.0, float(delay_seconds))
    sleeps = []
    last = None
    boot_id = _boot_id()
    for attempt in range(1, attempts + 1):
        try:
            last = prober()
        except Exception:
            last = {"ok": False, "error_code": ERROR_TRANSPORT_UNAVAILABLE}
        if isinstance(last, dict) and last.get("ok") is True:
            return {
                "ready": True,
                "attempts": attempt,
                "error_code": None,
                "transport": last.get("transport", HYBRID_TRANSPORT),
                "delay_seconds": delay_seconds,
                "sleeps": sleeps,
                "boot_id": boot_id,
            }
        if attempt < attempts:
            sleeps.append(delay_seconds)
            sleeper(delay_seconds)
    error_code = (
        last.get("error_code") if isinstance(last, dict) else None
    ) or ERROR_BOOT_DEVICE_NOT_READY
    return {
        "ready": False,
        "attempts": attempts,
        "error_code": error_code,
        "transport": (
            last.get("transport", "autox_accessibility")
            if isinstance(last, dict)
            else "autox_accessibility"
        ),
        "delay_seconds": delay_seconds,
        "sleeps": sleeps,
        "boot_id": boot_id,
    }


def wait_for_shizuku(*args, **kwargs):
    """Legacy alias for :func:`wait_for_transport`."""
    return wait_for_transport(*args, **kwargs)


def _cli(argv=None):
    parser = argparse.ArgumentParser(
        description="Wait for AutoX accessibility readiness before supervisor start."
    )
    parser.add_argument("--attempts", type=int, default=20)
    parser.add_argument("--delay", type=float, default=15.0)
    args = parser.parse_args(argv)

    from android.device_wake_controller import DeviceWakeController

    result = wait_for_transport(
        DeviceWakeController().probe_transport,
        attempts=args.attempts,
        delay_seconds=args.delay,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["ready"] else 3


if __name__ == "__main__":
    raise SystemExit(_cli())
