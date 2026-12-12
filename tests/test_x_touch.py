"""Tests for x_touch: XML-first validated taps (mocked, no device)."""

import unittest
from unittest import mock

import x_touch


def _hier(*nodes):
    return "<hierarchy>" + "".join(nodes) + "</hierarchy>"


def _node(text="", desc="", resource_id="", bounds="[100,200][400,300]",
          clickable="true", enabled="true", package="com.twitter.android"):
    return (f'<node text="{text}" content-desc="{desc}" '
            f'resource-id="{resource_id}" bounds="{bounds}" clickable="{clickable}" '
            f'enabled="{enabled}" package="{package}"/>')


def _xml_for(node_text):
    return _hier(_node(text=node_text))


class MatchNodeTests(unittest.TestCase):
    def test_match_exact_text(self):
        node = x_touch.match_node(_xml_for("Show more"), text="Show more",
                                  display_dims=(1080, 2400))
        self.assertIsNotNone(node)
        self.assertEqual(node["bounds"], [100, 200, 400, 300])
        self.assertEqual(node["center"], [250.0, 250.0])

    def test_no_match_when_absent(self):
        self.assertIsNone(x_touch.match_node(_xml_for("Something else"),
                                             text="Show more"))

    def test_ambiguous_match_returns_none(self):
        xml = _hier(_node(text="Show more"), _node(text="Show more"))
        self.assertIsNone(x_touch.match_node(xml, text="Show more"))

    def test_non_clickable_returns_none(self):
        xml = _hier(_node(text="hello", clickable="false"))
        self.assertIsNone(x_touch.match_node(xml, text="hello",
                                             display_dims=(1080, 2400)))

    def test_out_of_display_returns_none(self):
        xml = _hier(_node(text="Far", bounds="[1000,2300][1100,2400]"))
        self.assertIsNone(x_touch.match_node(xml, text="Far",
                                             display_dims=(1080, 2400)))


class TapAndVerifyTests(unittest.TestCase):
    def test_tap_then_fresh_hierarchy(self):
        node = x_touch.match_node(_xml_for("Show more"), text="Show more",
                                  display_dims=(1080, 2400))
        taps = []
        with mock.patch.object(x_touch, "display_dims", return_value=(1080, 2400)):
            fresh = x_touch.tap_and_verify(
                _xml_for("Show more"), node,
                tap_fn=lambda x, y: taps.append((x, y)),
                capture_fn=lambda: _xml_for("expanded"),
            )
        self.assertEqual(taps, [(250.0, 250.0)])
        self.assertTrue(fresh.startswith("<hierarchy"))

    def test_stale_node_rejected(self):
        node = x_touch.match_node(_xml_for("Show more"), text="Show more",
                                  display_dims=(1080, 2400))
        with mock.patch.object(x_touch, "display_dims", return_value=(1080, 2400)):
            with self.assertRaises(x_touch.TouchError):
                x_touch.tap_and_verify(
                    _hier(_node(text="Other")), node,
                    tap_fn=lambda x, y: None,
                )


class BodyTapNodeTests(unittest.TestCase):
    def test_finds_body_node_in_region(self):
        xml = _hier(
            _node(text="@handle", bounds="[100,200][400,300]"),
            _node(text="Body text here", bounds="[100,400][600,900]"),
        )
        post = {"screen_region": {"top": 350, "bottom": 1000}}
        node = x_touch.body_tap_node(xml, post)
        self.assertEqual(node["text"], "Body text here")
        self.assertEqual(node["bounds"], [100, 400, 600, 900])

    def test_missing_region_rejected(self):
        xml = _hier(_node(text="Body"))
        with self.assertRaises(x_touch.TouchError):
            x_touch.body_tap_node(xml, {"screen_region": None})

    def test_zero_bounds_rejected(self):
        xml = _hier(_node(text="Body", bounds="[0,0][0,0]"))
        with self.assertRaises(x_touch.TouchError):
            x_touch.body_tap_node(xml, {"screen_region": {"top": 0, "bottom": 500}})


if __name__ == "__main__":
    unittest.main()
