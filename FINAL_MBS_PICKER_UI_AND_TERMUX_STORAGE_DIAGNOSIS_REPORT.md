# SocialAI Zero — MBS Picker UI and Termux Storage Diagnosis Report

**Date:** 2026-11-26
**Classification:** `PICKER_IDENTIFIED_STORAGE_ROUTE_UNVERIFIED`

## 1. Exact picker screenshot paths

- `/data/data/com.termux/files/usr/tmp/opencode/alt_routes_evidence/mbs_picker.png` (747,114 bytes, 1080×2400) — first tap, Gallery source, thumbnails visible (high pixel variance in y=1200-2000).
- `/data/data/com.termux/files/usr/tmp/opencode/alt_routes_evidence/picker_gallery.png` (742,923 bytes) — Gallery source, no thumbnails visible (low variance in y=1200-2000 after source switch).
- `/data/data/com.termux/files/usr/tmp/opencode/alt_routes_evidence/picker_pictures.png` (742,849 bytes) — "Pictures" source, empty (variance 259 in y=1200-1600, 11.7 in y=1600-2000).
- `/data/data/com.termux/files/usr/tmp/opencode/mbs_recovery_evidence/s3.png` (757,098 bytes) — post-tap modal (uiautomator failed).

## 2. Visual findings (OCR + pixel analysis)

OCR of `mbs_picker.png` (psm 4):
```
< Select media
Add a photo or video
Choose a photo or video to add to your post. You can zoom
and crop selected media before publishing.
Gallery v
```

Pixel variance analysis:
- `mbs_picker.png` (Gallery source): bands y=1200-2000 have variance 11973-13167 (high) → **thumbnails are visible** (likely recent media grid).
- `picker_pictures.png` (Pictures source): bands y=1200-2000 have variance 259/11.7 (low) → **empty, no thumbnails**.

So the Gallery source shows thumbnails; the Pictures source shows nothing. The "Gallery v" dropdown offers: Gallery, Camera, Videos, Download (and possibly another source).

## 3. Picker identity

- **MBS custom media picker** ("Select media"), source = "Gallery" (dropdown). Source list: Gallery, Camera, Videos, Download.
- Not the Android system photo picker.
- Not a permission dialog.

## 4. UI hierarchy timeout diagnosis

- `uiautomator dump` returns "ERROR: could not get idle state." for ~40s after tapping "Add photo or video".
- Root cause (best-supported): the "Select media" modal is a non-standard surface (likely a WebView or animated modal) that uiautomator cannot idle-dump.
- `dumpsys window` returned no output (permission restricted via rish).
- Back key (KEYCODE_BACK) dismissed the modal and returned to the same MBS composer (verified: same composer hierarchy re-captured, 53 nodes, "Add photo or video" still at [41,1135][1039,1260]).

## 5. Android storage architecture

| Location | Path | Accessible by MBS? |
|---|---|---|
| Termux app-private | `/data/data/com.termux/files/home/SocialAI-Zero/output/` | No (app-private) |
| Termux external storage | `/storage/emulated/0/Android/data/com.termux/files/` (`~/storage/external-0`) | No (app-private to Termux) |
| Shared storage (gallery) | `/storage/emulated/0/Pictures/`, `/storage/emulated/0/DCIM/` (`~/storage/pictures`, `~/storage/dcim`) | Likely yes (MediaStore) |
| MBS app-private | `/storage/emulated/0/Android/data/com.facebook.pages.app/` | MBS only |

- Project outputs currently go to `output/screenshots/`, `output/images/` (Termux app-private) and `/sdcard/socialai_zero_capture.png` (shared `/sdcard`).
- `image_evidence.crop_to_bounds` saves to `output/x_image_evidence/` (Termux app-private) by default.
- `android_control.capture_screen` writes to `/sdcard/socialai_zero_capture.png` (shared storage, world-readable via sdcard).

## 6. MediaStore evidence

Queried `content://media/external/images/media` via rish (read-only). Results:

- **Row 9:** `_display_name=socialai_1794335553.jpeg`, `_data=/storage/emulated/0/Pictures/SocialAI-Zero/socialai_1794335553.jpeg`, `bucket_display_name=SocialAI-Zero`, `relative_path=Pictures/SocialAI-Zero/`, `owner_package_name=NULL`. → The SocialAI-Zero folder IS indexed by MediaStore.
- **Row 10:** `socialai_test.png` in `/` (root), 1080×2400.
- **Row 11:** `socialai_zero_capture.png` in `/` (root), 0 bytes (empty).
- **The test fixture `socialai_test_fixture_20261126.png` is NOT in MediaStore** (no row found after 30s wait). The file exists on disk (`/storage/emulated/0/Pictures/SocialAI-Zero/socialai_test_fixture_20261126.png`, 4408 bytes, mtime 2026-11-26 00:28) but has not been indexed by MediaStore.

**Key finding:** MediaStore indexes files written via the MediaStore API, not via direct file writes. Files written directly to `/sdcard` may not be indexed until a media scan runs. The orphan image `socialai_1794335553.jpeg` IS indexed (possibly created via a different route or a scan ran). The new fixture is not indexed, so MBS's Gallery picker (which browses MediaStore) cannot see it.

## 7. Broadcast route investigation

- Command: `am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "file:///storage/emulated/0/Pictures/SocialAI-Zero/socialai_test_fixture_20261126.png"`
- Result: `Broadcasting: Intent { act=android.intent.action.MEDIA_SCANNER_SCAN_FILE dat=file:///... flg=0x400000 }` → `Broadcast completed: result=0`
- Before broadcast: no MediaStore record for the fixture.
- After broadcast (poll 1, 5s): no record.
- After broadcast (poll 2, 15s): no record.
- **Conclusion: broadcast completed successfully (result=0) but did NOT index the file.** The deprecated `ACTION_MEDIA_SCANNER_SCAN_FILE` action is ignored on Android 13 (API 33) — it was deprecated in API 29 and the system no longer processes it.

## 8. MBS Download source inspection

- Opened the "Gallery v" dropdown (tapped at 102,1266). Source list: **Gallery, Camera, Videos, Download** (and possibly "DiAtiiran" — OCR artifact, low confidence 0.0).
- Tapped "Download" (at 175,1760) → source changed to "Download v".
- "Download" source shows **no files** (OCR: only "Select media", "Add a photo or video", "Choose a photo or video...", "Download v"). The Download folder has files (NeuralBridge-debug-APK, etc.) but the picker shows none — likely filtered by MIME type (images only) and the Download folder has no images.
- Switched back to "Gallery" source (tapped at 148,1386) → still shows no thumbnails (initial state, no media loaded).
- The "Gallery" source shows thumbnails in its initial state (high pixel variance in y=1200-2000 band in `mbs_picker.png`), but the fixture is not among them (not indexed by MediaStore).

## 9. Viable future image-access route (evidence-based)

- **Broadcast route: FAILED** — `ACTION_MEDIA_SCANNER_SCAN_FILE` is deprecated and ignored on Android 13. No indexing occurs.
- **termux-media-scan route: FAILED** — exits 0 but does not index (or hangs indefinitely).
- **MBS Gallery source: PARTIALLY VERIFIED** — shows thumbnails (recent media) but the fixture is not indexed, so it cannot appear.
- **MBS Download source: EMPTY** — no images in the Download folder; picker shows nothing.
- **Viable route:** Use the MediaStore API (`ContentResolver.insert`) via a minimal Android component, or trigger a media scan via a supported mechanism. This requires an Android app context — not available from Termux shell.
- **Alternative:** Save the generated image to `/storage/emulated/0/Download/` (shared, no MediaStore needed if MBS's Download source browses the file system directly) — but the Download source showed no files, suggesting it also uses MediaStore.

## 10. Remaining uncertainty

- Whether MBS's "Gallery" source browses MediaStore or a different media collection.
- Whether the fixture would appear if MediaStore indexing succeeded (untested — indexing is blocked).
- Whether a document-picker source exists in MBS's dropdown (only 4 sources observed: Gallery, Camera, Videos, Download).
- Whether the "Download" source is empty because there are no images in Download, or because it uses a different filter.

## 11. Git state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`
- `git diff --check` OK
- Status: additive only (new report file).

## 12. Confirmations

- No API requests, image generation, drafts, publications, or scheduler activity.
- No permission grants, file moves, or settings changes.
- No image selected, no "Done" tap, no Next/Publish.
- The test fixture remains in shared storage (not deleted).

## 13. Next recommended milestone

1. Implement a minimal Android component (or use Shizuku to call `ContentResolver.insert` via a Java helper) to index the fixture via the MediaStore API.
2. After indexing, verify the fixture appears in MediaStore (`content query`).
3. Re-open the MBS picker and verify the fixture appears in the Gallery.
4. If the picker still doesn't show it, try the "Download" source with an image saved to `/storage/emulated/0/Download/`.
5. Do not select any image, do not tap Next, do not save drafts.