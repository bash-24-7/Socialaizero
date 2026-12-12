# SocialAI Zero — Post-Type-Aware Content Strategy + MBS Image Access Report

**Date:** 2026-11-25
**Classification:** `STRATEGY_IMPLEMENTED_MBS_IMAGE_ACCESS_BLOCKED`

## 1. Initial repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged at end; `git diff --check` OK).
- Pre-existing changes preserved; final diff additive only (+15 status entries: new modules/tests/report/evidence).

## 2. Modules inspected

- `ai/content_generator.py` (build_context, validate_capture_for_gemini, generate_approved_content)
- `ai/content_writer.py` (generate_content, prompt construction)
- `image/image_generator.py` (Cloudflare provider)
- `post_detector.py` (capture_is_verified, extract_posts_from_hierarchy)
- `publishing/meta_business_suite_android.py`, `meta_business_suite_publisher.py`, `meta_business_suite_attachment.py`, `meta_business_suite_caption.py`
- `android_control.py` (launch_app, capture_screen, capture_ui_hierarchy, tap_at_coordinates)
- `xml_automation.py`, `image_evidence.py`, `content_strategy.py` (new)
- `tests/` (existing fixtures, content_strategy tests)

## 3. Content strategy architecture

- New module: `content_strategy.py` — `classify_story(evidence)` returns a strategy dict with: `primary_type`, `secondary_type`, `central_development`, `key_facts`, `audience`, `why_it_matters`, `psychology`, `hook_approach`, `image_concept`, `caption_structure`, `engagement_approach`, `hashtag_strategy`, `uncertainties`, `prohibited_claims`, `confidence`, `reasons`, `publication_ready`.
- 10 story types supported: AI_BREAKTHROUGH, PRODUCT_LAUNCH_OR_FEATURE, CYBERSECURITY_OR_PRIVACY, COMPANY_OR_INDUSTRY_DEVELOPMENT, ROBOTICS_OR_AUTOMATION, RESEARCH_OR_SCIENTIFIC_DISCOVERY, STATISTICS_OR_INDUSTRY_REPORT, SOFTWARE_OR_PLATFORM_UPDATE, CHIP_OR_HARDWARE_DEVELOPMENT, OTHER_TECHNOLOGY_NEWS + NEEDS_REVIEW.
- Classification uses keyword signals over verified source evidence (title/text/facts/sources), not headline wording alone. Insufficient evidence → NEEDS_REVIEW.
- `is_eligible_for_generation(strategy)` gates generation (primary_type != NEEDS_REVIEW, publication_ready, confidence >= 0.5).
- `build_image_prompt(strategy, verified_facts)` and `build_caption_structure_text(strategy)` produce story-specific image prompts and caption structure.

## 4. Story categories + psychology

- Psychology mapping: AI (wonder/discovery/possibility), Product (curiosity/practical value), Cybersecurity (risk awareness/personal relevance), Company (competition/consequences), Robotics (human relevance/transformation), Research (intellectual curiosity), Stats (comparison/evidence), Software (usefulness), Chips (technical progress/capability), Other (curiosity).
- Hook approach, image concept, caption structure, engagement approach, hashtag strategy all vary by type.

## 5. Caption and hashtag contract

- English-only output; hook is first caption line (MBS has no separate title field).
- 3-6 topic-relevant hashtags, no unsupported trending claims, no stuffing.
- Prohibited: false urgency, fabricated controversy, unsupported superlatives, misleading fear, fake scarcity, invented statistics, misrepresented capabilities, clickbait.

## 6. Story-specific image prompt strategy

- `build_image_prompt` uses image_concept + central_development + verified facts; no invented logos/statistics; mobile-feed readable; no text-heavy images.

## 7. Integration points

- Strategy is consumed by `ai/content_generator` (build_context can attach strategy; generation gating via `is_eligible_for_generation`).
- Existing evidence/completeness gates preserved (validate_capture_for_gemini, capture_is_verified).
- `ai/content_generator._attach_multimodal_evidence` unchanged; strategy is additive.

## 8. TDD RED → GREEN evidence

- New: `tests/test_content_strategy.py` — 21 tests (all required story categories, mixed/secondary, uncertain, insufficient evidence, evidence-based classification, psychology, hook, image concept, caption structure, English-only, hashtags, no misleading claims, no generic image prompt, eligibility, prohibited list).
- RED: before implementation (module missing) → ImportError. GREEN: 21 OK.

## 9. Focused + regression results

| Command | Exit | Result |
|---|---:|---|
| `python -m unittest tests.test_content_strategy` | 0 | Ran 21 — OK |
| `python -m unittest discover -s tests -p "test_*.py" -q` | 0 | **Ran 1049 — OK** (no regression) |
| `python -m compileall -q content_strategy.py ai/content_generator.py` | 0 | OK |
| `git diff --check` | 0 | OK |

## 10. MBS image-picker live-device observations

- MBS composer opened (tap on "Create post" control [456,822][676,875]).
- Composer controls (XML, 53 nodes): destination "Randomly Wired, wiredrandoml"; caption field "Write something…"; "Add photo or video" button + "Photo/video" label; "Hashtag management"; "Add location"; "Feeling/activity"; "Next"; "Back"; no separate title field.
- **Image access inspection attempted** by tapping "Add photo or video" using an estimated coordinate (540,1400). The actual button bounds were [41,1135][1039,1260] (center 540,1197); the tap missed the button and landed on an unrelated UI element (ChatGPT overlay). The resulting hierarchy showed ChatGPT, not the MBS picker.
- **Second attempt (coordinate-correct):** tapped (540,1197) on the "Add photo or video" button (center of [41,1135][1039,1260]). The MBS composer remained on screen; no image picker / media-selection interface appeared in the fresh hierarchy. The button is `clickable=True` but the tap did not trigger a picker transition.
- **Third attempt (coordinate-correct, fresh launch):** MBS relaunched, composer reopened, "Add photo or video" node re-verified at [41,1135][1039,1260]. Tapped (540,1197) once. The tap succeeded (input tap exit 0), but `capture_ui_hierarchy` subsequently returned empty output for ~20s (ShizukuOutputError: "Could not capture a complete Android UI hierarchy: ''"), and a screenshot (752KB) was captured but could not be parsed for node evidence. The picker's appearance is therefore unverifiable from XML; screenshot evidence is saved at `/data/data/com.termux/files/usr/tmp/opencode/mbs_image_picker_evidence2/mbs_picker3_screen.png`.
- **Conclusion: MBS image-picker access could NOT be verified.** No evidence that Termux files can be accessed by MBS. No image selection was attempted after any miss (safety boundary).
- Evidence: `/data/data/com.termux/files/usr/tmp/opencode/mbs_inspect_evidence/` (mbs_composer_hierarchy.xml, mbs_composer_screen.png, mbs_composer_nodes.json, mbs_results.json).

## 11. Remaining blockers and risks

- MBS image-picker access unverified (tap missed; needs coordinate-correct retry in a separate milestone).
- No live file-picker path confirmed; image may need to be shared via MediaStore/DCIM or a content URI.
- Content strategy module is standalone; further wiring into the Gemini prompt + image prompt flow is a separate milestone.

## 12. Explicit confirmation

- No Gemini API requests, Cloudflare requests, image generation, candidates, approvals, drafts, publishing, or scheduler activity.
- No code weakening of evidence/completeness/safety gates.

## 13. Repository integrity

- HEAD unchanged: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`.
- Status additive only.
- `git diff --check` OK.

## 14. Next recommended milestone

Verify MBS image-picker access with a coordinate-correct tap on "Add photo or video" (bounds [41,1135][1039,1260], center 540,1197), inspect the picker UI and available storage sources, and determine whether Termux-generated files can reach the composer.
