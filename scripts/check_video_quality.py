#!/usr/bin/env python3
"""Run deterministic visual/media QA on one rendered video and write a report."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from video.quality_assurance import validate_video_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video_path")
    parser.add_argument("--job-dir")
    parser.add_argument("--proot", action="store_true", help="Run ffmpeg/ffprobe inside proot Debian")
    parser.add_argument("--candidate-id")
    args = parser.parse_args()
    video = Path(args.video_path).expanduser().resolve()
    job_dir = Path(args.job_dir).expanduser().resolve() if args.job_dir else video.parent
    report = validate_video_file(video, job_dir=job_dir, proot=args.proot, expected_candidate_id=args.candidate_id)
    report_path = job_dir / "quality_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    markdown = [
        "# Video Validation Report",
        "",
        f"Status: **{report['status']}**",
        "",
        f"Video: `{report['video_path']}`",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
    ]
    for item in report["checks"]:
        markdown.append(f"| {item['name']} | {'PASS' if item['passed'] else 'FAIL'} | {item['detail']} |")
    (job_dir / "VALIDATION_REPORT.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
