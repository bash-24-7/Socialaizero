"""Canonical three-session international schedule definition.

These definitions are data shared by the policy, scheduler and activation
gate.  Times are local wall-clock times in IANA timezones; daylight-saving
conversion is performed by the scheduler at planning time.
"""

from __future__ import annotations

import copy

SESSION_IDS = ("sg", "lon", "nyc")

_SESSIONS = (
    {
        "session_id": "sg",
        "label": "Asia-Pacific",
        "timezone": "Asia/Singapore",
        "local_time": "09:00",
    },
    {
        "session_id": "lon",
        "label": "Europe",
        "timezone": "Europe/London",
        "local_time": "09:00",
    },
    {
        "session_id": "nyc",
        "label": "Americas",
        "timezone": "America/New_York",
        "local_time": "09:00",
    },
)


def default_sessions():
    """Return an independent copy of the authorized session registry."""
    return copy.deepcopy(list(_SESSIONS))


def validate_sessions(value):
    """Validate and normalize a session registry, failing closed."""
    if not isinstance(value, list) or len(value) != len(_SESSIONS):
        raise ValueError("Schedule must contain exactly three sessions.")
    by_id = {}
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Each schedule session must be an object.")
        session_id = str(item.get("session_id") or "").strip()
        timezone = str(item.get("timezone") or "").strip()
        local_time = str(item.get("local_time") or "").strip()
        if session_id not in SESSION_IDS or session_id in by_id:
            raise ValueError("Schedule contains an invalid or duplicate session id.")
        if "/" not in timezone:
            raise ValueError("Schedule requires three distinct IANA timezones.")
        if local_time != "09:00":
            raise ValueError("Each session must run at 09:00 local time.")
        by_id[session_id] = {
            "session_id": session_id,
            "label": str(item.get("label") or "").strip(),
            "timezone": timezone,
            "local_time": local_time,
        }
    # Preserve the canonical Asia -> Europe -> Americas order; never sort.
    expected = default_sessions()
    for wanted in expected:
        actual = by_id.get(wanted["session_id"])
        if actual != wanted:
            raise ValueError("Schedule differs from the authorized three sessions.")
    return expected
