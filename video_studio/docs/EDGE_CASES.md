# Edge-case checklist

## Network and APIs (mobile data)
- [x] Job-mode hero handoff: a supplied `JOB_DIR/hero.png` or `hero.jpg` is copied into the composition and Cloudflare is never called. Missing job heroes use the gradient without another provider call. Legacy standalone mode retains its original Cloudflare fallback.
- [x] Pexels fails, is rate limited or returns no portrait clip: 4 fallback queries, then an animated grid. 60 MB download cap.
- [x] Local voice (Pocket TTS or Piper) fails to load or synthesise: the whole video falls back to edge-tts (one voice, never mixed). Set `TTS_FALLBACK_EDGE=0` to fail instead.
- [x] edge-tts fails: 3 retries per voice, 2 backup voices, 60 s timeout each. If all fail the run exits 3 (no silent video is published).
- [x] No word timings from local TTS: faster-whisper aligns the audio. If it is missing or the word count differs, words are spread over the real speech span.
- [x] Voice sample is short, noisy or echoey: `scripts/prepare_voice.sh` checks the length (under 15 s is too short, under 8 s is unusable), the mean level (below -30 dB is too quiet) and the peak (above -0.5 dB is clipping), and tells you to re-record 15 to 30 s in a quiet room.
- [x] Local TTS memory: torch plus Whisper can use 1 GB or more of RAM. `prepare_assets.py` warns when the engine is Pocket, `TTS_WHISPER=0` skips the Whisper alignment (estimated timings instead) and `TTS_ENGINE=piper` keeps the whole voice step light. Close other apps on a small phone.
- [x] Word timestamps missing (edge-tts sentence-only events): captions fall back to estimated timings.
- [x] Avatar URL dead: initial-letter avatar.
- [x] Font download fails: system `fonts-montserrat` (installed by setup) or a sans fallback.
- [x] Integrated scripts: the staged adapter uses the Kimi client and its bounded retry policy. OpenCode/NVIDIA retries belong only to the standalone compatibility pipeline.
- [x] Provider answers 429: treated as throttling, not as a broken asset. The step backs off once (30 s or more) and then uses the fallback instead of hammering the API.
- [x] Hostile or rewritten URLs (the scraped avatar URL, a provider-supplied download link): every download goes through the public-internet boundary in `prepare_assets.py`. Only http/https on ports 80/443, no credentials in the URL, the hostname must resolve exclusively to public addresses, DNS is pinned to the validated address for the life of the request, redirects are followed manually and re-validated, and the response type, size and magic bytes are checked. The phone LAN, loopback and cloud metadata endpoints are unreachable.

## Content
- [x] Hook longer than 5 words is trimmed. YouTube title is cut to 55 characters. Hashtags are padded or cut to exactly 4.
- [x] Tweet with no numbers: scene 3 shows `key_point` instead of counters and bars.
- [x] Missing logo, SFX or music: logo is hidden, SFX and a placeholder pad are synthesised with ffmpeg.
- [x] Video over 58 s: warning in `prepare_report.json` (shorten the narration); Phase 4 adds the fail-closed post-validation gate.
- [x] Do not post unverified rumors as fact. The skill tells the agent to say "reportedly", and `prepare_assets.py` enforces it: when the tweet reads like a rumor ("sources say", "allegedly", "leaked", "unconfirmed", ...) it adds "Reportedly" to the narration, hook, takeaway, caption and title, marks `rumor.hedged` in `prepare_report.json` and puts an "Unconfirmed report" badge on the tweet card.

## Render
- [x] Render error or timeout: automatic retry at concurrency 1 and 30 fps.
- [x] Output verified with ffprobe (length above 5 s, h264) after ffmpeg stream-copy faststart processing and before export.
- [x] Export order: caption and title first, then `viral_short.mp4.part` renamed to `.mp4` so the Android bot never uploads a half-copied file.
- [x] Lock directory prevents two renders at once (stale after 3 h). Low-disk warning below 1.5 GB.
- [x] `node_modules/.bin` cannot be created on shared storage: `build.sh` retries the install with `--no-bin-links` and then calls the Remotion CLI through `node` directly.
- [x] Not enough RAM for the render: `build.sh` drops the Remotion concurrency to 1 below 1500 MB of available memory.

## Android
- [x] Termux battery: set to Unrestricted. `termux-wake-lock` is used during the run and released by a trap, even if the run is killed.
- [x] Phone too hot or slow: the daily wrapper reads the battery temperature and the free memory and renders at `REMOTION_FPS=30` and `REMOTION_CONCURRENCY=1` above 42 C or below 1500 MB. Set the same two values in `.env` to force it.
- [x] `/sdcard/Download` is used only by standalone compatibility export. Integrated jobs require an explicit writable `JOB_DIR` and never assume that raw input path.
- [x] npm 12 blocks install scripts by default. The allowlist is committed in `package.json` (`allowScripts`), so `npm install` runs the esbuild postinstall without any prompt. `npm install-scripts ls` must print "No packages with unreviewed install scripts".

## Licensing
- [x] Remotion has a special license. The free license covers individuals and companies of up to 3 people. A larger company needs a Remotion company license (for example "Remotion for Automators" at $0.01 per render, minimum $100 per month) or an enterprise license from $500 per month. Check https://www.remotion.dev/docs/license before publishing commercially.
- [x] Use only royalty-free music and SFX you have the rights to. `prepare_assets.py` records every asset in `prepare_report.json` with its origin: "synthesized" files are generated by ffmpeg on the device and carry no third-party rights, "user-supplied" files are yours to clear. Keep the real logo, music and SFX in `public/` and out of the downloaded/synthesised set.
