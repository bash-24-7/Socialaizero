#!/usr/bin/env python3
"""Clone or verify commit-pinned Codespaces specialist repositories."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,63}")
URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA_RE = re.compile(r"[0-9a-f]{40}")


class RepositorySyncError(RuntimeError):
    pass


def load_lock(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise RepositorySyncError("repository_lock_invalid")
    entries = value.get("repositories")
    if not isinstance(entries, list) or not entries:
        raise RepositorySyncError("repository_lock_empty")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"name", "url", "commit", "license", "role"}:
            raise RepositorySyncError("repository_entry_invalid")
        if not NAME_RE.fullmatch(entry["name"]) or entry["name"] in seen:
            raise RepositorySyncError("repository_name_invalid")
        if not URL_RE.fullmatch(entry["url"]) or not SHA_RE.fullmatch(entry["commit"]):
            raise RepositorySyncError("repository_source_invalid")
        seen.add(entry["name"])
    return entries


def _run(runner, args, timeout):
    completed = runner.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    if completed.returncode != 0:
        raise RepositorySyncError("repository_git_failed:" + str(args[0]))
    return (completed.stdout or "").strip()


def sync_repositories(lock_path, vendor_root, *, runner=None):
    runner = runner or subprocess
    vendor_root = Path(vendor_root)
    entries = load_lock(lock_path)
    results = []

    for entry in entries:
        target = vendor_root / entry["name"]
        if target.is_dir():
            current = _run(
                runner,
                ["git", "-C", str(target), "rev-parse", "HEAD"],
                30,
            )
            if current != entry["commit"]:
                raise RepositorySyncError("repository_pin_mismatch:" + entry["name"])
            action = "verified"
        else:
            vendor_root.mkdir(parents=True, exist_ok=True)
            _run(runner, [
                "git", "clone", "--filter=blob:none", "--no-checkout",
                entry["url"], str(target),
            ], 1800)
            _run(runner, ["git", "-C", str(target), "checkout", "--detach", entry["commit"]], 600)
            current = _run(runner, ["git", "-C", str(target), "rev-parse", "HEAD"], 30)
            if current != entry["commit"]:
                raise RepositorySyncError("repository_pin_verification_failed:" + entry["name"])
            action = "cloned"
        results.append({"name": entry["name"], "commit": entry["commit"], "status": action})
    return results


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Only verify existing pins; never clone.")
    args = parser.parse_args()
    if args.check:
        for entry in load_lock(root / "repositories.lock.json"):
            target = root / "vendor" / entry["name"]
            if not target.is_dir():
                raise SystemExit("missing repository: " + entry["name"])
        results = sync_repositories(root / "repositories.lock.json", root / "vendor")
    else:
        results = sync_repositories(root / "repositories.lock.json", root / "vendor")
    print(json.dumps({"repositories": results}, indent=2))


if __name__ == "__main__":
    main()
