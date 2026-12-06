"""livewall.py のエリア重ね表示（mpv 方式）の試験。

Windows 実機でしか動かない経路（layered な窓の作成、
UpdateLayeredWindow）はここでは実行しない。試験するのは純粋な
部分: 重ね表示が要る再生手段の判定、窓の拡張スタイル、重ねる
画像の生成（区切りが静止画の壁紙と一致すること）、layered 表示
用のバイト列への変換。
"""

import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from PIL import Image

from areamarker import livewall
from areamarker.render import render_wallpaper

GROUPS = [
    {"name": "Work", "color": "#4287f5", "items": ["a.txt"],
     "rect": (10, 10, 210, 110)},
    {"name": "Games", "color": "#34c77b", "items": ["g.lnk"],
     "rect": (230, 10, 430, 110)},
]
WIDTH, HEIGHT = 640, 360


class NeedsAreaOverlayTest(unittest.TestCase):
    def test_mpv_needs_overlay(self):
        self.assertTrue(livewall.needs_area_overlay("mpv"))

    def test_frames_already_composited(self):
        # フレーム方式はフレームへエリアを合成済みなので要らない。
        self.assertFalse(livewall.needs_area_overlay("frames"))

    def test_unknown_backend(self):
        self.assertFalse(livewall.needs_area_overlay(None))
        self.assertFalse(livewall.needs_area_overlay(""))


class OverlayExStyleTest(unittest.TestCase):
    def test_click_through_bits(self):
        style = livewall.overlay_ex_style()
        self.assertTrue(style & 0x00080000)   # WS_EX_LAYERED
        self.assertTrue(style & 0x00000020)   # WS_EX_TRANSPARENT
        self.assertTrue(style & 0x08000000)   # WS_EX_NOACTIVATE


class BuildOverlayImageTest(unittest.TestCase):
    def test_rgba_image_of_screen_size(self):
        image = livewall.build_overlay_image(GROUPS, WIDTH, HEIGHT)
        self.assertIsNotNone(image)
        self.assertEqual(image.mode, "RGBA")
        self.assertEqual(image.size, (WIDTH, HEIGHT))

    def test_panel_fill_and_border_drawn(self):
        image = livewall.build_overlay_image(GROUPS, WIDTH, HEIGHT)
        # パネルの内側は塗りの透明度、外周は枠の透明度になる。
        self.assertEqual(image.getpixel((110, 60))[3], 56)
        self.assertEqual(image.getpixel((10, 60))[3], 200)

    def test_outside_panels_is_transparent(self):
        image = livewall.build_overlay_image(GROUPS, WIDTH, HEIGHT)
        self.assertEqual(image.getpixel((320, 300))[3], 0)
        self.assertEqual(image.getpixel((220, 60))[3], 0)

    def test_area_name_drawn(self):
        image = livewall.build_overlay_image(GROUPS, WIDTH, HEIGHT)
        # 見出しの帯に、不透明（名前の文字）のピクセルがある。
        band = [
            image.getpixel((x, y))[3]
            for y in range(30, 55) for x in range(30, 200)
        ]
        self.assertEqual(max(band), 255)

    def test_no_areas_returns_none(self):
        self.assertIsNone(livewall.build_overlay_image([], WIDTH, HEIGHT))
        self.assertIsNone(livewall.build_overlay_image(None, WIDTH, HEIGHT))
        empty = [{"name": "Work", "color": "#4287f5", "items": []}]
        self.assertIsNone(
            livewall.build_overlay_image(empty, WIDTH, HEIGHT)
        )

    def test_disabled_area_returns_none(self):
        disabled = [
            {"name": "Work", "color": "#4287f5", "items": ["a.txt"],
             "rect": (10, 10, 210, 110), "enabled": False},
        ]
        self.assertIsNone(
            livewall.build_overlay_image(disabled, WIDTH, HEIGHT)
        )

    def test_grid_layout_without_rect(self):
        groups = [
            {"name": "Work", "color": "#4287f5", "items": ["a.txt"]},
        ]
        image = livewall.build_overlay_image(groups, WIDTH, HEIGHT)
        self.assertIsNotNone(image)
        alphas = [
            image.getpixel((x, y))[3]
            for y in range(0, HEIGHT, 7) for x in range(0, WIDTH, 7)
        ]
        self.assertTrue(any(a > 0 for a in alphas))


class OverlayMatchesStaticTest(unittest.TestCase):
    """重ね表示の区切りが、静止画の壁紙の区切りと一致すること。"""

    def test_same_divisions(self):
        config = {"background": (10, 20, 30)}
        overlay = livewall.build_overlay_image(
            GROUPS, WIDTH, HEIGHT, config
        )
        static = render_wallpaper(GROUPS, WIDTH, HEIGHT, config)
        background = (10, 20, 30)
        # パネルの内側: 重ね表示は不透明さを持ち、静止画でも
        # 背景色ではない（パネルが描かれている）。
        for point in [(110, 60), (330, 60)]:
            self.assertGreater(overlay.getpixel(point)[3], 0)
            self.assertNotEqual(static.getpixel(point), background)
        # 枠の上: 両方とも描かれている。
        self.assertGreater(overlay.getpixel((10, 60))[3], 0)
        self.assertNotEqual(static.getpixel((10, 60)), background)
        # パネルの外: 重ね表示は透明で、静止画は背景色のまま。
        for point in [(320, 300), (220, 60)]:
            self.assertEqual(overlay.getpixel(point)[3], 0)
            self.assertEqual(static.getpixel(point), background)


class LayeredBitmapBytesTest(unittest.TestCase):
    def test_bgra_order_and_premultiply(self):
        image = Image.new("RGBA", (2, 1))
        image.putpixel((0, 0), (255, 0, 0, 128))
        image.putpixel((1, 0), (0, 255, 0, 255))
        data, width, height = livewall.layered_bitmap_bytes(image)
        self.assertEqual((width, height), (2, 1))
        # BGRA の順で、色はアルファで事前に乗算される。
        self.assertEqual(
            list(data), [0, 0, 128, 128, 0, 255, 0, 255]
        )

    def test_fully_transparent_pixel_becomes_zero(self):
        image = Image.new("RGBA", (1, 1), (10, 20, 30, 0))
        data, _w, _h = livewall.layered_bitmap_bytes(image)
        self.assertEqual(list(data), [0, 0, 0, 0])

    def test_opaque_pixel_keeps_color(self):
        image = Image.new("RGBA", (1, 1), (10, 20, 30, 255))
        data, _w, _h = livewall.layered_bitmap_bytes(image)
        self.assertEqual(list(data), [30, 20, 10, 255])


class SessionStateTest(unittest.TestCase):
    def test_overlay_starts_empty(self):
        session = livewall.LiveWallpaper("movie.mp4", groups=GROUPS)
        self.assertIsNone(session.overlay_hwnd)
        self.assertIsNone(session._overlay_image)


if __name__ == "__main__":
    unittest.main()
