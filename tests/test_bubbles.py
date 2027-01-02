"""泡の並べ方（bubbles）の試験。"""
import math
import random
import unittest

from areamarker.bubbles import Bubble, Members, enclosing_circle, hull, lay_bubbles
from areamarker.monitors import Monitor
from areamarker.positions import areas_from_positions

CELL, BOX = (76, 98), (76, 85)
SCREEN = (0, 0, 1920, 1080)


def desk(rows, unit=1.0, top=2):
    """升目の図から、文字ごとのアイコンの矩形を作る。空きは「.」。"""
    made = {}
    for row, line in enumerate(rows):
        for column, letter in enumerate(line):
            if letter != ".":
                x, y = column * CELL[0] * unit, (top + row * CELL[1]) * unit
                made.setdefault(letter, []).append(
                    (x, y, x + BOX[0] * unit, y + BOX[1] * unit))
    return made


def lay(*rows, unit=1.0, name=0.0, each=False, top=2, pad=24):
    """文字ごとに 1 つのエリアにする。「x」はどのエリアにも入れない。"""
    icons = desk(rows, unit, top)
    loose = icons.pop("x", [])
    return lay_bubbles([Members(tuple(icons[letter]), name) for letter in sorted(icons)],
                       loose, pad * unit, tuple(edge * unit for edge in SCREEN), unit, each)


def corners(box, depth=0):
    """矩形を depth だけ縮めた角。"""
    x0, y0, x1, y1 = box
    return [(x, y) for x in (x0 + depth, x1 - depth) for y in (y0 + depth, y1 - depth)]


def overlap(one, other) -> bool:
    return one[0] < other[2] and other[0] < one[2] \
        and one[1] < other[3] and other[1] < one[3]


class BubbleTest(unittest.TestCase):
    def test_hull_keeps_only_the_outer_corners(self):
        self.assertEqual(sorted(hull([(0, 0), (4, 0), (4, 4), (0, 4), (2, 2), (2, 0)])),
                         [(0, 0), (0, 4), (4, 0), (4, 4)])

    def test_moved_bubble_keeps_its_size(self):
        self.assertEqual(Bubble(10, 20, 30, 5.0).moved(-3, 4), Bubble(7, 24, 30, 5.0))


class CircleTest(unittest.TestCase):
    def test_smallest_circle_holds_every_point(self):
        rng = random.Random(3)
        for _ in range(200):
            points = [(rng.uniform(0, 500), rng.uniform(0, 300))
                      for _ in range(rng.randint(2, 30))]
            x, y, radius = enclosing_circle(hull(points))
            far = [math.dist(point, (x, y)) for point in points]
            self.assertAlmostEqual(max(far), radius, places=4)
            # 触れている点が 2 つ以上なければ、もっと小さくできる。
            self.assertGreater(sum(size > radius - 1e-4 for size in far), 1)


class LayoutTest(unittest.TestCase):
    ROWS = (("a",), ("aa", "aa"), ("aaa", "aaa"), ["a"] * 9, ["a" * 9], ["aa"] * 9,
            ["aa", "a", "a"], ["aaa", "a", "aa"])

    def test_one_area_is_always_one_circle_with_everything_inside(self):
        for rows in self.ROWS:
            for name in (0, 2):
                with self.subTest(rows=rows, name=name):
                    (cluster,) = lay(*rows, name=name, top=100)
                    bubble, = cluster.bubbles
                    for box in desk(rows, top=100)["a"]:
                        for point in corners(box, 9):
                            self.assertLess(math.dist(point, (bubble.x, bubble.y)),
                                            bubble.radius)

    def test_circle_is_no_bigger_than_needed(self):
        for rows, most in ((("a",), 60), (("aa", "aa"), 125), (("aaa", "aaa"), 150)):
            (cluster,) = lay(*rows, top=300)
            self.assertLess(cluster.bubbles[0].radius, most)

    def test_neighbours_do_not_change_the_circle(self):
        """隣に別のエリアや囲まないアイコンがあっても、押されてつぶれない。"""
        (alone,) = lay(".aa", ".aa", top=300)
        for rows in (("baa", "baa", "ccc"), ("xaax", "xaax"), ("caab", "caab")):
            self.assertEqual(lay(*rows, top=300)[0].bubbles, alone.bubbles)

    def test_each_icon_can_have_its_own_circle(self):
        made = lay("aab", "a.b", each=True)
        self.assertEqual([len(cluster.bubbles) for cluster in made], [3, 2])
        for cluster, boxes in zip(made, (desk(("aab", "a.b"))[k] for k in "ab")):
            for bubble, box in zip(cluster.bubbles, boxes):
                for point in corners(box, 9):
                    self.assertLess(math.dist(point, (bubble.x, bubble.y)), bubble.radius)

    def test_display_scale_changes_only_the_size(self):
        for rows in (("aab", "axb", "a"), ("aaaaaa",)):
            usual, fine = lay(*rows, name=2), lay(*rows, name=2, unit=1.5)
            for one, other in zip(usual, fine):
                for a, b in zip(one.bubbles, other.bubbles):
                    for small, large in ((a.x, b.x), (a.y, b.y), (a.radius, b.radius)):
                        self.assertAlmostEqual(small * 1.5, large, places=4)


class NameTest(unittest.TestCase):
    def check(self, cluster, *rows, top=2):
        """名前の範囲が泡の中にあり、アイコンにも掛からないこと。"""
        place, (bubble,) = cluster.name_place, cluster.bubbles
        for point in corners(place):
            self.assertLess(math.dist(point, (bubble.x, bubble.y)), bubble.radius)
        for boxes in desk(rows, top=top).values():
            for box in boxes:
                self.assertFalse(overlap(place, box))

    def test_name_sits_above_the_icons_inside_the_bubble(self):
        for rows in (("aa", "aa"), ("aaaaa",), ("a", "a", "a")):
            (cluster,) = lay(*rows, name=2, top=200)
            self.check(cluster, *rows, top=200)
            self.assertFalse(cluster.name_below)
            self.assertLess(cluster.name_place[3], 201)

    def test_name_goes_below_at_the_top_of_the_screen(self):
        (cluster,) = lay("aa", "aa", name=2)
        self.check(cluster, "aa", "aa")
        self.assertTrue(cluster.name_below)
        self.assertGreater(cluster.name_place[1], 180)

    def test_name_moves_beside_the_icons_when_both_ends_are_taken(self):
        """縦の列の上と下に別のアイコンがあっても、円の中の空いた所に書く。"""
        rows = ("b", "a", "a", "a", "a", "a", "c")
        cluster = lay(*rows, name=2)[0]
        self.check(cluster, *rows)
        self.assertGreater(cluster.name_place[0], BOX[0])

    def test_names_of_different_areas_do_not_overlap(self):
        for rows in (("ab", "ab"), ("aabb", "ccdd"), ("a.b", "...", "c.d")):
            places = [cluster.name_place for cluster in lay(*rows, name=3)
                      if cluster.name_place]
            self.assertGreater(len(places), 1)
            for index, one in enumerate(places):
                for other in places[:index]:
                    self.assertFalse(overlap(one, other), rows)

    def test_no_name_where_there_is_no_room(self):
        self.assertIsNone(lay("aa")[0].name_place)
        rows = ("bbb", "bab", "bbb")
        area, _around = lay_bubbles(
            [Members(tuple((x, y, x + 76, y + 98) for x, y, *_rest in icons), 2.0)
             for _letter, icons in sorted(desk(rows, top=100).items())],
            (), 24, SCREEN)
        self.assertIsNone(area.name_place)
        self.assertFalse(area.name_below)


class AnyDeskTest(unittest.TestCase):
    """乱数で作った並びでも、エリアの数だけ円ができ、中の物が入ること。"""

    KINDS = {"a": "app", "b": "image", "c": "folder", "d": "document"}

    def test_every_area_is_one_circle_around_its_icons(self):
        monitor, named = Monitor(*SCREEN, id="m", primary=True), 0
        total = 0
        for seed in range(40):
            rng = random.Random(seed)
            spots = rng.sample([(c, r) for c in range(18) for r in range(10)],
                               rng.randint(4, 45))
            if seed % 2:
                spots = [(index // 10, index % 10) for index in range(len(spots))]
            icons = []
            for column, row in spots:
                letter, (x, y) = rng.choice("abcd"), (column * 76, 2 + row * 98)
                icons.append({"name": f"{letter}{x},{y}", "kind": self.KINDS[letter],
                              "x": x, "y": y, "cell": CELL, "rect": (x, y, x + 76, y + 85)})
            boxes = {icon["name"]: icon["rect"] for icon in icons}
            for group in areas_from_positions(icons, [monitor], rule={"unit": "kind"}):
                bubble, = group["bubbles"].bubbles
                for name in group["items"]:
                    for point in corners(boxes[name], 9):
                        self.assertLess(math.dist(point, (bubble.x, bubble.y)),
                                        bubble.radius)
                total += 1
                place = group["bubbles"].name_place
                named += bool(place)
                for box in boxes.values() if place else ():
                    self.assertFalse(overlap(place, box))
        # 種類が入り乱れた並びでも、名前は半分より多くのエリアに出る。
        self.assertGreater(named, 0.5 * total)


if __name__ == "__main__":
    unittest.main()
