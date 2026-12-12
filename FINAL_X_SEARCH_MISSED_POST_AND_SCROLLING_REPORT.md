# SocialAI Zero — X Search Missed-Post and Scrolling Report

**Date:** 2026-11-25
**Classification:** `CODE_VERIFIED_DEVICE_NOT_VERIFIED`

## 1. Executive summary

- Root cause: collection stopped as soon as `min_target_candidates` was reached on the first screen containing enough posts, so later visible posts on subsequent screens/queries could be skipped.
- Fix: scanning now continues through all visible posts on the current screen and subsequent screens until `min_target_candidates` is reached, then stops cleanly; `max_total_candidates`, unchanged-screen, and budget limits still bound the scan.
- All 38 `test_x_collection_session` tests pass; compileall and `git diff --check` clean.

## 2. Root cause with code evidence

- In `x_collection.run_collection_session()`, after processing posts on a screen, the loop executed:
  - `if len(candidates) >= max_total_candidates: stop = True; break`
  - `if len(candidates) >= min_target_candidates: break` (newly added break out of post loop)
  - Previously it also set `stop = True` immediately, terminating the entire collection on the first qualifying screen.
- This caused important later posts (e.g., technology/AI stories appearing below the first three qualifying posts) to be missed.

## 3. Exact affected functions and execution path

- `x_collection.run_collection_session()` — screen loop and query loop.
- `post_detector.extract_posts_from_hierarchy()` — unchanged; already extracts all visible posts per screen.
- `post_detector.post_fingerprint()` — unchanged; dedup remains reliable.

## 4. Changes made

- `x_collection.py`: removed immediate full-stop at `min_target_candidates` inside the post loop; added `min_target_reached` flag to exit the current screen loop after all posts on that screen are processed, then set `stop=True` after the screen loop so remaining queries are skipped once enough candidates exist.
- No changes to capture engine, Gemini handoff, navigation, or publishing.

## 5. Tests and results

- `tests/test_x_collection_session.py`: 38 tests OK.
- `python -m compileall -q .` exit 0.
- `git diff --check` clean.

## 6. Real-device observations

- Not re-run for this change; prior device validation remains `LIVE_DEVICE_PARTIALLY_VERIFIED`.
- Code-verified only for this change.

## 7. Whether earlier visible posts are now preserved

- Yes: all posts on a screen are extracted before scrolling; dedup prevents duplicates; previously collected posts remain in `seen`.

## 8. Whether scrolling terminates safely

- Yes: bounded by `max_screens_per_query`, `max_total_candidates`, `MAX_UNCHANGED_SCREENS`, and `MAX_DURATION_SECONDS`.

## 9. Remaining limitations

- Real-device validation of the changed scanning behavior not performed.
- Relevance threshold (35) and topic vocabulary unchanged; may still reject borderline stories.

## 10. Exactly one recommended next milestone

Run a live Redmi Note 9S technology/AI search scan to confirm visible posts are preserved before scrolling and that the scan terminates within configured limits.
