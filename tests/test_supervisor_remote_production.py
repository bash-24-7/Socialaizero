"""Supervisor-owned remote polling tests; no second scheduler or live actions."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from supervisor import Supervisor


class SupervisorRemoteProductionTests(unittest.TestCase):
    def test_remote_poll_runs_during_startup_grace(self):
        with tempfile.TemporaryDirectory() as temp:
            remote = mock.Mock()
            remote.poll.return_value = {"submissions": [], "jobs": [], "downloads": []}
            supervisor = Supervisor(
                env={"REMOTE_VIDEO_ENABLED": "1", "PUBLISHING_ENABLED": "0", "PUBLISHING_DRY_RUN": "1"},
                heartbeat_path=Path(temp) / "heartbeat.json", lock_path=Path(temp) / "lock",
                remote_coordinator=remote, startup_grace_seconds=120,
            )
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            supervisor._heartbeat = supervisor._fresh_heartbeat(now)
            result = supervisor.poll(now)
            self.assertEqual(result["status"], "STARTUP_GRACE")
            remote.poll.assert_called_once()
            self.assertEqual(supervisor._heartbeat["remote_production"]["status"], "OK")

    def test_probe_only_never_submits_remote_job(self):
        with tempfile.TemporaryDirectory() as temp:
            remote = mock.Mock()
            supervisor = Supervisor(
                env={"REMOTE_VIDEO_ENABLED": "1"}, heartbeat_path=Path(temp) / "heartbeat.json",
                lock_path=Path(temp) / "lock", remote_coordinator=remote,
                probe_only=True, startup_grace_seconds=120,
            )
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            supervisor._heartbeat = supervisor._fresh_heartbeat(now)
            supervisor.poll(now)
            remote.poll.assert_not_called()
            self.assertEqual(supervisor._heartbeat["remote_production"]["status"], "SKIPPED_PROBE_ONLY")

    def test_disabled_remote_mode_preserves_legacy_polling(self):
        with tempfile.TemporaryDirectory() as temp:
            remote = mock.Mock()
            supervisor = Supervisor(
                env={}, heartbeat_path=Path(temp) / "heartbeat.json", lock_path=Path(temp) / "lock",
                remote_coordinator=remote, startup_grace_seconds=120,
            )
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            supervisor._heartbeat = supervisor._fresh_heartbeat(now)
            supervisor.poll(now)
            remote.poll.assert_not_called()
            self.assertIsNone(supervisor._heartbeat["remote_production"])


if __name__ == "__main__":
    unittest.main()
