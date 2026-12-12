"""Tests for xml_automation: XML parsing, coordinate interaction, images."""

import unittest

from xml_automation import (
    XMLExtractionError,
    find_nodes,
    is_image_attachment_node,
    interact_by_coordinates,
    parse_hierarchy,
)


def _hierarchy(*nodes):
    parts = ["<hierarchy>"]
    for n in nodes:
        parts.append(n)
    parts.append("</hierarchy>")
    return "\n".join(parts)


def _node(text="", desc="", resource_id="", bounds="[0,0][0,0]",
          clickable="", enabled="true", package="com.twitter.android",
          class_name="", selected="", scrollable=""):
    return (
        f'<node text="{text}" content-desc="{desc}" '
        f'resource-id="{resource_id}" bounds="{bounds}" clickable="{clickable}" '
        f'enabled="{enabled}" package="{package}" class="{class_name}" '
        f'selected="{selected}" scrollable="{scrollable}"/>'
    )


class TestParseHierarchy(unittest.TestCase):
    def test_parses_bounds_and_state(self):
        nodes = parse_hierarchy(_hierarchy(_node(
            text="@handle", bounds="[100,200][400,300]", clickable="true",
            selected="true",
        )))
        self.assertEqual(len(nodes), 1)
        node = nodes[0]
        self.assertEqual((node.left, node.top, node.right, node.bottom),
                         (100, 200, 400, 300))
        self.assertEqual(node.center_x, 250.0)
        self.assertEqual(node.center_y, 250.0)
        self.assertTrue(node.clickable)
        self.assertTrue(node.selected)
        self.assertTrue(node.enabled)

    def test_empty_and_malformed_xml_returns_empty(self):
        self.assertEqual(parse_hierarchy(""), [])
        self.assertEqual(parse_hierarchy("not xml"), [])
        self.assertEqual(parse_hierarchy("<hierarchy><node"), [])

    def test_node_without_bounds_is_skipped(self):
        self.assertEqual(parse_hierarchy(_hierarchy(_node(bounds=""))), [])

    def test_negative_coordinates_accepted(self):
        nodes = parse_hierarchy(_hierarchy(_node(bounds="[-50,-30][200,100]")))
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0].left, -50)

    def test_repeated_text_nodes_all_kept(self):
        xml = _hierarchy(
            _node(text="Same", bounds="[10,10][100,50]"),
            _node(text="Same", bounds="[10,60][100,100]"),
        )
        nodes = parse_hierarchy(xml)
        self.assertEqual(len(nodes), 2)

    def test_display_within_check(self):
        node = parse_hierarchy(_hierarchy(_node(bounds="[0,0][1080,200]")))[0]
        self.assertTrue(node.is_within_display(1080, 2400))
        self.assertFalse(node.is_within_display(100, 100))
        off = parse_hierarchy(_hierarchy(_node(bounds="[0,2300][1080,2400]")))[0]
        self.assertTrue(off.is_within_display(1080, 2400))
        beyond = parse_hierarchy(_hierarchy(_node(bounds="[0,2450][1080,2500]")))[0]
        self.assertFalse(beyond.is_within_display(1080, 2400))


class TestFindNodes(unittest.TestCase):
    def setUp(self):
        self.nodes = parse_hierarchy(_hierarchy(
            _node(text="@handleA", bounds="[100,200][400,300]"),
            _node(desc="Show more", text="", bounds="[500,900][700,950]",
                  clickable="true"),
            _node(resource_id="com.twitter.android:id/rx5",
                  desc="Image", bounds="[10,10][300,300]"),
        ))

    def test_find_by_text_normalized(self):
        found = find_nodes(self.nodes, text="  @HANDLEa ")
        self.assertEqual(len(found), 1)

    def test_find_by_resource_id_exact(self):
        found = find_nodes(self.nodes, resource_id="com.twitter.android:id/rx5")
        self.assertEqual(len(found), 1)

    def test_find_nothing(self):
        self.assertEqual(find_nodes(self.nodes, text="no-such-text"), [])
        self.assertEqual(find_nodes(self.nodes, resource_id="x"), [])


class TestInteractByCoordinates(unittest.TestCase):
    def _nodes(self):
        return parse_hierarchy(_hierarchy(
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true", enabled="true"),
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true", enabled="true"),  # ambiguous
            _node(text="Disabled button", bounds="[500,900][700,950]",
                  clickable="true", enabled="false"),
            _node(text="Not clickable", bounds="[500,900][700,950]"),
        ))

    def test_success_returns_center(self):
        taps = []
        nodes = parse_hierarchy(_hierarchy(
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true")))
        result = interact_by_coordinates(nodes, text="Show more",
                                         display_width=1080,
                                         display_height=2400,
                                         tap_fn=lambda x, y: taps.append((x, y)))
        self.assertTrue(result["ok"], result)
        self.assertEqual(taps, [(600.0, 925.0)])
        self.assertEqual(result["coordinates"], [600.0, 925.0])

    def test_no_match_fails_closed(self):
        result = interact_by_coordinates(parse_hierarchy(_hierarchy(_node())),
                                         text="missing")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "no_match")

    def test_ambiguous_match_rejected(self):
        result = interact_by_coordinates(self._nodes(), text="Show more")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "ambiguous_match")

    def test_disabled_rejected(self):
        nodes = parse_hierarchy(_hierarchy(
            _node(text="Disabled button", bounds="[500,900][700,950]",
                  clickable="true", enabled="false")))
        result = interact_by_coordinates(nodes, text="Disabled button")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "no_clickable_match")

    def test_out_of_display_rejected(self):
        nodes = parse_hierarchy(_hierarchy(
            _node(text="Far", bounds="[1000,2300][1100,2400]",
                  clickable="true", enabled="true")))
        result = interact_by_coordinates(nodes, text="Far",
                                         display_width=1080,
                                         display_height=2400)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "bounds_out_of_display")

    def test_tap_failure_fails_closed(self):
        nodes = parse_hierarchy(_hierarchy(
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true")))

        def failing_tap(x, y):
            raise RuntimeError("tap failed")

        result = interact_by_coordinates(nodes, text="Show more",
                                         tap_fn=failing_tap)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "tap_failed")
        self.assertTrue(result["tap_error"].startswith("RuntimeError"))


class TestImageAttachmentDetection(unittest.TestCase):
    def test_avatar_not_attachment(self):
        node = parse_hierarchy(_hierarchy(_node(
            resource_id="com.twitter.android:id/profile_avatar",
            bounds="[0,0][100,100]")))[0]
        ok, reason = is_image_attachment_node(node)
        self.assertFalse(ok)
        self.assertEqual(reason, "avatar_or_profile_image")

    def test_zero_bounds_not_attachment(self):
        node = parse_hierarchy(_hierarchy(_node(
            resource_id="com.twitter.android:id/some_image",
            bounds="[0,0][0,0]")))[0]
        ok, reason = is_image_attachment_node(node)
        self.assertFalse(ok)

    def test_attachment_node_detected(self):
        node = parse_hierarchy(_hierarchy(_node(
            resource_id="com.twitter.android:id/attached_image_1",
            bounds="[50,700][500,900]")))[0]
        ok, reason = is_image_attachment_node(node)
        self.assertTrue(ok)
        self.assertIsNone(reason)


if __name__ == "__main__":
    unittest.main()
