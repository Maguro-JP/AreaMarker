"""cli.py の試験。scan / areas / render は差し替え (モック) で流れを確かめる。"""

import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import cli
from areamarker.apply import ApplyResult


class FakeImage:
    """render_wallpaper の返り値の代わり。save で実際にファイルを書く。"""

    def __init__(self):
        self.saved_to = None

    def save(self, path):
        self.saved_to = str(path)
        with open(path, "wb") as fh:
            fh.write(b"fake-png")


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.image = FakeImage()

        scan_mod = types.ModuleType("areamarker.scan")
        areas_mod = types.ModuleType("areamarker.areas")
        render_mod = types.ModuleType("areamarker.render")

        def scan_desktop():
            self.calls.append("scan")
            return [{"name": "a.txt"}, {"name": "b.lnk"}]

        def group_items(items):
            self.calls.append("group")
            return {"エリア": list(items)}

        areas_mod.group_items = group_items
        areas_mod.DEFAULT_AREAS = (
            types.SimpleNamespace(name="アプリ", color=(64, 128, 255)),
            types.SimpleNamespace(name="フォルダ", color=(255, 193, 7)),
        )

        def render_wallpaper(groups, width, height, config=None):
            self.calls.append(("render", groups, width, height))
            return self.image

        scan_mod.scan_desktop = scan_desktop
        areas_mod.group_items = group_items
        render_mod.render_wallpaper = render_wallpaper

        patcher = mock.patch.dict(
            sys.modules,
            {
                "areamarker.scan": scan_mod,
                "areamarker.areas": areas_mod,
                "areamarker.render": render_mod,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.config = {
            "width": 2560,
            "height": 1440,
            "output": self.out,
            "colors": {"エリア": "#112233"},
        }

    @mock.patch.object(cli, "_positioned_groups", return_value=None)
    def test_build_wallpaper_runs_pipeline_in_order(self, _positioned_groups):
        result = cli.build_wallpaper(self.config)
        self.assertEqual(str(result), self.out)
        self.assertEqual(self.image.saved_to, self.out)
        self.assertTrue(os.path.isfile(self.out))
        self.assertEqual(self.calls[0], "scan")
        self.assertEqual(self.calls[1], "group")
        kind, groups, width, height = self.calls[2]
        self.assertEqual(kind, "render")
        self.assertEqual((width, height), (2560, 1440))
        by_name = {g["name"]: g for g in groups}
        self.assertEqual(by_name["エリア"]["color"], "#112233")
        self.assertEqual(len(by_name["エリア"]["items"]), 2)
        self.assertEqual(by_name["アプリ"]["color"], (64, 128, 255))

    def test_build_command(self):
        with mock.patch.object(cli, "load_config", return_value=self.config):
            code = cli.main(["build"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(self.out))

    def test_apply_command_sets_wallpaper(self):
        seen = {}

        def fake_set_wallpaper(path):
            seen["path"] = str(path)
            return ApplyResult(True, "設定しました")

        with mock.patch.object(cli, "load_config", return_value=self.config), \
            mock.patch.object(cli, "set_wallpaper", fake_set_wallpaper):
            code = cli.main(["apply"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["path"], self.out)

    def test_apply_command_failure_gives_exit_1(self):
        def fake_set_wallpaper(path):
            return ApplyResult(False, "対応していません")

        with mock.patch.object(cli, "load_config", return_value=self.config), \
            mock.patch.object(cli, "set_wallpaper", fake_set_wallpaper):
            code = cli.main(["apply"])
        self.assertEqual(code, 1)

    @mock.patch.object(cli, "_positioned_groups", return_value=None)
    def test_build_without_config_uses_screen_size(self, _positioned_groups):
        cfg = {"width": None, "height": None, "output": self.out, "colors": {}}
        with mock.patch.object(cli, "screen_size", return_value=(1600, 900)):
            cli.build_wallpaper(cfg)
        kind, groups, width, height = self.calls[2]
        self.assertEqual((width, height), (1600, 900))


class WatchCommandTest(unittest.TestCase):
    """watch コマンドの試験。scan / areas / render / watch / animate は
    差し替え (モック) で流れを確かめる。"""

    def setUp(self):
        self.calls = []
        self.animated_calls = []
        self.watch_kwargs = {}
        self.image = FakeImage()

        scan_mod = types.ModuleType("areamarker.scan")
        areas_mod = types.ModuleType("areamarker.areas")
        render_mod = types.ModuleType("areamarker.render")
        watch_mod = types.ModuleType("areamarker.watch")
        animate_mod = types.ModuleType("areamarker.animate")

        def scan_desktop():
            self.calls.append("scan")
            return [{"name": "a.txt"}]

        def group_items(items):
            self.calls.append("group")
            return {"エリア": list(items)}

        areas_mod.group_items = group_items
        areas_mod.DEFAULT_AREAS = (
            types.SimpleNamespace(name="アプリ", color=(64, 128, 255)),
        )
        scan_mod.scan_desktop = scan_desktop

        def render_wallpaper(groups, width, height, config=None):
            self.calls.append("render")
            return self.image

        render_mod.render_wallpaper = render_wallpaper

        def watch_loop(paths=None, on_change=None, interval=0.5,
                       debounce=1.0, stop_event=None, ignore=None):
            self.watch_kwargs = {
                "paths": paths,
                "interval": interval,
                "debounce": debounce,
            }
            if self.behavior == "change":
                on_change({"dummy": ("app", 1, 1)})
            elif self.behavior == "interrupt":
                raise KeyboardInterrupt
            return {}

        watch_mod.watch_loop = watch_loop

        def apply_animated(image_path, set_fn, frames_dir,
                           old_image_path=None, count=12, interval=0.05,
                           sleep_fn=None):
            self.animated_calls.append(
                {
                    "image_path": str(image_path),
                    "frames_dir": str(frames_dir),
                    "old_image_path": (
                        None
                        if old_image_path is None
                        else str(old_image_path)
                    ),
                    "count": count,
                }
            )
            set_fn(os.path.join(str(frames_dir), "frame_000.png"))
            set_fn(os.fspath(image_path))
            return [os.fspath(image_path)]

        animate_mod.apply_animated = apply_animated

        patcher = mock.patch.dict(
            sys.modules,
            {
                "areamarker.scan": scan_mod,
                "areamarker.areas": areas_mod,
                "areamarker.render": render_mod,
                "areamarker.watch": watch_mod,
                "areamarker.animate": animate_mod,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.behavior = "change"
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.config = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {},
            "watch_interval": 0.25,
            "animation_frames": 7,
        }
        self.set_calls = []

        def fake_set_wallpaper(path):
            self.set_calls.append(str(path))
            return ApplyResult(True, "設定しました")

        self.set_wallpaper = fake_set_wallpaper

    def run_watch(self):
        with mock.patch.object(cli, "load_config", return_value=self.config), \
            mock.patch.object(cli, "set_wallpaper", self.set_wallpaper):
            return cli.main(["watch"])

    def test_watch_applies_initially_and_on_change(self):
        code = self.run_watch()
        self.assertEqual(code, 0)
        # 初回 + 変化時 の 2 回、アニメーションつきで設定する
        self.assertEqual(len(self.animated_calls), 2)
        for call in self.animated_calls:
            self.assertEqual(call["image_path"], self.out)
            self.assertEqual(call["count"], 7)
        # set_wallpaper がフレーム経由で呼ばれている
        self.assertTrue(self.set_calls)
        self.assertEqual(self.set_calls[-1], self.out)

    def test_watch_first_apply_has_no_old_image_second_fades_from_it(self):
        code = self.run_watch()
        self.assertEqual(code, 0)
        first, second = self.animated_calls
        self.assertIsNone(first["old_image_path"])
        self.assertIsNotNone(second["old_image_path"])
        self.assertTrue(second["old_image_path"].endswith("-previous.png"))

    def test_watch_rejected_wallpaper_is_not_reported_or_reused(self):
        self.set_wallpaper = lambda path: ApplyResult(False, "simulated rejection")
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.run_watch()
        output = stdout.getvalue()
        self.assertEqual(output.count("壁紙を設定できませんでした: simulated rejection"), 2)
        self.assertNotIn("壁紙を設定しました", output)
        self.assertNotIn("壁紙を更新しました", output)
        self.assertTrue(all(call["old_image_path"] is None for call in self.animated_calls))

    def test_watch_loop_receives_config_interval(self):
        code = self.run_watch()
        self.assertEqual(code, 0)
        self.assertEqual(self.watch_kwargs["interval"], 0.25)

    def test_watch_ctrl_c_stops_cleanly(self):
        self.behavior = "interrupt"
        code = self.run_watch()
        self.assertEqual(code, 0)
        # 割り込み前に初回の設定は済んでいる
        self.assertEqual(len(self.animated_calls), 1)


class PositionedBuildTest(PipelineTest):
    """自由配置: アイコンの位置が読める場合は位置に合わせたエリアを、
    読めない場合は種類別のエリアに落ちることを確かめる。"""

    def test_positioned_groups_are_used_when_positions_readable(self):
        from areamarker import positions as positions_mod
        from areamarker.livewall import Monitor

        screen = (Monitor(0, 0, 1920, 1080),)
        fake_positions = [
            {"name": "a.txt", "x": 0, "y": 0},
            {"name": "b.lnk", "x": 40, "y": 0},
        ]
        with mock.patch.object(
            positions_mod, "read_icon_positions", return_value=fake_positions
        ), mock.patch.object(
            positions_mod, "read_desktop_geometry",
            return_value=positions_mod.DesktopGeometry(screen, screen),
        ):
            result = cli.build_wallpaper(self.config)
        self.assertEqual(str(result), self.out)
        # 種類別の振り分け (group) は通らず、render に矩形つきで渡る
        self.assertNotIn("group", self.calls)
        kind, groups, width, height = self.calls[-1]
        self.assertEqual(kind, "render")
        rect_groups = [g for g in groups if g.get("rect")]
        self.assertEqual(len(rect_groups), 1)
        self.assertEqual(
            sorted(rect_groups[0]["items"]), ["a.txt", "b.lnk"]
        )

    def test_falls_back_to_kind_groups_when_positions_unreadable(self):
        from areamarker import positions as positions_mod

        with mock.patch.object(
            positions_mod, "read_icon_positions", return_value=None
        ):
            result = cli.build_wallpaper(self.config)
        self.assertEqual(str(result), self.out)
        self.assertIn("group", self.calls)


class SettingsCommandTest(unittest.TestCase):
    """settings コマンドが設定画面を開くことを確かめる。"""

    def test_settings_command_opens_settings(self):
        from areamarker import settings as settings_mod

        seen = {}
        with mock.patch.object(
            settings_mod,
            "open_settings",
            lambda path=None: seen.setdefault("path", path),
        ):
            code = cli.main(["settings"])
        self.assertEqual(code, 0)
        self.assertIn("path", seen)

    def test_settings_command_passes_config_path(self):
        from areamarker import settings as settings_mod

        seen = {}
        with mock.patch.object(
            settings_mod,
            "open_settings",
            lambda path=None: seen.setdefault("path", path),
        ):
            code = cli.main(["--config", "my.json", "settings"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["path"], "my.json")

    def test_settings_failure_gives_exit_1(self):
        from areamarker import settings as settings_mod

        def broken(path=None):
            raise RuntimeError("表示環境がありません")

        with mock.patch.object(settings_mod, "open_settings", broken):
            code = cli.main(["settings"])
        self.assertEqual(code, 1)


class TrayCommandTest(unittest.TestCase):
    """tray コマンドがトレイに handlers を渡して常駐することを確かめる。"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.config = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {},
            "watch_interval": 0.25,
            "animation_frames": 7,
        }

    def run_tray_with(self, result):
        from areamarker import tray as tray_mod

        captured = {}

        def fake_run_tray(handlers=None, *, watching=None, **_):
            captured["handlers"] = handlers
            captured["watching"] = watching
            return result

        with mock.patch.object(cli, "load_config", return_value=self.config), \
            mock.patch.object(tray_mod, "run_tray", fake_run_tray):
            code = cli.main(["tray"])
        return code, captured["handlers"]

    def test_tray_command_passes_all_handlers(self):
        from areamarker.tray import TrayResult

        code, handlers = self.run_tray_with(TrayResult(True, "終了しました"))
        self.assertEqual(code, 0)
        self.assertEqual(
            set(handlers),
            {"rebuild", "open_settings", "toggle_watch", "quit"},
        )

    def test_tray_unsupported_gives_exit_1(self):
        from areamarker.tray import TrayResult

        code, _handlers = self.run_tray_with(
            TrayResult(False, "対応していません")
        )
        self.assertEqual(code, 1)

    def test_rebuild_handler_builds_and_applies(self):
        from areamarker.tray import TrayResult

        _code, handlers = self.run_tray_with(TrayResult(True, "ok"))
        built = []
        applied = []
        with mock.patch.object(
            cli, "build_wallpaper", lambda cfg: built.append(cfg) or self.out
        ), mock.patch.object(
            cli,
            "_animated_apply",
            lambda path, cfg: applied.append((str(path), cfg)),
        ):
            handlers["rebuild"]()
        self.assertEqual(len(built), 1)
        self.assertEqual(applied[0][0], self.out)

    def test_toggle_watch_starts_and_stops_loop_thread(self):
        import threading as threading_mod

        from areamarker import watch as watch_mod
        from areamarker.tray import TrayResult

        _code, handlers = self.run_tray_with(TrayResult(True, "ok"))
        started = threading_mod.Event()
        seen = {}

        def fake_watch_loop(paths=None, on_change=None, interval=0.5,
                            debounce=1.0, stop_event=None, ignore=None,
                            on_error=None):
            seen["interval"] = interval
            started.set()
            stop_event.wait(5)
            return {}

        with mock.patch.object(watch_mod, "watch_loop", fake_watch_loop), \
             mock.patch.object(cli, "build_wallpaper", return_value=self.out), \
             mock.patch.object(cli, "_animated_apply"):
            handlers["toggle_watch"]()
            self.assertTrue(started.wait(5))
            self.assertEqual(seen["interval"], 0.25)
            handlers["toggle_watch"]()
            handlers["quit"]()


if __name__ == "__main__":
    unittest.main()
