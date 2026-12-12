"""UI hierarchy capture reliability for X collection (Part B/C).

Live-device evidence (2026-11-23): ``uiautomator dump && cat`` through
rish truncates the START of large hierarchy documents, so the
``<hierarchy>`` opening tag is lost and capture fails even though the
dumped file on shared storage is complete. Capture must prefer the
freshly-dumped shared-storage file and fall back to the rish output.

Mocked tests only; no device actions.
"""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import android_control

FULL_XML = (
    "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
    '<hierarchy rotation="0"><node index="0" text="" '
    'resource-id="" class="android.widget.FrameLayout" '
    'package="com.twitter.android" content-desc="" bounds="[0,0][1080,2400]">'
    '<node index="0" text="Latest" class="android.widget.TextView" '
    'package="com.twitter.android" content-desc="Latest" '
    'selected="true" bounds="[0,150][200,250]" /></node></hierarchy>'
)
# What rish actually returns for a large hierarchy: the beginning is lost.
TRUNCATED_OUTPUT = (
    'd="false" selected="false" bounds="[128,652][314,765]">'
    '<node index="0" text="" content-desc="Reply" /></node></hierarchy>'
)


class HierarchyCaptureTests(unittest.TestCase):
    def test_prefers_fresh_shared_file_when_rish_output_truncated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "socialai_zero_ui.xml"

            def fake_rish(command, timeout=30):
                # The real dump writes the complete file to shared storage
                # and reports its digest in the same command output.
                shared.write_text(FULL_XML, encoding="utf-8")
                reported = hashlib.sha256(
                    FULL_XML.encode("utf-8")
                ).hexdigest()
                return (
                    "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml\n"
                    + reported
                    + "  /sdcard/socialai_zero_ui.xml\n"
                    + TRUNCATED_OUTPUT
                )

            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", side_effect=fake_rish
            ):
                captured = android_control.capture_ui_hierarchy()

            self.assertEqual(captured, FULL_XML)

    def test_stale_shared_file_is_not_used(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "socialai_zero_ui.xml"
            shared.write_text("<hierarchy>STALE</hierarchy>", encoding="utf-8")
            output = (
                "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml\n"
                + FULL_XML
            )
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=output
            ):
                captured = android_control.capture_ui_hierarchy()
            self.assertEqual(captured, FULL_XML)
            self.assertNotIn("STALE", captured)

    def test_falls_back_to_rish_output_without_shared_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            output = (
                "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml\n"
                + FULL_XML
            )
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=output
            ):
                captured = android_control.capture_ui_hierarchy()
            self.assertEqual(captured, FULL_XML)

    def test_no_xml_anywhere_raises(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control,
                "_run_device_command",
                return_value="ERROR: could not dump UI hierarchy",
            ):
                with self.assertRaises(RuntimeError):
                    android_control.capture_ui_hierarchy()

    def test_digest_mismatch_refuses_swapped_shared_file(self):
        """A forged shared file must not be trusted as UI evidence."""
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "socialai_zero_ui.xml"
            forged = (
                "<hierarchy><node text='FORGED' content-desc='' /></hierarchy>"
            )

            def fake_rish(command, timeout=30):
                shared.write_text(FULL_XML, encoding="utf-8")
                # Digest reported for the real dump, but an attacker swaps
                # the file before Python reads it.
                reported = hashlib.sha256(forged.encode("utf-8")).hexdigest()
                return reported + "  /sdcard/socialai_zero_ui.xml\n"

            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", side_effect=fake_rish
            ):
                with self.assertRaises(RuntimeError):
                    android_control.capture_ui_hierarchy()

    def test_digest_glued_to_dump_message_still_uses_shared_file(self):
        """uiautomator dump sometimes omits the trailing newline.

        Live-device output was ``...xml<digest>  /sdcard/...xml`` on one
        line. The digest must still be recognized so the complete shared
        file is used instead of the truncated rish ``cat`` output.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "socialai_zero_ui.xml"
            shared.write_text(FULL_XML, encoding="utf-8")
            reported = hashlib.sha256(FULL_XML.encode("utf-8")).hexdigest()
            output = (
                "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml"
                + reported
                + "  /sdcard/socialai_zero_ui.xml\n"
                + TRUNCATED_OUTPUT
            )
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=output
            ):
                captured = android_control.capture_ui_hierarchy()
            self.assertEqual(captured, FULL_XML)

    def test_digest_match_accepts_fresh_dump_in_same_second(self):
        """Freshness comes from content digest, not 1-second mtime."""
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "socialai_zero_ui.xml"
            shared.write_text("<hierarchy>STALE</hierarchy>", encoding="utf-8")
            reported = hashlib.sha256(
                FULL_XML.encode("utf-8")
            ).hexdigest()

            def fake_rish(command, timeout=30):
                shared.write_text(FULL_XML, encoding="utf-8")
                return reported + "  /sdcard/socialai_zero_ui.xml\n" + TRUNCATED_OUTPUT

            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", side_effect=fake_rish
            ):
                captured = android_control.capture_ui_hierarchy()

            self.assertEqual(captured, FULL_XML)

    def test_command_still_uses_uiautomator_dump_and_cat_no_monkey(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            output = (
                "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml\n"
                + FULL_XML
            )
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=output
            ) as rish:
                android_control.capture_ui_hierarchy()
            command = rish.call_args.args[0]
            self.assertIn("uiautomator dump", command)
            self.assertIn("cat /sdcard/socialai_zero_ui.xml", command)
            self.assertNotIn("monkey", command)


def _tabs_xml(latest_selected):
    def tab(name, left, right, selected):
        return (
            f'<node index="0" text="" class="android.view.View" '
            f'content-desc="" clickable="false" '
            f'selected="{str(selected).lower()}" '
            f'bounds="[{left},264][{right},387]">'
            f'<node index="0" text="{name}" class="android.view.View" '
            f'content-desc="{name}" clickable="false" selected="false" '
            f'bounds="[{left},264][{right},387]" /></node>'
        )

    return (
        '<hierarchy rotation="0">'
        + tab("Top", 21, 233, False)
        + tab("Latest", 233, 445, latest_selected)
        + "</hierarchy>"
    )


class SelectedStateSupplementTests(unittest.TestCase):
    def test_capture_supplements_selected_states_from_platform_reader(self):
        with mock.patch.object(
                android_control, "_capture_ui_hierarchy_raw",
                return_value=_tabs_xml(False)), \
             mock.patch.object(
                 android_control, "PLATFORM_SELECTION_READER",
                 return_value=_tabs_xml(True)):
            xml = android_control.capture_ui_hierarchy()
        tabs = {t["name"]: t["selected"] for t in android_control.find_search_tabs(xml)}
        self.assertTrue(tabs["latest"])

    def test_capture_falls_back_to_primary_when_platform_reader_fails(self):
        primary = _tabs_xml(False)
        with mock.patch.object(
                android_control, "_capture_ui_hierarchy_raw",
                return_value=primary), \
             mock.patch.object(
                 android_control, "PLATFORM_SELECTION_READER",
                 side_effect=RuntimeError("shizuku down")):
            self.assertEqual(android_control.capture_ui_hierarchy(), primary)

    def test_capture_skips_supplement_without_tab_row(self):
        with mock.patch.object(
                android_control, "_capture_ui_hierarchy_raw",
                return_value=FULL_XML), \
             mock.patch.object(
                 android_control, "PLATFORM_SELECTION_READER",
                 side_effect=AssertionError("platform reader must not be called")):
            self.assertEqual(android_control.capture_ui_hierarchy(), FULL_XML)


class HierarchyValidationTests(unittest.TestCase):
    """Malformed/truncated hierarchy documents must never become evidence."""

    def test_truncated_mid_node_hierarchy_is_rejected(self):
        # Real device output observed on 2026-11-24: the closing tag was
        # present but a node's attributes were cut mid-token.
        truncated_mid_node = (
            "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
            '<hierarchy rotation="0"><node index="0" text="" '
            'bounds="[0,0][1080,2400]"><node NAF="true" index="0" '
            'text="" resource-id="" class="android.view.View" '
            'package="com.twitter.android" content-desc="" '
            'clickable="true" enabled="true" focusable="true" foc'
            "</node></hierarchy>"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=truncated_mid_node
            ):
                with self.assertRaises(android_control.ShizukuOutputError):
                    android_control.capture_ui_hierarchy()

    def test_well_formed_hierarchy_without_bounds_is_rejected(self):
        no_bounds = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<hierarchy rotation="0"><node text="Latest" /></hierarchy>'
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=no_bounds
            ):
                with self.assertRaises(android_control.ShizukuOutputError):
                    android_control.capture_ui_hierarchy()

    def test_invalid_hierarchy_is_retried_once_then_accepted(self):
        invalid = "<hierarchy><node foc</node></hierarchy>"
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", side_effect=[invalid, FULL_XML]
            ) as rish, mock.patch.object(android_control.time, "sleep"):
                captured = android_control.capture_ui_hierarchy()

        self.assertEqual(captured, FULL_XML)
        self.assertEqual(rish.call_count, 2)

    def test_persistent_invalid_hierarchy_fails_closed_after_budget(self):
        invalid = "<hierarchy><node foc</node></hierarchy>"
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=invalid
            ) as rish, mock.patch.object(android_control.time, "sleep"):
                with self.assertRaises(android_control.ShizukuOutputError):
                    android_control.capture_ui_hierarchy()

        self.assertEqual(
            rish.call_count,
            android_control.HIERARCHY_CAPTURE_MAX_ATTEMPTS,
        )

    def test_raw_invalid_output_is_preserved_in_error(self):
        invalid = "<hierarchy><node foc</node></hierarchy>"
        with tempfile.TemporaryDirectory() as temp_dir:
            shared = Path(temp_dir) / "missing.xml"
            with mock.patch.object(
                android_control, "SHARED_HIERARCHY", shared
            ), mock.patch.object(
                android_control, "_run_device_command", return_value=invalid
            ), mock.patch.object(android_control.time, "sleep"):
                with self.assertRaises(
                    android_control.ShizukuOutputError
                ) as caught:
                    android_control.capture_ui_hierarchy()

        self.assertIn("hierarchy", caught.exception.stdout)


class ScreenshotDigestTests(unittest.TestCase):
    def _setup(self, temp):
        shared = Path(temp) / "shared.png"
        Image.new("RGB", (120, 120), "white").save(shared)
        return shared

    def test_swapped_screenshot_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_name:
            shared = self._setup(temp_name)
            reported = hashlib.sha256(b"something else").hexdigest()
            completed = android_control.DeviceInvocation(
                command="screencap",
                returncode=0,
                stdout=f"{reported}  /sdcard/socialai_zero_capture.png\n",
                stderr="",
                elapsed_ms=1,
            )
            with mock.patch.object(
                android_control, "SHIZUKU_SCREENSHOT_VALIDATED", True
            ), mock.patch.object(
                android_control, "SHARED_SCREENSHOT", shared
            ), mock.patch.object(
                android_control, "OUTPUT_DIR", Path(temp_name) / "out"
            ), mock.patch.object(
                android_control, "_invoke_device_command", return_value=completed
            ) as invoke:
                with self.assertRaises(RuntimeError) as error:
                    android_control.capture_screen()
        self.assertIn("changed during capture", str(error.exception))
        invoke.assert_called_once()
        self.assertIn("sha256sum", invoke.call_args.args[0])

    def test_verified_screenshot_is_saved(self):
        with tempfile.TemporaryDirectory() as temp_name:
            shared = self._setup(temp_name)
            reported = hashlib.sha256(shared.read_bytes()).hexdigest()
            completed = android_control.DeviceInvocation(
                command="screencap",
                returncode=0,
                stdout=f"{reported}  /sdcard/socialai_zero_capture.png\n",
                stderr="",
                elapsed_ms=1,
            )
            with mock.patch.object(
                android_control, "SHIZUKU_SCREENSHOT_VALIDATED", True
            ), mock.patch.object(
                android_control, "SHARED_SCREENSHOT", shared
            ), mock.patch.object(
                android_control, "OUTPUT_DIR", Path(temp_name) / "out"
            ), mock.patch.object(
                android_control, "_invoke_device_command", return_value=completed
            ):
                saved = android_control.capture_screen()
                self.assertTrue(Path(saved).is_file())
                self.assertEqual(
                    hashlib.sha256(Path(saved).read_bytes()).hexdigest(),
                    reported,
                )


if __name__ == "__main__":
    unittest.main()