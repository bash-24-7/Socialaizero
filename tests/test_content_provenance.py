"""Regression tests for generation provenance and provider isolation.

All external calls are mocked.  No Gemini, Cloudflare, Hugging Face,
network, device or publishing action is performed.
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai.content_generator as content_generator
import candidate_store
import image.image_generator as image_generator


class ContentProvenanceTests(unittest.TestCase):
    """The stored content must stay bound to its generating revision."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"

    def _candidate(self, candidate_id="cand_prov"):
        candidate = {
            "candidate_id": candidate_id,
            "author": "@alice",
            "text": "A verified topic.",
            "candidate_claim_sha256": "a" * 64,
            "research_report_sha256": "b" * 64,
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": "a" * 64,
                "research_report_sha256": "b" * 64,
            },
        }
        return candidate

    def _write_content(self, candidate, body="content"):
        path = self.root / "full_content.txt"
        path.write_text(body, encoding="utf-8")
        candidate["generated_content_path"] = str(path)
        candidate["generated_content_sha256"] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        candidate["generated_content_candidate_claim_sha256"] = candidate.get(
            "candidate_claim_sha256"
        )
        candidate["generated_content_research_report_sha256"] = candidate.get(
            "research_report_sha256"
        )
        candidate["generated_content_evidence_sha256"] = (
            content_generator._evidence_binding_digest(candidate)
        )
        return path

    def test_provenance_matches_when_nothing_changed(self):
        candidate = self._candidate()
        self._write_content(candidate)
        result = content_generator.content_provenance(candidate)
        self.assertTrue(result["matches"], result["reasons"])

    def test_provenance_fails_when_claim_changed(self):
        candidate = self._candidate()
        self._write_content(candidate)
        candidate["candidate_claim_sha256"] = "c" * 64
        result = content_generator.content_provenance(candidate)
        self.assertFalse(result["matches"])
        self.assertIn("claim_binding_mismatch", result["reasons"])

    def test_provenance_fails_when_research_revision_changed(self):
        candidate = self._candidate()
        self._write_content(candidate)
        candidate["research_report_sha256"] = "d" * 64
        result = content_generator.content_provenance(candidate)
        self.assertFalse(result["matches"])
        self.assertIn("research_report_binding_mismatch", result["reasons"])

    def test_provenance_fails_when_evidence_revision_changed(self):
        candidate = self._candidate()
        self._write_content(candidate)
        candidate["evidence_verification"]["reason"] = "new evidence"
        result = content_generator.content_provenance(candidate)
        self.assertFalse(result["matches"])
        self.assertIn("evidence_binding_mismatch", result["reasons"])

    def test_provenance_fails_when_content_bytes_changed(self):
        candidate = self._candidate()
        path = self._write_content(candidate)
        path.write_text("tampered", encoding="utf-8")
        result = content_generator.content_provenance(candidate)
        self.assertFalse(result["matches"])
        self.assertIn("generated_content_bytes_changed", result["reasons"])

    def test_provenance_fails_without_recorded_binding(self):
        candidate = self._candidate()
        candidate["generated_content_path"] = str(self.root / "missing.txt")
        candidate["generated_content_sha256"] = "e" * 64
        result = content_generator.content_provenance(candidate)
        self.assertFalse(result["matches"])
        self.assertIn("generated_content_claim_binding_missing", result["reasons"])


class ProviderSessionIsolationTests(unittest.TestCase):
    """The provider session must not carry ambient credentials."""

    def test_module_session_disables_ambient_environment(self):
        self.assertIs(image_generator.session.trust_env, False)
        self.assertIsNone(image_generator.session.auth)
        self.assertFalse(image_generator.session.cookies)
        self.assertFalse(image_generator.session.proxies)

    def test_isolated_session_check_rejects_ambient_state(self):
        import requests

        session = requests.Session()
        with self.assertRaises(RuntimeError):
            image_generator._assert_isolated_provider_session(session)

        session.trust_env = False
        image_generator._assert_isolated_provider_session(session)

        session.auth = ("user", "password")
        with self.assertRaises(RuntimeError):
            image_generator._assert_isolated_provider_session(session)

    def test_prepared_cloudflare_request_ignores_netrc(self):
        """A netrc entry must not override the provider Authorization header."""
        netrc = self._write_netrc()
        with mock.patch.dict(
            os.environ, {"NETRC": str(netrc)}, clear=False
        ):
            prepared = image_generator.session.prepare_request(
                requests_request(
                    image_generator.session,
                    "https://api.cloudflare.com/client/v4/accounts/a/ai/run/b",
                    headers={"Authorization": "Bearer provider-token"},
                )
            )
        self.assertEqual(
            prepared.headers.get("Authorization"), "Bearer provider-token"
        )
        self.assertNotIn("ambient-secret", str(prepared.headers))

    def _write_netrc(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "netrc"
        path.write_text(
            "machine api.cloudflare.com login ambient password ambient-secret\n",
            encoding="utf-8",
        )
        path.chmod(0o600)
        return path


def requests_request(session, url, headers=None):
    import requests

    request = requests.Request(
        "POST", url, headers=headers or {}
    )
    # Bind the request to the isolated session so its cookie jar (which is
    # empty) is used instead of the global cookie policy.
    request.prepare_cookies = lambda cookies: cookies
    return request


class HordeConfigurationTests(unittest.TestCase):
    """Malformed provider timing settings must fail with a clear error."""

    def test_invalid_interval_is_rejected(self):
        with mock.patch.dict(
            os.environ,
            {"SOCIALAI_HORDE_POLL_INTERVAL_SECONDS": "not-a-number"},
            clear=False,
        ):
            with self.assertRaises(ValueError):
                image_generator._bounded_float_env(
                    "SOCIALAI_HORDE_POLL_INTERVAL_SECONDS",
                    "5",
                    image_generator.HORDE_MIN_POLL_INTERVAL_SECONDS,
                    image_generator.HORDE_MAX_POLL_INTERVAL_SECONDS,
                )

    def test_non_finite_interval_is_rejected(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                with mock.patch.dict(
                    os.environ,
                    {"SOCIALAI_HORDE_POLL_INTERVAL_SECONDS": value},
                    clear=False,
                ):
                    with self.assertRaises(ValueError):
                        image_generator._bounded_float_env(
                            "SOCIALAI_HORDE_POLL_INTERVAL_SECONDS",
                            "5",
                            image_generator.HORDE_MIN_POLL_INTERVAL_SECONDS,
                            image_generator.HORDE_MAX_POLL_INTERVAL_SECONDS,
                        )

    def test_out_of_range_interval_is_rejected(self):
        with mock.patch.dict(
            os.environ,
            {"SOCIALAI_HORDE_POLL_INTERVAL_SECONDS": "0"},
            clear=False,
        ):
            with self.assertRaises(ValueError):
                image_generator._bounded_float_env(
                    "SOCIALAI_HORDE_POLL_INTERVAL_SECONDS",
                    "5",
                    image_generator.HORDE_MIN_POLL_INTERVAL_SECONDS,
                    image_generator.HORDE_MAX_POLL_INTERVAL_SECONDS,
                )

    def test_valid_interval_is_accepted(self):
        with mock.patch.dict(
            os.environ,
            {"SOCIALAI_HORDE_POLL_INTERVAL_SECONDS": "7.5"},
            clear=False,
        ):
            value = image_generator._bounded_float_env(
                "SOCIALAI_HORDE_POLL_INTERVAL_SECONDS",
                "5",
                image_generator.HORDE_MIN_POLL_INTERVAL_SECONDS,
                image_generator.HORDE_MAX_POLL_INTERVAL_SECONDS,
            )
        self.assertEqual(value, 7.5)


if __name__ == "__main__":
    unittest.main()
