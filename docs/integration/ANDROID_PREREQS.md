# Phase 2 — Android Prerequisites

All commands here are **PHONE** commands for the owner. The agent has not run them. Do not change the phantom-process settings unless you accept the stability risk.

## Battery and background execution

1. Android Settings → Apps → Termux → Battery → **Unrestricted**. On MIUI also allow background activity and disable aggressive battery restrictions for Termux. Keep the phone cool and preferably charging during benchmarks.
2. Install the signature-matched Termux:API add-on and the `termux-api` package so `termux-battery-status` works.
3. The smoke wrapper holds `termux-wake-lock` and releases it with a trap. For a manual Debian session, use:

   ```bash
   termux-wake-lock
   # ... bounded work ...
   termux-wake-unlock
   ```

4. Do not render while AutoX is driving another app, and do not start two renders. The smoke script has a single-instance lock and an overall timeout for each render.
5. A local model process was reported. Inspect it before benchmarking; stop overlap through its normal owner-controlled procedure rather than killing unknown processes:

   ```bash
   ps -A | grep -Ei 'qwen|gguf|llama' || true
   free -h
   df -h .
   ```

## Android 12+ phantom process killer

Android 12+ monitors phantom processes spawned by apps. proot, Node, Chromium, and ffmpeg can exceed that limit, causing otherwise unexplained child-process deaths. Two different controls are relevant:

- `activity_manager/max_phantom_processes`: maximum permitted phantom processes. Setting a very large value effectively removes the count limit.
- `settings_enable_monitor_phantom_procs`: whether the phantom-process monitor is enabled. `false` disables that monitor.

Disabling these protections increases the chance that runaway children exhaust RAM/CPU. Use the changes only for a bounded benchmark, keep the existing render timeout and process lock, and restore the previous values afterward. They are not a substitute for cleanup or preflight gates.

### 1. Verify Shizuku and read current values

```bash
RISH="${RISH:-$HOME/bin/rish}"
"$RISH" -c 'id'
"$RISH" -c 'device_config get activity_manager max_phantom_processes'
"$RISH" -c 'settings get global settings_enable_monitor_phantom_procs'
```

The `id` result must show Shizuku shell privilege (normally `uid=2000(shell)`). Record both current values; `null` means no explicit value was returned. Do not proceed if Shizuku fails.

### 2. Optional owner-authorized benchmark override

```bash
RISH="${RISH:-$HOME/bin/rish}"
"$RISH" -c 'device_config put activity_manager max_phantom_processes 2147483647'
"$RISH" -c 'settings put global settings_enable_monitor_phantom_procs false'
"$RISH" -c 'device_config get activity_manager max_phantom_processes'
"$RISH" -c 'settings get global settings_enable_monitor_phantom_procs'
```

Expected new readings are `2147483647` and `false`. If either write fails, stop and report it rather than assuming rendering is protected.

### 3. Undo

If you recorded explicit previous values, restore those exact values. Otherwise remove the overrides so Android returns to its defaults:

```bash
RISH="${RISH:-$HOME/bin/rish}"
"$RISH" -c 'device_config delete activity_manager max_phantom_processes'
"$RISH" -c 'settings delete global settings_enable_monitor_phantom_procs'
```

Common Android defaults are a maximum of 32 and monitoring enabled. To select those explicitly instead of deleting the keys:

```bash
RISH="${RISH:-$HOME/bin/rish}"
"$RISH" -c 'device_config put activity_manager max_phantom_processes 32'
"$RISH" -c 'settings put global settings_enable_monitor_phantom_procs true'
```

Re-read both values after restoration. MIUI or a reboot may change/reapply policy, so verify before each benchmark rather than treating this as permanent setup.

## USB deployment, setup, and smoke test

USB replaces the Git-pull step for this project. From the **PC** SocialAI Zero root:

```powershell
powershell -ExecutionPolicy Bypass -File video_studio/scripts/redmi_usb.ps1 -Action PushOnly
```

On the **PHONE**, run setup over Wi-Fi. It installs Debian dependencies, including GNU `time`, but does not render:

```bash
cd ~/SocialAI-Zero
bash video_studio/scripts/termux_setup.sh
```

For later real asset jobs, configure secrets directly on the phone. If `.env` is absent, create it locally from `.env.example` and edit it with a terminal editor; never paste secret values into chat or copy the file to the PC. Do not overwrite an existing `.env`. The offline smoke test itself needs no API keys.

Finally, on the **PHONE**:

```bash
cd ~/SocialAI-Zero
bash video_studio/scripts/smoke_test.sh
```

The Termux entry point delegates into Debian, captures battery readings, and writes `docs/integration/RENDER_BENCHMARK.md`. Paste that Markdown file and any failed smoke log back for review. A passing typecheck or offline self-test does not prove rendering; only the measured still, slice, and full render do.
