"""Shizuku-free AutoX accessibility device agent.

Python writes one bounded request file, launches the installed AutoX 6.5.5
``RunIntentActivity`` directly through termux-am (no rish, no Shizuku), and
reads exactly one fresh structured result from the shared bridge.

The channel is deliberately narrow:

* only an explicit allowlist of bounded device operations is accepted;
* publication, scheduler, policy and reservation operations are impossible;
* every result must match the request id and operation and be freshly stamped;
* ambiguous or unverified outcomes are never reported as success;
* sensitive payloads are kept in a dedicated payload file, never in the
  request/result files or echoed back in results. AutoX scripts cannot read
  intent extras, so this mirrors the existing proven clipboard bridge.

Unit tests are hermetic: the command runner, bridge root and script path are
fakes in a temporary directory. No device call occurs during unit tests.
"""

import hashlib
import json
import subprocess
import time
import uuid
from pathlib import Path


AUTOX_PACKAGE = "org.autojs.autoxjs.v6"
AUTOX_SERVICE = (
    "org.autojs.autoxjs.v6/"
    "com.stardust.autojs.core.accessibility.AccessibilityService"
)
RUN_ACTIVITY = (
    "org.autojs.autoxjs.v6/"
    "org.autojs.autojs.external.open.RunIntentActivity"
)

DEFAULT_ROOT = (
    Path.home() / "storage" / "shared" / "Download" / "socialai_autox_bridge"
    / "device_agent"
)
DEFAULT_SHARED_DOWNLOAD = Path.home() / "storage" / "shared" / "Download"
DEFAULT_SCRIPT_NAME = "socialai_autox_device_agent.js"
DEFAULT_SCRIPT_SOURCE = Path(__file__).with_name(DEFAULT_SCRIPT_NAME)
DEFAULT_DEPLOY_PATH = DEFAULT_SHARED_DOWNLOAD / DEFAULT_SCRIPT_NAME
DEFAULT_CAPABILITY_PROBE = DEFAULT_SHARED_DOWNLOAD / "socialai_autox_capability_probe2.json"

REQUEST_NAME = "request.json"
RESULT_NAME = "result.json"
PAYLOAD_NAME = "payload.txt"

RESULT_MAX_AGE_MS = 120_000

ERROR_OPERATION_FORBIDDEN = "AUTOX_OPERATION_FORBIDDEN"
ERROR_LAUNCH_FAILED = "AUTOX_LAUNCH_FAILED"
ERROR_RESULT_REJECTED = "AUTOX_RESULT_REJECTED"
ERROR_RESULT_STALE = "AUTOX_RESULT_STALE"
ERROR_INVALID_RESULT = "AUTOX_INVALID_RESULT"
ERROR_TIMEOUT = "AUTOX_RESULT_TIMEOUT"
ERROR_VERIFICATION_FAILED = "AUTOX_VERIFICATION_FAILED"

# Bounded, device-local operations only. Everything that authorizes or records
# publication stays in Python and is not reachable through this channel.
ALLOWED_OPERATIONS = frozenset(
    {
        "device_state",
        "wake",
        "tap",
        "swipe",
        "press",
        "capture_screen",
        "ui_hierarchy",
        "foreground",
        "package_info",
        "launch_app",
        "x_search",
        "resolve_launcher_component",
        "keyboard_state",
        "system_settings",
        "media_query",
        "media_query_video",
        "media_insert",
        "media_insert_video",
        "set_clipboard",
        "get_clipboard",
        "set_text",
    }
)

# Sensitive values are passed through the dedicated payload file and never
# written to the bridge request file. Echo fields are stripped from results.
SENSITIVE_PARAMS = frozenset({"text", "payload", "caption"})
SENSITIVE_RESULT_KEYS = frozenset(
    {
        "text",
        "payload",
        "caption",
        "echoed_text",
        "clipboard_text",
        "readback_text",
        "raw_text",
    }
)

# APIs confirmed present on the installed AutoX 6.5.5 runtime.
REQUIRED_CAPABILITIES = (
    "auto.waitFor",
    "app.launch",
    "click",
    "swipe",
    "setText",
    "text",
    "desc",
    "className",
    "currentPackage",
    "currentActivity",
    "captureScreen",
    "requestScreenCapture",
    "images.save",
    "files.read",
    "files.write",
    "files.ensureDir",
    "sleep",
    "device.wakeUp",
    "device.isScreenOn",
)


def _now_ms():
    return int(time.time() * 1000)


def default_command_runner(argv, timeout=30):
    """Run an argv list directly; no shell and no rish/Shizuku involved."""
    proc = subprocess.run(
        [str(part) for part in argv],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def _nested_value(payload, key):
    if not isinstance(payload, dict):
        return None
    if key in payload:
        return payload[key]
    value = payload
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


# Capability states are intentionally explicit. "function" is the only
# supported state; every other outcome fails closed.
CAPABILITY_SUPPORTED = "supported"
CAPABILITY_UNSUPPORTED = "unsupported"
CAPABILITY_DENIED = "denied"
CAPABILITY_UNKNOWN = "unknown"

_UNSUPPORTED_CAPABILITY_VALUES = frozenset(
    {
        "undefined", "unavailable", "not_a_function", "notafunction",
        "not function", "object", "number", "string", "boolean", "null",
    }
)
_DENIED_CAPABILITY_VALUES = frozenset(
    {"denied", "permission_denied", "permissiondenied", "securityexception"}
)


def _capability_evidence(probe, key):
    """Read a capability from the producer schema or legacy flat schema."""
    if not isinstance(probe, dict):
        return None
    # The installed producer stores global APIs as dotted keys inside a single
    # ``APIs`` object (``APIs["auto.waitFor"]``), not as deeply nested objects.
    apis = probe.get("APIs")
    if isinstance(apis, dict) and key in apis:
        return apis[key]
    candidates = [key]
    # Legacy results may use a flat top-level key or a deeply nested layout.
    if not key.startswith("APIs.") and not key.startswith("device."):
        candidates.append("APIs." + key)
    for candidate in candidates:
        value = _nested_value(probe, candidate)
        if value is not None:
            return value
    return None


def _classify_capability_value(value):
    """Never treat a mere name or a malformed value as a supported API."""
    if value == "function":
        return CAPABILITY_SUPPORTED
    if value is None:
        return CAPABILITY_UNKNOWN
    text = str(value).strip().lower()
    if text in _DENIED_CAPABILITY_VALUES:
        return CAPABILITY_DENIED
    if text in _UNSUPPORTED_CAPABILITY_VALUES:
        return CAPABILITY_UNSUPPORTED
    return CAPABILITY_UNKNOWN


def load_capability_probe(path=None):
    """Load the device-generated AutoX capability probe; fail soft."""
    probe_path = Path(path) if path is not None else DEFAULT_CAPABILITY_PROBE
    try:
        probe = json.loads(probe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return probe if isinstance(probe, dict) else None


def verify_capability_probe(probe):
    """Verify only APIs this agent actually uses, preserving fail-closed rules.

    Accepts both the installed producer schema (global APIs under ``APIs``)
    and legacy flat results. An API is supported only when its evidence is
    exactly the string ``function``; unsupported, denied, malformed, and
    missing evidence are reported separately and all fail closed.
    """
    result = {
        "ok": False,
        "supported": [],
        CAPABILITY_UNSUPPORTED: {},
        CAPABILITY_DENIED: {},
        CAPABILITY_UNKNOWN: {},
        # Compatibility with existing callers/tests: any non-supported API.
        "missing": [],
    }
    for key in REQUIRED_CAPABILITIES:
        value = _capability_evidence(probe, key)
        state = _classify_capability_value(value)
        if state == CAPABILITY_SUPPORTED:
            result["supported"].append(key)
            continue
        result["missing"].append(key)
        result[state][key] = value
    result["ok"] = not result["missing"]
    if result["missing"]:
        result["errors"] = ["AUTOX_CAPABILITY_INCOMPLETE"]
    return result


class AutoXDeviceAgent:
    """One bounded AutoX request/result transaction at a time."""

    def __init__(
        self,
        command_runner=None,
        bridge_root=None,
        script_path=None,
        deploy_path=None,
        timeout_seconds=30.0,
        poll_interval_seconds=0.2,
        launch_timeout_seconds=30,
        max_result_age_ms=RESULT_MAX_AGE_MS,
    ):
        self.command_runner = command_runner or default_command_runner
        self.bridge_root = Path(bridge_root) if bridge_root is not None else DEFAULT_ROOT
        self.bridge_root.mkdir(parents=True, exist_ok=True)
        self.source_path = (
            Path(script_path) if script_path is not None else DEFAULT_SCRIPT_SOURCE
        )
        self._explicit_deploy_path = deploy_path is not None
        self.deploy_path = (
            Path(deploy_path) if deploy_path is not None else DEFAULT_DEPLOY_PATH
        )
        self.deployed_path = None
        self.request_path = self.bridge_root / REQUEST_NAME
        self.result_path = self.bridge_root / RESULT_NAME
        self.payload_path = self.bridge_root / PAYLOAD_NAME
        self.timeout_seconds = float(timeout_seconds)
        self.poll_interval_seconds = max(0.001, float(poll_interval_seconds))
        self.launch_timeout_seconds = float(launch_timeout_seconds)
        self.max_result_age_ms = int(max_result_age_ms)
        self.last_request_id = None
        self.last_launch = None

    # ------------------------------------------------------------------ deploy

    def ensure_deployed(self):
        """Copy the audited JS agent to shared storage and verify its digest.

        AutoX caches scripts by URI and may re-focus a previously launched
        script instead of starting a fresh instance. Default deployments are
        therefore versioned by content digest so every code change gets a new
        URI. An explicitly supplied deploy path is used verbatim (tests).
        """
        source_bytes = self.source_path.read_bytes()
        digest = hashlib.sha256(source_bytes).hexdigest()
        target = self.deploy_path
        if not self._explicit_deploy_path:
            target = self.deploy_path.with_name(
                f"{self.deploy_path.stem}_{digest[:12]}{self.deploy_path.suffix}"
            )
        if target.is_file():
            existing = hashlib.sha256(target.read_bytes()).hexdigest()
            if existing == digest:
                self.deployed_path = target
                return {"deployed": False, "sha256": digest, "path": str(target)}
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source_bytes)
        self.deployed_path = target
        return {"deployed": True, "sha256": digest, "path": str(target)}

    # ------------------------------------------------------------------- paths

    def _device_path(self, path):
        shared = DEFAULT_SHARED_DOWNLOAD.parent.resolve()
        try:
            resolved = Path(path).resolve()
            if resolved.is_relative_to(shared):
                return "/sdcard/" + str(resolved.relative_to(shared))
        except OSError:
            pass
        return str(path)

    # ------------------------------------------------------------------ result

    def _clear_result(self):
        if self.result_path.exists():
            stamp = f"{_now_ms()}-{uuid.uuid4().hex[:6]}"
            archive = self.result_path.with_name(f"{RESULT_NAME}.{stamp}.bak")
            try:
                self.result_path.replace(archive)
            except OSError:
                pass

    @staticmethod
    def _scrub(value, payload):
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                if key in SENSITIVE_RESULT_KEYS:
                    continue
                out[key] = AutoXDeviceAgent._scrub(item, payload)
            return out
        if isinstance(value, list):
            return [AutoXDeviceAgent._scrub(item, payload) for item in value]
        if isinstance(value, str) and payload and value == payload:
            return "[redacted]"
        return value

    @staticmethod
    def _error(code, **extra):
        result = {
            "ok": False,
            "status": "FAILED",
            "error_code": code,
            "data": {},
            "evidence": {},
        }
        result.update(extra)
        return result

    def _normalize(self, result, payload):
        data = self._scrub(result.get("data") or {}, payload)
        evidence = self._scrub(result.get("evidence") or {}, payload)
        status = str(result.get("status") or "")
        error_code = result.get("error_code")
        ok = status == "OK" and not error_code
        return {
            "ok": ok,
            "status": status,
            "error_code": error_code,
            "data": data,
            "evidence": evidence,
            "request_id": result.get("request_id"),
            "operation": result.get("operation"),
            "captured_at_ms": result.get("captured_at_ms"),
        }

    def _wait_for_result(self, request_id, operation, payload):
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            if self.result_path.is_file():
                try:
                    result = json.loads(self.result_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    result = None
                if isinstance(result, dict):
                    if (
                        result.get("request_id") != request_id
                        or result.get("operation") != operation
                    ):
                        return self._error(
                            ERROR_RESULT_REJECTED,
                            status=str(result.get("status") or "REJECTED"),
                        )
                    captured = result.get("captured_at_ms")
                    if not isinstance(captured, (int, float)):
                        return self._error(ERROR_INVALID_RESULT)
                    if captured < _now_ms() - self.max_result_age_ms:
                        return self._error(ERROR_RESULT_STALE)
                    return self._normalize(result, payload)
            time.sleep(self.poll_interval_seconds)
        return self._error(ERROR_TIMEOUT)

    # ----------------------------------------------------------------- execute

    def execute(self, operation, params=None):
        """Execute one allowlisted operation; never raises on device failure."""
        if operation not in ALLOWED_OPERATIONS:
            return self._error(ERROR_OPERATION_FORBIDDEN, operation=str(operation))

        params = dict(params or {})
        payload = params.pop("text", None)
        if payload is None:
            payload = params.pop("payload", None)
        else:
            params.pop("payload", None)
        params.pop("caption", None)

        request_id = f"da-{_now_ms()}-{uuid.uuid4().hex[:8]}"
        request = {
            "schema_version": 1,
            "request_id": request_id,
            "operation": operation,
            "params": params,
            "issued_at_ms": _now_ms(),
        }
        self._clear_result()
        self.request_path.write_text(
            json.dumps(request, sort_keys=True), encoding="utf-8"
        )
        if payload is not None:
            self.payload_path.write_text(str(payload), encoding="utf-8")
        elif self.payload_path.exists():
            self.payload_path.unlink()
        self.last_request_id = request_id

        # AutoX scripts cannot read intent extras; the --es request extra is
        # kept for interface parity with the existing picker bridge, while the
        # script resolves the request from its audited shared-storage path.
        # Always prefer the audited, digest-versioned shared-storage deployment.
        # This prevents stale non-versioned deploy_path files from being launched
        # after an agent update.
        self.ensure_deployed()
        launch_path = self.deployed_path or self.source_path
        argv = [
            "am",
            "start",
            "-n",
            RUN_ACTIVITY,
            "-d",
            f"file://{self._device_path(launch_path)}",
            "-t",
            "text/javascript",
            "--es",
            "request",
            str(self._device_path(self.request_path)),
        ]
        try:
            self.last_launch = self.command_runner(
                argv, timeout=self.launch_timeout_seconds
            )
        except Exception as error:
            return self._error(
                ERROR_LAUNCH_FAILED,
                operation=operation,
                message=type(error).__name__,
            )

        result = self._wait_for_result(request_id, operation, payload)
        result["operation"] = operation
        return result

    # ------------------------------------------------------------ convenience

    def device_state(self):
        return self.execute("device_state")

    def wake(self):
        """Wake and fail closed unless the script verifies an interactive display."""
        result = self.execute("wake")
        if not result["ok"]:
            return result
        if result.get("data", {}).get("screen_on") is not True:
            return self._error(
                ERROR_VERIFICATION_FAILED,
                status=str(result.get("status") or "FAILED"),
                operation="wake",
            )
        return result

    def foreground(self):
        return self.execute("foreground")

    def ui_hierarchy(self):
        return self.execute("ui_hierarchy")

    def capture_screen(self, path):
        return self.execute("capture_screen", {"path": str(path)})

    def tap(self, x, y):
        return self.execute("tap", {"x": int(x), "y": int(y)})

    def swipe(self, start_x, start_y, end_x, end_y, duration_ms=500):
        return self.execute(
            "swipe",
            {
                "start_x": int(start_x),
                "start_y": int(start_y),
                "end_x": int(end_x),
                "end_y": int(end_y),
                "duration_ms": int(duration_ms),
            },
        )

    def press(self, key):
        """Perform one bounded accessibility global action (back/home/recent)."""
        return self.execute("press", {"key": str(key)})

    def package_info(self, package):
        return self.execute("package_info", {"package": str(package)})

    def resolve_launcher_component(self, package):
        return self.execute("resolve_launcher_component", {"package": str(package)})

    def launch_app(self, package):
        return self.execute("launch_app", {"package": str(package)})

    def x_search(self, query):
        """Open only the dedicated X query flow, never an arbitrary URL."""
        return self.execute("x_search", {"query": str(query)})

    def launch_url(self, url, package=None):
        params = {"url": str(url)}
        if package is not None:
            params["package"] = str(package)
        return self.execute("launch_url", params)

    def keyboard_state(self):
        return self.execute("keyboard_state")

    def system_settings(self, names):
        return self.execute("system_settings", {"names": list(names)})

    def media_query(self, display_name=None):
        params = {}
        if display_name is not None:
            params["display_name"] = str(display_name)
        return self.execute("media_query", params)

    def media_query_video(self, display_name=None):
        params = {}
        if display_name is not None:
            params["display_name"] = str(display_name)
        return self.execute("media_query_video", params)

    def media_insert_video(self, source_path, display_name=None, relative_path="Movies/SocialAI-Zero"):
        return self.execute("media_insert_video", {
            "source_path": self._device_path(str(source_path)),
            "display_name": str(display_name) if display_name is not None else None,
            "relative_path": str(relative_path), "mime_type": "video/mp4",
        })

    def media_insert(self, source_path, display_name=None, relative_path="Pictures/SocialAI-Zero", mime_type=None):
        # Convert to /sdcard/... device path so AutoX source-path isolation
        # (which checks for /sdcard/Download/socialai_autox_bridge/tmp/)
        # can validate the source location.
        params = {
            "source_path": self._device_path(str(source_path)),
            "relative_path": str(relative_path),
        }
        if display_name is not None:
            params["display_name"] = str(display_name)
        if mime_type is not None:
            params["mime_type"] = str(mime_type)
        return self.execute("media_insert", params)

    def media_delete(self, uri=None, display_name=None, relative_path="Pictures/SocialAI-Zero"):
        params = {"relative_path": str(relative_path)}
        if uri is not None:
            params["uri"] = str(uri)
        if display_name is not None:
            params["display_name"] = str(display_name)
        return self.execute("media_delete", params)

    def set_clipboard(self, text):
        return self.execute("set_clipboard", {"text": str(text)})

    def get_clipboard(self):
        """Read clipboard text via the agent (URL-guarded in JS handler)."""
        return self.execute("get_clipboard", {})

    def set_text(self, text):
        """Set the focused editable's exact text through accessibility."""
        return self.execute("set_text", {"text": str(text)})
