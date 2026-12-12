"""Video integration exports loaded lazily to avoid writer/client import cycles."""
import importlib

_EXPORTS = {
    "VideoPackageError": "video.content_adapter",
    "build_video_package": "video.content_adapter",
    "candidate_to_raw_tweet": "video.content_adapter",
    "validate_video_package": "video.content_adapter",
    "RenderConfig": "video.render_service",
    "RenderResult": "video.render_service",
    "render_video": "video.render_service",
}

__all__ = list(_EXPORTS)


def __getattr__(name):
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    module = importlib.import_module(module_name)
    return getattr(module, name)
