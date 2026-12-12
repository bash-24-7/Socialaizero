# SocialAI Zero — MBS Gallery Thumbnail Identification and Safe Staging Report

**Date:** 2026-11-26
**Classification:** `MBS_IMAGE_PICKER_OPENED_TERMUX_ACCESS_UNVERIFIED`

## 1. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).
- New files (additive): `mbs_media_picker.py` (extended), `tests/test_mbs_media_picker.py` (extended).

## 2. Design: thumbnail identity (no filenames in MBS)

The MBS custom picker does not expose filenames. Identity is established by:
- MediaStore metadata (filename, dimensions, sha256) for the expected image.
- Visual thumbnail comparison (image hash/dimensions) against the expected identity.
- Newest-image ordering verified via MediaStore `date_added`/`_id` ordering.
- Reject ambiguous, missing, duplicate, or visually unverified matches (fail closed).
- Never select a neighboring image as a fallback.

## 3. One-image-at-a-time staging policy

- `staging_allowed(existing_records)` / `reconcile_staging(existing_records)`: new image can be staged only if no unprocessed staged image remains.
- `unprocessed_staged_images(records)`: returns records not reconciled/published/cleaned_up.
- Does not delete, move, or overwrite existing images.
- Preserves records for failed/interrupted/uncertain operations.

## 4. Post-publication cleanup (separate operation)

- `cleanup_published_image(private_path, shared_path, publication_confirmed, publication_uncertain)`: allowed only when `publication_confirmed=True` and `publication_uncertain=False`.
- Preserves the private canonical original (never touches it; `shared_equals_private` → reject).
- Verifies the shared copy is removed (`verify_cleanup`).
- Never cleans up after failed/rejected/uncertain publication.
- Never auto-retries cleanup.

## 5. TDD results

- `tests/test_mbs_media_picker.py`: 29 tests OK (19 original + 10 new).
- New tests: staging policy (4), cleanup (6) — all passing.
- Full suite: 1135 tests OK (was 1115? +20 new). `compileall` + `git diff --check` OK.

## 6. Live MBS verification

- MBS composer opened, "Add photo or video" button verified at [41,1135][1039,1260].
- Tapped (540,1197) once → "Select media" picker opened.
- Source dropdown tapped → showed Gallery, Camera, Videos, Download (and "DiAtiiran" OCR artifact).
- Scrolled UP → revealed ScreenRecords, SocialAl-Zero, To-do list, Telegram.
- Tapped "SocialAl-Zero" → album opened (source shows "SocialAl-Zero v").
- Pixel variance confirmed thumbnails present (variance 7867 in y=1200-1600 band).
- **Exact fixture identity NOT established** — fixture not in MediaStore (not indexed); no filename labels in picker; OCR can't read thumbnails.
- Back key dismissed picker; same composer restored (no draft).

## 7. Confirmations

- No image selected, no "Done" tap, no Next/Publish.
- No API requests, drafts, publications, or scheduler activity.
- No permission grants, file moves, or settings changes.
- `git diff --check` OK; HEAD unchanged.

## 8. Next recommended milestone

1. Use the MediaStore API (`ContentResolver.insert`) via a minimal Android component to index the fixture.
2. After indexing, verify the fixture appears in MediaStore (`content query`).
3. Re-open the MBS picker, scroll to SocialAI-Zero, and verify the fixture appears as a thumbnail.
4. Do not select any image, do not tap Next, do not save drafts.