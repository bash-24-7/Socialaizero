"""Fail-closed Android device readiness for one due supervisor run.

This module prepares the device only after the authoritative scheduler has
identified a genuinely due run. It never publishes, never creates a second
scheduler, and never bypasses an account/login/security challenge.

All device-facing operations are injectable so tests use fakes only.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from pathlib import Path


MBS_PACKAGE = "com.facebook.pages.app"

ERROR_AUTOX_UNAVAILABLE = "AUTOX_UNAVAILABLE"
ERROR_TRANSPORT_UNAVAILABLE = "AUTOX_UNAVAILABLE"
ERROR_DISPLAY_NOT_AWAKE = "DISPLAY_WAKE_TIMEOUT"
ERROR_DISPLAY_WAKE_TIMEOUT = "DISPLAY_WAKE_TIMEOUT"
ERROR_WAKE_REQUEST_DENIED = "WAKE_REQUEST_DENIED"
ERROR_SECURE_AUTH_REQUIRED = "SECURE_AUTH_REQUIRED"
ERROR_DEVICE_STATE_UNKNOWN = "DEVICE_STATE_UNKNOWN"
ERROR_NETWORK_UNAVAILABLE = "NETWORK_UNAVAILABLE"
ERROR_MBS_NOT_LAUNCHABLE = "MBS_NOT_LAUNCHABLE"
ERROR_UNEXPECTED_FOREGROUND = "UNEXPECTED_FOREGROUND_APP"
ERROR_BLOCKING_LOGIN_PROMPT = "BLOCKING_LOGIN_PROMPT"
ERROR_HIERARCHY_UNAVAILABLE = "DEVICE_HIERARCHY_UNAVAILABLE"
ERROR_PREPARATION_FAILED = "DEVICE_PREPARATION_FAILED"

# Compatibility aliases
ERROR_SHIZUKU_UNAVAILABLE = ERROR_AUTOX_UNAVAILABLE
ERROR_SECURE_KEYGUARD = ERROR_SECURE_AUTH_REQUIRED
ERROR_KEYGUARD_UNKNOWN = ERROR_DEVICE_STATE_UNKNOWN

_LOGIN_ACTIVITY_MARKERS = (
    "login", "signin", "sign_in", "auth", "password", "challenge",
    "2fa", "captcha", "verification",
)
_COMPOSER_ACTIVITY_MARKERS = (
    "BizComposerEditActivity", "BizComposerSettingActivity",
)
_BLOCKING_PROMPT_MARKERS = (
    "enter password", "unlock", "security check", "sign in", "log in",
    "two-factor", "2fa", "captcha", "verify your account",
    "approve the login", "confirm your password",
)
_FOREGROUND_ATTEMPTS = 5
_FOREGROUND_DELAY_SECONDS = 0.3
_READINESS_SCREENSHOT = (
    Path.home() / "storage" / "shared" / "Download"
    / "socialai_autox_readiness_screen.png"
)


def _utcnow():
    return datetime.now(timezone.utc).isoformat()


def _default_agent():
    from autox import device_agent

    return device_agent.AutoXDeviceAgent()


def _default_transport_probe():
    from android.device_wake_controller import DeviceWakeController

    return DeviceWakeController().probe_transport()


def _default_autox_detector(**kwargs):
    """Verify AutoX from the device-backed capability probe, without rish."""
    from autox import device_agent

    probe = device_agent.load_capability_probe()
    verified = device_agent.verify_capability_probe(probe)
    state = _default_agent().execute("device_state")
    service_bound = bool(state.get("ok"))
    errors = []
    if probe is None:
        errors.append("AUTOX_CAPABILITY_PROBE_MISSING")
    if not verified.get("ok"):
        errors.extend(verified.get("errors", []))
    if not service_bound:
        errors.append("AUTOX_ACCESSIBILITY_UNAVAILABLE")
    return {
        "ok": not errors,
        "errors": errors,
        "package_installed": True if service_bound else None,
        "version_name": None,
        "accessibility_enabled": service_bound,
        "service_configured": service_bound,
        "service_bound": service_bound,
        "api": verified,
    }


def _default_mbs_package_checker(package=MBS_PACKAGE):
    outcome = _default_agent().package_info(package)
    data = outcome.get("data") or {}
    if not outcome.get("ok"):
        return {
            "ok": False,
            "error_code": ERROR_MBS_NOT_LAUNCHABLE,
            "installed": False,
            "launchable": False,
        }
    installed = bool(data.get("installed"))
    launchable = bool(data.get("launchable"))
    if not (installed and launchable):
        return {
            "ok": False,
            "error_code": ERROR_MBS_NOT_LAUNCHABLE,
            "installed": installed,
            "launchable": launchable,
        }
    return {
        "ok": True,
        "error_code": None,
        "installed": installed,
        "launchable": launchable,
        "component": data.get("package"),
        "version_name": data.get("version_name"),
    }


def _default_mbs_launcher(package=MBS_PACKAGE):
    """Launch MBS through AutoX with the centralized portrait guard.

    The supervisor's readiness gate is a real app-switch path for scheduled
    automation. It must not launch MBS while auto-rotate is enabled, otherwise
    a device left in landscape after a reboot can rotate before the publisher's
    own guard runs. The guard fails closed by raising, which ``prepare()``
    converts into ``DEVICE_PREPARATION_FAILED``.
    """
    from android_control import ensure_auto_rotate_disabled

    ensure_auto_rotate_disabled()
    outcome = _default_agent().launch_app(package)
    if not outcome.get("ok"):
        return {"launched": False, "package": package,
                "error_code": outcome.get("error_code")}
    ensure_auto_rotate_disabled()
    return {"launched": True, "package": package}


def _default_foreground_reader():
    outcome = _default_agent().foreground()
    data = outcome.get("data") or {}
    package = data.get("package") or ""
    activity = data.get("activity") or ""
    if not package:
        return ""
    return f"{package}/{activity}" if activity else str(package)


def _default_hierarchy_reader():
    outcome = _default_agent().ui_hierarchy()
    if not outcome.get("ok"):
        raise RuntimeError(outcome.get("error_code") or ERROR_HIERARCHY_UNAVAILABLE)
    return (outcome.get("data") or {}).get("xml") or ""


def _default_network_checker():
    outcome = _default_agent().execute("device_state")
    if not outcome.get("ok"):
        return {"ok": False, "error_code": ERROR_NETWORK_UNAVAILABLE}
    network = (outcome.get("data") or {}).get("network") or {}
    online = network.get("connected") is True
    return {
        "ok": online,
        "error_code": None if online else ERROR_NETWORK_UNAVAILABLE,
        "type": network.get("type"),
    }


def _default_identity_verifier(screen):
    from publishing import mbs_identity
    from publishing.meta_business_suite_attachment import get_ocr_words

    agent = _default_agent()
    captured = agent.capture_screen(_READINESS_SCREENSHOT)
    screenshot = _READINESS_SCREENSHOT if captured.get("ok") else None
    words = get_ocr_words(str(screenshot) if screenshot else None)
    try:
        hierarchy_xml = _default_hierarchy_reader()
    except Exception:
        hierarchy_xml = None
    return mbs_identity.verify_publish_identity(
        words, hierarchy_xml=hierarchy_xml, screen=screen
    )


def _foreground_package(activity):
    value = str(activity or "")
    token = value.split("/", 1)[0].strip()
    return token


def _has_login_marker(activity):
    lowered = str(activity or "").lower()
    return any(marker in lowered for marker in _LOGIN_ACTIVITY_MARKERS)


def _has_blocking_prompt(hierarchy_xml):
    lowered = str(hierarchy_xml or "").lower()
    return any(marker in lowered for marker in _BLOCKING_PROMPT_MARKERS)


class DeviceReadinessGate:
    """One bounded device preparation workflow for one due run."""

    def __init__(
        self,
        *,
        wake_controller=None,
        transport_probe=None,
        shizuku_probe=None,
        autox_detector=None,
        network_checker=None,
        mbs_package_checker=None,
        mbs_launcher=None,
        foreground_reader=None,
        hierarchy_reader=None,
        identity_verifier=None,
        restore_fn=None,
        sleep=None,
        now_fn=None,
    ):
        if wake_controller is None:
            from android.device_wake_controller import DeviceWakeController

            wake_controller = DeviceWakeController()
        self.wake_controller = wake_controller
        self.transport_probe = (
            transport_probe
            or shizuku_probe
            or getattr(wake_controller, "probe_transport", None)
            or wake_controller.probe_shizuku
        )
        self.shizuku_probe = self.transport_probe
        self.autox_detector = autox_detector or _default_autox_detector
        self.network_checker = network_checker or _default_network_checker
        self.mbs_package_checker = (
            mbs_package_checker or _default_mbs_package_checker
        )
        self.mbs_launcher = mbs_launcher or _default_mbs_launcher
        self.foreground_reader = foreground_reader or _default_foreground_reader
        self.hierarchy_reader = hierarchy_reader or _default_hierarchy_reader
        self.identity_verifier = identity_verifier or _default_identity_verifier
        self.restore_fn = restore_fn or wake_controller.restore_orphaned_timeout
        self.sleep = sleep or time.sleep
        self.now_fn = now_fn or _utcnow

    @staticmethod
    def _base_result():
        return {
            "ok": False,
            "status": None,
            "error_code": None,
            "checked_at": None,
            "checks": {},
            "actions": {},
        }

    def _fail(self, result, error_code, status="DEVICE_BLOCKED"):
        result["ok"] = False
        result["status"] = status
        result["error_code"] = error_code
        return result

    def prepare(self, *, run_id=None, probe_device=True):
        """Wake and prepare the device; fail closed on any blocker."""
        result = self._base_result()
        result["checked_at"] = self.now_fn()
        if not probe_device:
            result["ok"] = True
            result["status"] = "DEVICE_PREPARATION_SKIPPED"
            return result

        try:
            restored = self.restore_fn()
            result["actions"]["timeout_recovery"] = restored
            with self.wake_controller.hold_display_on():
                transport = self.transport_probe()
                result["checks"]["transport"] = transport
                result["checks"]["shizuku"] = transport
                if not transport.get("ok"):
                    return self._fail(
                        result,
                        transport.get("error_code")
                        or ERROR_TRANSPORT_UNAVAILABLE,
                    )

                interactive = self.wake_controller.ensure_interactive()
                result["checks"]["display"] = interactive
                if not interactive.get("ok"):
                    error = interactive.get("error_code") or ERROR_DISPLAY_WAKE_TIMEOUT
                    # Fail closed before any publication reservation/submission.
                    return self._fail(result, error)

                network = self.network_checker()
                result["checks"]["network"] = network
                if not network.get("ok"):
                    return self._fail(
                        result,
                        network.get("error_code") or ERROR_NETWORK_UNAVAILABLE,
                    )

                autox = self.autox_detector()
                result["checks"]["autox"] = {
                    key: autox.get(key)
                    for key in (
                        "ok", "errors", "accessibility_enabled",
                        "service_bound", "api",
                    ) if isinstance(autox, dict)
                }
                if not isinstance(autox, dict) or not autox.get("ok"):
                    return self._fail(result, ERROR_AUTOX_UNAVAILABLE)

                package = self.mbs_package_checker(MBS_PACKAGE)
                result["checks"]["mbs_package"] = package
                if not package.get("ok"):
                    return self._fail(result, ERROR_MBS_NOT_LAUNCHABLE)

                launch = self.mbs_launcher(MBS_PACKAGE)
                result["actions"]["mbs_launch"] = launch

                activity = None
                for _ in range(_FOREGROUND_ATTEMPTS):
                    activity = self.foreground_reader()
                    if _foreground_package(activity) == MBS_PACKAGE:
                        break
                    self.sleep(_FOREGROUND_DELAY_SECONDS)
                foreground = {
                    "ok": _foreground_package(activity) == MBS_PACKAGE,
                    "activity": activity,
                }
                result["checks"]["foreground"] = foreground
                if not foreground["ok"]:
                    return self._fail(result, ERROR_UNEXPECTED_FOREGROUND)

                if _has_login_marker(activity):
                    return self._fail(result, ERROR_BLOCKING_LOGIN_PROMPT)

                try:
                    hierarchy = self.hierarchy_reader()
                except Exception:
                    return self._fail(result, ERROR_HIERARCHY_UNAVAILABLE)
                if _has_blocking_prompt(hierarchy):
                    return self._fail(result, ERROR_BLOCKING_LOGIN_PROMPT)

                is_composer = any(
                    marker in str(activity)
                    for marker in _COMPOSER_ACTIVITY_MARKERS
                )
                if is_composer:
                    identity = self.identity_verifier(screen="composer")
                    identity_check = {
                        "status": (
                            "VERIFIED" if identity.get("verified") else "FAILED"
                        ),
                        "fingerprint": identity.get("fingerprint"),
                        "error_code": identity.get("error_code"),
                    }
                    result["checks"]["identity"] = identity_check
                    if not identity.get("verified"):
                        return self._fail(
                            result,
                            identity.get("error_code")
                            or ERROR_PREPARATION_FAILED,
                        )
                else:
                    result["checks"]["identity"] = {
                        "status": "DEFERRED_TO_AUTHORITATIVE_PUBLISHER",
                        "fingerprint": None,
                        "error_code": None,
                    }

                result["actions"]["display_session"] = (
                    self.wake_controller.last_display_session
                )
                result["ok"] = True
                result["status"] = "DEVICE_READY"
                result["error_code"] = None
                return result
        except Exception:
            return self._fail(result, ERROR_PREPARATION_FAILED)

    def restore(self):
        """Restore any reversible display setting left by this workflow."""
        return self.wake_controller._end_display_session()
