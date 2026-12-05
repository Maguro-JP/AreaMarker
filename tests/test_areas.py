"""areas.py の試験。エリア定義の順序・色と、振り分けを確かめる。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from areamarker.areas import DEFAULT_AREAS, area_for_kind, group_items
from areamarker.scan import Item


def item(name, kind):
    return Item(name=name, kind=kind, path=f"/dummy/{name}")


class AreaDefinitionTest(unittest.TestCase):
    def test_order_and_names(self):
        self.assertEqual(
            [(a.kind, a.name) for a in DEFAULT_AREAS],
            [
                ("app", "アプリ"),
                ("folder", "フォルダ"),
                ("document", "文書"),
                ("image", "画像"),
                ("archive", "圧縮"),
                ("other", "その他"),
            ],
        )

    def test_colors_are_rgb(self):
        for area in DEFAULT_AREAS:
            self.assertEqual(len(area.color), 3)
            for channel in area.color:
                self.assertIsInstance(channel, int)
                self.assertGreaterEqual(channel, 0)
                self.assertLessEqual(channel, 255)


class GroupItemsTest(unittest.TestCase):
    def test_grouping(self):
        items = [
            item("a.lnk", "app"),
            item("b", "folder"),
            item("c.pdf", "document"),
            item("d.png", "image"),
            item("e.zip", "archive"),
            item("f.xyz", "other"),
            item("g.exe", "app"),
        ]
        grouped = group_items(items)
        self.assertEqual([i.name for i in grouped["アプリ"]], ["a.lnk", "g.exe"])
        self.assertEqual([i.name for i in grouped["フォルダ"]], ["b"])
        self.assertEqual([i.name for i in grouped["文書"]], ["c.pdf"])
        self.assertEqual([i.name for i in grouped["画像"]], ["d.png"])
        self.assertEqual([i.name for i in grouped["圧縮"]], ["e.zip"])
        self.assertEqual([i.name for i in grouped["その他"]], ["f.xyz"])

    def test_area_order_preserved(self):
        grouped = group_items([])
        self.assertEqual(
            list(grouped.keys()),
            ["アプリ", "フォルダ", "文書", "画像", "圧縮", "その他"],
        )

    def test_empty_areas_included(self):
        grouped = group_items([item("a.lnk", "app")])
        self.assertEqual(grouped["画像"], [])

    def test_unknown_kind_falls_to_other(self):
        grouped = group_items([item("w", "widget")])
        self.assertEqual([i.name for i in grouped["その他"]], ["w"])
        self.assertEqual(area_for_kind("widget").name, "その他")


if __name__ == "__main__":
    unittest.main()
