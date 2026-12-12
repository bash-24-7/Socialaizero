"""Canonical path containment for candidate asset paths (G3).

Lexical containment (``Path.is_relative_to`` on unresolved paths) accepts
``..`` traversal and symlink escapes: the literal string stays inside the
candidate directory while the real file lives outside it. Every asset
path must therefore be checked after canonical resolution, so parent
traversal, absolute escapes, and symlink escapes are all rejected.

Symlinks whose canonical target remains inside the candidate directory
are still valid layouts and are accepted.
"""

from pathlib import Path


def resolve_within(path, base_dir):
    """Return the canonical resolved path when it stays inside base_dir.

    Both ``path`` and ``base_dir`` are fully resolved (symlinks followed,
    ``..`` collapsed) before the containment check. Raises ValueError
    when the resolved path escapes the resolved base directory.
    """
    try:
        resolved = Path(path).resolve()
        base = Path(base_dir).resolve()
    except (OSError, RuntimeError) as error:
        # Symlink loops and permission errors must keep the documented
        # fail-closed ValueError contract for both callers.
        raise ValueError(f"Path cannot be resolved: {error}") from error
    if not resolved.is_relative_to(base):
        raise ValueError(
            f"Path escapes its allowed directory: {path}"
        )
    return resolved