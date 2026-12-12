"""Hermetic tests for operator-guided, submission-free UI evidence capture."""
import json
import tempfile
import unittest
from pathlib import Path

from video.ui_evidence import GuidedUIEvidenceRecorder, UIEvidenceError


class FakeAgent:
    def __init__(self, screenshot, *, installed=True, foreground_package=None):
        self.screenshot = Path(screenshot)
        self.installed = installed
        self.foreground_package = foreground_package
        self.calls = []

    def package_info(self, package):
        self.calls.append(("package_info", package))
        return {"ok": True, "data": {"installed": self.installed}}

    def launch_app(self, package):
        self.calls.append(("launch_app", package))
        self.foreground_package = package
        return {"ok": True, "data": {}}

    def ui_hierarchy(self):
        self.calls.append(("ui_hierarchy",))
        return {"ok": True, "data": {
            "xml": "<hierarchy><node text=\"test\" /></hierarchy>",
            "foreground": {"package": self.foreground_package, "activity": "TestActivity"},
        }}

    def capture_screen(self, path):
        self.calls.append(("capture_screen", path))
        self.screenshot.write_bytes(b"png-test-evidence")
        return {"ok": True, "data": {"path": path}}


class GuidedUIEvidenceTests(unittest.TestCase):
    def recorder(self, root, agent, answers, app="meta"):
        return GuidedUIEvidenceRecorder(
            app, output_root=root, agent=agent,
            shared_capture_path=agent.screenshot,
            input_fn=lambda prompt: next(answers), sleep_fn=lambda seconds: None,
            session_id="session-test",
        )

    def test_complete_session_preserves_hashes_and_never_taps(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = FakeAgent(root / "shared.png")
            recorder = self.recorder(root, agent, iter(["video selected", "done"]))
            result = recorder.run()
            self.assertEqual(result["status"], "COMPLETED")
            self.assertFalse(result["submission_actions_performed"])
            self.assertEqual(len(result["steps"]), 2)
            self.assertEqual(
                [call[0] for call in agent.calls].count("launch_app"), 2
            )
            self.assertTrue(all(
                call[0] in {"package_info", "launch_app", "ui_hierarchy", "capture_screen"}
                for call in agent.calls
            ))
            for step in result["steps"]:
                self.assertEqual(step["status"], "CAPTURED")
                self.assertEqual(set(step["artifacts"]), {"hierarchy.xml", "screen.png"})
                self.assertEqual(len(step["artifacts"]["screen.png"]["sha256"]), 64)
            saved = json.loads(recorder.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "COMPLETED")

    def test_missing_studio_is_typed_and_launch_is_not_attempted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = FakeAgent(root / "shared.png", installed=False)
            recorder = self.recorder(root, agent, iter([]), app="studio")
            result = recorder.run()
            self.assertEqual(result["status"], "APP_NOT_INSTALLED")
            self.assertEqual(result["error_code"], "APP_NOT_INSTALLED")
            self.assertNotIn("launch_app", [call[0] for call in agent.calls])

    def test_wrong_foreground_is_preserved_as_review_required(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = FakeAgent(root / "shared.png", foreground_package="com.termux")
            agent.launch_app = lambda package: {"ok": True, "data": {}}
            recorder = self.recorder(root, agent, iter(["done"]))
            result = recorder.run()
            self.assertEqual(result["status"], "REVIEW_REQUIRED")
            self.assertFalse(result["steps"][0]["checks"]["foreground_verified"])
            self.assertTrue((recorder.output_dir / "01-app-home" / "hierarchy.xml").is_file())

    def test_existing_session_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = FakeAgent(root / "shared.png")
            recorder = self.recorder(root, agent, iter(["done"]))
            recorder.run()
            with self.assertRaisesRegex(UIEvidenceError, "already_exists"):
                recorder.start()

    def test_interrupted_session_is_durable_and_aborted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            agent = FakeAgent(root / "shared.png")
            recorder = self.recorder(root, agent, iter([]))
            recorder.input_fn = lambda prompt: (_ for _ in ()).throw(EOFError())
            result = recorder.run()
            self.assertEqual(result["status"], "ABORTED")
            self.assertIsNotNone(result["finished_at"])
            self.assertTrue(recorder.manifest_path.is_file())


if __name__ == "__main__":
    unittest.main()
