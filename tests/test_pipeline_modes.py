"""Pipeline mode tests (mocked, no network or API calls)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pipeline_orchestrator as pipeline


class PipelineModeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.log_patcher = mock.patch.object(
            pipeline, "LOG_DIR", Path(self.temp_dir.name)
        )
        self.log_patcher.start()
        self.env_patcher = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        self.env_patcher.start()

    def tearDown(self):
        self.env_patcher.stop()
        self.log_patcher.stop()
        self.temp_dir.cleanup()

    def _run(self, strict_evidence, publish_enabled=True):
        publish = mock.Mock()
        with mock.patch.object(
            pipeline, "review_pending_candidates"
        ) as review, mock.patch.object(
            pipeline, "research_candidates"
        ) as research, mock.patch.object(
            pipeline, "run_verification"
        ) as verification, mock.patch.object(
            pipeline, "generate_approved_content"
        ) as generate:
            pipeline.main(
                strict_evidence=strict_evidence,
                publish_enabled=publish_enabled,
            )

        return review, research, verification, generate, publish

    def test_default_runs_mandatory_evidence_verification(self):
        review, research, verification, generate, publish = self._run(False)

        review.assert_called_once()
        research.assert_called_once()
        verification.assert_called_once()
        generate.assert_called_once_with(require_verification=True)
        publish.assert_not_called()

    def test_explicit_false_cannot_disable_evidence_verification(self):
        _, _, verification, generate, _ = self._run(False)

        verification.assert_called_once()
        generate.assert_called_once_with(require_verification=True)

    def test_strict_runs_verification(self):
        review, research, verification, generate, publish = self._run(True)

        review.assert_called_once()
        research.assert_called_once()
        verification.assert_called_once()
        generate.assert_called_once_with(require_verification=True)
        publish.assert_not_called()

    def test_publishing_stage_disabled(self):
        review, research, verification, generate, publish = self._run(
            False, publish_enabled=False
        )
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
