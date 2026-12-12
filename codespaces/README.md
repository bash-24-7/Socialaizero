# Codespaces / Kaggle OpenCode workspace

Agent-controlled video production workspace. The kernel bootstrap
(`video/remote/kaggle.py`) clones the production repo, syncs the pinned
engines below, installs OpenCode, and — when this directory's
`opencode.json` is present — runs `video.remote.opencode_worker`
(agent `socialai-video-producer`, text-only instructions; the agent
writes rendering code with the pinned engines/skills and produces the
complete artifact package). Without this directory the kernel falls
back to the legacy trusted-Remotion worker.

Sync engines (SHA-pinned, verified by full commit):

```bash
python3 scripts/sync_repositories.py          # clone missing, verify pins
python3 scripts/sync_repositories.py --check  # verify only
```

Engines: `remotion-dev/remotion`, `cth9191/animate`,
`bangtutorial/bang-motion`, `OpenMontageInc/OpenMontage` (AGPL-3.0 —
keep isolated), `CK42BB/vox-explainer-skill`. See
`repositories.lock.json` for commits and roles.

Model: Kimi **K3.1 Pro** (`moonshotai/kimi-k3.1-pro`) via NVIDIA NIM
(`NVIDIA_API_KEY` secret) by default; direct Moonshot
(`moonshot/kimi-k3.1-pro`) is the alternative provider in
`opencode.json`. No publishing happens from here — packages
return through the signed job protocol's object store and are QA-gated
on the phone before any publishing stage.
