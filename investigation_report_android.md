# Android Automation Investigation Report (Agent B)

Repo: `SocialAI-Zero`, device: Redmi Note 9S, Android 13 (Termux at `/data/data/com.termux/files/home`).
All file:line refs are to the checked-out tree; screens are 1080×2400.

## 1. Connectivity assumptions (Termux / Shizuku / rish)

- `android_control.py:10-12` — `RISH = Path.home()/"bin"/"rish"`; `SHARED_SCREENSHOT = Path.home()/"storage"/"shared"/"socialai_zero_capture.png"`; `OUTPUT_DIR = <repo>/output/screenshots`.
- Verified on device (read-only): `~/bin/rish` + `~/bin/rish_shizuku.dex` exist (`/system/bin/sh` script); `~/storage/shared/socialai_zero_capture.png` exists; `output/screenshots/latest_screen.png` exists (1080×2400 PNG, dated Nov 23 14:13).
- Device binaries verified via rish: `/system/bin/screencap`, `/system/bin/input`, `/system/bin/uiautomator`, `/system/bin/settings`.
- Every command runs via `_run_rish` (`android_control.py:59-88`): `subprocess.run([RISH, "-c", cmd], capture_output=True, text=True, timeout=timeout)`; raises `FileNotFoundError` if rish is missing (line 60-61); raises `RuntimeError` on timeout (69-72) and on non-zero exit (77-80). Output is returned as stdout OR stderr; if both non-empty, concatenated (86-88) — comment says rish is inconsistent about the stream (82-85).
- Read-only device probes I ran: `settings get system accelerometer_rotation` → `0`; `settings get system user_rotation` → `0`; `settings get system screen_rotation` → `null`; `settings list system | grep -iE 'rotation|orientation|accelerometer'` → `accelerometer_rotation=0`, `hide_rotation_lock_toggle_for_accessibility=0`, `user_rotation=0`. I did not run any `settings put`/`wm`/`am`/`input`/`screencap` commands (would change state or launch apps).
- Timeouts: capture 30s (`android_control.py:31`); settings get 15s (`:114`); puts 15s (`:172-175`); `wm user-rotation lock 0` 15s (`:146`); `cmd package resolve-activity` 20s (`:223`); `am start -W` 30s (`:267`); `uiautomator dump` 30s (`:317-320`); `tesseract` 60s in both `extract_text` (`screen_analyzer.py:598-609`) and `extract_words` (`post_detector.py:75-89`).

## 2. Screenshot capture

`capture_screen()` (`android_control.py:15-52`): runs `screencap -p /sdcard/socialai_zero_capture.png` via rish → verifies the shared file exists (37-38) → `shutil.copy2` to `output/screenshots/latest_screen.png` (40-41) → PIL `Image.verify()` + reopen to print size/format (43-50). Returns the destination path. Callers: `launch_x_and_capture`, `scroll_x_and_capture`, `expand_x_post_and_capture`, `post_detector` `__main__`, `meta_business_suite_android.capture_app_screenshot`.

## 3. OCR mechanism and robustness

Two pipelines, both invoking the **tesseract** binary (no ocrmypdf anywhere in the repo or requirements):

- `screen_analyzer.extract_text` (`screen_analyzer.py:598-609`): `tesseract <path> stdout -l eng`, timeout=60. Non-zero → `RuntimeError`. Returns full-screen text. Used by `analyze_screen` (933-965), which waits 10s for an app switch then classifies.
- `post_detector.extract_words` (`post_detector.py:64-124`): PIL `ImageOps.autocontrast` on grayscale (keeps X's blue "Show more" readable, comment 65-66) → temp PNG → `tesseract <tmp> stdout -l eng --psm 6 tsv` → parses TSV level-5 words with `confidence ≥ 20`, filtered to `TOP_LIMIT=150..BOTTOM_LIMIT=2380` (constants at post_detector.py:19-22). Then `remove_media_words` (26-61) drops words inside tall pixel-band regions (x-range 165–1050).
- Device check: `tesseract --list-langs` → `eng` present at `/data/data/com.termux/files/usr/tessdata`.
- Robustness notes: neither OCR call catches `subprocess.TimeoutExpired` — it propagates raw (screen_analyzer.py:599-604, post_detector.py:75-89). `ocr_match_repair` (screen_analyzer.py:637-668) fixes the observed Tesseract "AI"→"Al" misread **for matching only**, conservative (needs next token ∈ AI_NOUN_TOKENS and an AI flavor token in the previous two tokens).

## 4. UI hierarchy capture

`capture_ui_hierarchy` (`android_control.py:310-327`): `uiautomator dump /sdcard/socialai_zero_ui.xml && cat /sdcard/socialai_zero_ui.xml` via rish, timeout=30 → `_extract_hierarchy_xml` (296-307) regex-extracts `<hierarchy>...</hierarchy>` from the combined output; no XML → `RuntimeError`. Used by `publishing/meta_business_suite_publisher.py:318` (`detect_next_button`, fail-closed to `NEXT_HIERARCHY_UNAVAILABLE` on capture/parse error — see `meta_business_suite_publisher.py:300-340`, tests `test_meta_business_suite_publisher.py:391-453`).
- Not uiautomator2 / AndroidViewClient: grep for those imports finds nothing; `requirements.txt` lists only `requests`, `python-dotenv`, `Pillow` (+ system prereqs tesseract, Shizuku+rish at `~/bin/rish`, X app).
- Device: `/system/bin/uiautomator` exists.

## 5. App launching

`launch_app` (`android_control.py:252-288`):
1. `ensure_auto_rotate_disabled()` (265) — rotation guard before launch.
2. `resolve_launcher_component` (266, 209-249) — `cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p <pkg>`; parses the component via `COMPONENT_PATTERN`, normalizes `.`/no-dot activity suffixes, validates with `ACTIVITY_PATTERN`; takes the LAST matching line; rejects mismatched package; monkey is explicitly avoided because the ROM's monkey path re-enables auto-rotate (docstring 209-214).
3. `am start -W -n <component>` (267, timeout 30). Output parse (268-281): reject if lowered output contains `error:`, `unable to resolve`, or `exception`; else require `status: ok`. Tests assert both directions (`test_android_control_orientation.py:479-531`).
4. `ensure_auto_rotate_disabled()` again (282) — guard after launch.
5. Returns `{package, component, launched: True, rotation}`.

`X_PACKAGE = "com.twitter.android"` (`android_control.py:56`); `validate_package_name` regex-blocks shell injection (91-96, 200-206; tests at 294-303).

## 6. Scrolling

- `scroll_x_and_capture` (`android_control.py:343-363`): `launch_app(X_PACKAGE)` → `time.sleep(3)` → `input swipe 540 1900 540 700 500` → `time.sleep(2)` → `capture_screen()`. All swipe params validated: ints; x ∈ [0,1079], y ∈ [0,2399], duration ∈ [100,3000].
- `launch_x_and_swipe` (616-633): launch + `sleep(2)` + swipe (no capture). `swipe_screen` (598-613): swipe only, no verification.
- `expand_x_post_and_capture` tap: `input tap x y; sleep 2; screencap -p /sdcard/socialai_zero_capture.png` (573-578).
- `x_session.run_x_session` (`x_session.py:29-370`): `launch_x_and_capture()` first; loop = analyze → if no qualified: `scroll_x_and_capture()`; caps: `MAX_SCREENS=50`, `MAX_EXPANSIONS=3`; `until_found` default True (time limit is soft when nothing found yet); scroll timeout catch at `x_session.py:232-236` — see Defect 1.
- Session settle heuristics: 3s after launch in `launch_x_and_capture` (337) and `scroll_x_and_capture` (356), 2s after swipe (360). No post-scroll verification.

## 7. Auto-rotate hard gate (`ensure_auto_rotate_disabled`, `android_control.py:149-197`)

### Where measured
- `accelerometer_rotation`: written `settings put system accelerometer_rotation 0` (172-173), read back `settings get system accelerometer_rotation` (114, via `_read_rotation_setting("accelerometer_rotation")` at 127).
- `user_rotation`: written `settings put system user_rotation 0` (175), read back `settings get system user_rotation` (114, at 128).
- WindowManager orientation: **never read or set** — no `settings get system screen_orientation`, no `wm rotation` calls anywhere (repo-wide grep). Only the indirect `wm user-rotation lock 0` (146).
- Display rotation: not read; implied by `accelerometer_rotation=0` + `user_rotation=0`.
- Current device state (read-only probe): both already 0.

### How set / robustness
- Sequence per attempt: put accel 0 → put user 0 → read both back → require exactly `"0"`/`"0"` → apply `wm user-rotation lock 0` → return `{accelerometer_rotation:"0", user_rotation:"0", attempts, wm_user_rotation_locked: True}` (170-184). Retries twice on failure with 0.5s backoff (170-193).
- Reads: 3 attempts per setting, 0.2s apart, only on empty output (`_read_rotation_setting`, 107-121); non-empty garbage accepted and caught by the outer `== "0"` check.
- Fail-closed: raises `OrientationLockError` after 2 failed attempts (194-197); `launch_app` propagates it and refuses to proceed.
- Guards call sites: before resolve+launch (265) and after launch completes (282) — so every app switch in this codebase is bracketed by verification. Docstrings claim this lock persists across app switches on this ROM (135-145) and that monkey re-enables auto-rotate, so it is avoided (209-214, 255-262).

### Reliability risks (defects)
1. `wm user-rotation lock 0` is never read back — `wm_user_rotation_locked` is hardcoded `True` (146, 179-184); docstring (160-162) says callers "verify the persistent WMS lock was applied" — nothing does.
2. Timed app-switch requirement (0, 0.5, 1, 2, 5, 9, 12, 20s after switches): **not implemented anywhere in the repo** (repo-wide grep; backups don't contain it). The only timed values: read retries (0.2s, `android_control.py:120`), ensure-loop backoff (0.5s, `:193`), 2–3s settle sleeps (`:337,356-360,629-632`, `:575`). There is no scheduled re-verification at any of those delays — the gate is one immediate before/after check per launch. This is a gap against the stated requirement.
3. ROM assumption: behavior depends on `settings put system user_rotation 0` + `wm user-rotation lock 0` interplay on Android 13; unverified write-back on-device (no writes run).

## 8. "Show more" / "View more" expansion rule

All logic lives in `post_detector` + `android_control` (screen_analyzer has no expansion logic of its own):

- **Detection** (`post_detector.detect_show_more_button`, 196-246): OCR words must be exactly `show` + `more` (case-insensitive), both confidence ≥ 70, word-center-y within 20px, inter-word gap −5…60px, on the same grouped line. Returns `{left, top, right, bottom, center_x, center_y, confidence}` = min of the two word confidences.
- **Text cleanup** (`post_detector.clean_ocr_line`, 152-192): strips a *trailing* `show more` via regex `\bshow\s+more\s*$` (case-insensitive). Comment (185-187): "View more" is a false positive and **must stay in the post text** — and it does (tests `test_show_more_rule.py:83-89`).
- **Attachment** (`detect_posts`, 249-335): a button attaches to a post only when body text exists (`body_line_count > 0`) and the button is inline or within 100px below the last body line (312-323).
- **Post-text stop** (`analyze`, 638-643): line collection stops at the attached button line.
- **Eligibility** (`analyze`, 703-713): `expansion_eligible=True` only if not ARTICLE_CARD, has a detected `show_more`, score ≥ 10, category ∈ {AI & Machine Learning, Technology News}, not ad/spam.
- **Live expansion** (`android_control.expand_x_post_and_capture`, 391-596): requires `screenshot_sha256` match on the original screen (443-447); captures fresh screen, re-analyzes with `post_detector.analyze(dry_run=True)`, requires exactly **one** author/text/button match (text similarity ≥ 0.72, handle/name ≥ 0.88 or author-text ratio, button center within 40px of original, confidence ≥ 70) (503-532); in dry-run returns after printing would-tap (552-556); in live mode re-captures and requires the Show more region (padded 120×80, 367-388) pixel-identical to the verification capture, else refuses the tap (558-568); taps at the verified center, sleeps 2, re-captures (573-596).
- **Session flow** (`x_session.py:128-205`): preview by default (`--expand` off → "Preview only; continuing the X scan", `expansion_previewed` flag prevents repeats, 133-145); with `--expand`, up to `MAX_EXPANSIONS=3` verified taps, keyed by `expansion_key` = (author, first 80 chars of text).

## 9. Watchdog analysis

No watchdog/monitor/respawn exists anywhere: grep for `watchdog|daemon|respawn|nohup|monitor_loop|crash` finds nothing actionable. Closest mechanisms:
- `meta_business_suite_publisher._wait_for_composer` (470-478): poll loop, `sleep(1)`, 10s max → `None` on timeout.
- `meta_business_suite_publisher._poll_for_publish_result` (819-850): poll loop, `sleep(interval=2)`, 30s max, plus a final reconciliation capture before declaring `STATUS_UNCERTAIN` — a bounded poll, not a watchdog.
- `ai/gemini_client.py` (100, 131): API retry backoff sleeps.
- `pipeline_orchestrator.run_stage` (34-43): logs FAILED, re-raises — no restart.
- `meta_business_suite_publisher` durable `IN_PROGRESS` reservation before launch (1006-1024) + `_acquire_candidate_lock` (test `test_meta_business_suite_publisher.py:1050-1077` shows a real subprocess lock via `child.wait(timeout=30)`) — crash-safe accounting, not supervision.

## 10. Defects found (file:line)

1. **`x_session.py:232-236` — dead timeout handler.** `except subprocess.TimeoutExpired:` is unreachable because `_run_rish` converts timeouts to `RuntimeError` (`android_control.py:69-72`). A scroll timeout therefore crashes the session instead of printing "X scroll timed out; stopping the session." (Same pattern: `launch_x_and_capture`/`scroll_x_and_capture` timeouts in `run_x_session`; `expand_x_post_and_capture` callers.)
2. **`android_control.py:146, 179-184` — unverified WMS lock.** `wm_user_rotation_locked: True` is hardcoded; no read-back despite docstring (160-162).
3. **`android_control.py:443-447` — stale-screenshot acceptance.** `capture_screen` checks only `SHARED_SCREENSHOT.is_file()`; an old file from a previous run passes trivially (no mtime/freshness check).
4. **`post_detector.py:645-650` — `StopIteration` risk.** `next(line for line in lines if line["top"] == post["top"])` raises if the author line is missing from `lines` (filtered by `TOP_LIMIT`/`BOTTOM_LIMIT` at post_detector.py:120 or grouped differently).
5. **`post_detector.py:172-178` — O(n²) + wrong-first-match.** `words.index(word)` returns the first equal dict; the "al"→"AI" before-"teammates" repair can match the wrong duplicate.
6. **`screen_analyzer.py:599-604 / post_detector.py:75-89` — uncaught `TimeoutExpired`** on OCR timeouts (propagates to `analyze`, `run_x_session`, `expand_x_post_and_capture`).
7. **Timed app-switch re-verification (0, 0.5, 1, 2, 5, 9, 12, 20s) — not implemented** (gap vs the requirement stated in the task).
8. **Minor:** `android_control.py:548-556` dry-run skips the stability check by design (ok); `expand_x_post_and_capture:469-471` requires normalized fresh text ≥ 40 chars, so short posts never verify (conservative, but makes them unexpandable); `swipe_screen`/`launch_x_and_swipe` return `None` with no verification; `scroll_x_and_capture`'s single hardcoded swipe `540 1900 540 700 500` assumes the 1080×2400 default feed layout.

## 11. Tests and measurement notes

- **`tests/test_android_control_orientation.py`** (mocked; asserts exact rish commands): exact settings/wm commands (33-49, 106-110, 176-183); retry-once semantics for failed writes, readbacks, wm-lock failures (76-147); non-zero user_rotation corrected on retry (126-147); persistent failure raises `OrientationLockError` (149-163); transient empty readback retried and accepted (165-183); malformed readback raises (185-201); launcher parsing/normalization (204-317); **rotation enforced before AND after launch** (`test_enforces_rotation_before_and_after_launch`, 322-360); monkey-free launch (362-376); launch failure parsing incl. stderr-only (479-517, 691-717); rish stream handling — stdout/stderr/combined/timeout/missing (580-689); scroll command string `input swipe 540 1900 540 700 500` (553-577).
- **`tests/test_android_control_dry_run.py`** — expansion dry-run + fresh-screen matching + stability refusal (15-224).
- **`tests/test_show_more_rule.py`** — Show more detection, View-more-never-a-button, geometry, text cleanup (26-98).
- **`tests/test_x_session_flow.py`** — mocked session flow (persistence opt-in, continuation, approval gating).
- **`tests/test_x_capture_save_roundtrip.py`** — save_posts/update_saved_posts dedupe, atomic writes, candidate IDs.
- **`tests/test_meta_business_suite_android.py`** — mocked recon/navigation; `test_no_publishing_actions_exist`.
- **`tests/test_meta_business_suite_publisher.py`** — uiautomator dump usage/no-monkey (414-453), fail-closed hierarchy capture (391-410), durable lock with a real subprocess (1050-1077).
- **Measured via adb?** None of the tests use adb — everything is `unittest.mock` over `_run_rish`/`subprocess.run`. The only live-device claims are docstrings (`android_control.py:134-145` "Measured live on this device (Android 13, Project Elixir)"). I ran **read-only** device probes: `accelerometer_rotation=0`, `user_rotation=0`, `screen_rotation=null`, `hide_rotation_lock_toggle_for_accessibility=0`; binaries `screencap/input/uiautomator/settings` present; screenshots 1080×2400.
- **Test status (run here):** `python -m unittest tests.test_android_control_orientation tests.test_android_control_dry_run tests.test_show_more_rule tests.test_x_capture_save_roundtrip tests.test_meta_business_suite_android` → `Ran 71 tests, OK`; `tests.test_x_session_flow tests.test_candidate_id_backfill` → `Ran 20 tests, OK`.

## Verdict summary

- Termux/Shishuku/rish connectivity is real and present on this device; tesseract(eng) and `uiautomator` binaries verified.
- The auto-rotate hard gate is solid for what it checks: `accelerometer_rotation=0`, `user_rotation=0`, `wm user-rotation lock 0`, verified by read-back before and after every launch, with retries. Two honest gaps: the WMS-lock state is not read back, and the stated timed app-switch re-verification (0/0.5/1/2/5/9/12/20s) is not implemented — only 2–3s heuristic settles after switches.
- No watchdog implementation exists; the closest things are bounded polls and durable pre-publish reservations.
- Notable defects: unreachable timeout handler in `x_session.py:234` (crash on scroll timeout), stale-screenshot acceptance in `capture_screen`, `StopIteration` edge in `analyze`, plus minor robustness notes listed above.
