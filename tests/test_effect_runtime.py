"""デスクトップの表示を動かす側（トレイのスレッドと、窓の置き方・付け直し）の試験。"""
import contextlib
import ctypes
import logging
import threading
import time as real_time
import unittest
from ctypes import wintypes
from unittest.mock import Mock, patch

from PIL import Image

from areamarker import animated_effects, cli, d2d, livewall, wallpaper
from areamarker.monitors import Monitor


class EffectRuntimeTest(unittest.TestCase):
    def test_tray_creates_pumps_and_stops_on_one_worker(self):
        calls = []
        entered = threading.Event()

        def factory(cfg, path, stop, notify):
            calls.append(("create", threading.get_ident()))
            session = Mock(failure=None)
            def start():
                calls.append(("start", threading.get_ident()))
                return livewall.LiveResult(True, "started")
            def pump():
                calls.append(("pump", threading.get_ident()))
                entered.set()
                stop.wait(2)
            session.start = start
            session.pump_messages = pump
            return session

        with patch.object(cli, "load_config", return_value={"animated_effect": "jelly"}), \
             patch.object(cli, "_desktop_session", side_effect=factory), \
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
        self.assertEqual([name for name, _ in calls], ["create", "start", "pump"])
        self.assertEqual(len({tid for _, tid in calls}), 1)
        self.assertNotEqual(calls[0][1], threading.get_ident())


PROGMAN, DEFVIEW, WORKER = 10, 11, 12
RAISED = livewall.DesktopPlace("raised", PROGMAN, DEFVIEW)
CLASSIC = livewall.DesktopPlace("classic", WORKER)


AREA = [{"name": "A", "items": ["x"], "rect": (10, 20, 210, 220)}]


class FakeDesktop:
    """窓の親子と重なり順だけを真似た user32。"""

    def __init__(self):
        self.alive = {PROGMAN, DEFVIEW, WORKER}
        self.parent = {}
        self.above = {}          # 窓 -> すぐ上の窓
        self.origin = {}         # 親の窓 -> クライアント領域の左上（画面の座標）
        self.place = {}          # 子の窓 -> 親の中での左上
        self.size = {}
        self.style = {}
        self.log = []
        self.waited = 0.0        # 待ちに入った時間（秒）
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
        if not flags & livewall._SWP_NOMOVE:
            self.place[hwnd] = (x, y)

    def GetWindow(self, hwnd, _which):
        return self.above.get(hwnd)

    def MapWindowPoints(self, source, target, point, _count):
        assert source is None, "画面の座標からの変換だけを真似ている"
        left, top = self.origin.get(target, (0, 0))
        point._obj.x -= left
        point._obj.y -= top
        return 1

    def rect_on_screen(self, hwnd):
        """子の窓が画面のどこにあるか（左, 上, 右, 下）。親と一緒に動く。"""
        left, top = self.origin.get(self.parent[hwnd], (0, 0))
        x, y = self.place[hwnd]
        width, height = self.size[hwnd]
        return left + x, top + y, left + x + width, top + y + height

    def GetWindowRect(self, hwnd, rect):
        box = rect._obj
        box.left, box.top, box.right, box.bottom = self.rect_on_screen(hwnd)
        return 1

    def DestroyWindow(self, hwnd):
        self.log.append(("DestroyWindow", (hwnd,)))
        self.alive.discard(hwnd)

    def MsgWaitForMultipleObjectsEx(self, _count, _handles, milliseconds, *_flags):
        self.waited += milliseconds / 1000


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
        self.limit = 60.0        # 試験の時計での上限
        self.hidden = False
        self.steps = []          # コマごとに 1 つずつ呼ぶ

        def make(session):
            session.hwnd = self.desktop.make_window()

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
            (livewall, "_region", lambda rects: rects),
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
            AREA, config={"animated_effect": "bubble"},
            monitor_lister=lambda: self.screens)
        self.addCleanup(self.wait_for_painters)
        self.addCleanup(self.session.stop)

    @staticmethod
    def wait_for_painters():
        """差し替えた関数を戻す前に、描いている途中のスレッドを終わらせる。"""
        for thread in threading.enumerate():
            if thread.name.startswith("areamarker-"):
                thread.join(5)

    def next_step(self, _user32):
        """1 周ごとに時計を少し進め、試験の次の 1 手を行う。"""
        self.now += 0.001
        self.now += self.desktop.waited
        self.desktop.waited = 0.0
        if self.now > self.limit:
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

    def until(self, done):
        """別スレッドの仕事が届いて、done() が真になるのを待つ手。

        試験の時計は 1 周で最大 1 秒進み、実際の時間より先に上限へ着く。
        遅い PC で落ちないよう、待つ長さは実際の時間で 10 秒までにする。
        """
        started = []

        def step():
            started or started.append(real_time.monotonic())
            if real_time.monotonic() - started[0] < 10:
                self.limit = self.now + 60
            real_time.sleep(0.001)
            return done()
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

    def test_window_covers_a_screen_left_of_and_above_the_main_one(self):
        # Progman の左上は仮想画面の左上に、WorkerW は主画面の左上にある場合。
        for place, origin in ((RAISED, (-800, -120)), (CLASSIC, (0, 0))):
            with self.subTest(form=place.form):
                self.doCleanups()
                self.setUp()
                self.place = place
                self.desktop.origin[place.parent] = origin
                self.screens = [(-800, -120, 800, 600), (0, 0, 640, 360)]
                self.assertTrue(self.session.start().ok)
                self.assertEqual(
                    self.desktop.rect_on_screen(self.session.hwnd), (-800, -120, 640, 480))

    def test_real_pixels_are_used_from_the_start_to_the_end(self):
        """窓を置く間も描き続ける間も、拡大率に左右されない座標で扱う。"""
        inside, seen = [], []

        @contextlib.contextmanager
        def physical_pixels():
            inside.append(True)
            try:
                yield
            finally:
                inside.pop()

        def find():
            seen.append(("find", bool(inside)))
            return self.place

        def draw(*_args):
            seen.append(("draw", bool(inside)))
        with patch.object(livewall._dpi, "physical_pixels", physical_pixels), \
                patch.object(livewall, "find_desktop", find), \
                patch.object(animated_effects.EffectScene, "draw", draw):
            self.assertTrue(self.session.start().ok)
            self.assertEqual(seen, [("find", True), ("draw", True)])
            del seen[:]
            self.steps = [self.frames(3),
                          lambda: self.session._stop_event.set() or True]
            self.session.pump_messages()
            self.assertGreaterEqual(len(seen), 3)
            self.assertEqual(set(seen), {("draw", True)})
        self.assertEqual(inside, [])

    def test_wallpaper_is_repainted_after_the_end(self):
        for place in (CLASSIC, RAISED):
            with self.subTest(form=place.form):
                self.doCleanups()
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
            times.append((self.now, self.session._scene.sims["bubble"].time))
            return True
        self.play(self.frames(5), note, self.frames(120), note)
        (start, first), (end, last) = times
        self.assertAlmostEqual(last - first, end - start, delta=0.05)
        self.assertGreater(120 / (end - start), 55)

    def test_window_is_rebuilt_after_explorer_restarts(self):
        seen = {}

        def crash():
            seen.update(old=self.session.hwnd, sim=self.session._scene.sims["bubble"])
            self.desktop.alive.clear()
            self.place = None

        def back():
            self.assertIsNone(self.session.failure)
            self.desktop.alive.update({PROGMAN + 10, DEFVIEW + 10})
            self.place = livewall.DesktopPlace("raised", PROGMAN + 10, DEFVIEW + 10)

        def check():
            self.assertNotEqual(self.session.hwnd, seen["old"])
            self.assertEqual(self.desktop.parent[self.session.hwnd], PROGMAN + 10)
            self.assertIs(self.session._scene.sims["bubble"], seen["sim"])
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

    def test_window_returns_when_explorer_moves_the_parent_late(self):
        """モニターの知らせのあとで親が動いても、窓は仮想画面を覆い直す。"""
        for place in (RAISED, CLASSIC):
            with self.subTest(form=place.form):
                self.doCleanups()
                self.setUp()
                self.place = place

                def plug_in():
                    self.screens = [(-400, 0, 400, 360), (0, 0, 640, 360)]

                def move_parent():
                    self.desktop.origin[place.parent] = (-400, 0)

                def covers():
                    self.assertEqual(
                        self.desktop.rect_on_screen(self.session.hwnd), (-400, 0, 640, 360))
                self.play(self.frames(3), self.do(plug_in), self.after(1.5), self.do(covers),
                          self.do(move_parent), self.after(1.5), self.do(covers))

    def test_window_in_the_right_place_is_left_alone(self):
        moves = []

        def note():
            moves.append(self.desktop.names().count("SetWindowPos"))
        self.play(self.frames(3), self.do(note), self.after(3.5), self.do(note))
        self.assertEqual(moves[0], moves[1])

    def test_windows_messages_bring_the_next_check_forward(self):
        """1 秒ごとの見張りを待たずに、画面の変化と窓の消失に追い付く。"""
        def resize():
            self.screens = [(0, 0, 800, 600)]
            self.session._window_proc(
                self.session.hwnd, livewall._WM_DISPLAYCHANGE, 0, 0)

        def resized():
            self.assertEqual(self.desktop.size[self.session.hwnd], (800, 600))

        def destroy():
            hwnd = self.session.hwnd
            self.desktop.DestroyWindow(hwnd)
            self.session._window_proc(hwnd, livewall._WM_DESTROY, 0, 0)

        def rebuilt():
            self.assertIn(self.session.hwnd, self.desktop.alive)

        def checked():
            """見張りが済んだ直後。次の見張りまで 1 秒近くある。"""
            return self.session._check_at - self.now > 0.9
        self.play(self.frames(3), checked, self.do(resize), self.after(0.1), self.do(resized),
                  checked, self.do(destroy), self.after(0.1), self.do(rebuilt))

    def test_paint_request_is_answered_even_while_resting(self):
        counts = []

        def note():
            counts.append(self.session.frame_count)

        def ask():
            hwnd = self.session.hwnd
            self.assertEqual(
                self.session._window_proc(hwnd, livewall._WM_PAINT, 0, 0), 0)
            # 済んだと答えないと、Windows は同じ頼みを送り続ける。
            self.assertIn(("ValidateRect", (hwnd, None)), self.desktop.log)
        self.play(
            self.do(lambda: setattr(self, "hidden", True)), self.after(1.5),
            self.do(note), self.do(ask), self.after(3), self.do(note))
        self.assertEqual(counts[1] - counts[0], 1)

    def test_layers_made_for_an_old_layout_are_thrown_away(self):
        self.assertTrue(self.session.start().ok)
        scene = self.session._scene
        old = scene.layout
        made = []
        for painter in self.session._painters.values():
            painter.stop()
        self.session._painters = {"areas": Mock(take=lambda: made.pop())}
        scene.relayout(animated_effects.ScreenLayout.from_monitors(
            [(0, 0, 320, 200)], self.session.config))
        with patch.object(scene, "set_tiles") as put:
            made.append((old, ("古い絵",)))
            self.session._take_layers()
            put.assert_not_called()
            made.append((scene.layout, animated_effects.AreaLayer({}, ("今の絵",))))
            self.session._take_layers()
            put.assert_called_with("areas", ("今の絵",))

    def test_time_asleep_is_not_counted_as_trouble(self):
        def fail():
            FakeSurface.broken = d2d.D2DError("GPU の都合", -1)

        def sleep():
            self.now += 20

        def heal():
            FakeSurface.broken = None
        self.play(self.frames(3), self.do(fail), self.after(0.6), self.do(sleep),
                  self.after(0.5), self.do(heal), self.frames(5))
        self.assertIsNone(self.session.failure)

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
                self.doCleanups()
                self.setUp()
                self.assertTrue(self.session.start().ok)
                FakeSurface.broken = broken
                self.session.pump_messages()
                self.assertIn("描画できません", self.session.failure)
                self.assertLess(self.now, 10)
                self.assertIsNone(self.session.hwnd)
                # 利用者が止めた合図とは、見分けられるようにしておく。
                self.assertFalse(self.session._stop_event.is_set())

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
            counts.append((self.session.frame_count, self.session._scene.sims["bubble"].time))
        self.play(
            self.frames(3), self.do(lambda: setattr(self, "hidden", True)), self.after(1.5),
            self.do(note), self.after(10), self.do(note),
            self.do(lambda: setattr(self, "hidden", False)), self.after(1.5),
            self.frames(3), self.do(note))
        self.assertEqual(counts[0], counts[1])
        self.assertLess(counts[2][1] - counts[1][1], 2)   # 休んだ時間は飛ばす
        self.assertGreater(counts[2][0], counts[1][0])

    # -- 描く時 --

    def test_still_areas_are_not_redrawn(self):
        self.session.config = {}
        self.session.groups = AREA
        counts = []

        def note():
            counts.append(self.session.frame_count)
        self.play(self.after(2), self.do(note), self.after(10), self.do(note))
        self.assertEqual(counts[0], counts[1])

    def test_fade_after_a_long_rest_is_drawn_from_the_beginning(self):
        self.session.config = {"animation_frames": 12}
        fades = []
        draw = animated_effects.EffectScene.draw

        def note(scene, surface):
            fades.append(scene._fade)
            draw(scene, surface)

        def change():
            fades.clear()
            self.session.update_groups([dict(AREA[0], rect=(300, 20, 500, 220))])

        def faded():
            return bool(fades) and fades[-1] == 1
        with patch.object(animated_effects.EffectScene, "draw", note):
            self.play(self.after(5), self.do(change), self.until(faded))
        self.assertEqual(fades[0], 0)
        self.assertAlmostEqual(len(fades), 0.4 * 60, delta=5)
        self.assertLess(max(b - a for a, b in zip(fades, fades[1:])), 0.1)

    def test_video_is_drawn_at_its_own_rate(self):
        self.session.config = {"background": "a.mp4"}
        made = self.fake_videos()
        counts = []

        def note():
            counts.append(self.session.frame_count)
        self.play(self.after(1), self.do(note), self.after(10), self.do(note))
        self.assertAlmostEqual((counts[1] - counts[0]) / 10, 10, delta=1.5)
        self.assertEqual([stream.stopped for stream in made], [True])

    def fake_videos(self):
        """10 コマ/秒の動画の代わりを作るようにし、作った物の一覧を返す。"""
        made = []

        def make(path, box, fps, on_error):
            stream = Mock(path=path, box=box, due=None, failed=False,
                          stopped=False, on_error=on_error)

            def frame(now):
                if stream.due is not None and now < stream.due:
                    return None
                stream.due = now + 0.1
                return object()
            stream.frame = frame
            stream.stop = lambda: setattr(stream, "stopped", True)
            made.append(stream)
            return stream
        patcher = patch.object(livewall, "VideoStream", make)
        patcher.start()
        self.addCleanup(patcher.stop)
        return made

    # -- モニターごとの内容 --

    def two_monitors(self, one, two):
        self.screens = [Monitor(0, 0, 640, 360, id="one", primary=True),
                        Monitor(640, 0, 800, 600, id="two")]
        self.session.config = {"monitors": {"one": one, "two": two}}

    def test_one_video_on_two_monitors_is_decoded_once(self):
        video = {"mode": "video", "background": "a.mp4"}
        self.two_monitors(video, video)
        made = self.fake_videos()

        def unplug():
            self.screens = self.screens[:1]
        self.play(self.frames(3), self.do(
            lambda: self.assertEqual([s.box for s in made], [(800, 600)])),
            self.do(unplug), self.after(1.5), self.do(
            lambda: self.assertEqual([(s.box, s.stopped) for s in made],
                                     [((800, 600), True), ((640, 360), False)])))

    def test_two_videos_and_one_failure(self):
        """片方の動画だけが駄目でも、もう片方は動き、理由は 1 度だけ伝わる。"""
        self.two_monitors({"mode": "video", "background": "a.mp4"},
                          {"mode": "video", "background": "b.mp4"})
        made, told = self.fake_videos(), []
        self.session._on_problem = told.append

        def fail():
            bad = next(s for s in made if s.path == "a.mp4")
            bad.failed, bad.frame = True, lambda now: None
            for _ in range(2):
                bad.on_error("ffmpeg が見つかりません")

        def check():
            self.assertEqual(set(self.session._scene._live), {("video", "b.mp4")})
            self.assertEqual(told, ["ffmpeg が見つかりません"])
        self.play(self.frames(3), self.do(fail), self.frames(20), self.do(check))

    def test_untouched_monitor_is_cut_out_of_the_window(self):
        self.two_monitors({"mode": "areas"}, {"mode": "off"})

        def shapes():
            return [args[1] for name, args in self.desktop.log
                    if name == "SetWindowRgn"]

        def unplug():
            self.screens = self.screens[:1]
        self.play(self.after(1.5), self.do(
            lambda: self.assertEqual(shapes(), [[(0, 0, 640, 360)]])),
            self.do(unplug), self.after(1.5), self.do(
            lambda: self.assertEqual(shapes()[-1], None)))

    def test_new_or_resized_monitor_never_turns_black(self):
        """背景が届くまで、増えたモニターは窓に穴をあけ、大きさの変わった
        モニターは前の絵のまま見せる。"""
        self.session.config = {}
        first = Monitor(0, 0, 640, 360, id="one", primary=True)
        self.screens = [first]
        gate = threading.Event()
        gate.set()
        paint = wallpaper.paint_wallpaper

        def slow(*args):
            gate.wait(5)
            return paint(*args)

        def shapes():
            return [args[1] for name, args in self.desktop.log
                    if name == "SetWindowRgn"]

        def change(*monitors):
            gate.clear()
            self.screens = list(monitors)

        def visible(expected):
            scene = self.session._scene
            self.assertEqual([scene.ready(i) for i in range(len(self.screens))],
                             expected)

        def arrived():
            return shapes()[-1] is None
        big = Monitor(0, 0, 800, 600, id="one", primary=True)
        second = Monitor(800, 0, 640, 360, id="two")
        with patch.object(wallpaper, "paint_wallpaper", slow):
            self.addCleanup(gate.set)
            self.play(
                self.after(0.5),
                self.do(lambda: change(big)), self.after(1.5),
                self.do(lambda: visible([True])),
                self.do(lambda: self.assertEqual(shapes(), [])),
                self.do(lambda: change(big, second)), self.after(1.5),
                self.do(lambda: visible([True, False])),
                self.do(lambda: self.assertEqual(shapes(), [[(0, 0, 800, 600)]])),
                self.do(gate.set), self.until(arrived), self.do(lambda: visible([True, True])))

    # -- 利用者の壁紙 --

    def test_wallpaper_change_is_followed_without_painting_twice(self):
        self.session.config = {}
        colors = [(1, 2, 3)]

        def read(monitors, _output):
            return [wallpaper.Wallpaper(color=colors[-1]) for _ in monitors]
        with patch.object(wallpaper, "read_wallpapers", read):
            self.assertTrue(self.session.start().ok)
            scene = self.session._scene
            self.assertEqual([p.color for p in scene._pictures.values()], [(1, 2, 3)])
            self.assertIsNone(self.session._paint_backgrounds())
            colors.append((4, 5, 6))
            _layout, pictures = self.session._paint_backgrounds()
            self.assertEqual([p.color for p in pictures.values()], [(4, 5, 6)])

    def test_missing_picture_falls_back_to_the_wallpaper(self):
        self.session.config = {"background": "無い.png"}
        told = []
        self.session._on_problem = told.append
        user = wallpaper.Wallpaper(color=(7, 8, 9))
        with patch.object(wallpaper, "read_wallpapers", lambda m, o: [user]):
            self.assertTrue(self.session.start().ok)
        self.assertEqual(
            [p.color for p in self.session._scene._pictures.values()], [(7, 8, 9)])
        self.assertEqual(told, ["背景の画像がありません: 無い.png"])

    def test_photos_reach_the_scene_in_the_size_of_the_monitor(self):
        self.session.config = {"photoframe": {"enabled": True, "images": ["a.png"]}}
        players = []

        def make(section, sizes, transitions, on_error, on_change):
            player = Mock(sizes=sizes)
            player.take.side_effect = [
                {(640, 360): Image.new("RGB", (640, 360), (9, 9, 9))}] + [{}] * 9999
            players.append(player)
            return player
        with patch.object(livewall, "PhotoPlayer", make):
            self.play(self.after(1), self.do(lambda: self.assertEqual(
                set(self.session._scene._live), {("photo", (640, 360))})))
        self.assertEqual([player.sizes for player in players], [{(640, 360)}])
        players[0].stop.assert_called_once_with()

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
        kept = {"name": "B", "items": ["x"], "rect": (300, 20, 400, 120)}
        self.session.groups = [kept]
        seen = []

        def change():
            sim = self.session._scene.sims["bubble"]
            self.assertEqual([body.panel.name for body in sim.bodies], ["B"])
            seen.extend((sim, sim.bodies[0], sim.time))
            thread = threading.Thread(target=self.session.update_groups, args=([
                {"name": "A", "items": ["x"], "rect": (10, 20, 210, 220)}, kept],))
            thread.start()
            thread.join()

        def arrived():
            bodies = self.session._scene.sims["bubble"].bodies
            return [body.panel.name for body in bodies] == ["A", "B"]

        def check():
            sim, body, time = seen
            self.assertIs(self.session._scene.sims["bubble"], sim)
            self.assertIs(sim.bodies[1], body)
            self.assertGreater(sim.time, time)
        self.play(self.frames(3), self.do(change), self.until(arrived), self.do(check))


class CreateWindowTest(unittest.TestCase):
    def test_only_the_raised_desktop_gets_a_layered_window(self):
        """raised の親の下では、重ね合わせの窓でないと画面に出ない。"""
        for place, layered in ((RAISED, True), (CLASSIC, False)):
            with self.subTest(form=place.form):
                user32, windll = Mock(), Mock()
                user32.CreateWindowExW.return_value = 77
                windll.kernel32.GetModuleHandleW.return_value = 1
                session = livewall.LiveWallpaper(
                    config={"animated_effect": "bubble"})
                session._use_place(place)
                with patch.object(livewall, "_user32", lambda: user32), \
                        patch.object(livewall, "_register_owned_class",
                                     lambda *_: ("class", 1)), \
                        patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True), \
                        patch.object(ctypes, "windll", windll, create=True):
                    session._create_window()
                self.assertEqual(session.hwnd, 77)
                ex_style = user32.CreateWindowExW.call_args.args[0]
                self.assertEqual(bool(ex_style & 0x00080000), layered)


class HiddenScreenTest(unittest.TestCase):
    def test_rests_only_when_locked_or_in_exclusive_full_screen(self):
        """全画面の窓（2）や普段の状態（5）では、壁紙が見えている。"""
        def answer(state, result=0):
            def query(out):
                ctypes.cast(out, ctypes.POINTER(wintypes.INT))[0] = state
                return result
            return lambda _name: Mock(SHQueryUserNotificationState=query)
        for state in range(1, 8):
            with self.subTest(state=state), \
                    patch.object(livewall, "_library", answer(state)):
                self.assertEqual(livewall._screen_is_hidden(), state in (1, 3))
        with patch.object(livewall, "_library", answer(1, result=-1)):
            self.assertFalse(livewall._screen_is_hidden())


class ErrorNumberTest(unittest.TestCase):
    def test_user32_keeps_the_real_error_number(self):
        livewall._user32.cache_clear()
        self.addCleanup(livewall._user32.cache_clear)
        with patch.object(ctypes, "WinDLL", create=True) as load:
            livewall._user32()
        load.assert_called_once_with("user32", use_last_error=True)


if __name__ == "__main__":
    unittest.main()
