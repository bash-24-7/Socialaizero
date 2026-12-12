#!/usr/bin/env python3
"""Render a sanitized directed-engine sample; not a live-news E2E claim."""
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from video.remote.artifacts import build_artifact_package
from video.remote.asset_collector import AssetCollector
from video.remote.audio_production import AudioProducer
from video.remote.engines import RemotionEngine
from video.remote.qa import run_production_qa
from video.remote.subtitles import build_srt


def production(narration):
    scenes = []
    subjects = ["Measured processor package", "Controlled benchmark diagram", "Practical takeaway diagram"]
    texts = ["MEASURED CHIP RESULTS", "TEST CONDITIONS MATTER", "WHAT CHANGES NEXT"]
    purposes = ["Introduce the documented result", "Explain the measurement boundary", "Close with the limited practical impact"]
    for index in range(3):
        start, end = index * 10, (index + 1) * 10
        scenes.append({
            "scene_id": f"scene-{index + 1:02d}", "start_seconds": start, "end_seconds": end,
            "duration_seconds": 10, "start_frame": start * 30, "end_frame": end * 30,
            "narration": narration[f"s{index + 1}"], "on_screen_text": texts[index], "purpose": purposes[index],
            "main_visual_subject": subjects[index],
            "visual_composition": "Original technical subject appears first, followed by one evidence annotation and a controlled camera approach",
            "required_real_footage": [], "required_image_assets": ["original explanatory illustration"],
            "image_generation_prompt": "Original explanatory diagram, not documentary product evidence",
            "camera_movement": "Slow controlled approach", "camera": "push_in",
            "animation_instructions": "Reveal the technical subject then draw the relevant annotation once",
            "motion_graphics": "Purpose-built lines connect the relevant technical idea without repeated text cards",
            "lighting": "Neutral high-contrast editorial lighting", "colour_palette": ["#06080D", "#00F5D4"],
            "depth_and_parallax": "Two restrained layers", "transition": "Short annotation-led wipe",
            "transition_type": "wipe", "audio_cues": ["soft transition tick"],
            "subtitle_timing": [{"start_seconds": start + 0.5, "end_seconds": end - 0.5, "text": narration[f"s{index + 1}"]}],
            "engine": "remotion", "visual_type": "diagram", "asset_ids": ["asset-device"] if index == 0 else [],
            "evidence_claim_ids": ["claim-1"],
            "generated_imagery_disclosure": "Original explanatory animation; not actual footage",
        })
    return {
        "schema_version": 3, "job_id": "directed_sample_v3", "candidate_id": "verified_sample",
        "model": "offline-directed-renderer",
        "editorial": {"angle": "Measured hardware explanation", "limitations": ["Sanitized synthetic engineering fixture"]},
        "video": {"duration_seconds": 30, "width": 1080, "height": 1920, "fps": 30,
                  "format": "mp4", "codec": "h264", "audio_codec": "aac", "scenes": scenes},
        "audio": {"narration_engine": "existing-sample-edge-tts", "music": "original sine bed",
                  "ducking": True, "normalization": "-16 LUFS", "synchronization": "estimated-word"},
        "assets": [{"asset_id": "asset-device", "kind": "original_animation",
                    "search_instructions": "No external asset required", "generation_prompt": "Original processor diagram",
                    "usage": "Original explanatory processor illustration", "source_requirements": "Generated locally"}],
        "quality_requirements": {"full_decode": True, "no_black_frames": True, "no_frozen_frames": True,
            "no_clipped_text": True, "no_overlaps": True, "visual_relevance": True,
            "factual_consistency": True, "max_correction_iterations": 0, "brand_ending": "Randomly Wired"},
    }


def main():
    studio = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/root/video_studio")
    work = ROOT / "output" / "master_implementation" / "directed_sample_v3"
    work.mkdir(parents=True, exist_ok=True)
    source = json.loads((ROOT / "video_studio" / "samples" / "verified_story" / "script.json").read_text(encoding="utf-8"))
    manifest = production(source["narration"])
    collector = AssetCollector(work, "verified_sample", environ={})
    collector.collect(manifest)
    ledger = collector.ledger.to_dict()
    producer = AudioProducer(work)
    for index, scene in enumerate(manifest["video"]["scenes"], 1):
        source_audio = studio / "public" / "audio" / f"s{index}.mp3"
        target_audio = work / "audio" / f"{scene['scene_id']}.mp3"
        shutil.copyfile(source_audio, target_audio)
        duration = producer._duration(target_audio)
        lead = max(0.1, (scene["duration_seconds"] - duration) / 2)
        words = scene["narration"].split()
        step = duration / len(words)
        scene.update({
            "narration_audio": str(target_audio), "narration_duration_seconds": duration,
            "narration_lead_seconds": lead,
            "word_timings": [{"text": word, "start": lead + i * step, "end": lead + (i + 1) * step}
                             for i, word in enumerate(words)],
        })
    (work / "production_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    srt_text, _ = build_srt(manifest)
    (work / "subtitles.srt").write_text(srt_text, encoding="utf-8")
    engine = RemotionEngine(studio)
    assets = {entry["asset_id"]: {"path": entry["local_path"], "media_type": entry["media_type"]} for entry in ledger["assets"]}
    scenes = [engine.render_scene(manifest, scene["scene_id"], work, assets) for scene in manifest["video"]["scenes"]]
    render = engine.assemble(manifest, scenes, work)
    (work / "render_result.json").write_text(json.dumps(render, indent=2), encoding="utf-8")
    qa = run_production_qa(manifest, ledger, work / "final_video.mp4", work / "subtitles.srt", work)
    if qa["status"] != "PASS":
        raise SystemExit("Directed sample deterministic QA failed")
    qa["creative_review"] = {"status": "REVIEW_REQUIRED", "reason": "No direct Kimi credential is configured"}
    (work / "qa_report.json").write_text(json.dumps(qa, indent=2), encoding="utf-8")
    job = {"job_id": "directed_sample_v3", "candidate_id": "verified_sample", "phone_content": {
        "instagram_caption": source["ig_caption"], "hashtags": source["hashtags"],
        "youtube_title": source["yt_title"], "youtube_description": source["yt_description"],
    }}
    package = build_artifact_package(work, ROOT / "output" / "video_production" / "directed_sample_v3", job, manifest, ledger, qa, srt_text, render)
    print(json.dumps({"render": "PASS", "creative_review": "REVIEW_REQUIRED", "package": str(package), "sha256": render["sha256"]}))


if __name__ == "__main__":
    main()

