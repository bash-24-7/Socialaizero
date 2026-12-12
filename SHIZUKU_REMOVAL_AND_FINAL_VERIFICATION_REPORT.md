# Shizuku Removal and Final Verification Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Baseline commit: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`

## Final decision

**Shizuku was not removed. Phase 7 is gated and not executed.**

Reason: several Phase 6 acceptance conditions remain untested on the actual device. The instruction for this migration is explicit: if any Phase 6 acceptance condition fails or remains unverified, keep Shizuku installed and report the blocker. That condition applies here.

Observed installed packages at final verification:

```text
package:org.autojs.autoxjs.v6
package:moe.shizuku.privileged.api
```

No uninstall, disable, force-stop, permission revocation, or Shizuku service termination was performed.

## Status categories

- **Implemented** — code or compatibility alias exists.
- **Unit-tested** — hermetic tests executed.
- **Simulated** — probe-only/dry-run execution.
- **Verified on actual Android device** — observed on AutoX 6.5.5.
- **Verified after Shizuku removal** — not performed.
- **Not tested/still limited** — blocks Phase 7.

---

## Phase 6 acceptance matrix

| # | Area | Status | Evidence / blocker |
|---|---|---|---|
| 1 | Active code has no `rish`/Shizuku execution path | **Implemented**, **Unit-tested** | `android_control.py` has no `subprocess`, `os.killpg`, `signal`, `RISH`, or process-group cleanup. No active Python argv contains `rish`. Canonical AutoX error classes exist; `Shizuku*` names are aliases only. |
| 2 | Installed AutoX interface compatibility | **Verified on actual Android device** | `org.autojs.autoxjs.v6` 6.5.5, accessibility bound. `keyevent` absent; `press()` is coordinate long-press. Global actions, Java settings, MediaStore, launcher resolution, hierarchy, clipboard, and focused `ACTION_SET_TEXT` use confirmed APIs. |
| 3 | Script deployment/cache behavior | **Verified on actual Android device** | Hash-versioned deployment deployed digest `94a3891a6e3ac1b623081823361cf3b26963aa0661d859c62d2b0b559536070b`. A stale-instance race was observed once and resolved by the versioned URI; fresh results matched request IDs. |
| 4 | Wake/readiness gate | **Implemented**, **Unit-tested**, **Simulated**; wake-from-sleep **Not tested** | Device was already awake, Wi-Fi connected, keyguard unlocked/non-secure. Actual `device.wakeUp()` from sleep and non-secure keyguard dismissal were not exercised. **Blocker.** |
| 5 | Background activity start from unattended supervisor | **Not tested/still limited** | Supervisor probe ran in foreground with `--probe-only`; no background start occurred. Android 13 background-start behavior remains unproven. **Blocker.** |
| 6 | Reboot/autoboot path | **Implemented**, **Not tested/still limited** | `~/.termux/boot/socialai-zero-supervisor.sh` exists, but Termux:Boot is not installed. No reboot was performed. **Blocker.** |
| 7 | Foreground/activity identity | **Verified on actual Android device** for Termux; MBS live identity **Not tested** | AutoX `currentPackage()`/`currentActivity()` returned `com.termux/com.termux.app.TermuxActivity`; hierarchy foreground matched. No live MBS composer was opened. |
| 8 | Hierarchy/screenshot capture | Hierarchy **Verified on actual Android device**; screenshot **Implemented/Unit-tested** | `ui_hierarchy` returned 5503 characters. `capture_screen` is behind the same bounded agent but was not separately exercised in the final read-only probe. |
| 9 | Rotation handling | **Implemented**, **Verified on actual Android device** | Java reads: `accelerometer_rotation=0`, `user_rotation=0`, `Settings.System.canWrite=false`. `ensure_auto_rotate_disabled()` verifies portrait read-only and fails closed; no settings write is attempted. |
| 10 | Keyboard/text entry | **Implemented**, **Unit-tested**; live composer **Not tested** | `set_text` targets one focused editable via `ACTION_SET_TEXT` and verifies changed text. No live composer was opened and no caption was entered. |
| 11 | Navigation/global actions | **Implemented**, **Unit-tested**; live invocation **Not tested** | Back/Home/Recents mapped to accessibility global actions only. No global action was performed during validation. |
| 12 | MediaStore read parity | **Verified on actual Android device** | Exact nonexistent-name `media_query` returned zero rows; projection uses literal column names. Existing MediaStore count was previously observed as 676. |
| 13 | MediaStore insert parity | **Not tested/fail-closed** | Legacy `content insert` command is unsupported by the AutoX translator. Indexing/verification via `termux-media-scan` plus AutoX query is preserved; insertion path is intentionally unavailable rather than silently using a forbidden shell route. |
| 14 | Publishing/reservation/policy gates | **Preserved**, **Unit-tested**, **Simulated** | Python-only gates unchanged. Exact-run `run_scheduled_cycle(..., run_id=...)` preserved. Supervisor probe executed zero cycles and no live authorization. |
| 15 | Full regression baseline | **Unit-tested** | Focused suite 431 OK. Full forced-dry-run suite 1769 tests with the same pre-existing unrelated 3 failures + 1 error as baseline. |
| 16 | Durable records unchanged | **Verified** | All five protected hashes match baseline. |

---

## Verified on actual Android device

- AutoX 6.5.5 launched scripts directly from Termux using `RunIntentActivity`.
- Accessibility service was bound for every probe.
- Read-only operations succeeded: `device_state`, `foreground`, `ui_hierarchy`, `system_settings`, `keyboard_state`, `resolve_launcher_component`, `package_info`, `media_query`.
- AutoX shell was confirmed untrusted and unsuitable for privileged settings/dumpsys/package resolution; Java APIs were used instead.
- Shizuku package remained installed after all work.

---

## Verified after Shizuku removal

Not performed. Shizuku is still installed. No evidence in this report can be classified under this status.

---

## Not tested/still limited — Phase 7 blockers

1. Wake from real sleep with `device.wakeUp()`.
2. Dismissal of a non-secure keyguard.
3. Reboot/autoboot startup with Termux:Boot.
4. Background activity start from an unattended supervisor process.
5. `set_text` against a real MBS composer and verification of the exact caption without publishing.
6. Live screenshot capture parity through the final deployed agent.
7. Live MBS foreground identity and hierarchy parity.
8. MediaStore insertion, if that legacy path is required by a future workflow.

Until these are proven or explicitly accepted as out of scope by the operator, Shizuku must remain installed.

---

## Preservation and Git safety

Durable hashes after all work:

| File | SHA-256 |
|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |

Git safety:

- No `reset`, `clean`, `stash`, `stage`, `commit`, or `push`.
- `git diff --cached --name-only` is empty.
- Working tree retains 24 modified tracked files and 236 untracked paths, including unrelated user changes.
- No live post, reservation, daily usage, publication record, or reconciliation history was changed.
