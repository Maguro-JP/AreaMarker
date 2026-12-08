"""ライブ壁紙のウィジェット自動更新の試験。

タイマーの合図（LiveWallpaper._on_widget_timer、WM_TIMER の
_TIMER_WIDGETS が呼ぶ入口）を模して、時計・カレンダー・メモ・
システム情報の 4 ウィジェットの表示が、手動操作なしに新しい
時刻・日付へ更新されることを描画結果の比較で確かめる。

Windows の実機表示は対象外（この環境ではセッションを開始できない
ため、層の作り直しと合成という純粋な部分で確かめる）。
"""

import unittest
from datetime import datetime

from PIL import Image, ImageChops

from areamarker import cli, livewall, video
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


def _make_layer(loaded, now_cell, captured):
    """draw_widgets を使う widget_layer（now はセルで差し替える）。"""

    def layer(image, area_rects, now=None):
        results = draw_widgets(
            image, loaded, area_rects, now=now_cell["now"]
        )
        captured.append(results)
        return image

    return layer


def _session(loaded, now_cell, captured, **kwargs):
    return livewall.LiveWallpaper(
        "movie.mp4",
        groups=[],
        config=None,
        monitors=[(0, 0, 800, 600)],
        widget_layer=_make_layer(loaded, now_cell, captured),
        widget_interval=1.0,
        **kwargs,
    )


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


class TimerRefreshTest(unittest.TestCase):
    """タイマーの合図で 4 ウィジェットの表示が更新されること。"""

    def setUp(self):
        self.loaded = load_widget_instances(SPECS, plugin_dirs=())
        self.now_cell = {"now": T1}
        self.captured = []
        self.session = _session(self.loaded, self.now_cell, self.captured)

    def test_all_four_widgets_draw_ok(self):
        image = self.session.refresh_widgets()
        self.assertIsNotNone(image)
        results = self.captured[-1]
        self.assertEqual(
            [r["type"] for r in results],
            ["clock", "calendar", "sysinfo", "memo"],
        )
        for result in results:
            self.assertTrue(result["ok"], result)
            self.assertIsNotNone(result["rect"])

    def test_timer_signal_updates_clock_and_calendar(self):
        first = self.session.refresh_widgets()
        results1 = self.captured[-1]

        # タイマーの合図を模す: 時刻を進めて合図の入口を呼ぶ。
        self.now_cell["now"] = T2
        self.session._on_widget_timer()
        second = self.session._widget_image
        results2 = self.captured[-1]

        self.assertIsNotNone(second)
        self.assertIsNot(first, second)
        # 全体として表示が変わっている。
        self.assertIsNotNone(_diff_bbox(first, second))
        # 時計とカレンダーは新しい時刻・日付を示す（描画が変わる）。
        for wtype in ("clock", "calendar"):
            crop1 = _crop(first, _rect_of(results1, wtype))
            crop2 = _crop(second, _rect_of(results2, wtype))
            self.assertIsNotNone(
                _diff_bbox(crop1, crop2), f"{wtype} が更新されていません"
            )
        # メモは時刻に依存しないので、同じ表示のまま（配置も不変）。
        memo1 = _crop(first, _rect_of(results1, "memo"))
        memo2 = _crop(second, _rect_of(results2, "memo"))
        self.assertIsNone(_diff_bbox(memo1, memo2))
        self.assertEqual(
            _rect_of(results1, "memo"), _rect_of(results2, "memo")
        )
        # システム情報は両回とも描けている（中身は実機の状態次第）。
        sysinfo_rect = _rect_of(results2, "sysinfo")
        region = _crop(second, sysinfo_rect)
        self.assertGreater(region.getchannel("A").getextrema()[1], 0)

    def test_failing_widget_does_not_stop_others(self):
        def boom(_ctx):
            raise RuntimeError("わざと失敗させる")

        bad_spec = normalize_widgets(
            [{"type": "memo", "id": "bad-1", "rect": [8, 8, 360, 120]}]
        )[0]
        bad = WidgetInstance(spec=bad_spec, draw=boom, interval=60.0)
        loaded = list(self.loaded) + [bad]
        now_cell = {"now": T1}
        captured = []
        session = _session(loaded, now_cell, captured)

        image = session.refresh_widgets()
        self.assertIsNotNone(image)
        results = captured[-1]
        by_id = {r["id"]: r for r in results}
        self.assertIsNotNone(by_id["bad-1"]["error"])
        for result in results:
            if result["id"] != "bad-1":
                self.assertTrue(result["ok"], result)
        # 失敗した後もタイマーの合図で残りは更新され続ける。
        now_cell["now"] = T2
        session._on_widget_timer()
        self.assertIsNotNone(session._widget_image)
        self.assertTrue(
            all(r["ok"] for r in captured[-1] if r["id"] != "bad-1")
        )


class RefreshIntervalTest(unittest.TestCase):
    def test_no_layer_means_no_timer(self):
        session = livewall.LiveWallpaper("movie.mp4")
        self.assertIsNone(session.widget_refresh_interval())
        self.assertIsNone(session.refresh_widgets())

    def test_explicit_interval_wins(self):
        session = livewall.LiveWallpaper(
            "movie.mp4", widget_layer=lambda i, r: i, widget_interval=2.5
        )
        self.assertEqual(session.widget_refresh_interval(), 2.5)

    def test_default_interval_when_unspecified(self):
        session = livewall.LiveWallpaper(
            "movie.mp4", widget_layer=lambda i, r: i
        )
        self.assertEqual(session.widget_refresh_interval(), 60.0)


class LayerCallShapeTest(unittest.TestCase):
    """now を受けない 2 引数の widget_layer でも描けること。"""

    def test_two_argument_layer(self):
        calls = []

        def layer(image, area_rects):
            calls.append((image.size, dict(area_rects)))
            draw = image.load()
            draw[0, 0] = (255, 0, 0, 255)
            return image

        session = livewall.LiveWallpaper(
            "movie.mp4", groups=[], monitors=[(0, 0, 320, 240)],
            widget_layer=layer, widget_interval=1.0,
        )
        image = session.refresh_widgets(now=T1)
        self.assertIsNotNone(image)
        self.assertEqual(image.size, (320, 240))
        self.assertEqual(calls[0][0], (320, 240))


class CompositeHelpersTest(unittest.TestCase):
    def test_composite_widget_layer(self):
        base = Image.new("RGB", (100, 80), (10, 20, 30))
        layer = Image.new("RGBA", (100, 80), (0, 0, 0, 0))
        for x in range(10, 30):
            for y in range(10, 30):
                layer.putpixel((x, y), (255, 0, 0, 255))
        out = livewall.composite_widget_layer(base, layer)
        self.assertEqual(out.getpixel((20, 20)), (255, 0, 0))
        self.assertEqual(out.getpixel((90, 70)), (10, 20, 30))
        # 入力は変更されない。
        self.assertEqual(base.getpixel((20, 20)), (10, 20, 30))

    def test_composite_widget_layer_guards(self):
        base = Image.new("RGB", (50, 50), (1, 2, 3))
        self.assertIs(livewall.composite_widget_layer(base, None), base)
        other = Image.new("RGBA", (10, 10), (255, 0, 0, 255))
        self.assertIs(livewall.composite_widget_layer(base, other), base)

    def test_combine_overlay_images(self):
        area = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
        area.putpixel((5, 5), (0, 255, 0, 255))
        widget = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
        widget.putpixel((50, 30), (0, 0, 255, 255))
        combined = livewall.combine_overlay_images(area, widget)
        self.assertIsNotNone(combined)
        self.assertEqual(combined.getpixel((5, 5)), (0, 255, 0, 255))
        self.assertEqual(combined.getpixel((50, 30)), (0, 0, 255, 255))
        self.assertIs(livewall.combine_overlay_images(area, None), area)
        self.assertIsNone(livewall.combine_overlay_images(None, None))
        blank = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        self.assertIsNone(livewall.combine_overlay_images(blank, None))


class AreaRectsTest(unittest.TestCase):
    GROUPS = [
        {"name": "Work", "color": "#4287f5", "items": ["a.txt"],
         "rect": [40, 30, 300, 200]},
        {"name": "Games", "color": "#34c77b", "items": ["g.lnk"]},
    ]

    def test_explicit_rect_is_used(self):
        rects = video.area_rects(self.GROUPS, 800, 600)
        self.assertEqual(rects["Work"], (40, 30, 300, 200))
        self.assertIn("Games", rects)

    def test_rects_match_overlay_panels(self):
        # render_overlay が描くパネルの位置と area_rects が一致する。
        overlay = video.render_overlay(self.GROUPS, 800, 600)
        rects = video.area_rects(self.GROUPS, 800, 600)
        x0, y0, x1, y1 = rects["Work"]
        panel_pixel = overlay.getpixel(((x0 + x1) // 2, y0 + 2))
        self.assertGreater(panel_pixel[3], 0)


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
