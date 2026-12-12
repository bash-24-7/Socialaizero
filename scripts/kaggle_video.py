#!/usr/bin/env python3
"""Manage Kaggle video-generation kernels from Termux via the Kaggle CLI.

Install the CLI into an isolated venv (keeps supervisor deps untouched).
Pin 1.7.4.2 on Termux: newer releases (1.8+/2.x) pull rpds-py (Rust build,
no Termux wheel) and their kagglesdk access-token imports are broken
upstream against the published kagglesdk. This project therefore talks
REST Bearer auth directly (see video/remote/kaggle.py) and uses the CLI
only for legacy username/key operations:
    python3 -m venv ~/.venvs/kaggle
    ~/.venvs/kaggle/bin/pip install "kaggle==1.7.4.2"

Authenticate once (from kaggle.com/settings/api -> Create New Token):
    mkdir -p ~/.kaggle && chmod 700 ~/.kaggle
    # place the KGAT access token at ~/.kaggle/access_token (preferred),
    # or kaggle.json ({"username": ..., "key": ...}) for legacy CLI auth:
    chmod 600 ~/.kaggle/access_token
or export KAGGLE_USERNAME plus KAGGLE_KEY / KAGGLE_ACCESS_TOKEN.

Commands:
    check                     CLI binary/venv + credential presence report
    prepare <job_id>          materialize kernel.py + kernel-metadata.json
    push <job_id>             prepare + `kaggle kernels push`
    status <job_id-or-slug>   `kaggle kernels status <username>/<slug>`
    output <job_id> [--out]   `kaggle kernels output <ref> -p <dir>`
    demo                      prepare+push a demo job kernel

Kernel secrets (set in the Kaggle UI, never on the phone beyond the job
signing/R2 values the coordinator already holds): JOB_SIGNING_KEY, R2_*,
KIMI_API_KEY (or MOONSHOT_API_KEY / NVIDIA_API_KEY+KIMI_BASE_URL), GH_TOKEN.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from video.remote.kaggle import (  # noqa: E402
    KaggleConfig,
    KaggleController,
    build_kernel_script,
    kernel_slug_for_job,
    load_access_token,
)

DEFAULT_REPO_URL = "https://github.com/bash-24-7/Socialaizero.git"
VENV_KAGGLE = Path.home() / ".venvs" / "kaggle" / "bin" / "kaggle"


def kaggle_binary():
    configured = os.environ.get("KAGGLE_CLI")
    if configured:
        return configured
    found = shutil.which("kaggle")
    if found:
        return found
    if VENV_KAGGLE.is_file():
        return str(VENV_KAGGLE)
    return None


def _run_kaggle(args, timeout=300):
    binary = kaggle_binary()
    if not binary:
        raise RuntimeError(
            "kaggle CLI not found: install with "
            "python3 -m venv ~/.venvs/kaggle && "
            "~/.venvs/kaggle/bin/pip install \"kaggle==1.7.4.2\""
        )
    return subprocess.run(
        [binary] + list(args),
        capture_output=True, text=True, timeout=timeout, check=False,
    )


def resolve_username(explicit=None, environ=None, config_path=None):
    if explicit:
        return explicit
    env = os.environ if environ is None else environ
    if env.get("KAGGLE_USERNAME"):
        return env["KAGGLE_USERNAME"]
    path = Path(config_path or (Path.home() / ".kaggle" / "kaggle.json"))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    username = data.get("username") if isinstance(data, dict) else None
    return username or None


def secrets_username():
    """KAGGLE_USERNAME from the private secrets file, if configured."""
    try:
        import secrets_loader

        return secrets_loader.get_secret("KAGGLE_USERNAME") or None
    except Exception:
        return None


def effective_username(explicit=None):
    return resolve_username(explicit) or secrets_username()


def legacy_credentials_present(environ=None, config_path=None):
    env = os.environ if environ is None else environ
    if env.get("KAGGLE_USERNAME") and (env.get("KAGGLE_KEY") or env.get("KAGGLE_API_KEY")):
        return True
    path = Path(config_path or (Path.home() / ".kaggle" / "kaggle.json"))
    return path.is_file()


def credentials_present(environ=None, config_path=None):
    if legacy_credentials_present(environ, config_path):
        return True
    env = os.environ if environ is None else environ
    return bool(load_access_token(env))


def kernel_ref(job_id_or_slug, username):
    if not username:
        raise RuntimeError("Kaggle username unavailable: pass --username, set "
                           "KAGGLE_USERNAME, or configure ~/.kaggle/kaggle.json")
    if job_id_or_slug.startswith("socialai-"):
        slug = job_id_or_slug
    else:
        slug = kernel_slug_for_job(job_id_or_slug)
    return f"{username.strip().lower()}/{slug}"


def prepare_bundle(job_id, out_dir, username, repo_url=DEFAULT_REPO_URL, branch="main",
                   secrets_dataset=None):
    """Materialize kernel.py + kernel-metadata.json for one job."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    script = build_kernel_script(job_id, repo_url, branch)
    (out / "kernel.py").write_text(script, encoding="utf-8")
    metadata = {
        "id": kernel_ref(job_id, username),
        "title": f"SocialAI Zero {job_id[-8:]}",
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": False,
        "enable_internet": True,
        "dataset_sources": (
            [secrets_dataset]
            if secrets_dataset
            else [d for d in [str(os.environ.get("KAGGLE_SECRETS_DATASET") or "").strip()] if d]
        ),
        "kernel_sources": [],
        "competition_sources": [],
        "model_sources": [],
    }
    (out / "kernel-metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    return out


def cmd_check(args):
    binary = kaggle_binary()
    version = None
    if binary:
        try:
            proc = _run_kaggle(["--version"], timeout=30)
            version = (proc.stdout or proc.stderr or "").strip()
        except Exception as error:
            version = f"unavailable: {type(error).__name__}"
    token_present = bool(load_access_token())
    report = {
        "binary": binary,
        "version": version,
        "credentials_present": credentials_present(),
        "access_token_present": token_present,
        "legacy_credentials_present": legacy_credentials_present(),
        "auth_mode": "access_token" if token_present else (
            "legacy" if credentials_present() else None
        ),
        "username": effective_username(),
        "api_base": "https://www.kaggle.com/api/v1",
    }
    print(json.dumps(report, indent=2))
    return 0 if binary else 1


def cmd_prepare(args):
    username = effective_username(args.username)
    if not username:
        print("error: Kaggle username unavailable (--username, KAGGLE_USERNAME, "
              "or ~/.kaggle/kaggle.json)", file=sys.stderr)
        return 2
    out = prepare_bundle(
        args.job_id, args.out, username,
        repo_url=args.repo_url, branch=args.branch,
    )
    print(f"prepared {out} for {kernel_ref(args.job_id, username)}")
    return 0


def _token_controller(username, args):
    dataset = str(os.environ.get("KAGGLE_SECRETS_DATASET") or "").strip()
    if not dataset:
        try:
            import secrets_loader

            dataset = str(secrets_loader.get_secret("KAGGLE_SECRETS_DATASET") or "").strip()
        except Exception:
            dataset = ""
    gpu_setting = str(os.environ.get("KAGGLE_GPU") or "").strip().lower()
    if not gpu_setting:
        try:
            import secrets_loader

            gpu_setting = str(
                secrets_loader.get_secret("KAGGLE_GPU") or ""
            ).strip().lower()
        except Exception:
            gpu_setting = ""
    return KaggleController(KaggleConfig(
        username=username,
        api_key="",
        repo_url=getattr(args, "repo_url", DEFAULT_REPO_URL),
        branch=getattr(args, "branch", "main"),
        access_token=load_access_token(),
        secrets_dataset=dataset,
        gpu=gpu_setting in ("1", "true", "yes"),
    ))


def cmd_push(args):
    username = effective_username(args.username)
    if not username:
        print("error: Kaggle username unavailable (--username, KAGGLE_USERNAME, "
              "or ~/.kaggle/kaggle.json)", file=sys.stderr)
        return 2
    if load_access_token() and not legacy_credentials_present():
        # kaggle CLI <=1.7 cannot use KGAT access tokens; push via REST.
        try:
            result = _token_controller(username, args).launch(args.job_id)
        except Exception as error:
            print(f"error: Kaggle REST push failed: {error}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2))
        return 0
    out = prepare_bundle(
        args.job_id, args.out, username,
        repo_url=args.repo_url, branch=args.branch,
    )
    proc = _run_kaggle(["kernels", "push", "-p", str(out)])
    print((proc.stdout or "")[-2000:])
    print((proc.stderr or "")[-2000:], file=sys.stderr)
    return proc.returncode


def cmd_status(args):
    username = effective_username(args.username)
    if not username:
        print("error: Kaggle username unavailable (--username, KAGGLE_USERNAME, "
              "or ~/.kaggle/kaggle.json)", file=sys.stderr)
        return 2
    ref = kernel_ref(args.job_id, username)
    if load_access_token() and not legacy_credentials_present():
        try:
            _owner, _slug = ref.split("/", 1)
            response = _token_controller(username, args)._request(
                "GET",
                "kernels/status",
                timeout=30,
                params={"userName": _owner, "kernelSlug": _slug},
            )
            print((response.text or "")[-2000:])
        except Exception as error:
            print(f"error: Kaggle REST status failed: {error}", file=sys.stderr)
            return 1
        return 0
    proc = _run_kaggle(["kernels", "status", ref])
    print((proc.stdout or "")[-2000:])
    print((proc.stderr or "")[-2000:], file=sys.stderr)
    return proc.returncode


def cmd_output(args):
    username = effective_username(args.username)
    if not username:
        print("error: Kaggle username unavailable (--username, KAGGLE_USERNAME, "
              "or ~/.kaggle/kaggle.json)", file=sys.stderr)
        return 2
    ref = kernel_ref(args.job_id, username)
    if load_access_token() and not legacy_credentials_present():
        print("error: kernel output download needs legacy kaggle CLI credentials "
              "(~/.kaggle/kaggle.json); access-token mode supports push/status via REST",
              file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    proc = _run_kaggle(["kernels", "output", ref, "-p", str(out)], timeout=600)
    print((proc.stdout or "")[-2000:])
    print((proc.stderr or "")[-2000:], file=sys.stderr)
    return proc.returncode


def cmd_demo(args):
    args.job_id = f"job_demo{int(time.time())}"
    print(f"demo job: {args.job_id}")
    return cmd_push(args)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check")
    p.set_defaults(func=cmd_check)

    for name, func in (("prepare", cmd_prepare), ("push", cmd_push)):
        p = sub.add_parser(name)
        p.add_argument("job_id")
        p.add_argument("--out", required=True)
        p.add_argument("--username")
        p.add_argument("--repo-url", default=DEFAULT_REPO_URL)
        p.add_argument("--branch", default="main")
        p.set_defaults(func=func)

    p = sub.add_parser("status")
    p.add_argument("job_id")
    p.add_argument("--username")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("output")
    p.add_argument("job_id")
    p.add_argument("--out", required=True)
    p.add_argument("--username")
    p.set_defaults(func=cmd_output)

    p = sub.add_parser("demo")
    p.add_argument("--out", required=True)
    p.add_argument("--username")
    p.add_argument("--repo-url", default=DEFAULT_REPO_URL)
    p.add_argument("--branch", default="main")
    p.set_defaults(func=cmd_demo)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
