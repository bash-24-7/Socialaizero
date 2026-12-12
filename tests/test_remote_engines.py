"""Offline scene renderer contract and cache tests."""
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest import mock

from tests.remote_production_fixture import manifest
from video.remote.engines import RemotionEngine


class RemoteEngineTests(unittest.TestCase):
    def test_scene_render_and_content_hash_reuse(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            studio = root / "studio"
            cli = studio / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
            cli.parent.mkdir(parents=True)
            cli.write_text("cli", encoding="utf-8")
            asset = root / "asset.svg"
            asset.write_text("<svg/>", encoding="utf-8")
            audio = root / "audio.mp3"
            audio.write_bytes(b"audio")
            production = manifest()
            production["video"]["scenes"][0]["narration_audio"] = str(audio)

            def run(args, **kwargs):
                if "DirectedScene" in args:
                    Path(args[args.index("DirectedScene") + 1]).write_bytes(b"0000ftyp-rendered-video")
                return subprocess.CompletedProcess(args, 0, stdout="")

            runner = mock.Mock()
            runner.run.side_effect = run
            engine = RemotionEngine(studio, runner=runner)
            assets = {"asset-device": {"path": str(asset), "media_type": "image/svg+xml"}}
            first = engine.render_scene(production, "scene-01", root / "work", assets)
            second = engine.render_scene(production, "scene-01", root / "work", assets)
            self.assertFalse(first["reused"])
            self.assertTrue(second["reused"])
            self.assertEqual(runner.run.call_count, 1)
            command = runner.run.call_args.args[0]
            self.assertIn("DirectedScene", command)
            self.assertNotIn("shell", runner.run.call_args.kwargs)

    def test_scene_segments_assemble_with_ducked_original_music(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            engine = RemotionEngine(root, runner=mock.Mock())
            engine.runner.run.return_value = mock.Mock(returncode=0)
            production = manifest()
            segments = []
            for index in range(3):
                path = root / f"scene-{index}.mp4"
                path.write_bytes(b"0000ftyp-video")
                segments.append({"path": str(path), "scene_hash": f"hash-{index}"})

            def run(args, **kwargs):
                output = Path(args[-1])
                output.write_bytes(b"0000ftyp-final-video")
                return mock.Mock(returncode=0)

            engine.runner.run.side_effect = run
            result = engine.assemble(production, segments, root)
            self.assertTrue(Path(result["video_path"]).is_file())
            commands = [call.args[0] for call in engine.runner.run.call_args_list]
            self.assertTrue(any("sidechaincompress" in " ".join(command) for command in commands))


if __name__ == "__main__":
    unittest.main()
