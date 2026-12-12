# Audit Report — AI/Content Pipeline

Scope: `ai/gemini_client.py`, `ai/trend_reviewer.py`, `ai/content_generator.py`,
`ai/content_writer.py`, `ai/content_approval.py`, `ai/system_prompt.txt`,
`image/image_generator.py`, `output/content/`, `tests/`.
Related tests run: `test_content_asset_linking`, `test_content_context`,
`test_image_generation_error_paths`, `test_evidence_and_approval`,
`test_integration_config` — **58 tests, all pass.** `output/content/` is empty
(no existing `facebook.md`/`instagram.md` to diff against).

## 1. Gemini integration (`ai/gemini_client.py`)

- **API key**: `get_api_key()` (lines 32–36) reads `GEMINI_API_KEY` from
  `~/SocialAI-Zero/.env` via `dotenv_values`, falling back to `os.getenv`.
  Missing key → `RuntimeError` (lines 62–66). Key is never logged.
- **Model**: `GEMINI_MODEL = "gemini-3.5-flash-lite"` (line 20), REST
  `v1beta/models/{model}:generateContent` (lines 21–24).
- **Timeout/retries**: `REQUEST_TIMEOUT = 90`, `MAX_RETRIES = 3`
  (lines 25–26). Retry loop lines 83–135. Retryable statuses: 429, 500, 502,
  503, 504 (line 27). Backoff is a fixed 3 s then 6 s (lines 94–100); no
  exponential growth, no `Retry-After` honor.
- **Error handling**: non-OK non-retryable → `RuntimeError("Gemini API HTTP
  …")` with truncated body (lines 103–107). Last-attempt retryable status
  falls through to the same raise (line 92–107). Network errors →
  `RuntimeError` after retries (lines 127–135).
- **Response validation** (lines 109–123): no `candidates` → `RuntimeError`
  with `promptFeedback`; joined text-parts empty → `RuntimeError("Gemini
  returned an empty text response.")`. JSON-decode failures of the HTTP body
  are caught via `except requests.RequestException` (requests ≥2.27 raises
  `requests.exceptions.JSONDecodeError`, a `RequestException` subclass).

## 2. Does Gemini override deterministic safety gates? (code-level check)

**No.** `ask_gemini()` returns raw text and has no parameter to bypass gates.
The gates run *before* generation on stored data:

- Trend review: `trend_reviewer.review_post` → `validate_review`
  (`ai/trend_reviewer.py:136–183`) validates statuses and coerces
  deterministically: spam/ad → `REJECTED` (lines 172–174); misleading →
  `NEEDS_VERIFICATION` (lines 177–181).
- Content generation: `content_generator.generate_approved_content` calls
  `check_content_approval` (lines 298–313) *before* `generate_content`
  (line 333).

Residual risk (design, not a defect): in default `AI_REVIEW_ONLY` mode
(`ai/content_approval.py:104–112`), both `APPROVED_FOR_RESEARCH` and
`NEEDS_VERIFICATION` generate content; the verification note is advisory
("must be human-reviewed before publishing"). `generate_caption`,
`save_caption`, `generate_research_draft` are ungated by design. There is
also **no deterministic post-generation re-validation** of generated content
(no check that the package avoids invented claims) — honesty is prompt-level
only (`ai/content_writer.py:181–189`).

## 3. Advertisement / spam detection in review (`ai/trend_reviewer.py`)

- Detection is **LLM-prompt-based**: spam/engagement-bait rules and
  advertisement rules in `build_prompt` (lines 76–102), incl. "Merely
  mentioning or listing tools is not sufficient evidence of an
  advertisement" (line 90).
- Enforcement is **deterministic**: `validate_review` forces `REJECTED` when
  `spam_or_engagement_bait` or `advertisement` is true (lines 172–174);
  these flags are re-checked in the approval gate
  (`ai/content_approval.py:31–39`, used at line 70).
- Gap: content itself is *generated* afterward; nothing re-checks that the
  generated package lacks advertisements (generate-time rules only,
  `ai/content_writer.py:183–185`).

## 4. Claim-quality evaluation in review (`ai/trend_reviewer.py`)

- Prompt covers `factual_reliability`, `misleading_or_unverifiable_claim`,
  `trend_evidence`, `evidence_limitations`, plus explicit "do not invent
  volume/engagement/popularity" (lines 58–73, 92–95).
- Deterministic mapping: `misleading_or_unverifiable_claim=True` +
  `APPROVED_FOR_RESEARCH` → `NEEDS_VERIFICATION` (lines 177–181). Strict
  mode additionally requires `VERIFIED_FOR_CONTENT` + completed research +
  completed evidence verification (`ai/content_approval.py:77–102`).
- Default-mode behavior: `NEEDS_VERIFICATION` approved with a caution note
  (`ai/content_approval.py:106–112`) — documented default policy.

## 5. Facebook vs Instagram differences

- `ai/system_prompt.txt:29–33`: Facebook = engaging opening, main post,
  supporting details, then 5 hashtags. Instagram = strong concise caption +
  clear visual concept, then 5 hashtags.
- `extract_platform_sections` (`ai/content_writer.py:63–84`):
  facebook = `FACEBOOK CAPTION` + `5 HASHTAGS`;
  instagram = `INSTAGRAM CAPTION` + `INSTAGRAM VISUAL CONCEPT` + `5 HASHTAGS`;
  youtube = title/description/keywords.
- Publishing prefers the facebook caption when available, falls back to
  instagram (`publishing/meta_business_suite_caption.py:181–192`).
- `save_content` writes `facebook.md`, `instagram.md`, `youtube.md`,
  `manifest.json` (`ai/content_writer.py:218–258`); missing sections →
  `PARTIAL` status (line 247).

## 6. Image generation (`image/image_generator.py`)

- **Route**: hosted HF Space `BASE_URL = https://prunaai-p-h3-image.hf.space`
  (line 13), gradio v2 endpoint `/gradio_api/call/v2/generate` (line 141).
  No paid/free differentiation in code; no fallback route.
  **Observation**: `HF_TOKEN` is absent from both the environment and
  `~/SocialAI-Zero/.env` — endpoint auth unknown; may fail if required.
- **Payload** (lines 131–138): `aspect: 4:3`, `resolution: 8 MP`,
  `upsample: False`, `seed: 42`, `randomize: True` — **contradictory**
  seed+randomize; seed appears ineffective, so retries may not be unique.
- **Flow**: POST → `event_id` check (lines 148–153) → streamed GET
  (timeout 30/900 s, lines 161–165) → `find_and_save_image` (lines 54–119).
- **Retries**: none inside `generate_image`; errors raise. Retry is at
  candidate level: `content_generator._retry_image_after_failure`
  (lines 83–156) runs only when `image_generation_status == "ERROR"`
  (line 115); reuses a valid existing image (`_is_valid_image_path`,
  `ai/content_writer.py:41–50`, checks `is_file` and `st_size > 0`);
  otherwise regenerates once via `generate_image(prompt, candidate_id=…)`.
  Test coverage: `tests/test_image_asset_linking.py`
  (`test_image_retry_on_next_run_without_regenerating_content`,
  `test_image_retry_preserves_existing_valid_image`,
  `test_image_retry_failure_preserves_content_status`,
  `test_image_retry_missing_prompt_is_not_infinite`,
  `test_legacy_candidate_image_retry_backward_compatible`) — no
  unnecessary regeneration by design.
- **File naming/association**: `save_bytes` (lines 33–51) writes
  `image_{time.time_ns()}_{uuid4[:8]}.<ext>` (collision-resistant);
  `generate_image` saves into `CONTENT_OUTPUT_DIR/<safe_id>` when a
  candidate_id is given (lines 122–127); `safe_candidate_directory_name`
  (`ai/content_writer.py:19–28`) rejects `..`/`/` etc. (tested);
  `post["generated_image_path"]` and manifest `image_path` are updated
  (`ai/content_generator.py:382–391`); no cross-candidate mixing (tested).
- **Integrity**: `find_and_save_image` saves magic-byte-prefixed bytes
  **without decoding or dimension checks** (no PIL/imghdr/size checks
  anywhere). Weaknesses: data-URL path (lines 60–70) — extension from header
  may be non-standard (`svg+xml`) and `save_bytes` re-labels unknown
  extensions to `png` (lines 34–37); URL path (lines 72–85) — saves
  `response.content` with no content-type-image or non-empty-body check;
  `save_bytes` may write zero-length files; the base64 key path swallows all
  exceptions (lines 103–104).

## 7. Content generation: approval, factuality, readability

- **Only approved candidates?** Yes for the main flow:
  `generate_approved_content` blocks non-approved candidates
  (`ai/content_generator.py:298–313`); spam/advertisement flags block even
  approved posts (`ai/content_approval.py:31–39,70`). Per-candidate
  `content_generation_status` prevents duplicate work (lines 293–296).
  Ungated by design: `generate_caption`, `generate_research_draft`
  (marked "HUMAN REVIEW REQUIRED", `ai/content_writer.py:366–370`).
- **Factual/readable/no invented claims?** Rules are prompt-level
  (`ai/content_writer.py:181–189`, `generate_research_draft` rules
  lines 320–330). **Gap**: no deterministic post-generation validation —
  nothing re-checks the package against research/evidence or the original
  post before `save_content`. Caution rules exist for flagged claims
  (`ai/content_generator.py:235–239`).

## 8. Defects (file:line)

1. **`image/image_generator.py:136–137`** — contradictory `seed: 42` +
   `randomize: True`; retries may return identical images.
2. **`image/image_generator.py:62–70`** — data-URL branch: extension from
   header may be `svg+xml` etc.; `save_bytes` (lines 34–37) re-labels it
   `.png` while saving SVG bytes → integrity defect.
3. **`image/image_generator.py:72–85`** — URL branch: empty or HTML error
   bodies saved as `.png`; no decode/content check.
4. **`image/image_generator.py:33–51`** — `save_bytes` may write zero-length
   files (base64-key path).
5. **`ai/content_generator.py:293–296`** — `_retry_image_after_failure`
   returns `False` after repairing statuses (e.g., existing image →
   `COMPLETED`); the repair is not persisted since the caller only saves
   when it returns `True`.
6. **`ai/gemini_client.py:94–101, 129–131`** — retry backoff fixed at
   3/6 s; no jitter or exponential growth; ignores server `Retry-After`.
7. **Coverage gap** — `ai/gemini_client.py` retry loop, empty-candidate and
   empty-text error paths have no unit tests (only payload/config tested in
   `tests/test_integration_config.py:15–69`).
8. **Design gap** — no deterministic post-generation validation of content
   facts/honesty (`ai/content_writer.py:196`; gate is prompt-level).
9. **Env observation** — `HF_TOKEN` absent from env and `.env`
   (`image/image_generator.py:26`).

## 9. Test status

`tests/test_content_asset_linking.py`, `test_content_context.py`,
`test_image_generation_error_paths.py`, `test_evidence_and_approval.py`,
`test_integration_config.py`: **58 tests, all pass** (`python -m unittest`).
