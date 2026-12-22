"""実画素の扱いと拡大率の試験（Windows の関数は差し替える）。"""
import unittest
from unittest.mock import Mock, call, patch

from areamarker import dpi


class DpiTest(unittest.TestCase):
    def user32(self, **values):
        fake = Mock()
        fake.SetThreadDpiAwarenessContext.side_effect = values.get("contexts", [77, -4] * 9)
        fake.FindWindowW.return_value = values.get("progman", 5)
        fake.GetDpiForWindow.return_value = values.get("window", 144)
        fake.GetDpiForSystem.return_value = values.get("system", 120)
        patcher = patch.object(dpi, "_load_user32", return_value=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_thread_setting_is_put_back_even_after_an_error(self):
        fake = self.user32()
        with self.assertRaises(ValueError), dpi.physical_pixels():
            raise ValueError
        self.assertEqual(fake.SetThreadDpiAwarenessContext.call_args_list, [call(-4), call(77)])

    def test_older_windows_uses_the_older_context(self):
        fake = self.user32(contexts=[None, 77, -3])
        with dpi.physical_pixels():
            pass
        self.assertEqual(fake.SetThreadDpiAwarenessContext.call_args_list,
                         [call(-4), call(-3), call(77)])

    def test_nothing_to_put_back_when_unsupported(self):
        fake = self.user32(contexts=[None, None])
        with dpi.physical_pixels():
            pass
        self.assertEqual(fake.SetThreadDpiAwarenessContext.call_count, 2)

    def test_scale_comes_from_the_desktop_window(self):
        self.user32()
        self.assertEqual(dpi.desktop_scale(), 1.5)

    def test_scale_falls_back_to_the_system(self):
        self.user32(progman=None)
        self.assertEqual(dpi.desktop_scale(), 1.25)

    def test_scale_is_one_when_unknown(self):
        self.user32(progman=None, system=0)
        self.assertEqual(dpi.desktop_scale(), 1.0)

    def test_other_systems(self):
        with patch.object(dpi.sys, "platform", "linux"):
            self.assertEqual(dpi.desktop_scale(), 1.0)
            with dpi.physical_pixels():
                pass


if __name__ == "__main__":
    unittest.main()
