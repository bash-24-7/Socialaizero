import json
import os
from pathlib import Path

BASE_DIR = Path.home() / "SocialAI-Zero"
CANDIDATE_FILE = BASE_DIR / "output" / "trends" / "captured_posts.json"

# Statuses that mean the AI trend review found the topic relevant and suitable
# for content. NEEDS_VERIFICATION is included because the default policy trusts
# the AI review; its caution note is carried into content generation.
AI_APPROVED_STATUSES = {
    "APPROVED_FOR_RESEARCH",
    "NEEDS_VERIFICATION",
}

STRICT_ENV_VAR = "SOCIALAI_REQUIRE_EVIDENCE_VERIFICATION"


def requires_evidence_verification():
    """Return True when the optional strict evidence gate is enabled."""
    value = os.environ.get(STRICT_ENV_VAR, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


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

    Default policy (``require_verification=False`` or unset):
    the AI trend review is the approval gate. Research is optional grounding.

    Strict policy (``require_verification=True``):
    completed research plus a ``VERIFIED_FOR_CONTENT`` evidence verdict are
    required before content generation.
    """
    if not isinstance(post, dict):
        raise TypeError("Candidate must be a dictionary.")

    if require_verification is None:
        require_verification = requires_evidence_verification()

    reasons = list(_review_flags(post))
    notes = []
    ai_status = _ai_review_status(post)

    if not str(post.get("text", "")).strip():
        reasons.append("Candidate has no post text.")

    if require_verification:
        mode = "EVIDENCE_VERIFIED"
        verified_verdict = post.get("evidence_verdict") == "VERIFIED_FOR_CONTENT"

        # NEEDS_VERIFICATION may proceed only when independent evidence
        # verification has cleared the content.
        if ai_status == "NEEDS_VERIFICATION":
            if not verified_verdict:
                reasons.append(
                    "AI trend review requires verification and evidence "
                    "is not verified."
                )
        elif ai_status != "APPROVED_FOR_RESEARCH":
            reasons.append("AI trend review is not approved.")

        if post.get("research_status") not in {
            "COMPLETED",
            "COMPLETED_PENDING_VERIFICATION",
        }:
            reasons.append("Research is not completed.")

        if post.get("evidence_verification_status") != "COMPLETED":
            reasons.append("Evidence verification is incomplete.")

        if not verified_verdict:
            reasons.append("Evidence does not meet the verification requirement.")
    else:
        mode = "AI_REVIEW_ONLY"

        if ai_status not in AI_APPROVED_STATUSES:
            reasons.append("AI trend review is not approved.")
        elif ai_status == "NEEDS_VERIFICATION":
            notes.append(
                "AI review flagged claims for verification. Generated content "
                "must be human-reviewed before publishing."
            )

    approved = len(reasons) == 0

    return {
        "approved": approved,
        "status": "APPROVED" if approved else "BLOCKED",
        "mode": mode,
        "reasons": reasons,
        "notes": notes,
    }


def inspect_candidates(require_verification=None):
    if not CANDIDATE_FILE.exists():
        raise FileNotFoundError(CANDIDATE_FILE)

    posts = json.loads(
        CANDIDATE_FILE.read_text(encoding="utf-8")
    )

    if not isinstance(posts, list):
        raise ValueError("Candidate file must contain a JSON list.")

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
            "Require completed research and VERIFIED_FOR_CONTENT evidence. "
            "Default: AI review only."
        ),
    )
    args = parser.parse_args()

    inspect_candidates(require_verification=args.strict_evidence)
