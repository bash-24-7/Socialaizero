"""Pipeline orchestrator publishing-safety tests (mocked, no side effects).

Proves that the automatic Meta Business Suite publish stage can never be
scheduled while the shared fail-closed dry-run guard says publishing is not
authorized — even when ``publish_enabled=True`` is passed explicitly.

No device command, HTTP request or production file write is performed.
"""

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pipeline_orchestrator as pipeline
from publishing import dry_run_guard as guard
from publishing import publish_manager

PUBLISH_STAGE = "Automatic Meta Business Suite publishing"
PUBLISH_ENV_KEYS = (
    "PUBLISHING_ENABLED",
    "PUBLISHING_DRY_RUN",
    "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED",
)


class PipelineDryRunSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.log_dir = Path(self.temp_dir.name) / "output" / "analysis"
        log_patcher = mock.patch.object(pipeline, "LOG_DIR", self.log_dir)
        log_patcher.start()
        self.addCleanup(log_patcher.stop)

        evidence_patcher = mock.patch.object(
            pipeline, "requires_evidence_verification", return_value=False
        )
        evidence_patcher.start()
        self.addCleanup(evidence_patcher.stop)

        self.env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        self.env = self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)
        for key in PUBLISH_ENV_KEYS:
            self.env.pop(key, None)

    def stage_names(self, **kwargs):
        """Instrument the stage list without executing any stage body."""
        with mock.patch.object(pipeline, "run_stage") as run_stage:
            pipeline.main(**kwargs)
        return [call.args[0] for call in run_stage.call_args_list]

    def assert_no_publish_stage(self, env, **kwargs):
        self.env.update(env)
        names = self.stage_names(**kwargs)
        self.assertNotIn(PUBLISH_STAGE, names)
        self.assertIn("Content approval and generation", names)

    def test_dry_run_blocks_publish_stage_even_with_explicit_true(self):
        self.assert_no_publish_stage(
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            publish_enabled=True,
        )

    def test_missing_live_marker_blocks_publish_stage(self):
        self.assert_no_publish_stage(
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0"},
            publish_enabled=True,
        )

    def test_malformed_dry_run_blocks_publish_stage_even_with_explicit_true(self):
        self.assert_no_publish_stage(
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "nonsense",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            publish_enabled=True,
        )

    def test_malformed_enablement_blocks_publish_stage_even_with_explicit_true(self):
        self.assert_no_publish_stage(
            {
                "PUBLISHING_ENABLED": "maybe",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            publish_enabled=True,
        )

    def test_missing_dry_run_flag_blocks_publish_stage(self):
        self.assert_no_publish_stage(
            {
                "PUBLISHING_ENABLED": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            publish_enabled=True,
        )

    def test_publishing_disabled_blocks_publish_stage(self):
        self.assert_no_publish_stage(
            {
                "PUBLISHING_ENABLED": "0",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            publish_enabled=True,
        )

    def test_empty_config_blocks_publish_stage(self):
        self.assert_no_publish_stage({}, publish_enabled=True)

    def test_live_config_never_schedules_manual_publish_stage(self):
        self.env.update(
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"}
        )
        names = self.stage_names(publish_enabled=True)
        self.assertNotIn(PUBLISH_STAGE, names)

    def test_live_config_without_explicit_request_also_never_schedules_publish_stage(self):
        self.env.update(
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"}
        )
        names = self.stage_names()
        self.assertNotIn(PUBLISH_STAGE, names)

    def test_dry_run_pipeline_never_issues_http_or_touches_publish_stage(self):
        self.env.update(
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            }
        )
        with mock.patch("requests.Session.request") as http, mock.patch.object(
            pipeline, "review_pending_candidates"
        ), mock.patch.object(
            pipeline, "research_candidates"
        ), mock.patch.object(
            pipeline, "generate_approved_content"
        ):
            pipeline.main(publish_enabled=True)
        http.assert_not_called()


class OwnedModuleHttpBoundaryTests(unittest.TestCase):
    """Structural proof of the single owned HTTP publishing entry point."""

    @staticmethod
    def _imported_and_called_names(path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    names.add(alias.asname or alias.name)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                names.add(node.func.id)
        return names

    def test_owned_legacy_modules_have_no_publisher_entry_points(self):
        http_symbols = {"FacebookPublisher", "InstagramPublisher", "MetaClient"}
        owned_modules = {
            Path(publish_manager.__file__).name: Path(publish_manager.__file__),
            Path(pipeline.__file__).name: Path(pipeline.__file__),
        }
        offenders = {
            name: sorted(self._imported_and_called_names(path) & http_symbols)
            for name, path in owned_modules.items()
            if self._imported_and_called_names(path) & http_symbols
        }
        self.assertEqual(offenders, {})

    def test_pipeline_orchestrator_has_no_direct_http_capability(self):
        names = self._imported_and_called_names(Path(pipeline.__file__))
        self.assertFalse(names & {"requests", "MetaClient", "FacebookPublisher", "InstagramPublisher"})
        source = Path(pipeline.__file__).read_text(encoding="utf-8")
        self.assertNotIn("requests", source)
        self.assertNotIn("session.request", source)


if __name__ == "__main__":
    unittest.main()
