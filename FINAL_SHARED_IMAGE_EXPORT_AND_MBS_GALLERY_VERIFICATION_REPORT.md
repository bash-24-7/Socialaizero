# SocialAI Zero — Shared Image Export and MBS Gallery Verification Report

**Date:** 2026-11-26
**Classification:** `SHARED_EXPORT_VERIFIED_MBS_GALLERY_UNVERIFIED`

## 1. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged).
- `git diff --check` OK.
- New files (additive): `shared_image_export.py`, `tests/test_shared_image_export.py`.

## 2. Storage permissions and resolved paths

- Termux private output: `/data/data/com.termux/files/home/SocialAI-Zero/output/` (app-private, inaccessible to MBS).
- Shared storage (verified writable): `~/storage/pictures` → `/storage/emulated/0/Pictures` (`drwxrwx--- root everybody`; Termux user is in `everybody` group). Verified via `touch /storage/emulated/0/Pictures/.socialai_write_test` → WRITE_OK.
- Target shared dir: `/storage/emulated/0/Pictures/SocialAI-Zero/` (created, writable).
- MBS app-private: `/storage/emulated/0/Android/data/com.facebook.pages.app/` (MBS only).

## 3. Shared export implementation

- New module: `shared_image_export.py`.
  - `export_shared_image(source_path, identity=None, out_root=None)` → dict with `ok`, `private_path`, `shared_path`, `sha256`, `width`, `height`, `mime_type`, `error`.
  - Validates source via PIL before export; atomic-ish write (temp file + `os.replace`); re-validates the copy.
  - Unique filename: `socialai_{identity}_{timestamp}_{uuid}_{safe_base}.png`.
  - Never reports success unless destination exists and validates.
  - Handles missing source, invalid image, permission denial, write failure.
- Wired as a standalone, independently testable function; image generation (Cloudflare) unchanged.

## 4. TDD RED → GREEN

- New: `tests/test_shared_image_export.py` — 6 tests (successful export, unique filenames, invalid source rejected, missing source rejected, exported image validates, write failure handled).
- RED (before impl): ImportError. GREEN: 6 OK.
- Existing image-generation behavior preserved (no Cloudflare calls made).

## 5. Regression

- `python -m unittest discover -s tests -p "test_*.py" -q` → **Ran 1055 — OK** (1049 + 6 new).
- `python -m compileall -q shared_image_export.py` → OK.
- `git diff --check` → OK.

## 6. Test fixture

- Created via Termux (PIL): `/storage/emulated/0/Pictures/SocialAI-Zero/socialai_test_fixture_20261126.png` (640×480, 4408 bytes, sha256 `8092c8ca8acb962b`).
- Verified exists via rish: `ls -la /storage/emulated/0/Pictures/SocialAI-Zero/` → file present.
- Reopened and validated via PIL: OK.

## 7. MBS Gallery live verification

- MBS composer opened (tap "Create post" at 566,848).
- "Add photo or video" button verified at bounds [41,1135][1039,1260] (center 540,1197).
- Single tap at (540,1197) opened the **"Select media"** picker (MBS custom, "Gallery v" dropdown). Screenshot saved: `/data/data/com.termux/files/usr/tmp/opencode/mbs_shared_evidence/picker_screen.png` (751KB).
- **OCR of the picker screen** shows only: "Select media", "Add a photo or video", "Choose a photo or video to add to your post. You can zoom and crop selected media before publishing.", "Gallery v". **No thumbnails, album names, or the test fixture filename appeared.**
- The picker is in its initial state (source dropdown not expanded); the "Gallery v" dropdown was not tapped (safety: no guessing alternative sources).
- `uiautomator dump` failed ("could not get idle state") — picker UI not inspectable via XML.
- Back key (KEYCODE_BACK) dismissed the picker; same composer restored (no draft).

## 8. Termux-to-MBS image access

- **Unverified.** The fixture exists in shared storage (`/storage/emulated/0/Pictures/SocialAI-Zero/`), which MediaStore should index. The MBS "Gallery" source *should* surface it, but the picker's source list and media thumbnails could not be inspected (uiautomator failure + initial picker state showing no media).
- No evidence that MBS can access Termux-generated files. No image was selected.

## 9. Confirmations

- No Gemini/Cloudflare API requests, image generation, candidates, drafts, publishing, or scheduler activity.
- No permission grants, file moves, or settings changes (read-only + one tap on "Add photo or video" + Back).
- The test fixture remains in shared storage (not deleted).

## 10. Remaining blockers

- MBS picker UI cannot be inspected via XML (uiautomator "could not get idle state" on the modal).
- The "Gallery v" dropdown's source list (whether it exposes "Files"/"Documents" or only "Gallery") is unknown.
- Whether the fixture appears as a thumbnail in the MBS Gallery is unverified.

## 11. Next recommended milestone

1. Dismiss the keyboard (KEYCODE_BACK) and confirm clean composer.
2. Tap "Add photo or video" (540,1197) once.
3. Wait for the modal to settle, then retry uiautomator dump (or use `dumpsys window` to identify the picker activity).
4. If the picker opens and exposes a "Files"/"Documents" source, verify whether Termux shared storage (`/storage/emulated/0/Pictures/`) is browsable.
5. If only "Gallery" is available, save a test image to `/storage/emulated/0/Pictures/SocialAI-Zero/` (user-authorized) and verify MBS can select it.
6. Do not select any image, do not tap Next, do not save drafts.