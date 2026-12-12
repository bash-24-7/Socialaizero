"""Focused tests for the opaque, single-use live publication capability."""

import hashlib
import inspect
import json
import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from PIL import Image

import automation_policy
import candidate_store
from publishing import mbs_identity
from publishing import publication_capability as capability


CANDIDATE_CLAIM_SHA256 = "0" * 64
CANDIDATE_STORE_SHA256 = "1" * 64
CAPTION_SHA256 = "2" * 64
CONTENT_SHA256 = "3" * 64
EVIDENCE_RESEARCH_SHA256 = "4" * 64
ISSUED_AT = "2026-12-06T12:00:00+00:00"
LOGICAL_DAY = "2026-12-06"


class PublicationCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_path = self.root / "publication_capabilities.json"
        self.image_path = self.root / "shared" / "candidate.png"
        self.image_path.parent.mkdir(parents=True)
        Image.new("RGB", (12, 9), "white").save(self.image_path)
        self.attachment = {
            "filename": self.image_path.name,
            "sha256": hashlib.sha256(self.image_path.read_bytes()).hexdigest(),
            "dimensions": (12, 9),
            "export_path": str(self.image_path),
        }
        canonical_policy = automation_policy.load_policy()
        self.policy_fingerprint = automation_policy.policy_fingerprint(
            canonical_policy
        )
        policy_patch = mock.patch.object(
            capability,
            "current_policy_binding",
            return_value={
                "policy_fingerprint": self.policy_fingerprint,
                "logical_day": LOGICAL_DAY,
                "authorized_destinations": list(canonical_policy["destinations"]),
            },
        )
        policy_patch.start()
        self.addCleanup(policy_patch.stop)

    def issue(self, **overrides):
        values = {
            "candidate_id": "cand_a",
            "candidate_claim_sha256": CANDIDATE_CLAIM_SHA256,
            "candidate_store_sha256": CANDIDATE_STORE_SHA256,
            "caption_sha256": CAPTION_SHA256,
            "content_sha256": CONTENT_SHA256,
            "evidence_research_sha256": EVIDENCE_RESEARCH_SHA256,
            "authorized_destinations": list(
                automation_policy.load_policy()["destinations"]
            ),
            "policy_fingerprint": self.policy_fingerprint,
            "logical_day": LOGICAL_DAY,
            "attachment_identity": self.attachment,
            "expected_mbs_fingerprint": mbs_identity.expected_fingerprint(),
            "state_path": self.state_path,
            "now": ISSUED_AT,
            "ttl_seconds": 60,
        }
        values.update(overrides)
        return capability.issue_capability(**values)

    def consume(self, token, **overrides):
        values = {
            "candidate_id": "cand_a",
            "candidate_claim_sha256": CANDIDATE_CLAIM_SHA256,
            "candidate_store_sha256": CANDIDATE_STORE_SHA256,
            "caption_sha256": CAPTION_SHA256,
            "content_sha256": CONTENT_SHA256,
            "evidence_research_sha256": EVIDENCE_RESEARCH_SHA256,
            "authorized_destinations": list(
                automation_policy.load_policy()["destinations"]
            ),
            "policy_fingerprint": self.policy_fingerprint,
            "logical_day": LOGICAL_DAY,
            "attachment_identity": self.attachment,
            "expected_mbs_fingerprint": mbs_identity.expected_fingerprint(),
            "state_path": self.state_path,
            "now": "2026-12-06T12:00:30+00:00",
        }
        values.update(overrides)
        return capability.consume_capability(token, **values)

    def verify(self, token, **overrides):
        values = {
            "candidate_id": "cand_a",
            "candidate_claim_sha256": CANDIDATE_CLAIM_SHA256,
            "candidate_store_sha256": CANDIDATE_STORE_SHA256,
            "caption_sha256": CAPTION_SHA256,
            "content_sha256": CONTENT_SHA256,
            "evidence_research_sha256": EVIDENCE_RESEARCH_SHA256,
            "authorized_destinations": list(
                automation_policy.load_policy()["destinations"]
            ),
            "policy_fingerprint": self.policy_fingerprint,
            "logical_day": LOGICAL_DAY,
            "attachment_identity": self.attachment,
            "expected_mbs_fingerprint": mbs_identity.expected_fingerprint(),
            "state_path": self.state_path,
            "now": "2026-12-06T12:00:45+00:00",
        }
        values.update(overrides)
        return capability.verify_consumed_capability(token, **values)

    def test_issue_is_private_and_durable_state_contains_only_digest(self):
        issued = self.issue()
        token = issued["capability"]
        self.assertTrue(token.startswith(capability.TOKEN_PREFIX))
        self.assertNotIn(token, self.state_path.read_text(encoding="utf-8"))
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        records = list(state["capabilities"].values())
        self.assertEqual(len(records), 1)
        self.assertEqual(
            records[0]["token_digest"], hashlib.sha256(token.encode()).hexdigest()
        )
        self.assertNotIn("capability", records[0])
        self.assertEqual(stat.S_IMODE(self.state_path.stat().st_mode), 0o600)

    def test_capability_can_be_consumed_exactly_once(self):
        token = self.issue()["capability"]
        consumed = self.consume(token)
        self.assertEqual(consumed["status"], capability.STATUS_CONSUMED)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.consume(token)
        self.assertEqual(
            raised.exception.error_code, capability.ERROR_CAPABILITY_REPLAYED
        )

    def test_consumed_capability_can_be_reverified_only_with_same_binding(self):
        token = self.issue()["capability"]
        self.consume(token)
        verified = self.verify(token)
        self.assertEqual(verified["status"], capability.STATUS_CONSUMED)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.verify(token, candidate_id="cand_b")
        self.assertEqual(
            raised.exception.error_code, capability.ERROR_CAPABILITY_MISMATCH
        )

    def test_missing_or_malformed_token_is_rejected_without_state_disclosure(self):
        for token in (None, "", "not-a-capability", "sai_pubcap_v1_short"):
            with self.subTest(token=token):
                with self.assertRaises(capability.PublicationCapabilityError) as raised:
                    self.consume(token)
                self.assertEqual(
                    raised.exception.error_code,
                    capability.ERROR_CAPABILITY_INVALID,
                )
                if token:
                    self.assertNotIn(str(token), str(raised.exception))

    def test_expired_capability_cannot_be_consumed_or_reverified(self):
        expired = self.issue()["capability"]
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.consume(expired, now="2026-12-06T12:01:01+00:00")
        self.assertEqual(
            raised.exception.error_code, capability.ERROR_CAPABILITY_EXPIRED
        )

        token = self.issue(candidate_id="cand_b")["capability"]
        self.consume(
            token,
            candidate_id="cand_b",
            now="2026-12-06T12:00:30+00:00",
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.verify(
                token,
                candidate_id="cand_b",
                now="2026-12-06T12:01:01+00:00",
            )
        self.assertEqual(
            raised.exception.error_code, capability.ERROR_CAPABILITY_EXPIRED
        )

    def test_every_binding_mismatch_is_rejected(self):
        token = self.issue()["capability"]
        cases = {
            "candidate": {"candidate_id": "cand_other"},
            "candidate_claim": {
                "candidate_claim_sha256": "9" * 64,
            },
            "candidate_store": {
                "candidate_store_sha256": "5" * 64,
            },
            "caption": {"caption_sha256": "6" * 64},
            "content": {"content_sha256": "7" * 64},
            "evidence_research": {
                "evidence_research_sha256": "8" * 64,
            },
            "destinations": {
                "authorized_destinations": ["Someone Else"],
            },
            "policy": {"policy_fingerprint": "b" * 64},
            "day": {"logical_day": "2026-12-07"},
            "attachment": {
                "attachment_identity": {
                    **self.attachment,
                    "sha256": "c" * 64,
                }
            },
            "mbs": {"expected_mbs_fingerprint": "mbsid1:not-canonical"},
        }
        for name, override in cases.items():
            with self.subTest(binding=name):
                with self.assertRaises(capability.PublicationCapabilityError) as raised:
                    self.consume(token, **override)
                self.assertEqual(
                    raised.exception.error_code,
                    capability.ERROR_CAPABILITY_MISMATCH,
                )
        # None of the rejected attempts consumed the capability; the exact
        # binding can still consume it once.
        self.consume(token)
        self.assertEqual(self.verify(token)["status"], capability.STATUS_CONSUMED)

    def test_canonical_policy_and_logical_day_binding_round_trips(self):
        token = self.issue()["capability"]
        consumed = self.consume(token)
        self.assertEqual(consumed["status"], capability.STATUS_CONSUMED)
        verified = self.verify(token)
        self.assertEqual(verified["status"], capability.STATUS_CONSUMED)
        self.assertEqual(
            verified["binding"]["policy_fingerprint"],
            self.policy_fingerprint,
        )
        self.assertEqual(verified["binding"]["logical_day"], LOGICAL_DAY)

    def test_alternate_policy_or_day_binding_is_rejected(self):
        token = self.issue()["capability"]
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.consume(token, policy_fingerprint="b" * 64)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.consume(token, logical_day="2026-12-05")
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )

    def test_every_immutable_binding_is_mandatory_at_each_api_boundary(self):
        required = {
            "candidate_id",
            "candidate_claim_sha256",
            "candidate_store_sha256",
            "caption_sha256",
            "content_sha256",
            "evidence_research_sha256",
            "authorized_destinations",
            "policy_fingerprint",
            "logical_day",
            "attachment_identity",
            "expected_mbs_fingerprint",
        }
        for function in (
            capability.issue_capability,
            capability.consume_capability,
            capability.verify_consumed_capability,
        ):
            with self.subTest(function=function.__name__):
                parameters = inspect.signature(function).parameters
                for name in required:
                    self.assertIn(name, parameters)
                    self.assertEqual(
                        parameters[name].kind,
                        inspect.Parameter.KEYWORD_ONLY,
                    )
                    self.assertIs(
                        parameters[name].default,
                        inspect.Parameter.empty,
                    )

    def test_second_issued_capability_for_same_candidate_is_rejected(self):
        self.issue()
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue()
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_ALREADY_ISSUED,
        )

    def test_invalid_binding_and_ttl_are_rejected_at_issue(self):
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue(policy_fingerprint="short")
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_INVALID_BINDING,
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue(policy_fingerprint="b" * 64)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue(ttl_seconds=capability.MAX_TTL_SECONDS + 1)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_INVALID_BINDING,
        )

    def test_corrupt_or_nonprivate_state_fails_closed(self):
        self.state_path.write_text("{corrupt", encoding="utf-8")
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue()
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_UNAVAILABLE,
        )

    def test_unknown_token_and_unconsumed_verification_are_rejected(self):
        unknown = "sai_pubcap_v1_" + ("z" * 43)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.consume(unknown)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_INVALID,
        )

        token = self.issue()["capability"]
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.verify(token)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_NOT_CONSUMED,
        )

    def test_changed_attachment_after_consumption_is_a_binding_mismatch(self):
        token = self.issue()["capability"]
        self.consume(token)
        Image.new("RGB", (13, 10), "black").save(self.image_path)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.verify(token)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )

    def test_attachment_alias_is_canonicalized_at_issuance(self):
        alias = self.root / "candidate-alias.png"
        alias.symlink_to(self.image_path)
        identity = dict(self.attachment, export_path=str(alias))
        issued = self.issue(attachment_identity=identity)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        binding = next(iter(state["capabilities"].values()))["binding"]
        self.assertEqual(
            binding["attachment_identity"]["export_path"],
            str(self.image_path.resolve()),
        )
        self.consume(issued["capability"], attachment_identity=identity)

    def test_symlink_and_nonprivate_state_fail_closed(self):
        target = self.root / "state-target.json"
        target.write_text(json.dumps({
            "schema_version": capability.STATE_SCHEMA_VERSION,
            "capabilities": {},
            "updated_at": ISSUED_AT,
        }), encoding="utf-8")
        os.chmod(target, 0o600)
        self.state_path.symlink_to(target)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue()
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_UNAVAILABLE,
        )

        self.state_path.unlink()
        target.chmod(0o644)
        self.state_path.write_text(target.read_text(encoding="utf-8"))
        os.chmod(self.state_path, 0o644)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            self.issue()
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_UNAVAILABLE,
        )

    def test_concurrent_consumption_has_exactly_one_winner(self):
        token = self.issue()["capability"]

        def attempt(_index):
            try:
                self.consume(token)
                return "CONSUMED"
            except capability.PublicationCapabilityError as error:
                return error.error_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(attempt, range(2)))
        self.assertEqual(outcomes.count("CONSUMED"), 1)
        self.assertEqual(outcomes.count(capability.ERROR_CAPABILITY_REPLAYED), 1)

    def _claim_bound_candidate(self):
        candidate = {
            "candidate_id": "cand_claim_bound",
            "author": "@alice",
            "text": "A claim that must stay bound to its exact report.",
            "research_status": "COMPLETED",
            "research_candidate_id": "cand_claim_bound",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
        }
        candidate["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidate)
        )
        report_path = self.root / "research.json"
        report = {
            "candidate_id": candidate["candidate_id"],
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "status": "completed",
            "sources": [],
        }
        report_bytes = json.dumps(report, sort_keys=True).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidate["research_report"] = str(report_path)
        candidate["research_report_sha256"] = report_digest
        candidate["evidence_verification"] = {
            "verdict": "VERIFIED_FOR_CONTENT",
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "research_report_sha256": report_digest,
        }
        return candidate, report_path, report_digest

    def test_claim_and_report_binding_rejects_substitution_and_missing_digest(self):
        candidate, report_path, report_digest = self._claim_bound_candidate()
        digest = capability.candidate_evidence_research_digest(candidate)
        self.assertEqual(len(digest), 64)

        substituted = dict(candidate)
        substituted["candidate_claim_sha256"] = "9" * 64
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.candidate_evidence_research_digest(substituted)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )

        report_path.write_text(
            json.dumps({
                "candidate_id": candidate["candidate_id"],
                "candidate_claim_sha256": candidate["candidate_claim_sha256"],
                "status": "completed",
                "sources": [],
                "report": {"summary": "substituted"},
            }),
            encoding="utf-8",
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.candidate_evidence_research_digest(candidate)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )

        candidate, report_path, report_digest = self._claim_bound_candidate()
        missing = dict(candidate)
        missing.pop("research_report_sha256")
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.candidate_evidence_research_digest(missing)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_INVALID_BINDING,
        )

        candidate, report_path, report_digest = self._claim_bound_candidate()
        stale_evidence = dict(candidate)
        stale_evidence["evidence_verification"] = dict(
            candidate["evidence_verification"],
            research_report_sha256="8" * 64,
        )
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.candidate_evidence_research_digest(stale_evidence)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )

    def test_symlinked_research_report_is_not_publishable(self):
        candidate, report_path, report_digest = self._claim_bound_candidate()
        alias = self.root / "research-alias.json"
        alias.symlink_to(report_path)
        candidate["research_report"] = str(alias)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.candidate_evidence_research_digest(candidate)
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_INVALID_BINDING,
        )

    def test_status_exposes_only_secret_free_lifecycle_metadata(self):
        token = self.issue()["capability"]
        status = capability.capability_state_status(
            token, state_path=self.state_path, now=ISSUED_AT
        )
        self.assertEqual(status["status"], capability.STATUS_ISSUED)
        self.assertNotIn("token", status)
        self.assertNotIn("digest", status)
        serialized = json.dumps(status)
        self.assertNotIn(token, serialized)
        self.assertNotIn(hashlib.sha256(token.encode()).hexdigest(), serialized)


class CandidatePublicationRevisionTests(unittest.TestCase):
    """The capability binds the target candidate's publication revision.

    The strict binding is scoped to the *target* candidate: an unrelated
    candidate-store change must never invalidate an issued capability, while
    any publication-relevant mutation of the target candidate must.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_path = self.root / "publication_capabilities.json"
        self.image_path = self.root / "candidate.png"
        Image.new("RGB", (12, 9), "white").save(self.image_path)
        self.attachment = {
            "filename": self.image_path.name,
            "sha256": hashlib.sha256(self.image_path.read_bytes()).hexdigest(),
            "dimensions": (12, 9),
            "export_path": str(self.image_path),
        }
        canonical_policy = automation_policy.load_policy()
        self.policy_fingerprint = automation_policy.policy_fingerprint(
            canonical_policy
        )
        self.destinations = list(canonical_policy["destinations"])
        policy_patch = mock.patch.object(
            capability,
            "current_policy_binding",
            return_value={
                "policy_fingerprint": self.policy_fingerprint,
                "logical_day": LOGICAL_DAY,
                "authorized_destinations": self.destinations,
            },
        )
        policy_patch.start()
        self.addCleanup(policy_patch.stop)

    def _candidate(self, candidate_id="cand_rev"):
        candidate = {
            "candidate_id": candidate_id,
            "author": "@alice",
            "text": "A claim that must stay bound to its exact revision.",
            "research_status": "COMPLETED",
            "research_candidate_id": candidate_id,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "content_generation_status": "COMPLETED",
        }
        candidate["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidate)
        )
        report_path = self.root / f"research_{candidate_id}.json"
        report = {
            "candidate_id": candidate_id,
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "status": "completed",
            "sources": [],
        }
        report_bytes = json.dumps(report, sort_keys=True).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidate["research_report"] = str(report_path)
        candidate["research_report_sha256"] = report_digest
        candidate["evidence_verification"] = {
            "verdict": "VERIFIED_FOR_CONTENT",
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "research_report_sha256": report_digest,
        }
        content_path = self.root / f"content_{candidate_id}.txt"
        content_path.write_text("Generated body text.\n", encoding="utf-8")
        candidate["generated_content_path"] = str(content_path)
        candidate["generated_content_sha256"] = hashlib.sha256(
            content_path.read_bytes()
        ).hexdigest()
        return candidate

    def _issue(self, candidate, revision_sha256=None):
        values = {
            "candidate_id": candidate["candidate_id"],
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "candidate_store_sha256": "5" * 64,
            "caption_sha256": CAPTION_SHA256,
            "content_sha256": candidate["generated_content_sha256"],
            "evidence_research_sha256": (
                capability.candidate_evidence_research_digest(candidate)
            ),
            "authorized_destinations": self.destinations,
            "policy_fingerprint": self.policy_fingerprint,
            "logical_day": LOGICAL_DAY,
            "attachment_identity": self.attachment,
            "expected_mbs_fingerprint": mbs_identity.expected_fingerprint(),
            "state_path": self.state_path,
            "now": ISSUED_AT,
            "ttl_seconds": 60,
        }
        if revision_sha256 is not None:
            values["candidate_revision_sha256"] = revision_sha256
        return capability.issue_capability(**values)

    def test_revision_is_target_scoped_and_ignores_unrelated_candidates(self):
        candidate = self._candidate()
        revision = capability.candidate_publication_revision_digest(candidate)

        # Another candidate in the same store can change freely.
        unrelated = self._candidate("cand_other")
        unrelated["text"] = "A completely different claim."
        unrelated["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(unrelated)
        )
        self.assertEqual(
            capability.candidate_publication_revision_digest(candidate),
            revision,
        )

        # A field that is not publication-relevant never changes it.
        untouched = dict(candidate, capture_status="CAPTURE_COMPLETE_SINGLE_SCREEN")
        self.assertEqual(
            capability.candidate_publication_revision_digest(untouched),
            revision,
        )

    def test_revision_detects_every_publication_relevant_mutation(self):
        candidate = self._candidate()
        revision = capability.candidate_publication_revision_digest(candidate)

        # Generation provenance.
        provenance = dict(candidate, generated_content_sha256="9" * 64)
        self.assertNotEqual(
            capability.candidate_publication_revision_digest(provenance),
            revision,
        )

        # The exact generated-content bytes.
        content_path = Path(candidate["generated_content_path"])
        original_bytes = content_path.read_bytes()
        content_path.write_bytes(original_bytes + b"more\n")
        try:
            self.assertNotEqual(
                capability.candidate_publication_revision_digest(candidate),
                revision,
            )
        finally:
            content_path.write_bytes(original_bytes)

        # The research report behind the evidence.
        report_path = Path(candidate["research_report"])
        original_report = report_path.read_bytes()
        report_path.write_bytes(original_report + b" ")
        try:
            with self.assertRaises(capability.PublicationCapabilityError):
                capability.candidate_publication_revision_digest(candidate)
        finally:
            report_path.write_bytes(original_report)

    def test_bound_candidate_exposes_the_bound_revision(self):
        candidate = self._candidate()
        revision = capability.candidate_publication_revision_digest(candidate)
        issued = self._issue(candidate, revision_sha256=revision)
        bound = capability.capability_bound_candidate(
            issued["capability"], state_path=self.state_path, now=ISSUED_AT
        )
        self.assertEqual(bound["candidate_id"], candidate["candidate_id"])
        self.assertEqual(bound["candidate_revision_sha256"], revision)
        self.assertEqual(bound["status"], capability.STATUS_ISSUED)

    def test_consuming_with_a_different_candidate_revision_is_rejected(self):
        candidate = self._candidate()
        revision = capability.candidate_publication_revision_digest(candidate)
        issued = self._issue(candidate, revision_sha256=revision)
        with self.assertRaises(capability.PublicationCapabilityError) as raised:
            capability.consume_capability(
                issued["capability"],
                candidate_id=candidate["candidate_id"],
                candidate_claim_sha256=candidate["candidate_claim_sha256"],
                candidate_store_sha256="5" * 64,
                candidate_revision_sha256="a" * 64,
                caption_sha256=CAPTION_SHA256,
                content_sha256=candidate["generated_content_sha256"],
                evidence_research_sha256=(
                    capability.candidate_evidence_research_digest(candidate)
                ),
                authorized_destinations=self.destinations,
                policy_fingerprint=self.policy_fingerprint,
                logical_day=LOGICAL_DAY,
                attachment_identity=self.attachment,
                expected_mbs_fingerprint=mbs_identity.expected_fingerprint(),
                state_path=self.state_path,
                now="2026-12-06T12:00:30+00:00",
            )
        self.assertEqual(
            raised.exception.error_code,
            capability.ERROR_CAPABILITY_MISMATCH,
        )


if __name__ == "__main__":
    unittest.main()
