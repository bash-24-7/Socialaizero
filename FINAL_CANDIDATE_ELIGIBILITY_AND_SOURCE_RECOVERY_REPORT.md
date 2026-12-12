# SocialAI Zero — Candidate Eligibility and Source Recovery Report

**Date:** 2026-11-26 (UTC 2026-11-25 21:37)
**Overall classification:** `CANDIDATE_1_NEEDS_MORE_EVIDENCE`
**Gemini requests:** `0` · **Cloudflare requests:** `0`
**Draft / publish / scheduler actions:** `0`

Two independent tasks were performed: (A) a strictly read-only eligibility assessment of candidate 1, and (B) recovery of candidate 2's original X post/article context into separate provenance-linked evidence. No candidate status, approval state, original capture, original research report, or production candidate record was changed.

---

## Mandatory reconnaissance (completed before any action)

Read: this mission's predecessor report `FINAL_TWO_CANDIDATE_EVIDENCE_RESEARCH_REPORT.md`; both research records; `output/trends/captured_posts.json`; both canonical candidate records; `research/evidence_verifier.py`; `ai/content_approval.py`; `content_strategy.py`; `ai/content_generator.py`; and the relevant tests/fixtures.

Verified production store readback — exactly three records:

| Record | Review status | Capture | Validation | `captured_at` |
|---|---|---|---|---|
| `c1` | `NEEDS_REVIEW` (test fixture) | `CAPTURE_IN_PROGRESS` | — | — |
| `cand_c77325cc680c5bb000b1a38e11fc7a8d` | `PENDING` | `COMPLETE` | `VALID` | `2026-11-25T21:05:11.375615+00:00` |
| `cand_aafeba61e6816086f6b83e59402962a3` | `PENDING` | `COMPLETE` | `VALID` | `2026-11-25T21:05:11.375727+00:00` |

Store SHA-256 before and after all work: `d670ab24fb4728f2710a27ae52439399decce84957c4e54b55158e34cc0d8a53`.

---

## Task A — Candidate 1 read-only eligibility

### 1. Exact candidate ID and binding

- Candidate: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
- Research record: `output/research/research_1795641260127545539.json`
- Top-level `candidate_id`: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
- Inner `report.candidate_id`: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
- Binding check: **PASS** — exact match in both locations.
- `status=completed`; `research_outcome=CONFIRMED`; `gemini_requests=0`; `synthesis_mode=DETERMINISTIC_NO_GEMINI`.
- `_validate_research_for_candidate` pre-gate conditions (completed status, candidate binding, non-empty summary, 5 sources with readable page text): **PASS**.

### 2. Capture integrity

- `completeness=COMPLETE`, `validation_status=VALID`, `extraction_source=hierarchy`.
- `post_detector.validate_post_record` → `VALID`, `rejection_reasons=[]`.
- Screenshot SHA-256 in the record matches the on-disk file: **PASS**.
- Hierarchy check: the text node `[165,655][1049,920]` (main post), `[196,1326][1018,1435]` (article title) and `[196,1456][1018,1667]` (TL;DR) all belong to the same post container; the next author begins at y=1833. **No adjacent-author contamination was found.**
- Caveat: `post_url=None`, `status_id=None`, `stitch_status=None`; exact original X identity is not stored. 2 image-evidence records are present (one is an 8 px divider-like crop, one a 202×119 tab/media crop — neither establishes authorship).
- `ai_review_status=PENDING`; `research_status` and `evidence_verification_status` are absent.

### 3. Verified facts, methodology and caveats

Claim checks against the persisted primary source and the four saved verbatim quotes all passed:

- Model identity: Claude Opus 5.5 — **present**.
- Benchmark: Maze-Hard, 30×30 mazes, shortest paths >110 steps — **present**.
- Sample size: first 50 of the 1,000 test mazes for the text-answering LLM tests; exact quote saved: *"The LLMs answered only the first 50 of the 1,000 test mazes, as in Davis et al."*
- Result: 26% success when Claude answers in text; hand-written looped transformer (19,936 weights, no gradient training) solves 100% of the 1,000 test mazes; 928-weight variant also reaches 100% — **present**.
- Comparison baselines: trained LDT reaches 99.8% with ~90× more weights; better prompting lifts Claude from 26% to at most ~50% — **present** in verbatim quotes.
- Dates/freshness recomputed: primary blog 2026-11-23 `CURRENT`; three secondary sources `CURRENT`; GitHub README `DATE_UNKNOWN`. Evaluation date itself is not separately stated.
- Source quality: author-reported research blog with public code/weights/prompts/demos under MIT; **not peer-reviewed**; no independent reproduction found. Secondary write-ups repeat author figures and at least one explicitly says it did not run the code.
- Research-record `claim_assessments`: 3 `CONFIRMED`, 1 `PARTIALLY_CONFIRMED` (independent corroboration).

The following were preserved for content integrity: not peer-reviewed; no independent reproduction; prompt sensitivity; trained LDT at 99.8%; 26% is specific to the first 50 mazes and one prompting setup; no general-intelligence or "all LLMs cannot solve mazes" inference is supportable.

### 4. Eligibility rule-by-rule results

`research.evidence_verifier.validate_evidence_for_candidate()` is deterministic and read-only. Actual result for the unchanged record:

```json
{"ok": false, "error_code": "AI_REVIEW_NOT_APPROVED", "reasons": ["AI trend review is not approved."]}
```

`ai.content_approval.check_content_approval()` → `BLOCKED`, mode `EVIDENCE_VERIFIED`, same reason. The gate short-circuits at the first failure; the remaining rules were exposed with **in-memory diagnostic copies only** (never written, never applied to the store).

| # | Rule | Actual result | Evidence |
|---|---|---|---|
| 1 | Candidate is a dictionary | PASS | Canonical record parsed as dict |
| 2 | Non-empty `candidate_id` | PASS | Exact ID present |
| 3 | Non-empty post text | PASS | 476-char capture |
| 4 | `ai_review_status` in `APPROVED_FOR_RESEARCH` / `NEEDS_VERIFICATION` | **FAIL (actual)** | `PENDING` → `AI_REVIEW_NOT_APPROVED` |
| 5 | Extraction `VALID` and `COMPLETE` | PASS (diagnostic) | `VALID`, `COMPLETE` |
| 6 | `research_status` completed | **FAIL (diagnostic)** | Field absent |
| 7 | `evidence_verification_status=COMPLETED` | **FAIL (diagnostic)** | Field absent |
| 8 | No stored verification error | PASS (diagnostic) | Field absent |
| 9 | Well-formed `evidence_verification` report | **FAIL (diagnostic)** | Field absent |
| 10 | `research_report` path present | **FAIL (diagnostic)** | Field absent |
| 11 | Research report loads with `status=completed` | PASS (diagnostic, using the known path) | Reported path parses |
| 12 | Report/candidate ID binding | PASS (diagnostic) | Both exact IDs match |
| 13 | Sources present with page text | PASS (diagnostic) | 5 sources |
| 14 | `evidence_verdict=VERIFIED_FOR_CONTENT` | **FAIL (diagnostic)** | Field absent |
| 15 | Candidate verdict matches stored verdict | **FAIL (diagnostic)** | Both absent |
| 16 | `validate_result` recheck of stored report | **FAIL (diagnostic)** | No stored report; hypothetical well-formed report would recheck OK |
| 17 | Disqualifying review flags absent | PASS (diagnostic) | `is_ad=false`, `is_likely_ad=false`, no `ai_review` flags |

A hypothetical well-formed verification report was used only to demonstrate that rule 16 can be satisfied; it is **not** a verification result and was not stored.

### 5. Separate decisions

| Decision | Result |
|---|---|
| Research confirmation | **CONFIRMED** (author-reported, caveated) |
| Capture completeness | **COMPLETE / VALID**, no adjacent-author contamination |
| Content suitability (heuristic) | `content_strategy.classify_story` → `RESEARCH_OR_SCIENTIFIC_DISCOVERY`, secondary `SOFTWARE_OR_PLATFORM_UPDATE`, confidence `0.86`, `publication_ready=true`, `is_eligible_for_generation=true` — story-type classification only; caveats must be carried |
| Eligibility for next pipeline stage | **BLOCKED** — `AI_REVIEW_NOT_APPROVED`; further missing: research status/path and independent evidence verification |
| Approval to publish | **NONE** — no approval fields were set; no draft or publication exists |

### 6. Overall read-only eligibility classification and exact next requirement

**Classification:** `CANDIDATE_1_NEEDS_MORE_EVIDENCE` — currently **not eligible** to advance.

**Exact next requirement:** obtain an explicit authorized AI trend-review decision and an authorized evidence-verification verdict (`VERIFIED_FOR_CONTENT`) through the existing pipeline, which records `ai_review_status`, `research_status`, `research_report`, `evidence_verification_status`, `evidence_verification`, and `evidence_verdict`. The only implemented evidence-auditor path calls Gemini and is not authorized in this milestone, so no status was changed. If a story is eventually produced, it must state: 26% was on the first 50 of 1,000 mazes under one prompting setup; the transformer result is author-reported and not independently reproduced; LDT reached 99.8% with ~90× more weights; this is not evidence about general model capability.

---

## Task B — Candidate 2 original source recovery

### 1. Candidate and original post identity

- Candidate: `cand_aafeba61e6816086f6b83e59402962a3`
- Original capture had `post_url=None`, `status_id=None`.
- Recovered identity: `https://x.com/danbenrod/status/2125686436037116240`, status ID `2125686436037116240`, author `Daniel Rodriguez @danbenrod`, published `2026-11-25T20:21:54.000Z` (page displays `8:21 PM · Nov 25, 2026`).
- Attached item is an **X Article** titled *"You built the app. You're still renting it."* (5 min read), not an external website.

### 2. Recovery attempts

1. Canonical `research.web_search.search_web` exact-phrase queries (`"How AI labs plan to rent you your own app creations"`, `"You built the app" "still renting it" Claude Artifacts`, `site:x.com/danbenrod ...`, `"danbenrod" "every major AI lab"`, plus broader variants): **0 results**.
2. Public X profile fetch exposed the post and its article card; a reader view exposed the status URL/ID.
3. Canonical `research.web_search.read_page` retrieved full text for the post/article, author profile, adjacent post, Anthropic artifacts help-center article, and Claude pricing page. The post/article page text is capped at 6,000 characters but contains all material passages.
4. Adjacent post `2125667377685877001` (`@grok What happens to your claude's artifacts if you cancel your subscription?`, `2026-11-25T19:06:10Z`) was read as **separate context**, not thread content. The post page only shows a "Conversation / See this post in the app" placeholder; **no thread replies were retrievable**.

### 3. Recovered article findings

The article explicitly narrows the claim:

- *"So the story is not 'your app vanishes the second you stop paying.'"*
- Persistent data storage and connecting an Artifact to other apps are described as paid-plan features; much of the code can be exported; the concern is the hosted platform/data layer.
- *"You can take a lot of the code with you. You do not own the hosted platform it runs on. For many 'personal apps,' you're still renting the parts that matter, especially the data layer."*
- *"If this becomes how businesses ship internal tools, they'll end up paying every major lab, every month..."* — a forecast/opinion, not an announcement.
- The author discloses a competing interest: *"I'm putting serious time into a decentralized solution for personal software..."* and ends *"Own the app. Own the data. Own the model."*
- Anthropic's help-center page (modified `2026-11-23T18:01:40Z`) says artifacts are available on Free through Enterprise and lists Data/Sheets/Whiteboards templates on paid tiers; a feature matrix lists "Connect your apps to an artifact" and "Store data in an artifact", but plain-text extraction does not preserve column alignment, so exact paid-only status is **not definitively established** from that page.

### 4. Capture-integrity assessment

The original capture was **not modified**. Comparison shows two defects:

1. **Adjacent-post contamination:** the captured text appends `inKerk | 硬核老王`, the next author in the screen hierarchy.
2. **Merged/unlabeled article card:** the `text` field merges the article title, subtitle and article opening into the post body. The actual post text is only *"How AI labs plan to rent you your own app creations, and how we can take ownership back. 👇"*. The apparent truncation at *"Every major AI lab is moving into"* is a timeline preview cutoff; the full sentence is in the recovered article: *"...moving into personal software, and the more I sit with that, the more it worries me."*

No silent merge was performed into the candidate record; recovered material is separate.

### 5. Newly saved evidence

- `output/research/research_1795642603558130599.json` — canonical `save_report` schema, `candidate_id=cand_aafeba61e6816086f6b83e59402962a3`, `status=completed`, 5 sources with live page text, freshness/limitations, `recovery_outcome=SOURCE_RECOVERY_COMPLETE_FOR_POST_AND_ARTICLE`, `gemini_requests=0`.
- Readback verified: file parses; exact candidate binding; 5 sources; all page texts non-empty; error `null`; 34,215 bytes.
- Original research records were verified unchanged by SHA-256 readback (`research_1795641260127545539.json`: `c8a0d84e…`; `research_1795641265645384182.json`: `6a0894b0…`).

### 6. Research conclusion and justified updates

**Outcome remains `PARTIALLY_CONFIRMED`.** No new evidence supports upgrading it.

| Proposition | Outcome |
|---|---|
| Anthropic's install-as-app beta exists | CONFIRMED (official 2026-11-24 announcement) |
| Installed artifacts' requests count toward plan usage limits | CONFIRMED (official announcement) |
| Output ownership | AMBIGUOUS — no official consumer ownership-transfer statement found |
| Enterprise retain-ownership/license-back report | REPORTED_NOT_OFFICIAL — Benzinga/The Information, one anonymous source, enterprise custom software only |
| "Every major AI lab intends to rent users their app creations" | UNVERIFIED — author forecast, no primary evidence for other labs |

**Materially misleading?** The short post framing is materially overstated as a news claim: it presents opinion/advocacy as an industry plan, omits the article's explicit caveats, and does not disclose in the teaser that the author is building a competing decentralized platform. The full article is transparent advocacy with caveats, not a confirmed announcement. No research conclusion was changed without new supporting evidence; the new evidence adds nuance only.

### 7. Exact unresolved questions

- Thread replies were not retrievable from the public page.
- Exactly which Claude plans include artifacts data storage and app connectors cannot be confirmed from the extracted help-center table.
- No primary evidence exists for equivalent "rental" practices by labs other than Anthropic.
- The canonical candidate still has no `post_url`/`status_id`; the recovered identity is stored only in the separate evidence record.

---

## Test-suite integrity

### Root cause

`tests/test_gemini_capture_handoff.py::test_generate_approved_content_blocks_unverified_before_gemini` patched `cg.load_json`, `cg.check_content_approval` and `cg.generate_content`, but **not** `cg.CANDIDATE_FILE`. With mocked approval, `generate_approved_content()` passed its mocked input into `validate_capture_for_gemini()`, which raised; the exception handler called `save_candidates(posts)`, whose module-global path is the production `output/trends/captured_posts.json`. That atomically replaced the 3-record store with the single mocked `c1` fixture plus test-only approval/ERROR fields — exactly the previously observed corruption.

### Files changed

- `tests/test_gemini_capture_handoff.py` (pre-existing untracked file): added `CandidateStoreIsolationTests.test_unverified_handoff_never_writes_production_store` and patched the original test to use a temporary candidate file. **No production code was modified.** No other files were changed by this milestone.

### TDD RED → GREEN

- **RED:** the new regression test guarded `save_candidates` against the production path; it failed with `AssertionError: generate_approved_content attempted to write the production candidate store` while production file hash stayed unchanged.
- **GREEN:** the original test now creates a temp `captured_posts.json` and patches `cg.CANDIDATE_FILE`; targeted module result: `Ran 7 tests ... OK`.
- Focused relevant set (`test_gemini_capture_handoff`, `test_x_show_more_and_completeness_gate`, `test_x_capture_save_roundtrip`, `test_data_integrity`, `test_research_eligibility`, `test_evidence_and_approval`): `Ran 94 tests ... OK`.
- The full suite was **not** rerun (not justified for this milestone).

### Production-store readback

- Before focused tests: SHA-256 `d670ab24…`, 3 records.
- After focused tests: SHA-256 `d670ab24…`, 3 records — identical.
- Final readback after all scripts: 3 records, `c1` `NEEDS_REVIEW`; both candidates `PENDING`, `COMPLETE`, `VALID`, with original `captured_at` timestamps. No real candidate was lost or altered; recovery did not rely on memory or a partial summary.

---

## Final state

| Item | State |
|---|---|
| `c1` | Unchanged; `NEEDS_REVIEW` fixture |
| `cand_c77325cc680c5bb000b1a38e11fc7a8d` | Unchanged; `ai_review_status=PENDING`, `completion=COMPLETE`, research `CONFIRMED` |
| `cand_aafeba61e6816086f6b83e59402962a3` | Unchanged; `ai_review_status=PENDING`, research `PARTIALLY_CONFIRMED`; separate recovery record complete |
| Approval status | No candidate approved; `content_approval_status` absent on both |
| Gemini requests | **0** (hard guard installed in all assessment/recovery scripts; attempts recorded: 0) |
| Cloudflare requests | **0** |
| Content / image generation | **0** |
| MBS, drafts, publishing, scheduler | **0** |
| Research reports | 2 originals unchanged + 1 new recovery record |
| HEAD | `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged) |
| `git diff --check` | OK |
| Git operations | No reset, clean, stash, stage, commit, or push; pre-existing modifications left untouched |

**Overall classification: `CANDIDATE_1_NEEDS_MORE_EVIDENCE`.** Candidate 1 requires authorized AI-review and evidence-verification state transitions before eligibility; candidate 2 recovery is complete for the post and article (thread replies unavailable). Do not advance to content generation or publishing.
