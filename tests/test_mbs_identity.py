"""Mocked, synthetic tests for Meta Business Suite publish identity checks.

No real device commands, app launches, screenshots, OCR engine, or publishing
actions are performed here. Every hierarchy XML document and OCR word list is
hand-built in this file. These tests prove decision logic on mocked evidence
ONLY -- they are NOT real-device identity verification.
"""

import unittest
from xml.sax.saxutils import quoteattr

from publishing import mbs_identity as ident


def node(text="", desc="", resource_id="", selected=False, checked=False,
         enabled=True, package=None):
    """Build one synthetic uiautomator node."""
    attributes = []
    if package is not None:
        attributes.append("package=" + quoteattr(package))
    attributes.extend([
        "class=" + quoteattr("android.widget.TextView"),
        'text=' + quoteattr(text),
        "content-desc=" + quoteattr(desc),
        "resource-id=" + quoteattr(resource_id),
        'selected="true"' if selected else 'selected="false"',
        'checked="true"' if checked else 'checked="false"',
        'enabled="true"' if enabled else 'enabled="false"',
        'bounds="[0,0][200,80]"',
    ])
    return "<node " + " ".join(attributes) + " />"


def hierarchy(nodes, package=ident.DEFAULT_PACKAGE, extra_attributes=""):
    """Build one synthetic uiautomator hierarchy document."""
    package_attribute = (
        " package=" + quoteattr(package) if package is not None else ""
    )
    return (
        "<hierarchy" + package_attribute + extra_attributes + ">"
        + "".join(nodes)
        + "</hierarchy>"
    )


def composer_nodes(account="Randomly Wired", page="Randomly Wired",
                   instagram="wiredrandomly", instagram_connected=True,
                   page_selected=True, composer_visible=True):
    """Synthetic structured evidence for the composer screen."""
    nodes = [
        node(
            text="Account: " + account,
            resource_id="com.facebook.pages.app:id/account_name",
            selected=True,
        ),
        node(text="Home", resource_id="com.facebook.pages.app:id/home_tab"),
        node(
            text=("Selected Page: " if page_selected else "Page: ") + page,
            resource_id=(
                "com.facebook.pages.app:id/composer_page"
                if composer_visible
                else "com.facebook.pages.app:id/page_label"
            ),
            selected=page_selected,
            checked=page_selected,
        ),
    ]
    if composer_visible:
        nodes.append(
            node(
                text="Write something...",
                resource_id="com.facebook.pages.app:id/composer_input",
            )
        )
    nodes.extend([
        node(
            text="Instagram Business: " + instagram,
            resource_id="com.facebook.pages.app:id/ig_destination",
            checked=instagram_connected,
            selected=instagram_connected,
        ),
        node(
            text="Connected" if instagram_connected else "Not connected",
            resource_id="com.facebook.pages.app:id/ig_connection_status",
        ),
    ])
    return nodes


def review_nodes():
    """Synthetic review-screen identity evidence (same identity as composer)."""
    return composer_nodes() + [
        node(
            text="Review post",
            resource_id="com.facebook.pages.app:id/review_header",
        )
    ]


OCR_WORDS = [
    {"text": "Randomly Wired"},  # Home-screen OCR marker: corroboration only.
    {"text": "Write something..."},
    {"text": "Instagram"},
]


class MbsIdentityCorrectIdentityTests(unittest.TestCase):
    def test_correct_composer_identity_is_verified(self):
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(composer_nodes()), screen="composer"
        )

        self.assertTrue(result["verified"], result)
        self.assertIsNone(result["error_code"])
        self.assertEqual(
            set(result), {"verified", "error_code", "evidence", "fingerprint"}
        )
        self.assertIsInstance(result["fingerprint"], str)
        self.assertTrue(result["fingerprint"].startswith("mbsid1:"))
        evidence = result["evidence"]
        self.assertEqual(evidence["account"], "Randomly Wired")
        self.assertEqual(evidence["page"], "Randomly Wired")
        self.assertEqual(evidence["instagram"], "wiredrandomly")
        self.assertEqual(evidence["package"], ident.DEFAULT_PACKAGE)
        self.assertTrue(evidence["page_selected"])
        self.assertTrue(evidence["instagram_connected"])
        self.assertTrue(evidence["composer_associated"])
        self.assertEqual(evidence["screen"], "composer")
        self.assertEqual(evidence["source"], "hierarchy+ocr")

    def test_structured_evidence_alone_verifies_without_ocr(self):
        result = ident.verify_publish_identity(
            [], hierarchy(composer_nodes()), screen="composer"
        )

        self.assertTrue(result["verified"], result)
        self.assertEqual(result["evidence"]["source"], "hierarchy")
        self.assertEqual(result["evidence"]["ocr_corroboration"], [])

    def test_role_labelled_resource_ids_support_bare_names(self):
        nodes = [
            node(
                text="Randomly Wired",
                resource_id="com.facebook.pages.app:id/account_name",
                selected=True,
            ),
            node(
                text="Randomly Wired",
                resource_id="com.facebook.pages.app:id/composer_page_name",
                selected=True,
            ),
            node(
                text="Write something...",
                resource_id="com.facebook.pages.app:id/composer_input",
            ),
            node(
                text="wiredrandomly",
                resource_id="com.facebook.pages.app:id/instagram_account_name",
                checked=True,
            ),
        ]
        result = ident.verify_publish_identity(
            [], hierarchy(nodes), screen="composer"
        )

        self.assertTrue(result["verified"], result)
        self.assertEqual(result["evidence"]["account"], "Randomly Wired")
        self.assertEqual(result["evidence"]["page"], "Randomly Wired")
        self.assertEqual(result["evidence"]["instagram"], "wiredrandomly")

    def test_review_with_matching_baseline_is_verified(self):
        baseline = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(composer_nodes()), screen="composer"
        )["fingerprint"]
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(review_nodes()),
            screen="review",
            baseline=baseline,
        )

        self.assertTrue(result["verified"], result)
        self.assertEqual(result["fingerprint"], baseline)
        self.assertTrue(result["evidence"]["review_identity_visible"])


class MbsIdentityWrongIdentityTests(unittest.TestCase):
    def test_wrong_account_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(account="Wrong Account")),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_ACCOUNT_MISMATCH)

    def test_wrong_page_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(page="Wrong Page")),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_PAGE_MISMATCH)

    def test_ambiguous_account_identity_is_rejected(self):
        nodes = composer_nodes() + [
            node(
                text="Account: Other Account",
                resource_id="com.facebook.pages.app:id/account_switcher",
            )
        ]
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(nodes), screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_ACCOUNT_AMBIGUOUS)

    def test_page_not_selected_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(page_selected=False)),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_PAGE_NOT_SELECTED)

    def test_composer_not_associated_with_page_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(composer_visible=False)),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], ident.ERROR_COMPOSER_NOT_ASSOCIATED
        )

    def test_review_without_review_identity_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes()),
            screen="review",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], ident.ERROR_REVIEW_IDENTITY_NOT_VISIBLE
        )


class MbsIdentityInstagramTests(unittest.TestCase):
    def test_missing_instagram_destination_is_rejected(self):
        nodes = [n for n in composer_nodes() if "ig_" not in n]
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(nodes), screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], ident.ERROR_INSTAGRAM_NOT_VERIFIED
        )

    def test_disconnected_instagram_destination_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(instagram_connected=False)),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], ident.ERROR_INSTAGRAM_DISCONNECTED
        )

    def test_wrong_instagram_destination_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(instagram="Wrong Instagram")),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_INSTAGRAM_MISMATCH)

    def test_instagram_is_not_inferred_from_facebook_page_name(self):
        # The Facebook Page is correct, but no Instagram evidence exists.
        nodes = composer_nodes()
        nodes = [
            n for n in nodes
            if "Instagram" not in n and "ig_" not in n and "Connected" not in n
        ]
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(nodes), screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], ident.ERROR_INSTAGRAM_NOT_VERIFIED
        )


class MbsIdentityHierarchyIntegrityTests(unittest.TestCase):
    def test_missing_hierarchy_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy_xml=None, screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_OCR_ONLY_EVIDENCE)

    def test_no_evidence_at_all_is_rejected(self):
        result = ident.verify_publish_identity(
            [], hierarchy_xml="   ", screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_HIERARCHY_MISSING)

    def test_unreadable_hierarchy_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy_xml="<hierarchy><node text='broken'",
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_HIERARCHY_UNREADABLE)

    def test_stale_evidence_marker_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(), extra_attributes=' stale="true"'),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_HIERARCHY_STALE)

    def test_old_capture_timestamp_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(
                composer_nodes(),
                extra_attributes=' captured_at="2020-01-01T00:00:00Z"',
            ),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_HIERARCHY_STALE)

    def test_foreign_package_is_rejected(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes(), package="com.twitter.android"),
            screen="composer",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_FOREIGN_PACKAGE)

    def test_unrelated_system_ui_tokens_are_ignored(self):
        """Real full-screen dumps contain other packages' nodes; they must
        not make the MBS identity gate permanently unsatisfiable."""
        nodes = composer_nodes()
        nodes.append(
            node(
                text="com.android.systemui status bar",
                resource_id="com.android.systemui:id/status_bar",
            )
        )
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(nodes), screen="composer"
        )

        self.assertTrue(result["verified"], result)

    def test_explicit_foreign_node_package_is_rejected(self):
        nodes = composer_nodes()
        nodes.append(node(text="Other app control",
                          package="com.example.evil"))
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(nodes), screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_FOREIGN_PACKAGE)


class MbsIdentityBaselineAndConflictTests(unittest.TestCase):
    def test_identity_change_between_composer_and_review_is_rejected(self):
        baseline = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(composer_nodes()), screen="composer"
        )["fingerprint"]
        changed_expected = dict(ident.EXPECTED_IDENTITY, page="Different Page")
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(
                composer_nodes(page="Different Page") + [
                    node(text="Review post", resource_id="id/review_header")
                ]
            ),
            expected=changed_expected,
            screen="review",
            baseline=baseline,
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_IDENTITY_CHANGED)
        self.assertNotEqual(result["fingerprint"], baseline)

    def test_conflicting_ocr_cannot_verify_identity(self):
        conflicting_words = OCR_WORDS + [{"text": "Account: Other Account"}]
        result = ident.verify_publish_identity(
            conflicting_words, hierarchy(composer_nodes()), screen="composer"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_OCR_CONFLICT)

    def test_invalid_baseline_fails_closed(self):
        result = ident.verify_publish_identity(
            OCR_WORDS,
            hierarchy(composer_nodes()),
            screen="review",
            baseline="UNVERIFIED",
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_INVALID_BASELINE)

    def test_unknown_screen_fails_closed(self):
        result = ident.verify_publish_identity(
            OCR_WORDS, hierarchy(composer_nodes()), screen="home"
        )

        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], ident.ERROR_INVALID_SCREEN)


if __name__ == "__main__":
    unittest.main()
