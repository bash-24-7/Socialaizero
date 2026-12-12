# voice/

`my_voice.wav` is your cloning sample. It is git-ignored; create it on the phone with
`bash scripts/prepare_voice.sh /sdcard/Download/my_recording.m4a`.

Engines (set `TTS_ENGINE` in `.env`):

| Engine | Voice | Speed on phone CPU | RAM | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `pocket` (default when `my_voice.wav` exists) | clones YOUR voice from a 15-30 s sample | fast enough | ~1 GB with Whisper | Kyutai Pocket TTS, English focus |
| `piper` | any Piper `.onnx` voice (set `PIPER_MODEL`) | very fast | low | a custom voice needs training on a PC/Colab first |
| `edge` | Microsoft cloud voices | fast, needs internet | low | automatic fallback |

`scripts/prepare_voice.sh` checks the sample and warns when it is too short
(under 15 s), too quiet (mean below -30 dB) or clipping (peak above -0.5 dB).
Re-record 15 to 30 s in a quiet room if it does.

Set `TTS_WHISPER=0` to skip the faster-whisper alignment on a small phone. The
word timings are then estimated from the text length instead.

Only clone your own voice, or a voice you have written permission to use.
