# FINAL X COLLECTION AND SAFETY REPORT — 2026-11-23

Repository: `~/SocialAI-Zero` · Harness: ECC Universal Harness v2.2.3 · Device: Redmi Note 9S (Android 13 / SDK 33) via Shizuku `rish`

**Scope statement.** No live publishing occurred at any point: no Publish tap, no draft, no real post, no like/repost/reply/follow/bookmark. Nothing was staged, committed, pushed, reset, cleaned, or reverted. All production data files are byte-identical to the pre-task baseline.

---

## 1. LIVE-READINESS DECISION

| Track | Decision | Basis |
|---|---|---|
| **X collection (read-only)** | **READY — limited live operation, with the conditions in §14** | Real-device end-to-end run of the new orchestration: search deep-link → Latest tapped and verified from the hierarchy → extraction → validation → ranking, with candidates matched back to their hierarchy evidence. All 522 tests green; 20/20 Part J dry-run checks pass. |
| **Publishing (live)** | **NOT READY — and not authorized** | G1/G2/G3 hardening is implemented and tested (210 publishing-safety tests), but this task explicitly does not authorize a live run, no live reservation exists, and no live-publishing code path has ever been exercised against the real publishing boundary. A live run requires separate explicit authorization plus the normal verification/evidence/approval/eligibility gates. |

No blocking defect was found in the X collection path during device validation. The remaining limitations (transient Shizuku timeouts, non-expandable inline "Show more", conservative OCR fallback) are listed in §14.

---

## 2. ECC HARNESS, SKILLS ACTUALLY READ, AGENTS ACTUALLY USED (Part A)

### 2.1 Discovery

- ECC located at `~/ECC` (version confirmed in `~/ECC/README.md`: `npx ecc-universal@2.2.3 setup`).
- Canonical installed skills: `~/ECC/.agents/skills/` (39 skills).
- Installed agent definitions: `~/ECC/agents/` (72 agents) and `~/.config/opencode/agents/` (mirrored subset).

### 2.2 Skills actually read (with honest depth)

| Skill | Depth | What it changed in this work |
|---|---|---|
| `verification-loop` | in depth | Every claim in this report is backed by a command result or an evidence file under `output/audit_2026-11-23/`; hashes/status re-verified after all changes. |
| `tdd-workflow` (first 120 lines) | in depth | Failing-test-first cycle used for every product defect (§11). |
| `security-review` | headings | Informed the G3 adversarial test matrix (traversal, absolute, symlink, TOCTOU, type confusion) and the fail-closed framing of G1/G2. |
| `agent-introspection-debugging` | read | Basis for documenting actual vs. requested agent roles instead of inventing usage (§2.3). |
| `e2e-testing` | `## Flaky Test Patterns` + `## Artifact Management` sections | Playwright/web-oriented and therefore **not directly applicable**; only its general principles were applied: wait for a specific condition instead of a fixed sleep (Latest verified from the hierarchy, loading-wait recheck), wait for stability before tapping (screen-stability check), and persist artifacts (archived hierarchy XML + screenshots). |
| `module-regression` | headings | Informed keeping every changed behavior pinned by an explicit regression test rather than prose. |
| `test-collaboration` | headings | Informed converting each observed bug into a named regression test (§11) instead of ad-hoc assertions. |

No skill exists in this installation for **Android automation** or **production audit** as such; those areas were covered by direct investigation (`verification-loop` + `security-review` patterns applied manually) and are reported as such rather than attributed to a skill that was not read.

### 2.3 Agents actually used and outcomes

| Requested role | What actually ran | Outcome |
|---|---|---|
| X collection architecture and Android interaction | Harness subagent `code-explorer` (session `ses_df775206affeF2buSXIXeO2gGV`) | Independent architecture audit of the collection path; its findings matched and extended the root-cause report (§4). |
| Publishing safety and security | Harness subagent `security-reviewer` (session `ses_df7750b04ffeNP5Yqp6WwMvO9P`) | Independent G1–G3 audit; produced the records-writer inventory, the lexical-containment finding in `path_safety`, and the lock-ordering design. |
| OCR and post extraction reliability | **No matching agent role exists** in `~/ECC/agents/` (72 agents; no OCR/post-extraction agent) → **direct investigation** | Real OCR-vs-hierarchy comparison on device evidence: OCR found **1 of 2** posts with a garbled author (`Ben &% @bensenescu - 5d o}`) and 0 expansion candidates; the hierarchy found both posts with correct attribution. This is the evidence for hierarchy-first extraction (§9, §12.2). |
| Candidate screening and ranking | **No matching agent role exists** → **direct investigation** | Ranking implemented and pinned by tests (`RankingTests`: useful post outranks sensational post with high likes; missing timestamp neutral, never invented). |
| Independent QA | Closest available role: harness subagent `code-reviewer` (session `ses_df722c89effexUV6ANmCdnAtwJ`), launched for an independent read-only review of the changed files; plus the deterministic Part J dry run as a scripted second pass | See §20 for its findings and disposition. |

**Limitation (stated, not hidden):** the ECC installation's own agent *files* exist, but the harness exposes its own typed subagent roster; roles were mapped to the closest available harness agent or, when no such role exists, performed by direct investigation. No agent usage is claimed that did not happen.

---

## 3. PRESERVATION BASELINE (Part A2)

Recorded before any modification (`output/audit_2026-11-23/`):

- `git_status_before.txt` — 38 entries (14 modified, rest untracked); `git_diff_stat_before.txt`.
- `protected_hashes_before.txt` — 4 protected files hashed; publishing records: **27 records, all `FAILED`, 0 `PUBLISHED`**; `output/trends/captured_posts.json` held the 3 historical blocked candidates.
- No reset/clean/revert/stage/commit/push was performed at any time. Final verification: **0 staged files**, `git stash list` empty, branch `main` still at baseline commit `1ff3ae3 SOCIALAI ZERO - VERIFIED PRE-DEVELOPMENT BASELINE`.

---

## 4. ROOT CAUSES OF THE OLD X COLLECTION FAILURES (Part B)

Full report: `output/audit_2026-11-23/X_COLLECTION_ROOT_CAUSES.md`. Ranked summary:

1. **No targeted acquisition at all** — no search field tap, no query entry, no Latest-tab logic anywhere; the system OCR'd whatever algorithmic "For you" feed X opened on. Dominant cause of noise (failure modes 1–4).
2. **App relaunch on every scroll** + fixed sleeps + hardcoded swipe coordinates, and **no new-content / duplicate-screen detection** — feed resets and loading screens were indistinguishable from progress; up to 50 identical screens could be "scanned" (modes 5, 6, 13, 14, 18, 19).
3. **OCR-only post segmentation keyed on a fragile author-line pattern** — one misread handle/age merges two posts or misattributes author/text; no separate timestamp field; engagement never extracted; quoted posts split into standalone posts (modes 7–11, 15, 16).
4. **Exact-string `(author, text)` dedup and candidate_id** — OCR noise plus changing relative ages ("3h"→"4h") guarantee cross-session duplicates (modes 13, 20).
5. **Dark-mode-only media filter** — on a light theme every row qualified as "media" and all OCR words were deleted → silent zero posts (mode 15).
6. **Early stop on the first ≥35-score post** and a weak ad gate (`AD_TERMS` misses X's "Ad"/"Promoted") — sessions ended on borderline junk; a first-party ad became a candidate (modes 17, 18).
7. **Incomplete posts treated as complete** — edge-cropped posts saved with no completeness flag; long-post text cut at the Show more line (mode 12, 15).
8. **Stale/heterogeneous persistence** — schema drift in `captured_posts.json`, single overwriting `latest_screen.png` so saved hashes could not be re-audited (mode 20).
9. **Dead timeout handler** (`except subprocess.TimeoutExpired` never fires because `_run_rish` converts timeouts to `RuntimeError`) — a scroll timeout crashed the session.
10. **No collection budget or reporting** — nothing recorded topics/queries/screens/rejections, so "no suitable posts" could not be distinguished from "budget reached".

OCR was compared with the Android UI capability rather than assumed: `capture_ui_hierarchy` already existed and was battle-tested in the Meta publisher, but was **never used for X extraction**. That is the central architectural defect this task fixed.

---

## 5. NEW X COLLECTION WORKFLOW (Parts C/F)

Entry point: `x_collection.run_collection_session()` (CLI: `python3 x_collection.py [--duration … --max-screens-per-query … --min-target … --max-total … --no-save --resume --review]`).

```
topic (screen_analyzer.CATEGORIES key)
  └─ queries = [primary] + bounded alternatives        (X_MAX_QUERIES_PER_TOPIC, default 3)
       ├─ open_x_search(query)      → X search intent, wait for tab-bar evidence
       ├─ select_latest_tab()       → tap Latest, VERIFY selected=true from hierarchy
       │     └─ not verified → one safe navigation retry, then abandon query (no collection)
       ├─ per screen (X_MAX_SCREENS_PER_QUERY, default 8):
       │     ├─ archive screenshot + hierarchy XML (raw evidence)
       │     ├─ extract hierarchy-first (X_MAX_EXTRACTION_RETRIES, default 2) → OCR fallback if empty
       │     ├─ dedup (fingerprint) → validate → screen → rank
       │     ├─ stop when target/max candidates reached (X_MIN_TARGET_CANDIDATES / X_MAX_TOTAL_CANDIDATES)
       │     └─ else scroll (no relaunch) → change detection:
       │           changed → process new screen
       │           unchanged → wait, re-capture, recheck; unchanged again → count;
       │                       X_MAX_UNCHANGED_SCREENS (2) → results_exhausted → next query
       └─ budget check every step (X_MAX_DURATION_SECONDS, default 180)
report: topics/queries/screens/posts/rejections/extraction failures/search retries/
        duplicates/repeated screens/Latest verification/exhausted-vs-budget/target met
```

Budget knobs follow the existing env-var convention (`X_MAX_DURATION_SECONDS`, `X_MAX_SCREENS_PER_QUERY`, `X_MAX_QUERIES_PER_TOPIC`, `X_MAX_EXTRACTION_RETRIES`, `X_MIN_TARGET_CANDIDATES`, `X_MAX_TOTAL_CANDIDATES`, `X_MAX_UNCHANGED_SCREENS`, `X_MAX_SEARCH_RETRIES`), all validated positive integers.

**Continued search / query rotation:** a poor screen never ends the session — the session scrolls, waits out loading states, changes detection is signature-based, and when a feed stops changing the query is marked *results exhausted* and the alternative query runs; when queries are exhausted the next topic runs. One failed query/topic is caught (bounded retries + error recording) and cannot corrupt the session. Safe resume: `--resume` skips completed queries and loads previously seen fingerprints from `collection_state.json`.

**Exhausted vs. budget (never conflated):** `results_exhausted_queries[]` and `budget_reached` are separate fields; `target_met` is separate again. The report never contains a "no suitable posts" claim (a test asserts `assertNotIn("no_suitable_posts", report)`).

**Repeated screens are not re-processed:** a scroll that reports no change, followed by an unchanged recheck, skips re-archiving/re-extraction/re-validation of identical content and increments `repeated_screens_skipped`; it is still bounded by `X_MAX_UNCHANGED_SCREENS` before the query is declared exhausted (§11 defect 2).

---

## 6. LATEST-TAB VERIFICATION BEHAVIOR (Part C2)

`android_control.find_search_tabs()` / `select_latest_tab()`:

- Tabs are read from the **actual UI hierarchy** (`content-desc`/`text` + wrapper `selected` state), never from fixed coordinates.
- Latest is tapped only if not already selected, then **re-read and required to report `selected=true`** before any post is collected.
- Return contract: `{"verified": bool, "reason": LATEST_TAB_NOT_FOUND | LATEST_SELECTION_NOT_VERIFIED | None, "tabs": [...], "attempts": n, "tapped": bool}`.
- On failure the collector does one safe re-navigation retry and then **abandons the query with zero collection** and records `latest_verification_failures` — it never claims Latest when it could not verify it.

Device facts that shaped this: the search tab bar exposes `Top / Latest / People / Media / Lists` with `selected="true"` on the wrapper node; the URL parameter `f=live` was **ignored** by the app (Top stayed selected), so Latest must be tapped and verified. Duplicate tab entries appear in the raw list (wrapper + child nodes); selection is taken from the node that reports `selected`.

---

## 7. POST EXTRACTION SCHEMA AND VALIDATION (Parts C4/D)

`post_detector.extract_posts_from_hierarchy()` produces one record per detected post container:

| Field group | Fields |
|---|---|
| Identity | `author_name`, `author_handle`, `author` (composed), `status_id`, `post_url` (explicit `None` when unavailable — never invented) |
| Content | `text` (original, never an AI summary), `quoted_post` (separate object, relationship preserved, text never merged), `show_more` |
| Timing | `timestamp_display` as rendered; `collected_at` (added by the collector) |
| Engagement | per-metric dicts from the hierarchy `content-desc` (Reply/Repost/Like/Impressions) with `source` + `status`; otherwise `pd._engagement_unavailable()` — never a guessed number |
| Media/ad | `media_type`, `is_ad` (X "Ad"/"Promoted" markers), `is_likely_spam` |
| Provenance | `extraction_source` (`hierarchy` | `ocr_fallback`), `author_association` (`trusted` | `uncertain`), `screen_region` |
| Session | `search_topic`, `search_query` (exact query preserved per post), `latest_verified`, `expanded`, `fingerprint`, `screenshot_sha256`, `screenshot_reference`, `hierarchy_evidence` |
| Screening/ranking | `categories`, `matched_terms`, `relevance_score`, `score_type`, `strong_matches`, `context_matches`, `word_count`, `is_likely_ad`, `is_likely_spam`, `local_decision`, `rank_score`, `rank_breakdown`, `rank_explanation` |
| Gates | `completeness` (`COMPLETE`/`TRUNCATED`/`INCOMPLETE`/`UNKNOWN`), `validation_status`, `rejection_reasons`, `ai_review_status` |

**Validation gates (`validate_post_record`)** — a record becomes a candidate only if status is `VALID`:

- `REJECTED` reasons: `NO_POST_BOUNDARY`, `NO_TEXT`, `NO_SOURCE_EVIDENCE` (needs screenshot hash **or** hierarchy evidence), `PROMOTED_AD`, `SPAM`, `INCOMPLETE_POST`, `NOT_RELEVANT_TO_TOPIC`.
- `NEEDS_REVIEW` reasons: `TRUNCATED_POST`, `COMPLETENESS_UNKNOWN`, `UNCERTAIN_AUTHOR_ASSOCIATION`.
- Anything not `VALID` is written to the **separate** rejected/needs-review store (`output/trends/rejected_extractions.json`) — never promoted, never silently dropped. Links/media alone are never a rejection reason.

**Duplicate detection:** `post_fingerprint()` prefers `id:` for a stable status id, otherwise `fp:` from a sha256 of `[normalized author, normalized text]` (lowercase, whitespace collapsed, trailing "show more" removed) so OCR case/spacing noise does not split identities and two genuinely different posts are not merged. Dedup runs across screens, queries, topics, and sessions (`historical_fingerprints()` reads the existing candidate store; `collection_state.json` stores seen fingerprints). Duplicate counts are reported.

**OCR fallback** is conservative by construction: author/timestamp stay `None`, engagement is explicitly unavailable, `author_association="uncertain"`, `extraction_source="ocr_fallback"`, and cropped regions are `INCOMPLETE` → such records land in NEEDS_REVIEW/REJECTED rather than being promoted.

---

## 8. SHOW MORE / VIEW MORE (Part C5)

Preserved rules (existing, still pinned by 9 tests in `tests/test_show_more_rule.py` + hierarchy tests):

- Only the **exact** `Show more` control is expandable; adjacency + confidence ≥ 70 + same line required on the OCR path.
- **`View more` is a false positive and is never an expansion control** (tested for `View more`, `view more`, `VIEW MORE`); it remains in post text where the hierarchy does not carry it separately.
- A mid-sentence "Show more details …" is content, not a control.

**New finding from real device evidence (defect fixed this session):** X sometimes renders the truncation control **inline at the end of the post's own text node** (`. Show more`), with no separate node. Previously this leaked `Show more` into the post text and marked the post `COMPLETE`, so a truncated post passed validation as a full post. Now:

- the exact trailing marker is stripped (case/spacing-insensitive, trailing-only — "View more" and mid-sentence text untouched),
- `completeness = "TRUNCATED"` → validation returns `NEEDS_REVIEW` / `TRUNCATED_POST`,
- `show_more` is recorded as `{"text": "Show more", "source": "hierarchy-inline", "tap_available": false, "reason": …}` with **no coordinates** — the expansion path requires `left/top/right/bottom/center_x/center_y/confidence` and therefore **fails closed** instead of tapping the middle of a paragraph.

An inline control cannot be safely tapped from hierarchy evidence (there are no sub-node bounds), and on the real screenshot the OCR path did not even detect that post — so no blind tap was attempted. The post is recorded as truncated and stays out of the candidate set, which is exactly the required behavior ("if expansion fails, record the post as incomplete; do not treat it as a fully extracted candidate").

---

## 9. CANDIDATE RANKING METHOD (Part E)

`rank_candidate()` returns `{"rank_score", "breakdown", "explanation"}` — every candidate carries a human-readable justification.

| Signal | Weight / cap |
|---|---|
| Topic relevance (`classify_text` score) | ×0.45 (dominant) |
| Recency (parsed from displayed age; missing age = neutral 3, never invented) | up to 15 |
| Completeness (`COMPLETE` 10 / `TRUNCATED` 4 / else 0) | up to 10 |
| Information value (≥12 words, numbers, links) | up to 10 |
| Evidence potential (link, study/report/benchmark wording, quoted post, media) | up to 10 |
| Source credibility (verified badge only; otherwise "not assessable") | 3 |
| Engagement (likes/views, parsed K/M/B) | **capped at 5** — optional signal |
| Quality penalty | sensational patterns −8 each, ALL-CAPS −6, engagement bait −20, ad −30, spam −30 |

Consequences: a high-like post cannot outrank a more relevant/complete/information-dense post (pinned by `test_useful_post_outranks_sensational_high_likes`); ads, spam, bait, and sensationalism are actively penalized; totals clamp to 0–100. **No established threshold was changed** (`THRESHOLD = 35` untouched) — thresholds were not relaxed to inflate counts. Screening vocabulary (`screen_analyzer.CATEGORIES`) was reviewed against the 7 configured topics and is used both for screening and for the word-level relevance gate. The three historical blocked candidates were not pushed through screening or approval; their file hash is unchanged (§13).

---

## 10. PUBLISHING SAFETY BLOCKERS (Part G) — kept isolated from X changes

### G1 — Global one-post live limit

`publishing/live_publish_limit.py`: durable reservation file `live_publish_reservation.json` beside the publishing records, written **before any Android publishing interaction**, under a bounded exclusive `flock`.

Evidence (`tests/test_live_publish_limit.py`, **16 tests OK** + Part J checks):

- sequential, **concurrent (multi-process, exactly one winner)**, killed-process, exception, corrupt-state (fails closed, file preserved), missing-state (fresh install allows the first reservation), dry-run, and integration scenarios.
- Any existing reservation — regardless of status — blocks later attempts; a `FAILED_UNRESOLVED`/`UNCERTAIN` outcome **never** releases the slot; only `reconcile_reservation(candidate_id, confirm=True)` frees it (archiving history first).
- Enforced in **both** paths: `meta_business_suite_publisher` (reserve before Android interaction, settle on every outcome) and `publish_manager.publish_candidate` (reserve only when publishing is enabled **and** not dry-run).
- Part J dry run on an isolated records file: reserve A → OK; reserve B → `LIVE_LIMIT_ALREADY_RESERVED`; re-reserve A → blocked; mark FAILED_UNRESOLVED → still blocked; unconfirmed reconcile → refused; confirmed reconcile → freed, B then allowed. Dry run with `PUBLISHING_ENABLED=1` + `PUBLISHING_DRY_RUN=1` created **no reservation file** and never instantiated a publisher.
- Production: **no `live_publish_reservation.json` exists** in `output/publishing/` (checked in Part J).

### G2 — Cross-process publishing-record concurrency

`publishing/meta_business_suite_publisher._records_lock()` context manager (bounded `flock`, fail-closed `PublishingRecordsUnavailable`), fsync + atomic `os.replace`.

Evidence (`tests/test_publishing_records_concurrency.py`, **6 tests OK**, using **real separate processes**):

- 30 concurrent appends from independent processes → all 30 records preserved (no lost update).
- Unreadable/corrupt records file → fail closed (no clobbering).
- Bounded lock acquisition; lock released on every path.
- Lock ordering documented and enforced: candidate lock → (records lock **or** live-limit lock); records lock and live-limit lock are never held together → no deadlock.
- Existing records preserved (hash unchanged, §13).
- Audit coverage: every reader/writer of `output/publishing/publishing_records.json` goes through the lock; a retargeted failure-injection test (`test_record_publishing_returns_false_on_write_failure`) now injects ENOSPC at the durability point (`os.fsync`) instead of the old `write_text`, keeping the same scenario.

### G3 — Secure attachment and caption paths

Shared helper `publishing/path_safety.resolve_within()` used by `meta_business_suite_attachment.py` and `meta_business_suite_caption.py`; candidate dir resolved within the pinned content output root, and the **resolved canonical path** is what downstream code opens (TOCTOU-safe).

Evidence (`tests/test_path_containment_security.py`, **21 tests OK**): parent-directory traversal (`../`), absolute paths outside the candidate directory, **symlink escapes** (platform-supported symlink tests), symlinked candidate root, directories where a regular file is required, missing files, unexpected file types, null-byte/None candidate-id bypass → `INVALID_CANDIDATE` with no bypass, and valid existing candidate layouts still accepted.

**Bonus defect fixed (found during the security pass):** `publish_manager.py` passed Instagram caption/token **positionally in the wrong order**; now keyword arguments, with a test asserting the real call signature.

---

## 11. TDD CYCLE AND DEFECTS FIXED (Part H)

Every product defect below followed: failing test first → confirmed it failed for the expected reason → smallest correct change → focused tests → regression tests → full suite. No test was skipped, deleted, or weakened to get green.

| # | Defect | Failing test (first) | Fix | Result |
|---|---|---|---|---|
| 1 | `capture_ui_hierarchy` read truncated rish output (rish truncates the **start** of large XML dumps — live-confirmed) | `tests/test_x_hierarchy_capture.py` (5) | read the freshly dumped shared-storage file | 5 OK |
| 2 | `scroll_x_and_capture` relaunched X on every scroll → feed reset → repeated screens | orientation/scroll contract test updated to the new no-relaunch contract (documented as a **fixed contract**, not a weakened assertion) | relaunch only for launch, never for scroll | suite green |
| 3 | Relevance gate required full phrases → concise relevant posts rejected | collection session tests | word-level `topic_terms` gate (screening-score gate still applies) | 20 OK |
| 4 | Dead `except subprocess.TimeoutExpired` in `x_session` | `test_scroll_rish_timeout_stops_session` | also catch `RuntimeError` | `tests.test_x_session_flow` 13 OK |
| 5 | G1/G2/G3 safety blockers (§10) | written before each implementation | new modules + integration | 21 + 6 + 16 OK |
| 6 | Instagram caption/token positional swap | signature-asserting test | keyword arguments | OK |
| 7 | **Inline trailing `Show more`**: text polluted, post reported `COMPLETE`, truncated post promoted as VALID (found by real device evidence, §8) | 4 new tests in `tests/test_x_post_extraction.py`, first run: `FAIL … 'Body text ending here. Show more' != 'Body text ending here.'` | trailing-only strip + `TRUNCATED` + non-tappable marker | 29 OK; verified against the real archived hierarchy (post now `NEEDS_REVIEW`/`TRUNCATED_POST`, text clean) |
| 8 | **Unchanged repeated screen fully re-processed** (double-counted posts, duplicate archives) — surfaced by the Part J dry run | `test_unchanged_screen_is_not_reprocessed`, first run: `AssertionError: 4 != 1` | `repeated_screen` / `last_processed_signature` / `previous_screen_unchanged` guard, new `repeated_screens_skipped` counter | 20 OK; Part J `posts_detected` 11 → 7 with `repeated_screens_skipped: 2` |

Evidence-tooling defects also fixed (not product code, but they produced false readings): the auto-rotate measurement parser mis-read a grep-coalesced `mUserRotationMode` line as "not LOCKED" (corrected, re-measured), and the candidate↔hierarchy matcher compared raw XML entities against decoded text (corrected with `html.unescape`, re-checked).

---

## 12. ACTUAL ANDROID VALIDATION EVIDENCE (Part I)

All evidence under `output/audit_2026-11-23/device_evidence/`. Read-only with respect to posts: navigation, search, Latest tab, scrolling, expansion analysis — **no likes, reposts, replies, follows, bookmarks, or publishing**.

### 12.1 Bounded live collection run (`bounded_collection_run.{json,md}`)

Real `run_collection_session` on the device, `save=False` (nothing persisted to production stores), budget: 90 s / 2 screens / 1 query / target 3 / max 3:

| Metric | Value |
|---|---|
| Topics attempted / queries attempted | 1 / 1 (`Software Engineering` → "open source project released") |
| Latest verified | **1 query, 0 failures** |
| Screens inspected / posts detected / extraction failures | 1 / 2 / 0 |
| Candidates collected (both `VALID`, ranked 51.8 / 50.2) | 2 |
| Duplicates / rejections | 0 / 0 |
| Search retries / errors | 1 / scroll hit a **transient Shizuku timeout**, recorded as an error; the session continued safely and reported `budget_reached: false`, `target_met: false` |
| Elapsed | 33.9 s (well inside budget) |

The run did **not** claim "no suitable posts": it reported the actual state (target not met, budget not reached, one scroll error).

### 12.2 Latest, scrolling, boundaries, candidate↔evidence match (`screen_and_match_checks.{json,md}`)

- Tabs observed: `top, latest, people, media, lists` → Latest **tapped (`tapped: true`) and verified on attempt 1**.
- Screen A: 2 posts (correct author/handle/timestamp/engagement attribution). Screen B after scroll: 2 **different** posts, 2 new fingerprints, `signature_changed: true`, `scroll_revealed_new_results: true`, `repeated_screen: false`.
- Loading race observed live: an immediate capture right after the tab bar appeared yielded **0 posts** (root cause #5), and the bounded wait/scroll then produced content — exactly the behavior the extraction-retry loop is designed to absorb.
- **Candidate data matches the visible post**: for both collected candidates the text prefix and handle were found verbatim in the archived hierarchy evidence (`text_prefix_found_in_hierarchy: true`, `handle_found_in_hierarchy: true`).

### 12.3 Show more / View more on real evidence (`show_more_device_audit.{json,md}`)

- Real hierarchy: **0** standalone `Show more` nodes, **0** `View more` nodes, **1** inline trailing `Show more`.
- After the fix: that post → `TRUNCATED`, `NEEDS_REVIEW`, `TRUNCATED_POST`, `control_tap_ready: false`; the other post → `VALID`.
- OCR vs hierarchy on the same screenshot: hierarchy **2** posts with clean authors (`Ben @bensenescu`, `Lukas Ziegler @lukas_m_ziegler`); OCR **1** post with a garbled author (`Ben &% @bensenescu - 5d o}`) and **0** expansion candidates → hierarchy-first confirmed, OCR kept only as a conservative fallback.
- **No accidental tap on `View more`**: no expansion tap was performed at all (the only device taps in this work were the Latest tab and navigation), and the rules are pinned by deterministic tests.

### 12.4 Timed auto-rotate measurement (`auto_rotate_measurement.{json,md}`)

Script `measure_auto_rotate.py`; samples at **0 / 0.5 / 1 / 2 / 5 / 9 / 12 / 20 s** after each app switch, reading `settings get system accelerometer_rotation`, `settings get system user_rotation`, `wm user-rotation`, `mUserRotationMode`, the display rotation from `dumpsys window`, and `mCurrentFocus` (proof the switch happened).

| Scenario | Result |
|---|---|
| Baseline (device as found, before touching anything) | `accelerometer_rotation=0`, `user_rotation=0`, `wm user-rotation lock 0`, `USER_ROTATION_LOCKED`, `ROTATION_0` |
| Lock applied (`ensure_auto_rotate_disabled`) | verified `0`/`0` + WMS lock, attempt 1 |
| Switch → X search (focus = `com.twitter.android/…MainActivity`, confirmed) | **8/8 samples stable**: `0`, `0`, `USER_ROTATION_LOCKED`, `ROTATION_0` |
| Switch → Home (focus = `com.android.launcher3/…`, confirmed) | **8/8 samples stable**: `0`, `0`, `USER_ROTATION_LOCKED`, `ROTATION_0` |

**Orientation is stable across app switching for the full 20 s window in both scenarios → NOT a live-readiness blocker.** Honest caveat: the ROM's clean-boot default was not re-measured (a prior session had already applied the lock), so the baseline reflects the device as found.

---

## 13. PRODUCTION DATA: HASHES BEFORE AND AFTER, GIT STATUS (Parts A2/K)

### Hashes (`sha256`, `output/audit_2026-11-23/protected_hashes_{before,after}.txt`)

| File | Before | After | Result |
|---|---|---|---|
| `output/trends/captured_posts.json` | `c8106449f7175da2ca6e3ffcbe59dcac6539d202eb70460b2247c1f3fd8d0a95` | `c8106449…d0a95` | **identical** (3 historical blocked candidates untouched, statuses unchanged) |
| `output/trends/latest_trends.json` | `a426227b6611ec94bd3086f853dab39012018c3839c310f614a37241717202c9` | `a426227b…02c9` | **identical** |
| `output/publishing/publishing_records.json` | `15727e6d915859b196fcbbb2b67b9dd0ff1cd3ff66ff7d977640dbd97004bf91` | `15727e6d…bf91` | **identical** — 27 records, **all `FAILED`, 0 `PUBLISHED`** |
| `output/publishing/publishing_records.json.initialized` | `802aabf5559e78825cdb13fe94fdc2255aa902187cbe5157f15102d4e699936a` | `802aabf5…936a` | **identical** |

Additionally: **no** `live_publish_reservation.json` exists in `output/publishing/`.

### Git status

| | Before | After |
|---|---|---|
| Status entries | 38 (14 modified + untracked) | 47 (new audit/evidence artifacts, unchanged-by-design production tree) |
| Tracked diff | — | `17 files changed, 2175 insertions(+), 122 deletions(-)` |
| Staged | 0 | **0** (`git diff --cached --name-only` empty) |
| Commits / pushes / stashes | none | **none** — branch `main` still at `1ff3ae3`, `git stash list` empty |
| `git diff --check` | clean | **clean** (no whitespace errors) |

Artifacts written by this task (all new/untracked, none overwriting production data): `output/audit_2026-11-23/**` (baselines, root causes, dry run, device evidence incl. scripts and JSON/MD results), new test modules, `publishing/` modules, `x_collection.py`, plus modified `android_control.py`, `post_detector.py`, `x_session.py`.

---

## 14. FULL VERIFICATION RESULTS (Part K) — exact counts

| Suite / group | Command | Result |
|---|---|---|
| **Full suite** | `python3 -m unittest discover -s tests` | **`Ran 522 tests … OK`** (exit 0) |
| X collection group (session, extraction, navigation, hierarchy capture, session flow, capture round-trip, show-more rule) | 7 modules | **`Ran 114 tests … OK`** |
| Publishing safety group (live limit, concurrency, path security, meta publishing/publisher/attachment/caption/android) | 8 modules | **`Ran 217 tests … OK`** |
| Android orientation | `tests.test_android_control_orientation` | **`Ran 43 tests … OK`** |
| Integration / E2E-style pipeline | `test_pipeline_integration`, `test_integration_config`, `test_pipeline_modes` | **`Ran 23 tests … OK`** |
| Android dry-run/control | `tests.test_android_control_dry_run` | **`Ran 7 tests … OK`** |
| New/changed suites individually | path containment **23** · records concurrency **6** · live limit **18** · hierarchy capture **9** · search navigation **20** · post extraction **29** · collection session **32** · show-more rule **9** · session flow **13** | all **OK** |
| Byte-compilation | `python3 -m compileall .` | **exit 0**, no output |
| Whitespace/patch integrity | `git diff --check` | **exit 0** |
| Lint / type tools | `ruff`, `pyright`, `pylint`, `flake8`, `mypy` | **none installed in this environment** — no lint/type gate could be run (stated as a limitation, not skipped silently) |

No test was weakened or skipped to obtain a green result. Mocked-Android tests are labeled as such everywhere; they are **not** claimed as proof of real UI behavior — real UI claims come only from §12 device evidence.

---

## 15. FULL DRY RUN (Part J)

Artifact: `output/audit_2026-11-23/dry_run_part_j.{json,md}` — **20/20 checks PASS.**

| Check | Result |
|---|---|
| Poor X results trigger continued searching | PASS (scroll called ≥3×, primary query marked exhausted) |
| Alternative queries attempted | PASS (primary → alternative, in order) |
| Valid post passes extraction and screening | PASS (synthetic fixture + real device hierarchy post, both ranked with explanations) |
| Invalid/incomplete post rejected | PASS (`PROMOTED_AD: 1`, `NOT_RELEVANT_TO_TOPIC: 1`, `TRUNCATED_POST: 1`) |
| Duplicate posts not promoted twice | PASS (`duplicates_skipped: 2`, candidate fingerprints unique) |
| Only eligible candidates reach downstream | PASS (all candidates `VALID`, no `TRUNCATED` candidate) |
| Budget reporting not mislabelled | PASS (`budget_reached: false`, `target_met: false`, both queries in `results_exhausted_queries`) |
| Latest verified for every query | PASS (2 verified, 0 failures) |
| No real device command executed | PASS (`_run_rish` patched to raise; 0 calls reached it) |
| Downstream review/approval | PASS (real `check_content_approval`; only valid candidates processed) |
| G1 dry run consumes no reservation / never publishes | PASS (no reservation file; publishers raise if instantiated; statuses `DRY_RUN`) |
| G1 one-post limit mechanics (6 checks) | PASS (§10) |
| No live reservation in production | PASS |
| Production hashes unchanged | PASS (4/4) |
| No production record marked `PUBLISHED` | PASS (27 records, 0 `PUBLISHED`) |

**Ran for real (12):** `x_collection.run_collection_session`, `post_detector.extract_posts_from_hierarchy` / `validate_post_record` / `post_fingerprint`, `screen_analyzer.classify_text`, `x_collection.rank_candidate`, `android_control.hierarchy_content_signature` (real XML parser), real device hierarchy/screenshot archives as fixtures, `x_collection.review_collected_candidates`, `ai.content_approval.check_content_approval`, `publishing.live_publish_limit`, `publish_manager.publish_candidate` (dry-run branch).

**Mocked (13) — external or irreversible boundaries only:** the seven `android_control` device-I/O functions (scripted) with `_run_rish` raising on any real command, `ai.trend_reviewer.review_post` (external Gemini API), `research.research_agent.research_topic` (external network), `FacebookPublisher` / `InstagramPublisher` (raise if instantiated), `ai.content_generator.CANDIDATE_FILE` and `publish_manager.BASE_DIR` redirected to a temp directory.

**Live actions: 0 publish taps, 0 drafts, 0 real posts, 0 device commands, 0 image-generation starts.** Content approval, research, and image generation were never started for extraction failures or rejected candidates; no gate was bypassed.

---

## 16. BEFORE / AFTER METRICS (where comparable)

| Metric (same real device evidence) | Before | After |
|---|---|---|
| Extraction recall on the archived search screenshot (OCR path vs hierarchy path) | OCR: **1/2** posts, author `Ben &% @bensenescu - 5d o}`, 0 expansion candidates | hierarchy: **2/2** posts, authors `Ben @bensenescu` / `Lukas Ziegler @lukas_m_ziegler`, correct timestamps and engagement |
| Same real hierarchy, post with inline `Show more` | text polluted with `… Show more`, `completeness=COMPLETE`, validation **`VALID`** (wrongly promotable) | text clean, `completeness=TRUNCATED`, validation **`NEEDS_REVIEW`/`TRUNCATED_POST`**, control non-tappable |
| Dry run: same scripted 6-screen session, `posts_detected` | **11** (repeated screens double-counted, screens re-archived) | **7**, with `repeated_screens_skipped: 2`, `duplicates_skipped: 2` |
| Search acquisition | none (OCR'd the "For you" feed) | topic query → deep-link search → Latest **verified** before any collection (live-verified) |
| Scroll behavior | relaunch X per scroll → feed reset, no change detection | no relaunch, signature-based change detection, bounded unchanged-exhaustion, live-verified new posts after scroll |
| Timeout handling | dead `except` → session crash | catches `RuntimeError`, records the error, re-captures and continues; failed re-capture ends the query cleanly (test-pinned) |
| "No posts" reporting | indistinguishable from budget limit | `results_exhausted_queries` vs `budget_reached` vs `target_met` reported separately (test-pinned) |
| Publishing safety | no one-post limit, unlocked read-modify-write, lexical path containment | durable fail-closed one-post reservation, cross-process records lock with atomic fsync'd writes, canonical path containment (43 dedicated tests) |
| Test suite | 484 (start of this session's regression run) | **522** (new Q&A and independent-QA regression tests added throughout; final grouped counts in §14) |

---

## 17. REMAINING BLOCKERS AND LIMITATIONS

1. **Live publishing is not authorized** — by design, G1's single slot has never been consumed and no live code path has been exercised. Any live run needs separate explicit authorization plus the existing verification/evidence/approval/eligibility gates.
2. **Transient Shizuku timeouts on the real device** (`Request timeout … disable battery optimization for Termux and Shizuku`) — observed repeatedly this session; one occurrence cut a bounded collection run after screen 1 (recorded honestly as an error, not as "no posts"). Mitigation exists (bounded retries, error reporting); the durable fix is device-side battery-optimization settings, which were not changed here.
3. **Inline `Show more` posts cannot be expanded** from hierarchy evidence (no sub-node bounds → fail-closed, no tap) and the OCR path missed that post entirely on real evidence. Such posts are correctly recorded `TRUNCATED`/`NEEDS_REVIEW`, i.e. they need review rather than being promoted.
4. **OCR fallback remains conservative** (uncertain author, no engagement, cropped → incomplete). On real evidence OCR recovered only half the posts; it must not be treated as a primary source.
5. **No lint/type gate**: `ruff`/`pyright`/`mypy` are not installed in this environment.
6. **Auto-rotate baseline caveat**: only the as-found state was recorded (the lock had already been applied by a prior session); the clean-boot ROM default was not re-measured.
7. **E2E scope**: this project has no web UI; the applicable "E2E" evidence is the integration suite (23 tests) plus the real-device validation in §12. Playwright-based E2E patterns from the ECC skill do not apply.
8. **Only 1 of 7 configured topics was exercised on-device** (bounded budget, per instructions); the remaining topics are covered by deterministic tests with the same code path.

---

## 18. FILE INVENTORY (what changed and why)

| File | Role |
|---|---|
| `x_collection.py` | **new** — topic/search/Latest/budget/dedup/rank/orchestration (Parts C–F) |
| `post_detector.py` | hierarchy-first extraction, fingerprint, validation gates, inline `Show more` rule |
| `android_control.py` | `open_x_search`, `find_search_tabs`, `select_latest_tab`, `hierarchy_content_signature`, `scroll_x_results`, `archive_screenshot`; fixed `capture_ui_hierarchy`; scroll no longer relaunches X |
| `x_session.py` | fixed dead timeout handler; X post path defaults |
| `publishing/live_publish_limit.py` | **new** — G1 durable one-post reservation |
| `publishing/path_safety.py` | **new** — G3 canonical containment |
| `publishing/meta_business_suite_publisher.py` | G2 records lock + atomic durable writes, G1 integration |
| `publishing/meta_business_suite_attachment.py`, `publishing/meta_business_suite_caption.py` | G3 containment via shared helper |
| `publishing/publish_manager.py` | G1 API-path reservation, Instagram caption/token fix |
| `tests/…` | 9 new/extended suites: path containment (23), concurrency (6), live limit (18), hierarchy capture (9), search navigation (20), post extraction (29), collection session (32), session flow (13), show-more rule (9) |
| `output/audit_2026-11-23/**` | baselines (git/hashes), root-cause report, Part J dry run, device evidence (scripts + JSON/MD), hashes/git status after |

---

## 19. FINAL SAFETY CONFIRMATION

- **No Publish tap, no draft, no live post, no like/repost/reply/follow/bookmark** at any point in this task.
- No verification, evidence, approval, or eligibility gate was bypassed or weakened.
- Production data byte-identical (4/4 hashes); 27 publishing records remain `FAILED`, **0 `PUBLISHED`**; 3 historical blocked candidates remain blocked.
- Nothing staged, committed, pushed, reset, cleaned, or reverted; ECC installation not modified beyond reading its skills.
- If suitable X posts are not found, the collector reports the search evidence (topics/queries/screens/rejections/exhausted-vs-budget) and continues only within the configured limits.

**Decision:** X collection → **READY for limited live operation** (conditions in §17). Publishing → **NOT READY and NOT AUTHORIZED for a live run.**

*Report generated 2026-11-23 after full-suite, integration, compile, diff, hash, and device verification. This report is for review; nothing was committed.*

---

## 20. POST-REPORT ADDENDUM — QUESTION ANSWERS AND INDEPENDENT QA DISPOSITION

### 20.1 Answers to the seven verification questions

| # | Question | Answer |
|---|---|---|
| Q1 | Can the repeated-screen guard skip unseen posts? | **Main path: no.** Skip requires `previous_screen_unchanged` **and** equal non-`None` signatures; a `changed=True` scroll resets the flag. Tests prove unchanged→new and recheck-reveals-new are processed. Residual edge cases (stale signature after re-capture; constant signature for empty XML) were found by independent QA and are **fixed in 20.2**. |
| Q2 | Can `Show more` expand the wrong post? | **No.** Inline markers carry no coordinates and `expand_x_post_and_capture` fails closed before any device call; the OCR path needs exact words, confidence ≥70, same row, screenshot-hash match, two captures and exactly one author/text/coordinate match (ambiguous matches now raise). The collector never calls expansion. |
| Q3 | Are truncated posts blocked **throughout** the downstream pipeline? | **Yes after this addendum.** The gap in `check_content_approval` and `publish_manager.publish_candidate` was fixed TDD-first: `validation_status != VALID` or `completeness != COMPLETE` blocks approval and returns `CANDIDATE_EXTRACTION_INCOMPLETE` before reservation/HTTP. Legacy records without these fields are unaffected. |
| Q4 | Can Latest verification produce false positives? | **It could; now fixed.** `find_search_tabs` requires ≥2 distinct known tab names in one horizontal band; `_search_results_present` requires both `top` and `latest`; `select_latest_tab` returns `LATEST_TAB_NOT_FOUND` with no tap when no tab bar exists. Verified against real archived hierarchies (6 genuine bars; poor-results screens correctly no bar). |
| Q5 | Does dedup work across separate sessions? | **Yes.** Every session loads `historical_fingerprints()` from the saved-candidates file; a pre-populated saved candidate is not re-promoted. State-file fingerprints additionally load with `--resume`. |
| Q6 | Can the collector recover from Shizuku timeouts? | **Yes on the standard path.** Scroll exceptions are recorded, increment `search_retries`, sleep, re-capture, and continue; failed re-capture ends the query cleanly. Deterministic tests added. The empty-capture/aborted-query edge cases found by QA are **fixed in 20.2**. |
| Q7 | Publishing eligibility / production records? | **Only tightened; production untouched.** G1/G2/G3 and the new extraction gate reduce what can publish; no criterion was relaxed. 4/4 protected hashes unchanged, 27 `FAILED` / 0 `PUBLISHED`, no reservation file, no Publish tap, 0 staged files. |

### 20.2 Independent QA findings and disposition

The read-only `code-reviewer` review produced one HIGH and five MEDIUM findings plus LOW cautions. **All were addressed TDD-first** (each new test was run and observed failing before the fix), except the two explicitly retained residual notes below.

| Finding | Disposition |
|---|---|
| HIGH — world-writable shared hierarchy/screenshot trusted on an mtime race (TOCTOU) | **Fixed.** rish now runs `rm -f … && uiautomator dump … && sha256sum … && cat …`; the shared file is used only when its digest matches the reported one, and `capture_screen` verifies the PNG digest before copying. Digest mismatch fails closed. |
| MEDIUM — budget-aborted / capture-aborted queries marked `completed` → silent loss on `--resume` | **Fixed.** Explicit `query_finished` flag; only naturally finished or exhausted queries are added to `completed_queries`. Test proves a budget-aborted query is re-attempted on resume. |
| MEDIUM — stale `previous_signature` after hierarchy re-capture | **Fixed.** Both the extraction-retry and scroll-recovery re-captures refresh the signature baseline; test asserts the value passed to `scroll_x_results`. |
| MEDIUM — hierarchy evidence archived before the retries that produced the posts | **Fixed.** Archiving now happens after extraction and cites the exact XML that produced the records; test asserts the archived file contains the extracted author. |
| MEDIUM — constant signature for empty/unparseable XML → false repeated screen / false `results_exhausted` | **Fixed.** `hierarchy_content_signature` returns `None` for no content; `scroll_x_results` treats unknown signatures as changed, never repeated. |
| MEDIUM — 1-second mtime granularity defeats the shared-file preference | **Fixed** by the digest-based freshness check above (no mtime comparison). |
| LOW — `resolve_within` could raise `OSError`/`RuntimeError` | **Fixed:** converted to `ValueError`, preserving the fail-closed contract. |
| LOW — reservation write lacked parent-directory fsync | **Fixed:** directory is opened and fsynced after the atomic rename; test asserts two fsyncs. |
| LOW — duplicate reservation history on unlink failure/retry | **Fixed:** retry recognizes the already-archived entry; test asserts one history entry. |
| LOW — corrupt JSON silently overwritten | **Fixed:** corrupt state is renamed to `*.corrupt-<stamp>` and reported in `report["errors"]`. |
| LOW — silent screenshot/recheck capture failures | **Fixed:** both now append to `report["errors"]`. |
| LOW — OCR path never yielded `TRUNCATED` | **Fixed:** `show_more` in OCR records now maps to `completeness="TRUNCATED"`. |
| LOW — hierarchy `Show more` marker omits `clickable`/`confidence` | **Retained.** The marker stays non-tappable and expansion fails closed; adding OCR-style confidence to a hierarchy node would invent metadata. |
| LOW — reservation scope is per `records_file` parameter | **Retained.** All production callers resolve to the same records path (verified); tests intentionally relocate it for isolation. Documented, not an active bypass. |
| LOW — residual TOCTOU inside the rish command | **Retained.** An attacker who controls the device shell during the dump itself can still forge content; the world-writable post-dump swap window is closed. Requires a device-level trust change, not a Python fix. |

**Verification after the addendum:** full suite **`Ran 522 tests … OK`** (exit 0), X group 114, publishing-safety group 217, orientation 43, integration 23, Android dry-run 7, compileall exit 0, `git diff --check` exit 0, Part J **20/20 PASS**, 4/4 protected hashes unchanged, 27 `FAILED` / 0 `PUBLISHED`, no reservation file, 0 staged files.

**User's "remaining safety work" list was not received** — the request ended with an empty colon in every copy. The defined QA backlog above was completed; any additional list must be supplied explicitly before further work. No publish, stage, commit, or push occurred.
