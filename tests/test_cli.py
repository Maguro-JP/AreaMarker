"""cli.py の試験。scan / areas / render は差し替え (モック) で流れを確かめる。"""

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

    def test_build_wallpaper_runs_pipeline_in_order(self):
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

    def test_build_without_config_uses_screen_size(self):
        cfg = {"width": None, "height": None, "output": self.out, "colors": {}}
        with mock.patch.object(cli, "screen_size", return_value=(1600, 900)):
            cli.build_wallpaper(cfg)
        kind, groups, width, height = self.calls[2]
        self.assertEqual((width, height), (1600, 900))


if __name__ == "__main__":
    unittest.main()
