"""Offline schema and independent Codespaces creative-direction tests."""
import copy
import json
import unittest

from tests.remote_production_fixture import analysis, manifest
from video.remote.creative_director import CodespacesCreativeDirector, CreativeDirectionError
from video.remote.production_schema import validate_production_manifest


class RemoteCreativeDirectionTests(unittest.TestCase):
    def setUp(self):
        self.job = {
            "job_id": "job_test", "candidate_id": "cand_test",
            "evidence_package": {"verified_claims": [{"claim_id": "claim-1", "statement": "Supported"}]},
            "initial_brief": {"concept": "Measured explanation"},
            "phone_content": {"caption": "Caption"},
            "production_settings": {"duration_seconds": 35},
        }

    def test_detailed_manifest_is_valid(self):
        evidence = self.job["evidence_package"]
        self.assertEqual(validate_production_manifest(manifest(), evidence), [])

    def test_scene_defects_are_explicit(self):
        evidence = self.job["evidence_package"]
        invalid = manifest()
        invalid["video"]["scenes"][1]["start_seconds"] = 11
        invalid["video"]["scenes"][1]["purpose"] = invalid["video"]["scenes"][0]["purpose"]
        invalid["video"]["scenes"][0]["evidence_claim_ids"] = ["unsupported"]
        violations = validate_production_manifest(invalid, evidence)
        self.assertIn("scene_continuity:scene-02", violations)
        self.assertIn("scene_repeated_purpose:scene-02", violations)
        self.assertIn("scene_unknown_claim:scene-01:unsupported", violations)

    def test_generated_code_is_rejected(self):
        invalid = manifest()
        invalid["video"]["scenes"][0]["javascript"] = "while(true){}"
        self.assertIn("generated_code_forbidden:javascript", validate_production_manifest(invalid))

    def test_codespaces_director_runs_analysis_then_detailed_manifest(self):
        calls = []

        def fake(prompt, **kwargs):
            calls.append(json.loads(prompt))
            return {"json": analysis() if len(calls) == 1 else manifest()}

        director = CodespacesCreativeDirector(call_json=fake)
        _, result = director.create_manifest(self.job)
        self.assertEqual(result["job_id"], "job_test")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["stage"], "production_analysis")
        self.assertEqual(calls[1]["stage"], "detailed_production")

    def test_invalid_manifest_gets_bounded_repairs(self):
        invalid = manifest()
        invalid["video"]["scenes"] = []
        responses = iter([analysis(), invalid, invalid, manifest()])
        director = CodespacesCreativeDirector(call_json=lambda *args, **kwargs: {"json": next(responses)})
        _, result = director.create_manifest(self.job)
        self.assertEqual(len(result["video"]["scenes"]), 3)

    def test_identity_mismatch_fails_after_repairs(self):
        invalid = manifest()
        invalid["candidate_id"] = "other"
        responses = iter([analysis()] + [invalid] * 3)
        director = CodespacesCreativeDirector(call_json=lambda *args, **kwargs: {"json": next(responses)})
        with self.assertRaises(CreativeDirectionError):
            director.create_manifest(self.job)


if __name__ == "__main__":
    unittest.main()
