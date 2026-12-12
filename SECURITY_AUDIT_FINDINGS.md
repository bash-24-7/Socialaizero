# Security Audit Findings — SocialAI Zero

Date: 2026-12-02  
Scope: read-only security review of the current worktree plus changes made in this session.  
Live publishing / production activation: **none**.  
Protected production records: **unchanged**.

## Executive summary

- **No critical or high-severity issue** was introduced by the scheduler hardening
  work in this session.
- Two **high-risk logic vulnerabilities** reported by an independent code review
  were fixed and covered by regression tests (see F1/F2).
- Residual risks are mostly **operational/external**: Termux:Boot not installed,
  reboot/unattended path unverified, live publication proof still operator-gated.
- `.env` is present locally (mode 600) and is not tracked by git; no secret value
  is exposed in this report or in the code changes.

## Findings

| ID | Severity | Status | Area | Description | Evidence / fix |
|---|---|---:|---|---|---|
| F1 | High | **Fixed** | `automation_scheduler.claim_run` | An unauthorized direct caller could inherit an already-`CLAIMED` production run through the idempotent fast path (`claim_token is None` returned `claimed=True` before authorization validation). A runner could then execute/finalize while another caller owned the run. | Fixed by moving same-caller/token idempotence after authorization validation and requiring a matching token in production mode. Regression: `test_unauthorized_idempotent_claim_fails_closed`, `test_isolated_idempotent_claim_requires_matching_token`. |
| F2 | High | **Fixed** | `supervisor.py` cycle execution | A `TypeError` mentioning `claim_authorization` from an injected/legacy `cycle_fn` caused a retry without the supervisor-issued authorization. | Fixed by failing closed as `CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN`; no execution without authorization. Regression: `test_legacy_cycle_typeerror_never_retries_without_authorization`. |
| F3 | Medium | **Mitigated** | scheduler production-path isolation | Production detection based on `SOCIALAI_SCHEDULE_STATE_PATH` could misclassify an isolated temp override as production or allow env confusion. | Fixed with repository/`output/`-based `_is_production_state_path`, chdir defence, and resolution fail-closed. Regression: `test_production_path_classification`, `test_direct_production_claim_without_auth_fails_closed`, updated e2e sandbox. |
| F4 | Medium | **Open (external)** | Termux:Boot / unattended restart | `com.termux.boot` package is not installed; no reboot/autostart evidence. Unattended boot recovery cannot be claimed. | Device check 2026-12-02: `pm list packages` shows no `com.termux.boot`; boot script exists in `~/.termux/boot/`. |
| F5 | Medium | **Open (operational)** | Secure keyguard unattended operation | Secure-keyguard branch is not proven on an actually locked device. | Historical reports mark UNVERIFIED; no real locked-device test run. |
| F6 | Low | **Accepted / documented** | `rish`/Shizuku privilege boundary | Automation depends on Shizuku privilege; misuse or a compromised accessible device could issue UI commands. | Existing architecture constraint. Foreground/identity/preflight guards remain fail-closed; no new privilege path added. |
| F7 | Low | **Accepted / documented** | `.env` contains API secrets | Local `.env` is mode 600 and gitignored; any local compromise exposes keys. | No secret printed. Do not commit `.env`. Rotate keys if device compromise suspected. |
| F9 | Medium | **Fixed** | Isolated fixture idempotency | A token-less fixture caller could inherit an already-CLAIMED run whose record had an owner token (`claim_token=None` skipped the mismatch check). | Fixed by requiring the recorded token to match whenever present; regression extended in `test_isolated_idempotent_claim_requires_matching_token`. |
| F8 | Low | **Open (test contract)** | In-process authorization capability | Claim authorization is a process-local registry object, not a cross-process cryptographic token. | Adequate for current single-process supervisor/orchestrator model; if cross-process claims are added, use signed/nonce-bound durable capabilities. |

## Checks performed

- Static review of `automation_scheduler.py`, `supervisor.py`,
  `production_orchestrator.py`, `automation_runner.py`.
- Independent `code-reviewer` subagent review of scheduler hardening invariants (2 issues fixed).
- Independent `security-reviewer` subagent final pass (1 medium fixture-ownership issue fixed; no other defects).
- Full regression suite: `Ran 1828 tests in 130.332s, OK (skipped=1)`.
- Protected production file SHA-256 verification before/after: unchanged.
- Secret handling spot checks: `.env` mode 600, not tracked; no key values printed.

## Commands (safe)

```bash
# Protected hashes
sha256sum output/publishing/publishing_records.json \
  output/publishing/publish_reconciliation_records.json \
  output/publishing/live_publish_reservation_history.json \
  output/publishing/live_publish_lifecycle.json \
  output/publishing/final_publish_reconciliation_summary.json \
  output/analysis/automation_scheduler_state.json

# Scheduler hardening
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 python3 -m unittest \
  tests.test_scheduler_no_catchup_hardening tests.test_supervisor \
  tests.test_automation_runner tests.test_automation_scheduler \
  tests.test_production_orchestrator

# Full suite
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 python3 -m unittest discover -s tests -p 'test_*.py'
```

## Residual risk statement

The repository is **code-complete for the hardened scheduler boundary and green in
isolated tests**, but it is **not** verified as unattended-production-ready on this
device because Termux:Boot is missing, reboot recovery has not been exercised, and
live publication/reconciliation remain operator-gated.
