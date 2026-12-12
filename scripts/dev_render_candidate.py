#!/usr/bin/env python3
"""Render one existing candidate without publishing or changing the candidate store."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import candidate_store
from video.render_service import BASE_DIR, render_video


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate_id")
    parser.add_argument("--candidate-store", default=str(BASE_DIR / "output" / "trends" / "captured_posts.json"))
    parser.add_argument("--hero", help="Override the validated generated_image_path")
    args = parser.parse_args()

    records = candidate_store.load_candidates(args.candidate_store, missing_ok=False)
    candidate = next((item for item in records if item.get("candidate_id") == args.candidate_id), None)
    if candidate is None:
        print(json.dumps({"ok": False, "error_code": "VIDEO_CANDIDATE_NOT_FOUND", "candidate_id": args.candidate_id}))
        return 2
    hero = args.hero or candidate.get("generated_image_path")
    if not hero:
        print(json.dumps({"ok": False, "error_code": "VIDEO_HERO_INVALID", "candidate_id": args.candidate_id}))
        return 2
    hero_path = Path(hero).expanduser()
    if not hero_path.is_absolute():
        hero_path = BASE_DIR / hero_path
    # Do not load the legacy shared-storage .env on Android/FUSE. Public
    # settings come from the process; secrets still use the private store.
    result = render_video(candidate, hero_path, environ=dict(os.environ))
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
