"""スタイル設定（背景画像・透明度・塗りと枠の分離・エリアのオンオフ）の試験。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from PIL import Image

from areamarker import config as config_mod
from areamarker.render import render_wallpaper

W, H = 400, 300
BG = (0, 0, 0)


def one_group(color=(255, 255, 255), name="Docs", **extra):
    group = {"name": name, "color": color, "items": ["a.txt"]}
    group.update(extra)
    return [group]


def color_count(img, rgb):
    counts = img.getcolors(maxcolors=1 << 20) or []
    return sum(n for n, c in counts if c == rgb)


class ConfigStyleTest(unittest.TestCase):
    def _load(self, data):
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        with tmp:
            json.dump(data, tmp)
        self.addCleanup(os.unlink, tmp.name)
        return config_mod.load_config(tmp.name)

    def test_defaults(self):
        cfg = config_mod.default_config()
        self.assertIsNone(config_mod.background_path(cfg))
        # 統合時の判断: 既定の不透明度は従来の見た目（fill_alpha
        # 56/255 ≒ 22%、outline_alpha 200/255 ≒ 78%）と設定画面の
        # 既定に合わせる（班H の 78/100 から変更）。
        self.assertEqual(config_mod.area_opacity(cfg), 22)
        self.assertTrue(config_mod.fill_enabled(cfg))
        self.assertTrue(config_mod.border_enabled(cfg))
        self.assertIsNone(config_mod.border_color(cfg))
        self.assertEqual(config_mod.border_width(cfg), 3)
        self.assertEqual(config_mod.border_opacity(cfg), 78)
        self.assertEqual(config_mod.area_overrides(cfg), {})
        self.assertTrue(config_mod.area_enabled(cfg, "アプリ"))

    def test_style_keys_are_loaded(self):
        cfg = self._load(
            {
                "background": "/tmp/bg.png",
                "area_opacity": 40,
                "fill_enabled": False,
                "border_enabled": False,
                "border_color": "#0ac80a",
                "border_width": 5,
                "border_opacity": 55,
                "areas": {"アプリ": {"enabled": False}},
            }
        )
        self.assertEqual(config_mod.background_path(cfg), Path("/tmp/bg.png"))
        self.assertEqual(config_mod.area_opacity(cfg), 40)
        self.assertFalse(config_mod.fill_enabled(cfg))
        self.assertFalse(config_mod.border_enabled(cfg))
        self.assertEqual(config_mod.border_color(cfg), "#0ac80a")
        self.assertEqual(config_mod.border_width(cfg), 5)
        self.assertEqual(config_mod.border_opacity(cfg), 55)
        self.assertFalse(config_mod.area_enabled(cfg, "アプリ"))
        self.assertTrue(config_mod.area_enabled(cfg, "文書"))

    def test_invalid_style_values_fall_back(self):
        cfg = self._load(
            {
                "area_opacity": 140,
                "fill_enabled": "yes",
                "border_enabled": 1,
                "border_color": "",
                "border_width": 0,
                "border_opacity": -5,
                "areas": {"アプリ": {"enabled": "no"}, "文書": "x"},
            }
        )
        self.assertEqual(config_mod.area_opacity(cfg), 22)
        self.assertTrue(config_mod.fill_enabled(cfg))
        self.assertTrue(config_mod.border_enabled(cfg))
        self.assertIsNone(config_mod.border_color(cfg))
        self.assertEqual(config_mod.border_width(cfg), 3)
        self.assertEqual(config_mod.border_opacity(cfg), 78)
        self.assertTrue(config_mod.area_enabled(cfg, "アプリ"))

    def test_area_override_color_is_kept(self):
        cfg = self._load({"areas": {"画像": {"color": "#112233"}}})
        overrides = config_mod.area_overrides(cfg)
        self.assertEqual(overrides["画像"]["color"], "#112233")
        self.assertTrue(config_mod.area_enabled(cfg, "画像"))


class RenderStyleTest(unittest.TestCase):
    def test_opacity_blends_fill_with_background(self):
        img = render_wallpaper(
            one_group(), W, H,
            config={"background": BG, "area_opacity": 50},
        )
        pixel = img.getpixel((110, 200))
        for channel in pixel:
            self.assertAlmostEqual(channel, 128, delta=3)

    def test_opacity_zero_and_full(self):
        img0 = render_wallpaper(
            one_group(), W, H,
            config={"background": BG, "area_opacity": 0},
        )
        self.assertEqual(img0.getpixel((110, 200)), BG)
        img100 = render_wallpaper(
            one_group(), W, H,
            config={"background": BG, "area_opacity": 100},
        )
        self.assertEqual(img100.getpixel((110, 200)), (255, 255, 255))

    def test_fill_off_leaves_border_only(self):
        img = render_wallpaper(
            one_group(color=(0, 0, 255)), W, H,
            config={
                "background": BG,
                "fill_enabled": False,
                "border_color": (255, 0, 0),
                "border_opacity": 100,
            },
        )
        # 塗りが無いので内側は背景のまま、枠の色だけが現れる。
        self.assertEqual(img.getpixel((110, 200)), BG)
        self.assertGreater(color_count(img, (255, 0, 0)), 50)
        self.assertEqual(color_count(img, (0, 0, 255)), 0)

    def test_border_off_draws_no_border_pixels(self):
        img = render_wallpaper(
            one_group(color=(0, 0, 255)), W, H,
            config={
                "background": BG,
                "fill_enabled": False,
                "border_enabled": False,
                "border_color": (255, 0, 0),
                "border_opacity": 100,
            },
        )
        self.assertEqual(color_count(img, (255, 0, 0)), 0)
        self.assertEqual(img.getpixel((110, 32)), BG)

    def test_border_uses_area_color_by_default(self):
        img = render_wallpaper(
            one_group(color=(0, 0, 255)), W, H,
            config={
                "background": BG,
                "fill_enabled": False,
                "border_opacity": 100,
            },
        )
        self.assertGreater(color_count(img, (0, 0, 255)), 50)

    def test_border_opacity_blends(self):
        img = render_wallpaper(
            one_group(), W, H,
            config={
                "background": BG,
                "fill_enabled": False,
                "border_color": (255, 255, 255),
                "border_opacity": 50,
                "border_width": 6,
            },
        )
        pixel = img.getpixel((110, 32))
        for channel in pixel:
            self.assertAlmostEqual(channel, 128, delta=3)

    def test_disabled_area_is_not_drawn(self):
        groups = [
            {"name": "On", "color": (255, 0, 0), "items": ["a.txt"]},
            {"name": "Off", "color": (0, 0, 255), "items": ["b.txt"],
             "enabled": False},
        ]
        img = render_wallpaper(
            groups, W, H,
            config={"background": BG, "area_opacity": 100},
        )
        self.assertGreater(color_count(img, (255, 0, 0)), 100)
        self.assertEqual(color_count(img, (0, 0, 255)), 0)

    def test_background_image_is_laid_under_panels(self):
        with tempfile.TemporaryDirectory() as tmp:
            bg_path = os.path.join(tmp, "bg.png")
            Image.new("RGB", (W, H), (30, 200, 30)).save(bg_path)
            img = render_wallpaper(
                one_group(), W, H,
                config={"background_image": bg_path},
            )
            # パネルの外（左上隅）は背景画像の色になる。
            self.assertEqual(img.getpixel((2, 2)), (30, 200, 30))
            # 背景のパスを background に渡しても同じ扱いになる。
            img2 = render_wallpaper(
                one_group(), W, H, config={"background": bg_path}
            )
            self.assertEqual(img2.getpixel((2, 2)), (30, 200, 30))

    def test_background_image_from_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bg_path = os.path.join(tmp, "photo.png")
            Image.new("RGB", (W * 2, H * 2), (200, 30, 30)).save(bg_path)
            cfg_path = os.path.join(tmp, "areamarker.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump({"background": bg_path}, fh)
            cfg = config_mod.load_config(cfg_path)
            img = render_wallpaper(
                [], W, H,
                config={"background_image": config_mod.background_path(cfg)},
            )
            self.assertEqual(img.getpixel((2, 2)), (200, 30, 30))

    def test_missing_background_image_falls_back_to_solid(self):
        img = render_wallpaper(
            one_group(), W, H,
            config={"background": (9, 9, 9),
                    "background_image": "/nonexistent/bg.png"},
        )
        self.assertEqual(img.getpixel((2, 2)), (9, 9, 9))


if __name__ == "__main__":
    unittest.main()
