---
name: viral-motion-video
description: Current Kimi version-2 production contract for verified technology stories. Use ai/kimi_production_prompt.txt as the authoritative detailed prompt.
---

# Viral Motion Video — Version 2

The authoritative prompt is `ai/kimi_production_prompt.txt`. The integrated writer is Kimi, not OpenCode. X is a discovery lead, never proof.

## Pipeline

1. Editorial brief: verified story, limitations, five titles, three hooks, and a justified selection.
2. Narration and storyboard: flat fields required by the existing Remotion components plus a version-2 production plan.
3. Metadata: caption, 5-8 hashtags, YouTube title/description with captured source credit, alternative opening lines, and optional pinned comment.

Every stage returns strict JSON and receives at most two repairs for JSON or validation failures. Never ship an unvalidated package.

## Non-negotiable rules

- Use only verified context, the six-section fact base, and captured post fields. Never invent facts, numbers, identities, sources, quotes, availability, or visual proof.
- Duration is 25-45 seconds, targeting 35; 1080x1920 at 30 fps. Exactly five contiguous scenes (s1-s5) with matching 30-fps frame ranges.
- Narration totals 75-140 words with no URLs or @mentions. Numbers in stats/comparison must occur in the captured post. With no numbers, use empty stats, null comparison, and a real key_point.
- Hook is 3-5 words without greetings. YouTube title is under 55 characters with no hashtags or undelivered clickbait. YouTube description has 2-4 body lines, `Source: @<captured_handle> on X`, the same 5-8 hashtags, then #Shorts.
- Meta caption has 1-2 non-empty lines under 220 characters without hashtags in the body. Use 5-8 unique relevant hashtags.
- Supplied hero images are reused without another Cloudflare call in job mode. Remotion is the renderer, not a text-to-video model. Generated code is never executed.
- Actual TTS durations are measured before final scene timing. Never compress voice to fit. Duration or validation failure stops the job.
- Laser Arcade Nights palette for every video: background `#101020`, neon mint `#12E2A3`, cyan `#2CE8F5`, magenta `#FF006E`, amber `#FFBE0B`. Derive all graphics/text/charts/glows from it (genuine source imagery excepted).

The current renderer consumes flat fields in `JOB_DIR/script.json`. The version-2 storyboard is additional structured production data and does not replace the existing candidate schema.
