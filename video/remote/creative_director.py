"""Independent Codespaces-side Kimi analysis and detailed creative direction."""
from __future__ import annotations

import json
import os
from pathlib import Path

from video.kimi_client import ask_kimi_json
from video.remote.production_schema import ProductionManifestError, assert_valid_production_manifest

PROMPT_FILE = Path(__file__).resolve().parents[2] / "ai" / "codespaces_production_prompt.txt"
ANALYSIS_FIELDS = {
    "story_complexity", "visual_storytelling_method", "required_footage",
    "required_graphics", "technical_concepts", "visual_sequence",
    "production_engines", "audio_requirements", "timing_and_pacing",
}


class CreativeDirectionError(RuntimeError):
    pass


class CodespacesCreativeDirector:
    def __init__(self, *, environ=None, call_json=None, max_repairs=2):
        self.environ = dict(os.environ if environ is None else environ)
        self.model = self.environ.get("KIMI_MODEL", "kimi-k3.1-pro")
        self.call_json = call_json or ask_kimi_json
        self.max_repairs = max_repairs
        self.calls = 0
        self.total_tokens = 0
        self.instructions = PROMPT_FILE.read_text(encoding="utf-8")

    def _call(self, stage, payload, validate):
        prompt = json.dumps({"stage": stage, **payload}, ensure_ascii=False)
        violations = []
        for _ in range(self.max_repairs + 1):
            result = self.call_json(
                prompt, system_instruction=self.instructions,
                environ=self.environ, max_tokens=8000,
            )
            value = result.get("json") if isinstance(result, dict) else None
            self.calls += 1
            usage = result.get("usage", {}) if isinstance(result, dict) else {}
            self.total_tokens += int(usage.get("total_tokens") or 0)
            try:
                if not isinstance(value, dict):
                    raise CreativeDirectionError("response_not_json_object")
                validate(value)
                return value
            except (CreativeDirectionError, ProductionManifestError) as error:
                violations = getattr(error, "violations", None) or [str(error)]
            prompt = json.dumps({
                "stage": stage + "_repair", "original_input": payload,
                "invalid_response": value, "violations_to_fix": violations,
                "instruction": "Return one complete corrected strict JSON object without code.",
            }, ensure_ascii=False)
        raise CreativeDirectionError(f"{stage}_invalid:{','.join(violations)}")

    def analyse(self, job):
        payload = {
            "candidate_id": job["candidate_id"],
            "verified_evidence": job["evidence_package"],
            "phone_initial_brief": job["initial_brief"],
            "production_settings": job["production_settings"],
        }
        return self._call("production_analysis", payload, self._validate_analysis)

    @staticmethod
    def _validate_analysis(value):
        if set(value) != ANALYSIS_FIELDS:
            raise CreativeDirectionError("analysis_fields")
        for field in ("story_complexity", "visual_storytelling_method", "timing_and_pacing"):
            if not isinstance(value[field], str) or not value[field].strip():
                raise CreativeDirectionError(f"analysis_{field}")
        for field in ANALYSIS_FIELDS - {"story_complexity", "visual_storytelling_method", "timing_and_pacing"}:
            if not isinstance(value[field], list) or not all(isinstance(item, str) and item.strip() for item in value[field]):
                raise CreativeDirectionError(f"analysis_{field}")

    def create_manifest(self, job):
        analysis = self.analyse(job)
        payload = {
            "job_id": job["job_id"], "candidate_id": job["candidate_id"],
            "configured_model": self.model, "production_analysis": analysis,
            "verified_evidence": job["evidence_package"],
            "phone_content": job["phone_content"],
            "phone_initial_brief": job["initial_brief"],
            "production_settings": job["production_settings"],
        }

        def validate(manifest):
            if manifest.get("job_id") != job["job_id"] or manifest.get("candidate_id") != job["candidate_id"]:
                raise CreativeDirectionError("manifest_identity_mismatch")
            manifest["model"] = self.model
            assert_valid_production_manifest(manifest, job["evidence_package"])

        manifest = self._call("detailed_production", payload, validate)
        return analysis, manifest
