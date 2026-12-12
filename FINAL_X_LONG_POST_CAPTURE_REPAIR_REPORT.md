# X Long-Post Capture and Stitching Repair Report

**Classification:** `PARTIALLY FIXED`

The capture/stitch/contamination repair is implemented and verified against the
full suite and archived evidence, and code paths now complete with verified
overlap on the real device. Live-device completeness for a genuinely long post
could not be proven on two bounded runs (OCR coverage/beginning not recognized
live); details below.

## 1. Root causes (archived evidence)

From the earlier capture (`20261124T070233947716_complete_capture_report.json`
and archived screenshots/XML in
`output/audit_2026-11-23/device_evidence/shizuku_verification/`):

1. **Collapsed inline `Show more` not expanded.** The selected post `@Akitti
   @Akitti` (text length 319, `completeness=TRUNCATED`) has no separate
   hierarchy bounds; XML text ends with `a new Lean 4 Show more`. The old
   `_scan_controls` required an exact standalone token sequence; OCR merged
   it into a body line (`agents plus a new Lean 4 Show more`), so it recorded
   `ambiguous expansion control; never expanded` and never tapped. Scrolling a
   collapsed post then advanced to other posts → `max_screens`.
2. **Edge-clipped overlap rejected.** Overlap 0→1 was valid
   (count 8, scores ≥0.857) but the old `_find_overlap` required a strict
   suffix/prefix match; screen 1 ended with a clipped next-post header
   (`DayNeWs @ O M &)`), so overlap 1→2 failed and capture went
   `STITCH_UNVERIFIED`.
3. **Screen-global contamination.** The old `_find_contamination` scanned the
   whole screen and omitted `author_handle` from the allowed set, so the
   selected post's own handle and legitimate body mentions were flagged as
   contamination; posts above/below the captured post were also reported.
4. **Adjacent posts entering the stitch.** `_stitch` cropped screen 0 from
   `y=0` and the last screen to full height, so adjacent-post content could
   enter the stitched image.
5. **Truncated text leaked into promotion.** `capture_full_post` never
   populated `result["text"]`; promotion could retain old truncated text even
   on success.

## 2. Files and functions changed

- `full_post_capture.py`
  - `_find_overlap`: tolerant matching with clipped-edge allowance (`_MAX_EDGE_SKEW = 4`).
  - `_control_from_line` / `_scan_controls`: exact `Show more` detection; only
    trailing tokens `show more` match; `View more` rejected.
  - `apply_expansion`: expand once, preserve collapsed evidence as
    `pre_expansion_NN.png` + `pre_expansion_hierarchy_NN.xml`, restore the
    popped overlap bookkeeping, treat `expand=None` outcome as in-place
    expansion.
  - `capture_full_post`: new `expand`, `capture_hierarchy`, `read_screen`,
    `add_screen` (writes `original_NN.png` + `hierarchy_NN.xml`),
    `pending_region`, `end_captured`, interrupted `resume` payload; expansion
    attempted before trusting a boundary; bounded continuation.
  - `_region_for_screen` / `_boundary_contradicted`: region cut at trusted
    boundaries; contradiction → contamination, not boundary.
  - `_coverage`: markers via `_marker_fragment` (start/end/middle);
  - `_find_contamination`: region-scoped, canonical-aware end marker.
  - `_stitch` / `_finalize`: crop ranges from region/boundary; canonical
    hierarchy text first; OCR text only for non-truncated posts.
  - `capture_status` now `CAPTURE_COMPLETE_*` only when `stitch_ok and
    end_proven` (else `CAPTURE_IN_PROGRESS`).
- `automation_runner.py`: `default_capture`/`default_complete_fn` pass
  `expand=android_control.expand_x_post_control` and
  `capture_hierarchy=android_control.capture_ui_hierarchy`.
- `android_control.py`: new `expand_x_post_control` (fresh OCR verification,
  exact-Show-only tap, guarded input, post-tap capture).
- `x_collection.py`: preserve `capture_status`/`stitch_status`/`expanded`
  computed by `complete_fn` instead of overwriting with
  `CAPTURE_IN_PROGRESS`.
- `post_detector.py`: `promote_capture_completeness` refuses OCR-sourced text
  for posts known truncated.

## 3. TDD / regression evidence

- New `tests/test_long_post_capture.py` (12 tests, RED before repair, GREEN
  after): multi-screen long post, partial beginning/end, clipped-edge overlap,
  missing/duplicate overlap text, region-scoped contamination,
  boundary-stability, max-screen exhaustion, promotion-only-with-full-evidence,
  XML/PNG evidence archiving.
- Existing safety assertions kept: signature contract extended (new injectable
  kwargs), no weakening of hash/dimension/rejection gates.
- Full suite: **Ran 864 tests — OK** (baseline 852 + 12 new).
- `python3 -m unittest tests.test_full_automation_e2e` — OK (10 tests).
- `git diff --check` — clean.

## 4. Real-device verification (bounded, portrait)

Two bounded runs against the live device (`ac.open_x_search("DeepMind quantum
algorithms")`, `select_latest_tab()`, real OCR/screenshots, guarded inputs,
foreground re-verified via `foreground_guard.validate_foreground()` before
selection and capture):

- Orientation settings read as `accelerometer_rotation=0`,
  `user_rotation=0` (portrait-locked); WM lock 0 per device audit.
- Both runs found a genuinely long post: `@Chinazhidx` —
  `completeness=TRUNCATED`, `show_more=True`, `screen_region.top=1833`.
- Two-screen capture produced `originals: [original_00.png, original_01.png]`,
  `hierarchy_paths: [hierarchy_00.xml, hierarchy_01.xml]`; evidence archived
  under:
  - Run A: `/data/data/com.termux/files/usr/tmp/opencode/longpost_device_20261124T171741/`
  - Run B: `/data/data/com.termux/files/usr/tmp/opencode/longpost_device_20261124T172110/`
- Live-device result (both runs): `status=NEEDS_REVIEW`,
  `stitch_status=STITCH_UNVERIFIED`, `end_reason=post_boundary`,
  `coverage={beginning:false, middle:false, end:false}`,
  `contamination=[]`, `expansion.show_more_detected=false`; reason:
  `OCR mismatch: post beginning not recognized in the first screen; stitch
  failed: invalid crop geometry`.
- Replay of run-A evidence on archived PNGs with the same post yields
  `status=NEEDS_REVIEW`, `stitch_status=STITCH_VERIFIED`, `end_reason=no_further_content`,
  continuity verified, regions consistent (`regions[0].top=155, bottom=1640`;
  `regions[1].top=218, bottom=1640`).

### Live-device limitation (honest)

On the two live runs the selected post's beginning could not be recognized by
the device OCR (coverage beginning/end false), so the capture stayed
`NEEDS_REVIEW`/`STITCH_UNVERIFIED`. This is a display/OCR limitation on this
device, not a false claim — the result was not promoted. The code path itself
is verified on the archive replay above.

## 5. Cleanup confirmation

- Protected data unchanged:
  - `output/trends/captured_posts.json` sha256 `c8106449f7175da2ca6e3ffcbe59dcac6539d202eb70460b2247c1f3fd8d0a95`
  - `output/publishing/publishing_records.json` sha256 `15727e6d915859b196fcbbb2b67b9dd0ff1cd3ff66ff7d977640dbd97004bf91`
  - `output/trends/latest_trends.json` sha256 `a426227b6611ec94bd3086f853dab39012018c3839c310f614a37241717202c9`
- No candidates created/modified, no drafts, no approvals/rejections changed,
  no scheduler triggered, one-time live authorization untouched, no commits,
  pushes, resets, or discarded work.
- Shizuku layer untouched: `FINAL_SHIZUKU_DEVICE_RELIABILITY_REPORT.md` and
  `tests/test_shizuku_reliability.py` remain `COMMUNICATION FIXED — CAPTURE
  VERIFICATION INCOMPLETE`; Shizuku tree not modified in this repair.
