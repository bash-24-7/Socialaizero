from pathlib import Path

import candidate_store
from research.evidence_verifier import validate_evidence_for_candidate

BASE_DIR = Path.home() / "SocialAI-Zero"
CANDIDATE_FILE = BASE_DIR / "output" / "trends" / "captured_posts.json"

# Statuses that mean the AI trend review found the topic relevant and suitable
# for content. NEEDS_VERIFICATION is included because the default policy trusts
# the AI review; its caution note is carried into content generation.
AI_APPROVED_STATUSES = {
    "APPROVED_FOR_RESEARCH",
    "NEEDS_VERIFICATION",
}

# Retained for backwards compatibility only. Environment variables can no
# longer disable evidence verification; the gate is always mandatory.
STRICT_ENV_VAR = "SOCIALAI_REQUIRE_EVIDENCE_VERIFICATION"


def requires_evidence_verification():
    """Always True. Kept as a compatibility shim for existing callers.

    Evidence verification used to be an optional, env-var-controlled mode.
    It is now unconditionally required by check_content_approval(); no
    environment variable can turn it off.
    """
    return True


def _review_flags(post):
    """Return disqualifying flags recorded by the AI trend review."""
    review = post.get("ai_review")
    if not isinstance(review, dict):
        return []

    reasons = []

    if review.get("spam_or_engagement_bait"):
        reasons.append("AI review flagged spam or engagement bait.")

    if review.get("advertisement"):
        reasons.append("AI review flagged an advertisement.")

    return reasons


def _ai_review_status(post):
    status = post.get("ai_review_status")
    if status:
        return status

    review = post.get("ai_review")
    if isinstance(review, dict):
        return review.get("status")

    return None


def check_content_approval(post, require_verification=None):
    """Decide whether a candidate may generate review-ready content.

    Evidence verification is now MANDATORY. ``require_verification`` is kept
    only for API compatibility and is ignored: neither ``None`` nor an
    explicit ``False`` (nor any environment variable) can weaken the gate.

    All checks live in research.evidence_verifier.validate_evidence_for_candidate()
    so the content gate and the publishing gate share one implementation.
    """
    if not isinstance(post, dict):
        raise TypeError("Candidate must be a dictionary.")

    # Compatibility no-op: the strict gate is always enforced below.
    del require_verification

    evidence = validate_evidence_for_candidate(post)
    reasons = list(evidence["reasons"]) + list(_review_flags(post))

    return {
        "approved": not reasons,
        "status": "APPROVED" if not reasons else "BLOCKED",
        "mode": "EVIDENCE_VERIFIED",
        "reasons": reasons,
        "notes": [],
    }


def inspect_candidates(require_verification=None):
    if not CANDIDATE_FILE.exists():
        raise FileNotFoundError(CANDIDATE_FILE)

    try:
        posts, _digest = candidate_store.load_candidates_snapshot(CANDIDATE_FILE)
    except candidate_store.CandidateStoreError:
        raise

    approved_count = 0
    blocked_count = 0

    for index, post in enumerate(posts, 1):
        if not isinstance(post, dict):
            continue

        result = check_content_approval(
            post,
            require_verification=require_verification,
        )

        print(f"\nCandidate {index}")
        print("Approval:", result["status"])
        print("Mode:", result["mode"])

        if result["approved"]:
            approved_count += 1
            for note in result["notes"]:
                print("-", note)
        else:
            blocked_count += 1
            for reason in result["reasons"]:
                print("-", reason)

    print("\nApproval gate summary")
    print("Approved:", approved_count)
    print("Blocked:", blocked_count)
    print("No content generated or published.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Inspect the content approval gate. No content is generated."
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=None,
        help=(
            "Deprecated no-op: evidence verification is always required."
        ),
    )
    args = parser.parse_args()

    inspect_candidates(require_verification=args.strict_evidence)
