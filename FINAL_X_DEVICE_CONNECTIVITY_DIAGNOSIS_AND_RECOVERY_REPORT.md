# SocialAI Zero — Device Connectivity Diagnosis and Recovery Report (Update: Shizuku Restart)

**Date:** 2026-11-25
**Classification:** `PARTIALLY_DIAGNOSED`

## 1. Repository state

- Initial HEAD (recorded this milestone): `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (recorded in `.probe_evidence_conn/initial_head.txt`)
- Initial branch: `main` (recorded in `.probe_evidence_conn/initial_branch.txt`)
- Initial status recorded in `.probe_evidence_conn/initial_status.txt`; final status identical except the added report files (backup of this report: `.probe_evidence_conn/FINAL_X_DEVICE_CONNECTIVITY_DIAGNOSIS_AND_RECOVERY_REPORT.md.bak`).
- This milestone: read-only diagnostics only. No code, tests, or downstream changes.

## 2. Device identity evidence (read-only, from the previous milestone)

- `getprop ro.product.model` → **Redmi Note 9S** (verified in the previous milestone run and re-verified now where possible; see §5 for why identity is not re-established via rish this milestone).
- `getprop ro.build.version.sdk` → **33** (Android 13).

## 3. Shizuku route status (this milestone)

- Wrapper `$HOME/bin/rish`: exists (executable, `-rwx------`), script verified readable (runs `app_process -Djava.class.path=$HOME/bin/rish_shizuku.dex /system/bin --nice-name=rish rikka.shizuku.shell.ShizukuShellLoader`).
- `$HOME/bin/rish_shizuku.dex`: exists (59672 bytes).
- Previous milestone finding: `rish` printed **"Server is not running"**; `ps -A` then showed no Shizuku/app_process processes.
- **User action performed this milestone:** the user manually started the Shizuku server through the official Shizuku app UI.

## 4. Step 1 verification result (SHIZUKU/RISH ROUTE — FAILED)

Executed (read-only):

```
timeout 20 $HOME/bin/rish sh -c 'id; echo MODEL=$(getprop ro.product.model); echo SDK=$(getprop ro.build.version.sdk); echo RISH_IDENTITY_OK' > file 2>&1
echo "lish_exit=$?"   # observed: 0
wc -c file           # observed: 0 bytes
cat file             # observed: (empty)
```

Additional probes: `timeout 20 $HOME/bin/rish sh -c 'id; echo RISH_IDENTITY_OK' 2>&1 | wc -c` → **0 bytes**. Under a pty (`script -qec "$HOME/bin/rish sh -c 'echo RISH_IDENTITY_OK; id; getprop ro.product.model'" /dev/null | od -c`), the only output is:

```
^@/system/bin/sh: sh: No such file or directory\r\n
```

**Step 1 does NOT pass: exit code is 0 but there is NO output at all — `RISH_IDENTITY_OK` is absent.** So the required criteria (exit 0 **and** RISH_IDENTITY_OK present **and** Redmi Note 9S identity **and** SDK 33 **and** valid shell identity) are NOT met. Per the milestone, this step fails.

## 5. Exact cause of failure (diagnosis)

Verified facts this milestone:

1. `ps -A` shows no Shizuku or app_process processes (re-checked now).
2. `$HOME/bin/rish` exits 0 and produces **zero bytes** of stdout/stderr in normal runs.
3. Under a pty, the only message is `sh: No such file or directory` — i.e., the Shizuku shell loader cannot find a usable `sh` on the device.
4. Remote file-write probes (`$HOME/bin/rish sh -c 'echo HI > /data/data/com.termux/files/usr/tmp/hi.txt'`) — the marker files did NOT appear, so remote commands do not actually execute.
5. Remote exit-code probes (`$HOME/bin/rish sh -c 'exit 7'`) → exit 0 locally; exit codes are not propagated.
6. `ls /system/bin/app_process` → symlink to `app_process64` (exists); `ls -la /system/bin/sh` → exists (`-rwxr-xr-x`).
7. No `adb` or `monkey` binaries found (verified absent).
8. No `/dev/socket` entry for Shizuku (none visible; `adbd` socket exists though).
9. This milestone (read-only): no code/settings changes.

**Diagnosis:** the rish/Shizuku route now fails differently than before — `app_process`/the Shizuku shell loader runs but cannot execute remote commands (`sh: No such file or directory` under pty; silent exit 0 otherwise; remote effects like file writes do not occur). `ps` shows no server process. This is consistent with the Shizuku server not actually running, or running in a state where the shell loader cannot spawn `sh`. I did not investigate deeper because that would require device interaction (launching/connecting the Shizuku app, checking Shizuku settings) — out of scope without user authorization, and prohibited further connects were not attempted per the milestone.

## 6. Alternative routes (evaluated, read-only)

| Route | Status |
|---|---|
| ADB | No `adb` binary found (PATH, `~/bin`, `/usr/bin`) — not available without installing tools. |
| `app_process` path (`/system/bin/app_process64`) | Exists (16224 bytes); could not be made to produce output through rish. |
| Shizuku server process | Not visible in `ps` output this milestone. |
| X package (`com.twitter.android`) | Installed (verified read-only earlier). |

## 7. Minimum safe recovery procedure (if user agrees)

The fastest supported path remains the existing official flow:

1. On the Redmi Note 9S, open the **Shizuku** app (installed, `moe.shizuku.privileged.api`).
2. On Android 13 (SDK 33), Shizuku must be started via ADB shell permission (`adb shell pm grant .../moe.shuku.privileged.api android.permission.SHIZUKU...`) or via its in-app start flow — since `adb` binary is missing here, any ADB route requires installing android-tools, which is prohibited without explicit user authorization.
3. After the server is genuinely up, verify on-device: run `sh -c 'pm list packages -f | grep -i shizuku'` and check the Shizuku app shows "Server is running" (manual check on device).
4. Then re-run Step 1: `$HOME/bin/rish sh -c 'id; echo MODEL=$(getprop ro.product.model); echo SDK=$(getprop ro.build.version.sdk); echo RISH_IDENTITY_OK'` and require: exit 0, `RISH_IDENTITY_OK` present, `Redmi Note 9S`, SDK 33, non-empty `id` output.

## 8. Classification rationale

Classification is **`PARTIALLY_DIAGNOSED`**:
- The Shizuku server was believed to be running after the user's manual start (behavior changed from "Server is not running" to silent), **but** the rish shell route still does not execute commands (no output, remote writes don't happen, `sh` not found under pty, exit codes not propagated).
- `ps` shows no Shizuku/app_process process now.
- The Step 1 success criteria are NOT met (`RISH_IDENTITY_OK` absent, 0 bytes output).
- I did not install, change settings, or attempt further connects, per the milestone.

## 9. Confirmations

- No device settings changed (read-only probes only: `getprop`, `ls`, `ps`, `script`, `od`).
- No services started/stopped; no Shizuku app launched via `am`; no ADB anything.
- No X interaction.
- No credentials, tokens, or private data accessed or recorded.
- No production code or downstream changes.
- Previous report backup: `.probe_evidence_conn/FINAL_X_DEVICE_CONNECTIVITY_DIAGNOSIS_AND_RECOVERY_REPORT.md.bak`; git status matches initial except new report file.

## 10. Next milestone

Ask the user to:
(a) Start/connect the Shizuku server via the official app and verify on-device that the Shizuku app shows "Server is running" and `pm grant` status is set (Android 13 requires `pm grant` for Shizuku to work for other apps, usually done via `adb shell`), or
(b) Authorize installing the `adb` tool (package manager package, network download) — if they permit, the next milestone installs it, runs the standard Shizuku/ADB setup, then resumes the fresh live X search-chrome restoration verification.

If the user reports they cannot start/connect the Shizuku server via the app (e.g., it requires a device with root, or ADB), then reclassify to **`DEVICE_NOT_AVAILABLE`** with the precise blocker.
