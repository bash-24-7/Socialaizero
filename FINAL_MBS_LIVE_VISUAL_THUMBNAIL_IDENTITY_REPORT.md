# SocialAI Zero — Live MBS Visual Thumbnail Identity Verification Report

**Date:** 2026-11-26
**Classification:** `MBS_FIXTURE_VISIBLE_IDENTITY_UNVERIFIED`

## 1. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).

## 2. Content identity verification (read-back via MediaStore)

Target fixture: `/storage/emulated/0/Pictures/SocialAI-Zero/socialai_test_fixture_20261126.png`

- Expected (file): `8092c8ca8acb962bfc80311cf96263feee933e779d7f729484c2a7e106d915c8` (640×480, PNG, 4408 bytes).
- MediaStore read-back via `content read --uri content://media/external/images/media/1000000208 | sha256sum`: `8092c8ca8acb962bfc80311cf96263feee933e779d7f729484c2a7e106d915c8`.
- **Hashes match exactly.** MediaStore content URI reads back identical bytes.
- Metadata verified: `_display_name=socialai_test_fixture_20261126.png`, `mime_type=image/png`, `width=640, height=480`, `_size=4408`, `relative_path=Pictures/SocialAI-Zero/`, `is_pending=0`.

## 3. Both album images — exact metadata

| Property | Image A (orphan) | Image B (fixture) |
|---|---|---|
| MediaStore ID | 1000000149 | 1000000208 |
| Content URI | `content://media/external/images/media/1000000149` | `content://media/external/images/media/1000000208` |
| Filename | `socialai_1794335553.jpeg` | `socialai_test_fixture_20261126.png` |
| MIME | image/jpeg | image/png |
| Dimensions | 3360×2496 | 640×480 |
| Size | 2,384,116 bytes | 4,408 bytes |
| SHA-256 | `d6e43ff4513b083729fa3121c9207ffe656f9ad790608fb360a16a45f9767fe6` | `8092c8ca8acb962bfc80311cf96263feee933e779d7f729484c2a7e106d915c8` |
| relative_path | `Pictures/SocialAI-Zero/` | `Pictures/SocialAI-Zero/` |
| Visual description | Large photo (3360×2496, ~1.4:1 aspect ratio, JPEG) — likely a real photograph | Small blue-ish image (640×480, 4:3, PNG) with white text "SocialAI Zero test fixture" / "Do not publish" |

The two images are visually distinguishable: different dimensions (3360×2496 vs 640×480), different formats (JPEG vs PNG), vastly different file sizes (2.4MB vs 4.4KB).

## 4. Live MBS thumbnail comparison

- MBS composer opened, "Add photo or video" tapped (540,1197) → "Select media" picker opened.
- Dropdown opened (tapped 102,1266) → scrolled UP → "SocialAl-Zero" album found → tapped (208,1697) → album opened.
- Pixel variance analysis of `picker_album_wait.png`: high variance (7867) in y=1200-1600 band → **thumbnails present** (at least 2 distinct images).
- OCR could not read thumbnail labels (thumbnails have no text).
- **Visual identification of the fixture among thumbnails: UNVERIFIED.** The screenshot shows thumbnails but without image viewing capability, the exact fixture cannot be visually confirmed. The fixture's MediaStore record exists with correct metadata (SHA-256 verified via content URI read-back), and the album shows thumbnails, but the one-to-one mapping between MediaStore record and visible thumbnail could not be established.

## 5. Identity decision

- Image A (orphan jpeg): `VISUAL_IDENTITY_UNCERTAIN` — present in MediaStore and likely among thumbnails, but not visually confirmed.
- Image B (fixture png): `VISUAL_IDENTITY_UNCERTAIN` — present in MediaStore (SHA-256 verified) and album shows thumbnails, but exact visual match not established.

## 6. Visual identity verification interface (implemented)

- Added `verify_visual_identity(expected_sha256, expected_dimensions, picker_thumbnails, screenshot_path, stale)` to `mbs_media_picker.py`.
- Returns `VISUAL_IDENTITY_CONFIRMED` / `VISUAL_IDENTITY_UNCERTAIN` / `NOT_VISIBLE_IN_MBS`.
- Rejects ambiguous matches, missing reference, stale screenshot, low-confidence.
- 8 new tests (all GREEN), total 37 in `test_mbs_media_picker.py`.

## 7. Focused and regression test results

- `tests/test_mbs_media_picker.py`: 37 tests OK (19 original + 10 staging/cleanup + 8 visual identity).
- Full suite: **1161 tests OK**.
- `python -m compileall` exit 0; `git diff --check` exit 0.

## 8. Live-device versus mocked verification

- **Live (real device):** SHA-256 read-back via `content read` (MediaStore content URI) → hash match confirmed. MediaStore metadata verified. MBS Gallery shows thumbnails (pixel variance). Exact fixture visual identification NOT confirmed (no image viewing capability).
- **Mocked (unit tests):** 37 tests in `test_mbs_media_picker.py` (identity matching, ambiguity rejection, staging, cleanup, visual identity). All mocked — no device or API calls.

## 9. Remaining limitations

- Cannot visually identify the fixture among thumbnails (no image viewing capability; OCR cannot read thumbnails).
- The orphan image and fixture have different dimensions (3360×2496 vs 640×480) — should be distinguishable by aspect ratio, but thumbnail scaling may obscure this.
- MediaStore indexing via `content insert` works, but `termux-media-scan` and broadcast do not.

## 10. Next recommended milestone

1. Use a visually distinctive fixture (e.g., a solid-color image with a unique aspect ratio or barcode-like pattern) so it can be identified in the MBS Gallery.
2. Capture the MBS Gallery screenshot and compare thumbnail regions against the expected fixture using pixel-level analysis (aspect ratio, color histogram).
3. If visual identification succeeds, document the exact thumbnail position and verify it matches the MediaStore record.
4. Do not select any image, do not tap Next, do not save drafts.