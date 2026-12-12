#!/usr/bin/env python3
"""Audit repository artifacts for exact credential exposure without disclosure.

The audit reports only file paths and credential variable names. It never
prints, hashes, or otherwise derives a credential value. Exit status is nonzero
when an exact current private-secret or ambient credential value is found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import secrets_loader

SENSITIVE_NAME_RE = re.compile(
    r"(?:api[_-]?key|api[_-]?token|access[_-]?token|auth[_-]?token|"
    r"secret|password|passwd|credential|cookie|private[_-]?key)",
    re.IGNORECASE,
)
MIN_SECRET_LENGTH = 8
SKIP_DIRECTORIES = {".git", "node_modules", "__pycache__"}
MAX_SCAN_FILE_BYTES = 64 * 1024 * 1024


def _private_values(path):
    return secrets_loader._read_env_file(path, private=True)


def _ambient_values(environ):
    values = {}
    for name, value in (environ or {}).items():
        if not isinstance(name, str) or not SENSITIVE_NAME_RE.search(name):
            continue
        if not isinstance(value, str) or len(value) < MIN_SECRET_LENGTH:
            continue
        values[name] = value.encode("utf-8")
    return values


def _candidate_files(root):
    root = Path(root)
    if root.is_file():
        yield root
        return
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if any(part in SKIP_DIRECTORIES for part in path.parts):
            continue
        yield path


def audit(root, *, private_path=None, environ=None, include_ambient=True):
    """Return secret-free findings for exact credential-value matches."""
    root = Path(root)
    private_path = private_path or secrets_loader.private_secrets_path(environ)
    secret_values = {}
    for name, value in _private_values(private_path).items():
        encoded = str(value).encode("utf-8")
        if len(encoded) >= MIN_SECRET_LENGTH:
            secret_values[f"private:{name}"] = encoded
    if include_ambient:
        secret_values.update(_ambient_values(environ or os.environ))

    findings = []
    private_resolved = Path(private_path).resolve()
    for path in _candidate_files(root):
        try:
            if path.resolve() == private_resolved:
                continue
        except OSError:
            continue
        try:
            if path.stat().st_size > MAX_SCAN_FILE_BYTES:
                continue
            content = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in content:
            continue
        for name, encoded in secret_values.items():
            if encoded and encoded in content:
                findings.append({
                    "path": str(path),
                    "credential_name": name,
                    "exact_value_match": True,
                })
    return sorted(
        findings,
        key=lambda item: (item["path"], item["credential_name"]),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Audit exact credential exposure without printing values."
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--private-secrets-file", default=None)
    parser.add_argument("--no-ambient", action="store_true")
    args = parser.parse_args(argv)
    try:
        findings = audit(
            args.root,
            private_path=args.private_secrets_file,
            include_ambient=not args.no_ambient,
        )
    except secrets_loader.SecretConfigurationError as error:
        print(
            json.dumps({
                "ok": False,
                "error_code": "SECRET_CONFIGURATION_INVALID",
                "detail": str(error),
            }),
            file=sys.stderr,
        )
        return 2
    print(json.dumps({
        "ok": not findings,
        "finding_count": len(findings),
        "findings": findings,
    }, indent=2))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
