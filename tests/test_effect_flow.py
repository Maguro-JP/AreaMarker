"""設定の保存から演出の開始・追従・停止までの流れの試験。

設定の読み書きは本物の load_config と設定画面の保存処理を通す。
ここを差し替えると、保存したキーが読まれない不具合を見落とすため。
Windows の描画（LiveWallpaper）だけを偽物にする。
"""

import contextlib
import io
import json
import logging
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from areamarker import cli, config, positions, settings, tray, watch
from areamarker.livewall import LiveResult


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("時間内に条件を満たしませんでした")
        time.sleep(0.01)


class FakeSession:
    """LiveWallpaper の約束（start / pump / stop / update_groups）だけを持つ偽物。"""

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

    def stop(self):
        self._record("stop")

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

        def make_session(_video, *, groups, config, stop_event, **_):
            session = FakeSession(stop_event, **self.session_options)
            session.groups, session.config = groups, config
            self.sessions.append(session)
            return session

        self.build = Mock(return_value=self.dir / "wall.png")
        self.applied = Mock(return_value=Mock(ok=True))
        for patcher in (
            patch("areamarker.livewall.LiveWallpaper", make_session),
            patch("areamarker.scan.default_desktop_paths", lambda: [self.desktop]),
            patch.object(cli, "build_wallpaper", self.build),
            patch.object(cli, "_animated_apply", self.applied),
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
        def window(path, on_saved=None):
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
        )
        values["colors"]["アプリ"] = "#010203"
        values["area_enabled"]["画像"] = False
        values["photoframe"]["enabled"] = True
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
        self.applied.assert_not_called()
        self.assertEqual(list(self.dir.glob("**/*.png")), [])
        self.assertEqual(self.shown(), "設定を保存し、泡の再生を始めました。")
        controller.quit()
        self.assertEqual([name for name, _ in self.sessions[0].calls],
                         ["start", "pump", "stop"])
        self.assertEqual(len({ident for _, ident in self.sessions[0].calls}), 1)
        self.assertEqual(self.notices, [])

    def test_changing_effect_replaces_the_running_session(self):
        controller = self.controller()
        self.save_in_tray(controller, animated_effect="bubble")
        self.save_in_tray(controller, animated_effect="jelly")
        self.assertEqual([s.config["animated_effect"] for s in self.sessions],
                         ["bubble", "jelly"])
        self.assertEqual(self.sessions[0].calls[-1][0], "stop")

    def test_still_picture_is_applied_at_once_without_starting_watch(self):
        controller = self.controller()
        self.save_in_tray(controller)
        self.build.assert_called_once()
        self.applied.assert_called_once()
        self.assertFalse(controller.watching)
        self.assertIn("デスクトップに設定しました", self.shown())

    def test_still_picture_keeps_watching_when_it_was(self):
        controller = self.controller()
        controller.toggle_watch()
        wait_until(lambda: self.applied.call_count == 1)
        self.save_in_tray(controller, width="640")
        self.assertTrue(controller.watching)
        self.assertEqual(self.applied.call_count, 2)
        (self.desktop / "new.txt").write_text("a", encoding="utf-8")
        wait_until(lambda: self.applied.call_count == 3)

    def test_rejected_still_picture_is_a_reflect_failure(self):
        self.applied.return_value = Mock(ok=False, message="拒否されました")
        self.save_in_tray(self.controller())
        text = self.box.askretrycancel.call_args.args[1]
        self.assertIn("設定は保存しました", text)
        self.assertIn("拒否されました", text)
        self.box.showinfo.assert_not_called()

    def test_photo_and_video_priority_is_explained(self):
        controller = self.controller()
        with patch.object(cli, "_start_live", return_value=Mock(pump_messages=None)):
            self.save_in_tray(controller, animated_effect="bubble", background="a.mp4")
            self.assertIn("動画の再生を始めました", self.shown())
            self.assertIn("背景の動画が優先されるため、泡は動きません", self.shown())
            controller.quit()
        photo = self.form()["photoframe"]
        photo["enabled"] = True
        with patch("areamarker.photoframe.collect_images", return_value=["a.png"]), \
             patch.object(cli, "_run_photoframe"):
            self.save_in_tray(controller, animated_effect="jelly", background="",
                              photoframe=photo)
        self.assertIn("フォトフレームが優先されるため、ゼリーは動きません", self.shown())
        self.assertEqual(self.sessions, [])

    def test_photo_without_images_is_not_reported_as_started(self):
        photo = self.form()["photoframe"]
        photo["enabled"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            controller = self.controller()
            self.save_in_tray(controller, photoframe=photo)
            controller.quit()
        self.box.showinfo.assert_not_called()
        self.assertIn("対象画像がありません", self.box.askretrycancel.call_args.args[1])


class BusyWorkerTest(FlowTestCase):
    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.session_options = {"hold": self.release}
        self.addCleanup(self.release.set)
        self.tray = self.controller()
        self.save_in_tray(self.tray, animated_effect="bubble")
        self.assertTrue(self.sessions[0].pumping.wait(2))

    def finish_worker(self):
        self.release.set()
        self.tray._effect_thread.join(3)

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
        controller.start_saved_effect()
        return controller

    def test_saved_effect_starts_with_the_tray(self):
        self.assertTrue(self.start().watching)
        self.assertEqual(len(self.sessions), 1)

    def test_other_modes_do_not_start_with_the_tray(self):
        controller = self.controller()
        controller.start_saved_effect()
        self.assertFalse(controller.watching)
        self.build.assert_not_called()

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
        # The real session may set the shared stop event on its own failure.
        session.stop_event.set()
        wait_until(lambda: self.notices)
        self.assertIn("泡の再生が途中で止まりました。\n描画に失敗しました", self.notices[0])
        self.assertEqual(session.calls[-1][0], "stop")
        controller._effect_thread.join(2)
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
    def test_effect_tells_how_to_start_and_builds_nothing(self):
        settings.save_and_report(self.form(animated_effect="bubble"), self.path, None, self.box)
        self.build.assert_not_called()
        self.assertIn("泡はまだ動いていません", self.shown())
        self.assertIn("「今すぐ作り直す」", self.shown())
        self.assertEqual(config.load_config(self.path)["animated_effect"], "bubble")

    def test_still_picture_keeps_its_message(self):
        settings.save_and_report(self.form(), self.path, None, self.box)
        self.assertEqual(self.shown(),
                         f"保存して壁紙を作り直しました: {self.dir / 'wall.png'}")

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
        return [{"name": n, "x": x, "y": y} for n, x, y in entries]

    def test_icon_move_is_a_change_but_unreadable_positions_are_not(self):
        reads = [self.icons(("a", 0, 0)), None, self.icons(("a", 90, 0))]
        with patch.object(positions, "read_icon_positions", side_effect=reads):
            observe = cli._desktop_observer({})
            first, unreadable, moved = observe(), observe(), observe()
        self.assertFalse(watch.changed(first, unreadable))
        self.assertTrue(watch.changed(first, moved))

    def test_only_effect_areas_follow_the_display_scale(self):
        dpi = types.SimpleNamespace(desktop_scale=lambda: 2.0)
        icons = self.icons(("a", 100, 100), ("b", 400, 100))
        with patch.object(positions, "read_icon_positions", return_value=icons), \
             patch.dict(sys.modules, {"areamarker.dpi": dpi}):
            still = cli._current_groups({})
            effect = cli._current_groups({}, physical=True)
        self.assertEqual([g["rect"] for g in still],
                         [(76, 76, 200, 224), (376, 76, 500, 224)])
        self.assertEqual([g["rect"] for g in effect], [(52, 52, 600, 348)])


class TrayCommandFlowTest(FlowTestCase):
    def run_main(self, *argv, first=True, run_tray=None):
        out = io.StringIO()
        with patch.object(tray, "single_instance",
                          lambda: contextlib.nullcontext(first)), \
             patch.object(tray, "run_tray", run_tray or Mock(side_effect=AssertionError)), \
             contextlib.redirect_stdout(out):
            return cli.main(list(argv)), out.getvalue()

    def test_second_tray_explains_and_exits(self):
        code, text = self.run_main("tray", first=False)
        self.assertEqual(code, 0)
        self.assertIn("すでに起動しています", text)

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

    def test_settings_window_cannot_be_opened_twice(self):
        controller = self.controller()
        seen = []

        def window(path, on_saved=None):
            with self.assertRaisesRegex(RuntimeError, "すでに開いています"):
                controller.open_settings()
            seen.append(path)

        with patch.object(settings, "open_settings", window):
            controller.open_settings()
        self.assertEqual(seen, [self.path])


if __name__ == "__main__":
    unittest.main()
