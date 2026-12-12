# X Collection Audit — Phase 0/1 (2026-12-12)

Scope: existing native-X collection workflow in `~/SocialAI-Zero` against the
25 acceptance criteria of the master implementation prompt. No code was
changed for this audit; working tree was clean at `b459fdc` on `main`.

## Device / versions (inspected live)

| Component | Observed |
|---|---|
| Device | Redmi Note 9S, Android 13 / SDK 33, build `TQ3C.230901.001.B1` |
| X (`com.twitter.android`) | **12.50.0-prod.01** (historical notes said 12.45.1) |
| AutoX (`org.autojs.autoxjs.v6`) | 6.5.5 |
| Shizuku (`moe.shizuku.privileged.api`) | 13.6.0.r1086.2650830c |
| `rish` shell transport | present at `~/bin/rish`, responds OK |

Protected-file hashes at audit time (sha256, first 16):

```
x_collection.py        30227d525802ed3e
android_control.py     382085d3550a1023
post_detector.py       42282598e4b31411
full_post_capture.py   e839fed4f5e88571
candidate_store.py     97769fed6b83d9a3
automation_runner.py   356c27c421f17636
screen_analyzer.py     d77609e7efb574c6
output/trends/captured_posts.json a72bd42870057318
```

## Module inventory

| Module | Lines | Role |
|---|---:|---|
| `x_collection.py` | 2308 | Session manager: topics, queries, budgets, screens, extraction loop, ranking handoff |
| `android_control.py` | 2897 | Device layer: X search intents, Latest tap/verify, hierarchy/screenshot capture, taps/swipes, Show more tapper |
| `post_detector.py` | 1401 | Hierarchy post extraction, identity, completeness, validation, fingerprints |
| `full_post_capture.py` | 2523 | Multi-screen full-post capture, Show more expansion, stitch proof |
| `x_multi_capture.py` / `x_touch.py` | 138 / 136 | Multi-screen end-proof; single-tap body expansion helpers |
| `xml_automation.py` | 270 | Hierarchy parsing / node matching |
| `candidate_store.py` | 917 | Atomic candidate storage, claim binding, fail-closed corrupt reads |
| `automation_runner.py` | 388 | Scheduled session, topic-config building, capture boundaries |
| `topic_discovery.py` / `fresh_topic_discovery.py` | 1893 / 368 | Topic selection/scoring, fresh source discovery |
| `screen_analyzer.py` | 971 | Relevance classification (`classify_text`, score + decision bands) |
| `foreground_guard.py` | 344 | Foreground package validation before input |

## Architecture map (as implemented)

```
automation_scheduler claim → supervisor poll (grace/cooldown/eligibility gates)
  → production_orchestrator.run_scheduled_cycle (claim-authorized)
      → _discover_capture: fresh_topic_discovery + automation_runner session
          → topic_discovery.select_topic (scoring + cooldown state)
          → x_collection.run_collection_session
              per topic → build_queries (≤5 words, provider-mapped, deduped)
              per query → ac.open_x_search (VIEW intent, tab-bar + exact query verified)
                        → ac.select_latest_tab (verified selection, bounded retries)
                        → capture hierarchy+screenshot (evidence archived, digests)
                        → pd.extract_posts_from_hierarchy (author-header regions,
                          nodes ordered by top, then left, then XML order)
                        → relevance pre-screen (classify_text, THRESHOLD=35)
                        → Show more: inline body tap (x_touch) for TRUNCATED,
                          then full_post_capture (exact control tap, multi-screen)
                        → fingerprint dedupe (post + screen signatures)
                        → validate_post_record + screening threshold → rank_candidate
                        → candidate_store atomic patch (claim-bound writes)
              budgets: duration/screens/queries/posts (env-configurable)
              resume: collection_state.json {seen_fingerprints, completed_queries}
      → research_coordinator (Gemini-planned short queries, ddgs/feeds fallback)
      → evidence_verifier (≥2 independent CURRENT direct confirmations)
      → coordinator submission (signed envelope → remote worker)
```

Verified gates worth noting: Latest is fail-closed (`select_latest_tab`
returns `verified=False` → no collection; `MAX` retries bounded);
unknown hierarchy is never treated as repeated/exhausted (explicit
reasons in `_chrome_snapshot_state`); cross-capture hierarchy/screenshot
pairs are rejected for image evidence; corrupt candidate stores raise
and are never modified (fail-closed, no silent reset).

## Test evidence (this audit)

- X-related suites: **259 tests OK (1 skipped)** — `test_x_collection_session`,
  `test_x_post_extraction`, `test_x_search_navigation`,
  `test_x_show_more_and_completeness_gate`, `test_x_post_scroll_reverification`,
  `test_x_hierarchy_capture`, `test_x_multi_capture`, `test_x_touch`,
  `test_full_post_capture`, `test_long_post_capture`,
  `test_multi_node_hierarchy_capture`.
- Live-device observations today (real, not mocked): search verification +
  Latest selection succeed repeatedly; extraction yields 0–3 posts/screen
  depending on AutoX dump completeness (30–53 KB hierarchies); no-results
  screens occur for over-specific queries; foreground guard correctly
  refuses input when Termux is foreground; Shizuku `rish` responsive.

## Gap matrix vs acceptance criteria

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1–4 | Open X, search topics, verify query, select Latest | **PASS** | Intent navigation + tab/query verification; Latest fail-closed |
| 5 | Extract complete posts reliably | **PARTIAL** | Multi-node region extraction works; live dumps sometimes yield 0–1 posts/screen, retry captures mitigate |
| 6–7 | Expand only exact “Show more”, never “View more” | **PASS** (improved today) | Exact control only; nearest-match by vetted bounds; inline OCR bounds tap; View more refused |
| 8 | Ambiguous boundaries rejected | **PASS** | Region attribution by author headers; overlap/ambiguity reasons recorded |
| 9 | Author + post identity correct | **FAIL** | `status_id`/`post_url` extraction scans text/desc for `x.com/<handle>/status/<id>` links — X search hierarchies expose none (verified: archived XML has no status links). **All 11 stored candidates have `post_url=None`**, so the evidence gate (`capture_incomplete`) blocks every submission. This is the #1 gap. |
| 10 | Duplicates detected | **PASS** | Post fingerprints + screen signatures + store dedupe |
| 11 | Scrolls for more posts | **PARTIAL** | Bounded scroll loop works; live extraction variance can miss posts on a screen |
| 12 | Repeated screens reliable | **PASS** | Signature comparison; unknown hierarchy ≠ repeated |
| 13 | Unknown ≠ exhausted | **PASS** | Explicit reasons; exhaustion only on verified repeated/empty evidence |
| 14 | Honest budgets | **PARTIAL** | Global `budget_reached`/`target_met` + per-query exhausted list; no explicit per-query TIMEOUT/INTERRUPTED/RESUMABLE enum in the session report |
| 15 | Resume incomplete queries | **PASS** | `collection_state.json` seen fingerprints + completed queries; supervisor/orchestrator ledger stages |
| 16 | Bounded transport recovery | **PARTIAL** | Foreground guard + chrome restoration are bounded and verified; Shizuku timeouts surface as query errors but are not marked RESUMABLE per-query |
| 17 | Storage preserved | **PASS** | Atomic claim-bound writes; corrupt stores fail closed unmodified |
| 18–19 | Ranking + strongest candidate | **PASS** | `rank_candidate` breakdown persisted; threshold configurable (`pd.THRESHOLD=35`); no auto-lowering |
| 20 | Complete evidence handoff | **PARTIAL** | Hierarchy/screenshot/provenance archived; blocked by #9 post_url gap |
| 21 | X post ≠ verified fact | **PASS** | Evidence verifier requires ≥2 independent current direct confirmations |
| 22 | Required tests pass | **PASS** (unit) | 259 X tests OK; failure-injection coverage exists across suites (wrong screen, unverified Latest, truncated, View more, missing author/status, budget) |
| 23 | Safeguards preserved | **PASS** | Dry-run publishing guard; no publishing in collection path |

## Phase 2+ implementation plan (ordered)

1. **Post identity (criterion 9) — highest priority.** Capture canonical
   `post_url` at promotion time via Share → Copy link → clipboard
   (`termux-clipboard-get` verified present), hierarchy-verified at each
   step, fail-soft (recorded, never guessed). Validate clipboard URL
   against author handle before patching the candidate.
2. **Per-query status enum** in the session report
   (`COMPLETED/EXHAUSTED/BUDGET_REACHED/TIMEOUT/INTERRUPTED/RESUMABLE`)
   so timeouts and transport failures are resumable-marked, never
   silently skipped or mislabeled.
3. **Extraction robustness:** when a capture yields 0 posts but a
   non-trivial hierarchy, retry capture before scrolling (bounded);
   treat repeated 0-post captures as a transport warning in the report.
4. **Shizuku recovery explicitness:** on transport timeout, mark the
   query `RESUMABLE` in the report + collection state instead of only
   appending an error string.
5. **Real-device validation:** one full live session (search → Latest →
   Show-more expansion → scroll → duplicate check → resume-after-kill)
   recorded against this audit's checklist; no mocked substitutes.

Historical reports (not re-verified here): `FINAL_X_*` series (20+ files),
`docs/integration/PROGRESS.md` (2026-12-08…10 entries: collection adapter,
render wrapper, Kimi editorial, guided evidence, OpenCode separation,
standalone production repo).
