"""Static safety checks for the bounded AutoX device-agent JavaScript.

These tests never launch AutoX or perform a device action.
"""

import re
import shutil
import subprocess
import unittest
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = BASE_DIR / "autox" / "socialai_autox_device_agent.js"


class AutoXDeviceAgentScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = SCRIPT_PATH.read_text(encoding="utf-8")

    def test_script_has_valid_javascript_syntax(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available for syntax checking")
        completed = subprocess.run(
            [node, "--check", str(SCRIPT_PATH)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            completed.returncode,
            0,
            completed.stderr or completed.stdout,
        )

    def test_request_envelope_is_validated_before_dispatch(self):
        validate_at = self.script.index("function validateRequestEnvelope(request)")
        handle_at = self.script.index("function handle(request)")
        self.assertLess(validate_at, handle_at)
        self.assertIn("validateRequestEnvelope(request)", self.script)
        self.assertIn("REQUEST_ENVELOPE_REJECTED", self.script)
        self.assertIn("ALLOWED_OPERATIONS.indexOf(operation) < 0", self.script)
        self.assertIn("requestGuardEqual(request.guard, expectedGuard)", self.script)
        self.assertIn("REQUEST_MAX_AGE_MS", self.script)

    def test_request_and_parameter_schemas_reject_extra_commands(self):
        self.assertIn("ALLOWED_REQUEST_KEYS", self.script)
        self.assertIn("exactParamKeys(operation, params)", self.script)
        self.assertIn("ALLOWED_PARAM_KEYS", self.script)
        self.assertIn("REQUIRED_PARAM_KEYS", self.script)

    def test_url_launch_operation_is_absent(self):
        self.assertNotIn('"launch_url"', self.script)
        self.assertNotIn("android.net.Uri.parse", self.script)
        self.assertNotIn("android.content.Intent.ACTION_VIEW", self.script)

    def test_app_launch_uses_an_explicit_resolved_component(self):
        self.assertNotIn("app.launch(", self.script)
        self.assertIn("getLaunchIntentForPackage(pkg)", self.script)
        self.assertIn("explicitIntent.setComponent(component)", self.script)
        self.assertIn("LAUNCH_PACKAGES.indexOf(pkg) < 0", self.script)

    def test_media_insert_requires_canonical_owned_source_and_album_row(self):
        self.assertIn("getCanonicalPath()", self.script)
        read_at = self.script.index("sourceBytes = memory.toByteArray()")
        open_at = self.script.index("resolver.openOutputStream(uri)")
        self.assertLess(read_at, open_at)
        self.assertIn("TEMP_ROOT_CANONICAL", self.script)
        self.assertIn("ALBUM_ROOT_CANONICAL", self.script)
        self.assertIn(
            'rowCanonical === ALBUM_ROOT_CANONICAL + "/" + displayName',
            self.script,
        )
        self.assertIn('rowRelative !== relativePath', self.script)
        self.assertIn("MEDIA_IDENTITY_MISMATCH", self.script)

    def test_no_shell_root_or_arbitrary_keyevent_api_is_used(self):
        for pattern in (
            r"\bshell\s*\(",
            r"\broot\s*\(",
            r"\bkeyevent\s*\(",
            r"\bexec\s*\(",
        ):
            self.assertIsNone(re.search(pattern, self.script), pattern)
