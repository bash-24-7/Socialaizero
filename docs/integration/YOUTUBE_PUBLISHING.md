# YouTube Shorts preparation and evidence boundary

## Current device fact

Package probes on 2026-12-09 and 2026-12-10 found `com.google.android.youtube`
installed and `com.google.android.apps.youtube.creator` (YouTube Studio) absent.
Studio upload is therefore not implemented or claimed.

## Read-only probe

`python3 scripts/dev_youtube_ui_probe.py --app studio --output <dir>` records the
missing-package blocker. `--app youtube` performs only an app launch and captures
one hierarchy/screenshot/foreground result. It does not tap Create, gallery,
Upload, Share, Publish, visibility, audience, or synthetic-content controls.
Those controls require real evidence before an automation flow is written.

`publishing_preparation.json` supplies the candidate's video, title, description,
hashtags, thumbnail, private visibility, and review-only synthetic-disclosure
status. It is not upload authorization.

## Guided flow evidence

Guided, submission-free flow mapping is available through
`scripts/dev_guided_ui_evidence.py --app studio` (or `--app youtube`). See
`UI_EVIDENCE.md`. It captures owner-navigated hierarchy/screenshot evidence and
never taps an in-app control. Automated upload remains blocked until that real
evidence is reviewed.

## Official API evaluation

The official `videos.insert` documentation requires media upload and one of
`youtube`, `youtubepartner`, `youtube.force-ssl`, or `youtube.upload` OAuth scopes.
The project must verify the current quota cost, channel identity, audit status,
visibility restrictions, and consent configuration before choosing this path.
No OAuth client or YouTube credential was found, so no API uploader was enabled.

## Activation requirements

1. Install Studio through a trusted user-controlled source or select the regular
   YouTube app from captured evidence.
2. Map the actual upload flow with read-only hierarchy/screenshot evidence.
3. Verify active channel identity and fail closed on any mismatch.
4. Use private visibility during review; never infer the synthetic-content answer.
5. Keep independent per-destination reservation and reconciliation.
6. Stop before the final action in every dry run and verify any later upload
   independently. An uncertain result is never retried blindly.
