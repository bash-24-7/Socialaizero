"""Coordinate one automated SocialAI Zero run without publishing.

This is a thin orchestrator over the existing modules: dynamic topic
selection → bounded X collection → optional full-post capture → capture
gating → persistent run history. It never taps Publish, creates a draft,
consumes the one-post reservation, or writes protected production data.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import automation_scheduler
import full_post_capture
import post_detector
import topic_discovery
from publishing import dry_run_guard

PROJECT = Path(__file__).parent
DEFAULT_RESULT_PATH = PROJECT / "output" / "analysis" / "automation_run_history.json"

_STATUS_TERMINAL = {
    "NO_ELIGIBLE_TOPIC", "SKIPPED", "FAILED", "COMPLETED",
}

_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on",
    "with", "by", "new", "from", "via", "is", "are", "be", "this",
    "that", "filter", "retweets", "or", "announces", "announced",
    "introduces", "introduced", "unveils", "unveiled", "begins",
    "released", "launch", "launches", "launched", "says", "warns",
    "reports", "its", "its", "major", "next-generation", "today",
}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


MAX_X_QUERY_CHARS = 100


def _bounded_query(selection, topic):
    """Derive a concise 2-5 keyword X query from the specific topic.

    Headlines are never reused verbatim. Keywords come from the topic text
    with project stopwords removed; the result is revalidated against both
    the concise target (<=45 chars) and the hard 100-character limit.
    """
    words = [
        word.lower() for word in
        re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*",
                   str(selection.get("topic") or topic))
        if word.lower() not in _STOPWORDS
    ]
    seen = set()
    keywords = []
    for word in words:
        if word not in seen:
            seen.add(word)
            keywords.append(word)
    if not keywords:
        keywords = [w.lower() for w in
                    re.findall(r"[A-Za-z0-9]+", str(topic))][:5]
    query = " ".join(keywords[:5]).strip()
    while len(query) > 45 and len(query.split()) > 2:
        query = " ".join(query.split()[:-1])
    return query[:MAX_X_QUERY_CHARS].rstrip()


def build_topic_config(selection):
    """Translate a discovery result into an x_collection topic config."""
    topic = str(
        selection.get("niche") or selection.get("topic") or "Dynamic Topic"
    )
    query = _bounded_query(selection, topic)
    terms = {
        word for word in re.findall(r"[a-z0-9][a-z0-9'-]*",
                                    f"{topic} {query}".lower())
        if word not in _STOPWORDS and len(word) >= 2
    }
    return {
        "topic": topic,
        "primary_query": query,
        "alternatives": [],
        "terms": sorted(terms),
        "discovered_topic": selection.get("topic"),
        "provenance": selection.get("provenance"),
    }


def run_collection(topics, **kwargs):
    """Default collection boundary; injectable for tests and dry runs."""
    import x_collection
    return x_collection.run_collection_session(topics=topics, **kwargs)


_CAPTURE_PROVENANCE_KEYS = (
    "search_query", "search_verified", "verified_search_query",
    "search_screen_verified_at", "latest_verified",
    "screenshot_sha256", "screenshot_reference",
    "hierarchy_evidence", "collected_at",
)


def _capture_provenance(record):
    """Verified search/Latest provenance carried into capture evidence."""
    return {key: record.get(key) for key in _CAPTURE_PROVENANCE_KEYS
            if record.get(key) is not None}


def default_capture(record):
    """Real full-post capture boundary (only invoked by live X sessions)."""
    import android_control
    import post_detector
    return full_post_capture.capture_full_post(
        record,
        capture_screen=android_control.capture_screen,
        scroll=android_control.scroll_x_results,
        extract_words=post_detector.extract_words,
        expand=android_control.expand_x_post_control,
        capture_hierarchy=android_control.capture_ui_hierarchy,
        provenance=_capture_provenance(record),
    )


def default_complete_fn(post):
    """Real full-post completion boundary for truncated X extractions."""
    import android_control
    import post_detector

    def guarded_capture_screen():
        import foreground_guard
        foreground_guard.validate_foreground()
        return android_control.capture_screen()

    def guarded_scroll():
        import foreground_guard
        foreground_guard.validate_foreground()
        out = android_control.scroll_x_results()
        foreground_guard.validate_foreground()
        return out

    # Verified search/Latest provenance must survive onto every captured
    # post and all subsequent screens/evidence in the capture record.
    provenance = _capture_provenance(post)
    try:
        capture = full_post_capture.capture_full_post(
            post,
            capture_screen=guarded_capture_screen,
            scroll=guarded_scroll,
            extract_words=post_detector.extract_words,
            expand=android_control.expand_x_post_control,
            capture_hierarchy=android_control.capture_ui_hierarchy,
            provenance=provenance,
        )
    except Exception as error:
        failed = dict(post)
        failed["capture_error"] = {
            "type": type(error).__name__,
            "message": str(error)[:200],
        }
        failed["capture_status"] = "CAPTURE_FAILED"
        failed["stitch_status"] = "STITCH_UNVERIFIED"
        return failed
    return post_detector.promote_capture_completeness(post, capture)


def publishing_decision(result, *, env=None):
    """Return True only for an explicit eligible result in a live config."""
    if not isinstance(result, dict) or result.get("eligible") is not True:
        return False
    if not result.get("candidate_id"):
        return False
    try:
        dry_run_guard.assert_publish_action_allowed(
            action="runner_publishing_decision", environ=env
        )
    except dry_run_guard.PublishingSafetyError:
        return False
    return True


def _load_history(path):
    if not path or not Path(path).is_file():
        return {"version": 1, "runs": []}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "runs": []}
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        return {"version": 1, "runs": []}
    return data


def _save_history(path, history):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    temp.replace(path)


def run_scheduled_session(*, day=None, now=None, env=None,
                          topic_state_path=None, result_path=None,
                          collect_fn=None, capture_fn=None,
                          selection_fn=None, collection_kwargs=None,
                          claim_authorization=None,
                          require_claim_authorization=True):
    """Claim one of today's scheduled triggers and run it safely.

    Production scheduled claims require supervisor-issued authorization.
    Isolated fixture/test use may pass `require_claim_authorization=False`
    only with an isolated temp scheduler state path; production paths still
    fail closed inside `automation_scheduler.claim_run`.
    """
    plan = automation_scheduler.plan_day(day=day, env=env)
    effective_require_auth = require_claim_authorization
    if claim_authorization is None and require_claim_authorization:
        try:
            sp = automation_scheduler._resolve_state_path(None, env).resolve()
            if not automation_scheduler._is_production_state_path(sp):
                effective_require_auth = False
        except (OSError, RuntimeError):
            effective_require_auth = require_claim_authorization
    for window in plan.get("windows", []):
        claim = automation_scheduler.claim_run(
            window, now=now, env=env,
            claim_authorization=claim_authorization,
            require_claim_authorization=effective_require_auth,
        )
        if not claim.get("claimed"):
            continue
        # An idempotent claim means another caller already owns this run.
        # Never execute or finalize it from a different automation_runner
        # invocation; that would violate no-overlap/fail-closed invariants.
        if claim.get("idempotent"):
            return {
                "claimed": True,
                "idempotent": True,
                "run_id": claim["run_id"],
                "session": None,
                "error_code": "ALREADY_CLAIMED_BY_ACTIVE_CALLER",
            }
        session = run_automated_session(
            topic_state_path=topic_state_path,
            result_path=result_path,
            env=env, now=now,
            collect_fn=collect_fn, capture_fn=capture_fn,
            selection_fn=selection_fn,
            collection_kwargs=collection_kwargs,
        )
        try:
            automation_scheduler.record_run(
                claim["run_id"],
                started_at=_now_iso(), finished_at=_now_iso(),
                result=session, env=env,
            )
        except automation_scheduler.SchedulerError as error:
            # A claimed run that vanished from the state store must not
            # crash the scheduler flow; report it as an error result.
            return {
                "claimed": True,
                "run_id": claim["run_id"],
                "session": session,
                "error": str(error),
            }
        return {
            "claimed": True,
            "run_id": claim["run_id"],
            "session": session,
        }
    return {
        "claimed": False,
        "error_code": "NO_CLAIMABLE_TRIGGER",
        "session": None,
    }


def run_automated_session(*, topic_state_path=None, result_path=None,
                          env=None, now=None, collect_fn=None,
                          capture_fn=None, selection_fn=None,
                          collection_kwargs=None):
    """Run one bounded, non-publishing automation session."""
    env = env if env is not None else os.environ
    selector = selection_fn or topic_discovery.select_topic
    selection = selector(
        state_path=topic_state_path, now=now, env=env
    )
    status = selection.get("status") if isinstance(selection, dict) else None
    if status in {"NO_ELIGIBLE_TOPIC", "COOLDOWN"}:
        return {
            "status": status,
            "selection": selection,
            "candidates": [],
            "eligible_candidate_ids": [],
            "reason": "NO_ELIGIBLE_TOPIC",
        }

    topic_config = build_topic_config(selection)
    collector = collect_fn or run_collection
    kwargs = dict(collection_kwargs or {})
    kwargs.setdefault("min_target_candidates", 1)
    kwargs.setdefault("save", True)
    kwargs.setdefault("complete_fn", default_complete_fn)
    collection_result = collector(topics=[topic_config], **kwargs)
    if isinstance(collection_result, tuple):
        candidates = collection_result[0] or []
        collection_report = collection_result[1] or {}
    elif isinstance(collection_result, dict):
        candidates = collection_result.get("candidates", [])
        collection_report = collection_result.get("report", {})
    else:
        candidates = []
        collection_report = {}

    enriched = []
    eligible = []
    for candidate in candidates or []:
        record = dict(candidate)
        if record.get("screenshot_reference"):
            capture = (capture_fn or default_capture)(record)
            if isinstance(capture, dict):
                record["capture_status"] = capture.get("capture_status")
                record["stitch_status"] = capture.get("stitch_status")
                record["capture_evidence"] = capture
        gate_reason = None
        if not post_detector.capture_is_verified(record):
            gate_reason = "CAPTURE_INCOMPLETE"
        record["gate_reason"] = gate_reason
        if gate_reason is None:
            eligible.append(record.get("candidate_id"))
        enriched.append(record)

    result = {
        "status": "COMPLETED" if eligible else "NO_ELIGIBLE_TOPIC",
        "selection": selection,
        "topic_config": topic_config,
        "collection_report": collection_report,
        "candidates": enriched,
        "eligible_candidate_ids": eligible,
        "publishing_allowed": False,
        "recorded_at": _now_iso(),
    }
    if result_path:
        history = _load_history(result_path)
        history["runs"].append({
            "recorded_at": result["recorded_at"],
            "status": result["status"],
            "selection": selection,
            "eligible_candidate_ids": eligible,
        })
        _save_history(result_path, history)
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(
        description=(
            "Run one bounded, non-publishing scheduled SocialAI Zero "
            "automation session. Live publishing is never authorized here."
        )
    )
    parser.add_argument(
        "--once", action="store_true",
        help="run one scheduled trigger (default)",
    )
    parser.add_argument("--day", default=None, help="YYYY-MM-DD (default today)")
    parser.add_argument(
        "--topic-state", default=None, help="topic discovery state path"
    )
    args = parser.parse_args()
    outcome = run_scheduled_session(
        day=args.day, topic_state_path=args.topic_state
    )
    print(json.dumps({
        "claimed": outcome.get("claimed"),
        "run_id": outcome.get("run_id"),
        "status": (outcome.get("session") or {}).get("status"),
        "publishing_allowed": (outcome.get("session") or {}).get(
            "publishing_allowed", False
        ),
    }, indent=2))
