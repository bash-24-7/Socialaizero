"""Kaggle kernel backend for remote video production.

The phone pushes a small Python kernel per job. The kernel loads its
secrets from Kaggle Secrets, clones the private GitHub production repo,
installs Node/Remotion if needed, and runs the same legacy
``video.remote.worker`` used on Codespaces (Kimi creative direction,
Remotion render, R2 artifact upload). Phone monitoring still reads job
state from R2; kernel status is diagnostic only.

Credentials (added by the operator, never committed): KAGGLE_USERNAME +
KAGGLE_KEY (API token from kaggle.com/settings/api) on the phone, and
JOB_SIGNING_KEY / R2_* / KIMI_API_KEY (or MOONSHOT/NVIDIA) / GH_TOKEN as
Kaggle kernel secrets.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import requests

from video.remote.protocol import ID_RE

API_BASE = "https://www.kaggle.com/api/v1"
_REPO_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?")
_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
_USERNAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

_SECRET_NAMES = (
    "JOB_SIGNING_KEY", "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY", "R2_PREFIX", "KIMI_API_KEY", "MOONSHOT_API_KEY",
    "NVIDIA_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL", "GH_TOKEN",
    "GITHUB_TOKEN",
)


@dataclass(frozen=True)
class KaggleConfig:
    username: str
    api_key: str
    repo_url: str = "https://github.com/bash-24-7/socialai-video-production.git"
    branch: str = "main"
    title_prefix: str = "SocialAI Zero"


def kernel_slug_for_job(job_id):
    if not ID_RE.fullmatch(job_id or ""):
        raise ValueError("job_id_invalid")
    return "socialai-" + job_id.replace("_", "-").lower()


def build_kernel_script(job_id, repo_url, branch):
    """Return the self-contained Kaggle kernel bootstrap script."""
    if not ID_RE.fullmatch(job_id or ""):
        raise ValueError("job_id_invalid")
    if not _REPO_RE.fullmatch(repo_url or ""):
        raise ValueError("kaggle_repo_url_invalid")
    if not _BRANCH_RE.fullmatch(branch or "") or ".." in branch.split("/"):
        raise ValueError("kaggle_branch_invalid")
    return '''import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request

JOB_ID = __JOB_ID__
REPO_URL = __REPO_URL__
BRANCH = __BRANCH__
_SECRET_NAMES = __SECRET_NAMES__


def _load_secrets():
    try:
        from kaggle_secrets import UserSecretsClient
    except Exception:
        return
    try:
        client = UserSecretsClient()
    except Exception:
        return
    for name in _SECRET_NAMES:
        try:
            value = client.get_secret(name)
        except Exception:
            continue
        if value:
            os.environ[name] = value


def _ensure_node():
    if shutil.which("node"):
        return
    archive = "/tmp/node.tar.xz"
    urllib.request.urlretrieve(
        "https://nodejs.org/dist/v20.18.1/node-v20.18.1-linux-x64.tar.xz", archive
    )
    with tarfile.open(archive) as tf:
        try:
            tf.extractall("/tmp/node-dist", filter="data")
        except TypeError:
            tf.extractall("/tmp/node-dist")
    bindir = "/tmp/node-dist/node-v20.18.1-linux-x64/bin"
    os.environ["PATH"] = bindir + ":" + os.environ.get("PATH", "")


_load_secrets()
_ensure_node()
_token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
_clone_url = REPO_URL
if _token and _clone_url.startswith("https://github.com/"):
    _clone_url = _clone_url.replace(
        "https://github.com/", "https://x-access-token:" + _token + "@github.com/", 1
    )
_root = "/tmp/socialai-video-production"
subprocess.run(
    ["git", "clone", "--depth", "1", "--branch", BRANCH, _clone_url, _root],
    check=True,
)
os.chdir(_root)
sys.path.insert(0, _root)
_requirements = os.path.join(_root, "requirements.txt")
if os.path.isfile(_requirements):
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "-r", _requirements],
        check=False,
    )
subprocess.run(
    [sys.executable, "-m", "pip", "install", "-q",
     "requests", "python-dotenv", "Pillow", "boto3"],
    check=False,
)
_studio = os.path.join(_root, "video_studio")
if os.path.isfile(os.path.join(_studio, "package.json")):
    subprocess.run(["npm", "install"], cwd=_studio, check=False)
    subprocess.run(["npx", "remotion", "browser", "ensure"], cwd=_studio, check=False)
_env = dict(os.environ)
_env["CODESPACE_VIDEO_BACKEND"] = "legacy"
_proc = subprocess.run(
    [sys.executable, "-m", "video.remote.worker", "--job-id", JOB_ID],
    cwd=_root,
    env=_env,
)
raise SystemExit(_proc.returncode)
'''.replace("__JOB_ID__", json.dumps(job_id)) \
   .replace("__REPO_URL__", json.dumps(repo_url)) \
   .replace("__BRANCH__", json.dumps(branch)) \
   .replace("__SECRET_NAMES__", repr(_SECRET_NAMES))


class KaggleController:
    """CodespacesController-compatible Kaggle kernel controller."""

    def __init__(self, config, *, session=None):
        self.config = config
        self.session = session if session is not None else requests.Session()
        if config.username and not _USERNAME_RE.fullmatch(config.username):
            raise ValueError("kaggle_username_invalid")
        if not _REPO_RE.fullmatch(config.repo_url or ""):
            raise ValueError("kaggle_repo_url_invalid")
        if not _BRANCH_RE.fullmatch(config.branch or "") or ".." in config.branch.split("/"):
            raise ValueError("kaggle_branch_invalid")

    def _credentials(self):
        username = (self.config.username or "").strip()
        api_key = (self.config.api_key or "").strip()
        if not username or not api_key:
            raise RuntimeError("KAGGLE_CREDENTIALS_MISSING")
        return username, api_key

    def _request(self, method, path, *, timeout=120, **kwargs):
        username, api_key = self._credentials()
        response = self.session.request(
            method,
            f"{API_BASE}/{path}",
            auth=(username, api_key),
            timeout=timeout,
            **kwargs,
        )
        if int(getattr(response, "status_code", 0) or 0) >= 400:
            raise RuntimeError(
                f"Kaggle API HTTP {response.status_code} for {method} {path.split('/')[0]}"
            )
        return response

    def ensure_available(self):
        username, _key = self._credentials()
        return {"name": username, "state": "available"}

    def billing_usage(self):
        """CPU kernels are not minute-billed like Codespaces; report quota
        as effectively unlimited once credentials validate. The phone
        coordinator disables the Codespaces free-quota gate for Kaggle."""
        self._credentials()
        return {"total_included_minutes": 10 ** 9, "total_minutes_used": 0}

    def launch(self, job_id):
        slug = kernel_slug_for_job(job_id)
        self.ensure_available()
        script = build_kernel_script(job_id, self.config.repo_url, self.config.branch)
        username = self.config.username.strip().lower()
        metadata = {
            "id": f"{username}/{slug}",
            "title": f"{self.config.title_prefix} {job_id[-8:]}",
            "code_file": "kernel.py",
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": False,
            "enable_internet": True,
            "dataset_sources": [],
            "kernel_sources": [],
            "competition_sources": [],
            "model_sources": [],
        }
        response = self._request(
            "POST",
            "kernels/push",
            timeout=180,
            data={"metadata": json.dumps(metadata)},
            files={"script": ("kernel.py", script.encode("utf-8"), "text/x-python")},
        )
        payload = {}
        try:
            payload = response.json() or {}
        except Exception:
            payload = {}
        return {
            "name": slug,
            "state": "queued",
            "ref": payload.get("ref"),
            "url": payload.get("url"),
        }

    def kernel_status(self, job_id):
        """Diagnostic kernel status (phone job state itself lives in R2)."""
        slug = kernel_slug_for_job(job_id)
        username = self.config.username.strip().lower()
        response = self._request(
            "GET", f"kernels/status/{username}/{slug}", timeout=30
        )
        try:
            payload = response.json() or {}
        except Exception:
            payload = {}
        return str(payload.get("status") or "unknown")

    def stop(self, name):
        slug = kernel_slug_for_job(name) if ID_RE.fullmatch(name or "") else name
        username = self.config.username.strip().lower()
        self._request("POST", f"kernels/cancel/{username}/{slug}", timeout=60)
        return {"name": slug, "state": "cancel_requested"}
