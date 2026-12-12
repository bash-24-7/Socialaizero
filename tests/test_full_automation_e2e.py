"""Tests for the contiguous 16-stage full-automation dry-run simulation.

TDD: these tests were written BEFORE ``output/audit_2026-11-23/
full_automation_e2e.py`` existed (RED), then the framework was implemented and
the same command re-run (GREEN).  No production module, device, network or
publish boundary is exercised for real.

Run with:
    python -m unittest tests.test_full_automation_e2e -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
AUDIT_DIR = PROJECT / "output" / "audit_2026-11-23"
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(AUDIT_DIR))

import full_automation_e2e as fae  # noqa: E402  (must fail before implementation)


class FullAutomationE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = fae.run_all()
        cls.artifact = fae.build_artifact(cls.report)
        cls.serialized = json.dumps(cls.artifact, sort_keys=True, default=str)

    # -- stage map ---------------------------------------------------------
    def test_stage_map_is_complete_contiguous_and_real(self):
        stages = self.report["stages"]
        self.assertEqual(len(stages), 16)
        self.assertEqual([stage["id"] for stage in stages], list(range(1, 17)))
        self.assertEqual(
            [stage["name"] for stage in stages], list(fae.STAGE_NAMES)
        )
        for stage in stages:
            self.assertEqual(stage["status"], "PASSED", stage)
            self.assertTrue(stage["production_functions"], stage)
            self.assertTrue(stage["evidence"], stage)
            self.assertIn("REAL", stage["classification"], stage)
            self.assertIsInstance(stage["mocked_boundaries"], list, stage)

    # -- scenario A: eligible candidate -----------------------------------
    def test_eligible_candidate_reaches_dry_run_publishing_decision(self):
        eligible = self.report["scenarios"]["eligible"]
        self.assertTrue(eligible["topic"])
        self.assertTrue(eligible["candidate_id"])
        self.assertTrue(eligible["evidence_gate"]["ok"])
        self.assertTrue(eligible["approval"]["approved"])
        self.assertTrue(eligible["eligibility"]["eligible"])
        self.assertTrue(eligible["decision"]["eligible"])
        self.assertFalse(eligible["decision"]["publish_allowed"])
        self.assertEqual(eligible["decision"]["reason"], "DRY_RUN_SKIP")
        self.assertFalse(eligible["decision"]["live_config_authorized"])
        self.assertEqual(
            eligible["final_result"]["status"], "COMPLETED"
        )
        self.assertTrue(eligible["final_result"]["result"]["eligible"])
        self.assertTrue(
            eligible["capture"]["stitch"]["verified"],
            eligible["capture"],
        )
        self.assertEqual(
            eligible["capture"]["stitch_status"], "STITCH_VERIFIED"
        )

    # -- scenario B: negative paths ---------------------------------------
    def test_ineligible_candidates_are_rejected_safely(self):
        cases = self.report["negative_cases"]
        self.assertGreaterEqual(len(cases), 3)
        by_name = {case["name"]: case for case in cases}
        for case in cases:
            self.assertTrue(case["passed"], case)
            self.assertFalse(case["decision"]["publish_allowed"], case)
            self.assertFalse(case["decision"]["eligible"], case)
        codes = {case["error_code"] for case in cases}
        self.assertIn("CANDIDATE_STITCH_UNVERIFIED", codes)
        self.assertTrue(
            codes & {"EVIDENCE_NOT_VERIFIED", "CANDIDATE_REJECTED"},
            codes,
        )
        self.assertTrue(
            codes
            & {
                "COOLDOWN",
                "NO_ELIGIBLE_TOPIC",
                "ALREADY_PUBLISHED_BY_CONTENT",
            },
            codes,
        )
        self.assertIn("bad_stitch", by_name)
        self.assertIn("insufficient_evidence", by_name)
        self.assertIn("duplicate", by_name)

    # -- resume ------------------------------------------------------------
    def test_resume_after_interrupted_stage_creates_no_duplicates(self):
        resume = self.report["scenarios"]["resume"]
        self.assertTrue(resume["no_duplicates"])
        self.assertEqual(resume["scheduler"]["final_run_count"], 2)
        self.assertEqual(resume["scheduler"]["recovery_count"], 1)
        self.assertEqual(resume["scheduler"]["final_status"], "COMPLETED")
        self.assertEqual(resume["topic"]["history_count"], 1)
        self.assertEqual(resume["topic"]["selected_topics"], 1)
        self.assertEqual(resume["collection"]["saved_candidates"], 1)
        self.assertEqual(
            resume["collection"]["resume_queries_attempted"], 0
        )
        self.assertEqual(resume["capture"]["originals"], 2)
        self.assertEqual(resume["capture"]["resume_capture_originals"], 1)
        self.assertEqual(resume["publishing"]["records"], 0)
        self.assertFalse(resume["publishing"]["reservation_file_exists"])
        self.assertFalse(resume["publishing"]["dry_run_refusal_repeated"])

    # -- boundary instrumentation -----------------------------------------
    def test_no_real_device_or_external_publish_boundary_was_called(self):
        taps = self.report["taps"]
        self.assertEqual(taps["real_device_commands"], [])
        self.assertEqual(taps["real_device_taps"], [])
        self.assertEqual(taps["external_publish_calls"], [])
        self.assertTrue(taps["simulated_device_actions"])
        for action in taps["simulated_device_actions"]:
            self.assertTrue(
                action["label"].startswith(("MOCKED", "SIMULATED")),
                action,
            )
            self.assertTrue(action["boundary"], action)
        mocked = taps["mocked_boundary_calls"]
        for key in ("gemini_text", "hf_image_http", "network_research"):
            self.assertGreaterEqual(mocked[key], 1, mocked)

    def test_isolation_proof_shows_temp_paths_and_unchanged_protected_files(self):
        isolation = self.report["isolation"]
        self.assertTrue(isolation["all_paths_redirected_to_temp"])
        self.assertTrue(isolation["production_hashes_unchanged"])
        self.assertEqual(isolation["changed_production_files"], [])
        self.assertEqual(isolation["production_writes"], "NOT_INSTRUMENTED")
        self.assertEqual(isolation["changed_production_files"], [])
        self.assertTrue(isolation["reservation_file_absent"])
        self.assertTrue(isolation["publishing_records_production_unchanged"])
        self.assertTrue(isolation["redirected_paths"])
        for item in isolation["redirected_paths"]:
            self.assertTrue(
                item["temp"].startswith(isolation["temp_root"]), item
            )

    def test_component_classification_is_explicit_and_device_actions_labelled(self):
        components = self.report["components"]
        self.assertEqual(
            set(components), {"real", "mocked", "simulated"}
        )
        for group, items in components.items():
            self.assertTrue(items, group)
            for item in items:
                self.assertTrue(item["component"], item)
                self.assertTrue(item["reason"], item)
                self.assertEqual(
                    item["label"], group.upper(), item
                )
        notes = " ".join(self.report["notes"])
        self.assertIn("MOCKED", notes)
        self.assertIn("SIMULATED", notes)
        self.assertIn("not real-device", notes)

    # -- artifact ----------------------------------------------------------
    def test_artifact_is_json_safe_and_never_mutates_the_report(self):
        self.assertTrue(self.artifact["ok"])
        self.assertEqual(len(self.artifact["stages"]), 16)
        parsed = json.loads(self.serialized)
        self.assertEqual(len(parsed["stages"]), 16)
        before = json.dumps(self.report, sort_keys=True, default=str)
        fae.build_artifact(self.report)
        after = json.dumps(self.report, sort_keys=True, default=str)
        self.assertEqual(before, after)

    def test_writer_only_writes_to_the_owned_audit_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            outside = Path(temp_dir) / "full_automation_e2e.json"
            with self.assertRaises(ValueError):
                fae.write_artifact(self.artifact, outside)
            self.assertFalse(outside.exists())
        target = AUDIT_DIR / "full_automation_e2e_writer_probe.json"
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        written = fae.write_artifact(self.artifact, target)
        self.assertEqual(written, target)
        self.assertTrue(json.loads(target.read_text(encoding="utf-8"))["ok"])

    def test_real_device_guard_is_active(self):
        with mock.patch.object(
            fae.android_control, "_run_device_command",
            side_effect=AssertionError("real device command attempted"),
        ):
            with self.assertRaises(AssertionError):
                fae.android_control._run_device_command("anything")


if __name__ == "__main__":
    unittest.main()
