# Phase 2 — Remotion Render Benchmark

Generated (UTC): 2026-12-08T10:30:36.690595+00:00

Overall status: **PASS** (exit 0)

Requested render settings: **30 fps, concurrency 1**.
The sample used local silent audio and no asset/provider network calls.
Peak RSS is the GNU `time -v` maximum resident set size for the measured process tree.

## Versions

```text
node=v20.19.2
npm=9.2.0
python=Python 3.13.5
ffmpeg=7.1.6-0+deb13u1
ffprobe=7.1.6-0+deb13u1
chromium=Chromium 156.0.8078.129 (Debian 13)
remotion=@remotion/cli 4.0.483
time=GNU Time (reported UNKNOWN by the Debian build)
```

## Battery

| Point | Reading |
|---|---|
| Before | level=100%; temperature=32.1 C; plugged=PLUGGED_USB |
| After | level=99%; temperature=34.2 C; plugged=PLUGGED_USB |

## Measured renders

| Test | Exit | Wall seconds | Peak RSS MiB | Artifact |
|---|---:|---:|---:|---|
| still_frame | 0 | 27 | 670.5 | `out/smoke/still.png` |
| slice_4s | 0 | 71 | 563.9 | `out/smoke/slice_4s.mp4` |
| full_25s | 0 | 309 | 583.9 | `out/smoke/full_25s.mp4` |

## 25-second decision

**Within budget:** no more than 25 minutes and no more than 3 GiB peak RSS. Keep full resolution, 30 fps, and concurrency 1. No quality-reduction option is needed.

## Options when over budget

Apply one option at a time, in this order, and rerun the benchmark.

| Preference | Option | Benefit | Quality / operational cost |
|---:|---|---|---|
| 1 | `REMOTION_CONCURRENCY=1` | Lowest simultaneous Chromium/render memory. | Slower; no intended visual-quality loss. |
| 2 | `REMOTION_FPS=24` | Renders 20% fewer frames than 30 fps. | Slightly less smooth motion; still allowed by Phase 4 validation. |
| 3 | Render scale below 1 | Fewer pixels to composite and encode. | Lower resolution/caption sharpness; record chosen dimensions. |
| 4 | Fewer effects | Less compositing work. | Reduced visual polish; requires a reviewed composition change. |
| 5 | Skip `loudnorm` | Avoid audio-analysis/filtering work. | Less consistent loudness; never ship clipped audio. |

## Evidence and reproduction

**VERIFIED:** The owner ran `bash video_studio/scripts/smoke_test.sh` on the phone and pasted this report plus `SMOKE_EXIT=0`, `FINALIZE_EXIT=0`. ffprobe reported H.264, 1080x1920, 30/1 fps, AAC audio, and 25.045333 seconds for the full sample.

Reproduce from Termux after setup: `bash video_studio/scripts/smoke_test.sh`.
No final publication action was part of this benchmark.
