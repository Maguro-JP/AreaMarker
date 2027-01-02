"""設定の保存から表示の開始・追従・停止までの流れの試験。

設定の読み書きは本物の load_config と設定画面の保存処理を通す。
ここを差し替えると、保存したキーが読まれない不具合を見落とすため。
Windows の描画（LiveWallpaper）だけを偽物にする。
"""

import contextlib
import functools
import io
import json
import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from areamarker import (
    autostart, cli, config, monitors, positions, settings, tray, watch,
)
from areamarker.livewall import LiveResult
from areamarker.monitors import Monitor


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("時間内に条件を満たしませんでした")
        time.sleep(0.01)


class FakeSession:
    """LiveWallpaper の約束（start / pump / update_groups）だけを持つ偽物。"""

    form = "raised"
    frame_count = 3

    def __init__(self, stop_event, *, start_ok=True, start_delay=0, hold=None):
        self.stop_event = stop_event
        self.start_ok = start_ok
        self.start_delay = start_delay
        self.hold = hold
        self.failure = None
        self.broken = threading.Event()
        self.pumping = threading.Event()
        self.updates = []
        self.calls = []

    def _record(self, name):
        self.calls.append((name, threading.get_ident()))

    def start(self):
        self._record("start")
        time.sleep(self.start_delay)
        return LiveResult(self.start_ok, "ok" if self.start_ok else "描画先がありません")

    def pump_messages(self):
        self._record("pump")
        self.pumping.set()
        while not self.stop_event.is_set() and not self.broken.is_set():
            time.sleep(0.005)
        if self.hold is not None:
            self.hold.wait(5)
        self._record("closed")

    def update_groups(self, groups):
        self.updates.append(groups)


class FlowTestCase(unittest.TestCase):
    session_options = {}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.path = self.dir / "areamarker.json"
        self.desktop = self.dir / "desktop"
        self.desktop.mkdir()
        self.sessions = []
        self.notices = []
        self.box = Mock()
        self.box.askretrycancel.return_value = False

        def make_session(groups, config, *, stop_event, on_problem, **_):
            session = FakeSession(stop_event, **self.session_options)
            session.groups, session.config = groups, config
            session.on_problem = on_problem
            self.sessions.append(session)
            return session

        self.build = Mock(return_value=self.dir / "wall.png")
        # 表示は、どの設定でも Windows の壁紙の設定を変えない。
        self.applied = Mock()
        self.addCleanup(self.applied.assert_not_called)
        for patcher in (
            patch("areamarker.livewall.LiveWallpaper", make_session),
            patch("areamarker.scan.default_desktop_paths", lambda: [self.desktop]),
            # Windows で回しても、その PC の本物のアイコンを混ぜない。
            patch.object(positions, "read_icon_positions", lambda: None),
            patch.object(monitors, "list_monitors",
                         lambda: [Monitor(0, 0, 1920, 1080, primary=True)]),
            patch.object(cli, "build_wallpaper", self.build),
            patch.object(cli, "set_wallpaper", self.applied),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def form(self, **changes):
        values = settings.form_values(settings.load_settings(self.path))
        values["output"] = str(self.dir / "wall.png")
        values["watch_interval"] = "0.02"
        values.update(changes)
        return values

    def controller(self):
        controller = cli._TrayController(self.path, notify=self.notices.append)
        self.addCleanup(controller.quit)
        return controller

    def save_in_tray(self, controller, during=None, **changes):
        """トレイから設定画面を開き、保存ボタンを押して閉じる。"""
        def window(path, on_saved=None, startup_command=None):
            settings.save_and_report(self.form(**changes), path, on_saved, self.box)
            if during is not None:
                during()

        with patch.object(settings, "open_settings", window):
            controller.open_settings()

    def shown(self):
        return self.box.showinfo.call_args.args[1]


class SavedKeysTest(FlowTestCase):
    def test_every_saved_key_survives_load_config(self):
        values = self.form(
            width="1280", height="720", animated_effect="jelly",
            area_opacity=40, fill_enabled=False, border_enabled=False,
            border_color="#123456", border_width="7", border_opacity=30,
            background="back.png", animation_enabled=False, animation_frames="5",
            name_enabled=False, items_enabled=False, bubble_shape="each",
            corner_shape="round", jelly_firmness=80, click_effect=False,
            monitors={"x": {"mode": "video", "background": "a.mp4"}},
        )
        values["colors"]["アプリ"] = "#010203"
        values["area_enabled"]["画像"] = False
        values["photoframe"]["enabled"] = True
        values["grouping"] = {**values["grouping"], "diagonal": True}
        values["groups"] = [{"name": "Work", "color": "#010203",
                             "enabled": False, "items": ["a"]}]
        values["widgets"] = settings.widgets_form_values(settings.add_widget([], "clock"))
        saved = settings.save_form(values, self.path)
        loaded = config.load_config(self.path)
        for key, value in saved.items():
            with self.subTest(key=key):
                self.assertNotEqual(value, config.default_config().get(key))
                self.assertIn(key, loaded)
                if key == "photoframe":
                    self.assertTrue(loaded[key]["enabled"])
                else:
                    self.assertEqual(loaded[key], value)

    def test_unknown_effect_falls_back_to_off(self):
        for value in ("fire", 3, None, ["bubble"]):
            self.path.write_text(json.dumps({"animated_effect": value}), encoding="utf-8")
            self.assertEqual(config.load_config(self.path)["animated_effect"], "off")

    def test_unknown_bubble_shape_falls_back_to_round(self):
        for value, expected in (("each", "each"), ("frame", "round"), ("square", "round"),
                                (3, "round"), (None, "round"), (["each"], "round")):
            self.path.write_text(json.dumps({"bubble_shape": value}), encoding="utf-8")
            self.assertEqual(config.load_config(self.path)["bubble_shape"], expected)
            self.assertEqual(settings.load_settings(self.path)["bubble_shape"], expected)
        self.path.write_text("{}", encoding="utf-8")
        self.assertEqual(config.load_config(self.path)["bubble_shape"], "round")

    def test_corner_is_square_unless_round_is_chosen(self):
        for value, expected in (("round", "round"), ("square", "square"),
                                ("jelly", "square"), (None, "square"), ([], "square")):
            self.path.write_text(json.dumps({"corner_shape": value}), encoding="utf-8")
            self.assertEqual(config.load_config(self.path)["corner_shape"], expected)
            self.assertEqual(settings.load_settings(self.path)["corner_shape"], expected)

    def test_wrong_firmness_and_click_setting_fall_back(self):
        for key, usual, cases in (
                ("jelly_firmness", 50, ((0, 0), (100, 100), (101, 50), (-1, 50),
                                        (True, 50), ("80", 50), (None, 50))),
                ("click_effect", True, ((False, False), (True, True), (0, True),
                                        ("no", True), (None, True)))):
            for value, expected in cases:
                with self.subTest(key=key, value=value):
                    self.path.write_text(json.dumps({key: value}), encoding="utf-8")
                    self.assertIs(type(config.load_config(self.path)[key]), type(usual))
                    self.assertEqual(config.load_config(self.path)[key], expected)
                    self.assertEqual(settings.load_settings(self.path)[key], expected)

    def test_photo_and_video_come_before_effect(self):
        base = {"animated_effect": "bubble"}
        photo = {"photoframe": {"enabled": True}}
        self.assertEqual(config.active_mode({**base, **photo, "background": "a.mp4"}), "photo")
        self.assertEqual(config.active_mode({**base, "background": "a.mp4"}), "video")
        self.assertEqual(config.active_mode({**base, "background": "a.png"}), "effect")
        self.assertEqual(config.active_mode({}), "static")


class SaveFromTrayTest(FlowTestCase):
    def test_saving_bubble_starts_the_effect_without_a_picture(self):
        controller = self.controller()
        self.save_in_tray(controller, animated_effect="bubble")
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(self.sessions[0].config["animated_effect"], "bubble")
        self.assertTrue(self.sessions[0].pumping.wait(2))
        self.assertTrue(controller.watching)
        self.assertEqual(controller.activity(), "泡の再生")
        self.build.assert_not_called()
        self.assertEqual(list(self.dir.glob("**/*.png")), [])
        self.assertEqual(self.shown(), "設定を保存し、泡の再生を始めました。")
        controller.quit()
        self.assertEqual([name for name, _ in self.sessions[0].calls],
                         ["start", "pump", "closed"])
        self.assertEqual(len({ident for _, ident in self.sessions[0].calls}), 1)
        self.assertEqual(self.notices, [])

    def test_changing_effect_replaces_the_running_session(self):
        controller = self.controller()
        self.save_in_tray(controller, animated_effect="bubble")
        self.save_in_tray(controller, animated_effect="jelly")
        self.assertEqual([s.config["animated_effect"] for s in self.sessions],
                         ["bubble", "jelly"])
        self.assertEqual(self.sessions[0].calls[-1][0], "closed")

    def test_still_areas_are_shown_in_the_window_too(self):
        controller = self.controller()
        self.save_in_tray(controller)
        self.assertTrue(controller.watching)
        self.assertEqual(self.shown(), "設定を保存し、エリアの表示を始めました。")
        self.save_in_tray(controller, width="640")
        self.assertEqual(len(self.sessions), 2)
        self.build.assert_not_called()

    def test_photo_and_video_priority_is_explained(self):
        controller = self.controller()
        self.save_in_tray(controller, animated_effect="bubble", background="a.mp4")
        self.assertIn("動画の再生を始めました", self.shown())
        self.assertIn("背景の動画が優先されるため、泡は動きません", self.shown())
        photo = self.form()["photoframe"]
        photo["enabled"] = True
        with patch("areamarker.photoframe.collect_images", return_value=["a.png"]):
            self.save_in_tray(controller, animated_effect="jelly", background="",
                              photoframe=photo)
        self.assertIn("フォトフレームが優先されるため、ゼリーは動きません", self.shown())
        note = settings.effect_priority_note({
            "animated_effect": "bubble", "background": "a.mp4",
            "monitors": {"x": {"mode": "jelly"}}})
        self.assertIn("共通の設定のモニターでは、背景の動画が優先", note)

    def test_photo_without_images_is_not_reported_as_started(self):
        photo = self.form()["photoframe"]
        photo["enabled"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            controller = self.controller()
            self.save_in_tray(controller, photoframe=photo)
            controller.quit()
        self.box.showinfo.assert_not_called()
        self.assertIn("対象画像がありません", self.box.askretrycancel.call_args.args[1])


class PhotoOnSomeMonitorsTest(FlowTestCase):
    def test_missing_photos_do_not_block_the_other_monitors(self):
        photo = self.form()["photoframe"]
        photo["enabled"] = True
        screens = [Monitor(0, 0, 1920, 1080, id="one", primary=True),
                   Monitor(1920, 0, 1920, 1080, id="two")]
        with patch.object(monitors, "list_monitors", lambda: screens):
            controller = self.controller()
            self.save_in_tray(controller, photoframe=photo, monitors={
                "one": {"mode": "bubble", "background": None}})
            self.box.askretrycancel.assert_not_called()
            self.assertEqual(len(self.sessions), 1)
            del screens[0]
            with self.assertRaisesRegex(RuntimeError, "対象画像がありません"):
                controller.apply_saved()


class BusyWorkerTest(FlowTestCase):
    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.session_options = {"hold": self.release}
        self.addCleanup(self.release.set)
        self.tray = self.controller()
        self.save_in_tray(self.tray, animated_effect="bubble")
        self.assertTrue(self.sessions[0].pumping.wait(2))

    def test_menu_is_refused_while_saved_settings_are_applied(self):
        with self.tray._alone():
            for action in (self.tray.rebuild, self.tray.toggle_watch,
                           self.tray.apply_saved):
                with self.subTest(action.__name__), \
                     self.assertRaisesRegex(RuntimeError, "反映しています"):
                    action()
        self.finish_worker()
        self.tray.rebuild()
        self.assertEqual(len(self.sessions), 2)

    def finish_worker(self):
        self.release.set()
        self.tray._thread.join(3)

    def test_quit_does_not_wait_for_a_worker_that_never_ends(self):
        with patch.object(cli, "_QUIT_WAIT", 0.05):
            self.tray.quit()
        self.assertTrue(self.sessions[0].stop_event.is_set())

    def test_quit_gives_the_effect_time_to_clean_up(self):
        # メニューの操作が待つ 0.5 秒より長く、終了が待つ時間より短い。
        timer = threading.Timer(0.8, self.release.set)
        timer.start()
        self.addCleanup(timer.cancel)
        self.tray.quit()
        self.assertEqual(self.sessions[0].calls[-1][0], "closed")

    def test_retry_in_the_window_applies_the_saved_setting(self):
        def retry(*_args, **_kwargs):
            self.finish_worker()
            return True

        self.box.askretrycancel.side_effect = retry
        self.save_in_tray(self.tray, animated_effect="jelly")
        self.assertIn("停止中です", self.box.askretrycancel.call_args.args[1])
        self.assertEqual(self.sessions[-1].config["animated_effect"], "jelly")
        self.assertEqual(self.shown(), "設定を保存し、ゼリーの再生を始めました。")

    def test_cancelled_retry_is_applied_when_the_window_closes(self):
        self.save_in_tray(self.tray, during=self.finish_worker, animated_effect="jelly")
        self.assertEqual(self.sessions[-1].config["animated_effect"], "jelly")
        self.assertTrue(self.tray.watching)

    def test_still_busy_at_close_is_applied_by_rebuild(self):
        with self.assertRaisesRegex(RuntimeError, "今すぐ作り直す"):
            self.save_in_tray(self.tray, animated_effect="jelly")
        self.assertEqual(config.load_config(self.path)["animated_effect"], "jelly")
        self.finish_worker()
        self.tray.rebuild()
        self.assertEqual(self.sessions[-1].config["animated_effect"], "jelly")
        self.build.assert_not_called()


class EffectLifeTest(FlowTestCase):
    def start(self, **options):
        self.session_options = options
        settings.save_form(self.form(animated_effect="bubble"), self.path)
        controller = self.controller()
        controller.start_saved()
        return controller

    def test_saved_effect_starts_with_the_tray(self):
        self.assertTrue(self.start().watching)
        self.assertEqual(len(self.sessions), 1)

    def test_every_mode_starts_with_the_tray(self):
        for changes, activity in (
            ({}, "エリアの表示"), ({"background": "a.mp4"}, "動画の再生"),
        ):
            settings.save_form(self.form(**changes), self.path)
            controller = self.controller()
            controller.start_saved()
            self.assertTrue(controller.watching)
            self.assertEqual(controller.activity(), activity)
            controller.quit()

    def test_monitor_settings_have_their_own_name(self):
        self.path.write_text(json.dumps(
            {"monitors": {"x": {"mode": "video", "background": "a.mp4"}}}),
            encoding="utf-8")
        self.assertEqual(self.controller().activity(), "壁紙の表示")

    def test_partial_trouble_is_shown_while_playing(self):
        controller = self.start()
        self.sessions[0].on_problem("ffmpeg が見つかりません")
        self.assertEqual(self.notices, ["ffmpeg が見つかりません"])
        controller.quit()
        self.sessions[0].on_problem("終わったあとの知らせ")
        self.assertEqual(len(self.notices), 1)

    def test_desktop_change_updates_areas_in_the_same_session(self):
        self.start()
        self.assertTrue(self.sessions[0].pumping.wait(2))
        (self.desktop / "new.txt").write_text("a", encoding="utf-8")
        wait_until(lambda: self.sessions[0].updates)
        names = [item.name for group in self.sessions[0].updates[-1]
                 for item in group["items"]]
        self.assertEqual(names, ["new.txt"])
        self.assertEqual(len(self.sessions), 1)

    def test_change_while_groups_are_built_is_not_missed(self):
        build_groups = cli._current_groups

        def slow_groups(*args, **kwargs):
            groups = build_groups(*args, **kwargs)
            (self.desktop / "late.txt").write_text("a", encoding="utf-8")
            return groups

        with patch.object(cli, "_current_groups", slow_groups):
            self.start()
            wait_until(lambda: self.sessions[0].updates)
        self.assertIn("late.txt", str(self.sessions[0].updates[-1]))

    def test_quick_start_failure_is_raised_once(self):
        with self.assertLogs("areamarker.cli", "WARNING"), \
             self.assertRaisesRegex(RuntimeError, "描画先がありません"):
            self.start(start_ok=False)
        self.assertEqual(self.notices, [])

    def test_late_start_failure_is_shown(self):
        with self.assertLogs("areamarker.cli", "WARNING"):
            self.start(start_ok=False, start_delay=1.2)
            self.assertEqual(self.notices, [])
            wait_until(lambda: self.notices)
        self.assertEqual(self.notices,
                         ["泡の再生を始められませんでした。\n描画先がありません"])

    def test_failure_while_playing_is_shown_after_cleanup(self):
        controller = self.start()
        session = self.sessions[0]
        self.assertTrue(session.pumping.wait(2))
        session.failure = "描画に失敗しました"
        session.broken.set()
        wait_until(lambda: self.notices)
        self.assertIn("泡の再生が途中で止まりました。\n描画に失敗しました", self.notices[0])
        self.assertEqual(session.calls[-1][0], "closed")
        controller._thread.join(2)
        self.assertFalse(controller.watching)

    def test_user_stop_is_silent(self):
        controller = self.start()
        controller.toggle_watch()
        self.assertFalse(controller.watching)
        self.assertEqual(self.notices, [])

    def test_watch_command_plays_the_saved_effect(self):
        settings.save_form(self.form(animated_effect="jelly"), self.path)
        with patch.object(FakeSession, "run", create=True,
                          return_value=LiveResult(True, "終了しました")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--config", str(self.path), "watch"]), 0)
        self.assertEqual(self.sessions[0].config["animated_effect"], "jelly")
        self.assertTrue(self.sessions[0].stop_event.is_set())
        self.build.assert_not_called()


class StandaloneSettingsTest(FlowTestCase):
    def test_tells_how_to_show_it_and_builds_nothing(self):
        settings.save_and_report(self.form(animated_effect="bubble"), self.path, None, self.box)
        self.build.assert_not_called()
        self.assertIn("まだ反映していません", self.shown())
        self.assertIn("「今すぐ作り直す」", self.shown())
        self.assertEqual(config.load_config(self.path)["animated_effect"], "bubble")

    def test_startup_is_changed_only_after_the_settings_are_saved(self):
        after = Mock()
        settings.save_and_report(self.form(width="x"), self.path, None, self.box,
                                 after_save=after)
        after.assert_not_called()
        settings.save_and_report(self.form(), self.path, None, self.box,
                                 after_save=after)
        after.assert_called_once_with()

    def test_rebuild_picks_up_settings_saved_elsewhere(self):
        controller = self.controller()
        settings.save_and_report(self.form(animated_effect="bubble"), self.path, None, self.box)
        controller.rebuild()
        self.assertEqual(self.sessions[0].config["animated_effect"], "bubble")

    def test_bad_input_and_write_failure_are_not_reported_as_saved(self):
        settings.save_and_report(self.form(width="x"), self.path, None, self.box)
        self.box.showerror.assert_called_once()
        with patch.object(settings, "_write_settings", side_effect=OSError("満杯")):
            settings.save_and_report(self.form(), self.path, None, self.box)
        self.assertIn("設定を保存できませんでした", self.box.showerror.call_args.args[1])
        self.box.showinfo.assert_not_called()
        self.box.askretrycancel.assert_not_called()


class DesktopFollowTest(FlowTestCase):
    def icons(self, *entries):
        return [{"name": n, "x": x, "y": y, "rect": None, "cell": None}
                for n, x, y in entries]

    def test_icon_size_and_monitor_changes_are_noticed(self):
        icon, = self.icons(("a", 0, 0))
        screens = [Monitor(0, 0, 1920, 1080)]
        with patch.object(positions, "read_icon_positions", lambda: [icon]), \
             patch.object(monitors, "list_monitors", lambda: list(screens)):
            observe = cli._desktop_observer({})
            before = observe()
            self.assertFalse(watch.changed(before, observe()))
            icon["rect"] = (0, 0, 150, 160)
            larger = observe()
            self.assertTrue(watch.changed(before, larger))
            screens[0] = Monitor(0, 0, 1920, 1080, scale=1.5)
            self.assertTrue(watch.changed(larger, observe()))

    def test_empty_desktop_has_no_areas(self):
        (self.desktop / "a.txt").write_text("a", encoding="utf-8")
        with patch.object(positions, "read_icon_positions", list):
            self.assertEqual(cli._current_groups({}), [])

    def test_restarted_explorer_is_empty_before_the_icons_come_back(self):
        now, reads = [0.0], [self.icons(("a", 0, 0))]
        with patch.object(positions, "read_icon_positions", lambda: reads[-1]):
            reader = cli._IconReader(clock=lambda: now[0])
            self.assertEqual(reader.for_update(), reads[0])
            for value in (None, [], []):
                reads.append(value)
                now[0] += 4
                with self.assertRaises(watch.RetryLater):
                    reader.for_update()
            reads.append(reads[0])
            self.assertEqual(reader.for_update(), reads[0])
            # 全て消したのなら、しばらく空のままなので受け入れる。
            reads.append([])
            self.assertRaises(watch.RetryLater, reader.for_update)
            now[0] += cli._EMPTY_WAIT
            self.assertEqual(reader.for_update(), [])

    def test_icon_move_is_a_change_but_unreadable_positions_are_not(self):
        reads = [self.icons(("a", 0, 0)), None, self.icons(("a", 90, 0))]
        with patch.object(positions, "read_icon_positions", side_effect=reads):
            observe = cli._desktop_observer({})
            first, unreadable, moved = observe(), observe(), observe()
        self.assertFalse(watch.changed(first, unreadable))
        self.assertTrue(watch.changed(first, moved))

    def test_unreadable_positions_keep_the_areas_until_readable_again(self):
        """位置を読めない間の変化は、読めるようになってからエリアに入れる。"""
        icons = self.icons(("a.txt", 50, 60))
        readable = threading.Event()
        readable.set()
        reads = []

        def read():
            reads.append(readable.is_set())
            return icons if readable.is_set() else None

        cfg = {"watch_interval": 0.01}
        session, stop = Mock(), threading.Event()
        self.addCleanup(stop.set)
        with patch.object(positions, "read_icon_positions", read), \
             patch.object(watch, "watch_loop",
                          functools.partial(watch.watch_loop, debounce=0.02)):
            observe = cli._desktop_observer(cfg)
            thread = cli._follow_desktop(session, cfg, stop, observe, observe())
            readable.clear()
            (self.desktop / "b.txt").write_text("b", encoding="utf-8")
            wait_until(lambda: reads.count(False) > 20)
            session.update_groups.assert_not_called()
            readable.set()
            wait_until(lambda: session.update_groups.called)
            stop.set()
            thread.join(2)
        for call in session.update_groups.call_args_list:
            self.assertIn("rect", call.args[0][0])


class PlaceOnScreenTest(FlowTestCase):
    """アイコンの位置（画面の実画素）を、描く先に合わせる。"""

    def rects(self, *icons, screens=((0, 0, 1920, 1080),), size=None):
        found = [Monitor(*screen, primary=screen[:2] == (0, 0)) for screen in screens]
        entries = [{"name": n, "x": x, "y": y} for n, x, y in icons]
        with patch.object(positions, "read_icon_positions", return_value=entries), \
             patch.object(monitors, "list_monitors", return_value=found):
            groups = cli._current_groups({}, image_size=size)
        return [g.get("rect") for g in groups]

    def test_window_uses_real_pixels_on_every_monitor(self):
        two = (0, 0, 1920, 1080), (-1280, -200, 1280, 1024)
        self.assertEqual(
            self.rects(("left", -1180, 100), ("main", 100, 300), screens=two),
            [(-1204, 76, -1080, 224), (76, 276, 200, 424)])

    def test_file_shows_the_primary_monitor_in_its_own_size(self):
        two = (0, 0, 3840, 2160), (-1280, 0, 1280, 1024)
        self.assertEqual(
            self.rects(("left", -1180, 100), ("main", 100, 100),
                       screens=two, size=(1920, 1080)), [(38, 38, 100, 112)])
        self.assertEqual(set(self.rects(
            ("left", -1180, 100), screens=two, size=(1920, 1080))), {None})

    def test_unknown_monitors_use_the_kind_grid(self):
        self.assertEqual(set(self.rects(("a", 50, 50), screens=())), {None})


class LoginTest(FlowTestCase):
    """サインイン時の起動。用意ができるまで待ち、画面には何も出さない。"""

    def setUp(self):
        super().setUp()
        settings.save_form(self.form(), self.path)
        self.waited = Mock(return_value=True)
        for patcher in (patch.object(autostart, "wait_for_desktop", self.waited),
                        patch.object(cli, "_LOGIN_RETRIES", (0.01, 0.01))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_waits_for_the_icons_and_then_starts(self):
        controller = self.controller()
        controller.start_at_login()
        wait_until(lambda: self.sessions)
        self.waited.assert_called_once()
        self.assertTrue(controller.watching)

    def test_retries_without_messages(self):
        self.session_options = {"start_ok": False}
        controller = self.controller()
        with self.assertLogs("areamarker.cli", "WARNING"):
            controller.start_at_login()
            wait_until(lambda: not controller.watching)
        self.assertEqual(len(self.sessions), 3)
        self.assertEqual(self.notices, [])

    def test_errors_before_the_start_are_retried_too(self):
        make, tries = cli._desktop_session, []

        def session(*args):
            tries.append(args)
            if len(tries) < 3:
                raise PermissionError("まだ開けません")
            return make(*args)

        controller = self.controller()
        with patch.object(cli, "_desktop_session", session), \
             self.assertLogs("areamarker.cli", "WARNING"):
            controller.start_at_login()
            wait_until(lambda: self.sessions)
        self.assertTrue(controller.watching)
        self.assertEqual(self.notices, [])

    def test_can_be_stopped_while_waiting(self):
        entered = threading.Event()

        def wait(read_icons, *, sleep):
            entered.set()
            while True:
                read_icons()
                sleep(0.01)
        self.waited.side_effect = wait
        controller = self.controller()
        controller.start_at_login()
        self.assertTrue(entered.wait(2))
        controller.toggle_watch()
        self.assertFalse(controller.watching)
        self.assertEqual(self.sessions, [])


class TrayCommandFlowTest(FlowTestCase):
    def run_main(self, *argv, first=True, run_tray=None):
        out = io.StringIO()
        with patch.object(tray, "single_instance",
                          lambda: contextlib.nullcontext(first)), \
             patch.object(tray, "run_tray", run_tray or Mock(side_effect=AssertionError)), \
             patch.object(cli, "_show_message", lambda text, icon: print(text)), \
             contextlib.redirect_stdout(out):
            return cli.main(list(argv)), out.getvalue()

    def test_second_tray_explains_and_exits(self):
        code, text = self.run_main("tray", first=False)
        self.assertEqual(code, 0)
        self.assertIn("すでに起動しています", text)

    def test_startup_goes_to_its_directory_and_starts_quietly(self):
        self.addCleanup(os.chdir, Path.cwd())
        seen = []

        def run_tray(handlers, *, on_ready=None, **_):
            seen.append((Path.cwd().resolve(), on_ready.__name__))
            return tray.TrayResult(True, "終了")

        self.run_main("--startup", str(self.dir), run_tray=run_tray)
        self.assertEqual(seen, [(self.dir.resolve(), "start_at_login")])
        self.assertEqual(self.run_main("--startup", first=False), (0, ""))

    def test_startup_without_its_directory_ends_quietly(self):
        with self.assertLogs("areamarker.cli", "WARNING"):
            self.assertEqual(
                self.run_main("--startup", str(self.dir / "gone")), (1, ""))

    def test_settings_window_gets_the_command_of_this_start(self):
        self.addCleanup(os.chdir, Path.cwd())
        seen = []

        def window(path, on_saved=None, startup_command=None):
            seen.append(startup_command)

        def run_tray(handlers, **_):
            handlers[tray.ACTION_OPEN_SETTINGS]()
            return tray.TrayResult(True, "終了")

        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.dir)}), \
             patch.object(settings, "open_settings", window):
            self.run_main("--installed", run_tray=run_tray)
            self.run_main("--installed", "settings")
        self.assertEqual(seen, [autostart.startup_command(installed=True)] * 2)
        self.assertTrue(seen[0].endswith(" --installed --startup"))

    def test_broken_settings_end_with_a_message_except_at_startup(self):
        self.path.write_text("{bad", encoding="utf-8")
        for args, shown in ((("tray",), True), (("--startup",), False)):
            with self.assertLogs("areamarker.cli", "WARNING"):
                code, text = self.run_main("--config", str(self.path), *args)
            self.assertEqual(code, 1)
            self.assertEqual("設定ファイルが壊れています" in text, shown)
            self.assertEqual(bool(text), shown)

    def test_startup_with_broken_old_settings_shows_nothing(self):
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.dir)
        self.path.write_text("{", encoding="utf-8")
        run_tray = Mock(return_value=tray.TrayResult(True, "終了"))
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.dir)}), \
             self.assertLogs("areamarker.cli", "WARNING"):
            code, text = self.run_main("--installed", "--startup", run_tray=run_tray)
        self.assertEqual((code, text), (0, "終了\n"))

    def test_installed_tray_leaves_a_log_file(self):
        def run_tray(handlers, **_):
            logging.getLogger("areamarker.livewall").info("記録の確認")
            return tray.TrayResult(True, "終了")

        self.addCleanup(os.chdir, Path.cwd())
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.dir)}):
            code, _ = self.run_main("--installed", run_tray=run_tray)
        self.assertEqual(code, 0)
        log = self.dir / "Maguro-JP" / "AreaMarker" / cli.LOG_FILENAME
        self.assertIn("記録の確認", log.read_text(encoding="utf-8"))
        self.assertEqual(logging.getLogger("areamarker").handlers, [])

    def test_saved_effect_starts_when_the_tray_is_ready(self):
        settings.save_form(self.form(animated_effect="bubble"), self.path)

        def run_tray(handlers, *, on_ready=None, **_):
            self.assertEqual(self.sessions, [])
            if on_ready is not None:
                on_ready()
            self.addCleanup(handlers[tray.ACTION_QUIT])
            return tray.TrayResult(True, "終了")

        self.run_main("--config", str(self.path), "tray", run_tray=run_tray)
        self.assertEqual(len(self.sessions), 1)

    def test_quit_is_refused_while_settings_is_open(self):
        settings.save_form(self.form(animated_effect="bubble"), self.path)
        controller = self.controller()
        controller.start_saved()

        def window(path, on_saved=None, startup_command=None):
            with self.assertRaisesRegex(
                    RuntimeError, "^設定画面を閉じてから終了してください。$"):
                controller.quit()
            self.assertTrue(controller.watching)
            self.assertFalse(self.sessions[0].stop_event.is_set())

        with patch.object(settings, "open_settings", window):
            controller.open_settings()
        controller.quit()
        self.assertFalse(controller.watching)

    def test_settings_window_cannot_be_opened_twice(self):
        controller = self.controller()
        seen = []

        def window(path, on_saved=None, startup_command=None):
            with self.assertRaisesRegex(RuntimeError, "すでに開いています"):
                controller.open_settings()
            seen.append(path)

        with patch.object(settings, "open_settings", window):
            controller.open_settings()
        self.assertEqual(seen, [self.path])


if __name__ == "__main__":
    unittest.main()
