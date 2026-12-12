"""Single fail-closed source of truth for publish-enablement state (2A).

Every publishing boundary — orchestrator, HTTP coordinator and the final
Android device action — must consult this module. Dry-run is the safe default;
an unrecognized or contradictory value is treated as dry-run, and any attempt
to take a real publish action raises :class:`PublishingSafetyError`.

No app launch, device command or network call is performed here.
"""

import os

PUBLISHING_ENABLED_ENV = "PUBLISHING_ENABLED"
PUBLISHING_DRY_RUN_ENV = "PUBLISHING_DRY_RUN"
LIVE_PUBLISHING_AUTHORIZED_ENV = "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class PublishingSafetyError(RuntimeError):
    """Raised when a real publishing action is not positively authorized."""


def _parse_flag(environ, name, default):
    raw = environ.get(name)
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise PublishingSafetyError(f"Malformed {name}: expected a string")
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise PublishingSafetyError(f"Malformed {name}: {raw!r}")


def _parse_live_authorization(environ):
    """Parse the deliberate live marker; only the literal ``1`` authorizes."""
    raw = environ.get(LIVE_PUBLISHING_AUTHORIZED_ENV)
    if raw is None:
        return False
    if not isinstance(raw, str):
        raise PublishingSafetyError(
            f"Malformed {LIVE_PUBLISHING_AUTHORIZED_ENV}: expected a string"
        )
    value = raw
    if value == "1":
        return True
    if value in ("", "0"):
        return False
    raise PublishingSafetyError(
        f"Malformed {LIVE_PUBLISHING_AUTHORIZED_ENV}: expected 1"
    )


def read_publish_config(environ=None):
    """Return validated live-publishing configuration.

    Three independent conditions must be positive: publishing is enabled,
    dry-run is explicitly disabled, and the per-operation live authorization
    marker is injected. Missing or malformed values fail closed.
    """
    env = os.environ if environ is None else environ
    try:
        enabled = _parse_flag(env, PUBLISHING_ENABLED_ENV, False)
        # Dry-run defaults ON even when publishing is enabled: a live run
        # requires an explicit PUBLISHING_DRY_RUN=0.
        dry_run = _parse_flag(env, PUBLISHING_DRY_RUN_ENV, True)
        authorized = _parse_live_authorization(env)
    except PublishingSafetyError:
        return {
            "publishing_enabled": False,
            "dry_run": True,
            "live_authorized": False,
            "requested_enabled": False,
            "requested_dry_run": True,
            "config_error": "malformed publish configuration",
        }
    live = enabled and not dry_run and authorized
    return {
        "publishing_enabled": live,
        "dry_run": not live,
        "live_authorized": authorized,
        "requested_enabled": enabled,
        "requested_dry_run": dry_run,
        "config_error": None,
    }


def is_publishing_enabled(environ=None):
    config = read_publish_config(environ)
    return config["publishing_enabled"] and not config["dry_run"]


def is_dry_run(environ=None):
    return not is_publishing_enabled(environ)


def assert_publish_action_allowed(action="publish", environ=None):
    """Raise unless a real publish action is explicitly authorized.

    ``action`` is included in the error for auditability. This is the last
    guard before any irreversible device or HTTP publish action.
    """
    config = read_publish_config(environ)
    if config["config_error"]:
        raise PublishingSafetyError(
            f"{action}: {config['config_error']}; refusing to publish."
        )
    if config["dry_run"]:
        raise PublishingSafetyError(
            f"{action}: publishing is in dry-run mode or lacks explicit live "
            "authorization; refusing to publish."
        )
    if not config["publishing_enabled"]:
        raise PublishingSafetyError(
            f"{action}: publishing is disabled; refusing to publish."
        )
    return config
