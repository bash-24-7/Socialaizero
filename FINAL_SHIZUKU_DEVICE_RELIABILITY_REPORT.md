# FINAL SHIZUKU / DEVICE RELIABILITY REPORT

**Date:** 2026-11-24
**Scope:** Shizuku/rish communication reliability and bounded real-device verification of X capture
**Classification:** `COMMUNICATION FIXED — CAPTURE VERIFICATION INCOMPLETE`

No research, content/image generation, candidate approval, drafts, publishing,
Publish interaction, scheduler trigger, or consumption of the one-time live
authorization occurred. No candidate status or publishing record was changed.

---

## 1. Executive summary

The device-communication failure was reproduced, root-caused, and fixed:

1. `subprocess.run(..., timeout=N)` terminated only the local `rish` shell on
   timeout. The real `app_process`/Shizuku client was orphaned (reparented to
   PID 1), and repeated/orphaned clients plus a non-battery-exempt Shizuku app
   produced subsequent Shizuku `Request timeout` failures.
2. rish execution now uses `Popen(start_new_session=True)`, kills the whole
   process group with `SIGKILL` on timeout/interruption, and reaps the leader.
   A real-device timeout test (`sleep 20`, 2s budget) raised in 2023 ms and left
   **no orphaned `rish`**.
3. All in-process rish calls are serialized by `_RISH_LOCK`; read-only
   operations have a strictly bounded retry (2 attempts, 0.25 s); input is
   never retried. Failures are classified as unavailable / timeout / command
   failure / invalid output with stdout, stderr, return code, timeout, elapsed
   time and attempt count preserved.
4. The Shizuku app was positively excluded from Doze whitelisting and was
   added with the reversible command
   `cmd deviceidle whitelist +moe.shizuku.privileged.api`. Subsequent rish
   reads completed in ~0.9 s and the full device sequence ran without a
   communication error.

Real-device capture was exercised and partially verified: X was foregrounded,
`Latest` was positively selected, one guarded scroll was performed, and
search/screen evidence was archived. However, **no complete post could be
positively verified**, so the completeness/stitch claim remains unproven and
promotion was correctly refused.

---

## 2. Proven root cause

### 2.1 Orphaned rish descendants

| Evidence | Result |
|---|---|
| Single rish command | ~0.9 s, correct output |
| 4 concurrent rish commands | completed in ~3.8 s |
| `_run_rish("sleep 20", timeout=2)` (old path) | raised after 2010 ms, left PID 3222 (`rish`, PPID 1) |
| Same scenario after fix | raised `ShizukuTimeoutError` in 2023 ms, no PPID-1 `rish` remained (before: PID 7127/PPID 7124; after: PID 7195/PPID 7192) |

`subprocess.run` killed the shell wrapper but not the grandchild
`app_process`/`ShizukuShellLoader`, so timed-out commands leaked live Shizuku
clients. Leaked clients contend with later calls and surface as the exact
reported message:

> `Request timeout. The connection between the current app (com.termux) and Shizuku app may be blocked by your system...`

### 2.2 Battery optimization

`dumpsys deviceidle whitelist` contained only `user,com.termux,10525`;
`moe.shizuku.privileged.api` was absent. Standby buckets were Shizuku `10` and
Termux `5` with deviceidle `ACTIVE`. This matches the timeout text's own
recommendation and explains intermittent binder timeouts.

**Applied stabilization (reversible):**

```
cmd deviceidle whitelist +moe.shizuku.privileged.api
→ Added: moe.shizuku.privileged.api
→ dumpsys: user,moe.shizuku.privileged.api,10528
             user,com.termux,10525
```

This is a device-side setting only; no repository or safety guard was changed.

### 2.3 Invalid hierarchy output was previously accepted

A live capture produced a hierarchy document truncated mid-node yet still
containing `<hierarchy>...</hierarchy>`. The old regex extraction accepted it,
producing zero parsed posts. This was an "invalid output" gap, now closed.

---

## 3. Implementation

### `android_control.py`

| Location | Change |
|---|---|
| L33 | `_RISH_LOCK = threading.RLock()` serializes all in-process rish calls |
| L37-38 | `RISH_READ_ONLY_MAX_ATTEMPTS = 2`, `RISH_RETRY_DELAY_SECONDS = 0.25` |
| L55-103 | `ShizukuError`, `ShizukuUnavailableError`, `ShizukuTimeoutError`, `ShizukuCommandError`, `ShizukuOutputError`; carry command/stdout/stderr/returncode/timeout/elapsed/attempts/diagnostics |
| L207 | `_invoke_rish` uses `Popen(start_new_session=True)`; on timeout/interrupt `os.killpg(..., SIGKILL)` then waits/reaps; closes pipes |
| L258 | `_run_rish` classifies unavailable vs timeout vs command failure vs malformed output; holds the lock |
| L274 | `_run_rish_read_only` retries only classified transient read-only failures within the fixed budget |
| L357 | `_guarded_input` holds the lock across foreground validation and input dispatch; no retry |
| L386, L405 | rotation readback uses the read-only path with bounded attempts |
| L579-618 | `_valid_hierarchy_xml`: ElementTree parse + `<hierarchy>` root + at least one node with real bounds |
| L621 | `capture_ui_hierarchy` validates output, retries invalid output/transport twice, and preserves raw output in `ShizukuOutputError` |
| digest parser | Accepts `sha256sum` output glued to `uiautomator dump`'s newline-less message, so the complete shared file is used instead of truncated `cat` output |

### `foreground_guard.py`

`_default_run_rish` (L59) now uses `_run_rish_read_only`, giving foreground
evidence the same bounded retry and classification.

### `post_detector.py`

`promote_capture_completeness` (L1039) was hardened. Promotion to `COMPLETE`
now additionally requires:

- `capture["status"]` in `CAPTURE_COMPLETE_SINGLE_SCREEN` / `STITCH_VERIFIED`
- `end_reason` not `max_screens` / `interrupted`
- `coverage.beginning is True` and `coverage.end is True`
- no `review_reasons` (contamination, OCR mismatch, ambiguous controls)
- `stitch_status == STITCH_VERIFIED`

`capture_status` alone is never sufficient; multi-screen captures carry that
label even when they hit the screen budget.

### Preserved guards

- Portrait, `accelerometer_rotation=0`, `user_rotation=0`,
  WM `user-rotation lock 0`
- Exact “Show more” only; never “View more”
- Foreground package/activity verification before every dispatch; fail closed
- Identity/author trust and completeness gates
- `STITCH_VERIFIED`-only promotion
- No gesture/input retry after an uncertain outcome
- One guarded scroll per verification step

---

## 4. TDD and regression evidence

### RED → GREEN

`tests/test_shizuku_reliability.py` was written first and failed with
`ImportError: cannot import name 'RishInvocation'`. After implementation, all
16 tests pass:

- unavailable-service classification (`Request timeout`)
- rish startup missing
- command timeout with process-group cleanup
- malformed output preserved
- command-failure classification with stderr/return code
- in-process serialization / overlapping calls
- guarded dispatch under foreground validation
- no retry for input
- bounded read-only retry
- bounded orientation readback failure

`tests/test_x_hierarchy_capture.py` gained 5 validation tests plus a
digest-glued-to-dump regression test (RED before the parser/validator fix,
GREEN after).

`tests/test_x_post_extraction.py` gained 4 promotion-gate tests
(max-screens, contamination, missing end coverage, interrupted), all GREEN
after the gate hardening.

### Suites

| Suite | Result |
|---|---|
| `tests.test_shizuku_reliability` | 16 passed |
| `tests.test_x_hierarchy_capture` | 15 passed |
| `tests.test_x_post_extraction.CaptureCompletenessTests` | 8 passed |
| Focused Android/collection/foreground (7 modules) | 124 passed |
| **Full suite** (`python3 -m unittest discover -s tests`) | **852 passed**, 0 failed |
| `python3 -m compileall` (changed modules/tests) | exit 0 |
| `git diff --check` | exit 0 |

Baseline before this task was 826 passing tests; 26 tests were added.

Legacy tests that patched `android_control.subprocess.run` were migrated to
the new lower-level `_invoke_rish` boundary without weakening any assertion
(nonzero-exit, stderr handling, timeout, missing-rish, digest mismatch).

---

## 5. Bounded real-device verification

Command: `~/bin/rish -c "..."`; all steps bounded; stopped on ambiguity.

### 5.1 Communication and guards

| Check | Result |
|---|---|
| Shizuku read-only command | `settings get system accelerometer_rotation` → `"0"` in 892 ms |
| Foreground evidence | `com.openai.chatgpt` / `MainActivity`, source `activities.resumed` |
| X foreground validation while ChatGPT active | **blocked** (`ForegroundSafetyError: expected com.twitter.android`) — fail closed |
| Orientation | `accelerometer_rotation=0`, `user_rotation=0`, attempts 1, WM lock `true` |
| `cmd window user-rotation` | `lock 0` |
| Timeout cleanup | no orphaned rish after forced timeout |
| Battery whitelist | Shizuku added and read back |

### 5.2 Full bounded session (report `20261124T065619034023`)

- X launched: `com.twitter.android/com.x.android.main.MainActivity`
- Foreground verified, orientation verified
- Search `DeepMind quantum algorithms` (30 chars), hierarchy + screenshot archived
- `Latest` selected and **verified** (tabs `top, latest, people, media, lists`,
  attempts 1)
- Screen 1: 2 posts extracted (`@Akitti` COMPLETE, `@KKaWSB` INCOMPLETE)
- Exactly **one** guarded scroll; screen 2 hierarchy was truncated mid-node
  (24,586 bytes, 0 parseable nodes) — this exposed the invalid-output bug
- Complete-post attempt on `@KKaWSB` correctly ended `STITCH_UNVERIFIED`
  with ambiguous expansion control + adjacent-post contamination
  (`@Awesome`, `@BennyLa…`, etc.)
- Final orientation 0/0 + WM lock; final foreground X
- Status `COMPLETED`, no communication errors

### 5.3 Focused complete-capture session (report `20261124T070233947716`)

After the hierarchy-validation and digest-parsing fixes:

- X foreground verified; orientation 0/0 + WM lock
- Search reset; `Latest` verified (attempts 1); exactly one screen captured,
  no scroll needed because a candidate was already visible
- Selected: `Akitti @Akitti`, `trusted`, `TRUNCATED`, header fully visible
  (`screen_region.top=1824`), `show_more=true`, 319 chars
- Complete capture: `CAPTURE_COMPLETE_MULTISCREEN`,
  `STITCH_UNVERIFIED`, `end_reason=max_screens`, 3 originals preserved,
  contamination/ambiguous expansion recorded
- Promotion: **refused** — completeness remained `TRUNCATED`,
  author remained `trusted`
- Final orientation 0/0 + WM lock; final foreground X
- Status `COMPLETED`, zero errors

The stop at `max_screens` with unverified stitch is the correct fail-closed
outcome: no eligible post was positively proven complete, so nothing was
saved, approved, or advanced.

### 5.4 Evidence artifacts

`output/audit_2026-11-23/device_evidence/shizuku_verification/`

- `20261124T065619034023_*`: search, screen1/screen2 XML+PNG, verification report
- `20261124T070104475458_*`: malformed-hierarchy fail-closed report
- `20261124T070233947716_*`: reset search, current screen XML+PNG, 3 original
  captures, complete-capture report
- `run_bounded_verification.py`, `run_complete_capture_verification.py`

Device evidence is untracked output, not part of the application runtime.

---

## 6. Preservation and safety ledger

| Item | State |
|---|---|
| Candidate records | No candidate created or modified |
| One-time live authorization | **Unconsumed** |
| Drafts / content / images / research | None generated or sent |
| Publishing attempts | None |
| Scheduler | Not triggered |
| `captured_posts.json` | `c8106449…d0a95` (unchanged) |
| `latest_trends.json` | `a426227b…72c9` (unchanged) |
| `publishing_records.json` | `15727e6d…bf91` (unchanged) |
| `publishing_records.json.initialized` | `802aabf5…936a` (unchanged) |
| Publishing records | 27 total, **27 FAILED**, 0 PUBLISHED / IN_PROGRESS / UNCERTAIN |
| Captured posts | 3, statuses unchanged |
| Git | HEAD `1ff3ae3`, 0 staged, 85 dirty entries before this report; nothing committed/pushed |

The dirty working tree includes pre-existing changes from earlier authorized
tasks plus this task's `tests/test_shizuku_reliability.py`; the only new
tracked-relevant file from this task is that test module (the report adds one
more untracked file). No historical record was rewritten.

---

## 7. Limitations

1. **No complete post proven.** The only trusted screen-edge-truncated post
   had `show_more`, ambiguous expansion controls, adjacent-post contamination,
   and hit the screen budget with `STITCH_UNVERIFIED`. Promotion correctly
   refused. This is a content/post condition, not a communication failure.
2. **Stitch remains unverified on device.** The multi-screen stitching path
   was not positively exercised end-to-end in this run; unit tests cover its
   gates, but no live `STITCH_VERIFIED` result was obtained.
3. **Battery whitelist is device-side and reversible.** It is not enforced by
   repository code; if the user or OS removes it, timeouts can recur. The new
   error classification will surface that instead of hanging.
4. **Lock scope.** `_RISH_LOCK` serializes this process only. It cannot prevent
   another app or shell from switching foreground or contending for Shizuku;
   foreground revalidation before dispatch remains the defense.
5. **Historical logcat is unavailable** (buffer overwritten), so the original
   timeout was proven by process state and reproduced behavior, not retained
   logs.
6. **Malformed hierarchy can still occur** at the source; it is now detected,
   retried once, and refused rather than accepted.

---

## 8. Classification

`COMMUNICATION FIXED — CAPTURE VERIFICATION INCOMPLETE`

Communication is proven fixed on the real device (responsive rish, classified
failures, no orphan leak, serialization, strict retry bounds, whitelist
applied). Capture commands and X navigation are verified, but no post could be
positively verified as complete and stitched, so completeness verification
remains incomplete. All safety gates held and no publishing-adjacent action
occurred.
