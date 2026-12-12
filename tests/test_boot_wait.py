"""Tests for bounded boot waiting and boot-script idempotence.

The shell test uses a temporary fake project: no supervisor, device or
publication command can run from it.
"""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from android import boot_wait


class BootWaitTests(unittest.TestCase):
    def test_waits_until_transport_ready_with_bounded_attempts(self):
        states = [
            {"ok": False, "error_code": "AUTOX_UNAVAILABLE"},
            {"ok": False, "error_code": "AUTOX_UNAVAILABLE"},
            {"ok": True, "error_code": None, "transport": "autox_accessibility"},
        ]
        calls = []
        sleeps = []

        def prober():
            calls.append(len(calls))
            return states[len(calls) - 1]

        result = boot_wait.wait_for_transport(
            prober, attempts=5, delay_seconds=2,
            sleep=lambda seconds: sleeps.append(seconds),
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(sleeps, [2, 2])

    def test_unavailable_transport_returns_safe_blocker(self):
        sleeps = []
        result = boot_wait.wait_for_transport(
            lambda: {"ok": False, "error_code": "AUTOX_UNAVAILABLE"},
            attempts=3, delay_seconds=1,
            sleep=lambda seconds: sleeps.append(seconds),
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["error_code"], "AUTOX_UNAVAILABLE")
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(sleeps, [1, 1])
        self.assertNotIn("PUBLISH", json.dumps(result))

    def test_boot_script_starts_only_one_supervisor(self):
        source = Path(__file__).resolve().parent.parent / (
            "termux_boot_socialai_zero.sh"
        )
        script = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            home.mkdir()
            project = root / "project"
            (project / "android").mkdir(parents=True)
            (project / "output" / "analysis").mkdir(parents=True)
            (project / "android" / "__init__.py").write_text("", encoding="utf-8")
            (project / "android" / "boot_wait.py").write_text(
                "import sys\n"
                "def main():\n    print('{\"ready\": true}')\n    return 0\n\n"
                "if __name__ == '__main__':\n    raise SystemExit(main())\n",
                encoding="utf-8",
            )
            launcher = project / "termux_supervisor_launch.sh"
            launcher.write_text(
                "#!/bin/bash\n"
                "echo started >> \"$SUPERVISOR_MARKER\"\n"
                "sleep 3\n",
                encoding="utf-8",
            )
            launcher.chmod(0o755)
            boot_script = root / "boot.sh"
            boot_script.write_text(script, encoding="utf-8")
            boot_script.chmod(0o755)

            marker = root / "started.log"
            env = dict(os.environ)
            env.update({
                "HOME": str(home),
                "SOCIALAI_ZERO_DIR": str(project),
                "SUPERVISOR_MARKER": str(marker),
            })
            first = subprocess.Popen(
                ["bash", str(boot_script)], env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not marker.exists():
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "first boot script did not launch")

            second = subprocess.run(
                ["bash", str(boot_script)], env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(second.returncode, 0)
            self.assertIn("BOOT_ALREADY_ACTIVE", second.stdout + second.stderr)
            self.assertEqual(
                len(marker.read_text(encoding="utf-8").splitlines()), 1
            )
            first.terminate()
            try:
                first.wait(timeout=5)
            except subprocess.TimeoutExpired:
                first.kill()
                first.wait(timeout=5)

    def test_boot_script_default_is_fail_safe_probe_only(self):
        source = Path(__file__).resolve().parent.parent / (
            "termux_boot_socialai_zero.sh"
        )
        script = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            home.mkdir()
            project = root / "project"
            (project / "android").mkdir(parents=True)
            (project / "output" / "analysis").mkdir(parents=True)
            (project / "android" / "__init__.py").write_text("", encoding="utf-8")
            (project / "android" / "boot_wait.py").write_text(
                "import json, sys\n"
                "print(json.dumps({'ready': True, 'transport':'hybrid_shizuku_autox'}))\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            launcher = project / "termux_supervisor_launch.sh"
            launcher.write_text(
                "#!/bin/bash\n"
                "echo \"$@\" > \"$SUPERVISOR_ARGS\"\n"
                "echo started >> \"$SUPERVISOR_MARKER\"\n",
                encoding="utf-8",
            )
            launcher.chmod(0o755)
            boot_script = root / "boot.sh"
            boot_script.write_text(script, encoding="utf-8")
            boot_script.chmod(0o755)
            marker = root / "started.log"
            args_file = root / "args.txt"
            env = dict(os.environ)
            env.update({
                "HOME": str(home),
                "SOCIALAI_ZERO_DIR": str(project),
                "SUPERVISOR_MARKER": str(marker),
                "SUPERVISOR_ARGS": str(args_file),
            })
            proc = subprocess.run(
                ["bash", str(boot_script)], env=env,
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            args = args_file.read_text(encoding="utf-8")
            self.assertIn("--probe-only", args)
            self.assertIn("--dry-run", args)
            self.assertIn("--once", args)
            self.assertIn("boot_probe_supervisor_state.json", args)
            self.assertNotIn("run_forever", args)

    def test_boot_script_reports_actual_blocker_code(self):
        source = Path(__file__).resolve().parent.parent / (
            "termux_boot_socialai_zero.sh"
        )
        script = source.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            home.mkdir()
            project = root / "project"
            (project / "android").mkdir(parents=True)
            (project / "output" / "analysis").mkdir(parents=True)
            (project / "android" / "__init__.py").write_text("", encoding="utf-8")
            (project / "android" / "boot_wait.py").write_text(
                "import json, sys\n"
                "print(json.dumps({'ready': False, 'error_code':'SHIZUKU_UNAVAILABLE'}))\n"
                "sys.exit(3)\n",
                encoding="utf-8",
            )
            launcher = project / "termux_supervisor_launch.sh"
            launcher.write_text("#!/bin/bash\necho bad > \"$SUPERVISOR_MARKER\"\n", encoding="utf-8")
            launcher.chmod(0o755)
            boot_script = root / "boot.sh"
            boot_script.write_text(script, encoding="utf-8")
            boot_script.chmod(0o755)
            marker = root / "started.log"
            env = dict(os.environ)
            env.update({
                "HOME": str(home),
                "SOCIALAI_ZERO_DIR": str(project),
                "SUPERVISOR_MARKER": str(marker),
            })
            proc = subprocess.run(
                ["bash", str(boot_script)], env=env,
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 3)
            self.assertIn("BOOT_BLOCKED_SHIZUKU_UNAVAILABLE", proc.stdout + proc.stderr)
            self.assertFalse(marker.exists(), "supervisor must not start on blocker")
            blocker = json.loads((project / "output/analysis/termux_boot_blocker.json").read_text())
            self.assertEqual(blocker["error_code"], "SHIZUKU_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
