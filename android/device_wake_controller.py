"""Bounded hybrid Android display wake controller.

This module is the only place allowed to wake the display for the supervisor.
It restores the previous working split of responsibilities:

* Shizuku/rish performs privileged device operations (probe, ``dumpsys`` power
  state, wake keyevent, keyguard dismissal and screen-off timeout writes);
* the bounded AutoX accessibility agent independently verifies device state,
  keyguard security and accessibility availability.

Both transports are required. If either is unavailable the controller fails
closed. It never starts, configures or grants Shizuku, never uses root, and
never automates a permission dialog.

Safety rules are unchanged from the previous transport:

* the display is woken only when verification says it is not already on;
* no sleep/power-toggle key event is ever emitted;
* the keyguard is inspected before any dismissal;
* a provably non-secure keyguard may be dismissed with one bounded
  ``wm dismiss-keyguard`` operation;
* a secure/PIN/pattern/password/biometric challenge always fails closed;
* every result is a whitelisted, secret-free dictionary.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import automation_policy
from autox import device_agent


BASE_DIR = automation_policy.BASE_DIR

STATUS_ALREADY_AWAKE = "DISPLAY_ALREADY_INTERACTIVE"
STATUS_WAKE_VERIFIED = "DISPLAY_WAKE_SUCCESS"
STATUS_INTERACTIVE_VERIFIED = "INTERACTIVE_VERIFIED"
STATUS_KEYGUARD_NOT_SHOWING = "KEYGUARD_NOT_SHOWING"
STATUS_NON_SECURE_KEYGUARD_DETECTED = "ORDINARY_NON_SECURE_KEYGUARD_DETECTED"
STATUS_NON_SECURE_KEYGUARD_DISMISSED = "NON_SECURE_KEYGUARD_DISMISSED"

ERROR_AUTOX_UNAVAILABLE = "AUTOX_UNAVAILABLE"
ERROR_SHIZUKU_UNAVAILABLE = "SHIZUKU_UNAVAILABLE"
ERROR_SHIZUKU_UNAUTHORIZED = "SHIZUKU_UNAUTHORIZED"
ERROR_SHIZUKU_TIMEOUT = "SHIZUKU_TIMEOUT"
ERROR_WAKE_REQUEST_DENIED = "WAKE_REQUEST_DENIED"
ERROR_DISPLAY_WAKE_TIMEOUT = "DISPLAY_WAKE_TIMEOUT"
ERROR_SECURE_AUTH_REQUIRED = "SECURE_AUTH_REQUIRED"
ERROR_DEVICE_STATE_UNKNOWN = "DEVICE_STATE_UNKNOWN"
ERROR_KEYGUARD_DISMISS_FAILED = "KEYGUARD_DISMISS_FAILED"
ERROR_DISPLAY_COMMAND_FAILED = "DISPLAY_COMMAND_FAILED"
ERROR_TIMEOUT_SETTING_INVALID = "SCREEN_TIMEOUT_SETTING_INVALID"

# Compatibility aliases for existing callers/tests.
STATUS_DISPLAY_ALREADY_INTERACTIVE = STATUS_ALREADY_AWAKE
STATUS_DISPLAY_WAKE_SUCCESS = STATUS_WAKE_VERIFIED
ERROR_SHIZUKU_UNVERIFIED = ERROR_DEVICE_STATE_UNKNOWN
ERROR_AUTOX_UNVERIFIED = ERROR_DEVICE_STATE_UNKNOWN
ERROR_AUTOX_TIMEOUT = ERROR_SHIZUKU_TIMEOUT
ERROR_DISPLAY_NOT_AWAKE = ERROR_DISPLAY_WAKE_TIMEOUT
ERROR_SECURE_KEYGUARD = ERROR_SECURE_AUTH_REQUIRED
ERROR_KEYGUARD_UNKNOWN = ERROR_DEVICE_STATE_UNKNOWN

DEFAULT_WAKE_RETRIES = 3
DEFAULT_VERIFY_RETRIES = 5
DEFAULT_POLL_DELAY_SECONDS = 0.3
DEFAULT_COMMAND_TIMEOUT_SECONDS = 15

TRANSPORT = "hybrid_shizuku_autox"

WAKE_COMMAND = "input keyevent KEYCODE_WAKEUP"
DISMISS_KEYGUARD_COMMAND = "wm dismiss-keyguard"
POWER_COMMAND = "dumpsys power"
DISPLAY_COMMAND = "dumpsys display"
WINDOW_COMMAND = "dumpsys window"
TIMEOUT_GET_COMMAND = "settings get system screen_off_timeout"

DISPLAY_ON_TIMEOUT_MS = 600000
MAX_DISPLAY_TIMEOUT_MS = 600000
DEFAULT_DISPLAY_TIMEOUT_STATE = (
    BASE_DIR / "output" / "analysis" / "display_timeout_state.json"
)

_STATE_SCHEMA = 1
_WRITE_LOCK = threading.RLock()

_FORBIDDEN_COMMANDS = (
    "keyevent 26",
    "keyevent keycode_power",
    "keyevent keycode_sleep",
    "sleep",
)

_WAKEFULNESS_RE = re.compile(r"mWakefulness=(Awake|Asleep|Dreaming)")
_SCREEN_STATE_RE = re.compile(
    r"(?:mScreenState|mDisplayState|Display State|Display Power: state)=(ON|OFF)"
)
_HOLDING_RE = re.compile(r"mHoldingDisplaySuspendBlocker=(true|false)")


class DisplayTimeoutError(RuntimeError):
    """Raised when a display-timeout state cannot be safely restored."""


def _utcnow():
    return datetime.now(timezone.utc).isoformat()


def _safe_error_code(error):
    """Map an exception to a stable code without exposing its message."""
    name = type(error).__name__
    lower = str(name).lower()
    if "authorization" in lower:
        return ERROR_SHIZUKU_UNAUTHORIZED
    if "timeout" in lower or name in ("TimeoutError", "subprocess.TimeoutExpired"):
        return ERROR_SHIZUKU_TIMEOUT
    if "unavailable" in lower or name in ("FileNotFoundError",):
        return ERROR_SHIZUKU_UNAVAILABLE
    if name in ("DisplayTimeoutError",):
        return ERROR_TIMEOUT_SETTING_INVALID
    return ERROR_DISPLAY_COMMAND_FAILED


def _default_shizuku_probe():
    from android_control import _probe_shizuku

    return _probe_shizuku()


def _default_rish_runner(command, timeout=30):
    """Run one privileged command through the already-authorized rish wrapper."""
    lowered = str(command or "").strip().lower()
    if any(token in lowered for token in _FORBIDDEN_COMMANDS):
        raise RuntimeError("Forbidden display command refused")
    from android_control import _run_rish

    return _run_rish(command, timeout=timeout)


def _default_rish_read_runner(command, timeout=15):
    """Run one read-only privileged command with bounded retry."""
    lowered = str(command or "").strip().lower()
    if any(token in lowered for token in _FORBIDDEN_COMMANDS):
        raise RuntimeError("Forbidden display command refused")
    from android_control import _run_rish_read_only

    return _run_rish_read_only(command, timeout=timeout)


def _parse_display_state(power_output, display_output):
    """Parse power/display diagnostics into an independently verified state."""
    text = f"{power_output or ''}\n{display_output or ''}"
    wake_match = _WAKEFULNESS_RE.search(text)
    screen_match = _SCREEN_STATE_RE.search(text)
    holding_match = _HOLDING_RE.search(text)

    wakefulness = wake_match.group(1) if wake_match else None
    screen_state = screen_match.group(1) if screen_match else None
    holding = None
    if holding_match:
        holding = holding_match.group(1).lower() == "true"

    awake = None
    if wakefulness == "Asleep" or screen_state == "OFF":
        awake = False
    elif wakefulness == "Awake" or screen_state == "ON":
        awake = True
    if wakefulness == "Dreaming":
        awake = None

    return {
        "wakefulness": wakefulness,
        "screen_state": screen_state,
        "holding_display_suspend_blocker": holding,
        "awake": awake,
    }


class DeviceWakeController:
    """Wake and verify the Android display through Shizuku and AutoX."""

    def __init__(
        self,
        *,
        agent=None,
        sleep=None,
        state_path=None,
        now_fn=None,
        boot_id=None,
        wake_retries=DEFAULT_WAKE_RETRIES,
        verify_retries=DEFAULT_VERIFY_RETRIES,
        poll_delay_seconds=DEFAULT_POLL_DELAY_SECONDS,
        command_timeout_seconds=DEFAULT_COMMAND_TIMEOUT_SECONDS,
        device_runner=None,
        device_read_runner=None,
        shizuku_probe=None,
    ):
        self.agent = agent or device_agent.AutoXDeviceAgent(
            timeout_seconds=command_timeout_seconds
        )
        self.sleep = sleep or __import__("time").sleep
        self.state_path = Path(state_path or DEFAULT_DISPLAY_TIMEOUT_STATE)
        self.now_fn = now_fn or _utcnow
        self.boot_id = boot_id or self._read_boot_id()
        self.wake_retries = max(1, int(wake_retries))
        self.verify_retries = max(1, int(verify_retries))
        self.poll_delay_seconds = max(0.0, float(poll_delay_seconds))
        self.command_timeout_seconds = max(1.0, float(command_timeout_seconds))
        self.device_runner = device_runner or _default_rish_runner
        self.device_read_runner = device_read_runner or _default_rish_read_runner
        self.shizuku_probe = shizuku_probe or _default_shizuku_probe
        self.last_display_session = None
        self._lock = threading.RLock()

    @staticmethod
    def _read_boot_id():
        try:
            return Path("/proc/sys/kernel/random/boot_id").read_text(
                encoding="utf-8"
            ).strip() or "unknown"
        except OSError:
            return "unknown"

    # ------------------------------------------------------------------
    # Transport probe
    # ------------------------------------------------------------------
    def probe_shizuku(self):
        """Probe only the privileged Shizuku/rish transport."""
        try:
            probe = self.shizuku_probe()
        except Exception as error:
            return {
                "ok": False,
                "error_code": _safe_error_code(error),
                "transport": "shizuku_rish",
                "rish_path_present": False,
            }
        if not isinstance(probe, dict):
            return {
                "ok": False,
                "error_code": ERROR_SHIZUKU_UNAVAILABLE,
                "transport": "shizuku_rish",
                "rish_path_present": False,
            }
        result = dict(probe)
        result.setdefault("error_code", None)
        result.setdefault("transport", "shizuku_rish")
        result.setdefault("rish_path_present", False)
        return result

    def probe_transport(self):
        """Require BOTH the Shizuku/rish and AutoX accessibility transports."""
        shizuku = self.probe_shizuku()
        result = {
            "ok": False,
            "error_code": None,
            "transport": TRANSPORT,
            "rish_path_present": bool(shizuku.get("rish_path_present")),
            "rish_executable": bool(shizuku.get("rish_executable")),
            "package_installed": bool(shizuku.get("package_installed")),
            "service_available": bool(shizuku.get("service_available")),
            "authorized": bool(shizuku.get("authorized")),
            "marker_verified": bool(shizuku.get("marker_verified")),
            "autox_available": False,
            "screen_on": None,
            "shizuku": {
                "ok": bool(shizuku.get("ok")),
                "error_code": shizuku.get("error_code"),
            },
            "autox": {"ok": False, "error_code": None},
        }
        if not shizuku.get("ok"):
            result["error_code"] = (
                shizuku.get("error_code") or ERROR_SHIZUKU_UNAVAILABLE
            )
            return result

        try:
            state = self.agent.execute("device_state")
        except Exception as error:
            result["error_code"] = _safe_error_code(error)
            return result
        if not state.get("ok") or state.get("error_code"):
            result["error_code"] = (
                state.get("error_code") or ERROR_DEVICE_STATE_UNKNOWN
            )
            result["autox"]["error_code"] = result["error_code"]
            return result
        data = state.get("data") or {}
        screen_on = data.get("screen_on")
        if not isinstance(screen_on, bool) or not isinstance(
            data.get("keyguard"), dict
        ):
            result["error_code"] = ERROR_DEVICE_STATE_UNKNOWN
            result["autox"]["error_code"] = result["error_code"]
            return result

        result["autox_available"] = True
        result["autox"]["ok"] = True
        result["screen_on"] = screen_on
        result["boot_id"] = data.get("boot_id")
        result["ok"] = True
        return result

    # ------------------------------------------------------------------
    # Display state and wake
    # ------------------------------------------------------------------
    def read_display_state(self):
        """Read power state through rish and confirm it through AutoX."""
        result = {
            "ok": False,
            "error_code": None,
            "wakefulness": None,
            "screen_state": None,
            "holding_display_suspend_blocker": None,
            "interactive": None,
            "awake": False,
            "transport": TRANSPORT,
        }
        try:
            power = self.device_read_runner(
                POWER_COMMAND, timeout=self.command_timeout_seconds
            )
            display = self.device_read_runner(
                DISPLAY_COMMAND, timeout=self.command_timeout_seconds
            )
        except Exception as error:
            result["error_code"] = _safe_error_code(error)
            return result

        parsed = _parse_display_state(power, display)
        result.update(parsed)
        if parsed["awake"] is None:
            result["error_code"] = ERROR_DEVICE_STATE_UNKNOWN
            return result

        try:
            state = self.agent.execute("device_state")
        except Exception as error:
            result["error_code"] = _safe_error_code(error)
            return result
        if not state.get("ok") or state.get("error_code"):
            result["error_code"] = (
                state.get("error_code") or ERROR_DEVICE_STATE_UNKNOWN
            )
            return result
        data = state.get("data") or {}
        screen_on = data.get("screen_on")
        if not isinstance(screen_on, bool):
            result["error_code"] = ERROR_DEVICE_STATE_UNKNOWN
            return result
        result["display_state"] = data.get("display_state")
        result["boot_id"] = data.get("boot_id")
        if screen_on != parsed["awake"]:
            result["error_code"] = ERROR_DEVICE_STATE_UNKNOWN
            return result

        result["interactive"] = parsed["awake"]
        result["awake"] = parsed["awake"]
        result["ok"] = True
        return result

    def wake(self):
        """Wake a sleeping display, verifying real power state afterwards."""
        initial = self.read_display_state()
        if not initial["ok"]:
            return {
                "ok": False,
                "status": None,
                "error_code": initial.get("error_code") or ERROR_DEVICE_STATE_UNKNOWN,
                "attempts": 0,
                "command_sent": False,
                "display": initial,
            }
        if initial["awake"]:
            return {
                "ok": True,
                "status": STATUS_ALREADY_AWAKE,
                "error_code": None,
                "attempts": 0,
                "command_sent": False,
                "display": initial,
            }

        attempts = 0
        last_error = ERROR_DISPLAY_NOT_AWAKE
        for attempt in range(1, self.wake_retries + 1):
            attempts = attempt
            try:
                self.device_runner(
                    WAKE_COMMAND, timeout=self.command_timeout_seconds
                )
            except Exception as error:
                return {
                    "ok": False,
                    "status": None,
                    "error_code": _safe_error_code(error),
                    "attempts": attempts,
                    "command_sent": True,
                    "display": initial,
                }
            for _ in range(self.verify_retries):
                state = self.read_display_state()
                if state["ok"] and state["awake"]:
                    return {
                        "ok": True,
                        "status": STATUS_WAKE_VERIFIED,
                        "error_code": None,
                        "attempts": attempts,
                        "command_sent": True,
                        "display": state,
                    }
                last_error = state["error_code"] or ERROR_DISPLAY_WAKE_TIMEOUT
                self.sleep(self.poll_delay_seconds)
        return {
            "ok": False,
            "status": "DISPLAY_WAKE_TIMEOUT",
            "error_code": (
                ERROR_DISPLAY_WAKE_TIMEOUT
                if last_error == ERROR_DEVICE_STATE_UNKNOWN
                else last_error
            ),
            "attempts": attempts,
            "command_sent": True,
            "display": self.read_display_state(),
        }

    # ------------------------------------------------------------------
    # Keyguard
    # ------------------------------------------------------------------
    def read_keyguard(self):
        """Read keyguard visibility and security without changing either."""
        result = {
            "ok": False,
            "error_code": None,
            "showing": None,
            "secure": None,
        }
        try:
            state = self.agent.execute("device_state")
        except Exception as error:
            result["error_code"] = _safe_error_code(error)
            return result
        if not state.get("ok") or state.get("error_code"):
            result["error_code"] = (
                state.get("error_code") or ERROR_DEVICE_STATE_UNKNOWN
            )
            return result
        keyguard = (state.get("data") or {}).get("keyguard") or {}
        showing = keyguard.get("locked")
        secure = keyguard.get("secure")
        if not isinstance(showing, bool) or not isinstance(secure, bool):
            result["error_code"] = ERROR_DEVICE_STATE_UNKNOWN
            return result
        result["showing"] = showing
        result["secure"] = secure
        result["ok"] = True
        return result

    def dismiss_non_secure_keyguard(self, keyguard=None):
        """Dismiss only a keyguard proven to be non-secure."""
        state = keyguard or self.read_keyguard()
        if not state.get("ok"):
            return {
                "ok": False,
                "status": None,
                "error_code": state.get("error_code") or ERROR_KEYGUARD_UNKNOWN,
                "showing": state.get("showing"),
                "secure": state.get("secure"),
                "dismissed": False,
            }
        if not state["showing"]:
            return {
                "ok": True,
                "status": STATUS_KEYGUARD_NOT_SHOWING,
                "error_code": None,
                "showing": False,
                "secure": state["secure"],
                "dismissed": False,
            }
        if state["secure"] is not False:
            return {
                "ok": False,
                "status": "SECURE_AUTH_REQUIRED",
                "error_code": ERROR_SECURE_AUTH_REQUIRED,
                "showing": True,
                "secure": state["secure"],
                "dismissed": False,
            }
        try:
            self.device_runner(
                DISMISS_KEYGUARD_COMMAND,
                timeout=self.command_timeout_seconds,
            )
        except Exception as error:
            return {
                "ok": False,
                "status": STATUS_NON_SECURE_KEYGUARD_DETECTED,
                "error_code": ERROR_KEYGUARD_DISMISS_FAILED,
                "showing": True,
                "secure": False,
                "dismissed": False,
            }
        for _ in range(self.verify_retries):
            after = self.read_keyguard()
            if after.get("ok") and after.get("showing") is False:
                return {
                    "ok": True,
                    "status": STATUS_NON_SECURE_KEYGUARD_DISMISSED,
                    "error_code": None,
                    "showing": False,
                    "secure": after.get("secure"),
                    "dismissed": True,
                }
            if after.get("ok") and after.get("secure") is True:
                return {
                    "ok": False,
                    "status": "SECURE_AUTH_REQUIRED",
                    "error_code": ERROR_SECURE_AUTH_REQUIRED,
                    "showing": True,
                    "secure": True,
                    "dismissed": False,
                }
            self.sleep(self.poll_delay_seconds)
        return {
            "ok": False,
            "status": STATUS_NON_SECURE_KEYGUARD_DETECTED,
            "error_code": ERROR_KEYGUARD_DISMISS_FAILED,
            "showing": True,
            "secure": False,
            "dismissed": False,
        }

    def ensure_interactive(self):
        """Wake, safely clear a non-secure keyguard, and verify interactivity."""
        probe = self.probe_transport()
        if not probe.get("ok"):
            return {
                "ok": False,
                "status": None,
                "error_code": probe.get("error_code") or ERROR_SHIZUKU_UNAVAILABLE,
                "wake": None,
                "keyguard": None,
                "display": None,
            }
        wake = self.wake()
        if not wake["ok"]:
            return {
                "ok": False,
                "status": None,
                "error_code": wake["error_code"],
                "wake": wake,
                "keyguard": None,
                "display": wake.get("display"),
            }
        keyguard = self.dismiss_non_secure_keyguard()
        if not keyguard["ok"]:
            return {
                "ok": False,
                "status": None,
                "error_code": keyguard["error_code"],
                "wake": wake,
                "keyguard": keyguard,
                "display": self.read_display_state(),
            }
        display = self.read_display_state()
        if not display["ok"]:
            return {
                "ok": False,
                "status": None,
                "error_code": display["error_code"],
                "wake": wake,
                "keyguard": keyguard,
                "display": display,
            }
        status = STATUS_INTERACTIVE_VERIFIED
        if wake.get("status") == STATUS_WAKE_VERIFIED:
            status = STATUS_WAKE_VERIFIED
        elif wake.get("status") == STATUS_ALREADY_AWAKE:
            status = STATUS_ALREADY_AWAKE
        return {
            "ok": True,
            "status": status,
            "error_code": None,
            "wake": wake,
            "keyguard": keyguard,
            "display": display,
        }

    # ------------------------------------------------------------------
    # Bounded display-on session
    # ------------------------------------------------------------------
    def _read_timeout(self):
        try:
            output = self.device_read_runner(
                TIMEOUT_GET_COMMAND, timeout=self.command_timeout_seconds
            )
        except Exception as error:
            raise DisplayTimeoutError(_safe_error_code(error)) from error
        match = re.search(r"(\d+)", str(output or ""))
        if match is None:
            raise DisplayTimeoutError(ERROR_TIMEOUT_SETTING_INVALID)
        value = int(match.group(1))
        if value <= 0 or value > MAX_DISPLAY_TIMEOUT_MS * 10:
            raise DisplayTimeoutError(ERROR_TIMEOUT_SETTING_INVALID)
        return value

    def _write_timeout(self, value):
        value = int(value)
        if value <= 0 or value > MAX_DISPLAY_TIMEOUT_MS * 10:
            raise DisplayTimeoutError(ERROR_TIMEOUT_SETTING_INVALID)
        try:
            self.device_runner(
                f"settings put system screen_off_timeout {value}",
                timeout=self.command_timeout_seconds,
            )
        except Exception as error:
            raise DisplayTimeoutError(_safe_error_code(error)) from error
        if self._read_timeout() != value:
            raise DisplayTimeoutError(ERROR_TIMEOUT_SETTING_INVALID)

    def _write_state(self, state):
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(state, sort_keys=True), encoding="utf-8"
            )
        except OSError as error:
            raise DisplayTimeoutError(_safe_error_code(error)) from error

    def _clear_state(self):
        try:
            if self.state_path.exists():
                self.state_path.unlink()
        except OSError:
            return False
        return True

    def hold_display_on(self):
        """Return a context manager that verifies the display for one workflow."""
        return DisplayTimeoutSession(self)

    def _begin_display_session(self):
        with _WRITE_LOCK:
            session = {
                "changed": False,
                "restored": True,
                "original_ms": None,
                "applied_ms": None,
                "error_code": None,
                "transport": TRANSPORT,
            }
            wake = self.wake()
            if not wake.get("ok"):
                session["error_code"] = wake.get("error_code")
                self.last_display_session = session
                return session
            try:
                original = self._read_timeout()
                session["original_ms"] = original
                if original < DISPLAY_ON_TIMEOUT_MS:
                    self._write_timeout(DISPLAY_ON_TIMEOUT_MS)
                    self._write_state({
                        "schema_version": _STATE_SCHEMA,
                        "boot_id": self.boot_id,
                        "original_ms": original,
                        "applied_ms": DISPLAY_ON_TIMEOUT_MS,
                        "started_at": self.now_fn(),
                    })
                    session["changed"] = True
                    session["applied_ms"] = DISPLAY_ON_TIMEOUT_MS
                    session["restored"] = False
            except DisplayTimeoutError as error:
                session["error_code"] = str(error)
                if session["changed"]:
                    try:
                        self._write_timeout(session["original_ms"])
                        session["restored"] = True
                    except DisplayTimeoutError:
                        session["error_code"] = ERROR_TIMEOUT_SETTING_INVALID
                    self._clear_state()
            self.last_display_session = session
            return session

    def _end_display_session(self):
        with _WRITE_LOCK:
            session = self.last_display_session or {
                "changed": False,
                "restored": True,
                "error_code": None,
                "transport": TRANSPORT,
            }
            if session.get("changed") and not session.get("restored"):
                try:
                    self._write_timeout(session["original_ms"])
                    session["restored"] = True
                except DisplayTimeoutError as error:
                    session["error_code"] = str(error)
            if session.get("changed"):
                session["cleared"] = self._clear_state()
            self.last_display_session = session
            return session

    def restore_orphaned_timeout(self):
        """Restore a stale timeout state left by an interrupted workflow."""
        with _WRITE_LOCK:
            try:
                payload = json.loads(
                    self.state_path.read_text(encoding="utf-8")
                )
            except FileNotFoundError:
                return {"restored": True, "reason": "NO_STATE"}
            except (OSError, ValueError) as error:
                return {
                    "restored": False,
                    "error_code": _safe_error_code(error),
                }
            if not isinstance(payload, dict):
                return {
                    "restored": False,
                    "error_code": ERROR_TIMEOUT_SETTING_INVALID,
                }
            original = payload.get("original_ms")
            valid = (
                payload.get("schema_version") == _STATE_SCHEMA
                and isinstance(original, int)
                and 0 < original <= MAX_DISPLAY_TIMEOUT_MS * 10
            )
            if payload.get("boot_id") != self.boot_id:
                self._clear_state()
                return {"restored": True, "reason": "LEGACY_STATE_CLEARED"}
            if not valid:
                return {
                    "restored": False,
                    "error_code": ERROR_TIMEOUT_SETTING_INVALID,
                }
            try:
                self._write_timeout(original)
            except DisplayTimeoutError as error:
                return {
                    "restored": False,
                    "error_code": str(error),
                }
            self._clear_state()
            return {"restored": True, "reason": "TIMEOUT_RESTORED"}


class DisplayTimeoutSession:
    """Context manager for one bounded display-on interval."""

    def __init__(self, controller):
        self.controller = controller
        self.entered = False

    def __enter__(self):
        self.controller._begin_display_session()
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self.entered:
            self.controller._end_display_session()
        return False


def restore_orphaned_timeout(*, state_path=None, device_runner=None,
                             device_read_runner=None):
    """Module-level crash recovery helper with no ambient device dependency."""
    controller = DeviceWakeController(
        state_path=state_path,
        device_runner=device_runner,
        device_read_runner=device_read_runner,
    )
    return controller.restore_orphaned_timeout()
