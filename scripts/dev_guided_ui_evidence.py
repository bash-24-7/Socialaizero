#!/usr/bin/env python3
"""Capture manual MBS/YouTube navigation evidence without submission actions."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from video.ui_evidence import APPS, GuidedUIEvidenceRecorder, UIEvidenceError


def main():
    parser = argparse.ArgumentParser(
        description="Record operator-guided app screens; never tap Publish/Share/Upload."
    )
    parser.add_argument("--app", choices=sorted(APPS), required=True)
    parser.add_argument(
        "--output-root",
        help="Evidence root; defaults to output/ui_evidence under this project.",
    )
    parser.add_argument("--session-id", help="Optional unique evidence session identifier.")
    args = parser.parse_args()
    try:
        recorder = GuidedUIEvidenceRecorder(
            args.app, output_root=args.output_root, session_id=args.session_id,
        )
        result = recorder.run()
    except UIEvidenceError as error:
        print(json.dumps({"status": "ERROR", "error_code": str(error)}))
        return 2
    print(json.dumps({
        "status": result["status"],
        "manifest": str(recorder.manifest_path),
        "steps": len(result.get("steps", [])),
        "submission_actions_performed": False,
    }, indent=2))
    return 0 if result["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
