"""Hermetic tests for scoped boot authorization and fail-safe selection.

Every private path is rooted in a temporary HOME. The fake project contains a
fake launcher only; no real supervisor, device, publication, private config,
or production output is touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import scheduler_activation


class BootAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.project = self.root / "project"
        (self.project / "android").mkdir(parents=True)
        (self.project / "output" / "analysis").mkdir(parents=True)
        (self.project / "android" / "__init__.py").write_text("", encoding="utf-8")
        (self.project / "android" / "boot_wait.py").write_text(
            "import json\n"
            "print(json.dumps({'ready': True, 'transport': 'fake'}))\n",
            encoding="utf-8",
        )
        self.args_path = self.root / "supervisor-args.txt"
        self.live_auth_path = self.root / "supervisor-live-auth.txt"
        launcher = self.project / "termux_supervisor_launch.sh"
        launcher.write_text(
            "#!/bin/bash\n"
            "printf '%s\\n' \"$@\" > \"$SUPERVISOR_ARGS\"\n"
            "printf '%s\\n' \"${SOCIALAI_LIVE_PUBLISHING_AUTHORIZED-unset}\" "
            "> \"$SUPERVISOR_LIVE_AUTH\"\n",
            encoding="utf-8",
        )
        launcher.chmod(0o755)
        self.source = Path(__file__).resolve().parent.parent / (
            "termux_boot_socialai_zero.sh"
        )
        self.auth_path = self.home / ".config" / "socialai-zero" / (
            "boot-authorization.json"
        )
        self.intent_marker = self.project / "output" / "analysis" / (
            "ENABLE_PRODUCTION_SUPERVISOR_BOOT"
        )
        self.env = dict(os.environ)
        self.env.update({
            "HOME": str(self.home),
            "SOCIALAI_ZERO_DIR": str(self.project),
            "SUPERVISOR_ARGS": str(self.args_path),
            "SUPERVISOR_LIVE_AUTH": str(self.live_auth_path),
        })
        self.env.pop("SOCIALAI_BOOT_PRODUCTION", None)
        self.env.pop("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", None)

    def _authorization(self, **changes):
        now = datetime.now(timezone.utc)
        record = {
            "schema_version": 1,
            "scope": "production",
            "operator_acknowledged": True,
            "issued_at": (now - timedelta(minutes=1)).isoformat(),
            "expires_at": (now + timedelta(minutes=10)).isoformat(),
            "authorization_id": "auth-test-001",
            "nonce": "nonce-must-not-be-persisted",
        }
        record.update(changes)
        return record

    def _write_authorization(self, record=None, *, raw=None, mode=0o600):
        self.auth_path.parent.mkdir(parents=True, exist_ok=True)
        if raw is None:
            raw = json.dumps(record, indent=2) + "\n"
        self.auth_path.write_text(raw, encoding="utf-8")
        self.auth_path.chmod(mode)

    def _run_boot(self, *, env=None):
        return subprocess.run(
            ["bash", str(self.source)],
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def _args(self):
        return self.args_path.read_text(encoding="utf-8").splitlines()

    def _metadata(self):
        return json.loads(
            (self.project / "output" / "analysis" / "termux_boot_metadata.json")
            .read_text(encoding="utf-8")
        )

    def _assert_probe_only(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = self._args()
        self.assertIn("--probe-only", args)
        self.assertIn("--dry-run", args)
        self.assertIn("--once", args)
        self.assertNotIn("run_forever", args)
        metadata = self._metadata()
        self.assertEqual(metadata["decision"], "probe_only")
        self.assertEqual(
            metadata["authorization_model_version"],
            metadata["audit_event"]["authorization_model_version"],
        )
        self.assertEqual(
            metadata["authorization_model_fingerprint"],
            scheduler_activation.AUTHORIZATION_MODEL_FINGERPRINT,
        )

    def test_default_is_probe_only_without_private_authorization(self):
        result = self._run_boot()
        self._assert_probe_only(result)
        self.assertIsNone(self._metadata()["authorization_id"])

    def test_marker_alone_cannot_select_production(self):
        self.intent_marker.write_text("intent\n", encoding="utf-8")
        result = self._run_boot()
        self._assert_probe_only(result)
        self.assertEqual(self._metadata()["decision"], "probe_only")

    def test_environment_alone_cannot_select_production(self):
        env = dict(self.env)
        env["SOCIALAI_BOOT_PRODUCTION"] = "1"
        result = self._run_boot(env=env)
        self._assert_probe_only(result)
        self.assertEqual(self._metadata()["decision"], "probe_only")

    def test_invalid_authorization_cannot_select_production(self):
        self.intent_marker.write_text("intent\n", encoding="utf-8")
        now = datetime.now(timezone.utc)
        invalid_records = (
            self._authorization(scope="production-other"),
            self._authorization(operator_acknowledged=False),
            self._authorization(
                expires_at=(now - timedelta(minutes=1)).isoformat(),
            ),
            self._authorization(scope=["production"]),
        )
        for record in invalid_records:
            with self.subTest(record=record):
                self._write_authorization(record)
                result = self._run_boot()
                self._assert_probe_only(result)

    def test_malformed_or_wrong_permission_authorization_cannot_select_production(self):
        self.intent_marker.write_text("intent\n", encoding="utf-8")
        self._write_authorization(raw="{not-json\n")
        result = self._run_boot()
        self._assert_probe_only(result)

        self._write_authorization(self._authorization(), mode=0o644)
        result = self._run_boot()
        self._assert_probe_only(result)

    def test_valid_authorization_and_intent_select_production_without_live_publish(self):
        self._write_authorization(self._authorization())
        self.intent_marker.write_text("intent\n", encoding="utf-8")
        env = dict(self.env)
        # Even an ambient live-publishing flag must not be forwarded or enabled
        # by the boot authorization decision.
        env["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"] = "1"
        result = self._run_boot(env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = self._args()
        self.assertNotIn("--probe-only", args)
        self.assertNotIn("--dry-run", args)
        self.assertNotIn("--once", args)
        self.assertEqual(
            self.live_auth_path.read_text(encoding="utf-8").strip(), "unset"
        )
        metadata = self._metadata()
        self.assertEqual(metadata["decision"], "production")
        self.assertEqual(metadata["authorization_id"], "auth-test-001")
        self.assertEqual(
            metadata["audit_event"]["authorization_id"], "auth-test-001"
        )
        persisted = json.dumps(metadata)
        self.assertNotIn("nonce-must-not-be-persisted", persisted)
        log = (self.project / "output" / "analysis" / "termux_boot.log").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("nonce-must-not-be-persisted", log)

    def test_valid_authorization_and_environment_intent_select_production(self):
        self._write_authorization(self._authorization())
        env = dict(self.env)
        env["SOCIALAI_BOOT_PRODUCTION"] = "1"
        result = self._run_boot(env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = self._args()
        self.assertNotIn("--probe-only", args)
        self.assertNotIn("--dry-run", args)
        self.assertEqual(self._metadata()["decision"], "production")

    def test_valid_authorization_without_intent_remains_probe_only(self):
        self._write_authorization(self._authorization())
        result = self._run_boot()
        self._assert_probe_only(result)
        metadata = self._metadata()
        self.assertEqual(metadata["decision"], "probe_only")
        self.assertEqual(metadata["authorization_id"], "auth-test-001")


if __name__ == "__main__":
    unittest.main()
