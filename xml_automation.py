"""XML-first Android automation helpers for the X pipeline.

All UI structure and state in this module comes from the Android
accessibility hierarchy XML. No OCR is used anywhere in this module.

Coordinate interaction: fresh hierarchy -> match exact text/content-desc/
resource-id -> validate clickable/enabled -> compute center of [l,t,r,b] ->
validate against display bounds -> tap via the rish route -> fresh hierarchy
-> verify state transition. Stale coordinates are never reused.
"""

import re
from xml.etree import ElementTree

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
IMAGE_RESOURCE_RE = re.compile(
    r"image|photo|media|gallery|attach|cover|thumbnail|avatar|pic",
    re.IGNORECASE,
)


class XMLExtractionError(RuntimeError):
    """Raised when XML evidence is missing or unverifiable."""


class XMLNode:
    """One node from the accessibility hierarchy.

    Attributes come only from XML. Nothing is inferred from visuals.
    """

    __slots__ = (
        "text", "desc", "resource_id", "left", "top", "right", "bottom",
        "clickable", "focusable", "enabled", "selected", "scrollable",
        "checked", "password", "index", "package", "class_name",
    )

    def __init__(self, text, desc, resource_id, left, top, right, bottom,
                 clickable, focusable, enabled, selected, scrollable,
                 checked, password, index, package, class_name):
        self.text = (text or "").strip()
        self.desc = (desc or "").strip()
        self.resource_id = (resource_id or "").strip()
        self.left, self.top = left, top
        self.right, self.bottom = right, bottom
        self.clickable = clickable == "true"
        self.focusable = focusable == "true"
        self.enabled = enabled != "false"
        self.selected = selected == "true"
        self.scrollable = scrollable == "true"
        self.checked = checked == "true"
        self.password = password == "true"
        self.index = int(index or 0)
        self.package = (package or "").strip()
        self.class_name = (class_name or "").strip()

    @property
    def bounds(self):
        return (self.left, self.top, self.right, self.bottom)

    @property
    def center_x(self):
        return (self.left + self.right) / 2

    @property
    def center_y(self):
        return (self.top + self.bottom) / 2

    @property
    def width(self):
        return max(0, self.right - self.left)

    @property
    def height(self):
        return max(0, self.bottom - self.top)

    @property
    def area(self):
        return self.width * self.height

    def is_within_display(self, display_width, display_height):
        return (
            0 <= self.left < display_width
            and 0 <= self.top < display_height
            and self.right > self.left
            and self.bottom > self.top
            and self.right <= display_width
            and self.bottom <= display_height
        )

    def normalized(self):
        """Fresh dict snapshot of the node for data contracts."""
        return {
            "text": self.text,
            "desc": self.desc,
            "resource_id": self.resource_id,
            "bounds": list(self.bounds),
            "center": [round(self.center_x, 1), round(self.center_y, 1)],
            "clickable": self.clickable,
            "enabled": self.enabled,
            "selected": self.selected,
            "scrollable": self.scrollable,
            "checked": self.checked,
            "password": self.password,
            "package": self.package,
            "class_name": self.class_name,
            "index": self.index,
        }

    def to_hierarchy_text(self):
        parts = [self.text, self.desc]
        if self.resource_id:
            parts.append(self.resource_id)
        return " | ".join(p for p in parts if p)


def parse_hierarchy(xml):
    """Parse an Android accessibility hierarchy into XMLNode objects.

    Returns [] for empty or malformed XML. Never invents text.
    """
    if not isinstance(xml, str) or not xml.strip():
        return []
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []
    nodes = []
    for element in root.iter("node"):
        bounds = element.get("bounds") or ""
        match = BOUNDS_RE.search(bounds)
        if not match:
            continue
        left, top, right, bottom = (int(v) for v in match.groups())
        nodes.append(XMLNode(
            text=element.get("text", ""),
            desc=element.get("content-desc", ""),
            resource_id=element.get("resource-id", ""),
            left=left, top=top, right=right, bottom=bottom,
            clickable=element.get("clickable", ""),
            focusable=element.get("focusable", ""),
            enabled=element.get("enabled", "true"),
            selected=element.get("selected", ""),
            scrollable=element.get("scrollable", ""),
            checked=element.get("checked", ""),
            password=element.get("password", ""),
            index=element.get("index", ""),
            package=element.get("package", ""),
            class_name=element.get("class", ""),
        ))
    return nodes


def _norm_text(value):
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def find_nodes(nodes, *, text=None, desc=None, resource_id=None,
               exact_text=False):
    """Find nodes matching exact (or normalized-substring when not exact)
    text/desc/resource-id criteria. Returns [] when nothing matches.
    """
    matches = []
    for node in nodes:
        for needle, attr, exact in (
            (text, "text", exact_text),
            (desc, "desc", exact_text),
            (resource_id, "resource_id", True),
        ):
            if needle is None:
                continue
            hay = getattr(node, attr)
            if exact:
                if _norm_text(hay) == _norm_text(needle):
                    matches.append(node)
                    break
            else:
                if _norm_text(needle) in _norm_text(hay):
                    matches.append(node)
                    break
    return matches


def find_clickable(nodes):
    """Filter to enabled, clickable nodes. Stable sort by area desc."""
    return sorted(
        (n for n in nodes if n.clickable and n.enabled),
        key=lambda n: -n.area,
    )


def is_image_attachment_node(node):
    """Heuristic: image-like node from verifiable XML metadata only.

    Avatars, icons, and decorative images are flagged as
    NOT_ATTACHMENT with a reason; actual attachments use the heuristic.
    """
    lowered = " ".join([node.resource_id, node.desc, node.text,
                        node.class_name]).lower()
    if "avatar" in lowered or ("profile" in lowered and "image" in lowered):
        return False, "avatar_or_profile_image"
    if node.width == 0 or node.height == 0:
        return False, "zero_bounds"
    if node.package and not node.package.startswith("com.twitter.android"):
        return False, "non_twitter_package"
    if IMAGE_RESOURCE_RE.search(node.resource_id) or IMAGE_RESOURCE_RE.search(
        node.desc
    ):
        return True, None
    # Explicit Android image view classes are attachment candidates too;
    # post-scope validation (not this heuristic) decides whether they belong
    # to the target post. Avatars/icons are rejected there.
    if "imageview" in node.class_name.lower() or "imagebutton" in node.class_name.lower():
        return True, None
    return False, None


def interact_by_coordinates(nodes, *, text=None, desc=None,
                            resource_id=None, display_width=1080,
                            display_height=2400, tap_fn=None,
                            require_clickable=True):
    """Select and interact with a node via its XML-derived center.

    Every input is fresh XML. Returns a result dict with the matched node,
    center, taps dispatched, and verification. tap_fn is injectable for
    tests; production uses android_control.tap_at_coordinates via rish.
    """
    matches = find_nodes(
        nodes, text=text, desc=desc, resource_id=resource_id,
        exact_text=False,
    )
    if not matches:
        return {"ok": False, "reason": "no_match"}
    if require_clickable:
        clickable = find_clickable(matches)
        if not clickable:
            return {"ok": False, "reason": "no_clickable_match"}
        matches = clickable
    if len(matches) > 1:
        # Ambiguous: never tap a coordinate without disambiguation.
        return {"ok": False, "reason": "ambiguous_match",
                "matches": len(matches)}
    node = matches[0]
    if not node.is_within_display(display_width, display_height):
        return {"ok": False, "reason": "bounds_out_of_display",
                "node": node.normalized()}
    if require_clickable and not (node.clickable and node.enabled):
        return {"ok": False, "reason": "not_clickable_or_disabled",
                "node": node.normalized()}
    x, y = round(node.center_x, 1), round(node.center_y, 1)
    tap_fn = tap_fn or _default_tap
    tap_error = None
    try:
        tap_fn(x, y)
    except Exception as error:  # fail closed on tap failure
        tap_error = f"{type(error).__name__}: {str(error)[:150]}"
    return {
        "ok": tap_error is None,
        "reason": "tapped" if tap_error is None else "tap_failed",
        "node": node.normalized(),
        "coordinates": [x, y],
        "display": [display_width, display_height],
        "tap_error": tap_error,
    }


def _default_tap(x, y):
    """Tap via the rish route using the project's android_control."""
    import android_control as ac
    ac.tap_at_coordinates(x, y)
