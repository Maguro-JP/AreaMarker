"""Tests for areamarker.widgets (engine) and the render hook."""

import tempfile
import unittest
from modulefinder import ModuleFinder
from datetime import datetime
from pathlib import Path

from PIL import Image

from areamarker.render import render_wallpaper
from areamarker.widgets import (
    WidgetInstance,
    default_plugin_dir,
    default_widgets,
    discover_plugins,
    draw_widgets,
    load_widget_instances,
    min_refresh_interval,
    normalize_widgets,
)

GOOD_PLUGIN = '''
WIDGET_NAME = "テスト"
DEFAULT_INTERVAL = 5.0
DEFAULT_OPTIONS = {"greeting": "hello", "size": 20}


def draw(ctx):
    ctx.draw.rectangle(ctx.rect, fill=(10, 200, 10))
    ctx.text((ctx.rect[0] + 4, ctx.rect[1] + 4),
             ctx.options["greeting"], size=ctx.options["size"])
'''

BAD_PLUGIN = '''
def draw(ctx):
    raise RuntimeError("boom-テスト")
'''

NO_DRAW_PLUGIN = '''
VALUE = 42
'''


def write_plugin(folder, name, source):
    path = Path(folder) / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    return path


def dummy_instance(spec, draw=None, error=None, interval=60.0):
    return WidgetInstance(spec=spec, draw=draw, error=error,
                          interval=interval,
                          options=dict(spec.get("options") or {}))


def fill_draw(color):
    def draw(ctx):
        ctx.draw.rectangle(ctx.rect, fill=color)
    return draw


class NormalizeWidgetsTest(unittest.TestCase):
    def test_default_widgets_is_empty_list(self):
        self.assertEqual(default_widgets(), [])
        self.assertIsNot(default_widgets(), default_widgets())

    def test_non_list_input(self):
        self.assertEqual(normalize_widgets(None), [])
        self.assertEqual(normalize_widgets({"type": "clock"}), [])
        self.assertEqual(normalize_widgets("clock"), [])

    def test_full_entry(self):
        raw = [{"id": "a", "type": "clock", "enabled": False,
                "area": "仕事", "rect": [1, 2, 30, 40],
                "interval": 2, "options": {"x": 1}}]
        (entry,) = normalize_widgets(raw)
        self.assertEqual(entry, {"id": "a", "type": "clock",
                                 "enabled": False, "area": "仕事",
                                 "rect": [1, 2, 30, 40],
                                 "interval": 2.0, "options": {"x": 1}})

    def test_id_generated_from_type_and_sequence(self):
        raw = [{"type": "clock"}, {"type": "plugin:hello"}]
        entries = normalize_widgets(raw)
        self.assertEqual(entries[0]["id"], "clock-1")
        self.assertEqual(entries[1]["id"], "plugin-hello-2")

    def test_duplicate_ids_are_made_unique(self):
        raw = [{"id": "x", "type": "clock"}, {"id": "x", "type": "memo"}]
        entries = normalize_widgets(raw)
        self.assertEqual([e["id"] for e in entries], ["x", "x-2"])

    def test_bad_entries_dropped_and_values_fall_back(self):
        raw = [
            "not-a-dict",
            {"enabled": True},                      # no type -> dropped
            {"type": "  "},                         # blank type -> dropped
            {"type": "clock", "enabled": "yes", "area": 3,
             "rect": [0, 0, 0, 10], "interval": -1, "options": [1]},
        ]
        entries = normalize_widgets(raw)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["type"], "clock")
        self.assertIs(entry["enabled"], True)
        self.assertIsNone(entry["area"])
        self.assertIsNone(entry["rect"])
        self.assertIsNone(entry["interval"])
        self.assertEqual(entry["options"], {})

    def test_rect_must_have_four_numbers(self):
        raw = [{"type": "clock", "rect": [0, 0, 10]},
               {"type": "clock", "rect": ["a", 0, 10, 10]},
               {"type": "clock", "rect": [0.4, 0.6, 10.2, 9.8]}]
        entries = normalize_widgets(raw)
        self.assertIsNone(entries[0]["rect"])
        self.assertIsNone(entries[1]["rect"])
        self.assertEqual(entries[2]["rect"], [0, 1, 10, 10])


class PluginDiscoveryTest(unittest.TestCase):
    def test_default_plugin_dir(self):
        self.assertEqual(default_plugin_dir(),
                         Path.cwd() / "widgets")
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "areamarker.json"
            config.write_text("{}", encoding="utf-8")
            self.assertEqual(default_plugin_dir(config),
                             Path(tmp) / "widgets")
            self.assertEqual(default_plugin_dir(tmp),
                             Path(tmp) / "widgets")

    def test_discover_plugins(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "alpha", GOOD_PLUGIN)
            write_plugin(tmp, "beta", GOOD_PLUGIN)
            (Path(tmp) / "notes.txt").write_text("x", encoding="utf-8")
            (Path(tmp) / "__init__.py").write_text("", encoding="utf-8")
            found = discover_plugins(tmp)
            self.assertEqual(sorted(found), ["alpha", "beta"])
            self.assertTrue(found["alpha"].endswith("alpha.py"))

    def test_discover_plugins_missing_folder(self):
        self.assertEqual(discover_plugins("/no/such/folder/xyz"), {})


class LoadWidgetInstancesTest(unittest.TestCase):
    def test_plugin_loads_with_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "good", GOOD_PLUGIN)
            specs = normalize_widgets(
                [{"type": "plugin:good", "options": {"greeting": "hi"}}])
            (instance,) = load_widget_instances(specs, plugin_dirs=[tmp])
            self.assertIsNone(instance.error)
            self.assertTrue(callable(instance.draw))
            # spec interval is None -> plugin DEFAULT_INTERVAL wins
            self.assertEqual(instance.interval, 5.0)
            # DEFAULT_OPTIONS merged, spec options win
            self.assertEqual(instance.options,
                             {"greeting": "hi", "size": 20})

    def test_spec_interval_overrides_plugin_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "good", GOOD_PLUGIN)
            specs = normalize_widgets(
                [{"type": "plugin:good", "interval": 2.5}])
            (instance,) = load_widget_instances(specs, plugin_dirs=[tmp])
            self.assertEqual(instance.interval, 2.5)

    def test_missing_plugin_recorded_not_raised(self):
        specs = normalize_widgets([{"type": "plugin:ghost"}])
        (instance,) = load_widget_instances(specs, plugin_dirs=[])
        self.assertIsNone(instance.draw)
        self.assertIsNotNone(instance.error)
        self.assertIn("ghost", instance.error)

    def test_plugin_without_draw_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "nodraw", NO_DRAW_PLUGIN)
            specs = normalize_widgets([{"type": "plugin:nodraw"}])
            (instance,) = load_widget_instances(specs, plugin_dirs=[tmp])
            self.assertIsNone(instance.draw)
            self.assertIn("draw", instance.error)

    def test_plugin_import_error_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "broken", "raise ValueError('import-ng')\n")
            specs = normalize_widgets([{"type": "plugin:broken"}])
            (instance,) = load_widget_instances(specs, plugin_dirs=[tmp])
            self.assertIsNone(instance.draw)
            self.assertIn("import-ng", instance.error)

    def test_unknown_type_recorded(self):
        specs = normalize_widgets([{"type": "nosuchtype"}])
        (instance,) = load_widget_instances(specs)
        self.assertIsNone(instance.draw)
        self.assertIsNotNone(instance.error)


class DrawWidgetsTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 10, 30, 0)

    def test_rect_placement(self):
        spec = normalize_widgets(
            [{"type": "clock", "rect": [10, 20, 110, 80]}])[0]
        instance = dummy_instance(spec, draw=fill_draw((200, 0, 0)))
        image = Image.new("RGB", (400, 300), (0, 0, 0))
        (result,) = draw_widgets(image, [instance], {}, now=self.now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["rect"], (10, 20, 110, 80))
        self.assertEqual(image.getpixel((50, 50)), (200, 0, 0))

    def test_area_placement_is_inside_area_rect(self):
        spec = normalize_widgets([{"type": "clock", "area": "仕事"}])[0]
        instance = dummy_instance(spec, draw=fill_draw((0, 200, 0)))
        image = Image.new("RGB", (800, 600), (0, 0, 0))
        (result,) = draw_widgets(image, [instance],
                                 {"仕事": (100, 100, 500, 400)},
                                 now=self.now)
        self.assertTrue(result["ok"])
        x0, y0, x1, y1 = result["rect"]
        self.assertGreater(x0, 100)
        self.assertGreater(y0, 100)
        self.assertLess(x1, 500)
        self.assertLess(y1, 400)
        self.assertEqual(image.getpixel((300, 250)), (0, 200, 0))

    def test_default_placement_stacks_bottom_right(self):
        specs = normalize_widgets([{"type": "clock"}, {"type": "memo"}])
        instances = [dummy_instance(s, draw=fill_draw((0, 0, 200)))
                     for s in specs]
        image = Image.new("RGB", (1280, 720), (0, 0, 0))
        results = draw_widgets(image, instances, {}, now=self.now)
        self.assertTrue(all(r["ok"] for r in results))
        first, second = results[0]["rect"], results[1]["rect"]
        # both hug the right and bottom edges as one stack
        self.assertEqual(first[2], 1280 - 24)
        self.assertEqual(second[2], 1280 - 24)
        self.assertEqual(second[3], 720 - 24)
        # second is below the first
        self.assertGreaterEqual(second[1], first[3])

    def test_disabled_widget_not_drawn(self):
        spec = normalize_widgets(
            [{"type": "clock", "enabled": False,
              "rect": [0, 0, 50, 50]}])[0]
        instance = dummy_instance(spec, draw=fill_draw((200, 0, 0)))
        image = Image.new("RGB", (200, 200), (0, 0, 0))
        (result,) = draw_widgets(image, [instance], {}, now=self.now)
        self.assertTrue(result["skipped"])
        self.assertEqual(image.getpixel((25, 25)), (0, 0, 0))

    def test_raising_plugin_becomes_error_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_plugin(tmp, "bad", BAD_PLUGIN)
            specs = normalize_widgets(
                [{"type": "plugin:bad", "rect": [0, 0, 300, 120]},
                 {"type": "plugin:bad", "rect": [0, 150, 300, 270]}])
            loaded = load_widget_instances(specs, plugin_dirs=[tmp])
            image = Image.new("RGB", (400, 300), (0, 0, 0))
            results = draw_widgets(image, loaded, {}, now=self.now)
            self.assertEqual(len(results), 2)
            for result in results:
                self.assertFalse(result["ok"])
                self.assertIn("boom-テスト", result["error"])
            # the error box was painted (red-ish border/fill)
            pixel = image.getpixel((150, 1))
            self.assertGreater(pixel[0], 100)
            self.assertLess(pixel[1], 100)

    def test_load_failure_draws_error_display(self):
        specs = normalize_widgets(
            [{"type": "plugin:ghost", "rect": [0, 0, 300, 120]}])
        loaded = load_widget_instances(specs, plugin_dirs=[])
        image = Image.new("RGB", (400, 300), (0, 0, 0))
        (result,) = draw_widgets(image, loaded, {}, now=self.now)
        self.assertFalse(result["ok"])
        self.assertIsNotNone(result["error"])
        pixel = image.getpixel((150, 1))
        self.assertGreater(pixel[0], 100)

    def test_context_contents(self):
        seen = {}

        def draw(ctx):
            seen.update(rect=ctx.rect, width=ctx.width,
                        height=ctx.height, now=ctx.now,
                        options=ctx.options, wid=ctx.widget_id,
                        wtype=ctx.widget_type)
            font = ctx.font(18, bold=True)
            self.assertIsNotNone(font)
            ctx.log("テスト記録")

        spec = normalize_widgets(
            [{"id": "ctx1", "type": "memo", "rect": [10, 10, 210, 110],
              "options": {"text": "x"}}])[0]
        instance = dummy_instance(spec, draw=draw)
        image = Image.new("RGB", (400, 300), (0, 0, 0))
        (result,) = draw_widgets(image, [instance], {}, now=self.now)
        self.assertTrue(result["ok"], result)
        self.assertEqual(seen["rect"], (10, 10, 210, 110))
        self.assertEqual((seen["width"], seen["height"]), (200, 100))
        self.assertEqual(seen["now"], self.now)
        self.assertEqual(seen["options"], {"text": "x"})
        self.assertEqual(seen["wid"], "ctx1")
        self.assertEqual(seen["wtype"], "memo")


class MinRefreshIntervalTest(unittest.TestCase):
    def test_min_of_enabled_loaded(self):
        specs = normalize_widgets([
            {"type": "clock", "interval": 5},
            {"type": "memo", "interval": 2},
            {"type": "memo", "interval": 1, "enabled": False},
        ])
        loaded = [
            dummy_instance(specs[0], draw=fill_draw((0, 0, 0)),
                           interval=5.0),
            dummy_instance(specs[1], draw=fill_draw((0, 0, 0)),
                           interval=2.0),
            dummy_instance(specs[2], draw=fill_draw((0, 0, 0)),
                           interval=1.0),
        ]
        self.assertEqual(min_refresh_interval(loaded), 2.0)

    def test_none_when_nothing_qualifies(self):
        specs = normalize_widgets([{"type": "plugin:ghost"}])
        loaded = load_widget_instances(specs, plugin_dirs=[])
        self.assertIsNone(min_refresh_interval(loaded))
        self.assertIsNone(min_refresh_interval([]))


class RenderHookTest(unittest.TestCase):
    def groups(self):
        return [
            {"area": {"name": "Work", "color": "#4287f5"},
             "items": ["a.txt"], "rect": [10, 10, 300, 200]},
            {"area": {"name": "Games", "color": "#34c77b"},
             "items": ["g.lnk"]},
        ]

    def test_widget_layer_called_with_area_rects(self):
        calls = []

        def layer(image, area_rects):
            calls.append((image, dict(area_rects)))
            from PIL import ImageDraw
            ImageDraw.Draw(image).rectangle([0, 0, 5, 5],
                                            fill=(255, 0, 0))

        img = render_wallpaper(self.groups(), 800, 600,
                               config={"widget_layer": layer})
        self.assertEqual(len(calls), 1)
        image_arg, area_rects = calls[0]
        self.assertIs(image_arg, img)
        self.assertEqual(set(area_rects), {"Work", "Games"})
        self.assertEqual(area_rects["Work"], (10, 10, 300, 200))
        for rect in area_rects.values():
            self.assertEqual(len(rect), 4)
        self.assertEqual(img.getpixel((2, 2)), (255, 0, 0))

    def test_widget_layer_not_called_for_empty(self):
        calls = []
        render_wallpaper([], 800, 600,
                         config={"widget_layer":
                                 lambda image, rects: calls.append(rects)})
        self.assertEqual(calls, [])

    def test_no_hook_keeps_legacy_output(self):
        plain = render_wallpaper(self.groups(), 800, 600)
        with_none = render_wallpaper(self.groups(), 800, 600,
                                     config={"widget_layer": None})
        self.assertEqual(plain.tobytes(), with_none.tobytes())


class SamplePluginsTest(unittest.TestCase):
    def test_examples_load_and_draw(self):
        examples = Path(__file__).resolve().parent.parent / "examples" \
            / "widgets"
        self.assertTrue((examples / "hello.py").is_file())
        self.assertTrue((examples / "countdown.py").is_file())
        specs = normalize_widgets([
            {"type": "plugin:hello", "rect": [0, 0, 360, 140],
             "options": {"name": "テスト"}},
            {"type": "plugin:countdown", "rect": [0, 160, 360, 300],
             "options": {"target": "2999-01-01", "label": "遠い日"}},
        ])
        loaded = load_widget_instances(specs, plugin_dirs=[examples])
        for instance in loaded:
            self.assertIsNone(instance.error, instance.error)
        image = Image.new("RGB", (400, 340), (0, 0, 0))
        results = draw_widgets(image, loaded, {},
                               now=datetime(2026, 12, 7, 9, 0, 0))
        self.assertTrue(all(r["ok"] for r in results), results)


class PackagingTests(unittest.TestCase):
    def test_builtin_widgets_are_found_by_static_analysis(self):
        # PyInstaller は import 文だけを読んで exe に入れる物を決める。
        # 同じ読み方で見つからなければ、exe から組み込みの分が抜ける。
        import areamarker

        package = Path(areamarker.__file__).parent
        finder = ModuleFinder([str(package.parent)])
        finder.import_hook("areamarker.widgets")
        self.assertIn("areamarker.builtin_widgets", finder.modules)


if __name__ == "__main__":
    unittest.main()
