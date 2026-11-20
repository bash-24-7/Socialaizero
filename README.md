# SocialAI Zero

Zero-budget social-media research and content-generation system for a
**technology / science / AI news** niche. It captures posts, filters them,
researches topics for grounding, and generates review-ready content and images.
**Nothing is ever published automatically.**

## Pipeline (canonical full flow)

```
X screen capture (Shizuku/rish)
  -> OCR + post detection (post_detector)
  -> niche classification + ad/spam/duplicate filtering
  -> optional verified "Show more" expansion
  -> candidate file: output/trends/captured_posts.json
  -> Gemini trend review (default approval gate)
  -> best-effort research for grounding
  -> optional strict evidence verification (--strict-evidence)
  -> Facebook / Instagram / YouTube content + image prompt
  -> Hugging Face image generation
  -> review files in output/
```

### Step 1 — capture and persist X candidates

Preview only (no save, no tap):

```bash
python3 x_session.py --duration 30
```

Preview mode keeps scrolling past low-scoring screens and past the time
limit until it finds a qualifying post. A 50-screen safety cap prevents an
endless run. Use `--max-screens N` to change the cap, or
`--stop-after-duration` to restore the old stop-at-time-limit behavior.

Persist qualifying candidates (still no tap):

```bash
python3 x_session.py --duration 30 --save-candidates
```

Allow verified `Show more` taps (explicit opt-in):

```bash
python3 x_session.py --duration 30 --save-candidates --expand
```

With `--expand`, the session taps eligible AI/Tech posts’ exact `Show more`
controls, re-analyzes each expanded screen, and keeps scanning until a post
qualifies or the safety cap is reached. Each tap re-verifies the post and
button; if the screen changes, it refuses to tap. Without `--expand`, preview
mode never taps.

One-screen capture alternative:

```bash
python3 post_detector.py --capture          # saves candidates
python3 post_detector.py --dry-run          # preview existing screenshot
```

### Step 2 — review, research, generate

```bash
python3 pipeline_orchestrator.py
```

This reads `output/trends/captured_posts.json` and runs:

1. **Gemini trend review** — the default approval gate.
   `APPROVED_FOR_RESEARCH` and `NEEDS_VERIFICATION` are content-eligible.
   `REJECTED`, pending, and review-error candidates are blocked.
2. **Research for grounding** — best effort. Missing or failed research does
   not block content; it makes the content prompt more cautious.
3. **Content generation** — Facebook, Instagram, YouTube and the single
   `IMAGE PROMPT` section. Without research, specific facts, numbers, dates
   and absolute claims must be labeled as unverified or omitted.
4. **Image generation** — from the `IMAGE PROMPT` section.

Strict verified mode:

```bash
python3 pipeline_orchestrator.py --strict-evidence
```

This adds evidence verification and requires completed research plus a
`VERIFIED_FOR_CONTENT` verdict before content generation. The same flag is
available on `x_session.py`, `ai/content_approval.py`, and the content
generator (`python3 -m ai.content_generator --strict-evidence`).

You can also enrich a single X session in memory and persist at the end:

```bash
python3 x_session.py --duration 30 --save-candidates --review --research
```

Add `--strict-evidence` to require verification in that session.

### Optional Reddit path (legacy, unverified)

```bash
python3 trend_pipeline.py
```

**Warning:** this path goes from Reddit RSS directly to Gemini content. It
bypasses research, evidence verification and the approval gate. Treat its
output as an unverified draft, not as verified content.

## Configuration

`.env` (never commit it):

```
GEMINI_API_KEY=...     # required for review/research/content
HF_TOKEN=...           # optional; used by the Hugging Face Space client

# Optional: make strict evidence verification the default
SOCIALAI_REQUIRE_EVIDENCE_VERIFICATION=1
```

Variable names are fixed. The image Space is `PrunaAI/P-H3-Image`
(`https://prunaai-p-h3-image.hf.space`).

## Requirements

- Python 3.10+ (tested on Termux Python 3.14)
- `requests`, `python-dotenv`, `Pillow` (`pip install -r requirements.txt`)
- `tesseract` with English data (OCR)
- Shizuku + `rish` at `~/bin/rish` (screen capture / input)
- X app `com.twitter.android`

## Tests

No network, UI or API calls are required:

```bash
python3 -m unittest discover -s tests -v
```

## Safety rules

- Publishing is disabled everywhere.
- Real UI taps require explicit `--expand`.
- Candidate saving requires explicit `--save-candidates`.
- Content approval is based on the AI trend review by default.
  `NEEDS_VERIFICATION` is content-eligible with a caution note.
- `--strict-evidence` restores the independent evidence requirement.
- Only CURRENT, explicitly dated sources may support recent-development claims
  in evidence-grounded content.
- Secrets live only in `.env`, which is git-ignored.
