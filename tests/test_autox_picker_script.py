"""Hermetic static validation of the bounded AutoX.js picker protocol.

These tests never launch AutoX or touch the device. They validate that the
JavaScript executor matches the Python-owned control protocol and evidence
contract before any live device session is attempted.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from publishing import autox_mbs_picker as bridge


BASE_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = BASE_DIR / "autox" / "socialai_autox_picker.js"

AUTOX_STAGES = [
    "AUTOX_READY",
    "MBS_READY",
    "COMPOSER_READY",
    "PICKER_READY",
    "ALBUM_DROPDOWN_READY",
    "ALBUM_SELECTED",
    "GRID_OBSERVATION",
    "IMAGE_SELECTED",
    "CONFIRMED",
    "COMPOSER_PREVIEW",
    "FINAL",
    "HANDOFF_RELEASED",
]

CONTROL_ACTIONS = [
    "continue",
    "swipe_album",
    "swipe_grid",
    "tap_text",
    "select_bounds",
    "confirm",
    "finish",
    "handoff_release",
    "stop",
]

# Methods exposed by com.stardust.autojs.runtime.api.Files in AutoX v6.
ALLOWED_FILES_METHODS = {
    "exists", "read", "readBytes", "write", "remove", "ensureDir"
}


class AutoXPickerScriptTests(unittest.TestCase):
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
            completed.returncode, 0,
            completed.stderr or completed.stdout,
        )

    def test_python_and_javascript_result_canonical_json_match(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available for canonical JSON check")
        payload = {
            "z": 17,
            "a": [True, None, "SocialAI-Zero"],
            "guard": {
                "request_id": "request-cross-0001",
                "expected_dimensions": [16, 16],
            },
            "unicode": "caf\u00e9",
            "emoji": "\U0001f600",
            "separators": "\u2028\u2029",
            "controls": "line\nbreak\ttab\x00end\x1f",
        }
        source = self.script
        start = source.index("function assertNoUnpairedSurrogate")
        end = source.index("function signResult", start)
        function_source = source[start:end]
        code = (
            "const RESULT_MAX_SAFE_INTEGER=9007199254740991;"
            + function_source
            + "const payload="
            + json.dumps(payload, ensure_ascii=True)
            + ";process.stdout.write(canonicalResultJson(payload));"
        )
        completed = subprocess.run(
            [node, "-e", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            completed.stdout,
            bridge.canonical_result_json(payload),
        )

    def test_javascript_rejects_unpaired_surrogates_before_signing(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available for surrogate check")
        source = self.script
        start = source.index("function assertNoUnpairedSurrogate")
        end = source.index("function signResult", start)
        function_source = source[start:end]
        code = (
            "const RESULT_MAX_SAFE_INTEGER=9007199254740991;"
            + function_source
            + "try { canonicalResultJson('\\ud800'); process.exit(9); }"
            + " catch (e) { process.stdout.write(String(e.message || e)); }"
        )
        completed = subprocess.run(
            [node, "-e", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("SURROGATE", completed.stdout)

    def test_python_and_javascript_result_hmac_match(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available for result HMAC check")
        secret = "1" * 64
        payload = {
            "request_id": "request-cross-hmac-0001",
            "stage": "GRID_OBSERVATION",
            "step": 7,
            "captured_at": 1700000000,
            "selection": {"tapped": True, "selected": False},
            "thumbnails": [{"id": "thumb-0", "bounds": [1, 2, 3, 4]}],
        }
        source = self.script
        start = source.index("function bytesToHex")
        end = source.index("function controlSignatureValid", start)
        function_source = source[start:end]
        code = (
            "const crypto=require('crypto');"
            "global.java={lang:{String:class{constructor(v){this.v=String(v)}"
            "getBytes(){return Buffer.from(this.v,'utf8')}}}};"
            "global.javax={crypto:{Mac:{getInstance(){return{"
            "init(key){this.key=Buffer.from(key.bytes)},"
            "doFinal(msg){return crypto.createHmac('sha256',this.key)"
            ".update(Buffer.from(msg)).digest()}}}},"
            "spec:{SecretKeySpec:class{constructor(bytes){this.bytes=bytes}}}}};"
            "const RESULT_SIGNATURE_VERSION='hmac-sha256-result-v1';"
            "const RESULT_MAX_SAFE_INTEGER=9007199254740991;"
            "const CONTROL_SECRET='"
            + secret
            + "';"
            + function_source
            + "const payload="
            + json.dumps(payload, ensure_ascii=True)
            + ";signResult(payload);process.stdout.write(payload.signature);"
        )
        completed = subprocess.run(
            [node, "-e", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        expected = bridge.sign_result(payload, secret)["signature"]
        self.assertEqual(completed.stdout, expected)

    def test_transaction_paths_are_unique_and_bound_into_launch_intent(self):
        self.assertIn('intent.getStringExtra("request")', self.script)
        self.assertIn('intent.getStringExtra("result")', self.script)
        self.assertIn('intent.getStringExtra("control")', self.script)
        self.assertIn("function validTransactionPaths", self.script)
        self.assertIn("function transactionRequestId", self.script)
        self.assertIn(
            "String(request.request_id || \"\") !== transactionRequestId(REQUEST_PATH)",
            self.script,
        )
        self.assertIn("AUTOX_REQUEST_ID_MISMATCH", self.script)
        self.assertIn("/transactions/", self.script)
        self.assertNotIn(
            'var REQUEST_PATH = BRIDGE_ROOT + "/socialai_autox_request.json"',
            self.script,
        )

    def test_every_saved_screenshot_is_hashed_before_signed_observation(self):
        self.assertIn("function sha256File", self.script)
        self.assertIn("files.readBytes(path)", self.script)
        self.assertIn("LAST_SCREENSHOT_SHA256 = digest;", self.script)
        self.assertIn("screenshot_sha256: LAST_SCREENSHOT_SHA256", self.script)
        self.assertIn("signResult(result);", self.script)

    def test_mbs_activity_gates_use_exact_component_classes(self):
        self.assertIn("var MBS_ROOT_ACTIVITIES =", self.script)
        self.assertIn("var MBS_COMPOSER_ACTIVITIES =", self.script)
        self.assertIn("var MBS_PICKER_ACTIVITIES =", self.script)
        self.assertIn("function canonicalActivityComponent", self.script)
        self.assertIn("function activityIsAllowed", self.script)
        self.assertIn(
            "component.substring(0, slash) !== MBS_PACKAGE",
            self.script,
        )
        self.assertNotIn(
            'waitActivity(["BizComposerEditActivity", "composer"]',
            self.script,
        )
        self.assertNotIn(
            'waitActivity(["BizMediaPickerActivity", "mediapicker"]',
            self.script,
        )

    def test_javascript_activity_gate_normalizes_relative_class_and_checks_package(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not available for activity-gate check")
        source = self.script
        start = source.index("function canonicalActivityComponent")
        end = source.index("function androidContext", start)
        function_source = source[start:end]
        code = (
            "const MBS_PACKAGE='com.facebook.pages.app';"
            "const MBS_ROOT_ACTIVITIES=['com.facebook.pages.app.MainActivity'];"
            + function_source
            + "const cases=["
            "['com.facebook.pages.app/.MainActivity',true],"
            "['com.foreign.app/com.facebook.pages.app.MainActivity',false],"
            "['com.facebook.pages.app/.NotAllowedActivity',false]"
            "];"
            "for (const [value, expected] of cases) {"
            "if (activityIsAllowed(value, MBS_ROOT_ACTIVITIES) !== expected) {"
            "process.exit(9);"
            "}"
            "}"
        )
        completed = subprocess.run(
            [node, "-e", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_final_result_signs_picker_and_composer_screenshot_hashes(self):
        self.assertIn("var SCREENSHOT_RECORDS =", self.script)
        self.assertIn("screenshot_hashes: screenshotHashes", self.script)
        self.assertIn("copyScreenshotRecord(\"grid\", \"picker\")", self.script)
        self.assertIn("copyScreenshotRecord(\"preview\", \"composer\")", self.script)

    def test_bridge_file_names_match_python(self):
        self.assertIn(bridge.REQUEST_NAME, self.script)
        self.assertIn(bridge.RESULT_NAME, self.script)
        self.assertIn(bridge.CONTROL_NAME, self.script)

    def test_only_supported_files_api_methods_are_used(self):
        methods = set(re.findall(r"\bfiles\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", self.script))
        self.assertTrue(methods)
        self.assertLessEqual(methods, ALLOWED_FILES_METHODS)
        self.assertNotIn("createDirIfNotExists", self.script)

    def test_no_unrestricted_execution_api_is_used(self):
        for pattern in (
            r"\bshell\s*\(",
            r"\broot\s*\(",
            r"\bkeyevent\s*\(",
            r"\binput\.text\s*\(",
            r"\bapp\.startActivity\s*\(",
        ):
            self.assertIsNone(re.search(pattern, self.script), pattern)

    def test_all_observation_stages_are_written(self):
        for stage in AUTOX_STAGES:
            self.assertIn(f'writeResult("{stage}"', self.script, stage)

    def test_all_bounded_control_actions_are_supported(self):
        # "continue" is accepted by the generic waitControl gates; the other
        # actions are dispatched explicitly.
        for action in CONTROL_ACTIONS:
            if action == "continue":
                continue
            self.assertIn(f'"{action}"', self.script, action)
        self.assertIn('control.action === "stop"', self.script)
        self.assertIn('control.action !== "confirm"', self.script)
        self.assertIn('control.action !== "finish"', self.script)

    def test_final_holds_execution_until_python_releases_handoff(self):
        final_at = self.script.index('writeResult("FINAL"')
        release_at = self.script.index('control.action !== "handoff_release"')
        self.assertGreater(release_at, final_at)
        self.assertIn('writeResult("HANDOFF_RELEASED"', self.script)

    def test_collect_nodes_includes_mbs_viewgroup_controls(self):
        self.assertIn('"android.view.ViewGroup"', self.script)

    def test_preview_observer_uses_image_view_not_containers(self):
        start = self.script.index("function previewCandidates()")
        end = self.script.index("function observeAlbums()", start)
        function = self.script[start:end]
        self.assertIn('indexOf("ImageView")', function)
        self.assertIn("width < 400 || height < 400", function)
        self.assertIn("ratio < 0.75 || ratio > 1.33", function)
        self.assertNotIn("width < 120 || height < 120", function)

    def test_screen_observation_uses_package_and_ui_markers(self):
        self.assertIn("function packageSafe()", self.script)
        self.assertIn("currentPackage()", self.script)
        self.assertIn("function observedActivity()", self.script)
        self.assertIn('writeResult(stage, extra)', self.script)
        self.assertIn("activity: observedActivity(),", self.script)
        self.assertIn("activity_raw: currentActivitySafe(),", self.script)
        self.assertIn("last = String(observedActivity());", self.script)

    def test_screen_markers_require_current_package_and_activity_package(self):
        self.assertIn("function activityPackage()", self.script)
        self.assertIn("function mbsForegroundProof()", self.script)
        self.assertIn(
            'String(packageSafe() || "") === MBS_PACKAGE', self.script
        )
        self.assertIn("activityPackage() === MBS_PACKAGE", self.script)
        self.assertIn("if (!mbsForegroundProof()) return false;", self.script)
        self.assertIn(
            'if (activityPackage() === MBS_PACKAGE) return raw;', self.script
        )
        self.assertNotIn(
            'if (marker) return MBS_PACKAGE + "/" + marker;', self.script
        )
        self.assertIn('activity: activity,', self.script)

    def test_picker_capture_waits_for_grid_render(self):
        self.assertIn("sleep(1500);\n        screenshot(\"picker\");", self.script)

    def test_gallery_dropdown_uses_python_ocr_bounds(self):
        self.assertIn('control.action !== "tap_bounds"', self.script)
        self.assertIn("openAlbumDropdown(control.bounds)", self.script)
        self.assertIn('var offsets = [0, 8, -8, 16];', self.script)
        self.assertIn("ALBUM_DROPDOWN_TAP_FAILED", self.script)

    def test_confirm_uses_non_clickable_done_label(self):
        self.assertIn(
            'findNodeExact(["done"], {minY: 2000})', self.script
        )
        self.assertIn("CONFIRM_NOT_RETURNED_TO_COMPOSER", self.script)
        self.assertIn("SELECTION.returned_to_composer = true;", self.script)

    def test_mbs_launch_is_explicit_and_never_uses_package_launch_helper(self):
        self.assertIsNone(re.search(r"(?m)^\s*app\.launch\s*\(", self.script))
        self.assertIn("function launchMbsExplicit()", self.script)
        self.assertIn("getLaunchIntentForPackage(MBS_PACKAGE)", self.script)
        self.assertIn("explicitIntent.setComponent(component)", self.script)
        self.assertIn("explicitIntent.setPackage(MBS_PACKAGE)", self.script)
        self.assertIn("MBS_LAUNCH_INTENT_INVALID", self.script)

    def test_request_source_must_match_exact_launch_extra(self):
        self.assertIn('intent.getStringExtra("request")', self.script)
        self.assertIn("validTransactionPaths(requestPath, resultPath, controlPath)", self.script)
        self.assertIn("TRANSACTION_PATH_PREFIX", self.script)

    def test_control_protocol_is_request_phase_action_nonce_and_hmac_bound(self):
        self.assertIn("CONTROL_PHASE_ACTIONS", self.script)
        self.assertIn("hmacSha256", self.script)
        self.assertIn("controlSignatureValid(control)", self.script)
        self.assertIn("CONSUMED_NONCES[nonce] = true", self.script)
        self.assertIn("issued >= now - 15000", self.script)
        self.assertIn('control.phase || "") === effectivePhase', self.script)
        self.assertIn('intent.getStringExtra("control_secret")', self.script)
        self.assertIn("AUTOX_CONTROL_SECRET_REQUIRED", self.script)

    def test_result_channel_signs_complete_semantic_payload(self):
        self.assertIn("function canonicalResultJson", self.script)
        self.assertIn("function signResult", self.script)
        self.assertIn('payload.signature_version = RESULT_SIGNATURE_VERSION', self.script)
        self.assertIn("var payload = {};", self.script)
        self.assertIn('if (keys[i] !== "signature")', self.script)
        self.assertIn("signResult(result);", self.script)
        self.assertIn("result.signature = signature", self.script)
        self.assertNotIn("control_secret: CONTROL_SECRET", self.script)

    def test_exact_staged_script_is_hashed_read_and_removed(self):
        self.assertIn("function verifyStagedScriptSource", self.script)
        self.assertIn("STAGED_SCRIPT_PATTERN.test(source)", self.script)
        self.assertIn("sha256Bytes(content)", self.script)
        self.assertIn("files.readBytes(source)", self.script)
        self.assertIn("files.remove(source)", self.script)
        self.assertIn("script_source: STAGED_SCRIPT_SOURCE", self.script)
        self.assertIn("script_sha256: STAGED_SCRIPT_SHA256", self.script)

    def test_selection_reobserves_live_id_and_exact_bounds(self):
        self.assertIn("function findLiveThumbnail", self.script)
        self.assertIn("observeGrid()", self.script)
        self.assertIn("control.thumbnail_id, control.bounds", self.script)
        self.assertIn("SELECT_TARGET_CHANGED", self.script)
        self.assertIn("SELECTION.selected = false;", self.script)
        self.assertNotIn("SELECTION.selected = true;", self.script)

    def test_album_tap_text_has_no_coordinate_fallback(self):
        self.assertIn(
            'onlyKeys(control, common.concat(["semantic", "text"]))',
            self.script,
        )
        self.assertNotIn("if (!target && control.bounds)", self.script)
        self.assertIn("ALBUM_TARGET_NOT_FOUND", self.script)

    def test_control_taps_are_restricted_to_exact_semantic_actions(self):
        self.assertIn(
            'String(control.semantic || "") === "album_dropdown"', self.script
        )
        self.assertIn(
            'String(control.semantic || "") === "album_select"', self.script
        )
        self.assertIn(
            'String(control.semantic || "") === "image_select"', self.script
        )
        self.assertIn(
            'String(control.semantic || "") === "picker_done"', self.script
        )
        for forbidden in ("publish", "next", "caption", "submit", "schedule"):
            self.assertIn(f'"{forbidden}"', self.script)
        self.assertIn('findNodeExact(["done"]', self.script)
        self.assertIn('tapNode(confirm, "Done")', self.script)

    def test_request_result_and_guard_bind_exact_attachment_identity(self):
        self.assertIn("canonical_export_path", self.script)
        self.assertIn("expected_filename", self.script)
        self.assertIn("expected_sha256", self.script)
        self.assertIn("expected_dimensions", self.script)
        self.assertIn(
            'var expectedPath = "/storage/emulated/0/Pictures/SocialAI-Zero/"',
            self.script,
        )
        self.assertIn("guardsEqual(request.guard", self.script)
        self.assertIn("canonical_export_path: REQUEST_GUARD", self.script)

    def test_request_control_and_result_envelopes_are_source_bound(self):
        self.assertIn("PICKER_REQUEST_KEYS", self.script)
        self.assertIn("requestKeys.length !== PICKER_REQUEST_KEYS.length", self.script)
        self.assertIn("validPickerRequest(request)", self.script)
        self.assertIn("guardsEqual(request.guard", self.script)
        self.assertIn("guardsEqual(control.guard, REQUEST_GUARD)", self.script)
        self.assertIn("AUTOX_CONTROL_GUARD_INVALID", self.script)
        self.assertIn("source: REQUEST_SOURCE", self.script)
        self.assertIn("command: REQUEST_COMMAND", self.script)
        self.assertIn("guard: REQUEST_GUARD", self.script)

    def test_mbs_ui_must_be_observable_before_launch_actions(self):
        self.assertIn("function waitForMbsUi(", self.script)
        self.assertIn("MBS_UI_NOT_OBSERVABLE", self.script)

    def test_home_create_post_fallback_is_bounded(self):
        self.assertIn("HOME_CREATE_POST_FALLBACK", self.script)
        self.assertIn('findNodeByWords(["create post"]', self.script)
        self.assertIn("requireClickable", self.script)
        self.assertIn("cyCreate > 600 && cyCreate < 1100", self.script)

    def test_album_popup_must_remain_structurally_observable(self):
        self.assertIn('desc.indexOf("select album,") === 0', self.script)
        self.assertIn("if (albumListObservable()) return true;", self.script)
        self.assertIn("ALBUM_LIST_NOT_OBSERVABLE", self.script)

    def test_create_new_content_sheet_advances_to_post_composer(self):
        self.assertIn('"create new content"', self.script)
        self.assertIn('"post"', self.script)
        self.assertIn("findNodeExact(", self.script)
        self.assertIn('CREATE_NEW_CONTENT_SHEET_UNHANDLED', self.script)
        # The exact sheet label is a bounded composer-opening action, not the
        # composer's final publication control. Do not pass that label into
        # the generic forbidden-term tap guard.
        self.assertIn("tapCreatePostControl(sheetPost)", self.script)
        self.assertIn('matchesTextExact(node.text, ["post"])', self.script)
        self.assertIn('findNodeExact(["create new content"]', self.script)
        self.assertNotIn("tapNode(sheetPost, sheetPost.text)", self.script)

    def test_python_swipe_coordinates_are_honoured(self):
        self.assertIn("control.start", self.script)
        self.assertIn("control.end", self.script)
        self.assertIn("Number(fromAlbum[0])", self.script)
        self.assertIn("Number(fromGrid[0])", self.script)

    def test_final_result_defers_identity_to_python_but_signs_screenshot_bytes(self):
        self.assertIn("screenshots: finalScreenshots", self.script)
        self.assertIn("screenshot_hashes: screenshotHashes", self.script)
        self.assertIn("match: null,", self.script)
        self.assertNotIn('status: "UNIQUE_MATCH"', self.script)

    def test_result_payload_contains_required_evidence_fields(self):
        for field in (
            "request_id", "step", "stage", "captured_at", "activity",
            "screenshot", "album_candidates", "thumbnails", "preview",
            "selection",
        ):
            self.assertIn(f"{field}:", self.script, field)

    def test_autox_sequence_never_advances_past_attachment(self):
        for forbidden in bridge.SEQUENCE[
            bridge.SEQUENCE.index(bridge.AUTOX_SEQUENCE_END) + 1:
        ]:
            self.assertNotIn(f'writeResult("{forbidden}"', self.script, forbidden)


if __name__ == "__main__":
    unittest.main()
