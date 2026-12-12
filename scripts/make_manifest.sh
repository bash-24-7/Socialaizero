#!/usr/bin/env bash
# Print a deterministic SHA-256 manifest for the PC/phone source comparison.
# Includes tracked files and non-ignored worktree files so uncommitted source
# cannot silently differ between the two copies. Runtime/private data is excluded.
set -euo pipefail
export LC_ALL=C

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    printf 'ERROR: %s is not a Git worktree\n' "$ROOT" >&2
    exit 2
fi

git ls-files -z --cached --others --exclude-standard |
while IFS= read -r -d '' file; do
    case "/$file/" in
        */node_modules/*|*/models/*|*/output/*|*/logs/*|*/venv/*|*/.venv/*|*/__pycache__/*|*/public/audio/*|*/ui_evidence/*)
            continue
            ;;
    esac
    case "$file" in
        .env|*/.env|*.pyc|*.pyo|*.log|voice/*.wav|*/voice/*.wav|voice/*.onnx|*/voice/*.onnx|voice/*.onnx.json|*/voice/*.onnx.json)
            continue
            ;;
    esac
    if [ -f "$file" ]; then
        printf '%s\0' "$file"
    fi
done |
sort -z |
while IFS= read -r -d '' file; do
    digest="$(sha256sum -- "$file")"
    printf '%s  %s\n' "${digest%% *}" "$file"
done
