# SocialAI Zero — Native X Text Selection & Clipboard Capture Investigation Report

**Date:** 2026-11-25
**Classification:** `LIVE_DEVICE_PARTIALLY_VERIFIED`

## 1. Executive summary

- Single tap on a verified Latest-search post reliably opened the correct post's detail view. Author and post identity were preserved.
- Two separate rapid taps at a 250 ms interval did **not** visibly trigger a Like in the captured hierarchy, but the second interaction did not produce a usable/verifiable detail view or text selection. Therefore Method B is **not safe enough for production** and is classified as `UNSAFE_GESTURE_METHOD` pending further controlled evidence.
- Native long-press text selection did not expose "Select all"/"Copy" in the accessibility hierarchy, and the Android clipboard service accessible through rish returned `Not implemented` (`service call clipboard 2`). Clipboard text could not be retrieved.
- The best reliable capture evidence remains the accessibility hierarchy text (6,239 chars for `@botnewsnetwork`), already established in the prior milestone. Clipboard capture is **not** production-ready.
- No code, tests, candidates, content, images, drafts, publications, scheduler triggers, Cloudflare settings, or publishing authorization were changed in this milestone.

## 2. Repository state

- Branch `main`, baseline commit `1ff3ae3`.
- Working tree remains heavily modified/untracked from prior milestones (preserved; no reset/clean/stash/commit/push performed).
- No files were modified during this milestone. No backups were required.

## 3. ECC harness and skills actually read

- Installed harness: `node_modules/ecc-universal`.
- Canonical skills read: `python-testing`, `verification-loop`, `e2e-testing`, `android-clean-architecture`, `automation-audit-ops`, `agent-architecture-audit` (where available), plus prior `tdd-workflow`/`security-review` usage from earlier milestones.
- TDD was **not** applied to a new production capture method because no method passed the real-device evidence requirements; no production code was added to avoid introducing an unverified path.

## 4. Specialist agents discovered and used

Available subagents from this OpenCode installation: `code-reviewer`, `architect`, `silent-failure-hunter`, `security-reviewer`, `kotlin-reviewer`, and others.

For this milestone, no new code was produced for agent review. The prior specialist findings (unverified scrolled screens, fail-open capture gates, provenance loss, silent-failure swallowing) remain fixed from the previous milestones and were not regressed. No agent review of new code was required because no new code was added.

## 5. Device details

- Device: Redmi Note 9S, Android 13.
- Infrastructure: Termux + Shizuku/rish (`~/bin/rish`).
- Orientation maintained: `accelerometer_rotation=0`, `user_rotation=0` throughout (no `monkey` launch used).
- X Search query verified: `ai agents benchmark research`; Latest tab positively verified.

## 6. Real-device test cases

Available posts in the verified Latest results:
- `@botnewsnetwork` — long post, 6,239-character full text in detail view, no `Show more`/`View more`.
- No short post or explicit `Show more` post was available in the sampled results; those tests were stopped rather than fabricated.

## 7. Single-tap results

- Tapping the post body once opened the correct post's detail view.
- Author identity remained `@botnewsnetwork`; post text length 6,239.
- Detail view exposed the complete post as one hierarchy text node; no `Show more` or `View more`.
- Single tap is safe and reliable for navigation.
- Native text selection UI (`Select all`/`Copy`) did **not** appear in the accessibility hierarchy after long-press.
- `service call clipboard 2` returned `Not implemented`, so clipboard text could not be retrieved through rish.

## 8. Two-separate-tap results

- Interval tested: 250 ms.
- No `Liked` node appeared in the captured hierarchy after the two taps.
- However, the resulting hierarchy did not contain a usable post text node or a verifiable Like state, so the gesture cannot be classified as safe or reliable for production.
- Classification: **`UNSAFE_GESTURE_METHOD`** (unverifiable), even though no Like was observed.

## 9. Like reversal verification

- No Like was observed in the available hierarchy, so no reversal was required in the tested interval.
- Because the gesture outcome was not fully observable/verifiable, repeated testing was intentionally not performed.

## 10. Select all and clipboard behavior

- `Select all` did not appear in the accessibility hierarchy.
- Clipboard service access via rish returned `Not implemented`.
- No clipboard text was read, copied, or exposed.
- No user clipboard content was modified.

## 11. Accessibility text comparison

- The 6,239-character hierarchy text remains the only complete, attributable text source.
- It matches the search-list extraction beginning and length.
- Clipboard text comparison could not be performed because clipboard access is unavailable.

## 12. Completeness and independent end-of-post evidence

- The long post's full text is available and attributable, but end-of-post proof remains the same strict requirement as the previous milestone.
- Native clipboard capture provides no additional end-of-post evidence.
- No capture status was promoted by this milestone.

## 13. Tests added and regression

- No new automated tests were added in this milestone because no reliable native clipboard method was established.
- Full regression baseline remains the prior result: `Ran 941 tests — OK` from `FINAL_X_POST_CAPTURE_END_PROOF_REPORT.md`.
- `git diff --check` clean; no code changes.

## 14. Security/privacy findings

- Clipboard access is unavailable through the authorized rish path, so no clipboard privacy exposure occurred.
- Two-tap gesture outcome is not sufficiently observable to be considered safe.
- No unrelated user data was logged or exposed.

## 15. Files changed

None.

## 16. Unresolved risks

- Native clipboard capture cannot be implemented reliably on this device through the current Shizuku/rish interface.
- Two-tap interaction remains unverifiable and potentially unsafe.
- Short-post and explicit `Show more` posts were not available in sampled Latest results.

## 17. Final recommendation

Use the existing accessibility-hierarchy capture path as the only reliable complete-post capture method. Do not integrate native clipboard or two-tap gestures into production.

Recommended next milestone: implement and verify an accessibility-only end-of-post proof using a second, independently captured hierarchy region or a verified no-further-content scroll condition, without relying on clipboard or two-tap gestures.
