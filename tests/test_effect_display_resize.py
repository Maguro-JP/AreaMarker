import unittest
from unittest.mock import Mock, patch
from areamarker import livewall

class EffectDisplayResizeTest(unittest.TestCase):
    def setUp(self):
        self.win = Mock()
        self.win.IsWindow.return_value = True
        self.win.GetParent.return_value = 1
        self.win.SetWindowPos.return_value = True
        self.s = livewall.LiveWallpaper(None, config={"animated_effect": "bubble"})
        self.s.backend, self.s.workerw, self.s.hwnd = "effect", 1, 2
        self.s._started_at = 9.5
        with patch.object(self.s, "cover_rect", return_value=(0, 0, 3840, 2160)):
            self.s._prepare_effect()

    def run_watch(self, rect):
        with patch.object(livewall, "_user32", return_value=self.win), \
             patch.object(self.s, "cover_rect", return_value=rect):
            self.s._ensure_attached()

    def test_same_handle_resizes_animator_and_composite_once(self):
        self.s._effect_frame = 19
        rect = (-1200, 0, 3120, 1920)
        self.run_watch(rect)
        self.assertEqual(self.s._effect_display_size, (3120, 1920))
        self.assertEqual(self.s._effect_base.size, (960, 591))
        self.assertEqual(self.s._effect.size, (960, 591))
        self.assertEqual(self.s._effect_frame, -1)
        self.assertEqual(self.s._started_at, 9.5)
        self.win.SetWindowPos.assert_called_once_with(2, None, 0, 0, 3120, 1920, 20)
        self.run_watch(rect)
        self.assertEqual(self.win.SetWindowPos.call_count, 1)

    def test_no_change_or_invalid_bounds_does_not_rebuild_or_resize(self):
        img = self.s._effect_base
        self.run_watch((0, 0, 3840, 2160))
        self.run_watch((0, 0, 0, 0))
        self.assertIs(self.s._effect_base, img)
        self.win.SetWindowPos.assert_not_called()

    def test_transient_window_error_keeps_old_frame_then_retries(self):
        img = self.s._effect_base
        self.win.SetWindowPos.side_effect = [False, True]
        self.run_watch((0, 0, 1366, 768))
        self.assertIs(self.s._effect_base, img)
        self.assertFalse(self.s._stop_event.is_set())
        self.run_watch((0, 0, 1366, 768))
        self.assertEqual(self.s._effect_display_size, (1366, 768))
        self.assertEqual(self.win.SetWindowPos.call_count, 2)

    def test_static_video_backend_does_not_allocate_effect(self):
        self.s.backend = "frames"
        self.run_watch((0, 0, 1366, 768))
        self.assertEqual(self.s._effect_display_size, (3840, 2160))
        self.win.SetWindowPos.assert_not_called()
