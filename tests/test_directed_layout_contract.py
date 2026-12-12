"""Trusted layout contracts learned from real rendered-frame inspection."""
from pathlib import Path

from video.remote.engines import RemotionEngine


def test_internal_instructions_are_not_rendered_as_viewer_text():
    source = (Path(__file__).parents[1] / "video_studio" / "src" / "DirectedShort.tsx").read_text(encoding="utf-8")
    assert "{scene.motion_graphics}" not in source
    assert "{scene.visual_composition}" not in source
    assert "{scene.animation_instructions}" not in source


def test_renderer_revision_tracks_layout_change():
    assert RemotionEngine.renderer_revision == "directed-v3"


def test_generated_svg_has_no_text_competing_with_captions():
    source = (Path(__file__).parents[1] / "video" / "remote" / "asset_collector.py").read_text(encoding="utf-8")
    assert "<text" not in source
