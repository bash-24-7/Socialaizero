"""Sanitized synthetic fixtures for remote production tests. No live evidence."""


def analysis():
    return {
        "story_complexity": "moderate",
        "visual_storytelling_method": "Product footage followed by an explanatory data diagram",
        "required_footage": ["official device close-up"],
        "required_graphics": ["measured comparison diagram"],
        "technical_concepts": ["test conditions"],
        "visual_sequence": ["result", "method", "takeaway"],
        "production_engines": ["remotion"],
        "audio_requirements": ["clear narration", "quiet original music"],
        "timing_and_pacing": "Controlled three-part explanation",
    }


def manifest():
    scenes = []
    for index in range(1, 4):
        start, end = (index - 1) * 10, index * 10
        scenes.append({
            "scene_id": f"scene-{index:02d}", "start_seconds": start,
            "end_seconds": end, "duration_seconds": 10,
            "start_frame": start * 30, "end_frame": end * 30,
            "narration": f"Verified explanation for scene {index} with the appropriate limitations included.",
            "on_screen_text": f"Evidence point {index}", "purpose": f"Unique purpose {index}",
            "main_visual_subject": "Documented device" if index == 1 else "Explanatory diagram",
            "visual_composition": "Subject enters first, annotation follows, then the measured result is emphasized",
            "required_real_footage": ["official device close-up"] if index == 1 else [],
            "required_image_assets": ["rights-cleared device image"] if index == 1 else [],
            "image_generation_prompt": "Original explanatory technical illustration; not actual product evidence",
            "camera_movement": "Slow controlled approach toward the relevant detail",
            "camera": "push_in", "animation_instructions": "Reveal the subject and then the annotation",
            "motion_graphics": "Draw the measurement line once without repeating statistics",
            "lighting": "Neutral high-contrast editorial lighting",
            "colour_palette": ["#06080D", "#00F5D4"],
            "depth_and_parallax": "Two restrained layers separating subject and annotation",
            "transition": "Short wipe motivated by the annotation",
            "transition_type": "wipe", "audio_cues": ["soft transition tick"],
            "subtitle_timing": [{"start_seconds": start + 1, "end_seconds": end - 1, "text": f"Verified explanation {index}"}],
            "engine": "remotion", "visual_type": "footage" if index == 1 else "diagram",
            "asset_ids": ["asset-device"] if index == 1 else [],
            "evidence_claim_ids": ["claim-1"],
            **({"generated_imagery_disclosure": "Original explanatory animation; not actual footage"} if index > 1 else {}),
        })
    return {
        "schema_version": 3, "job_id": "job_test", "candidate_id": "cand_test",
        "model": "kimi-k3.1-pro", "editorial": {"angle": "Measured explanation", "limitations": ["test conditions"]},
        "video": {"duration_seconds": 30, "width": 1080, "height": 1920, "fps": 30,
                  "format": "mp4", "codec": "h264", "audio_codec": "aac", "scenes": scenes},
        "audio": {"narration_engine": "edge-tts", "music": "original synthesized bed",
                  "ducking": True, "normalization": "-16 LUFS", "synchronization": "sentence"},
        "assets": [{"asset_id": "asset-device", "kind": "manufacturer_media",
                    "search_instructions": "Locate the official documented device press asset",
                    "generation_prompt": "", "usage": "editorial product identification",
                    "source_requirements": "Official source and explicit editorial reuse permission required"}],
        "quality_requirements": {"full_decode": True, "no_black_frames": True,
            "no_frozen_frames": True, "no_clipped_text": True, "no_overlaps": True,
            "visual_relevance": True, "factual_consistency": True,
            "max_correction_iterations": 1, "brand_ending": "Randomly Wired"},
    }
