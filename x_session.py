import subprocess
import time
import json
import hashlib
from pathlib import Path

import candidate_store

from android_control import (
    ShizukuTimeoutError,
    launch_x_and_capture,
    scroll_x_and_capture,
    expand_x_post_and_capture,
)
from post_detector import analyze, update_saved_posts
from ai.trend_reviewer import review_post
from research.research_agent import research_topic
from ai.content_approval import (
    check_content_approval,
    requires_evidence_verification,
)

MAX_SCREENS = 50
MAX_EXPANSIONS = 3


def expansion_key(candidate):
    """Identify a post across screens without relying on exact OCR."""
    author = " ".join((candidate.get("author") or "").split()).lower()
    text = " ".join((candidate.get("text") or "").split()).lower()[:80]
    return author, text


def run_x_session(
    max_duration_seconds=30,
    review_candidates=False,
    research_candidates=False,
    expand_posts=False,
    save_candidates=False,
    strict_evidence=None,
    until_found=True,
    max_screens=None,
    max_expansions=None,
):
    if type(max_duration_seconds) not in (int, float) or max_duration_seconds <= 0:
        raise ValueError("Session duration must be a positive number.")
    if type(expand_posts) is not bool:
        raise TypeError("expand_posts must be True or False.")
    strict_evidence_requested = strict_evidence
    if strict_evidence is None:
        strict_evidence = requires_evidence_verification()
    if type(strict_evidence) is not bool:
        raise TypeError("strict_evidence must be True or False.")
    if type(until_found) is not bool:
        raise TypeError("until_found must be True or False.")
    if max_screens is None:
        max_screens = MAX_SCREENS
    if (
        isinstance(max_screens, bool)
        or not isinstance(max_screens, int)
        or max_screens <= 0
    ):
        raise ValueError("max_screens must be a positive integer.")
    if max_expansions is None:
        max_expansions = MAX_EXPANSIONS
    if (
        isinstance(max_expansions, bool)
        or not isinstance(max_expansions, int)
        or max_expansions <= 0
    ):
        raise ValueError("max_expansions must be a positive integer.")
    if (
        strict_evidence is True
        and strict_evidence_requested is not None
        and not research_candidates
    ):
        # An explicit strict-evidence request without research is a
        # conflicting configuration. The default call (None) resolves to
        # strict verification where research is a separate opt-in.
        raise ValueError(
            "Strict evidence verification requires research_candidates=True."
        )

    started = time.monotonic()
    screens_scanned = 0
    candidates_found = []
    expansions_done = 0
    expanded_keys = set()
    expansion_previewed = False

    print("\n========== X DRY-RUN SESSION ==========")
    print("Maximum duration:", max_duration_seconds, "seconds")
    print(
        "Until found:",
        (
            f"ENABLED (safety cap: {max_screens} screens)"
            if until_found
            else "DISABLED"
        ),
    )
    print("Candidate saving:", "ENABLED" if save_candidates else "DISABLED")
    print("Gemini review:", "ENABLED" if review_candidates else "DISABLED")
    print("Research:", "ENABLED" if research_candidates else "DISABLED")
    print(
        "Evidence verification:",
        "ENABLED (strict gate)" if strict_evidence else "SKIPPED (AI review gate)",
    )
    print(
        "Post expansion:",
        (
            f"ENABLED (max {max_expansions} verified taps)"
            if expand_posts
            else "PREVIEW ONLY"
        ),
    )
    print("Publishing: DISABLED")

    screenshot = launch_x_and_capture()

    while True:
        screens_scanned += 1
        print(f"\n--- X screen {screens_scanned} ---")

        analysis = analyze(
            screenshot,
            dry_run=not save_candidates,
            return_details=True,
        )
        candidates = analysis["qualified"]
        expansion_candidates = analysis["expansion_candidates"]

        if candidates:
            candidates_found.extend(candidates)

        eligible_expansions = [
            candidate
            for candidate in expansion_candidates
            if expansion_key(candidate) not in expanded_keys
        ]

        if (
            eligible_expansions
            and expansions_done < max_expansions
            and not expansion_previewed
        ):
            print("\nExpansion candidates found:", len(eligible_expansions))
            candidate = eligible_expansions[0]

            print("\nChecking detected Show more button:")

            if not expand_posts:
                expand_x_post_and_capture(
                    candidate,
                    screenshot_path=screenshot,
                    dry_run=True,
                )
                expansion_previewed = True
                print("Preview only; continuing the X scan.")
            else:
                print(
                    "Live expansion explicitly enabled; attempting a "
                    "verified tap."
                )

                expanded_screenshot = expand_x_post_and_capture(
                    candidate,
                    screenshot_path=screenshot,
                    dry_run=False,
                )

                if expanded_screenshot is None:
                    raise RuntimeError("Expansion did not return a screenshot.")

                expansions_done += 1
                expanded_keys.add(expansion_key(candidate))
                screenshot = expanded_screenshot

                print("\nAnalyzing the expanded screenshot...")
                expanded_analysis = analyze(
                    screenshot,
                    dry_run=not save_candidates,
                    return_details=True,
                )
                expanded_qualified = expanded_analysis["qualified"]

                if expanded_qualified:
                    for expanded_candidate in expanded_qualified:
                        expanded_region = expanded_candidate.get(
                            "screen_region", {}
                        )
                        expanded_key = (
                            expanded_candidate.get("author"),
                            expanded_region.get("top"),
                        )

                        existing_index = next(
                            (
                                index for index, existing in enumerate(
                                    candidates_found
                                )
                                if (
                                    existing.get("author"),
                                    existing.get("screen_region", {}).get("top"),
                                ) == expanded_key
                            ),
                            None,
                        )

                        if existing_index is None:
                            candidates_found.append(expanded_candidate)
                        else:
                            candidates_found[existing_index] = expanded_candidate

                    print("Qualifying candidate found after expansion.")
                    break

                print("Expanded post did not meet the local threshold.")
                print("Continuing the X scan; can expand other related posts.")

        if candidates:
            print("\nQualifying candidates found.")
            break

        if screens_scanned >= max_screens:
            print(
                f"\nSafety screen limit reached ({max_screens} screens); "
                "stopping without a qualifying post."
            )
            break

        elapsed = time.monotonic() - started
        remaining = max_duration_seconds - elapsed

        if remaining <= 0:
            if until_found:
                print(
                    "\nTime limit reached; continuing until a qualifying "
                    "post is found."
                )
            else:
                print("\nTime limit reached.")
                break

        print("No qualifying candidates. Scrolling X...")
        try:
            screenshot = scroll_x_and_capture()
        except (subprocess.TimeoutExpired, ShizukuTimeoutError):
            # Only a genuine device timeout stops the session.  Other runtime
            # failures (Shizuku unavailable, command failure, screenshot
            # failure, programming errors) must propagate instead of being
            # misreported as an empty successful session.
            print("X scroll timed out; stopping the session.")
            break

    elapsed = time.monotonic() - started

    if review_candidates and candidates_found:
        print("\n========== OPTIONAL GEMINI REVIEW ==========")
        for index, candidate in enumerate(candidates_found, start=1):
            print(f"Reviewing in-memory candidate {index}/{len(candidates_found)}...")
            try:
                review = review_post(candidate)
                candidate["ai_review"] = review
                candidate["ai_review_status"] = review["status"]
                print("AI decision:", review["status"])
                print("Reason:", review["reason"])
            except Exception as error:
                candidate["ai_review_status"] = "AI_REVIEW_ERROR"
                candidate["ai_review_error"] = str(error)[:500]
                print("Review failed:", error)
        print("Gemini results are attached in memory only.")

    if research_candidates and candidates_found:
        if not review_candidates:
            raise ValueError(
                "Research requires review_candidates=True."
            )

        print("\n========== OPTIONAL RESEARCH ==========")
        eligible_statuses = {"APPROVED_FOR_RESEARCH", "NEEDS_VERIFICATION"}

        for index, candidate in enumerate(candidates_found, start=1):
            review_status = candidate.get("ai_review_status")
            if review_status not in eligible_statuses:
                print(f"Candidate {index}: skipped; review status is {review_status}.")
                continue

            print(f"Researching in-memory candidate {index}/{len(candidates_found)}...")
            try:
                candidate_id = candidate.get("candidate_id")
                if not isinstance(candidate_id, str) or not candidate_id.strip():
                    raise ValueError(
                        "Candidate has no candidate_id for research binding."
                    )
                claim_digest = candidate_store.bind_candidate_claim(
                    candidate,
                    require_complete=True,
                )
                report, report_path = research_topic(
                    topic=candidate.get("text", ""),
                    extra_context=json.dumps(
                        candidate.get("ai_review", {}),
                        ensure_ascii=False,
                    ),
                    candidate_id=candidate_id,
                    candidate_claim_sha256=claim_digest,
                )

                report_path = Path(report_path)
                report_bytes = report_path.read_bytes()
                report_digest = hashlib.sha256(report_bytes).hexdigest()
                research_data = json.loads(report_bytes.decode("utf-8"))
                if not isinstance(research_data, dict):
                    raise ValueError(
                        "Research report must contain a JSON object."
                    )
                if research_data.get("candidate_id") != candidate_id:
                    raise ValueError(
                        "Research report candidate_id does not match the "
                        "candidate."
                    )
                if research_data.get("candidate_claim_sha256") != claim_digest:
                    raise ValueError(
                        "Research report candidate claim digest does not match "
                        "the candidate."
                    )
                candidate["research_report"] = str(report_path)
                candidate["research_report_sha256"] = report_digest
                candidate["research_candidate_id"] = candidate_id
                candidate["research_sources_count"] = len(
                    research_data.get("sources", [])
                    if isinstance(research_data.get("sources", []), list)
                    else []
                )
                candidate["research_status"] = (
                    "COMPLETED"
                    if research_data.get("status") == "completed"
                    else "PARTIAL"
                )
                candidate["research_data"] = research_data

                if strict_evidence:
                    if (
                        research_data.get("status") == "completed"
                        and research_data.get("sources")
                    ):
                        from research.evidence_verifier import (
                            verify_research_data,
                        )

                        verification = verify_research_data(
                            candidate,
                            research_data,
                            research_report_sha256=report_digest,
                        )
                        candidate["evidence_verification"] = verification
                        candidate["evidence_verification_status"] = "COMPLETED"
                        candidate["evidence_verdict"] = verification["verdict"]
                        print("Evidence verdict:", verification["verdict"])
                    else:
                        candidate["evidence_verification_status"] = "INCOMPLETE"
                        candidate["evidence_verdict"] = (
                            "NEEDS_FURTHER_RESEARCH"
                        )
                        print(
                            "Evidence check skipped: research is incomplete "
                            "or has no sources."
                        )
                else:
                    candidate["evidence_verification_status"] = "SKIPPED"
                    print(
                        "Evidence verification skipped: AI review is the "
                        "approval gate."
                    )

            except Exception as error:
                candidate["research_status"] = candidate.get(
                    "research_status", "RESEARCH_ERROR"
                )
                candidate["research_error"] = str(error)[:500]
                print("Research or verification failed:", error)

            approval = check_content_approval(
                candidate,
                require_verification=strict_evidence,
            )
            candidate["content_approval"] = approval
            candidate["content_approval_mode"] = approval["mode"]
            candidate["content_approval_status"] = approval["status"]
            print("Content approval:", approval["status"])
            for reason in approval["reasons"]:
                print("-", reason)
            for note in approval["notes"]:
                print("Note:", note)

        if save_candidates:
            print("Research and approval results will be persisted at session end.")
        else:
            print(
                "Research and approval results remain in memory; "
                "candidate file is untouched."
            )

    if save_candidates and candidates_found:
        updated = update_saved_posts(candidates_found)
        print("Persisted enriched candidate records:", updated)

    print("\n========== X SESSION SUMMARY ==========")
    print("Screens scanned:", screens_scanned)
    print("Candidates found:", len(candidates_found))
    print("Elapsed seconds:", round(elapsed, 1))
    print("Candidate saving:", "ENABLED" if save_candidates else "DISABLED")
    print(
        "Approval mode:",
        "EVIDENCE_VERIFIED" if strict_evidence else "AI_REVIEW_ONLY",
    )
    print("Session finished.")

    return candidates_found


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Capture and analyze the X feed. No publishing."
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=30,
        help=(
            "Session duration in seconds. With --until-found (default), "
            "scanning continues after this limit until a post is found or "
            "the safety screen cap is reached. Default: 30."
        ),
    )
    parser.add_argument(
        "--stop-after-duration",
        dest="until_found",
        action="store_false",
        help=(
            "Stop at --duration even if no qualifying post was found. "
            "Default: keep scanning until a post is found or the safety "
            "screen cap is reached."
        ),
    )
    parser.add_argument(
        "--max-screens",
        type=int,
        default=None,
        help=(
            "Safety cap on screens scanned while --until-found is active "
            f"(default: {MAX_SCREENS})."
        ),
    )
    parser.add_argument(
        "--save-candidates",
        action="store_true",
        help="Persist qualifying posts to output/trends/captured_posts.json.",
    )
    parser.add_argument(
        "--review",
        action="store_true",
        help="Run the Gemini trend review on in-memory candidates.",
    )
    parser.add_argument(
        "--research",
        action="store_true",
        help=(
            "Research reviewed candidates for grounding "
            "(requires --review; does not block content by default)."
        ),
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=None,
        help=(
            "Require completed research and VERIFIED_FOR_CONTENT evidence "
            "before approval. Default: AI review only."
        ),
    )
    parser.add_argument(
        "--expand",
        action="store_true",
        help=(
            "Allow verified Show more taps (default: preview only). "
            "Each tap is screen-stability checked."
        ),
    )
    parser.add_argument(
        "--max-expansions",
        type=int,
        default=None,
        help=(
            "Maximum verified Show more taps per session when --expand is "
            f"active (default: {MAX_EXPANSIONS})."
        ),
    )
    args = parser.parse_args()

    run_x_session(
        max_duration_seconds=args.duration,
        review_candidates=args.review,
        research_candidates=args.research,
        expand_posts=args.expand,
        save_candidates=args.save_candidates,
        strict_evidence=args.strict_evidence,
        until_found=args.until_found,
        max_screens=args.max_screens,
        max_expansions=args.max_expansions,
    )
