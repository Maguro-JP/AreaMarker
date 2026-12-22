"""Tests for areamarker.positions (位置ベースのエリア化)."""

import contextlib
import ctypes
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from areamarker import dpi, livewall
from areamarker.areas import DEFAULT_AREAS
from areamarker.positions import (
    PositionedItem,
    areas_from_positions,
    read_desktop_geometry,
    read_icon_positions,
)
from areamarker.render import render_wallpaper
from areamarker.scan import Item


def app(name, x, y):
    return PositionedItem(name=name, kind="app", x=x, y=y)


class AreasFromPositionsTest(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(areas_from_positions([]), [])
        self.assertEqual(areas_from_positions(None), [])

    def test_nearby_items_form_one_area(self):
        groups = areas_from_positions([
            app("a.lnk", 100, 100),
            app("b.lnk", 180, 110),
            app("c.lnk", 105, 210),
        ])
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0]["items"]),
                         ["a.lnk", "b.lnk", "c.lnk"])

    def test_far_items_form_separate_areas(self):
        groups = areas_from_positions([
            app("a.lnk", 100, 100),
            app("b.lnk", 1200, 700),
        ])
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["items"], ["a.lnk"])
        self.assertEqual(groups[1]["items"], ["b.lnk"])

    def test_chain_linking_merges(self):
        # A と C は直接は遠いが、B を介してつながる。
        groups = areas_from_positions([
            app("a.lnk", 100, 100),
            app("b.lnk", 250, 100),
            app("c.lnk", 400, 100),
        ], link_distance=180)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["items"]), 3)

    def test_link_distance_parameter(self):
        items = [app("a.lnk", 100, 100), app("b.lnk", 500, 100)]
        self.assertEqual(len(areas_from_positions(items)), 2)
        self.assertEqual(
            len(areas_from_positions(items, link_distance=500)), 1)

    def test_rect_has_padding_and_icon_size(self):
        groups = areas_from_positions(
            [app("a.lnk", 200, 200)], padding=24, icon_size=(76, 100))
        self.assertEqual(groups[0]["rect"], (176, 176, 300, 324))

    def test_rect_covers_all_members(self):
        groups = areas_from_positions([
            app("a.lnk", 200, 200),
            app("b.lnk", 260, 320),
        ], padding=10, icon_size=(50, 60))
        x0, y0, x1, y1 = groups[0]["rect"]
        self.assertEqual((x0, y0), (190, 190))
        self.assertEqual((x1, y1), (260 + 50 + 10, 320 + 60 + 10))

    def test_rect_clamped_to_zero(self):
        groups = areas_from_positions([app("a.lnk", 5, 5)], padding=24)
        self.assertEqual(groups[0]["rect"][:2], (0, 0))

    def test_name_by_majority_kind(self):
        groups = areas_from_positions([
            PositionedItem("a.lnk", "app", 100, 100),
            PositionedItem("b.lnk", "app", 180, 100),
            PositionedItem("notes.txt", "document", 110, 190),
        ])
        self.assertEqual(groups[0]["kind"], "app")
        self.assertEqual(groups[0]["name"], "アプリ")
        app_area = next(a for a in DEFAULT_AREAS if a.kind == "app")
        self.assertEqual(groups[0]["color"], app_area.color)

    def test_name_tie_breaks_by_area_order(self):
        # app と folder が同数なら、エリア定義で先の app が勝つ。
        groups = areas_from_positions([
            PositionedItem("folder-a", "folder", 100, 100),
            PositionedItem("a.lnk", "app", 180, 100),
        ])
        self.assertEqual(groups[0]["kind"], "app")

    def test_groups_sorted_by_position(self):
        groups = areas_from_positions([
            app("lower.lnk", 100, 600),
            app("upper.lnk", 100, 100),
        ])
        self.assertEqual(groups[0]["items"], ["upper.lnk"])
        self.assertEqual(groups[1]["items"], ["lower.lnk"])

    def test_mapping_input(self):
        groups = areas_from_positions([
            {"name": "a.lnk", "kind": "app", "x": 100, "y": 100},
            {"name": "b.lnk", "kind": "app", "x": 170, "y": 100},
        ])
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0]["items"]), ["a.lnk", "b.lnk"])

    def test_item_tuple_input(self):
        item_a = Item(name="a.lnk", kind="app", path="/x/a.lnk")
        item_b = Item(name="b.txt", kind="document", path="/x/b.txt")
        groups = areas_from_positions([(item_a, 100, 100),
                                       (item_b, 150, 150)])
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0]["items"]), ["a.lnk", "b.txt"])

    def test_unknown_kind_falls_back_to_other_area(self):
        groups = areas_from_positions([
            PositionedItem("mystery", "widget", 100, 100),
        ])
        self.assertEqual(groups[0]["name"], "その他")


class ReadIconPositionsTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Windows では実機確認が必要")
    def test_returns_none_off_windows(self):
        self.assertIsNone(read_icon_positions())


class ReadDesktopGeometryTest(unittest.TestCase):
    """実画素の並びは、実画素で扱う間だけ読める値から取る。"""

    def read(self, physical, apparent, supported=True):
        aware = []

        @contextlib.contextmanager
        def physical_pixels():
            aware.append(True)
            yield
            aware.pop()

        user32 = SimpleNamespace(**(
            {"SetThreadDpiAwarenessContext": None} if supported else {}))
        with patch("sys.platform", "win32"), \
             patch.object(ctypes, "WinDLL", return_value=user32, create=True), \
             patch.object(dpi, "physical_pixels", physical_pixels), \
             patch.object(livewall, "enumerate_monitors", lambda: [
                 livewall.Monitor(*m) for m in (physical if aware else apparent)]):
            return read_desktop_geometry()

    def test_both_sizes_are_read(self):
        geometry = self.read([(0, 0, 1920, 1080)], [(0, 0, 1280, 720)])
        self.assertEqual(geometry.physical[0].width, 1920)
        self.assertEqual(geometry.apparent[0].width, 1280)

    def test_uncertain_geometry_is_none(self):
        one, two = [(0, 0, 100, 100)], [(0, 0, 100, 100), (100, 0, 100, 100)]
        self.assertIsNone(self.read([], []))
        self.assertIsNone(self.read(two, one))
        self.assertIsNone(self.read([(5, 5, 100, 100)], one))
        self.assertIsNone(self.read(one, one, supported=False))

    @unittest.skipIf(os.name == "nt", "Windows 以外でのみ検証")
    def test_returns_none_off_windows(self):
        self.assertIsNone(read_desktop_geometry())


class RenderRectTest(unittest.TestCase):
    def test_panel_drawn_at_rect(self):
        groups = [{
            "name": "アプリ", "color": (255, 0, 0),
            "items": ["a.lnk", "b.lnk"],
            "rect": (40, 40, 300, 240),
        }]
        img = render_wallpaper(groups, 800, 600)
        background = (24, 26, 32)
        # 矩形の内側はパネルの色で塗られ、外側は背景のまま。
        self.assertNotEqual(img.getpixel((170, 140)), background)
        self.assertEqual(img.getpixel((700, 500)), background)

    def test_groups_from_positions_render(self):
        groups = areas_from_positions([
            app("a.lnk", 100, 100),
            app("b.lnk", 180, 100),
            app("c.lnk", 900, 500),
        ])
        img = render_wallpaper(groups, 1280, 720)
        self.assertEqual(img.size, (1280, 720))
        self.assertEqual(img.mode, "RGB")


if __name__ == "__main__":
    unittest.main()
