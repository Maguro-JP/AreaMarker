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

# 一部のモジュールを差し替える前に、それを使う側を本物で読み込んでおく。
from areamarker import cli, positions, widgets  # noqa: F401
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
    """watch は壁紙の設定を変えずに、設定の表示を始めて見張る。"""

    def run_watch(self, session):
        seen = {}

        def watch_loop(**options):
            seen.update(options)

        config = {"watch_interval": 0.25}
        with mock.patch.object(cli, "load_config", return_value=config), \
             mock.patch.object(cli, "set_wallpaper") as set_wallpaper, \
             mock.patch.object(cli, "_current_groups", return_value=[]), \
             mock.patch("areamarker.livewall.LiveWallpaper",
                        return_value=session), \
             mock.patch("areamarker.watch.watch_loop", watch_loop), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(["watch"])
        set_wallpaper.assert_not_called()
        return code, seen, output.getvalue()

    def test_follows_the_desktop_at_the_saved_interval(self):
        session = mock.Mock()
        session.run.return_value = types.SimpleNamespace(ok=True, message="終わり")
        code, seen, output = self.run_watch(session)
        self.assertEqual(code, 0)
        self.assertEqual(seen["interval"], 0.25)
        self.assertTrue(seen["stop_event"].is_set())
        self.assertIn("エリアの表示を始めます", output)

    def test_failure_gives_the_reason_and_exit_1(self):
        session = mock.Mock()
        session.run.return_value = types.SimpleNamespace(
            ok=False, message="対応していません")
        code, _seen, output = self.run_watch(session)
        self.assertEqual(code, 1)
        self.assertIn("対応していません", output)


class PositionedBuildTest(PipelineTest):
    """自由配置: アイコンの位置が読める場合は位置に合わせたエリアを、
    読めない場合は種類別のエリアに落ちることを確かめる。"""

    def test_positioned_groups_are_used_when_positions_readable(self):
        from areamarker import positions as positions_mod
        from areamarker.monitors import Monitor

        screen = Monitor(0, 0, 1920, 1080, primary=True)
        fake_positions = [
            {"name": "a.txt", "x": 0, "y": 0},
            {"name": "b.lnk", "x": 40, "y": 0},
        ]
        with mock.patch.object(
            positions_mod, "read_icon_positions", return_value=fake_positions
        ), mock.patch(
            "areamarker.monitors.list_monitors", return_value=[screen]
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
        # 動かない画像には、丸い泡を描かない。
        self.assertNotIn("bubbles", rect_groups[0])

    def test_desktop_gets_bubbles_of_the_chosen_shape(self):
        from areamarker.monitors import Monitor

        icons = mock.Mock(**{"for_update.return_value": [
            {"name": f"{n}.txt", "x": 100 * (n % 2), "y": 100 * (n // 2)}
            for n in range(4)]})
        with mock.patch("areamarker.monitors.list_monitors",
                        return_value=[Monitor(0, 0, 1920, 1080, primary=True)]):
            for shape, count in (("round", 1), ("each", 4), ("frame", None)):
                group, = cli._positioned_groups(
                    [], {}, {"bubble_shape": shape}, icons=icons)
                made = group.get("bubbles")
                self.assertEqual(made and len(made.bubbles), count)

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
            lambda path=None, **_: seen.setdefault("path", path),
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
            lambda path=None, **_: seen.setdefault("path", path),
        ):
            code = cli.main(["--config", "my.json", "settings"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["path"], "my.json")

    def test_settings_failure_gives_exit_1(self):
        from areamarker import settings as settings_mod

        def broken(path=None, **_):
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


if __name__ == "__main__":
    unittest.main()
