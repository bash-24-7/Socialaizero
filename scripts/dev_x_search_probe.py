#!/usr/bin/env python3
"""Bounded X query/Latest evidence probe. Never extracts or saves candidates."""
import argparse
import json
import shutil
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import android_control as ac


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", default="AI model")
    parser.add_argument("--output", default=str(ROOT / "output" / "master_implementation" / "x_search_probe"))
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    result = {
        "query": args.query, "search_verified": False, "latest_verified": False,
        "candidate_store_modified": False, "candidate_extraction": False,
        "publishing_performed": False,
    }
    try:
        opened = ac.open_x_search(args.query, max_wait_seconds=20)
        result["search_verified"] = bool(opened.get("search_verified"))
        result["verified_query"] = opened.get("verified_query")
        (output / "hierarchy.xml").write_text(opened.get("hierarchy") or "", encoding="utf-8")
        if opened.get("screenshot"):
            shutil.copyfile(opened["screenshot"], output / "search.png")
        try:
            platform_xml = ac.PLATFORM_SELECTION_READER()
            (output / "platform-latest.xml").write_text(platform_xml or "", encoding="utf-8")
            result["platform_hierarchy"] = True
        except Exception as platform_error:
            result["platform_hierarchy"] = False
            result["platform_error"] = f"{type(platform_error).__name__}: {str(platform_error)[:250]}"
        latest_capture = ac.capture_ui_hierarchy
        capture_count = {"value": 0}
        def save_latest_hierarchy():
            capture_count["value"] += 1
            xml = latest_capture()
            (output / f"latest-{capture_count['value']:02d}.xml").write_text(xml or "", encoding="utf-8")
            return xml
        ac.capture_ui_hierarchy = save_latest_hierarchy
        latest = ac.select_latest_tab(max_retries=4)
        ac.capture_ui_hierarchy = latest_capture
        result.update({
            "latest_verified": bool(latest.get("verified")),
            "latest_attempts": latest.get("attempts"), "latest_tabs": latest.get("tabs"),
            "latest_reason": latest.get("reason"), "latest_detail": latest.get("detail"),
            "selection_evidence": latest.get("selection_evidence", []),
        })
        result["status"] = "PASS" if result["search_verified"] and result["latest_verified"] else "REVIEW_REQUIRED"
    except Exception as error:
        result.update({"status": "FAILED", "error_type": type(error).__name__, "error": str(error)[:400]})
    (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
