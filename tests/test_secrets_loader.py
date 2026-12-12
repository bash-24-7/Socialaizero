"""Private secret-loading and fail-closed configuration tests."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import secrets_loader


class SecretsLoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.private = self.root / "secrets.env"
        self.project = self.root / "project.env"

    def _write_private(self, text):
        self.private.write_text(text, encoding="utf-8")
        os.chmod(self.private, 0o600)

    def test_process_environment_has_highest_precedence(self):
        self._write_private("TOKEN=private-value\n")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={
                    "SOCIALAI_SECRETS_FILE": str(self.private),
                    "TOKEN": "injected-value",
                },
            )
        self.assertEqual(value, "injected-value")

    def test_private_file_precedes_legacy_project_file(self):
        self._write_private("TOKEN=private-value\n")
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(value, "private-value")

    def test_legacy_project_file_remains_supported(self):
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(value, "legacy-value")

    def test_missing_required_secret_fails_closed(self):
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    required=True,
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_malformed_private_file_fails_closed(self):
        self._write_private("TOKEN\n")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_world_readable_private_file_is_rejected(self):
        self._write_private("TOKEN=private-value\n")
        os.chmod(self.private, 0o644)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_process_environment_short_circuits_malformed_private_file(self):
        self._write_private("MALFORMED\n")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={
                    "SOCIALAI_SECRETS_FILE": str(self.private),
                    "TOKEN": "injected-value",
                },
            )
        self.assertEqual(value, "injected-value")

    def test_missing_private_file_is_not_an_error(self):
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertIsNone(value)

    def test_private_file_may_omit_unrelated_keys(self):
        self._write_private("OTHER=value\n")
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(value, "legacy-value")

    def test_group_or_world_access_is_rejected(self):
        for mode in (0o640, 0o644, 0o604, 0o660):
            with self.subTest(mode=oct(mode)):
                self._write_private("TOKEN=private-value\n")
                os.chmod(self.private, mode)
                with mock.patch.object(
                    secrets_loader, "PROJECT_ENV_FILE", self.project
                ):
                    with self.assertRaises(
                        secrets_loader.SecretConfigurationError
                    ):
                        secrets_loader.get_secret(
                            "TOKEN",
                            environ={
                                "SOCIALAI_SECRETS_FILE": str(self.private)
                            },
                        )

    def test_private_file_mode_0600_is_accepted(self):
        self._write_private("TOKEN=private-value\n")
        self.assertEqual(self.private.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(value, "private-value")

    def test_unsafe_legacy_project_file_is_rejected(self):
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        os.chmod(self.project, 0o644)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_owner_only_legacy_project_file_remains_supported(self):
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        os.chmod(self.project, 0o600)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(value, "legacy-value")

    def test_malformed_private_file_does_not_fall_back_to_project(self):
        self._write_private("TOKEN\n")
        self.project.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_invalid_or_duplicate_private_keys_are_rejected(self):
        for content in ("INVALID-KEY=value\n", "TOKEN=one\nTOKEN=two\n"):
            with self.subTest(content=content):
                self._write_private(content)
                with mock.patch.object(
                    secrets_loader, "PROJECT_ENV_FILE", self.project
                ):
                    with self.assertRaises(
                        secrets_loader.SecretConfigurationError
                    ):
                        secrets_loader.get_secret(
                            "TOKEN",
                            environ={
                                "SOCIALAI_SECRETS_FILE": str(self.private)
                            },
                        )

    def test_invalid_utf8_private_file_is_rejected(self):
        self.private.write_bytes(b"TOKEN=\xff\xfe\n")
        os.chmod(self.private, 0o600)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_non_regular_private_path_is_rejected(self):
        self.private.mkdir()
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_malformed_project_file_is_rejected(self):
        self.project.write_text("TOKEN\n", encoding="utf-8")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_secret_values_are_not_logged_or_echoed_in_errors(self):
        sentinel = "loader-secret-sentinel"
        self._write_private("TOKEN\n")
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(
                stderr
            ):
                with self.assertRaises(
                    secrets_loader.SecretConfigurationError
                ) as error:
                    secrets_loader.get_secret(
                        "TOKEN",
                        environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                    )
        self.assertNotIn(sentinel, stdout.getvalue())
        self.assertNotIn(sentinel, stderr.getvalue())
        self.assertNotIn(sentinel, str(error.exception))

    def test_private_values_are_not_environment_interpolated(self):
        self._write_private("TOKEN=${OTHER_SECRET}\n")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                "TOKEN",
                environ={
                    "SOCIALAI_SECRETS_FILE": str(self.private),
                    "OTHER_SECRET": "ambient-value",
                },
            )
        self.assertEqual(value, "${OTHER_SECRET}")

    def test_private_symlink_is_rejected(self):
        target = self.root / "real-secrets.env"
        target.write_text("TOKEN=private-value\n", encoding="utf-8")
        os.chmod(target, 0o600)
        self.private.symlink_to(target)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(
                secrets_loader.SecretConfigurationError
            ):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_private_parent_must_not_be_group_or_world_accessible(self):
        self._write_private("TOKEN=private-value\n")
        os.chmod(self.root, 0o755)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(
                secrets_loader.SecretConfigurationError
            ):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_unreadable_private_file_is_rejected_without_value_disclosure(self):
        self._write_private("TOKEN=private-value\n")
        os.chmod(self.private, 0o000)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(
                secrets_loader.SecretConfigurationError
            ) as error:
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )
        self.assertNotIn("private-value", str(error.exception))

    def test_non_string_process_secret_is_rejected(self):
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(
                secrets_loader.SecretConfigurationError
            ):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={
                        "SOCIALAI_SECRETS_FILE": str(self.private),
                        "TOKEN": 12345,
                    },
                )

    def test_project_symlink_is_rejected(self):
        target = self.root / "real-project.env"
        target.write_text("TOKEN=legacy-value\n", encoding="utf-8")
        self.project.symlink_to(target)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(
                secrets_loader.SecretConfigurationError
            ):
                secrets_loader.get_secret(
                    "TOKEN",
                    environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
                )

    def test_status_never_returns_secret_value(self):
        self._write_private("TOKEN=private-value\n")
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            status = secrets_loader.secret_status(
                "TOKEN",
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertEqual(status, {"configured": True, "error": None})
        self.assertNotIn("private-value", repr(status))

    def test_live_marker_cannot_be_loaded_from_legacy_project_file(self):
        self.project.write_text(
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1\n", encoding="utf-8"
        )
        os.chmod(self.project, 0o600)
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            value = secrets_loader.get_secret(
                secrets_loader.LIVE_PUBLISHING_AUTHORIZED_ENV,
                environ={"SOCIALAI_SECRETS_FILE": str(self.private)},
            )
        self.assertIsNone(value)

    def test_live_marker_requires_exact_literal_process_value(self):
        marker = secrets_loader.LIVE_PUBLISHING_AUTHORIZED_ENV
        for value in (" 1 ", "true", "01"):
            with self.subTest(value=value):
                with mock.patch.object(
                    secrets_loader, "PROJECT_ENV_FILE", self.project
                ):
                    resolved = secrets_loader.get_secret(
                        marker,
                        environ={
                            "SOCIALAI_SECRETS_FILE": str(self.private),
                            marker: value,
                        },
                    )
                self.assertIsNone(resolved)

        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                secrets_loader.get_secret(
                    marker,
                    environ={
                        "SOCIALAI_SECRETS_FILE": str(self.private),
                        marker: 1,
                    },
                )

        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            resolved = secrets_loader.get_secret(
                marker,
                environ={
                    "SOCIALAI_SECRETS_FILE": str(self.private),
                    marker: "1",
                },
            )
        self.assertEqual(resolved, "1")

    def test_secret_lookup_never_mutates_process_environment(self):
        sentinel = "project-secret-sentinel-value"
        self.project.write_text(f"TOKEN={sentinel}\n", encoding="utf-8")
        os.chmod(self.project, 0o600)
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(
                secrets_loader, "PROJECT_ENV_FILE", self.project
            ):
                value = secrets_loader.get_secret(
                    "TOKEN",
                    environ={
                        "SOCIALAI_SECRETS_FILE": str(self.private),
                    },
                )
            self.assertEqual(value, sentinel)
            self.assertNotIn("TOKEN", os.environ)
            self.assertNotIn(sentinel, os.environ.values())

    def test_public_loader_does_not_import_credentials_or_live_marker(self):
        self.project.write_text(
            "PUBLISHING_ENABLED=0\n"
            "PUBLISHING_DRY_RUN=1\n"
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1\n"
            "GEMINI_API_KEY=must-not-be-imported\n",
            encoding="utf-8",
        )
        os.chmod(self.project, 0o600)
        environ = {}
        with mock.patch.object(secrets_loader, "PROJECT_ENV_FILE", self.project):
            secrets_loader.load_public_environment(environ=environ)
        self.assertEqual(environ["PUBLISHING_ENABLED"], "0")
        self.assertEqual(environ["PUBLISHING_DRY_RUN"], "1")
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", environ)
        self.assertNotIn("GEMINI_API_KEY", environ)


if __name__ == "__main__":
    unittest.main()
