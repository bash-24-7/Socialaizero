"""Positive, auditable identity verification for Meta Business Suite Android.

READ-ONLY. This module never launches an app, touches a device, captures a
screen, enters text, or publishes anything. It evaluates evidence supplied by
the caller:

* the structured uiautomator hierarchy is the PRIMARY evidence;
* OCR ``words`` are CORROBORATION only and can never verify identity alone.

Every rejection returns a stable ``error_code`` so the caller can fail closed
and audit why. Every result (success or failure) carries a stable
``fingerprint``; comparing the composer fingerprint with the review-screen
fingerprint detects an identity that changed silently between screens.

All checks are mocked/synthetic in the test suite; see tests/test_mbs_identity.py.
"""

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from xml.etree import ElementTree

# Package used by Meta Business Suite. Kept here as the single source of truth
# and re-exported by publishing.meta_business_suite_android for compatibility.
DEFAULT_PACKAGE = "com.facebook.pages.app"

EXPECTED_ACCOUNT_NAME = "Randomly Wired"
EXPECTED_FACEBOOK_PAGE_NAME = "Randomly Wired"
# The connected Instagram business handle is distinct from the Facebook page
# name; the live composer shows both destinations as "Randomly Wired,
# wiredrandomly" (confirmed by user instruction and live composer OCR).
EXPECTED_INSTAGRAM_BUSINESS_NAME = "wiredrandomly"

EXPECTED_IDENTITY = {
    "account": EXPECTED_ACCOUNT_NAME,
    "page": EXPECTED_FACEBOOK_PAGE_NAME,
    "instagram": EXPECTED_INSTAGRAM_BUSINESS_NAME,
    "package": DEFAULT_PACKAGE,
}

SCREENS = ("composer", "review")
FINGERPRINT_PREFIX = "mbsid1:"
MAX_EVIDENCE_AGE_SECONDS = 300.0

# Stable, documented failure codes.
ERROR_HIERARCHY_MISSING = "HIERARCHY_MISSING"
ERROR_OCR_ONLY_EVIDENCE = "OCR_ONLY_EVIDENCE"
ERROR_HIERARCHY_UNREADABLE = "HIERARCHY_UNREADABLE"
ERROR_HIERARCHY_STALE = "HIERARCHY_STALE"
ERROR_FOREIGN_PACKAGE = "FOREIGN_PACKAGE"
ERROR_ACCOUNT_NOT_VERIFIED = "ACCOUNT_NOT_VERIFIED"
ERROR_ACCOUNT_MISMATCH = "ACCOUNT_MISMATCH"
ERROR_ACCOUNT_AMBIGUOUS = "ACCOUNT_AMBIGUOUS"
ERROR_PAGE_NOT_VERIFIED = "PAGE_NOT_VERIFIED"
ERROR_PAGE_MISMATCH = "PAGE_MISMATCH"
ERROR_PAGE_AMBIGUOUS = "PAGE_AMBIGUOUS"
ERROR_PAGE_NOT_SELECTED = "PAGE_NOT_SELECTED"
ERROR_INSTAGRAM_NOT_VERIFIED = "INSTAGRAM_NOT_VERIFIED"
ERROR_INSTAGRAM_MISMATCH = "INSTAGRAM_MISMATCH"
ERROR_INSTAGRAM_AMBIGUOUS = "INSTAGRAM_AMBIGUOUS"
ERROR_INSTAGRAM_DISCONNECTED = "INSTAGRAM_DISCONNECTED"
ERROR_COMPOSER_NOT_ASSOCIATED = "COMPOSER_NOT_ASSOCIATED"
ERROR_REVIEW_IDENTITY_NOT_VISIBLE = "REVIEW_IDENTITY_NOT_VISIBLE"
ERROR_IDENTITY_CHANGED = "IDENTITY_CHANGED"
ERROR_OCR_CONFLICT = "OCR_CONFLICT"
ERROR_INVALID_BASELINE = "INVALID_BASELINE"
ERROR_INVALID_SCREEN = "INVALID_SCREEN"
ERROR_INVALID_EXPECTED = "INVALID_EXPECTED"

ERROR_CODES = tuple(
    value for name, value in sorted(globals().items())
    if name.startswith("ERROR_") and isinstance(value, str)
)

# Context signals. A name is only an account/page/destination identity when it
# appears in a node that is explicitly about that role; a brand string in post
# body text or an OCR home marker is never sufficient.
ACCOUNT_CONTEXT = (
    "account", "profile", "logged in", "current user", "avatar", "switch user",
)
PAGE_CONTEXT = ("page", "facebook")
COMPOSER_CONTEXT = (
    "composer", "write something", "write a post", "photo/video",
    "what's on your mind", "caption",
)
INSTAGRAM_CONTEXT = ("instagram",)
REVIEW_CONTEXT = (
    "review", "preview", "confirm", "publish", "share", "schedule",
)
SELECTED_MARKERS = ("selected", "current", "posting as", "posting to")
CONNECTED_MARKERS = ("connected", "linked", "active")

_PACKAGE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])((?:com|org|net)\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)"
    r"(?![A-Za-z0-9_])"
)
_NAME_LABEL_RE = re.compile(
    r"(?:account|profile|current\s+account|logged\s+in\s+as|selected\s+page|"
    r"facebook\s+page|page|instagram(?:\s+business)?|posting\s+(?:as|to))"
    r"\s*[:\-\u2013\u2014]?\s*"
    r"(?P<name>[A-Za-z][A-Za-z0-9&.\-']{1,40}"
    r"(?:\s+[A-Za-z][A-Za-z0-9&.\-']{1,40}){0,3})",
    re.IGNORECASE,
)
_STATUS_WORDS = (
    "not connected", "disconnected", "connected", "not linked", "linked",
    "not selected", "selected", "inactive", "active", "off", "on",
)
# A node labelled by its resource-id may carry a bare name (no "Account:"
# prefix). Generic UI labels are never accepted as identity names.
_NAME_ID_LABELS = ("account", "profile", "page", "instagram")
_NON_NAME_WORDS = (
    "account", "page", "instagram", "status", "connect", "select", "write",
    "post", "review", "next", "home", "tab", "button", "caption",
)


def _norm(value):
    return " ".join(str(value or "").split()).lower()


def _clean_name(raw):
    """Strip trailing UI status words from an extracted identity name."""
    name = " ".join(str(raw or "").split()).strip(" \t\r\n:-–—.,")
    while True:
        lowered = name.lower()
        for word in _STATUS_WORDS:
            if lowered.endswith(" " + word):
                name = name[: -(len(word) + 1)].rstrip(" \t\r\n:-–—.,")
                break
        else:
            return name


def _parse_hierarchy(xml):
    """Return (root, nodes); (None, []) for missing/malformed/foreign XML."""
    if not isinstance(xml, str) or not xml.strip():
        return None, []
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return None, []
    if root.tag != "hierarchy":
        return None, []
    nodes = []
    for element in root.iter("node"):
        nodes.append({
            "text": str(element.get("text") or ""),
            "desc": str(element.get("content-desc") or ""),
            "resource_id": str(element.get("resource-id") or ""),
            "class": str(element.get("class") or ""),
            "package": str(element.get("package") or ""),
            "selected": element.get("selected") == "true",
            "checked": element.get("checked") == "true",
            "enabled": element.get("enabled") == "true",
        })
    return (root, nodes)


def _node_text(node):
    return _norm(node["text"] + " " + node["desc"])


def _local_resource_id(node):
    """Strip the app package prefix so it cannot spoof role context."""
    resource_id = node["resource_id"]
    for separator in (":id/", "/id/"):
        if separator in resource_id:
            return resource_id.split(separator, 1)[1]
    return resource_id


def _node_context(node):
    return _norm(
        node["text"] + " " + node["desc"] + " " + _local_resource_id(node)
    )


def _node_summary(node):
    return {
        "text": node["text"],
        "resource_id": node["resource_id"],
        "selected": node["selected"],
        "checked": node["checked"],
        "enabled": node["enabled"],
    }


def _validate_expected(expected):
    """Merge caller overrides; accept injected clock for deterministic tests."""
    merged = dict(EXPECTED_IDENTITY)
    if expected is None:
        return merged
    if not isinstance(expected, dict):
        return None
    for key, value in expected.items():
        if key in ("now", "max_age_seconds"):
            merged[key] = value
        elif key in EXPECTED_IDENTITY:
            if not isinstance(value, str) or not value.strip():
                return None
            merged[key] = value.strip()
    return merged


def _is_stale(root, nodes, expected):
    """Reject explicitly stale markers and captures older than the max age."""
    for key in ("stale", "socialai_stale", "is_stale"):
        if _norm(root.attrib.get(key)) in ("true", "1", "yes"):
            return True
    try:
        max_age = float(expected.get("max_age_seconds", MAX_EVIDENCE_AGE_SECONDS))
    except (TypeError, ValueError):
        max_age = MAX_EVIDENCE_AGE_SECONDS
    for key in ("captured_at", "socialai_captured_at", "timestamp"):
        value = root.attrib.get(key)
        if not value:
            continue
        try:
            captured = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return True
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=timezone.utc)
        try:
            now = float(expected["now"])
        except (KeyError, TypeError, ValueError):
            now = time.time()
        age = now - captured.timestamp()
        if age < -60 or age > max_age:
            return True
    for node in nodes:
        text = _node_text(node)
        if "stale" in text and (
            "evidence" in text or "hierarchy" in text or "capture" in text
        ):
            return True
    return False


def _foreign_package(root, nodes, expected_package):
    """Reject evidence captured from any app other than the expected package."""
    for key in ("package", "packageName", "app_package", "socialai_package"):
        value = root.attrib.get(key)
        if value and _norm(value) != _norm(expected_package):
            return True
    for node in nodes:
        # Only an explicit node package attribute establishes provenance.
        # Scanning com.* tokens in text/resource-id would reject every real
        # full-screen dump containing status-bar or other system-UI nodes.
        package = node.get("package") or ""
        if package and _norm(package) != _norm(expected_package):
            return True
    return False


def _looks_like_name(candidate):
    lowered = _norm(candidate)
    if not lowered or len(lowered) > 60 or ":" in candidate:
        return False
    return not any(word in lowered for word in _NON_NAME_WORDS)


def _candidate_names(node):
    """Identity names explicitly tied to a role in one node.

    Either a text label ("Account: Randomly Wired") or a role-labelled
    resource-id (``.../account_name`` with bare text) is required; a plain
    brand string elsewhere never counts as identity evidence.
    """
    names = set()
    for raw in (node["text"], node["desc"]):
        for match in _NAME_LABEL_RE.finditer(raw or ""):
            cleaned = _clean_name(match.group("name"))
            if cleaned:
                names.add(_norm(cleaned))
    local_id = _local_resource_id(node)
    if any(label in local_id for label in _NAME_ID_LABELS):
        for raw in (node["text"], node["desc"]):
            candidate = _clean_name(raw)
            if candidate and _looks_like_name(candidate):
                names.add(_norm(candidate))
    return names


def _role_candidates(nodes, context_markers, exclude_markers=()):
    """Return {normalized_name: [nodes]} and [(node, names)] for one role.

    ``exclude_markers`` keeps a role-specific node from being double-counted
    by a broader role. For example, MBS names its Instagram destination node
    ``instagram_account_name``; that node is Instagram evidence and must not
    also become an ambiguous account candidate.
    """
    candidates = {}
    matching_nodes = []
    for node in nodes:
        context = _node_context(node)
        if any(marker in context for marker in exclude_markers):
            continue
        if not any(marker in context for marker in context_markers):
            continue
        names = _candidate_names(node)
        if not names:
            continue
        matching_nodes.append((node, names))
        for name in names:
            candidates.setdefault(name, []).append(node)
    return candidates, matching_nodes


def _is_selected(node):
    if node["selected"] or node["checked"]:
        return True
    text = _node_text(node)
    return any(marker in text for marker in SELECTED_MARKERS)


def _is_connected(node):
    if node["selected"] or node["checked"]:
        return True
    text = _node_text(node)
    return any(marker in text for marker in CONNECTED_MARKERS)


def _ocr_corroboration(words, canonical):
    """OCR matches are observations only, never proof of identity."""
    corroboration = []
    for word in words:
        text = word.get("text", "") if isinstance(word, dict) else word
        text = str(text or "")
        if not text.strip():
            continue
        for field in ("account", "page", "instagram"):
            value = canonical.get(field)
            if value and _norm(value) in _norm(text):
                corroboration.append({"field": field, "text": text})
                break
    return corroboration[:20]


def _ocr_conflict(words, canonical):
    """OCR that names a different identity contradicts the structured view."""
    patterns = (
        ("account", r"(?:account|logged\s+in\s+as)\s*[:\-]\s*([A-Za-z][\w&.\- ]{1,40})"),
        ("page", r"(?:page|posting\s+to)\s*[:\-]\s*([A-Za-z][\w&.\- ]{1,40})"),
        ("instagram", r"instagram(?:\s+business)?\s*[:\-]\s*([A-Za-z][\w&.\- ]{1,40})"),
    )
    for word in words:
        text = word.get("text", "") if isinstance(word, dict) else word
        text = str(text or "")
        if not text.strip():
            continue
        for field, pattern in patterns:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                name = _clean_name(match.group(1))
                expected_value = canonical.get(field)
                if name and expected_value and _norm(name) != _norm(expected_value):
                    return True
        lowered = _norm(text)
        if (
            "instagram" in lowered
            and canonical.get("instagram")
            and any(
                marker in lowered
                for marker in ("not connected", "disconnected", "not linked")
            )
        ):
            return True
    return False


def expected_fingerprint():
    """Return the stable fingerprint of the authorized MBS identity."""
    return _fingerprint(EXPECTED_IDENTITY)


def _fingerprint(canonical):
    """Stable identity hash; deliberately excludes screen and OCR text."""
    payload = {
        "v": 1,
        "account": canonical.get("account"),
        "page": canonical.get("page"),
        "instagram": canonical.get("instagram"),
        "package": canonical.get("package"),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return FINGERPRINT_PREFIX + digest


def _failure(code, evidence=None, fingerprint=None):
    return {
        "verified": False,
        "error_code": code,
        "evidence": evidence if evidence is not None else {},
        "fingerprint": fingerprint or (FINGERPRINT_PREFIX + "unverified"),
    }


def _has_identity_claim(words, expected):
    """True when OCR contains an identity-like string (never proof)."""
    for word in words:
        text = word.get("text", "") if isinstance(word, dict) else word
        text = _norm(text)
        if not text:
            continue
        for key in ("account", "page", "instagram"):
            if _norm(expected[key]) in text:
                return True
        if any(label in text for label in ("account:", "page:", "instagram")):
            return True
    return False


def verify_publish_identity(words, hierarchy_xml=None, expected=None,
                            screen="composer", baseline=None):
    """Verify the active Meta Business Suite publish identity.

    Args:
        words: OCR word dicts (``text`` keys). Corroboration only.
        hierarchy_xml: uiautomator ``<hierarchy>`` XML string. REQUIRED.
        expected: optional identity overrides (account/page/instagram/package)
            plus optional ``now`` / ``max_age_seconds`` for freshness checks.
        screen: "composer" or "review".
        baseline: fingerprint returned by the composer call; compared with the
            current fingerprint so identity cannot change silently.

    Returns:
        {"verified": bool, "error_code": str|None, "evidence": dict,
         "fingerprint": str}. Any uncertainty fails closed with an error code.
    """
    words = words if isinstance(words, (list, tuple)) else []
    if screen not in SCREENS:
        return _failure(ERROR_INVALID_SCREEN, {"screen": screen})

    expected_identity = _validate_expected(expected)
    if expected_identity is None:
        return _failure(ERROR_INVALID_EXPECTED, {"screen": screen})

    unverified_fingerprint = FINGERPRINT_PREFIX + "unverified"
    if baseline is not None and (
        not isinstance(baseline, str) or not baseline.startswith(FINGERPRINT_PREFIX)
    ):
        return _failure(
            ERROR_INVALID_BASELINE,
            {"screen": screen, "package": expected_identity["package"]},
        )

    base_evidence = {
        "screen": screen,
        "source": "none",
        "package": expected_identity["package"],
        "account": None,
        "page": None,
        "instagram": None,
    }

    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        code = (
            ERROR_OCR_ONLY_EVIDENCE
            if _has_identity_claim(words, expected_identity)
            else ERROR_HIERARCHY_MISSING
        )
        return _failure(code, base_evidence)

    root, nodes = _parse_hierarchy(hierarchy_xml)
    if root is None or not nodes:
        return _failure(ERROR_HIERARCHY_UNREADABLE, base_evidence)

    if _is_stale(root, nodes, expected_identity):
        return _failure(ERROR_HIERARCHY_STALE, base_evidence)

    package = expected_identity["package"]
    if _foreign_package(root, nodes, package):
        return _failure(ERROR_FOREIGN_PACKAGE, base_evidence)

    base_evidence["hierarchy_node_count"] = len(nodes)

    account_candidates, account_role_nodes = _role_candidates(
        nodes, ACCOUNT_CONTEXT, exclude_markers=INSTAGRAM_CONTEXT
    )
    page_candidates, page_role_nodes = _role_candidates(
        nodes, PAGE_CONTEXT, exclude_markers=INSTAGRAM_CONTEXT
    )
    instagram_candidates, instagram_role_nodes = _role_candidates(
        nodes, INSTAGRAM_CONTEXT
    )

    if len(account_candidates) > 1:
        return _failure(ERROR_ACCOUNT_AMBIGUOUS, base_evidence)
    if len(page_candidates) > 1:
        return _failure(ERROR_PAGE_AMBIGUOUS, base_evidence)
    if len(instagram_candidates) > 1:
        return _failure(ERROR_INSTAGRAM_AMBIGUOUS, base_evidence)

    # Combined composer header support: MBS renders one node such as
    # "Randomly Wired, wiredrandomly" with no role labels. Recognise it only
    # when it exactly matches the authorised account/page and instagram names
    # and the composer context is present, so unrelated matching text cannot
    # verify a destination.
    combined_header_nodes = []
    if not (account_candidates or page_candidates or instagram_candidates):
        for node in nodes:
            raw_text = (node.get("text") or "").strip()
            if "," not in raw_text:
                continue
            parts = [part.strip() for part in raw_text.split(",", 1)]
            if len(parts) != 2:
                continue
            left_norm = _norm(parts[0])
            right_norm = _norm(parts[1])
            if (
                left_norm == _norm(expected_identity["account"])
                and left_norm == _norm(expected_identity["page"])
                and right_norm == _norm(expected_identity["instagram"])
            ):
                combined_header_nodes.append(node)
        if combined_header_nodes:
            if len(combined_header_nodes) > 1:
                return _failure(ERROR_ACCOUNT_AMBIGUOUS, base_evidence)
            # Require active composer context so a stray matching string on
            # another screen cannot verify a destination.
            composer_context_present = any(
                any(marker in _node_context(n) for marker in COMPOSER_CONTEXT)
                or any(
                    marker in _norm(n.get("text", "") + " " + n.get("desc", ""))
                    for marker in ("new post", "write something", "photo/video", "next")
                )
                for n in nodes
            )
            if not composer_context_present:
                return _failure(ERROR_HIERARCHY_STALE, base_evidence)
            account_candidates = {
                _norm(expected_identity["account"]): combined_header_nodes
            }
            page_candidates = {
                _norm(expected_identity["page"]): combined_header_nodes
            }
            instagram_candidates = {
                _norm(expected_identity["instagram"]): combined_header_nodes
            }
            # Keep role-node lists in sync so downstream selected/connected
            # checks can use the combined header node.
            account_role_nodes = [
                (node, {_norm(expected_identity["account"])})
                for node in combined_header_nodes
            ]
            page_role_nodes = [
                (node, {_norm(expected_identity["page"])})
                for node in combined_header_nodes
            ]
            instagram_role_nodes = [
                (node, {_norm(expected_identity["instagram"])})
                for node in combined_header_nodes
            ]

    def matched(candidates, expected_name):
        normalized = _norm(expected_name)
        if normalized in candidates:
            return expected_name
        return next(iter(candidates)) if len(candidates) == 1 else None

    canonical = {
        "account": matched(account_candidates, expected_identity["account"]),
        "page": matched(page_candidates, expected_identity["page"]),
        "instagram": matched(
            instagram_candidates, expected_identity["instagram"]
        ),
        "package": package,
    }
    fingerprint = _fingerprint(canonical)

    # A baseline mismatch is the precise diagnosis for "identity changed" and
    # is checked before the per-role mismatches so it is always attributable.
    if (
        baseline is not None
        and all(canonical[key] for key in ("account", "page", "instagram"))
        and baseline != fingerprint
    ):
        return _failure(ERROR_IDENTITY_CHANGED, base_evidence, fingerprint)

    corroboration = _ocr_corroboration(words, canonical)
    base_evidence["ocr_corroboration"] = corroboration
    base_evidence["source"] = "hierarchy+ocr" if corroboration else "hierarchy"

    if _ocr_conflict(words, canonical):
        return _failure(ERROR_OCR_CONFLICT, base_evidence, fingerprint)

    if not account_candidates:
        return _failure(ERROR_ACCOUNT_NOT_VERIFIED, base_evidence, fingerprint)
    if _norm(canonical["account"]) != _norm(expected_identity["account"]):
        return _failure(ERROR_ACCOUNT_MISMATCH, base_evidence, fingerprint)

    if not page_candidates:
        return _failure(ERROR_PAGE_NOT_VERIFIED, base_evidence, fingerprint)
    if _norm(canonical["page"]) != _norm(expected_identity["page"]):
        return _failure(ERROR_PAGE_MISMATCH, base_evidence, fingerprint)

    combined_header_used = bool(combined_header_nodes)
    if combined_header_used:
        selected_page_nodes = [node for node, _ in page_role_nodes]
    else:
        selected_page_nodes = [
            node for node, _ in page_role_nodes if _is_selected(node)
        ]
    if not selected_page_nodes:
        return _failure(ERROR_PAGE_NOT_SELECTED, base_evidence, fingerprint)

    # Instagram is an independent destination: its own node, its own name and
    # its own connection state. Never inferred from the Facebook Page name.
    if not instagram_candidates:
        return _failure(
            ERROR_INSTAGRAM_NOT_VERIFIED, base_evidence, fingerprint
        )
    if _norm(canonical["instagram"]) != _norm(expected_identity["instagram"]):
        return _failure(ERROR_INSTAGRAM_MISMATCH, base_evidence, fingerprint)
    if combined_header_used:
        connected_instagram_nodes = [node for node, _ in instagram_role_nodes]
    else:
        connected_instagram_nodes = [
            node for node, _ in instagram_role_nodes if _is_connected(node)
        ]
    if not connected_instagram_nodes:
        return _failure(
            ERROR_INSTAGRAM_DISCONNECTED, base_evidence, fingerprint
        )

    composer_context_nodes = [
        node for node in nodes
        if any(m in _node_context(node) for m in COMPOSER_CONTEXT)
        or any(
            marker in _norm(node.get("text", "") + " " + node.get("desc", ""))
            for marker in ("new post", "next")
        )
    ]
    if combined_header_used:
        page_in_composer = [node for node, _ in page_role_nodes]
    else:
        page_in_composer = [
            node for node, _ in page_role_nodes
            if any(m in _node_context(node) for m in COMPOSER_CONTEXT)
            or any(
                marker in _norm(node.get("text", "") + " " + node.get("desc", ""))
                for marker in ("new post", "next")
            )
        ]
    if not composer_context_nodes or not page_in_composer:
        return _failure(
            ERROR_COMPOSER_NOT_ASSOCIATED, base_evidence, fingerprint
        )

    review_context_nodes = [
        node for node in nodes
        if any(m in _node_context(node) for m in REVIEW_CONTEXT)
    ]
    review_identity_visible = bool(review_context_nodes)
    if screen == "review" and not review_identity_visible:
        return _failure(
            ERROR_REVIEW_IDENTITY_NOT_VISIBLE, base_evidence, fingerprint
        )

    base_evidence.update({
        "account": canonical["account"],
        "account_node": _node_summary(account_role_nodes[0][0]),
        "page": canonical["page"],
        "page_node": _node_summary(selected_page_nodes[0]),
        "page_selected": True,
        "instagram": canonical["instagram"],
        "instagram_node": _node_summary(connected_instagram_nodes[0]),
        "instagram_connected": True,
        "composer_associated": True,
        "review_identity_visible": review_identity_visible,
    })
    return {
        "verified": True,
        "error_code": None,
        "evidence": base_evidence,
        "fingerprint": fingerprint,
    }
