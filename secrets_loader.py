"""Private, fail-closed configuration loading for SocialAI Zero.

Credential precedence is intentionally explicit:

1. an explicitly injected process environment value;
2. the private per-user secrets file (``~/.config/socialai-zero/secrets.env``);
3. the legacy project ``.env`` file for backward compatibility.

The private file is never copied into logs or reports and must not be readable
by group or other users. The legacy project file remains a last-resort
credential source only when it is a regular, current-user-owned file with
owner-only permissions (for example mode ``0600``). Unsafe legacy files are
rejected instead of being treated as a credential source.

File values are never copied into :data:`os.environ` by this module. Only the
explicit non-secret settings allowlist may be imported by
:func:`load_public_environment`; the live-publishing marker is deliberately
excluded and may only authorize a specific process-environment operation.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path.home() / "SocialAI-Zero"
PROJECT_ENV_FILE = BASE_DIR / ".env"
PRIVATE_SECRETS_FILE = Path.home() / ".config" / "socialai-zero" / "secrets.env"
SECRETS_FILE_ENV = "SOCIALAI_SECRETS_FILE"
LIVE_PUBLISHING_AUTHORIZED_ENV = "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"
_LIVE_PUBLISHING_AUTHORIZED_VALUE = "1"

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Non-secret settings may be inherited from the project .env file. Credential
# and account-identifier names are deliberately excluded.
_PUBLIC_ENV_KEYS = frozenset({
    "PUBLISHING_ENABLED",
    "PUBLISHING_DRY_RUN",
    "SOCIALAI_CONTENT_PROVIDER",
    "VIDEO_REMOTE_BACKEND",
    "META_GRAPH_API_VERSION",
    "META_REQUEST_TIMEOUT",
    "IG_PUBLIC_IMAGE_BASE_URL",
    "SOCIALAI_SCHEDULE_TZ",
    "SOCIALAI_SCHEDULE_FALLBACK_TIMES",
    "SOCIALAI_SCHEDULE_SESSIONS",
    "SOCIALAI_SCHEDULE_STATE_PATH",
    "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES",
    "SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES",
    "SOCIALAI_BOOT_PRODUCTION",
    "RENDER_TIMEOUT",
    "REMOTION_FPS",
    "REMOTION_CONCURRENCY",
    "VIDEO_JOBS_ROOT",
    "VIDEO_RENDER_LOCK_PATH",
    "VIDEO_STUDIO_HOME",
    "VIDEO_STUDIO_MODE",
    "VIDEO_MIN_BATTERY_PERCENT",
    "VIDEO_MAX_BATTERY_TEMP_C",
    "VIDEO_MIN_FREE_BYTES",
    "VIDEO_MIN_MEM_AVAILABLE_BYTES",
    "VIDEO_MAX_FILE_BYTES",
    "VIDEO_TTS_RETRY_BACKOFF_SECONDS",
    "VIDEO_RENDER_WIDTH",
    "VIDEO_RENDER_HEIGHT",
    "VIDEO_RENDER_FPS",
    "VIDEO_VISUAL_QA",
    "TTS_ENGINE",
    "VOICE_SAMPLE",
    "TTS_SPEED",
    "TTS_FALLBACK_EDGE",
    "WHISPER_MODEL",
    "TTS_WHISPER",
    "TTS_VOICE",
    "TTS_RATE",
    "KIMI_BASE_URL",
    "KIMI_MODEL",
    "KIMI_TIMEOUT_SECONDS",
    "KIMI_MAX_RETRIES",
    "REMOTE_VIDEO_ENABLED",
    "CODESPACE_REPOSITORY",
    "CODESPACE_BRANCH",
    "CODESPACE_WORKSPACE",
    "CODESPACE_PYTHON",
    "CODESPACE_NAME",
    "CODESPACE_MACHINE",
    "CODESPACE_VIDEO_BACKEND",
    "OPENCODE_MODEL",
    "OPENCODE_TIMEOUT_SECONDS",
    "COST_MAX_KIMI_CALLS",
    "COST_MAX_KIMI_TOKENS",
    "COST_MAX_ASSET_BYTES",
    "COST_MAX_ARTIFACT_BYTES",
    "COST_MAX_RUNTIME_SECONDS",
    "COST_MAX_RENDER_SECONDS",
    "COST_MAX_CORRECTIONS",
    "COST_REQUIRE_FREE_QUOTA",
    "COST_MIN_CODESPACE_MINUTES",
    "CODESPACE_CORE_MULTIPLIER",
})


class SecretConfigurationError(RuntimeError):
    """Raised when a secret configuration source is malformed or unsafe."""


def private_secrets_path(environ=None):
    """Return the configured private secrets path without reading it."""
    env = os.environ if environ is None else environ
    configured = env.get(SECRETS_FILE_ENV)
    if configured and str(configured).strip():
        return Path(str(configured).strip()).expanduser()
    return PRIVATE_SECRETS_FILE


def _validate_structure(path):
    """Reject malformed assignment lines before delegating value parsing."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise SecretConfigurationError(
            f"Secret configuration file is unreadable: {path}"
        ) from error

    seen = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SecretConfigurationError(
                f"Malformed secret configuration at {path}:{number}."
            )
        key = line.split("=", 1)[0].strip()
        if not _KEY_RE.fullmatch(key):
            raise SecretConfigurationError(
                f"Malformed secret configuration key at {path}:{number}."
            )
        if key in seen:
            raise SecretConfigurationError(
                f"Duplicate secret configuration key at {path}:{number}."
            )
        seen.add(key)


def _read_env_file(path, *, private=False, owner_only=False):
    path = Path(path)
    try:
        path_stat = path.lstat()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise SecretConfigurationError(
            f"Secret configuration file is unreadable: {path}"
        ) from error
    if not stat.S_ISREG(path_stat.st_mode):
        raise SecretConfigurationError(
            f"Secret configuration path is not a regular file: {path}"
        )
    if private or owner_only:
        try:
            mode = stat.S_IMODE(path_stat.st_mode)
        except OSError as error:
            raise SecretConfigurationError(
                f"Secret configuration file is unreadable: {path}"
            ) from error
        label = (
            "Private secret configuration"
            if private
            else "Legacy project secret configuration"
        )
        if getattr(path_stat, "st_uid", os.getuid()) != os.getuid():
            raise SecretConfigurationError(
                f"{label} must be owned by the current user: {path}"
            )
        if mode & 0o077:
            raise SecretConfigurationError(
                f"{label} must not be group/world accessible: {path}"
            )
    if private:
        try:
            parent_stat = path.parent.stat()
        except OSError as error:
            raise SecretConfigurationError(
                f"Secret configuration file is unreadable: {path}"
            ) from error
        if not stat.S_ISDIR(parent_stat.st_mode):
            raise SecretConfigurationError(
                f"Private secret configuration parent is not a directory: {path.parent}"
            )
        if getattr(parent_stat, "st_uid", os.getuid()) != os.getuid():
            raise SecretConfigurationError(
                f"Private secret configuration parent must be owned by the current user: {path.parent}"
            )
        if stat.S_IMODE(parent_stat.st_mode) & 0o077:
            raise SecretConfigurationError(
                f"Private secret configuration parent must not be group/world accessible: {path.parent}"
            )
    _validate_structure(path)
    try:
        values = dotenv_values(path, interpolate=False)
    except (OSError, UnicodeError, ValueError) as error:
        raise SecretConfigurationError(
            f"Secret configuration file is malformed: {path}"
        ) from error
    return {
        str(key): str(value)
        for key, value in values.items()
        if value is not None and str(value).strip()
    }


def get_secret(name, *, required=False, environ=None):
    """Return one secret without logging or persisting its value."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Secret name must be a non-empty string.")
    key = name.strip()
    env = os.environ if environ is None else environ
    if key == LIVE_PUBLISHING_AUTHORIZED_ENV:
        # The live marker is an operation capability, not file configuration.
        # Only the exact literal injected into the process environment may
        # authorize it; neither local file may supply or refresh it.
        injected = env.get(key)
        if injected is None:
            return None
        if not isinstance(injected, str):
            raise SecretConfigurationError(
                f"Secret configuration value for {key} must be a string."
            )
        return (
            injected
            if injected == _LIVE_PUBLISHING_AUTHORIZED_VALUE
            else None
        )

    injected = env.get(key)
    if injected is not None:
        if not isinstance(injected, str):
            raise SecretConfigurationError(
                f"Secret configuration value for {key} must be a string."
            )
        if injected.strip():
            return injected.strip()

    private_values = _read_env_file(
        private_secrets_path(env), private=True
    )
    value = private_values.get(key)
    if value:
        return value

    # Legacy project credentials are accepted only from an owner-only file.
    # A public/mode-0644 project file is rejected rather than exposing a
    # credential to every local account.
    project_values = _read_env_file(PROJECT_ENV_FILE, owner_only=True)
    value = project_values.get(key)
    if value:
        return value

    if required:
        raise SecretConfigurationError(
            f"Required secret is not configured: {key}."
        )
    return None


def secret_status(name, *, environ=None):
    """Report only whether a secret is configured; never return its value."""
    try:
        return {
            "configured": bool(get_secret(name, environ=environ)),
            "error": None,
        }
    except SecretConfigurationError:
        return {"configured": False, "error": "SECRET_CONFIGURATION_INVALID"}


def load_public_environment(*, environ=None):
    """Load only non-secret project settings into the process environment.

    The explicit live-publishing authorization marker is intentionally not in
    this allowlist: it must be injected for a specific authorized operation,
    never inherited silently from the project configuration.
    """
    env = os.environ if environ is None else environ
    values = _read_env_file(PROJECT_ENV_FILE, owner_only=True)
    for key in _PUBLIC_ENV_KEYS:
        value = values.get(key)
        if value and key not in env:
            env[key] = value
    return env
