# Phase 1 — USB Sync Procedure

**REPORTED:** The owner selected USB as the current transport. PC source is authoritative; the phone `SocialAI-Zero` checkout is the runtime. Commands below are for the owner to review/run, not permission for the agent to access the phone.

## Never sync or overwrite

Keep these phone-local: `.env` and other environment secrets, `models/`, `output/`, `logs/`, `node_modules/`, `venv/`, `.venv/`, caches, `video_studio/public/audio/`, generated hero/B-roll/avatar files, `video_studio/voice/*.wav`, `video_studio/voice/*.onnx*`, browser/cookie/session data, and AutoX private data. The USB helper excludes these paths and never deletes remote files.

## Initial source copy

**PC** (connect one authorized device and review the helper first):

```powershell
powershell -ExecutionPolicy Bypass -File video_studio/scripts/redmi_usb.ps1 -Action PushOnly
```

This copies first-party SocialAI Zero source to `/sdcard/saz/SocialAI-Zero` without running phone checks.

**PHONE** (Wi-Fi recommended for dependencies):

```bash
cd ~/SocialAI-Zero
bash video_studio/scripts/termux_setup.sh
```

Record whether setup prints `debian-copy` or `bind-mount`. Create/edit secrets only on the phone; do not paste them into chat.

## Subsequent source deployment and offline checks

**PC:**

```powershell
powershell -ExecutionPolicy Bypass -File video_studio/scripts/redmi_usb.ps1 -Action Deploy
```

`Deploy` copies source additively, refreshes the Debian studio copy, and runs shell syntax, offline Python, Python compile, and TypeScript checks. It installs no scheduler and performs no rendering or publishing. Use `-Action Test` for phone checks without copying and `-Action Check` for device information only.

## Manifest comparison

**PC (Git Bash):**

```bash
bash scripts/make_manifest.sh > /tmp/saz-pc-manifest.sha256
wc -l /tmp/saz-pc-manifest.sha256
```

**PHONE:**

```bash
cd ~/SocialAI-Zero
bash scripts/make_manifest.sh > /sdcard/Download/saz-phone-manifest.sha256
wc -l /sdcard/Download/saz-phone-manifest.sha256
```

**PC** (after the phone manifest is written):

```powershell
adb pull /sdcard/Download/saz-phone-manifest.sha256 $env:TEMP/saz-phone-manifest.sha256
```

Compare the two files in Git Bash. Differences must be explained, not blindly overwritten:

```bash
diff -u /tmp/saz-pc-manifest.sha256 "$TEMP/saz-phone-manifest.sha256"
```

The manifests include tracked plus non-ignored worktree files, so uncommitted differences are visible.

## Phone hotfixes back to PC

Do not hide phone edits under the next deployment. For tracked edits, produce a patch on the **PHONE**:

```bash
cd ~/SocialAI-Zero
git status --short
git diff -- . ':(exclude)output' > /sdcard/Download/saz-phone-hotfix.patch
```

Pull it to a temporary **PC** location, inspect it, check it with `git apply --check`, then apply and commit only the intended paths. Copy new untracked source files explicitly with `adb pull`; never copy `.env`, output, logs, models, dependencies, voice samples, or session data. Keep unrelated pre-existing PC changes out of the hotfix commit. Any Git push is owner-run only.
