# SocialAI Zero — Harness, Skills, and Agents Usage Record

Date: 2026-12-02  
Purpose: document which installed harness resources were discovered and which
were actually used for this work.

## 1. Discovered harness

| Item | Value |
|---|---|
| Harness | OpenCode (this session) |
| Config | `~/.config/opencode/opencode.json` |
| Default agent | `build` |
| Skills path | `../skills` (relative to config) |
| ECC package | `~/ECC` and `node_modules/ecc-universal` |
| ECC version | `ecc-universal 2.2.3` |
| ECC commit | `4adeee67` |

### Installed agent inventory (partial, relevant list)

`architect`, `code-architect`, `code-explorer`, `code-reviewer`,
`code-simplifier`, `comment-analyzer`, `conversation-analyzer`,
`build-error-resolver`, `security-reviewer`, `tdd-guide`, `planner`,
`refactor-cleaner`, `explore`, `general`, `python-reviewer`, `e2e-runner`,
`docs-lookup`, `doc-updater`, `harness-optimizer`, `loop-operator`, and
language-specific reviewers/build resolvers.

### Installed skill inventory (49 total; relevant subset)

`security-review`, `verification-loop`, `e2e-testing`, `test-collaboration`,
`docs-governance`, `documentation-lookup`, `tdd-workflow`,
`agent-introspection-debugging`, `change-impact`, `module-regression`.

OpenCode built-in skills visible to this session: `opencode`, `report`.

## 2. Actual usage in this work

| Resource | Type | Used for | Outcome |
|---|---|---|---|
| `code-reviewer` subagent | Agent | Independent read-only review of scheduler claim-authorization/no-catch-up hardening. | Found 1 critical bypass + 1 warning; both fixed with regression tests. |
| `security-reviewer` subagent | Agent | Final read-only security/safety pass over the same changes. | Found 1 medium isolated-fixture token-ownership issue; fixed with regression. No other defects. |
| `security-review` skill | Skill checklist | Verified secret handling, input/authorization boundaries, and production-state isolation. | Informed `SECURITY_AUDIT_FINDINGS.md`. |
| `verification-loop` skill | Skill checklist | Structured verification of baseline failures, fixes, full suite, and protected hashes. | Informed test/final reports. |
| OpenCode `opencode` skill | Built-in skill | Not invoked; not needed for this task. | — |
| OpenCode `report` skill | Built-in skill | Not invoked; no issue report requested. | — |
| Other ECC agents/skills | — | Not used. | Preserved without installation/mutation. |

## 3. Guardrails observed

- Subagents were given read-only instructions: no file modification, no production supervisor/launcher, no live publishing, no device action.
- No ECC package files were modified.
- No production state, publishing record, reservation, or `.env` flag was changed by any subagent.
- Subagent findings were independently verified against the code before fixes.
