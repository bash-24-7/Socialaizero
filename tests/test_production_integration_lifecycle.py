"""Offline integration tests for the production orchestrator lifecycle.

These tests are deliberately hermetic: temporary paths, fake modules and
mocks only. No network, Android/MBS, scheduler activation, or production
state writes occur. The live preflight validator and reservation release API
are supplied as fake modules so the tests remain valid while those seams are
implemented by other agents.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

from PIL import Image

import automation_policy
import content_strategy
import publishing
from publishing import caption_quality, meta_business_suite_caption


@dataclass
class FakePreflightContext:
    candidate_id: str = None
    candidate_store_path: str = None
    content_path: str = None
    image_path: str = None
    caption_artifact: str = None
    caption_sha256: str = None
    authorized_destinations: list = field(default_factory=list)
    expected_fingerprint: str = None
    fresh_identity_evidence: dict = field(default_factory=dict)


@contextlib.contextmanager
def fake_preflight(validation, calls=None):
    """Install a fake ``publishing.live_caption_preflight`` module."""
    fake = types.ModuleType("publishing.live_caption_preflight")

    def validate(context, *, policy=None, require_identity_evidence=True):
        if calls is not None:
            calls.append(("validate", context, policy))
        return validation

    def forbidden_run(*args, **kwargs):
        raise AssertionError("run_preflight must not run before reservation")

    fake.CandidatePreflightContext = FakePreflightContext
    fake.validate_preflight_context = validate
    fake.run_preflight = forbidden_run
    with mock.patch.dict(sys.modules, {"publishing.live_caption_preflight": fake}), \
            mock.patch.object(
                publishing, "live_caption_preflight", fake, create=True
            ):
        yield fake


def reconciled_record():
    return {
        "candidate_id": "cand_a",
        "final_status": "RECONCILED",
        "post_reference": "post-123",
        "platforms": ["Randomly Wired", "wiredrandomly"],
        "destinations": [
            {"platform": "Randomly Wired", "status": "VERIFIED"},
            {"platform": "wiredrandomly", "status": "VERIFIED"},
        ],
        "transaction": {"status": "RECONCILED"},
        "content_fingerprint": "fingerprint-abc",
        "expected_fingerprint": "mbsid1:authorized-identity",
        "reconciliation_id": "recon_abc",
    }


class ContentAndImageIntegrationTests(unittest.TestCase):
    def setUp(self):
        import production_orchestrator as po

        self.po = po
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.content = self.root / "content.txt"
        self.content.write_text(
            "TREND ANGLE:\nVerified technology development.\n\n"
            "AUDIENCE INTEREST:\nIt affects practical AI decisions.\n\n"
            "HONEST HOOK:\nA verified development deserves attention.\n\n"
            "FACEBOOK CAPTION:\nA verified technology development explained.\n\n"
            "5 HASHTAGS:\n#AI #Technology #Innovation #Cybersecurity #Robotics\n\n"
            "IMAGE PROMPT:\nEditorial technology illustration, no logos.\n",
            encoding="utf-8",
        )
        self.image = self.root / "image.png"
        self.image.write_bytes(b"fake-image-bytes")
        self.store = self.root / "captured_posts.json"
        self.store.write_text(json.dumps([{
            "candidate_id": "cand_a",
            "text": "A verified technology development.",
            "title": "Verified development",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "content_generation_status": "COMPLETED",
            "image_generation_status": "COMPLETED",
            "generated_content_path": str(self.content),
            "generated_image_path": str(self.image),
        }]), encoding="utf-8")
        self.state = po.OrchestratorState(self.root / "state.json")
        self.context = {
            "candidate_id": "cand_a",
            "candidate_file": self.store,
            "candidate": {},
            "policy": automation_policy.default_policy(),
            "state": self.state,
            "now": "2026-11-29T12:00:00+00:00",
        }
        self.strategy = {
            "primary_type": "AI_BREAKTHROUGH",
            "publication_ready": True,
            "confidence": 0.9,
            "key_facts": ["verified fact"],
        }
        self.engagement = [{"action": "FOLLOW", "paragraph": 2}]
        self.quality = {"ok": True, "checks": {"hashtag_count": "PASS"}, "reasons": []}

    def test_content_and_image_connects_existing_gates_in_order(self):
        from ai import content_generator as generator

        calls = []

        def classify(evidence):
            calls.append("strategy")
            self.assertEqual(evidence.get("facts"), ["verified fact"])
            self.assertTrue(evidence.get("verified"))
            return dict(self.strategy)

        def generate(*args, **kwargs):
            calls.append("generate")
            image_generator_fn = kwargs.get("image_generator_fn")
            self.assertTrue(callable(image_generator_fn))
            image_generator_fn("verified image prompt", candidate_id="cand_a")

        def validate(caption, strategy=None, verified_facts=None):
            calls.append("caption_validation")
            self.assertIsNotNone(strategy)
            self.assertEqual(verified_facts, ["verified fact"])
            return dict(self.quality)

        def generate_image(prompt, candidate_id=None):
            calls.append("image_generation")
            return str(self.image)

        with mock.patch.object(content_strategy, "classify_story", side_effect=classify), \
                mock.patch.object(
                    content_strategy, "engagement_plan",
                    side_effect=lambda strategy: (
                        calls.append("engagement") or list(self.engagement)
                    ),
                ), mock.patch.object(
                    meta_business_suite_caption, "_quality_context",
                    return_value=(dict(self.strategy), ["verified fact"]),
                ), mock.patch.object(
                    meta_business_suite_caption, "select_caption",
                    return_value={
                        "success": True,
                        "caption": "A verified caption with five tags.",
                        "quality": dict(self.quality),
                    },
                ), mock.patch.object(
                    caption_quality, "validate_final_caption",
                    side_effect=validate,
                ), mock.patch.object(
                    generator, "generate_approved_content",
                    side_effect=generate,
                ), mock.patch.object(
                    self.po.image_generator, "generate_image",
                    side_effect=generate_image,
                ):
            result = self.po._content_and_image(self.context)

        self.assertEqual(result["status"], "COMPLETED")
        first = {name: calls.index(name) for name in (
            "strategy", "engagement", "generate", "caption_validation"
        )}
        self.assertLess(first["strategy"], first["engagement"])
        self.assertLess(first["engagement"], first["generate"])
        self.assertLess(first["generate"], first["caption_validation"])
        self.assertIn("image_generation", calls)

        refs = result["output_refs"]
        hashes = result["output_hashes"]
        for key in (
            "strategy", "engagement_plan", "caption_validation",
            "image_generation", "content_path", "image_path",
        ):
            self.assertIn(key, refs, key)
        for key in (
            "strategy", "engagement_plan", "caption_validation",
            "image_generation", "content", "image",
        ):
            self.assertTrue(hashes.get(key), key)
        self.assertEqual(refs["strategy"]["primary_type"], "AI_BREAKTHROUGH")
        self.assertEqual(refs["engagement_plan"], self.engagement)
        self.assertEqual(refs["caption_validation"]["ok"], True)


class PublishPreflightIntegrationTests(unittest.TestCase):
    def setUp(self):
        import production_orchestrator as po

        self.po = po
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        from publishing import meta_business_suite_publisher as publisher

        records_path = self.root / "publishing_records.json"
        records_path.write_text("[]\n", encoding="utf-8")
        records_patch = mock.patch.object(
            publisher, "PUBLISHING_RECORDS_FILE", records_path
        )
        records_patch.start()
        self.addCleanup(records_patch.stop)
        self.shared = self.root / "socialai_cand_a.png"
        Image.new("RGB", (2, 2), "white").save(self.shared)
        self.state = po.OrchestratorState(self.root / "state.json")
        self.state.record_stage(
            "cand_a", "export_media", "COMPLETED",
            output_refs={
                "shared_path": str(self.shared),
                "filename": self.shared.name,
                "dimensions": [2, 2],
                "media_indexing": {"status": "INDEXED"},
            },
            output_hashes={
                "shared_image": hashlib.sha256(self.shared.read_bytes()).hexdigest()
            },
        )
        self.policy = automation_policy.default_policy()
        self.context = {
            "candidate_id": "cand_a",
            "candidate_file": self.root / "captured_posts.json",
            "candidate": {
                "candidate_id": "cand_a",
                "fingerprint": "mbsid1:expected",
                "generated_content_path": str(self.root / "content.txt"),
                "generated_image_path": str(self.root / "private.png"),
            },
            "policy": self.policy,
            "state": self.state,
            "env": {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
            "now": "2026-11-29T12:00:00+00:00",
        }

    def test_fresh_identity_evidence_fingerprint_overrides_content_fingerprint(self):
        from publishing import mbs_identity

        self.context["candidate"] = {
            "candidate_id": "cand_a",
            "fingerprint": "fp:content-fingerprint",
            "fresh_identity_evidence": {
                "fingerprint": "mbsid1:live-identity",
                "screenshot": str(self.root / "identity.png"),
                "hierarchy_xml": "<hierarchy/>",
                "captured_at": 1.0,
            },
            "generated_content_path": str(self.root / "content.txt"),
            "generated_image_path": str(self.root / "private.png"),
        }
        with fake_preflight({"ok": True, "checks": []}):
            built = self.po._build_preflight_context(
                self.context, self.context["candidate"], self.context["candidate_file"]
            )
        self.assertEqual(
            built.expected_fingerprint, mbs_identity.expected_fingerprint()
        )
        self.assertNotEqual(built.expected_fingerprint, "fp:content-fingerprint")

    def test_explicit_context_identity_fingerprint_overrides_content_fingerprint(self):
        self.context["candidate"] = {
            "candidate_id": "cand_a",
            "fingerprint": "fp:content-fingerprint",
            "generated_content_path": str(self.root / "content.txt"),
            "generated_image_path": str(self.root / "private.png"),
        }
        self.context["expected_fingerprint"] = "mbsid1:explicit-context-identity"
        with fake_preflight({"ok": True, "checks": []}):
            built = self.po._build_preflight_context(
                self.context, self.context["candidate"], self.context["candidate_file"]
            )
        self.assertEqual(built.expected_fingerprint, "mbsid1:explicit-context-identity")
        self.assertNotEqual(built.expected_fingerprint, "fp:content-fingerprint")

    def test_invalid_preflight_context_blocks_before_reservation_or_publish(self):
        from publishing import mbs_identity

        validation = {
            "ok": False,
            "error_code": "PREFLIGHT_CONTEXT_INCOMPLETE",
            "checks": [{"gate": "fingerprint", "status": "FAIL"}],
            "summary": "missing fingerprint evidence",
        }
        calls = []
        with fake_preflight(validation, calls), mock.patch(
            "publishing.live_publish_limit.get_reservation"
        ) as get_reservation, mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish_candidate:
            result = self.po._publish(self.context)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "LIVE_PREFLIGHT_CONTEXT_INVALID")
        self.assertEqual(
            result["details"]["error_code"], "PREFLIGHT_CONTEXT_INCOMPLETE"
        )
        self.assertEqual(
            result["details"]["checks"],
            [{"gate": "fingerprint", "status": "FAIL"}],
        )
        self.assertEqual(len(calls), 1)
        validated = calls[0][1]
        self.assertEqual(validated.candidate_id, "cand_a")
        self.assertEqual(
            validated.expected_fingerprint,
            mbs_identity.expected_fingerprint(),
        )
        self.assertNotEqual(
            validated.expected_fingerprint, "mbsid1:expected"
        )
        self.assertEqual(
            validated.authorized_destinations, list(self.policy["destinations"])
        )
        self.assertEqual(validated.candidate_store_path, str(
            self.context["candidate_file"]
        ))
        get_reservation.assert_not_called()
        publish_candidate.assert_not_called()

    def test_valid_preflight_context_proceeds_to_existing_gates(self):
        validation = {
            "ok": True,
            "summary": "OFFLINE_CONTEXT_VALID",
            "checks": [{"gate": "candidate_binding", "status": "PASS"}],
            "candidate_store_sha256": "a" * 64,
            "record": {"candidate_id": "cand_a"},
        }
        calls = []
        with fake_preflight(validation, calls), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ) as get_reservation, mock.patch(
            "publishing.meta_business_suite_publisher.load_publishing_records",
            return_value=[],
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={"status": "COMPLETED"},
        ) as publish_candidate, mock.patch(
            "publishing.meta_business_suite_publisher.build_publication_binding",
            return_value={
                "candidate_claim_sha256": "e" * 64,
                "candidate_store_sha256": "a" * 64,
                "caption_sha256": "b" * 64,
                "content_sha256": "c" * 64,
                "evidence_research_sha256": "d" * 64,
                "authorized_destinations": list(self.policy["destinations"]),
            },
        ), mock.patch(
            "publishing.publication_capability.issue_capability",
            return_value={
                "capability": "opaque-test-capability",
                "capability_id": "cap_test",
                "status": "ISSUED",
                "issued_at": "2026-11-29T12:00:00+00:00",
                "expires_at": "2026-11-29T12:01:00+00:00",
                "logical_day": "2026-11-29",
            },
        ):
            result = self.po._publish(self.context)

        self.assertEqual(result["status"], "COMPLETED")
        get_reservation.assert_called_once()
        publish_candidate.assert_called_once()
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            result["output_refs"]["preflight_validation"]["summary"],
            "OFFLINE_CONTEXT_VALID",
        )
        self.assertEqual(
            result["details"]["preflight_validation"]["status"], "VALID"
        )

    def test_validation_hash_never_becomes_caption_hash_fallback(self):
        missing_content = self.root / "missing-content.txt"
        self.state.record_stage(
            "cand_a", "content_and_image", "COMPLETED",
            output_refs={},
            output_hashes={"caption_validation": "hash-of-validation-object"},
        )
        candidate = {
            "generated_content_path": str(missing_content),
            "generated_image_path": str(self.root / "private.png"),
        }
        with fake_preflight({"ok": True, "checks": []}):
            context = self.po._build_preflight_context(
                self.context, candidate, self.context["candidate_file"]
            )
        self.assertIsNone(context.caption_sha256)
        self.assertNotEqual(context.caption_sha256, "hash-of-validation-object")

    def test_absent_artifact_paths_do_not_crash_context_builder(self):
        context = {
            "candidate_id": "cand_a",
            "policy": self.policy,
            "state": self.state,
        }
        with fake_preflight({"ok": True, "checks": []}):
            built = self.po._build_preflight_context(context, {}, None)
        self.assertIsNone(built.content_path)
        self.assertIsNone(built.image_path)
        self.assertIsNone(built.caption_sha256)


class VerifyPublicationReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.context = {
            "candidate_id": "cand_a",
            "policy": {"schema_version": 1},
            "now": "2026-11-29T12:00:00+00:00",
        }

    def _patch_reconciliation(self):
        return (
            mock.patch(
                "publishing.publish_reconciliation.latest_for_candidate",
                return_value=reconciled_record(),
            ),
            mock.patch(
                "publishing.publish_reconciliation.reconciliation_path_for",
                return_value=Path(self.temp.name) / "reconciliation.json",
            ),
        )

    def test_release_is_called_after_successful_independent_verification(self):
        import production_orchestrator as po
        from publishing import live_publish_limit
        from publishing.meta_business_suite_publisher import (
            PUBLISHING_RECORDS_FILE,
        )

        release = {
            "released": True,
            "error_code": None,
            "event": live_publish_limit.LIFECYCLE_EVENT_RELEASED,
            "checks": [{"gate": "history_archived", "status": "PASS"}],
        }
        patch_a, patch_b = self._patch_reconciliation()
        with patch_a, patch_b, mock.patch.object(
            live_publish_limit, "release_reconciled_reservation",
            create=True, return_value=release,
        ) as release_call, mock.patch.object(
            live_publish_limit, "reconcile_reservation", create=True
        ) as reconcile_call:
            result = po._verify_publication(self.context)

        self.assertEqual(result["status"], "COMPLETED")
        release_call.assert_called_once()
        args, kwargs = release_call.call_args
        self.assertEqual(args, ("cand_a",))
        self.assertEqual(kwargs["records_file"], PUBLISHING_RECORDS_FILE)
        self.assertEqual(kwargs["reconciliation_id"], "recon_abc")
        self.assertEqual(kwargs["expected_fingerprint"], "mbsid1:authorized-identity")
        self.assertEqual(kwargs["policy"], self.context["policy"])
        self.assertEqual(kwargs["now"], self.context["now"])
        reconcile_call.assert_not_called()
        self.assertEqual(
            result["output_refs"]["reservation_release"]["released"], True
        )
        self.assertEqual(
            result["details"]["reservation_release"]["checks"], release["checks"]
        )

    def test_failed_release_proof_blocks_instead_of_marking_success(self):
        import production_orchestrator as po
        from publishing import live_publish_limit

        release = {
            "released": False,
            "error_code": "RELEASE_PROOF_FAILED",
            "checks": [{"gate": "history_archived", "status": "FAIL"}],
        }
        patch_a, patch_b = self._patch_reconciliation()
        with patch_a, patch_b, mock.patch.object(
            live_publish_limit, "release_reconciled_reservation",
            create=True, return_value=release,
        ):
            result = po._verify_publication(self.context)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "RESERVATION_RELEASE_FAILED")
        self.assertEqual(
            result["details"]["error_code"], "RELEASE_PROOF_FAILED"
        )
        self.assertEqual(
            result["details"]["checks"], release["checks"]
        )
        self.assertNotEqual(result["status"], "COMPLETED")


class SchedulerGateReportingTests(unittest.TestCase):
    def test_blocked_scheduled_cycle_reports_reservation_without_activation(self):
        import production_orchestrator as po
        from publishing import live_publish_limit

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        policy_path = root / "policy.json"
        automation_policy.create_default_policy(policy_path)
        scheduler_path = root / "scheduler.json"
        env = dict(os.environ)
        env.update({
            "SOCIALAI_SCHEDULE_STATE_PATH": str(scheduler_path),
            "SOCIALAI_SCHEDULE_TZ": "UTC",
            "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
            "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
        })
        reservation = {
            "candidate_id": "cand_a",
            "status": "COMPLETED",
            "release_status": "RELEASED_FROM_ACTIVE_SLOT",
        }
        with mock.patch(
            "publishing.publish_reconciliation.latest", return_value=None
        ), mock.patch(
            "publishing.publish_reconciliation.scheduler_activation_gate",
            return_value={
                "allowed": False,
                "error_code": "RECONCILIATION_NOT_VERIFIED",
                "gates": [{"gate": "reconciliation_verified", "status": "FAIL"}],
            },
        ), mock.patch.object(
            live_publish_limit, "get_reservation", return_value=reservation
        ), mock.patch.object(po, "run_cycle") as run_cycle:
            outcome = po.run_scheduled_cycle(
                day="2026-11-29", now="2026-11-29T12:00:00+00:00",
                env=env, policy_path=policy_path,
            )

        self.assertFalse(outcome["claimed"])
        self.assertEqual(outcome["error_code"], "RECONCILIATION_NOT_VERIFIED")
        self.assertIs(outcome["scheduler_activated"], False)
        self.assertIn("not", outcome["note"].lower())
        self.assertEqual(
            outcome["reservation"]["reservation"]["candidate_id"], "cand_a"
        )
        self.assertTrue(any(
            gate.get("gate") == "reservation_release_status"
            and gate.get("status") == "PASS"
            for gate in outcome["gates"]
        ))
        run_cycle.assert_not_called()
        self.assertFalse(scheduler_path.exists())

    def test_no_active_reservation_with_release_event_reports_released(self):
        import production_orchestrator as po
        from publishing import live_publish_limit

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        policy_path = root / "policy.json"
        automation_policy.create_default_policy(policy_path)
        scheduler_path = root / "scheduler.json"
        lifecycle_path = root / "live_publish_lifecycle.json"
        released = live_publish_limit.LIFECYCLE_EVENT_RELEASED
        lifecycle_path.write_text(json.dumps({
            "event_type": released,
            "lifecycle_event_id": "event-123",
            "candidate_id": "cand_a",
            "reconciliation_id": "recon_abc",
            "released_at": "2026-11-28T12:00:00+00:00",
        }) + "\n", encoding="utf-8")
        env = dict(os.environ)
        env.update({
            "SOCIALAI_SCHEDULE_STATE_PATH": str(scheduler_path),
            "SOCIALAI_SCHEDULE_TZ": "UTC",
            "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
            "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
        })
        with mock.patch(
            "publishing.publish_reconciliation.latest",
            return_value={"candidate_id": "cand_a"},
        ), mock.patch(
            "publishing.publish_reconciliation.scheduler_activation_gate",
            return_value={
                "allowed": False,
                "error_code": "RECONCILIATION_NOT_VERIFIED",
                "gates": [],
            },
        ), mock.patch.object(
            live_publish_limit, "get_reservation", return_value=None
        ), mock.patch.object(
            live_publish_limit, "lifecycle_path_for", return_value=lifecycle_path
        ), mock.patch.object(po, "run_cycle"):
            outcome = po.run_scheduled_cycle(
                day="2026-11-29", now="2026-11-29T12:00:00+00:00",
                env=env, policy_path=policy_path,
            )

        self.assertEqual(
            outcome["reservation"]["status"], "NO_ACTIVE_RESERVATION_RELEASED"
        )
        self.assertEqual(outcome["reservation"]["release_status"], released)
        self.assertTrue(any(
            gate.get("gate") == "reservation_release_status"
            and gate.get("status") == "PASS"
            for gate in outcome["gates"]
        ))
        self.assertFalse(scheduler_path.exists())


class StageContractSmokeTests(unittest.TestCase):
    def test_stage_names_and_resume_behaviour_are_preserved(self):
        import production_orchestrator as po

        self.assertEqual(
            po.CANDIDATE_STAGES,
            (
                "ai_review", "research", "evidence", "content_and_image",
                "export_media", "publish", "verify",
            ),
        )
        self.assertEqual(po.STAGE_ORDER, ("discover_capture",) + po.CANDIDATE_STAGES)

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        policy_path = root / "policy.json"
        automation_policy.create_default_policy(policy_path)
        store = root / "captured_posts.json"
        store.write_text(json.dumps([{"candidate_id": "cand_a"}]), encoding="utf-8")
        calls = []

        def runner(ctx):
            calls.append((ctx["candidate_id"], ctx.get("stage_name")))
            return {"status": "COMPLETED"}

        runners = {name: runner for name in po.STAGE_ORDER}
        kwargs = dict(
            policy_path=policy_path,
            state_path=root / "state.json",
            candidate_file=store,
            candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        first = po.run_cycle(**kwargs)
        self.assertEqual(first["status"], "COMPLETED")
        # Publishing is disabled for this isolated run, so the publish and
        # verify runners are intentionally not invoked; the remaining six
        # stages (discovery + five candidate stages) must run exactly once.
        self.assertEqual(first["publish_stage"], "SKIPPED_DRY_RUN")
        self.assertEqual(len(calls), len(po.STAGE_ORDER) - 2)
        calls.clear()
        second = po.run_cycle(**kwargs)
        self.assertEqual(second["status"], "COMPLETED")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
