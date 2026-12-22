import threading
import unittest
from unittest.mock import Mock, patch

from areamarker import cli


class TrayModeTransitions(unittest.TestCase):
    def setUp(self):
        # The static worker applies once on start; keep that off the disk.
        for name in ("build_wallpaper", "_animated_apply"):
            patcher = patch.object(cli, name)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_static_switches_to_photo_and_toggle_stops_it(self):
        static = {"photoframe": {"enabled": False}}
        photo = {"photoframe": {"enabled": True}}
        static_ready, photo_ready = threading.Event(), threading.Event()
        static_done = threading.Event()

        def watch_loop(stop_event, **_):
            static_ready.set()
            stop_event.wait(3)
            static_done.set()

        def run_photo(cfg, stop_event):
            self.assertTrue(static_done.is_set())
            photo_ready.set()
            stop_event.wait(3)

        with patch.object(cli, "load_config", side_effect=[static, photo]), \
             patch("areamarker.settings.open_settings"), \
             patch("areamarker.watch.watch_loop", watch_loop), \
             patch.object(cli, "_run_photoframe", run_photo):
            controller = cli._TrayController()
            controller.toggle_watch()
            self.addCleanup(controller.quit)
            self.assertTrue(static_ready.wait(1))
            controller.open_settings()
            self.assertTrue(photo_ready.wait(1))
            self.assertIsNone(controller._thread)
            self.assertTrue(controller.watching)
            controller.toggle_watch()
            self.assertFalse(controller.watching)

    def test_busy_static_worker_blocks_switch_without_starting_photo(self):
        static = {"photoframe": {"enabled": False}}
        photo = {"photoframe": {"enabled": True}}
        ready, release = threading.Event(), threading.Event()

        def watch_loop(**_):
            ready.set()
            release.wait(3)

        with patch.object(cli, "load_config", side_effect=[static, photo]), \
             patch("areamarker.settings.open_settings"), \
             patch("areamarker.watch.watch_loop", watch_loop), \
             patch.object(cli, "_run_photoframe") as start_photo:
            controller = cli._TrayController()
            controller.toggle_watch()
            try:
                self.assertTrue(ready.wait(1))
                with self.assertRaisesRegex(RuntimeError, "停止中"):
                    controller.open_settings()
                self.assertIsNotNone(controller._thread)
                start_photo.assert_not_called()
            finally:
                release.set()
                controller.quit()

    def test_failed_video_start_is_not_marked_running(self):
        from areamarker.livewall import LiveResult

        with patch.object(cli, "load_config", return_value={"background": "movie.mp4"}), \
             patch("areamarker.livewall.LiveWallpaper",
                   return_value=Mock(start=Mock(return_value=LiveResult(False, "not available")))) as constructor:
            controller = cli._TrayController()
            with self.assertRaisesRegex(RuntimeError, "not available"):
                controller.toggle_watch()
            self.assertFalse(controller.watching)
            constructor.return_value.stop.assert_called_once_with()
