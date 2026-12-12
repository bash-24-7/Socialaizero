"""Hermetic tests for the Shizuku-free AutoX device agent.

No Android command, AutoX script, or MBS publication is executed. All file and
command boundaries are fakes in temporary directories.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from autox import device_agent as da


SECRET = "AUTOX_AGENT_SECRET_TEST_86420"


class FakeRunner:
    def __init__(self, handler=None):
        self.handler = handler
        self.calls = []

    def __call__(self, argv, timeout=30):
        self.calls.append((list(argv), timeout))
        if self.handler is not None:
            return self.handler(argv, timeout=timeout)
        return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}


class AutoXDeviceAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bridge = self.root / "bridge"
        self.bridge.mkdir()
        self.script = self.root / "agent.js"
        self.script.write_text("// fake agent\n", encoding="utf-8")
        self.runner = FakeRunner()

    def _write_result(self, request_id, operation, **overrides):
        payload = {
            "schema_version": 1,
            "request_id": request_id,
            "operation": operation,
            "status": "OK",
            "error_code": None,
            "data": {},
            "evidence": {},
            "captured_at_ms": da._now_ms(),
        }
        payload.update(overrides)
        (self.bridge / "result.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    def _agent(self, handler=None, **kwargs):
        if handler is not None:
            self.runner = FakeRunner(handler)
        defaults = dict(
            command_runner=self.runner,
            bridge_root=self.bridge,
            script_path=self.script,
            deploy_path=self.root / "deployed_agent.js",
            timeout_seconds=2,
            poll_interval_seconds=0.001,
        )
        defaults.update(kwargs)
        return da.AutoXDeviceAgent(**defaults)

    def _request_id(self):
        request = json.loads((self.bridge / "request.json").read_text())
        return request["request_id"]

    def test_execute_uses_direct_am_start_not_rish(self):
        def handler(argv, timeout=30):
            self._write_result(self._request_id(), "device_state", data={
                "screen_on": True,
                "keyguard_locked": False,
                "keyguard_secure": False,
            })
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}

        agent = self._agent(handler)
        result = agent.execute("device_state")
        self.assertTrue(result["ok"])
        argv = self.runner.calls[0][0]
        self.assertIn("am", argv[0])
        self.assertIn("org.autojs.autoxjs.v6/org.autojs.autojs.external.open.RunIntentActivity", argv)
        self.assertIn("--es", argv)
        self.assertFalse(any("rish" in part for part in argv))
        self.assertFalse(any(part == "-c" for part in argv))

    def test_mismatched_request_id_is_rejected(self):
        def handler(argv, timeout=30):
            self._write_result("wrong-request", "device_state")
            return {"ok": True}

        result = self._agent(handler).execute("device_state")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], da.ERROR_RESULT_REJECTED)

    def test_stale_result_is_rejected(self):
        def handler(argv, timeout=30):
            self._write_result(
                self._request_id(), "device_state",
                captured_at_ms=da._now_ms() - 600000,
            )
            return {"ok": True}

        result = self._agent(handler).execute("device_state")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], da.ERROR_RESULT_STALE)

    def test_ambiguous_result_never_becomes_success(self):
        def handler(argv, timeout=30):
            self._write_result(
                self._request_id(), "tap", status="AMBIGUOUS",
                error_code="TAP_STATE_UNKNOWN",
            )
            return {"ok": True}

        result = self._agent(handler).execute("tap", {"x": 10, "y": 20})
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "AMBIGUOUS")
        self.assertEqual(result["error_code"], "TAP_STATE_UNKNOWN")

    def test_wake_requires_verified_screen_on(self):
        def handler(argv, timeout=30):
            self._write_result(
                self._request_id(), "wake",
                data={"screen_on": False, "method": "device.wakeUp"},
            )
            return {"ok": True}

        result = self._agent(handler).wake()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], da.ERROR_VERIFICATION_FAILED)

    def test_publish_operation_is_rejected_by_whitelist(self):
        result = self._agent().execute("publish", {"candidate_id": "c"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], da.ERROR_OPERATION_FORBIDDEN)
        self.assertEqual(self.runner.calls, [])

    def test_extended_read_only_operations_use_structured_params(self):
        cases = [
            ("system_settings", {"names": ["user_rotation"]},
             lambda agent: agent.system_settings(["user_rotation"])),
            ("keyboard_state", {},
             lambda agent: agent.keyboard_state()),
            ("resolve_launcher_component",
             {"package": "org.autojs.autoxjs.v6"},
             lambda agent: agent.resolve_launcher_component(
                 "org.autojs.autoxjs.v6")),
            ("media_query", {"display_name": "image.png"},
             lambda agent: agent.media_query("image.png")),
        ]
        for operation, expected_params, invoke in cases:
            with self.subTest(operation=operation):
                def responder(argv, timeout=30, operation=operation):
                    self._write_result(self._request_id(), operation, data={})
                    return {"ok": True}

                agent = self._agent(responder)
                result = invoke(agent)
                self.assertTrue(result["ok"])
                request = json.loads(
                    (self.bridge / "request.json").read_text(encoding="utf-8")
                )
                self.assertEqual(request["operation"], operation)
                self.assertEqual(request["params"], expected_params)

    def test_set_text_keeps_sensitive_payload_out_of_request(self):
        def handler(argv, timeout=30):
            self._write_result(
                self._request_id(), "set_text",
                data={"set": True, "text": SECRET},
            )
            return {"ok": True}

        agent = self._agent(handler)
        result = agent.set_text(SECRET)
        request = (self.bridge / "request.json").read_text(encoding="utf-8")
        combined = json.dumps(result) + request
        self.assertTrue(result["ok"])
        self.assertNotIn(SECRET, combined)
        self.assertEqual((self.bridge / "payload.txt").read_text(), SECRET)

    def test_timeout_is_structured_and_never_success(self):
        agent = self._agent(timeout_seconds=0.01, poll_interval_seconds=0.002)
        result = agent.execute("device_state")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], da.ERROR_TIMEOUT)

    def test_secret_is_not_returned_or_persisted(self):
        def handler(argv, timeout=30):
            self._write_result(
                self._request_id(), "set_clipboard",
                data={"set": True, "echoed_text": SECRET},
            )
            return {"ok": True}

        agent = self._agent(handler)
        result = agent.execute("set_clipboard", {"text": SECRET})
        text = json.dumps(result) + (self.bridge / "request.json").read_text()
        self.assertNotIn(SECRET, text)
        self.assertTrue(result["ok"])

    def test_ensure_deployed_copies_and_verifies_script_hash(self):
        agent = self._agent()
        deployed = agent.ensure_deployed()
        self.assertTrue(deployed["deployed"])
        digest = hashlib.sha256(self.script.read_bytes()).hexdigest()
        self.assertEqual(deployed["sha256"], digest)
        again = agent.ensure_deployed()
        self.assertFalse(again["deployed"])

    def test_launch_uri_uses_device_path_for_shared_storage(self):
        shared_download = self.root / "storage" / "shared" / "Download"
        shared_download.mkdir(parents=True)
        deployed = shared_download / "agent.js"
        deployed.write_text("// fake agent\n", encoding="utf-8")
        old = da.DEFAULT_SHARED_DOWNLOAD
        da.DEFAULT_SHARED_DOWNLOAD = shared_download
        self.addCleanup(setattr, da, "DEFAULT_SHARED_DOWNLOAD", old)
        runner = FakeRunner(lambda argv, timeout=30: {"ok": True})
        agent = da.AutoXDeviceAgent(
            command_runner=runner,
            bridge_root=self.bridge,
            script_path=self.script,
            deploy_path=deployed,
            timeout_seconds=0.01,
            poll_interval_seconds=0.001,
        )
        agent.execute("device_state")
        argv = runner.calls[0][0]
        self.assertIn("file:///sdcard/Download/agent.js", argv)

    def test_default_deploy_path_is_content_versioned(self):
        defaults = dict(
            command_runner=self.runner,
            bridge_root=self.bridge,
            script_path=self.script,
            deploy_path=self.root / "socialai_autox_device_agent.js",
            timeout_seconds=2,
            poll_interval_seconds=0.001,
        )
        # Simulate the production default (no explicit deploy path) while
        # keeping the destination inside the temporary directory.
        agent = da.AutoXDeviceAgent(
            command_runner=self.runner,
            bridge_root=self.bridge,
            script_path=self.script,
            deploy_path=defaults["deploy_path"],
        )
        agent._explicit_deploy_path = False
        first = agent.ensure_deployed()
        self.assertTrue(first["deployed"])
        self.assertIn(hashlib.sha256(self.script.read_bytes()).hexdigest()[:12],
                      first["path"])
        self.script.write_text("// changed agent\n", encoding="utf-8")
        second = agent.ensure_deployed()
        self.assertTrue(second["deployed"])
        self.assertNotEqual(first["path"], second["path"])


class CapabilityProbeTests(unittest.TestCase):
    """Hermetic coverage for producer-schema compatibility and fail-closed states."""

    @staticmethod
    def _producer_probe():
        apis = {
            key: "function"
            for key in da.REQUIRED_CAPABILITIES
            if not key.startswith("device.")
        }
        device = {
            key.split(".", 1)[1]: "function"
            for key in da.REQUIRED_CAPABILITIES
            if key.startswith("device.")
        }
        return {
            "schema_version": 1,
            "generated_at_ms": da._now_ms(),
            "package": "org.autojs.autoxjs.v6",
            "APIs": apis,
            "device": device,
        }

    def test_actual_producer_nested_schema_is_supported(self):
        verified = da.verify_capability_probe(self._producer_probe())
        self.assertTrue(verified["ok"])
        self.assertEqual(verified["supported"], list(da.REQUIRED_CAPABILITIES))
        self.assertEqual(verified["missing"], [])
        self.assertEqual(verified[da.CAPABILITY_UNSUPPORTED], {})
        self.assertEqual(verified[da.CAPABILITY_DENIED], {})
        self.assertEqual(verified[da.CAPABILITY_UNKNOWN], {})

    def test_legacy_flat_schema_remains_compatible(self):
        probe = {key: "function" for key in da.REQUIRED_CAPABILITIES}
        verified = da.verify_capability_probe(probe)
        self.assertTrue(verified["ok"])
        self.assertEqual(verified["missing"], [])

    def test_malformed_nested_schema_fails_closed_as_unknown(self):
        verified = da.verify_capability_probe(
            {"APIs": "not-a-map", "device": ["wakeUp"]}
        )
        self.assertFalse(verified["ok"])
        self.assertEqual(verified["supported"], [])
        self.assertEqual(
            set(verified[da.CAPABILITY_UNKNOWN]),
            set(da.REQUIRED_CAPABILITIES),
        )
        self.assertIn("AUTOX_CAPABILITY_INCOMPLETE", verified["errors"])

    def test_unsupported_denied_and_unknown_are_distinguished(self):
        probe = self._producer_probe()
        probe["APIs"]["click"] = "undefined"
        probe["APIs"]["captureScreen"] = "denied"
        probe["APIs"]["setText"] = {"type": "function"}
        verified = da.verify_capability_probe(probe)
        self.assertFalse(verified["ok"])
        self.assertEqual(verified[da.CAPABILITY_UNSUPPORTED]["click"], "undefined")
        self.assertEqual(verified[da.CAPABILITY_DENIED]["captureScreen"], "denied")
        self.assertIn("setText", verified[da.CAPABILITY_UNKNOWN])
        for key in ("click", "captureScreen", "setText"):
            self.assertIn(key, verified["missing"])

    def test_capability_name_presence_alone_is_not_support(self):
        probe = self._producer_probe()
        probe["APIs"]["swipe"] = True
        verified = da.verify_capability_probe(probe)
        self.assertFalse(verified["ok"])
        self.assertNotIn("swipe", verified["supported"])
        self.assertIn("swipe", verified[da.CAPABILITY_UNKNOWN])


if __name__ == "__main__":
    unittest.main()
