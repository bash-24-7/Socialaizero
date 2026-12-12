"""Tests for secret-free exact-value exposure auditing."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts import secret_exposure_audit


class SecretExposureAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.private = self.root / "private" / "secrets.env"
        self.private.parent.mkdir(parents=True)
        self.private.write_text(
            "GEMINI_API_KEY=private-sentinel-value\n", encoding="utf-8"
        )
        os.chmod(self.private, 0o600)

    def test_exact_value_match_reports_path_and_name_not_value(self):
        artifact = self.root / "artifact.json"
        artifact.write_text(
            json.dumps({"leaked": "private-sentinel-value"}),
            encoding="utf-8",
        )
        findings = secret_exposure_audit.audit(
            self.root,
            private_path=self.private,
            environ={},
            include_ambient=False,
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["path"], str(artifact))
        self.assertEqual(
            findings[0]["credential_name"], "private:GEMINI_API_KEY"
        )
        serialized = json.dumps(findings)
        self.assertNotIn("private-sentinel-value", serialized)

    def test_clean_artifact_has_no_findings(self):
        artifact = self.root / "clean.txt"
        artifact.write_text("no credentials here", encoding="utf-8")
        findings = secret_exposure_audit.audit(
            self.root,
            private_path=self.private,
            environ={},
            include_ambient=False,
        )
        self.assertEqual(findings, [])

    def test_ambient_secret_is_detected_without_value_disclosure(self):
        artifact = self.root / "ambient.txt"
        artifact.write_text("ambient-sentinel-value", encoding="utf-8")
        findings = secret_exposure_audit.audit(
            self.root,
            private_path=self.root / "missing-private.env",
            environ={"ANTHROPIC_AUTH_TOKEN": "ambient-sentinel-value"},
            include_ambient=True,
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(
            findings[0]["credential_name"], "ANTHROPIC_AUTH_TOKEN"
        )
        self.assertNotIn("ambient-sentinel-value", json.dumps(findings))


if __name__ == "__main__":
    unittest.main()
