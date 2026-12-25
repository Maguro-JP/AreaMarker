"""monitors.py の、並びの計算の試験。"""
import os
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from areamarker import monitors
from areamarker.monitors import (
    Monitor, home_of, list_monitors, normalize_monitors, virtual_screen_rect,
)

MAIN = Monitor(0, 0, 1920, 1080, device="\\\\.\\DISPLAY1", name="DELL", primary=True)
LEFT = Monitor(-2560, -200, 2560, 1440, device="\\\\.\\DISPLAY12", scale=1.5)


class MonitorTest(unittest.TestCase):
    def test_name_shown_to_the_user(self):
        self.assertEqual(MAIN.label, "モニター 1（DELL、1920×1080、メイン）")
        self.assertEqual(LEFT.label, "モニター 12（2560×1440）")
        self.assertEqual(Monitor(0, 0, 10, 10).number, 0)

    def test_normalize_coerces_and_drops_invalid(self):
        self.assertEqual(normalize_monitors([
            {"x": 0, "y": 0, "width": 1920, "height": 1080},
            {"left": 1920, "top": 0, "width": 1280, "height": 720},
            (0, 1080, 1280, 720),
            {"x": 0, "y": 0, "width": 0, "height": 100}, None, "junk",
        ]), [
            Monitor(0, 0, 1920, 1080, primary=True),
            Monitor(1920, 0, 1280, 720),
            Monitor(0, 1080, 1280, 720),
        ])

    def test_virtual_screen_includes_negative_origin(self):
        self.assertEqual(
            virtual_screen_rect([MAIN, LEFT]), (-2560, -200, 4480, 1440))
        self.assertIsNone(virtual_screen_rect([]))

    def test_home_is_where_most_of_it_is(self):
        both = [MAIN, LEFT]
        self.assertEqual(home_of((-30, 0, 70, 50), both), 0)
        self.assertEqual(home_of((-70, 0, 30, 50), both), 1)
        self.assertIsNone(home_of((5000, 0, 5100, 50), both))
        self.assertIsNone(home_of((0, 0, 10, 10), []))


class ListTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows 以外でのみ検証")
    def test_other_systems_have_none(self):
        self.assertEqual(list_monitors(), [])

    def test_sorted_by_number_and_failure_is_empty(self):
        pixels = patch.object(monitors._dpi, "physical_pixels", nullcontext)
        pixels.start()
        self.addCleanup(pixels.stop)
        with patch.object(monitors.sys, "platform", "win32"), \
             patch.object(monitors, "_list_monitors_windows",
                          return_value=[LEFT, MAIN]):
            self.assertEqual(list_monitors(), [MAIN, LEFT])
        with patch.object(monitors.sys, "platform", "win32"), \
             patch.object(monitors, "_list_monitors_windows",
                          side_effect=OSError("読めません")), \
             self.assertLogs("areamarker.monitors", "WARNING"):
            self.assertEqual(list_monitors(), [])


if __name__ == "__main__":
    unittest.main()
