# Source and Fact Verification Boundary

## Authority

An X post is a discovery lead, not proof. No candidate may reach Gemini content generation, video rendering, or publishing merely because it is popular, recent-looking, or confidently written.

The required sequence is:

1. Focused X query with the search screen verified and **Latest selected and verified**. Home/Top is not a substitute.
2. Complete post capture with author, handle, full text, timestamp, URL/status identity, and media/context. Expand only exact **Show more**, never **View more**. Ambiguous or incomplete captures fail closed.
3. Resolve original and supporting sources. X remains a lead, not the authority for consequential claims.
4. Extract and assess individual claims against primary evidence and genuinely independent corroboration where appropriate.
5. Check event/announcement/source/discovery dates, technical details, availability, contradictions, and story novelty.
6. Detect duplicate posts and duplicate stories without suppressing genuinely new developments.
7. Record an editorial decision: approve, hold, reject, or outdated. No approval means no content generation.
8. Run the existing six-section content and image gates. Video is an additional media stage, never a shortcut around them.
9. Preserve all scheduler, preflight, one-submission, and reconciliation safeguards.

## Evidence requirements

- Prefer original papers, official releases, technical reports, product documentation, and official announcements for what those sources directly establish.
- Use independent testing/reporting to validate performance and implications. An official announcement proves an organization made a claim, not that the claim is objectively correct.
- Do not count repeated press releases or copied social posts as independent corroboration.
- Verify model/version names, availability, dates/timezones, prices/units, percentages, benchmark methodology, hardware specifications, and security impact independently where consequential.
- Keep contradictions and limitations. Never silently upgrade unverified information to verified.
- Treat benchmark results narrowly: stated model versions, stated evaluation, stated conditions—not “world's best.”
- Distinguish announcement, preview, waitlist, limited availability, and general release; demonstration, scripted/remote operation, and reliable real-world autonomy.

## Claim and freshness outcomes

Claims require their own outcome, such as verified/supported, partially verified/qualified, unverified/insufficient evidence, contradicted, misleading/missing context, or outdated/superseded. One unsupported critical claim can block an otherwise strong story.

Track the event date, official announcement date, source publication date, and discovery date. A trending old announcement is not new unless there is a meaningful update. Distinguish new, updated, follow-up, old, and resurfaced stories.

## Hard rejection / hold conditions

Reject or hold when any of these applies:

- Capture or identity is incomplete or contaminated.
- A consequential claim lacks an identifiable source or adequate evidence.
- Reliable evidence contradicts a critical claim or a material disagreement is unresolved.
- Required figures, dates, versions, or units cannot be checked.
- A misleading image, fabricated source, or impersonated organization is involved.
- The story is old without a meaningful update, or duplicate-post/story checks fail.
- Evidence is insufficient to explain what happened without inventing details.

## Evidence record

Each eligible candidate must remain traceable to its original X identity, original and supporting sources, individual claims, evidence and limitations, dates, contradictions, duplicate decision, verification timestamp, and final editorial reason. Generated content must not discard that provenance.

## Code-verified controls vs recommendations

**VERIFIED in the current code:** research and evidence-verification stages exist; candidate/research/claim digest bindings fail closed; `build_context()` rejects invalid report/claim bindings; content approval runs before generation; the canonical six-section validator and downstream publishing safeguards remain mandatory.

**Not assumed without further repository evidence:** a universal source resolver for every story, all four date fields for every candidate, the proposed 0–100 source-reliability and claim-evidence scoring models, and every claim-type-specific verification rule described in planning material. Those are additive improvement areas, not permissions to invent schemas or claim current coverage.

## Video integration boundary

The video adapter consumes only candidates that already passed the existing evidence and six-section gates. It reuses the existing `build_context()` output and validates video packages deterministically, including source-supported numbers and captured source credit. Missing or mismatched research/claim evidence stops rendering before creative generation. No video repair attempt may make an unverified candidate eligible, and no render result is itself publication approval.
