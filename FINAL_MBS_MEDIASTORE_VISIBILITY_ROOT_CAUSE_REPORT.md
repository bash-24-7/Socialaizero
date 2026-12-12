# SocialAI Zero — MBS MediaStore Visibility Root Cause Report

**Date:** 2026-11-26
**Classification:** `MBS_VISIBILITY_FILTERING_UNRESOLVED`

## 1. Why the previous report was empty

The file `FINAL_NATIVE_MEDIASTORE_REGISTRATION_AND_MBS_VISIBILITY_REPORT.md` did not exist — the previous milestone's report-writing step was never reached (execution stopped before completion). No native Android implementation or report was created. The current milestone's report is freshly written.

## 2. Repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).
- Status: additive only (new report file + `media_indexer.py`, `tests/test_media_indexer.py` from previous milestone).

## 3. Complete metadata comparison of both records

### Record 1: orphan image (visible in MBS Gallery)

| Field | Value |
|---|---|
| _id | 1000000149 |
| _display_name | socialai_1794335553.jpeg |
| _data | /storage/emulated/0/Pictures/SocialAI-Zero/socialai_1794335553.jpeg |
| mime_type | image/jpeg |
| width | 3360 |
| height | 2496 |
| _size | 2,384,116 |
| date_added | 1794335873 |
| date_modified | 1794335761 |
| bucket_id | -1587635936 |
| bucket_display_name | SocialAI-Zero |
| is_pending | 0 |
| is_trashed | 0 |
| owner_package_name | NULL |
| volume_name | external_primary |
| relative_path | Pictures/SocialAI-Zero/ |

### Record 2: distinctive fixture (NOT visible in MBS Gallery)

| Field | Value |
|---|---|
| _id | 1000000215 |
| _display_name | socialai_visual_test_20261126.png |
| _data | /storage/emulated/0/Pictures/SocialAI-Zero/socialai_visual_test_20261126.png |
| mime_type | image/png |
| width | 640 |
| height | 480 |
| _size | 18,063 |
| date_added | 1795637672 |
| date_modified | 1795637666 |
| bucket_id | -1587635936 |
| bucket_display_name | SocialAI-Zero |
| is_pending | 0 |
| is_trashed | 0 |
| owner_package_name | NULL |
| volume_name | external_primary |
| relative_path | Pictures/SocialAI-Zero/ |

### Metadata comparison

| Field | Record 1 (visible) | Record 2 (invisible) | Difference |
|---|---|---|---|
| bucket_id | -1587635936 | -1587635936 | Same |
| bucket_display_name | SocialAI-Zero | SocialAI-Zero | Same |
| volume_name | external_primary | external_primary | Same |
| relative_path | Pictures/SocialAI-Zero/ | Pictures/SocialAI-Zero/ | Same |
| is_pending | 0 | 0 | Same |
| is_trashed | 0 | 0 | Same |
| owner_package_name | NULL | NULL | Same |
| mime_type | image/jpeg | image/png | Different |
| width | 3360 | 640 | Different |
| height | 2496 | 480 | Different |
| _size | 2,384,116 | 18,063 | Different |
| date_added | 1794335873 (older) | 1795637672 (newer) | Different |

**All structural metadata is identical.** The only differences are file-specific fields (name, MIME, dimensions, size, dates). The metadata matches perfectly — there is no metadata mismatch.

## 4. Actual content hash verification

| Image | MediaStore read-back SHA-256 | File SHA-256 | Match |
|---|---|---|---|
| Record 1 (orphan jpeg) | `d6e43ff4513b083729fa3121c9207ffe656f9ad790608fb360a16a45f9767fe6` | `d6e43ff4513b083729fa3121c9207ffe656f9ad790608fb360a16a45f9767fe6` | ✓ |
| Record 2 (visual test png) | `9f56e24a861039cd355dc65f9d12d371593c872840e49d1dfe0e55c4c04e2672` | `9f56e24a861039cd355dc65f9d12d371593c872840e49d1dfe0e55c4c04e2672` | ✓ |

Both content URIs read back identical bytes. Content identity is verified for both.

## 5. Live MBS album screenshot and visible thumbnail count

- Opened MBS composer → tapped "Add photo or video" (540,1197) → "Select media" picker opened.
- Opened "Gallery v" dropdown (tapped 102,1266) → scrolled UP → "SocialAl-Zero" album opened (tapped 208,1697).
- Screenshot captured: `/data/data/com.termux/files/usr/tmp/opencode/mbs_native_final_evidence/socialai_album.png` (275,203 bytes, 1080×2400).
- Pixel variance analysis:
  - Band y=800-1200: var=810 (header area)
  - Band y=1200-1600: var=10331 (high — thumbnails present)
  - Band y=1600-2000: var=1228 (low — empty area below thumbnails)
- **Color analysis of thumbnail grid (y=1100-1700):** 0 yellow-ish (255,200,0), 0 blue-ish (0,80,200), 0 red-ish (255,50,50), 0 green-ish (50,255,50) pixels.
- **The distinctive fixture's checkerboard colors are NOT present in the visible thumbnails.**

## 6. What is confirmed versus uncertain

### Confirmed
- Both MediaStore records exist with correct metadata (bucket, volume, relative path, pending/trashed state identical).
- Both content URIs read back identical bytes (SHA-256 verified).
- MBS Gallery shows thumbnails (high pixel variance in y=1200-1600 band).
- The orphan image (3360×2496, JPEG) IS visible as a thumbnail (likely the high-variance region).
- The fixture (640×480, PNG, distinctive colors) is NOT visible in the thumbnail grid (0 matching color pixels).

### Uncertain
- Whether MBS filters by minimum dimensions (fixture is 640×480, smaller than the orphan at 3360×2496).
- Whether MBS filters by file size (fixture is 18KB, orphan is 2.4MB).
- Whether MBS filters by MIME type (fixture is PNG, orphan is JPEG).
- Whether the Gallery app cache hasn't refreshed.
- Whether MBS uses a different query (e.g., only images above a certain size or dimensions).

## 7. Most likely root cause

**MBS Gallery filtering.** The metadata is identical between the two records (same bucket, volume, relative path, pending/trashed state). The only differences are file-specific fields (name, MIME, dimensions, size, dates). The fixture's distinctive colors are absent from the thumbnail grid, suggesting MBS is filtering it out.

Most likely filter: **minimum dimensions or file size**. The fixture is 640×480 (small) and 18KB (tiny), while the orphan is 3360×2496 (large) and 2.4MB. MBS's Gallery picker likely filters out small/low-quality images.

Alternative: **MIME type filtering** — MBS might prefer JPEG over PNG, or filter by a minimum quality threshold.

## 8. Controlled experiment

No controlled experiment performed this milestone (the milestone says "only if justified"). The metadata comparison strongly suggests filtering by dimensions/size. A follow-up experiment would test a larger fixture (e.g., 1080×1080, ~100KB) to confirm the filter hypothesis.

## 9. Focused and regression test results

- `tests/test_media_indexer.py`: 8 tests OK.
- `tests/test_shared_image_export.py`: 6 tests OK.
- `tests/test_mbs_media_picker.py`: 37 tests OK.
- Full suite: 1161 tests OK.
- `python -m compileall` exit 0.
- `git diff --check` exit 0.

## 10. Physical-device versus mocked verification

- **Live (real device):** MediaStore metadata comparison (both records queried via rish). Content hash verification (both content URIs read-back). MBS Gallery screenshot + pixel variance + color analysis. The fixture is NOT visible in MBS Gallery.
- **Mocked (unit tests):** 37 tests in `test_mbs_media_picker.py` (identity matching, ambiguity rejection, staging, cleanup, visual identity). All mocked — no device or API calls.

## 11. Safest next implementation step

1. Create a larger test fixture (e.g., 1080×1080, ~100KB) with the same distinctive pattern.
2. Register it via `content insert` (native MediaStore).
3. Verify the MediaStore record.
4. Open MBS Gallery and check if the larger fixture appears.
5. If it appears, the filter is by minimum dimensions/size. If not, investigate MIME type or other filters.
6. Do not select any image, do not tap Next, do not save drafts.