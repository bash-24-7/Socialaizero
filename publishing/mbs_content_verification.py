"""Post-submission status check using only the MBS Content section.

The publisher taps the final submission control once. This module then
navigates to Content if needed, refreshes that section, captures fresh UI
hierarchy evidence, and classifies the exact candidate's card. It performs no
other post-submission screen checks and never submits again.
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import android_control
from post_detector import _parse_hierarchy_nodes
from publishing import dry_run_guard
from publishing import live_post_verification as post_gates
from publishing import meta_business_suite_attachment as attachment

PUBLISHED = "PUBLISHED"
PUBLISHED_UNCONFIRMED = "PUBLISHED_UNCONFIRMED"
SCHEDULED = "SCHEDULED"
NOT_PUBLISHED = "NOT_PUBLISHED"
FAILED = "FAILED"
NOT_VISIBLE_UNCONFIRMED = "NOT_VISIBLE_UNCONFIRMED"
PUBLISH_RESULT_UNCERTAIN = "PUBLISH_RESULT_UNCERTAIN"
DESTINATION_VERIFIED = "VERIFIED"
DESTINATION_UNKNOWN = "UNKNOWN"

_BOUNDS_RE = re.compile(
    r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]"
)
_STATUS_RE = re.compile(r"\b(published|scheduled|drafts?|failed)\b", re.IGNORECASE)
_STATUS_VALUES = {
    "published": PUBLISHED,
    "scheduled": SCHEDULED,
    "draft": NOT_PUBLISHED,
    "drafts": NOT_PUBLISHED,
    "failed": FAILED,
}
_CAPTION_STATUSES = ("CAPTION_EXACT_MATCH", "CAPTION_EXACT_MATCH_PARAGRAPHS")


def _norm(value):
    return " ".join(str(value or "").split()).strip().lower()


def _texts(node):
    if not isinstance(node, dict):
        return []
    return [str(node.get(key) or "") for key in ("text", "desc")]


def _bounds(node):
    if not isinstance(node, dict):
        return None
    if all(key in node for key in ("left", "top", "right", "bottom")):
        return tuple(node[key] for key in ("left", "top", "right", "bottom"))
    match = _BOUNDS_RE.search(str(node.get("bounds") or ""))
    if not match:
        return None
    return tuple(int(value) for value in match.groups())


def _nodes(observation):
    xml = observation.get("hierarchy_xml") if isinstance(observation, dict) else None
    if not isinstance(xml, str) or not xml.strip():
        return []
    try:
        parsed = _parse_hierarchy_nodes(xml)
    except Exception:
        return []
    return post_gates._enriched_nodes(parsed, xml)


def _status_value(text):
    match = _STATUS_RE.search(_norm(text))
    if not match:
        return None
    return _STATUS_VALUES.get(match.group(1))


def content_section_visible(nodes):
    """Return True only when the Content section itself is on screen."""
    texts = [_norm(text) for node in nodes or [] for text in _texts(node)]
    has_content = any("content" in text or "posts & stories" in text for text in texts)
    has_section = any(
        marker in text
        for text in texts
        for marker in ("posts", "published", "reels", "stories")
    )
    return bool(has_content and has_section)


def find_content_control(nodes):
    """Return one exact, unique bottom-navigation ``Content`` control.

    A same-named header is not actionable evidence.  More than one exact
    bottom-navigation control is ambiguous and fails closed.
    """
    candidates = []
    minimum_top = int(attachment.DISPLAY_HEIGHT * 0.65)
    for node in nodes or []:
        labels = [_norm(text) for text in _texts(node)]
        if "content" not in labels:
            continue
        if not node.get("clickable"):
            continue
        bounds = _bounds(node)
        if not bounds:
            continue
        left, top, right, bottom = bounds
        if right <= left or bottom <= top or top < minimum_top:
            continue
        candidates.append({
            "text": "Content",
            "action_label": "Content",
            "x": (left + right) // 2,
            "y": (top + bottom) // 2,
            "center_x": (left + right) / 2,
            "center_y": (top + bottom) / 2,
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "clickable": True,
            "source": "hierarchy",
        })
    if len(candidates) > 1:
        raise ValueError("CONTENT_CONTROL_AMBIGUOUS")
    return candidates[0] if candidates else None


def _dedupe_cards(cards):
    kept = []
    for card in cards:
        bounds = _bounds(card)
        if not bounds:
            continue
        left, top, right, bottom = bounds
        redundant = []
        for index, existing in enumerate(kept):
            old = _bounds(existing)
            if not old:
                continue
            old_left, old_top, old_right, old_bottom = old
            if (
                old_left <= left and old_top <= top
                and old_right >= right and old_bottom >= bottom
            ):
                redundant.append(index)
        for index in reversed(redundant):
            kept.pop(index)
        if not any(_bounds(existing) == bounds for existing in kept):
            kept.append(card)
    return kept


def _candidate_cards(nodes, caption, expected_caption_sha256,
                     expected_destinations):
    if expected_caption_sha256 is not None:
        actual = hashlib.sha256(str(caption or "").encode("utf-8")).hexdigest()
        if actual != str(expected_caption_sha256).lower():
            return None, "CANDIDATE_MAPPING_MISMATCH"
    if expected_destinations is not None and not isinstance(
        expected_destinations, (list, tuple, dict)
    ):
        return None, "CANDIDATE_MAPPING_MISMATCH"
    cards = []
    for node in nodes or []:
        match = post_gates.extract_visible_caption([node], caption)
        if match["status"] in _CAPTION_STATUSES:
            cards.append(node)
    cards = _dedupe_cards(cards)
    if not cards:
        return None, "CANDIDATE_CARD_NOT_FOUND"
    if len(cards) != 1:
        # The Content library may contain one cross-posted card or several
        # historical cards with the same caption.  Without a separately
        # verified card identity, more than one exact caption match is
        # ambiguous and must never be classified as the candidate.
        return cards, "AMBIGUOUS_CANDIDATE_MATCH"
    return cards, None


def _card_local_nodes(nodes, card):
    """Return hierarchy nodes belonging to one candidate card region."""
    bounds = _bounds(card)
    if not bounds:
        return []
    left, top, right, bottom = bounds
    local = []
    for node in nodes or []:
        node_bounds = _bounds(node)
        if not node_bounds:
            continue
        node_left, node_top, node_right, node_bottom = node_bounds
        if node_bottom < top - 20 or node_top > bottom + 80:
            continue
        if node_right < left - 250 or node_left > right + 250:
            continue
        local.append(node)
    return local


def _card_local_statuses(nodes, card):
    bounds = _bounds(card)
    if not bounds:
        return []
    left, top, right, bottom = bounds
    values = []
    for node in nodes or []:
        node_bounds = _bounds(node)
        if not node_bounds:
            continue
        node_left, node_top, node_right, node_bottom = node_bounds
        if node_bottom < top - 20 or node_top > bottom + 80:
            continue
        if node_right < left - 250 or node_left > right + 250:
            continue
        for text in _texts(node):
            value = _status_value(text)
            if value and value not in values:
                values.append(value)
    return values


def _section_status(nodes, card_top):
    selected = []
    visible = []
    for node in nodes or []:
        bounds = _bounds(node)
        if not bounds or bounds[1] >= card_top:
            continue
        for text in _texts(node):
            value = _status_value(text)
            if not value:
                continue
            if value not in visible:
                visible.append(value)
            if node.get("selected") or node.get("checked"):
                if value not in selected:
                    selected.append(value)
    if len(selected) == 1:
        return selected[0], None
    if len(selected) > 1:
        return None, "AMBIGUOUS_STATUS_TAB"
    if len(visible) == 1:
        return visible[0], None
    if len(visible) > 1:
        return None, "AMBIGUOUS_STATUS_TAB"
    return None, "STATUS_UNREADABLE"


def _destination_pairs(expected_destinations):
    """Return expected (platform, identity) pairs without treating them as evidence."""
    platforms = ("Facebook Page", "Instagram Business")
    if isinstance(expected_destinations, dict):
        return [
            (str(platform), str(identity))
            for platform, identity in expected_destinations.items()
            if str(platform).strip() and str(identity).strip()
        ]
    if isinstance(expected_destinations, (list, tuple)):
        return [
            (platforms[index], str(identity))
            for index, identity in enumerate(expected_destinations)
            if index < len(platforms) and str(identity).strip()
        ]
    return []


def _combined_destination_text(first, second):
    separator = r"(?:\s*,\s*|\s+and\s+|\s*[|/]\s*)"
    return re.compile(
        "^" + separator.join((re.escape(_norm(first)), re.escape(_norm(second))))
        + "$",
        re.IGNORECASE,
    )


def _role_identity(text, platform):
    """Return the identity carried by one exact destination-role label."""
    normalized = _norm(text)
    role = re.escape(_norm(platform))
    match = re.fullmatch(
        rf"{role}\s*[:\-]\s*(.+)",
        normalized,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def _destination_evidence(nodes, words, cards, expected_destinations):
    """Extract observed destination identities inside the candidate card.

    This function is deliberately observational: it reads only hierarchy
    nodes local to the one exact caption card and never navigates to, opens,
    or taps a destination.  OCR-only destination text is not accepted.
    """
    pairs = _destination_pairs(expected_destinations)
    result = {
        platform: {
            "status": DESTINATION_UNKNOWN,
            "observed_name": None,
            "source": None,
            "reason_code": "DESTINATION_NOT_VISIBLE",
            "node": None,
        }
        for platform, _identity in pairs
    }
    if len(pairs) < 2:
        return result

    combined = _combined_destination_text(pairs[0][1], pairs[1][1])
    observations = []
    for card in cards or []:
        for node in _card_local_nodes(nodes, card):
            observations.extend((node, text) for text in _texts(node))

    for platform, identity in pairs:
        expected = _norm(identity)
        role_observations = []
        combined_observations = []
        for node, text in observations:
            observed_identity = _role_identity(text, platform)
            if observed_identity is not None:
                role_observations.append((node, observed_identity))
            if combined.fullmatch(_norm(text)):
                combined_observations.append((node, text))

        if role_observations:
            observed_names = {
                _norm(observed) for _node, observed in role_observations
            }
            if len(observed_names) > 1:
                result[platform].update({
                    "status": DESTINATION_UNKNOWN,
                    "observed_name": sorted(observed_names)[0],
                    "source": "hierarchy",
                    "reason_code": "DESTINATION_AMBIGUOUS",
                    "node": role_observations[0][0],
                })
            elif expected not in observed_names:
                result[platform].update({
                    "status": DESTINATION_UNKNOWN,
                    "observed_name": next(iter(observed_names)),
                    "source": "hierarchy",
                    "reason_code": "DESTINATION_MISMATCH",
                    "node": role_observations[0][0],
                })
            else:
                result[platform].update({
                    "status": DESTINATION_VERIFIED,
                    "observed_name": identity,
                    "source": "hierarchy",
                    "reason_code": None,
                    "node": role_observations[0][0],
                })
        elif combined_observations:
            result[platform].update({
                "status": DESTINATION_VERIFIED,
                "observed_name": identity,
                "source": "hierarchy",
                "reason_code": None,
                "node": combined_observations[0][0],
            })
        else:
            result[platform]["reason_code"] = "DESTINATION_ROLE_NOT_VISIBLE"
    return result


def classify_content_observation(observation, *, caption,
                                 expected_caption_sha256=None,
                                 expected_destinations=None):
    """Classify one refreshed Content-section observation, failing closed."""
    observation = observation if isinstance(observation, dict) else {}
    nodes = _nodes(observation)
    result = {
        "status": PUBLISH_RESULT_UNCERTAIN,
        "reason_code": None,
        "match_count": 0,
        "status_source": None,
        "status_text": None,
        "destinations": {
            platform: {
                "status": DESTINATION_UNKNOWN,
                "observed_name": None,
                "source": None,
                "reason_code": "DESTINATION_NOT_VISIBLE",
                "node": None,
            }
            for platform, _identity in _destination_pairs(expected_destinations)
        },
        "destinations_verified": False,
        "destination_evidence_mode": "observational",
        "hierarchy_parse": {"status": "OK" if nodes else "UNREADABLE",
                            "node_count": len(nodes)},
    }
    if not content_section_visible(nodes):
        result["status"] = NOT_VISIBLE_UNCONFIRMED
        result["reason_code"] = "CONTENT_SECTION_NOT_VISIBLE"
        return result

    cards, reason = _candidate_cards(
        nodes, caption, expected_caption_sha256, expected_destinations
    )
    result["match_count"] = len(cards) if cards else 0
    if reason == "CANDIDATE_CARD_NOT_FOUND":
        result["status"] = NOT_VISIBLE_UNCONFIRMED
        result["reason_code"] = reason
        return result
    if reason:
        result["reason_code"] = reason
        return result

    statuses = []
    sources = []
    for card in cards:
        local = _card_local_statuses(nodes, card)
        if len(local) > 1:
            result["reason_code"] = "CONFLICTING_CARD_STATUS"
            return result
        if local:
            statuses.append(local[0])
            sources.append("card")
            continue
        card_bounds = _bounds(card)
        section, reason = _section_status(nodes, card_bounds[1] if card_bounds else 0)
        if reason:
            result["reason_code"] = reason
            return result
        statuses.append(section)
        sources.append("content_tab")

    if len(set(statuses)) > 1:
        result["reason_code"] = "CONFLICTING_CARD_STATUS"
        return result

    words = observation.get("words") if isinstance(observation.get("words"), list) else []
    destinations = _destination_evidence(
        nodes, words, cards, expected_destinations
    )
    result["destinations"] = destinations
    result["destinations_verified"] = bool(destinations) and all(
        entry.get("status") == DESTINATION_VERIFIED
        for entry in destinations.values()
    )
    result["status"] = statuses[0]
    result["status_source"] = sources[0]
    result["status_text"] = statuses[0]
    if (
        result["status"] == PUBLISHED
        and expected_destinations is not None
        and not result["destinations_verified"]
    ):
        # A Published card without independently observed, role-labelled
        # destination identities is not a reconciled publication.
        result["status"] = PUBLISHED_UNCONFIRMED
        result["reason_code"] = next(
            (
                entry.get("reason_code")
                for entry in destinations.values()
                if entry.get("status") != DESTINATION_VERIFIED
            ),
            "DESTINATION_NOT_VISIBLE",
        )
    return result


def _default_refresh():
    """Pull-to-refresh the Content list through the guarded input path."""
    dry_run_guard.assert_publish_action_allowed(action="content_refresh")
    android_control.swipe_screen(540, 700, 540, 1550, 500)
    time.sleep(0.6)


def verify_publication_in_content_section(
    candidate_id, *, caption, evidence_dir,
    expected_caption_sha256=None, expected_destinations=None,
    timeout=12.0, interval=2.0, max_attempts=None,
    capture=None, refresh=None, tap=None, sleep=None, monotonic=None,
):
    """Refresh Content once per attempt and return one bounded status answer."""
    evidence_dir = Path(evidence_dir)
    monotonic = monotonic or time.monotonic
    sleep = sleep or time.sleep
    tap = tap or attachment.authorized_tap
    refresh = refresh or _default_refresh
    capture = capture or (
        lambda prefix: post_gates.capture_post_observation(
            evidence_dir=evidence_dir, prefix=prefix
        )
    )

    interval = max(0.0, float(interval))
    timeout = max(0.0, float(timeout))
    if max_attempts is None:
        max_attempts = max(1, int(timeout / interval) + 1) if interval else 1
    max_attempts = max(1, int(max_attempts))
    deadline = float(monotonic()) + timeout

    observation = {}
    classification = {
        "status": NOT_VISIBLE_UNCONFIRMED,
        "reason_code": "CONTENT_NOT_OBSERVED",
    }
    navigation_taps = []
    history = []
    refresh_count = 0
    navigation_attempted = False

    def result(status, reason_code, *, attempts, current_observation,
               current_classification=None):
        return {
            "candidate_id": candidate_id,
            "status": status,
            "content_status": status,
            "reason_code": reason_code,
            "classification": current_classification or classification,
            "attempts": attempts,
            "refresh_count": refresh_count,
            "navigation_taps": navigation_taps,
            "observation": current_observation,
            "history": history,
            "activity": current_observation.get("activity")
            if isinstance(current_observation, dict)
            else None,
        }

    for attempt in range(1, max_attempts + 1):
        navigation = capture(prefix=f"content_navigation_{attempt}")
        nodes = _nodes(navigation)
        observation = navigation
        if not content_section_visible(nodes):
            if navigation_attempted:
                # A prior navigation tap was already made from unique exact
                # evidence.  Never tap it blindly a second time.
                return result(
                    NOT_VISIBLE_UNCONFIRMED,
                    "CONTENT_NAVIGATION_UNCONFIRMED",
                    attempts=attempt,
                    current_observation=navigation,
                )
            try:
                control = find_content_control(nodes)
            except ValueError as error:
                return result(
                    NOT_VISIBLE_UNCONFIRMED,
                    error.args[0],
                    attempts=attempt,
                    current_observation=navigation,
                )
            if not control:
                return result(
                    NOT_VISIBLE_UNCONFIRMED,
                    "CONTENT_CONTROL_NOT_FOUND",
                    attempts=attempt,
                    current_observation=navigation,
                )
            authorization = attachment.authorize_tap_action(
                intent=attachment.ACTION_CONTENT_NAVIGATION,
                label="Content",
                control=control,
                screen=attachment.SCREEN_POST_PUBLICATION,
            )
            tap(
                control=control,
                intent=attachment.ACTION_CONTENT_NAVIGATION,
                screen=attachment.SCREEN_POST_PUBLICATION,
                label="Content",
                authorization=authorization,
            )
            navigation_attempted = True
            navigation_taps.append(control)
            if interval:
                sleep(min(interval, 0.6))

            navigation_confirmation = capture(
                prefix=f"content_navigation_confirmation_{attempt}"
            )
            observation = navigation_confirmation
            if not content_section_visible(_nodes(navigation_confirmation)):
                return result(
                    NOT_VISIBLE_UNCONFIRMED,
                    "CONTENT_NAVIGATION_UNCONFIRMED",
                    attempts=attempt,
                    current_observation=navigation_confirmation,
                )

        refresh()
        refresh_count += 1
        if interval:
            sleep(interval)
        observation = capture(prefix=f"content_status_{attempt}")
        history.append(observation)
        if not content_section_visible(_nodes(observation)):
            if float(monotonic()) >= deadline:
                break
            continue

        classification = classify_content_observation(
            observation,
            caption=caption,
            expected_caption_sha256=expected_caption_sha256,
            expected_destinations=expected_destinations,
        )
        if classification["status"] != NOT_VISIBLE_UNCONFIRMED:
            return result(
                classification["status"],
                classification["reason_code"],
                attempts=attempt,
                current_observation=observation,
                current_classification=classification,
            )
        if float(monotonic()) >= deadline:
            break

    return result(
        classification["status"],
        classification["reason_code"],
        attempts=len(history),
        current_observation=observation,
    )
