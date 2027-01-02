"""丸い泡の並べ方（bubbles、bubble_walls）の試験。乱数の並びでも確かめる。"""
import math
import random
import unittest

from areamarker.bubble_sim import BubbleShape
from areamarker.bubble_walls import (
    APART, LOOSE, Bubble, Wall, enclosing_circle, hull, nearest, parting,
)
from areamarker.bubbles import Members, lay_bubbles
from areamarker.monitors import Monitor
from areamarker.positions import areas_from_positions

#: 本物の Windows（拡大率 100%）の升目と、名前が 2 行のアイコンの矩形。
CELL, BOX = (76, 98), (76, 85)
SCREEN = (0, 0, 1368, 1000)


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


def lay(*rows, unit=1.0, name=0.0, whole=False, each=False, top=2, pad=24):
    """文字ごとに 1 つのエリアにする。「x」はどのエリアにも入れない。"""
    icons = desk(rows, unit, top)
    loose = icons.pop("x", [])
    return lay_bubbles(
        [Members(tuple(icons[letter]), tuple(edge * unit for edge in CELL),
                 name, whole) for letter in sorted(icons)],
        loose, pad * unit, tuple(edge * unit for edge in SCREEN), unit, each)


def outline(bubble):
    """揺れる前の縁を、点の並びで返す。"""
    return [sample[:2] for sample in BubbleShape(bubble, SCREEN).samples]


def inside(point, line) -> bool:
    x, y = point
    odd = False
    for (ax, ay), (bx, by) in zip(line, line[1:] + line[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            odd = not odd
    return odd


def spots(box, depth):
    """矩形を depth だけ縮めた中の、升目の点。"""
    x0, y0, x1, y1 = (box[0] + depth, box[1] + depth, box[2] - depth, box[3] - depth)
    return [(x0 + (x1 - x0) * i / 4, y0 + (y1 - y0) * j / 4)
            for i in range(5) for j in range(5)]


def overlap(one, other) -> bool:
    return one[0] < other[2] and other[0] < one[2] \
        and one[1] < other[3] and other[1] < one[3]


class GeometryTest(unittest.TestCase):
    def test_enclosing_circle_is_the_smallest(self):
        rng = random.Random(3)
        for count in (1, 2, 3, 8, 40):
            for _ in range(20):
                points = [(rng.uniform(0, 900), rng.uniform(0, 500))
                          for _ in range(count)]
                x, y, radius = enclosing_circle(points)
                far = [math.dist((x, y), point) for point in points]
                self.assertLessEqual(max(far), radius + 1e-6)
                # 縁に載る点が半円に収まっていれば、もっと小さくできる。
                angles = sorted(
                    math.atan2(py - y, px - x) for (px, py), away in zip(points, far)
                    if away > radius - 1e-6) if count > 1 else [0, math.pi]
                gaps = [(after - before) % math.tau for before, after in zip(
                    angles, angles[1:] + angles[:1])]
                self.assertLessEqual(max(gaps), math.pi + 1e-6)

    def test_hull_keeps_only_the_outer_corners(self):
        self.assertEqual(sorted(hull([(0, 0), (4, 0), (4, 4), (0, 4), (2, 2), (2, 0)])),
                         [(0, 0), (0, 4), (4, 0), (4, 4)])

    def test_nearest_point_of_a_shape(self):
        square = hull([(0, 0), (10, 0), (10, 10), (0, 10)])
        self.assertEqual(nearest(square, 4, 5), (4, 5))
        self.assertEqual(nearest(square, 20, 5), (10, 5))
        self.assertEqual(nearest(square, -3, -4), (0, 0))

    def test_parting_line_keeps_both_sides_whole(self):
        one, other = hull([(0, 0), (10, 0), (0, 10)]), hull([(9, 9), (20, 9), (20, 20)])
        nx, ny, near, far = parting(one, other, 0.0, 1.0)
        self.assertGreaterEqual(far - near, 2.0)
        self.assertTrue(all(x * nx + y * ny <= near + 1e-9 for x, y in one))
        self.assertTrue(all(x * nx + y * ny >= far - 1e-9 for x, y in other))

    def test_moved_bubble_keeps_its_walls_in_place(self):
        wall = Wall(0.6, 0.8, 30.0, True, -12.0, 20.0)
        bubble = Bubble(100.0, 50.0, 40.0, (wall,))
        self.assertEqual(bubble.moved(7, -3).walls, (wall,))
        moved = wall.moved(5, 2)
        for x, y in ((118, 74), (90, 10)):
            self.assertAlmostEqual(
                (x - 100) * 0.6 + (y - 50) * 0.8 - wall.far,
                (x - 105) * 0.6 + (y - 52) * 0.8 - moved.far)
        foot = (100 + 0.6 * 30 - 0.8 * wall.low, 50 + 0.8 * 30 + 0.6 * wall.low)
        self.assertAlmostEqual(
            (foot[1] - 52) * 0.6 - (foot[0] - 105) * 0.8, moved.low)

    def test_room_across_a_bubble(self):
        bubble = Bubble(0.0, 0.0, 50.0, (Wall(1.0, 0.0, 20.0),))
        self.assertEqual(bubble.across(0, 0), (-50.0, 20.0))
        left, right = bubble.across(-30, 30, 0)
        self.assertAlmostEqual(left, -40.0)
        self.assertEqual(right, 20.0)
        under = Bubble(0.0, 0.0, 50.0, (Wall(0.0, 1.0, 10.0),)).across(5, 20)
        self.assertGreater(under[0], under[1])


class LayoutTest(unittest.TestCase):
    def test_a_bubble_alone_is_a_circle(self):
        """石けんの膜は、いちばん小さい面積の球になる。"""
        for rows, most in (("a",), 60), (("aa", "aa"), 125), (("aaa", "aaa"), 150):
            with self.subTest(rows=rows):
                (cluster,) = lay(*rows, top=300)
                bubble, = cluster.bubbles
                self.assertEqual(bubble.walls, ())
                self.assertLess(bubble.radius, most)
                for box in desk(rows, top=300)["a"]:
                    for point in spots(box, 12):
                        self.assertLess(math.dist(point, (bubble.x, bubble.y)),
                                        bubble.radius)

    def test_one_area_is_never_split(self):
        """並びの長さや名前の行数が違っても、エリア 1 つは泡 1 つで包む。"""
        for rows in (["a"] * 9, ["a" * 9], ["aa"] * 9, ["aa", "a", "a"],
                     ["aaa", "a", "aa"]):
            for name in (0, 2):
                with self.subTest(rows=rows, name=name):
                    (cluster,) = lay(*rows, name=name, top=100)
                    bubble, = cluster.bubbles
                    line = outline(bubble)
                    for box in desk(rows, top=100)["a"]:
                        for point in spots(box, 12):
                            self.assertTrue(inside(point, line))
        for count in range(1, 10):
            boxes = tuple((300, 5 + 98 * i, 378, 75 + 98 * i + 15 * (i in (2, 3, 5)))
                          for i in range(count))
            (cluster,) = lay_bubbles([Members(boxes, (78, 98), 2.4)], (), 24, SCREEN)
            self.assertEqual(len(cluster.bubbles), 1)

    def test_a_long_bubble_swells_evenly_without_corners(self):
        (cluster,) = lay("a", "a", "a", "a", "a", "a", top=100)
        bubble, = cluster.bubbles
        line = outline(bubble)
        left, top, right, bottom = (pick(values) for pick, values in zip(
            (min, min, max, max), [*zip(*line)] * 2))
        x0, y0, x1, y1 = 0, 100, 76, 100 + 5 * 98 + 85
        gaps = (x0 - left, y0 - top, right - x1, bottom - y1)
        self.assertLess(max(gaps) - min(gaps), 2)
        self.assertGreater(min(gaps), 15)
        samples = BubbleShape(bubble, SCREEN).samples
        for one, two in zip(samples, samples[1:] + samples[:1]):
            self.assertLess(math.acos(min(1, one[2] * two[2] + one[3] * two[3])), 0.5)

    def test_plain_rows_stay_round_next_to_other_areas(self):
        """四角い並びは、隣に何があっても枠の形にしない。"""
        for rows in (("ab", "c", "c", "c", "c", "b"), ("aa", "bb", "cc"),
                     ("aacc", "aacc", "abbb"), ("aa", "ba", "bcc", "bcc"),
                     ("a", "b", "c", "b", "a")):
            letters = sorted(set("".join(rows)))
            for name in (0, 2, 4):
                with self.subTest(rows=rows, name=name):
                    for letter, cluster in zip(letters, lay(*rows, name=name)):
                        boxes = desk(rows)[letter]
                        x0, y0 = (min(box[at] for box in boxes) for at in (0, 1))
                        x1, y1 = (max(box[at] for box in boxes) for at in (2, 3))
                        mixed = any(overlap((x0, y0, x1, y1), box) for other in letters
                                    if other != letter for box in desk(rows)[other])
                        self.assertEqual(len(cluster.bubbles), 0 if mixed else 1)

    def test_area_around_others_falls_back_to_its_frame(self):
        """ほかのアイコンが並びの中に入り込んでいたら、枠の形で描く。"""
        (cluster,) = lay("aaa", "axa", "aaa", name=2)
        self.assertEqual((cluster.bubbles, cluster.name_place), ((), None))

    def test_touching_bubbles_share_one_flat_wall(self):
        (cluster,) = lay("a", "a", each=True)
        upper, lower = cluster.bubbles
        (one,), (other,) = upper.walls, lower.walls
        self.assertTrue(one.shared and other.shared)
        self.assertAlmostEqual(one.nx, -other.nx)
        self.assertAlmostEqual(one.ny, -other.ny)
        # 2 つの膜は同じ線の上にあり、間は空かない。
        self.assertAlmostEqual(upper.y + one.far, lower.y - other.far)
        # 2 つの円の交わる所を通る。
        half = math.sqrt(upper.radius ** 2 - one.far ** 2)
        self.assertAlmostEqual(half, math.sqrt(
            lower.radius ** 2 - other.far ** 2), delta=1)
        self.assertAlmostEqual(one.high, half, delta=2)

    def test_outer_and_shared_films_meet_at_120_degrees(self):
        """3 枚の膜は、どの 2 枚の間も 120 度で出会うときに釣り合う。"""
        for rows in (("a", "a", "a", "a"), ("aaaa",)):
            (cluster,) = lay(*rows, each=True, top=300)
            for one, two in zip(cluster.bubbles, cluster.bubbles[1:]):
                far = math.dist((one.x, one.y), (two.x, two.y))
                angle = math.degrees(math.acos(
                    (one.radius ** 2 + two.radius ** 2 - far ** 2)
                    / (2 * one.radius * two.radius)))
                self.assertAlmostEqual(angle, 60, delta=3)

    def test_no_hole_where_three_bubbles_meet(self):
        for rows, name in ((("aa", "a"), 0), (("aa", "a", "a"), 3), (("aaa", "aaa"), 0)):
            with self.subTest(rows=rows, name=name):
                (cluster,) = lay(*rows, each=True, name=name)
                lines = [outline(bubble) for bubble in cluster.bubbles]
                for x in range(66, 88):
                    for y in range(78, 112):
                        # 膜の線の真上は、どちらの中でもないことがある。
                        self.assertTrue(any(
                            inside((x + dx, y + dy), line) for line in lines
                            for dx, dy in ((0.03, 0.01), (-0.4, 0.3), (0.3, -0.4))),
                            (x, y))

    def test_bubbles_of_different_areas_keep_apart(self):
        one, other = lay("ab")
        (left,), (right,) = one.bubbles, other.bubbles
        edge = max(x for x, _y in outline(left))
        self.assertGreaterEqual(
            min(x for x, _y in outline(right)) - edge, APART - 0.1)
        self.assertFalse(any(wall.shared for wall in left.walls + right.walls))

    def test_each_icon_can_have_its_own_bubble(self):
        for cluster, count in zip(lay("aab", "a.b", each=True), (3, 2)):
            self.assertEqual(len(cluster.bubbles), count)

    def test_icons_outside_the_area_are_not_covered(self):
        for rows in (("aaa", "axa", "aaa"), ("aax", "aaa"), ("axa",), ("xaaaax",)):
            for each in (False, True):
                with self.subTest(rows=rows, each=each):
                    (cluster,) = lay(*rows, each=each)
                    lines = [outline(bubble) for bubble in cluster.bubbles]
                    for box in desk(rows)["x"]:
                        for point in spots(box, 12 + LOOSE):
                            self.assertFalse(any(inside(point, line) for line in lines))

    def test_a_group_kept_together_is_one_bubble_over_everything(self):
        one, other = lay("a..b..a", whole=True)
        bubble, = one.bubbles
        across = [x for x, _y in outline(bubble)]
        self.assertGreater(max(across) - min(across), 7 * CELL[0])
        self.assertEqual(other.bubbles[0].walls, ())

    def test_display_scale_changes_only_the_size(self):
        for rows in (("aab", "axb", "a"), ("aaaaaa",)):
            usual, fine = lay(*rows, name=2), lay(*rows, name=2, unit=1.5)
            for one, other in zip(usual, fine):
                self.assertEqual(len(one.bubbles), len(other.bubbles))
                for a, b in zip(one.bubbles, other.bubbles):
                    for small, large in ((a.x, b.x), (a.y, b.y), (a.radius, b.radius)):
                        self.assertAlmostEqual(small * 1.5, large, places=4)


class NameTest(unittest.TestCase):
    def check(self, cluster, *rows, top=2):
        """名前の範囲が泡の中にあり、アイコンにも掛からないこと。"""
        place = cluster.name_place
        self.assertTrue(any(
            all(inside(point, outline(bubble)) for point in spots(place, 1))
            for bubble in cluster.bubbles), place)
        for boxes in desk(rows, top=top).values():
            for box in boxes:
                self.assertFalse(overlap(place, box))

    def test_name_keeps_away_from_icons_of_other_bubbles(self):
        """別の泡のアイコンの真下に名前を書くと、そのアイコンの名前に見える。"""
        for count in range(2, 10):
            boxes = tuple((0, 5 + 98 * i, 78, 75 + 98 * i + 15 * (i in (2, 3)))
                          for i in range(count))
            (cluster,) = lay_bubbles([Members(boxes, (78, 98), 2.4)], (), 24, SCREEN)
            self.assertTrue(cluster.name_below)
            self.assertGreaterEqual(cluster.name_place[1], boxes[-1][3])
            (cluster,) = lay_bubbles(
                [Members(boxes, (78, 98), 2.4)], (), 24, SCREEN, each=True)
            self.assertGreaterEqual(cluster.name_place[1], boxes[-1][3])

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

    def test_name_keeps_off_the_icons_around(self):
        rows = ("bbb", "bab", "b.b")
        area, _around = lay(*rows, name=2, top=100)
        self.check(area, *rows, top=100)

    def test_no_name_where_there_is_no_room(self):
        self.assertIsNone(lay("aa")[0].name_place)
        rows = ("bbb", "bab", "bbb")
        area, _around = lay_bubbles(
            [Members(tuple((x, y, x + 76, y + 98) for x, y, *_rest in icons), CELL, 2.0)
             for _letter, icons in sorted(desk(rows, top=100).items())],
            (), 24, SCREEN)
        self.assertIsNone(area.name_place)
        self.assertFalse(area.name_below)


def scattered(seed):
    """左から詰めた列、かたまり、ばらばらの並びを、乱数で作る。"""
    rng = random.Random(seed)
    rows = [["."] * 18 for _ in range(10)]
    if seed % 3 == 0:
        for index in range(rng.randint(5, 45)):
            rows[index % 10][index // 10] = rng.choice("abcx")
    elif seed % 3 == 1:
        for _ in range(rng.randint(2, 7)):
            left, top = rng.randint(0, 14), rng.randint(0, 7)
            letter = rng.choice("abcx")
            for row in range(top, min(10, top + rng.randint(1, 3))):
                for column in range(left, min(18, left + rng.randint(1, 4))):
                    rows[row][column] = letter
    else:
        for _ in range(rng.randint(6, 40)):
            rows[rng.randrange(10)][rng.randrange(18)] = rng.choice("abcx")
    return ["".join(row) for row in rows]


class AnyDeskTest(unittest.TestCase):
    """どんな並びでも、泡として正しい形になること。"""

    KINDS = {"a": "app", "b": "image", "c": "folder", "x": None}

    def scenes(self, count, unit="kind"):
        """(並び, 泡の形, エリアの一覧, 泡ごとの (エリアの番号, 泡, 縁))。"""
        monitor = Monitor(*SCREEN, id="m", primary=True)
        for seed in range(count):
            rows = scattered(seed)
            icons = [{"name": f"{letter}{x:g},{y:g}", "kind": self.KINDS[letter] or "zip",
                      "x": x, "y": y, "cell": CELL, "rect": (x, y, right, bottom)}
                     for letter, boxes in desk(rows).items()
                     for x, y, right, bottom in boxes]
            for shape in ("round", "each"):
                groups = areas_from_positions(
                    icons, [monitor], bubble_shape=shape, hidden=("その他",),
                    rule={"unit": unit})
                yield rows, shape, icons, groups, [
                    (index, bubble, BubbleShape(bubble, SCREEN))
                    for index, group in enumerate(groups)
                    for bubble in group["bubbles"].bubbles]

    def test_icons_are_inside_their_own_bubbles_only(self):
        for rows, shape, icons, groups, made in self.scenes(48):
            lines = [(owner, [sample[:2] for sample in form.samples])
                     for owner, _bubble, form in made]
            # 泡で包めずに枠の形で描くエリアは、frames の試験で見る。
            framed = {name for group in groups if not group["bubbles"].bubbles
                      for name in group["items"]}
            owners = {name: index for index, group in enumerate(groups)
                      for name in group["items"] if name not in framed}
            with self.subTest(rows=rows, shape=shape):
                for icon in icons:
                    own = owners.get(icon["name"])
                    # 絵は矩形より狭く、四隅は空いている。
                    x0, y0, x1, y1 = icon["rect"]
                    for point in ((x0 + 20, y0 + 8), (x1 - 20, y0 + 8),
                                  (x0 + 9, y1 - 12), (x1 - 9, y1 - 12)):
                        found = {owner for owner, line in lines if inside(point, line)}
                        self.assertEqual(found, set() if own is None else {own})

    def test_one_bubble_for_one_area(self):
        # 種類が入り乱れた並びほど、丸では包めず、枠の形になるエリアが増える。
        for unit, most in (("near", 0.05), ("kind", 0.08)):
            areas = framed = 0
            for _rows, shape, _icons, groups, made in self.scenes(48, unit):
                if shape == "round":
                    areas += len(groups)
                    framed += len(groups) - len(made)
                    self.assertEqual(len({owner for owner, *_rest in made}), len(made))
            self.assertLess(framed, most * areas)

    def test_bubbles_of_different_areas_never_overlap(self):
        for rows, shape, _icons, _groups, made in self.scenes(24):
            lines = [(owner, [sample[:2] for sample in form.samples])
                     for owner, _bubble, form in made]
            with self.subTest(rows=rows, shape=shape):
                for owner, line in lines:
                    for other, there in lines:
                        self.assertFalse(owner != other and any(
                            inside(point, there) for point in line))

    def test_outline_is_round_or_pressed_and_never_dented(self):
        for rows, shape, _icons, _groups, made in self.scenes(24):
            with self.subTest(rows=rows, shape=shape):
                for _owner, bubble, form in made:
                    turned, samples = 0.0, form.samples
                    joined = any(wall.shared for wall in bubble.walls)
                    for one, two in zip(samples, samples[1:] + samples[:1]):
                        x, y = one[0] - bubble.x, one[1] - bubble.y
                        if not bubble.arcs:
                            self.assertLess(math.hypot(x, y),
                                            bubble.radius + (8 if joined else 0.01))
                        for wall in bubble.walls:
                            # 隣の泡が届いていない所は、膜より外へ膨らむ。
                            self.assertLess(x * wall.nx + y * wall.ny,
                                            wall.far + (16 if wall.shared else 8
                                                        if joined else 0.01))
                        bent = math.atan2(one[2] * two[3] - one[3] * two[2],
                                          one[2] * two[2] + one[3] * two[3])
                        # へこんでよいのは、隣と分け合う膜の端の角と、1 個ずつの
                        # 泡が 2 方向から押されたときの、膜どうしの角（5 度ほど）だけ。
                        self.assertGreater(bent, -0.2 if joined else -0.1
                                           if shape == "each" else -1e-6)
                        turned += bent
                    self.assertAlmostEqual(turned, math.tau, places=4)

    def test_bubbles_are_flat_only_where_they_touch(self):
        # 種類で分けると、辺の一部だけが隣に触れる並びが増える。
        for unit, most in (("near", 0.01), ("kind", 0.05)):
            self.assertLess(self.bare_share(unit), most)

    def bare_share(self, unit) -> float:
        """平らなのに、どこにも触れていない縁の割合。"""
        bare = total = 0.0
        for _rows, _shape, _icons, _groups, made in self.scenes(24, unit):
            lines = [[sample[:2] for sample in form.samples]
                     for _owner, _bubble, form in made]
            for number, (_owner, _bubble, form) in enumerate(made):
                samples = form.samples
                for one, two in zip(samples, samples[1:] + samples[:1]):
                    size = math.dist(one[:2], two[:2])
                    total += size
                    if one[4] == 1 or math.dist(one[2:4], two[2:4]) > 1e-6:
                        continue                        # 平らではない
                    for step in range(4):
                        part = (step + 0.5) / 4
                        point = [a + (b - a) * part + 9 * out for a, b, out in zip(
                            one, two, one[2:4])]
                        if not any(inside(point, line) for index, line in
                                   enumerate(lines) if index != number):
                            bare += size / 4
        self.assertGreater(total, 50000)
        # 囲まないアイコンに押された所も、ここでは「触れていない」に入る。
        return bare / total


if __name__ == "__main__":
    unittest.main()
