"""Pipeline mode tests (mocked, no network or API calls)."""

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

    def tearDown(self):
        self.log_patcher.stop()
        self.temp_dir.cleanup()

    def _run(self, strict_evidence):
        with mock.patch.object(
            pipeline, "review_pending_candidates"
        ) as review, mock.patch.object(
            pipeline, "research_candidates"
        ) as research, mock.patch.object(
            pipeline, "run_verification"
        ) as verification, mock.patch.object(
            pipeline, "generate_approved_content"
        ) as generate:
            pipeline.main(strict_evidence=strict_evidence)

        return review, research, verification, generate

    def test_default_skips_evidence_verification(self):
        review, research, verification, generate = self._run(False)

        review.assert_called_once()
        research.assert_called_once()
        verification.assert_not_called()
        generate.assert_called_once_with(require_verification=False)

    def test_strict_runs_verification(self):
        review, research, verification, generate = self._run(True)

        review.assert_called_once()
        research.assert_called_once()
        verification.assert_called_once()
        generate.assert_called_once_with(require_verification=True)


if __name__ == "__main__":
    unittest.main()
