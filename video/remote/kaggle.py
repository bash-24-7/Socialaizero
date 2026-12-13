"""Kaggle kernel backend for remote video production.

The phone pushes a small Python kernel per job. The kernel loads its
secrets from Kaggle Secrets, clones the private GitHub production repo,
installs Node/Remotion if needed, and runs the same legacy
``video.remote.worker`` used on Codespaces (Kimi creative direction,
Remotion render, R2 artifact upload). Phone monitoring still reads job
state from R2; kernel status is diagnostic only.

Credentials (added by the operator, never committed), either of:
- legacy KAGGLE_USERNAME + KAGGLE_KEY (HTTP Basic auth), or
- a Kaggle access token (``KGAT_...`` from kaggle.com/settings/api) via
  KAGGLE_ACCESS_TOKEN / KAGGLE_API_TOKEN or ``~/.kaggle/access_token``
  (HTTP Bearer auth; preferred - the published kaggle CLI >=1.8 access
  token support is broken upstream on Termux, this controller talks REST
  directly). KAGGLE_USERNAME is still required in token mode because
  kernel refs are ``<username>/<slug>``.
Plus JOB_SIGNING_KEY / R2_* / KIMI_API_KEY (or MOONSHOT/NVIDIA) / GH_TOKEN
as Kaggle kernel secrets.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import requests

from video.remote.protocol import ID_RE

API_BASE = "https://www.kaggle.com/api/v1"
_REPO_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?")
_BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
_USERNAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DATASET_RE = re.compile(r"[A-Za-z0-9_-]{1,64}/[a-z0-9][a-z0-9-]{0,127}")

_SECRET_NAMES = (
    "JOB_SIGNING_KEY", "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY", "R2_PREFIX", "KIMI_API_KEY", "MOONSHOT_API_KEY",
    "NVIDIA_API_KEY", "KIMI_BASE_URL", "KIMI_MODEL", "OPENCODE_MODEL",
    "PEXELS_API_KEY", "GH_TOKEN",
    "GITHUB_TOKEN",
)

# Extra video-toolchain clones installed fail-soft inside the Kaggle kernel
# (the pinned production engines - remotion/animate/bang-motion/
# openmontage/vox-explainer - come from codespaces/repositories.lock.json
# in the production repo via its sync script, not from this list).
TOOL_REPOS = (
    ("claude-remotion-skill", "https://github.com/haidrrrry/claude-remotion-skill"),
    ("seecode", "https://github.com/Aryanutkarsh/SeeCode"),
    ("open-lofi", "https://github.com/btahir/open-lofi"),
    ("givemotion", "https://github.com/givemotion/givemotion"),
    ("motion-canvas", "https://github.com/motion-canvas/motion-canvas"),
)


ACCESS_TOKEN_PATH = Path.home() / ".kaggle" / "access_token"


def load_access_token(environ=None, path=None):
    """Return the configured Kaggle access token, or "" if none.

    Precedence: KAGGLE_ACCESS_TOKEN / KAGGLE_API_TOKEN environment
    (or secrets-loader env dict passed in), then the operator token
    file ``~/.kaggle/access_token`` (single token, whitespace-trimmed).
    """
    env = os.environ if environ is None else environ
    for name in ("KAGGLE_ACCESS_TOKEN", "KAGGLE_API_TOKEN"):
        value = str(env.get(name) or "").strip()
        if value:
            return value
    token_path = Path(path) if path else ACCESS_TOKEN_PATH
    try:
        text = token_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""
    return text.split()[0] if text.split() else ""


@dataclass(frozen=True)
class KaggleConfig:
    username: str
    api_key: str
    repo_url: str = "https://github.com/bash-24-7/Socialaizero.git"
    branch: str = "main"
    title_prefix: str = "SocialAI Zero"
    # New-style KGAT access token; when set, Bearer auth replaces
    # legacy username/api_key Basic auth (username still needed for refs).
    access_token: str = ""
    # Optional private dataset ("annialisa/socialai-secrets") holding a
    # secrets.env fallback file. Kaggle API-pushed kernels cannot attach
    # UI secrets (no metadata field exists), so dataset_sources is the
    # only push-time channel that survives; see KAGGLE_VIDEO_TOOLCHAIN.md.
    secrets_dataset: str = ""
    # GPU accelerator (Kaggle NvidiaTeslaT4 x2) instead of CPU/TPU.
    # Faster Chromium/Remotion rendering; uses the separate GPU quota.
    gpu: bool = False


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
    return '''import glob
import os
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
    # UI-attached Kaggle secrets rarely survive API pushes, so treat them
    # as best-effort only and always apply the private-dataset fallback
    # (secrets.env attached via kernel metadata dataset_sources) for any
    # name still missing afterwards.
    try:
        from kaggle_secrets import UserSecretsClient

        client = UserSecretsClient()
        for name in _SECRET_NAMES:
            try:
                value = client.get_secret(name)
            except Exception:
                continue
            if value:
                os.environ.setdefault(name, value)
    except Exception:
        pass
    _candidates = sorted(glob.glob("/kaggle/input/**/secrets.env", recursive=True))
    if not _candidates:
        for _dirpath, _dirnames, _filenames in os.walk("/kaggle/input"):
            if "secrets.env" in _filenames:
                _candidates.append(os.path.join(_dirpath, "secrets.env"))
    print("secrets.env candidates:", _candidates, flush=True)
    for _path in _candidates:
        try:
            _lines = open(_path, encoding="utf-8", errors="ignore").read().splitlines()
        except OSError:
            continue
        for _line in _lines:
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _key, _value = _line.split("=", 1)
            _key = _key.strip()
            if _key in _SECRET_NAMES and _key not in os.environ:
                os.environ[_key] = _value.strip().strip(chr(34)).strip(chr(39))
    print(
        "secrets loaded (names only):",
        sorted(_name for _name in _SECRET_NAMES if os.environ.get(_name)),
        flush=True,
    )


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


def _ensure_opencode():
    found = shutil.which("opencode")
    if found:
        print("opencode already present:", found, flush=True)
        return found
    npm = shutil.which("npm")
    if not npm:
        print("opencode install skipped: npm not found", flush=True)
        return None
    try:
        _result = subprocess.run(
            [npm, "install", "-g", "opencode-ai"],
            check=False, timeout=900, capture_output=True, text=True,
        )
        print(
            "opencode install rc:", _result.returncode,
            "tail:", ((_result.stdout or "") + (_result.stderr or ""))[-500:],
            flush=True,
        )
    except Exception as _error:
        print("opencode install failed:", type(_error).__name__, flush=True)
        return None
    found = shutil.which("opencode")
    print("opencode after install:", found, flush=True)
    return found


def _clone_tool(url, dest):
    if os.path.isdir(dest):
        return dest
    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", url, dest],
            check=False, timeout=600, capture_output=True, text=True,
        )
    except Exception:
        return None
    return dest if result.returncode == 0 else None


_load_secrets()
_ensure_node()
_token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
_clone_url = REPO_URL
if _token and _clone_url.startswith("https://github.com/"):
    _clone_url = _clone_url.replace(
        "https://github.com/", "https://x-access-token:" + _token + "@github.com/", 1
    )
_root = "/tmp/socialai-zero"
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
# NVIDIA Kimi defaults shared by the legacy worker (OpenAI-compatible
# client) and the repo OpenCode config (codespaces/opencode.json nvidia
# provider): Kimi 3.1 Pro via NVIDIA NIM when an NVIDIA key is present.
if os.environ.get("NVIDIA_API_KEY"):
    os.environ.setdefault("KIMI_BASE_URL", "https://integrate.api.nvidia.com/v1")
    os.environ.setdefault("KIMI_MODEL", "moonshotai/kimi-k3.1-pro")
# Pinned specialist engines (remotion/animate/bang-motion/openmontage/
# vox-explainer) synced fail-soft from the production repo lockfile.
_sync = os.path.join(_root, "codespaces", "scripts", "sync_repositories.py")
if os.path.isfile(_sync):
    try:
        subprocess.run(
            [sys.executable, _sync], cwd=_root,
            check=False, timeout=1800, capture_output=True, text=True,
        )
    except Exception:
        pass
# Extra toolchain clones + Pocket TTS voice, all fail-soft: a missing
# tool must never kill an otherwise renderable job (QA gates still apply).
_tools = "/tmp/socialai-tools"
for _tool_name, _tool_url in __TOOL_REPOS__:
    _clone_tool(_tool_url, os.path.join(_tools, _tool_name))
try:
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "-q", "pocket-tts"],
        check=False, timeout=900, capture_output=True, text=True,
    )
except Exception:
    pass
_opencode = _ensure_opencode()
_env = dict(os.environ)
_env.setdefault("SOCIALAI_TOOLS_DIR", _tools)
_has_agent_key = any(
    os.environ.get(_name)
    for _name in ("NVIDIA_API_KEY", "KIMI_API_KEY", "MOONSHOT_API_KEY")
)
_has_opencode_config = os.path.isfile(
    os.path.join(_root, "codespaces", "opencode.json")
)
if _opencode and _has_agent_key and _has_opencode_config:
    _env["CODESPACE_VIDEO_BACKEND"] = "opencode"
    _env["OPENCODE_BIN"] = _opencode
    if not _env.get("OPENCODE_MODEL"):
        _env["OPENCODE_MODEL"] = (
            "nvidia/moonshotai/kimi-k3.1-pro"
            if os.environ.get("NVIDIA_API_KEY")
            else "moonshot/kimi-k3.1-pro"
        )
    _module = "video.remote.opencode_worker"
else:
    _env["CODESPACE_VIDEO_BACKEND"] = "legacy"
    _module = "video.remote.worker"
print(
    "backend module:", _module, "| opencode:", _opencode,
    "| agent key:", _has_agent_key, "| opencode config:", _has_opencode_config,
    flush=True,
)
_proc = subprocess.run(
    [sys.executable, "-m", _module, "--job-id", JOB_ID],
    cwd=_root,
    env=_env,
)
raise SystemExit(_proc.returncode)
'''.replace("__JOB_ID__", json.dumps(job_id)) \
   .replace("__REPO_URL__", json.dumps(repo_url)) \
   .replace("__BRANCH__", json.dumps(branch)) \
   .replace("__SECRET_NAMES__", repr(_SECRET_NAMES)) \
   .replace("__TOOL_REPOS__", repr(TOOL_REPOS))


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
        if config.secrets_dataset and not _DATASET_RE.fullmatch(config.secrets_dataset):
            raise ValueError("kaggle_secrets_dataset_invalid")

    def _access_token(self):
        return (self.config.access_token or "").strip()

    def _require_credentials(self):
        if self._access_token():
            return
        username = (self.config.username or "").strip()
        api_key = (self.config.api_key or "").strip()
        if not username or not api_key:
            raise RuntimeError("KAGGLE_CREDENTIALS_MISSING")

    def _username_for_ref(self):
        username = (self.config.username or "").strip()
        if not username:
            raise RuntimeError("KAGGLE_USERNAME_MISSING")
        return username.lower()

    def _request(self, method, path, *, timeout=120, **kwargs):
        self._require_credentials()
        token = self._access_token()
        auth_kwargs = {}
        if token:
            headers = dict(kwargs.pop("headers", {}) or {})
            headers["Authorization"] = f"Bearer {token}"
            auth_kwargs["headers"] = headers
            if method.upper() == "POST" and not any(
                name in kwargs for name in ("json", "data", "files")
            ):
                auth_kwargs["json"] = {}
        else:
            auth_kwargs["auth"] = (
                (self.config.username or "").strip(),
                (self.config.api_key or "").strip(),
            )
        response = self.session.request(
            method,
            f"{API_BASE}/{path}",
            timeout=timeout,
            **auth_kwargs,
            **kwargs,
        )
        if int(getattr(response, "status_code", 0) or 0) >= 400:
            detail = str(getattr(response, "text", "") or "")[:200]
            raise RuntimeError(
                f"Kaggle API HTTP {response.status_code} for {method} {path.split('/')[0]} {detail}".rstrip()
            )
        return response

    def ensure_available(self):
        self._require_credentials()
        username = (self.config.username or "").strip()
        return {"name": username or "kaggle", "state": "available"}

    def billing_usage(self):
        """CPU kernels are not minute-billed like Codespaces; report quota
        as effectively unlimited once credentials validate. The phone
        coordinator disables the Codespaces free-quota gate for Kaggle."""
        self._require_credentials()
        return {"total_included_minutes": 10 ** 9, "total_minutes_used": 0}

    def launch(self, job_id):
        slug = kernel_slug_for_job(job_id)
        self.ensure_available()
        script = build_kernel_script(job_id, self.config.repo_url, self.config.branch)
        username = self._username_for_ref()
        metadata = {
            "id": f"{username}/{slug}",
            "title": f"{self.config.title_prefix} {job_id[-8:]}",
            "code_file": "kernel.py",
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": bool(self.config.gpu),
            "enable_internet": True,
            "dataset_sources": (
                [self.config.secrets_dataset] if self.config.secrets_dataset else []
            ),
            "kernel_sources": [],
            "competition_sources": [],
            "model_sources": [],
        }
        if self.config.gpu:
            metadata["machine_shape"] = "NvidiaTeslaT4"
        if self._access_token():
            # The KGAT token API parses kernels/push as JSON (multipart
            # form gets HTTP 400); legacy Basic auth keeps multipart.
            # Kaggle derives the kernel slug from newTitle, so the title
            # is the slug words to keep later status lookups stable.
            response = self.session.request(
                "POST",
                f"{API_BASE}/kernels/push",
                headers={"Authorization": f"Bearer {self._access_token()}"},
                json={
                    "slug": metadata["id"],
                    "newTitle": slug.replace("-", " "),
                    "text": script,
                    "language": "python",
                    "kernelType": "script",
                    "isPrivate": True,
                    "enableGpu": bool(self.config.gpu),
                    "machineShape": "NvidiaTeslaT4" if self.config.gpu else None,
                    "enableInternet": True,
                    "datasetDataSources": metadata["dataset_sources"],
                    "competitionDataSources": [],
                    "kernelDataSources": [],
                    "modelDataSources": [],
                },
                timeout=180,
            )
            if int(getattr(response, "status_code", 0) or 0) >= 400:
                detail = str(getattr(response, "text", "") or "")[:200]
                raise RuntimeError(
                    f"Kaggle API HTTP {response.status_code} for POST kernels {detail}".rstrip()
                )
        else:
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
        ref = payload.get("ref") or ""
        if isinstance(ref, str) and ref.startswith("/code/"):
            ref = ref[len("/code/"):]
        return {
            "name": slug,
            "state": "queued",
            "ref": ref or payload.get("ref"),
            "url": payload.get("url"),
        }

    def kernel_status(self, job_id):
        """Diagnostic kernel status (phone job state itself lives in R2)."""
        slug = kernel_slug_for_job(job_id)
        username = self._username_for_ref()
        if self._access_token():
            # Token API: GET kernels/status?userName=&kernelSlug=
            response = self._request(
                "GET",
                "kernels/status",
                timeout=30,
                params={"userName": username, "kernelSlug": slug},
            )
        else:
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
        username = self._username_for_ref()
        self._request("POST", f"kernels/cancel/{username}/{slug}", timeout=60)
        return {"name": slug, "state": "cancel_requested"}
