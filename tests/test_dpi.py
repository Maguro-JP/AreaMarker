"""実画素の扱いの試験（Windows の関数は差し替える）。"""
import unittest
from unittest.mock import Mock, call, patch

from areamarker import dpi


class DpiTest(unittest.TestCase):
    def user32(self, contexts=(77, -4)):
        fake = Mock()
        fake.SetThreadDpiAwarenessContext.side_effect = contexts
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

    def test_ordinary_window_follows_the_main_screen(self):
        fake = self.user32(contexts=(77, -2))
        with dpi.main_screen_pixels():
            pass
        self.assertEqual(fake.SetThreadDpiAwarenessContext.call_args_list,
                         [call(-2), call(77)])

    def test_nothing_to_put_back_when_unsupported(self):
        fake = self.user32(contexts=[None, None])
        with dpi.physical_pixels():
            pass
        self.assertEqual(fake.SetThreadDpiAwarenessContext.call_count, 2)

    def test_other_systems(self):
        with patch.object(dpi.sys, "platform", "linux"):
            with dpi.physical_pixels():
                pass


if __name__ == "__main__":
    unittest.main()
