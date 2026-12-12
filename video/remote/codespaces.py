"""Documented GitHub CLI lifecycle and SSH controls for the production studio."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass

from video.remote.protocol import ID_RE


@dataclass(frozen=True)
class CodespacesConfig:
    repository: str
    branch: str
    workspace: str
    python: str = "/usr/local/bin/python"
    codespace_name: str | None = None
    machine: str | None = None


class CodespacesController:
    def __init__(self, config, *, runner=None, gh="gh"):
        self.config = config
        self.runner = runner or subprocess
        self.gh = gh
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", config.repository):
            raise ValueError("codespace_repository_invalid")
        if not config.workspace.startswith("/workspaces/") or ".." in config.workspace.split("/"):
            raise ValueError("codespace_workspace_invalid")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", config.branch) or ".." in config.branch:
            raise ValueError("codespace_branch_invalid")

    def _run(self, args, *, timeout=120):
        completed = self.runner.run(
            [self.gh] + list(args), capture_output=True, text=True,
            timeout=timeout, check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"GitHub CLI command failed: codespace {args[0]}")
        return completed.stdout

    def _matching(self):
        data = json.loads(self._run([
            "codespace", "list", "--json", "name,state,repository", "--limit", "100",
        ]))
        for item in data if isinstance(data, list) else []:
            if self.config.codespace_name and item.get("name") == self.config.codespace_name:
                return item
            repository = item.get("repository")
            repository_name = repository if isinstance(repository, str) else repository.get("nameWithOwner")
            if not self.config.codespace_name and repository_name == self.config.repository:
                return item
        return None

    def ensure_available(self):
        existing = self._matching()
        if existing is None:
            args = ["codespace", "create", "--repo", self.config.repository, "--branch", self.config.branch]
            if self.config.machine:
                args.extend(["--machine", self.config.machine])
            name = self._run(args, timeout=1800).strip().splitlines()[-1].strip()
            if not ID_RE.fullmatch(name):
                raise RuntimeError("GitHub CLI returned an invalid codespace name")
            return {"name": name, "state": "created"}
        name = existing["name"]
        if str(existing.get("state", "")).lower() not in {"available", "running"}:
            self._run(["codespace", "start", "--codespace", name], timeout=600)
        return {"name": name, "state": "available"}

    def launch(self, job_id):
        if not ID_RE.fullmatch(job_id):
            raise ValueError("job_id_invalid")
        codespace = self.ensure_available()
        launcher = f"{self.config.workspace}/video/remote/launcher.py"
        self._run([
            "codespace", "ssh", "--codespace", codespace["name"], "--",
            self.config.python, launcher, "--job-id", job_id,
        ], timeout=120)
        return codespace

    def billing_usage(self):
        """Return documented Codespaces included/used minutes for the current user."""
        login = self._run(["api", "user", "--jq", ".login"], timeout=30).strip()
        if not login:
            raise RuntimeError("GitHub user identity is unavailable")
        data = json.loads(self._run(["api", f"users/{login}/billing/codespaces"], timeout=30))
        return {
            "total_included_minutes": data.get("total_included_minutes"),
            "total_minutes_used": data.get("total_minutes_used"),
        }

    def stop(self, name):
        if not ID_RE.fullmatch(name):
            raise ValueError("codespace_name_invalid")
        self._run(["codespace", "stop", "--codespace", name])
