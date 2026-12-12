# FINAL TOPIC / QUERY / LATEST REPAIR REPORT — 2026-11-23/24

## Final classification

**ALL THREE BLOCKERS FIXED AND DEVICE-VERIFIED**

Issue 1 is offline evidence-selection logic and was verified against the actual archived failing report (no device surface applies). Issues 2 and 3 were verified on the real Redmi Note 9S with X in the foreground; no publishing, drafts, or scheduler actions occurred.

---

## 1. Root cause of each failure

### Issue 1 — structurally unusable stored topic selected
- `topic_discovery` previously filtered research-backed topics only by duplicate/cooldown rules. It treated `status=RESEARCHED` and a freshness score derived from **report age** as sufficient.
- The actual stored report `output/research/research_1794561600386695184.json` has four sources with **no** `date_published`/`date_modified` → `DATE_UNKNOWN` → zero `CURRENT` sources, so the verifier's ≥2 CURRENT/dated/full-page/independent-source rule can never pass. It also has **no top-level `candidate_id`**, so `evidence_verifier.verify_research_data` / `validate_evidence_for_candidate` binding fails. The claim is a subjective superlative the report itself says lacks objective criteria.
- Root cause: **no pre-selection evidence/binding plausibility gate**; topic selection assumed a completed research report meant usable evidence.

### Issue 2 — generated query exceeded 100 characters
- `automation_runner.build_topic_config()` used the full discovery `search_query` verbatim. For the AI-tools topic it was ~147 characters (a quoted entire post plus alternatives).
- `android_control.open_x_search()` correctly rejects >100 characters, but the rejection happened **inside** the device-navigation function, after the query had already been handed to the dispatch path; the run recorded repeated navigation failures with no usable fallback.
- Root cause: **no bounded, intent-preserving query shortening before dispatch and no last-moment validation in the collection loop**.

### Issue 3 — `LATEST_TAB_NOT_FOUND`
- Live diagnosis: after `open_x_search()` returned a hierarchy containing the Top/Latest tab row, repeated `capture_ui_hierarchy()` calls intermittently returned hierarchies **without** the tab row (observed 2 of 3 consecutive captures: 42,674 and 22,054 bytes with no tabs; the third, 42,526 bytes, had Top+Latest with Latest selected).
- `select_latest_tab()` (old `android_control.py:833-897`) returned `LATEST_TAB_NOT_FOUND` immediately on the first capture lacking the tab row; its `max_retries=2` budget was only consumed on capture exceptions, not on transiently absent UI.
- Root cause: **transient hierarchy/stale-dump race treated as a terminal UI failure instead of using the existing bounded retry budget**. A later capture of the same search screen showed the tab row and `select_latest_tab()` verified True.

---

## 2. Files changed and reason

| File | Reason |
|---|---|
| `topic_discovery.py` | Added fail-closed pre-selection evidence/binding plausibility gate (`_current_source_date`, `_research_eligible`, `_new_development_eligible`, `_evidence_eligible`), applied to research/trend/captured/discovered candidates; continues to next valid topic; returns `NO_ELIGIBLE_TOPIC` when none qualify. `build_inventory()` now retains candidate_id/sources/summary for deterministic rechecking. |
| `tests/test_topic_discovery.py` | 11 new regression tests (exact AI-tools report, valid dated sources, BACKGROUND/DATE_UNKNOWN, missing binding, same-host, superlative without criteria, continue-to-next, all-rejected, contradicted evidence, discovered new-development evidence). |
| `automation_runner.py` | Added `MAX_X_QUERY_CHARS=100` and `_bounded_query()`; `build_topic_config()` now produces a meaningful ≤100-char query from the specific topic when the stored query is overlength, instead of passing it through. |
| `tests/test_automation_runner.py` | Regression test proving generated query ≤100 chars, retains topic intent, drops `-filter:retweets`. |
| `x_collection.py` | Last-moment query validation immediately before device interaction: empty or >100-char queries are recorded with a reason and skipped; zero device commands for invalid queries; valid queries dispatched unchanged. |
| `tests/test_x_collection_session.py` | Tests proving overlength query sends zero device commands and records the reason; valid query is dispatched unchanged. |
| `android_control.py` | `select_latest_tab()` now uses the bounded retry budget for transiently missing tab rows (short bounded delay + recheck) instead of failing on the first absent capture; explicit `tapped` tracking; positive verification, foreground guard, no blind taps, and strict Top+Latest row requirement preserved. |
| `tests/test_x_search_navigation.py` | 4 new tests: transient empty capture retried then verified, transient capture then tap verified, tab row never appears fails bounded with zero taps, Top not accepted as Latest. |

No other production files, protected data, candidate statuses, publishing configuration, or historical records were changed.

---

## 3. RED/GREEN test evidence and counts

- `tests.test_topic_discovery`: RED `Ran 29 … FAILED (failures=9, errors=1)` → GREEN **`Ran 29 … OK`** (18 pre-existing + 11 new).
- `tests.test_automation_runner` + `tests.test_x_collection_session.QueryLengthTests`: RED 3 failures → GREEN **`Ran 46 … OK`** for the combined runner/collection suites.
- `tests.test_x_search_navigation`: RED `Ran 24 … FAILED (failures=3)` → GREEN **`Ran 24 … OK`** (20 pre-existing + 4 new).
- Android-focused regression bundle (navigation, collection, hierarchy capture, full-post capture, session flow, Android dry-run/orientation/foreground guard): **`Ran 159 … OK`**.
- Full suite: **`python3 -m unittest discover -s tests` → Ran 792 tests … OK** (exit 0).
- `python3 -m compileall -q .` exit 0; `git diff --check` exit 0.

No test was skipped, deleted, or weakened. The old permissive topic-selection behavior was deliberately replaced.

---

## 4. Real-device verification (separate from simulated tests)

Performed on the actual Redmi Note 9S using existing Shizuku/rish automation:

1. Foreground before X navigation: `com.twitter.android / com.x.android.main.MainActivity` (verified via `dumpsys window windows` through `foreground_guard`).
2. Query-length guard: `open_x_search('q'*101)` raised `ValueError: Search query must be 1-100 printable characters.` **before any device command**; foreground unchanged afterward.
3. Search navigation with the valid query `TracePurge multi-pass file shredder` succeeded; the returned hierarchy showed the real Top/Latest tab row (Top `selected=true`, Latest `selected=false`).
4. Post-fix `select_latest_tab()` returned `{'verified': True, 'reason': None, 'tabs': ['top','latest','people','media','lists'], 'attempts': 1, 'tapped': True}`; the guarded tap was dispatched only after the tab row was positively identified.
5. Root-cause confirmation: three consecutive `capture_ui_hierarchy()` calls on the same screen produced 2 hierarchies without the tab row and 1 with it (`latest selected=true`), directly proving the transient-capture race.
6. Orientation after the checks: `accelerometer_rotation=0`, `user_rotation=0`, `cmd window user-rotation = lock 0`.
7. Keyboard settings were not read or modified; no unrelated Android setting changed.

No device check involved publishing, drafts, or taps outside the verified X Latest control.

---

## 5. Exact query-length validation results

- `automation_runner.build_topic_config()` output for the archived 147-character AI-tools query is now ≤100 characters, contains the specific topic intent (`tracepurge` in the regression fixture), and no longer carries `-filter:retweets`.
- `x_collection.run_collection_session()` rejects any empty or >100-character query before calling `ac.open_x_search`; the rejection is recorded in `report["errors"]` as `search query too long (N chars); skipped: …` without secrets.
- Valid queries are dispatched unchanged (all recorded `open_x_search` calls use the exact query string).
- Real device: overlength query rejected locally with zero device commands.

---

## 6. Latest verification evidence and remaining limitation

Positive verification is mandatory and unchanged: `select_latest_tab()` requires the strict Top+Latest tab row from the hierarchy, reads selection from the wrapper node sharing the tab bounds, never accepts Top as Latest, and taps only via the foreground-guarded input path.

Device result: `verified=True` with Latest selected in the hierarchy after the bounded retry fix. The remaining limitation is environmental: hierarchy dumps can transiently omit the tab row; the fix now retries within the existing bounded budget, and the outer orchestrator still has its separate bounded navigation retry. If the row never appears, the function returns `LATEST_TAB_NOT_FOUND` after bounded attempts with zero blind taps — by design.

---

## 7. Foreground and orientation safeguards

- All X input commands continue through `android_control._guarded_input`, which calls `foreground_guard.validate_foreground` immediately before dispatch and dispatches zero commands on Termux/keyboard/overlay/unknown foreground.
- The new Latest retry path does not tap on missing-row captures; it only re-captures with a short sleep.
- Orientation remained locked (`0`, `0`, `lock 0`) after device verification; auto-rotate was not enabled.

---

## 8. Git/worktree and preservation results

- Initial: 73 status entries, staged 0. Final: 74 status entries, staged 0 (the last addition is this report; tracked modifications are the four production modules listed above, and new tests are untracked and preserve earlier work).
- No reset, clean, stash, stage, commit, push, or overwrite of unrelated work.
- Protected hashes verified unchanged before and after:
  - `captured_posts.json` `c8106449…d0a95`
  - `latest_trends.json` `a426227b…72c9`
  - `publishing_records.json` `15727e6d…bf91`
  - `publishing_records.json.initialized` `802aabf5…936a`
- Publishing records: 27 FAILED / 0 PUBLISHED / 0 IN_PROGRESS / 0 UNCERTAIN. No `live_publish_reservation.json`.

---

## 9. Scope confirmation

No research, content generation, image generation, approval-stage execution, draft, Publish tap, live publisher call, scheduler trigger, or publishing-configuration change occurred. The one-time live-test authorization remains unconsumed. The three historical blocked candidates were not modified, and no approval status was changed.

Specialists used (all actual harness agents, all completed): Research & Evidence (`general`, `ses_df63cf875ffej1RuP3XKBnIvzs`) for Issue 1; Android Automation (`general`, `ses_df63cf873ffeiIilEPtjf17gIc`) for Issue 3. Main agent handled Issue 2 and integration. ECC skills applied: `tdd-workflow`, `verification-loop`, `python-testing`, `security-review`, `automation-audit-ops` (canonical instructions read earlier in this session). No skill or agent usage is claimed beyond what ran.
