#!/usr/bin/env python3
"""Register the directed sample in MediaStore only; no MBS/YouTube interaction."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autox.device_agent import AutoXDeviceAgent
from video.remote.media_store import register_video


def main():
    result_path = ROOT / "output" / "master_implementation" / "mediastore_video_result.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = register_video(
            ROOT / "output" / "video_production" / "directed_sample_v3" / "final_video.mp4",
            "directed_sample_v3", "verified_sample", AutoXDeviceAgent(),
            Path.home() / "storage" / "shared" / "Download" / "socialai_autox_bridge" / "tmp",
        )
        result["mbs_interaction"] = False
        result["youtube_interaction"] = False
    except Exception as error:
        result = {"status": "VIDEO_MEDIA_REGISTRATION_FAILED", "error": str(error)[:300],
                  "mbs_interaction": False, "youtube_interaction": False}
    result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result.get("status") == "VIDEO_MEDIA_INDEXED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
