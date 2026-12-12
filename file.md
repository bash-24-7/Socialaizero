## Final classification: `Partially implemented`

Complete X post text extraction from Android UI XML/accessibility hierarchy is **partially implemented**. The repository has a real XML-first pipeline that captures hierarchy XML, extracts post fields, joins multiple visible text nodes, archives evidence, and fails closed on several unsafe cases. It is **not fully implemented as a verified “complete post” contract**: the strict capture proof accepts only one canonical full-text node, the parser flattens the tree and ignores post containers, body reading order is assumed from XML document order, and candidate 1’s three-node text is only parser-`COMPLETE`, not capture-verified.

No OCR, clipboard, live X interaction, candidate-store write, publishing action, scheduler change, or Git HEAD/worktree change was performed.

---

## Answers to the 11 audit questions

### 1. Is complete X post text extraction fully implemented, partially implemented, or missing?

**Partially implemented.**

Implemented:

- `android_control.capture_ui_hierarchy()` at `android_control.py:633` captures and validates `uiautomator dump` XML.
- `post_detector._parse_hierarchy_nodes()` at `post_detector.py:775` parses flat text/desc/bounds nodes.
- `post_detector.extract_posts_from_hierarchy()` at `post_detector.py:817` detects authors, regions, bodies, engagement, controls, quoted posts, and joins multiple body nodes at line 988.
- `x_collection._archive_hierarchy()` at `x_collection.py:392` preserves the exact XML used for extraction.
- `full_post_capture.capture_full_post()` at `full_post_capture.py:1256` provides a strict stitch/single-screen proof path.

Missing or incomplete:

- `post_detector._parse_hierarchy_nodes()` discards parent/child links, `resource-id`, `class`, and `scrollable`.
- `post_detector.extract_posts_from_hierarchy()` uses header-top y-regions, not true container traversal.
- Body parts are joined in XML document order, not explicitly sorted by `(top, left)`.
- `full_post_capture._canonical_from_hierarchy()` at `full_post_capture.py:718` accepts only a single node containing the whole canonical text.
- `_hierarchy_single_screen_proof()` at `full_post_capture.py:756` requires that exact single node.
- Parser `COMPLETE` is not equivalent to `capture_is_verified()`.

### 2. Entry point and execution path

Main path:

1. `x_collection.run_collection_session()` — `x_collection.py:935`
2. Verifies search query and Latest from XML using `android_control._x_nodes()` (`android_control.py:1052`), `_search_results_present()` (`android_control.py:1179`), and related search-verification code.
3. Captures hierarchy via `android_control.capture_ui_hierarchy()` — `android_control.py:633`.
4. Extracts posts via `post_detector.extract_posts_from_hierarchy()` — `post_detector.py:817`.
5. Archives exact XML via `x_collection._archive_hierarchy()` — `x_collection.py:392`.
6. Stamps `screenshot_sha256`, `screenshot_reference`, and `hierarchy_evidence`.
7. Validates with `post_detector.validate_post_record()` — `post_detector.py:1198`.
8. Fingerprints with `post_detector.post_fingerprint()` — `post_detector.py:1179`.
9. Optional strict completion is invoked only for records not already parser-`COMPLETE`.

Strict path:

- `automation_runner.default_capture()` — `automation_runner.py:114`
- `automation_runner.default_complete_fn()` — `automation_runner.py:129`
- `full_post_capture.capture_full_post()` — `full_post_capture.py:1256`

### 3. What the XML parser captures and discards

`xml_automation.parse_hierarchy()` — `xml_automation.py:117` captures:

- `text`
- `content-desc`
- `resource-id`
- `class`
- bounds
- `clickable`, `focusable`, `enabled`, `selected`, `scrollable`, `checked`, `password`
- `index`, `package`

But it uses `root.iter("node")` and stores no parent/child links.

`post_detector._parse_hierarchy_nodes()` — `post_detector.py:775` is narrower and keeps only:

- `text`
- `desc`
- `left`, `top`, `right`, `bottom`
- `clickable`
- `selected`

It discards `resource-id`, `class`, `scrollable`, and hierarchy ancestry. Consequently, `resource-id="timeline_post"` is present in the XML but is not used by the post extractor.

Relevant tests:

- `tests/test_xml_automation.py::TestParseHierarchy`
- `tests/test_xml_automation.py::TestFindNodes`
- `tests/test_xml_automation.py::TestInteractByCoordinates`
- `tests/test_x_touch.py::MatchNodeTests`, `TapAndVerifyTests`, `BodyTapNodeTests`

### 4. Author and post-boundary detection

Implemented in `post_detector.extract_posts_from_hierarchy()`:

- Author handles must match `^@[A-Za-z0-9_]{1,30}$` — `post_detector.py:759`.
- Display name is taken from a same-row node to the left with `left >= 150`.
- Age is taken from a same-row node beginning with `·`.
- Headers are sorted by `top`.
- A header before the previous post’s engagement row is treated as nested/quoted.
- Region end is the next standalone header’s `top`, otherwise screen bottom.
- `screen_region` is `{top: header.top, bottom: max(body_bottom, region_end - 1)}`.

This is geometry-based region inference, not container-based parsing.

For candidate 1, the next standalone header is `@EverymansAI` at `top=1832`, so the target region ends at `1831`.

Relevant tests:

- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_two_posts_keep_separate_authors_text_and_engagement`
- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_quoted_post_kept_separate`
- `tests/test_long_post_capture.py::ContaminationScopeTests.test_changed_author_boundary_stops_capture`
- `tests/test_hierarchy_validation_blocker_checks.py::HierarchyValidationTests.test_boundary_from_hierarchy_returns_none_when_mismatched`

### 5. Multi-node body assembly and reading order

`post_detector.extract_posts_from_hierarchy()` collects body nodes using:

- `node.top > header.bottom`
- `node.top < text_end`
- `node.left >= 150`
- excludes engagement rows, ad markers, control text, and quoted text

The exact join at `post_detector.py:988` is:

```python
text = " ".join(part.strip() for part in body_parts).strip()
```

There is no explicit `(top, left)` sort and no body-node dedup. Reading order depends on `ElementTree` document order.

For candidate 1, XML order and ascending `top` order coincide, so the reconstructed text is correct. But no test pins that contract generally.

Relevant tests:

- `tests/test_x_post_extraction.py::HierarchyExtractionTests`
- `tests/test_long_post_capture.py::InlineExpansionTests`
- `tests/test_full_post_capture.py::ContinuityTests.test_duplicate_overlap_lines_appear_once_in_capture_text`

No existing test explicitly proves split-body-node reading order, body-node dedup, or geometry-independent ordering.

### 6. `Show more` and `View more`

Correctly differentiated:

- Exact standalone `show more` becomes a hierarchy control with bounds in `post_detector.py:969-981`.
- Trailing inline `Show more` is stripped and recorded with `tap_available=False` in `post_detector.py:990-1011`.
- Mid-sentence `Show more` remains content.
- `View more` is not in `_CONTROL_TEXTS` and remains body content in `post_detector`.
- `android_control.expand_x_post_control()` — `android_control.py:975` accepts only exact `Show more`, requires a fresh hierarchy, validates bounds, taps once through the guarded path, and requires the control to disappear.
- `full_post_capture._scan_controls()` — `full_post_capture.py:383` rejects `View more` and ambiguous `show`/`more` tokens.
- `post_detector.capture_is_verified()` — `post_detector.py:1048` rejects unresolved `tap_available=False` controls.

Production caveat: truncated collection uses `x_touch.body_tap_node()` and verifies by longer same-author text (`x_collection.py:1491-1524`), not the exact `Show more` expander. It is guarded and XML-derived, but it is a body-point tap rather than a control-coordinate tap.

Relevant tests:

- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_show_more_marks_truncated_and_locates_control`
- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_view_more_is_not_an_expansion_control`
- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_inline_trailing_show_more_is_stripped_and_marks_truncated`
- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_inline_show_more_mid_sentence_is_content_not_control`
- `tests/test_show_more_rule.py`
- `tests/test_x_show_more_and_completeness_gate.py::ExpansionRepairTests`
- `tests/test_x_show_more_and_completeness_gate.py::CaptureIsVerifiedGateTests`

### 7. How completeness is decided

`post_detector.extract_posts_from_hierarchy()` assigns:

- `TRUNCATED` if any `show_more` marker exists — `post_detector.py:1013`
- `INCOMPLETE` if `header.top < 40` or `body_bottom >= 2380` — constants at `post_detector.py:772` and `post_detector.py:22`
- otherwise `COMPLETE` — `post_detector.py:1017`

This is a visible-screen heuristic. It does not require:

- beginning/middle/end proof,
- no-contamination proof,
- next-post boundary proof,
- stitch verification,
- or `capture_is_verified()`.

Relevant tests:

- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_cropped_top_post_marked_incomplete`
- `tests/test_x_post_extraction.py::HierarchyExtractionTests.test_cropped_bottom_post_marked_incomplete`
- `tests/test_x_post_extraction.py::ValidationGateTests`
- `tests/test_x_post_extraction.py::CaptureCompletenessTests`
- `tests/test_x_show_more_and_completeness_gate.py::CaptureIsVerifiedGateTests.test_unresolved_show_more_with_complete_completeness_fails`

### 8. What strict full-post capture adds, and why it does not cover candidate 1

Strict helpers:

- `_canonical_from_hierarchy()` — `full_post_capture.py:718`
- `_hierarchy_single_screen_proof()` — `full_post_capture.py:756`
- `_boundary_from_hierarchy()` — `full_post_capture.py:852`
- `_finalize()` — `full_post_capture.py:1017`

`_canonical_from_hierarchy()` requires one text node that:

- starts with the known normalized prefix,
- is at least as long as the known text,
- is prefix-compatible,
- does not end in `Show more` or `View more`.

`_hierarchy_single_screen_proof()` requires one hierarchy node equal to the canonical text plus author placement, no unresolved controls, viewport containment, and boundary/proven end.

Candidate 1 has three separate nodes. Therefore:

```text
_canonical_from_hierarchy() -> None
_hierarchy_single_screen_proof() -> False, ["no authoritative hierarchy text"]
_boundary_from_hierarchy() -> {"top": 1832, "handle": "@EverymansAI", "source": "hierarchy"}
```

Because the record was already parser-`COMPLETE`, `x_collection` did not call `complete_fn`; no strict hierarchy proof was produced.

Relevant tests:

- `tests/test_capture_methods.py::CaptureMethodTests`
- `tests/test_full_post_capture.py::CaptureFlowTests`
- `tests/test_full_post_capture.py::ExpansionControlTests`
- `tests/test_full_post_capture.py::MultiSectionCaptureTests`
- `tests/test_long_post_capture.py`

### 9. Provenance and archived artifacts

Screenshot provenance:

- `android_control.capture_screen()` — `android_control.py:298`
- `android_control.archive_screenshot()` — `android_control.py:1424`

Hierarchy provenance:

- `android_control.capture_ui_hierarchy()` — `android_control.py:633`
- `x_collection._archive_hierarchy()` — `x_collection.py:392`

Candidate 1:

```text
hierarchy XML SHA-256:
d8a46ce8424642a0b174bd9366c1f216e7d6cab089adc2c0a324b84e02effad6

screenshot SHA-256:
b52b9af5629a6b855a149562bd5b8d85b8763ccd1ac033a5214b625c2794a09b
```

The screenshot hash recomputed from the archived PNG matches the stored value.

Limitation: provenance is screen-level. The same screenshot hash and hierarchy path are copied onto each post extracted from that screen. Ordinary post records store `hierarchy_evidence` but not `hierarchy_sha256`; hashes appear inside full-capture records and image-evidence session fields.

Relevant tests:

- `tests/test_x_hierarchy_capture.py::HierarchyCaptureTests`
- `tests/test_x_hierarchy_capture.py::ScreenshotDigestTests`
- `tests/test_hierarchy_validation_blocker_checks.py`
- `tests/test_x_search_provenance.py`
- `tests/test_x_post_scroll_reverification.py`
- `tests/test_capture_provenance.py`
- `tests/test_x_capture_save_roundtrip.py`
- `tests/test_data_integrity.py`

### 10. Media/image evidence

Implemented:

- `xml_automation.is_image_attachment_node()` — `xml_automation.py:192`
- `image_evidence.find_attachment_nodes()` — `image_evidence.py:23`
- `image_evidence.crop_to_bounds()` — `image_evidence.py:69`
- `image_evidence.build_image_evidence_record()` — `image_evidence.py:137`
- `x_collection._collect_post_image_evidence()` — `x_collection.py:888`

Problems:

- Detection is global over the whole hierarchy, not restricted to the post region.
- `build_image_evidence_record()` hardcodes `"association": "same_post_container"` and `"validation": "VALIDATED"`.
- `x_collection._collect_post_image_evidence()` initializes `hierarchy_path`, `hierarchy_sha256`, `screenshot_path`, and `screenshot_sha256` to `None` and does not populate them.

Candidate 1 has two stored image records, both labelled `same_post_container`, but:

- `[684,264][890,387]`, desc `Media`, is above the candidate header at `y=599`.
- `[165,2388][1049,2400]`, desc `Image`, is below the next author header at `y=1832`.

So crops exist, but post association is asserted rather than proven.

Relevant tests:

- `tests/test_xml_automation.py::TestImageAttachmentDetection`
- `tests/test_image_evidence.py::TestFindAttachmentNodes`
- `tests/test_image_evidence.py::TestCropToBounds`
- `tests/test_image_evidence.py::TestBuildImageEvidenceRecord`

No collection-level test proves that stored image evidence actually carries the correct hierarchy/screenshot hashes or region-bound association.

### 11. Candidate 1 three-node reconstruction

Candidate:

```text
candidate_id: cand_c77325cc680c5bb000b1a38e11fc7a8d
fingerprint:  fp:cd9b2662f054d76da9eb2d62f83c374c
author:       inKerk | 硬核老王
handle:       @xingyuwang
stored text:  476 characters
```

Archived XML:

```text
/data/data/com.termux/files/usr/tmp/opencode/fresh_collect_persistent_1795640535/
hierarchy/20261125T210402295134_AI_Machine_Learning_new_AI_model_released_screen3.xml
```

Hierarchy evidence:

- `@xingyuwang` node: `[546,599][772,648]`
- extracted region: `{top: 599, bottom: 1831}`
- next standalone author `@EverymansAI`: `[491,1832][773,1881]`
- author plus the three body nodes share nearest common ancestor:
  `android.view.View`, bounds `[0,559][1080,1801]`
- next author’s wrapper begins at `[0,1801][1080,2400]`

Three body nodes:

| Order | Bounds | Length | Text role |
|---:|---|---:|---|
| 1 | `[165,655][1049,920]` | 211 | main tweet body |
| 2 | `[196,1326][1018,1435]` | 64 | link-card title |
| 3 | `[196,1456][1018,1667]` | 199 | link-card excerpt |

Length arithmetic:

```text
211 + 1 space + 64 + 1 space + 199 = 476
```

Joined text:

```text
Claude got 26% on the first 50 mazes when answering in text. The small Transformer it designed solved all 1,000. We already ask AI to write scripts for repeatable work. Now it can build a model for the job, too. AI Can Write Scripts. Now It Can Build a Small Model for the Job TL;DR: I used to have AI turn the repeatable parts of my daily work into Python. In a new maze experiment, Claude went further: it wrote a small model’s weights, and the model beat Claude at the task
```

This is exactly the stored 476-character text; text SHA-256:

```text
725724a1325c2aa50e71717a0f967793665da3db24a17a5628195325fc9f2adb
```

Conclusion: **yes**, using hierarchy evidence only, the three nodes can be associated with one post region and reconstructed in correct reading order. The evidence is both geometric and structural: same author/body common ancestor, shared wrapper ending at `y=1801`, next author wrapper beginning at `y=1801`, and the extractor’s `[599,1831)` region. However, the production parser does not consume the common ancestor; it infers the same result from header geometry and XML order. No text was invented and no boundary was fabricated.

---

## Candidate 1 gate state

```text
completeness:            COMPLETE          # parser heuristic
capture_status:          CAPTURE_IN_PROGRESS
stitch_status:           null
capture_evidence:        null
validate_post_record:    VALID
capture_is_verified:     False
validate_capture_for_gemini: True          # legacy path: no capture evidence carried
check_content_approval:  APPROVED / EVIDENCE_VERIFIED
validate_evidence_for_candidate: ok=True
check_eligibility:       eligible=False, error_code=CANDIDATE_STITCH_UNVERIFIED
```

The exact three-node text is therefore **extracted and stored**, but not **capture-verified**. Those are distinct states.

---

## Independent review integration and disagreements

All three required reviews were integrated:

1. XML/accessibility hierarchy extraction review — `code-explorer`
2. Android/X UI structure review — `general`
3. Python testing/TDD review — `tdd-guide`

They agreed on the core classification: **Partially implemented**.

Disagreement-prone points resolved explicitly:

- **“Same post container” vs region evidence:** reports using “same post container” overstate production code, which ignores containers. The XML does show a common wrapper for author plus three body nodes, so association is valid by hierarchy evidence, but not via the current parser.
- **`COMPLETE` vs capture-verified:** parser `COMPLETE` is only a screen heuristic. `capture_is_verified()` is `False`.
- **Preview text classification:** the stored 476-character text includes the link-card title and excerpt. Whether that should count as post body text is an unspecified contract, not a verified fact.
- **Image evidence:** `same_post_container` is hardcoded, not proven; candidate crops fall outside the candidate region.
- **Expansion paths:** exact `Show more` expander exists, but production collection uses guarded body-tap expansion.
- **`View more`:** retained as content by extraction, rejected as a control by expansion/capture; these are different code paths.
- **Archived replay:** one existing archived replay reads a different archive and silently skips if absent. No unit test references the candidate 1 XML path.

---

## Focused test verification

All runs were hermetic or read-only, used isolated temp stores/scheduler paths, and did not touch production state.

```text
Group A: 140 tests — OK
Group B:  43 tests — OK
Group C: 120 tests — OK
Group D:   1 test  — OK
Group E: 111 tests — OK
Total executions: 415
```

Group D was:

```text
tests.test_long_post_capture.HierarchyBeginningAnchorTests.test_live_run_a_replay_recognizes_beginning
```

It ran, did not skip, and used archived evidence plus a temporary directory.

No existing focused test reads the candidate 1 hierarchy XML. That gap remains.

---

## Missing tests to propose, not implement

1. `test_split_body_nodes_join_in_visual_reading_order`
2. `test_body_nodes_sorted_by_top_then_left_not_xml_document_order`
3. `test_duplicate_body_text_nodes_are_collapsed`
4. `test_region_grouping_uses_common_ancestor_or_timeline_post_container`
5. `test_candidate_one_archived_hierarchy_extracts_exact_476_char_text`
6. `test_candidate_one_three_body_nodes_share_author_region_and_end_before_next_author`
7. `test_parser_complete_post_without_boundary_or_end_proof_is_not_capture_complete`
8. `test_next_post_header_proves_candidate_one_end`
9. `test_image_nodes_outside_post_region_are_not_associated`
10. `test_parse_hierarchy_records_parent_child_and_container_resource_id`

---

## Smallest safe next implementation step

Proposal only:

Add a pure, tested **multi-node hierarchy canonicalization** helper in `full_post_capture.py` that:

- accepts an ordered sequence of hierarchy text nodes,
- requires them to share an author/body region or common ancestor,
- sorts deterministically by `(top, left)` with XML-order tie-break,
- requires exact equality to the known expected text or explicit beginning/middle/end proof,
- refuses `Show more`, `View more`, ambiguous controls, and adjacent-author contamination,
- requires the verified next-author boundary or proven end,
- returns node provenance rather than synthesizing a fake single node.

Then extend `_hierarchy_single_screen_proof()` to consume that evidence only if every existing identity, control, viewport, boundary, and completeness gate still passes.

Do **not** hand-combine nodes into a synthetic canonical node, use OCR/clipboard text, force `stitch_status`, weaken gates, or promote candidate 1 without a verified capture record.

---

## Final integrity check

```text
Git HEAD:                         1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e
git diff --check:                 clean
status count:                     205
status SHA-256:                   e866b66c759e7833591bd8ded7de88c42e893cf29700eddfa1c2d11c16ed0fb0
diff-names SHA-256:               de769dbb36ad5a3e7fe1fdd291dc4392cb43fdcbc5cae915ad7c1d76390c8156

captured_posts.json:              07c17b1f0f18247a8e339b1baec192cc47eb23eb59eedb6a061c08f24ed20ce9
orchestrator state:               9be9b58f9f4e5d91aa782105c4c6cd2b92a9b2cde7c265551fe2cc47ade24549
scheduler state:                  dd5f00e0213e1f9722376aad81f5f83238cb83e6df8620858b8ffbb5672f1175
automation_policy.json:           2897956c78793e180a852281653a3ac512f3fcdee7b9b939e8c3d5844b62a623
```

All production values remain unchanged from the preservation baseline.

Post-save note: creating this `file.md` added one untracked working-tree file. After the save, Git HEAD and `git diff --check` remain unchanged, `diff --name-only` SHA-256 remains `de769dbb36ad5a3e7fe1fdd291dc4392cb43fdcbc5cae915ad7c1d76390c8156`, the status count is `206`, and status SHA-256 is `7eb63f8b1965de7f30cf65dfc703c1b9715682e1cee4e8b4a20c80bd1a6331b4`. The four production-file hashes above are unchanged.
