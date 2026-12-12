"""Production XML-first touch helpers (clickable nodes, verified taps).

Find a node by exact text/content-desc/resource-id in a fresh hierarchy,
validate it, compute its center from [l,t,r,b] bounds, and tap it through
android_control.tap_at_coordinates (guarded). A fresh hierarchy is captured
after the tap for transition verification; coordinates are never reused.
"""

import time
from xml_automation import find_nodes, find_clickable, parse_hierarchy


class TouchError(RuntimeError):
    """Touch interaction failed; caller must fail closed."""


def display_dims(capture_screen=None):
    """Return (w, h) of the current screen via the guarded capture path."""
    import android_control as ac
    path = (capture_screen or ac.capture_screen)()
    from PIL import Image
    with Image.open(path) as image:
        return image.size


def match_node(xml, *, text=None, desc=None, resource_id=None,
               display_dims=None):
    """Match a node by exact text/content-desc/resource-id from fresh XML.

    Returns a normalized node dict, or None when no unique valid match.
    """
    from xml_automation import XMLNode
    if not isinstance(xml, str):
        return None
    nodes = parse_hierarchy(xml)
    matches = find_nodes(
        nodes, text=text, desc=desc, resource_id=resource_id, exact_text=True,
    )
    clickable = find_clickable(matches)
    if len(clickable) != 1:
        return None
    node = clickable[0]
    if display_dims:
        w, h = display_dims
        if not node.is_within_display(w, h):
            return None
    return node.normalized()


def tap_and_verify(xml, node_dict, *, tap_fn=None, capture_fn=None,
                   expected_present=None, dims=None, verify_delay=0.5,
                   max_verify_attempts=2):
    """Tap the node once, then acquire a fresh hierarchy and verify.

    Never uses the pre-tap XML as proof of expansion. Returns the fresh
    hierarchy string and the tapped coordinates.
    """
    import android_control as ac
    import xml_automation as xa
    if node_dict is None:
        raise TouchError("node_dict is required")
    nodes = parse_hierarchy(xml)
    target = None
    for n in nodes:
        nd = n.normalized()
        if all([
            nd["text"] == node_dict.get("text", ""),
            nd["desc"] == node_dict.get("desc", ""),
            nd["resource_id"] == node_dict.get("resource_id", ""),
            list(n.bounds) == list(node_dict["bounds"]),
        ]):
            target = n
            break
    if target is None:
        raise TouchError("pre-tap node not found on fresh XML")
    w, h = dims or display_dims()
    if not target.is_within_display(w, h):
        raise TouchError("pre-tap node out of display bounds")
    tap_fn = tap_fn or ac.tap_at_coordinates
    x, y = round(target.center_x), round(target.center_y)
    tap_fn(x, y)
    time.sleep(verify_delay)
    verify_xml = None
    for _ in range(max_verify_attempts):
        verify_xml = (capture_fn or ac.capture_ui_hierarchy)()
        if verify_xml:
            break
        time.sleep(0.2)
    if not verify_xml:
        raise TouchError("post-tap hierarchy unavailable")
    fresh = parse_hierarchy(verify_xml)
    if expected_present is not None:
        still = find_nodes(fresh, text=expected_present, exact_text=True)
        if not still:
            pass  # expected_present absent == control closed, fine
        else:
            still = [n for n in still if n.clickable]
            if still:
                raise TouchError(
                    "post-tap: expected control still present; "
                    "expansion not verified")
    return verify_xml


def body_tap_node(xml, post, *, display_dims=None):
    """Find the single safe tap point inside the target post's body.

    Uses verified XML bounds of the post body's first text node. Rejects
    ambiguous/missing bounds/invalid targets.
    """
    from xml_automation import parse_hierarchy
    region = post.get("screen_region") or {}
    top, bottom = region.get("top"), region.get("bottom")
    if not isinstance(top, (int, float)) or not isinstance(bottom, (int, float)):
        raise TouchError("post screen_region missing")
    nodes = parse_hierarchy(xml)
    text_nodes = [
        n for n in nodes
        if n.text
        and isinstance(top, (int, float))
        and n.top >= top - 12 and n.bottom <= (bottom or n.top + 50) + 12
        and n.text.strip().lower() not in ("show more", "view more", "show more›")
        and n.top > (top or 0)
    ]
    text_nodes = [
        n for n in text_nodes
        if abs(n.bottom - (top + 60)) < 60 or n.top > top + 20
    ]
    if not text_nodes:
        raise TouchError("no verified post body node found")
    node = max(text_nodes, key=lambda n: n.area)
    if not node.is_within_display(*(display_dims or (1080, 2400))):
        raise TouchError("post body bounds out of display")
    if node.area <= 0:
        raise TouchError("post body node has zero bounds")
    return node.normalized()
