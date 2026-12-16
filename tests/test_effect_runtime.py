import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from areamarker import cli, livewall


class EffectRuntimeTest(unittest.TestCase):
    def test_tray_creates_pumps_and_stops_on_one_worker(self):
        calls = []
        entered = threading.Event()

        def factory(cfg, path, effect, stop):
            self.assertEqual(effect, "jelly")
            calls.append(("create", threading.get_ident()))
            session = Mock()
            def start():
                calls.append(("start", threading.get_ident()))
                return livewall.LiveResult(True, "started")
            def pump():
                calls.append(("pump", threading.get_ident()))
                entered.set()
                stop.wait(2)
            session.start = start
            session.pump_messages = pump
            session.stop = lambda: calls.append(("stop", threading.get_ident()))
            return session

        with patch.object(cli, "load_config", return_value={"animated_effect": "jelly"}), \
             patch.object(cli, "_effect_session", side_effect=factory), \
             patch.object(cli, "build_wallpaper") as static:
            tray = cli._TrayController()
            try:
                tray.toggle_watch()
                self.assertTrue(entered.wait(1))
                self.assertTrue(tray.watching)
                tray.toggle_watch()
                self.assertFalse(tray.watching)
            finally:
                tray.quit()
            static.assert_not_called()
        self.assertEqual([name for name, _ in calls], ["create", "start", "pump", "stop"])
        self.assertEqual(len({tid for _, tid in calls}), 1)
        self.assertNotEqual(calls[0][1], threading.get_ident())

    def test_photo_video_keep_priority(self):
        for cfg, mode in [
            ({"animated_effect": "bubble", "photoframe": {"enabled": True}, "background": "a.mp4"}, "photo"),
            ({"animated_effect": "bubble", "background": "a.mp4"}, "video"),
            ({}, "static"),
        ]:
            with patch.object(cli, "load_config", return_value=cfg):
                self.assertEqual(cli._TrayController()._mode(), mode)

    def test_draw_caps_surface_and_skips_catchup(self):
        session = livewall.LiveWallpaper(None, config={"animated_effect": "bubble"})
        session.backend = "effect"
        session.workerw, session.hwnd, session._started_at = 1, 2, 100.0
        session._effect_user32 = Mock()
        with patch.object(session, "cover_rect", return_value=(0, 0, 3840, 2160)):
            session._prepare_effect()
        self.assertEqual(session._effect_base.size, (960, 540))
        self.assertEqual(session._effect_display_size, (3840, 2160))
        with patch.object(session._effect, "render", wraps=session._effect.render) as render, \
             patch("PIL.ImageWin.Dib") as dib, \
             patch("areamarker.livewall.time.monotonic", side_effect=[100, 100.01, 101, 101.01]):
            session._draw_effect()
            session._draw_effect()
            session._draw_effect()
            session._draw_effect(repaint=True)
            session._stop_event.set()
            session._draw_effect()
        self.assertEqual([call.args[0] for call in render.call_args_list], [0, 1])
        self.assertEqual(dib.call_count, 2)
        self.assertEqual(dib.return_value.draw.call_count, 3)
        self.assertEqual(session._effect_user32.ReleaseDC.call_count, 3)

    def test_one_widget_refresh_per_tick_not_per_effect_frame(self):
        drawn = []
        def draw(image, _areas):
            drawn.append(image.size)
            image.putpixel((0, 0), (11, 22, 33, 255))
        session = livewall.LiveWallpaper(None, config={"animated_effect": "jelly"}, widget_layer=draw)
        session.backend = "effect"
        session.workerw, session.hwnd, session._started_at = 1, 2, 100.0
        session._effect_user32 = Mock()
        with patch.object(session, "cover_rect", return_value=(0, 0, 1200, 800)):
            session._prepare_effect()
            with patch("PIL.ImageWin.Dib") as dib, \
                 patch("areamarker.livewall.time.monotonic", side_effect=[100, 101]):
                session._draw_effect()
                session._draw_effect()
                self.assertEqual(dib.call_args.args[0].getpixel((0, 0)), (11, 22, 33))
            self.assertEqual(drawn, [(960, 640)])
