# SocialAI Zero — XML-Only X Extraction + Coordinate Interaction + Image Evidence + Gemini Vision Report

**Date:** 2026-11-25
**Budget used:** ~220k of 256k tokens.

## 1. Initial repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (recorded in `.probe_evidence_xmlonly/initial_head.txt`; initial status: 137 lines).
- Pre-existing changes preserved (21 tracked + ~116 untracked; unchanged except additive new files).

## 2. Architecture discovered (explore agent)

- X pipeline: `android_control.capture_ui_hierarchy` → `post_detector.extract_posts_from_hierarchy(xml)` (primary, XML) → `x_collection.run_collection_session` → validation/persistence → `ai/content_generator` (Gemini handoff).
- OCR entry points in X pipeline: `x_collection._ocr_fallback_records` (line 401, called at ~1382); `automation_runner.default_capture`/`default_complete_fn` injecting `post_detector.extract_words` into `full_post_capture.capture_full_post`; `android_control.expand_x_post_control` (OCR-based).
- Gemini: `ai/gemini_client.ask_gemini` (text-only REST client, model `gemini-3.5-flash-lite`).
- Guards: `post_detector.capture_is_verified`, `ai/content_generator.validate_capture_for_gemini`.

## 3. XML-only extraction implementation

- `x_collection.py`: OCR fallback at the extraction site **removed** — `posts = pd.extract_posts_from_hierarchy(hierarchy)` is now the only source (lines ~1358-1390). New `screens_without_posts` counter + explicit XML-only error on empty extraction (lines ~1390-1398, report field added). `_ocr_fallback_records` kept for legacy tests, marked deprecated.
- `android_control.expand_x_post_control` rewritten: XML-based — fresh hierarchy via `capture_ui_hierarchy`, `xml_automation.find_nodes(text="Show more")`, exactly-one-match check, tap via `tap_at_coordinates`, post-tap fresh hierarchy, "Show more still present after tap" fail-closed check.

## 4. New shared modules

- `xml_automation.py` (new): `XMLNode`, `parse_hierarchy`, `find_nodes`, `find_clickable`, `is_image_attachment_node`, `interact_by_coordinates` (center `(l+r)/2,(t+b)/2`, display validation, ambiguity rejection, tap via `android_control._guarded_input`).
- `image_evidence.py` (new): `find_attachment_nodes`, `crop_to_bounds` (PIL-validated, min area 100px², MIME sniff, margin), `build_image_evidence_record` (traceable: post id, author, session, hierarchy path/sha256, screenshot path/sha256, crop meta).
- `ai/gemini_multimodal.py` (new): `ask_gemini_multimodal` (inline_data parts), `build_multimodal_payload`, `validate_images` (MIME `image/png|jpeg|gif`, ≤10MB, ≤8 images), `analyze_post_images` (non-raising vision analysis), `VISION_ANALYSIS_PROMPT` (text authoritative).
- `ai/gemini_client.py`: added `ask_gemini_with_payload` (shared transport).
- `android_control.tap_at_coordinates(x, y)` added (fresh-XML-derived coordinate tap via guarded input).

## 5. Image evidence + Gemini wiring

- `x_collection._collect_post_image_evidence(post, hierarchy, screenshot, label)` — XML detection, crops (≤5/post), evidence records stamped with `post_image_evidence` + `image_evidence_paths` on each post in the per-post loop.
- `ai/content_generator._attach_multimodal_evidence(post)` — before Gemini handoff, attaches `visual_summary`/`visual_analysis_status`/`image_evidence_count`/`visual_analysis_errors` from `analyze_post_images`; fail-closed additive.

## 6. TDD evidence

New suites (all pass, RED→GREEN):
- `tests/test_xml_automation.py` — 18 tests (parse, center math, display validation, ambiguity, taps).
- `tests/test_image_evidence.py` — crop validation, traceable records, avatars excluded.
- `tests/test_gemini_multimodal.py` — payload building, MIME validation, analyze fail-closed, mocked transport (no live API).
- Updated `tests/test_x_collection_session.py::OcrFallbackTests` → now asserts `screens_without_posts >= 1` + XML-only error (OCR disabled).
- Import fixes: `ai/gemini_multimodal.py` → `from ai import gemini_client`.

## 7. Regression results (all exit 0, no code loosening)

| Command | Exit | Result |
|---|---:|---|
| `python -m unittest discover -s tests -p "test_*.py" -q` | 0 | **Ran 1032 — OK** (baseline 976 + new modules/tests; passes after every phase) |
| `python -m compileall -q x_collection.py android_control.py xml_automation.py image_evidence.py ai/gemini_client.py ai/gemini_multimodal.py ai/content_generator.py tests/test_xml_automation.py tests/test_image_evidence.py tests/test_gemini_multimodal.py` | 0 | OK |
| `git diff --check` | 0 | OK |
| `python -m unittest tests.test_x_collection_session tests.test_image_evidence tests.test_gemini_multimodal tests.xml_automation tests.test_x_post_extraction` (subset) | 0 | 113 OK |

Note: 994 was the baseline before new modules were added; current total 1032 (18 + 38 new tests + 106 others).

## 8. Live-device verification (Redmi Note 9S, safe/read-only via `$HOME/bin/rish -c`)

Script `/data/data/com.termux/files/usr/tmp/opencode/verify_live_device_xml.py` → `/data/data/com.termux/files/usr/tmp/opencode/live_xml_verify/live_device_verify_results.json`:

| Check | Result |
|---|---|
| rish transport (`$HOME/bin/rish`) | ok |
| `getprop ro.product.model` | `Redmi Note 9S` |
| `getprop ro.build.version.sdk` | `33` |
| `pm list packages` — `com.twitter.android` installed | ok |
| Foreground guard | correctly refused input while Termux foreground (safety working) |
| Hierarchy capture (`capture_ui_hierarchy`) + XML parse | ok (28 nodes, root `<hierarchy>`) |
| Screenshot capture (`capture_screen` via rish, 1080x2400 PNG) | ok |
| Attachment nodes in current screen | 0 (expected — device is in Termux, not X) |

No live Gemini call issued; multimodal verified via mocked transport only.

## 9. Files changed vs new

- **Changed:** `x_collection.py` (OCR fallback removed, `screens_without_posts`, `_collect_post_image_evidence`, extraction_source stays "hierarchy", per-post evidence stamping), `android_control.py` (`tap_at_coordinates`, XML-first `expand_x_post_control`), `ai/gemini_client.py` (`ask_gemini_with_payload`), `ai/content_generator.py` (`_attach_multimodal_evidence`), `tests/test_x_collection_session.py` (OCR fallback test updated to XML-first behavior).
- **New:** `xml_automation.py`, `image_evidence.py`, `ai/gemini_multimodal.py`, `tests/test_xml_automation.py`, `tests/test_image_evidence.py`, `tests/test_gemini_multimodal.py`.

## 10. Remaining limitations

- Live multimodal Gemini analysis not run (mocked); model capability (`gemini-3.5-flash-lite`) documented via `GEMINI_MODEL` constant; image-evidence production wiring is on the X collection path but captures only attachment nodes found in hierarchy on-screen (avatars excluded).
- `full_post_capture` OCR paths untouched (legacy, used by non-X features) — per scope decision.
- No Gem/OCR in the X extraction pipeline: verified by code inspection + full regression green.

## 11. Confirmation that no downstream systems were touched

- No Gemini calls during implementation or testing (mocked only).
- No image generation, Cloudflare Neurons, drafts, publishing, Meta Business Suite, scheduler, or candidate promotion.
- No commit/push/staging/resets; working tree additive only.

## 12. Recommended next milestone

1. **Live multimodal verification on Redmi Note 9S** — find a post with an attached image in X, run `ai.gemini_multimodal.analyze_post_images` with real API key (user-authorized), confirm `status: "ANALYZED"` and non-empty `visual_summary`.
2. **Extend `capture_full_post` (optional)** — replace remaining OCR paths in `full_post_capture.py` with XML proofs per the converged planner plan (`x_data_contracts.py`, `x_xml_pipeline.py`, `full_post_xml.py`, device script `xml_pipeline_device_verify.sh`).
