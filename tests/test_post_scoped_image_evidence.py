"""Hermetic tests for evidence-backed, post-scoped X image association.

No live X/device/Shizuku/network/publishing/MBS action is performed. Temporary
files and synthetic XML only. Candidate 1's archived hierarchy is read-only
and SHA-verified when present; a deterministic fixture is explicitly labelled
otherwise. Production candidate data is never written.
"""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import quoteattr

from PIL import Image

import image_evidence as ie
import media_indexer as mi
import shared_image_export as sie
from publishing import meta_business_suite_attachment as attachment
from publishing import publish_manager
from xml_automation import parse_hierarchy

CANDIDATE_ID = "cand_c77325cc680c5bb000b1a38e11fc7a8d"
HANDLE = "@xingyuwang"
FINGERPRINT = "fp:cd9b2662f054d76da9eb2d62f83c374c"
ARCHIVE = Path(
    "/data/data/com.termux/files/usr/tmp/opencode/"
    "fresh_collect_persistent_1795640535/hierarchy/"
    "20261125T210402295134_AI_Machine_Learning_new_AI_model_released_screen3.xml"
)
ARCHIVE_SHA = (
    "d8a46ce8424642a0b174bd9366c1f216e7d6cab089adc2c0a324b84e02effad6"
)
CANDIDATE_1_PROVENANCE = {
    "top": 599,
    "bottom": 1831,
    "container_bounds": [0, 559, 1080, 1801],
    "next_author": "@EverymansAI",
    "next_author_top": 1832,
}


def _xmlnode(text="", desc="", resource_id="", bounds="[0,0][10,10]",
             cls="android.view.View", package="com.twitter.android",
             index="0"):
    return (
        "<node index=" + quoteattr(index) + " text=" + quoteattr(text)
        + " content-desc=" + quoteattr(desc)
        + " resource-id=" + quoteattr(resource_id)
        + " class=" + quoteattr(cls) + " package=" + quoteattr(package)
        + " checkable=\"false\" checked=\"false\" clickable=\"false\""
        + " enabled=\"true\" focusable=\"false\" focused=\"false\""
        + " scrollable=\"false\" long-clickable=\"false\" password=\"false\""
        + " selected=\"false\" bounds=" + quoteattr(bounds) + "/>"
    )


def _wrapper(children, bounds="[0,559][1080,1801]", index="0"):
    return (
        "<node index=" + quoteattr(index) + " text=\"\" resource-id=\"\""
        " class=\"android.view.View\" package=\"com.twitter.android\""
        " content-desc=\"\" checkable=\"false\" checked=\"false\""
        " clickable=\"false\" enabled=\"true\" focusable=\"false\""
        " focused=\"false\" scrollable=\"false\" long-clickable=\"false\""
        " password=\"false\" selected=\"false\" bounds="
        + quoteattr(bounds) + ">" + "".join(children) + "</node>"
    )


def _fixture_xml(media_bounds="[200,700][800,1000]",
                 include_above=False, include_adjacent=True):
    inside = [
        _xmlnode("@alice", bounds="[165,590][500,650]",
                 cls="android.widget.TextView"),
        _xmlnode("Body text for Alice", bounds="[165,660][900,950]",
                 cls="android.widget.TextView", index="1"),
        _xmlnode(desc="Media", bounds=media_bounds,
                 cls="android.widget.ImageView", index="2"),
    ]
    if include_above:
        inside.append(_xmlnode(
            desc="Image", bounds="[200,300][800,450]",
            cls="android.widget.ImageView", index="9",
        ))
    xml = "<hierarchy rotation=\"0\">" + _wrapper(inside)
    if include_adjacent:
        xml += _wrapper([
            _xmlnode("@bob", bounds="[165,1860][500,1910]",
                     cls="android.widget.TextView"),
            _xmlnode(desc="Image", bounds="[200,2200][900,2350]",
                     cls="android.widget.ImageView", index="1"),
        ], bounds="[0,1801][1080,2400]", index="1")
    return xml + "</hierarchy>"


def _candidate_post(**overrides):
    post = {
        "candidate_id": "cand_alice",
        "fingerprint": "fp:alice",
        "author": "Alice @alice",
        "author_handle": "@alice",
        "screen_region": {"top": 559, "bottom": 1800},
    }
    post.update(overrides)
    return post


def _candidate_one_xml():
    if ARCHIVE.is_file():
        xml = ARCHIVE.read_text(encoding="utf-8")
        digest = hashlib.sha256(xml.encode("utf-8")).hexdigest()
        if digest == ARCHIVE_SHA:
            return xml, "archive"
    # Deterministic fallback: never skipped, always reported by the test.
    return (
        "<hierarchy rotation=\"0\">"
        + _wrapper([
            _xmlnode("inKerk | 硬核老王", bounds="[165,590][487,650]",
                     cls="android.widget.TextView"),
            _xmlnode("@xingyuwang", bounds="[546,599][772,648]",
                     cls="android.widget.TextView", index="1"),
            _xmlnode("Body text", bounds="[165,655][1049,1667]",
                     cls="android.widget.TextView", index="2"),
        ], bounds="[0,559][1080,1801]")
        + _wrapper([
            _xmlnode("@EverymansAI", bounds="[165,1832][500,1881]",
                     cls="android.widget.TextView"),
            _xmlnode(desc="Media", bounds="[684,264][890,387]",
                     cls="android.widget.ImageView", index="1"),
            _xmlnode(desc="Image", bounds="[165,2388][1049,2400]",
                     cls="android.widget.ImageView", index="2"),
        ], bounds="[0,1801][1080,2400]", index="1")
        + "</hierarchy>",
        "deterministic-fixture",
    )


def _make_png(path, width=1080, height=2400):
    Image.new("RGB", (width, height), (40, 40, 40)).save(path, format="PNG")


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _session(tmp, label="capture_alice"):
    hierarchy = Path(tmp) / "hierarchy.xml"
    screenshot = Path(tmp) / "screenshot.png"
    hierarchy.write_text(_fixture_xml(), encoding="utf-8")
    _make_png(screenshot)
    return {
        "id": "session_alice",
        "started_at": "2026-11-26T00:00:00Z",
        "capture_label": label,
        "capture_session_id": f"{label}_session_alice",
        "hierarchy_path": str(hierarchy),
        "hierarchy_sha256": _sha256(hierarchy),
        "screenshot_path": str(screenshot),
        "screenshot_sha256": _sha256(screenshot),
        "viewport": [1080, 2400],
    }


def _decision_for(xml, post=None, **kwargs):
    decisions = ie.evaluate_attachment_nodes(
        xml, post or _candidate_post(), **kwargs
    )
    accepted = [
        item for item in decisions
        if item.get("validation") == ie.VALIDATION_VALIDATED
    ]
    return decisions, accepted


def _record(tmp, xml=None, post=None, session=None, decision=None):
    post = post or _candidate_post()
    session = session or _session(tmp)
    xml = xml or _fixture_xml()
    if decision is None:
        viewport = session.get("viewport")
        _, accepted = _decision_for(
            xml, post, viewport=tuple(viewport) if viewport else None
        )
        decision = accepted[0]
    from image_evidence import crop_to_bounds
    crop, meta = crop_to_bounds(
        session["screenshot_path"], decision["node"].bounds,
        os.path.join(tmp, "crops"), "alice_media",
    )
    return ie.build_image_evidence_record(
        post, decision["node"], crop, meta, session, decision=decision,
    )


class PostScopedAssociationTests(unittest.TestCase):
    def test_inside_verified_container_is_eligible(self):
        decisions, accepted = _decision_for(_fixture_xml())
        self.assertEqual(len(accepted), 1, decisions)
        self.assertEqual(accepted[0]["association"], ie.ASSOCIATION_COMMON_ANCESTOR)
        self.assertEqual(accepted[0]["association_proof"]["bounds"],
                         [0, 559, 1080, 1801])
        self.assertEqual(accepted[0]["node"].bounds, (200, 700, 800, 1000))

    def test_above_target_author_region_is_rejected(self):
        decisions, accepted = _decision_for(
            _fixture_xml(include_above=True, include_adjacent=False)
        )
        above = [d for d in decisions if d["node"].bounds[1] == 300]
        self.assertEqual(len(above), 1)
        self.assertEqual(above[0]["validation"], ie.VALIDATION_REJECTED)
        self.assertIn("outside", " ".join(above[0]["reasons"]).lower())
        self.assertNotIn([200, 300, 800, 450], [
            item["bounds"] for item in accepted
        ])

    def test_below_next_author_boundary_is_rejected(self):
        decisions, accepted = _decision_for(_fixture_xml())
        below = [d for d in decisions if d["node"].bounds[1] == 2200]
        self.assertEqual(below[0]["validation"], ie.VALIDATION_REJECTED)
        self.assertIn("boundary", " ".join(below[0]["reasons"]).lower())
        self.assertNotIn([200, 2200, 900, 2350], [
            item["bounds"] for item in accepted
        ])

    def test_adjacent_post_container_is_rejected(self):
        decisions, accepted = _decision_for(_fixture_xml())
        adjacent = [d for d in decisions if d["node"].bounds[1] == 2200]
        self.assertTrue(adjacent)
        self.assertEqual(adjacent[0]["validation"], ie.VALIDATION_REJECTED)
        self.assertIsNone(adjacent[0]["association_proof"])
        self.assertFalse(any(
            item["bounds"] == adjacent[0]["bounds"] for item in accepted
        ))

    def test_same_screen_presence_alone_does_not_associate(self):
        xml = _fixture_xml(include_adjacent=False)
        self.assertEqual(ie.find_attachment_nodes(xml), [])
        decisions = ie.evaluate_attachment_nodes(xml)
        self.assertFalse(any(
            d["validation"] == ie.VALIDATION_VALIDATED for d in decisions
        ))

    def test_missing_or_ambiguous_container_is_rejected(self):
        xml = (
            "<hierarchy rotation=\"0\">"
            + _xmlnode("@alice", bounds="[165,100][500,150]",
                       cls="android.widget.TextView")
            + _xmlnode(desc="Media", bounds="[200,200][800,500]",
                       cls="android.widget.ImageView", index="1")
            + "</hierarchy>"
        )
        decisions, accepted = _decision_for(xml)
        self.assertEqual(accepted, [], decisions)
        self.assertTrue(all(
            d["validation"] != ie.VALIDATION_VALIDATED for d in decisions
        ))

    def test_full_screen_wrapper_at_smaller_resolution_is_not_a_container(self):
        xml = (
            "<hierarchy rotation=\"0\">"
            + _wrapper([
                _xmlnode("@alice", bounds="[165,590][500,650]",
                         cls="android.widget.TextView"),
                _xmlnode("Body text", bounds="[165,700][900,900]",
                         cls="android.widget.TextView", index="1"),
                _xmlnode(desc="Image", bounds="[200,950][600,1100]",
                         cls="android.widget.ImageView", index="2"),
            ], bounds="[0,0][720,1280]")
            + "</hierarchy>"
        )
        post = _candidate_post(screen_region={"top": 0, "bottom": 1280})
        decisions = ie.evaluate_attachment_nodes(
            xml, post, viewport=(720, 1280)
        )
        self.assertFalse(any(
            item["validation"] == ie.VALIDATION_VALIDATED
            for item in decisions
        ), decisions)

    def test_detached_node_inside_region_is_not_validated(self):
        xml = (
            "<hierarchy rotation=\"0\">"
            + _wrapper([
                _xmlnode("@alice", bounds="[165,590][500,650]",
                         cls="android.widget.TextView"),
            ], bounds="[0,559][720,700]")
            + _wrapper([
                _xmlnode("Body text", bounds="[165,750][700,900]",
                         cls="android.widget.TextView"),
                _xmlnode(desc="Image", bounds="[200,950][600,1100]",
                         cls="android.widget.ImageView", index="2"),
            ], bounds="[0,700][720,1200]", index="1")
            + "</hierarchy>"
        )
        post = _candidate_post(screen_region={"top": 559, "bottom": 1200})
        decisions, accepted = _decision_for(
            xml, post, viewport=(720, 1280)
        )
        self.assertEqual(accepted, [], decisions)
        self.assertTrue(all(
            item["validation"] != ie.VALIDATION_VALIDATED
            for item in decisions
        ))

    def test_duplicate_identical_nodes_do_not_duplicate_media(self):
        media = _xmlnode(
            desc="Media", bounds="[200,700][800,1000]",
            cls="android.widget.ImageView", index="2",
        )
        duplicate = _xmlnode(
            desc="Media", bounds="[200,700][800,1000]",
            cls="android.widget.ImageView", index="3",
        )
        xml = (
            "<hierarchy rotation=\"0\">"
            + _wrapper([
                _xmlnode("@alice", bounds="[165,590][500,650]",
                         cls="android.widget.TextView"),
                _xmlnode("Body text for Alice", bounds="[165,660][900,950]",
                         cls="android.widget.TextView", index="1"),
                media,
                duplicate,
            ])
            + "</hierarchy>"
        )
        decisions, accepted = _decision_for(xml)
        self.assertEqual(len(accepted), 1, decisions)
        self.assertEqual(accepted[0]["duplicate_count"], 2)

    def test_existing_legitimate_detection_still_works(self):
        node = parse_hierarchy(
            "<hierarchy>" + _xmlnode(
                resource_id="com.twitter.android:id/media",
                desc="Image", bounds="[10,10][300,300]",
            ) + "</hierarchy>"
        )[0]
        ok, reason = __import__("xml_automation").is_image_attachment_node(node)
        self.assertTrue(ok, reason)
        decisions, accepted = _decision_for(_fixture_xml())
        self.assertEqual(len(accepted), 1)

    def test_author_avatar_is_not_treated_as_post_media(self):
        xml = _fixture_xml().replace(
            _xmlnode("@alice", bounds="[165,590][500,650]",
                     cls="android.widget.TextView"),
            _xmlnode("@alice", bounds="[165,590][500,650]",
                     cls="android.widget.TextView")
            + _xmlnode(desc="Alice", bounds="[22,591][145,714]",
                       cls="android.widget.ImageView", index="8"),
        )
        decisions, accepted = _decision_for(xml)
        self.assertEqual(len(accepted), 1, decisions)
        avatar = [d for d in decisions if d["node"].bounds == (22, 591, 145, 714)]
        self.assertEqual(avatar[0]["validation"], ie.VALIDATION_REJECTED)

    def test_text_proof_alone_never_validates_image_association(self):
        post = _candidate_post(
            hierarchy_proof={"verified": True, "source": "hierarchy-multi-node"}
        )
        _, accepted = _decision_for(_fixture_xml(), post)
        self.assertEqual(len(accepted), 1)
        no_post = ie.evaluate_attachment_nodes(_fixture_xml())
        self.assertFalse(any(
            d["validation"] == ie.VALIDATION_VALIDATED for d in no_post
        ))


class ProvenanceValidationTests(unittest.TestCase):
    def test_accepted_record_contains_complete_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            self.assertEqual(record["post_id"], "cand_alice")
            self.assertEqual(record["fingerprint"], "fp:alice")
            self.assertEqual(record["validation"], ie.VALIDATION_VALIDATED)
            self.assertEqual(record["association"], ie.ASSOCIATION_COMMON_ANCESTOR)
            self.assertEqual(record["author_handle"], "@alice")
            self.assertEqual(record["hierarchy_path"], _session(tmp)["hierarchy_path"])
            self.assertEqual(record["hierarchy_sha256"], _session(tmp)["hierarchy_sha256"])
            self.assertEqual(record["screenshot_path"], _session(tmp)["screenshot_path"])
            self.assertEqual(record["screenshot_sha256"], _session(tmp)["screenshot_sha256"])
            proof = record["association_proof"]
            self.assertEqual(proof["status"], "SAME_POST_CONTAINER")
            self.assertEqual(proof["method"], ie.ASSOCIATION_COMMON_ANCESTOR)
            self.assertEqual(proof["bounds"], [0, 559, 1080, 1801])
            self.assertEqual(proof["region"], {"top": 559, "bottom": 1800})
            self.assertEqual(proof["viewport"], [1080, 2400])
            self.assertEqual(
                record["capture_correspondence"]["viewport"], [1080, 2400]
            )
            self.assertTrue(any(
                "inside verified" in reason.lower()
                for reason in record["reasons"]
            ), record["reasons"])
            self.assertTrue(record["capture_signature"])
            self.assertEqual(record["node"]["bounds"], [200, 700, 800, 1000])
            self.assertEqual(record["node"]["attributes"]["bounds"],
                             "[200,700][800,1000]")
            self.assertTrue(record["crop"]["validated"])
            ok, reasons = ie.is_verified_image_evidence(record, _candidate_post())
            self.assertTrue(ok, reasons)

    def test_missing_hierarchy_path_or_hash_is_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(tmp)
            session["hierarchy_path"] = None
            record = _record(tmp, session=session)
            self.assertEqual(record["validation"], ie.VALIDATION_UNVERIFIED)
            self.assertEqual(record["association"], ie.ASSOCIATION_NONE)
            self.assertIsNone(record["association_proof"])
            ok, _ = ie.is_verified_image_evidence(record)
            self.assertFalse(ok)

    def test_missing_screenshot_path_or_hash_is_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(tmp)
            session["screenshot_sha256"] = None
            record = _record(tmp, session=session)
            self.assertEqual(record["validation"], ie.VALIDATION_UNVERIFIED)
            ok, _ = ie.is_verified_image_evidence(record)
            self.assertFalse(ok)

    def test_mixed_capture_provenance_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            other = Path(tmp) / "other.png"
            _make_png(other, width=100, height=100)
            record["screenshot_sha256"] = _sha256(other)
            ok, reasons = ie.is_verified_image_evidence(record, _candidate_post())
            self.assertFalse(ok)
            self.assertTrue(any("capture" in r.lower() for r in reasons), reasons)

    def test_candidate_identity_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            wrong = _candidate_post(
                candidate_id="cand_bob", fingerprint="fp:bob"
            )
            ok, reasons = ie.is_verified_image_evidence(record, wrong)
            self.assertFalse(ok)
            self.assertTrue(any("identity" in r.lower() for r in reasons), reasons)

    def test_tampered_hierarchy_or_crop_provenance_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            Path(record["hierarchy_path"]).write_text("<hierarchy/>", encoding="utf-8")
            ok, reasons = ie.is_verified_image_evidence(record)
            self.assertFalse(ok)
            self.assertTrue(any("hierarchy" in r.lower() for r in reasons), reasons)

    def test_recomputed_hashes_do_not_hide_changed_hierarchy(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            hierarchy = Path(record["hierarchy_path"])
            hierarchy.write_text("<hierarchy/>", encoding="utf-8")
            record["hierarchy_sha256"] = _sha256(hierarchy)
            record["capture_signature"] = ie._capture_signature(record)
            record["capture_correspondence"]["signature"] = (
                record["capture_signature"]
            )
            ok, reasons = ie.is_verified_image_evidence(record)
            self.assertFalse(ok)
            self.assertTrue(any(
                "association recheck" in r.lower() for r in reasons
            ), reasons)


class DownstreamGateTests(unittest.TestCase):
    def test_unverified_media_cannot_pass_mbs_preparation_or_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(tmp)
            session["hierarchy_sha256"] = None
            record = _record(tmp, session=session)
            source = Path(tmp) / "generated.png"
            _make_png(source)
            exported = sie.export_shared_image(
                str(source), identity="cand_alice",
                out_root=os.path.join(tmp, "shared"),
                image_evidence=[record],
                expected_fingerprint="fp:alice",
            )
            self.assertFalse(exported["ok"])
            candidate = {
                "candidate_id": "cand_alice",
                "generated_image_path": str(source),
                "image_evidence": [record],
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(str(caught.exception), "UNVERIFIED_IMAGE_EVIDENCE")
            status, info = mi.index_and_verify(
                str(source), candidate=candidate
            )
            self.assertEqual(status, mi.STATUS_UNVERIFIED_ATTACHMENT)
            self.assertTrue(info.get("reasons"))

    def test_evidence_list_cannot_be_reused_for_another_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            source = Path(tmp) / "generated.png"
            _make_png(source)
            exported = sie.export_shared_image(
                str(source), identity="cand_bob",
                out_root=os.path.join(tmp, "shared"),
                image_evidence=[record],
                expected_fingerprint="fp:bob",
            )
            self.assertFalse(exported["ok"])
            self.assertEqual(exported["error"], "UNVERIFIED_IMAGE_EVIDENCE")
            status, info = mi.index_and_verify(
                str(source), image_evidence=[record],
                expected_candidate_id="cand_bob",
                expected_fingerprint="fp:bob",
            )
            self.assertEqual(status, mi.STATUS_UNVERIFIED_ATTACHMENT)
            self.assertTrue(info.get("reasons"))

    def test_unverified_media_blocks_direct_publish_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _session(tmp)
            session["screenshot_sha256"] = None
            record = _record(tmp, session=session)
            candidate = {
                "candidate_id": "cand_alice",
                "validation_status": "VALID",
                "completeness": "COMPLETE",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "capture_evidence": {
                    "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                    "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                    "stitch_status": "STITCH_VERIFIED",
                    "review_reasons": [],
                },
                "image_evidence": [record],
            }
            result = publish_manager.publish_candidate(
                candidate, dry_run=True
            )
            self.assertEqual(result["error_code"], "UNVERIFIED_IMAGE_EVIDENCE")
            self.assertEqual(result["facebook"]["status"], "ERROR")

    def test_verified_media_does_not_block_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = _record(tmp)
            source = Path(tmp) / "generated.png"
            _make_png(source)
            exported = sie.export_shared_image(
                str(source), identity="cand_alice",
                out_root=os.path.join(tmp, "shared"),
                image_evidence=[record],
                expected_fingerprint="fp:alice",
            )
            self.assertTrue(exported["ok"], exported)


class CandidateOneArchivedRegressionTests(unittest.TestCase):
    def test_known_out_of_region_media_nodes_are_rejected(self):
        xml, source = _candidate_one_xml()
        self.assertIn(source, ("archive", "deterministic-fixture"))
        if source == "archive":
            self.assertEqual(
                hashlib.sha256(xml.encode("utf-8")).hexdigest(), ARCHIVE_SHA
            )
        post = {
            "candidate_id": CANDIDATE_ID,
            "fingerprint": FINGERPRINT,
            "author": "inKerk | 硬核老王 @xingyuwang",
            "author_handle": HANDLE,
            "screen_region": {
                "top": CANDIDATE_1_PROVENANCE["top"],
                "bottom": CANDIDATE_1_PROVENANCE["bottom"],
            },
        }
        decisions = ie.evaluate_attachment_nodes(
            xml, post,
            boundary={
                "top": CANDIDATE_1_PROVENANCE["next_author_top"],
                "handle": CANDIDATE_1_PROVENANCE["next_author"],
                "source": "hierarchy",
            },
        )
        known = {
            (684, 264, 890, 387): "Media",
            (165, 2388, 1049, 2400): "Image",
        }
        found = {}
        for decision in decisions:
            bounds = tuple(decision["node"].bounds)
            if bounds in known:
                found[bounds] = decision
        self.assertEqual(set(found), set(known), decisions)
        for bounds, decision in found.items():
            self.assertEqual(
                decision["validation"], ie.VALIDATION_REJECTED,
                (bounds, decision["reasons"]),
            )
        self.assertFalse(any(
            d["validation"] == ie.VALIDATION_VALIDATED for d in decisions
        ), decisions)


if __name__ == "__main__":
    unittest.main()
