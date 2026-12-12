# SocialAI Zero — Readiness Matrix

Date: 2026-12-02  
Evidence source: current worktree tests + existing device reports.  
Live publishing during this session: **none**. Production supervisor: **not started**.

Legend:

- **TESTED** — isolated/unit/integration tests pass in this repo.
- **DEVICE (HISTORICAL)** — real-device evidence exists in a prior report; not re-run this session.
- **DEVICE (CURRENT READ-ONLY)** — checked on device this session without live action.
- **NOT VERIFIED** — no current evidence.
- **BLOCKED (EXTERNAL)** — requires operator package/action/authorization.

| Subsystem | Readiness | Evidence / limitation |
|---|---|---|
| Scheduler claim authorization | **TESTED** | Registered in-process capability; direct production callers fail closed; test-mode rejected on production paths. |
| No-catch-up / missed handling | **TESTED** | `startup_at < scheduled <= now`, grace/cooldown, missed bookkeeping-only, current session not blocked. |
| Idempotency / no duplicate run | **TESTED** | Same-token idempotent only; cross-token hijack rejected; runner skips idempotent claims. |
| No overlap / uncertain run blocking | **TESTED** | Active/uncertain/overlap guards in `claim_run`; supervisor workflow lock. |
| Three sessions SG/LON/NYC 09:00 local + DST | **TESTED** | `automation_sessions.py`, three-session/simulation tests. |
| Daily cap (3 FB+IG combined) | **TESTED** | Reservation/lifecycle/cap tests. |
| Content six-section contract | **TESTED** | `ai/system_prompt.txt`, `ai/content_writer.py`, content/contract tests. |
| Exactly 5 hashtags | **TESTED** | Caption quality/natural writing tests. |
| Research classification CURRENT/BACKGROUND/DATE_UNKNOWN | **TESTED** | Classification/evidence tests. |
| Contradiction / unsupported claim handling | **TESTED** | Evidence/approval/pipeline tests. |
| Image provider zero-budget (`flux-1-schnell`) | **TESTED** | Cloudflare provider tests; historical HTTP generation reports. |
| Candidate image integrity / association | **TESTED** | Magic-byte/PIL checks, candidate manifest linking, wrong-image rejection. |
| MediaStore indexing / picker metadata | **TESTED / DEVICE (HISTORICAL)** | Unit tests + one historical distinctive-thumbnail real-device pass; not re-run this session. |
| AutoX accessibility / MBS UI flows | **TESTED / DEVICE (HISTORICAL)** | Guarded UI tests + historical device flows; not re-run this session. |
| Shizuku/rish/wake/screenshot path | **TESTED / DEVICE (HISTORICAL)** | Device controller tests + historical passes; AutoX screenshot unsupported by design. |
| Foreground/identity/destination preflight | **TESTED** | Guarded input, identity fingerprint, destination gating tests. |
| Publish once / no blind retry | **TESTED** | One-tap guard, uncertain-result blocking, lifecycle tests. |
| Proof-gated reservation release | **TESTED** | Reservation lifecycle/reconciliation tests. |
| Independent live publication verification | **NOT VERIFIED (current)** | Historical live reports exist; no new live post this session. |
| Supervisor process behavior | **TESTED** | Single-instance flock, heartbeat whitelist, no-catch-up poll, recovery tests. |
| Supervisor production start | **NOT VERIFIED** | Not started; operator authorization required. |
| Termux:Boot autostart | **CONFIGURED / DRY-RUN TESTED / NOT INSTALLED** | Boot script hardened to fail-safe probe-only default, byte-identical in repo and `~/.termux/boot/`; 5 boot tests OK. `com.termux.boot` package absent; no real reboot. See `SOCIALAI_ZERO_TERMUX_BOOT_AND_REBOOT_VERIFICATION_REPORT.md`. |
| Reboot / app-restart recovery | **NOT VERIFIED** | No real reboot test; hermetic recovery tests only. |
| Secure-keyguard unattended operation | **NOT VERIFIED** | No real locked-device test. |
| MBS picker reliability across restart/reboot | **NOT VERIFIED** | Historical single pass only; unattended reliability unproven. |
| Protected production records intact | **VERIFIED** | SHA-256 unchanged before/after. |
| Full safe regression suite | **TESTED** | **1828 tests, OK (1 skipped)**. |
| Security review of this change | **REVIEWED / FIXED** | Independent code review found 2 issues; both fixed with regressions. Security reviewer final pass launched. |

## Final classification

`CODE COMPLETE / TEST GREEN / DEVICE-UNATTENDED VERIFICATION PENDING EXTERNAL PREREQUISITES`

Not yet acceptable as fully unattended production-ready until:

1. Termux:Boot is installed and a real reboot/autostart test passes.
2. A supervised live publication is published and independently reconciled.
3. Production supervisor is explicitly authorized and observed running.
4. Secure-keyguard and picker reliability are re-tested on the current build.
