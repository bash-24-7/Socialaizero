"""Canonical logical-day calculation for schedules and publication limits.

The scheduler, orchestrator quota ledger, activation gate and proof-gated
reservation release must all attribute a publication to the same calendar day.
SocialAI Zero uses the policy scheduler timezone (``Asia/Dhaka``) for that
logical day. UTC timestamps remain the durable wire format; this module only
converts them for counting and comparison.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Dhaka"
_FIXED_OFFSET_HOURS = {
    "UTC": 0,
    "Etc/UTC": 0,
    "GMT": 0,
    # Bangladesh has observed UTC+06:00 without daylight saving.
    "Asia/Dhaka": 6,
}


def resolve_timezone(name=None):
    """Return a validated timezone, with a Termux-safe fixed-offset fallback."""
    timezone_name = str(name or DEFAULT_TIMEZONE).strip()
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        if timezone_name in _FIXED_OFFSET_HOURS:
            return timezone(
                timedelta(hours=_FIXED_OFFSET_HOURS[timezone_name]),
                name=timezone_name,
            )
        raise ValueError(f"Unknown policy timezone: {timezone_name}") from error


def _as_datetime(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("A logical day requires a date or timestamp.")
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("A logical day requires a non-empty timestamp.")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(
                f"Invalid timestamp for logical-day calculation: {text}"
            ) from error
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise ValueError(
        "A logical day requires a date, datetime, or ISO-8601 timestamp."
    )


def logical_day(value=None, timezone_name=None):
    """Return the calendar date in the policy timezone as ``YYYY-MM-DD``."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    instant = _as_datetime(
        datetime.now(timezone.utc) if value is None else value
    )
    return instant.astimezone(resolve_timezone(timezone_name)).date().isoformat()


def record_logical_day(record, timezone_name=None, *, field="attempt_at"):
    """Return a record's logical day, or ``None`` when it has no timestamp."""
    if not isinstance(record, dict):
        return None
    value = record.get(field)
    if value in (None, ""):
        return None
    try:
        return logical_day(value, timezone_name)
    except ValueError:
        return None
