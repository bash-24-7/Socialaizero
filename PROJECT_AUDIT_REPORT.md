# SocialAI Zero — Complete Project Audit (Read-Only)

## A. PROJECT STRUCTURE

**Root:** `~/SocialAI-Zero`
**Not a Git repository** (`git status` reports “not a git repository”).

```
SocialAI-Zero/
├── .env                     # contains GEMINI_API_KEY (value not printed)
├── .env.tmp                 # empty
├── CHANGELOG.md
├── README.md
├── .gitignore
├── ai/
│   ├── content_approval.py
│   ├── content_generator.py
│   ├── content_writer.py
│   ├── gemini_client.py
│   ├── system_prompt.txt
│   └── trend_reviewer.py
│   # note: ai/ has no __init__.py (namespace package)
├── android_control.py
├── collectors/
│   └── trend_collector.py
├── image/
│   └── image_generator.py
├── models/                  # empty
├── pipeline_orchestrator.py
├── post_detector.py
├── research/
│   ├── __init__.py
│   ├── evidence_verifier.py
│   ├── research_agent.py
│   ├── research_coordinator.py
│   ├── research_system.txt
│   └── web_search.py
├── screen_analyzer.py
├── temp/                    # legacy scratch files; no active writers found
├── tests/
│   ├── test_android_control_dry_run.py
│   ├── test_classification.py
│   ├── test_content_context.py
│   ├── test_data_integrity.py
│   ├── test_evidence_and_approval.py
│   ├── test_integration_config.py
│   ├── test_pipeline_modes.py
│   ├── test_research_eligibility.py
│   ├── test_show_more_rule.py
│   └── test_x_session_flow.py
├── trend_pipeline.py        # legacy Reddit path
├── x_session.py
└── output/                  # generated outputs
```

Large/irrelevant directories excluded from deep inspection: `__pycache__`, `backups/`, `output/`, `temp/`, `models/`, `.env` values. `backups/` exists and contains **125 files**.

## B. EXISTING ARCHITECTURE

**Canonical flow (verified from `pipeline_orchestrator.py` and `README.md`):**

```
X screen capture (android_control)
→ OCR + post detection (post_detector.analyze)
→ niche classification + ad/spam filtering (screen_analyzer.classify_text)
→ optional verified “Show more” expansion (android_control.expand_x_post_and_capture)
→ candidate file (output/trends/captured_posts.json)
→ Gemini trend review (ai/trend_reviewer.review_pending_candidates)
→ best-effort research (research/research_agent + research/web_search)
→ optional strict evidence verification (research/evidence_verifier)
→ Facebook/Instagram/YouTube content + IMAGE PROMPT (ai/content_writer/ai/content_generator)
→ Hugging Face image generation (image/image_generator)
→ review files in output/
Publishing is disabled everywhere.
```

**Entry points / main callers:**

- `pipeline_orchestrator.py:main()` — canonical stages: `review_pending_candidates → research_candidates → [strict: run_verification] → generate_approved_content`. Logs to `output/analysis/pipeline.log`.
- `x_session.py:run_x_session()` — X automation; flags: `--duration`, `--stop-after-duration`, `--max-screens`, `--save-candidates`, `--review`, `--research`, `--strict-evidence`, `--expand`, `--max-expansions`.
- `post_detector.py:analyze()` — standalone OCR/post detection.
- `screen_analyzer.py:analyze_screen()` — standalone screen classifier.
- `android_control.py` — low-level Android control via Shizuku: `capture_screen`, `launch_x_and_capture`, `scroll_x_and_capture`, `expand_x_post_and_capture`.
- `trend_pipeline.py` — legacy Reddit → interactive content path (warns bypasses research/evidence/approval gate).
- `ai/content_generator.py:generate_approved_content()` — standalone generation from `captured_posts.json`.
- `ai/trend_reviewer.py:review_pending_candidates()` — standalone review pass.
- `research/research_agent.py:research_topic()` — standalone research.
- `research/evidence_verifier.py:run_verification()` — standalone evidence verification.
- `collectors/trend_collector.py:collect_all()` — standalone Reddit collection.
- `image/image_generator.py:generate_image()` — standalone image generation.

**Key connections (verified by import graph):**

- `x_session → android_control, post_detector, ai/trend_reviewer, research/research_agent, ai/content_approval`.
- `post_detector → screen_analyzer.classify_text, android_control.capture_screen`.
- `android_control.expand_x_post_and_capture → post_detector.analyze` (lazy import; comment: avoids cycle).
- `ai/trend_reviewer → ai/content_writer.ask_gemini`.
- `ai/content_writer → ai/gemini_client`.
- `ai/content_generator → ai/content_approval, ai/content_writer`; lazy `image/image_generator` for images.
- `research/research_agent → ai/gemini_client, research/web_search`.
- `research/evidence_verifier → ai/content_writer`.
- `trend_pipeline → collectors/trend_collector, ai/content_writer`.

## C. WORKING FEATURES

- **X automation core** (`android_control.py`):
  - Launch/scroll/capture via `rish -c "monkey -p com.twitter.android -c android.intent.category.LAUNCHER 1 ..."` with timeouts; verified with live runs.
  - `expand_x_post_and_capture()` verifies author/text/button before tapping; screen-stability check is localized to the “Show more” region (`_button_region_unchanged`) so unrelated animations don’t block taps.
- **OCR + post detection** (`post_detector.py`, `screen_analyzer.py`):
  - `extract_words()` now OCRs a grayscale autocontrast copy (coordinates unchanged); recovers X’s blue inline “Show more” reliably.
  - `detect_posts()`/`group_lines()`; thresholds preserved: `THRESHOLD=35`, `TOP_LIMIT=150`, `BOTTOM_LIMIT=2380`, `MIN_CONFIDENCE=20`.
  - `save_posts()`/`update_saved_posts()` atomic writes via `.tmp` + `replace()`; dedupe by `(author, text)`.
  - `analyze(..., return_details=True)` returns `posts`, `qualified`, `expansion_candidates`.
- **Screen scoring** (`screen_analyzer.classify_text`):
  - Evidence-weighted heuristic score (0–100) with categories: `AI & Machine Learning`, `Technology News`, `Consumer Technology`, `Software Engineering`, `Cybersecurity`, `World News`, `Science & Discoveries` (extended by `EXTRA_VOCABULARY`).
  - Ad/spam filtering (`AD_TERMS`, `spam_phrases`), decisions `IGNORE_AD`, `IGNORE_SPAM`, `REVIEW_RELEVANT`, `NEEDS_AI_REVIEW`, `LOW_RELEVANCE`.
- **Show more rule** (strict, enforced and tested):
  - `post_detector.detect_show_more_button()` requires exact words `show` + `more` (case-insensitive). “View more” is never expandable.
  - `clean_ocr_line()` strips only trailing `\bshow\s+more\s*$`.
  - `tests/test_show_more_rule.py` covers `test_view_more_is_never_a_button` and related cases.
- **Gemini integration** (`ai/gemini_client.py`):
  - Single shared client; model `gemini-3.5-flash-lite`; endpoint `https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent`; timeout 90s; 3 bounded retries (429/500/502/503/504, backoff `3*(attempt+1)`); key read from `.env` (`GEMINI_API_KEY` or `os.environ`) without printing values.
- **AI review gate** (`ai/trend_reviewer.py`, `ai/content_approval.py`):
  - Default: `APPROVED_FOR_RESEARCH` + `NEEDS_VERIFICATION` approved; `REJECTED`, pending, errors, spam/ads, empty text blocked.
  - Strict mode: requires completed research + `VERIFIED_FOR_CONTENT`.
- **Research pipeline** (`research/`):
  - `research_agent.research_topic()`: Gemini planning → `research/web_search.search_web()` → `read_page()` → Gemini report; sources saved to `output/research/research_<ns>.json`.
  - `research_coordinator.research_candidates()`: processes approved candidates; saves `research_status`/`research_report`.
  - `evidence_verifier.verify_research_data()`: Gemini evidence audit; requires ≥2 independent `DIRECT_CONFIRMATION`s for `VERIFIED_FOR_CONTENT`.
- **Content generation** (`ai/content_writer.py`, `ai/content_generator.py`):
  - `ai/system_prompt.txt` defines `FACEBOOK CAPTION`, `INSTAGRAM CAPTION`, `INSTAGRAM VISUAL CONCEPT`, `YOUTUBE TITLE/DESCRIPTION/KEYWORDS`, `IMAGE PROMPT`.
  - `ai/content_writer.generate_content()` creates package via Gemini; saves to `output/posts/post_<ns>.txt`.
  - `ai/content_generator.generate_approved_content()`: approval gate → Gemini content → atomic candidate updates → `extract_image_prompt()` → lazy `image/image_generator.generate_image()`.
- **Image generation** (`image/image_generator.py`):
  - Hugging Face Space client at `https://prunaai-p-h3-image.hf.space/gradio_api/call/v2/generate`; poll via `/gradio_api/call/generate/{event_id}`; saves to `output/images/socialai_<epoch>.{png,jpg,jpeg,webp}`; uses `os.getenv("HF_TOKEN")` (variable name only).
- **Pipeline orchestrator** (`pipeline_orchestrator.py`):
  - Default: review → research → content generation.
  - Strict: review → research → evidence verification → content generation.
  - Logging to `output/analysis/pipeline.log`.

## D. PARTIALLY WORKING FEATURES

- **X capture → file handoff:**
  - Live verified: found and saved `ChatGPT #@` post (36/100) to `output/trends/captured_posts.json`.
  - `x_session` now continues until a qualifying post or safety cap; live expansion now continues until a qualifying post, tapping up to 3 related AI/Tech posts with verified “Show more” controls.
- **Reddit collection** (`collectors/trend_collector.py`):
  - Implemented and used; `output/trends/latest_trends.json` exists with 25 posts.
  - Known issues: live run recorded failures (429/Read timed out) for `technology`, `travel`, `photography`, `interestingasfuck`; no local backup search or retry beyond `time.sleep(2)` and exception logging.
- **Research** (`research/`):
  - Implemented and used; `output/research/` has 11 reports; `output/research_drafts/` has 1 draft.
  - Known issues: Reddit/DuckDuckGo reliability gaps (429s/timeouts); research statuses can be `PARTIAL`, `RESEARCH_ERROR`, `COMPLETED_PENDING_VERIFICATION`; best-effort only by design.
- **Pipeline execution** (`pipeline_orchestrator.py`):
  - Ran successfully. The saved `ChatGPT #@` post was reviewed as `REJECTED`; no content generated. Older posts blocked due to AI review flags.
- **Asset association:**
  - Generated `output/posts/*.txt` and `output/images/*.jpeg` are not explicitly linked to candidate records by post ID; association is only path fields (`generated_content_path`, `generated_image_path`) where set.

## E. BROKEN FEATURES

- **Facebook/Instagram/YouTube publishing modules:** Not present. Only text-format prompts define captions; `trend_pipeline` explicitly says “Review the content before publishing.” `ai/content_writer` says “Nothing is published.” No `post_to_*`/`upload_to_*` functions for these platforms exist.
- **Scheduling/automation:** No scheduler, cron, daemon, timer, or queued worker exists. `x_session` is an interactive while-loop, not a scheduler.
- **Email/notification modules:** None found.
- **Reddit collection reliability:** 429/Read timed out in live run; failed sources recorded but not retried/backfilled automatically.
- **Gemini key presence:** `GEMINI_API_KEY` is in `.env` (verified by name); `HF_TOKEN` is not present in `.env` or environment (variable name only). `GEMINI_API_KEY` is not in `os.environ` because `load_dotenv()` was not called in the audit script; runtime modules use `dotenv_values()` or `load_dotenv()`.
- **`models/` directory is empty.**
- **`temp/` legacy files have no active writers** (verified by `time_ns` grep); regenerable.

## F. MISSING FEATURES

- **FB/IG/YouTube publishing:** API clients, auth, media upload, text publishing, platform requirements, scheduled queue.
- **Scheduler/automation:** Cron-like scheduling, background workers, queue, resume/pause/recover.
- **Email/notification/webhook/log alerting:** None.
- **Central review index:** Only `output/trends/captured_posts.json`; no unified DB/index of research, verification, images, and publishing status.
- **Scam-specific classifier:** None; only general ad/spam terms.
- **Advanced identity/duplicate handling:** `post_detector.save_posts` dedupes by `(author, text)`; no hash/canonical ID, so small OCR edits can create duplicates.
- **Secure deletion/audit trail for “Show more”:** Expansion doesn’t mutate `captured_posts.json`; it returns `expanded_screenshot`; some evidence not persisted per tap unless candidate recorded.
- **Provenance/asset association:** Generated files not explicitly linked by ID in candidate records; only path fields where used.
- **Social account auth/credentials storage for publishing:** None.
- **Platform-specific caption requirements enforcement:** Only prompt-level text; no programmatic validation for FB/IG/YouTube limits/hashtag rules.

## G. API INTEGRATION AUDIT

- **Gemini (existing):** `ai/gemini_client.py` — single shared client, model `gemini-3.5-flash-lite`, endpoint preserved, key name `GEMINI_API_KEY`, timeout 90s, 3 retries. Used by `ai/trend_reviewer`, `research/research_agent`, `research/evidence_verifier`, `ai/content_writer`, and standalone scripts. Not duplicated.
- **Hugging Face (existing):** `image/image_generator.py` — Space `https://prunaai-p-h3-image.hf.space`, payload `{"prompt", "aspect": "4:3", "resolution": "8 MP", ...}`, saves images. Uses `os.getenv("HF_TOKEN")`. Not duplicated.
- **DeepSeek V4.1 Flash (mentioned):** No integration found. Only string `"deepseek"` in `screen_analyzer.CATEGORIES`. No credentials/config.

## H. AUTOMATION AUDIT

- **Automated:** X capture loop (`x_session`), Reddit collection (`collectors/trend_collector`), Gemini review, research, evidence verification, content generation, image generation. No external scheduler.
- **Manual:** `pipeline_orchestrator.py` must be invoked manually; `trend_pipeline.py` interactive; `x_session.py` interactive; publishing disabled everywhere.

## I. TEST RESULTS

- `python3 -m compileall -q .` — exit 0.
- `python3 -m unittest discover -s tests` — **82 tests pass**.
- Safe import checks: all 17 key modules import OK (`android_control`, `post_detector`, `screen_analyzer`, `collectors.trend_collector`, `ai.gemini_client`, `ai.trend_reviewer`, `ai.content_writer`, `ai.content_generator`, `ai.content_approval`, `image.image_generator`, `research.research_agent`, `research.web_search`, `research.research_coordinator`, `research.evidence_verifier`, `pipeline_orchestrator`, `x_session`, `trend_pipeline`).
- Live X session performed: found and saved `ChatGPT #@` post; no publishing.
- Pipeline run performed: reviewed saved posts; blocked new post; no publishing.
- Skipped (side effects/network): no publishing, no X taps outside approved preview, no HF/DuckDuckGo/Reddit live calls in audit beyond existing runs, no destructive operations.

## J. SECURITY AND RELIABILITY RISKS

1. **No publishing integrations** — risk of implementing accidentally later without audit.
2. **No scheduler/resume** — interrupted runs lose state; no background automation.
3. **Reliability of sources** — Reddit 429/timeouts; DuckDuckGo search unverified in live run; no backup search provider.
4. **Duplicate identity weak** — `(author, text)`; OCR variants can create duplicates.
5. **Asset association weak** — generated files not linked by post ID.
6. **`ai/` has no `__init__.py`** — works as namespace package, but fragile for some tooling/deployment.
7. **`temp/` is legacy scratch** — may contain sensitive diagnostic text; not actively used.
8. **HF_TOKEN absence** — live image generation may fail without token or auth behavior.
9. **Strict evidence gate not enforced by default** — default is AI review only.
10. **Opaque expansion safety** — region-local comparison still based on pixels; no human re-verification for taps.

## K. RECOMMENDED DEVELOPMENT ROADMAP

### Phase 1 — Publishing & Automation
1. Implement FB/IG/YouTube text-publishing clients + media upload + auth config.
2. Add scheduler (cron-like), resume/pause, queue, and notifications/email hooks.

### Phase 2 — Reliability & Identity
1. Add retries/backoff to Reddit collector; add DuckDuckGo or alternate search fallback; cache 429s.
2. Strengthen dedupe via canonical text/hash + URL normalization.
3. Add central `output/index.json` or SQLite linking posts → research → verification → images → publishing attempts.

### Phase 3 — AI & Asset Pipeline
1. Add scam-specific classifier to `screen_analyzer`/`ai/trend_reviewer`.
2. Link generated `output/posts/*.txt` and `output/images/*` to `captured_posts.json` by `post_id`.
3. Add platform caption validators for FB/IG/YouTube.

### Phase 4 — Testing & Ops
1. Expand unit tests for publishing modules, scheduler, resume, dedupe, platform validators.
2. Add integration smoke tests for each stage with mocks.
3. Add alerting on research errors, publish failures, asset mismatches.

## L. FIRST IMPLEMENTATION TASK

**Objective:** Implement Facebook, Instagram, and YouTube publishing modules with authentication, media upload, and text publishing, and wire them into `pipeline_orchestrator` as a disabled-by-default final stage.

**Files involved:**
- New: `publishers/facebook_publisher.py`, `publishers/instagram_publisher.py`, `publishers/youtube_publisher.py`.
- Modified: `pipeline_orchestrator.py`, `ai/content_generator.py`, `ai/system_prompt.txt`.
- Config: `.env.example` (read-only for audit).

**Dependencies:** New Python libraries for FB/IG/YT APIs (`facebook-sdk`, `instagrapi`/`socialgraph`, `google-api-python-client` or `youtube-dl`/YouTube Data API) or use existing platform CLIs; no removal of Gemini/HF.

**Expected changes:**
- Each publisher: `authenticate()`, `upload_media()`, `publish_text()`, `check_status()`, `pause/resume`.
- `pipeline_orchestrator`: add `publish_candidates` stage behind `PUBLISHING_ENABLED`; default disabled; log actions.
- Candidate records gain `publishing_status`, `publishing_platform_ids`.

**Acceptance criteria:**
- Unit tests mock platforms: auth, upload, publish, status polling, error paths.
- `pipeline_orchestrator` runs publishing only when explicitly enabled; logs each action to `output/analysis/pipeline.log`.
- No live publishing during audit; no credentials in code/logs.

---

## Overall Estimates

| Category | Count |
|---|---|
| Working | 14 |
| Partially Working | 4 |
| Broken | 8 |
| Missing | 14 |
| **Completion estimate:** | **~45–55%** (estimate) |

**Three biggest blockers:**
1. **Missing FB/IG/YouTube publishing modules and scheduling/automation** — core end-to-end delivery is absent.
2. **Reliability of upstream sources (Reddit/DuckDuckGo)** — 429s/timeouts; no backup search/backfill.
3. **Weak identity/dedupe and asset association** — OCR duplicates, generated files not linked by post ID.

**Single best next implementation task:**
#L above — implement FB/IG/YouTube publishing modules and wire them into `pipeline_orchestrator` as a disabled-by-default final stage.

The audit is read-only; no files were modified, and no live publishing/network actions were performed beyond existing approved runs.
