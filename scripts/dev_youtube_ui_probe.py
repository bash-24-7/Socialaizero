#!/usr/bin/env python3
"""Read-only YouTube/Studio launch evidence. No upload-flow taps are made."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autox.device_agent import AutoXDeviceAgent

PACKAGES = {
    "studio": "com.google.android.apps.youtube.creator",
    "youtube": "com.google.android.youtube",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", choices=sorted(PACKAGES), required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--dismiss-premium", action="store_true", help="Dismiss only the evidenced top-right Premium close X")
    args = parser.parse_args()
    package = PACKAGES[args.app]
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    agent = AutoXDeviceAgent()
    result = {"app": args.app, "package": package, "status": "REVIEW_REQUIRED",
              "launch_only": True, "upload_interaction": False, "publish_interaction": False}
    installed = agent.package_info(package)
    installed_data = installed.get("data") or {}
    result["installed"] = bool(installed.get("ok") and installed_data.get("installed", True))
    if not result["installed"]:
        result["error"] = "YOUTUBE_STUDIO_NOT_INSTALLED" if args.app == "studio" else "YOUTUBE_APP_NOT_INSTALLED"
    else:
        agent.ensure_deployed()
        launched = agent.launch_app(package)
        result["launch_ok"] = bool(launched.get("ok"))
        if not result["launch_ok"]:
            result["error"] = launched.get("error_code")
        else:
            time.sleep(3)
            if args.dismiss_premium:
                # Evidence: Premium overlay close X at [907,128][1011,231].
                # This is never the Sign up now button or any upload control.
                dismissed = agent.tap(959, 179)
                result["premium_close_tapped"] = bool(dismissed.get("ok"))
                time.sleep(2)
            hierarchy = agent.ui_hierarchy()
            xml = (hierarchy.get("data") or {}).get("xml")
            if xml:
                (output / "hierarchy.xml").write_text(xml, encoding="utf-8")
            capture_path = "/sdcard/Download/socialai_autox_readiness_screen.png"
            captured = agent.capture_screen(capture_path)
            local_capture = Path.home() / "storage" / "shared" / "Download" / "socialai_autox_readiness_screen.png"
            screenshot_copied = False
            if captured.get("ok") and local_capture.is_file():
                shutil.copyfile(local_capture, output / "screen.png")
                screenshot_copied = True
            elif not (output / "screen.png").is_file():
                try:
                    import android_control as ac
                    fallback_capture = ac.capture_screen()
                    if fallback_capture and Path(fallback_capture).is_file():
                        shutil.copyfile(fallback_capture, output / "screen.png")
                        screenshot_copied = True
                except Exception as capture_error:
                    result["screenshot_error"] = type(capture_error).__name__
            result["screenshot_captured"] = screenshot_copied or (output / "screen.png").is_file()
            foreground = (hierarchy.get("data") or {}).get("foreground") or {}
            result["foreground"] = foreground
            result["status"] = "EVIDENCE_CAPTURED" if xml and foreground.get("package") == package and result["screenshot_captured"] else "REVIEW_REQUIRED"
    (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "EVIDENCE_CAPTURED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
