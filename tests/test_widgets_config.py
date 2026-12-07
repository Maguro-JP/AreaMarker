"""widgets 節の設定まわり（config / settings / cli の配線）の試験。

areamarker.widgets は班Aの新規モジュールで、この試験の時点では
まだ存在しない場合がある。そのため default_widgets /
normalize_widgets（と cli 配線試験では load_widget_instances /
draw_widgets / default_plugin_dir）を持つ差し替えモジュールを
sys.modules に置いて試験する。本体コード側の import は全て
関数内の遅延 import になっていることが前提。

差し替えの normalize_widgets は契約の正規化形
{"id", "type", "enabled", "area", "rect", "interval", "options"}
に整える最小の実装で、本物の widgets モジュールの検証は
班Aの tests/test_widgets.py の担当。
"""

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import cli
from areamarker import config as config_mod
from areamarker import settings as settings_mod


def normalize_widgets(raw):
    """契約どおりの正規化をする差し替え実装。"""
    if not isinstance(raw, list):
        return []
    result = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        widget_id = entry.get("id")
        if not isinstance(widget_id, str) or not widget_id:
            widget_id = f"widget{index + 1}"
        widget_type = entry.get("type")
        if not isinstance(widget_type, str) or not widget_type:
            widget_type = "clock"
        enabled = entry.get("enabled")
        if not isinstance(enabled, bool):
            enabled = True
        area = entry.get("area")
        if not isinstance(area, str) or not area:
            area = None
        rect = entry.get("rect")
        if (
            isinstance(rect, (list, tuple))
            and len(rect) == 4
            and all(
                isinstance(v, (int, float)) and not isinstance(v, bool)
                for v in rect
            )
        ):
            rect = list(rect)
        else:
            rect = None
        interval = entry.get("interval")
        if (
            isinstance(interval, (int, float))
            and not isinstance(interval, bool)
            and interval > 0
        ):
            interval = float(interval)
        else:
            interval = None
        options = entry.get("options")
        if not isinstance(options, dict):
            options = {}
        result.append(
            {
                "id": widget_id,
                "type": widget_type,
                "enabled": enabled,
                "area": area,
                "rect": rect,
                "interval": interval,
                "options": dict(options),
            }
        )
    return result


def make_widgets_stub():
    """config / settings が使う関だけを持つ差し替えモジュール。"""
    mod = types.ModuleType("areamarker.widgets")
    mod.default_widgets = lambda: []
    mod.normalize_widgets = normalize_widgets
    return mod


class WidgetsStubTestCase(unittest.TestCase):
    """areamarker.widgets を差し替えて回す試験の土台。"""

    def setUp(self):
        self.widgets_stub = make_widgets_stub()
        patcher = mock.patch.dict(
            sys.modules, {"areamarker.widgets": self.widgets_stub}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.path = Path(self.tmpdir.name) / "areamarker.json"

    def write_config(self, data) -> Path:
        self.path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        return self.path


class ConfigWidgetsTest(WidgetsStubTestCase):
    def test_default_config_widgets_empty(self):
        self.assertEqual(config_mod.default_config()["widgets"], [])

    def test_load_config_without_widgets_section(self):
        self.write_config({"width": 800})
        cfg = config_mod.load_config(self.path)
        self.assertEqual(cfg["widgets"], [])
        self.assertEqual(config_mod.widgets_config(cfg), [])

    def test_load_config_normalizes_widgets(self):
        self.write_config(
            {
                "widgets": [
                    {
                        "id": "clock1",
                        "type": "clock",
                        "enabled": False,
                        "area": "時計",
                        "rect": [0, 0, 200, 80],
                        "interval": 2,
                        "options": {"format": "%H:%M"},
                    },
                    {"type": "plugin:hello", "options": "bad"},
                    "not-a-dict",
                    {"id": 42, "enabled": "yes", "interval": -1},
                ]
            }
        )
        cfg = config_mod.load_config(self.path)
        widgets = config_mod.widgets_config(cfg)
        self.assertEqual(len(widgets), 3)
        self.assertEqual(
            widgets[0],
            {
                "id": "clock1",
                "type": "clock",
                "enabled": False,
                "area": "時計",
                "rect": [0, 0, 200, 80],
                "interval": 2.0,
                "options": {"format": "%H:%M"},
            },
        )
        self.assertEqual(widgets[1]["type"], "plugin:hello")
        self.assertEqual(widgets[1]["options"], {})
        self.assertEqual(widgets[2]["id"], "widget4")
        self.assertTrue(widgets[2]["enabled"])
        self.assertIsNone(widgets[2]["interval"])

    def test_widgets_config_normalizes_plain_dict(self):
        widgets = config_mod.widgets_config(
            {"widgets": [{"id": "m1", "type": "memo"}]}
        )
        self.assertEqual(
            widgets,
            [
                {
                    "id": "m1",
                    "type": "memo",
                    "enabled": True,
                    "area": None,
                    "rect": None,
                    "interval": None,
                    "options": {},
                }
            ],
        )
        self.assertEqual(config_mod.widgets_config({}), [])
        self.assertEqual(config_mod.widgets_config({"widgets": "x"}), [])


class SettingsWidgetsTest(WidgetsStubTestCase):
    SAMPLE = [
        {
            "id": "clock1",
            "type": "clock",
            "enabled": True,
            "area": None,
            "rect": None,
            "interval": 1.0,
            "options": {},
        },
        {
            "id": "memo1",
            "type": "memo",
            "enabled": False,
            "area": "メモ",
            "rect": [10, 20, 300, 120],
            "interval": None,
            "options": {"text": "買い物"},
        },
    ]

    def test_default_settings_widgets_empty(self):
        self.assertEqual(settings_mod.default_settings()["widgets"], [])

    def test_load_settings_reads_widgets(self):
        self.write_config({"widgets": self.SAMPLE})
        settings = settings_mod.load_settings(self.path)
        self.assertEqual(settings["widgets"], self.SAMPLE)

    def test_save_and_load_round_trip(self):
        settings = settings_mod.default_settings()
        settings["widgets"] = [dict(entry) for entry in self.SAMPLE]
        settings_mod.save_settings(settings, self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["widgets"], self.SAMPLE)
        loaded = settings_mod.load_settings(self.path)
        self.assertEqual(loaded["widgets"], self.SAMPLE)

    def test_settings_to_config_includes_widgets(self):
        settings = settings_mod.default_settings()
        settings["widgets"] = [dict(entry) for entry in self.SAMPLE]
        cfg = settings_mod.settings_to_config(settings)
        self.assertEqual(cfg["widgets"], self.SAMPLE)

    def test_form_values_round_trip(self):
        settings = settings_mod.default_settings()
        settings["widgets"] = [dict(entry) for entry in self.SAMPLE]
        values = settings_mod.form_values(settings)
        self.assertIn("widgets", values)
        back = settings_mod.settings_from_form(values)
        self.assertEqual(back["widgets"], self.SAMPLE)

    def test_widgets_form_conversion_round_trip(self):
        form = settings_mod.widgets_form_values(self.SAMPLE)
        self.assertEqual(set(form), {"widgets_json"})
        parsed = json.loads(form["widgets_json"])
        self.assertEqual(parsed, self.SAMPLE)
        self.assertEqual(settings_mod.widgets_from_form(form), self.SAMPLE)

    def test_widgets_form_values_empty(self):
        form = settings_mod.widgets_form_values(None)
        self.assertEqual(json.loads(form["widgets_json"]), [])
        self.assertEqual(settings_mod.widgets_from_form(form), [])
        self.assertEqual(
            settings_mod.widgets_from_form({"widgets_json": ""}), []
        )
        self.assertEqual(settings_mod.widgets_from_form(None), [])
        self.assertEqual(settings_mod.widgets_from_form({}), [])

    def test_widgets_from_form_rejects_broken_json(self):
        with self.assertRaises(ValueError):
            settings_mod.widgets_from_form({"widgets_json": "{壊れた"})
        with self.assertRaises(ValueError):
            settings_mod.widgets_from_form(
                {"widgets_json": '{"id": "x"}'}
            )

    def test_settings_from_form_rejects_broken_widgets_json(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["widgets"] = {"widgets_json": "[}"}
        with self.assertRaises(ValueError):
            settings_mod.settings_from_form(values)

    def test_add_remove_toggle_widget(self):
        widgets = settings_mod.add_widget([], "clock")
        self.assertEqual(len(widgets), 1)
        self.assertEqual(widgets[0]["id"], "clock")
        self.assertEqual(widgets[0]["type"], "clock")
        widgets = settings_mod.add_widget(widgets, "clock")
        self.assertEqual(widgets[1]["id"], "clock2")
        widgets = settings_mod.add_widget(widgets, "plugin", "hello")
        self.assertEqual(widgets[2]["type"], "plugin:hello")
        self.assertEqual(widgets[2]["id"], "hello")
        with self.assertRaises(ValueError):
            settings_mod.add_widget(widgets, "plugin", "  ")
        with self.assertRaises(ValueError):
            settings_mod.add_widget(widgets, "unknown")
        widgets = settings_mod.set_widget_enabled(widgets, "clock", False)
        self.assertFalse(widgets[0]["enabled"])
        self.assertTrue(widgets[1]["enabled"])
        widgets = settings_mod.remove_widget(widgets, "clock2")
        self.assertEqual(
            [entry["id"] for entry in widgets], ["clock", "hello"]
        )


class FakeImage:
    """render_wallpaper の返り値の代わり。save で実際にファイルを書く。"""

    def __init__(self):
        self.saved_to = None

    def save(self, path):
        self.saved_to = str(path)
        with open(path, "wb") as fh:
            fh.write(b"fake-png")


class CliWidgetsWiringTest(WidgetsStubTestCase):
    """build_wallpaper が widget_layer を style に入れる配線の試験。"""

    def setUp(self):
        super().setUp()
        self.calls = []
        self.render_configs = []
        self.image = FakeImage()

        scan_mod = types.ModuleType("areamarker.scan")
        areas_mod = types.ModuleType("areamarker.areas")
        render_mod = types.ModuleType("areamarker.render")

        scan_mod.scan_desktop = lambda: [{"name": "a.txt"}]
        areas_mod.group_items = lambda items: {"エリア": list(items)}
        areas_mod.DEFAULT_AREAS = (
            types.SimpleNamespace(name="アプリ", color=(64, 128, 255)),
        )

        def render_wallpaper(groups, width, height, config=None):
            self.render_configs.append(config)
            return self.image

        render_mod.render_wallpaper = render_wallpaper

        widgets_mod = self.widgets_stub
        self.plugin_dir = Path(self.tmpdir.name) / "cfg" / "widgets"

        def default_plugin_dir(config_path=None):
            self.calls.append(("plugin_dir", config_path))
            return self.plugin_dir

        def load_widget_instances(specs, plugin_dirs=()):
            self.calls.append(("load", specs, plugin_dirs))
            return ["loaded-instance"]

        def draw_widgets(image, loaded, area_rects, now=None):
            self.calls.append(("draw", image, loaded, area_rects))
            return []

        widgets_mod.default_plugin_dir = default_plugin_dir
        widgets_mod.load_widget_instances = load_widget_instances
        widgets_mod.draw_widgets = draw_widgets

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

        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.base_config = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {},
        }

    def test_widget_layer_added_and_draws(self):
        cfg = dict(self.base_config)
        cfg["widgets"] = [{"id": "clock1", "type": "clock"}]
        result = cli.build_wallpaper(cfg)
        self.assertEqual(str(result), self.out)
        style = self.render_configs[-1]
        self.assertIn("widget_layer", style)
        layer = style["widget_layer"]
        self.assertTrue(callable(layer))
        rects = {"エリア": (0, 0, 100, 50)}
        returned = layer(self.image, rects)
        self.assertIs(returned, self.image)
        kinds = [call[0] for call in self.calls]
        self.assertEqual(kinds, ["plugin_dir", "load", "draw"])
        load_call = self.calls[1]
        self.assertEqual(load_call[1][0]["id"], "clock1")
        self.assertEqual(load_call[2], (self.plugin_dir,))
        draw_call = self.calls[2]
        self.assertIs(draw_call[1], self.image)
        self.assertEqual(draw_call[2], ["loaded-instance"])
        self.assertEqual(draw_call[3], rects)

    def test_no_widget_layer_when_widgets_empty(self):
        for cfg in (
            dict(self.base_config),
            dict(self.base_config, widgets=[]),
        ):
            cli.build_wallpaper(cfg)
            self.assertNotIn("widget_layer", self.render_configs[-1])

    def test_widget_layer_swallows_load_failure(self):
        def failing_load(specs, plugin_dirs=()):
            raise RuntimeError("プラグインの読み込みに失敗")

        self.widgets_stub.load_widget_instances = failing_load
        layer = cli._make_widget_layer(
            {"widgets": [{"id": "x", "type": "plugin:bad"}]}
        )
        # 例外にならず、画像がそのまま返る（警告表示のみ）。
        self.assertIs(layer(self.image, {}), self.image)


if __name__ == "__main__":
    unittest.main()
