# SocialAI Zero — Candidate 1 AI Review Authorization Specification

**Prepared:** 2026-11-26  
**Candidate:** `cand_c77325cc680c5bb000b1a38e11fc7a8d`  
**Gemini requests made in this milestone:** **0**  
**Candidate status/approval changes made:** **0**  
**Content, image, draft, publish, scheduler, Cloudflare, and MBS actions:** **0**

This document prepares the exact next authorized operation only. It does **not** execute the auditor, grant new Gemini authorization, or approve content.

---

## 1. Current candidate state and verified bindings

Current persisted state was re-read directly from `output/trends/captured_posts.json`; the predecessor report was not relied on without checking.

Production store SHA-256: `d670ab24fb4728f2710a27ae52439399decce84957c4e54b55158e34cc0d8a53`  
Records: exactly 3 — `c1`, `cand_c77325cc680c5bb000b1a38e11fc7a8d`, `cand_aafeba61e6816086f6b83e59402962a3`.

| Record | `ai_review_status` | `content_approval_status` | Notes |
|---|---|---|---|
| `c1` | absent | absent | Test fixture; unchanged |
| `cand_c77325cc680c5bb000b1a38e11fc7a8d` | `PENDING` | absent | `completeness=COMPLETE`, `validation_status=VALID`, `captured_at=2026-11-25T21:05:11.375615+00:00` |
| `cand_aafeba61e6816086f6b83e59402962a3` | `PENDING` | absent | Preserved separately; not submitted here |

Candidate 1 bindings verified:

- `output/research/research_1795641260127545539.json` top-level `candidate_id` and inner `report.candidate_id` both equal `cand_c77325cc680c5bb000b1a38e11fc7a8d`.
- Report `status=completed`, `research_outcome=CONFIRMED`, `gemini_requests=0`, `synthesis_mode=DETERMINISTIC_NO_GEMINI`.
- Research file SHA-256: `c8a0d84e656d37d557467b07ed1a4965b731a914881941c6e8783101fe0ab64d`.
- Candidate 1 has **no** `research_status`, `research_report`, `evidence_verification_status`, `evidence_verification`, `evidence_verdict`, or `content_approval_status`.

Actual gates:

- `research.evidence_verifier.validate_evidence_for_candidate()` → `{"ok": false, "error_code": "AI_REVIEW_NOT_APPROVED", "reasons": ["AI trend review is not approved."]}`
- `ai.content_approval.check_content_approval()` → `BLOCKED`, mode `EVIDENCE_VERIFIED`, same reason.

Candidate 2 remains separate: `PARTIALLY_CONFIRMED` in `research_1795641265645384182.json`, with the recovered advocacy/commercial-interest disclosure in `research_1795642603558130599.json`. Neither file was modified. Candidate 2 is excluded from review and generation here.

---

## 2. Auditor implementation and Gemini call paths

### Implemented AI-review path

`ai/trend_reviewer.py`:

1. `build_prompt(post)` builds a JSON evidence object from the candidate capture.
2. `review_pending_candidates()` scans `CANDIDATE_FILE` and processes records whose `ai_review_status` is `None`, `""`, or `PENDING`.
3. `review_post(post)` calls `ask_gemini(...)` once with `max_tokens=900` and a strict JSON system instruction.
4. `extract_json(raw)` strips optional Markdown fences and parses the first JSON object.
5. `validate_review(review)` checks shape/types/ranges and deterministically downgrades unsafe statuses.
6. `review_pending_candidates()` writes review fields back to the candidate file after each processed candidate.

`ask_gemini` is imported by `ai/trend_reviewer.py` from `ai.content_writer`, which re-exports the single shared client from `ai.gemini_client.py`. There is no separate reviewer-specific model or endpoint.

### Request count and retries

- `trend_reviewer.review_post()` makes **one logical Gemini request**.
- `gemini_client.ask_gemini()` has `MAX_RETRIES = 3`, so that one logical request can make **up to 3 HTTP POST attempts** (initial + 2 retries) on retryable transport conditions.
- Retryable conditions: HTTP `429/500/502/503/504` and `requests.RequestException`; backoff is `3 * (attempt + 1)` seconds.
- HTTP `4xx` other than 429 fails immediately. Empty/no-candidate responses fail immediately. JSON extraction/validation failures happen after the transport returns and are **not retried**.
- The API key is read once before the retry loop, and the same validated header is reused on retries; there is no retry path that starts without authorization.

### Fields written after a successful review

`review_pending_candidates()` writes:

- `ai_review`: full review object.
- `ai_review_status`: `review["status"]`.
- `ai_review_id`: `candidate_id` when present, otherwise a short SHA-256 of author+text.
- Removes any existing `ai_review_error`.

On failure it writes `ai_review_status=AI_REVIEW_ERROR` and `ai_review_error` (truncated to 500 chars). Empty text is set to `NEEDS_VERIFICATION` **before** any request and written to the candidate file; candidate 1 has non-empty text, so that path does not apply to it.

The reviewer does **not** write `research_status`, `evidence_*`, `content_approval_status`, captions, or publication state. It does not approve content for publication.

### Independent validation and further approval

- `validate_review()` independently validates object shape, permitted status, five integer 0–100 scores, three booleans, `evidence_limitations` list, and string `reason`.
- It forces `REJECTED` when spam or advertisement is flagged, and downgrades `APPROVED_FOR_RESEARCH` to `NEEDS_VERIFICATION` when the model flags a misleading/unverifiable claim.
- This is structural/policy validation, **not** factual verification.
- Evidence verification is a separate operation: `research.evidence_verifier.verify_research_data()` / `verify_candidate()` / `run_verification()`.
- Content approval is derived by `check_content_approval()`; `content_approval_status` is written by other pipeline stages, not by the reviewer.
- Because `review_pending_candidates()` sweeps every `PENDING` record, running it against the production store would also review candidate 2. The exact safe operation must use a temporary single-record store or a one-record wrapper that calls `review_post()` and merges only candidate 1 after validation.

### All Gemini call paths inspected

| Path | Purpose | Status for this authorization |
|---|---|---|
| `ai/trend_reviewer.review_post` → `ai.content_writer.ask_gemini` → `ai.gemini_client.ask_gemini` | AI trend review | **Only authorized logical request** |
| `research.evidence_verifier.verify_research_data` → `ask_gemini` | Evidence audit | Separate later authorization required |
| `research.research_agent.research_topic` → `ask_gemini` (planning + synthesis) | Research/Gemini synthesis | Excluded |
| `ai.content_writer.generate_content` → `ask_gemini` | Captions/content package | Excluded |
| `ai.content_writer.generate_research_draft` → `ask_gemini` | Research draft | Excluded |
| `ai.gemini_multimodal.analyze_post_images` → `ask_gemini_with_payload` | Image evidence analysis | Excluded |
| `x_session.run_x_session`, `x_collection.review_collected_candidates`, `pipeline_orchestrator.main` | Multi-stage wrappers that can combine review, research, verification, content generation and publishing | Excluded; they exceed scope |

---

## 3. Configured model

- Model: `gemini-3.5-flash-lite`
- Endpoint: `https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent`
- Timeout: 90 seconds
- API key source: `.env` key `GEMINI_API_KEY` or process environment; value never printed. Key presence was checked as a boolean only.
- `tests.test_integration_config` asserts the shared client/model/retry configuration.

No new authorization currently exists for this milestone; the presence of a configured key is not an authorization to use it.

---

## 4. Exact proposed request count

**Now:** 0 Gemini requests. The auditor was not executed.

**If the exact authorization in section 10 is granted later:**

- Logical Gemini requests: **1** — `ai.trend_reviewer.review_post()` for candidate 1 only.
- Maximum HTTP transport attempts: **3** under the existing `MAX_RETRIES=3` policy.
- Additional logical requests: **0**. No parse retry, no second opinion, no evidence-audit request, no research request, no content request.

---

## 5. Data that would be transmitted

### AI-review prompt payload

`build_prompt()` transmits only these candidate-derived fields:

- `author`: `inKerk | 硬核老王 @xingyuwang`
- `text`: the captured post/article text, including the merged article-card text already present in the capture.
- `source_type`: stored `None` → transmitted as default `SOCIAL_POST`.
- `publisher_domain`: `null`.
- `categories`: `{"AI & Machine Learning": 1, "Software Engineering": 1, "Science & Discoveries": 1}`.
- `matched_terms`: `["Python", "claude", "experiment"]`.
- `local_screening_score`: `46`.
- `captured_at`: `2026-11-25T21:05:11.375615+00:00`.
- `available_metrics`: `null` → transmitted as `{}` via `post.get("metrics", {})` only if absent; here the key exists with `None`, so the JSON value is `null`.
- The system instruction and the evaluation prompt text itself.

### Not transmitted in the AI-review request

- Source URLs: **no**.
- Research-report text, quoted evidence, source snippets or page text: **no**.
- Research outcome `CONFIRMED`: **no**.
- Screenshot/reference paths, hierarchy XML, image bytes, `image_evidence`: **no**.
- Candidate 2 or any other candidate: **no**.
- `post_url`/`status_id`: both are `null` in the candidate and are not in the prompt schema.

If evidence verification were separately authorized later, that different prompt would include source titles, URLs, snippets, publication dates, freshness labels, and the first 2,500 characters of each source's `page_text`. That is outside this authorization.

---

## 6. Expected review output and transitions

Expected single JSON object from the model, with exact keys:

```json
{
  "status": "APPROVED_FOR_RESEARCH",
  "topic_relevance": 0,
  "trend_evidence": 0,
  "freshness": 0,
  "factual_reliability": 0,
  "content_opportunity": 0,
  "spam_or_engagement_bait": false,
  "advertisement": false,
  "misleading_or_unverifiable_claim": false,
  "content_type": "unclear",
  "evidence_limitations": [],
  "reason": "Brief explanation"
}
```

Permitted statuses: `APPROVED_FOR_RESEARCH`, `NEEDS_VERIFICATION`, `REJECTED`. All five scores must be integers 0–100. `review_post()` adds `reviewed_by="Gemini"` and `review_version=1`.

Expected candidate transitions **only after a successful, validated, single-candidate review**:

- `ai_review_status` ← review status.
- `ai_review` ← validated review object.
- `ai_review_id` ← `cand_c77325cc680c5bb000b1a38e11fc7a8d`.
- `ai_review_error` removed.

Expected failure transition: `ai_review_status=AI_REVIEW_ERROR`, `ai_review_error` recorded, no `ai_review` object. Approval remains blocked.

No research, evidence-verification, content-approval, content-generation, image, draft, publish, or scheduler transition is part of this authorization.

---

## 7. Authorization and retry safeguards

| Requirement | Verified mechanism/result |
|---|---|
| Authorization checked before network | `gemini_client.ask_gemini()` calls `get_api_key()` before `_resolve_instructions()` and before `requests.post()`. Missing key raises `RuntimeError("GEMINI_API_KEY is missing...")`. |
| Missing authorization fails closed | Mocked safety probe with `get_api_key=None` and network/sleep guards: `FAIL_CLOSED`; zero HTTP attempts. |
| Retries cannot bypass authorization | Key/header are established once before the retry loop. Simulated retry probe made 2 HTTP attempts with the identical synthetic key header and no network. |
| Malformed response cannot approve | `extract_json()` rejects non-JSON; `validate_review()` rejected `"topic_relevance": "high"` with `Invalid score`; misleading=true downgraded `APPROVED_FOR_RESEARCH` to `NEEDS_VERIFICATION`. |
| Research evidence immutable | Research SHA-256 unchanged before/after probes and tests; validation is read-only; evidence verifier reads report files and writes only candidate state if separately run. |
| Candidate identity binding enforced | `_validate_research_for_candidate()` passes 5 bound sources for candidate 1 and rejects a foreign `candidate_id` before any Gemini call; `validate_evidence_for_candidate()` checks exact report/candidate ID match. |
| Review failure cannot silently approve | Temp-store probe: error outcome was `AI_REVIEW_ERROR`, no `ai_review`, no `content_approval_status`, and `check_content_approval()` still returned `BLOCKED`. |
| Test fixtures cannot write production store | `tests/test_gemini_capture_handoff.py` patches `cg.CANDIDATE_FILE` to a temporary file and includes a guarded `save_candidates` regression assertion. Pipeline tests patch all relevant `CANDIDATE_FILE` globals to temp paths. |

---

## 8. Tests and results

Focused suites only; the full repository suite was not run.

Command covered: `test_integration_config.SharedGeminiClientTests`, `test_evidence_and_approval`, `test_research_eligibility`, `test_gemini_capture_handoff`, three focused `test_pipeline_integration` cases, `test_pipeline_modes.PipelineModeTests`, `test_production_readiness_repairs.TrendReviewerMissingFileTests`, `test_x_session_flow.XSessionApprovalTests`, and `test_pipeline_orchestrator_safety.PipelineDryRunSafetyTests`.

Result: **`Ran 80 tests ... OK`**.

Additional bounded safety probes (mocked only, no network, temp store) confirmed:

- `missing_key=FAIL_CLOSED`
- simulated retry: 2 attempts, same authorization header
- prompt contained author/captured timestamp; contained no research URL, research quote, screenshot path or image bytes
- malformed score and non-JSON text rejected
- `misleading_or_unverifiable_claim=true` → `NEEDS_VERIFICATION`
- review error → `AI_REVIEW_ERROR`, approval `BLOCKED`
- foreign candidate binding rejected without Gemini
- gate still `AI_REVIEW_NOT_APPROVED`; approval still `BLOCKED`

Integrity readback after tests/probes:

- Store SHA-256: `d670ab24fb4728f2710a27ae52439399decce84957c4e54b55158e34cc0d8a53` (unchanged).
- Candidate 1 research SHA-256: `c8a0d84e656d37d557467b07ed1a4965b731a914881941c6e8783101fe0ab64d` (unchanged).
- Candidate 2 research SHA-256: `6a0894b0371656df7c0984ad1c743584ef23b5fd26923d63dd85ca7242d363a0` (unchanged).
- Candidate 2 recovery SHA-256: `d76dc9bbdb65ea47c7ea7f40c7978785d3a2fd13ebb21ad131d335397e459109` (unchanged).
- All 3 records still present; candidate 1 and candidate 2 remain `PENDING` with no approval fields.
- HEAD unchanged: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`; `git diff --check` OK. No stage, commit, reset, clean, or production code changes were made.

---

## 9. Explicit actions excluded

The proposed authorization excludes, and must never be interpreted to include:

- Caption generation.
- Content generation or regeneration.
- Image generation or multimodal image analysis.
- Cloudflare Workers AI or any Cloudflare request.
- Meta Business Suite / MBS interaction.
- Draft creation.
- Publishing or any Meta Graph/API request.
- Scheduler activation.
- Research synthesis or a second research pass.
- Evidence-auditor request (`verify_research_data` / `run_verification`) under this authorization.
- Any candidate other than `cand_c77325cc680c5bb000b1a38e11fc7a8d`, especially `cand_aafeba61e6816086f6b83e59402962a3`.
- Any change to `c1`, rejected statuses, original X text, screenshots, hierarchy evidence, research reports, or recorded timestamps.
- Any production candidate-store write, unless separately authorized after reviewing the single-candidate temp result.

A successful AI review is **not** approval to publish.

---

## 10. Exact authorization statement required before execution

No such statement has been given. Execution requires the user to provide, verbatim or equivalently:

> I authorize exactly one bounded Gemini AI trend-review request for candidate `cand_c77325cc680c5bb000b1a38e11fc7a8d` only, using configured model `gemini-3.5-flash-lite`, solely for AI review and evidence-verification preparation. The operation must use a temporary single-candidate store, make one logical call through `ai.trend_reviewer.review_post`, permit at most three transport attempts under the existing retry policy, and transmit only the fields listed in section 5. No captions, content generation, images, Cloudflare calls, MBS interaction, drafts, publishing, scheduler activation, research synthesis, evidence-auditor request, or any other candidate is authorized. Candidate `cand_aafeba61e6816086f6b83e59402962a3` is excluded. This authorization does not approve content for publication; any production state write or evidence-verification request requires separate explicit authorization.

Until that statement is provided, the required action remains: **do nothing; Gemini request count stays 0.**
