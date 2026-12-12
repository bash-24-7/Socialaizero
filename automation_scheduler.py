"""Durable, fail-closed daily scheduling and orchestration aids (Spec E).

This module is a *policy and bookkeeping* layer. It never launches the
pipeline, touches a device, makes a network request, or publishes anything.
The main agent owns the actual workflow invocation; the scheduler only
plans three distinct regional triggers per day by default, records their lifecycle in a JSON
file, prevents overlap/duplicates, and recovers triggers missed during a
restart.

Public contract
---------------
``plan_day(day=None, *, tz=None, analytics=None, performance_history=None, env=None)``
    Return a plan with exactly two distinct windows and persist it. Replanning
    an already-planned day returns the same windows and run ids (restart-safe).

``record_run(run_id, *, started_at=None, finished_at=None, result=None, state_path=None)``
    Record actual start, completion and result; final runs release the
    single active-run slot.

``next_due_runs(now=None, state_path=None, env=None)``
    List persisted runs whose scheduled time has passed and that are still
    claimable, oldest first. Does not claim or execute them.

``claim_run(run, *, state_path=None, now=None)``
    Atomically claim one run. Idempotent for the same run; refuses when a
    different run is still active.

``recover_missed(now=None, state_path=None, env=None)``
    Mark missed triggers and interrupted active runs recoverable after a
    restart. Idempotent; never auto-claims.

``should_publish(result, *, env=None)``
    Pure authorization check. Never marks content eligible; delegates the
    dry-run decision to ``publishing.dry_run_guard`` and requires an explicit
    eligibility signal from the pipeline result.

State schema (``output/analysis/automation_scheduler_state.json`` by default)::

    {
      "schema_version": 1,
      "days": {
        "YYYY-MM-DD": {
          "day": "YYYY-MM-DD", "timezone": "UTC",
          "source": "analytics" | "fallback",
          "reason_code": "ANALYTICS_APPLIED" | "ANALYTICS_UNAVAILABLE" | ...,
          "reason": "...", "regions": [...],
          "windows": [
            {"slot": 0, "run_id": "YYYYMMDD-s1",
             "scheduled_at": "<UTC ISO>", "scheduled_local": "<local ISO>",
             "utc_offset": "+00:00", "dst_adjusted": false,
             "dst_ambiguous": false, "source": "...", "reason": "...",
             "reason_code": "...", "regions": [...], "certainty_claim": false}
          ],
          "run_ids": [...], "target_posts": 3, "gates_not_bypassed": true,
          "performance_adjusted": false, "generated_at": "<UTC ISO>"
        }
      },
      "runs": {
        "<run_id>": {
          "run_id", "day", "slot", "scheduled_at", "scheduled_local",
          "timezone", "source", "reason_code", "status", "claimed_at",
          "started_at", "finished_at", "result", "recovery_count", "missed",
          "interrupted", "history": [{"event", "at", "detail"}]
        }
      },
      "active_run_id": null | "<run_id>",
      "updated_at": "<UTC ISO>"
    }

Configuration (all optional; safe defaults):

* ``SOCIALAI_SCHEDULE_TZ`` — IANA timezone, default ``UTC``.
* ``SOCIALAI_SCHEDULE_STATE_PATH`` — overrides the default state path;
  tests use this to stay hermetic.
* ``SOCIALAI_SCHEDULE_FALLBACK_TIMES`` — two ``HH:MM`` local times,
  default ``08:00,20:00``.
* ``SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES`` — enforced gap between the
  two distinct windows, default 180.
* ``SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES`` — age before a missed or
  stale claimed run is recoverable, default 10.

Timezone handling prefers :mod:`zoneinfo` when timezone data is installed.
On minimal systems (for example Termux/Android without ``tzdata``) a small
documented built-in table supplies fixed offsets and US/EU DST rules for
common zones; an unknown zone raises :class:`SchedulerError` rather than
silently scheduling in the wrong timezone.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, time as clock_time, timedelta, timezone, tzinfo
from pathlib import Path

import automation_policy
import automation_sessions
from publishing import dry_run_guard

try:  # zoneinfo is optional on stripped-down Python installs
    from zoneinfo import ZoneInfo as _ZoneInfo

    try:
        from zoneinfo import ZoneInfoNotFoundError as _ZoneInfoNotFoundError

        _ZONEINFO_ERRORS = (KeyError, ValueError, _ZoneInfoNotFoundError)
    except ImportError:  # pragma: no cover - Python < 3.9 style installs
        _ZONEINFO_ERRORS = (KeyError, ValueError)
except ImportError:  # pragma: no cover
    _ZoneInfo = None
    _ZONEINFO_ERRORS = ()


DEFAULT_STATE_PATH = "output/analysis/automation_scheduler_state.json"
_CANONICAL_DEFAULT_STATE_PATH = DEFAULT_STATE_PATH
_PROJECT_ROOT = Path(__file__).resolve().parent
_PRODUCTION_OUTPUT_ROOT = (_PROJECT_ROOT / "output").resolve()
STATE_PATH_ENV = "SOCIALAI_SCHEDULE_STATE_PATH"
TZ_ENV = "SOCIALAI_SCHEDULE_TZ"
FALLBACK_TIMES_ENV = "SOCIALAI_SCHEDULE_FALLBACK_TIMES"
MIN_SEPARATION_ENV = "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES"
RECOVERY_GRACE_ENV = "SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES"
SESSIONS_ENV = "SOCIALAI_SCHEDULE_SESSIONS"

DEFAULT_FALLBACK_TIMES = ("08:00", "20:00")
DEFAULT_MIN_SEPARATION_MINUTES = 180
DEFAULT_RECOVERY_GRACE_MINUTES = 10
TARGET_POSTS = automation_policy.MAX_POSTS_PER_DAY
SCHEMA_VERSION = 1
LOCK_TIMEOUT_SECONDS = 10.0
_LOCK_POLL_SECONDS = 0.05

STATUS_PLANNED = "PLANNED"
STATUS_CLAIMED = "CLAIMED"
STATUS_COMPLETED = "COMPLETED"
STATUS_SKIPPED = "SKIPPED"
STATUS_FAILED = "FAILED"
STATUS_INTERRUPTED = "INTERRUPTED"
STATUS_UNCERTAIN = "UNCERTAIN"

DUE_STATUSES = (STATUS_PLANNED, STATUS_INTERRUPTED)
FINAL_STATUSES = (STATUS_COMPLETED, STATUS_SKIPPED, STATUS_FAILED)

ERROR_UNKNOWN_RUN = "UNKNOWN_RUN"
ERROR_OVERLAP = "OVERLAP_ACTIVE_RUN"
ERROR_ALREADY_FINALIZED = "ALREADY_FINALIZED"
ERROR_ALREADY_CLAIMED = "ALREADY_CLAIMED"
ERROR_CLAIM_AUTHORIZATION = "CLAIM_AUTHORIZATION_REQUIRED"
ERROR_MISSED_SESSION = "MISSED_SESSION_NOT_CLAIMABLE"
ERROR_SESSION_EXPIRED = "SESSION_EXPIRED"
ERROR_SESSION_BEFORE_STARTUP = "SESSION_BEFORE_STARTUP"
ERROR_SESSION_NOT_DUE = "SESSION_NOT_DUE"
ERROR_STARTUP_GRACE = "STARTUP_GRACE"
ERROR_CYCLE_COOLDOWN = "CYCLE_COOLDOWN"
ERROR_UNCERTAIN_RUN = "UNCERTAIN_RUN"
ERROR_UNKNOWN_RESULT = "UNKNOWN_RESULT_STATUS"
ERROR_UNRESOLVED_PUBLICATION = "UNRESOLVED_PUBLICATION_ATTEMPT"
ERROR_INELIGIBLE_RUN = "RUN_NOT_CLAIMABLE"

CLAIM_MODE_PRODUCTION = "production"
CLAIM_MODE_TEST = "test"

# Supervisor-issued, in-process eligibility capabilities. They are not
# authorization tokens and cannot be serialized into publication state.
_CLAIM_AUTHORIZATION_SCHEMA = 1
_CLAIM_AUTHORIZATION_SEAL = object()
_CLAIM_AUTHORIZATION_REGISTRY = {}
_CLAIM_AUTHORIZATION_REGISTRY_LOCK = threading.RLock()

_UNCERTAIN_RESULT_STATUSES = frozenset({
    "UNCERTAIN", "UNCERTAIN_RESULT", "UNRESOLVED_SUBMISSION",
    "PUBLISH_UNCERTAIN", "SHARE_UNCERTAIN", "PUBLISH_RESULT_UNCERTAIN",
    "UNRESOLVED", "PARTIAL_PUBLICATION", "UNKNOWN", "UNKNOWN_RESULT",
    "PUBLISHING_IN_PROGRESS", "UNCERTAIN_PUBLICATION",
})

_FALLBACK_GLOBAL_REGIONS = [
    ("APAC", "EMEA"),
    ("AMERICAS", "EMEA"),
]


class SchedulerError(RuntimeError):
    """Raised for malformed configuration or unreadable scheduler state."""


class ClaimAuthorization:
    """In-process eligibility context issued by the trusted scheduler path.

    There is deliberately no public constructor that produces a registered
    capability. Caller-provided booleans, timestamps, IDs, or ordinary
    dictionaries cannot substitute for this object. Capabilities are local
    to the scheduler process and are not persisted or exposed publicly.
    """

    __slots__ = (
        "mode", "instance_id", "startup_at", "scheduled_at", "run_id",
        "day", "now", "not_before", "issued_at", "startup_grace_seconds",
        "min_cycle_interval_seconds", "last_cycle_at", "uncertain_runs",
        "workflow_active", "state_path", "_nonce",
    )

    def __init__(self, *, _seal, **fields):
        if _seal is not _CLAIM_AUTHORIZATION_SEAL:
            raise TypeError("claim authorization cannot be constructed publicly")
        for key, value in fields.items():
            if key not in self.__slots__ or key == "_nonce":
                raise TypeError(f"unknown claim authorization field: {key}")
            setattr(self, key, value)
        self._nonce = uuid.uuid4().hex

    def __repr__(self):  # never dump authorization details or secrets
        return "ClaimAuthorization(<registered>)"


def _issue_claim_authorization(
    *, mode, instance_id, startup_at, scheduled_at, run_id, day, now,
    not_before, issued_at, startup_grace_seconds, min_cycle_interval_seconds,
    last_cycle_at, uncertain_runs, workflow_active, state_path,
):
    """Create a registered capability. Called only by trusted scheduler code.

    This is intentionally not a production authorization grant: `claim_run`
    rechecks every mutable safety condition under `_state_lock`, and the
    caller still must pass through `supervisor.py` + production publication
    gates. Test capability issuance uses `CLAIM_MODE_TEST`, never production.
    """
    if mode not in (CLAIM_MODE_PRODUCTION, CLAIM_MODE_TEST):
        raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": invalid mode")
    capability = ClaimAuthorization(
        _seal=_CLAIM_AUTHORIZATION_SEAL,
        mode=mode,
        instance_id=str(instance_id),
        startup_at=_coerce_instant(startup_at),
        scheduled_at=_coerce_instant(scheduled_at),
        run_id=str(run_id),
        day=str(day or ""),
        now=_coerce_instant(now),
        not_before=_coerce_instant(not_before),
        issued_at=_coerce_instant(issued_at),
        startup_grace_seconds=max(0, int(startup_grace_seconds or 0)),
        min_cycle_interval_seconds=max(0, int(min_cycle_interval_seconds or 0)),
        last_cycle_at=(
            _coerce_instant(last_cycle_at) if last_cycle_at is not None else None
        ),
        uncertain_runs=frozenset(str(item) for item in (uncertain_runs or ())),
        workflow_active=bool(workflow_active),
        state_path=str(Path(state_path).resolve()),
    )
    with _CLAIM_AUTHORIZATION_REGISTRY_LOCK:
        _CLAIM_AUTHORIZATION_REGISTRY[capability._nonce] = capability
    return capability


def consume_claim_authorization(authorization):
    """Consume one in-process claim capability.

    Supervisor capabilities are scoped to one cycle/operation. Consumption is
    idempotent from the caller's perspective and never exposes or persists any
    capability details.
    """
    if not isinstance(authorization, ClaimAuthorization):
        return False
    with _CLAIM_AUTHORIZATION_REGISTRY_LOCK:
        registered = _CLAIM_AUTHORIZATION_REGISTRY.get(authorization._nonce)
        if registered is not authorization:
            return False
        _CLAIM_AUTHORIZATION_REGISTRY.pop(authorization._nonce, None)
        return True


def issue_test_claim_authorization(
    *, state_path, run, now, startup_at=None, startup_grace_seconds=0,
    min_cycle_interval_seconds=0, last_cycle_at=None, uncertain_runs=(),
    instance_id="test-supervisor", not_before=None,
):
    """Non-production fixture issuer. Never accepted as production authorization.

    `state_path` must be a real temporary/isolated scheduler file. Tests use
    this instead of constructing raw booleans; production orchestrator uses
    `CLAIM_MODE_PRODUCTION` through `Supervisor`, not this function.
    """
    scheduled_at = run.get("scheduled_at") if isinstance(run, dict) else None
    if not scheduled_at:
        raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": missing scheduled_at")
    instant = _coerce_instant(now)
    start = _parse_authorization_instant(
        startup_at or "1970-01-01T00:00:00+00:00"
    )
    return _issue_claim_authorization(
        mode=CLAIM_MODE_TEST,
        instance_id=instance_id,
        startup_at=start,
        scheduled_at=scheduled_at,
        run_id=run.get("run_id") if isinstance(run, dict) else run,
        day=run.get("day") if isinstance(run, dict) else None,
        now=instant,
        not_before=not_before or _iso_max_instant(
            start,
            start + timedelta(
                seconds=max(0, int(startup_grace_seconds or 0))
                + max(0, int(min_cycle_interval_seconds or 0))
            ),
        ),
        issued_at=instant,
        startup_grace_seconds=startup_grace_seconds,
        min_cycle_interval_seconds=min_cycle_interval_seconds,
        last_cycle_at=last_cycle_at,
        uncertain_runs=uncertain_runs,
        workflow_active=False,
        state_path=state_path,
    )


def issue_supervisor_claim_authorization(
    *, supervisor_instance_id, state_path, run, now, startup_at,
    startup_grace_seconds, min_cycle_interval_seconds, last_cycle_at=None,
    uncertain_runs=(), workflow_active=False,
):
    """Issue a registered production claim capability for the Supervisor path.

    This is the only production-mode issuer. It does not bypass claim checks:
    `claim_run` revalidates every mutable safety condition under `_state_lock`.
    Callers outside the trusted supervisor/orchestrator integration must not be
    given production capabilities; direct production claim attempts fail closed.
    """
    if not isinstance(supervisor_instance_id, str) or not supervisor_instance_id.strip():
        raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": supervisor instance required")
    if workflow_active:
        raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": workflow active")
    scheduled_at = run.get("scheduled_at") if isinstance(run, dict) else None
    if not scheduled_at:
        raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": missing scheduled_at")
    instant = _coerce_instant(now)
    start = _parse_authorization_instant(startup_at)
    scheduled = _parse_authorization_instant(scheduled_at)
    grace = max(0, int(startup_grace_seconds or 0))
    min_cycle = max(0, int(min_cycle_interval_seconds or 0))
    grace_boundary = start + timedelta(seconds=grace)
    cycle_boundary = start
    if last_cycle_at is not None:
        try:
            last_cycle = _parse_authorization_instant(last_cycle_at)
        except (ValueError, TypeError, AttributeError):
            raise SchedulerError(ERROR_CLAIM_AUTHORIZATION + ": invalid last_cycle_at")
        cycle_boundary = last_cycle + timedelta(seconds=min_cycle)
    not_before = grace_boundary if grace_boundary >= cycle_boundary else cycle_boundary
    # The capability never authorizes catch-up: scheduled must be after startup.
    if not (start < scheduled):
        raise SchedulerError(ERROR_SESSION_BEFORE_STARTUP)
    if scheduled > _parse_authorization_instant(instant):
        raise SchedulerError(ERROR_SESSION_NOT_DUE)
    return _issue_claim_authorization(
        mode=CLAIM_MODE_PRODUCTION,
        instance_id=supervisor_instance_id.strip(),
        startup_at=start.isoformat(),
        scheduled_at=scheduled.isoformat(),
        run_id=str(run.get("run_id") if isinstance(run, dict) else run),
        day=str(run.get("day") if isinstance(run, dict) else ""),
        now=instant,
        not_before=not_before.isoformat(),
        issued_at=instant,
        startup_grace_seconds=grace,
        min_cycle_interval_seconds=min_cycle,
        last_cycle_at=last_cycle_at,
        uncertain_runs=uncertain_runs,
        workflow_active=False,
        state_path=state_path,
    )


def _iso_max_instant(start, fallback):
    return (start if start >= fallback else fallback).isoformat()


def _utcnow():
    """Injectable UTC clock (tests patch this; production uses wall time)."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Timezone support (zoneinfo first, documented built-in fallback)
# ---------------------------------------------------------------------------


def _nth_sunday(year, month, nth):
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))


def _last_sunday(year, month):
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


class _RuleDstTz(tzinfo):
    """Small tzinfo implementing US/EU-style one-hour DST transitions."""

    def __init__(
        self,
        name,
        std_hours,
        dst_hours,
        spring_day,
        fall_day,
        spring_hour=2,
        fall_hour=2,
    ):
        self._name = name
        self._std = timedelta(hours=std_hours)
        self._dst = timedelta(hours=dst_hours)
        self._spring_day = spring_day
        self._fall_day = fall_day
        self._spring_hour = spring_hour
        self._fall_hour = fall_hour

    def _bounds(self, year):
        spring_utc = (
            datetime.combine(self._spring_day(year), clock_time(self._spring_hour))
            - self._std
        )
        fall_utc = (
            datetime.combine(self._fall_day(year), clock_time(self._fall_hour))
            - self._dst
        )
        return (
            spring_utc,
            fall_utc,
            spring_utc + self._std,  # nonexistent local wall times begin here
            spring_utc + self._dst,  # DST wall times begin here
            fall_utc + self._std,  # ambiguous local wall times begin here
            fall_utc + self._dst,  # DST wall times end here
        )

    def utcoffset(self, dt):
        if dt is None:
            return self._std
        wall = dt.replace(tzinfo=None)
        _, _, gap_start, dst_start, overlap_start, dst_end = self._bounds(wall.year)
        fold = getattr(dt, "fold", 0)
        if overlap_start <= wall < dst_end:
            # First occurrence is standard time, second is daylight time.
            return self._dst if fold == 1 else self._std
        if gap_start <= wall < dst_start:
            # Spring-forward gap: fold=0 maps with the pre-transition offset,
            # fold=1 with the post-transition offset (zoneinfo convention).
            return self._dst if fold == 1 else self._std
        if dst_start <= wall < dst_end:
            return self._dst
        return self._std

    def fromutc(self, dt):
        if dt.tzinfo is not self:
            return super().fromutc(dt)
        spring_utc, fall_utc, *_ = self._bounds(dt.year)
        offset = self._dst if spring_utc <= dt.replace(tzinfo=None) < fall_utc else self._std
        return (dt + offset).replace(tzinfo=self)

    def dst(self, dt):
        return self.utcoffset(dt) - self._std

    def tzname(self, dt):
        return self._name + ("-DST" if self.dst(dt) else "")

    def __repr__(self):  # pragma: no cover - diagnostics only
        return f"<built-in DST timezone {self._name}>"


def _us_zone(name, std_hours, dst_hours):
    return _RuleDstTz(
        name,
        std_hours,
        dst_hours,
        lambda year: _nth_sunday(year, 3, 2),
        lambda year: _nth_sunday(year, 11, 1),
    )


def _eu_zone(name, std_hours, dst_hours):
    return _RuleDstTz(
        name,
        std_hours,
        dst_hours,
        lambda year: _last_sunday(year, 3),
        lambda year: _last_sunday(year, 10),
        spring_hour=1,
        fall_hour=2,
    )


_BUILTIN_DST_ZONES = {
    "America/New_York": lambda: _us_zone("America/New_York", -5, -4),
    "America/Chicago": lambda: _us_zone("America/Chicago", -6, -5),
    "America/Denver": lambda: _us_zone("America/Denver", -7, -6),
    "America/Los_Angeles": lambda: _us_zone("America/Los_Angeles", -8, -7),
    "Europe/London": lambda: _eu_zone("Europe/London", 0, 1),
    "Europe/Berlin": lambda: _eu_zone("Europe/Berlin", 1, 2),
    "Europe/Paris": lambda: _eu_zone("Europe/Paris", 1, 2),
}
_BUILTIN_FIXED_ZONES = {
    "UTC": 0,
    "Etc/UTC": 0,
    "GMT": 0,
    "Asia/Dhaka": 6,
    "Asia/Kolkata": 5.5,
    "Asia/Tokyo": 9,
    "Asia/Singapore": 8,
    "Asia/Shanghai": 8,
    "Australia/Brisbane": 10,
}
_FIXED_OFFSET_RE = re.compile(r"^(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?$")


def _fixed_offset(name):
    if name in _BUILTIN_FIXED_ZONES:
        return timedelta(hours=_BUILTIN_FIXED_ZONES[name])
    match = _FIXED_OFFSET_RE.match(name)
    if not match:
        return None
    sign = -1 if match.group(1) == "-" else 1
    hours = int(match.group(2))
    minutes = int(match.group(3) or 0)
    if hours > 23 or minutes > 59:
        return None
    return sign * timedelta(hours=hours, minutes=minutes)


def _tzinfo_for(name):
    if not isinstance(name, str) or not name.strip():
        raise SchedulerError("TIMEZONE_INVALID: timezone name must be a string")
    name = name.strip()
    if _ZoneInfo is not None:
        try:
            return _ZoneInfo(name)
        except _ZONEINFO_ERRORS:
            pass  # no tzdata installed: use the documented built-in table
    if name in _BUILTIN_DST_ZONES:
        return _BUILTIN_DST_ZONES[name]()
    offset = _fixed_offset(name)
    if offset is not None:
        return timezone(offset, name=name)
    raise SchedulerError("TIMEZONE_UNAVAILABLE: " + name)


def _offset_string(offset):
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    return f"{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def _hour_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and 0 <= value <= 23:
        return value
    if isinstance(value, float) and value.is_integer() and 0 <= value <= 23:
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d{1,2}", text) and int(text) <= 23:
            return int(text)
        match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if match and int(match.group(1)) <= 23 and int(match.group(2)) <= 59:
            return int(match.group(1))
    return None


def _hhmm(hour):
    return f"{hour:02d}:00"


def _localize(day, hhmm_value, tz):
    """Resolve a wall-clock time to UTC, handling DST gaps/folds explicitly."""
    hour = _hour_or_none(hhmm_value)
    if hour is None:
        raise SchedulerError("WINDOW_TIME_INVALID: " + repr(hhmm_value))
    naive = datetime.combine(day, clock_time(hour))
    first = naive.replace(tzinfo=tz, fold=0)
    utc = first.astimezone(timezone.utc)
    back = utc.astimezone(tz).replace(tzinfo=None)
    adjusted = back != naive  # nonexistent wall time: shift forward
    aware = utc.astimezone(tz) if adjusted else first

    second = naive.replace(tzinfo=tz, fold=1)
    second_back = second.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
    ambiguous = (
        not adjusted
        and second_back == naive
        and second.utcoffset() != first.utcoffset()
    )
    metadata = {
        "utc_offset": _offset_string(aware.utcoffset()),
        "dst_adjusted": adjusted,
        "dst_ambiguous": ambiguous,
    }
    return aware, metadata


def _enforce_distinct(entries, day, tz, min_separation):
    """Keep the two triggers distinct and at least ``min_separation`` apart."""
    minimum = timedelta(minutes=min_separation)
    for index in range(1, len(entries)):
        previous = entries[index - 1]["aware"]
        current = entries[index]["aware"]
        gap = current.astimezone(timezone.utc) - previous.astimezone(timezone.utc)
        if gap >= minimum:
            continue
        missing = minimum - max(gap, timedelta(0))
        shifted_utc = current.astimezone(timezone.utc) + missing
        shifted = shifted_utc.astimezone(tz)
        if shifted.date() == day:
            entries[index]["aware"] = shifted
            entries[index]["separation_adjusted"] = True
            continue
        # If pushing the later trigger past midnight, move the earlier one
        # backwards instead; keep both on the configured day.
        earlier_utc = previous.astimezone(timezone.utc) - missing
        earlier = earlier_utc.astimezone(tz)
        if earlier.date() == day:
            entries[index - 1]["aware"] = earlier
            entries[index - 1]["separation_adjusted"] = True
        else:
            entries[index]["aware"] = (
                previous.astimezone(timezone.utc) + timedelta(minutes=1)
            ).astimezone(tz)
            entries[index]["separation_adjusted"] = True


# ---------------------------------------------------------------------------
# Configuration, instants, state I/O and locking
# ---------------------------------------------------------------------------


def _config(env):
    environ = os.environ if env is None else env
    tz_name = environ.get(TZ_ENV) or "UTC"
    sessions = None
    raw_sessions = environ.get(SESSIONS_ENV)
    if raw_sessions:
        try:
            sessions = automation_sessions.validate_sessions(
                json.loads(raw_sessions)
            )
        except (TypeError, ValueError) as error:
            raise SchedulerError("SESSIONS_INVALID: " + str(error)) from error

    raw_times = environ.get(FALLBACK_TIMES_ENV) or ",".join(DEFAULT_FALLBACK_TIMES)
    parts = [item.strip() for item in str(raw_times).split(",")]
    if len(parts) != 2 or any(_hour_or_none(part) is None for part in parts):
        raise SchedulerError(
            "FALLBACK_TIMES_INVALID: expected two HH:MM local times"
        )
    fallback_times = [_hhmm(_hour_or_none(part)) for part in parts]

    def positive_int(name, default):
        raw = environ.get(name, str(default))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise SchedulerError(f"{name}_INVALID: expected an integer") from None
        if value < 1:
            raise SchedulerError(f"{name}_INVALID: expected a positive integer")
        return value

    return {
        "timezone": tz_name,
        "fallback_times": fallback_times,
        "sessions": sessions,
        "min_separation": positive_int(
            MIN_SEPARATION_ENV, DEFAULT_MIN_SEPARATION_MINUTES
        ),
        "grace_minutes": positive_int(
            RECOVERY_GRACE_ENV, DEFAULT_RECOVERY_GRACE_MINUTES
        ),
        "state_path": Path(environ.get(STATE_PATH_ENV) or DEFAULT_STATE_PATH),
    }


def _resolve_state_path(state_path, environ=None):
    """One state-path rule for every scheduler operation (F1)."""
    if state_path is not None:
        return Path(state_path)
    env = environ if environ is not None else os.environ
    return Path(env.get(STATE_PATH_ENV) or DEFAULT_STATE_PATH)


def _is_production_state_path(path):
    """Return True for any scheduler state path inside this repository's output.

    Production scheduler state always lives under the project's ``output/``
    tree. Isolated test/fixture paths live in temporary directories outside
    the repository, so an environment override to a temp directory is not
    mistaken for the production path. Resolution failures fail closed.
    """
    try:
        resolved = Path(path).resolve()
        resolved.relative_to(_PRODUCTION_OUTPUT_ROOT)
        return True
    except (OSError, RuntimeError):
        return True
    except ValueError:
        pass
    # Defence in depth: a caller that chdirs into a directory whose canonical
    # default path matches the target is still treated as production.
    try:
        cwd_default = (Path.cwd() / _CANONICAL_DEFAULT_STATE_PATH).resolve()
    except (OSError, RuntimeError):
        return True
    return resolved == cwd_default


def _coerce_now(value, tz):
    if value is None:
        return _utcnow()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, clock_time.min)
    else:
        raise SchedulerError("TIMESTAMP_INVALID: " + repr(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(timezone.utc)


def _coerce_instant(value):
    return _coerce_now(value, timezone.utc).isoformat()


def _coerce_day(value, tz):
    if value is None:
        return _utcnow().astimezone(tz).date()
    if isinstance(value, datetime):
        return value.astimezone(tz).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise SchedulerError("DAY_INVALID: " + repr(value))


def _empty_state():
    """Return a safe, explicitly uninitialized scheduler state.

    A missing state file is not evidence that a prior publication completed or
    that no publication was ever attempted. ``initialized=False`` lets the
    reconciliation gate distinguish this safe-empty state from a durable,
    initialized scheduler state without inventing an active or uncertain run.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "initialized": False,
        "sessions": {},
        "days": {},
        "runs": {},
        "active_run_id": None,
        "activation": None,
        "updated_at": None,
    }


def _load_state(path):
    path = Path(path)
    try:
        path.lstat()
    except FileNotFoundError:
        return _empty_state()
    except OSError as error:
        raise SchedulerError("STATE_UNREADABLE: " + str(error)) from error
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise SchedulerError("STATE_UNREADABLE: " + str(error)) from error
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise SchedulerError("STATE_INVALID: unsupported scheduler state")
    for key in ("days", "runs"):
        if not isinstance(data.get(key), dict):
            raise SchedulerError("STATE_INVALID: missing " + key)
    data.setdefault("sessions", {})
    data.setdefault("active_run_id", None)
    data.setdefault("activation", None)
    data.setdefault("updated_at", None)
    # Existing schema-v1 states predate the explicit initialization marker.
    # Their durable presence is sufficient evidence that they were initialized.
    data.setdefault("initialized", True)
    return data


def _write_state(path, state):
    path = Path(path)
    state["initialized"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(state, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise


@contextlib.contextmanager
def _state_lock(path):
    path = Path(path)
    lock_path = path.parent / "locks" / "automation_scheduler.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+", encoding="utf-8")
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SchedulerError("LOCK_UNAVAILABLE") from None
                time.sleep(_LOCK_POLL_SECONDS)
        yield
    finally:
        handle.close()


def _copy(value):
    return json.loads(json.dumps(value))


def _json_copy_or_none(value):
    """Best-effort JSON snapshot of optional caller-supplied data."""
    if value is None:
        return None
    try:
        return _copy(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Window selection: authorized analytics, documented fallback, performance
# ---------------------------------------------------------------------------


def _analytics_windows(analytics):
    """Return two window specs from authorized analytics, else ``None``."""
    if not isinstance(analytics, dict) or not analytics:
        return None
    marker = str(analytics.get("status", "")).strip().upper()
    if marker in {"UNAVAILABLE", "ABSENT", "NONE", "MISSING"}:
        return None

    specs = []
    raw_windows = analytics.get("windows")
    if isinstance(raw_windows, list):
        for item in sorted(
            (entry for entry in raw_windows
             if isinstance(entry, dict) and _hour_or_none(entry.get("hour")) is not None),
            key=lambda entry: _hour_or_none(entry.get("hour")),
        )[:2]:
            if not isinstance(item, dict):
                continue
            value = (
                item.get("time")
                if item.get("time") is not None
                else (item.get("local_time", item.get("hour")))
            )
            hour = _hour_or_none(value)
            if hour is None:
                continue
            specs.append(
                {
                    "time": _hhmm(hour),
                    "reason": str(
                        item.get("reason") or "Authorized analytics-derived window"
                    )
                    + "; no viral outcome is guaranteed",
                    "region": str(
                        item.get("region") or item.get("audience") or "authorized-audience"
                    ),
                    "source": "analytics",
                    "reason_code": "ANALYTICS_APPLIED",
                }
            )

    if len(specs) < 2:
        hourly = (
            analytics.get("hourly_engagement")
            or analytics.get("hourly_activity")
            or analytics.get("engagement_by_hour")
        )
        if isinstance(hourly, dict):
            ranked = []
            for key, score in hourly.items():
                hour = _hour_or_none(key)
                if hour is None:
                    continue
                try:
                    ranked.append((float(score), hour))
                except (TypeError, ValueError):
                    continue
            ranked.sort(key=lambda item: (-item[0], item[1]))
            chosen = []
            for _, hour in ranked:
                if all(abs(hour - used) >= 3 for used in chosen):
                    chosen.append(hour)
                if len(chosen) == 2:
                    break
            if len(chosen) == 2:
                specs = [
                    {
                        "time": _hhmm(hour),
                        "reason": "Top authorized hourly engagement window; "
                        "no viral outcome is guaranteed",
                        "region": "authorized-audience",
                        "source": "analytics",
                        "reason_code": "ANALYTICS_APPLIED",
                    }
                    for hour in chosen
                ]
    return specs if len(specs) == 2 else None


def _fallback_windows(times):
    return [
        {
            "time": times[index],
            "reason": (
                "ANALYTICS_UNAVAILABLE: global audience fallback for "
                + "/".join(regions)
                + "; heuristic coverage only, no viral certainty implied"
            ),
            "region": "/".join(regions),
            "regions": list(regions),
            "source": "fallback",
            "reason_code": "ANALYTICS_UNAVAILABLE",
        }
        for index, regions in enumerate(_FALLBACK_GLOBAL_REGIONS)
    ]


def _hour_from_container(value):
    if isinstance(value, dict):
        for key in ("best_hour", "hour", "local_hour", "recommended_hour", "time", "local_time"):
            if key in value:
                return _hour_or_none(value[key])
        return None
    return _hour_or_none(value)


def _apply_performance(specs, performance_history):
    """Update window times when usable historical performance data exists."""
    updates = {}

    def record(slot, hour, note):
        if slot in (0, 1) and hour is not None:
            updates[slot] = (hour, note)

    if isinstance(performance_history, dict):
        for key, value in performance_history.items():
            label = str(key).strip().lower()
            if label in {"slot_0", "slot0", "0", "first", "morning"}:
                record(0, _hour_from_container(value), "performance history")
            elif label in {"slot_1", "slot1", "1", "second", "evening"}:
                record(1, _hour_from_container(value), "performance history")
            elif label in {"windows", "slots"} and isinstance(value, list):
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    slot = item.get("slot")
                    record(
                        slot,
                        _hour_from_container(item),
                        "performance history",
                    )
            elif label in {
                "hourly_engagement",
                "engagement_by_hour",
                "hourly_activity",
                "hourly_performance",
            } and isinstance(value, dict):
                for half, slot in ((range(0, 12), 0), (range(12, 24), 1)):
                    candidates = []
                    for hour_key, score in value.items():
                        hour = _hour_or_none(hour_key)
                        if hour not in half:
                            continue
                        try:
                            candidates.append((float(score), hour))
                        except (TypeError, ValueError):
                            continue
                    if candidates:
                        candidates.sort(key=lambda item: (-item[0], item[1]))
                        record(slot, candidates[0][1], "hourly performance history")
    elif isinstance(performance_history, list):
        for item in performance_history:
            if isinstance(item, dict):
                record(item.get("slot"), _hour_from_container(item), "performance history")

    for slot, (hour, note) in updates.items():
        specs[slot]["time"] = _hhmm(hour)
        specs[slot]["performance_note"] = note
    return bool(updates)


def _build_plan(day, config, tz, analytics, performance_history):
    reason_code = "ANALYTICS_UNAVAILABLE"
    reason = (
        "No authorized analytics supplied; global audience fallback windows "
        "spread across APAC/EMEA and AMERICAS/EMEA. Heuristic only: "
        "no viral outcome is guaranteed."
    )
    specs = _analytics_windows(analytics)
    if specs is not None:
        reason_code = "ANALYTICS_APPLIED"
        reason = (
            "Authorized analytics supplied; windows derived from supplied "
            "audience activity. No viral outcome is guaranteed."
        )
    else:
        if analytics:
            reason_code = "ANALYTICS_UNUSABLE"
            reason = (
                "Supplied analytics had no usable window data; documented "
                "global audience fallback used. No viral outcome is guaranteed."
            )
        specs = _fallback_windows(config["fallback_times"])

    performance_adjusted = _apply_performance(specs, performance_history)
    if performance_adjusted:
        reason_code += "+PERFORMANCE_HISTORY_APPLIED"
        reason += " Historical performance adjusted the two windows."

    entries = []
    for slot, spec in enumerate(specs):
        aware, dst_metadata = _localize(day, spec["time"], tz)
        entries.append(
            {
                "aware": aware,
                "slot": slot,
                "spec": spec,
                "dst_metadata": dst_metadata,
                "separation_adjusted": False,
            }
        )
    _enforce_distinct(entries, day, tz, config["min_separation"])

    windows = []
    for entry in entries:
        aware = entry["aware"]
        spec = entry["spec"]
        metadata = entry["dst_metadata"]
        reason_code_for_window = spec["reason_code"]
        window_reason = spec["reason"]
        codes = [reason_code_for_window]
        if entry["separation_adjusted"]:
            codes.append("DISTINCT_WINDOWS_ENFORCED")
            window_reason += "; window shifted to keep two distinct triggers"
        if metadata["dst_adjusted"]:
            codes.append("DST_GAP_SHIFTED")
            window_reason += "; nonexistent local time shifted forward"
        if metadata["dst_ambiguous"]:
            codes.append("DST_AMBIGUOUS_FIRST_FOLD")
            window_reason += "; ambiguous local time uses the first occurrence"
        if performance_adjusted and spec.get("performance_note"):
            codes.append("PERFORMANCE_HISTORY_APPLIED")
            window_reason += "; adjusted from historical performance"
        windows.append(
            {
                "slot": entry["slot"],
                "run_id": f"{day.strftime('%Y%m%d')}-s{entry['slot'] + 1}",
                "scheduled_at": aware.astimezone(timezone.utc).isoformat(),
                "scheduled_local": aware.isoformat(),
                "utc_offset": metadata["utc_offset"],
                "dst_adjusted": metadata["dst_adjusted"],
                "dst_ambiguous": metadata["dst_ambiguous"],
                "source": spec["source"],
                "reason": window_reason,
                "reason_code": "+".join(codes),
                "region": spec["region"],
                "regions": list(spec.get("regions", [spec["region"]])),
                "certainty_claim": False,
            }
        )

    return {
        "day": day.isoformat(),
        "timezone": config["timezone"],
        "source": "analytics" if reason_code.startswith("ANALYTICS_APPLIED") else "fallback",
        "reason_code": reason_code,
        "reason": reason,
        "regions": sorted({region for window in windows for region in window["regions"]}),
        "windows": windows,
        "run_ids": [window["run_id"] for window in windows],
        "target_posts": TARGET_POSTS,
        "gates_not_bypassed": True,
        "performance_adjusted": performance_adjusted,
        "min_separation_minutes": config["min_separation"],
        "generated_at": _utcnow().isoformat(),
        "analytics_input": _json_copy_or_none(analytics),
        "performance_input": _json_copy_or_none(performance_history),
    }


def _new_run(plan, window):
    return {
        "run_id": window["run_id"],
        "day": plan["day"],
        "session_id": window.get("session_id"),
        "slot": window["slot"],
        "scheduled_at": window["scheduled_at"],
        "scheduled_local": window["scheduled_local"],
        "timezone": plan["timezone"],
        "source": window["source"],
        "reason_code": window["reason_code"],
        "status": STATUS_PLANNED,
        "claimed_at": None,
        "claim_token": None,
        "heartbeat_at": None,
        "started_at": None,
        "finished_at": None,
        "result": None,
        "recovery_count": 0,
        "missed": False,
        "interrupted": False,
        "history": [
            {
                "event": "PLANNED",
                "at": plan["generated_at"],
                "detail": window["reason_code"],
            }
        ],
    }


def _merge_plan(state, plan):
    day = plan["day"]
    state["days"][day] = plan
    for window in plan["windows"]:
        run_id = window["run_id"]
        if run_id not in state["runs"]:
            state["runs"][run_id] = _new_run(plan, window)
    state["updated_at"] = _utcnow().isoformat()


def _plan_into_state(state, day, config, analytics=None, performance_history=None):
    """Plan under an already-held lock; never calls public locking functions."""
    existing = state["days"].get(day.isoformat())
    if existing is not None:
        if performance_history:
            existing_runs = [
                state["runs"].get(window["run_id"])
                for window in existing["windows"]
            ]
            untouched = all(
                run is not None
                and run["status"] == STATUS_PLANNED
                and not run.get("claimed_at")
                and not run.get("finished_at")
                for run in existing_runs
            )
            if untouched:
                # Refine windows in place: same run ids, same two triggers.
                refinement_config = dict(config)
                refinement_config["timezone"] = existing["timezone"]
                refined = _build_plan(
                    date.fromisoformat(existing["day"]),
                    refinement_config,
                    _tzinfo_for(existing["timezone"]),
                    existing.get("analytics_input"),
                    performance_history,
                )
                refined["generated_at"] = existing.get(
                    "generated_at", refined["generated_at"]
                )
                state["days"][day.isoformat()] = refined
                for window, run in zip(refined["windows"], existing_runs):
                    run["scheduled_at"] = window["scheduled_at"]
                    run["scheduled_local"] = window["scheduled_local"]
                    run["source"] = window["source"]
                    run["reason_code"] = window["reason_code"]
                    run.setdefault("history", []).append(
                        {
                            "event": "WINDOW_REFINED_FROM_PERFORMANCE",
                            "at": _utcnow().isoformat(),
                            "detail": window["run_id"],
                        }
                    )
                state["updated_at"] = _utcnow().isoformat()
                return _copy(refined)
        # Restart-safe: never issue new run ids for an already-planned day,
        # and never move windows after a run has been claimed.
        for window in existing["windows"]:
            state["runs"].setdefault(
                window["run_id"], _new_run(existing, window)
            )
        return _copy(existing)
    tz = _tzinfo_for(config["timezone"])
    plan = _build_plan(day, config, tz, analytics, performance_history)
    _merge_plan(state, plan)
    return _copy(plan)


# ---------------------------------------------------------------------------
# Three IANA-timezone sessions (additive to the legacy two-window plan)
# ---------------------------------------------------------------------------


def _session_day_key(session_id, day):
    return f"{session_id}|{day.isoformat() if isinstance(day, date) else day}"


def _build_session_plan(day, session, post_target):
    tz = _tzinfo_for(session["timezone"])
    aware, metadata = _localize(day, session["local_time"], tz)
    run_id = f"{day.strftime('%Y%m%d')}-{session['session_id']}-s1"
    reason = (
        "Authorized IANA session {label} at {local} {zone}. Heuristic only: "
        "no viral outcome is guaranteed.".format(
            label=session["label"], local=session["local_time"],
            zone=session["timezone"],
        )
    )
    codes = ["IANA_SESSION_SCHEDULED"]
    if metadata["dst_adjusted"]:
        codes.append("DST_GAP_SHIFTED")
        reason += "; nonexistent local time shifted forward"
    if metadata["dst_ambiguous"]:
        codes.append("DST_AMBIGUOUS_FIRST_FOLD")
        reason += "; ambiguous local time uses the first occurrence"
    window = {
        "slot": 0,
        "session_id": session["session_id"],
        "run_id": run_id,
        "scheduled_at": aware.astimezone(timezone.utc).isoformat(),
        "scheduled_local": aware.isoformat(),
        "utc_offset": metadata["utc_offset"],
        "dst_adjusted": metadata["dst_adjusted"],
        "dst_ambiguous": metadata["dst_ambiguous"],
        "source": "iana_session",
        "reason": reason,
        "reason_code": "+".join(codes),
        "region": session["label"],
        "regions": [session["label"]],
        "certainty_claim": False,
    }
    return {
        "plan_key": _session_day_key(session["session_id"], day),
        "day": day.isoformat(),
        "session_id": session["session_id"],
        "timezone": session["timezone"],
        "source": "iana_session",
        "reason_code": "IANA_SESSION_SCHEDULED",
        "reason": reason,
        "regions": [session["label"]],
        "windows": [window],
        "run_ids": [run_id],
        "target_posts": int(post_target),
        "gates_not_bypassed": True,
        "performance_adjusted": False,
        "min_separation_minutes": None,
        "generated_at": _utcnow().isoformat(),
        "analytics_input": None,
        "performance_input": None,
    }


def _merge_session_plan(state, plan):
    state["days"][plan["plan_key"]] = plan
    for window in plan["windows"]:
        state["runs"].setdefault(window["run_id"], _new_run(plan, window))
    state["updated_at"] = _utcnow().isoformat()


def configured_sessions(env=None, state_path=None):
    """Return env-configured or persisted sessions, or ``None`` in legacy mode."""
    config = _config(env)
    if config.get("sessions"):
        return config["sessions"]
    path = _resolve_state_path(state_path, env)
    state = _load_state(path)
    if state.get("sessions"):
        return automation_sessions.validate_sessions(state["sessions"])
    return None


def _sessions_for_state(state, config):
    """Resolve sessions from already-loaded config/state (no nested lock)."""
    raw = config.get("sessions") or state.get("sessions")
    if not raw:
        return None
    try:
        return automation_sessions.validate_sessions(raw)
    except ValueError as error:
        raise SchedulerError("SESSIONS_INVALID: " + str(error)) from error


def configure_sessions(sessions=None, *, state_path=None, env=None):
    """Persist the three authorized sessions in the existing state file."""
    if sessions is None:
        sessions = configured_sessions(env=env, state_path=state_path)
    try:
        sessions = automation_sessions.validate_sessions(
            sessions or automation_sessions.default_sessions()
        )
    except ValueError as error:
        raise SchedulerError("SESSIONS_INVALID: " + str(error)) from error
    path = _resolve_state_path(state_path, env)
    with _state_lock(path):
        state = _load_state(path)
        state["sessions"] = sessions
        state["updated_at"] = _utcnow().isoformat()
        _write_state(path, state)
        return _copy(sessions)


def _ensure_session_days(state, instant, sessions, post_target, day=None):
    """Ensure one durable run per session for the logical cycle ``day``.

    ``day`` is the shared cycle date (the scheduler's base timezone date).
    Passing it explicitly prevents a UTC-afternoon recovery from silently
    creating a *different* calendar day for a western hemisphere session.
    """
    changed = False
    for session in sessions:
        session_day = day or instant.astimezone(
            _tzinfo_for(session["timezone"])
        ).date()
        key = _session_day_key(session["session_id"], session_day)
        if key not in state["days"]:
            _merge_session_plan(
                state, _build_session_plan(session_day, session, post_target)
            )
            changed = True
    return changed


def plan_sessions(day=None, *, sessions=None, post_target=None,
                  state_path=None, env=None):
    """Plan one 09:00-local run per session, persisting all three atomically."""
    config = _config(env)
    path = _resolve_state_path(state_path, env)
    post_target = (
        automation_policy.MAX_POSTS_PER_DAY if post_target is None else post_target
    )
    with _state_lock(path):
        state = _load_state(path)
        resolved = (
            automation_sessions.validate_sessions(sessions)
            if sessions is not None
            else (config.get("sessions") or state.get("sessions"))
        )
        if not resolved:
            raise SchedulerError("SESSIONS_UNAVAILABLE")
        resolved = automation_sessions.validate_sessions(resolved)
        state["sessions"] = resolved
        plans = []
        for session in resolved:
            tz = _tzinfo_for(session["timezone"])
            target_day = _coerce_day(day, tz)
            key = _session_day_key(session["session_id"], target_day)
            plan = state["days"].get(key)
            if plan is None:
                plan = _build_session_plan(target_day, session, post_target)
                _merge_session_plan(state, plan)
            else:
                for window in plan["windows"]:
                    state["runs"].setdefault(window["run_id"], _new_run(plan, window))
            plans.append(_copy(plan))
        _write_state(path, state)
        return plans


def activate(activation, *, state_path=None, env=None):
    """Persist durable scheduler activation under the scheduler lock."""
    if not isinstance(activation, dict):
        raise SchedulerError("ACTIVATION_INVALID")
    path = _resolve_state_path(state_path, env)
    with _state_lock(path):
        state = _load_state(path)
        existing = state.get("activation")
        if existing and existing.get("policy_sha256") != activation.get("policy_sha256"):
            raise SchedulerError("ACTIVATION_POLICY_CHANGED")
        state["activation"] = _copy(activation)
        state["activation"].setdefault("activated_at", _utcnow().isoformat())
        state["updated_at"] = _utcnow().isoformat()
        _write_state(path, state)
        return _copy(state["activation"])


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def plan_day(day=None, *, tz=None, analytics=None, performance_history=None, env=None):
    """Plan exactly two distinct triggers for ``day`` and persist the plan.

    ``tz`` overrides ``SOCIALAI_SCHEDULE_TZ`` (default UTC). Authorized
    analytics drive window selection when supplied; otherwise the documented
    global-audience fallback is used with ``ANALYTICS_UNAVAILABLE`` recorded.
    Re-planning an existing day is idempotent.
    """
    config = _config(env)
    if tz is not None:
        config["timezone"] = tz.strip() if isinstance(tz, str) else tz
    _tzinfo_for(config["timezone"])  # validate before touching state
    target_day = _coerce_day(day, _tzinfo_for(config["timezone"]))
    with _state_lock(config["state_path"]):
        state = _load_state(config["state_path"])
        plan = _plan_into_state(state, target_day, config, analytics, performance_history)
        _write_state(config["state_path"], state)
        return plan


def next_due_runs(now=None, state_path=None, env=None):
    """Return due-but-claimable runs (oldest first); never claims or runs them."""
    config = _config(env)
    path = Path(state_path) if state_path is not None else config["state_path"]
    tz = _tzinfo_for(config["timezone"])
    instant = _coerce_now(now, tz)
    with _state_lock(path):
        state = _load_state(path)
        sessions = _sessions_for_state(state, config)
        if sessions:
            changed = _ensure_session_days(
                state, instant, sessions, automation_policy.MAX_POSTS_PER_DAY,
                day=instant.astimezone(tz).date(),
            )
        else:
            local_day = instant.astimezone(tz).date()
            changed = local_day.isoformat() not in state["days"]
            if changed:
                _plan_into_state(state, local_day, config)
        if changed:
            _write_state(path, state)
        due = []
        for run in state["runs"].values():
            if run["status"] not in DUE_STATUSES:
                continue
            # Missed triggers are bookkeeping-only: never surfaced as due and
            # never executed as a catch-up. They stay PLANNED until finalized.
            if run.get("missed") is True:
                continue
            scheduled = datetime.fromisoformat(run["scheduled_at"])
            if scheduled <= instant:
                due.append(_copy(run))
        due.sort(key=lambda run: (run["scheduled_at"], run["run_id"]))
        return due


def _claim_authorization_valid(
    authorization, *, run_id, scheduled_at, instant, path, state,
    claim_token, uncertain_runs,
):
    """Validate a registered in-process capability; never trust caller flags."""
    if not isinstance(authorization, ClaimAuthorization):
        return ERROR_CLAIM_AUTHORIZATION
    with _CLAIM_AUTHORIZATION_REGISTRY_LOCK:
        registered = _CLAIM_AUTHORIZATION_REGISTRY.get(authorization._nonce)
    if registered is not authorization:
        return ERROR_CLAIM_AUTHORIZATION
    if authorization.mode not in (CLAIM_MODE_PRODUCTION, CLAIM_MODE_TEST):
        return ERROR_CLAIM_AUTHORIZATION
    try:
        auth_path = Path(authorization.state_path).resolve()
        actual_path = Path(path).resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return ERROR_CLAIM_AUTHORIZATION
    if auth_path != actual_path:
        return ERROR_CLAIM_AUTHORIZATION
    if authorization.run_id != run_id:
        return ERROR_CLAIM_AUTHORIZATION
    try:
        auth_scheduled = _parse_authorization_instant(authorization.scheduled_at)
        auth_startup = _parse_authorization_instant(authorization.startup_at)
        auth_not_before = _parse_authorization_instant(authorization.not_before)
        auth_issued = _parse_authorization_instant(authorization.issued_at)
        auth_now = _parse_authorization_instant(authorization.now)
    except (ValueError, TypeError, AttributeError):
        return ERROR_CLAIM_AUTHORIZATION
    if auth_scheduled.isoformat() != scheduled_at.isoformat():
        return ERROR_CLAIM_AUTHORIZATION
    # Supervisor timestamps may be supplied, but registration proves they came
    # from trusted issuance; recheck every boundary against current state.
    if auth_startup != auth_startup.astimezone(timezone.utc):
        return ERROR_CLAIM_AUTHORIZATION
    if auth_not_before != auth_not_before.astimezone(timezone.utc):
        return ERROR_CLAIM_AUTHORIZATION
    if auth_issued != auth_issued.astimezone(timezone.utc):
        return ERROR_CLAIM_AUTHORIZATION
    if auth_now != auth_now.astimezone(timezone.utc):
        return ERROR_CLAIM_AUTHORIZATION
    if authorization.workflow_active:
        return ERROR_OVERLAP
    if authorization.mode == CLAIM_MODE_PRODUCTION and not authorization.instance_id:
        return ERROR_CLAIM_AUTHORIZATION
    if authorization.mode == CLAIM_MODE_TEST:
        if _is_production_state_path(actual_path):
            return ERROR_CLAIM_AUTHORIZATION
    return None


def _parse_authorization_instant(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("authorization timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def claim_scheduled_run(
    run, *, state_path=None, now=None, env=None, claim_token=None,
    claim_authorization=None,
):
    """Production no-catch-up wrapper; `claim_run` rechecks atomically."""
    return claim_run(
        run, state_path=state_path, now=now, env=env, claim_token=claim_token,
        claim_authorization=claim_authorization, require_claim_authorization=True,
    )


def claim_run(
    run, *, state_path=None, now=None, env=None, claim_token=None,
    claim_authorization=None, require_claim_authorization=True,
):
    """Atomically claim one run; idempotent for the same caller/token.

    Production scheduled claims require a registered, supervisor-issued
    `ClaimAuthorization`; raw caller booleans/timestamps are never sufficient.
    `require_claim_authorization=False` is reserved for explicitly isolated
    non-production fixtures and is rejected when a production `SOCIALAI_...`
    production state path would be used. Even with legacy fixture mode, the
    no-catch-up checks below are not disabled.

    A different `claim_token` against an already-claimed run is rejected so
    two concurrent triggers can never execute the same durable run twice.
    Returns `claimed`, `run_id`, `error_code`, `claimed_at`, `idempotent`
    and a run snapshot. No publication state is touched.
    """
    if isinstance(run, dict):
        run_id = run.get("run_id")
    else:
        run_id = run
    if not isinstance(run_id, str) or not run_id.strip():
        return {"claimed": False, "error_code": ERROR_UNKNOWN_RUN, "run_id": run_id}

    path = _resolve_state_path(state_path, env)
    config = _config(env)
    with _state_lock(path):
        state = _load_state(path)
        record = state["runs"].get(run_id)
        if record is None:
            return {"claimed": False, "error_code": ERROR_UNKNOWN_RUN, "run_id": run_id}

        # No final status is reopened. No publication state is touched.
        if record.get("status") in FINAL_STATUSES:
            return {"claimed": False, "error_code": ERROR_ALREADY_FINALIZED, "run_id": run_id, "run": _copy(record)}

        try:
            scheduled = _parse_authorization_instant(record.get("scheduled_at"))
        except (ValueError, TypeError, AttributeError):
            return {"claimed": False, "error_code": ERROR_INELIGIBLE_RUN, "run_id": run_id, "run": _copy(record)}

        instant = _coerce_now(now, _tzinfo_for(config["timezone"]))
        if now is None and claim_authorization is not None:
            instant = _utcnow()

        # Registered in-process capability required for production scheduled
        # claims. `require_claim_authorization=False` is NOT a safety bypass;
        # it is honored only for isolated temporary fixtures and still applies
        # every no-catch-up check. No caller-supplied booleans/timestamps.
        authorization_required = True
        try:
            actual_path = path.resolve()
        except (OSError, RuntimeError):
            return {"claimed": False, "error_code": ERROR_CLAIM_AUTHORIZATION, "run_id": run_id}
        isolated_fixture = not _is_production_state_path(actual_path)
        if claim_authorization is not None:
            # A registered capability is accepted only for the actual production
            # scheduler path or an isolated test; raw production-looking paths
            # plus arbitrary IDs are insufficient because registration matches.
            pass
        elif not require_claim_authorization and isolated_fixture:
            authorization_required = False
        else:
            return {"claimed": False, "error_code": ERROR_CLAIM_AUTHORIZATION, "run_id": run_id}
        # If a caller explicitly asks for production mode but provides no
        # capability, fail closed even on an isolated path.
        if require_claim_authorization and claim_authorization is None:
            return {"claimed": False, "error_code": ERROR_CLAIM_AUTHORIZATION, "run_id": run_id}
        if not require_claim_authorization and claim_authorization is None and not isolated_fixture:
            return {"claimed": False, "error_code": ERROR_CLAIM_AUTHORIZATION, "run_id": run_id}

        uncertain_runs = set()
        startup_at = None
        not_before = None
        startup_grace = 0
        min_cycle = 0
        last_cycle = None

        if authorization_required:
            auth_error = _claim_authorization_valid(
                claim_authorization, run_id=run_id, scheduled_at=scheduled,
                instant=instant, path=path, state=state, claim_token=claim_token,
                uncertain_runs=(),
            )
            if auth_error is not None:
                return {"claimed": False, "error_code": auth_error, "run_id": run_id, "run": _copy(record)}
            auth = claim_authorization
            try:
                startup_at = _parse_authorization_instant(auth.startup_at)
                not_before = _parse_authorization_instant(auth.not_before)
                auth_now = _parse_authorization_instant(auth.now)
                last_cycle = _parse_authorization_instant(auth.last_cycle_at) if auth.last_cycle_at else None
                startup_grace = max(0, int(auth.startup_grace_seconds or 0))
                min_cycle = max(0, int(auth.min_cycle_interval_seconds or 0))
                uncertain_runs = {str(item) for item in (auth.uncertain_runs or ())}
            except (ValueError, TypeError, AttributeError):
                return {"claimed": False, "error_code": ERROR_CLAIM_AUTHORIZATION, "run_id": run_id}
        else:
            # Isolated legacy fixture path. Still require scheduled <= now;
            # no-catch-up cannot be disabled. `missed=true` remains rejected.
            startup_at = scheduled - timedelta(microseconds=1)
            not_before = startup_at
            auth_now = instant

        # Existing same-caller/token idempotence: no second `CLAIMED` write and
        # no second execution. This success path is evaluated only AFTER the
        # authorization contract above, so an unauthorized direct caller can
        # never inherit an in-flight production claim. In production mode a
        # missing token is not an identity and is refused.
        if record.get("status") == STATUS_CLAIMED and record.get("claimed_at"):
            token = record.get("claim_token")
            if authorization_required:
                if not claim_token or token != claim_token:
                    return {"claimed": False, "error_code": ERROR_ALREADY_CLAIMED, "run_id": run_id, "claimed_at": record.get("claimed_at"), "active_run_id": state.get("active_run_id"), "run": _copy(record)}
            elif token and token != claim_token:
                # A recorded token is the owner identity. A caller with no
                # token (or a different token) cannot inherit it.
                return {"claimed": False, "error_code": ERROR_ALREADY_CLAIMED, "run_id": run_id, "claimed_at": record.get("claimed_at"), "active_run_id": state.get("active_run_id"), "run": _copy(record)}
            if authorization_required and not consume_claim_authorization(
                claim_authorization
            ):
                return {
                    "claimed": False,
                    "error_code": ERROR_CLAIM_AUTHORIZATION,
                    "run_id": run_id,
                }
            return {"claimed": True, "idempotent": True, "error_code": None, "run_id": run_id, "claimed_at": record.get("claimed_at"), "active_run_id": state.get("active_run_id"), "run": _copy(record)}

        if authorization_required:
            # Exact `startup_at < scheduled_at <= now` no-catch-up boundary.
            if scheduled <= startup_at:
                return {"claimed": False, "error_code": ERROR_SESSION_BEFORE_STARTUP, "run_id": run_id}
            if scheduled > auth_now or scheduled > instant:
                return {"claimed": False, "error_code": ERROR_SESSION_NOT_DUE, "run_id": run_id}
            if instant < scheduled:
                return {"claimed": False, "error_code": ERROR_SESSION_NOT_DUE, "run_id": run_id}
            if instant < startup_at + timedelta(seconds=startup_grace):
                return {"claimed": False, "error_code": ERROR_STARTUP_GRACE, "run_id": run_id}
            if not_before > instant:
                return {"claimed": False, "error_code": ERROR_STARTUP_GRACE if not_before < startup_at + timedelta(seconds=startup_grace) else ERROR_CYCLE_COOLDOWN, "run_id": run_id}
            if last_cycle is not None and instant < last_cycle + timedelta(seconds=min_cycle):
                return {"claimed": False, "error_code": ERROR_CYCLE_COOLDOWN, "run_id": run_id}
        else:
            if scheduled > instant:
                return {"claimed": False, "error_code": ERROR_SESSION_NOT_DUE, "run_id": run_id}

        # Lower-level guard: missed=true + PLANNED is never claimable.
        if record.get("missed") is True and record.get("status") == STATUS_PLANNED:
            return {"claimed": False, "error_code": ERROR_MISSED_SESSION, "run_id": run_id}
        if record.get("status") not in DUE_STATUSES:
            return {"claimed": False, "error_code": ERROR_INELIGIBLE_RUN, "run_id": run_id}
        # A prior claim timestamp on an INTERRUPTED run is expected after
        # recover_missed; reclaim is allowed only when no-catch-up and
        # uncertainty checks pass. Any other status with claimed_at is not
        # claimable.
        if record.get("claimed_at") and record.get("status") != STATUS_INTERRUPTED:
            return {"claimed": False, "error_code": ERROR_ALREADY_CLAIMED, "run_id": run_id, "run": _copy(record)}
        if record.get("uncertain") is True or str(record.get("status")).upper() == "UNCERTAIN":
            return {"claimed": False, "error_code": ERROR_UNCERTAIN_RUN, "run_id": run_id}
        if run_id in uncertain_runs:
            return {"claimed": False, "error_code": ERROR_UNCERTAIN_RUN, "run_id": run_id}
        if record.get("finished_at"):
            return {"claimed": False, "error_code": ERROR_INELIGIBLE_RUN, "run_id": run_id}
        result = record.get("result")
        if isinstance(result, dict):
            result_status = str(result.get("status") or result.get("error_code") or "").upper()
            if result_status in _UNCERTAIN_RESULT_STATUSES:
                return {"claimed": False, "error_code": ERROR_UNCERTAIN_RUN, "run_id": run_id}

        # Active workflow + uncertain publication overlap prevention.
        active_id = state.get("active_run_id")
        if active_id:
            return {"claimed": False, "error_code": ERROR_OVERLAP, "run_id": run_id, "active_run_id": active_id, "run": _copy(record)}
        for other in state["runs"].values():
            if other is record:
                continue
            other_status = str(other.get("status") or "").upper()
            if other_status in (STATUS_CLAIMED, "UNCERTAIN", "UNRESOLVED", "UNRESOLVED_SUBMISSION", "PUBLISH_RESULT_UNCERTAIN", "UNCERTAIN_PUBLICATION", "UNRESOLVED_PUBLICATION") and not other.get("finished_at"):
                return {"claimed": False, "error_code": ERROR_OVERLAP, "run_id": run_id, "active_run_id": other.get("run_id"), "run": _copy(record)}
            if other.get("uncertain") is True and not other.get("finished_at"):
                return {"claimed": False, "error_code": ERROR_UNRESOLVED_PUBLICATION, "run_id": run_id, "active_run_id": other.get("run_id")}

        # Recovered INTERRUPTED runs are not a catch-up waiver; publication
        # uncertainty still blocks. No-catch-up above has already been checked.
        if record.get("status") == STATUS_INTERRUPTED and record.get("uncertain") is True:
            return {"claimed": False, "error_code": ERROR_UNCERTAIN_RUN, "run_id": run_id}

        # Cooldown re-read from durable finished records, not caller claims.
        if min_cycle:
            durable_last = None
            for other in state["runs"].values():
                if other.get("finished_at"):
                    try:
                        finished = _parse_authorization_instant(other.get("finished_at"))
                    except (ValueError, TypeError):
                        return {"claimed": False, "error_code": ERROR_UNCERTAIN_RUN, "run_id": run_id}
                    if durable_last is None or finished > durable_last:
                        durable_last = finished
            if durable_last is not None and instant < durable_last + timedelta(seconds=min_cycle):
                return {"claimed": False, "error_code": ERROR_CYCLE_COOLDOWN, "run_id": run_id}

        if authorization_required and not consume_claim_authorization(
            claim_authorization
        ):
            return {
                "claimed": False,
                "error_code": ERROR_CLAIM_AUTHORIZATION,
                "run_id": run_id,
            }

        claimed_at = instant.isoformat()
        record["status"] = STATUS_CLAIMED
        record["claimed_at"] = claimed_at
        record["claim_token"] = claim_token
        record.setdefault("history", []).append(
            {"event": "RECLAIMED_AFTER_INTERRUPTION" if record.get("interrupted") else "CLAIMED", "at": claimed_at, "detail": run_id}
        )
        state["active_run_id"] = run_id
        state["updated_at"] = _utcnow().isoformat()
        _write_state(path, state)  # atomic + fsync; exceptions propagate
        return {"claimed": True, "idempotent": False, "error_code": None, "run_id": run_id, "claimed_at": claimed_at, "active_run_id": run_id, "run": _copy(record)}


def record_run(run_id, *, started_at=None, finished_at=None, result=None,
               state_path=None, env=None):
    """Persist actual start/completion timestamps and the workflow result."""
    path = _resolve_state_path(state_path, env)
    with _state_lock(path):
        state = _load_state(path)
        record = state["runs"].get(run_id)
        if record is None:
            raise SchedulerError(ERROR_UNKNOWN_RUN + ": " + str(run_id))

        if started_at is not None:
            record["started_at"] = _coerce_instant(started_at)
        if finished_at is not None:
            record["finished_at"] = _coerce_instant(finished_at)

        status = record["status"]
        terminal_proof = False
        uncertain_outcome = False
        unknown_outcome = False
        if isinstance(result, dict):
            explicit = str(result.get("status", "")).strip().upper()
            if explicit in {
                "SKIPPED",
                "NO_ELIGIBLE_CANDIDATE",
                "NO_ELIGIBLE_TOPIC",
            }:
                status = STATUS_SKIPPED
                terminal_proof = True
            elif explicit in {"FAILED", "ERROR"}:
                status = STATUS_FAILED
                terminal_proof = True
            elif explicit in {"COMPLETED", "ELIGIBLE", "PUBLISHED"}:
                status = STATUS_COMPLETED
                terminal_proof = True
            elif explicit == STATUS_INTERRUPTED:
                status = STATUS_INTERRUPTED
            elif explicit in _UNCERTAIN_RESULT_STATUSES:
                status = STATUS_UNCERTAIN
                uncertain_outcome = True
            elif result.get("eligible") is False:
                status = STATUS_SKIPPED
                terminal_proof = True
            else:
                # A missing or unrecognized status is not completion proof.
                # Preserve the result for reconciliation and keep ownership.
                status = STATUS_UNCERTAIN
                uncertain_outcome = True
                unknown_outcome = True
        elif result is None:
            if record["status"] in FINAL_STATUSES:
                status = record["status"]
                terminal_proof = True
            else:
                status = STATUS_UNCERTAIN
                uncertain_outcome = True
                unknown_outcome = True
        else:
            status = STATUS_UNCERTAIN
            uncertain_outcome = True
            unknown_outcome = True

        record["status"] = status
        if uncertain_outcome:
            record["uncertain"] = True
            if unknown_outcome:
                record["error_code"] = ERROR_UNKNOWN_RESULT
        else:
            record.pop("uncertain", None)
            record.pop("error_code", None)
        record["result"] = _copy(result)
        record.setdefault("history", []).append(
            {
                "event": "RECORDED",
                "at": _utcnow().isoformat(),
                "detail": {
                    "status": status,
                    "started_at": record["started_at"],
                    "finished_at": record["finished_at"],
                    "terminal_proof": terminal_proof,
                    "error_code": record.get("error_code"),
                },
            }
        )
        # Active ownership is released only for an explicitly proven terminal
        # outcome. Unknown, uncertain and interrupted results retain ownership
        # so another run cannot overlap an unresolved cycle.
        if (
            terminal_proof
            and record["finished_at"]
            and state.get("active_run_id") == run_id
        ):
            state["active_run_id"] = None
        state["updated_at"] = _utcnow().isoformat()
        _write_state(path, state)
        return _copy(record)


def recover_missed(now=None, state_path=None, env=None):
    """Recover missed triggers and interrupted claims after a restart.

    Returns a list of recovery records. Repeated calls with the same state
    are idempotent. Nothing is claimed or executed here.
    """
    config = _config(env)
    path = Path(state_path) if state_path is not None else config["state_path"]
    tz = _tzinfo_for(config["timezone"])
    instant = _coerce_now(now, tz)
    grace = timedelta(minutes=config["grace_minutes"])
    with _state_lock(path):
        state = _load_state(path)
        sessions = _sessions_for_state(state, config)
        if sessions:
            session_changed = _ensure_session_days(
                state, instant, sessions, automation_policy.MAX_POSTS_PER_DAY,
                day=instant.astimezone(tz).date(),
            )
        else:
            session_changed = False
            _plan_into_state(state, instant.astimezone(tz).date(), config)
        recovered = []
        changed = False
        for run in state["runs"].values():
            run_id = run["run_id"]
            active = state.get("active_run_id") == run_id
            if (
                active
                and run["status"] == STATUS_CLAIMED
                and not run.get("finished_at")
                and run.get("claimed_at")
                and instant - datetime.fromisoformat(run["claimed_at"]) >= grace
            ):
                run["status"] = STATUS_INTERRUPTED
                run["interrupted"] = True
                run["recovery_count"] += 1
                run.setdefault("history", []).append(
                    {
                        "event": "INTERRUPTED_RECOVERY",
                        "at": instant.isoformat(),
                        "detail": "claim had no recorded completion",
                    }
                )
                state["active_run_id"] = None
                recovered.append(
                    {
                        "run_id": run_id,
                        "scheduled_at": run["scheduled_at"],
                        "reason_code": "INTERRUPTED_RECOVERY",
                        "recovery_count": run["recovery_count"],
                    }
                )
                changed = True
            elif (
                run["status"] == STATUS_PLANNED
                and not run.get("missed")
                and instant - datetime.fromisoformat(run["scheduled_at"]) >= grace
            ):
                run["missed"] = True
                run["recovery_count"] += 1
                run.setdefault("history", []).append(
                    {
                        "event": "MISSED_TRIGGER_RECOVERED",
                        "at": instant.isoformat(),
                        "detail": "trigger elapsed before scheduler observed it",
                    }
                )
                recovered.append(
                    {
                        "run_id": run_id,
                        "scheduled_at": run["scheduled_at"],
                        "reason_code": "MISSED_TRIGGER",
                        "recovery_count": run["recovery_count"],
                    }
                )
                changed = True
        if changed or session_changed:
            state["updated_at"] = _utcnow().isoformat()
            _write_state(path, state)
        return recovered


def should_publish(result, *, env=None):
    """Fail-closed publish authorization check; never forces eligibility.

    Requires an explicit ``eligible: True`` and candidate id from the
    pipeline result AND a positively authorized live configuration from the
    shared ``dry_run_guard``. The two-post target is a planning target only
    and is deliberately ignored here. The durable one-post live limit and
    per-candidate gates remain downstream responsibilities of the publisher.
    """
    if not isinstance(result, dict) or not result:
        return False
    if result.get("eligible") is not True:
        return False
    status = str(result.get("status", "")).strip().upper()
    if status in {
        "SKIPPED",
        "NO_ELIGIBLE_CANDIDATE",
        "INELIGIBLE",
        "FAILED",
        "ERROR",
        "INTERRUPTED",
    }:
        return False
    candidate_id = result.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        return False
    try:
        return dry_run_guard.is_publishing_enabled(environ=env)
    except dry_run_guard.PublishingSafetyError:
        return False
