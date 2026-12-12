"""Offline narration timing and SRT tests."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.remote_production_fixture import manifest
from video.remote.audio_production import AudioProducer, AudioProductionError
from video.remote.subtitles import build_srt, srt_timestamp


class RemoteAudioSubtitleTests(unittest.TestCase):
    def test_srt_is_synchronized_and_valid(self):
        production = manifest()
        text, cues = build_srt(production)
        self.assertIn(" --> ", text)
        self.assertTrue(cues)
        self.assertEqual(srt_timestamp(65.25), "00:01:05,250")

    def test_audio_uses_measured_duration_without_compressing_voice(self):
        with tempfile.TemporaryDirectory() as temp:
            def synth(text, destination, voice):
                Path(destination).write_bytes(b"audio")
                return [{"text": "Verified", "start": 0, "end": 1}]
            runner = mock.Mock()
            runner.run.return_value = mock.Mock(returncode=0, stdout='{"format":{"duration":"5.0"}}')
            production = manifest()
            report = AudioProducer(temp, runner=runner, synth_fn=synth).produce(production)
            self.assertEqual(report["engine"], "edge-tts")
            scene = production["video"]["scenes"][0]
            self.assertEqual(scene["narration_duration_seconds"], 5.0)
            self.assertGreater(scene["word_timings"][0]["start"], 0)

    def test_excess_audio_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            def synth(text, destination, voice):
                Path(destination).write_bytes(b"audio")
                return []
            runner = mock.Mock()
            runner.run.return_value = mock.Mock(returncode=0, stdout='{"format":{"duration":"11.0"}}')
            with self.assertRaisesRegex(AudioProductionError, "narration_exceeds_scene"):
                AudioProducer(temp, runner=runner, synth_fn=synth).produce(manifest())


if __name__ == "__main__":
    unittest.main()
