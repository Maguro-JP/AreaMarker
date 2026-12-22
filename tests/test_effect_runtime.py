"""泡・ゼリーを動かす側（トレイのスレッドと、窓の置き方・付け直し）の試験。"""
import ctypes
import logging
import threading
import time as real_time
import unittest
from unittest.mock import Mock, patch

from areamarker import animated_effects, cli, d2d, livewall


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


PROGMAN, DEFVIEW, WORKER = 10, 11, 12
RAISED = livewall.DesktopPlace("raised", PROGMAN, DEFVIEW)
CLASSIC = livewall.DesktopPlace("classic", WORKER)


class FakeDesktop:
    """窓の親子と重なり順だけを真似た user32。"""

    def __init__(self):
        self.alive = {PROGMAN, DEFVIEW, WORKER}
        self.parent = {}
        self.above = {}          # 窓 -> すぐ上の窓
        self.size = {}
        self.style = {}
        self.log = []
        self.waits = 0
        self._next = 100

    def __getattr__(self, name):
        def call(*args):
            self.log.append((name, args))
            return 1
        return call

    def names(self):
        return [name for name, _args in self.log]

    def make_window(self):
        self._next += 1
        self.alive.add(self._next)
        self.style[self._next] = livewall._WS_POPUP
        return self._next

    def IsWindow(self, hwnd):
        return hwnd in self.alive

    def GetParent(self, hwnd):
        return self.parent.get(hwnd)

    def SetParent(self, hwnd, parent):
        self.log.append(("SetParent", (hwnd, parent)))
        self.parent[hwnd] = parent

    def GetWindowLongW(self, hwnd, _index):
        return self.style[hwnd]

    def SetWindowLongW(self, hwnd, _index, value):
        self.log.append(("SetWindowLongW", (hwnd, value)))
        self.style[hwnd] = value

    def SetWindowPos(self, hwnd, after, x, y, width, height, flags):
        self.log.append(("SetWindowPos", (hwnd, after, x, y, width, height)))
        self.above[hwnd] = after
        if not flags & livewall._SWP_NOSIZE:
            self.size[hwnd] = (width, height)

    def GetWindow(self, hwnd, _which):
        return self.above.get(hwnd)

    def GetClientRect(self, hwnd, rect):
        rect._obj.right, rect._obj.bottom = self.size[hwnd]

    def DestroyWindow(self, hwnd):
        self.log.append(("DestroyWindow", (hwnd,)))
        self.alive.discard(hwnd)

    def MsgWaitForMultipleObjectsEx(self, *_args):
        self.waits += 1


class FakeSurface:
    """窓 1 つを覆う面の代わり。broken が例外なら、描き終わりで投げる。"""

    broken = None
    made = []

    def __init__(self, hwnd, width, height):
        self.hwnd, self.size, self.closed = hwnd, (width, height), False
        FakeSurface.made.append(self)

    def begin(self):
        pass

    def end(self):
        if isinstance(FakeSurface.broken, Exception):
            raise FakeSurface.broken
        return not FakeSurface.broken

    def close(self):
        self.closed = True


class EffectSessionTest(unittest.TestCase):
    """窓とデスクトップの関係。描く中身は test_animated_effects で見る。"""

    def setUp(self):
        FakeSurface.broken, FakeSurface.made = None, []
        self.desktop = FakeDesktop()
        self.place = RAISED
        self.screens = [(0, 0, 640, 360)]
        self.now = 0.0
        self.hidden = False
        self.steps = []          # コマごとに 1 つずつ呼ぶ

        def make(session):
            session.hwnd = self.desktop.make_window()
            return livewall.LiveResult(True, "")

        def flush():
            self.now += 1 / 60
            return True

        for target, name, value in (
            (livewall, "_is_windows", lambda: True),
            (livewall, "_user32", lambda: self.desktop),
            (livewall, "find_desktop", lambda: self.place),
            (livewall, "_dwm_flush", flush),
            (livewall, "_screen_is_hidden", lambda: self.hidden),
            (livewall, "_dispatch_messages", self.next_step),
            (livewall, "_unregister_owned_class", lambda *_: None),
            (livewall.LiveWallpaper, "_create_window", make),
            (d2d, "Surface", FakeSurface),
            (animated_effects.EffectScene, "draw", lambda *_: None),
            (livewall.time, "perf_counter", lambda: self.now),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.session = livewall.LiveWallpaper(
            None, config={"animated_effect": "bubble"},
            monitor_lister=lambda: self.screens)
        self.addCleanup(self.session.stop)

    def next_step(self, _user32):
        """1 周ごとに時計を少し進め、試験の次の 1 手を行う。"""
        self.now += 0.001
        if self.desktop.waits:
            self.now += 0.2 * self.desktop.waits
            self.desktop.waits = 0
        if self.now > 60:
            self.session._stop_event.set()
        elif self.steps and self.steps[0]():
            self.steps.pop(0)

    def play(self, *steps):
        """start() してから、全ての手が真を返すまで回す。"""
        result = self.session.start()
        self.assertTrue(result.ok, result.message)
        self.steps = [*steps, lambda: self.session._stop_event.set() or True]
        self.session.pump_messages()
        self.assertEqual(self.steps, [], "時間内に終わらなかった手がある")

    def frames(self, count):
        """count コマ描けたら真になる手。"""
        goal = []

        def step():
            goal or goal.append(self.session.frame_count + count)
            return self.session.frame_count >= goal[0]
        return step

    def do(self, action):
        return lambda: (action(), True)[1]

    def after(self, seconds):
        goal = []

        def step():
            goal or goal.append(self.now + seconds)
            return self.now >= goal[0]
        return step

    # -- 開始と置き方 --

    def test_start_reports_success_only_after_the_first_frame(self):
        result = self.session.start()
        self.assertTrue(result.ok)
        self.assertEqual(self.session.frame_count, 1)
        self.assertEqual(self.session.form, "raised")

    def test_start_fails_with_the_reason_and_leaves_nothing_behind(self):
        FakeSurface.broken = d2d.D2DError("窓へ描けません", -1)
        result = self.session.start()
        self.assertFalse(result.ok)
        self.assertIn("窓へ描けません", result.message)
        self.assertEqual(self.desktop.alive, {PROGMAN, DEFVIEW, WORKER})
        self.assertTrue(all(surface.closed for surface in FakeSurface.made))

    def test_start_without_a_desktop(self):
        self.place = None
        self.assertFalse(self.session.start().ok)

    def test_raised_window_is_an_opaque_child_right_under_the_icons(self):
        self.session.start()
        hwnd = self.session.hwnd
        log = [(name, args) for name, args in self.desktop.log if args[0] == hwnd]
        names = [name for name, _args in log]
        # 子の窓としての形と不透明度は、親を替えるより先に決める。
        self.assertLess(names.index("SetWindowLongW"), names.index("SetParent"))
        self.assertLess(names.index("SetLayeredWindowAttributes"), names.index("SetParent"))
        self.assertIn(("SetLayeredWindowAttributes", (hwnd, 0, 255, 2)), log)
        self.assertTrue(self.desktop.style[hwnd] & livewall._WS_CHILD)
        self.assertFalse(self.desktop.style[hwnd] & livewall._WS_POPUP)
        self.assertEqual(self.desktop.parent[hwnd], PROGMAN)
        self.assertEqual(self.desktop.above[hwnd], DEFVIEW)
        self.assertEqual(self.desktop.size[hwnd], (640, 360))

    def test_classic_window_is_a_plain_child(self):
        self.place = CLASSIC
        self.session.start()
        self.assertNotIn("SetLayeredWindowAttributes", self.desktop.names())
        self.assertEqual(self.desktop.parent[self.session.hwnd], WORKER)

    def test_wallpaper_is_repainted_after_the_end(self):
        for place in (CLASSIC, RAISED):
            with self.subTest(form=place.form):
                self.setUp()
                self.place = place
                self.play(self.frames(2))
                self.assertIn(
                    ("RedrawWindow", (place.parent, None, None, livewall._RDW_ALL)),
                    self.desktop.log)
                self.assertEqual(self.desktop.alive, {PROGMAN, DEFVIEW, WORKER})

    # -- 動いている間 --

    def test_motion_follows_real_time(self):
        times = []

        def note():
            times.append((self.now, self.session._scene.sims[0].time))
            return True
        self.play(self.frames(5), note, self.frames(120), note)
        (start, first), (end, last) = times
        self.assertAlmostEqual(last - first, end - start, delta=0.05)
        self.assertGreater(120 / (end - start), 55)

    def test_window_is_rebuilt_after_explorer_restarts(self):
        seen = {}

        def crash():
            seen.update(old=self.session.hwnd, sim=self.session._scene.sims[0])
            self.desktop.alive.clear()
            self.place = None

        def back():
            self.assertIsNone(self.session.failure)
            self.desktop.alive.update({PROGMAN + 10, DEFVIEW + 10})
            self.place = livewall.DesktopPlace("raised", PROGMAN + 10, DEFVIEW + 10)

        def check():
            self.assertNotEqual(self.session.hwnd, seen["old"])
            self.assertEqual(self.desktop.parent[self.session.hwnd], PROGMAN + 10)
            self.assertIs(self.session._scene.sims[0], seen["sim"])
        # 戻るまで長くかかっても、失敗とは見なさない。
        self.play(self.frames(3), self.do(crash), self.after(20), self.do(back),
                  self.frames(10), self.do(check))
        self.assertIsNone(self.session.failure)
        self.assertEqual(sum(not surface.closed for surface in FakeSurface.made), 0)

    def test_order_is_repaired(self):
        def sink():
            self.desktop.above[self.session.hwnd] = 999
        self.play(self.frames(3), self.do(sink), self.after(1.5), self.do(
            lambda: self.assertEqual(self.desktop.above[self.session.hwnd], DEFVIEW)))

    def test_new_screen_size_is_followed(self):
        def change():
            self.screens = [(0, 0, 800, 600), (800, 0, 640, 360)]

        def check():
            self.assertEqual(self.desktop.size[self.session.hwnd], (1440, 600))
            self.assertEqual(FakeSurface.made[-1].size, (1440, 600))
            self.assertEqual(sum(not s.closed for s in FakeSurface.made), 1)
        self.play(self.frames(3), self.do(change), self.after(1.5),
                  self.frames(3), self.do(check))

    def test_short_trouble_is_waited_out(self):
        def fail():
            FakeSurface.broken = d2d.D2DError("GPU の都合", -1)

        def heal():
            FakeSurface.broken = None
        self.play(self.frames(3), self.do(fail), self.after(3), self.do(heal), self.frames(10))
        self.assertIsNone(self.session.failure)

    def test_lasting_trouble_ends_with_a_reason(self):
        for broken in (d2d.D2DError("窓へ描けません", -1), True):
            with self.subTest(broken=broken):
                self.setUp()
                self.assertTrue(self.session.start().ok)
                FakeSurface.broken = broken
                self.session.pump_messages()
                self.assertIn("描画できません", self.session.failure)
                self.assertLess(self.now, 10)
                self.assertIsNone(self.session.hwnd)
                self.assertTrue(self.session._stop_event.is_set())

    def test_run_returns_the_failure(self):
        def fail():
            FakeSurface.broken = d2d.D2DError("窓へ描けません", -1)
        self.steps = [self.frames(3), self.do(fail)]
        result = self.session.run()
        self.assertFalse(result.ok)
        self.assertEqual(result.message, self.session.failure)

    def test_rests_only_while_nobody_can_see_it(self):
        counts = []

        def note():
            counts.append((self.session.frame_count, self.session._scene.sims[0].time))
        self.play(
            self.frames(3), self.do(lambda: setattr(self, "hidden", True)), self.after(1.5),
            self.do(note), self.after(10), self.do(note),
            self.do(lambda: setattr(self, "hidden", False)), self.after(1.5),
            self.frames(3), self.do(note))
        self.assertEqual(counts[0], counts[1])
        self.assertLess(counts[2][1] - counts[1][1], 2)   # 休んだ時間は飛ばす
        self.assertGreater(counts[2][0], counts[1][0])

    # -- ほかのスレッドとのやり取り --

    def test_stop_from_another_thread_leaves_the_cleanup_to_the_owner(self):
        destroyed = []

        def stop_elsewhere():
            before = self.desktop.names().count("DestroyWindow")
            thread = threading.Thread(target=self.session.stop)
            thread.start()
            thread.join()
            destroyed.append(self.desktop.names().count("DestroyWindow") - before)
        self.assertTrue(self.session.start().ok)
        self.steps = [self.frames(3), self.do(stop_elsewhere)]
        self.session.pump_messages()
        self.assertEqual(destroyed, [0])
        self.assertIsNone(self.session.hwnd)
        self.session.stop()          # 2 度目は何もしない

    def test_areas_are_replaced_without_restarting_the_motion(self):
        sims = []

        def change():
            self.assertEqual(self.session._scene._tiles["areas"], ())
            sims.append(self.session._scene.sims[0])
            thread = threading.Thread(target=self.session.update_groups, args=([
                {"name": "A", "items": ["x"], "rect": (10, 20, 210, 220)}],))
            thread.start()
            thread.join()

        def arrived():
            real_time.sleep(0.001)   # 別スレッドの描き終わりを待つ
            tiles = self.session._scene._tiles["areas"]
            return [(t.left, t.top) for t in tiles] == [(10, 20)]
        self.play(self.frames(3), self.do(change), arrived, self.do(
            lambda: self.assertIs(self.session._scene.sims[0], sims[0])))


class ErrorNumberTest(unittest.TestCase):
    def test_user32_keeps_the_real_error_number(self):
        livewall._user32.cache_clear()
        self.addCleanup(livewall._user32.cache_clear)
        with patch.object(ctypes, "WinDLL", create=True) as load:
            livewall._user32()
        load.assert_called_once_with("user32", use_last_error=True)


if __name__ == "__main__":
    unittest.main()
