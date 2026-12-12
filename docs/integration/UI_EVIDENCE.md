# Guided MBS and YouTube UI evidence

## Safety boundary

`scripts/dev_guided_ui_evidence.py` supports `meta`, `youtube`, and `studio`.
It checks installation, launches the selected app, captures accessibility XML and
screenshots, and verifies the foreground package. It never calls tap, swipe,
text-entry, Publish, Share, or Upload operations. Navigation is performed manually
by the owner. Each screen is checksummed and saved immediately under the ignored
`output/ui_evidence/` directory.

Use a test video and private YouTube visibility. Stop before every final
submission control. Evidence can contain account names and private screen content;
do not commit it, and sanitize it before external sharing.

## MBS video flow

Run from the phone project root:

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python3 scripts/dev_guided_ui_evidence.py --app meta
```

After the initial capture, manually navigate one screen at a time. Return to
Termux, enter a descriptive label, and press Enter. The recorder resumes the app
and captures that screen. Suggested labels are:

1. `create entry`
2. `composer`
3. `destination selection`
4. `video picker`
5. `SocialAI-Zero album`
6. `video selected`
7. `caption entered`
8. `processing state` if shown
9. `review before publish`

Enter `done` after the review screen. Do not activate the final control. The
result must show `COMPLETED`; `REVIEW_REQUIRED` identifies missing evidence or a
foreground mismatch.

## YouTube Studio flow

Install YouTube Studio through a trusted owner-controlled source if it is absent.
Confirm the correct channel before starting, then run:

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python3 scripts/dev_guided_ui_evidence.py --app studio
```

Capture these screens where available:

1. `app home`
2. `channel identity`
3. `upload entry`
4. `video picker`
5. `video selected`
6. `title and description`
7. `private visibility`
8. `not made for kids`
9. `synthetic content disclosure`
10. `processing state`
11. `review before upload`

Do not answer an ambiguous synthetic-content question on the owner's behalf and
do not activate Upload. Enter `done` at the final pre-submission screen.

## Regular YouTube comparison

The same recorder supports `--app youtube`. Capture its gallery upload route and
metadata screens separately. Do not use Shorts camera editing as a substitute for
selecting the verified MP4.

## Evidence handoff

Provide the three manifest paths and retain their referenced step directories.
A complete manifest has `status=COMPLETED`, the expected package on every step,
both `hierarchy.xml` and `screen.png`, and SHA-256/size records. Upload automation
will be derived only from those real selectors and activities.
