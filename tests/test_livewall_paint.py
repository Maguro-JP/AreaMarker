"""WM_PAINT routing with a simulated Windows update region."""
import unittest
from types import SimpleNamespace
from unittest import mock

from areamarker import livewall


class LiveWallpaperPaintTest(unittest.TestCase):
    def test_window_paint_clears_region_without_changing_renderer(self):
        for backend in ("frames", "mpv", "effect"):
            with self.subTest(backend=backend):
                user = mock.Mock()
                owner = SimpleNamespace(backend=backend, _effect_user32=user,
                                        _paint=mock.Mock(), _paint_effect=mock.Mock())
                with mock.patch.object(livewall, "_user32", return_value=user):
                    self.assertEqual(livewall.LiveWallpaper._window_proc(
                        owner, 123, livewall._WM_PAINT, 0, 0), 0)
                user.ValidateRect.assert_called_once_with(123, None)
                if backend == "effect":
                    owner._paint_effect.assert_called_once_with(repaint=True)
                    owner._paint.assert_not_called()
                else:
                    owner._paint.assert_called_once_with()
                    owner._paint_effect.assert_not_called()

    def test_overlay_validates_paint_without_redrawing(self):
        user = mock.Mock()
        with mock.patch.object(livewall, "_user32", return_value=user):
            self.assertEqual(livewall.LiveWallpaper._overlay_window_proc(
                object(), 456, livewall._WM_PAINT, 0, 0), 0)
        self.assertEqual(user.mock_calls, [mock.call.ValidateRect(456, None)])

    def test_frame_timer_keeps_drawing_without_validation(self):
        user = mock.Mock()
        owner = SimpleNamespace(backend="frames", _paint=mock.Mock())
        with mock.patch.object(livewall, "_user32", return_value=user):
            livewall.LiveWallpaper._window_proc(
                owner, 123, livewall._WM_TIMER, livewall._TIMER_FRAME, 0)
        owner._paint.assert_called_once_with()
        user.ValidateRect.assert_not_called()
