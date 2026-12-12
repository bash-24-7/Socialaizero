import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from PIL import Image

import android_control as ac


class CaptureScreenTests(unittest.TestCase):
    def _png(self, path, size=(120, 120)):
        img = Image.new('RGB', size, (10, 20, 30))
        img.save(path, 'PNG')

    def test_validate_captured_screenshot_success(self):
        with TemporaryDirectory() as td:
            p = Path(td) / 'ok.png'
            self._png(p)
            info = ac._validate_captured_screenshot(p)
            self.assertTrue(info['ok'])
            self.assertEqual(info['format'], 'PNG')
            self.assertEqual(info['width'], 120)

    def test_validate_captured_screenshot_missing(self):
        with TemporaryDirectory() as td:
            with self.assertRaises(ac.ScreenshotCaptureError) as ctx:
                ac._validate_captured_screenshot(Path(td) / 'missing.png')
            self.assertEqual(ctx.exception.error_code, 'SCREENSHOT_FILE_MISSING')

    def test_validate_captured_screenshot_invalid_png(self):
        with TemporaryDirectory() as td:
            p = Path(td) / 'bad.png'
            p.write_bytes(b'not a png' * 200)
            with self.assertRaises(ac.ScreenshotCaptureError) as ctx:
                ac._validate_captured_screenshot(p)
            self.assertEqual(ctx.exception.error_code, 'SCREENSHOT_DECODE_FAILED')

    def test_capture_screen_blocked_until_operator_validation(self):
        with TemporaryDirectory() as td:
            target = Path(td) / 'latest.png'
            completed = ac.DeviceInvocation(
                command=ac.SHIZUKU_SCREENSHOT_COMMAND,
                returncode=0,
                stdout="0" * 64 + "  /sdcard/socialai_zero_capture.png\n",
                stderr="",
                elapsed_ms=1,
            )
            with mock.patch.object(ac, 'OUTPUT_DIR', Path(td)), \
                 mock.patch.object(ac, 'SHIZUKU_SCREENSHOT_VALIDATED', False), \
                 mock.patch.object(ac, '_invoke_device_command', return_value=completed):
                with self.assertRaises(ac.ScreenshotCaptureError) as ctx:
                    ac.capture_screen(destination=target)
                self.assertEqual(
                    ctx.exception.error_code, 'SCREENSHOT_TRANSPORT_BLOCKED'
                )

    def test_capture_screen_reports_rish_failure(self):
        with TemporaryDirectory() as td:
            target = Path(td) / 'latest.png'
            completed = ac.DeviceInvocation(
                command=ac.SHIZUKU_SCREENSHOT_COMMAND,
                returncode=1,
                stdout="",
                stderr="Server is not running",
                elapsed_ms=1,
            )
            with mock.patch.object(ac, 'OUTPUT_DIR', Path(td)), \
                 mock.patch.object(ac, '_invoke_device_command', return_value=completed):
                with self.assertRaises(ac.ShizukuUnavailableError):
                    ac.capture_screen(destination=target)

    def test_capture_screen_validates_saved_file(self):
        with TemporaryDirectory() as td:
            target = Path(td) / 'latest.png'
            shared = Path(td) / 'shared.png'
            Image.new('RGB', (120, 120), (1, 2, 3)).save(shared)
            reported = hashlib.sha256(shared.read_bytes()).hexdigest()
            completed = ac.DeviceInvocation(
                command=ac.SHIZUKU_SCREENSHOT_COMMAND,
                returncode=0,
                stdout=f"{reported}  /sdcard/socialai_zero_capture.png\n",
                stderr="",
                elapsed_ms=1,
            )
            with mock.patch.object(ac, 'SHIZUKU_SCREENSHOT_VALIDATED', True), \
                 mock.patch.object(ac, 'OUTPUT_DIR', Path(td)), \
                 mock.patch.object(ac, 'SHARED_SCREENSHOT', shared), \
                 mock.patch.object(ac, '_invoke_device_command', return_value=completed):
                out = ac.capture_screen(destination=target)
                self.assertEqual(out, target)
                self.assertTrue(target.exists())


if __name__ == '__main__':
    unittest.main()
