"""Tests for areamarker.render."""

import unittest
from types import SimpleNamespace

from PIL import Image, ImageDraw

from areamarker.render import (
    DEFAULT_CONFIG, draw_panel_text, render_wallpaper,
)


def dummy_groups():
    return [
        {"area": {"name": "Work", "color": "#4287f5"},
         "items": ["report.docx", "slides.pptx", "budget.xlsx"]},
        {"area": {"name": "Games", "color": (52, 199, 123)},
         "items": ["game-a.lnk", "game-b.lnk"]},
        {"area": {"name": "Empty", "color": "#f5a623"}, "items": []},
    ]


class RenderWallpaperTest(unittest.TestCase):
    def test_size_and_mode(self):
        img = render_wallpaper(dummy_groups(), 1280, 720)
        self.assertIsInstance(img, Image.Image)
        self.assertEqual(img.size, (1280, 720))
        self.assertEqual(img.mode, "RGB")

    def test_flat_mapping_groups(self):
        groups = [{"name": "Dev", "color": "#ab47bc",
                   "items": ["repo-a", "repo-b"]}]
        img = render_wallpaper(groups, 800, 600)
        self.assertEqual(img.size, (800, 600))

    def test_object_groups(self):
        area = SimpleNamespace(name="Media", color=(239, 83, 80))
        groups = [SimpleNamespace(area=area,
                                  items=[SimpleNamespace(name="song.mp3")])]
        img = render_wallpaper(groups, 800, 600)
        self.assertEqual(img.size, (800, 600))

    def test_tuple_groups(self):
        groups = [("Tools", ["a.exe", "b.exe"])]
        img = render_wallpaper(groups, 640, 480)
        self.assertEqual(img.size, (640, 480))

    def test_many_items_overflow(self):
        groups = [{"name": "Many", "items": [f"file-{i}.txt"
                                              for i in range(30)]}]
        img = render_wallpaper(groups, 1024, 768)  # must not raise
        self.assertEqual(img.size, (1024, 768))

    def test_empty_group_list(self):
        img = render_wallpaper([], 800, 600)
        self.assertEqual(img.size, (800, 600))
        self.assertEqual(img.mode, "RGB")

    def test_all_areas_empty(self):
        groups = [{"name": "Nothing", "items": []},
                  {"name": "AlsoNothing", "items": []}]
        img = render_wallpaper(groups, 800, 600)  # guidance image
        self.assertEqual(img.size, (800, 600))

    def test_none_groups(self):
        img = render_wallpaper(None, 400, 300)
        self.assertEqual(img.size, (400, 300))

    def test_config_override(self):
        img = render_wallpaper(dummy_groups(), 800, 600,
                               config={"background": (10, 10, 10),
                                       "max_items": 1})
        self.assertEqual(img.getpixel((0, 0)), (10, 10, 10))

    def test_japanese_names(self):
        groups = [{"name": "仕事", "color": "#4287f5",
                   "items": ["報告書.docx", "予定表.xlsx"]},
                  {"name": "写真", "items": [f"写真-{i}.jpg"
                                             for i in range(15)]}]
        img = render_wallpaper(groups, 1024, 768)  # must not raise
        self.assertEqual(img.size, (1024, 768))

    def test_panels_are_drawn(self):
        # A wallpaper with panels must differ from the plain background.
        img = render_wallpaper(dummy_groups(), 800, 600)
        colours = img.getcolors(maxcolors=1 << 20)
        self.assertGreater(len(colours), 1)

    def test_text_can_be_turned_off(self):
        # 何と書いてあっても、パネルの形と色だけの同じ絵になる。
        with_text, without = (
            render_wallpaper(dummy_groups(), 800, 600, {"text_enabled": value})
            for value in (True, False))
        renamed = render_wallpaper(
            [{"area": {**group["area"], "name": f"別の名前 {index}"},
              "items": ["ほかの物"] * len(group["items"])}
             for index, group in enumerate(dummy_groups())],
            800, 600, {"text_enabled": False})
        self.assertNotEqual(with_text.tobytes(), without.tobytes())
        self.assertEqual(without.tobytes(), renamed.tobytes())

    def test_names_and_items_are_switched_independently(self):
        def draw(name, item, **config):
            return render_wallpaper(
                [{"name": name, "color": "#336699", "items": [item]}],
                800, 600, config).tobytes()

        for config, name_seen, item_seen in (
                ({}, True, True),
                ({"name_enabled": False}, False, True),
                ({"items_enabled": False}, True, False),
                ({"name_enabled": False, "items_enabled": False}, False, False),
                ({"text_enabled": False, "name_enabled": True}, True, False)):
            with self.subTest(config=config):
                usual = draw("Apps", "Editor", **config)
                self.assertEqual(
                    draw("Tools", "Editor", **config) != usual, name_seen)
                self.assertEqual(
                    draw("Apps", "Browser", **config) != usual, item_seen)

    def test_items_move_up_when_the_name_is_hidden(self):
        def text_box(**config):
            image = Image.new("RGB", (400, 300))
            cfg = {**DEFAULT_CONFIG, **config}
            box = draw_panel_text(ImageDraw.Draw(image), (0, 0, 400), "Apps",
                                  ["Editor"], cfg, 30, 20)
            return box, image.getbbox()

        (box, usual), (first, alone) = (
            text_box(), text_box(name_enabled=False))
        # 見出しがあった高さから、一覧が始まる。
        self.assertLess(alone[1], usual[1] + 10)
        self.assertLess(alone[3], usual[3] - 25)
        self.assertLessEqual(abs(first[1] - alone[1]), 1)
        self.assertGreater(box[3], box[1])
        self.assertEqual(text_box(name_enabled=False, items_enabled=False),
                         (None, None))


if __name__ == "__main__":
    unittest.main()
