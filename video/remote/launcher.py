"""Codespaces-side detached launcher; only a validated job ID crosses SSH."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from video.remote.protocol import ID_RE


def worker_module(environ=None):
    backend = (environ or os.environ).get("CODESPACE_VIDEO_BACKEND", "opencode")
    if backend == "opencode":
        return "video.remote.opencode_worker"
    if backend == "legacy":
        return "video.remote.worker"
    raise ValueError("CODESPACE_VIDEO_BACKEND must be opencode or legacy")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args()
    if not ID_RE.fullmatch(args.job_id):
        raise SystemExit("invalid job ID")
    log_dir = ROOT / "output" / "remote_workers" / args.job_id
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "worker.log").open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", worker_module(), "--job-id", args.job_id],
            cwd=ROOT, env=os.environ.copy(), stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
    (log_dir / "worker.pid").write_text(str(process.pid), encoding="ascii")
    print(f"worker_started={process.pid}")


if __name__ == "__main__":
    main()
