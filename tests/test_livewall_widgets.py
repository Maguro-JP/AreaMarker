"""デスクトップの表示に載せるウィジェットの試験。

時計・カレンダー・メモ・システム情報が、描き直すたびに新しい時刻・日付へ
変わることを、描いた結果の比較で確かめる。
"""

import unittest
from datetime import datetime

from PIL import Image, ImageChops

from areamarker import cli
from areamarker.animated_effects import ScreenLayout, widget_tiles
from areamarker.monitors import Monitor
from areamarker.render import area_rects
from areamarker.widgets import (
    WidgetInstance,
    draw_widgets,
    load_widget_instances,
    normalize_widgets,
)

SPECS = [
    {"type": "clock"},
    {"type": "calendar"},
    {"type": "sysinfo"},
    {"type": "memo", "options": {"text": "買い物メモ"}},
]

T1 = datetime(2026, 12, 8, 10, 30, 45)
T2 = datetime(2026, 12, 9, 23, 59, 59)


def _draw(loaded, now):
    """主モニターへ描いたウィジェットの層と、1 つずつの結果。"""
    layout = ScreenLayout.from_monitors([Monitor(0, 0, 800, 600, primary=True)], {})
    drawn = []

    def layer(image, area_rects):
        drawn.extend((image, draw_widgets(image, loaded, area_rects, now=now)))

    assert widget_tiles(layer, [], layout, {})
    return drawn


def _rect_of(results, widget_type):
    for result in results:
        if result["type"] == widget_type:
            return result["rect"]
    raise AssertionError(f"{widget_type} の結果がありません")


def _crop(image, rect):
    return image.crop(tuple(int(v) for v in rect))


def _diff_bbox(a, b):
    return ImageChops.difference(
        a.convert("RGBA"), b.convert("RGBA")
    ).getbbox()


class WidgetRefreshTest(unittest.TestCase):
    """描き直すたびに、4 つのウィジェットがその時刻の表示になること。"""

    def setUp(self):
        self.loaded = load_widget_instances(SPECS, plugin_dirs=())

    def test_all_four_widgets_draw_ok(self):
        _image, results = _draw(self.loaded, T1)
        self.assertEqual(
            [r["type"] for r in results],
            ["clock", "calendar", "sysinfo", "memo"],
        )
        for result in results:
            self.assertTrue(result["ok"], result)
            self.assertIsNotNone(result["rect"])

    def test_clock_and_calendar_follow_the_time(self):
        first, results1 = _draw(self.loaded, T1)
        second, results2 = _draw(self.loaded, T2)
        for wtype in ("clock", "calendar"):
            self.assertIsNotNone(_diff_bbox(
                _crop(first, _rect_of(results1, wtype)),
                _crop(second, _rect_of(results2, wtype)),
            ), f"{wtype} が更新されていません")
        # メモは時刻に依存しないので、同じ表示のまま（配置も不変）。
        self.assertEqual(
            _rect_of(results1, "memo"), _rect_of(results2, "memo"))
        self.assertIsNone(_diff_bbox(
            _crop(first, _rect_of(results1, "memo")),
            _crop(second, _rect_of(results2, "memo"))))
        # システム情報は描けている（中身は実機の状態次第）。
        region = _crop(second, _rect_of(results2, "sysinfo"))
        self.assertGreater(region.getchannel("A").getextrema()[1], 0)

    def test_failing_widget_does_not_stop_others(self):
        def boom(_ctx):
            raise RuntimeError("わざと失敗させる")

        bad_spec = normalize_widgets(
            [{"type": "memo", "id": "bad-1", "rect": [8, 8, 360, 120]}]
        )[0]
        bad = WidgetInstance(spec=bad_spec, draw=boom, interval=60.0)
        for now in (T1, T2):
            _image, results = _draw([*self.loaded, bad], now)
            by_id = {r["id"]: r for r in results}
            self.assertIsNotNone(by_id.pop("bad-1")["error"])
            self.assertTrue(all(r["ok"] for r in by_id.values()))


class AreaRectsTest(unittest.TestCase):
    GROUPS = [
        {"name": "Work", "color": "#4287f5", "items": ["a.txt"],
         "rect": [40, 30, 300, 200]},
        {"name": "Games", "color": "#34c77b", "items": ["g.lnk"]},
    ]

    def test_explicit_rect_is_used(self):
        rects = area_rects(self.GROUPS, 800, 600)
        self.assertEqual(rects["Work"], (40, 30, 300, 200))
        self.assertIn("Games", rects)


class CliWiringTest(unittest.TestCase):
    def test_no_widgets_no_args(self):
        self.assertEqual(cli._live_widget_args({}), {})
        self.assertIsNone(cli._widget_refresh_interval({}))

    def test_args_include_layer_and_min_interval(self):
        cfg = {"widgets": SPECS}
        args = cli._live_widget_args(cfg)
        self.assertTrue(callable(args["widget_layer"]))
        # 時計の既定が 1 秒なので、最小間隔は 1.0 になる。
        self.assertEqual(args["widget_interval"], 1.0)

    def test_cli_layer_accepts_now(self):
        cfg = {"widgets": [{"type": "clock"}]}
        layer = cli._make_widget_layer(cfg)
        image = Image.new("RGBA", (800, 600), (0, 0, 0, 0))
        out = layer(image, {}, now=T1)
        self.assertIs(out, image)
        self.assertGreater(image.getchannel("A").getextrema()[1], 0)


if __name__ == "__main__":
    unittest.main()
