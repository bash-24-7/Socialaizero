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


def main(strict_evidence=None, publish_enabled=None):
    """Run the manual content pipeline without a publication stage.

    Evidence verification is MANDATORY: an explicit ``strict_evidence=False``
    cannot skip it, and no environment variable can disable the gate.

    ``publish_enabled`` is retained only as a compatibility argument and is
    ignored. Publication is intentionally unavailable from this manual
    pipeline because it cannot enforce the production scheduler's policy,
    quota, exact-export, reservation, and reconciliation gates. The canonical
    publication path is ``production_orchestrator.run_cycle()`` under the
    persistent supervisor.
    """
    # Compatibility arguments only. Evidence verification is mandatory, and
    # this entry point never selects a publisher.
    del strict_evidence, publish_enabled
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

    log(
        "Publication: disabled in the manual content pipeline; use the "
        "supervised production orchestrator."
    )

    for name, function in stages:
        run_stage(name, function)

    log("PIPELINE FINISHED")
    log("=" * 45)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Run review, mandatory evidence verification, and content "
            "generation. This manual entry point never publishes; use the "
            "supervised production orchestrator for the canonical MBS path."
        )
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=None,
        help=(
            "Deprecated no-op: evidence verification and a "
            "VERIFIED_FOR_CONTENT verdict are always required."
        ),
    )
    args = parser.parse_args()

    main(strict_evidence=args.strict_evidence)
