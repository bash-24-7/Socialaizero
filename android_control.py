import os
import signal
import subprocess
import hashlib
import difflib
import json
import shutil
import re
import shlex
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree
from PIL import Image

import foreground_guard
from autox import device_agent as autox_device_agent

# Every global input command must pass a fresh X-foreground validation.
# Injectable for hermetic tests; production always uses the real validator.
FOREGROUND_VALIDATOR = foreground_guard.validate_foreground

# Shizuku's official package and the Termux rish wrapper. The wrapper is
# deliberately addressed by absolute path: plain ``rish`` is not on PATH on
# this device. It must be executable and authorized by the user; nothing here
# starts, grants, or bypasses the Shizuku service.
SHIZUKU_PACKAGE = "moe.shizuku.privileged.api"
RISH = Path.home() / "bin" / "rish"
RISH_PROBE_MARKER = "socialai-rish-probe"

SHARED_SCREENSHOT = Path.home() / "storage" / "shared" / "socialai_zero_capture.png"
OUTPUT_DIR = Path(__file__).parent / "output" / "screenshots"
ARCHIVE_DIR = OUTPUT_DIR / "archive"

# AutoX scripts are launched through one exact, explicit Activity intent.  The
# bridge deliberately does not expose a general ``am``/shell interface: the
# component, MIME type, script source and request source are all fixed and
# passed as argv (never through a shell).
AUTOX_RUN_ACTIVITY = (
    "org.autojs.autoxjs.v6/"
    "org.autojs.autojs.external.open.RunIntentActivity"
)
AUTOX_SCRIPT_MIME = "text/javascript"
AUTOX_BRIDGE_DEVICE_ROOT = "/sdcard/Download/socialai_autox_bridge"
AUTOX_TRANSACTION_DEVICE_ROOT = AUTOX_BRIDGE_DEVICE_ROOT + "/transactions"
AUTOX_STAGED_SCRIPT_DEVICE_ROOT = AUTOX_BRIDGE_DEVICE_ROOT + "/scripts"
# Historical fixed path. It is retained only for an explicit compatibility
# verifier and is rejected by the execution launcher.
AUTOX_PICKER_SCRIPT_DEVICE_PATH = "/sdcard/Download/socialai_autox_picker.js"
AUTOX_STAGED_SCRIPT_NAME_RE = re.compile(
    r"^socialai_autox_picker_[0-9a-f]{32}\.js$"
)
AUTOX_TRANSACTION_REQUEST_ID_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$"
)
AUTOX_PICKER_SCRIPT_REPOSITORY_PATH = (
    Path(__file__).resolve().parent / "autox" / "socialai_autox_picker.js"
)
AUTOX_CONTROL_SECRET_EXTRA = "control_secret"
AUTOX_SCRIPT_SOURCE_EXTRA = "script_source"
AUTOX_SCRIPT_SHA256_EXTRA = "script_sha256"
AUTOX_DEVICE_REQUEST_SOURCE = (
    "/sdcard/Download/socialai_autox_bridge/device_agent/request.json"
)
AUTOX_LAUNCH_PACKAGES = frozenset(
    {
        "com.facebook.pages.app",
        "com.twitter.android",
        "org.autojs.autoxjs.v6",
        "com.google.android.youtube",
        "com.google.android.apps.youtube.creator",
    }
)

# Historical, digest-checked Shizuku screenshot command. The command is kept
# exactly as recovered from the known-good implementation. Live operator
# validation on this device passed: rish screencap produced a readable PNG
# (1080x2400, PIL verify ok, digest match, cleanup). Still fail-closed if a
# future call's transport/output/digest validation fails.
SHIZUKU_SCREENSHOT_COMMAND = (
    "screencap -p /sdcard/socialai_zero_capture.png && "
    "sha256sum /sdcard/socialai_zero_capture.png"
)
SHIZUKU_SCREENSHOT_VALIDATED = True

# Authorization text is treated separately from transport-unavailable text so
# a denied Termux binding cannot be reported as a generic command failure.
_SHIZUKU_AUTHORIZATION_MARKERS = (
    "unauthorized",
    "not authorized",
    "authorization required",
    "permission denied for com.termux",
    "com.termux is not authorized",
)

# All device transactions are serialized inside this process. A UI hierarchy
# capture, a foreground check, a rish dispatch and an AutoX dispatch must never
# overlap. The lock is not, and must never be described as, protection against
# external app switches.
_DEVICE_COMMAND_LOCK = threading.RLock()
_RISH_LOCK = _DEVICE_COMMAND_LOCK

# Read-only recovery is deliberately tiny and bounded. A transient transport
# failure gets one retry, never a loop.
DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS = 2
DEVICE_COMMAND_RETRY_DELAY_SECONDS = 0.25
RISH_READ_ONLY_MAX_ATTEMPTS = DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS
RISH_RETRY_DELAY_SECONDS = DEVICE_COMMAND_RETRY_DELAY_SECONDS

# sha256sum output can start mid-line when the preceding command (for
# example ``uiautomator dump``) does not print a trailing newline.
_DIGEST_LINE_RE = re.compile(r"([0-9a-fA-F]{64})\s+\S+")

# Transport-level messages that name Shizuku (or its binder) explicitly.
# These are safe as substrings because a successful command has no reason
# to print them.
_TRANSPORT_UNAVAILABLE_MARKERS = (
    "request timeout",
    "connection between the current app",
    "shizuku app may be blocked",
    "shizuku binder transaction",
    "shizuku service is not running",
    "shizuku server is not running",
    "shizuku is not running",
    "shizuku isn't running",
    "shizuku service unavailable",
    "binder hasn't been started",
    "binder has not been started",
    "binder has been finalized",
    "can't find service: shizuku",
    "cannot find service: shizuku",
)

# Legacy Shizuku builds print the bare line "Server is not running". It is
# matched only when it is the *entire* meaningful output (optionally with a
# short "error:"/"fatal:" prefix) so a real command that merely mentions a
# server not running is never hidden as a transport failure.
_LEGACY_SERVER_DOWN = "server is not running"
_LEGACY_PREFIXES = ("error:", "fatal:", "shizuku:", "rish:")


class AutoXDeviceError(RuntimeError):
    """Base class preserving the full device-command result for diagnosis."""

    kind = "device_error"

    def __init__(self, message, *, command=None, returncode=None,
                 stdout="", stderr="", timeout=None, elapsed_ms=None,
                 attempts=1):
        super().__init__(message)
        self.command = command
        self.returncode = returncode
        self.stdout = stdout or ""
        self.stderr = stderr or ""
        self.timeout = timeout
        self.elapsed_ms = elapsed_ms
        self.attempts = attempts

    def diagnostics(self):
        return {
            "kind": self.kind,
            "command": self.command,
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timeout": self.timeout,
            "elapsed_ms": self.elapsed_ms,
            "attempts": self.attempts,
        }


class AutoXUnavailableError(AutoXDeviceError):
    """The AutoX accessibility transport could not be reached."""

    kind = "service_unavailable"


class AutoXTimeoutError(AutoXDeviceError):
    """The bounded AutoX transaction timed out."""

    kind = "timeout"


class AutoXCommandError(AutoXDeviceError):
    """The device command was unsupported or rejected."""

    kind = "command_failed"


class AutoXOutputError(AutoXDeviceError):
    """The command succeeded but produced unusable/missing output."""

    kind = "invalid_output"


class AutoXLaunchError(AutoXCommandError):
    """An exact AutoX script launch intent was rejected or failed."""

    kind = "launch_failed"


# Real Shizuku/rish error types. They subclass the AutoX types so existing
# broad ``except AutoXDeviceError`` handlers keep working, while callers can
# distinguish a privileged transport failure from an accessibility failure.
class ShizukuError(AutoXDeviceError):
    """Base class for bounded Shizuku/rish failures."""

    kind = "shizuku_error"


class ShizukuUnavailableError(AutoXUnavailableError, ShizukuError):
    """Shizuku service, rish executable, or authorization is unavailable."""

    kind = "service_unavailable"


class ShizukuAuthorizationError(ShizukuUnavailableError):
    """Termux was not authorized to use the running Shizuku service."""

    kind = "authorization_denied"


class ShizukuTimeoutError(AutoXTimeoutError, ShizukuError):
    """The bounded rish process exceeded its timeout."""

    kind = "timeout"


class ShizukuCommandError(AutoXCommandError, ShizukuError):
    """rish ran but the remote command failed."""

    kind = "command_failed"


class ShizukuOutputError(AutoXOutputError, ShizukuError):
    """The rish command succeeded but produced unusable/missing output."""

    kind = "invalid_output"


@dataclass(frozen=True)
class DeviceInvocation:
    """Raw result of one device command, before any interpretation."""

    command: str
    returncode: int
    stdout: str
    stderr: str
    elapsed_ms: int


# Historical name retained for callers and hermetic tests.
RishInvocation = DeviceInvocation


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _first_digest(output):
    """Return the first sha256 digest reported by a device command, if any."""
    if not isinstance(output, str):
        return None
    match = _DIGEST_LINE_RE.search(output)
    return match.group(1).lower() if match else None


def _legacy_server_down_line(line):
    """True only for a bare legacy 'Server is not running' line."""
    cleaned = line.strip().lower().rstrip(".!")
    for prefix in _LEGACY_PREFIXES:
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
    return cleaned == _LEGACY_SERVER_DOWN


def _transport_unavailable_marker(text):
    lowered = _as_text(text).lower()
    for marker in _TRANSPORT_UNAVAILABLE_MARKERS:
        if marker in lowered:
            return marker
    lines = [line for line in lowered.splitlines() if line.strip()]
    if lines and all(_legacy_server_down_line(line) for line in lines):
        return _LEGACY_SERVER_DOWN
    return None


def _safe_output(value, limit=4000):
    """Cap raw output retained in diagnostics; never log unbounded text."""
    return _as_text(value)[:limit]


def _authorization_marker(text):
    lowered = _as_text(text).lower()
    for marker in _SHIZUKU_AUTHORIZATION_MARKERS:
        if marker in lowered:
            return marker
    return None


def _raise_for_invocation(invocation):
    """Classify one completed device call, preserving bounded raw evidence.

    Service-unavailable and authorization text is rejected even when the
    transport reports success: the output then belongs to a failed transport,
    not to the requested command.
    """
    stdout = _safe_output(invocation.stdout)
    stderr = _safe_output(invocation.stderr)
    combined = "\n".join(
        part for part in (stdout, stderr) if part
    ).strip()
    auth_marker = _authorization_marker(combined)
    if auth_marker is not None:
        raise ShizukuAuthorizationError(
            f"Shizuku authorization required ({auth_marker}): "
            f"{(stderr or stdout).strip()[:300]}",
            command=invocation.command,
            returncode=invocation.returncode,
            stdout=stdout,
            stderr=stderr,
            elapsed_ms=invocation.elapsed_ms,
        )
    marker = _transport_unavailable_marker(combined)
    if marker is not None:
        raise ShizukuUnavailableError(
            f"Shizuku communication unavailable ({marker}): "
            f"{(stderr or stdout).strip()[:300]}",
            command=invocation.command,
            returncode=invocation.returncode,
            stdout=stdout,
            stderr=stderr,
            elapsed_ms=invocation.elapsed_ms,
        )
    if invocation.returncode != 0:
        raise ShizukuCommandError(
            (stderr or stdout or
             f"Shizuku command failed with status {invocation.returncode}"),
            command=invocation.command,
            returncode=invocation.returncode,
            stdout=stdout,
            stderr=stderr,
            elapsed_ms=invocation.elapsed_ms,
        )
    return combined


_AGENT = None


def _agent():
    """Return the single bounded AutoX accessibility adapter."""
    global _AGENT
    if _AGENT is None:
        _AGENT = autox_device_agent.AutoXDeviceAgent()
    return _AGENT


def _agent_failure(result, command, timeout):
    """Translate a bounded agent failure into the legacy error taxonomy."""
    code = str((result or {}).get("error_code") or "AUTOX_UNVERIFIED")
    if code in {"AUTOX_RESULT_TIMEOUT", "AUTOX_LAUNCH_FAILED"}:
        raise ShizukuTimeoutError(
            f"AutoX command timed out after {timeout}s: {command}",
            command=command,
            timeout=timeout,
        )
    raise ShizukuUnavailableError(
        f"AutoX command unavailable ({code}): {command}",
        command=command,
    )


def _validate_agent_result_envelope(result):
    """Cross-check the raw device-agent request/result source and guard.

    The legacy request producer cannot add top-level source/command/guard
    fields, so the canonical values are derived from the exact request file
    and operation. The AutoX executor must echo the same exact envelope in
    its raw result before Python accepts the normalized operation result.
    """
    agent = _agent()
    request_path = getattr(agent, "request_path", None)
    result_path = getattr(agent, "result_path", None)
    if not isinstance(request_path, (str, os.PathLike)) or not isinstance(
        result_path, (str, os.PathLike)
    ):
        # Test/integration adapters without a raw bridge are outside this
        # filesystem cross-check; the bounded adapter still validates its
        # request id, operation and freshness.
        return
    try:
        request = json.loads(Path(request_path).read_text(encoding="utf-8"))
        raw_result = json.loads(Path(result_path).read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError) as error:
        raise ShizukuCommandError(
            "AutoX request/result envelope could not be read.",
            command="autox.envelope",
        ) from error
    if not isinstance(request, dict) or not isinstance(raw_result, dict):
        raise ShizukuCommandError(
            "AutoX request/result envelope is malformed.",
            command="autox.envelope",
        )

    request_id = request.get("request_id")
    operation = request.get("operation")
    issued_at_ms = request.get("issued_at_ms")
    if (
        not isinstance(request_id, str)
        or not re.fullmatch(r"da-[0-9]{13}-[a-f0-9]{8}", request_id)
        or not isinstance(operation, str)
        or not operation
        or not isinstance(issued_at_ms, (int, float))
        or isinstance(issued_at_ms, bool)
    ):
        raise ShizukuCommandError(
            "AutoX request envelope is malformed.",
            command="autox.envelope",
        )
    if request.get("source") is not None and request.get("source") != AUTOX_DEVICE_REQUEST_SOURCE:
        raise ShizukuCommandError(
            "AutoX request source is invalid.",
            command="autox.envelope",
        )
    if request.get("command") is not None and request.get("command") != operation:
        raise ShizukuCommandError(
            "AutoX request command is invalid.",
            command="autox.envelope",
        )

    expected_guard = {
        "request_id": request_id,
        "source": AUTOX_DEVICE_REQUEST_SOURCE,
        "command": operation,
        "issued_at_ms": issued_at_ms,
    }
    if (
        raw_result.get("request_id") != request_id
        or raw_result.get("operation") != operation
        or raw_result.get("source") != AUTOX_DEVICE_REQUEST_SOURCE
        or raw_result.get("command") != operation
        or raw_result.get("guard") != expected_guard
    ):
        raise ShizukuCommandError(
            "AutoX result source/command/guard is invalid.",
            command="autox.envelope",
        )
    normalized_request_id = result.get("request_id") if isinstance(result, dict) else None
    normalized_operation = result.get("operation") if isinstance(result, dict) else None
    if (
        normalized_request_id != request_id
        or normalized_operation != operation
    ):
        raise ShizukuCommandError(
            "AutoX normalized result does not match its request envelope.",
            command="autox.envelope",
        )


def _agent_ok(result, command, timeout):
    if not isinstance(result, dict) or not result.get("ok"):
        _agent_failure(result, command, timeout)
    _validate_agent_result_envelope(result)
    return result.get("data") or {}


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _local_shared_path(device_path):
    """Map one allowlisted /sdcard script path to its Termux-visible file."""
    script = str(device_path or "")
    if script == AUTOX_PICKER_SCRIPT_DEVICE_PATH:
        return Path.home() / "storage" / "shared" / "Download" / Path(script).name
    prefix = AUTOX_STAGED_SCRIPT_DEVICE_ROOT + "/"
    if script.startswith(prefix):
        name = script[len(prefix):]
        if "/" not in name and AUTOX_STAGED_SCRIPT_NAME_RE.fullmatch(name):
            return (
                Path.home()
                / "storage"
                / "shared"
                / "Download"
                / "socialai_autox_bridge"
                / "scripts"
                / name
            )
    return None


def reviewed_picker_script_sha256():
    """Return the explicitly reviewed picker-script digest pin."""
    from publishing.autox_mbs_picker import REVIEWED_PICKER_SCRIPT_SHA256

    return str(REVIEWED_PICKER_SCRIPT_SHA256).lower()


def verify_autox_picker_script(script_path):
    """Verify the historical fixed compatibility copy.

    This verifier cannot authorize execution: ``launch_autox_script`` rejects
    the fixed path and accepts only a unique staged path below the bridge
    scripts directory.
    """
    script = str(script_path or "")
    if script != AUTOX_PICKER_SCRIPT_DEVICE_PATH:
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    installed = _local_shared_path(script)
    try:
        expected = reviewed_picker_script_sha256()
        actual = _sha256_file(installed)
    except OSError as error:
        raise AutoXLaunchError("AUTOX_SCRIPT_NOT_INSTALLED") from error
    if actual != expected:
        raise AutoXLaunchError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    return {"sha256": actual}


def verify_staged_autox_picker_script(script_path):
    """Hash-pin the exact unique staged file that Android is about to open."""
    script = str(script_path or "")
    prefix = AUTOX_STAGED_SCRIPT_DEVICE_ROOT + "/"
    if not script.startswith(prefix):
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    name = script[len(prefix):]
    if "/" in name or not AUTOX_STAGED_SCRIPT_NAME_RE.fullmatch(name):
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    local = _local_shared_path(script)
    if local is None:
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    try:
        expected = reviewed_picker_script_sha256()
        repository_actual = _sha256_file(AUTOX_PICKER_SCRIPT_REPOSITORY_PATH)
        actual = _sha256_file(local)
    except OSError as error:
        raise AutoXLaunchError("AUTOX_SCRIPT_NOT_INSTALLED") from error
    if repository_actual != expected or actual != expected:
        raise AutoXLaunchError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    return {"path": script, "sha256": actual}


def _valid_autox_transaction_paths(request_path, result_path, control_path):
    """Return whether all three handoff paths name one unique transaction."""
    values = {
        "request": str(request_path or ""),
        "result": str(result_path or ""),
        "control": str(control_path or ""),
    }
    names = {
        "request": "socialai_autox_request.json",
        "result": "socialai_autox_result.json",
        "control": "socialai_autox_control.json",
    }
    parents = set()
    request_ids = set()
    prefix = AUTOX_TRANSACTION_DEVICE_ROOT + "/"
    for key, value in values.items():
        if not value.startswith(prefix):
            return False
        relative = value[len(prefix):]
        if relative.count("/") != 1 or ".." in relative.split("/"):
            return False
        directory, filename = relative.split("/", 1)
        if filename != names[key]:
            return False
        if not AUTOX_TRANSACTION_REQUEST_ID_RE.fullmatch(directory):
            return False
        parents.add(directory)
        request_ids.add(directory)
    return len(parents) == 1 and len(request_ids) == 1


def launch_autox_script(script_path, request_path, timeout=30, command_runner=None,
                        *, control_secret=None, result_path=None,
                        control_path=None):
    """Launch one hash-verified unique staged AutoX script.

    The historical fixed shared-script path is rejected.  The only accepted
    source is one unpredictable filename directly below the bridge scripts
    directory.  Verification and dispatch are serialized with every other
    device command under ``_DEVICE_COMMAND_LOCK``.
    """
    script = str(script_path or "")
    request = str(request_path or "")
    secret = str(control_secret or "")
    prefix = AUTOX_STAGED_SCRIPT_DEVICE_ROOT + "/"
    if not script.startswith(prefix):
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    script_name = script[len(prefix):]
    if (
        "/" in script_name
        or not AUTOX_STAGED_SCRIPT_NAME_RE.fullmatch(script_name)
    ):
        raise AutoXLaunchError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    if not _valid_autox_transaction_paths(
        request, result_path, control_path
    ):
        raise AutoXLaunchError("AUTOX_REQUEST_SOURCE_NOT_ALLOWED")
    if (
        ".." in script.split("/")
        or ".." in str(request).split("/")
        or ".." in str(result_path).split("/")
        or ".." in str(control_path).split("/")
    ):
        raise AutoXLaunchError("AUTOX_LAUNCH_PATH_INVALID")
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        raise AutoXLaunchError("AUTOX_CONTROL_SECRET_REQUIRED")

    with _DEVICE_COMMAND_LOCK:
        # This is the final local integrity boundary for the exact file that
        # Android is about to open.  The JS also hashes the file after
        # reading it and reports that identity in every signed result.
        verified = verify_staged_autox_picker_script(script)
        script_sha256 = str(verified.get("sha256") or "").lower()
        if script_sha256 != reviewed_picker_script_sha256():
            raise AutoXLaunchError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")

        argv = [
            "am",
            "start",
            "-n",
            AUTOX_RUN_ACTIVITY,
            "-d",
            f"file://{script}",
            "-t",
            AUTOX_SCRIPT_MIME,
            "--es",
            "request",
            request,
            "--es",
            "result",
            str(result_path),
            "--es",
            "control",
            str(control_path),
            "--es",
            AUTOX_SCRIPT_SOURCE_EXTRA,
            script,
            "--es",
            AUTOX_SCRIPT_SHA256_EXTRA,
            script_sha256,
            "--es",
            AUTOX_CONTROL_SECRET_EXTRA,
            secret,
        ]
        runner = command_runner or subprocess.run
        try:
            completed = runner(
                argv,
                capture_output=True,
                text=True,
                timeout=float(timeout),
                shell=False,
            )
        except subprocess.TimeoutExpired as error:
            raise AutoXLaunchError(
                f"AutoX script launch timed out after {timeout}s."
            ) from error
        except OSError as error:
            raise AutoXLaunchError(
                f"AutoX script launch failed: {type(error).__name__}"
            ) from error

        returncode = getattr(completed, "returncode", None)
        stdout = str(getattr(completed, "stdout", "") or "")
        stderr = str(getattr(completed, "stderr", "") or "")
        if returncode not in (None, 0):
            raise AutoXLaunchError(
                f"AutoX script launch failed with status {returncode}."
            )
        combined = f"{stdout}\n{stderr}".lower()
        if "error:" in combined or "exception" in combined:
            raise AutoXLaunchError("AutoX script launch was rejected by Android.")
        redacted_argv = list(argv)
        secret_index = redacted_argv.index(AUTOX_CONTROL_SECRET_EXTRA) + 1
        redacted_argv[secret_index] = "<redacted>"
        safe_stdout = stdout.replace(secret, "<redacted>")[:1000]
        safe_stderr = stderr.replace(secret, "<redacted>")[:1000]
        return {
            "ok": True,
            "argv": redacted_argv,
            "stdout": safe_stdout,
            "stderr": safe_stderr,
        }


def _exact_autox_script_intent(command):
    """Parse one exact AutoX script intent, or return ``None``.

    The legacy string command is accepted only when it names the audited
    component, JavaScript MIME type, script source and request source with no
    additional arguments. The returned paths are passed to
    :func:`launch_autox_script`, which revalidates them before argv dispatch.
    """
    try:
        tokens = shlex.split(str(command or "").strip())
    except ValueError as error:
        raise ShizukuCommandError(
            "Malformed AutoX script intent.", command=command
        ) from error
    if len(tokens) < 2 or tokens[0] != "am" or tokens[1] != "start":
        return None

    values = {"-n": None, "-d": None, "-t": None, "--es": None}
    index = 2
    while index < len(tokens):
        token = tokens[index]
        if token not in values or values[token] is not None or index + 1 >= len(tokens):
            raise ShizukuCommandError(
                "Malformed AutoX script intent.", command=command
            )
        if token == "--es":
            if index + 2 >= len(tokens) or tokens[index + 1] != "request":
                raise ShizukuCommandError(
                    "Malformed AutoX script intent.", command=command
                )
            values[token] = tokens[index + 2]
            index += 3
            continue
        values[token] = tokens[index + 1]
        index += 2
    if values["-n"] != AUTOX_RUN_ACTIVITY:
        raise ShizukuCommandError(
            "AutoX script intent component is not allowed.", command=command
        )
    if values["-t"] != AUTOX_SCRIPT_MIME:
        raise ShizukuCommandError(
            "AutoX script intent MIME type is not allowed.", command=command
        )
    script = values["-d"]
    if not isinstance(script, str) or not script.startswith("file://"):
        raise ShizukuCommandError(
            "AutoX script intent source is not allowed.", command=command
        )
    return script[len("file://"):], values["--es"]


def _exact_app_component_intent(command):
    """Parse one component-only app launch intent with no extra arguments."""
    try:
        tokens = shlex.split(str(command or "").strip())
    except ValueError as error:
        raise ShizukuCommandError(
            "Malformed app launch intent.", command=command
        ) from error
    if len(tokens) < 2 or tokens[0] != "am" or tokens[1] != "start":
        return None
    if len(tokens) == 4 and tokens[2] == "-n":
        component = tokens[3]
    elif len(tokens) == 5 and tokens[2] == "-W" and tokens[3] == "-n":
        component = tokens[4]
    else:
        return None
    if not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+/"
        r"[A-Za-z_.$][A-Za-z0-9_.$]*",
        component,
    ):
        raise ShizukuCommandError(
            "Malformed app launch component.", command=command
        )
    return component


def _numbers(command, count):
    parts = command.split()
    if len(parts) < count + 2:
        raise ShizukuCommandError(
            f"Malformed input command: {command}", command=command
        )
    values = []
    # Input commands are shaped as "input tap ..." or "input swipe ...";
    # both command words precede the numeric arguments.
    for part in parts[2:2 + count]:
        try:
            values.append(float(part) if "." in part else int(part))
        except ValueError as error:
            raise ShizukuCommandError(
                f"Malformed input command: {command}", command=command
            ) from error
    return values


def _setting_value(name, command, timeout):
    data = _agent_ok(
        _agent().system_settings([name]), command, timeout
    )
    value = (data.get("values") or {}).get(name)
    if value is None or value == -1:
        raise ShizukuOutputError(
            f"Rotation setting {name} could not be verified.",
            command=command,
        )
    return str(value)


def _exact_x_search_intent(command):
    """Return a printable query only for the exact supported X search intent."""
    match = re.fullmatch(
        r'am start -a android\.intent\.action\.VIEW -d "([^"]+)" -p com\.twitter\.android',
        str(command).strip(),
    )
    if not match:
        return None
    parsed = urllib.parse.urlsplit(match.group(1))
    if parsed.scheme != "https" or parsed.hostname != "x.com" or parsed.path != "/search" or parsed.fragment:
        return None
    values = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    if set(values) != {"q"} or len(values["q"]) != 1:
        return None
    query = values["q"][0].strip()
    if not query or len(query) > 100 or any(ord(char) < 32 for char in query):
        return None
    return query


def _dispatch(command, timeout):
    """Translate one bounded legacy command to AutoX accessibility APIs."""
    stripped = command.strip()
    lowered = stripped.lower()

    if lowered.startswith("dumpsys window") or lowered.startswith(
        "dumpsys activity"
    ):
        data = _agent_ok(_agent().foreground(), command, timeout)
        package = data.get("package")
        activity = data.get("activity")
        if not package:
            raise ShizukuOutputError(
                "Foreground package could not be verified.", command=command
            )
        component = f"{package}/{activity}" if activity else str(package)
        return f"mCurrentFocus={component}\nmFocusedApp={component}\n"

    if lowered.startswith("dumpsys input_method"):
        data = _agent_ok(_agent().keyboard_state(), command, timeout)
        visible = data.get("visible")
        if not isinstance(visible, bool):
            raise ShizukuOutputError(
                "Keyboard state could not be verified.", command=command
            )
        return f"mInputShown={'true' if visible else 'false'}\n"

    match = re.fullmatch(
        r"settings get system (accelerometer_rotation|user_rotation)",
        stripped,
    )
    if match:
        return _setting_value(match.group(1), command, timeout) + "\n"

    match = re.fullmatch(
        r"settings put system (accelerometer_rotation|user_rotation) (-?\d+)",
        stripped,
    )
    if match:
        name, wanted = match.group(1), match.group(2)
        if _setting_value(name, command, timeout) == wanted:
            return "OK\n"
        raise ShizukuCommandError(
            f"Cannot change {name} without elevated shell access.",
            command=command,
        )

    if lowered == "wm user-rotation lock 0":
        accelerometer = _setting_value(
            "accelerometer_rotation", command, timeout
        )
        user = _setting_value("user_rotation", command, timeout)
        if accelerometer == "0" and user == "0":
            return "OK\n"
        raise ShizukuCommandError(
            "Portrait rotation could not be verified.", command=command
        )

    match = re.search(r"-p\s+([A-Za-z][A-Za-z0-9_.]+)", stripped)
    if lowered.startswith("cmd package resolve-activity") and match:
        data = _agent_ok(
            _agent().resolve_launcher_component(match.group(1)),
            command,
            timeout,
        )
        component = data.get("component")
        if not component:
            raise ShizukuOutputError(
                "Launcher component could not be resolved.", command=command
            )
        return f"{component}\n"

    if lowered.startswith("am start") and AUTOX_RUN_ACTIVITY in stripped:
        exact = _exact_autox_script_intent(stripped)
        if exact is None:
            raise ShizukuCommandError(
                "Malformed AutoX script intent.", command=command
            )
        script_path, request_path = exact
        launch_autox_script(script_path, request_path, timeout=timeout)
        return "Status: ok\n"

    if lowered.startswith("am start"):
        # URL/data intents are not part of the AutoX device boundary. The
        # collection workflow must use its dedicated, bounded search controls;
        # arbitrary URL launch is rejected before accessibility is invoked.
        if "-d" in stripped:
            query = _exact_x_search_intent(stripped)
            if query is not None:
                _agent_ok(_agent().x_search(query), command, timeout)
                return "Status: ok\n"
            raise ShizukuCommandError(
                "URL intents are not allowed at the AutoX device boundary.",
                command=command,
            )

        # A component launch is accepted only when it is the installed
        # launcher component for one explicitly allowlisted package and the
        # intent contains no action, data, extras or other arguments. The
        # requested component is cross-checked before the bounded agent
        # resolves and starts that exact package launcher.
        component = _exact_app_component_intent(stripped)
        if component is None:
            raise ShizukuCommandError(
                "Unsupported or ambiguous app launch intent.", command=command
            )
        package = component.split("/", 1)[0]
        if package not in AUTOX_LAUNCH_PACKAGES:
            raise ShizukuCommandError(
                "App launch package is not allowed.", command=command
            )
        resolved = _agent_ok(
            _agent().resolve_launcher_component(package), command, timeout
        )
        if resolved.get("component") != component:
            raise ShizukuCommandError(
                "App launch component is not the installed launcher component.",
                command=command,
            )
        _agent_ok(_agent().launch_app(package), command, timeout)
        return "Status: ok\n"

    if lowered.startswith("input tap"):
        values = _numbers(stripped, 2)
        _agent_ok(_agent().tap(values[0], values[1]), command, timeout)
        return "OK\n"

    if lowered.startswith("input swipe"):
        values = _numbers(stripped, 5)
        _agent_ok(
            _agent().swipe(
                values[0], values[1], values[2], values[3], values[4]
            ),
            command,
            timeout,
        )
        return "OK\n"

    match = re.fullmatch(r"input keyevent (\d+)", stripped)
    if match and int(match.group(1)) == 4:
        _agent_ok(_agent().press("back"), command, timeout)
        return "OK\n"

    if lowered.startswith("screencap -p"):
        outcome = _agent_ok(
            _agent().capture_screen("/sdcard/socialai_zero_capture.png"),
            command,
            timeout,
        )
        try:
            raw = SHARED_SCREENSHOT.read_bytes()
        except OSError as error:
            raise ShizukuOutputError(
                "Screenshot was not accessible from Termux.", command=command
            ) from error
        digest = hashlib.sha256(raw).hexdigest()
        return f"{digest}  /sdcard/socialai_zero_capture.png\n"

    if lowered == (
        "uiautomator dump /sdcard/socialai_media_projection.xml "
        ">/dev/null 2>&1; cat /sdcard/socialai_media_projection.xml"
    ):
        data = _agent_ok(_agent().ui_hierarchy(), command, timeout)
        xml = data.get("xml")
        if not isinstance(xml, str) or not xml.strip():
            raise ShizukuOutputError(
                "MediaProjection hierarchy was empty.", command=command
            )
        return xml

    if lowered.startswith("rm -f") and "uiautomator dump" in lowered:
        data = _agent_ok(_agent().ui_hierarchy(), command, timeout)
        xml = data.get("xml")
        if not isinstance(xml, str) or not xml.strip():
            raise ShizukuOutputError(
                "UI hierarchy was empty.", command=command
            )
        SHARED_HIERARCHY.write_text(xml, encoding="utf-8")
        digest = hashlib.sha256(xml.encode("utf-8")).hexdigest()
        return f"{digest}  {HIERARCHY_DUMP_PATH}\n{xml}\n"

    if lowered.startswith("content query"):
        # Preserve the caller's display-name filter. The AutoX adapter filters
        # in-process, so dropping the predicate here would return the whole
        # media table and make single-row verification impossible.
        wanted = None
        where_match = re.search(r"_display_name\s*=\s*'([^']+)'", stripped)
        if where_match:
            wanted = where_match.group(1)
        data = _agent_ok(_agent().media_query(wanted), command, timeout)
        lines = []
        for row in data.get("rows") or []:
            if not isinstance(row, dict):
                continue
            fields = [f"{key}={value}" for key, value in sorted(row.items())]
            lines.append("Row: " + ", ".join(fields))
        return "\n".join(lines) + ("\n" if lines else "")

    if lowered.startswith("content insert"):
        # Route MediaStore inserts through the bounded AutoX media_insert
        # operation. It copies the isolated source into the album and applies
        # the IS_PENDING 1->0 transition that Android requires for visibility.
        if "content://media/external/images/media" not in stripped:
            raise ShizukuCommandError(
                "Unsupported content insert target.", command=command
            )
        binds = {}
        for bind in re.finditer(
            r"--bind\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[a-z]\s*:\s*(.*?)"
            r"(?=\s+--bind\s+|$)",
            stripped,
        ):
            binds[bind.group(1)] = bind.group(2).strip()
        source_path = binds.get("_data")
        display_name = binds.get("_display_name")
        if not source_path or not display_name:
            raise ShizukuCommandError(
                "Malformed content insert command.", command=command
            )
        _agent_ok(
            _agent().media_insert(
                source_path,
                display_name=display_name,
                relative_path=binds.get("relative_path", "Pictures/SocialAI-Zero"),
                mime_type=binds.get("mime_type", "image/png"),
            ),
            command,
            timeout,
        )
        return "OK\n"

    raise ShizukuCommandError(
        f"Unsupported device command after Shizuku migration: {command}",
        command=command,
    )


# ----------------------------------------------------------------------
# Shizuku / rish privileged transport
# ----------------------------------------------------------------------

_FORBIDDEN_RISH_TOKENS = (
    "keyevent 26",
    "keyevent keycode_power",
    "keyevent keycode_sleep",
    "input keyevent 26",
    "input keyevent keycode_power",
    "input keyevent keycode_sleep",
)


def _reject_forbidden_rish_command(command):
    """Never allow a power-toggle or sleep keyevent through rish."""
    lowered = str(command or "").strip().lower()
    for token in _FORBIDDEN_RISH_TOKENS:
        if token in lowered:
            raise ShizukuCommandError(
                f"Forbidden privileged keyevent refused: {token}",
                command=command,
            )


def _terminate_process_group(process):
    """Kill the whole rish session and reap it.

    ``subprocess.run`` only kills the direct shell child; the real
    app_process/rish grandchild can survive as an orphan and keep a binder
    request stuck. Every rish process therefore starts a new session and is
    cleaned up as a group.
    """
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except Exception:
            pass

    try:
        process.communicate(timeout=5)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=5)
        except Exception:
            pass


def _invoke_rish(command, timeout):
    """Run exactly one bounded, absolute-path rish process.

    This does not start, configure, grant permission to, or otherwise bypass
    Shizuku. It only invokes an already-authorized wrapper and fails closed.
    """
    if not RISH.is_file():
        raise FileNotFoundError(f"Shizuku rish not found: {RISH}")
    if not os.access(str(RISH), os.X_OK):
        raise ShizukuUnavailableError(
            f"Shizuku rish is not executable: {RISH}", command=command
        )
    _reject_forbidden_rish_command(command)

    started = time.monotonic()
    args = [str(RISH), "-c", command]
    try:
        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Shizuku rish not found: {RISH}") from error
    except OSError as error:
        raise ShizukuUnavailableError(
            f"Could not start Shizuku rish: {type(error).__name__}",
            command=command,
        ) from error

    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        partial_stdout = _safe_output(error.stdout)
        partial_stderr = _safe_output(error.stderr)
        _terminate_process_group(process)
        elapsed_ms = round((time.monotonic() - started) * 1000)
        raise ShizukuTimeoutError(
            f"Shizuku command timed out after {timeout}s: {command}",
            command=command,
            timeout=timeout,
            stdout=partial_stdout,
            stderr=partial_stderr,
            elapsed_ms=elapsed_ms,
        ) from error
    except BaseException:
        _terminate_process_group(process)
        raise

    return RishInvocation(
        command=command,
        returncode=process.returncode,
        stdout=_safe_output(stdout),
        stderr=_safe_output(stderr),
        elapsed_ms=round((time.monotonic() - started) * 1000),
    )


def _run_rish(command, timeout=30):
    """Run one rish command, serialized and classified.

    Input dispatch is never retried here; only explicitly read-only callers
    use :func:`_run_rish_read_only`.
    """
    if not isinstance(command, str) or not command.strip():
        raise ValueError("rish command must be a non-empty string.")
    if type(timeout) not in (int, float) or timeout <= 0:
        raise ValueError("rish timeout must be a positive number.")

    with _RISH_LOCK:
        invocation = _invoke_rish(command, timeout)
    return _raise_for_invocation(invocation)


def _run_rish_read_only(command, timeout=15, max_attempts=None):
    """Run a read-only rish command with one bounded transient retry."""
    allowed = (
        RISH_READ_ONLY_MAX_ATTEMPTS
        if max_attempts is None
        else max(1, min(int(max_attempts), RISH_READ_ONLY_MAX_ATTEMPTS))
    )
    last_error = None
    for attempt in range(1, allowed + 1):
        try:
            return _run_rish(command, timeout=timeout)
        except (ShizukuUnavailableError, ShizukuTimeoutError) as error:
            last_error = error
            error.attempts = attempt
            if attempt >= allowed:
                break
            time.sleep(RISH_RETRY_DELAY_SECONDS)
    raise last_error


def _probe_shizuku(command_runner=None, timeout=15):
    """Fail-closed probe of executable, package, service and authorization.

    A single bounded command checks both the installed official package and
    the exact marker. The marker can only be produced when the service is
    reachable and Termux is authorized. No dialog or grant is automated.
    """
    if command_runner is None:
        command_runner = _run_rish_read_only
    result = {
        "ok": False,
        "error_code": None,
        "transport": "shizuku_rish",
        "rish_path_present": bool(RISH.is_file()),
        "rish_executable": bool(RISH.is_file()) and os.access(str(RISH), os.X_OK),
        "package_installed": False,
        "service_available": False,
        "authorized": False,
        "marker_verified": False,
    }
    if not result["rish_path_present"]:
        result["error_code"] = "SHIZUKU_RISH_MISSING"
        return result
    if not result["rish_executable"]:
        result["error_code"] = "SHIZUKU_RISH_NOT_EXECUTABLE"
        return result

    command = (
        f"pm list packages {SHIZUKU_PACKAGE} && "
        f"echo {RISH_PROBE_MARKER}"
    )
    try:
        output = command_runner(command, timeout=timeout)
    except ShizukuAuthorizationError:
        result["error_code"] = "SHIZUKU_UNAUTHORIZED"
        return result
    except ShizukuTimeoutError:
        result["error_code"] = "SHIZUKU_TIMEOUT"
        return result
    except ShizukuUnavailableError as error:
        result["error_code"] = (
            "SHIZUKU_UNAUTHORIZED"
            if error.kind == "authorization_denied"
            else "SHIZUKU_UNAVAILABLE"
        )
        return result
    except Exception:
        result["error_code"] = "SHIZUKU_UNAVAILABLE"
        return result

    text = _as_text(output)
    result["package_installed"] = f"package:{SHIZUKU_PACKAGE}" in text
    result["marker_verified"] = RISH_PROBE_MARKER in text
    auth_marker = _authorization_marker(text)
    result["service_available"] = result["marker_verified"]
    result["authorized"] = result["marker_verified"] and auth_marker is None

    if auth_marker is not None:
        result["error_code"] = "SHIZUKU_UNAUTHORIZED"
    elif not result["package_installed"]:
        result["error_code"] = "SHIZUKU_PACKAGE_NOT_FOUND"
    elif not result["marker_verified"]:
        result["error_code"] = "SHIZUKU_UNAVAILABLE"
    else:
        result["ok"] = True
    return result


def _is_privileged_command(command):
    """Return True when a legacy command must use Shizuku/rish.

    UI interaction (tap/swipe/back), hierarchy capture, MediaStore reads and
    app launches stay with the bounded AutoX adapter. Power/display, settings,
    window/activity diagnostics, package diagnostics and system commands use
    the privileged transport. Wake keyevents are privileged; Back is a UI
    navigation action and stays with AutoX.
    """
    stripped = str(command or "").strip()
    lowered = stripped.lower()
    if lowered.startswith((
        "dumpsys ", "settings ", "wm ", "pm ", "screencap ",
        "cmd package ", "cmd window ", "cmd deviceidle ", "cmd activity ",
    )):
        return True
    if lowered.startswith("input keyevent "):
        parts = lowered.split()
        token = parts[2] if len(parts) >= 3 else ""
        return token not in ("4", "keycode_back")
    return False


def _invoke_device_command(command, timeout):
    """Run one bounded device command through the correct transport.

    Privileged commands use Shizuku/rish. Application-level UI operations stay
    with the bounded AutoX accessibility adapter.
    """
    if _is_privileged_command(command):
        return _invoke_rish(command, timeout)
    started = time.monotonic()
    output = _dispatch(command, timeout)
    return DeviceInvocation(
        command=command,
        returncode=0,
        stdout=_as_text(output),
        stderr="",
        elapsed_ms=round((time.monotonic() - started) * 1000),
    )


def _run_device_command(command, timeout=30):
    """Run one serialized, classified command through the hybrid transport.

    Privileged commands use bounded Shizuku/rish; application-level UI
    operations use AutoX accessibility. The function name is retained as the
    compatibility seam for existing call sites.
    """
    if not isinstance(command, str) or not command.strip():
        raise ValueError("device command must be a non-empty string.")
    if type(timeout) not in (int, float) or timeout <= 0:
        raise ValueError("device timeout must be a positive number.")

    with _DEVICE_COMMAND_LOCK:
        invocation = _invoke_device_command(command, timeout)
    return _raise_for_invocation(invocation)


def query_media_store(display_name=None):
    """Query MediaStore images through the bounded AutoX agent.

    The display name is passed as structured agent data, never interpolated
    into a shell command. Results are returned unchanged for Python-side
    identity checks.
    """
    command = "autox.media_query"
    with _DEVICE_COMMAND_LOCK:
        data = _agent_ok(
            _agent().media_query(display_name), command, 20
        )
    rows = data.get("rows")
    if not isinstance(rows, list):
        raise ShizukuOutputError(
            "MediaStore query returned no verifiable rows.", command=command
        )
    return rows


def _run_device_command_read_only(command, timeout=15, max_attempts=None):
    """Run a read-only device command with one bounded transient retry.

    Only classified transport failures are retried. Command failures and
    partial/malformed output are returned/propagated so callers fail closed.
    """
    allowed = (
        DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS
        if max_attempts is None
        else max(1, min(int(max_attempts), DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS))
    )
    last_error = None
    for attempt in range(1, allowed + 1):
        try:
            return _run_device_command(command, timeout=timeout)
        except (ShizukuUnavailableError, ShizukuTimeoutError) as error:
            last_error = error
            error.attempts = attempt
            if attempt >= allowed:
                break
            time.sleep(DEVICE_COMMAND_RETRY_DELAY_SECONDS)
    raise last_error


class ScreenshotCaptureError(RuntimeError):
    """Structured screenshot failure. Never contains screen content."""

    def __init__(self, error_code, message, *, path=None):
        super().__init__(message)
        self.error_code = str(error_code)
        self.path = None if path is None else str(path)


def _validate_captured_screenshot(path):
    """Fail closed unless the screenshot file is a real readable image."""
    target = Path(path)
    if not target.is_file():
        raise ScreenshotCaptureError(
            "SCREENSHOT_FILE_MISSING", "Screenshot file missing.", path=target
        )
    size = target.stat().st_size
    if size < 128:
        raise ScreenshotCaptureError(
            "SCREENSHOT_FILE_INVALID", "Screenshot file too small.", path=target
        )
    try:
        with Image.open(target) as image:
            image.verify()
    except Exception as error:
        raise ScreenshotCaptureError(
            "SCREENSHOT_DECODE_FAILED",
            f"Screenshot decode failed: {type(error).__name__}",
            path=target,
        ) from error
    with Image.open(target) as image:
        width, height = image.size
        fmt = (image.format or "").upper()
        mode = image.mode
    if fmt != "PNG":
        raise ScreenshotCaptureError(
            "SCREENSHOT_FORMAT_INVALID",
            f"Screenshot format invalid: {fmt or 'UNKNOWN'}",
            path=target,
        )
    if width < 100 or height < 100:
        raise ScreenshotCaptureError(
            "SCREENSHOT_DIMENSIONS_INVALID",
            "Screenshot dimensions invalid.",
            path=target,
        )
    return {
        "ok": True,
        "path": str(target),
        "size_bytes": size,
        "width": width,
        "height": height,
        "format": fmt,
        "mode": mode,
    }


def capture_screen(destination=None, timeout=45):
    """Capture one screenshot through the historical Shizuku/rish command.

    The exact recovered command and digest check are retained. Live operator
    validation on this device passed a real rish ``screencap`` PNG through
    ``_validate_captured_screenshot`` (signature, size, PIL verify, format,
    dimensions, digest match, cleanup). ``SHIZUKU_SCREENSHOT_VALIDATED`` is
    True, but per-call transport errors are still classified and this function
    still fails closed unless digest and PNG validation pass. No hierarchy is
    ever treated as visual proof. No AutoX screenshot-permission route.
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(destination) if destination else (OUTPUT_DIR / "latest_screen.png")
    if target.suffix.lower() != ".png":
        raise ScreenshotCaptureError(
            "INVALID_SCREENSHOT_PATH", "Screenshot path must end with .png.", path=target
        )
    target.parent.mkdir(parents=True, exist_ok=True)

    command = SHIZUKU_SCREENSHOT_COMMAND
    with _DEVICE_COMMAND_LOCK:
        invocation = _invoke_device_command(command, timeout)
        # Classification happens even while capture is blocked so a failed or
        # unauthorized transport is never reported as a screenshot problem.
        combined = _raise_for_invocation(invocation)
        if SHIZUKU_SCREENSHOT_VALIDATED is not True:
            raise ScreenshotCaptureError(
                "SCREENSHOT_TRANSPORT_BLOCKED",
                "Screenshot capture requires operator revalidation of "
                f"{SHIZUKU_SCREENSHOT_COMMAND!r}.",
                path=target,
            )

        reported = _first_digest(combined)
        if reported is None:
            raise ShizukuOutputError(
                "Screenshot digest missing from capture output.",
                command=command,
                returncode=invocation.returncode,
                stdout=invocation.stdout,
                stderr=invocation.stderr,
                elapsed_ms=invocation.elapsed_ms,
            )
        try:
            raw = SHARED_SCREENSHOT.read_bytes()
        except OSError as error:
            raise FileNotFoundError(
                "Screenshot was not accessible from Termux."
            ) from error
        if hashlib.sha256(raw).hexdigest() != reported:
            raise RuntimeError(
                "Screenshot evidence changed during capture (digest mismatch)."
            )
        target.write_bytes(raw)

    info = _validate_captured_screenshot(target)
    print("Screenshot captured successfully.")
    print("Resolution:", (info["width"], info["height"]))
    print("Format:", info["format"])
    print("Saved:", target)
    return target


X_PACKAGE = "com.twitter.android"


def _guarded_input(command, timeout=30):
    """Validate X foreground immediately before dispatching one input command.

    The serialization lock is held across validation and dispatch so no
    other in-process device command can interleave with this input. Zero
    input is sent when validation fails, and a failed dispatch is never
    retried. The validator is injectable so tests stay hermetic.
    """
    with _DEVICE_COMMAND_LOCK:
        FOREGROUND_VALIDATOR()
        return _run_device_command(command, timeout=timeout)


def tap_at_coordinates(x, y, timeout=15):
    """Tap at XML-derived coordinates through the guarded input path.

    Coordinates are (x, y) centers of an XML node's [left,top][right,bottom]
    bounds, computed by xml_automation before this call. Validation happens
    immediately before dispatch; the result is returned raw.
    """
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        raise ValueError("tap coordinates must be numbers.")
    return _guarded_input(f"input tap {x} {y}", timeout=timeout)


PACKAGE_NAME_PATTERN = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$"
)
ACTIVITY_NAME_PATTERN = re.compile(
    r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*$"
)
COMPONENT_PATTERN = re.compile(
    r"^([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+)/"
    r"([A-Za-z_.$][A-Za-z0-9_.$]*)$"
)


class OrientationLockError(RuntimeError):
    """Raised when auto-rotate cannot be disabled and portrait locked."""


def _read_rotation_setting(name, read_attempts=3):
    """Read one rotation setting, retrying transient empty output only.

    Empty output is never accepted as verification. A non-empty value is
    returned as-is; the caller still requires it to be exactly "0".
    """
    for attempt in range(read_attempts):
        value = _run_device_command_read_only(
            f"settings get system {name}", timeout=15
        )
        if isinstance(value, str):
            value = value.strip()
            if value:
                return value
        if attempt < read_attempts - 1:
            time.sleep(0.2)
    return ""


def _read_rotation_settings():
    """Read the two rotation settings, treating non-text output as empty."""
    return (
        _read_rotation_setting("accelerometer_rotation"),
        _read_rotation_setting("user_rotation"),
    )


_WM_USER_ROTATION_PORTRAIT = "lock 0"
_WM_FIXED_TO_USER_ROTATION_ENABLED = "enabled"


def _apply_wm_user_rotation_lock():
    """Lock WindowManager's user rotation mode to portrait (``wm lock 0``).

    Measured live on this device (Android 13, Project Elixir): the
    ``wm user-rotation lock 0`` command couples the WindowManager user
    rotation mode to portrait and to the Auto-rotate setting
    (``accelerometer_rotation=0``). Phase 3/4 live measurements showed
    it persists across app switches between Termux, X, and Meta
    Business Suite. This is the historical privileged Shizuku operation;
    failures propagate so ``ensure_auto_rotate_disabled`` retries.
    """
    _run_device_command("wm user-rotation lock 0", timeout=15)


def _apply_wm_fixed_to_user_rotation():
    """Fix display rotation to the user rotation (``wm fixed-to-user``).

    Live measurement on this device showed that any external writer of
    ``settings put system accelerometer_rotation 1`` immediately flips
    ``wm user-rotation`` from ``lock 0`` to ``free``
    (``mUserRotationMode=USER_ROTATION_FREE``). The non-persistent
    user-rotation lock alone therefore cannot survive the ROM or any
    other actor re-enabling auto-rotate. Enabling
    ``fixed-to-user-rotation`` keeps ``mFixedToUserRotation=true`` and
    the display at the user rotation even in ``USER_ROTATION_FREE``
    mode, so portrait is preserved without polling.
    """
    _run_device_command("wm fixed-to-user-rotation enabled", timeout=15)


def _read_wm_rotation_state(read_attempts=3):
    """Read back the WindowManager user/fixed rotation state.

    Empty output is never accepted as verification: the caller requires
    ``wm user-rotation`` == ``lock 0`` and
    ``wm fixed-to-user-rotation`` == ``enabled``.
    """
    values = []
    for command in ("wm user-rotation", "wm fixed-to-user-rotation"):
        value = ""
        for attempt in range(read_attempts):
            output = _run_device_command_read_only(command, timeout=15)
            if isinstance(output, str):
                output = output.strip()
                if output:
                    value = output
                    break
            if attempt < read_attempts - 1:
                time.sleep(0.2)
        values.append(value)
    return values[0], values[1]


def ensure_auto_rotate_disabled():
    """Disable Android auto-rotate and lock portrait through Shizuku/rish.

    This intentionally changes global Android system settings. The ROM used
    for SocialAI Zero defaults auto-rotate to ON, so portrait is enforced
    before and after every app launch instead of relying on initial state.
    Transient Shizuku/rish failures and failed read-back verification get one
    bounded retry. An unlocked or unverified orientation always fails closed.

    Two WindowManager layers are required. ``wm user-rotation lock 0`` sets
    the portrait mode, but any later ``settings put system
    accelerometer_rotation 1`` (ROM, monkey, or another app) flips the mode
    back to ``USER_ROTATION_FREE``. ``wm fixed-to-user-rotation enabled``
    keeps the display at the user rotation even in free mode, so the lock
    does not depend on no other actor touching the auto-rotate setting.
    """
    last_error = None
    for attempt in (1, 2):
        try:
            _run_device_command(
                "settings put system accelerometer_rotation 0", timeout=15
            )
            _run_device_command(
                "settings put system user_rotation 0", timeout=15
            )
            accelerometer, user = _read_rotation_settings()
            if accelerometer == "0" and user == "0":
                _apply_wm_user_rotation_lock()
                _apply_wm_fixed_to_user_rotation()
                wm_user, wm_fixed = _read_wm_rotation_state()
                if (
                    wm_user == _WM_USER_ROTATION_PORTRAIT
                    and wm_fixed == _WM_FIXED_TO_USER_ROTATION_ENABLED
                ):
                    return {
                        "accelerometer_rotation": accelerometer,
                        "user_rotation": user,
                        "attempts": attempt,
                        "portrait_verified": True,
                        "wm_user_rotation_locked": True,
                        "wm_user_rotation": wm_user,
                        "wm_fixed_to_user_rotation": wm_fixed,
                        "transport": "shizuku_rish",
                    }
                last_error = (
                    "WindowManager portrait lock did not verify: "
                    f"wm_user_rotation={wm_user!r}, "
                    f"wm_fixed_to_user_rotation={wm_fixed!r}"
                )
            else:
                last_error = (
                    "rotation settings did not verify: "
                    f"accelerometer_rotation={accelerometer!r}, "
                    f"user_rotation={user!r}"
                )
        except Exception as error:
            last_error = f"{type(error).__name__}: {error}"
        if attempt == 1:
            time.sleep(0.5)
    raise OrientationLockError(
        "Could not disable auto-rotate and lock portrait after 2 attempts: "
        f"{last_error}"
    )


def validate_package_name(package):
    """Validate an Android package name before using it in a shell command."""
    if not isinstance(package, str):
        raise ValueError("Android package name must be a string.")
    if len(package) > 255 or not PACKAGE_NAME_PATTERN.fullmatch(package):
        raise ValueError(f"Invalid Android package name: {package!r}")
    return package


def resolve_launcher_component(package):
    """Resolve a package's launcher activity for a monkey-free launch.

    The ROM's monkey launch path re-enables auto-rotate
    (accelerometer_rotation=1) even when the setting was 0, so the
    launcher activity is resolved explicitly and started with `am start`.
    """
    package = validate_package_name(package)
    command = (
        "cmd package resolve-activity --brief "
        "-a android.intent.action.MAIN "
        "-c android.intent.category.LAUNCHER "
        f"-p {package}"
    )
    output = _run_device_command_read_only(command, timeout=20)
    component = None
    for line in reversed(output.splitlines()):
        candidate = line.strip()
        if COMPONENT_PATTERN.fullmatch(candidate):
            component = candidate
            break
    if component is None:
        raise RuntimeError(
            f"Could not resolve a launcher activity for {package}: "
            f"{output.strip()[:300]}"
        )

    resolved_package, activity = component.split("/", 1)
    if resolved_package != package:
        raise RuntimeError(
            f"Launcher resolution for {package} returned {component}."
        )
    if activity.startswith("."):
        activity = package + activity
    elif "." not in activity:
        activity = package + "." + activity
    if not ACTIVITY_NAME_PATTERN.fullmatch(activity):
        raise ValueError(
            f"Invalid launcher activity for {package}: {activity!r}"
        )
    return f"{package}/{activity}"


def launch_app(package):
    """Launch an Android app with rotation protection before and after.

    monkey is deliberately not used: on this ROM its launch path
    re-enables auto-rotate (accelerometer_rotation=1) even when the
    setting was 0. The launcher activity is resolved explicitly and
    started with `am start -W`, which was verified not to change the
    rotation settings. Rotation is disabled and verified before the
    switch and again after the launch completes. Raises
    OrientationLockError when rotation cannot be enforced and
    RuntimeError when resolution or launch fails.
    """
    package = validate_package_name(package)
    ensure_auto_rotate_disabled()
    component = resolve_launcher_component(package)
    output = _run_device_command(f"am start -W -n {component}", timeout=30)
    lowered = output.lower()
    if (
        "error:" in lowered
        or "unable to resolve" in lowered
        or "exception" in lowered
    ):
        raise RuntimeError(
            f"App launch failed for {package}: {output.strip()[:300]}"
        )
    if "status: ok" not in lowered:
        raise RuntimeError(
            f"App launch did not complete for {package}: "
            f"{output.strip()[:300]}"
        )
    rotation = ensure_auto_rotate_disabled()
    return {
        "package": package,
        "component": component,
        "launched": True,
        "rotation": rotation,
    }


HIERARCHY_DUMP_PATH = "/sdcard/socialai_zero_ui.xml"
SHARED_HIERARCHY = Path.home() / "storage" / "shared" / "socialai_zero_ui.xml"

_HIERARCHY_XML_RE = re.compile(r"<hierarchy[\s\S]*?</hierarchy>")
_HIERARCHY_BOUNDS_RE = re.compile(
    r"\[-?\d+,-?\d+\]\[-?\d+,-?\d+\]"
)
HIERARCHY_CAPTURE_MAX_ATTEMPTS = 2


def _valid_hierarchy_xml(xml):
    """True only for a complete, parseable hierarchy with real bounds.

    rish truncation can cut a node attribute while still leaving the
    opening and closing document tags, which makes a regex extraction look
    valid. ElementTree parsing plus at least one bounded node rejects that
    invalid output instead of treating it as evidence.
    """
    if not isinstance(xml, str) or not xml.strip():
        return False
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, ValueError):
        return False
    if root.tag != "hierarchy":
        return False
    nodes = list(root.iter("node"))
    if not nodes:
        return False
    return any(
        _HIERARCHY_BOUNDS_RE.search(node.get("bounds", "") or "")
        for node in nodes
    )


def _extract_hierarchy_xml(output):
    """Extract the ``<hierarchy>...</hierarchy>`` document from rish output."""
    if not isinstance(output, str):
        return None
    match = _HIERARCHY_XML_RE.search(output)
    if not match:
        return None
    start = match.start()
    declaration = re.search(r"<\?xml[^>]*\?>", output[:start])
    if declaration:
        start = declaration.start()
    return output[start:match.end()].strip()


def _capture_ui_hierarchy_raw(timeout=30,
                         max_attempts=HIERARCHY_CAPTURE_MAX_ATTEMPTS):
    """Capture and VALIDATE the Android UI hierarchy XML.

    Uses ``uiautomator dump`` plus ``cat`` so the output is deterministic
    across ROMs and never uses ``monkey``. A document is accepted only when
    it parses as ``<hierarchy>`` and contains at least one node with real
    bounds; truncated mid-node output is never used as evidence. Invalid
    output and transient transport failures get one bounded retry.

    Live-device evidence (2026-11-23): rish output truncates the START of
    large hierarchy documents, losing the ``<hierarchy>`` opening tag.
    The dumped file on shared storage is complete, so we read it directly
    *only* when its digest matches the digest reported by the same rish
    command. This avoids both 1-second mtime granularity and a race where
    another app swaps the world-writable shared file after the dump.
    The rish ``cat`` output remains the fallback for small hierarchies.
    """
    allowed = max(
        1, min(int(max_attempts), HIERARCHY_CAPTURE_MAX_ATTEMPTS)
    )
    last_error = None
    for attempt in range(1, allowed + 1):
        try:
            output = _run_device_command(
                f"rm -f {HIERARCHY_DUMP_PATH} && "
                f"uiautomator dump {HIERARCHY_DUMP_PATH} && "
                f"sha256sum {HIERARCHY_DUMP_PATH} && "
                f"cat {HIERARCHY_DUMP_PATH}",
                timeout=timeout,
            )
        except (ShizukuUnavailableError, ShizukuTimeoutError) as error:
            last_error = error
            error.attempts = attempt
            if attempt < allowed:
                time.sleep(DEVICE_COMMAND_RETRY_DELAY_SECONDS)
                continue
            raise

        reported = _first_digest(output)
        if reported is not None:
            try:
                raw = SHARED_HIERARCHY.read_bytes()
            except OSError:
                raw = None
            if raw is not None and hashlib.sha256(raw).hexdigest() == reported:
                shared_xml = _extract_hierarchy_xml(
                    raw.decode("utf-8", errors="replace")
                )
                if _valid_hierarchy_xml(shared_xml):
                    return shared_xml

        xml = _extract_hierarchy_xml(output)
        if _valid_hierarchy_xml(xml):
            return xml

        raw_output = (output or "").strip()
        last_error = ShizukuOutputError(
            "Could not capture a complete Android UI hierarchy: "
            f"{raw_output[:300]!r}",
            stdout=raw_output,
        )
        last_error.attempts = attempt
        if attempt < allowed:
            time.sleep(DEVICE_COMMAND_RETRY_DELAY_SECONDS)

    raise last_error


def _supplement_selected_states(xml):
    """Replace ``xml`` with the Shizuku platform dump when it carries the
    selected states the primary (AutoX) capture omits.

    AutoX accessibility hierarchies omit ``selected`` on tab nodes, so any
    caller proving X Latest selection from a plain capture would always
    fail. Only a visible search tab row with no selected tab triggers the
    platform read; every failure falls back to the primary capture.
    """
    try:
        tabs = find_search_tabs(xml)
    except Exception:
        return xml
    if not tabs or any(tab["selected"] for tab in tabs):
        return xml
    reader = PLATFORM_SELECTION_READER
    if not reader:
        return xml
    try:
        platform_xml = reader()
    except (ShizukuError, OSError, RuntimeError):
        return xml
    if platform_xml and _search_results_present(platform_xml):
        return platform_xml
    return xml


def capture_ui_hierarchy(timeout=30,
                         max_attempts=HIERARCHY_CAPTURE_MAX_ATTEMPTS):
    """Capture a validated hierarchy, supplementing omitted tab states."""
    xml = _capture_ui_hierarchy_raw(timeout=timeout, max_attempts=max_attempts)
    return _supplement_selected_states(xml)


def launch_x():
    launch_app(X_PACKAGE)
    print("X launch command completed.")


def launch_x_and_capture():
    launch_app(X_PACKAGE)
    time.sleep(3)
    destination = capture_screen()
    print("X launch and screenshot capture completed.")
    return destination


def scroll_x_and_capture(start_x=540, start_y=1900, end_x=540,
                         end_y=700, duration_ms=500):
    """Swipe the already-open X feed and capture; never relaunches.

    Relaunching X on every scroll (the old behavior) reset the feed and
    made repeated screens indistinguishable from progress. Continuation
    scrolling must stay on the current screen.
    """
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    _guarded_input(
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    time.sleep(2)
    destination = capture_screen()
    print("X scrolled and captured (no relaunch).")
    return destination



def _button_region_unchanged(first_path, second_path, button):
    """Compare only the Show more area, ignoring unrelated animations."""
    padding_x = 120
    padding_y = 80

    with Image.open(first_path) as first_image, Image.open(
        second_path
    ) as second_image:
        if first_image.size != second_image.size:
            return False

        width, height = first_image.size
        left = max(0, int(button["left"]) - padding_x)
        top = max(0, int(button["top"]) - padding_y)
        right = min(width, int(button["right"]) + padding_x)
        bottom = min(height, int(button["bottom"]) + padding_y)
        box = (left, top, right, bottom)

        first_region = first_image.convert("RGB").crop(box)
        second_region = second_image.convert("RGB").crop(box)

        return first_region.tobytes() == second_region.tobytes()


def expand_x_post_and_capture(candidate, screenshot_path=None, dry_run=True):
    """Verify the live X screen twice before using fresh Show more coordinates."""
    if not isinstance(candidate, dict):
        raise TypeError("Candidate must be a dictionary.")

    if candidate.get("source_type") == "ARTICLE_CARD":
        raise ValueError("Article cards cannot be expanded as X posts.")

    score = candidate.get("relevance_score")
    final_candidate = type(score) in (int, float) and score >= 35
    expansion_candidate = (
        candidate.get("expansion_eligible") is True
        and type(score) in (int, float)
        and score >= 10
    )
    if not (final_candidate or expansion_candidate):
        raise ValueError("Candidate is not eligible for expansion.")

    if candidate.get("is_likely_ad") or candidate.get("is_likely_spam"):
        raise ValueError("Ads and spam cannot be expanded.")

    original_button = candidate.get("show_more")
    if not isinstance(original_button, dict):
        raise ValueError("No detected Show more button is attached to this candidate.")

    required = (
        "left", "top", "right", "bottom",
        "center_x", "center_y", "confidence"
    )
    if any(key not in original_button for key in required):
        raise ValueError("Button metadata is incomplete.")

    for key in required:
        value = original_button[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"Invalid button coordinate or confidence: {key}")

    if original_button["confidence"] < 70:
        raise ValueError("Button detection confidence is below 70.")

    expected_hash = candidate.get("screenshot_sha256")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise ValueError("Candidate has no valid screenshot fingerprint.")

    original_path = (
        Path(screenshot_path)
        if screenshot_path
        else OUTPUT_DIR / "latest_screen.png"
    )
    if not original_path.is_file():
        raise FileNotFoundError(f"Screenshot not found: {original_path}")

    original_hash = hashlib.sha256(original_path.read_bytes()).hexdigest()
    if original_hash != expected_hash:
        raise ValueError(
            "Original screenshot changed since analysis; refusing stale candidate."
        )

    def normalize(value):
        return " ".join(
            re.sub(r"[^a-z0-9@]+", " ", str(value).lower()).split()
        )

    def author_matches(old_author, new_author):
        old_handle = re.search(r"@[a-z0-9_]+", str(old_author).lower())
        new_handle = re.search(r"@[a-z0-9_]+", str(new_author).lower())

        if old_handle and new_handle:
            return old_handle.group(0) == new_handle.group(0)

        return difflib.SequenceMatcher(
            None, normalize(old_author), normalize(new_author)
        ).ratio() >= 0.88

    def text_matches(old_text, new_text):
        old_text = normalize(old_text)
        new_text = normalize(new_text)

        if min(len(old_text), len(new_text)) < 40:
            return False

        similarity = difflib.SequenceMatcher(
            None, old_text, new_text
        ).ratio()

        return similarity >= 0.72

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Local import avoids the android_control/post_detector import cycle.
    from post_detector import analyze

    print("Capturing current X screen without relaunching...")
    first_capture = capture_screen()

    verification_path = OUTPUT_DIR / "expansion_verification.png"
    shutil.copy2(first_capture, verification_path)

    print("\nAnalyzing fresh screen in dry-run mode...")
    fresh_analysis = analyze(
        verification_path,
        dry_run=True,
        return_details=True,
    )

    # Verify against every detected post, not only fresh expansion candidates.
    # OCR can lower a post's score between captures while the post and button
    # are still visibly unchanged.
    fresh_posts = fresh_analysis.get("posts")
    if fresh_posts is None:
        fresh_posts = fresh_analysis.get("expansion_candidates", [])

    matches = []
    for fresh in fresh_posts:
        if not author_matches(candidate.get("author"), fresh.get("author")):
            continue

        if not text_matches(candidate.get("text"), fresh.get("text")):
            continue

        fresh_button = fresh.get("show_more")
        if not isinstance(fresh_button, dict):
            continue

        if fresh_button.get("confidence", 0) < 70:
            continue

        dx = abs(
            fresh_button["center_x"] - original_button["center_x"]
        )
        dy = abs(
            fresh_button["center_y"] - original_button["center_y"]
        )

        if dx <= 40 and dy <= 40:
            matches.append(fresh)

    if len(matches) != 1:
        raise RuntimeError(
            "Fresh-screen verification failed: expected exactly one "
            f"matching post and button, found {len(matches)}. Refusing to tap."
        )

    verified_candidate = matches[0]
    fresh_button = verified_candidate["show_more"]
    x = round(fresh_button["center_x"])
    y = round(fresh_button["center_y"])

    with Image.open(verification_path) as image:
        width, height = image.size
        image.verify()

    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("Fresh button coordinates are outside the screenshot.")

    print("\nFresh post verification passed.")
    print("Author:", verified_candidate["author"])
    print("Post text similarity: at least 72%")
    print("Original button:", original_button["center_x"], original_button["center_y"])
    print("Fresh button:", x, y)

    if dry_run:
        print("\nDRY RUN: No tap executed.")
        print(f"Would tap freshly verified Show more at ({x}, {y}).")
        print("Screen stability check skipped because no tap will occur.")
        return None

    # Capture once more. Only the Show more area must remain unchanged;
    # unrelated feed animations must not block a verified tap.
    print("Checking that the Show more area has not changed...")
    second_capture = capture_screen()

    if not _button_region_unchanged(
        verification_path, second_capture, fresh_button
    ):
        raise RuntimeError(
            "Show more area changed during verification; refusing to tap."
        )

    print("Show more area stability check passed.")

    # No app launch here: tap the verified coordinates on the unchanged screen,
    # then capture a fresh digest-verified screenshot through the same bounded
    # transport. A compound shell command is deliberately avoided.
    _guarded_input(f"input tap {x} {y}", timeout=30)
    time.sleep(2)
    post_tap_capture = capture_screen()

    destination = OUTPUT_DIR / "latest_screen.png"
    shutil.copy2(post_tap_capture, destination)

    with Image.open(destination) as image:
        image.verify()

    with Image.open(destination) as image:
        print("\nVerified X expansion tap completed.")
        print("Resolution:", image.size)
        print("Saved:", destination)

    return destination


def expand_x_post_control(control, post=None):
    """Tap the exact ``Show more`` control of one selected post.

    XML-first: a fresh hierarchy is acquired via
    ``capture_ui_hierarchy`` and matched with
    ``xml_automation.find_nodes`` by exact text. Coordinates are
    recomputed from the matched node's bounds on the fresh snapshot,
    display-bounds validated, and tapped through ``_guarded_input``.
    ``View more`` is never tapped (fail closed).

    Results screens routinely show several posts, so ambiguity is
    resolved only with caller-vetted bounds (the OCR/hierarchy control
    detected for the selected post): the nearest exact match within a
    small distance wins. When X renders the control inline inside the
    post text node there is no separate XML node at all — then the
    vetted control bounds themselves are display-validated and tapped,
    and expansion is verified on a fresh hierarchy (no exact or
    inline-trailing Show more remains at the tapped point). Other
    posts' controls elsewhere on screen do not block expansion.
    """
    from xml_automation import find_nodes, parse_hierarchy

    if not isinstance(control, dict):
        raise TypeError("Show more control must be a dictionary")
    if control.get("text") != "Show more":
        raise ValueError("Only the exact Show more control may be expanded")

    def _control_bounds():
        raw = control.get("bounds")
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            try:
                values = tuple(int(v) for v in raw)
            except (TypeError, ValueError):
                return None
            if values[2] > values[0] and values[3] > values[1]:
                return values
            return None
        if isinstance(raw, str):
            match = re.search(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", raw)
            if match:
                values = tuple(int(v) for v in match.groups())
                if values[2] > values[0] and values[3] > values[1]:
                    return values
                return None
        try:
            values = (
                int(control["left"]), int(control["top"]),
                int(control["right"]), int(control["bottom"]),
            )
        except (KeyError, TypeError, ValueError):
            return None
        if values[2] <= values[0] or values[3] <= values[1]:
            return None
        return values

    def _expand_once():
        hierarchy = capture_ui_hierarchy()
        if not isinstance(hierarchy, str) or not hierarchy.strip():
            raise RuntimeError("Fresh hierarchy unavailable for Show more match")
        nodes = parse_hierarchy(hierarchy)
        matches = find_nodes(nodes, text="Show more", exact_text=True)
        bounds = _control_bounds()
        node = None
        if len(matches) == 1:
            node = matches[0]
        elif bounds is not None:
            cx = (bounds[0] + bounds[2]) / 2
            cy = (bounds[1] + bounds[3]) / 2
            nearest = None
            nearest_dist = None
            for match_node in matches:
                if match_node.right <= match_node.left or match_node.bottom <= match_node.top:
                    continue
                dist = ((match_node.center_x - cx) ** 2
                        + (match_node.center_y - cy) ** 2) ** 0.5
                if nearest_dist is None or dist < nearest_dist:
                    nearest, nearest_dist = match_node, dist
            if nearest is not None and nearest_dist <= 160:
                node = nearest
            # No near exact match: fall through to the vetted-bounds
            # tap below (inline control has no separate XML node).
        else:
            raise RuntimeError(
                "Fresh Show more verification failed: expected exactly one "
                f"matching control, found {len(matches)}. Refusing to tap."
            )
        if node is not None:
            if node.right <= node.left or node.bottom <= node.top:
                raise RuntimeError("Show more node has invalid (empty) bounds")
            x = round(node.center_x)
            y = round(node.center_y)
            with Image.open(capture_screen()) as image:
                width, height = image.size
                image.verify()
            if not node.is_within_display(width, height):
                raise RuntimeError(
                    "Show more node bounds are outside the current display: "
                    f"bounds={node.bounds}"
                )
            if not (0 <= x < width and 0 <= y < height):
                raise ValueError(
                    "Show more coordinates are outside the screenshot"
                )
            tap_at_coordinates(x, y)
            time.sleep(2)
            expanded_hierarchy = capture_ui_hierarchy()
            expanded_nodes = parse_hierarchy(expanded_hierarchy or "")
            still_present = [
                n for n in find_nodes(expanded_nodes, text="Show more",
                                      exact_text=True)
                if ((n.center_x - x) ** 2 + (n.center_y - y) ** 2) ** 0.5 <= 80
            ]
            if still_present:
                raise RuntimeError(
                    "Show more still present after tap; expansion failed."
                )
            return {
                "screenshot": capture_screen(),
                "hierarchy": expanded_hierarchy,
                "control": node.normalized(),
                "tapped_coordinates": [x, y],
            }
        # Inline control: no separate XML node exists, so tap the
        # caller-vetted bounds (OCR word boxes for this exact post,
        # tail-matched by the caller) after display validation.
        left, top, right, bottom = bounds
        x = round((left + right) / 2)
        y = round((top + bottom) / 2)
        with Image.open(capture_screen()) as image:
            width, height = image.size
            image.verify()
        if not (0 <= left and 0 <= top and right <= width and bottom <= height):
            raise RuntimeError(
                "Show more control bounds are outside the current display: "
                f"bounds=[{left},{top}][{right},{bottom}]"
            )
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(
                "Show more coordinates are outside the screenshot"
            )
        tap_at_coordinates(x, y)
        time.sleep(2)
        expanded_hierarchy = capture_ui_hierarchy()
        expanded_nodes = parse_hierarchy(expanded_hierarchy or "")
        for expanded_node in expanded_nodes:
            if not (expanded_node.left <= x < expanded_node.right
                    and expanded_node.top <= y < expanded_node.bottom):
                continue
            text = (expanded_node.text or expanded_node.desc or "").strip().lower()
            if text == "show more" or text.endswith("show more"):
                raise RuntimeError(
                    "Show more still present after tap; expansion failed."
                )
        return {
            "screenshot": capture_screen(),
            "hierarchy": expanded_hierarchy,
            "control": {
                "text": "Show more",
                "left": left, "top": top, "right": right, "bottom": bottom,
                "source": control.get("source"),
            },
            "tapped_coordinates": [x, y],
        }

    return _expand_once()

def capture_post_url_via_share(post):
    """Capture a post's canonical URL via Share -> Copy link -> clipboard.

    X search hierarchies do not expose status IDs or post URLs (verified
    on device), so identity extraction from link nodes almost always
    yields None and the evidence gate blocks every candidate. This is
    the reliable on-device path: tap the post's exact Share icon
    (selected within the post's screen region on a fresh hierarchy),
    tap the sheet's exact ``Copy link`` item, read the clipboard via
    the AutoX agent (foreground-launched; URL-guarded in the agent),
    and validate the result against the post author before returning
    the normalized ``https://x.com/<handle>/status/<id>`` URL.
    ``View more``/ambiguous shares never tap. Raises on any ambiguity.
    """
    from xml_automation import find_nodes, parse_hierarchy

    if not isinstance(post, dict):
        raise TypeError("post must be a dictionary")
    author = str(post.get("author_handle") or post.get("author") or "")
    author = author.strip().lstrip("@")
    region = post.get("screen_region") or {}
    region_top = region.get("top")
    region_bottom = region.get("bottom")

    hierarchy = capture_ui_hierarchy()
    if not isinstance(hierarchy, str) or not hierarchy.strip():
        raise RuntimeError("Fresh hierarchy unavailable for Share match")
    nodes = parse_hierarchy(hierarchy)
    shares = [
        n for n in nodes
        if (n.text or n.desc or "").strip().lower() == "share"
        and n.right > n.left and n.bottom > n.top
    ]
    if region_top is not None and region_bottom is not None:
        shares = [
            n for n in shares
            if region_top <= n.center_y <= region_bottom
        ]
    if len(shares) != 1:
        raise RuntimeError(
            "Share target verification failed: expected exactly one "
            f"Share control for this post, found {len(shares)}. "
            "Refusing to tap."
        )
    share = shares[0]
    tap_at_coordinates(round(share.center_x), round(share.center_y))
    time.sleep(2)

    sheet = capture_ui_hierarchy()
    sheet_nodes = parse_hierarchy(sheet or "")
    copy_nodes = find_nodes(sheet_nodes, text="Copy link", exact_text=True)
    if len(copy_nodes) != 1:
        raise RuntimeError(
            "Copy link verification failed: expected exactly one "
            f"Copy link item, found {len(copy_nodes)}. Refusing to tap."
        )
    copy_node = copy_nodes[0]
    tap_at_coordinates(round(copy_node.center_x), round(copy_node.center_y))
    time.sleep(1.5)

    agent = _agent()
    agent.execute("launch_app", {"package": "org.autojs.autoxjs.v6"})
    time.sleep(2)
    result = agent.get_clipboard()
    clip = str((result.get("data") or {}).get("clip") or "").strip()
    # Best-effort restore of the X task; URL validity is decided below
    # regardless of restoration outcome.
    try:
        agent.execute("launch_app", {"package": X_PACKAGE})
        time.sleep(1.5)
    except Exception:
        pass
    match = re.match(
        r"https://(?:www\.)?(?:x\.com|twitter\.com)/([^/]+)/status/(\d+)",
        clip,
    )
    if not match:
        raise RuntimeError(
            "Copied link clipboard content is not a canonical post URL"
        )
    handle, status_id = match.group(1), match.group(2)
    if author and handle.lower() != author.lower():
        raise RuntimeError(
            "Copied link author mismatch: "
            f"expected @{author}, clipboard has @{handle}"
        )
    return f"https://x.com/{handle}/status/{status_id}"


# --- X search navigation (Parts C1/C2/C3) -----------------------------
#
# Real-device evidence (2026-11-23): the X search results tab bar renders
# Top/Latest/People/Media/Lists as content-desc nodes; the SELECTED state
# lives on a wrapper node with identical bounds (selected="true"). The
# f=live URL parameter was observed to be ignored (Top stayed selected),
# so Latest must always be tapped and verified from the hierarchy.

X_SEARCH_TAB_NAMES = ("top", "latest", "people", "media", "lists")
X_SEARCH_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _x_nodes(xml):
    """Flat node dicts with parent links for wrapper-selection lookup."""
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, TypeError):
        return []
    parents = {child: parent for parent in root.iter() for child in parent}
    nodes = []
    for element in root.iter("node"):
        match = X_SEARCH_BOUNDS_RE.search(element.get("bounds", ""))
        if not match:
            continue
        left, top, right, bottom = (int(v) for v in match.groups())
        ancestors = []
        ancestor = parents.get(element)
        while ancestor is not None:
            ancestors.append(ancestor)
            ancestor = parents.get(ancestor)
        nodes.append({
            "element": element,
            "parent": parents.get(element),
            "ancestors": ancestors,
            "text": element.get("text", ""),
            "desc": element.get("content-desc", ""),
            "selected": element.get("selected") == "true",
            "clickable": element.get("clickable") == "true",
            "left": left, "top": top, "right": right, "bottom": bottom,
        })
    return nodes


def _tab_has_selected_indicator(node):
    """True when a selected indicator node marks this exact tab.

    Real post-scroll X hierarchy (Redmi Note 9S, X 12.45.1): the tab
    wrapper keeps ``content-desc="Latest"`` but ``selected="false"``,
    while a sibling indicator node with the same horizontal span carries
    ``selected="true"``. The indicator is accepted only when it shares the
    tab's left/right span and lies inside the tab's vertical band, so a
    selected node belonging to another tab (or an arbitrary post) cannot
    prove selection.
    """
    parent = node["parent"]
    if parent is None:
        return False

    def matches(candidate):
        if candidate is node["element"]:
            return False
        if candidate.get("selected") != "true":
            return False
        match = X_SEARCH_BOUNDS_RE.search(candidate.get("bounds", ""))
        if not match:
            return False
        left, top, right, bottom = (int(value) for value in match.groups())
        return (
            abs(left - node["left"]) <= 2
            and abs(right - node["right"]) <= 2
            and top >= node["top"]
            and bottom <= node["bottom"]
        )

    return any(matches(candidate) for candidate in parent.iter("node"))


def _tab_has_selected_ancestor(node):
    """Accept a selected wrapper containing only this one named tab.

    Newer X builds place selection on a grandparent whose bounds contain the
    label rather than matching them exactly. A selected whole-row ancestor is
    rejected because it contains multiple known tab names.
    """
    for ancestor in node.get("ancestors", [])[:2]:
        if ancestor.get("selected") != "true":
            continue
        match = X_SEARCH_BOUNDS_RE.search(ancestor.get("bounds", ""))
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        if not (
            left <= node["left"] and right >= node["right"]
            and top <= node["top"] and bottom >= node["bottom"]
        ):
            continue
        named = []
        for candidate in ancestor.iter("node"):
            name = (candidate.get("content-desc", "").strip() or candidate.get("text", "").strip()).lower()
            if name in X_SEARCH_TAB_NAMES:
                named.append(candidate)
        if len(named) == 1 and named[0] is node["element"]:
            return True
    return False


def find_search_tabs(xml):
    """Identify the visible search tab bar and its verified selection state.

    A tab's selection is read from the wrapper node sharing its bounds
    (real X layout), or from a selected sibling/descendant indicator that
    shares the tab's horizontal span. Selection is never assumed from
    position or coordinates.

    Only nodes that form a real tab ROW are returned: at least two distinct
    known tab names whose vertical bands coincide. A post whose text happens
    to be exactly "Latest"/"Top" is therefore not mistaken for the tab bar
    (this would otherwise allow a false-positive Latest verification).
    """
    candidates = []
    for node in _x_nodes(xml):
        name = (node["desc"].strip() or node["text"].strip()).lower()
        if name not in X_SEARCH_TAB_NAMES:
            continue
        selected = node["selected"]
        parent = node["parent"]
        if parent is not None and parent.tag == "node":
            same_bounds = parent.get("bounds") == (
                f"[{node['left']},{node['top']}][{node['right']},{node['bottom']}]"
            )
            if same_bounds and parent.get("selected") == "true":
                selected = True
        if not selected:
            selected = _tab_has_selected_indicator(node)
        if not selected:
            selected = _tab_has_selected_ancestor(node)
        candidates.append({
            "name": name,
            "selected": selected,
            "left": node["left"], "top": node["top"],
            "right": node["right"], "bottom": node["bottom"],
            "center_x": round((node["left"] + node["right"]) / 2),
            "center_y": round((node["top"] + node["bottom"]) / 2),
        })

    if not candidates:
        return []

    # Group into horizontal rows (wrapper + label nodes share bounds).
    rows = []
    for tab in sorted(candidates, key=lambda item: (item["top"], item["left"])):
        for row in rows:
            if (
                abs(tab["top"] - row[0]["top"]) <= 12
                and abs(tab["bottom"] - row[0]["bottom"]) <= 12
            ):
                row.append(tab)
                break
        else:
            rows.append([tab])

    # A single named node is not a tab bar. Require >=2 distinct tab names
    # in the same row, and prefer the row with the most distinct names.
    rows = [
        row for row in rows
        if len({tab["name"] for tab in row}) >= 2
    ]
    if not rows:
        return []
    rows.sort(
        key=lambda row: (len({tab["name"] for tab in row}), -row[0]["top"]),
        reverse=True,
    )
    return sorted(rows[0], key=lambda tab: (tab["left"], tab["top"]))


def _search_results_present(xml):
    """True only when the real Top+Latest results tab bar is visible."""
    names = {tab["name"] for tab in find_search_tabs(xml)}
    return {"top", "latest"} <= names


def search_query_visible(xml, query):
    """True when the submitted query is displayed in the search toolbar.

    The query must appear as an exact, normalized text node *above* the
    results tab row. Query words inside a post body never count: Home feed
    content or an unrelated screen must not be accepted as the searched
    screen.
    """
    if not isinstance(query, str) or not query.strip():
        return False
    wanted = " ".join(query.strip().split()).lower()
    tabs = find_search_tabs(xml)
    if not tabs:
        return False
    toolbar_bottom = min(tab["top"] for tab in tabs)
    for node in _x_nodes(xml):
        raw = (node["text"] or node["desc"] or "").strip()
        normalized = " ".join(raw.split()).lower()
        if normalized == wanted and node["bottom"] <= toolbar_bottom:
            return True
    return False


def open_x_search(query, max_wait_seconds=10):
    """Open X search for a query through the Android X app workflow.

    Uses the X app's own search intent (no paid API, no other platform),
    then waits for actual search-results evidence (the tab bar) in the
    UI hierarchy before returning. Rotation is enforced around the app
    switch. Raises on invalid queries, launch errors, or timeout.
    """
    if not isinstance(query, str):
        raise TypeError("Search query must be a string.")
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 100 or any(
        ord(char) < 32 for char in cleaned
    ):
        raise ValueError("Search query must be 1-100 printable characters.")

    ensure_auto_rotate_disabled()
    encoded = urllib.parse.quote(cleaned, safe="")
    output = _run_device_command(
        "am start -a android.intent.action.VIEW "
        f'-d "https://x.com/search?q={encoded}" -p {X_PACKAGE}',
        timeout=30,
    )
    lowered = (output or "").lower()
    if "error:" in lowered or "exception" in lowered:
        raise RuntimeError(
            f"X search navigation failed: {(output or '').strip()[:300]}"
        )

    deadline = time.monotonic() + max_wait_seconds
    hierarchy = None
    while True:
        try:
            hierarchy = capture_ui_hierarchy()
        except RuntimeError:
            hierarchy = None
        if (
            hierarchy
            and _search_results_present(hierarchy)
            and search_query_visible(hierarchy, cleaned)
        ):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(
                "SEARCH_NAVIGATION_FAILED: the submitted query "
                f"{cleaned!r} was not displayed on a verified X search "
                f"results screen within {max_wait_seconds}s."
            )
        time.sleep(1)

    ensure_auto_rotate_disabled()
    screenshot = capture_screen()
    return {
        "query": cleaned,
        "hierarchy": hierarchy,
        "screenshot": screenshot,
        "search_verified": True,
        "verified_query": cleaned,
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }


# Short pause between rechecks when the search tab row is transiently absent
# (e.g. a loading capture immediately after open_x_search).
LATEST_TAB_RECHECK_DELAY_SECONDS = 1


def _capture_platform_selection_hierarchy():
    """Read selection attributes through the authorized Shizuku platform dump."""
    output = _run_rish_read_only(
        f"uiautomator dump {HIERARCHY_DUMP_PATH} && sha256sum {HIERARCHY_DUMP_PATH}",
        timeout=30, max_attempts=1,
    )
    reported = _first_digest(output)
    if reported is None:
        raise ShizukuOutputError("Platform hierarchy digest was not reported.")
    try:
        raw = SHARED_HIERARCHY.read_bytes()
    except OSError as error:
        raise ShizukuOutputError("Platform hierarchy file is unavailable.") from error
    if hashlib.sha256(raw).hexdigest() != reported:
        raise ShizukuOutputError("Platform hierarchy digest mismatch.")
    xml = _extract_hierarchy_xml(raw.decode("utf-8", errors="replace"))
    if not _valid_hierarchy_xml(xml):
        raise ShizukuOutputError("Platform hierarchy is incomplete.")
    return xml


PLATFORM_SELECTION_READER = _capture_platform_selection_hierarchy


def _capture_latest_hierarchy():
    """Prefer AutoX, supplementing omitted selected states through Shizuku."""
    xml = capture_ui_hierarchy()
    tabs = find_search_tabs(xml)
    if tabs and not any(tab["selected"] for tab in tabs) and PLATFORM_SELECTION_READER:
        try:
            platform_xml = PLATFORM_SELECTION_READER()
        except (ShizukuError, OSError, RuntimeError):
            platform_xml = None
        if platform_xml and _search_results_present(platform_xml):
            return platform_xml
    return xml


def select_latest_tab(max_retries=2):
    """Tap Latest and VERIFY selection from the hierarchy before collecting.

    Returns {"verified": bool, ...}. When selection cannot be verified,
    verified is False and the caller must not collect or claim Latest.

    A tab row can be transiently missing in a capture taken right after
    open_x_search (loading race). An absent tab row is therefore retried
    within the bounded ``max_retries`` budget using a short recheck delay,
    instead of failing on the first absent capture. Every positive result
    still requires hierarchy evidence: a tap is only dispatched when the
    real Top+Latest row is present (never blind coordinates), and Top is
    never accepted as Latest. Only a genuine Latest tab may be reported as
    selected.
    """
    attempts = 0
    last_tabs = []
    tapped = False
    selection_evidence = []
    total = max(1, max_retries)
    for attempt in range(total):
        attempts = attempt + 1
        try:
            hierarchy = _capture_latest_hierarchy()
        except RuntimeError:
            time.sleep(LATEST_TAB_RECHECK_DELAY_SECONDS)
            continue
        tabs = find_search_tabs(hierarchy)
        selection_evidence.append({"attempt": attempts, "phase": "before_tap",
                                   "tabs": [[tab["name"], tab["selected"]] for tab in tabs]})
        last_tabs = [tab["name"] for tab in tabs]

        # Positive evidence is mandatory before any tap: the real Top+Latest
        # tab row must be present. A transiently absent row is retried within
        # the bounded budget rather than treated as an immediate hard failure.
        if not _search_results_present(hierarchy):
            if attempt < total - 1:
                time.sleep(LATEST_TAB_RECHECK_DELAY_SECONDS)
                continue
            return {
                "verified": False,
                "reason": "LATEST_NOT_VERIFIED",
                "detail": "LATEST_TAB_NOT_FOUND",
                "tabs": last_tabs,
                "attempts": attempts,
                "tapped": tapped,
            }
        latest = next((tab for tab in tabs if tab["name"] == "latest"), None)
        if latest is None:
            if attempt < total - 1:
                time.sleep(LATEST_TAB_RECHECK_DELAY_SECONDS)
                continue
            return {
                "verified": False,
                "reason": "LATEST_NOT_VERIFIED",
                "detail": "LATEST_TAB_NOT_FOUND",
                "tabs": last_tabs,
                "attempts": attempts,
                "tapped": tapped,
            }
        if latest["selected"]:
            return {
                "verified": True,
                "reason": None,
                "tabs": last_tabs,
                "attempts": attempts,
                "tapped": tapped,
            }
        _guarded_input(
            f"input tap {latest['center_x']} {latest['center_y']}", timeout=15
        )
        tapped = True
        time.sleep(2)
        try:
            hierarchy = _capture_latest_hierarchy()
        except RuntimeError:
            continue
        tabs = find_search_tabs(hierarchy)
        selection_evidence.append({"attempt": attempts, "phase": "after_tap",
                                   "tabs": [[tab["name"], tab["selected"]] for tab in tabs]})
        last_tabs = [tab["name"] for tab in tabs]
        latest = next((tab for tab in tabs if tab["name"] == "latest"), None)
        if latest is not None and latest["selected"]:
            return {
                "verified": True,
                "reason": None,
                "tabs": last_tabs,
                "attempts": attempts,
                "tapped": tapped,
            }
    return {
        "verified": False,
        "reason": "LATEST_NOT_VERIFIED",
        "detail": "LATEST_SELECTION_NOT_VERIFIED",
        "tabs": last_tabs,
        "attempts": attempts,
        "tapped": tapped,
        "selection_evidence": selection_evidence,
    }


def hierarchy_content_signature(xml):
    """Stable signature of visible content for scroll-progress detection."""
    parts = []
    for node in _x_nodes(xml):
        # Content identity, not pixel position: small scroll offsets of
        # the same content must still count as a repeated screen.
        if node["text"] or node["desc"] or node["selected"]:
            parts.append(
                f"{node['text']}|{node['desc']}|{node['selected']}"
            )
    if not parts:
        # A spinner, media-only or malformed capture has no content to
        # compare. Callers must treat this as "unknown", never as a
        # repeated screen or as proof that results are exhausted.
        return None
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def scroll_x_results(previous_signature=None, start_x=540, start_y=1900,
                     end_x=540, end_y=700, duration_ms=500,
                     settle_seconds=2.5):
    """Scroll the open X results and detect whether new content appeared.

    Never relaunches the app. Returns screenshot, hierarchy, content
    signature, and ``changed`` vs the previous signature.
    """
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    _guarded_input(
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    time.sleep(settle_seconds)
    hierarchy = capture_ui_hierarchy()
    screenshot = capture_screen()
    signature = hierarchy_content_signature(hierarchy)
    return {
        "screenshot": screenshot,
        "hierarchy": hierarchy,
        "signature": signature,
        "changed": (
            True if previous_signature is None or signature is None
            else signature != previous_signature
        ),
    }


def archive_screenshot(source, label):
    """Preserve a capture as auditable evidence; never overwrites history."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"Screenshot not found: {source}")
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", str(label))[:60]
    destination = ARCHIVE_DIR / f"{stamp}_{safe_label}{source.suffix}"
    shutil.copy2(source, destination)
    return destination


def swipe_screen(start_x=540, start_y=1900, end_x=540,
                 end_y=700, duration_ms=500):
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    _guarded_input(
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    print("Swipe command completed.")


def launch_x_and_swipe(start_x=540, start_y=1900, end_x=540,
                       end_y=700, duration_ms=500):
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    launch_app(X_PACKAGE)
    time.sleep(2)
    _guarded_input(
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    print("X launched and feed swipe completed.")


if __name__ == "__main__":
    try:
        capture_screen()
    except Exception as error:
        print("Android capture error:", error)
