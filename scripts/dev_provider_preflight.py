#!/usr/bin/env python3
"""Secret-free external readiness checks. Live calls occur only by named flag."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import secrets_loader


def secret_value(name):
    try:
        return secrets_loader.get_secret(name)
    except secrets_loader.SecretConfigurationError:
        return None


def present(name):
    return bool(secret_value(name))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate-kimi", action="store_true")
    parser.add_argument("--validate-r2", action="store_true")
    parser.add_argument("--validate-github", action="store_true")
    args = parser.parse_args()
    env = dict(os.environ)
    env.setdefault("KIMI_BASE_URL", "https://api.moonshot.ai/v1")
    env.setdefault("KIMI_MODEL", "kimi-k3.1-pro")
    kimi_name = next((name for name in ("KIMI_API_KEY", "MOONSHOT_API_KEY", "NVIDIA_API_KEY") if present(name)), None)
    if kimi_name:
        env[kimi_name] = secret_value(kimi_name)
    result = {
        "kimi_credential_present": bool(kimi_name), "kimi_base_url": env["KIMI_BASE_URL"],
        "kimi_model": env["KIMI_MODEL"], "gh_cli_present": bool(shutil.which("gh")),
        "r2_config_complete": all(present(name) for name in (
            "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
        )),
        "job_signing_configured": present("JOB_SIGNING_KEY"),
        "remote_video_enabled": env.get("REMOTE_VIDEO_ENABLED") == "1",
        "publishing_action": "DISABLED_FOR_PREFLIGHT",
    }
    if args.validate_kimi:
        if not kimi_name:
            result["kimi_validation"] = "BLOCKED_CREDENTIALS_MISSING"
        else:
            from video.kimi_client import validate_connection
            try:
                result["kimi_validation"] = validate_connection(environ=env)
            except Exception as error:
                result["kimi_validation"] = {"ok": False, "error": getattr(error, "code", type(error).__name__)}
    if args.validate_r2:
        from video.remote.r2 import R2ObjectStore
        for name in ("R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
            value = secret_value(name)
            if value:
                env[name] = value
        try:
            store = R2ObjectStore.from_environ(env)
            try:
                store.get_bytes("healthcheck/not-found")
                result["r2_validation"] = {"ok": True, "detail": "object_exists_unexpectedly"}
            except KeyError:
                result["r2_validation"] = {"ok": True, "detail": "authenticated_not_found"}
        except Exception as error:
            result["r2_validation"] = {"ok": False, "error": type(error).__name__}
    if args.validate_github:
        if not shutil.which("gh"):
            result["github_validation"] = "BLOCKED_GH_CLI_MISSING"
        else:
            auth = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=30, check=False)
            result["github_validation"] = {"authenticated": auth.returncode == 0}
            if auth.returncode == 0:
                user = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, timeout=30, check=False)
                if user.returncode == 0:
                    login = user.stdout.strip()
                    billing = subprocess.run(
                        ["gh", "api", f"users/{login}/billing/codespaces"],
                        capture_output=True, text=True, timeout=30, check=False,
                    )
                    if billing.returncode == 0:
                        data = json.loads(billing.stdout)
                        result["github_validation"]["codespaces_billing"] = {
                            key: data.get(key) for key in ("total_included_minutes", "total_minutes_used")
                        }
                    else:
                        result["github_validation"]["codespaces_billing"] = "UNAVAILABLE"
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
