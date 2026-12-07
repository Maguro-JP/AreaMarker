"""Tests for areamarker.builtin_widgets.

エンジン（areamarker.widgets）は班Aの担当で、ここにはまだ無いため、
試験内では WidgetContext の形を再現する簡易クラスを使う。
"""

import unittest
from datetime import datetime

from PIL import Image, ImageChops, ImageDraw, ImageFont

from areamarker import builtin_widgets
from areamarker.builtin_widgets import (
    BUILTIN_WIDGETS,
    WIDGET_DEFAULT_OPTIONS,
    WIDGET_INTERVALS,
    calendar_weeks,
    clock_lines,
    get_sysinfo,
    memo_text,
    sysinfo_metrics,
)

_FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)
_FONT_BOLD_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
)


def _load_font(size, bold=False):
    for path in (_FONT_BOLD_PATHS if bold else _FONT_PATHS):
        try:
            return ImageFont.truetype(path, size)
        except (OSError, IOError):
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


class FakeContext:
    """エンジンの WidgetContext の形を再現する簡易クラス。"""

    def __init__(self, image, rect, now=None, options=None,
                 widget_id="w1", widget_type="clock"):
        self.image = image
        self.draw = ImageDraw.Draw(image)
        self.rect = rect
        self.width = rect[2] - rect[0]
        self.height = rect[3] - rect[1]
        self.now = now or datetime(2026, 12, 7, 14, 5, 3)  # 月曜日
        self.options = dict(options or {})
        self.widget_id = widget_id
        self.widget_type = widget_type
        self.logs = []

    def font(self, size, bold=False):
        return _load_font(int(size), bold)

    def text(self, xy, s, size=12, color=(255, 255, 255), bold=False):
        self.draw.text(xy, s, font=self.font(size, bold), fill=color)

    def log(self, message):
        self.logs.append(str(message))


def make_ctx(widget_type, width=360, height=220, now=None, options=None,
             mode="RGB"):
    image = Image.new(mode, (width, height), (200, 200, 200))
    return FakeContext(image, (0, 0, width, height), now=now,
                       options=options, widget_type=widget_type)


def assert_drawn(testcase, widget_type, **kwargs):
    ctx = make_ctx(widget_type, **kwargs)
    before = ctx.image.copy()
    BUILTIN_WIDGETS[widget_type].draw(ctx)
    diff = ImageChops.difference(before.convert("RGB"), ctx.image.convert("RGB"))
    testcase.assertIsNotNone(diff.getbbox(),
                             "%s が何も描かなかった" % widget_type)
    return ctx


class RegistryTest(unittest.TestCase):
    def test_builtin_types(self):
        self.assertEqual(set(BUILTIN_WIDGETS),
                         {"clock", "calendar", "sysinfo", "memo"})

    def test_intervals(self):
        self.assertEqual(WIDGET_INTERVALS["clock"], 1)
        self.assertEqual(WIDGET_INTERVALS["calendar"], 3600)
        self.assertEqual(WIDGET_INTERVALS["sysinfo"], 5)
        self.assertIsNone(WIDGET_INTERVALS["memo"])
        for name, widget in BUILTIN_WIDGETS.items():
            self.assertEqual(widget.DEFAULT_INTERVAL, WIDGET_INTERVALS[name])
            self.assertEqual(widget.DEFAULT_OPTIONS, WIDGET_DEFAULT_OPTIONS[name])
            self.assertTrue(callable(getattr(widget, "draw")))


class DrawSmokeTest(unittest.TestCase):
    def test_each_widget_draws(self):
        for widget_type in ("clock", "calendar", "sysinfo", "memo"):
            assert_drawn(self, widget_type)

    def test_each_widget_draws_on_rgba(self):
        for widget_type in ("clock", "calendar", "sysinfo", "memo"):
            assert_drawn(self, widget_type, mode="RGBA")

    def test_each_widget_draws_in_small_rect(self):
        for widget_type in ("clock", "calendar", "sysinfo", "memo"):
            assert_drawn(self, widget_type, width=120, height=80)

    def test_each_widget_draws_in_tiny_rect(self):
        for widget_type in ("clock", "calendar", "sysinfo", "memo"):
            ctx = make_ctx(widget_type, width=24, height=16)
            BUILTIN_WIDGETS[widget_type].draw(ctx)  # 例外なく描けること

    def test_widget_draws_inside_offset_rect(self):
        image = Image.new("RGB", (640, 480), (200, 200, 200))
        ctx = FakeContext(image, (100, 50, 460, 270), widget_type="clock")
        BUILTIN_WIDGETS["clock"].draw(ctx)
        # 矩形の外は変わらない
        self.assertEqual(image.getpixel((10, 10)), (200, 200, 200))
        self.assertNotEqual(image.getpixel((110, 60)), (200, 200, 200))


class ClockTest(unittest.TestCase):
    def test_default_lines(self):
        now = datetime(2026, 12, 7, 14, 5, 3)
        lines = clock_lines(now, {})
        self.assertEqual(lines[0], "14:05:03")
        self.assertEqual(lines[1], "2026年12月7日（月）")

    def test_no_seconds(self):
        now = datetime(2026, 12, 7, 14, 5, 3)
        lines = clock_lines(now, {"show_seconds": False})
        self.assertEqual(lines[0], "14:05")

    def test_format_option(self):
        now = datetime(2026, 12, 7, 14, 5, 3)
        self.assertEqual(clock_lines(now, {"format": "%Y"}), ["2026"])
        self.assertEqual(clock_lines(now, {"format": "%H時%M分"}), ["14時05分"])

    def test_format_option_draws(self):
        assert_drawn(self, "clock", options={"format": "%Y"})


class CalendarTest(unittest.TestCase):
    def test_weeks_cover_today(self):
        now = datetime(2026, 12, 7)
        weeks = calendar_weeks(now.year, now.month)
        flat = [d for week in weeks for d in week]
        self.assertIn(now.day, flat)
        self.assertIn(31, flat)  # 2026年12月は31日まで
        for week in weeks:
            self.assertEqual(len(week), 7)

    def test_monday_first(self):
        # 2026年12月1日は火曜日なので、月曜始まりの先頭週は
        # [0, 1, 2, 3, 4, 5, 6] になる。
        weeks = calendar_weeks(2026, 12)
        self.assertEqual(weeks[0], [0, 1, 2, 3, 4, 5, 6])

    def test_draws_for_various_months(self):
        for now in (datetime(2026, 2, 28), datetime(2026, 8, 31),
                    datetime(2027, 1, 1)):
            assert_drawn(self, "calendar", now=now)


class SysinfoTest(unittest.TestCase):
    KEYS = {
        "cpu_load", "cpu_percent",
        "mem_percent", "mem_used_bytes", "mem_total_bytes",
        "disk_percent", "disk_used_bytes", "disk_total_bytes",
        "disk_path",
    }

    def test_get_sysinfo_keys_and_ranges(self):
        info = get_sysinfo()
        self.assertEqual(set(info), self.KEYS)
        # ディスクはこの環境でも取れるはず
        self.assertIsNotNone(info["disk_percent"])
        self.assertGreaterEqual(info["disk_percent"], 0.0)
        self.assertLessEqual(info["disk_percent"], 100.0)
        self.assertGreater(info["disk_total_bytes"], 0)
        if info["mem_percent"] is not None:
            self.assertGreaterEqual(info["mem_percent"], 0.0)
            self.assertLessEqual(info["mem_percent"], 100.0)
            self.assertGreater(info["mem_total_bytes"], 0)
        if info["cpu_load"] is not None:
            self.assertEqual(len(info["cpu_load"]), 3)
            for value in info["cpu_load"]:
                self.assertGreaterEqual(value, 0.0)

    def test_get_sysinfo_with_disk_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            info = get_sysinfo(tmp)
            self.assertEqual(info["disk_path"], tmp)
            self.assertIsNotNone(info["disk_percent"])

    def test_metrics_shape(self):
        metrics = sysinfo_metrics(get_sysinfo())
        self.assertEqual([m["label"] for m in metrics],
                         ["CPU", "メモリ", "ディスク"])
        for metric in metrics:
            self.assertTrue(metric["text"])
            if metric["percent"] is not None:
                self.assertGreaterEqual(metric["percent"], 0.0)
                self.assertLessEqual(metric["percent"], 100.0)

    def test_metrics_unavailable(self):
        empty = {key: None for key in self.KEYS}
        texts = [m["text"] for m in sysinfo_metrics(empty)]
        self.assertTrue(all("—" in t for t in texts))


class MemoTest(unittest.TestCase):
    def test_default_text(self):
        self.assertEqual(memo_text({}), builtin_widgets.MEMO_DEFAULT_TEXT)
        self.assertEqual(memo_text({"text": ""}),
                         builtin_widgets.MEMO_DEFAULT_TEXT)

    def test_options_text_used(self):
        self.assertEqual(memo_text({"text": "買い物リスト"}), "買い物リスト")
        assert_drawn(self, "memo", options={"text": "買い物リスト\n牛乳\n卵"})

    def test_long_text_draws(self):
        long_text = "あ" * 500 + "\n" + "い" * 500
        assert_drawn(self, "memo", options={"text": long_text},
                     width=200, height=120)


if __name__ == "__main__":
    unittest.main()
