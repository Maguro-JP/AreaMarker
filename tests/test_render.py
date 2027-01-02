"""Tests for areamarker.render."""

import itertools
import unittest
from types import SimpleNamespace

from PIL import Image, ImageChops, ImageDraw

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

    def test_frame_around_the_icons_keeps_its_shape_and_its_name(self):
        area = {"name": "Apps", "color": "#ff0000", "items": ["Editor"],
                "rect": (100, 100, 500, 400), "name_place": (300, 200, 500, 224),
                "edges": ((100, 100, 24, 9), (300, 100, 24, 9), (300, 200, 9, 9),
                          (500, 200, 24, 9), (500, 400, 24, 9), (100, 400, 24, 9))}

        def draw(**change):
            return render_wallpaper([{**area, **change}], 800, 600,
                                    {"items_enabled": False})

        def differs(one, other, box):
            return one.crop(box).tobytes() != other.crop(box).tobytes()

        empty = render_wallpaper([{"name": "x", "items": []}], 800, 600,
                                 {"empty_message": "", "empty_submessage": ""})
        image, unnamed = draw(), draw(name_place=None)
        for box, seen in (((150, 150, 160, 160), True), ((400, 300, 410, 310), True),
                          ((400, 120, 480, 180), False)):
            self.assertEqual(differs(image, empty, box), seen, box)
        # 名前は、アイコンに重ならない所にだけ書く。
        self.assertTrue(differs(image, unnamed, (300, 200, 500, 224)))
        self.assertFalse(differs(image, unnamed, (100, 225, 500, 400)))
        self.assertFalse(differs(image, unnamed, (100, 100, 300, 224)))

    def test_corners_are_square_unless_round_is_chosen(self):
        corners = (100, 100), (500, 100), (500, 250), (300, 250), (300, 400), (100, 400)
        straight = {"name": "A", "color": "#ff0000", "items": ["x"],
                    "rect": (100, 100, 500, 400)}
        bent = {**straight, "edges": tuple((*corner, 9, 9) for corner in corners)}
        empty = render_wallpaper([], 600, 500, {"show_empty_message": False})
        for area in (straight, bent):
            for look, seen in (({}, True), ({"corner_shape": "square"}, True),
                               ({"corner_shape": "round"}, False)):
                image = render_wallpaper([area], 600, 500, look)
                for x, y in ((101, 101), (498, 101), (101, 398)):
                    with self.subTest(look=look, bent="edges" in area, at=(x, y)):
                        self.assertEqual(
                            image.getpixel((x, y)) != empty.getpixel((x, y)), seen)

    def test_sharp_line_has_no_gap_at_an_inner_corner(self):
        corners = (100, 100), (500, 100), (500, 250), (300, 250), (300, 400), (100, 400)
        image = render_wallpaper([{
            "name": "A", "color": "#ff0000", "items": ["x"], "rect": (100, 100, 500, 400),
            "edges": tuple((*corner, 9, 9) for corner in corners),
        }], 600, 500, {"border_width": 6})
        line = image.getpixel((100, 300))
        for spot in ((295, 245), (295, 250), (300, 245), (300, 250), (295, 300), (400, 245)):
            self.assertEqual(image.getpixel(spot), line, spot)
        for spot in ((294, 244), (294, 300), (400, 244), (301, 251)):
            self.assertNotEqual(image.getpixel(spot), line, spot)

    def test_name_stands_between_the_line_and_the_icons(self):
        """線の太さに関わらず、名前がアイコンに重ならず、線にも掛からないこと。"""
        rect = x0, y0, x1, y1 = 100, 100, 500, 400
        edges = tuple((*corner, 24, 9) for corner in (
            (x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        for name, below, width in itertools.product(
                ("国", "lg"), (False, True), (0, 1, 3, 6, 9, 16)):
            top, bottom = (y1 - 24, y1) if below else (y0, y0 + 24)
            look = {"items_enabled": False, "border_enabled": width > 0,
                    "border_width": max(1, width)}
            named, bare = (render_wallpaper([{
                "name": name, "color": "#ff0000", "items": ["x"],
                "rect": rect, "edges": edges, "name_place": place,
            }], 800, 600, look) for place in ((x0, top, x1, bottom), None))
            _l, high, _r, low = ImageChops.difference(named, bare).getbbox()
            to_line, to_icon = (bottom - low, high - top) if below \
                else (high - top, bottom - low)
            with self.subTest(name=name, below=below, width=width):
                self.assertGreaterEqual(to_icon, 0)
                self.assertGreaterEqual(low - high, 10)
                if width < 10:
                    self.assertGreaterEqual(to_line, width)
                    self.assertLessEqual(abs(to_line - width - to_icon), 2)

    def test_items_start_below_the_name(self):
        """名前の余白が広くても、一覧が名前に重ならないこと。"""
        for band in (24, 48, 80):
            area = {"name": "Apps", "color": "#ff0000", "items": ["Editor", "Map"],
                    "rect": (100, 100, 700, 500),
                    "name_place": (100, 100, 700, 100 + band),
                    "edges": tuple((x, y, 24, 9) for x, y in (
                        (100, 100), (700, 100), (700, 500), (100, 500)))}
            images = [render_wallpaper([{**area, **change}], 800, 600, look)
                      for change, look in (({}, {}), ({}, {"items_enabled": False}),
                                           ({"name_place": None},
                                            {"items_enabled": False}))]
            both, named, bare = images
            name = ImageChops.difference(named, bare).getbbox()
            items = ImageChops.difference(both, named).getbbox()
            with self.subTest(band=band):
                self.assertGreaterEqual(items[1], name[3])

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
