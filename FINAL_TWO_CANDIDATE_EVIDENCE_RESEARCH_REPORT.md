# SocialAI Zero — Two-Candidate Evidence Research Report

**Date:** 2026-11-26 (UTC 2026-11-25 21:20)
**Classification:** `BOTH_CANDIDATES_RESEARCHED`
**Gemini requests made:** `0` (expected: 0)

Two independently researched candidates. No candidate was approved, no content or image
was generated, no MBS composer was opened, no draft/publish/scheduler action occurred,
and no Gemini or Cloudflare request was made.

---

## 1. Both candidate IDs and complete original post references

Canonical source of truth: `output/trends/captured_posts.json`.

### Candidate 1 — `cand_c77325cc680c5bb000b1a38e11fc7a8d`

- Author: `inKerk | 硬核老王` / handle `@xingyuwang`; association `trusted`.
- Full captured text (476 chars, exact):
  `Claude got 26% on the first 50 mazes when answering in text. The small Transformer it designed solved all 1,000. We already ask AI to write scripts for repeatable work. Now it can build a model for the job, too. AI Can Write Scripts. Now It Can Build a Small Model for the Job TL;DR: I used to have AI turn the repeatable parts of my daily work into Python. In a new maze experiment, Claude went further: it wrote a small model's weights, and the model beat Claude at the task`
- Original identity: `post_url=None`, `status_id=None` — **no original X URL/status ID is stored in the canonical record**.
- Provenance: `search_query="new AI model released"`, `search_topic="AI & Machine Learning"`, `collected_at=2026-11-25T21:04:02.590604+00:00`, `captured_at=2026-11-25T21:05:11.375615+00:00`, displayed timestamp `· 54m`.
- Capture: `completeness=COMPLETE`, `extraction_source=hierarchy`, `validation_status=VALID`, `local_decision=NEEDS_AI_REVIEW`, `ai_review_status=PENDING`; 2 image-evidence records.
- Evidence: `.../fresh_collect_persistent_1795640535/archive/20261125T210402277678_AI_Machine_Learning_new_AI_model_released_screen3.png` (sha256 `b52b9af5…`), `.../hierarchy/20261125T210402295134_AI_Machine_Learning_new_AI_model_released_screen3.xml`, two files under `output/x_image_evidence/`.

### Candidate 2 — `cand_aafeba61e6816086f6b83e59402962a3`

- Author: `Daniel Rodriguez` / handle `@danbenrod`; association `trusted`.
- Full captured text (346 chars, exact, including capture defect):
  `How AI labs plan to rent you your own app creations, and how we can take ownership back. 👇 You built the app. You're still renting it. Take 60 seconds to read this. It's about who owns the software you build.`
  `I've been thinking a lot about Claude Artifacts, because it's close to what I'm building. Every major AI lab is moving into inKerk | 硬核老王`
- Original identity: `post_url=None`, `status_id=None` — **no original X URL/status ID is stored**.
- Provenance: `search_query="new AI model released"`, `search_topic="AI & Machine Learning"`, `collected_at=2026-11-25T21:03:33.172370+00:00`, `captured_at=2026-11-25T21:05:11.375727+00:00`, displayed timestamp `· 41m`.
- Capture: `completeness=COMPLETE`, `extraction_source=hierarchy`, `validation_status=VALID`, `local_decision=NEEDS_AI_REVIEW`, `ai_review_status=PENDING`; 1 image-evidence record.
- **Capture-quality defect:** the text ends mid-sentence (`"Every major AI lab is moving into"`) and is contaminated with the next post's author name (`inKerk | 硬核老王`). The linked article/thread behind `👇` was not captured.
- Evidence: `.../archive/20261125T210332929160_AI_Machine_Learning_new_AI_model_released_screen2.png` (sha256 `3f80ee53…`), `.../hierarchy/20261125T210332947837_AI_Machine_Learning_new_AI_model_released_screen2.xml`, one file under `output/x_image_evidence/`.

Both original captures remain unmodified; `ai_review_status` is still `PENDING` for both.

---

## 2. Research questions investigated

**Candidate 1:** Which Claude model/version; what the 50 mazes are; what 26% measures;
benchmark vs. experiment vs. anecdote; who ran it; evaluation date/methodology; primary
evidence; independent corroboration; limitations, caveats, baselines; fidelity of the X post.

**Candidate 2:** Which labs/companies; which product/feature/business model; creation vs.
hosting vs. distribution vs. ownership/licensing/rental; announced product vs. speculation;
primary announcement/docs; dates/current availability; supported pricing/revenue terms;
independent corroboration; fidelity of the X post.

The candidates were evaluated independently; their findings were not merged.

---

## 3. Search queries

Executed with the canonical non-Gemini `research/web_search.py::search_web`:

1. `Looped Weight-Space Programming Maze-Hard 26% Claude Opus 5.5 first 50 mazes 2026` → 5 results.
2. `Maze-Hard benchmark Claude 26 percent 1000 test mazes independent replication 2026` → 5 results.
3. `Anthropic Claude artifacts install as app beta ownership usage limits 2026` → 5 results.
4. `AI lab retain ownership custom software license back customers Ode Anthropic 2026` → 0 results.

Search snippets were used for discovery only. All conclusions below come from full page
text retrieved with the canonical `read_page` function (and, for passages beyond that
reader's 6,000-character cap, exact verbatim quotes from the rendered primary page).

---

## 4. Source inventory (exact title, URL, publisher, dates, freshness)

### Candidate 1 — 5 sources

| # | Title | URL | Publisher | Published | Modified | Freshness |
|---|---|---|---|---|---|---|
| 1 | Looped Weight-Space Programming: LLM-Written Transformers for Long Algorithmic Reasoning | https://mbzuai-oryx.github.io/LoopedWSP/ | mbzuai-oryx.github.io | 2026-11-23 | 2026-11-23 | CURRENT |
| 2 | GitHub - mbzuai-oryx/LoopedWSP: Looped Weight-Space Programming… | https://github.com/mbzuai-oryx/LoopedWSP | github.com | — | — | DATE_UNKNOWN |
| 3 | Looped Weight-Space Programming Explained: Claude Wrote a 19,936-Weight Transformer That Solves Every Maze | https://jamilxt.com/blog/looped-weight-space-programming-claude-written-transformer | jamilxt.com | 2026-11-23T18:28:16+00:00 | 2026-11-23T18:28:16+00:00 | CURRENT |
| 4 | Asked to solve mazes, Claude Opus 5.5 got 26 percent. Asked to hand-write a transformer that solves them, 100 | https://promptfission.com/posts/looped-wsp-claude-writes-transformer-weights/ | promptfission.com | 2026-11-24T13:13:00Z | 2026-11-24T13:13:00Z | CURRENT |
| 5 | Claude wrote a transformer's weights by hand — no training — and it solves every maze | https://aifrontierpost.com/articles/claude-wrote-transformer-weights-maze-hard/ | aifrontierpost.com | 2026-11-24 | 2026-11-24 | CURRENT |

### Candidate 2 — 5 sources

| # | Title | URL | Publisher | Published | Modified | Freshness |
|---|---|---|---|---|---|---|
| 1 | Turn artifacts into Mac and Windows apps | https://claude.com/resources/articles/install-as-app | claude.com | 2026-11-24 | — | CURRENT |
| 2 | Build and share AI-powered apps with Claude | https://claude.com/resources/articles/claude-powered-artifacts | claude.com | 2025-07-25 | — | BACKGROUND |
| 3 | Share artifacts | https://support.claude.com/en/articles/9547008-share-artifacts | support.claude.com | — | 2026-11-24T01:14:45Z | CURRENT |
| 4 | Who owns the code Claude writes for you? | https://claudefolio.com/blog/who-owns-the-code-claude-writes-for-you | claudefolio.com | 2026-10-09T16:48:33Z | 2026-10-09T16:48:35Z | BACKGROUND |
| 5 | Anthropic's PE-Backed Venture, Ode, Pushes to Get Paid for AI Results | https://www.benzinga.com/content/63148598/anthropic-s-pe-backed-venture-ode-pushes-get-paid-ai-results | benzinga.com (The Information syndication) | 2026-11-11T11:01:24-05:00 | 2026-11-11T11:04:57-05:00 | CURRENT |

Freshness was recomputed from recorded dates with the canonical
`research_agent.classify_source_freshness` (≤30 days = CURRENT, older = BACKGROUND,
missing = DATE_UNKNOWN); stored labels are ignored.

---

## 5. Primary and independent evidence

### Candidate 1 (primary)

The MBZUAI research blog states: Maze-Hard is "a benchmark of 30×30 mazes whose shortest
paths run longer than 110 steps"; "when Claude Opus 5.5 is asked for the shortest path, it
solves only 26% of the test mazes it is given"; "The transformer has a single block with
19,936 weights… With enough passes, it solves 100% of the test mazes." Verbatim quotes
preserved in the research record include: *"The LLMs answered only the first 50 of the
1,000 test mazes, as in Davis et al."*, *"All of Claude's bars use the same 50 test mazes."*,
*"LDT coming within 0.2 points at 99.8%. Yet LDT needs 90 times as many weights"*, and the
$19 / 39-minute / 196,771-token build detail. The GitHub repository publishes weights,
code, prompts and demos under MIT.

Independent evidence: jamilxt, PromptFission and AI Frontier Post report the same figures,
but jamilxt explicitly says "I have not run the code or the demos… all numbers are the
authors' results… It is a blog post, not a peer-reviewed paper"; PromptFission relied on
repo READMEs; AI Frontier Post notes no independent reproduction. An arXiv replication
(`https://arxiv.org/html/2611.20953v1`, "Same Fix, Different Weights") replicates
weight-space programming on other tasks, not specifically the maze benchmark.

### Candidate 2 (primary + independent)

Anthropic's official 2026-11-24 article: the "Install as app" feature is "rolling out in
beta in Claude for Mac and Windows"; installed artifacts get their own icon/window, can be
shared, require permission to interact with the computer, "updates automatically when the
underlying artifact is edited", and "Requests the app makes to Claude count toward your
plan's usage limits." Anthropic's 2025-07-25 article describes building, hosting and
sharing AI-powered apps directly in Claude, where users authenticate with their own Claude
accounts and their API usage counts against their own subscription. The help center says
artifacts start private and are shared by link or within an organization; it does not
describe ownership transfer.

Independent reporting: Benzinga/The Information (2026-11-11) says Anthropic's enterprise
embed team "seeks to retain ownership of the custom software it builds and license it back
to customers", attributed to one person familiar; the related venture Ode charges fixed
fees and lets clients retain ownership. ClaudeFolio notes Anthropic assigns users whatever
rights it has in outputs "if any" and that prompts alone may not create copyright
authorship.

---

## 6. Verified facts and contradictions

**Candidate 1 — verified facts:** model is Claude Opus 5.5; 26% is the text-answer success
rate on the first 50 of 1,000 Maze-Hard test mazes (any shortest path counts); the
hand-written looped transformer solves 100% of the 1,000 test mazes with no gradient
training; a 928-weight version also reaches 100%; LDT (trained) reaches 99.8% with ~90×
more weights; better prompting lifts Claude from 26% to at most ~50%. **Contradictions:**
none found in the central numbers. The post omits caveats rather than contradicting them.

**Candidate 2 — verified facts:** artifacts can now be installed as desktop apps in beta;
app usage consumes the user's Claude plan; hosted apps authenticate with users' own Claude
accounts; output ownership is legally ambiguous; a report exists that Anthropic's
enterprise team seeks to retain ownership of custom software and license it back.
**Contradictions / material gaps:** no official source says consumer users do not own their
artifact apps; the license-back report concerns enterprise custom software and is
anonymous-sourced; Ode does the opposite (clients retain ownership). The generalized claim
"every major AI lab" is unsupported by the collected evidence.

---

## 7. Freshness classifications

- Candidate 1: primary source CURRENT (3 days old at research time); 3 of 4 secondary
  sources CURRENT; GitHub repo DATE_UNKNOWN. Not stale.
- Candidate 2: install-as-app announcement CURRENT (2 days old); help center CURRENT
  (modified 2026-11-24); Benzinga/The Information CURRENT (15 days); ownership blog and
  2025 hosted-artifacts article BACKGROUND. Not stale.

---

## 8. Research outcome for each candidate

| Candidate | Outcome | Rationale |
|---|---|---|
| `cand_c77325cc680c5bb000b1a38e11fc7a8d` | **CONFIRMED** | Headline claims match primary evidence (26% on first 50; transformer solves all 1,000; hand-written weights). Caveats recorded separately. |
| `cand_aafeba61e6816086f6b83e59402962a3` | **PARTIALLY_CONFIRMED** | Underlying developments are real and current, but the central "labs plan to rent you your own app creations" is an interpretation/enterprise report, not an official or universal product plan. |

These are research outcomes, **not** approval decisions. Both candidates remain unapproved.

### Per-candidate breakdown

**Candidate 1**
- Verified facts: as section 6.
- Original post claims: 26% on first 50; transformer solved all 1,000; AI can build a model for a repeatable job.
- Interpretation: the "build a model instead of writing a script" framing is a fair reading of weight-space programming.
- Uncertainty: exact evaluation date not separately stated; 26% is prompt-dependent; no peer review; no independent reproduction found.
- Missing evidence: original X URL/status ID; independent reproduction.
- Content potential: high — recent AI-research result with public code/weights/demos, if caveats are preserved.
- Recommended next step: read-only eligibility/evidence-verifier gate; do not advance to generation without explicit authorization.

**Candidate 2**
- Verified facts: as section 6.
- Original post claims: labs rent your app creations; you are renting what you built; Claude Artifacts is close to what the author is building; every major lab is moving into it.
- Interpretation: a promotional/opinion thread (author discloses a competing interest in the post) built on real but narrower developments.
- Uncertainty: license-back model is enterprise-only and anonymously sourced; "every major lab" unsupported; captured text truncated/contaminated.
- Missing evidence: original post thread and linked article; any official rental statement for consumer artifacts.
- Content potential: moderate — theme is relevant and current, but not a confirmed announcement.
- Recommended next step: retrieve the original thread/linked article before any content decision; narrow the angle to published artifact/usage terms.

---

## 9. Content suitability assessment

Using `content_strategy.py` semantics (evidence-derived classification, `NEEDS_REVIEW` fail-closed,
`is_eligible_for_generation` requires `publication_ready` and confidence ≥ 0.5):

- Candidate 1: suitable in principle as an `AI_BREAKTHROUGH` / `RESEARCH_OR_SCIENTIFIC_DISCOVERY`
  story, but requires the "author-reported, not peer-reviewed, no independent replication"
  caveats and the 99.8% trained baseline to be stated. Not approved.
- Candidate 2: should be treated as `NEEDS_REVIEW` until the original thread is recovered;
  no confident "confirmed product announcement" angle is supportable. Not approved.

No captions, hooks for publication, or image prompts were generated.

---

## 10. Missing evidence and uncertainties

- Both canonical candidate records lack `post_url` and `status_id`, so exact original posts
  cannot be re-opened from stored metadata.
- Candidate 1: evaluation date, independent replication, peer review.
- Candidate 2: original thread/linked article, official consumer-rental statement, evidence
  covering labs other than Anthropic, and a non-truncated capture.

---

## 11. Durable research output paths and readback verification

- `output/research/research_1795641260127545539.json` — candidate 1; `status=completed`,
  `candidate_id` bound, 5 sources with full page text, excerpts, dates, freshness,
  limitations, 4 claim assessments, `research_outcome=CONFIRMED`, `gemini_requests=0`,
  and 4 supplemental verbatim quotes from the full primary page. Size 40,811 bytes.
- `output/research/research_1795641265645384182.json` — candidate 2; same schema,
  `research_outcome=PARTIALLY_CONFIRMED`, `gemini_requests=0`. Size 41,255 bytes.
- Readback: both files parsed with `json.load`; `candidate_id`, `report`, `sources` (5 each),
  `sources_used` ↔ `sources[].url`, `status`, `research_completed_at` and `error=null` verified.
- File contents are under gitignored `output/`, persisted on disk (canonical research store).

**Candidate-store integrity note:** running the full repository test suite
(`unittest discover -s tests`, 1161 tests OK) caused an unrelated test to write its
`c1` fixture into `output/trends/captured_posts.json`, temporarily reducing the store to
one record and adding test-only `content_approval` fields to `c1`. This was detected by
readback; the store was restored from the unmodified live-collection evidence
(`fresh_collect_persistent_1795640535/live_summary.json`) to exactly 3 records: `c1`
(NEEDS_REVIEW, test-only approval fields removed), `cand_c773…` and `cand_aafeba…` with
their original `captured_at` values. Post-restoration readback confirms all 3 records.

---

## 12. Gemini request count

**0.** `research_agent.py` has two Gemini paths — query planning (`research_topic`, line 199)
and report synthesis (line 374) — plus bounded retries inside `ai/gemini_client.py`
(`MAX_RETRIES=3`). Neither path was executed. Before importing `research_agent`,
`ai.gemini_client.ask_gemini` was replaced with a guard that raises `GeminiUnauthorized`;
`research_agent` binds that guard at import, covering both paths. Guard attempts during
live research: 0 (no path attempted a call). Both persisted records store
`gemini_requests=0` and `synthesis_mode=DETERMINISTIC_NO_GEMINI`. No paid provider was
substituted. No Cloudflare call was made.

---

## 13. Tests and results

**Focused deterministic tests (mock/unit — not live web verification):**
`/data/data/com.termux/files/usr/tmp/opencode/research_no_gemini/test_no_gemini_research.py`
— 9 tests, all OK: candidate→research binding; source dedup by canonical URL; source date
extraction; freshness classification (including ignoring a stored label); evidence
persistence/readback; independent defensible outcomes; Gemini authorization enforcement
(guard raises on both call sites); failure handling (unreadable page → None, search error
→ recorded error); original captures unmodified. Re-run after candidate-store restoration:
9/9 OK, store still 3 records.

**Full repository suite:** `unittest discover -s tests -p 'test_*.py' -q` → `Ran 1161 tests
in 85.209s`, `OK` (exit 0). See section 11 for its candidate-store side effect and repair.

**Live web research:** performed with `research/web_search.py::search_web` and `read_page`
against real pages; 10 sources with verbatim page text are persisted in the two records.
This is distinct from the mocked tests above.

---

## 14. Git state and `git diff --check`

- Branch `main`; HEAD `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged).
- `git diff --check` → OK (no whitespace errors).
- No reset, clean, stash, stage, commit or push was performed.
- Pre-existing tracked modifications were left untouched. New artifacts this milestone:
  this report plus two research JSON outputs (under gitignored `output/`).
- Test-suite-generated image files under `output/images/` were left in place (not deleted).

---

## 15. Exact next action

Present these two independent research records for review and run the existing read-only
eligibility/evidence-verifier gate on `cand_c77325cc680c5bb000b1a38e11fc7a8d`; for
`cand_aafeba61e6816086f6b83e59402962a3`, first retrieve the original X thread and its
linked article, then re-screen. **Do not call Gemini, generate content/images, open MBS,
create drafts, publish, or touch the scheduler until a new explicit authorization is given.**
