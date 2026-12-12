# X Live-Device Beginning-Recognition Repair Report

**Classification:** `PARTIALLY FIXED`

The live-device beginning-recognition failure is repaired and covered by
RED/GREEN tests plus an archived live rerun; device-level full completeness
(stitch-verified end) remains incomplete (see §5).

## 1. Exact failure (archived evidence)

From `/data/data/com.termux/files/usr/tmp/opencode/longpost_device_20261124T171741/`
and `...T172110/`:

- `initial_hierarchy.xml` contains the trusted post `@Chinazhidx` at
  `screen_region.top=1833` with the beginning text
  ("Yuyang Zhao and collaborators built a 4.5B robot model…").
- OCR of `original_00.png` shows **no** line at/near 1833: no header, no
  beginning text. `_region_for_screen(first=True)` therefore returned
  `start=0`, and `_coverage` reported `beginning=False` → live result was
  `NEEDS_REVIEW`/`STITCH_UNVERIFIED` with `coverage={beginning:false, ...}`.
- Trace through `full_post_capture.capture_full_post` →
  `_region_for_screen` → `_coverage`: beginning detection only used OCR
  (`_line_has_marker`/header), and the trusted hierarchy's
  `post["screen_region"]["top"]` was ignored for the first screen.

## 2. Repair (smallest safe change)

`full_post_capture.py`:
- `_region_for_screen(first=True)`: after OCR header/beginning attempts
  return no start, anchor to the trusted hierarchy's
  `post["screen_region"]["top"]` by taking the first OCR line with
  `top >= trusted_top - _ANCHOR_MARGIN`; reject a foreign-author header at
  that line (only allow `None` or the selected author). Sets
  `anchor_source="hierarchy"`.
- `_coverage`: beginning is True when the OCR fragment check passes OR when
  the first region was `anchor_source="hierarchy"` and the start line exists
  on screen. OCR still wins when the beginning IS visible; we never manufacture
  an anchor from an adjacent/other-author post.

`android_control.py`/`automation_runner.py`/`x_collection.py`: unchanged;
`expand_x_post_control` remains the guarded expansion tap.

## 3. RED/GREEN test evidence

New `HierarchyBeginningAnchorTests` in `tests/test_long_post_capture.py`
(6 tests): beginning visible but missed by OCR, beginning absent from
viewport, no-OCR-header anchor, invalid/missing hierarchy falls back to OCR,
adjacent-author header not used, live run A replay.

- RED before fix: `FAILED (failures=1, errors=4)` on `test_hierarchy_beginning_anchor_when_ocr_misses_beginning` (and 3 errors on anchor assertions).
- GREEN after fix: `Ran 6 tests — OK`.

Captured-evidence replay (run A, `initial_hierarchy.xml` + `original_00/01.png`):
`status=TRUNCATED, stitch_status=STITCH_VERIFIED`, `coverage.beginning=True`
(was False), `regions[0] = {'start': 22, 'top': 1862, 'anchor_source': 'hierarchy'}`.

Full modules: `tests.test_long_post_capture tests.test_full_post_capture
tests.test_full_automation_e2e` → `Ran 51 tests — OK`.
Full suite: **Ran 870 tests — OK** (baseline 852 + 6 anchor tests).
Compilation: `python3 -m py_compile` OK; `git diff --check` clean.

## 4. Live-device verification C (portrait, Latest, Shizuku)

Run: `/data/data/com.termux/files/usr/tmp/opencode/longpost_device_20261124T173653/`
(`report.json`, `original_00.png`, `original_00.xml`, `hierarchy_00.xml` archived).

- `open_x_search` + `select_latest_tab()` verified; `foreground_guard`
  re-validated foreground (true) before capture.
- Selected post `Leo @llllooe123` (`completeness=TRUNCATED`, `show_more=True`).
- Live result: `coverage.beginning=true` (previously false),
  `status=STITCH_UNVERIFIED`, `end_reason=continuity_lost`,
  `contamination=[]`, `originals=[original_00.png]`.

So the **live beginning recognition failure is repaired**; the capture still
can't prove the post end on device in this bounded run.

## 5. Remaining limitation (honest)

On live run C the stitch could not be verified because the second screen did
not overlap/continue the same post within `max_screens` (`STITCH_UNVERIFIED`).
This is a device/OCR/limit reality, not a false claim — the capture stays
`NEEDS_REVIEW`/`STITCH_UNVERIFIED`-style rather than promoting.

## 6. Cleanup confirmation

- Protected data unchanged (sha256 matches baseline):
  - `output/trends/captured_posts.json` = `c8106449f7175da2ca6e3ffcbe59dcac6539d202eb70460b2247c1f3fd8d0a95`
  - `output/publishing/publishing_records.json` = `15727e6d915859b196fcbbb2b67b9dd0ff1cd3ff66ff7d977640dbd97004bf91`
  - `output/trends/latest_trends.json` = `a426227b6611ec94bd3086f853dab39012018c3839c310f614a37241717202c9`
- No candidates, drafts, approvals, publishes, scheduler triggers, live
  authorization use, commits, or resets performed. Shizuku layer untouched
  (`FINAL_SHIZUKU_DEVICE_RELIABILITY_REPORT.md` still `COMMUNICATION FIXED —
  CAPTURE VERIFICATION INCOMPLETE`).
