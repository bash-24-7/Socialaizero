import hashlib
import json
from pathlib import Path

import candidate_store
from research.research_agent import (
    research_topic,
    resolve_research_report_path,
    sha256_file,
)

BASE_DIR = Path.home() / "SocialAI-Zero"
CANDIDATE_FILE = BASE_DIR / "output" / "trends" / "captured_posts.json"

ELIGIBLE_STATUSES = {
    # Both statuses mean the AI review found the topic relevant and the
    # candidate is worth researching. Research and evidence verification are
    # still mandatory downstream before any content is generated or published.
    "APPROVED_FOR_RESEARCH",
    "NEEDS_VERIFICATION",
}

# Research states that mean "this candidate already has a report".  They are
# only skipped when every new binding still validates; otherwise the stale
# bindings are cleared and the research is run again.
RESEARCH_DONE_STATUSES = {
    "COMPLETED",
    "COMPLETED_PENDING_VERIFICATION",
    # PARTIAL is deliberately not a done status: a partial report (e.g. zero
    # sources collected during a search outage) can never pass the evidence
    # or orchestrator research gates, so it must be researched again rather
    # than skipped forever.
}

# Fields that describe the research-report revision bound to a candidate.
RESEARCH_BINDING_FIELDS = (
    "research_report",
    "research_report_sha256",
    "research_candidate_id",
    "research_sources_count",
)

# Fields that describe the evidence verification bound to that report.
EVIDENCE_BINDING_FIELDS = (
    "evidence_verification",
    "evidence_verification_error",
    "evidence_verification_status",
    "evidence_verdict",
)


def _valid_sha256(value):
    """Return whether the value is a lowercase SHA-256 digest."""
    if not isinstance(value, str) or len(value) != 64:
        return False
    return all(character in "0123456789abcdef" for character in value)


def _stale_research_fields(post, claim_digest):
    """Return the report-binding fields that no longer bind this candidate.

    A report is only reusable when it still exists, still hashes to the
    recorded digest, still names this candidate, and still binds the
    candidate's current claim.
    """
    report_path = post.get("research_report")
    if not isinstance(report_path, str) or not report_path.strip():
        return RESEARCH_BINDING_FIELDS

    try:
        resolved = resolve_research_report_path(report_path)
    except ValueError:
        return RESEARCH_BINDING_FIELDS
    if not resolved.is_file():
        return RESEARCH_BINDING_FIELDS

    expected_digest = post.get("research_report_sha256")
    if not _valid_sha256(expected_digest):
        return RESEARCH_BINDING_FIELDS

    try:
        raw = resolved.read_bytes()
    except OSError:
        return RESEARCH_BINDING_FIELDS
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        return RESEARCH_BINDING_FIELDS

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        return RESEARCH_BINDING_FIELDS
    if not isinstance(data, dict):
        return RESEARCH_BINDING_FIELDS
    if data.get("candidate_id") != post.get("candidate_id"):
        return RESEARCH_BINDING_FIELDS
    if data.get("candidate_claim_sha256") != claim_digest:
        return RESEARCH_BINDING_FIELDS
    if post.get("research_candidate_id") != post.get("candidate_id"):
        return RESEARCH_BINDING_FIELDS

    return ()


def _stale_evidence_fields(post, claim_digest, report_digest=None):
    """Return the evidence fields that no longer bind the current report.

    Only a completed verification can be stale.  An unfinished verification
    is simply re-run by the evidence stage, so nothing is cleared for it.
    """
    if post.get("evidence_verification_status") != "COMPLETED":
        return ()

    stored = post.get("evidence_verification")
    if not isinstance(stored, dict) or not stored:
        return EVIDENCE_BINDING_FIELDS
    if stored.get("candidate_claim_sha256") != claim_digest:
        return EVIDENCE_BINDING_FIELDS
    if report_digest is not None:
        if stored.get("research_report_sha256") != report_digest:
            return EVIDENCE_BINDING_FIELDS
    if stored.get("verdict") != post.get("evidence_verdict"):
        return EVIDENCE_BINDING_FIELDS

    return ()


def _binding_expectations(post):
    """Return the compare-and-set fields that describe one binding revision."""
    return {
        "candidate_id": post.get("candidate_id"),
        "text": post.get("text"),
        "candidate_claim_sha256": post.get("candidate_claim_sha256"),
        "research_status": post.get("research_status"),
        "research_report": post.get("research_report"),
        "research_report_sha256": post.get("research_report_sha256"),
        "evidence_verification_status": post.get(
            "evidence_verification_status"
        ),
    }


def save_candidates(posts):
    """Compatibility wrapper for a locked, non-destructive candidate merge."""
    candidate_store.merge_candidates(CANDIDATE_FILE, posts, add_missing=True)


def research_candidates(target_candidate_id=None):
    """Research eligible candidates, optionally only one exact candidate ID."""
    if not CANDIDATE_FILE.exists():
        raise FileNotFoundError(CANDIDATE_FILE)

    # Corrupt/non-list stores fail closed before any research request.
    posts = candidate_store.load_candidates(CANDIDATE_FILE)

    processed = 0

    for index, post in enumerate(posts):
        if not isinstance(post, dict):
            continue
        if (
            target_candidate_id is not None
            and post.get("candidate_id") != target_candidate_id
        ):
            continue

        ai_status = post.get("ai_review_status")

        if ai_status not in ELIGIBLE_STATUSES:
            continue

        candidate_id = post.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            continue
        try:
            bound_post, claim_digest = (
                candidate_store.ensure_candidate_claim_binding(
                    CANDIDATE_FILE,
                    candidate_id,
                )
            )
        except candidate_store.CandidateStoreError as error:
            print(
                "Candidate claim binding is invalid; research skipped:",
                candidate_id,
                type(error).__name__,
            )
            continue
        if not isinstance(bound_post, dict) or not claim_digest:
            continue
        if bound_post.get("ai_review_status") not in ELIGIBLE_STATUSES:
            continue

        # Continue from the same locked revision that supplied the claim
        # digest.  The later compare-and-set commit still protects against a
        # concurrent stage update.
        post = bound_post
        ai_status = post.get("ai_review_status")
        research_status = post.get("research_status")

        if research_status in RESEARCH_DONE_STATUSES:
            # Completed research may only be skipped when every new claim,
            # report, and evidence binding still validates.  A stale binding
            # is cleared instead of being trusted.
            stale_research = _stale_research_fields(post, claim_digest)
            report_digest = (
                None if stale_research else post.get("research_report_sha256")
            )
            stale_evidence = _stale_evidence_fields(
                post, claim_digest, report_digest
            )

            if not stale_research and not stale_evidence:
                continue

            if not stale_research:
                # The report still binds this candidate; only the evidence
                # binding is stale.  Clear it so the evidence stage verifies
                # the current report revision again.
                refreshed = candidate_store.patch_candidate(
                    CANDIDATE_FILE,
                    post,
                    {},
                    remove=stale_evidence,
                    expected=_binding_expectations(post),
                )
                if refreshed is None:
                    continue
                post = refreshed
                continue

            # The report no longer binds this candidate.  Clear every stale
            # research and evidence binding and research the candidate again.
            # A completed verification is always bound to one report revision,
            # so it can never survive a stale report: it is cleared here
            # instead of lingering until the re-run finishes.
            evidence_to_clear = tuple(stale_evidence)
            if post.get("evidence_verification_status") == "COMPLETED":
                evidence_to_clear = tuple(EVIDENCE_BINDING_FIELDS)
            refreshed = candidate_store.patch_candidate(
                CANDIDATE_FILE,
                post,
                {
                    "research_status": "STALE",
                    "research_error": (
                        "Stored research bindings are stale; research re-run."
                    ),
                },
                remove=tuple(stale_research) + evidence_to_clear,
                expected=_binding_expectations(post),
            )
            if refreshed is None:
                continue
            post = refreshed
            ai_status = post.get("ai_review_status")
            research_status = post.get("research_status")

        text = str(post.get("text", "")).strip()

        if not text:
            candidate_store.patch_candidate(
                CANDIDATE_FILE,
                post,
                {"research_status": "SKIPPED_EMPTY_TEXT"},
                expected={"research_status": research_status},
            )
            continue

        print(f"\n{'=' * 55}")
        print(f"Researching candidate {index + 1}/{len(posts)}")
        print("AI review:", ai_status)
        print("Post:", text[:350])

        try:
            candidate_id = post.get("candidate_id")
            if not isinstance(candidate_id, str) or not candidate_id.strip():
                raise ValueError(
                    "Candidate has no candidate_id for research binding."
                )

            context = (
                "This topic came from a captured social media post. "
                "The post itself is not proof of a trend. "
                "Find independent evidence, official announcements, "
                "reliable reporting, and relevant publication dates. "
                "Do not assume its claims are true. "
                "Assess whether the underlying subject is real and timely."
            )

            report, filename = research_topic(
                topic=text,
                extra_context=context,
                candidate_id=candidate_id,
                candidate_claim_sha256=claim_digest,
            )

            report_path = resolve_research_report_path(filename)
            report_bytes = report_path.read_bytes()
            saved_data = json.loads(report_bytes.decode("utf-8"))
            if not isinstance(saved_data, dict):
                raise ValueError("Research report must contain a JSON object.")
            saved_candidate_id = saved_data.get("candidate_id")
            if (
                not isinstance(saved_candidate_id, str)
                or not saved_candidate_id.strip()
                or saved_candidate_id != candidate_id
            ):
                raise ValueError(
                    "Research report candidate_id does not match the "
                    "candidate."
                )
            saved_claim_digest = saved_data.get("candidate_claim_sha256")
            if saved_claim_digest != claim_digest:
                raise ValueError(
                    "Research report candidate claim digest does not match "
                    "the candidate."
                )

            current_record, _current_store_digest = (
                candidate_store.get_candidate_snapshot(CANDIDATE_FILE, post)
            )
            if not isinstance(current_record, dict):
                raise ValueError("Candidate changed while research was running.")
            current_claim_digest = candidate_store.candidate_claim_sha256(
                current_record
            )
            if current_claim_digest != claim_digest:
                raise ValueError(
                    "Candidate claim changed while research was running."
                )

            completed_status = saved_data.get("status", "partial")
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            if sha256_file(report_path) != report_digest:
                raise ValueError(
                    "Research report changed while research was completing."
                )

            updates = {
                "research_report": str(report_path),
                "research_report_sha256": report_digest,
                "research_sources_count": len(saved_data.get("sources", [])),
                # Bind the report to this candidate so later gates can reject
                # a report that belongs to a different candidate.
                "research_candidate_id": saved_candidate_id,
                "candidate_claim_sha256": claim_digest,
                "research_status": (
                    "COMPLETED" if completed_status == "completed" else "PARTIAL"
                ),
            }
        except Exception as error:
            updates = {
                "research_status": "RESEARCH_ERROR",
                "research_error": str(error)[:500],
            }
            print("Research failed:", error)

        remove_fields = ()
        if "research_error" in updates:
            # A failed research leaves no usable report or evidence binding:
            # every stale binding field is cleared so no later stage can use
            # an outdated report.
            remove_fields = (
                tuple(RESEARCH_BINDING_FIELDS) + tuple(EVIDENCE_BINDING_FIELDS)
            )
        else:
            # A new report revision invalidates any earlier evidence bound to
            # the previous report bytes.
            remove_fields = (
                ("research_error",) + tuple(EVIDENCE_BINDING_FIELDS)
            )

        updated = candidate_store.patch_candidate(
            CANDIDATE_FILE,
            post,
            updates,
            remove=remove_fields,
            expected={
                "candidate_id": post.get("candidate_id"),
                "text": post.get("text"),
                "candidate_claim_sha256": post.get(
                    "candidate_claim_sha256"
                ),
                "ai_review_status": ai_status,
                "research_status": research_status,
                "research_report": post.get("research_report"),
                "research_report_sha256": post.get(
                    "research_report_sha256"
                ),
            },
        )
        if updated is None:
            # Another process changed this candidate's research state while
            # the request was in flight; do not overwrite that newer state.
            continue

        post.update(updates)
        for field in remove_fields:
            post.pop(field, None)

        if "research_status" in updates:
            print("Research status:", updates["research_status"])
        if "research_sources_count" in updates:
            print("Sources collected:", updates["research_sources_count"])
        if "research_report" in updates:
            print("Saved report:", updates["research_report"])

        processed += 1

    print(f"\nResearch pass finished. Processed: {processed}")
    print(
        "Research is grounding only. Independent evidence verification is "
        "mandatory before content generation or publishing."
    )
    print("No content was generated or published.")
    return {"status": "COMPLETED", "processed": processed}


if __name__ == "__main__":
    research_candidates()
