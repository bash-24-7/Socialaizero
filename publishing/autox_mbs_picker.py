"""Restricted AutoX.js adapter for the MBS media picker.

Python remains authoritative for identity, evidence, gating and publication
authorization. AutoX.js is used only as a bounded accessibility/UI executor.
This module never exposes unrestricted shell execution to AutoX scripts.

All device interaction is performed through the existing Shizuku/rish route.
Tests for this module are hermetic: the runner and bridge are mocked and no
device call occurs during unit tests.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from publishing import autox_visual_identity as avi


AUTOX_PACKAGE = "org.autojs.autoxjs.v6"
AUTOX_SERVICE = (
    "org.autojs.autoxjs.v6/"
    "com.stardust.autojs.core.accessibility.AccessibilityService"
)
RUN_ACTIVITY = (
    "org.autojs.autoxjs.v6/"
    "org.autojs.autojs.external.open.RunIntentActivity"
)
MBS_PACKAGE = "com.facebook.pages.app"

REQUEST_NAME = "socialai_autox_request.json"
RESULT_NAME = "socialai_autox_result.json"
CONTROL_NAME = "socialai_autox_control.json"
SCRIPT_NAME = "socialai_autox_picker.js"
REPOSITORY_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "autox" / SCRIPT_NAME
)

# The picker protocol is source-bound.  ``source`` identifies the only MBS
# composer/picker workflow this executor may drive, ``command`` is its single
# operation, and ``guard`` binds both to the request id and the exact album.
# AutoX must echo and validate these values before any accessibility action.
PICKER_SOURCE = "mbs_composer_picker"
PICKER_COMMAND = "attach_image"
PICKER_LAUNCH_ACTION = "android.intent.action.MAIN"
PICKER_LAUNCH_CATEGORY = "android.intent.category.LAUNCHER"
PICKER_LAUNCH_FLAGS = ("NEW_TASK", "CLEAR_TASK")
PICKER_MAX_SWIPES = 8
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$")
REQUEST_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
REQUEST_FILENAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
MEDIASTORE_MIME_TYPES = frozenset({"image/png", "image/jpeg"})
RESULT_SIGNATURE_VERSION = "hmac-sha256-result-v1"
RESULT_MAX_SAFE_INTEGER = 9007199254740991
STAGED_SCRIPT_DIR_NAME = "scripts"
TRANSACTION_DIR_NAME = "transactions"
DEVICE_SCREENSHOT_PATH = "/sdcard/socialai_zero_capture.png"
# This digest is a reviewed code-review boundary, not a value recomputed from
# whatever bytes happen to be in the repository at launch time.  Changing the
# executor therefore requires a deliberate constant change in this file.
REVIEWED_PICKER_SCRIPT_SHA256 = (
    "b938c7f1fc33470108259796af7a9da348d1a05c10a096c8f685aed79c70c5a5"
)
STAGED_SCRIPT_NAME_RE = re.compile(
    r"^socialai_autox_picker_[0-9a-f]{32}\.js$"
)
SAFE_EVIDENCE_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
PICKER_REQUEST_KEYS = frozenset(
    {
        "schema_version",
        "request_id",
        "source",
        "command",
        "operation",
        "guard",
        "launch_intent",
        "album",
        "canonical_export_path",
        "expected_filename",
        "expected_sha256",
        "expected_dimensions",
        "prepared_sequence",
        "max_album_swipes",
        "max_grid_swipes",
    }
)

DEFAULT_ROOT = Path.home() / "storage" / "shared" / "Download" / "socialai_autox_bridge"
# The repository copy is the source of truth for every executable request.
# The historical shared-storage name remains only as an explicit compatibility
# installation/verifier surface and is never accepted by the launcher.
DEFAULT_SCRIPT_PATH = REPOSITORY_SCRIPT_PATH
DEFAULT_COMPATIBILITY_SCRIPT_PATH = (
    Path.home() / "storage" / "shared" / "Download" / SCRIPT_NAME
)
DEFAULT_API_PROBE_PATH = (
    Path.home() / "storage" / "shared" / "Download" / "socialai_autox_api_probe2.json"
)

def audited_script_sha256():
    """Return the explicitly reviewed picker-script SHA-256 pin."""
    return REVIEWED_PICKER_SCRIPT_SHA256


def _assert_reviewed_script_bytes(payload):
    """Require bytes to match the deliberately pinned reviewed script."""
    actual = hashlib.sha256(payload).hexdigest()
    if actual != REVIEWED_PICKER_SCRIPT_SHA256:
        raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    return actual


def sync_audited_autox_script(destination=None):
    """Install the historical fixed compatibility copy of the audited JS.

    This explicit local operation is retained for operators that already use
    the fixed path.  The fixed file is *not* an execution source:
    :class:`AutoXBridge` stages and verifies a unique per-request copy, and
    ``android_control.launch_autox_script`` rejects the fixed path entirely.
    """
    target = (
        Path(destination)
        if destination is not None
        else DEFAULT_COMPATIBILITY_SCRIPT_PATH
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        shutil.copyfile(REPOSITORY_SCRIPT_PATH, temporary)
        if _sha256_file(temporary) != audited_script_sha256():
            raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def verify_installed_autox_script(script_path=None):
    """Verify the historical fixed compatibility copy, never execute it.

    A successful result cannot bypass the staged exact-hash boundary because
    the launcher accepts only unique paths below the bridge ``scripts``
    directory.
    """
    target = (
        Path(script_path)
        if script_path is not None
        else DEFAULT_COMPATIBILITY_SCRIPT_PATH
    )
    expected = audited_script_sha256()
    try:
        actual = _sha256_file(target)
    except OSError as error:
        raise AutoXBridgeError("AUTOX_SCRIPT_NOT_INSTALLED") from error
    if actual != expected:
        raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    return {"path": str(target), "sha256": actual}


def stage_audited_autox_script(root, source_path=None, request_id=None):
    """Create one unique, owner-only staged copy of the audited JS.

    The copy is created with ``O_CREAT|O_EXCL`` so an attacker cannot choose
    or pre-create the random filename.  The staged bytes are hash-pinned to
    the repository copy before this function returns.  The caller must launch
    this exact path and must not replace it before AutoX has read it.

    Residual limitation: Android shared storage is not an app-private
    capability boundary.  A process running under the same UID that can list
    and replace the staged file after verification can still race the AutoX
    read.  The unpredictable name, O_EXCL/0600 creation, repeated exact-hash
    checks, and the JS post-read hash minimize that window; eliminating it
    soundly would require an app-private IPC/file capability not available at
    this bridge boundary.  A malicious replacement also receives the launch
    secret, so the JS self-hash cannot by itself defeat that same-UID actor.
    """
    bridge_root = Path(root).resolve(strict=False)
    scripts_root = bridge_root / STAGED_SCRIPT_DIR_NAME
    scripts_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(scripts_root, 0o700)
    except OSError:
        # Some Android shared-storage FUSE implementations do not expose Unix
        # modes. O_EXCL plus the exact-hash boundary remains the practical
        # boundary there; see the documented same-UID residual limitation.
        pass
    if scripts_root.is_symlink():
        raise AutoXBridgeError("AUTOX_STAGED_SCRIPT_DIRECTORY_INVALID")
    resolved_scripts_root = scripts_root.resolve(strict=False)
    if resolved_scripts_root != scripts_root or not _path_is_within(
        resolved_scripts_root, bridge_root
    ):
        raise AutoXBridgeError("AUTOX_STAGED_SCRIPT_DIRECTORY_INVALID")

    source = Path(source_path) if source_path is not None else REPOSITORY_SCRIPT_PATH
    expected = audited_script_sha256()
    try:
        payload = source.read_bytes()
    except OSError as error:
        raise AutoXBridgeError("AUTOX_SCRIPT_NOT_INSTALLED") from error
    if hashlib.sha256(payload).hexdigest() != expected:
        raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    last_error = None
    for _attempt in range(8):
        token = secrets.token_hex(16)
        target = scripts_root / f"socialai_autox_picker_{token}.js"
        try:
            descriptor = os.open(str(target), flags, 0o600)
        except FileExistsError as error:
            last_error = error
            continue
        except OSError as error:
            raise AutoXBridgeError(
                f"AUTOX_STAGED_SCRIPT_CREATE_FAILED:{type(error).__name__}"
            ) from error
        try:
            with os.fdopen(descriptor, "wb") as handle:
                descriptor = None
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        finally:
            if descriptor is not None:
                os.close(descriptor)
        try:
            actual = _sha256_file(target)
        except OSError as error:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise AutoXBridgeError("AUTOX_STAGED_SCRIPT_NOT_READABLE") from error
        if actual != expected:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
        return target, actual
    raise AutoXBridgeError(
        f"AUTOX_STAGED_SCRIPT_CREATE_FAILED:{type(last_error).__name__}"
    )


def verify_staged_autox_script(script_path, expected_sha256=None):
    """Verify the exact unique staged file that is about to be launched."""
    target = Path(script_path)
    name = target.name
    if not STAGED_SCRIPT_NAME_RE.fullmatch(name):
        raise AutoXBridgeError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    if target.parent.name != STAGED_SCRIPT_DIR_NAME:
        raise AutoXBridgeError("AUTOX_SCRIPT_SOURCE_NOT_ALLOWED")
    expected = REVIEWED_PICKER_SCRIPT_SHA256
    if expected_sha256 is not None and (
        str(expected_sha256).lower() != expected
    ):
        raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    try:
        actual = _sha256_file(target)
    except OSError as error:
        raise AutoXBridgeError("AUTOX_SCRIPT_NOT_INSTALLED") from error
    if actual != expected:
        raise AutoXBridgeError("AUTOX_SCRIPT_INTEGRITY_MISMATCH")
    return {"path": str(target), "sha256": actual}


REQUIRED_API = [
    "auto.waitFor",
    "click",
    "swipe",
    "text",
    "desc",
    "className",
    "selector.find",
    "selector.findOnce",
    "selector.waitFor",
    "requestScreenCapture",
    "captureScreen",
    "images.save",
    "currentActivity",
    "currentPackage",
    "files.read",
    "files.readBytes",
    "files.write",
    "files.ensureDir",
    "sleep",
]

# Gates through verified attachment. Caption, preflight and publish gates are
# owned by the Python publisher; AutoX must never report or perform them.
SEQUENCE = [
    "IMAGE_PREPARED",
    "MEDIASTORE_VERIFIED",
    "MBS_LAUNCHED",
    "PICKER_OPENED",
    "ALBUM_DROPDOWN_OPENED",
    "SOCIALAI_ZERO_ALBUM_SELECTED",
    "EXPECTED_IMAGE_FOUND",
    "EXPECTED_IMAGE_TAPPED",
    "EXPECTED_IMAGE_SELECTED",
    "IMAGE_ATTACHMENT_VERIFIED",
    "MBS_HANDOFF_VERIFIED",
    "CAPTION_ENTRY_STARTED",
    "CAPTION_VERIFIED",
    "FINAL_PREFLIGHT_PASSED",
    "PUBLISH",
]
AUTOX_SEQUENCE_END = "IMAGE_ATTACHMENT_VERIFIED"
# A dispatched tap is recorded separately from selection.  The selected
# marker is appended by Python only after the executor has confirmed the
# picker action and returned to the exact MBS composer; the independent
# preview match is still required before attachment is accepted.
REQUIRED_AUTOX_SEQUENCE = list(
    SEQUENCE[:SEQUENCE.index(AUTOX_SEQUENCE_END) + 1]
)

# MBS activity gates use exact component classes.  Same-package activities
# with a different class are never accepted as a root, composer, or picker.
MBS_ROOT_ACTIVITIES = frozenset({
    "com.facebook.pages.app.MainActivity",
    "com.facebook.pages.bizapp_di.root.activity.BizAppRootActivity",
})
MBS_COMPOSER_ACTIVITIES = frozenset({
    "com.facebook.pages.app.composer.activity.edit.base."
    "BizComposerEditActivity",
})
MBS_PICKER_ACTIVITIES = frozenset({
    "com.facebook.pages.app.composer.activity.mediapicker."
    "BizMediaPickerActivity",
})

RESULT_MAX_AGE_SECONDS = 120
CONTROL_MAX_AGE_SECONDS = 15
CONTROL_SECRET_BYTES = 32
CONTROL_SIGNATURE_VERSION = "hmac-sha256-v1"
CONTROL_PHASE_ACTIONS = {
    "AUTOX_READY": frozenset({"continue"}),
    "MBS_READY": frozenset({"continue"}),
    "COMPOSER_READY": frozenset({"continue"}),
    "PICKER_READY": frozenset({"tap_bounds"}),
    "ALBUM_DROPDOWN_READY": frozenset({"tap_text", "swipe_album"}),
    "ALBUM_SELECTED": frozenset({"continue"}),
    "GRID_OBSERVATION": frozenset({"select_bounds", "swipe_grid"}),
    "IMAGE_SELECTED": frozenset({"confirm"}),
    "CONFIRMED": frozenset({"continue"}),
    "COMPOSER_PREVIEW": frozenset({"finish"}),
    "FINAL": frozenset({"handoff_release"}),
    "STOP": frozenset({"stop"}),
}
MEDIASTORE_RELATIVE_PATH = "Pictures/SocialAI-Zero"
MEDIASTORE_ALBUM_ROOT = Path("/storage/emulated/0/Pictures/SocialAI-Zero")
MEDIASTORE_TEMP_ROOT = Path(
    "/storage/emulated/0/Download/socialai_autox_bridge/tmp"
)
_BOUNDS_RE = re.compile(
    r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]"
)


class AutoXBridgeError(RuntimeError):
    """Raised when the AutoX bridge or its evidence fails closed."""


def _default_runner(command, timeout=30):
    from android_control import _run_device_command

    return _run_device_command(command, timeout=timeout)


def _probe_value(probe, key):
    if not isinstance(probe, dict):
        return None
    if key in probe:
        return probe[key]
    value = probe
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def verify_api_probe(probe):
    """Verify the exact AutoX APIs the adapter relies on."""
    missing = [name for name in REQUIRED_API if _probe_value(probe, name) != "function"]
    result = {"ok": not missing, "missing": missing}
    if missing:
        result["errors"] = ["AUTOX_API_INCOMPLETE"]
    return result


def load_api_probe(path=None):
    """Load the device-generated AutoX API probe; fail soft when absent."""
    probe_path = Path(path) if path is not None else DEFAULT_API_PROBE_PATH
    try:
        probe = json.loads(probe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return probe if isinstance(probe, dict) else None


def detect_environment(runner=None, api_probe=None):
    """Check package, accessibility service and API availability.

    This is a precondition check only. It does not enable or grant anything.
    """
    runner = runner or _default_runner
    errors = []
    commands = {
        "packages": "pm list packages org.autojs.autoxjs.v6",
        "version": f"dumpsys package {AUTOX_PACKAGE} | grep -m1 versionName",
        "enabled_services": "settings get secure enabled_accessibility_services",
        "accessibility_enabled": "settings get secure accessibility_enabled",
        "accessibility_dump": "dumpsys accessibility | grep -E 'Enabled services|Bound services|AccessibilityService' | head -20",
    }
    outputs = {}
    for name, command in commands.items():
        try:
            outputs[name] = str(runner(command, timeout=30) or "")
        except Exception as error:
            outputs[name] = ""
            errors.append(f"AUTOX_DETECTION_ERROR:{name}:{type(error).__name__}")

    package_installed = f"package:{AUTOX_PACKAGE}" in outputs["packages"]
    if not package_installed:
        errors.append("AUTOX_NOT_INSTALLED")

    match = re.search(r"versionName[= ]+([^\s]+)", outputs["version"])
    version_name = match.group(1) if match else None

    enabled_services = outputs["enabled_services"].strip()
    accessibility_enabled = outputs["accessibility_enabled"].strip() == "1"
    service_configured = AUTOX_SERVICE in enabled_services
    service_bound = AUTOX_SERVICE in outputs["accessibility_dump"]
    if not (accessibility_enabled and service_configured and service_bound):
        errors.append("AUTOX_ACCESSIBILITY_DISABLED")

    api = verify_api_probe(api_probe)
    if not api["ok"]:
        errors.extend(api.get("errors", []))

    return {
        "ok": not errors,
        "errors": errors,
        "package_installed": package_installed,
        "version_name": version_name,
        "accessibility_enabled": accessibility_enabled,
        "service_configured": service_configured,
        "service_bound": service_bound,
        "api": api,
    }


def canonical_export_path(filename):
    """Return the one canonical SocialAI-Zero album path for ``filename``."""
    filename = str(filename or "")
    if not REQUEST_FILENAME_RE.fullmatch(filename) or filename in {".", ".."}:
        raise AutoXBridgeError("AUTOX_REQUEST_FILENAME_INVALID")
    return f"/storage/emulated/0/Pictures/SocialAI-Zero/{filename}"


def build_picker_guard(request_id, album=avi.EXPECTED_ALBUM, *,
                       canonical_path=None, expected_filename=None,
                       expected_sha256=None, expected_dimensions=None):
    """Return the exact request/result guard, including attachment identity."""
    request_id = str(request_id or "")
    if not REQUEST_ID_RE.fullmatch(request_id):
        raise AutoXBridgeError("INVALID_AUTOX_REQUEST_ID")
    filename = str(expected_filename or "")
    digest = str(expected_sha256 or "").lower()
    if not REQUEST_FILENAME_RE.fullmatch(filename) or filename in {".", ".."}:
        raise AutoXBridgeError("AUTOX_REQUEST_FILENAME_INVALID")
    if not REQUEST_SHA256_RE.fullmatch(digest):
        raise AutoXBridgeError("AUTOX_REQUEST_HASH_INVALID")
    try:
        dimensions = [int(expected_dimensions[0]), int(expected_dimensions[1])]
    except (TypeError, ValueError, IndexError):
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    if any(value <= 0 for value in dimensions):
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    path = str(canonical_path or canonical_export_path(filename))
    if path != canonical_export_path(filename):
        raise AutoXBridgeError("AUTOX_REQUEST_EXPORT_PATH_INVALID")
    return {
        "request_id": request_id,
        "source": PICKER_SOURCE,
        "command": PICKER_COMMAND,
        "package": MBS_PACKAGE,
        "album": str(album),
        "canonical_export_path": path,
        "expected_filename": filename,
        "expected_sha256": digest,
        "expected_dimensions": dimensions,
    }


def _guard_fingerprint(guard):
    """Return the stable cross-language fingerprint used in control HMACs."""
    if not isinstance(guard, dict):
        return ""
    dimensions = guard.get("expected_dimensions") or []
    try:
        width, height = int(dimensions[0]), int(dimensions[1])
    except (TypeError, ValueError, IndexError):
        return ""
    return "|".join((
        str(guard.get("request_id") or ""),
        str(guard.get("source") or ""),
        str(guard.get("command") or ""),
        str(guard.get("package") or ""),
        str(guard.get("album") or ""),
        str(guard.get("canonical_export_path") or ""),
        str(guard.get("expected_filename") or ""),
        str(guard.get("expected_sha256") or "").lower(),
        f"{width}x{height}",
    ))


def _control_payload_fingerprint(control):
    """Return a stable fingerprint of every semantic payload field."""
    parts = []
    for key in (
        "semantic",
        "text",
        "bounds",
        "thumbnail_id",
        "direction",
        "start",
        "end",
    ):
        if key not in control:
            continue
        value = control.get(key)
        if isinstance(value, (list, tuple)):
            value = ",".join(str(part) for part in value)
        parts.append(f"{key}={value}")
    return "|".join(parts)


def _control_signing_message(control):
    """Return the exact request/phase/action/nonce/payload authenticated message."""
    return "\n".join((
        CONTROL_SIGNATURE_VERSION,
        str(control.get("request_id") or ""),
        str(control.get("source") or ""),
        str(control.get("phase") or ""),
        str(control.get("action") or ""),
        str(control.get("nonce") or ""),
        str(control.get("issued_at_ms") or ""),
        _guard_fingerprint(control.get("guard")),
        _control_payload_fingerprint(control),
    ))


def _sign_control(control, secret):
    secret_bytes = str(secret or "").encode("utf-8")
    if len(secret_bytes) != CONTROL_SECRET_BYTES * 2:
        raise AutoXBridgeError("AUTOX_CONTROL_SECRET_INVALID")
    return hmac.new(
        secret_bytes,
        _control_signing_message(control).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_control_signature(control, secret):
    """Verify one authenticated control without retaining or logging its secret."""
    if not isinstance(control, dict):
        return False
    signature = str(control.get("signature") or "").lower()
    if not REQUEST_SHA256_RE.fullmatch(signature):
        return False
    try:
        expected = _sign_control(control, secret)
    except AutoXBridgeError:
        return False
    return hmac.compare_digest(signature, expected)


def _assert_no_unpaired_surrogate(value):
    """Reject text that cannot be encoded as well-formed UTF-8."""
    if isinstance(value, str):
        index = 0
        length = len(value)
        while index < length:
            codepoint = ord(value[index])
            if 0xD800 <= codepoint <= 0xDBFF:
                if (
                    index + 1 >= length
                    or not 0xDC00 <= ord(value[index + 1]) <= 0xDFFF
                ):
                    raise AutoXBridgeError("AUTOX_RESULT_SURROGATE_INVALID")
                index += 2
                continue
            if 0xDC00 <= codepoint <= 0xDFFF:
                raise AutoXBridgeError("AUTOX_RESULT_SURROGATE_INVALID")
            index += 1
        return
    if isinstance(value, (list, tuple)):
        for part in value:
            _assert_no_unpaired_surrogate(part)
        return
    if isinstance(value, dict):
        for key, part in value.items():
            if isinstance(key, str):
                _assert_no_unpaired_surrogate(key)
            _assert_no_unpaired_surrogate(part)


def _canonical_result_json(value):
    """Return the deterministic JSON form used by the result HMAC.

    Object keys are sorted by UTF-16 code unit (the ordering used by
    JavaScript's default string sort), arrays retain their observed order,
    and finite numbers are restricted to JSON-safe integers.  AutoX result
    timestamps, step numbers and bounds are all integral, so this restriction
    removes the cross-language float-formatting ambiguity without dropping
    any semantic result field.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float):
            if not value.is_integer():
                raise AutoXBridgeError("AUTOX_RESULT_NUMBER_INVALID")
            integer = int(value)
        else:
            integer = value
        if abs(integer) > RESULT_MAX_SAFE_INTEGER:
            raise AutoXBridgeError("AUTOX_RESULT_NUMBER_INVALID")
        return str(integer)
    if isinstance(value, str):
        _assert_no_unpaired_surrogate(value)
        try:
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError, UnicodeError) as error:
            raise AutoXBridgeError("AUTOX_RESULT_STRING_INVALID") from error
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(
            _canonical_result_json(part) for part in value
        ) + "]"
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise AutoXBridgeError("AUTOX_RESULT_KEY_INVALID")
        for key in value:
            _assert_no_unpaired_surrogate(key)
        encoded = []
        for key in sorted(
            value,
            key=lambda item: item.encode("utf-16-be", "surrogatepass"),
        ):
            encoded.append(
                json.dumps(key, ensure_ascii=False, separators=(",", ":"))
                + ":"
                + _canonical_result_json(value[key])
            )
        return "{" + ",".join(encoded) + "}"
    raise AutoXBridgeError("AUTOX_RESULT_VALUE_INVALID")


def canonical_result_json(value):
    """Public deterministic canonical JSON helper shared with the JS audit."""
    return _canonical_result_json(value)


def _result_signing_message(payload):
    """Return the exact canonical message authenticated for one result."""
    return RESULT_SIGNATURE_VERSION + "\n" + _canonical_result_json(payload)


def _result_secret_bytes(secret):
    secret_text = str(secret or "")
    if not re.fullmatch(r"[0-9a-f]{64}", secret_text):
        raise AutoXBridgeError("AUTOX_RESULT_SECRET_INVALID")
    return secret_text.encode("utf-8")


def sign_result(result, secret):
    """Sign every semantic result field except ``signature``.

    The signed object is the complete result object after removing only the
    signature member.  Unknown fields are included, so an attacker cannot
    alter an evidence/error field without invalidating the HMAC.
    """
    if not isinstance(result, dict):
        raise AutoXBridgeError("INVALID_AUTOX_RESULT")
    payload = {
        key: value for key, value in result.items() if key != "signature"
    }
    payload["signature_version"] = RESULT_SIGNATURE_VERSION
    signature = hmac.new(
        _result_secret_bytes(secret),
        _result_signing_message(payload).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    signed = dict(payload)
    signed["signature"] = signature
    return signed


def verify_result_signature(result, secret):
    """Verify one AutoX result over its complete semantic payload."""
    if not isinstance(result, dict):
        return False
    if result.get("signature_version") != RESULT_SIGNATURE_VERSION:
        return False
    supplied = str(result.get("signature") or "").lower()
    if not REQUEST_SHA256_RE.fullmatch(supplied):
        return False
    payload = {
        key: value for key, value in result.items() if key != "signature"
    }
    try:
        expected = hmac.new(
            _result_secret_bytes(secret),
            _result_signing_message(payload).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
    except (AutoXBridgeError, UnicodeError):
        return False
    return hmac.compare_digest(supplied, expected)


def build_picker_launch_intent():
    """Return the exact package-bound launcher intent for the MBS source."""
    return {
        "source": PICKER_SOURCE,
        "package": MBS_PACKAGE,
        "action": PICKER_LAUNCH_ACTION,
        "category": PICKER_LAUNCH_CATEGORY,
        "flags": list(PICKER_LAUNCH_FLAGS),
    }


def build_picker_request(request_id, **values):
    """Build a source- and attachment-identity-bound picker request."""
    request_id = str(request_id or "")
    album = str(values.get("album") or avi.EXPECTED_ALBUM)
    filename = str(values.get("expected_filename") or "")
    digest = str(values.get("expected_sha256") or "").lower()
    dimensions = values.get("expected_dimensions")
    try:
        dimensions = [int(dimensions[0]), int(dimensions[1])]
    except (TypeError, ValueError, IndexError):
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    path = str(values.get("canonical_export_path") or canonical_export_path(filename))
    guard = build_picker_guard(
        request_id,
        album,
        canonical_path=path,
        expected_filename=filename,
        expected_sha256=digest,
        expected_dimensions=dimensions,
    )
    request = {
        "schema_version": 2,
        "request_id": request_id,
        "source": PICKER_SOURCE,
        "command": PICKER_COMMAND,
        "guard": guard,
        "launch_intent": build_picker_launch_intent(),
        "album": album,
        "canonical_export_path": path,
        "expected_filename": filename,
        "expected_sha256": digest,
        "expected_dimensions": dimensions,
    }
    request.update(values)
    # Rebuild after update so callers cannot replace a bound field with an
    # inconsistent top-level value.
    request["request_id"] = request_id
    request["source"] = PICKER_SOURCE
    request["command"] = PICKER_COMMAND
    request["album"] = album
    request["canonical_export_path"] = path
    request["expected_filename"] = filename
    request["expected_sha256"] = digest
    request["expected_dimensions"] = dimensions
    request["guard"] = guard
    request["launch_intent"] = build_picker_launch_intent()
    return request


def _validate_picker_request(request):
    """Validate the exact request/command/guard/source before any launch."""
    if not isinstance(request, dict):
        raise AutoXBridgeError("INVALID_AUTOX_REQUEST")
    if set(request) != PICKER_REQUEST_KEYS:
        raise AutoXBridgeError("AUTOX_REQUEST_SCHEMA_INVALID")
    request_id = request.get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID_RE.fullmatch(request_id):
        raise AutoXBridgeError("INVALID_AUTOX_REQUEST_ID")
    if request.get("schema_version") != 2:
        raise AutoXBridgeError("AUTOX_REQUEST_SCHEMA_INVALID")
    if request.get("source") != PICKER_SOURCE:
        raise AutoXBridgeError("AUTOX_REQUEST_SOURCE_INVALID")
    if request.get("command") != PICKER_COMMAND:
        raise AutoXBridgeError("AUTOX_REQUEST_COMMAND_INVALID")
    if request.get("operation") != PICKER_COMMAND:
        raise AutoXBridgeError("AUTOX_REQUEST_COMMAND_INVALID")
    if request.get("album") != avi.EXPECTED_ALBUM:
        raise AutoXBridgeError("AUTOX_REQUEST_ALBUM_INVALID")
    filename = request.get("expected_filename")
    if not isinstance(filename, str) or not REQUEST_FILENAME_RE.fullmatch(filename):
        raise AutoXBridgeError("AUTOX_REQUEST_FILENAME_INVALID")
    if filename in {".", ".."}:
        raise AutoXBridgeError("AUTOX_REQUEST_FILENAME_INVALID")
    digest = request.get("expected_sha256")
    if not isinstance(digest, str) or not REQUEST_SHA256_RE.fullmatch(digest):
        raise AutoXBridgeError("AUTOX_REQUEST_HASH_INVALID")
    dimensions = request.get("expected_dimensions")
    if not isinstance(dimensions, (list, tuple)) or len(dimensions) != 2:
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    try:
        width, height = (int(dimensions[0]), int(dimensions[1]))
    except (TypeError, ValueError):
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    if width <= 0 or height <= 0:
        raise AutoXBridgeError("AUTOX_REQUEST_DIMENSIONS_INVALID")
    export_path = request.get("canonical_export_path")
    if export_path != canonical_export_path(filename):
        raise AutoXBridgeError("AUTOX_REQUEST_EXPORT_PATH_INVALID")
    expected_guard = build_picker_guard(
        request_id,
        request.get("album"),
        canonical_path=export_path,
        expected_filename=filename,
        expected_sha256=digest,
        expected_dimensions=[width, height],
    )
    if request.get("guard") != expected_guard:
        raise AutoXBridgeError("AUTOX_REQUEST_GUARD_INVALID")
    if request.get("launch_intent") != build_picker_launch_intent():
        raise AutoXBridgeError("AUTOX_LAUNCH_INTENT_INVALID")

    prepared = request.get("prepared_sequence")
    if prepared != ["IMAGE_PREPARED", "MEDIASTORE_VERIFIED"]:
        raise AutoXBridgeError("AUTOX_REQUEST_SEQUENCE_INVALID")
    for key in ("max_album_swipes", "max_grid_swipes"):
        value = request.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise AutoXBridgeError("AUTOX_REQUEST_SWIPE_LIMIT_INVALID")
        if value < 0 or value > PICKER_MAX_SWIPES:
            raise AutoXBridgeError("AUTOX_REQUEST_SWIPE_LIMIT_INVALID")
    return request_id


def _canonical_device_path(value):
    """Canonicalize local/shared/device spellings of one Android path.

    ``/sdcard`` is an alias for ``/storage/emulated/0`` on the target device.
    Termux's ``~/storage/shared`` is the same storage volume.  The canonical
    spelling is used for all ownership comparisons; display-name equality is
    never accepted as path identity.
    """
    raw = str(value or "")
    if not raw:
        return ""
    try:
        path = Path(raw).resolve(strict=False)
    except (OSError, RuntimeError):
        return ""
    text = str(path)
    shared = Path.home() / "storage" / "shared"
    try:
        resolved_shared = shared.resolve(strict=False)
        if path == resolved_shared or resolved_shared in path.parents:
            relative = path.relative_to(resolved_shared)
            text = str(Path("/storage/emulated/0") / relative)
    except (OSError, RuntimeError, ValueError):
        pass
    if text.startswith("/sdcard/"):
        text = "/storage/emulated/0/" + text[len("/sdcard/"):]
    elif text == "/sdcard":
        text = "/storage/emulated/0"
    return str(Path(text).resolve(strict=False))


def _path_is_within(path, root):
    """Return whether ``path`` is the root itself or below it.

    Both values may be strings or ``Path`` objects.  Ownership checks must
    compare canonical path objects, never raw display strings.
    """
    try:
        resolved_path = Path(path).resolve(strict=False)
        resolved_root = Path(root).resolve(strict=False)
        return resolved_path == resolved_root or resolved_root in resolved_path.parents
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _local_evidence_path(value):
    """Map a device screenshot path to its Termux-visible local evidence."""
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("/sdcard/"):
        return Path.home() / "storage" / "shared" / value[len("/sdcard/"):]
    if value.startswith("/storage/emulated/0/"):
        return Path.home() / "storage" / "shared" / value[len("/storage/emulated/0/"):]
    return Path(value)


def _recompute_evidence_sha256(value):
    """Return the locally recomputed SHA-256, or ``None`` when unavailable."""
    path = _local_evidence_path(value)
    if path is None:
        return None
    try:
        if not path.is_file():
            return None
        return _sha256_file(path)
    except OSError:
        return None


def _image_dimensions(path):
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except (OSError, ValueError, TypeError, SyntaxError):
        return None
    return int(width), int(height)


class AutoXBridge:
    """Write a bounded request, launch AutoX, and read one fresh result."""

    def __init__(self, root=None, device_runner=None, script_path=None,
                 script_launcher=None, script_verifier=None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.root.mkdir(parents=True, exist_ok=True)
        self.device_runner = device_runner or _default_runner
        self.script_path = Path(script_path) if script_path else DEFAULT_SCRIPT_PATH
        self.started_at = 0.0
        self.last_request_id = None
        self._request_contexts = {}
        self._control_secrets = {}
        self._staged_scripts = {}
        self._request_started_at = {}
        self._accepted_result_signatures = set()
        self._accepted_result_steps = {}
        self._state_lock = threading.RLock()
        self.script_launcher = script_launcher or self._default_script_launcher
        self.script_verifier = script_verifier or verify_staged_autox_script

    @staticmethod
    def _default_script_launcher(script_path, request_path, timeout=30,
                                 control_secret=None, result_path=None,
                                 control_path=None):
        from android_control import launch_autox_script

        return launch_autox_script(
            script_path,
            request_path,
            timeout=timeout,
            control_secret=control_secret,
            result_path=result_path,
            control_path=control_path,
        )

    def _transaction_dir(self, request_id):
        request_id = str(request_id or "")
        if not REQUEST_ID_RE.fullmatch(request_id):
            raise AutoXBridgeError("INVALID_AUTOX_REQUEST_ID")
        return self.root / TRANSACTION_DIR_NAME / request_id

    def request_path_for(self, request_id):
        """Return the unique local request path for one request id."""
        return self._transaction_dir(request_id) / REQUEST_NAME

    def result_path_for(self, request_id):
        """Return the unique local result path for one request id."""
        return self._transaction_dir(request_id) / RESULT_NAME

    def control_path_for(self, request_id):
        """Return the unique local control path for one request id."""
        return self._transaction_dir(request_id) / CONTROL_NAME

    @staticmethod
    def _device_path(path):
        """Translate a Termux shared-storage path to the Android /sdcard path."""
        shared = (Path.home() / "storage" / "shared").resolve()
        try:
            resolved = Path(path).resolve()
            if resolved.is_relative_to(shared):
                return "/sdcard/" + str(resolved.relative_to(shared))
        except OSError:
            pass
        return str(path)

    def _read_request_file(self, request_id):
        path = self.request_path_for(request_id)
        if not path.is_file():
            return None
        try:
            request = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return request if isinstance(request, dict) else None

    def start(self, request):
        request_id = _validate_picker_request(request)
        with self._state_lock:
            if request_id in self._control_secrets:
                raise AutoXBridgeError("AUTOX_REQUEST_ALREADY_ACTIVE")
            prior_ids = [
                active_id for active_id in self._control_secrets
                if active_id != request_id
            ]
            control_secret = secrets.token_hex(CONTROL_SECRET_BYTES)
            self._request_contexts[request_id] = dict(request)
            self._control_secrets[request_id] = control_secret
            self._request_started_at[request_id] = time.time()
            self.last_request_id = request_id
            self.started_at = self._request_started_at[request_id]

        # Signal prior executors cooperatively. Each stop remains bound to
        # that executor's own request/guard and is written only to its unique
        # control path; no concurrent request state is replaced.
        for prior_id in prior_ids:
            try:
                self.write_control(prior_id, "stop", phase="STOP")
            except AutoXBridgeError:
                pass
        if prior_ids:
            time.sleep(1.5)

        # The validated MBS launch intent uses NEW_TASK|CLEAR_TASK, which
        # resets the stale composer/picker without force-stopping AutoX.
        # Force-stopping AutoX would revoke MediaProjection consent and
        # unbind accessibility, so no process termination is issued here.
        transaction_dir = self._transaction_dir(request_id)
        transaction_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(transaction_dir, 0o700)
        except OSError:
            pass
        request_path = self.request_path_for(request_id)
        result_path = self.result_path_for(request_id)
        control_path = self.control_path_for(request_id)
        payload = json.dumps(request, sort_keys=True)
        temporary = request_path.with_name(f".{REQUEST_NAME}.{request_id}.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(request_path)

        try:
            staged_path, staged_sha256 = stage_audited_autox_script(
                self.root,
                source_path=self.script_path,
                request_id=request_id,
            )
        except AutoXBridgeError:
            self._abort_start(request_id)
            raise
        except Exception as error:
            self._abort_start(request_id)
            raise AutoXBridgeError(
                f"AUTOX_STAGED_SCRIPT_CREATE_FAILED:{type(error).__name__}"
            ) from error
        with self._state_lock:
            self._staged_scripts[request_id] = {
                "path": staged_path,
                "sha256": staged_sha256,
                "device_path": self._device_path(staged_path),
            }
        try:
            self.script_verifier(staged_path)
        except AutoXBridgeError:
            self._abort_start(request_id)
            raise
        except Exception as error:
            self._abort_start(request_id)
            raise AutoXBridgeError(
                f"AUTOX_SCRIPT_INTEGRITY_CHECK_FAILED:{type(error).__name__}"
            ) from error
        try:
            self.script_launcher(
                self._staged_scripts[request_id]["device_path"],
                self._device_path(request_path),
                timeout=30,
                control_secret=control_secret,
                result_path=self._device_path(result_path),
                control_path=self._device_path(control_path),
            )
        except Exception as error:
            self._abort_start(request_id)
            raise AutoXBridgeError(f"AUTOX_LAUNCH_FAILED:{type(error).__name__}") from error
        return request_path

    def _abort_start(self, request_id):
        """Remove one failed request's private state without touching peers."""
        self.cleanup_staged_script(request_id)
        with self._state_lock:
            self._control_secrets.pop(str(request_id), None)
            self._request_contexts.pop(str(request_id), None)
            self._request_started_at.pop(str(request_id), None)
        for path in (
            self.request_path_for(request_id),
            self.result_path_for(request_id),
            self.control_path_for(request_id),
        ):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def cleanup_staged_script(self, request_id):
        """Remove one request's staged script after it has been read/finished."""
        request_id = str(request_id)
        staged = self._staged_scripts.pop(request_id, None)
        if not isinstance(staged, dict):
            return False
        path = staged.get("path")
        try:
            Path(path).unlink(missing_ok=True)
        except (OSError, TypeError):
            return False
        return True

    def _expected_staged_script(self, request_id):
        staged = self._staged_scripts.get(str(request_id))
        return staged if isinstance(staged, dict) else None

    def _expected_guard(self, request_id):
        context = self._request_contexts.get(str(request_id))
        if not isinstance(context, dict):
            request = self._read_request_file(request_id)
            if isinstance(request, dict):
                try:
                    validated_id = _validate_picker_request(request)
                except AutoXBridgeError:
                    validated_id = None
                if validated_id == str(request_id):
                    context = request
                    self._request_contexts[validated_id] = dict(request)
        if not isinstance(context, dict):
            return None
        guard = context.get("guard")
        return guard if isinstance(guard, dict) else None

    def _validate_result_envelope(self, result, request_id):
        if not isinstance(result, dict):
            raise AutoXBridgeError("INVALID_AUTOX_RESULT")
        secret = self._control_secrets.get(str(request_id))
        if not secret:
            raise AutoXBridgeError("AUTOX_RESULT_CONTEXT_REQUIRED")
        # Authenticate before inspecting or acting on any semantic field,
        # including FAILED and future-stage results.
        if not verify_result_signature(result, secret):
            raise AutoXBridgeError("AUTOX_RESULT_SIGNATURE_INVALID")
        if result.get("request_id") != request_id:
            raise AutoXBridgeError(
                f"STALE_AUTOX_RESULT:expected={request_id},"
                f"found={result.get('request_id')}"
            )
        if result.get("source") != PICKER_SOURCE:
            raise AutoXBridgeError("AUTOX_RESULT_SOURCE_INVALID")
        if result.get("command") != PICKER_COMMAND:
            raise AutoXBridgeError("AUTOX_RESULT_COMMAND_INVALID")
        expected_guard = self._expected_guard(request_id)
        if expected_guard is None or result.get("guard") != expected_guard:
            raise AutoXBridgeError("AUTOX_RESULT_GUARD_INVALID")
        for key in (
            "canonical_export_path",
            "expected_filename",
            "expected_sha256",
            "expected_dimensions",
        ):
            if result.get(key) != expected_guard.get(key):
                raise AutoXBridgeError("AUTOX_RESULT_ATTACHMENT_IDENTITY_MISMATCH")
        staged = self._expected_staged_script(request_id)
        if staged is None:
            raise AutoXBridgeError("AUTOX_RESULT_SCRIPT_CONTEXT_MISSING")
        if (
            result.get("script_source") != staged.get("device_path")
            or result.get("script_sha256") != staged.get("sha256")
        ):
            raise AutoXBridgeError("AUTOX_RESULT_SCRIPT_IDENTITY_MISMATCH")
        screenshot = result.get("screenshot")
        if screenshot is not None:
            if not isinstance(screenshot, str) or not screenshot:
                raise AutoXBridgeError("SCREENSHOT_EVIDENCE_MISSING")
            supplied_digest = result.get("screenshot_sha256")
            if (
                not isinstance(supplied_digest, str)
                or not REQUEST_SHA256_RE.fullmatch(supplied_digest)
            ):
                raise AutoXBridgeError("SCREENSHOT_HASH_MISSING")
            computed_digest = _recompute_evidence_sha256(screenshot)
            if computed_digest is None:
                raise AutoXBridgeError("SCREENSHOT_EVIDENCE_MISSING")
            if supplied_digest.lower() != computed_digest:
                raise AutoXBridgeError("SCREENSHOT_HASH_MISMATCH")
        captured_at = result.get("captured_at")
        if not isinstance(captured_at, (int, float)) or isinstance(captured_at, bool):
            raise AutoXBridgeError("AUTOX_RESULT_MISSING_TIMESTAMP")
        now = time.time()
        request_started_at = self._request_started_at.get(str(request_id), 0.0)
        if request_started_at and (
            float(captured_at) < request_started_at - 5
            or float(captured_at) > now + 5
            or now - float(captured_at) > RESULT_MAX_AGE_SECONDS
        ):
            raise AutoXBridgeError("STALE_AUTOX_RESULT")
        return result

    def _accept_result_once(self, result, request_id=None):
        signature = str(result.get("signature") or "")
        if signature in self._accepted_result_signatures:
            raise AutoXBridgeError("AUTOX_RESULT_REPLAYED")
        step = result.get("step")
        if request_id is not None and isinstance(step, int):
            previous_step = self._accepted_result_steps.get(str(request_id))
            if previous_step is not None and step <= previous_step:
                raise AutoXBridgeError("AUTOX_RESULT_REPLAYED")
        self._accepted_result_signatures.add(signature)
        if request_id is not None and isinstance(step, int):
            self._accepted_result_steps[str(request_id)] = step
        return result

    def wait_for_result(self, request_id, timeout=120.0, poll_interval=0.5):
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            result = self.read_result(request_id=request_id)
            if isinstance(result, dict):
                result = self._validate_result_envelope(result, request_id)
                captured_at = result.get("captured_at")
                if not isinstance(captured_at, (int, float)):
                    raise AutoXBridgeError("AUTOX_RESULT_MISSING_TIMESTAMP")
                request_started_at = self._request_started_at.get(
                    str(request_id), self.started_at
                )
                if float(captured_at) < request_started_at - 5:
                    raise AutoXBridgeError("STALE_AUTOX_RESULT")
                return self._accept_result_once(result, request_id=request_id)
            time.sleep(max(0.01, float(poll_interval)))
        raise AutoXBridgeError("AUTOX_RESULT_TIMEOUT")

    def read_result(self, request_id=None):
        """Read and authenticate the current AutoX result.

        ``request_id`` should be supplied whenever a request is active.  If
        omitted, the result's claimed request id selects a secret already held
        by this bridge.  Unknown or invalid results are rejected rather than
        returned as trusted data.
        """
        effective_request_id = str(request_id or self.last_request_id or "")
        if not effective_request_id:
            raise AutoXBridgeError("AUTOX_RESULT_CONTEXT_REQUIRED")
        result_path = self.result_path_for(effective_request_id)
        if not result_path.is_file():
            return None
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(result, dict):
            return None
        secret = self._control_secrets.get(effective_request_id)
        if not secret:
            raise AutoXBridgeError("AUTOX_RESULT_CONTEXT_REQUIRED")
        # Authenticate the complete payload before inspecting any envelope
        # field.  A forged foreign request id must be reported as an invalid
        # signature, never as a trusted stale/foreign result.
        if not verify_result_signature(result, secret):
            raise AutoXBridgeError("AUTOX_RESULT_SIGNATURE_INVALID")
        if result.get("request_id") != effective_request_id:
            raise AutoXBridgeError(
                f"STALE_AUTOX_RESULT:expected={effective_request_id},"
                f"found={result.get('request_id')}"
            )
        return result

    def wait_for_step(self, request_id, after_step, timeout=30.0, poll_interval=0.1):
        """Wait for a strictly newer, authenticated result for this request."""
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            result = self.read_result(request_id=request_id)
            if isinstance(result, dict):
                # A foreign, forged or stale result is rejected, never ignored:
                # it can otherwise advance a newer request with old evidence.
                self._validate_result_envelope(result, request_id)
                step = result.get("step")
                signature = str(result.get("signature") or "")
                if signature in self._accepted_result_signatures:
                    raise AutoXBridgeError("AUTOX_RESULT_REPLAYED")
                if isinstance(step, int) and isinstance(after_step, int):
                    if step <= after_step:
                        continue
                    if step != after_step + 1:
                        raise AutoXBridgeError("AUTOX_RESULT_STEP_INVALID")
                    return self._accept_result_once(result, request_id=request_id)
            time.sleep(max(0.01, float(poll_interval)))
        raise AutoXBridgeError("AUTOX_STEP_TIMEOUT")

    @staticmethod
    def _validate_bounds(value):
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise AutoXBridgeError("AUTOX_CONTROL_BOUNDS_INVALID")
        try:
            bounds = tuple(int(part) for part in value)
        except (TypeError, ValueError):
            raise AutoXBridgeError("AUTOX_CONTROL_BOUNDS_INVALID")
        if not (0 <= bounds[0] < bounds[2] <= 10000 and
                0 <= bounds[1] < bounds[3] <= 10000):
            raise AutoXBridgeError("AUTOX_CONTROL_BOUNDS_INVALID")
        return list(bounds)

    def _validate_control_payload(self, action, kwargs, phase):
        phase = str(phase or "")
        allowed_actions = CONTROL_PHASE_ACTIONS.get(phase)
        if allowed_actions is None or action not in allowed_actions:
            raise AutoXBridgeError("AUTOX_CONTROL_NOT_ALLOWED")
        if action == "continue":
            if kwargs:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            return {}
        if action == "tap_bounds":
            if set(kwargs) != {"semantic", "bounds"}:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            if kwargs.get("semantic") != "album_dropdown":
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            bounds = self._validate_bounds(kwargs["bounds"])
            # The Gallery dropdown is in the picker header, not in the grid or
            # footer where publication/caption controls can occur.
            if not (900 <= bounds[1] < 1600 and bounds[3] <= 1650):
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            if bounds[2] - bounds[0] > 240 or bounds[3] - bounds[1] > 140:
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            return {"semantic": "album_dropdown", "bounds": bounds}
        if action == "tap_text":
            # Album selection is resolved from a fresh exact live-node match
            # inside AutoX.  Coordinates are intentionally absent from the
            # signed payload so they cannot become a fallback tap target.
            if set(kwargs) != {"semantic", "text"}:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            if (
                kwargs.get("semantic") != "album_select"
                or kwargs.get("text") != avi.EXPECTED_ALBUM
            ):
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            return {
                "semantic": "album_select",
                "text": avi.EXPECTED_ALBUM,
            }
        if action == "select_bounds":
            if set(kwargs) != {"semantic", "bounds", "thumbnail_id"}:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            if kwargs.get("semantic") != "image_select":
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            thumbnail_id = kwargs.get("thumbnail_id")
            if not isinstance(thumbnail_id, str) or not thumbnail_id:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            bounds = self._validate_bounds(kwargs["bounds"])
            if bounds[1] < 700 or bounds[3] > 2200:
                raise AutoXBridgeError("AUTOX_CONTROL_SEMANTIC_INVALID")
            return {
                "semantic": "image_select",
                "bounds": bounds,
                "thumbnail_id": thumbnail_id,
            }
        if action == "confirm":
            if set(kwargs) != {"semantic"} or kwargs.get("semantic") != "picker_done":
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            return {"semantic": "picker_done"}
        expected_swipes = {
            "swipe_album": ((320, 1780), (320, 1420)),
            "swipe_grid": ((540, 2000), (540, 1450)),
        }
        if action in expected_swipes:
            if set(kwargs) != {"direction", "start", "end"} or kwargs.get("direction") != "up":
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            expected_start, expected_end = expected_swipes[action]
            try:
                start = tuple(int(part) for part in kwargs.get("start", ()))
                end = tuple(int(part) for part in kwargs.get("end", ()))
            except (TypeError, ValueError):
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            if start != expected_start or end != expected_end:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            return {"direction": "up", "start": list(start), "end": list(end)}
        if action in {"finish", "handoff_release", "stop"}:
            if kwargs:
                raise AutoXBridgeError("AUTOX_CONTROL_PAYLOAD_INVALID")
            return {}
        raise AutoXBridgeError("AUTOX_CONTROL_NOT_ALLOWED")

    def write_control(self, request_id, action, *, phase=None, **kwargs):
        """Write one request/phase/action-bound, HMAC-authenticated control."""
        if not request_id or not action:
            raise AutoXBridgeError("INVALID_AUTOX_CONTROL")
        request_id = str(request_id)
        action = str(action)
        phase = str(phase or "")
        payload = self._validate_control_payload(action, kwargs, phase)
        context = self._request_contexts.get(request_id)
        secret = self._control_secrets.get(request_id)
        if not isinstance(context, dict) or not secret:
            raise AutoXBridgeError("AUTOX_CONTROL_CONTEXT_REQUIRED")
        guard = context.get("guard")
        if not isinstance(guard, dict):
            raise AutoXBridgeError("AUTOX_CONTROL_CONTEXT_REQUIRED")
        issued_at_ms = int(time.time() * 1000)
        control = {
            "request_id": request_id,
            "source": PICKER_SOURCE,
            "command": action,
            "action": action,
            "phase": phase,
            "guard": guard,
            "issued_at_ms": issued_at_ms,
            "nonce": secrets.token_hex(16),
            "signature_version": CONTROL_SIGNATURE_VERSION,
        }
        control.update(payload)
        control["signature"] = _sign_control(control, secret)
        control_path = self.control_path_for(request_id)
        temporary = control_path.with_name(
            f".{CONTROL_NAME}.{request_id}.{secrets.token_hex(8)}.tmp"
        )
        temporary.write_text(json.dumps(control, sort_keys=True), encoding="utf-8")
        temporary.replace(control_path)
        return control_path

    def approve_media_projection(self, timeout=10.0, poll_interval=0.25):
        """Tap only the exact Android SystemUI MediaProjection consent node.

        Both the focused activity and the clickable node's package are
        required.  UI text alone is never sufficient, and the focus is read
        again immediately before the tap to reduce the remaining device-focus
        race.
        """
        deadline = time.monotonic() + float(timeout)
        prompt_seen = False
        while time.monotonic() < deadline:
            try:
                focus = str(self.device_runner(
                    "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4",
                    timeout=20,
                ) or "")
            except Exception:
                focus = ""
            focus_ok = _media_projection_focus_ok(focus)
            if focus_ok:
                prompt_seen = True
            else:
                time.sleep(max(0.01, float(poll_interval)))
                continue
            try:
                xml = str(self.device_runner(
                    "uiautomator dump /sdcard/socialai_media_projection.xml >/dev/null 2>&1; "
                    "cat /sdcard/socialai_media_projection.xml",
                    timeout=30,
                ) or "")
            except Exception:
                # Transient Shizuku timeouts are common; retry until deadline.
                time.sleep(max(0.01, float(poll_interval)))
                continue
            buttons = _find_start_now_buttons(xml)
            if not buttons:
                # The hierarchy can be partial or captured before 'Start now'
                # is rendered; retry while within the deadline.
                time.sleep(max(0.01, float(poll_interval)))
                continue
            if len(buttons) > 1:
                raise AutoXBridgeError("MEDIA_PROJECTION_BUTTON_AMBIGUOUS")
            try:
                final_focus = str(self.device_runner(
                    "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' | head -4",
                    timeout=20,
                ) or "")
            except Exception:
                final_focus = ""
            if not _media_projection_focus_ok(final_focus):
                time.sleep(max(0.01, float(poll_interval)))
                continue
            x, y = buttons[0]
            try:
                self.device_runner(f"input tap {x} {y}", timeout=20)
            except Exception as error:
                raise AutoXBridgeError(f"MEDIA_PROJECTION_TAP_FAILED:{type(error).__name__}") from error
            time.sleep(0.5)
            return True
        if prompt_seen:
            # A visible consent prompt that was never approved means the
            # script is blocked on screen capture. Never treat it as absent.
            raise AutoXBridgeError("MEDIA_PROJECTION_APPROVAL_TIMEOUT")
        return False

    def capture_screenshot(self, path):
        """Capture to a fixed device path and atomically publish the exact bytes."""
        target = Path(path)
        if target.suffix.lower() != ".png" or "\x00" in str(target):
            raise AutoXBridgeError("SCREENSHOT_PATH_INVALID")
        try:
            resolved = target.resolve(strict=False)
            bridge_root = self.root.resolve(strict=False)
        except (OSError, RuntimeError):
            raise AutoXBridgeError("SCREENSHOT_PATH_INVALID")
        try:
            relative = resolved.relative_to(bridge_root)
        except ValueError:
            raise AutoXBridgeError("SCREENSHOT_PATH_NOT_ALLOWED")
        if not relative.parts or any(
            not SAFE_EVIDENCE_COMPONENT_RE.fullmatch(part)
            for part in relative.parts
        ):
            raise AutoXBridgeError("SCREENSHOT_PATH_INVALID")

        try:
            output = str(self.device_runner(
                f"screencap -p {DEVICE_SCREENSHOT_PATH}",
                timeout=30,
            ) or "")
        except Exception as error:
            raise AutoXBridgeError(
                f"SCREENSHOT_FAILED:{type(error).__name__}"
            ) from error
        digest_match = re.search(r"\b([0-9a-fA-F]{64})\b", output)
        if not digest_match:
            raise AutoXBridgeError("SCREENSHOT_HASH_MISSING")

        # android_control captures at one fixed device path and exposes the
        # exact Termux-visible copy.  Read those bytes once, then publish them
        # atomically to the validated bridge destination.
        from android_control import SHARED_SCREENSHOT

        source = Path(SHARED_SCREENSHOT)
        try:
            payload = source.read_bytes()
        except OSError as error:
            raise AutoXBridgeError("SCREENSHOT_MISSING") from error
        if not payload:
            raise AutoXBridgeError("SCREENSHOT_MISSING")
        computed = hashlib.sha256(payload).hexdigest()
        if computed != digest_match.group(1).lower():
            raise AutoXBridgeError("SCREENSHOT_HASH_MISMATCH")

        try:
            resolved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{resolved.name}.", suffix=".tmp",
                dir=str(resolved.parent),
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    descriptor = None
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
                os.replace(temporary, resolved)
            finally:
                if descriptor is not None:
                    os.close(descriptor)
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        except OSError as error:
            raise AutoXBridgeError(
                f"SCREENSHOT_COPY_FAILED:{type(error).__name__}"
            ) from error
        try:
            published = _sha256_file(resolved)
        except OSError as error:
            raise AutoXBridgeError("SCREENSHOT_MISSING") from error
        if published != computed:
            raise AutoXBridgeError("SCREENSHOT_HASH_MISMATCH")
        return resolved


def _media_projection_focus_ok(value):
    """Return whether the current focused activity is the known prompt."""
    text = str(value or "")
    for line in text.splitlines():
        if "mCurrentFocus=" not in line:
            continue
        match = re.search(
            r"mCurrentFocus=.*?([A-Za-z][A-Za-z0-9_.]*)/"
            r"([A-Za-z0-9_.$]+)",
            line,
        )
        if not match:
            continue
        if (
            match.group(1) == "com.android.systemui"
            and match.group(2)
            == "com.android.systemui.media.MediaProjectionPermissionActivity"
        ):
            return True
    return False


def _find_start_now_buttons(xml):
    """Locate exact clickable SystemUI 'Start now' nodes in a hierarchy."""
    buttons = []
    try:
        root = ET.fromstring(xml)
        for node in root.iter("node"):
            if (node.get("text") or "") != "Start now":
                continue
            if node.get("clickable") != "true":
                continue
            if node.get("package") != "com.android.systemui":
                continue
            center = _bounds_center(node.get("bounds") or "")
            if center is not None:
                buttons.append(center)
        return buttons
    except ET.ParseError:
        pass

    for tag in re.findall(r"<node\b[^>]*>", xml):
        values = dict(re.findall(r'([A-Za-z0-9_.-]+)="([^"]*)"', tag))
        if values.get("text") != "Start now" or values.get("clickable") != "true":
            continue
        if values.get("package") != "com.android.systemui":
            continue
        center = _bounds_center(values.get("bounds") or "")
        if center is not None:
            buttons.append(center)
    return buttons


def _bounds_center(value):
    match = _BOUNDS_RE.fullmatch(value.strip())
    if not match:
        return None
    left, top, right, bottom = (int(part) for part in match.groups())
    if left >= right or top >= bottom:
        return None
    return (left + right) // 2, (top + bottom) // 2


def _parse_mediastore_rows(output):
    rows = []
    for line in str(output or "").splitlines():
        if not line.strip().startswith("Row:"):
            continue
        row = {}
        for key, value in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)=([^,]+)", line):
            row[key] = value.strip()
        if row:
            rows.append(row)
    return rows


def _query_mediastore(display_name, runner):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", display_name):
        return None, "MEDIASTORE_NAME_INVALID"
    command = (
        "content query --uri content://media/external/images/media "
        "--projection _id:_display_name:_data:mime_type:width:height:_size:relative_path:is_pending "
        f"--where \"_display_name='{display_name}'\""
    )
    try:
        return _parse_mediastore_rows(runner(command, timeout=30)), None
    except Exception as error:
        return None, f"MEDIASTORE_QUERY_FAILED:{type(error).__name__}"


def _register_mediastore(request, device_runner=None):
    """Insert/verify one canonical MediaStore row in the owned album."""
    runner = device_runner or _default_runner
    path = Path(request.get("path") or "")
    try:
        if not path.is_file():
            return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED"}
        canonical_path = _canonical_device_path(path)
        if not canonical_path:
            return {"ok": False, "error_code": "MEDIASTORE_SOURCE_UNRESOLVABLE"}
        canonical_path_obj = Path(canonical_path)
        if not canonical_path_obj.is_file():
            return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED"}
    except (OSError, RuntimeError, TypeError):
        return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED"}

    album_root = _canonical_device_path(MEDIASTORE_ALBUM_ROOT)
    temp_root = _canonical_device_path(MEDIASTORE_TEMP_ROOT)
    source_in_album = _path_is_within(canonical_path_obj, album_root)
    source_in_temp = _path_is_within(canonical_path_obj, temp_root)
    if not (source_in_album or source_in_temp):
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_NOT_OWNED"}

    name = path.name
    if not REQUEST_FILENAME_RE.fullmatch(name) or name in {".", ".."}:
        return {"ok": False, "error_code": "MEDIASTORE_NAME_INVALID"}
    if canonical_path_obj.name != name:
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_NAME_MISMATCH"}
    if source_in_album and canonical_path_obj != Path(album_root) / name:
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_NOT_OWNED"}
    try:
        width = int(request["width"])
        height = int(request["height"])
        size = int(request["size"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "error_code": "MEDIASTORE_METADATA_INVALID"}
    if width <= 0 or height <= 0 or size <= 0:
        return {"ok": False, "error_code": "MEDIASTORE_METADATA_INVALID"}
    mime_type = str(request.get("mime_type") or "image/png").lower()
    if mime_type not in MEDIASTORE_MIME_TYPES:
        return {"ok": False, "error_code": "MEDIASTORE_MIME_INVALID"}
    suffix = canonical_path_obj.suffix.lower()
    expected_mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(suffix)
    if expected_mime is None or expected_mime != mime_type:
        return {"ok": False, "error_code": "MEDIASTORE_MIME_SOURCE_MISMATCH"}
    relative_path = MEDIASTORE_RELATIVE_PATH

    try:
        actual_size = canonical_path_obj.stat().st_size
        actual_sha256 = _sha256_file(canonical_path_obj)
        actual_dimensions = _image_dimensions(canonical_path_obj)
    except OSError:
        return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED"}
    if actual_size != size:
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_SIZE_MISMATCH"}
    if actual_dimensions != (width, height):
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_DIMENSION_MISMATCH"}
    expected_sha256 = str(request.get("sha256") or "").lower()
    if not expected_sha256:
        return {"ok": False, "error_code": "MEDIASTORE_EXPECTED_HASH_REQUIRED"}
    if not REQUEST_SHA256_RE.fullmatch(expected_sha256):
        return {"ok": False, "error_code": "MEDIASTORE_EXPECTED_HASH_INVALID"}
    if actual_sha256 != expected_sha256:
        return {"ok": False, "error_code": "MEDIASTORE_SOURCE_HASH_MISMATCH"}

    rows, error = _query_mediastore(name, runner)
    if error:
        return {"ok": False, "error_code": error}
    if rows and len(rows) > 1:
        return {"ok": False, "error_code": "MEDIASTORE_AMBIGUOUS", "rows": rows}
    if not rows:
        command = (
            "content insert --uri content://media/external/images/media "
            f"--bind _display_name:s:{name} "
            f"--bind mime_type:s:{mime_type} "
            f"--bind relative_path:s:{relative_path} "
            f"--bind _data:s:{canonical_path} "
            f"--bind width:i:{width} --bind height:i:{height} "
            f"--bind _size:i:{size} --bind is_pending:i:0"
        )
        try:
            runner(command, timeout=30)
        except Exception as error:
            return {"ok": False, "error_code": f"MEDIASTORE_INSERT_FAILED:{type(error).__name__}"}
        rows, error = _query_mediastore(name, runner)
        if error:
            return {"ok": False, "error_code": error}
    if len(rows) != 1:
        return {"ok": False, "error_code": "MEDIASTORE_AMBIGUOUS", "rows": rows}
    row = rows[0]
    row_path = _canonical_device_path(row.get("_data") or "")
    row_path_obj = Path(row_path) if row_path else None
    expected_row_path = Path(album_root) / name
    data_ok = bool(
        row_path_obj
        and row_path_obj == expected_row_path
        and _path_is_within(row_path_obj, album_root)
    )
    row_relative = str(row.get("relative_path") or "").strip("/")
    try:
        metadata_ok = (
            int(row.get("width", -1)) == width
            and int(row.get("height", -1)) == height
            and int(row.get("_size", -1)) == size
        )
    except (TypeError, ValueError):
        metadata_ok = False
    if not (
        row.get("_display_name") == name
        and data_ok
        and row.get("mime_type") == mime_type
        and metadata_ok
        and str(row.get("is_pending")) == "0"
        and row_relative == relative_path
    ):
        return {"ok": False, "error_code": "MEDIASTORE_IDENTITY_MISMATCH", "row": row}
    # Verify the bytes and dimensions of the actual album-row file. A temporary
    # export is only a source; the MediaStore identity is the canonical album
    # file that the picker will actually display.
    try:
        album_row_hash = _sha256_file(expected_row_path)
        album_row_dimensions = _image_dimensions(expected_row_path)
        album_row_size = expected_row_path.stat().st_size
    except OSError:
        return {"ok": False, "error_code": "MEDIASTORE_ALBUM_ROW_MISSING", "row": row}
    if (
        album_row_hash != actual_sha256
        or album_row_hash != expected_sha256
        or album_row_dimensions != (width, height)
        or album_row_size != size
        or expected_row_path.name != name
    ):
        return {
            "ok": False,
            "error_code": "MEDIASTORE_ALBUM_ROW_IDENTITY_MISMATCH",
            "row": row,
        }
    return {
        "ok": True,
        "status": "MEDIA_REGISTERED",
        "path": str(expected_row_path),
        "canonical_export_path": str(expected_row_path),
        "source_path": canonical_path,
        "relative_path": relative_path,
        "filename": name,
        "sha256": album_row_hash,
        "width": width,
        "height": height,
        "row": row,
    }


def restricted_prepare(request, device_runner=None):
    """Prepare/verify the exact image without exposing shell execution.

    Allowed operations are export, MediaStore registration/verification, the
    composed preparation flow, and bounded screenshot capture. Every image
    operation requires candidate/evidence identity bindings supplied by
    Python.
    """
    if not isinstance(request, dict):
        raise AutoXBridgeError("RESTRICTED_REQUEST_INVALID")
    operation = request.get("operation")
    if operation not in {
        "export_shared_image",
        "index_and_verify",
        "register_mediastore",
        "prepare_candidate_image",
        "capture_screenshot",
    }:
        raise AutoXBridgeError("RESTRICTED_OPERATION_REJECTED")

    if operation == "capture_screenshot":
        bridge = AutoXBridge(root=request.get("root"), device_runner=device_runner)
        path = request.get("path")
        if not path:
            raise AutoXBridgeError("SCREENSHOT_PATH_INVALID")
        return {"ok": True, "path": str(bridge.capture_screenshot(path))}

    from shared_image_export import export_shared_image
    from media_indexer import STATUS_INDEXED, index_and_verify

    candidate = request.get("candidate")
    if not isinstance(candidate, dict):
        raise AutoXBridgeError("CANDIDATE_BINDING_REQUIRED")
    expected_candidate_id = request.get("expected_candidate_id") or candidate.get("id") or candidate.get("candidate_id")
    expected_fingerprint = request.get("expected_fingerprint") or candidate.get("fingerprint")
    if not expected_candidate_id:
        raise AutoXBridgeError("CANDIDATE_BINDING_REQUIRED")

    def _export():
        private_path = request.get("private_path")
        if not private_path:
            raise AutoXBridgeError("PRIVATE_IMAGE_REQUIRED")
        return export_shared_image(
            private_path,
            identity=expected_candidate_id,
            out_root=request.get("out_root"),
            image_evidence=request.get("image_evidence"),
            candidate=candidate,
            expected_candidate_id=expected_candidate_id,
            expected_fingerprint=expected_fingerprint,
        )

    def _index(shared_path):
        if not shared_path:
            raise AutoXBridgeError("SHARED_IMAGE_REQUIRED")
        return index_and_verify(
            shared_path,
            timeout_seconds=float(request.get("timeout_seconds", 30.0)),
            poll_interval=float(request.get("poll_interval", 2.0)),
            image_evidence=request.get("image_evidence"),
            candidate=candidate,
            expected_candidate_id=expected_candidate_id,
            expected_fingerprint=expected_fingerprint,
        )

    if operation == "export_shared_image":
        exported = _export()
        return {"ok": bool(exported.get("ok")), "export": exported}

    if operation == "index_and_verify":
        status, info = _index(request.get("shared_path"))
        return {"ok": status == STATUS_INDEXED, "status": status, "info": info}

    if operation == "register_mediastore":
        shared_path = request.get("shared_path") or request.get("path")
        try:
            size = Path(shared_path).stat().st_size
        except (OSError, TypeError):
            return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED"}
        return _register_mediastore({
            "path": shared_path,
            "width": request.get("width"),
            "height": request.get("height"),
            "size": size,
            "mime_type": request.get("mime_type") or "image/png",
            "sha256": request.get("sha256"),
            "album_root": request.get("album_root"),
        }, device_runner)

    exported = _export()
    if not exported.get("ok"):
        return {"ok": False, "error_code": exported.get("error_code") or "IMAGE_EXPORT_FAILED", "export": exported}
    shared_path = exported.get("shared_path")
    try:
        shared_size = Path(shared_path).stat().st_size
    except (OSError, TypeError):
        return {"ok": False, "error_code": "SHARED_IMAGE_REQUIRED", "export": exported}
    info = _register_mediastore({
        "path": shared_path,
        "width": exported.get("width"),
        "height": exported.get("height"),
        "size": shared_size,
        "mime_type": exported.get("mime_type") or "image/png",
        "sha256": exported.get("sha256"),
    }, device_runner)
    if not info.get("ok"):
        return {"ok": False, "error_code": info.get("error_code"), "export": exported, "mediastore": info}
    if info.get("sha256") != exported.get("sha256"):
        return {"ok": False, "error_code": "IMAGE_HASH_MISMATCH", "export": exported, "mediastore": info}
    expected_dimensions = request.get("expected_dimensions")
    if expected_dimensions:
        try:
            actual_dimensions = [int(expected_dimensions[0]), int(expected_dimensions[1])]
        except (TypeError, ValueError, IndexError):
            return {"ok": False, "error_code": "EXPECTED_DIMENSIONS_INVALID"}
        if [exported.get("width"), exported.get("height")] != actual_dimensions:
            return {"ok": False, "error_code": "IMAGE_DIMENSION_MISMATCH", "export": exported}
    return {
        "ok": True,
        "image_prepared": True,
        "mediastore_verified": True,
        "sha256": exported["sha256"],
        "width": exported.get("width"),
        "height": exported.get("height"),
        "filename": Path(exported.get("shared_path") or "").name,
        "canonical_export_path": info.get("canonical_export_path") or info.get("path"),
        "shared_path": info.get("canonical_export_path") or info.get("path"),
        "export": exported,
        "mediastore": info,
    }


def _first_error(errors, default):
    return errors[0] if errors else default


def _activity_package(activity):
    """Return the package component of one Android activity identifier."""
    value = str(activity or "").strip()
    if "/" not in value:
        return ""
    package = value.split("/", 1)[0].strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", package):
        return ""
    return package


def _canonical_activity_component(activity):
    """Return one fully qualified Android activity class, or ``None``."""
    value = str(activity or "").strip()
    if "/" not in value:
        return None
    package, component = (part.strip() for part in value.split("/", 1))
    if not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", package
    ):
        return None
    if not component or not re.fullmatch(
        r"\.?[A-Za-z_$][A-Za-z0-9_.$]*", component
    ):
        return None
    if component.startswith("."):
        component = package + component
    elif "." not in component:
        component = package + "." + component
    return f"{package}/{component}"


def canonical_activity_component(activity):
    """Return the fully qualified component class for one activity value."""
    return _canonical_activity_component(activity)


def validate_result(result, request_id=None, expected_guard=None):
    """Fail-closed validation of an AutoX attachment result.

    A successful result permits caption entry only. It never permits publish.
    ``expected_guard`` must be the exact guard from the launched request; a
    result cannot authorize itself by echoing its own identity fields.
    """
    if not isinstance(result, dict):
        return {
            "ok": False,
            "allow_caption_entry": False,
            "status": "INVALID_AUTOX_RESULT",
            "errors": ["INVALID_AUTOX_RESULT"],
        }

    errors = []
    effective_request_id = request_id if request_id is not None else result.get("request_id")
    if request_id is not None and result.get("request_id") != request_id:
        errors.append("REQUEST_ID_MISMATCH")
    if result.get("source") != PICKER_SOURCE:
        errors.append("AUTOX_SOURCE_MISMATCH")
    if result.get("command") != PICKER_COMMAND:
        errors.append("AUTOX_COMMAND_MISMATCH")
    if not isinstance(effective_request_id, str) or not REQUEST_ID_RE.fullmatch(
        effective_request_id
    ):
        errors.append("REQUEST_ID_MISMATCH")
    if not isinstance(expected_guard, dict):
        errors.append("AUTOX_GUARD_MISMATCH")
    elif result.get("guard") != expected_guard:
        errors.append("AUTOX_GUARD_MISMATCH")
    for key in (
        "canonical_export_path",
        "expected_filename",
        "expected_sha256",
        "expected_dimensions",
    ):
        if (
            not isinstance(expected_guard, dict)
            or result.get(key) != expected_guard.get(key)
        ):
            errors.append("AUTOX_ATTACHMENT_IDENTITY_MISMATCH")

    captured_at = result.get("captured_at")
    if not isinstance(captured_at, (int, float)):
        errors.append("STALE_RESULT")
    elif time.time() - float(captured_at) > RESULT_MAX_AGE_SECONDS:
        errors.append("STALE_RESULT")
    elif float(captured_at) - time.time() > 5:
        errors.append("FUTURE_RESULT")

    sequence = result.get("sequence")
    if not isinstance(sequence, list):
        errors.append("OUT_OF_ORDER_SEQUENCE")
        sequence = []
    else:
        # Validate the order that was actually observed.  Reconstructing a
        # canonical order first would hide a swapped pair such as [B, A].
        observed_positions = []
        observed_steps = set()
        for step in sequence:
            if step not in SEQUENCE:
                errors.append("UNKNOWN_SEQUENCE_STEP")
                continue
            if step in observed_steps:
                errors.append("OUT_OF_ORDER_SEQUENCE")
            observed_steps.add(step)
            observed_positions.append(SEQUENCE.index(step))
        if observed_positions != sorted(observed_positions):
            errors.append("OUT_OF_ORDER_SEQUENCE")
    for gate in REQUIRED_AUTOX_SEQUENCE:
        if gate not in sequence:
            errors.append("OUT_OF_ORDER_SEQUENCE")
            break
    if (
        "CAPTION_ENTRY_STARTED" in sequence
        and "IMAGE_ATTACHMENT_VERIFIED" in sequence
        and sequence.index("CAPTION_ENTRY_STARTED")
        < sequence.index("IMAGE_ATTACHMENT_VERIFIED")
    ):
        errors.append("OUT_OF_ORDER_SEQUENCE")
    autox_end_index = SEQUENCE.index(AUTOX_SEQUENCE_END)
    for step in sequence:
        if step in SEQUENCE and SEQUENCE.index(step) > autox_end_index:
            errors.append("AUTOX_PUBLISH_GATE_FORBIDDEN")
            break

    if result.get("album") != avi.EXPECTED_ALBUM:
        errors.append("WRONG_ALBUM")

    activity = _canonical_activity_component(result.get("activity"))
    if (
        activity is None
        or not activity.startswith(MBS_PACKAGE + "/")
        or activity.split("/", 1)[1] not in MBS_COMPOSER_ACTIVITIES
    ):
        errors.append("ACTIVITY_NOT_COMPOSER")

    screenshots = result.get("screenshots")
    hashes = result.get("screenshot_hashes")
    if not isinstance(screenshots, dict) or not isinstance(hashes, dict):
        errors.append("SCREENSHOT_EVIDENCE_MISSING")
    else:
        for key, value in screenshots.items():
            if not isinstance(value, str) or not value:
                errors.append("SCREENSHOT_EVIDENCE_MISSING")
                continue
            computed = _recompute_evidence_sha256(value)
            if computed is None:
                errors.append("SCREENSHOT_EVIDENCE_MISSING")
                continue
            supplied = hashes.get(key)
            if (
                not isinstance(supplied, str)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", supplied)
                or supplied.lower() != computed
            ):
                errors.append("SCREENSHOT_HASH_MISMATCH")
        for key in ("picker", "composer"):
            if not isinstance(screenshots.get(key), str) or not screenshots.get(key):
                errors.append("SCREENSHOT_EVIDENCE_MISSING")

    match = result.get("match")
    if not isinstance(match, dict):
        errors.append("EXPECTED_IMAGE_NOT_FOUND")
    else:
        status = match.get("status")
        duplicate_resolution = None
        if status == "AMBIGUOUS":
            errors.append("AMBIGUOUS_THUMBNAIL")
        elif status == "DUPLICATE_CLUSTER_RESOLVED":
            # The runner-up margin is meaningless when the high-scoring
            # candidates are proven to be the same image. Require the extra
            # duplicate-cluster evidence instead; never accept an unexplained
            # ambiguity.
            duplicate_resolution = match.get("duplicate_resolution")
            if (
                not isinstance(duplicate_resolution, dict)
                or duplicate_resolution.get("status") != "DUPLICATE_CLUSTER_RESOLVED"
            ):
                errors.append("DUPLICATE_CLUSTER_UNPROVEN")
            else:
                try:
                    min_similarity = float(
                        duplicate_resolution.get("min_pairwise_similarity") or 0.0
                    )
                except (TypeError, ValueError):
                    min_similarity = 0.0
                if min_similarity < avi.DUPLICATE_CONTENT_SIMILARITY:
                    errors.append("DUPLICATE_CLUSTER_UNPROVEN")
                chosen = duplicate_resolution.get("best") or {}
                if not isinstance(chosen, dict) or chosen.get("id") != match.get("thumbnail_id"):
                    errors.append("DUPLICATE_CLUSTER_SELECTION_MISMATCH")
        elif status != "UNIQUE_MATCH":
            errors.append("EXPECTED_IMAGE_NOT_FOUND")
        score = float(match.get("score") or 0.0)
        if score < avi.MATCH_THRESHOLD:
            errors.append("WEAK_IMAGE_MATCH")
        if duplicate_resolution is None:
            runner_up = match.get("runner_up_score")
            if runner_up is None and isinstance(match.get("runner_up"), dict):
                runner_up = match["runner_up"].get("score")
            runner_up = float(runner_up or 0.0)
            if score - runner_up < avi.RUNNER_UP_MARGIN:
                errors.append("AMBIGUOUS_THUMBNAIL")

    if result.get("screenshots_changed_after_match") or result.get("picker_changed_after_match"):
        errors.append("PICKER_CHANGED_AFTER_MATCH")

    selection = result.get("selection")
    if not isinstance(selection, dict) or not all(
        selection.get(key) is True for key in ("tapped", "confirmed", "returned_to_composer")
    ):
        errors.append("SELECTION_NOT_CONFIRMED")

    preview = result.get("preview")
    if not isinstance(preview, dict) or preview.get("verified") is not True:
        errors.append("COMPOSER_PREVIEW_NOT_VERIFIED")
    else:
        try:
            preview_score = float(preview.get("score") or 0.0)
        except (TypeError, ValueError):
            preview_score = 0.0
        if preview_score < avi.MATCH_THRESHOLD:
            errors.append("COMPOSER_PREVIEW_NOT_VERIFIED")

    if result.get("error_code"):
        errors.append(f"AUTOX_ERROR:{result['error_code']}")

    # Deduplicate while preserving first-failure order.
    errors = list(dict.fromkeys(errors))
    ok = not errors
    return {
        "ok": ok,
        "allow_caption_entry": ok,
        "status": "IMAGE_ATTACHMENT_VERIFIED" if ok else _first_error(errors, "IMAGE_ATTACHMENT_FAILED"),
        "errors": errors,
        "validated_at": time.time(),
        "request_id": result.get("request_id"),
    }


__all__ = [
    "AUTOX_PACKAGE",
    "AUTOX_SERVICE",
    "RUN_ACTIVITY",
    "REQUEST_NAME",
    "RESULT_NAME",
    "CONTROL_NAME",
    "SCRIPT_NAME",
    "REPOSITORY_SCRIPT_PATH",
    "canonical_export_path",
    "canonical_activity_component",
    "MBS_ROOT_ACTIVITIES",
    "MBS_COMPOSER_ACTIVITIES",
    "MBS_PICKER_ACTIVITIES",
    "REVIEWED_PICKER_SCRIPT_SHA256",
    "sync_audited_autox_script",
    "verify_installed_autox_script",
    "stage_audited_autox_script",
    "verify_staged_autox_script",
    "verify_control_signature",
    "canonical_result_json",
    "sign_result",
    "verify_result_signature",
    "RESULT_SIGNATURE_VERSION",
    "PICKER_SOURCE",
    "PICKER_COMMAND",
    "REQUIRED_API",
    "SEQUENCE",
    "AutoXBridge",
    "AutoXBridgeError",
    "detect_environment",
    "verify_api_probe",
    "restricted_prepare",
    "validate_result",
]
