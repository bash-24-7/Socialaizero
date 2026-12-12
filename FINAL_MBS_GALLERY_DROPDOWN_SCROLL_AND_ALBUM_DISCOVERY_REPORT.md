# SocialAI Zero — MBS Gallery Dropdown Scrolling and Album Discovery Report

**Date:** 2026-11-26
**Classification:** `SOCIALAI_ZERO_ALBUM_OPENED_IMAGES_VISIBLE`

## 1. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).
- Status: additive only (new report file).

## 2. Live-device interaction

- Device: Redmi Note 9S, Android 13 / SDK 33.
- MBS launched, composer opened (tap "Create post" at 566,848).
- "Add photo or video" verified at [41,1135][1039,1260] (center 540,1197).
- Tapped (540,1197) once → "Select media" picker opened.
- Tapped "Gallery v" dropdown at (102,1266) → source list revealed: **Gallery, Camera, Videos, Download** (and "DiAtiiran" — OCR artifact, low confidence 0.0).
- **Scrolled UP** (swipe 200,1700→200,1300) inside the dropdown → new entries revealed: **ScreenRecords, SocialAl-Zero, To-do list, Telegram**.
- Scrolled UP again → same entries (list end reached). The "SocialAI-Zero" entry was NOT in the initially visible list — it was below the fold.
- Tapped "SocialAl-Zero" at (208,1697) → source changed to "SocialAl-Zero v" (dropdown closed, album opened).
- Waited 10s for media to load.

## 3. Album discovery

- **"SocialAI-Zero" album found** via upward scroll (was NOT in the initially visible entries).
- The album opened successfully (source shows "SocialAl-Zero v").
- **Images are visible** in the album: pixel variance analysis of `picker_album_wait.png` shows high variance (7867) in band y=1200-1600, indicating thumbnails are present.

## 4. Why previous inspection missed the folder

The previous report (`FINAL_MBS_GALLERY_IMAGE_SELECTION_AND_ATTACHMENT_VERIFICATION_REPORT.md`) relied on OCR, which cannot detect image thumbnails. Additionally, the dropdown's initial visible entries (Gallery, Camera, Videos, Download) did NOT include SocialAI-Zero — it was below the fold and required scrolling UP to reveal. The previous inspection only checked the initially visible entries and relied on OCR (which can't detect thumbnails).

## 5. Fixture identification

- The test fixture `socialai_test_fixture_20261126.png` (640×480, sha256 `8092c8ca8acb962b`) is **NOT in MediaStore** (confirmed via `content query`: no row for the fixture).
- The orphan image `socialai_1794335553.jpeg` IS in MediaStore (Row 9, `Pictures/SocialAI-Zero/`).
- The Gallery album shows thumbnails, but the exact fixture cannot be identified (no filename labels in picker; OCR only reads text, not images).
- The fixture is likely NOT among the visible thumbnails (not indexed by MediaStore).

## 6. Safety verification

- No image selected, no "Done" tap, no Next/Publish.
- Back key dismissed the picker; same composer restored (53 nodes, "Add photo or video" at [41,1135][1039,1260], "Next" at [495,2234][586,2287]).
- No draft created.

## 7. Evidence paths

- `mbs_dropdown_evidence/picker_initial.png` — initial picker.
- `mbs_dropdown_evidence/picker_dropdown.png` — dropdown open (Gallery/Camera/Videos/Download).
- `mbs_dropdown_evidence/picker_scroll1.png` — after first UP scroll (SocialAI-Zero visible).
- `mbs_dropdown_evidence/picker_scroll2.png` — after second UP scroll (same entries, list end).
- `mbs_dropdown_evidence/picker_album.png` — SocialAI-Zero album opened.
- `mbs_dropdown_evidence/picker_album_wait.png` — after 10s wait (thumbnails visible, variance 7867).
- `mbs_dropdown_evidence/h_final.xml` — post-back composer hierarchy.

## 8. Remaining blockers

- The exact fixture cannot be identified in the Gallery (not indexed by MediaStore; no filename labels in picker).
- MediaStore indexing is blocked (`termux-media-scan` exits 0 but doesn't index; broadcast ignored on Android 13).
- The "Download" source shows no images (filtered by MIME type).

## 9. Confirmations

- No API requests, image generation, drafts, publications, or scheduler activity.
- No permission grants, file moves, or settings changes.
- `git diff --check` OK; HEAD unchanged.

## 10. Next recommended milestone

1. Use the MediaStore API (`ContentResolver.insert`) via a minimal Android component to index the fixture.
2. After indexing, verify the fixture appears in MediaStore (`content query`).
3. Re-open the MBS picker, scroll to SocialAI-Zero, and verify the fixture appears as a thumbnail.
4. Do not select any image, do not tap Next, do not save drafts.