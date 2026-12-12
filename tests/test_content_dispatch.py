"""Hermetic tests for the MediaStore content-command translation layer.

These tests exercise ``android_control._dispatch`` with a fake AutoX agent.
No device, MediaStore, user media, or production state is touched.

Regression context: the ``content query`` branch previously dropped the
``--where _display_name='...'`` predicate and returned the whole media table,
so ``_register_mediastore`` always saw multiple rows and failed with
``MEDIASTORE_AMBIGUOUS``. ``content insert`` was unsupported. Both are covered
here.
"""

import hashlib
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import android_control as ac
from publishing import autox_mbs_picker as ap


class _FakeAgent:
    """Records calls and returns deterministic MediaStore-shaped data."""

    def __init__(self, row_path=None):
        self.queries = []
        self.inserts = []
        self.rows = []
        self.row_path = row_path
        self.launches = []
        self.resolutions = []
        self.searches = []

    def resolve_launcher_component(self, package):
        self.resolutions.append(package)
        return {
            "ok": True,
            "data": {
                "component": f"{package}/com.example.LauncherActivity",
            },
        }

    def launch_app(self, package):
        self.launches.append(package)
        return {"ok": True, "data": {}}

    def x_search(self, query):
        self.searches.append(query)
        return {"ok": True, "data": {"package": "com.twitter.android"}}

    def ui_hierarchy(self):
        return {
            "ok": True,
            "data": {
                "xml": '<hierarchy><node text="Start now" /></hierarchy>',
            },
        }

    def media_query(self, display_name=None):
        self.queries.append(display_name)
        rows = [
            row
            for row in self.rows
            if display_name is None or row.get("_display_name") == display_name
        ]
        return {"ok": True, "data": {"rows": rows}}

    def media_insert(
        self,
        source_path,
        display_name=None,
        relative_path="Pictures/SocialAI-Zero",
        mime_type=None,
    ):
        self.inserts.append(
            (source_path, display_name, relative_path, mime_type)
        )
        name = display_name or Path(source_path).name
        try:
            size = str(Path(source_path).stat().st_size)
        except OSError:
            size = "10"
        self.rows.append(
            {
                "_id": "1000000001",
                "_display_name": name,
                "_data": str(self.row_path or f"/storage/emulated/0/{relative_path}/{name}"),
                "_size": size,
                "width": "16",
                "height": "16",
                "mime_type": mime_type or "image/png",
                "relative_path": f"{relative_path}/",
                "is_pending": "0",
            }
        )
        return {"ok": True, "data": {"uri": "content://media/external/images/media/1000000001"}}


class _RawEnvelopeAgent:
    def __init__(self, request_path, result_path, request_id, operation):
        self.request_path = request_path
        self.result_path = result_path
        self.request_id = request_id
        self.operation = operation

    def foreground(self):
        return {
            "ok": True,
            "request_id": self.request_id,
            "operation": self.operation,
            "data": {
                "package": "com.facebook.pages.app",
                "activity": ".MainActivity",
            },
        }


class DeviceBoundaryDispatchTests(unittest.TestCase):
    def test_exact_x_search_uses_dedicated_bounded_operation(self):
        agent = _FakeAgent()
        command = (
            "am start -a android.intent.action.VIEW "
            '-d "https://x.com/search?q=AI%20model%20benchmark" '
            "-p com.twitter.android"
        )
        with mock.patch.object(ac, "_agent", return_value=agent):
            result = ac._dispatch(command, 10)
        self.assertIn("Status: ok", result)
        self.assertEqual(agent.searches, ["AI model benchmark"])

    def test_x_search_with_extra_url_parameter_is_rejected(self):
        agent = _FakeAgent()
        command = (
            "am start -a android.intent.action.VIEW "
            '-d "https://x.com/search?q=AI%20model&forced=true" '
            "-p com.twitter.android"
        )
        with mock.patch.object(ac, "_agent", return_value=agent):
            with self.assertRaises(ac.ShizukuCommandError):
                ac._dispatch(command, 10)
        self.assertEqual(agent.searches, [])

    def test_url_intents_are_rejected_without_accessibility_call(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            with self.assertRaises(ac.ShizukuCommandError):
                ac._dispatch(
                    "am start -a android.intent.action.VIEW "
                    "-d https://example.com/ -p com.twitter.android",
                    10,
                )
        self.assertEqual(agent.queries, [])
        self.assertEqual(agent.inserts, [])

    def _raw_envelope_agent(self, root, *, guard_override=None):
        request_id = f"da-{int(time.time() * 1000)}-0123abcd"
        operation = "foreground"
        issued_at_ms = int(time.time() * 1000)
        request_path = root / "request.json"
        result_path = root / "result.json"
        request = {
            "schema_version": 1,
            "request_id": request_id,
            "operation": operation,
            "params": {},
            "issued_at_ms": issued_at_ms,
        }
        guard = {
            "request_id": request_id,
            "source": ac.AUTOX_DEVICE_REQUEST_SOURCE,
            "command": operation,
            "issued_at_ms": issued_at_ms,
        }
        if guard_override is not None:
            guard = guard_override
        raw_result = {
            "schema_version": 1,
            "request_id": request_id,
            "source": ac.AUTOX_DEVICE_REQUEST_SOURCE,
            "command": operation,
            "guard": guard,
            "operation": operation,
            "status": "OK",
            "error_code": None,
            "data": {
                "package": "com.facebook.pages.app",
                "activity": ".MainActivity",
            },
            "evidence": {},
            "captured_at_ms": issued_at_ms,
        }
        request_path.write_text(json.dumps(request), encoding="utf-8")
        result_path.write_text(json.dumps(raw_result), encoding="utf-8")
        return _RawEnvelopeAgent(
            request_path, result_path, request_id, operation
        )

    def test_device_agent_result_must_match_exact_source_command_guard(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            agent = self._raw_envelope_agent(root)
            with mock.patch.object(ac, "_agent", return_value=agent):
                out = ac._dispatch("dumpsys window", 10)
            self.assertIn("mCurrentFocus=com.facebook.pages.app/.MainActivity", out)

            foreign = self._raw_envelope_agent(
                root,
                guard_override={
                    "request_id": agent.request_id,
                    "source": ac.AUTOX_DEVICE_REQUEST_SOURCE,
                    "command": "publish",
                    "issued_at_ms": int(time.time() * 1000),
                },
            )
            with mock.patch.object(ac, "_agent", return_value=foreign):
                with self.assertRaises(ac.ShizukuCommandError):
                    ac._dispatch("dumpsys window", 10)

    def test_media_projection_hierarchy_uses_bounded_agent(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            xml = ac._dispatch(
                "uiautomator dump /sdcard/socialai_media_projection.xml "
                ">/dev/null 2>&1; cat /sdcard/socialai_media_projection.xml",
                10,
            )
        self.assertIn("Start now", xml)

    def test_arbitrary_component_and_arguments_are_rejected(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            with self.assertRaises(ac.ShizukuCommandError):
                ac._dispatch(
                    "am start -n com.twitter.android/com.attacker.ExportedActivity",
                    10,
                )
            with self.assertRaises(ac.ShizukuCommandError):
                ac._dispatch(
                    "am start -n com.twitter.android/com.example.LauncherActivity "
                    "--es arbitrary value",
                    10,
                )
        self.assertEqual(agent.launches, [])
        self.assertEqual(agent.resolutions, ["com.twitter.android"])

    def test_exact_installed_launcher_component_is_allowed(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            out = ac._dispatch(
                "am start -W -n com.twitter.android/com.example.LauncherActivity",
                10,
            )
        self.assertEqual(out, "Status: ok\n")
        self.assertEqual(agent.resolutions, ["com.twitter.android"])
        self.assertEqual(agent.launches, ["com.twitter.android"])

    def test_exact_autox_intent_preserves_script_and_request_sources(self):
        calls = []

        def launcher(script, request, timeout=30):
            calls.append((script, request, timeout))
            return {"ok": True}

        command = (
            f"am start -n {ac.AUTOX_RUN_ACTIVITY} "
            "-d file:///sdcard/Download/socialai_autox_picker.js "
            "-t text/javascript --es request "
            "/sdcard/Download/socialai_autox_bridge/socialai_autox_request.json"
        )
        with mock.patch.object(ac, "launch_autox_script", side_effect=launcher):
            out = ac._dispatch(command, 10)
        self.assertEqual(out, "Status: ok\n")
        self.assertEqual(
            calls,
            [(
                "/sdcard/Download/socialai_autox_picker.js",
                "/sdcard/Download/socialai_autox_bridge/socialai_autox_request.json",
                10,
            )],
        )


class ContentQueryDispatchTests(unittest.TestCase):
    def test_display_name_filter_is_forwarded(self):
        agent = _FakeAgent()
        agent.rows.append(
            {
                "_id": "1",
                "_display_name": "probe.png",
                "_data": "/storage/emulated/0/Pictures/SocialAI-Zero/probe.png",
                "_size": "10",
                "width": "16",
                "height": "16",
                "mime_type": "image/png",
                "relative_path": "Pictures/SocialAI-Zero/",
                "is_pending": "0",
            }
        )
        command = (
            "content query --uri content://media/external/images/media "
            "--projection _id:_display_name --where \"_display_name='probe.png'\""
        )
        with mock.patch.object(ac, "_agent", return_value=agent):
            out = ac._dispatch(command, 10)
        self.assertEqual(agent.queries, ["probe.png"])
        self.assertIn("_display_name=probe.png", out)

    def test_query_without_filter_still_returns_all(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            ac._dispatch(
                "content query --uri content://media/external/images/media", 10
            )
        self.assertEqual(agent.queries, [None])


class ContentInsertDispatchTests(unittest.TestCase):
    def _insert_command(self, name="socialai_probe.png"):
        return (
            "content insert --uri content://media/external/images/media "
            f"--bind _display_name:s:{name} "
            "--bind mime_type:s:image/png "
            "--bind relative_path:s:Pictures/SocialAI-Zero "
            f"--bind _data:s:/sdcard/Download/socialai_autox_bridge/tmp/{name} "
            "--bind width:i:16 --bind height:i:16 --bind _size:i:10 "
            "--bind is_pending:i:0"
        )

    def test_insert_routes_to_bounded_media_insert(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            out = ac._dispatch(self._insert_command(), 10)
        self.assertEqual(out, "OK\n")
        self.assertEqual(
            agent.inserts,
            [
                (
                    "/sdcard/Download/socialai_autox_bridge/tmp/socialai_probe.png",
                    "socialai_probe.png",
                    "Pictures/SocialAI-Zero",
                    "image/png",
                )
            ],
        )

    def test_insert_rejects_non_media_target(self):
        with self.assertRaises(ac.ShizukuCommandError):
            ac._dispatch("content insert --uri content://other/thing", 10)

    def test_insert_rejects_missing_source(self):
        agent = _FakeAgent()
        with mock.patch.object(ac, "_agent", return_value=agent):
            with self.assertRaises(ac.ShizukuCommandError):
                ac._dispatch(
                    "content insert --uri content://media/external/images/media "
                    "--bind _display_name:s:probe.png",
                    10,
                )


class RegisterMediaStoreRoundTripTests(unittest.TestCase):
    def test_round_trip_filters_query_and_inserts(self):
        from PIL import Image

        with TemporaryDirectory() as td:
            album = Path(td) / "Pictures" / "SocialAI-Zero"
            album.mkdir(parents=True)
            path = album / "socialai_fixture.png"
            Image.new("RGB", (16, 16), (12, 34, 56)).save(path)
            agent = _FakeAgent(row_path=path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with mock.patch.object(ac, "_agent", return_value=agent), \
                 mock.patch.object(ap, "MEDIASTORE_ALBUM_ROOT", album):
                result = ap._register_mediastore(
                    {
                        "path": str(path),
                        "width": 16,
                        "height": 16,
                        "size": path.stat().st_size,
                        "mime_type": "image/png",
                        "sha256": digest,
                    }
                )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "MEDIA_REGISTERED")
        # First query sees nothing; after insert the second filtered query
        # sees exactly the new row.
        self.assertEqual(
            agent.queries, ["socialai_fixture.png", "socialai_fixture.png"]
        )
        self.assertEqual(len(agent.inserts), 1)


if __name__ == "__main__":
    unittest.main()
