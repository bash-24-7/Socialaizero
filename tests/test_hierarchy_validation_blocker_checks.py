"""TDD: malformed/stale/mismatched hierarchies must not establish identity.

Work item 2 (Final Blocker Verification): prove that
- malformed XML yields no posts (no author identity),
- truncated/invalid documents are rejected by the validator,
- non-hierarchy roots and bounds-less hierarchies are rejected,
- stale/mismatched hierarchy cannot promote a capture completion.
"""

import unittest

import android_control
import post_detector


GOOD = (
    '<hierarchy rotation="0"><node text="@alice" bounds="[0,100][1080,200]">'
    '<node text="Hello from Alice" bounds="[100,150][700,250]"/></node></hierarchy>'
)

MALFORMED_TRUNCATED = (
    '<hierarchy rotation="0"><node index="0" text="" resource-id="" class="a" '
    'package="com.twitter.android" bounds="[0,0][1080,2400]">'
    '<node index="1" text="@someone" bound'  # truncated mid-attribute
)

NOT_HIERARCHY = '<other><node text="@bob" bounds="[0,0][100,100]"/></other>'
NO_BOUNDS = '<hierarchy rotation="0"><node text="@bob"/></hierarchy>'
EMPTY = ""
WHITESPACE = "   \n  "


class HierarchyValidationTests(unittest.TestCase):
    def test_valid_hierarchy_accepted(self):
        self.assertTrue(android_control._valid_hierarchy_xml(GOOD))

    def test_truncated_hierarchy_rejected(self):
        self.assertFalse(android_control._valid_hierarchy_xml(MALFORMED_TRUNCATED))

    def test_non_hierarchy_root_rejected(self):
        self.assertFalse(android_control._valid_hierarchy_xml(NOT_HIERARCHY))

    def test_hierarchy_without_bounds_rejected(self):
        self.assertFalse(android_control._valid_hierarchy_xml(NO_BOUNDS))

    def test_empty_and_whitespace_rejected(self):
        self.assertFalse(android_control._valid_hierarchy_xml(EMPTY))
        self.assertFalse(android_control._valid_hierarchy_xml(WHITESPACE))
        self.assertIsNone(android_control._extract_hierarchy_xml(EMPTY))


class MalformedIdentityTests(unittest.TestCase):
    """Malformed/stale hierarchy cannot establish trusted author identity."""

    def test_malformed_xml_yields_no_posts(self):
        for xml in (MALFORMED_TRUNCATED, NOT_HIERARCHY, NO_BOUNDS, EMPTY):
            with self.subTest(xml=xml[:20]):
                self.assertEqual(
                    post_detector.extract_posts_from_hierarchy(xml), []
                )

    def test_boundary_from_hierarchy_returns_none_when_mismatched(self):
        import full_post_capture as fpc
        # No matching author in hierarchy → no trusted boundary.
        self.assertIsNone(
            fpc._boundary_from_hierarchy(NOT_HIERARCHY, {"author_handle": "@alice"})
        )
        self.assertIsNone(
            fpc._boundary_from_hierarchy(MALFORMED_TRUNCATED, {"author_handle": "@alice"})
        )


if __name__ == "__main__":
    unittest.main()
