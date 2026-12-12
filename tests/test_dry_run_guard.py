"""Fail-closed dry-run/publish-enablement guard (Phase 2A).

No device commands, no production writes. Pure configuration tests plus one
instrumented assertion that a dry-run configuration cannot authorize a final
publish action.
"""

import unittest

from publishing import dry_run_guard as guard


class DryRunGuardTests(unittest.TestCase):
    def test_default_configuration_is_dry_run(self):
        self.assertTrue(guard.is_dry_run({}))
        self.assertFalse(guard.is_publishing_enabled({}))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ={})

    def test_dry_run_wins_over_publishing_enabled(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_explicit_live_configuration_allows_action(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertFalse(guard.is_dry_run(env))
        self.assertTrue(guard.is_publishing_enabled(env))
        result = guard.assert_publish_action_allowed(
            action="final_publish", environ=env
        )
        self.assertTrue(result["publishing_enabled"])
        self.assertFalse(result["dry_run"])
        self.assertTrue(result["live_authorized"])

    def test_flags_without_explicit_live_authorization_fail_closed(self):
        env = {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0"}
        self.assertTrue(guard.is_dry_run(env))
        self.assertFalse(guard.is_publishing_enabled(env))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_requested_flags_are_reported_without_effective_dry_run_confusion(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        result = guard.read_publish_config(env)
        self.assertTrue(result["requested_enabled"])
        self.assertTrue(result["requested_dry_run"])
        self.assertFalse(result["publishing_enabled"])
        self.assertTrue(result["dry_run"])

    def test_malformed_live_authorization_fails_closed(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "maybe",
        }
        self.assertTrue(guard.is_dry_run(env))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_live_authorization_requires_literal_one(self):
        for value in ("true", "yes", "on", " 1 ", "01", 1):
            with self.subTest(value=value):
                env = {
                    "PUBLISHING_ENABLED": "1",
                    "PUBLISHING_DRY_RUN": "0",
                    "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": value,
                }
                self.assertTrue(guard.is_dry_run(env))
                with self.assertRaises(guard.PublishingSafetyError):
                    guard.assert_publish_action_allowed(environ=env)

    def test_publishing_disabled_never_allows_action(self):
        env = {
            "PUBLISHING_ENABLED": "0",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_malformed_enablement_fails_closed(self):
        env = {
            "PUBLISHING_ENABLED": "maybe",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertTrue(guard.is_dry_run(env))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_malformed_dry_run_fails_closed(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "nonsense",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertTrue(guard.is_dry_run(env))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_empty_values_are_malformed_not_silent_live(self):
        env = {
            "PUBLISHING_ENABLED": "",
            "PUBLISHING_DRY_RUN": "",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertTrue(guard.is_dry_run(env))
        with self.assertRaises(guard.PublishingSafetyError):
            guard.assert_publish_action_allowed(environ=env)

    def test_guard_error_names_action_and_reason(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with self.assertRaises(guard.PublishingSafetyError) as error:
            guard.assert_publish_action_allowed(
                action="final_publish", environ=env
            )
        self.assertIn("final_publish", str(error.exception))
        self.assertIn("dry", str(error.exception).lower())

    def test_malformed_live_marker_is_not_echoed(self):
        sentinel = "marker-sentinel-value"
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": sentinel,
        }
        with self.assertRaises(guard.PublishingSafetyError) as error:
            guard.assert_publish_action_allowed(environ=env)
        self.assertNotIn(sentinel, str(error.exception))


if __name__ == "__main__":
    unittest.main()
