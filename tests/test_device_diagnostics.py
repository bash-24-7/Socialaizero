"""Diagnostics must stay secret-free and never mutate durable state."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from android import device_diagnostics as diag


SECRET = "DIAGNOSTICS_SECRET_TEST_13579"


class DiagnosticsTests(unittest.TestCase):
    def test_collect_reports_whitelisted_state_and_next_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            heartbeat = root / "heartbeat.json"
            state = root / "scheduler.json"
            heartbeat.write_text(json.dumps({
                "status": "RUNNING",
                "pid": 4242,
                "last_wake_attempt": {"status": "WAKE_AND_READY"},
                "last_readiness": {"error_code": None},
                "GEMINI_API_KEY": SECRET,
            }), encoding="utf-8")
            state.write_text(json.dumps({
                "runs": {
                    "old": {
                        "run_id": "old", "status": "PLANNED",
                        "scheduled_at": "2026-11-29T01:00:00+00:00",
                    },
                    "next": {
                        "run_id": "next", "status": "PLANNED",
                        "day": "2026-11-30",
                        "session_id": "lon",
                        "scheduled_at": "2026-11-30T09:00:00+00:00",
                        "timezone": "Europe/London",
                    },
                }
            }), encoding="utf-8")
            before = hashlib.sha256(state.read_bytes()).hexdigest()
            report = diag.collect(
                heartbeat_path=heartbeat,
                state_path=state,
                env={"SOCIALAI_SCHEDULE_STATE_PATH": str(state)},
                shizuku_probe=lambda: {
                    "ok": True,
                    "error_code": None,
                    "rish_path_present": True,
                    "transport": "shizuku_rish",
                },
                autox_detector=lambda: {
                    "ok": True,
                    "errors": [],
                    "accessibility_enabled": True,
                    "service_bound": True,
                    "api": {"ok": True},
                },
                now_fn=lambda: "2026-11-30T00:00:00+00:00",
            )
            text = json.dumps(report)
            self.assertNotIn(SECRET, text)
            self.assertNotIn("GEMINI_API_KEY", text)
            self.assertEqual(report["next_session"]["run_id"], "next")
            self.assertEqual(report["last_wake_attempt"]["status"],
                             "WAKE_AND_READY")
            self.assertEqual(report["shizuku"]["ok"], True)
            self.assertEqual(report["autox"]["ok"], True)
            self.assertEqual(
                hashlib.sha256(state.read_bytes()).hexdigest(), before
            )

    def test_missing_state_fails_without_exception(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            report = diag.collect(
                heartbeat_path=root / "missing-heartbeat.json",
                state_path=root / "missing-state.json",
                env={},
                shizuku_probe=lambda: {"ok": False},
                autox_detector=lambda: {"ok": False},
            )
            self.assertEqual(report["supervisor"]["status"], "NOT_RUNNING")
            self.assertEqual(
                report["next_session"]["status"],
                "SCHEDULER_STATE_UNAVAILABLE",
            )


if __name__ == "__main__":
    unittest.main()
