"""Single-instance Termux supervisor for the authorized three-session scheduler.

The supervisor is a durable, long-running watchdog. It never publishes by
itself: each eligible trigger is prepared by a bounded Android device gate and
then handed to the authoritative ``production_orchestrator.run_scheduled_cycle``,
which re-checks every production gate before any device action.

Safety properties:
- one process at a time, enforced with a non-blocking ``flock``;
- no trigger older than the current startup is ever executed (no catch-up
  burst after a restart or reboot);
- a startup grace delay plus a minimum interval between cycles;
- one wake/UI workflow at a time;
- readiness failures never consume publication quota and are deferred with
  bounded retry counts;
- a cycle with an uncertain publish/share result is never automatically retried;
- live-publishing authorization is scoped to one cycle and explicitly cleared
  for every later cycle, even when the cycle fails;
- graceful SIGTERM/SIGINT shutdown that waits for an in-flight cycle to finish;
- heartbeat/report payloads are whitelisted, so credentials are never written.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import automation_policy
from publishing import records_store


BASE_DIR = automation_policy.BASE_DIR

SCHEMA_VERSION = 1
DEFAULT_POLL_INTERVAL_SECONDS = 60
DEFAULT_STARTUP_GRACE_SECONDS = 120
DEFAULT_MIN_CYCLE_INTERVAL_SECONDS = 300
DEFAULT_DEVICE_RETRY_DELAY_SECONDS = 300
MAX_DEVICE_RETRY_DELAY_SECONDS = 900
DEFAULT_MAX_DEVICE_DEFERRALS = 2
MIN_CLI_POLL_INTERVAL_SECONDS = 30
STOP_WAIT_SECONDS = 15
LIVE_PUBLISHING_AUTHORIZED_ENV = "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"
_LIVE_PUBLISHING_AUTHORIZED_VALUE = "1"

DEFAULT_HEARTBEAT_PATH = (
    BASE_DIR / "output" / "analysis" / "supervisor_heartbeat.json"
)
DEFAULT_LOCK_PATH = BASE_DIR / "output" / "analysis" / "supervisor.lock"
DEFAULT_REPORT_PATH = (
    BASE_DIR / "output" / "analysis" / "supervisor_report.json"
)

STATUS_RUNNING = "RUNNING"
STATUS_SHUTTING_DOWN = "SHUTTING_DOWN"
STATUS_STOPPED = "STOPPED"

ERROR_ALREADY_RUNNING = "ALREADY_RUNNING"
ERROR_NOT_STARTED = "NOT_STARTED"
ERROR_WORKFLOW_ACTIVE = "WORKFLOW_ACTIVE"

# Only these keys from a cycle result are ever persisted or reported.
_SAFE_RESULT_KEYS = (
    "status", "error_code", "claimed", "run_id", "error_class",
    "reason_code", "publish_stage", "stage", "candidate_id",
)
_SENSITIVE_ENV_NAME_PARTS = (
    "api_key", "apikey", "api_token", "access_token", "auth_token",
    "secret", "password", "passwd", "cookie", "credential",
)
_MAX_SAFE_NESTING_DEPTH = 3
_MAX_SAFE_TEXT_LENGTH = 256
_MAX_SAFE_LIST_ITEMS = 50
_LIVE_MARKER_PATTERN = re.compile(
    re.escape(LIVE_PUBLISHING_AUTHORIZED_ENV) + r"(?:\s*=\s*1)?"
)
_CLAIM_CAPABILITY_PATTERN = re.compile(
    r"ClaimAuthorization(?:\s*\([^)]*\))?"
)


def _redact_control_material(value):
    """Remove live-marker and claim-capability material from safe text."""
    text = str(value)
    text = _LIVE_MARKER_PATTERN.sub("[REDACTED]", text)
    return _CLAIM_CAPABILITY_PATTERN.sub("[REDACTED]", text)


def _sensitive_environment_values(environ):
    """Collect credential-like values for exact-value redaction."""
    values = []
    for key, value in (environ or {}).items():
        name = str(key).lower()
        if not any(part in name for part in _SENSITIVE_ENV_NAME_PARTS):
            continue
        text = str(value or "")
        if len(text) >= 4:
            values.append(text)
    # Replace longer values first so a token containing a shorter token is
    # fully redacted rather than partially rewritten.
    return sorted(set(values), key=len, reverse=True)


def _redact_text(value, secret_values):
    text = str(value)
    if len(text) > _MAX_SAFE_TEXT_LENGTH:
        text = text[:_MAX_SAFE_TEXT_LENGTH] + "[TRUNCATED]"
    text = _redact_control_material(text)
    for secret in secret_values:
        if secret and secret in text:
            text = text.replace(secret, "[REDACTED]")
    return text


def _safe_cycle_result(cycle_result, environ, *, depth=0):
    """Return a bounded, secret-free projection of a cycle result."""
    if not isinstance(cycle_result, dict):
        return {}
    secret_values = _sensitive_environment_values(environ)
    safe = {}
    for key in _SAFE_RESULT_KEYS:
        if key not in cycle_result:
            continue
        value = cycle_result.get(key)
        if isinstance(value, bool) or isinstance(value, int):
            safe[key] = value
        elif value is not None and not isinstance(value, (dict, list, tuple)):
            safe[key] = _redact_text(value, secret_values)
    if depth < _MAX_SAFE_NESTING_DEPTH:
        nested = cycle_result.get("result")
        if isinstance(nested, dict):
            safe["result"] = _safe_cycle_result(
                nested, environ, depth=depth + 1
            )
        gates = cycle_result.get("gates")
        if isinstance(gates, list):
            projected = []
            for gate in gates[:_MAX_SAFE_LIST_ITEMS]:
                if not isinstance(gate, dict):
                    continue
                projected.append({
                    key: _redact_text(gate.get(key), secret_values)
                    for key in ("gate", "status", "error_code")
                    if gate.get(key) is not None
                })
            if projected:
                safe["gates"] = projected
    return safe
_UNCERTAIN_ERROR_CODES = {
    "UNCERTAIN",
    "UNCERTAIN_RESULT",
    "UNRESOLVED_SUBMISSION",
    "PUBLISH_UNCERTAIN",
    "SHARE_UNCERTAIN",
}

_HEARTBEAT_KEYS = (
    "schema_version", "instance_id", "pid", "boot_id", "status",
    "started_at", "startup_at", "last_heartbeat_at", "last_poll_at",
    "last_cycle_at", "last_run_id", "last_would_execute",
    "cycles_executed", "last_cycle_result", "poll_interval_seconds",
    "startup_grace_seconds", "min_cycle_interval_seconds",
    "probe_only", "probe_device", "recovered_from", "stopped_at",
    "last_wake_attempt", "last_readiness", "device_deferrals",
    "uncertain_runs", "workflow_active", "remote_production",
)


def _utcnow():
    return datetime.now(timezone.utc)


def _iso(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _parse(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value))


def _boot_id():
    """Stable per-boot identifier; falls back on platforms without procfs."""
    path = Path("/proc/sys/kernel/random/boot_id")
    try:
        value = path.read_text(encoding="utf-8").strip()
        return value or "unknown"
    except OSError:
        return "unknown"


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True


def _pid_is_supervisor(pid):
    """Avoid signalling a recycled PID from a stale heartbeat."""
    if not _pid_alive(pid):
        return False
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except OSError:
        return False
    return b"supervisor.py" in command


def _safe_mapping(value):
    return value if isinstance(value, dict) else {}


def _safe_readiness(report):
    """Whitelist readiness details before they reach durable heartbeat state."""
    source = _safe_mapping(report)

    def safe_value(value):
        if isinstance(value, str):
            return _redact_control_material(value)
        return value

    checks = {}
    for name in (
        "shizuku", "display", "network", "autox", "mbs_package",
        "foreground", "identity",
    ):
        payload = _safe_mapping(source.get("checks", {})).get(name)
        if not isinstance(payload, dict):
            continue
        allowed = (
            "ok", "status", "error_code", "installed", "launchable",
            "accessibility_enabled", "service_bound", "fingerprint",
            "activity", "wakefulness", "screen_state",
        )
        checks[name] = {
            key: safe_value(payload.get(key))
            for key in allowed if key in payload
        }
    actions = {}
    for name in ("mbs_launch", "timeout_recovery", "display_session"):
        payload = _safe_mapping(source.get("actions", {})).get(name)
        if isinstance(payload, dict):
            actions[name] = {
                key: safe_value(payload.get(key))
                for key in ("ok", "launched", "restored", "changed", "reason")
                if key in payload
            }
    return {
        "ok": bool(source.get("ok")),
        "status": safe_value(source.get("status")),
        "error_code": safe_value(source.get("error_code")),
        "checked_at": safe_value(source.get("checked_at")),
        "checks": checks,
        "actions": actions,
    }


class Supervisor:
    """Long-running, single-instance scheduler watchdog."""

    def __init__(
        self,
        *,
        env=None,
        cycle_fn=None,
        scheduler=None,
        state_path=None,
        heartbeat_path=None,
        lock_path=None,
        poll_interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS,
        startup_grace_seconds=DEFAULT_STARTUP_GRACE_SECONDS,
        min_cycle_interval_seconds=DEFAULT_MIN_CYCLE_INTERVAL_SECONDS,
        probe_only=False,
        probe_device=False,
        device_gate=None,
        device_retry_delay_seconds=DEFAULT_DEVICE_RETRY_DELAY_SECONDS,
        max_device_deferrals=DEFAULT_MAX_DEVICE_DEFERRALS,
        boot_id=None,
        now_fn=None,
        remote_coordinator=None,
    ):
        self.env = dict(env or {})
        # The live marker is a one-cycle capability, not ambient configuration.
        # Remove it from the reusable environment immediately and keep only the
        # exact literal value in memory until the next real cycle consumes it.
        raw_live_authorization = self.env.pop(
            LIVE_PUBLISHING_AUTHORIZED_ENV, None
        )
        self._pending_live_authorization = (
            _LIVE_PUBLISHING_AUTHORIZED_VALUE
            if raw_live_authorization == _LIVE_PUBLISHING_AUTHORIZED_VALUE
            else None
        )
        self.scheduler = scheduler
        if self.scheduler is None:
            import automation_scheduler as _scheduler

            self.scheduler = _scheduler
        self.cycle_fn = cycle_fn
        self.state_path = Path(state_path) if state_path is not None else None
        self.heartbeat_path = Path(heartbeat_path or DEFAULT_HEARTBEAT_PATH)
        self.lock_path = Path(lock_path or DEFAULT_LOCK_PATH)
        self.poll_interval_seconds = int(poll_interval_seconds)
        self.startup_grace_seconds = int(startup_grace_seconds)
        self.min_cycle_interval_seconds = int(min_cycle_interval_seconds)
        self.probe_only = bool(probe_only)
        self.probe_device = bool(probe_device) or self.probe_only and bool(probe_device)
        self.device_gate = device_gate
        self.device_retry_delay_seconds = max(
            1, int(device_retry_delay_seconds)
        )
        self.max_device_deferrals = max(1, int(max_device_deferrals))
        self.boot_id = boot_id if boot_id is not None else _boot_id()
        self._now_fn = now_fn or _utcnow
        self._lock_handle = None
        self._heartbeat = None
        self._stop_event = threading.Event()
        self._workflow_lock = threading.Lock()
        self.remote_coordinator = remote_coordinator

    # ------------------------------------------------------------------
    # Durable heartbeat and single-instance ownership
    # ------------------------------------------------------------------
    def _now(self):
        return self._now_fn()

    def _fresh_heartbeat(self, instant):
        return {
            "schema_version": SCHEMA_VERSION,
            "instance_id": uuid.uuid4().hex,
            "pid": os.getpid(),
            "boot_id": self.boot_id,
            "status": STATUS_RUNNING,
            "started_at": _iso(instant),
            "startup_at": _iso(instant),
            "last_heartbeat_at": _iso(instant),
            "last_poll_at": None,
            "last_cycle_at": None,
            "last_run_id": None,
            "last_would_execute": None,
            "cycles_executed": 0,
            "last_cycle_result": None,
            "poll_interval_seconds": self.poll_interval_seconds,
            "startup_grace_seconds": self.startup_grace_seconds,
            "min_cycle_interval_seconds": self.min_cycle_interval_seconds,
            "probe_only": self.probe_only,
            "probe_device": self.probe_device,
            "recovered_from": None,
            "stopped_at": None,
            "last_wake_attempt": None,
            "last_readiness": None,
            "device_deferrals": {},
            "uncertain_runs": [],
            "workflow_active": False,
            "remote_production": None,
        }

    def _load_prior_heartbeat(self):
        try:
            value = json.loads(self.heartbeat_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    def _write_heartbeat(self, status=None, **changes):
        if self._heartbeat is None:
            return
        if status is not None:
            self._heartbeat["status"] = status
        self._heartbeat.update(changes)
        self._heartbeat["last_heartbeat_at"] = _iso(self._now())
        for key in ("device_deferrals", "uncertain_runs"):
            if key not in self._heartbeat or not isinstance(
                self._heartbeat[key], (dict, list)
            ):
                self._heartbeat[key] = {} if key == "device_deferrals" else []
        records_store.ensure_private_directory(self.heartbeat_path.parent)
        records_store.atomic_durable_write_json(
            self.heartbeat_path, self._heartbeat
        )

    def _acquire_instance_lock(self):
        records_store.ensure_private_directory(self.lock_path.parent)
        handle = records_store.open_private_lock_file(self.lock_path)
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return False
        self._lock_handle = handle
        return True

    def _release_instance_lock(self):
        if self._lock_handle is None:
            return
        try:
            fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._lock_handle.close()
            self._lock_handle = None

    def _scheduler_kwargs(self):
        kwargs = {"env": self.env}
        if self.state_path is not None:
            kwargs["state_path"] = self.state_path
        return kwargs

    def _cycle_environment(self):
        """Return an environment for exactly one scheduled cycle.

        The marker key is always overridden explicitly. The first authorized
        cycle receives the literal ``1``; later cycles receive an empty value
        so an ambient process-environment marker cannot re-authorize them when
        the orchestrator merges its effective environment.
        """
        cycle_env = dict(self.env)
        cycle_env[LIVE_PUBLISHING_AUTHORIZED_ENV] = (
            _LIVE_PUBLISHING_AUTHORIZED_VALUE
            if self._pending_live_authorization == _LIVE_PUBLISHING_AUTHORIZED_VALUE
            else ""
        )
        return cycle_env

    def _consume_live_authorization(self):
        """Clear the one-cycle live marker after the cycle attempt."""
        self._pending_live_authorization = None
        self.env.pop(LIVE_PUBLISHING_AUTHORIZED_ENV, None)

    def _consume_claim_authorization(self, authorization):
        """Consume an issued in-process claim capability, if present."""
        if authorization is None:
            return
        consumer = getattr(self.scheduler, "consume_claim_authorization", None)
        if consumer is None:
            import automation_scheduler as _scheduler

            consumer = _scheduler.consume_claim_authorization
        try:
            consumer(authorization)
        except Exception:
            # Capability cleanup is best-effort here; the scheduler's claim
            # path consumes it atomically as well. It is never persisted.
            pass

    def _safe_identifier(self, value):
        if value is None:
            return None
        return _redact_text(value, _sensitive_environment_values(self.env))

    def _recovery_reason(self, prior, instant):
        if str(prior.get("boot_id")) != str(self.boot_id):
            return "BOOT_ID_CHANGED"
        if not _pid_alive(prior.get("pid")):
            return "PROCESS_EXIT"
        try:
            age = instant - _parse(prior.get("last_heartbeat_at"))
        except (ValueError, TypeError, KeyError):
            return "STALE_HEARTBEAT"
        if age > timedelta(seconds=max(300, self.poll_interval_seconds * 5)):
            return "STALE_HEARTBEAT"
        return "STALE_HEARTBEAT"

    def _ensure_device_gate(self):
        if self.device_gate is None:
            from android.device_readiness import DeviceReadinessGate

            self.device_gate = DeviceReadinessGate()
        return self.device_gate

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self, now=None):
        """Acquire single-instance ownership and write a fresh heartbeat."""
        instant = _parse(now) if now is not None else self._now()
        if not self._acquire_instance_lock():
            return {
                "started": False,
                "error_code": ERROR_ALREADY_RUNNING,
                "heartbeat": self._load_prior_heartbeat() or {},
            }
        prior = self._load_prior_heartbeat()
        self._heartbeat = self._fresh_heartbeat(instant)
        if prior and prior.get("status") == STATUS_RUNNING:
            reason = self._recovery_reason(prior, instant)
            self._heartbeat["recovered_from"] = {
                "instance_id": self._safe_identifier(prior.get("instance_id")),
                "pid": prior.get("pid"),
                "boot_id": self._safe_identifier(prior.get("boot_id")),
                "last_heartbeat_at": self._safe_identifier(
                    prior.get("last_heartbeat_at")
                ),
                "reason": self._safe_identifier(reason),
            }
            # Recover stale claims/missed triggers through the authoritative
            # scheduler API. Nothing is claimed or published here.
            self.scheduler.recover_missed(
                now=_iso(instant), **self._scheduler_kwargs()
            )
        try:
            recovery = self._ensure_device_gate().restore_orphaned_timeout()
            recovery_summary = _safe_mapping(recovery)
            self._heartbeat["last_wake_attempt"] = {
                "at": _iso(instant),
                "status": "TIMEOUT_RECOVERY_CHECKED",
                "run_id": None,
                "recovery": {
                    key: self._safe_identifier(recovery_summary.get(key))
                    for key in ("restored", "reason", "status", "error_code")
                    if recovery_summary.get(key) is not None
                },
            }
        except Exception:
            # A recovery check must never prevent safe startup; readiness will
            # fail closed if the device is still not usable.
            pass
        self._write_heartbeat(STATUS_RUNNING)
        return {
            "started": True,
            "error_code": None,
            "heartbeat": self.report(),
        }

    def _deferral_reason(self, run_id, instant):
        safe_run_id = self._safe_identifier(run_id)
        entry = _safe_mapping(self._heartbeat["device_deferrals"]).get(safe_run_id)
        if not isinstance(entry, dict):
            return None
        if entry.get("exhausted"):
            return "DEVICE_BLOCKED"
        try:
            if instant < _parse(entry.get("next_eligible_at")):
                return "DEVICE_DEFERRED"
        except (ValueError, TypeError):
            return "DEVICE_DEFERRED"
        return None

    def _record_deferral(self, run_id, instant, error_code):
        deferrals = self._heartbeat["device_deferrals"]
        entry = _safe_mapping(deferrals.get(run_id))
        attempts = int(entry.get("attempts") or 0) + 1
        delay = min(
            self.device_retry_delay_seconds * attempts,
            MAX_DEVICE_RETRY_DELAY_SECONDS,
        )
        deferrals[self._safe_identifier(run_id)] = {
            "attempts": attempts,
            "last_error_code": self._safe_identifier(error_code),
            "last_failed_at": _iso(instant),
            "next_eligible_at": _iso(
                instant + timedelta(seconds=delay)
            ),
            "exhausted": attempts >= self.max_device_deferrals,
        }

    def _uncertain(self, safe_result):
        status = str(safe_result.get("status") or "").upper()
        error = str(safe_result.get("error_code") or "").upper()
        return (
            "UNCERTAIN" in status
            or "UNRESOLVED" in status
            or error in _UNCERTAIN_ERROR_CODES
        )

    def _poll_remote_production(self):
        """Run bounded remote work inside this supervisor, never a second scheduler."""
        if self.env.get("REMOTE_VIDEO_ENABLED") != "1":
            return None
        if self.probe_only:
            return {"status": "SKIPPED_PROBE_ONLY"}
        try:
            if self.remote_coordinator is None:
                from video.remote.coordinator import RemoteProductionCoordinator
                self.remote_coordinator = RemoteProductionCoordinator.from_environ(self.env)
            result = self.remote_coordinator.poll()
            return {
                "status": "OK",
                "submissions": [
                    {"job_id": item.get("job_id"), "state": item.get("state")}
                    for item in result.get("submissions", [])
                ],
                "jobs": [
                    {"job_id": item.get("job_id"), "state": item.get("state")}
                    for item in result.get("jobs", [])
                ][:50],
                "downloads": [
                    {"job_id": item.get("job_id"), "candidate_id": item.get("candidate_id"),
                     "status": item.get("status")}
                    for item in result.get("downloads", [])
                ],
            }
        except Exception as error:
            return {"status": "ERROR", "error_code": type(error).__name__}

    def poll(self, now=None):
        """Poll once. Prepare and execute at most one post-startup trigger."""
        if self._heartbeat is None or self._heartbeat.get("status") != STATUS_RUNNING:
            return {"status": ERROR_NOT_STARTED}
        instant = _parse(now) if now is not None else self._now()
        self._heartbeat["last_poll_at"] = _iso(instant)
        remote_result = self._poll_remote_production()
        if remote_result is not None:
            self._heartbeat["remote_production"] = remote_result

        startup_at = _parse(self._heartbeat["startup_at"])
        if instant - startup_at < timedelta(seconds=self.startup_grace_seconds):
            self._write_heartbeat(STATUS_RUNNING)
            return {"status": "STARTUP_GRACE"}

        last_cycle_at = self._heartbeat.get("last_cycle_at")
        if last_cycle_at and instant - _parse(last_cycle_at) < timedelta(
            seconds=self.min_cycle_interval_seconds
        ):
            self._write_heartbeat(STATUS_RUNNING)
            return {"status": "CYCLE_COOLDOWN"}

        due = self.scheduler.next_due_runs(
            now=_iso(instant), **self._scheduler_kwargs()
        )
        eligible = []
        deferred = False
        for run in due or []:
            try:
                scheduled = _parse(run.get("scheduled_at"))
            except (ValueError, TypeError, KeyError):
                continue
            # Never execute a trigger that was already due before this
            # supervisor instance started. This prevents catch-up bursts.
            if not (startup_at < scheduled <= instant):
                continue
            run_id = run.get("run_id")
            if self._safe_identifier(run_id) in self._heartbeat["uncertain_runs"]:
                continue
            reason = self._deferral_reason(run_id, instant)
            if reason is not None:
                deferred = True
                continue
            eligible.append(run)
        if not eligible:
            self._write_heartbeat(STATUS_RUNNING)
            return {
                "status": "DEVICE_DEFERRED" if deferred else "NO_ELIGIBLE_RUN"
            }

        run = eligible[0]
        run_id = run.get("run_id")
        if self.probe_only and not self.probe_device:
            self._heartbeat["last_would_execute"] = self._safe_identifier(run_id)
            self._write_heartbeat(STATUS_RUNNING)
            return {
                "status": "WOULD_EXECUTE",
                "run_id": self._safe_identifier(run_id),
                "would_execute": run_id,
            }

        if not self._workflow_lock.acquire(blocking=False):
            self._write_heartbeat(STATUS_RUNNING)
            return {"status": ERROR_WORKFLOW_ACTIVE, "run_id": run_id}

        result = {"status": ERROR_NOT_STARTED}
        gate = None
        claim_authorization = None
        cycle_invoked = False
        try:
            self._heartbeat["workflow_active"] = True
            self._heartbeat["last_wake_attempt"] = {
                "at": _iso(instant),
                "status": "PREPARING",
                "run_id": self._safe_identifier(run_id),
                "error_code": None,
            }
            self._write_heartbeat(STATUS_RUNNING)

            gate = self._ensure_device_gate()
            readiness = gate.prepare(run_id=run_id, probe_device=True)
            safe_readiness = _safe_readiness(readiness)
            self._heartbeat["last_readiness"] = safe_readiness
            self._heartbeat["last_wake_attempt"] = {
                "at": _iso(instant),
                "status": (
                    "WAKE_AND_READY"
                    if safe_readiness.get("ok") else "WAKE_BLOCKED"
                ),
                "run_id": self._safe_identifier(run_id),
                "error_code": safe_readiness.get("error_code"),
            }
            if not safe_readiness.get("ok"):
                self._record_deferral(
                    run_id, instant,
                    safe_readiness.get("error_code") or "DEVICE_NOT_READY",
                )
                self._write_heartbeat(STATUS_RUNNING)
                return {
                    "status": "DEVICE_DEFERRED",
                    "run_id": self._safe_identifier(run_id),
                    "error_code": safe_readiness.get("error_code"),
                }

            if self.probe_only:
                self._heartbeat["last_would_execute"] = self._safe_identifier(run_id)
                result = {
                    "status": "WOULD_EXECUTE",
                    "run_id": self._safe_identifier(run_id),
                    "would_execute": run_id,
                }
                self._write_heartbeat(STATUS_RUNNING)
                return result

            if self.cycle_fn is None:
                import production_orchestrator as _orchestrator

                self.cycle_fn = _orchestrator.run_scheduled_cycle

            scheduler_kwargs = self._scheduler_kwargs()
            state_path = scheduler_kwargs.get("state_path")
            if state_path is None:
                state_path = self.scheduler._resolve_state_path(None, self.env)
            claim_authorization = None
            try:
                issuer = getattr(self.scheduler, "issue_supervisor_claim_authorization", None)
                if issuer is None:
                    import automation_scheduler as _as
                    issuer = _as.issue_supervisor_claim_authorization
                claim_authorization = issuer(
                    supervisor_instance_id=self._heartbeat["instance_id"],
                    state_path=state_path,
                    run=run,
                    now=_iso(instant),
                    startup_at=self._heartbeat["startup_at"],
                    startup_grace_seconds=self.startup_grace_seconds,
                    min_cycle_interval_seconds=self.min_cycle_interval_seconds,
                    last_cycle_at=self._heartbeat.get("last_cycle_at"),
                    uncertain_runs=self._heartbeat.get("uncertain_runs", ()),
                    workflow_active=False,
                )
            except Exception as auth_error:
                self._heartbeat["last_cycle_result"] = {
                    "status": "BLOCKED",
                    "error_code": "CLAIM_AUTHORIZATION_REQUIRED",
                    "error_class": type(auth_error).__name__,
                }
                self._write_heartbeat(STATUS_RUNNING)
                return {
                    "status": "EXECUTED",
                    "run_id": self._safe_identifier(run_id),
                    "result": self._heartbeat["last_cycle_result"],
                }

            cycle_call = dict(
                day=run.get("day"),
                now=_iso(instant),
                env=self._cycle_environment(),
                run_id=run_id,
                claim_authorization=claim_authorization,
                cycle_kwargs={
                    "supervisor_instance": self._heartbeat["instance_id"]
                },
            )
            try:
                cycle_invoked = True
                cycle_result = self.cycle_fn(**cycle_call)
            except TypeError as error:
                # Never drop a supervisor-issued authorization at execution
                # time. An injected/legacy cycle_fn that cannot accept it must
                # be treated as blocked, not executed without claim authority.
                if "claim_authorization" not in str(error):
                    raise
                self._heartbeat["last_cycle_result"] = {
                    "status": "BLOCKED",
                    "error_code": "CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN",
                    "error_class": type(error).__name__,
                }
                self._write_heartbeat(STATUS_RUNNING)
                return {
                    "status": "EXECUTED",
                    "run_id": self._safe_identifier(run_id),
                    "result": self._heartbeat["last_cycle_result"],
                }
            safe = _safe_cycle_result(cycle_result, self.env)
            self._heartbeat["last_cycle_at"] = _iso(instant)
            self._heartbeat["last_run_id"] = self._safe_identifier(run_id)
            self._heartbeat["cycles_executed"] += 1
            self._heartbeat["last_cycle_result"] = safe
            if self._uncertain(safe):
                uncertain = self._heartbeat["uncertain_runs"]
                safe_run_id = self._safe_identifier(run_id)
                if safe_run_id not in uncertain:
                    uncertain.append(safe_run_id)
            result = {"status": "EXECUTED", "run_id": run_id, "result": safe}
            self._write_heartbeat(STATUS_RUNNING)
            return result
        except Exception:
            # Cycle failures are recorded by the authoritative orchestrator.
            # An exception here must not be silently converted to success.
            self._write_heartbeat(STATUS_RUNNING)
            raise
        finally:
            if gate is not None:
                try:
                    gate.restore()
                except Exception:
                    pass
            self._consume_claim_authorization(claim_authorization)
            if cycle_invoked:
                self._consume_live_authorization()
            self._heartbeat["workflow_active"] = False
            self._write_heartbeat(STATUS_RUNNING)
            self._workflow_lock.release()

    def request_stop(self):
        """Ask a running supervisor to shut down after the current cycle."""
        self._stop_event.set()

    def _sleep(self, stop_event, seconds):
        deadline = time.monotonic() + max(0, seconds)
        while not stop_event.is_set() and time.monotonic() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))

    def run_forever(self, stop_event=None, max_polls=None):
        """Run until asked to stop; always leaves a STOPPED heartbeat."""
        stop_event = stop_event or self._stop_event
        polls = 0
        try:
            while not stop_event.is_set():
                self.poll()
                polls += 1
                if max_polls is not None and polls >= max_polls:
                    break
                self._sleep(stop_event, self.poll_interval_seconds)
        finally:
            # An unexpected poll failure must not leave a stale RUNNING
            # heartbeat or retain the single-instance lock.
            self.shutdown()
        return self.report()

    def shutdown(self):
        """Finish cleanly and release the single-instance lock."""
        if self._heartbeat is None:
            return {}
        self._write_heartbeat(STATUS_SHUTTING_DOWN)
        self._write_heartbeat(STATUS_STOPPED, stopped_at=_iso(self._now()))
        self._release_instance_lock()
        return self.report()

    def report(self):
        """Whitelisted, secret-free runtime snapshot."""
        if self._heartbeat is None:
            return {"status": ERROR_NOT_STARTED}
        return {key: self._heartbeat.get(key) for key in _HEARTBEAT_KEYS}

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.shutdown()
        return False


# ----------------------------------------------------------------------
# Termux CLI
# ----------------------------------------------------------------------
def _build_parser():
    parser = argparse.ArgumentParser(
        description="Run the single-instance SocialAI Zero scheduler supervisor."
    )
    parser.add_argument("--heartbeat-path", default=str(DEFAULT_HEARTBEAT_PATH))
    parser.add_argument("--lock-path", default=str(DEFAULT_LOCK_PATH))
    parser.add_argument("--state-path", default=None)
    parser.add_argument("--report-path", default=str(DEFAULT_REPORT_PATH))
    parser.add_argument(
        "--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL_SECONDS,
        help="seconds between polls (minimum 30)",
    )
    parser.add_argument(
        "--startup-grace", type=int, default=DEFAULT_STARTUP_GRACE_SECONDS,
        help="seconds after startup before any trigger may execute",
    )
    parser.add_argument(
        "--min-cycle-interval", type=int,
        default=DEFAULT_MIN_CYCLE_INTERVAL_SECONDS,
        help="minimum seconds between consecutive cycles",
    )
    parser.add_argument(
        "--probe-only", action="store_true",
        help="poll and heartbeat without invoking any cycle (safe runtime check)",
    )
    parser.add_argument(
        "--probe-device", action="store_true",
        help="with --probe-only: perform safe wake/readiness checks, no cycle",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="force the existing PUBLISHING_DRY_RUN flag to 1",
    )
    parser.add_argument(
        "--once", action="store_true",
        help="start, poll once, shut down (diagnostic only)",
    )
    parser.add_argument("--status", action="store_true", help="print heartbeat")
    parser.add_argument(
        "--diagnostics", action="store_true",
        help="print safe device/scheduler diagnostics",
    )
    parser.add_argument(
        "--stop", action="store_true",
        help="gracefully stop the running supervisor",
    )
    return parser


def _write_report(path, report):
    report_path = Path(path)
    records_store.ensure_private_directory(report_path.parent)
    records_store.atomic_durable_write_json(report_path, report)


def _diagnostic_mode(args):
    if args.status:
        try:
            report = json.loads(
                Path(args.heartbeat_path).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            report = {"status": "NOT_RUNNING"}
    elif args.diagnostics:
        from android import device_diagnostics

        env = dict(os.environ)
        if args.state_path:
            env["SOCIALAI_SCHEDULE_STATE_PATH"] = args.state_path
        report = device_diagnostics.collect(
            heartbeat_path=Path(args.heartbeat_path),
            state_path=args.state_path,
            env=env,
        )
    else:
        try:
            heartbeat = json.loads(
                Path(args.heartbeat_path).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            heartbeat = {}
        pid = heartbeat.get("pid")
        can_stop = (
            heartbeat.get("status") == STATUS_RUNNING
            and _pid_is_supervisor(pid)
        )
        if not can_stop:
            report = {"status": "NOT_RUNNING", "pid": pid}
        else:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + STOP_WAIT_SECONDS
            while time.monotonic() < deadline:
                try:
                    current = json.loads(
                        Path(args.heartbeat_path).read_text(encoding="utf-8")
                    )
                except (OSError, ValueError):
                    current = {}
                if current.get("status") == STATUS_STOPPED:
                    break
                time.sleep(0.25)
            report = {"status": "STOP_REQUESTED", "pid": pid}
    _write_report(args.report_path, report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if args.status or args.diagnostics or args.stop:
        return _diagnostic_mode(args)
    if args.probe_device and not args.probe_only:
        raise SystemExit("--probe-device requires --probe-only")
    if args.poll_interval < MIN_CLI_POLL_INTERVAL_SECONDS:
        raise SystemExit(
            f"--poll-interval must be >= {MIN_CLI_POLL_INTERVAL_SECONDS}"
        )
    if args.startup_grace < 0 or args.min_cycle_interval < 0:
        raise SystemExit("grace and cycle intervals must be >= 0")

    env = dict(os.environ)
    # Remote-video enablement flags may live only in the private secrets
    # file; the poll gate reads env while the coordinator falls back to
    # secrets itself. Fill gaps from secrets, never override ambient env.
    try:
        import secrets_loader

        for _name in ("REMOTE_VIDEO_ENABLED", "VIDEO_REMOTE_BACKEND"):
            if not env.get(_name):
                _value = secrets_loader.get_secret(_name)
                if _value:
                    env[_name] = _value
    except Exception:
        pass
    if args.dry_run:
        # Reuse the existing flags; never invent a new authorization switch.
        env["PUBLISHING_ENABLED"] = "1"
        env["PUBLISHING_DRY_RUN"] = "1"
    if args.state_path:
        env["SOCIALAI_SCHEDULE_STATE_PATH"] = args.state_path

    sv = Supervisor(
        env=env,
        state_path=args.state_path,
        heartbeat_path=Path(args.heartbeat_path),
        lock_path=Path(args.lock_path),
        poll_interval_seconds=args.poll_interval,
        startup_grace_seconds=args.startup_grace,
        min_cycle_interval_seconds=args.min_cycle_interval,
        probe_only=args.probe_only,
        probe_device=args.probe_device,
    )
    started = sv.start()
    if not started["started"]:
        report = dict(started)
        report["status"] = "ALREADY_RUNNING"
    elif args.once:
        sv.poll()
        report = sv.shutdown()
    else:
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, lambda _signum, _frame: sv.request_stop())
        report = sv.run_forever()

    _write_report(args.report_path, report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report.get("status") != ERROR_NOT_STARTED else 1


if __name__ == "__main__":
    raise SystemExit(main())
