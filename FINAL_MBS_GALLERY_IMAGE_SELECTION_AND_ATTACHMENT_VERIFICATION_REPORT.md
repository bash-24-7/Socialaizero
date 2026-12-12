# SocialAI Zero — MBS Gallery Image Selection and Attachment Verification Report

**Date:** 2026-11-26
**Classification:** `MBS_GALLERY_IDENTITY_UNVERIFIED`

## 1. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).
- New files (additive): `mbs_media_picker.py`, `tests/test_mbs_media_picker.py`.

## 2. Implementation summary

New module `mbs_media_picker.py` provides deterministic image identity verification:
- `verify_shared_image(path, expected_sha256, expected_dimensions)` — validates a shared image file (PIL + hash/dim check).
- `identify_picker_image(picker_labels, expected_filename, ...)` — exact filename match, rejects ambiguous (0 or >1).
- `identify_by_thumbnail(picker_thumbnails, expected_sha256, expected_dimensions)` — hash/dim match.
- `build_selection_plan(...)` — deterministic plan returning status + target; rejects wrong source, no identity, empty gallery.
- `verify_attachment_in_composer(composer_text, ...)` — requires exact filename or sha256 match (generic "attached" alone insufficient).
- `status_for_failure(reason)` — maps to status constants.
- Status constants: PICKER_OPEN_FAILED, GALLERY_SOURCE_UNVERIFIED, IMAGE_IDENTITY_UNVERIFIED, IMAGE_SELECTION_FAILED, IMAGE_SELECTION_VERIFIED, IMAGE_ATTACHMENT_VERIFIED, MBS_ATTACHMENT_BLOCKED.

## 3. TDD evidence

- New: `tests/test_mbs_media_picker.py` — 19 tests covering exact match, ambiguity rejection, wrong filename, wrong source, empty gallery, attachment verification, sha256/dim validation, status mapping.
- RED (before impl): ImportError. GREEN: 19 OK.
- Full suite: **1135 tests OK** (+19 new). `compileall` + `git diff --check` exit 0.

## 4. Live device verification (Redmi Note 9S)

- Device: Redmi Note 9S, SDK 33, MBS `com.facebook.pages.app`.
- Composer opened (tap "Create post" at 566,848).
- "Add photo or video" button verified at [41,1135][1039,1260] (center 540,1197).
- Single tap at (540,1197) opened the "Select media" picker (OCR: "Select media", "Add a photo or video", "Choose a photo or video to add to your post...", "Gallery v").
- **Picker did NOT display thumbnails, album names, or the test fixture filename.** The picker remained in its initial state (source dropdown "Gallery v" not expanded).
- uiautomator dump failed ("could not get idle state") — picker UI not inspectable via XML.
- Back key dismissed the picker; same composer restored (no draft).
- **No image selected.** No "Done" tap. No Next/Publish.

## 5. Image identity verification

- Test fixture exists in shared storage: `/storage/emulated/0/Pictures/SocialAI-Zero/socialai_test_fixture_20261126.png` (640×480, sha256 `8092c8ca8acb962b`).
- The picker's source list and media contents could not be inspected (uiautomator failure + initial picker state showing no media).
- **Exact identity could NOT be established in the live picker.** The fixture's appearance in the MBS Gallery is unverified.

## 6. Confirmations

- No Gemini/Cloudflare API requests, image generation, candidates, approvals, drafts, publishing, or scheduler activity.
- No permission grants, file moves, or settings changes.
- No image selected, no "Done" tap, no Next/Publish.
- `git diff --check` OK; HEAD unchanged.

## 7. Remaining blockers

- uiautomator cannot dump the picker modal ("could not get idle state").
- The "Gallery v" dropdown's source list is unknown (may expose "Files"/"Documents" or only "Gallery").
- Whether the fixture appears as a thumbnail in MBS Gallery is unverified.
- Coordinate-correct tap on "Add photo or video" (540,1197) opens the picker but does not expose media thumbnails.

## 8. Next recommended milestone

1. Dismiss the keyboard (KEYCODE_BACK) and confirm clean composer.
2. Tap "Add photo or video" (540,1197) once.
3. Wait for the modal to settle, then retry uiautomator dump (or use `dumpsys window` to identify the picker activity).
4. If the picker opens and exposes a "Files"/"Documents" source, verify whether Termux shared storage (`/storage/emulated/0/Pictures/`) is browsable.
5. If only "Gallery" is available, save a test image to `/storage/emulated/0/Pictures/SocialAI-Zero/` and verify MBS can select it.
6. Do not select any image, do not tap Next, do not save drafts.