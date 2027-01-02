"""Tests for areamarker.positions (位置ベースのエリア化)."""

import os
import unittest

from areamarker.areas import DEFAULT_AREAS
from areamarker.bubble_sim import BubbleShape
from areamarker.frames import bounds_of
from areamarker.monitors import Monitor
from areamarker.positions import (
    PositionedItem,
    areas_from_positions,
    place_on_still,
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
            app("b.lnk", 176, 100),
            app("c.lnk", 252, 100),
        ])
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["items"]), 3)

    def test_rect_has_padding_and_icon_size(self):
        groups = areas_from_positions([app("a.lnk", 200, 200)])
        self.assertEqual(groups[0]["rect"], (176, 176, 300, 324))
        self.assertEqual([edge[2] for edge in groups[0]["edges"]], [24] * 4)

    def test_rect_covers_all_members(self):
        groups = areas_from_positions([
            app("a.lnk", 200, 200),
            app("b.lnk", 210, 320),
        ])
        self.assertEqual(groups[0]["rect"],
                         (176, 176, 210 + 76 + 24, 320 + 100 + 24))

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
        ], rule={"unit": "near"})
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
                                       (item_b, 176, 100)],
                                      rule={"unit": "near"})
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


def icon(name, x, y, cell=(100, 110), size=(74, 90)):
    """リストビューから読んだ形のアイコン。矩形は絵の左上より広い。"""
    left, top = x - 14, y - 2
    return {"name": name, "kind": "app", "x": x, "y": y, "cell": cell,
            "rect": (left, top, left + size[0], top + size[1])}


class RealRectTest(unittest.TestCase):
    """読んだ矩形・並びの間隔・モニターに、エリアがぴったり合うこと。"""

    MAIN = Monitor(0, 0, 1920, 1080, primary=True)
    LEFT = Monitor(-2560, -200, 2560, 1440, scale=1.5)

    def test_real_rects_are_enclosed(self):
        icons = [icon("a", 121, 202), icon("b", 121, 312)]
        group, = areas_from_positions(icons, [self.MAIN])
        self.assertEqual(group["rect"], (107 - 24, 200 - 24,
                                         181 + 24, 400 + 24))

    def test_label_of_a_selected_icon_does_not_stretch_the_area(self):
        # 選んだアイコンの矩形は、長い名前の全部を含む。
        usual, = areas_from_positions([icon("a", 121, 202, size=(74, 110))])
        opened, = areas_from_positions([icon("a", 121, 202, size=(74, 300))])
        self.assertLessEqual(opened["rect"][3] - usual["rect"][3], 2)

    def test_reach_follows_the_spacing_of_the_icons(self):
        # 拡大率 200% では、隣どうしでも 200 画素離れる。
        wide = [icon("a", 100, 100, (200, 220)), icon("b", 300, 100, (200, 220))]
        self.assertEqual(len(areas_from_positions(wide)), 1)
        usual = [icon("a", 100, 100, (76, 100)), icon("b", 300, 100, (76, 100))]
        self.assertEqual(len(areas_from_positions(usual)), 2)

    def test_icons_on_two_monitors_are_never_one_area(self):
        icons = [icon("left", -90, 300), icon("main", 21, 300)]
        groups = areas_from_positions(icons, [self.MAIN, self.LEFT])
        self.assertEqual([g["items"] for g in groups], [["left"], ["main"]])
        left, main = (g["rect"] for g in groups)
        self.assertLessEqual(left[2], 0)
        self.assertGreaterEqual(main[0], 0)

    def test_negative_places_and_the_scale_of_the_monitor(self):
        group, = areas_from_positions(
            [icon("a", -2000, -150)], [self.MAIN, self.LEFT])
        self.assertEqual([edge[2] for edge in group["edges"]], [36] * 4)
        self.assertEqual(group["rect"],
                         (-2014 - 36, -152 - 36, -1940 + 36, -62 + 36))
        # 矩形を読めないときは、そのモニターの拡大率の升目とみなす。
        group, = areas_from_positions(
            [app("a", -2000, 0)], [self.MAIN, self.LEFT])
        self.assertEqual(group["rect"], (-2036, -36, -2000 + 114 + 36, 186))

    def test_area_stays_inside_its_monitor(self):
        group, = areas_from_positions([icon("a", 15, 3)], [self.MAIN])
        self.assertEqual(group["rect"][:2], (0, 0))

    def test_only_the_part_on_the_monitor_is_enclosed(self):
        """端に掛かるアイコンでも、枠と名前が見える所に収まること。"""
        for x, y in ((-20, 300), (1890, 300), (300, 1030), (-20, -40)):
            bent = [icon("a", x, y), icon("b", x, y + 110), icon("c", x + 90, y + 110)]
            for icons in (bent[:1], bent):
                group, *rest = areas_from_positions(icons, [self.MAIN])
                if rest:
                    continue            # 下半分は、画面の外
                with self.subTest(x=x, y=y, count=len(icons)):
                    for left, top, *_room in group["edges"]:
                        self.assertTrue(0 <= left <= 1920 and 0 <= top <= 1080)
                    left, _top, right, _bottom = group["name_place"]
                    self.assertTrue(0 <= left < right <= 1920)

    def test_icon_seen_less_than_half_is_left_out(self):
        """端に少しだけ見えるアイコンに、つぶれた枠を付けないこと。"""
        for x, y in ((1932, 300), (1910, 300), (-55, 300), (300, 1079),
                     (300, -60), (1932, 1079)):
            with self.subTest(x=x, y=y):
                made, = areas_from_positions(
                    [icon("a", x, y), icon("b", 900, 500)], [self.MAIN])
                self.assertEqual(made["items"], ["b"])

    def test_icon_outside_every_monitor_is_left_out(self):
        self.assertEqual(
            areas_from_positions([icon("a", 5000, 100)], [self.MAIN]), [])

    def test_file_holds_only_the_primary_monitor(self):
        groups = areas_from_positions(
            [icon("a", 121, 202), icon("b", -2000, 100)],
            [self.MAIN, self.LEFT])
        placed, = place_on_still(groups, [self.MAIN, self.LEFT], (960, 540))
        self.assertEqual(placed["items"], ["a"])
        # 1920×1080 の画面を、半分の大きさの画像に描く。
        self.assertEqual(placed["rect"], (42, 88, 102, 157))


class BubbleTest(unittest.TestCase):
    ITEMS = [icon(name, x, 200) for name, x in (("a", 100), ("b", 200), ("c", 900))]

    def bubbles(self, **options):
        groups = areas_from_positions(
            self.ITEMS, [Monitor(0, 0, 1920, 1080, primary=True)], **options)
        return [group.get("bubbles") for group in groups]

    def test_every_area_has_its_bubbles(self):
        self.assertEqual([len(made.bubbles) for made in self.bubbles()], [1, 1])
        self.assertEqual([len(made.bubbles) for made in self.bubbles(
            bubble_shape="each")], [2, 1])
        self.assertEqual(self.bubbles(bubble_shape="frame"), [None, None])

    def test_name_has_a_place_only_when_it_is_shown(self):
        self.assertTrue(all(made.name_place for made in self.bubbles()))
        self.assertFalse(any(
            made.name_place for made in self.bubbles(names=False)))

    def test_group_kept_together_is_one_bubble(self):
        made, = self.bubbles(
            rule={"unit": "groups", "together": True},
            registered=[{"name": "G", "items": ["a", "c"]}])
        bubble, = made.bubbles
        left, _y, right, _bottom = bounds_of([
            (*sample[:2], *sample[:2]) for sample in BubbleShape(
                bubble, (0, 0, 1920, 1080)).samples])
        self.assertGreater(right - left, 800)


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
