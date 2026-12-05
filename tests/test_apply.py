"""apply.py の試験。Windows 専用部はモックで確かめる。"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import apply as apply_mod


class FakeUser32:
    def __init__(self):
        self.spi_calls = []
        self.spi_result = 1
        self.metrics = {apply_mod.SM_CXSCREEN: 2560, apply_mod.SM_CYSCREEN: 1440}

    def SystemParametersInfoW(self, action, ui_param, pv_param, win_ini):
        self.spi_calls.append((action, ui_param, pv_param, win_ini))
        return self.spi_result

    def GetSystemMetrics(self, index):
        return self.metrics[index]


def fake_ctypes(user32):
    return SimpleNamespace(
        windll=SimpleNamespace(user32=user32),
        get_last_error=lambda: 5,
    )


class NonWindowsTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(apply_mod, "_is_windows", lambda: False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_set_wallpaper_reports_unsupported(self):
        result = apply_mod.set_wallpaper("whatever.png")
        self.assertFalse(result.ok)
        self.assertIn("対応していません", result.message)

    def test_screen_size_falls_back(self):
        self.assertEqual(apply_mod.screen_size(), (1920, 1080))


class WindowsTest(unittest.TestCase):
    def setUp(self):
        self.user32 = FakeUser32()
        patchers = [
            mock.patch.object(apply_mod, "_is_windows", lambda: True),
            mock.patch.object(apply_mod, "ctypes", fake_ctypes(self.user32)),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.write(b"png")
        tmp.close()
        self.image_path = tmp.name
        self.addCleanup(os.unlink, self.image_path)

    def test_set_wallpaper_calls_spi_with_absolute_path(self):
        result = apply_mod.set_wallpaper(self.image_path)
        self.assertTrue(result.ok)
        self.assertEqual(len(self.user32.spi_calls), 1)
        action, ui_param, pv_param, win_ini = self.user32.spi_calls[0]
        self.assertEqual(action, apply_mod.SPI_SETDESKWALLPAPER)
        self.assertEqual(ui_param, 0)
        self.assertEqual(pv_param, os.path.abspath(self.image_path))
        self.assertEqual(
            win_ini,
            apply_mod.SPIF_UPDATEINIFILE | apply_mod.SPIF_SENDWININICHANGE,
        )

    def test_set_wallpaper_spi_failure_is_reported(self):
        self.user32.spi_result = 0
        result = apply_mod.set_wallpaper(self.image_path)
        self.assertFalse(result.ok)
        self.assertIn("失敗", result.message)

    def test_set_wallpaper_missing_file(self):
        result = apply_mod.set_wallpaper(
            os.path.join(tempfile.gettempdir(), "areamarker-no-such.png")
        )
        self.assertFalse(result.ok)
        self.assertIn("見つかりません", result.message)
        self.assertEqual(self.user32.spi_calls, [])

    def test_screen_size_uses_get_system_metrics(self):
        self.assertEqual(apply_mod.screen_size(), (2560, 1440))


if __name__ == "__main__":
    unittest.main()
