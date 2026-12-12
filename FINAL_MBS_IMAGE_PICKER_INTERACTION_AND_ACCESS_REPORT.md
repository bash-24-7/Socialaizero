# SocialAI Zero — MBS Image Picker Interaction and Access Report

**Date:** 2026-11-26
**Classification:** `MBS_IMAGE_PICKER_OPENED_TERMUX_ACCESS_UNVERIFIED`

## 1. Initial and final repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (unchanged; `git diff --check` OK).
- Status: additive only (no code changes this milestone).

## 2. Device identity and display geometry

- Device: Redmi Note 9S, Android SDK 33 (via `$HOME/bin/rish -c`).
- Display: 1080×2400 (verified via `ac.capture_screen()`).
- Coordinate mapping: XML bounds and `input tap X Y` use the same 1080×2400 display coordinate space (per `android_control.py`).

## 3. MBS foreground and composer state

- MBS launched via `am start -n com.facebook.pages.app/.auth.PagesManagerLoginActivity`.
- Composer opened by tapping "Create post" at (566, 848) (bounds [456,822][676,875]).
- Composer confirmed: destination "Randomly Wired, wiredrandoml", caption field "Write something…", "Add photo or video" button, "Next", etc.

## 4. Fresh Add photo or video node

From fresh composer hierarchy (`mbs_recovery_evidence`):

- Text: "Add photo or video"
- Content-desc: "Add photo or video"
- Bounds: `[41,1135][1039,1260]`
- Clickable: True
- Center: (540, 1197) — verified within display (0≤540<1080, 0≤1197<2400).

## 5. Interaction method and result

- Single tap via `$HOME/bin/rish -c 'input tap 540 1197'` (existing supported route).
- Tap command returned success (exit 0).
- Post-tap: screen changed (screenshot hash differed from composer; modal appeared).
- `uiautomator dump` returned "ERROR: could not get idle state" for ~40s — the modal could not be inspected via XML hierarchy.
- Screenshot evidence: `/data/data/com.termux/files/usr/tmp/opencode/mbs_recovery_evidence/s3.png` (757KB).
- Back key (KEYCODE_BACK) dismissed the modal; fresh hierarchy captured (53 nodes, same composer, "Add photo or video" still at [41,1135][1039,1260]).
- No draft created, no navigation away, same composer state restored.

## 6. Picker inspection result

- The image picker **opened** (screen changed, modal appeared, dismissed via Back).
- Picker UI could **not** be inspected via XML (uiautomator unable to dump during modal; "could not get idle state").
- Screenshot evidence saved but could not be parsed for node labels.

## 7. Termux image access

- **Unverified.** The picker's available sources (albums, recent, file browser, shared storage) could not be inspected because the modal's hierarchy could not be captured.
- No image selection attempted (safety boundary).
- No permissions granted, no files moved/copied, no settings changed.

## 8. Blockers

- uiautomator dump fails on the open picker modal ("could not get idle state"), preventing XML-based inspection of picker contents.
- Screenshot exists but cannot be parsed for node labels without OCR (prohibited in X pipeline; not used here).

## 9. Confirmations

- No Gemini/API requests, Cloudflare, image generation, candidates, drafts, publishing, or scheduler activity.
- No account/permission changes.
- `git diff --check` OK; HEAD unchanged.

## 10. Next recommended milestone

1. Dismiss any keyboard overlay before tapping (ensure clean composer).
2. Tap "Add photo or video" (540,1197) once.
3. Wait longer for the modal to settle, then retry uiautomator dump.
4. If still failing, try `dumpsys window` to identify the picker activity name.
5. Inspect picker sources read-only; do not select any image.
6. If picker opens and shows a file browser, verify whether Termux's shared-storage path is reachable.