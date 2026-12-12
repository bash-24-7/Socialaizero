"""Candidate-parameterized live caption preflight for SocialAI-Zero.

This module validates an explicit candidate context, runs a live stop-before-publish
preflight with injected dependencies, and writes a durable evidence report. It never
publishes, taps submission controls, creates reservations, or mutates publishing records.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import automation_policy as ap
import android_control
import candidate_store
from ai.content_writer import REQUIRED_SECTIONS as REQUIRED_CONTENT_HEADINGS
from publishing import autox_attachment_flow as autox_flow
from publishing import autox_visual_identity as avi
from publishing import caption_quality
from publishing import dry_run_guard
from publishing import live_caption_verification as lcv
from publishing import mbs_identity
from publishing import meta_business_suite_caption as caption_mod
from publishing import meta_business_suite_publisher as publisher

# Stable error codes
CONTEXT_INVALID = "CONTEXT_INVALID"
CANDIDATE_NOT_FOUND = "CANDIDATE_NOT_FOUND"
CANDIDATE_MISMATCH = "CANDIDATE_MISMATCH"
IMAGE_HASH_MISMATCH = "IMAGE_HASH_MISMATCH"
CAPTION_HASH_MISMATCH = "CAPTION_HASH_MISMATCH"
CAPTION_ARTIFACT_MISSING = "CAPTION_ARTIFACT_MISSING"
IMAGE_ASSOCIATION_MISMATCH = "IMAGE_ASSOCIATION_MISMATCH"
DESTINATION_NOT_AUTHORIZED = "DESTINATION_NOT_AUTHORIZED"
IDENTITY_FINGERPRINT_MISMATCH = "IDENTITY_FINGERPRINT_MISMATCH"
STALE_IDENTITY_EVIDENCE = "STALE_IDENTITY_EVIDENCE"
AMBIGUOUS_COMPOSER_STATE = "AMBIGUOUS_COMPOSER_STATE"
PREVIEW_NOT_VERIFIED = "PREVIEW_NOT_VERIFIED"
CAPTION_NOT_EXACT = "CAPTION_NOT_EXACT"
QUALITY_GATE_FAILED = "QUALITY_GATE_FAILED"
PREFLIGHT_FAILED = "PREFLIGHT_FAILED"

DEFAULT_MAX_IDENTITY_AGE_SECONDS = 300

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# Live-caption reports are evidence, so context data may select a subdirectory
# but may never select an arbitrary filesystem destination.  Tests may replace
# this constant with an explicit temporary root; production callers use the
# repository's output/evidence directory.
TRUSTED_EVIDENCE_ROOT = REPOSITORY_ROOT / "output" / "evidence"
_PRIVATE_FILE_MODE = 0o600
_PRIVATE_DIRECTORY_MODE = 0o700

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


class UnsafeReportPathError(ValueError):
    """Raised when a report destination escapes the trusted evidence root."""


@dataclass(frozen=True)
class CandidatePreflightContext:
    candidate_id: str
    candidate_store_path: Path
    content_path: Path
    image_path: Path
    expected_image_sha256: str
    caption_path: Path
    expected_caption_sha256: str
    destinations: tuple[str, ...]
    expected_fingerprint: str
    identity_evidence: dict  # fresh screenshot path, hierarchy XML, captured_at; no stale reuse
    result_dir: Path


def _sha256_file(path: Path) -> str | None:
    try:
        if path.is_file():
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
    return None


def _check(ok: bool, name: str, detail: Any = None, error_code: str | None = None) -> dict:
    item = {"check": name, "ok": bool(ok)}
    if detail is not None:
        item["detail"] = detail
    if error_code is not None:
        item["error_code"] = error_code
    return item


def _normalize_destinations(destinations: Any) -> tuple[str, ...] | None:
    if not isinstance(destinations, (list, tuple)):
        return None
    out = []
    for d in destinations:
        if not isinstance(d, str) or not d.strip():
            return None
        out.append(d.strip())
    return tuple(out)


def _load_candidate_store(
    path: Path,
) -> tuple[list[dict] | None, str | None, str | None]:
    """Load one validated candidate-store snapshot and its exact digest."""
    try:
        records, digest = candidate_store.load_candidates_snapshot(path)
    except candidate_store.CandidateStoreError:
        return None, None, CONTEXT_INVALID
    except (OSError, TypeError, ValueError):
        return None, None, CONTEXT_INVALID
    return records, digest, None


def _resolve_maybe_relative(raw: Any, base: Path) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = (base / p).resolve()
    else:
        p = p.resolve()
    return p


def _content_has_required_headings(content: str) -> bool:
    return all(h in content for h in REQUIRED_CONTENT_HEADINGS)


def _hierarchy_valid(xml: Any, validator) -> bool:
    if not isinstance(xml, str) or not xml.strip():
        return False
    try:
        return bool(validator(xml))
    except Exception:
        return False


def validate_preflight_context(context: CandidatePreflightContext, *, policy=None, now=None, max_identity_age_seconds: int = DEFAULT_MAX_IDENTITY_AGE_SECONDS, require_identity_evidence: bool = True) -> dict[str, Any]:
    checks: list[dict] = []
    if not isinstance(context, CandidatePreflightContext):
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": [_check(False, "context_type", error_code=CONTEXT_INVALID)]}

    policy = policy or ap.load_policy()
    now_ts = float(now() if callable(now) else (time.time() if now is None else now))

    # Basic field presence/types
    cid = context.candidate_id
    if not isinstance(cid, str) or not cid.strip():
        checks.append(_check(False, "candidate_id", error_code=CONTEXT_INVALID))
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": checks}
    checks.append(_check(True, "candidate_id", cid))

    # Candidate store: JSON list containing exactly one record with candidate_id; no duplicate IDs
    store_path = Path(context.candidate_store_path)
    records, candidate_store_digest, err = (
        _load_candidate_store(store_path)
        if store_path.is_file()
        else (None, None, CANDIDATE_NOT_FOUND)
    )
    if err:
        checks.append(_check(False, "candidate_store", str(store_path), error_code=err))
        return {"ok": False, "error_code": err, "checks": checks}
    ids = [r.get("candidate_id") for r in records]
    dup_ids = {i for i in ids if isinstance(i, str) and ids.count(i) > 1}
    if dup_ids:
        checks.append(_check(False, "candidate_store_unique_ids", sorted(dup_ids), error_code=CANDIDATE_MISMATCH))
        return {"ok": False, "error_code": CANDIDATE_MISMATCH, "checks": checks}
    matches = [r for r in records if r.get("candidate_id") == cid]
    if len(matches) != 1:
        code = CANDIDATE_NOT_FOUND if not matches else CANDIDATE_MISMATCH
        checks.append(_check(False, "candidate_record_exactly_one", len(matches), error_code=code))
        return {"ok": False, "error_code": code, "checks": checks}
    record = matches[0]
    checks.append(_check(True, "candidate_record_exactly_one"))

    # Content path exists and has required headings
    content_path = Path(context.content_path)
    if not content_path.is_file():
        checks.append(_check(False, "content_path_exists", str(content_path), error_code=CONTEXT_INVALID))
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": checks}
    try:
        content_text = content_path.read_text(encoding="utf-8")
    except Exception:
        checks.append(_check(False, "content_readable", str(content_path), error_code=CONTEXT_INVALID))
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": checks}
    if not _content_has_required_headings(content_text):
        checks.append(_check(False, "content_required_headings", error_code=CONTEXT_INVALID))
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": checks}
    checks.append(_check(True, "content_required_headings"))

    # Caption artifact exists and hash matches
    caption_path = Path(context.caption_path)
    if not caption_path.is_file():
        checks.append(_check(False, "caption_artifact_exists", str(caption_path), error_code=CAPTION_ARTIFACT_MISSING))
        return {"ok": False, "error_code": CAPTION_ARTIFACT_MISSING, "checks": checks}
    actual_cap_sha = _sha256_file(caption_path)
    if not isinstance(context.expected_caption_sha256, str) or actual_cap_sha != context.expected_caption_sha256.lower():
        checks.append(_check(False, "caption_hash", {"expected": context.expected_caption_sha256, "actual": actual_cap_sha}, error_code=CAPTION_HASH_MISMATCH))
        return {"ok": False, "error_code": CAPTION_HASH_MISMATCH, "checks": checks}
    checks.append(_check(True, "caption_hash"))

    # Image exists and hash matches
    image_path = Path(context.image_path)
    if not image_path.is_file():
        checks.append(_check(False, "image_path_exists", str(image_path), error_code=CONTEXT_INVALID))
        return {"ok": False, "error_code": CONTEXT_INVALID, "checks": checks}
    actual_img_sha = _sha256_file(image_path)
    if not isinstance(context.expected_image_sha256, str) or actual_img_sha != context.expected_image_sha256.lower():
        checks.append(_check(False, "image_hash", {"expected": context.expected_image_sha256, "actual": actual_img_sha}, error_code=IMAGE_HASH_MISMATCH))
        return {"ok": False, "error_code": IMAGE_HASH_MISMATCH, "checks": checks}
    checks.append(_check(True, "image_hash"))

    # Record association proof
    rec_image_raw = record.get("generated_image_path")
    rec_content_raw = record.get("generated_content_path") or (record.get("content_paths") or {}).get("full_content")
    store_base = store_path.parent.resolve()
    rec_image = _resolve_maybe_relative(rec_image_raw, store_base)
    if rec_image is None or rec_image.resolve() != image_path.resolve():
        checks.append(_check(False, "image_association", {"record": rec_image_raw, "context": str(image_path)}, error_code=IMAGE_ASSOCIATION_MISMATCH))
        return {"ok": False, "error_code": IMAGE_ASSOCIATION_MISMATCH, "checks": checks}
    checks.append(_check(True, "image_association"))
    if rec_content_raw:
        rec_content = _resolve_maybe_relative(rec_content_raw, store_base)
        if rec_content is None or rec_content.resolve() != content_path.resolve():
            checks.append(_check(False, "content_association", {"record": rec_content_raw, "context": str(content_path)}, error_code=CANDIDATE_MISMATCH))
            return {"ok": False, "error_code": CANDIDATE_MISMATCH, "checks": checks}
        checks.append(_check(True, "content_association"))

    # Destinations/fingerprint
    dests = _normalize_destinations(context.destinations)
    policy_dests = tuple(policy.get("destinations") or ap.DESTINATIONS)
    if dests != policy_dests:
        checks.append(_check(False, "destinations_authorized", {"got": dests, "expected": policy_dests}, error_code=DESTINATION_NOT_AUTHORIZED))
        return {"ok": False, "error_code": DESTINATION_NOT_AUTHORIZED, "checks": checks}
    checks.append(_check(True, "destinations_authorized"))

    expected_fp = mbs_identity.expected_fingerprint()
    if context.expected_fingerprint != expected_fp:
        checks.append(_check(False, "identity_fingerprint", {"got": context.expected_fingerprint, "expected": expected_fp}, error_code=IDENTITY_FINGERPRINT_MISMATCH))
        return {"ok": False, "error_code": IDENTITY_FINGERPRINT_MISMATCH, "checks": checks}
    checks.append(_check(True, "identity_fingerprint"))

    # Identity evidence freshness and parse. The normal no-submit preflight
    # requires fresh device evidence. The production orchestrator uses the
    # static-only mode because it must not touch the device before the
    # publisher's durable reservation; the publisher independently verifies
    # the live MBS identity after launch and before caption/publish actions.
    if not require_identity_evidence:
        checks.append(_check(True, "identity_evidence_deferred_to_publisher"))
        return {
            "ok": True,
            "error_code": None,
            "checks": checks,
            "record": record,
            "candidate_store_sha256": candidate_store_digest,
            "caption_sha256": actual_cap_sha,
            "image_sha256": actual_img_sha,
            "policy_destinations": policy_dests,
            "identity_evidence_deferred": True,
        }

    ident = context.identity_evidence if isinstance(context.identity_evidence, dict) else None
    if not ident:
        checks.append(_check(False, "identity_evidence_present", error_code=STALE_IDENTITY_EVIDENCE))
        return {"ok": False, "error_code": STALE_IDENTITY_EVIDENCE, "checks": checks}
    shot_raw = ident.get("screenshot")
    shot_path = Path(shot_raw) if isinstance(shot_raw, str) and shot_raw else None
    if shot_path is None or not shot_path.is_file():
        checks.append(_check(False, "identity_screenshot_exists", shot_raw, error_code=STALE_IDENTITY_EVIDENCE))
        return {"ok": False, "error_code": STALE_IDENTITY_EVIDENCE, "checks": checks}
    hierarchy_xml = ident.get("hierarchy_xml")
    validator = getattr(android_control, "_valid_hierarchy_xml", None) or (lambda x: isinstance(x, str) and "<hierarchy" in x)
    if not _hierarchy_valid(hierarchy_xml, validator):
        checks.append(_check(False, "identity_hierarchy_valid", error_code=STALE_IDENTITY_EVIDENCE))
        return {"ok": False, "error_code": STALE_IDENTITY_EVIDENCE, "checks": checks}
    captured_at = ident.get("captured_at")
    if not isinstance(captured_at, (int, float)):
        checks.append(_check(False, "identity_captured_at", captured_at, error_code=STALE_IDENTITY_EVIDENCE))
        return {"ok": False, "error_code": STALE_IDENTITY_EVIDENCE, "checks": checks}
    age = now_ts - float(captured_at)
    if age < 0 or age > float(max_identity_age_seconds):
        checks.append(_check(False, "identity_freshness", {"age_seconds": age, "max_age_seconds": max_identity_age_seconds}, error_code=STALE_IDENTITY_EVIDENCE))
        return {"ok": False, "error_code": STALE_IDENTITY_EVIDENCE, "checks": checks}
    checks.append(_check(True, "identity_evidence_fresh"))

    return {
        "ok": True,
        "error_code": None,
        "checks": checks,
        "record": record,
        "candidate_store_sha256": candidate_store_digest,
        "caption_sha256": actual_cap_sha,
        "image_sha256": actual_img_sha,
        "policy_destinations": policy_dests,
    }


def _default_deps() -> dict[str, Any]:
    return {
        "now": time.time,
        "foreground_activity": lambda: __import__("publishing.meta_business_suite_attachment", fromlist=["get_foreground_activity"]).get_foreground_activity(),
        "is_composer_edit_active": lambda activity: __import__("publishing.meta_business_suite_attachment", fromlist=["is_composer_edit_active"]).is_composer_edit_active(activity),
        "capture_screenshot": lambda: str(__import__("publishing.meta_business_suite_attachment", fromlist=["capture_screenshot"]).capture_screenshot()),
        "capture_ui_hierarchy": lambda: android_control.capture_ui_hierarchy(),
        "get_ocr_words": lambda shot: __import__("publishing.meta_business_suite_attachment", fromlist=["get_ocr_words"]).get_ocr_words(shot),
        "verify_publish_identity": lambda words, hierarchy_xml=None, screen="composer", baseline=None: mbs_identity.verify_publish_identity(words, hierarchy_xml=hierarchy_xml, expected=mbs_identity.EXPECTED_IDENTITY, screen=screen, baseline=baseline),
        "attach_image_with_autox": autox_flow.attach_image_with_autox,
        "match_preview": avi.match_preview,
        "enter_caption_in_composer": caption_mod.enter_caption_in_composer,
        "verify_displayed_caption": lcv.verify_displayed_caption,
        "quality_check": None,  # resolved lazily to avoid hard coupling
        "validate_hierarchy_xml": getattr(android_control, "_valid_hierarchy_xml", lambda x: isinstance(x, str) and "<hierarchy" in x),
    }


def _resolve_quality_check(deps: dict[str, Any]):
    fn = deps.get("quality_check")
    if callable(fn):
        return fn
    # prefer caption_quality.validate_final_caption; accept check_caption/quality_context style if present
    for name in ("validate_final_caption", "check_caption", "validate_caption_quality", "quality_check"):
        cand = getattr(caption_quality, name, None)
        if callable(cand):
            def _wrapped(caption, **kwargs):
                return cand(caption, **kwargs)
            return _wrapped
    def _fallback(caption, **kwargs):
        return {"ok": False, "reasons": ["QUALITY_CHECK_UNAVAILABLE"], "checks": {}}
    return _fallback


def _trusted_root_path() -> Path:
    """Return the trusted root without resolving or following symlinks."""
    try:
        raw = os.fspath(TRUSTED_EVIDENCE_ROOT)
    except TypeError as error:
        raise UnsafeReportPathError("trusted evidence root is not a path") from error
    if "\x00" in raw:
        raise UnsafeReportPathError("trusted evidence root contains a NUL byte")
    return Path(os.path.abspath(raw))


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _result_dir_parts(result_dir: Any) -> tuple[Path, tuple[str, ...]]:
    """Resolve a context result directory beneath the trusted evidence root.

    Absolute paths must already be beneath the trusted root.  Relative paths
    are root-relative (with repository-relative ``output/evidence/...`` paths
    retained for compatibility).  ``..`` is rejected rather than normalized so
    a traversal attempt cannot be made to look legitimate.
    """
    try:
        raw_path = Path(os.fspath(result_dir))
    except TypeError as error:
        raise UnsafeReportPathError("result_dir must be a path") from error
    raw = os.fspath(raw_path)
    if not raw.strip():
        raise UnsafeReportPathError("result_dir must not be empty")
    if "\x00" in raw:
        raise UnsafeReportPathError("result_dir contains a NUL byte")
    if ".." in raw_path.parts:
        raise UnsafeReportPathError(
            f"unsafe result_dir traversal is not allowed: {raw_path}"
        )

    root = _trusted_root_path()
    if raw_path.is_absolute():
        candidate = Path(os.path.abspath(raw_path))
    else:
        repository_candidate = Path(
            os.path.abspath(REPOSITORY_ROOT / raw_path)
        )
        root_candidate = Path(os.path.abspath(root / raw_path))
        candidate = (
            repository_candidate
            if _is_within(repository_candidate, root)
            else root_candidate
        )

    if not _is_within(candidate, root):
        raise UnsafeReportPathError(
            f"unsafe result_dir outside trusted evidence root {root}: {raw_path}"
        )
    relative = candidate.relative_to(root)
    parts = tuple(
        part for part in relative.parts if part not in ("", ".")
    )
    return root, parts


def _report_filename(context: CandidatePreflightContext) -> str:
    safe_cid = "".join(
        ch for ch in context.candidate_id if ch.isalnum() or ch in "-_"
    ) or "candidate"
    return f"live_caption_preflight_{safe_cid}.json"


def _report_path(context: CandidatePreflightContext) -> Path:
    root, parts = _result_dir_parts(context.result_dir)
    return root.joinpath(*parts, _report_filename(context))


def _directory_open_flags() -> int:
    if not hasattr(os, "O_NOFOLLOW"):
        raise UnsafeReportPathError(
            "safe report persistence requires O_NOFOLLOW support"
        )
    flags = os.O_RDONLY | os.O_NOFOLLOW
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    return flags


def _open_trusted_root(root: Path) -> int:
    try:
        root.mkdir(
            parents=True,
            exist_ok=True,
            mode=_PRIVATE_DIRECTORY_MODE,
        )
    except FileExistsError:
        pass
    except OSError:
        raise
    try:
        root_stat = root.lstat()
    except OSError:
        raise
    if not stat.S_ISDIR(root_stat.st_mode):
        raise UnsafeReportPathError(
            f"trusted evidence root is not a real directory: {root}"
        )

    flags = _directory_open_flags()
    try:
        descriptor = os.open(root, flags)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise UnsafeReportPathError(
                f"trusted evidence root must not be a symlink or non-directory: {root}"
            ) from error
        raise
    try:
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise UnsafeReportPathError(
                f"trusted evidence root is not a directory: {root}"
            )
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_result_directory(parts: tuple[str, ...]) -> int:
    """Open or create a result directory without following symlink components."""
    root = _trusted_root_path()
    current = _open_trusted_root(root)
    flags = _directory_open_flags()
    try:
        for part in parts:
            if part in ("", "."):
                continue
            try:
                child = os.open(part, flags, dir_fd=current)
            except FileNotFoundError:
                try:
                    os.mkdir(
                        part,
                        mode=_PRIVATE_DIRECTORY_MODE,
                        dir_fd=current,
                    )
                except FileExistsError:
                    pass
                try:
                    child = os.open(part, flags, dir_fd=current)
                except OSError as error:
                    if error.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeReportPathError(
                            "unsafe result_dir symlink or non-directory component: "
                            f"{part}"
                        ) from error
                    raise
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise UnsafeReportPathError(
                        "unsafe result_dir symlink or non-directory component: "
                        f"{part}"
                    ) from error
                raise
            try:
                if not stat.S_ISDIR(os.fstat(child).st_mode):
                    raise UnsafeReportPathError(
                        f"unsafe result_dir component is not a directory: {part}"
                    )
            except BaseException:
                os.close(child)
                raise
            os.close(current)
            current = child
    except BaseException:
        os.close(current)
        raise
    return current


def _assert_safe_report_target(
    directory_descriptor: int,
    target_name: str,
    target_path: Path,
) -> None:
    try:
        target_stat = os.stat(
            target_name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
    except FileNotFoundError:
        return
    except OSError:
        raise
    if stat.S_ISLNK(target_stat.st_mode):
        raise UnsafeReportPathError(
            f"unsafe report target is a symlink and will not be followed: {target_path}"
        )
    if not stat.S_ISREG(target_stat.st_mode):
        raise UnsafeReportPathError(
            f"unsafe report target is not a regular file: {target_path}"
        )


def validate_report_destination(context: CandidatePreflightContext) -> Path:
    """Validate and return a safe report path beneath the evidence root."""
    out_path = _report_path(context)
    _, parts = _result_dir_parts(context.result_dir)
    directory_descriptor = _open_result_directory(parts)
    try:
        _assert_safe_report_target(
            directory_descriptor,
            out_path.name,
            out_path,
        )
    finally:
        os.close(directory_descriptor)
    return out_path


def _open_unique_private_temporary(
    directory_descriptor: int,
    target_name: str,
) -> tuple[int, str]:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if not hasattr(os, "O_NOFOLLOW"):
        raise UnsafeReportPathError(
            "safe report persistence requires O_NOFOLLOW support"
        )
    flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    for _ in range(128):
        temporary_name = (
            f".{target_name}.{secrets.token_hex(16)}.tmp"
        )
        try:
            descriptor = os.open(
                temporary_name,
                flags,
                _PRIVATE_FILE_MODE,
                dir_fd=directory_descriptor,
            )
        except FileExistsError:
            continue
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise UnsafeReportPathError(
                    "report temporary path is not a regular file"
                )
            os.fchmod(descriptor, _PRIVATE_FILE_MODE)
        except BaseException:
            os.close(descriptor)
            try:
                os.unlink(temporary_name, dir_fd=directory_descriptor)
            except OSError:
                pass
            raise
        return descriptor, temporary_name
    raise OSError("could not create a unique report temporary file")


def _atomic_write_private_text(
    directory_descriptor: int,
    target_name: str,
    target_path: Path,
    text: str,
) -> None:
    """Durably replace a regular target through a private same-directory file."""
    descriptor = None
    temporary_name = None
    try:
        descriptor, temporary_name = _open_unique_private_temporary(
            directory_descriptor,
            target_name,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = None
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())

        # Recheck immediately before replacement.  os.replace never follows a
        # target symlink; it replaces the directory entry itself.
        _assert_safe_report_target(
            directory_descriptor,
            target_name,
            target_path,
        )
        os.replace(
            temporary_name,
            target_name,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
        )
        temporary_name = None

        # The rename is already committed.  Directory fsync is best-effort on
        # filesystems that do not support it.
        try:
            os.fsync(directory_descriptor)
        except OSError:
            pass
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if temporary_name is not None:
            try:
                os.unlink(temporary_name, dir_fd=directory_descriptor)
            except OSError:
                pass


def _write_report(context: CandidatePreflightContext, report: dict[str, Any]) -> dict[str, Any]:
    out_path = validate_report_destination(context)
    report = dict(report)
    report["report_path"] = str(out_path)
    # Include input hashes for durability.  The candidate-store digest is the
    # exact locked snapshot that validation observed; never replace it with a
    # later unlocked/current hash after device work has begun.
    report.setdefault("input_hashes", {})
    validated_store_sha256 = report.get("candidate_store_sha256")
    if validated_store_sha256 is not None:
        report["input_hashes"]["candidate_store_sha256"] = validated_store_sha256
    else:
        report["input_hashes"].pop("candidate_store_sha256", None)
    report["input_hashes"].update({
        "content_sha256": _sha256_file(Path(context.content_path)),
        "caption_sha256": _sha256_file(Path(context.caption_path)),
        "image_sha256": _sha256_file(Path(context.image_path)),
        "identity_screenshot_sha256": _sha256_file(Path((context.identity_evidence or {}).get("screenshot", ""))),
    })

    serialized = json.dumps(
        report,
        indent=2,
        sort_keys=True,
        default=str,
    )
    _, parts = _result_dir_parts(context.result_dir)
    directory_descriptor = _open_result_directory(parts)
    try:
        _assert_safe_report_target(
            directory_descriptor,
            out_path.name,
            out_path,
        )
        _atomic_write_private_text(
            directory_descriptor,
            out_path.name,
            out_path,
            serialized,
        )
    finally:
        os.close(directory_descriptor)
    report["report_sha256"] = _sha256_file(out_path)
    return report


def _gate_report(context: CandidatePreflightContext, validation: dict[str, Any], *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    report = {
        "ok": bool(validation.get("ok")),
        "error_code": validation.get("error_code"),
        "checks": validation.get("checks", []),
        "candidate_id": context.candidate_id,
        "image_sha256": getattr(context, "expected_image_sha256", None),
        "caption_sha256": getattr(context, "expected_caption_sha256", None),
        "candidate_store_sha256": validation.get("candidate_store_sha256"),
        "published": False,
        "submission_invoked": False,
    }
    if extra:
        report.update(extra)
    return _write_report(context, report)


def _latest_preview_bounds(hierarchy_xml: str) -> list[int] | None:
    """Return the largest valid ImageView preview from trusted UI evidence.

    ``post_detector._parse_hierarchy_nodes`` deliberately drops the ``class``
    attribute, so visual selectors must parse the hierarchy here. Only a
    genuine Android ``hierarchy`` root is trusted; malformed XML and unrelated
    roots fail closed.
    """
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return None
    try:
        root = ElementTree.fromstring(hierarchy_xml)
    except ElementTree.ParseError:
        return None
    if root.tag != "hierarchy":
        return None
    best = None
    for element in root.iter("node"):
        if "ImageView" not in str(element.get("class") or ""):
            continue
        match = _BOUNDS_RE.search(element.get("bounds", ""))
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        width, height = right - left, bottom - top
        if width >= 500 and height >= 500:
            area = width * height
            if best is None or area > best[0]:
                best = (area, [left, top, right, bottom])
    return best[1] if best else None


def run_preflight(context: CandidatePreflightContext, *, deps: dict[str, Any] | None = None, policy=None) -> dict[str, Any]:
    # Reject an unsafe destination before validation, guards, or device work.
    validate_report_destination(context)
    deps = {**_default_deps(), **(deps or {})}
    policy = policy or ap.load_policy()
    now_fn = deps.get("now") or time.time
    validation = validate_preflight_context(context, policy=policy, now=now_fn)
    if not validation.get("ok"):
        return _gate_report(context, validation)

    # Pre-device guard
    guard = deps.get("assert_publish_action_allowed") or dry_run_guard.assert_publish_action_allowed
    guard(action="live_caption_preflight")

    # Foreground/composer state check
    fg = deps["foreground_activity"]()
    if not deps["is_composer_edit_active"](fg):
        return _gate_report(context, {"ok": False, "error_code": AMBIGUOUS_COMPOSER_STATE, "checks": [_check(False, "composer_active", fg, error_code=AMBIGUOUS_COMPOSER_STATE)]})

    # 1. verify MBS foreground/composer activity done above
    evidence: dict[str, Any] = {"sequence": ["VALIDATED", "COMPOSER_ACTIVE"], "identity_checks": [], "device_calls": []}
    report_base = {
        "candidate_id": context.candidate_id,
        "image_sha256": context.expected_image_sha256,
        "caption_sha256": context.expected_caption_sha256,
        "destinations": list(context.destinations),
        "expected_fingerprint": context.expected_fingerprint,
        "candidate_store_sha256": validation.get("candidate_store_sha256"),
        "published": False,
        "submission_invoked": False,
    }

    # 2. identity verification with fresh evidence only
    ident = context.identity_evidence
    hierarchy_xml = ident.get("hierarchy_xml")
    shot = str(ident.get("screenshot"))
    words = deps["get_ocr_words"](shot)
    id_res = deps["verify_publish_identity"](words, hierarchy_xml=hierarchy_xml, screen="composer")
    evidence["device_calls"].append("verify_publish_identity:composer")
    evidence["identity_checks"].append({"screen": "composer", "result": id_res})
    if not id_res.get("verified") or id_res.get("fingerprint") != context.expected_fingerprint:
        return _write_report(context, {**report_base, "ok": False, "error_code": IDENTITY_FINGERPRINT_MISMATCH, "evidence": evidence, "checks": validation.get("checks", [])})

    # 3. attach exact image
    record = validation["record"]
    attach_res = deps["attach_image_with_autox"](
        record,
        str(context.image_path),
        identity_verifier=lambda screenshot, screen: deps["verify_publish_identity"](deps["get_ocr_words"](str(screenshot)), hierarchy_xml=deps["capture_ui_hierarchy"](), screen=screen),
        expected_candidate_id=context.candidate_id,
        expected_fingerprint=context.expected_fingerprint,
    )
    evidence["device_calls"].append("attach_image_with_autox")
    evidence["attachment"] = attach_res
    if not attach_res.get("ok") or attach_res.get("status") != "IMAGE_ATTACHMENT_VERIFIED":
        return _write_report(context, {**report_base, "ok": False, "error_code": PREVIEW_NOT_VERIFIED, "evidence": evidence, "checks": validation.get("checks", [])})

    # 4. independently verify actual image preview
    post_attach_shot = str(deps["capture_screenshot"]())
    post_attach_xml = deps["capture_ui_hierarchy"]()
    bounds = _latest_preview_bounds(post_attach_xml)
    preview_req = {"screenshot": post_attach_shot, "screenshot_sha256": _sha256_file(Path(post_attach_shot)), "captured_at": float(now_fn()), "preview": {"id": "live-preview", "bounds": bounds} if bounds else None}
    preview_match = deps["match_preview"](preview_req, str(context.image_path), context.expected_image_sha256)
    evidence["device_calls"].append("match_preview:pre_caption")
    evidence["preview_pre_caption"] = {"match": preview_match, "bounds": bounds, "screenshot": post_attach_shot}
    best_score = float(((preview_match.get("best") or {}).get("score")) or 0.0)
    if preview_match.get("status") != "PREVIEW_VERIFIED" or best_score < avi.MATCH_THRESHOLD:
        return _write_report(context, {**report_base, "ok": False, "error_code": PREVIEW_NOT_VERIFIED, "evidence": evidence, "checks": validation.get("checks", [])})

    # 5. enter exact caption
    caption_text = Path(context.caption_path).read_text(encoding="utf-8")
    entry_res = deps["enter_caption_in_composer"](caption_text)
    evidence["device_calls"].append("enter_caption_in_composer")
    evidence["caption_entry"] = entry_res
    if not entry_res.get("success"):
        return _write_report(context, {**report_base, "ok": False, "error_code": CAPTION_NOT_EXACT, "evidence": evidence, "checks": validation.get("checks", [])})

    # 6. verify displayed caption
    post_caption_xml = deps["capture_ui_hierarchy"]()
    post_caption_shot = str(deps["capture_screenshot"]())
    post_words = deps["get_ocr_words"](post_caption_shot)
    displayed = deps["verify_displayed_caption"](caption_text, post_caption_xml, words=post_words)
    evidence["device_calls"].append("verify_displayed_caption")
    evidence["displayed_caption"] = displayed
    if displayed.get("status") != "CAPTION_EXACT_MATCH" or not displayed.get("verified"):
        return _write_report(context, {**report_base, "ok": False, "error_code": CAPTION_NOT_EXACT, "evidence": evidence, "checks": validation.get("checks", [])})

    # 7. verify caption+image together after entry with fresh hierarchy/screenshot
    post_id = deps["verify_publish_identity"](post_words, hierarchy_xml=post_caption_xml, screen="composer", baseline=id_res.get("fingerprint"))
    evidence["identity_checks"].append({"screen": "composer_post_caption", "result": post_id})
    post_bounds = _latest_preview_bounds(post_caption_xml)
    post_preview = deps["match_preview"]({"screenshot": post_caption_shot, "screenshot_sha256": _sha256_file(Path(post_caption_shot)), "captured_at": float(now_fn()), "preview": {"id": "live-preview-post", "bounds": post_bounds} if post_bounds else None}, str(context.image_path), context.expected_image_sha256)
    evidence["preview_post_caption"] = {"match": post_preview, "bounds": post_bounds, "screenshot": post_caption_shot}
    post_score = float(((post_preview.get("best") or {}).get("score")) or 0.0)
    if not post_id.get("verified") or post_id.get("fingerprint") != context.expected_fingerprint or post_preview.get("status") != "PREVIEW_VERIFIED" or post_score < avi.MATCH_THRESHOLD:
        code = IDENTITY_FINGERPRINT_MISMATCH if not post_id.get("verified") or post_id.get("fingerprint") != context.expected_fingerprint else PREVIEW_NOT_VERIFIED
        return _write_report(context, {**report_base, "ok": False, "error_code": code, "evidence": evidence, "checks": validation.get("checks", [])})

    # 8. quality gates
    quality_fn = _resolve_quality_check(deps)
    quality = quality_fn(caption_text, strategy=None, verified_facts=None)
    evidence["quality"] = quality
    quality_ok = bool(quality.get("ok")) if isinstance(quality, dict) else False
    if not quality_ok:
        return _write_report(context, {**report_base, "ok": False, "error_code": QUALITY_GATE_FAILED, "evidence": evidence, "checks": validation.get("checks", [])})

    # 9/10. durable report and stop before submission
    hashtags = displayed.get("hashtag_tokens") or [t for t in caption_text.split() if t.startswith("#")]
    report = {
        **report_base,
        "ok": True,
        "error_code": None,
        "checks": validation.get("checks", []),
        "evidence": evidence,
        "caption_exact_match": True,
        "preview_verified": True,
        "quality_passed": True,
        "caption_paragraph_count": displayed.get("paragraph_count"),
        "caption_paragraph_break_count": displayed.get("paragraph_break_count"),
        "hashtags": hashtags,
        "published": False,
        "submission_invoked": False,
        "stopped_before_submission": True,
    }
    return _write_report(context, report)
