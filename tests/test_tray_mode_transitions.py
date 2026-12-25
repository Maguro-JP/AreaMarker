"""トレイで種類を切り替えるときの、始める順番と失敗の扱いの試験。"""
import threading
import unittest
from unittest.mock import patch

from areamarker import cli
from areamarker.livewall import LiveResult

STATIC = {"photoframe": {"enabled": False}}
PHOTO = {"photoframe": {"enabled": True}}


class Session:
    """LiveWallpaper の代わり。stop_event が立つまで動く。"""

    form, failure, frame_count = "classic", None, 0

    def __init__(self, stop_event, result=LiveResult(True, "ok"), release=None):
        self._until = release or stop_event
        self._result = result
        self.pumping, self.done = threading.Event(), threading.Event()

    def start(self):
        return self._result

    def pump_messages(self):
        self.pumping.set()
        self._until.wait(3)
        self.done.set()

    def update_groups(self, groups):
        pass


class TrayModeTransitions(unittest.TestCase):
    def controller(self, configs, make):
        self.sessions = []

        def session(cfg, _path, stop_event, _on_problem):
            made = make(cfg, stop_event)
            self.sessions.append((cfg, made))
            return made

        for patcher in (
            patch.object(cli, "load_config", side_effect=configs),
            patch("areamarker.settings.open_settings"),
            patch.object(cli, "_desktop_observer", return_value=dict),
            patch.object(cli, "_follow_desktop"),
            patch.object(cli, "_desktop_session", session),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        controller = cli._TrayController(notify=lambda message: None)
        self.addCleanup(controller.quit)
        return controller

    def test_static_switches_to_photo_and_toggle_stops_it(self):
        def make(_cfg, stop_event):
            # 次の表示は、前の表示が片付いてから作る。
            self.assertTrue(all(s.done.is_set() for _, s in self.sessions))
            return Session(stop_event)

        controller = self.controller([STATIC, PHOTO], make)
        controller.toggle_watch()
        self.assertTrue(self.sessions[0][1].pumping.wait(1))
        controller.open_settings()
        self.assertEqual([cfg for cfg, _ in self.sessions], [STATIC, PHOTO])
        self.assertTrue(self.sessions[1][1].pumping.wait(1))
        self.assertTrue(controller.watching)
        controller.toggle_watch()
        self.assertFalse(controller.watching)

    def test_busy_worker_blocks_the_switch(self):
        release = threading.Event()
        controller = self.controller(
            [STATIC, PHOTO], lambda _cfg, stop: Session(stop, release=release))
        controller.toggle_watch()
        self.addCleanup(release.set)
        with self.assertRaisesRegex(RuntimeError, "停止中"):
            controller.open_settings()
        self.assertTrue(controller.watching)
        self.assertEqual(len(self.sessions), 1)

    def test_failed_start_is_not_marked_running(self):
        controller = self.controller(
            [{"background": "movie.mp4"}],
            lambda _cfg, stop: Session(stop, LiveResult(False, "not available")))
        with self.assertRaisesRegex(RuntimeError, "not available"):
            controller.toggle_watch()
        self.assertFalse(controller.watching)


if __name__ == "__main__":
    unittest.main()
