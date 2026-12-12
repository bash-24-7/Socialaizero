"""Deterministic, no-device tests for the AutoX.js MBS picker adapter.

All device interaction is mocked. These tests do not prove live-device
behavior.
"""

import hashlib
import json
import stat
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from publishing import autox_mbs_picker as ap


REQUIRED_API_PROBE = {
    "auto.waitFor": "function",
    "app.launch": "function",
    "click": "function",
    "swipe": "function",
    "text": "function",
    "desc": "function",
    "className": "function",
    "selector.find": "function",
    "selector.findOnce": "function",
    "selector.waitFor": "function",
    "requestScreenCapture": "function",
    "captureScreen": "function",
    "images.save": "function",
    "currentActivity": "function",
    "currentPackage": "function",
    "files.read": "function",
    "files.readBytes": "function",
    "files.write": "function",
    "files.ensureDir": "function",
    "sleep": "function",
}


TEST_FILENAME = "socialai_fixture.png"
TEST_CANONICAL_PATH = ap.canonical_export_path(TEST_FILENAME)
TEST_SHA256 = "a" * 64
TEST_DIMENSIONS = [16, 16]


def _test_guard(request_id="request-0001"):
    return ap.build_picker_guard(
        request_id,
        canonical_path=TEST_CANONICAL_PATH,
        expected_filename=TEST_FILENAME,
        expected_sha256=TEST_SHA256,
        expected_dimensions=TEST_DIMENSIONS,
    )


def _valid_request(request_id="request-0001"):
    return ap.build_picker_request(
        request_id,
        operation="attach_image",
        album="SocialAI-Zero",
        canonical_export_path=TEST_CANONICAL_PATH,
        expected_filename=TEST_FILENAME,
        expected_sha256=TEST_SHA256,
        expected_dimensions=TEST_DIMENSIONS,
        prepared_sequence=["IMAGE_PREPARED", "MEDIASTORE_VERIFIED"],
        max_album_swipes=3,
        max_grid_swipes=3,
    )


def _valid_result(request_id="request-0001", **overrides):
    result = {
        "request_id": request_id,
        "source": ap.PICKER_SOURCE,
        "command": ap.PICKER_COMMAND,
        "guard": _test_guard(request_id),
        "canonical_export_path": TEST_CANONICAL_PATH,
        "expected_filename": TEST_FILENAME,
        "expected_sha256": TEST_SHA256,
        "expected_dimensions": TEST_DIMENSIONS,
        "captured_at": int(time.time()),
    }
    result.update(overrides)
    return result


class _FakeRunner:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def __call__(self, command, timeout=30):
        self.calls.append((command, timeout))
        for key, value in self.mapping.items():
            if key in command:
                return value
        return ""


class CanonicalResultTests(unittest.TestCase):
    def test_unicode_edge_vectors_are_canonicalized(self):
        payload = {
            "emoji": "\U0001f600",
            "separators": "\u2028\u2029",
            "controls": "line\nbreak\ttab\x00end\x1f",
        }
        canonical = ap.canonical_result_json(payload)
        self.assertIn("\U0001f600", canonical)
        self.assertIn("\u2028\u2029", canonical)
        self.assertIn("\\u0000", canonical)

    def test_unpaired_surrogates_are_rejected_before_signing(self):
        for value in ("\ud800", "\udc00", "ok\ud800bad"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ap.AutoXBridgeError):
                    ap.canonical_result_json({"value": value})
                with self.assertRaises(ap.AutoXBridgeError):
                    ap.sign_result({"value": value}, "a" * 64)


class ActivityCanonicalizationTests(unittest.TestCase):
    def test_relative_and_full_component_classes_are_normalized_exactly(self):
        self.assertEqual(
            ap.canonical_activity_component(
                "com.facebook.pages.app/.MainActivity"
            ),
            "com.facebook.pages.app/com.facebook.pages.app.MainActivity",
        )
        self.assertEqual(
            ap.canonical_activity_component(
                "com.facebook.pages.app/"
                "com.facebook.pages.app.composer.activity.edit.base."
                "BizComposerEditActivity"
            ),
            "com.facebook.pages.app/"
            "com.facebook.pages.app.composer.activity.edit.base."
            "BizComposerEditActivity",
        )
        self.assertIsNone(
            ap.canonical_activity_component("com.facebook.pages.app")
        )


class DetectionTests(unittest.TestCase):
    def test_detect_environment_success(self):
        runner = _FakeRunner({
            "pm list packages": "package:org.autojs.autoxjs.v6\n",
            "versionName": "    versionName=6.5.5\n",
            "settings get secure enabled_accessibility_services":
                "org.autojs.autoxjs.v6/com.stardust.autojs.core.accessibility.AccessibilityService\n",
            "settings get secure accessibility_enabled": "1\n",
            "dumpsys accessibility": "Enabled services:{{org.autojs.autoxjs.v6/com.stardust.autojs.core.accessibility.AccessibilityService}}\n",
        })
        result = ap.detect_environment(runner, REQUIRED_API_PROBE)
        self.assertTrue(result["ok"])
        self.assertEqual(result["version_name"], "6.5.5")
        self.assertTrue(result["accessibility_enabled"])
        self.assertTrue(result["service_bound"])

    def test_detect_environment_fails_when_autox_missing(self):
        runner = _FakeRunner({"pm list packages": "package:com.termux\n"})
        result = ap.detect_environment(runner, REQUIRED_API_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("AUTOX_NOT_INSTALLED", result["errors"])

    def test_detect_environment_fails_when_accessibility_disabled(self):
        runner = _FakeRunner({
            "pm list packages": "package:org.autojs.autoxjs.v6\n",
            "versionName": "versionName=6.5.5\n",
            "settings get secure enabled_accessibility_services": "null\n",
            "settings get secure accessibility_enabled": "0\n",
            "dumpsys accessibility": "Enabled services:{}\n",
        })
        result = ap.detect_environment(runner, REQUIRED_API_PROBE)
        self.assertFalse(result["ok"])
        self.assertIn("AUTOX_ACCESSIBILITY_DISABLED", result["errors"])

    def test_verify_api_probe_requires_all_apis(self):
        probe = dict(REQUIRED_API_PROBE)
        probe.pop("click")
        self.assertFalse(ap.verify_api_probe(probe)["ok"])
        self.assertTrue(ap.verify_api_probe(REQUIRED_API_PROBE)["ok"])

    def test_load_api_probe_reads_json_and_fails_soft(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "probe.json"
            path.write_text(json.dumps(REQUIRED_API_PROBE))
            self.assertEqual(ap.load_api_probe(path), REQUIRED_API_PROBE)
            self.assertIsNone(ap.load_api_probe(Path(td) / "missing.json"))


class BridgeTests(unittest.TestCase):
    _request = staticmethod(_valid_request)
    _result = staticmethod(_valid_result)

    def setUp(self):
        verifier = mock.patch.object(
            ap,
            "verify_installed_autox_script",
            return_value={"sha256": ap.audited_script_sha256()},
        )
        verifier.start()
        self.addCleanup(verifier.stop)

    def _sign_result_for(self, bridge, signing_request_id, result):
        staged = bridge._staged_scripts[signing_request_id]
        result["script_source"] = staged["device_path"]
        result["script_sha256"] = staged["sha256"]
        secret = bridge._control_secrets[signing_request_id]
        return ap.sign_result(result, secret)

    def _signed_result(self, bridge, request_id, **overrides):
        result = self._result(request_id, **overrides)
        return self._sign_result_for(bridge, request_id, result)

    def test_start_writes_request_and_launches_exact_script_source(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            runner = _FakeRunner()
            launches = []

            def launcher(script_path, request_path, timeout=30, control_secret=None,
                         result_path=None, control_path=None):
                launches.append((
                    script_path, request_path, timeout, control_secret,
                    result_path, control_path,
                ))
                return {"ok": True}

            bridge = ap.AutoXBridge(
                root=root,
                device_runner=runner,
                script_launcher=launcher,
            )
            request = self._request()
            bridge.start(request)
            written = json.loads(
                bridge.request_path_for(request["request_id"]).read_text()
            )
            self.assertEqual(written, request)
            self.assertEqual(len(launches), 1)
            (
                script_path, request_path, _timeout, control_secret,
                result_path, control_path,
            ) = launches[0]
            self.assertRegex(
                Path(script_path).name,
                r"^socialai_autox_picker_[0-9a-f]{32}\.js$",
            )
            self.assertEqual(Path(script_path).parent.name, "scripts")
            self.assertTrue(request_path.endswith(ap.REQUEST_NAME))
            self.assertIn("/transactions/", request_path)
            self.assertTrue(result_path.endswith(ap.RESULT_NAME))
            self.assertTrue(control_path.endswith(ap.CONTROL_NAME))
            # The explicit MBS intent clears its own task. No process is
            # force-stopped: doing so to AutoX would revoke MediaProjection
            # consent and unbind accessibility.
            self.assertFalse(any(
                "force-stop" in cmd for cmd, _ in runner.calls
            ))
            self.assertEqual(
                request["launch_intent"]["flags"],
                ["NEW_TASK", "CLEAR_TASK"],
            )
            self.assertEqual(request["canonical_export_path"], TEST_CANONICAL_PATH)
            self.assertEqual(request["guard"]["canonical_export_path"], TEST_CANONICAL_PATH)
            self.assertEqual(request["guard"]["expected_filename"], TEST_FILENAME)
            self.assertEqual(request["guard"]["expected_sha256"], TEST_SHA256)
            self.assertEqual(request["guard"]["expected_dimensions"], TEST_DIMENSIONS)
            self.assertNotIn("control_secret", written)
            self.assertRegex(control_secret, r"^[0-9a-f]{64}$")

    def test_concurrent_starts_keep_request_result_and_control_isolated(self):
        first_launch_started = threading.Event()
        release_first_read = threading.Event()
        launches = []
        launch_errors = []

        def launcher(script_path, request_path, timeout=30, control_secret=None,
                     result_path=None, control_path=None):
            request_id = Path(request_path).parent.name
            local_request = (
                Path(td) / "transactions" / request_id / ap.REQUEST_NAME
            )
            entry = {
                "request_id": request_id,
                "request_path": request_path,
                "result_path": result_path,
                "control_path": control_path,
            }
            launches.append(entry)
            if request_id == "request-concurrent-first-0001":
                first_launch_started.set()
                if not release_first_read.wait(5):
                    raise RuntimeError("first read was not released")
            observed = json.loads(local_request.read_text())
            entry["observed_request_id"] = observed["request_id"]

        with TemporaryDirectory() as td:
            bridge = ap.AutoXBridge(
                root=Path(td),
                device_runner=_FakeRunner(),
                script_launcher=launcher,
            )

            def start_first():
                try:
                    bridge.start(self._request("request-concurrent-first-0001"))
                except Exception as error:  # pragma: no cover - asserted below
                    launch_errors.append(error)

            with mock.patch.object(ap.time, "sleep", return_value=None):
                worker = threading.Thread(target=start_first)
                worker.start()
                self.assertTrue(first_launch_started.wait(5))
                bridge.start(self._request("request-concurrent-second-0001"))
                release_first_read.set()
                worker.join(5)

            self.assertFalse(worker.is_alive())
            self.assertEqual(launch_errors, [])
            self.assertEqual(len(launches), 2)
            first = next(
                item for item in launches
                if item["request_id"] == "request-concurrent-first-0001"
            )
            second = next(
                item for item in launches
                if item["request_id"] == "request-concurrent-second-0001"
            )
            self.assertEqual(first["observed_request_id"], first["request_id"])
            self.assertEqual(second["observed_request_id"], second["request_id"])
            for key in ("request_path", "result_path", "control_path"):
                self.assertNotEqual(first[key], second[key])
                self.assertTrue(first[key])
                self.assertTrue(second[key])
            first_control = json.loads(
                (
                    Path(td)
                    / "transactions"
                    / first["request_id"]
                    / ap.CONTROL_NAME
                ).read_text()
            )
            self.assertEqual(
                first_control["request_id"], first["request_id"]
            )

    def test_reviewed_script_digest_is_pinned_not_recomputed(self):
        self.assertRegex(ap.REVIEWED_PICKER_SCRIPT_SHA256, r"^[0-9a-f]{64}$")
        self.assertEqual(
            hashlib.sha256(ap.REPOSITORY_SCRIPT_PATH.read_bytes()).hexdigest(),
            ap.REVIEWED_PICKER_SCRIPT_SHA256,
        )
        with TemporaryDirectory() as td:
            altered = Path(td) / "altered.js"
            altered.write_bytes(ap.REPOSITORY_SCRIPT_PATH.read_bytes() + b"\n")
            with self.assertRaises(ap.AutoXBridgeError):
                ap.stage_audited_autox_script(Path(td) / "bridge", altered)

    def test_capture_screenshot_copies_the_exact_fixed_capture_bytes(self):
        with TemporaryDirectory() as td:
            root = Path(td) / "bridge"
            source = Path(td) / "fixed-capture.png"
            requested = root / "evidence" / "requested.png"
            source.write_bytes(b"captured-screenshot-bytes")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()

            def runner(command, timeout=30):
                self.assertIn("screencap -p /sdcard/socialai_zero_capture.png", command)
                return f"{digest}  /sdcard/socialai_zero_capture.png\n"

            bridge = ap.AutoXBridge(root=root, device_runner=runner)
            with mock.patch("android_control.SHARED_SCREENSHOT", source):
                captured = bridge.capture_screenshot(requested)
            self.assertEqual(captured, requested.resolve())
            self.assertEqual(requested.read_bytes(), source.read_bytes())

    def test_staged_scripts_are_unique_exact_hash_and_owner_only(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            first, first_hash = ap.stage_audited_autox_script(root)
            second, second_hash = ap.stage_audited_autox_script(root)
            self.assertNotEqual(first, second)
            self.assertEqual(first_hash, second_hash)
            self.assertEqual(first_hash, ap.audited_script_sha256())
            self.assertRegex(first.name, r"^socialai_autox_picker_[0-9a-f]{32}\.js$")
            self.assertEqual(stat.S_IMODE(first.stat().st_mode) & 0o077, 0)

    def test_bridge_cleans_staged_script_after_flow_completion(self):
        with TemporaryDirectory() as td:
            bridge = ap.AutoXBridge(
                root=Path(td),
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-cleanup-0001"
            bridge.start(self._request(request_id))
            staged = Path(bridge._staged_scripts[request_id]["path"])
            self.assertTrue(staged.is_file())
            self.assertTrue(bridge.cleanup_staged_script(request_id))
            self.assertFalse(staged.exists())

    def test_start_signals_prior_script_to_stop_with_authenticated_control(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            bridge.start(self._request("prior-request-0001"))
            bridge.start(self._request("new-request-0001"))
            control = json.loads(
                bridge.control_path_for("prior-request-0001").read_text()
            )
            self.assertEqual(control["request_id"], "prior-request-0001")
            self.assertEqual(control["action"], "stop")
            self.assertEqual(control["phase"], "STOP")
            self.assertEqual(control["source"], ap.PICKER_SOURCE)
            self.assertEqual(control["guard"], _test_guard("prior-request-0001"))
            self.assertNotIn("control_secret", control)
            secret = bridge._control_secrets["prior-request-0001"]
            self.assertTrue(ap.verify_control_signature(control, secret))

    def test_start_rejects_foreign_source_command_or_guard(self):
        variants = []
        request = self._request()
        request["source"] = "foreign"
        variants.append(request)
        request = self._request()
        request["command"] = "publish"
        variants.append(request)
        request = self._request()
        request["guard"]["album"] = "Camera"
        variants.append(request)
        request = self._request()
        request["guard"]["unexpected"] = "value"
        variants.append(request)
        request = self._request()
        request["unexpected_command"] = "publish"
        variants.append(request)
        for invalid in variants:
            with self.subTest(source=invalid.get("source"), command=invalid.get("command")):
                with TemporaryDirectory() as td:
                    bridge = ap.AutoXBridge(
                        root=Path(td),
                        device_runner=_FakeRunner(),
                        script_launcher=lambda *args, **kwargs: {"ok": True},
                    )
                    with self.assertRaises(ap.AutoXBridgeError):
                        bridge.start(invalid)

    def test_wait_for_result_rejects_stale_request_id(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-0001"
            bridge.start(self._request(request_id))
            bridge.result_path_for(request_id).write_text(json.dumps(
                self._sign_result_for(
                    bridge,
                    request_id,
                    self._result("old-request-0001"),
                )
            ))
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.wait_for_result(request_id, timeout=1, poll_interval=0.05)

    def test_wait_for_step_rejects_stale_matching_envelope(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request = self._request("request-stale-0001")
            bridge.start(request)
            stale = self._signed_result(
                bridge,
                request["request_id"],
                step=99,
                captured_at=int(bridge.started_at - 60),
            )
            bridge.result_path_for(request["request_id"]).write_text(
                json.dumps(stale)
            )
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.wait_for_step(
                    request["request_id"],
                    0,
                    timeout=0.2,
                    poll_interval=0.01,
                )

    def test_wait_for_result_accepts_fresh_matching_result(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-0002"
            bridge.start(self._request(request_id))
            expected = self._signed_result(bridge, request_id)
            bridge.result_path_for(request_id).write_text(json.dumps(expected))
            self.assertEqual(
                bridge.wait_for_result(request_id, timeout=1, poll_interval=0.05),
                expected,
            )

    def test_signed_screenshot_digest_is_required_and_recomputed(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-screenshot-digest-0001"
            bridge.start(self._request(request_id))
            screenshot = root / "observation.png"
            screenshot.write_bytes(b"signed-screenshot")
            digest = hashlib.sha256(screenshot.read_bytes()).hexdigest()
            missing = self._signed_result(
                bridge,
                request_id,
                step=1,
                screenshot=str(screenshot),
            )
            bridge.result_path_for(request_id).write_text(json.dumps(missing))
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("SCREENSHOT_HASH", str(raised.exception))

    def test_signed_screenshot_replacement_is_rejected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-screenshot-replaced-0001"
            bridge.start(self._request(request_id))
            screenshot = root / "observation.png"
            screenshot.write_bytes(b"signed-screenshot")
            digest = hashlib.sha256(screenshot.read_bytes()).hexdigest()
            replaced = self._signed_result(
                bridge,
                request_id,
                step=1,
                screenshot=str(screenshot),
                screenshot_sha256=digest,
            )
            screenshot.write_bytes(b"replaced-screenshot")
            bridge.result_path_for(request_id).write_text(json.dumps(replaced))
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("SCREENSHOT_HASH", str(raised.exception))

    def test_forged_failed_result_is_rejected_before_acceptance(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-forged-0001"
            bridge.start(self._request(request_id))
            forged = self._signed_result(
                bridge,
                request_id,
                step=1,
                stage="FAILED",
                error_code="AUTHENTICATED_FAILURE",
            )
            # Tamper with a semantic field after signing.
            forged["error_code"] = "FORGED_FAILURE"
            bridge.result_path_for(request_id).write_text(json.dumps(forged))
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("SIGNATURE_INVALID", str(raised.exception))

    def test_forged_foreign_request_id_is_authentication_failure(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-forged-envelope-0001"
            bridge.start(self._request(request_id))
            forged = self._signed_result(bridge, request_id, step=1)
            forged["request_id"] = "foreign-request-0001"
            bridge.result_path_for(request_id).write_text(json.dumps(forged))
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("SIGNATURE_INVALID", str(raised.exception))

    def test_authenticated_future_result_is_rejected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-future-0001"
            bridge.start(self._request(request_id))
            future = self._signed_result(
                bridge,
                request_id,
                step=1,
                captured_at=int(time.time()) + 60,
            )
            bridge.result_path_for(request_id).write_text(json.dumps(future))
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("STALE_AUTOX_RESULT", str(raised.exception))

    def test_result_replay_is_rejected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-replay-0001"
            bridge.start(self._request(request_id))
            result = self._signed_result(bridge, request_id, step=1)
            bridge.result_path_for(request_id).write_text(json.dumps(result))
            self.assertEqual(
                bridge.wait_for_result(request_id, timeout=0.2, poll_interval=0.01),
                result,
            )
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_result(request_id, timeout=0.2, poll_interval=0.01)
            self.assertIn("REPLAYED", str(raised.exception))

    def test_result_replay_is_rejected_while_waiting_for_next_step(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request_id = "request-step-replay-0001"
            bridge.start(self._request(request_id))
            result = self._signed_result(bridge, request_id, step=1)
            bridge.result_path_for(request_id).write_text(json.dumps(result))
            self.assertEqual(
                bridge.wait_for_step(
                    request_id, 0, timeout=0.2, poll_interval=0.01,
                ),
                result,
            )
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.wait_for_step(
                    request_id, 1, timeout=0.2, poll_interval=0.01,
                )
            self.assertIn("REPLAYED", str(raised.exception))

    def test_controls_are_request_source_command_and_guard_bound(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request = self._request("request-control-0001")
            bridge.start(request)
            bridge.write_control(
                request["request_id"],
                "tap_text",
                phase="ALBUM_DROPDOWN_READY",
                semantic="album_select",
                text="SocialAI-Zero",
            )
            control = json.loads(
                bridge.control_path_for(request["request_id"]).read_text()
            )
            self.assertEqual(control["request_id"], request["request_id"])
            self.assertEqual(control["source"], ap.PICKER_SOURCE)
            self.assertEqual(control["command"], "tap_text")
            self.assertEqual(control["guard"], request["guard"])

            with self.assertRaises(ap.AutoXBridgeError):
                bridge.write_control(
                    request["request_id"],
                    "tap_text",
                    phase="ALBUM_DROPDOWN_READY",
                    semantic="album_select",
                    text="Camera",
                    bounds=[10, 120, 100, 180],
                )
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.write_control(
                    request["request_id"],
                    "shell",
                    command="rm -rf /",
                )
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.write_control(
                    "foreign-request-0001",
                    "continue",
                    phase="AUTOX_READY",
                )

    def test_controls_are_hmac_bound_and_never_persist_the_secret(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request = self._request("request-auth-0001")
            bridge.start(request)
            bridge.write_control(
                request["request_id"],
                "tap_bounds",
                phase="PICKER_READY",
                semantic="album_dropdown",
                bounds=[186, 1245, 231, 1288],
            )
            control = json.loads(
                bridge.control_path_for(request["request_id"]).read_text()
            )
            secret = bridge._control_secrets[request["request_id"]]
            self.assertNotIn("control_secret", control)
            self.assertNotIn(secret, json.dumps(control))
            self.assertTrue(ap.verify_control_signature(control, secret))
            forged = dict(control)
            forged["phase"] = "FINAL"
            self.assertFalse(ap.verify_control_signature(forged, secret))
            forged = dict(control)
            forged["bounds"] = [10, 2100, 100, 2200]
            self.assertFalse(ap.verify_control_signature(forged, secret))

    def test_controls_reject_wrong_phase_action_and_publication_semantics(self):
        with TemporaryDirectory() as td:
            bridge = ap.AutoXBridge(
                root=Path(td),
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request = self._request("request-semantic-0001")
            bridge.start(request)
            invalid_controls = (
                dict(
                    action="tap_bounds",
                    phase="FINAL",
                    semantic="album_dropdown",
                    bounds=[186, 1245, 231, 1288],
                ),
                dict(
                    action="tap_bounds",
                    phase="PICKER_READY",
                    semantic="publish",
                    bounds=[186, 1245, 231, 1288],
                ),
                dict(
                    action="tap_text",
                    phase="ALBUM_DROPDOWN_READY",
                    semantic="caption",
                    text="SocialAI-Zero",
                    bounds=[10, 120, 100, 180],
                ),
                dict(
                    action="confirm",
                    phase="IMAGE_SELECTED",
                    semantic="publish",
                ),
            )
            for invalid in invalid_controls:
                with self.subTest(invalid=invalid):
                    with self.assertRaises(ap.AutoXBridgeError):
                        bridge.write_control(
                            request["request_id"], **invalid
                        )

    def test_script_integrity_mismatch_fails_before_launch(self):
        with TemporaryDirectory() as td:
            launches = []

            def verifier(_path):
                raise ap.AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")

            bridge = ap.AutoXBridge(
                root=Path(td),
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: launches.append(args),
                script_verifier=verifier,
            )
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.start(self._request("request-integrity-0001"))
            self.assertEqual(launches, [])

    def test_wait_for_step_rejects_foreign_result_envelope(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            bridge = ap.AutoXBridge(
                root=root,
                device_runner=_FakeRunner(),
                script_launcher=lambda *args, **kwargs: {"ok": True},
            )
            request = self._request("request-step-0001")
            bridge.start(request)
            bridge.result_path_for(request["request_id"]).write_text(json.dumps(
                self._sign_result_for(
                    bridge,
                    request["request_id"],
                    self._result("foreign-request-0001", step=99),
                )
            ))
            with self.assertRaises(ap.AutoXBridgeError):
                bridge.wait_for_step(
                    request["request_id"],
                    0,
                    timeout=0.2,
                    poll_interval=0.01,
                )

    def test_media_projection_approval_taps_exact_start_now(self):
        xml = """<hierarchy><node text="Start recording or casting with Autox.js v6?" bounds="[103,951][977,1123]"/>
<node text="Cancel" clickable="true" bounds="[103,1503][303,1626]"/>
<node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1503][977,1626]"/></hierarchy>"""
        runner = _FakeRunner({
            "dumpsys window": "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/com.android.systemui.media.MediaProjectionPermissionActivity}\n",
            "uiautomator dump": xml,
        })
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        approved = bridge.approve_media_projection(timeout=2, poll_interval=0.05)
        self.assertTrue(approved)
        self.assertTrue(any("input tap 853 1564" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_requires_focused_permission_activity(self):
        xml = '<hierarchy><node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1503][977,1626]"/></hierarchy>'
        runner = _FakeRunner({
            "dumpsys window": "mCurrentFocus=null\n",
            "uiautomator dump": xml,
        })
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertFalse(bridge.approve_media_projection(timeout=0.3, poll_interval=0.05))
        self.assertFalse(any("input tap" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_rejects_foreign_node_package(self):
        xml = (
            '<hierarchy><node text="Start now" '
            'package="com.example.foreign" clickable="true" '
            'bounds="[730,1503][977,1626]"/></hierarchy>'
        )
        focus = (
            "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/"
            "com.android.systemui.media.MediaProjectionPermissionActivity}\n"
        )
        runner = _FakeRunner({
            "dumpsys window": focus,
            "uiautomator dump": xml,
        })
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        with self.assertRaises(ap.AutoXBridgeError):
            bridge.approve_media_projection(timeout=0.3, poll_interval=0.05)
        self.assertFalse(any("input tap" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_rejects_foreign_focus_activity(self):
        xml = (
            '<hierarchy><node text="Start now" '
            'package="com.android.systemui" clickable="true" '
            'bounds="[730,1503][977,1626]"/></hierarchy>'
        )
        runner = _FakeRunner({
            "dumpsys window": (
                "mCurrentFocus=Window{u0 u0 com.example.foreign/"
                "com.example.foreign.MediaProjectionPermissionActivity}\n"
            ),
            "uiautomator dump": xml,
        })
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertFalse(
            bridge.approve_media_projection(timeout=0.3, poll_interval=0.05)
        )
        self.assertFalse(any("input tap" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_fails_when_prompt_never_appears(self):
        runner = _FakeRunner({"dumpsys window": "mCurrentFocus=null\n"})
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertFalse(
            bridge.approve_media_projection(timeout=0.3, poll_interval=0.05)
        )
        self.assertFalse(any("input tap" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_retries_transient_shizuku_errors(self):
        xml = """<hierarchy>
<node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1503][977,1626]"/></hierarchy>"""
        focus = (
            "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/"
            "com.android.systemui.media.MediaProjectionPermissionActivity}\n"
        )

        class FlakyRunner:
            def __init__(self):
                self.calls = []
                self.focus_calls = 0

            def __call__(self, command, timeout=30):
                self.calls.append(command)
                if "dumpsys window" in command:
                    self.focus_calls += 1
                    if self.focus_calls == 1:
                        raise RuntimeError("Shizuku request timeout")
                    return focus
                if "uiautomator dump" in command:
                    return xml
                return ""

        runner = FlakyRunner()
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertTrue(
            bridge.approve_media_projection(timeout=2, poll_interval=0.05)
        )
        self.assertTrue(any("input tap 853 1564" in cmd for cmd in runner.calls))

    def test_media_projection_approval_retries_partial_hierarchy(self):
        good_xml = """<hierarchy>
<node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1503][977,1626]"/></hierarchy>"""
        focus = (
            "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/"
            "com.android.systemui.media.MediaProjectionPermissionActivity}\n"
        )

        class FlakyRunner:
            def __init__(self):
                self.calls = []
                self.dump_calls = 0

            def __call__(self, command, timeout=30):
                self.calls.append(command)
                if "dumpsys window" in command:
                    return focus
                if "uiautomator dump" in command:
                    self.dump_calls += 1
                    return "<hierarchy><node text='Start" if self.dump_calls == 1 else good_xml
                return ""

        runner = FlakyRunner()
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertTrue(
            bridge.approve_media_projection(timeout=2, poll_interval=0.05)
        )
        self.assertGreaterEqual(runner.dump_calls, 2)
        self.assertTrue(any("input tap 853 1564" in cmd for cmd in runner.calls))

    def test_media_projection_approval_accepts_complete_node_in_partial_dump(self):
        focus = (
            "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/"
            "com.android.systemui.media.MediaProjectionPermissionActivity}\n"
        )
        partial = ('<hierarchy><node text="Autox.js v6 will have access" '
                   'bounds="[103,1164][977,1421]"><node text="Start now" '
                   'package="com.android.systemui" clickable="true" '
                   'bounds="[730,1503][977,1626]"/>')
        runner = _FakeRunner({"dumpsys window": focus, "uiautomator dump": partial})
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        self.assertTrue(bridge.approve_media_projection(timeout=1, poll_interval=0.05))
        self.assertTrue(any("input tap 853 1564" in cmd for cmd, _ in runner.calls))

    def test_media_projection_visible_prompt_timeout_fails_closed(self):
        focus = (
            "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/"
            "com.android.systemui.media.MediaProjectionPermissionActivity}\n"
        )
        runner = _FakeRunner({"dumpsys window": focus, "uiautomator dump": ""})
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        with self.assertRaises(ap.AutoXBridgeError) as raised:
            bridge.approve_media_projection(timeout=0.3, poll_interval=0.05)
        self.assertIn("MEDIA_PROJECTION_APPROVAL_TIMEOUT", str(raised.exception))
        self.assertFalse(any("input tap" in cmd for cmd, _ in runner.calls))

    def test_media_projection_approval_refuses_ambiguous_button(self):
        xml = """<hierarchy>
<node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1503][977,1626]"/>
<node text="Start now" package="com.android.systemui" clickable="true" bounds="[730,1700][977,1820]"/></hierarchy>"""
        runner = _FakeRunner({
            "dumpsys window": "mCurrentFocus=Window{u0 Sys2017:com.android.systemui/com.android.systemui.media.MediaProjectionPermissionActivity}\n",
            "uiautomator dump": xml,
        })
        bridge = ap.AutoXBridge(root=Path("."), device_runner=runner)
        with self.assertRaises(ap.AutoXBridgeError):
            bridge.approve_media_projection(timeout=1, poll_interval=0.05)

    def test_capture_screenshot_rejects_shell_metacharacter_path(self):
        with TemporaryDirectory() as td:
            runner = _FakeRunner()
            bridge = ap.AutoXBridge(
                root=Path(td),
                device_runner=runner,
            )
            malicious = Path(td) / "capture; touch injected.png"
            with self.assertRaises(ap.AutoXBridgeError) as raised:
                bridge.capture_screenshot(malicious)
            self.assertIn("SCREENSHOT_PATH_INVALID", str(raised.exception))
            self.assertEqual(runner.calls, [])
            self.assertFalse((Path(td) / "injected").exists())

    def test_restricted_bridge_rejects_unknown_operation(self):
        with self.assertRaises(ap.AutoXBridgeError):
            ap.restricted_prepare({"operation": "shell", "command": "rm -rf /"})


class ResultValidationTests(unittest.TestCase):
    REQUEST_ID = "request-0001"

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.picker_path = root / "picker.png"
        self.composer_path = root / "composer.png"
        self.picker_path.write_bytes(b"picker-evidence")
        self.composer_path.write_bytes(b"composer-evidence")
        self.picker_sha256 = hashlib.sha256(
            self.picker_path.read_bytes()
        ).hexdigest()
        self.composer_sha256 = hashlib.sha256(
            self.composer_path.read_bytes()
        ).hexdigest()

    def _result(self, **overrides):
        result = {
            "request_id": self.REQUEST_ID,
            "source": ap.PICKER_SOURCE,
            "command": ap.PICKER_COMMAND,
            "guard": _test_guard(self.REQUEST_ID),
            "canonical_export_path": TEST_CANONICAL_PATH,
            "expected_filename": TEST_FILENAME,
            "expected_sha256": TEST_SHA256,
            "expected_dimensions": TEST_DIMENSIONS,
            "captured_at": int(time.time()),
            "sequence": [
                "IMAGE_PREPARED", "MEDIASTORE_VERIFIED", "MBS_LAUNCHED", "PICKER_OPENED",
                "ALBUM_DROPDOWN_OPENED", "SOCIALAI_ZERO_ALBUM_SELECTED", "EXPECTED_IMAGE_FOUND",
                "EXPECTED_IMAGE_TAPPED", "EXPECTED_IMAGE_SELECTED",
                "IMAGE_ATTACHMENT_VERIFIED",
            ],
            "album": "SocialAI-Zero",
            "activity": "com.facebook.pages.app/com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity",
            "screenshots": {
                "picker": str(self.picker_path),
                "composer": str(self.composer_path),
            },
            "screenshot_hashes": {
                "picker": self.picker_sha256,
                "composer": self.composer_sha256,
            },
            "match": {
                "status": "UNIQUE_MATCH",
                "bounds": [100, 200, 340, 440],
                "score": 0.98,
                "runner_up_score": 0.42,
                "thumbnail_id": "thumb-0",
            },
            "selection": {"tapped": True, "confirmed": True, "returned_to_composer": True},
            "preview": {"verified": True, "score": 0.97, "bounds": [300, 600, 780, 1000]},
            "error_code": None,
        }
        result.update(overrides)
        return result

    def test_valid_result_allows_caption_entry(self):
        validated = ap.validate_result(
            self._result(),
            request_id=self.REQUEST_ID,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertTrue(validated["ok"])
        self.assertTrue(validated["allow_caption_entry"])
        self.assertEqual(validated["status"], "IMAGE_ATTACHMENT_VERIFIED")

    def test_result_cannot_authorize_itself_without_the_request_guard(self):
        validated = ap.validate_result(self._result())
        self.assertFalse(validated["ok"])
        self.assertFalse(validated["allow_caption_entry"])
        self.assertIn("AUTOX_GUARD_MISMATCH", validated["errors"])
        self.assertIn("AUTOX_ATTACHMENT_IDENTITY_MISMATCH", validated["errors"])

    def test_missing_source_command_or_guard_is_rejected(self):
        result = self._result()
        result.pop("source")
        result.pop("command")
        result.pop("guard")
        validated = ap.validate_result(
            result,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertFalse(validated["ok"])
        self.assertIn("AUTOX_SOURCE_MISMATCH", validated["errors"])
        self.assertIn("AUTOX_COMMAND_MISMATCH", validated["errors"])
        self.assertIn("AUTOX_GUARD_MISMATCH", validated["errors"])

    def test_attachment_identity_must_match_the_requested_guard(self):
        for key, value in (
            ("canonical_export_path", "/storage/emulated/0/Pictures/SocialAI-Zero/other.png"),
            ("expected_filename", "other.png"),
            ("expected_sha256", "b" * 64),
            ("expected_dimensions", [32, 32]),
        ):
            with self.subTest(key=key):
                result = self._result(**{key: value})
                validated = ap.validate_result(
                    result,
                    request_id=self.REQUEST_ID,
                    expected_guard=_test_guard(self.REQUEST_ID),
                )
                self.assertFalse(validated["ok"])
                self.assertIn(
                    "AUTOX_ATTACHMENT_IDENTITY_MISMATCH", validated["errors"]
                )

    def test_same_package_wrong_activity_class_is_rejected(self):
        result = self._result(
            activity=(
                "com.facebook.pages.app/.NotBizComposerEditActivity"
            )
        )
        validated = ap.validate_result(
            result,
            request_id=self.REQUEST_ID,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertFalse(validated["ok"])
        self.assertIn("ACTIVITY_NOT_COMPOSER", validated["errors"])

    def test_wrong_album_rejected(self):
        result = self._result(album="Camera")
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertIn("WRONG_ALBUM", validated["errors"])

    def test_ambiguous_match_rejected(self):
        result = self._result(match={"status": "AMBIGUOUS", "score": 0.98, "runner_up_score": 0.97})
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertIn("AMBIGUOUS_THUMBNAIL", validated["errors"])

    def test_picker_change_after_match_rejected(self):
        result = self._result(screenshots_changed_after_match=True)
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertIn("PICKER_CHANGED_AFTER_MATCH", validated["errors"])

    def test_selection_tap_is_not_attachment_proof(self):
        result = self._result(preview={"verified": False, "reason": "missing"})
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertFalse(validated["allow_caption_entry"])
        self.assertIn("COMPOSER_PREVIEW_NOT_VERIFIED", validated["errors"])

    def test_picker_closure_is_not_attachment_proof(self):
        result = self._result(selection={"tapped": True, "confirmed": True, "returned_to_composer": True}, preview=None)
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertFalse(validated["allow_caption_entry"])

    def test_preview_mismatch_blocks_caption(self):
        result = self._result(preview={"verified": False, "score": 0.3})
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertFalse(validated["allow_caption_entry"])

    def test_post_attachment_or_publish_gate_is_rejected(self):
        for forbidden_step in ("MBS_HANDOFF_VERIFIED", "PUBLISH"):
            with self.subTest(forbidden_step=forbidden_step):
                result = self._result(
                    sequence=[
                        "IMAGE_PREPARED", "MEDIASTORE_VERIFIED", "MBS_LAUNCHED",
                        "PICKER_OPENED", "ALBUM_DROPDOWN_OPENED",
                        "SOCIALAI_ZERO_ALBUM_SELECTED", "EXPECTED_IMAGE_FOUND",
                        "EXPECTED_IMAGE_TAPPED", "EXPECTED_IMAGE_SELECTED",
                        "IMAGE_ATTACHMENT_VERIFIED",
                        forbidden_step,
                    ],
                )
                validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
                self.assertFalse(validated["ok"])
                self.assertIn("AUTOX_PUBLISH_GATE_FORBIDDEN", validated["errors"])

    def test_caption_entry_before_attachment_rejected(self):
        result = self._result(sequence=[
            "IMAGE_PREPARED", "MEDIASTORE_VERIFIED", "MBS_LAUNCHED", "PICKER_OPENED",
            "CAPTION_ENTRY_STARTED", "IMAGE_ATTACHMENT_VERIFIED",
        ])
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertIn("OUT_OF_ORDER_SEQUENCE", validated["errors"])

    def test_screenshot_digest_is_recomputed_and_mismatch_fails(self):
        result = self._result()
        result["screenshot_hashes"]["picker"] = "f" * 64
        validated = ap.validate_result(
            result,
            request_id=self.REQUEST_ID,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertFalse(validated["ok"])
        self.assertIn("SCREENSHOT_HASH_MISMATCH", validated["errors"])

    def test_missing_local_screenshot_evidence_fails(self):
        result = self._result()
        self.picker_path.unlink()
        validated = ap.validate_result(
            result,
            request_id=self.REQUEST_ID,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertFalse(validated["ok"])
        self.assertIn("SCREENSHOT_EVIDENCE_MISSING", validated["errors"])

    def test_sequence_validation_uses_observed_order(self):
        result = self._result(sequence=[
            "IMAGE_PREPARED", "MEDIASTORE_VERIFIED", "PICKER_OPENED",
            "MBS_LAUNCHED", "ALBUM_DROPDOWN_OPENED",
            "SOCIALAI_ZERO_ALBUM_SELECTED", "EXPECTED_IMAGE_FOUND",
            "EXPECTED_IMAGE_TAPPED", "EXPECTED_IMAGE_SELECTED",
            "IMAGE_ATTACHMENT_VERIFIED",
        ])
        validated = ap.validate_result(
            result,
            request_id=self.REQUEST_ID,
            expected_guard=_test_guard(self.REQUEST_ID),
        )
        self.assertFalse(validated["ok"])
        self.assertIn("OUT_OF_ORDER_SEQUENCE", validated["errors"])

    def test_stale_result_rejected(self):
        result = self._result(captured_at=time.time() - 600)
        validated = ap.validate_result(
                result,
                request_id=self.REQUEST_ID,
                expected_guard=_test_guard(self.REQUEST_ID),
            )
        self.assertFalse(validated["ok"])
        self.assertIn("STALE_RESULT", validated["errors"])


class MediaStoreRegistrationTests(unittest.TestCase):
    class SequenceRunner:
        def __init__(self, outputs):
            self.outputs = list(outputs)
            self.calls = []

        def __call__(self, command, timeout=30):
            self.calls.append(command)
            return self.outputs.pop(0) if self.outputs else ""

    @staticmethod
    def _fixture(root):
        from PIL import Image

        root.mkdir(parents=True, exist_ok=True)
        path = root / "socialai_fixture.png"
        Image.new("RGB", (16, 16), (12, 34, 56)).save(path)
        return path

    def _row(self, path, width=16, height=16):
        return (
            f"Row: 0 _id=1000000999, _display_name={path.name}, _data={path}, "
            f"mime_type=image/png, width={width}, height={height}, "
            f"_size={path.stat().st_size}, relative_path=Pictures/SocialAI-Zero/, is_pending=0"
        )

    def test_register_mediastore_inserts_and_verifies(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album)
            runner = self.SequenceRunner(["", "", self._row(path)])
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": digest,
                }, device_runner=runner)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["status"], "MEDIA_REGISTERED")
            self.assertTrue(any("content insert" in cmd for cmd in runner.calls))

    def test_register_mediastore_requires_valid_expected_hash(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album)
            runner = self.SequenceRunner([])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(
                result["error_code"], "MEDIASTORE_EXPECTED_HASH_REQUIRED"
            )
            self.assertEqual(runner.calls, [])

    def test_register_mediastore_rejects_duplicate_rows(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album)
            runner = self.SequenceRunner([
                self._row(path) + "\n" + self._row(path).replace("_id=1000000999", "_id=1000001000"),
            ])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "MEDIASTORE_AMBIGUOUS")

    def test_register_mediastore_rejects_metadata_mismatch(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album)
            runner = self.SequenceRunner([self._row(path, width=99)])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "MEDIASTORE_IDENTITY_MISMATCH")

    def test_register_mediastore_accepts_isolated_temp_source_with_owned_album_row(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            album = root / "Pictures" / "SocialAI-Zero"
            temp_root = root / "bridge" / "tmp"
            path = self._fixture(temp_root)
            album_row_path = album / path.name
            album_row_path.parent.mkdir(parents=True)
            album_row_path.write_bytes(path.read_bytes())
            runner = self.SequenceRunner(["", "", self._row(album_row_path)])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album), \
                 mock.patch.object(ap, "MEDIASTORE_TEMP_ROOT", temp_root):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["status"], "MEDIA_REGISTERED")

    def test_register_mediastore_rejects_temporary_source_when_album_row_bytes_differ(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            album = root / "Pictures" / "SocialAI-Zero"
            temp_root = root / "bridge" / "tmp"
            path = self._fixture(temp_root)
            album_row_path = album / path.name
            album_row_path.parent.mkdir(parents=True)
            changed = bytearray(path.read_bytes())
            changed[-5] = (changed[-5] + 1) % 256
            album_row_path.write_bytes(bytes(changed))
            runner = self.SequenceRunner(["", "", self._row(album_row_path)])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album), \
                 mock.patch.object(ap, "MEDIASTORE_TEMP_ROOT", temp_root):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(
                result["error_code"], "MEDIASTORE_ALBUM_ROW_IDENTITY_MISMATCH"
            )

    def test_register_mediastore_rejects_nested_album_source(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album / "nested")
            runner = self.SequenceRunner([])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "MEDIASTORE_SOURCE_NOT_OWNED")

    def test_register_mediastore_rejects_mime_source_mismatch(self):
        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            path = self._fixture(album)
            runner = self.SequenceRunner([self._row(path)])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "mime_type": "image/jpeg",
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "MEDIASTORE_MIME_SOURCE_MISMATCH")

    def test_register_mediastore_rejects_foreign_same_basename_row(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            album = root / "Pictures" / "SocialAI-Zero"
            foreign = root / "Camera"
            path = self._fixture(album)
            foreign_path = foreign / path.name
            foreign.mkdir(parents=True, exist_ok=True)
            foreign_path.write_bytes(path.read_bytes())
            runner = self.SequenceRunner([self._row(foreign_path)])
            with mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap.restricted_prepare({
                    "operation": "register_mediastore",
                    "candidate": {"id": "cand_test", "fingerprint": "fp"},
                    "shared_path": str(path),
                    "width": 16,
                    "height": 16,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }, device_runner=runner)
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "MEDIASTORE_IDENTITY_MISMATCH")


if __name__ == "__main__":
    unittest.main()
