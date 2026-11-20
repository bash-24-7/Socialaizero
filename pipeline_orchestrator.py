from datetime import datetime
from pathlib import Path
from datetime import timezone, timedelta

from ai.content_approval import requires_evidence_verification
from ai.trend_reviewer import review_pending_candidates
from research.research_coordinator import research_candidates
from research.evidence_verifier import run_verification
from ai.content_generator import generate_approved_content

BASE_DIR = Path.home() / "SocialAI-Zero"
LOG_DIR = BASE_DIR / "output" / "analysis"
TIMEZONE = timezone(timedelta(hours=6), name="BDT")


def log(message):
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(TIMEZONE).strftime(
        "%Y-%m-%d %H:%M:%S %Z"
    )

    line = f"[{timestamp}] {message}"
    print(line)

    with (LOG_DIR / "pipeline.log").open(
        "a", encoding="utf-8"
    ) as file:
        file.write(line + "\n")


def run_stage(name, function):
    log(f"START: {name}")

    try:
        function()
    except Exception as error:
        log(f"FAILED: {name}: {type(error).__name__}: {error}")
        raise

    log(f"FINISHED: {name}")


def main(strict_evidence=None):
    """Run review, research, optional verification, and content generation.

    Default policy: the AI trend review is the approval gate. Research is
    best-effort grounding and evidence verification is skipped.

    Strict policy: run evidence verification and require a
    ``VERIFIED_FOR_CONTENT`` verdict before content generation.
    """
    if strict_evidence is None:
        strict_evidence = requires_evidence_verification()

    log("=" * 45)
    log("SOCIALAI ZERO PIPELINE STARTED")
    log(
        "Approval mode: "
        + ("EVIDENCE_VERIFIED" if strict_evidence else "AI_REVIEW_ONLY")
    )

    stages = [
        ("AI trend review", review_pending_candidates),
        ("Independent research", research_candidates),
    ]

    if strict_evidence:
        stages.append(("Evidence verification", run_verification))

    stages.append((
        "Content approval and generation",
        lambda: generate_approved_content(
            require_verification=strict_evidence
        ),
    ))

    for name, function in stages:
        run_stage(name, function)

    log("PIPELINE FINISHED")
    log("Publishing is disabled.")
    log("=" * 45)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Run the review, research and content-generation pipeline. "
            "Nothing is published."
        )
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=None,
        help=(
            "Run evidence verification and require VERIFIED_FOR_CONTENT "
            "before content generation. Default: AI review only."
        ),
    )
    args = parser.parse_args()

    main(strict_evidence=args.strict_evidence)
