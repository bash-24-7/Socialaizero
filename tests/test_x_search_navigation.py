"""X search navigation, Latest-tab verification, scroll progression (C1-C3).

All Android boundaries are mocked. These tests prove the control logic
only; real UI behavior is validated separately on-device (Part I).
Fixture tab structure mirrors real device evidence: the selected state
lives on a wrapper node with the same bounds as the tab label node.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_control as ac


def tab_xml(latest_selected=False, top_selected=True, include_latest=True,
            query="ai"):
    def tab(name, left, right, selected):
        return (
            f'<node index="0" text="" class="android.view.View" '
            f'content-desc="" clickable="false" selected="{str(selected).lower()}" '
            f'bounds="[{left},264][{right},387]">'
            f'<node index="0" text="{name}" class="android.view.View" '
            f'content-desc="{name}" clickable="false" selected="false" '
            f'bounds="[{left},264][{right},387]" />'
            f"</node>"
        )

    tabs = tab("Top", 21, 233, top_selected)
    if include_latest:
        tabs += tab("Latest", 233, 445, latest_selected)
    tabs += tab("People", 445, 657, False)
    query_node = (
        '<node index="0" text="%s" class="android.widget.TextView" '
        'bounds="[236,158][803,207]" />' % query
    )
    return (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        '<hierarchy rotation="0">' + query_node + tabs + "</hierarchy>"
    )


SINGLE_LATEST_POST = (
    '<hierarchy rotation="0"><node index="0" text="Latest" '
    'class="android.view.View" content-desc="" clickable="true" '
    'selected="false" bounds="[21,900][233,980]" /></hierarchy>'
)
SELECTED_LATEST_POST = SINGLE_LATEST_POST.replace(
    'selected="false"', 'selected="true"'
)


class OpenXSearchTests(unittest.TestCase):
    def test_query_is_url_encoded_into_x_search_intent(self):
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(ac, "_run_device_command", return_value="Starting: Intent") as rish, \
             mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 return_value=tab_xml(query="AI model benchmark")
             ), \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            result = ac.open_x_search("AI model benchmark")

        command = rish.call_args.args[0]
        self.assertIn("am start -a android.intent.action.VIEW", command)
        self.assertIn("https://x.com/search?q=AI%20model%20benchmark", command)
        self.assertIn(ac.X_PACKAGE, command)
        self.assertNotIn("monkey", command)
        self.assertEqual(result["query"], "AI model benchmark")

    def test_invalid_queries_rejected(self):
        for bad in ("", "   ", None, 123, "x" * 101, "bad\nquery"):
            with self.assertRaises((ValueError, TypeError)):
                ac.open_x_search(bad)

    def test_waits_for_search_results_evidence(self):
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(ac, "_run_device_command", return_value="Starting: Intent"), \
             mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 side_effect=["<hierarchy>loading</hierarchy>", tab_xml()],
             ) as capture, \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            ac.open_x_search("ai", max_wait_seconds=5)
        self.assertEqual(capture.call_count, 2)

    def test_post_named_latest_does_not_count_as_results_evidence(self):
        """A post whose text is exactly 'Latest' must not be mistaken for
        the search tab bar (false-positive Latest verification)."""
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(ac, "_run_device_command", return_value="Starting: Intent"), \
             mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 side_effect=[SINGLE_LATEST_POST, tab_xml()],
             ) as capture, \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            ac.open_x_search("ai", max_wait_seconds=5)
        self.assertEqual(capture.call_count, 2)

    def test_timeout_when_results_never_appear(self):
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(ac, "_run_device_command", return_value="Starting: Intent"), \
             mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 return_value="<hierarchy>loading</hierarchy>",
             ), \
             mock.patch.object(ac.time, "sleep"), \
             mock.patch.object(
                 ac.time, "monotonic", side_effect=[0, 1, 2, 3, 99]
             ):
            with self.assertRaises(RuntimeError):
                ac.open_x_search("ai", max_wait_seconds=2)

    def test_launch_error_propagates(self):
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(
                 ac, "_run_device_command", return_value="Error: Activity not started"
             ):
            with self.assertRaises(RuntimeError):
                ac.open_x_search("ai")


class ForegroundIsolatedTests(unittest.TestCase):
    """Foreground validation is tested separately; isolate navigation logic."""

    def setUp(self):
        patcher = mock.patch.object(
            ac, "FOREGROUND_VALIDATOR", return_value={"ok": True}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        platform = mock.patch.object(ac, "PLATFORM_SELECTION_READER", None)
        platform.start()
        self.addCleanup(platform.stop)


class LatestTabTests(ForegroundIsolatedTests):
    def test_find_search_tabs_reads_wrapper_selection(self):
        tabs = ac.find_search_tabs(tab_xml(latest_selected=False))
        names = {t["name"]: t for t in tabs}
        self.assertIn("latest", names)
        self.assertFalse(names["latest"]["selected"])
        self.assertTrue(names["top"]["selected"])
        self.assertEqual(names["latest"]["center_x"], (233 + 445) // 2)

    def test_selected_grandparent_wrapper_is_accepted_from_real_x_layout(self):
        xml = (
            '<hierarchy><node selected="false" bounds="[0,264][1080,387]">'
            '<node selected="false" bounds="[41,264][227,387]"><node text="Top" selected="false" bounds="[87,301][161,350]" /></node>'
            '<node selected="true" bounds="[227,264][478,387]"><node selected="false" bounds="[258,264][447,387]">'
            '<node text="Latest" selected="false" bounds="[324,301][447,350]" /></node></node>'
            '<node selected="false" bounds="[478,264][720,387]"><node text="People" selected="false" bounds="[512,301][650,350]" /></node>'
            '</node></hierarchy>'
        )
        tabs = {tab["name"]: tab for tab in ac.find_search_tabs(xml)}
        self.assertTrue(tabs["latest"]["selected"])
        self.assertFalse(tabs["top"]["selected"])

    def test_selected_whole_row_does_not_mark_every_tab_selected(self):
        xml = (
            '<hierarchy><node selected="true" bounds="[0,264][1080,387]">'
            '<node selected="false" bounds="[41,264][227,387]"><node text="Top" selected="false" bounds="[87,301][161,350]" /></node>'
            '<node selected="false" bounds="[227,264][478,387]"><node selected="false" bounds="[258,264][447,387]">'
            '<node text="Latest" selected="false" bounds="[324,301][447,350]" /></node></node>'
            '<node selected="false" bounds="[478,264][720,387]"><node text="People" selected="false" bounds="[512,301][650,350]" /></node>'
            '</node></hierarchy>'
        )
        tabs = {tab["name"]: tab for tab in ac.find_search_tabs(xml)}
        self.assertFalse(tabs["latest"]["selected"])
        self.assertFalse(tabs["top"]["selected"])

    def test_platform_selection_supplements_missing_autox_attributes(self):
        with mock.patch.object(ac, "capture_ui_hierarchy", return_value=tab_xml(latest_selected=False, top_selected=False)), \
                mock.patch.object(ac, "PLATFORM_SELECTION_READER", return_value=tab_xml(latest_selected=True, top_selected=False)), \
                mock.patch.object(ac, "_run_device_command") as rish:
            result = ac.select_latest_tab()
        self.assertTrue(result["verified"])
        rish.assert_not_called()

    def test_already_selected_latest_needs_no_tap(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            return_value=tab_xml(latest_selected=True, top_selected=False),
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertTrue(result["verified"])
        rish.assert_not_called()

    def test_taps_latest_then_verifies_selection(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            side_effect=[
                tab_xml(latest_selected=False),
                tab_xml(latest_selected=True, top_selected=False),
            ],
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertTrue(result["verified"])
        rish.assert_called_once()
        self.assertIn("input tap", rish.call_args.args[0])

    def test_unverifiable_selection_is_not_claimed(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            return_value=tab_xml(latest_selected=False),
        ), mock.patch.object(ac, "_run_device_command"), \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=2)
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")

    def test_missing_latest_tab_reported(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            return_value=tab_xml(include_latest=False),
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")
        rish.assert_not_called()

    def test_single_named_node_is_not_a_tab_bar(self):
        self.assertEqual(ac.find_search_tabs(SINGLE_LATEST_POST), [])
        self.assertFalse(ac._search_results_present(SINGLE_LATEST_POST))

    def test_selected_latest_without_tab_bar_is_not_verified(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            return_value=SELECTED_LATEST_POST,
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")
        rish.assert_not_called()

    def test_latest_word_outside_tab_row_is_not_tapped(self):
        stray = SINGLE_LATEST_POST.replace(
            '<hierarchy rotation="0">', ""
        ).replace("</hierarchy>", "")
        xml = tab_xml(include_latest=False).replace(
            "</hierarchy>", stray + "</hierarchy>"
        )
        with mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=xml
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")
        rish.assert_not_called()

    def test_no_tab_bar_means_not_search_results(self):
        with mock.patch.object(
            ac, "capture_ui_hierarchy", return_value="<hierarchy></hierarchy>"
        ), mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab()
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")


class LatestTabTransientCaptureTests(ForegroundIsolatedTests):
    """Regression: the tab row can be transiently absent right after
    open_x_search (loading race). Bounded retries must recover it, but a
    missing tab row must never justify a blind tap or a positive claim.
    """

    def test_transient_empty_capture_is_retried_then_verified(self):
        """First capture has no tab row; second has the real Top/Latest row
        with Latest already selected -> verified, bounded attempts, no tap."""
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            side_effect=[
                "<hierarchy></hierarchy>",  # transient loading capture
                tab_xml(latest_selected=True, top_selected=False),
            ],
        ) as capture, mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=2)

        self.assertTrue(result["verified"])
        self.assertIsNone(result["reason"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(capture.call_count, 2)  # bounded, no extra captures
        rish.assert_not_called()  # no blind tap; Latest already selected

    def test_transient_empty_capture_then_tap_is_verified(self):
        """First capture is empty; later captures show the real tab row and
        a single guarded tap on Latest is verified. Loops stay bounded."""
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            side_effect=[
                "<hierarchy></hierarchy>",  # transient loading capture
                tab_xml(latest_selected=False),  # real row, Top selected
                tab_xml(latest_selected=True, top_selected=False),
            ],
        ) as capture, mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=2)

        self.assertTrue(result["verified"])
        self.assertEqual(result["attempts"], 2)
        self.assertTrue(result["tapped"])
        rish.assert_called_once()
        self.assertIn("input tap", rish.call_args.args[0])
        # 2 start captures + 1 post-tap verification capture: bounded.
        self.assertLessEqual(capture.call_count, 3)

    def test_tab_row_never_appears_fails_bounded_without_tap(self):
        """No tab row across all retries -> LATEST_TAB_NOT_FOUND after a
        bounded number of attempts, with no tap dispatched."""
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            return_value="<hierarchy></hierarchy>",
        ) as capture, mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=2)

        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(capture.call_count, 2)  # bounded, no unbounded loop
        rish.assert_not_called()  # no tap without tab-bar evidence

    def test_never_taps_top_as_latest(self):
        """When only the Top tab is selected, a tap must target Latest's
        coordinates (never Top's) and verification must remain mandatory."""
        with mock.patch.object(
            ac, "capture_ui_hierarchy",
            side_effect=[
                tab_xml(latest_selected=False),  # Top selected
                tab_xml(latest_selected=True, top_selected=False),
            ],
        ), mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=2)

        self.assertTrue(result["verified"])
        latest_center = (233 + 445) // 2
        top_center = (21 + 233) // 2
        command = rish.call_args.args[0]
        self.assertIn(f"input tap {latest_center}", command)
        self.assertNotIn(f"input tap {top_center}", command)


class ScrollProgressionTests(ForegroundIsolatedTests):
    def test_scroll_does_not_relaunch_app(self):
        with mock.patch.object(ac, "launch_app") as launch, \
             mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(
                 ac, "capture_ui_hierarchy", return_value=tab_xml()
             ), \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            result = ac.scroll_x_results()
        launch.assert_not_called()
        rish.assert_called_once_with(
            "input swipe 540 1900 540 700 500", timeout=30
        )
        self.assertTrue(result["changed"])
        self.assertEqual(result["screenshot"], Path("s.png"))

    def test_unchanged_screen_detected(self):
        xml = tab_xml()
        with mock.patch.object(ac, "_run_device_command"), \
             mock.patch.object(ac, "capture_ui_hierarchy", return_value=xml), \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            first = ac.scroll_x_results()
            second = ac.scroll_x_results(previous_signature=first["signature"])
        self.assertFalse(second["changed"])

    def test_changed_screen_detected(self):
        with mock.patch.object(ac, "_run_device_command"), \
             mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 side_effect=[tab_xml(), tab_xml(latest_selected=True)],
             ), \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            first = ac.scroll_x_results()
            second = ac.scroll_x_results(previous_signature=first["signature"])
        self.assertTrue(second["changed"])

    def test_legacy_scroll_x_and_capture_no_longer_relaunches(self):
        with mock.patch.object(ac, "launch_app") as launch, \
             mock.patch.object(ac, "_run_device_command") as rish, \
             mock.patch.object(ac, "capture_screen", return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            ac.scroll_x_and_capture()
        launch.assert_not_called()
        rish.assert_called_once_with(
            "input swipe 540 1900 540 700 500", timeout=30
        )


class ArchiveTests(unittest.TestCase):
    def test_archive_screenshot_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "screen.png"
            source.write_bytes(b"png")
            archive_dir = Path(temp_dir) / "archive"
            with mock.patch.object(ac, "ARCHIVE_DIR", archive_dir):
                saved = ac.archive_screenshot(source, "screen_01")
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes(), b"png")
            self.assertIn("screen_01", saved.name)
            self.assertTrue(source.is_file(), "original must be preserved")


if __name__ == "__main__":
    unittest.main()