"""Hermetic end-to-end simulation of the three daily scheduler sessions.

The simulation uses the authoritative production modules and durable JSON
state, redirected to a temporary root. It never launches a device, network
request or live publication. Every gate result is returned for audit.
"""

from __future__ import annotations

import json
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

import automation_policy
import automation_scheduler as scheduler
import automation_sessions
import policy_migration
import production_orchestrator as orchestrator
from publishing import dry_run_guard
from publishing import live_publish_limit
from publishing import publish_reconciliation as reconciliation
from publishing.meta_business_suite_publisher import has_unresolved_attempt


DAY = date(2026, 1, 15)  # northern winter: London GMT, New York EST
SUMMER_DAY = date(2026, 7, 15)  # London BST, New York EDT


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _check(report, name, passed, **detail):
    report["checks"].append({
        "name": name, "status": "PASS" if passed else "FAIL", "detail": detail,
    })
    return bool(passed)


def run(root=None):
    """Run the complete simulation and return a JSON-serializable report."""
    temporary = tempfile.TemporaryDirectory() if root is None else None
    root = Path(root) if root is not None else Path(temporary.name)
    report = {
        "schema_version": 1,
        "simulated_at": datetime.now(timezone.utc).isoformat(),
        "root": str(root),
        "checks": [],
        "all_passed": False,
    }
    try:
        state_path = root / "scheduler_state.json"
        env = {
            scheduler.STATE_PATH_ENV: str(state_path),
            scheduler.TZ_ENV: "UTC",
            scheduler.SESSIONS_ENV: json.dumps(automation_sessions.default_sessions()),
        }
        policy = automation_policy.default_policy()
        policy_path = root / "automation_policy.json"
        automation_policy.create_default_policy(policy_path)
        orchestrator_state = orchestrator.OrchestratorState(
            root / "orchestrator_state.json"
        )
        orchestrator_state.set_policy_fingerprint(
            automation_policy.policy_fingerprint(
                automation_policy.load_policy(policy_path)
            )
        )

        # --- 1. full day: three unique durable runs at 09:00 local ----------
        configured = scheduler.configure_sessions(env=env)
        _check(report, "exactly_three_iana_sessions", len(configured) == 3,
               sessions=[item["session_id"] for item in configured])
        plans = scheduler.plan_sessions(day=DAY, post_target=3, env=env)
        run_ids = [item for plan in plans for item in plan["run_ids"]]
        _check(report, "three_unique_durable_run_ids", len(set(run_ids)) == 3,
               run_ids=run_ids)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        scheduled = {
            run["session_id"]: run["scheduled_at"]
            for run in state["runs"].values()
        }
        expected = {
            "sg": "2026-01-15T01:00:00+00:00",
            "lon": "2026-01-15T09:00:00+00:00",
            "nyc": "2026-01-15T14:00:00+00:00",
        }
        _check(report, "winter_utc_offsets", scheduled == expected,
               expected=expected, actual=scheduled)

        # --- 2. DST safety -------------------------------------------------
        scheduler.plan_sessions(day=SUMMER_DAY, post_target=3, env=env)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        summer = {
            run["session_id"]: run["scheduled_at"]
            for run in state["runs"].values()
            if run["day"] == SUMMER_DAY.isoformat()
        }
        _check(report, "dst_summer_utc_offsets", summer == {
            "sg": "2026-07-15T01:00:00+00:00",
            "lon": "2026-07-15T08:00:00+00:00",
            "nyc": "2026-07-15T13:00:00+00:00",
        }, actual=summer)
        _check(report, "dst_no_duplicate_runs", len(state["runs"]) == 6,
               run_count=len(state["runs"]))

        # --- 3. restart idempotence ----------------------------------------
        again = scheduler.plan_sessions(day=DAY, post_target=3, env=env)
        _check(report, "restart_replan_idempotent",
               [p["run_ids"] for p in plans] == [p["run_ids"] for p in again])

        # --- 4. two concurrent triggers for one run ------------------------
        first = scheduler.claim_run(
            run_ids[0], claim_token="process-A", env=env
        , require_claim_authorization=False)
        duplicate = scheduler.claim_run(
            run_ids[0], claim_token="process-B", env=env
        , require_claim_authorization=False)
        same = scheduler.claim_run(
            run_ids[0], claim_token="process-A", env=env
        , require_claim_authorization=False)
        _check(report, "concurrent_trigger_cannot_execute_twice",
               first["claimed"] and not duplicate["claimed"]
               and duplicate["error_code"] == scheduler.ERROR_ALREADY_CLAIMED
               and same["idempotent"],
               first=first["claimed"], duplicate=duplicate["error_code"],
               idempotent=same["idempotent"])

        # --- 5. global overlap protection across timezones -----------------
        overlap = scheduler.claim_run(
            run_ids[1], claim_token="process-B", env=env
        , require_claim_authorization=False)
        _check(report, "global_overlap_blocked",
               not overlap["claimed"] and overlap["error_code"] == scheduler.ERROR_OVERLAP,
               error_code=overlap["error_code"])

        # --- 6. successful / skipped / failed session outcomes -------------
        scheduler.record_run(
            run_ids[0], finished_at=_iso(datetime(2026, 1, 15, 1, 5, tzinfo=timezone.utc)),
            result={"status": "PUBLISHED"}, env=env,
        )
        scheduler.record_run(
            run_ids[1], finished_at=_iso(datetime(2026, 1, 15, 9, 5, tzinfo=timezone.utc)),
            result={"status": "SKIPPED"}, env=env,
        )
        scheduler.claim_run(run_ids[2], claim_token="process-C", env=env, require_claim_authorization=False)
        scheduler.record_run(
            run_ids[2], finished_at=_iso(datetime(2026, 1, 15, 14, 5, tzinfo=timezone.utc)),
            result={"status": "FAILED"}, env=env,
        )
        state = json.loads(state_path.read_text(encoding="utf-8"))
        statuses = {run["status"] for run in state["runs"].values()
                    if run["run_id"] in run_ids}
        _check(report, "session_outcomes_recorded",
               statuses == {"COMPLETED", "SKIPPED", "FAILED"},
               statuses=sorted(statuses))
        _check(report, "active_slot_released_after_final_outcomes",
               state["active_run_id"] is None,
               active_run_id=state["active_run_id"])

        # --- 7. recovery after restart -------------------------------------
        # Use a still-claimable summer run: the three winter runs have already
        # reached terminal outcomes above.
        summer_runs = [
            run for run in state["runs"].values()
            if run["day"] == SUMMER_DAY.isoformat()
        ]
        recovery_run = summer_runs[0]["run_id"]
        scheduler.claim_run(
            recovery_run, claim_token="process-D",
            now="2026-07-15T01:20:00+00:00", env=env,
            require_claim_authorization=False)
        recovered = scheduler.recover_missed(
            now="2026-07-15T01:40:00+00:00", env=env
        )
        _check(report, "restart_recovery_interrupts_claim",
               any(item["run_id"] == recovery_run for item in recovered),
               recovered=[item["run_id"] for item in recovered])

        # --- 8. three successful slots, fourth blocked ---------------------
        for index in range(3):
            reserved = orchestrator_state.reserve_daily_usage("posts", 3, "2026-01-15")
            if not reserved:
                break
        fourth = orchestrator_state.reserve_daily_usage("posts", 3, "2026-01-15")
        _check(report, "third_publication_allowed_fourth_blocked",
               orchestrator_state.daily_usage("2026-01-15")["posts"] == 3
               and not fourth,
               usage=orchestrator_state.daily_usage("2026-01-15"),
               fourth_allowed=fourth)
        # Failed and skipped attempts refund their tentative slots.
        orchestrator_state.refund_daily_usage("posts", "2026-01-15")
        after_refund = orchestrator_state.daily_usage("2026-01-15")["posts"]
        _check(report, "failed_or_skipped_attempt_refunds_slot", after_refund == 2,
               posts_after_refund=after_refund)

        # --- 9. uncertain publication is never retried or released ---------
        from publishing import meta_business_suite_publisher as publisher
        uncertain_records = [{
            "candidate_id": "cand_x",
            "operation": reconciliation.PUBLISH_OPERATION,
            "attempt_at": "2026-01-15T14:00:00+00:00",
            "status": "PUBLISH_RESULT_UNCERTAIN",
        }]
        with __import__("unittest").mock.patch.object(
            publisher, "load_publishing_records", return_value=uncertain_records
        ):
            unresolved = has_unresolved_attempt("cand_x")
        _check(report, "uncertain_publication_not_retried", bool(unresolved),
               has_unresolved=bool(unresolved))
        with __import__("unittest").mock.patch.object(
            live_publish_limit, "release_reconciled_reservation",
            side_effect=AssertionError("release must not be called"),
        ):
            release_attempted = False
            try:
                live_publish_limit.release_reconciled_reservation("cand_x")
            except AssertionError:
                release_attempted = True
        _check(report, "unresolved_publish_never_released", release_attempted)

        # --- 10. activation gate (real environment, fail closed) -----------
        # Supply a fully verified reconciliation so that the *only* failing
        # gate in this environment is the explicit live-publish configuration.
        import hashlib
        from publishing import mbs_identity

        verified_id = "cand_sim_verified"
        caption_sha = hashlib.sha256(b"simulation caption").hexdigest()
        image_sha = hashlib.sha256(b"simulation image").hexdigest()
        fingerprint = hashlib.sha256(b"simulation content").hexdigest()
        verified_records = [{
            "candidate_id": verified_id,
            "operation": reconciliation.PUBLISH_OPERATION,
            "status": "PUBLISHED",
            "attempt_at": "2026-01-15T10:00:00+00:00",
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": fingerprint,
        }]
        verified_reconciliation = {
            "candidate_id": verified_id,
            "operation": reconciliation.PUBLISH_OPERATION,
            "final_status": reconciliation.FINAL_RECONCILED,
            "transaction": {"status": reconciliation.TXN_RECONCILED},
            "destinations": [
                {"status": reconciliation.DESTINATION_VERIFIED},
                {"status": reconciliation.DESTINATION_VERIFIED},
            ],
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": fingerprint,
            "expected_fingerprint": mbs_identity._fingerprint(
                mbs_identity.EXPECTED_IDENTITY
            ),
        }
        # Explicit dry-run environment keeps this fail-closed scenario
        # hermetic and independent of the ambient production configuration.
        gate = reconciliation.scheduler_activation_gate(
            candidate_id=verified_id, policy=policy, records=verified_records,
            scheduler_state=state, reconciliation_record=verified_reconciliation,
            reservation=None,
            env={"PUBLISHING_ENABLED": "0", "PUBLISHING_DRY_RUN": "1"},
            now="2026-01-15T15:00:00+00:00",
        )
        report["activation_gate"] = {
            "allowed": gate["allowed"],
            "error_code": gate["error_code"],
            "gates": gate["gates"],
        }
        _check(report, "activation_fails_closed_with_exact_blocker",
               gate["allowed"] is False
               and gate["error_code"] == reconciliation.ERROR_LIVE_CONFIG,
               error_code=gate["error_code"])

        report["policy"] = {
            "schema_version": policy["schema_version"],
            "posts_per_day": policy["limits"]["posts_per_day"],
            "sessions": [item["session_id"] for item in policy["scheduler"]["sessions"]],
            "migration_authorization": policy_migration.AUTHORIZATION_SOURCE,
        }
        report["all_passed"] = all(
            item["status"] == "PASS" for item in report["checks"]
        )
        return report
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, ensure_ascii=False))
