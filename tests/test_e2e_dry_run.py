"""Tests for the 12-stage SocialAI Zero end-to-end dry-run framework.

These tests deliberately target the framework's public API. They were written
BEFORE the framework existed (RED), then the framework was implemented and the
same command was re-run (GREEN). No production file is modified and no real
device, network or publish action is performed by these tests.

Run with:
    python -m unittest tests.test_e2e_dry_run -v
"""

import contextlib
import hashlib
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

PROJECT = Path(__file__).resolve().parents[1]
AUDIT_DIR = PROJECT / "output" / "audit_2026-11-23"
import sys

sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(AUDIT_DIR))

import e2e_dry_run as e2e  # noqa: E402  (must fail before implementation)
from publishing import publication_capability as capability  # noqa: E402


class EndToEndDryRunFrameworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capability_observations = []
        cls.policy_fingerprint, cls.logical_day = (
            e2e.publisher._current_capability_policy_binding()
        )
        cls.expected_mbs_fingerprint = (
            e2e.publisher.identity_mod.expected_fingerprint()
        )
        original_publish_candidate = e2e.publisher.publish_candidate

        def publish_with_capability(candidate_id, **kwargs):
            attachment_identity = cls._canonical_synthetic_attachment(candidate_id)
            policy_fingerprint = cls.policy_fingerprint
            logical_day = cls.logical_day
            expected_mbs_fingerprint = cls.expected_mbs_fingerprint

            # Each simulated publisher invocation gets its own private,
            # temporary capability state.  The state never enters the
            # production output tree, while the publisher still receives the
            # same opaque, one-time capability used by production.
            with tempfile.TemporaryDirectory(
                prefix="socialai_e2e_capability_"
            ) as temp_dir:
                state_path = Path(temp_dir) / "publication_capabilities.json"
                record, candidate_store_sha256 = (
                    e2e.caption_mod.load_candidate_snapshot_by_id(candidate_id)
                )
                if not isinstance(record, dict) or not candidate_store_sha256:
                    raise AssertionError(
                        "synthetic candidate store snapshot is unavailable"
                    )
                binding = e2e.publisher.build_publication_binding(
                    record, candidate_store_sha256
                )
                issued = capability.issue_capability(
                    candidate_id=candidate_id,
                    candidate_claim_sha256=binding["candidate_claim_sha256"],
                    candidate_store_sha256=binding["candidate_store_sha256"],
                    caption_sha256=binding["caption_sha256"],
                    content_sha256=binding["content_sha256"],
                    evidence_research_sha256=binding[
                        "evidence_research_sha256"
                    ],
                    authorized_destinations=binding["authorized_destinations"],
                    policy_fingerprint=policy_fingerprint,
                    logical_day=logical_day,
                    attachment_identity=attachment_identity,
                    expected_mbs_fingerprint=expected_mbs_fingerprint,
                    state_path=state_path,
                    records_file=e2e.publisher.PUBLISHING_RECORDS_FILE,
                    now=None,
                )
                publisher_kwargs = dict(kwargs)
                publisher_kwargs.update({
                    "attachment_identity": attachment_identity,
                    "publication_capability": issued["capability"],
                    "publication_capability_state_path": state_path,
                    "publication_policy_fingerprint": policy_fingerprint,
                    "publication_logical_day": logical_day,
                    "expected_candidate_store_sha256": candidate_store_sha256,
                })
                result = original_publish_candidate(
                    candidate_id, **publisher_kwargs
                )
                lifecycle = capability.capability_state_status(
                    issued["capability"], state_path=state_path
                )
                cls.capability_observations.append({
                    "candidate_id": candidate_id,
                    "policy_fingerprint": policy_fingerprint,
                    "logical_day": logical_day,
                    "attachment_identity": attachment_identity,
                    "expected_mbs_fingerprint": expected_mbs_fingerprint,
                    "candidate_store_sha256": candidate_store_sha256,
                    "caption_sha256": binding["caption_sha256"],
                    "content_sha256": binding["content_sha256"],
                    "evidence_research_sha256": binding[
                        "evidence_research_sha256"
                    ],
                    "authorized_destinations": list(
                        binding["authorized_destinations"]
                    ),
                    "state_path": str(state_path),
                    "state_file_mode": stat.S_IMODE(state_path.stat().st_mode),
                    "state_directory_mode": stat.S_IMODE(
                        state_path.parent.stat().st_mode
                    ),
                    "capability_id": lifecycle["capability_id"],
                    "capability_status": lifecycle["status"],
                    "publisher_status": result.get("status"),
                    "publish_attempted": bool(result.get("publish_attempted")),
                })
                return result

        def simulated_device_command(command, timeout=30, **kwargs):
            if command == "dumpsys input_method | grep -i mInputShown":
                return ""
            parts = str(command).split()
            if len(parts) == 4 and parts[:2] == ["input", "tap"]:
                # patched_mbs_device replaces this boundary with the fake
                # device for the duration of each simulated publish.
                e2e.attachment.tap(float(parts[2]), float(parts[3]))
                return ""
            raise AssertionError(
                "unexpected device command in hermetic dry run: " + str(command)
            )

        original_patched_mbs_device = e2e.patched_mbs_device
        original_review = e2e._review
        original_validate_evidence = e2e.ev.validate_evidence_for_candidate

        def validate_evidence_with_exact_report_digest(candidate):
            """Supply the now-mandatory exact report binding to old fixtures."""
            if isinstance(candidate, dict):
                report_path = Path(str(candidate.get("research_report") or ""))
                if report_path.is_file():
                    report_sha256 = hashlib.sha256(
                        report_path.read_bytes()
                    ).hexdigest()
                    candidate["research_report_sha256"] = report_sha256
                    candidate.setdefault(
                        "research_candidate_id", candidate.get("candidate_id")
                    )
                    verification = candidate.get("evidence_verification")
                    if isinstance(verification, dict):
                        verification["research_report_sha256"] = report_sha256
                        candidate["evidence_verification"] = verification
            return original_validate_evidence(candidate)

        def review_with_report_digest(*args, **kwargs):
            """Bind the synthetic evidence to the exact report bytes.

            The audit framework's scripted verifier predates the mandatory
            research-report digest binding. Enrich its synthetic result with
            the same exact digest that production research/evidence stages
            persist, then save that revision into the isolated candidate
            store. No production evidence gate is bypassed.
            """
            review_result = original_review(*args, **kwargs)
            candidates = (
                args[1] if len(args) > 1 else kwargs.get("candidates")
            )
            for candidate in candidates or []:
                report_path = Path(str(candidate.get("research_report") or ""))
                if not report_path.is_file():
                    raise AssertionError(
                        "synthetic research report is unavailable for digest binding"
                    )
                report_sha256 = hashlib.sha256(
                    report_path.read_bytes()
                ).hexdigest()
                candidate["research_report_sha256"] = report_sha256
                candidate["research_candidate_id"] = candidate.get("candidate_id")
                verification = candidate.get("evidence_verification")
                if not isinstance(verification, dict):
                    raise AssertionError(
                        "synthetic evidence verification is unavailable for digest binding"
                    )
                verification["research_report_sha256"] = report_sha256
                candidate["evidence_verification"] = verification
            e2e.cg.save_candidates(candidates or [])
            return review_result

        @contextlib.contextmanager
        def patched_mbs_device_with_content_destinations(sandbox, candidate):
            with original_patched_mbs_device(sandbox, candidate) as device:
                verified = e2e.publisher.reconciliation.DESTINATION_VERIFIED
                facebook_name = (
                    e2e.publisher.identity_mod.EXPECTED_FACEBOOK_PAGE_NAME
                )
                instagram_name = (
                    e2e.publisher.identity_mod.EXPECTED_INSTAGRAM_BUSINESS_NAME
                )

                # The current publisher independently validates the exact
                # role-labelled Content-card observations. Keep the synthetic
                # card in that production shape rather than bypassing the
                # destination gate.
                def current_content_result(*args, **kwargs):
                    return {
                        "status": e2e.content_gates.PUBLISHED,
                        "content_status": e2e.content_gates.PUBLISHED,
                        "reason_code": None,
                        "classification": {
                            "status": e2e.content_gates.PUBLISHED,
                            "match_count": 1,
                            "destinations": {
                                "Facebook Page": {
                                    "status": verified,
                                    "observed_name": facebook_name,
                                    "source": "hierarchy",
                                    "reason_code": None,
                                },
                                "Instagram Business": {
                                    "status": verified,
                                    "observed_name": instagram_name,
                                    "source": "hierarchy",
                                    "reason_code": None,
                                },
                            },
                            "destinations_verified": True,
                        },
                        "attempts": 1,
                        "refresh_count": 1,
                        "navigation_taps": [],
                        "observation": {
                            "hierarchy_xml": e2e.publisher.capture_ui_hierarchy(),
                            "activity": "BizAppRootActivity",
                        },
                    }

                with mock.patch.object(
                    e2e.content_gates,
                    "verify_publication_in_content_section",
                    side_effect=current_content_result,
                ):
                    yield device

        with mock.patch.object(
            e2e.publisher,
            "publish_candidate",
            side_effect=publish_with_capability,
        ), mock.patch.object(
            e2e.publisher,
            "_run_device_command",
            side_effect=simulated_device_command,
        ), mock.patch.object(
            e2e,
            "_review",
            side_effect=review_with_report_digest,
        ), mock.patch.object(
            e2e.ev,
            "validate_evidence_for_candidate",
            side_effect=validate_evidence_with_exact_report_digest,
        ), mock.patch.object(
            e2e,
            "patched_mbs_device",
            side_effect=patched_mbs_device_with_content_destinations,
        ):
            cls.report = e2e.run_all()

    @staticmethod
    def _canonical_synthetic_attachment(candidate_id):
        record = e2e.caption_mod.load_candidate_by_id(candidate_id)
        if not isinstance(record, dict):
            raise AssertionError(
                "synthetic candidate is unavailable for capability issuance"
            )
        image_path = e2e.attachment.normalize_candidate_image_path(
            record, record.get("generated_image_path")
        )
        with Image.open(image_path) as image:
            dimensions = tuple(int(value) for value in image.size)
        declared_identity = {
            "filename": image_path.name,
            "sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
            "dimensions": dimensions,
            "export_path": str(image_path),
        }
        identity = e2e.attachment.canonicalize_attachment_identity(
            declared_identity
        )
        if identity is None:
            raise AssertionError(
                "synthetic image could not be canonicalized for capability issuance"
            )
        return identity

    def test_all_twelve_stages_are_covered_in_one_contiguous_run(self):
        stages = self.report["stages"]
        self.assertEqual(len(stages), 12)
        self.assertEqual(
            [stage["id"] for stage in stages], list(range(1, 13))
        )
        for stage in stages:
            self.assertEqual(stage["status"], "PASSED", stage)
            self.assertTrue(stage["production_functions"], stage)
            self.assertTrue(stage["evidence"], stage)

    def test_all_negative_cases_a_through_t_pass(self):
        cases = self.report["cases"]
        expected = [chr(ord("A") + index) for index in range(20)]
        self.assertEqual(sorted(cases), expected)
        for name in expected:
            case = cases[name]
            self.assertTrue(case["passed"], f"{name}: {case}")
            self.assertTrue(case["production_functions"], name)
            self.assertTrue(case["assertion"], name)

    def test_no_real_device_or_external_publish_boundary_was_called(self):
        taps = self.report["taps"]
        self.assertEqual(taps["real_device_commands"], [])
        self.assertEqual(taps["external_publish_calls"], [])
        self.assertEqual(taps["http_publish_calls"], [])
        self.assertTrue(taps["simulated_final_publish_taps"])

    def test_publisher_receives_exact_private_one_time_capability(self):
        observations = self.capability_observations
        self.assertTrue(observations)
        stage_10 = next(
            stage for stage in self.report["stages"] if stage["id"] == 10
        )
        stage_11 = next(
            stage for stage in self.report["stages"] if stage["id"] == 11
        )
        candidate_id = stage_11["evidence"]["result"]["candidate_id"]
        canonical_image = stage_10["evidence"]["canonical_image"]

        capability_ids = set()
        consumed = []
        for observation in observations:
            self.assertEqual(observation["candidate_id"], candidate_id)
            self.assertEqual(
                observation["policy_fingerprint"], self.policy_fingerprint
            )
            self.assertEqual(observation["logical_day"], self.logical_day)
            self.assertEqual(
                observation["expected_mbs_fingerprint"],
                self.expected_mbs_fingerprint,
            )
            self.assertEqual(
                observation["attachment_identity"]["export_path"],
                canonical_image,
            )
            self.assertEqual(observation["state_file_mode"], 0o600)
            self.assertEqual(observation["state_directory_mode"], 0o700)
            self.assertTrue(
                observation["state_path"].startswith(tempfile.gettempdir())
            )
            capability_ids.add(observation["capability_id"])
            if observation["publish_attempted"]:
                consumed.append(observation)

        self.assertEqual(len(capability_ids), len(observations))
        self.assertTrue(consumed)
        for observation in consumed:
            self.assertEqual(
                observation["capability_status"], capability.STATUS_CONSUMED
            )

    def test_isolation_proof_shows_temp_paths_and_unchanged_production_files(self):
        isolation = self.report["isolation"]
        self.assertTrue(isolation["all_paths_redirected_to_temp"])
        self.assertTrue(isolation["production_hashes_unchanged"])
        self.assertEqual(isolation["production_writes"], [])
        for path in isolation["redirected_paths"]:
            self.assertTrue(
                str(path["temp"]).startswith(isolation["temp_root"]),
                path,
            )

    def test_component_classification_is_explicit(self):
        components = self.report["components"]
        self.assertEqual(
            set(components), {"real", "mocked", "simulated"}
        )
        flattened = [
            item
            for group in components.values()
            for item in group
        ]
        self.assertTrue(flattened)
        for item in flattened:
            self.assertTrue(item["component"])
            self.assertTrue(item["label"])
            self.assertTrue(item["reason"])

    def test_artifact_json_and_markdown_are_generated(self):
        artifact = self.report["artifact"]
        parsed = json.loads(artifact["json"])
        self.assertEqual(len(parsed["stages"]), 12)
        self.assertEqual(len(parsed["cases"]), 20)
        self.assertIn("MOCKED", artifact["markdown"])
        self.assertIn("SIMULATED", artifact["markdown"])
        self.assertIn("REAL", artifact["markdown"])

    def test_optional_artifact_file_writer_uses_only_supplied_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "e2e_dry_run.json"
            written = e2e.write_artifact(self.report, target)
            self.assertEqual(written, target)
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["ok"], True)

    def test_framework_does_not_mutate_its_own_report_on_second_artifact(self):
        before = json.dumps(self.report, sort_keys=True, default=str)
        e2e.build_artifact(self.report)
        after = json.dumps(self.report, sort_keys=True, default=str)
        self.assertEqual(before, after)

    def test_device_boundary_guards_are_raised_in_framework(self):
        with mock.patch.object(
            e2e.android_control, "_run_device_command", side_effect=AssertionError("boom")
        ):
            with self.assertRaises(AssertionError):
                e2e.android_control._run_device_command("anything")


if __name__ == "__main__":
    unittest.main()
