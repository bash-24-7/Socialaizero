"""Foreground safety guard for Android input dispatch.

Purpose
-------
Termux keeps its keyboard open on this device, so a blind ``input swipe`` or
``input tap`` can land in Termux instead of X. This module treats the
foreground window as untrusted evidence: every input action must be preceded
by a fresh, strongest-available Android check (``dumpsys window`` plus
``dumpsys activity activities``). If that check cannot prove that X is the
foreground *application* window, dispatch is refused and ZERO input commands
are issued.

Design rules
------------
* Evidence is read-only. ``device_runner`` is injectable so tests are hermetic and
  never touch a device.
* Termux, IME/keyboard windows, overlays, unknown focus and package/activity
  mismatches are all hard rejects.
* ``guarded_input`` revalidates immediately before dispatch (no trusting a
  stale earlier check), issues exactly ONE command, and never blind-retries.
* No module-level mutable state, so concurrent callers cannot contaminate
  one another.

No device commands are executed at import time.
"""

import hashlib
import re


EXPECTED_X_PACKAGE = "com.twitter.android"

# Termux is never an acceptable automation target: its keyboard is always
# open and swipes must never land there.
_TERMUX_PACKAGES = ("com.termux",)

# Component token as printed by dumpsys window / dumpsys activity.
_COMPONENT_RE = re.compile(
    r"(?P<pkg>[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+)"
    r"/(?P<act>[.$A-Za-z][A-Za-z0-9_.$]*)"
)

_IME_MARKERS = (
    "inputmethod", "latinime", "keyboard", "swiftkey", "gboard", "ime",
)
_OVERLAY_MARKERS = (
    "overlay", "toast", "floating", "floatview", "systemui", "statusbar",
    "notification", "wallpaper", "keyguard",
)

_WINDOW_COMMAND = "dumpsys window windows"
_ACTIVITY_COMMAND = "dumpsys activity activities"


class ForegroundSafetyError(RuntimeError):
    """Raised when the foreground cannot be proven safe for input dispatch."""


def _default_run_device_command(command, timeout=30):
    # Lazy import keeps this module importable without rish present.
    # Foreground reads are read-only and get one bounded transient retry.
    from android_control import _run_device_command_read_only
    return _run_device_command_read_only(command, timeout=timeout)


def _default_dispatch(command):
    from android_control import _run_device_command
    return _run_device_command(command)


def _normalize_activity(package, activity):
    """Expand a short activity (``.Main`` or ``Main``) to fully-qualified."""
    if not activity:
        return None
    activity = str(activity).strip()
    if activity.startswith("."):
        return package + activity
    if "." not in activity:
        return package + "." + activity
    return activity


def _extract_component(text):
    match = _COMPONENT_RE.search(text or "")
    if not match:
        return None
    return match.group("pkg"), match.group("act")


def _classify_focus(package, component_line):
    """Return a rejection reason for forbidden focus types, else None."""
    lowered_line = (component_line or "").lower()
    lowered_pkg = (package or "").lower()

    for forbidden in _TERMUX_PACKAGES:
        if lowered_pkg == forbidden or lowered_pkg.startswith(forbidden + "."):
            return f"Termux is foreground (package {package}); input refused"

    if any(marker in lowered_pkg for marker in _IME_MARKERS):
        return f"keyboard/IME is foreground (package {package}); input refused"
    if re.search(r"\bime\b", lowered_line) or any(
        marker in lowered_line for marker in ("inputmethod", "latinime", "keyboard")
    ):
        return f"keyboard/IME has focus; input refused"

    if any(marker in lowered_pkg for marker in ("overlay", "floating")):
        return f"overlay is foreground (package {package}); input refused"
    if any(marker in lowered_line for marker in _OVERLAY_MARKERS):
        return "overlay/system window has focus; input refused"

    return None


def _focus_candidates(window_raw, activity_raw):
    """Yield (source, line) pairs in decreasing strength order."""
    for line in (window_raw or "").splitlines():
        if "mCurrentFocus=" in line:
            value = line.split("=", 1)[1].strip()
            if value and "null" not in value.lower():
                yield "window.current_focus", line
        elif "mFocusedApp=" in line:
            value = line.split("=", 1)[1].strip()
            if value and "null" not in value.lower():
                yield "window.focused_app", line

    for line in (activity_raw or "").splitlines():
        if any(token in line for token in (
            "topResumedActivity", "ResumedActivity", "mResumedActivity"
        )):
            yield "activities.resumed", line


def _raw_digest(raw):
    payload = "\n".join(f"{k}={v}" for k, v in sorted((raw or {}).items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def current_foreground(device_runner=None, timeout=30):
    """Determine and classify the current foreground window.

    Returns a dict with at least ``ok``, ``package``, ``activity``, ``raw``
    and ``evidence``. ``evidence`` is a compact, digest-backed summary of the
    strongest evidence line that was actually used.
    """
    runner = device_runner or _default_run_device_command
    raw = {}
    errors = {}

    for key, command in (("window", _WINDOW_COMMAND),
                         ("activities", _ACTIVITY_COMMAND)):
        try:
            output = runner(command, timeout=timeout)
            raw[key] = output if isinstance(output, str) else str(output or "")
        except Exception as error:  # rish timeout / failure is never proof
            raw[key] = ""
            errors[key] = f"{type(error).__name__}: {error}"

    state = {
        "ok": False,
        "package": None,
        "activity": None,
        "component": None,
        "source": None,
        "raw": raw,
        "errors": errors,
        "reason": None,
        "evidence": {},
    }

    for source, line in _focus_candidates(raw.get("window", ""),
                                          raw.get("activities", "")):
        component = _extract_component(line)
        if component is None:
            continue
        package, activity = component
        reason = _classify_focus(package, line)
        if reason is not None:
            state["reason"] = reason
            state["package"] = package
            state["activity"] = _normalize_activity(package, activity)
            state["component"] = f"{package}/{activity}"
            state["source"] = source
            state["evidence"] = {
                "source": source,
                "package": package,
                "activity": state["activity"],
                "component": state["component"],
                "focus_line": line.strip()[:400],
                "raw_digest": _raw_digest(raw),
                "safe": False,
            }
            return state

        state.update({
            "ok": True,
            "package": package,
            "activity": _normalize_activity(package, activity),
            "component": f"{package}/{activity}",
            "source": source,
            "reason": None,
        })
        state["evidence"] = {
            "source": source,
            "package": package,
            "activity": state["activity"],
            "component": state["component"],
            "focus_line": line.strip()[:400],
            "raw_digest": _raw_digest(raw),
            "safe": True,
        }
        return state

    if errors:
        details = "; ".join(f"{k}: {v}" for k, v in sorted(errors.items()))
        state["reason"] = (
            "foreground cannot be established (timeout/rish error): " + details
        )
    else:
        state["reason"] = (
            "foreground cannot be established: no application focus found "
            "in dumpsys window or dumpsys activity activities"
        )
    return state


def validate_foreground(target_package=EXPECTED_X_PACKAGE,
                        expected_activity=None, device_runner=None,
                        run_rish=None):
    """Return positive evidence for ``target_package`` or raise.

    Raises ``ForegroundSafetyError`` on ANY uncertainty: Termux, IME/overlay,
    unknown focus, package mismatch or activity mismatch.
    """
    if device_runner is None and run_rish is not None:
        device_runner = run_rish
    state = current_foreground(device_runner=device_runner)
    if not state["ok"]:
        raise ForegroundSafetyError(state["reason"] or "foreground not established")

    package = state["package"]
    if package != target_package:
        raise ForegroundSafetyError(
            f"foreground package mismatch: expected {target_package}, "
            f"found {package}"
        )

    if expected_activity:
        actual = _normalize_activity(package, state["activity"])
        expected = _normalize_activity(target_package, expected_activity)
        if actual != expected:
            raise ForegroundSafetyError(
                f"foreground activity mismatch: expected {expected}, found {actual}"
            )

    evidence = dict(state["evidence"])
    evidence.update({
        "verified": True,
        "target": target_package,
        "expected_activity": expected_activity,
        "reason": None,
    })
    return evidence


def guarded_input(command, target_package=EXPECTED_X_PACKAGE, *, dispatch=None,
                  device_runner=None, validate=None, run_rish=None):
    """Validate foreground, then issue exactly ONE input command.

    On any validation problem, ``dispatch`` is NOT called and the result has
    ``dispatched=False`` and ``status='blocked'``. There is no blind retry.
    """
    result = {
        "status": None,
        "target": target_package,
        "action": command,
        "evidence": None,
        "result": None,
        "reason": None,
        "dispatched": False,
    }

    if device_runner is None and run_rish is not None:
        device_runner = run_rish
    validator = validate or (
        lambda: validate_foreground(target_package, device_runner=device_runner)
    )
    try:
        evidence = validator()
        result["evidence"] = evidence or {"verified": False,
                                          "note": "validator returned no evidence"}
    except Exception as error:
        result["status"] = "blocked"
        result["reason"] = str(error)
        return result

    dispatcher = dispatch or _default_dispatch
    try:
        output = dispatcher(command)
    except Exception as error:
        result["dispatched"] = True
        result["status"] = "failed"
        result["reason"] = f"dispatch failed: {error}"
        return result

    result["dispatched"] = True
    result["status"] = "sent"
    result["result"] = output
    return result


def ensure_foreground_app(package=EXPECTED_X_PACKAGE, *, launcher=None,
                          device_runner=None, timeout=30):
    """Bounded helper: make ``package`` foreground, at most one launch.

    Returns positive evidence. If the app is already foreground, no launch
    happens. Otherwise ``launcher(package)`` is called at most once, followed
    by a fresh verification. Failures raise ``ForegroundSafetyError``; there
    is deliberately no blind retry loop. Tests inject a fake launcher and
    never launch a real app.
    """
    try:
        return validate_foreground(target_package=package, device_runner=device_runner)
    except ForegroundSafetyError:
        pass

    if launcher is None:
        # Default bounded launcher from the existing, verified code path.
        def launcher(target):
            import android_control
            return android_control.launch_app(target)

    try:
        launcher(package)
    except Exception as error:
        raise ForegroundSafetyError(
            f"foreground app launch failed for {package}: {error}"
        ) from error

    try:
        return validate_foreground(target_package=package, device_runner=device_runner)
    except ForegroundSafetyError as error:
        raise ForegroundSafetyError(
            f"foreground still not {package} after launch: {error}"
        ) from error
