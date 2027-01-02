"""アイコンに沿う枠の形の試験。本物の Windows の升目で、乱数の並びも確かめる。"""

import itertools
import math
import random
import unittest

from areamarker.effect_sim import MODES, AreaPanel, AreaShape, EffectSim
from areamarker.frames import (
    bounds_of, box_corners, corners_of, edge_side, lay_frames, name_below, rounded,
    spaced,
)
from areamarker.grouping import find_groups, normalize_groups, same_icon
from areamarker.monitors import Monitor
from areamarker.positions import areas_from_positions

#: 本物の Windows（拡大率 100%）の升目と、名前が 1 行・2 行のときの矩形の高さ。
CELL, HEIGHTS = (78, 98), (70, 85)


def desk(spots, unit=1.0, rng=None, kinds=None, origin=(1, 6)):
    """(列, 段) の並びから、本物と同じ大きさのアイコンを作る。"""
    wide, tall = (round(edge * unit) for edge in CELL)
    made = []
    for index, (column, row) in enumerate(spots):
        x, y = round(origin[0] + column * wide), round(origin[1] + row * tall)
        height = rng.choice(HEIGHTS) if rng else HEIGHTS[0]
        made.append({
            "name": f"n{index}", "x": x + round(15 * unit), "y": y + 2,
            "kind": kinds[index] if kinds else
            rng.choice(("app", "image", "folder")) if rng else "app",
            "cell": (wide, tall),
            "rect": (x, y, x + wide, y + round(height * unit))})
    return made


def screen(unit=1.0):
    wide, tall = round(1024 * unit), round(768 * unit)
    return Monitor(0, 0, wide, tall, primary=True, scale=unit,
                   work=(0, 0, wide, tall - round(48 * unit)))


def pieces(edges):
    """枠の中を、重ならない矩形に分ける。"""
    points = [edge[:2] for edge in edges]
    sides = list(zip(points, points[1:] + points[:1]))
    xs = sorted({x for x, _y in points})
    made = []
    for left, right in zip(xs, xs[1:]):
        ys = sorted(a[1] for a, b in sides
                    if a[1] == b[1] and min(a[0], b[0]) <= left
                    and right <= max(a[0], b[0]))
        made += [(left, top, right, bottom)
                 for top, bottom in zip(ys[::2], ys[1::2])]
    return made


def shared(one, other) -> float:
    """2 つの矩形が重なっている広さ。"""
    wide = min(one[2], other[2]) - max(one[0], other[0])
    tall = min(one[3], other[3]) - max(one[1], other[1])
    return wide * tall if wide > 0 and tall > 0 else 0


def shrunk(rect, depth):
    return (rect[0] + depth, rect[1] + depth, rect[2] - depth, rect[3] - depth)


def size(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


class CornersTest(unittest.TestCase):
    def test_outline_of_joined_boxes(self):
        self.assertEqual(corners_of([(0, 0, 10, 10)]), box_corners((0, 0, 10, 10)))
        self.assertEqual(
            corners_of([(0, 0, 20, 10), (10, 0, 20, 30)]),
            [(0, 0), (20, 0), (20, 30), (10, 30), (10, 10), (0, 10)])

    def test_a_hole_is_filled_unless_something_is_in_it(self):
        ring = [(0, 0, 30, 10), (0, 0, 10, 30), (20, 0, 30, 30), (0, 20, 30, 30)]
        self.assertEqual(corners_of(ring), box_corners((0, 0, 30, 30)))
        self.assertEqual(corners_of(ring, [(40, 15)]), box_corners((0, 0, 30, 30)))
        self.assertIsNone(corners_of(ring, [(15, 15)]))

    def test_no_area_is_lost_or_added(self):
        rng = random.Random(2)
        for _ in range(200):
            cells = {(0, 0)}
            for _step in range(rng.randint(1, 14)):
                x, y = rng.choice(sorted(cells))
                dx, dy = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
                cells.add((x + dx, y + dy))
            rects = [(10 * x, 10 * y, 10 * x + 10, 10 * y + 10) for x, y in cells]
            made = pieces(corners_of(rects))
            # 埋めた穴の分だけ広くなることはあるが、狭くはならない。
            self.assertTrue(all(
                sum(shared(piece, rect) for piece in made) == 100 for rect in rects))
            self.assertLessEqual(sum(map(size, made)), size(bounds_of(rects)))


class FrameTest(unittest.TestCase):
    """どの並びでも、枠・ほかのアイコン・名前が重ならないこと。"""

    def layouts(self, count, unit):
        for number in range(count):
            rng = random.Random(number)
            spots = rng.sample(list(itertools.product(range(9), range(6))),
                               rng.randint(2, 26))
            icons = desk(spots, unit, rng)
            rule = {"unit": rng.choice(("near", "kind", "groups")),
                    "horizontal": rng.random() < 0.8,
                    "vertical": rng.random() < 0.7,
                    "diagonal": rng.random() < 0.3,
                    "gap": rng.choice((0, 0, 1, 2)),
                    "singles": rng.random() < 0.7,
                    "shape": rng.choice(("fit", "fit", "box")),
                    "padding": rng.choice((0, 8, 24, 64))}
            groups = [{"name": "仕事の資料", "enabled": rng.random() < 0.8,
                       "items": [icon["name"] for icon in icons
                                 if rng.random() < 0.3]}]
            yield number, rule, icons, areas_from_positions(
                icons, [screen(unit)], rule=rule, registered=groups)

    def test_nothing_overlaps(self):
        for unit in (1.0, 1.25, 1.5, 2.0):
            bite = math.ceil(round(4 * unit) / 2)   # 隣と触れた枠が削る幅
            limit = screen(unit).work
            for number, rule, icons, made in self.layouts(250, unit):
                boxes = {icon["name"]: icon["rect"] for icon in icons}
                parts = [pieces(area["edges"]) for area in made]
                with self.subTest(unit=unit, number=number, rule=rule):
                    for area, inside in zip(made, parts):
                        for name, box in boxes.items():
                            core = shrunk(box, bite)
                            self.assertEqual(
                                sum(shared(part, core) for part in inside),
                                size(core) if name in area["items"] else 0,
                                (name, area))
                        self.assertLessEqual(limit[0], area["rect"][0])
                        self.assertLessEqual(limit[1], area["rect"][1])
                        self.assertLessEqual(area["rect"][2], limit[2])
                    for one, other in itertools.combinations(parts, 2):
                        self.assertFalse(any(
                            shared(shrunk(a, -1), b) for a in one for b in other))

    def test_names_are_read_beside_the_icons(self):
        for unit in (1.0, 1.5):
            named = 0
            for number, rule, icons, made in self.layouts(250, unit):
                for area in made:
                    place = area["name_place"]
                    if place is None:
                        continue
                    named += 1
                    with self.subTest(unit=unit, number=number, rule=rule):
                        self.assertGreaterEqual(place[3] - place[1], 11 * unit)
                        self.assertEqual(size(place), sum(
                            shared(place, part) for part in pieces(area["edges"])))
                        self.assertFalse(any(
                            shared(place, shrunk(icon["rect"], 3 * unit))
                            for icon in icons))
                        # 線が通るのは、枠の外と接する側だけ。
                        left, top, right, bottom = place
                        within = [any(shared((left, y, right, y + 1), part)
                                      for part in pieces(area["edges"]))
                                  for y in (top - 1, bottom)]
                        below = name_below(area["edges"], place)
                        self.assertEqual(within, [below, not below])
            self.assertGreater(named, 0)

    def test_name_goes_below_at_the_top_of_the_screen(self):
        made, = areas_from_positions(desk([(0, 0)]), [screen()])
        self.assertEqual(made["rect"], (0, 0, 103, 100))
        self.assertEqual(made["name_place"], (0, 76, 103, 100))
        made, = areas_from_positions(desk([(0, 1)]), [screen()])
        self.assertEqual(made["name_place"], (0, 80, 103, 104))
        made, = areas_from_positions(desk([(0, 1)]), [screen()], names=False)
        self.assertIsNone(made["name_place"])

    def test_touching_neighbours_keep_a_gap_and_readable_names(self):
        icons = desk([(3, 1), (3, 2), (4, 1), (4, 2)],
                     kinds=("app", "image", "folder", "app"))
        made = areas_from_positions(icons, [screen()], rule={"unit": "kind"})
        self.assertEqual(len(made), 4)
        for area in made:
            top, bottom = area["name_place"][1::2]
            self.assertGreaterEqual(bottom - top, 22)
        rects = [area["rect"] for area in made]
        self.assertEqual(rects[1][0] - rects[0][2], 4)
        self.assertEqual(rects[2][1] - rects[0][3], 4)

    def test_bent_rows_follow_the_icons(self):
        icons = desk([(3, 1), (3, 2), (4, 2)])
        made, = areas_from_positions(icons, [screen()])
        self.assertEqual(len(made["edges"]), 6)
        # 角の升目のほかのアイコンは、囲まない。
        icons = desk([(3, 1), (3, 2), (4, 2), (4, 1)],
                     kinds=("app", "app", "app", "image"))
        bent, other = areas_from_positions(
            icons, [screen()], rule={"unit": "kind"})
        self.assertEqual((len(bent["items"]), len(bent["edges"])), (3, 6))
        self.assertEqual(len(other["edges"]), 4)
        # 四角を選べば、切り分けて四角にする。
        made = areas_from_positions(
            icons, [screen()], rule={"unit": "kind", "shape": "box"})
        self.assertEqual(sorted(len(one["edges"]) for one in made), [4, 4, 4])

    def test_icons_put_anywhere_give_sound_outlines(self):
        """手で置いた並びでも、辺がつぶれず、裏返らないこと。"""
        for number in range(400):
            rng = random.Random(number)
            unit = rng.choice((1.0, 1.5))
            icons = desk([(rng.uniform(-1, 13), rng.uniform(-1, 7.6))
                          for _ in range(rng.randint(1, 24))], unit, rng)
            view = screen(unit)
            made = areas_from_positions(icons, [view], rule={
                "unit": rng.choice(("near", "kind")), "gap": rng.randint(0, 3),
                "diagonal": rng.random() < 0.4,
                "padding": rng.choice((0, 8, 24, 64))})
            for area in made:
                corners = [edge[:2] for edge in area["edges"]]
                ends = corners[1:] + corners[:1]
                sides = [edge_side(*pair) for pair in zip(corners, ends)]
                turns = [(after - before) % 4 for before, after in zip(
                    sides, sides[1:] + sides[:1])]
                with self.subTest(number=number, items=area["items"]):
                    self.assertTrue(all(map(math.dist, corners, ends)))
                    self.assertLessEqual(set(turns), {1, 3})
                    self.assertEqual(turns.count(1) - turns.count(3), 4)
                    for mode in MODES:
                        AreaShape(AreaPanel(
                            name="", rect=area["rect"], color=(1, 2, 3),
                            bounds=(0, 0, view.width, view.height), items=("x",),
                            edges=area["edges"], scale=unit), mode)

    def test_slit_left_by_a_wide_margin_is_filled(self):
        """余白で細い隙間になる切れ込みは、中が空いていれば埋めること。"""
        spots = [(3, 1), (3, 2), (4, 2), (5, 2), (5, 1)]
        for padding, corners in ((24, 8), (64, 4)):
            made, = areas_from_positions(
                desk(spots), [screen()], rule={"padding": padding})
            self.assertEqual(len(made["edges"]), corners)
        made = areas_from_positions(
            desk([*spots, (4, 1)], kinds=("app",) * 5 + ("image",)), [screen()],
            rule={"padding": 64, "unit": "kind"})
        self.assertEqual(sorted(len(area["edges"]) for area in made), [4, 8])

    def test_small_shifts_do_not_make_steps(self):
        """升目の幅の 1/4 より細かい段が、左右のどちらにも残らないこと。"""
        made, = areas_from_positions(
            desk([(3, 1), (3 + 19 / 78, 2), (3 + 21 / 78, 3)]), [screen()],
            rule={"padding": 0})
        xs = sorted({x for x, *_rest in made["edges"]})
        self.assertEqual(xs, [235, 256, 313, 334])

    def test_labels_of_two_lines_do_not_make_steps(self):
        icons = desk([(3, 1), (4, 1), (5, 1)])
        left, top, right, bottom = icons[1]["rect"]
        icons[1]["rect"] = (left, top, right, bottom + 15)
        made, = areas_from_positions(icons, [screen()])
        self.assertEqual(len(made["edges"]), 4)

    def test_selecting_an_icon_does_not_move_the_frame(self):
        icons = desk([(3, 1)])
        before, = areas_from_positions(icons, [screen()])
        left, top, right, bottom = icons[0]["rect"]
        for more, same in ((60, False), (120, False)):
            icons[0]["rect"] = (left, top, right, bottom + more)
            after, = areas_from_positions(icons, [screen()])
            # 長い名前を全部出しても、次の段の手前まで。
            self.assertLessEqual(after["rect"][3], top + CELL[1] + 24)
            self.assertEqual(after["rect"] == before["rect"], same)

    def test_frames_inside_one_big_frame(self):
        """離れていても 1 つにするグループの枠と、その中の物が重ならないこと。"""
        seen = 0
        for number in range(400):
            rng = random.Random(number)
            unit = rng.choice((1.0, 1.5))
            spots = rng.sample(list(itertools.product(range(9), range(6))),
                               rng.randint(4, 20))
            icons = desk(spots, unit, rng)
            made = areas_from_positions(
                icons, [screen(unit)], rule={
                    "together": True, "unit": rng.choice(("near", "kind")),
                    "shape": rng.choice(("fit", "box")),
                    "padding": rng.choice((8, 24, 64))},
                registered=[{"name": "仕事", "items": ["n0", "n1", "n2"]}])
            boxes = {icon["name"]: icon["rect"] for icon in icons}
            whole, = (area for area in made if area.get("registered"))
            around, space = whole["rect"], round(4 * unit)
            for area in made:
                middle = [(box[0] + box[2]) / 2 for box in (area["rect"],)] + [
                    (area["rect"][1] + area["rect"][3]) / 2]
                with self.subTest(number=number, items=area["items"]):
                    place = area["name_place"]
                    self.assertFalse(place and any(
                        shared(place, shrunk(box, 3 * unit))
                        for box in boxes.values()))
                    if area is whole or not (
                            around[0] < middle[0] < around[2]
                            and around[1] < middle[1] < around[3]):
                        continue
                    if len(area["edges"]) > 4:
                        continue        # 曲がった枠の中央は、外のこともある
                    seen += 1
                    inner = shrunk(around, space)
                    self.assertEqual(shared(area["rect"], inner),
                                     size(area["rect"]), (area["rect"], around))
        self.assertGreater(seen, 100)

    def test_one_tight_side_does_not_narrow_the_others(self):
        """上が詰まっていて段差が無くなっても、ほかの辺の余白は残ること。"""
        shape = corners_of([(200, 200, 300, 400), (300, 230, 400, 400)])
        frame, = lay_frames([shape], [(200, 100, 300, 190)], (0, 0, 900, 900), 64)
        self.assertEqual(frame.edges, (
            (136, 192, 8, 0), (464, 192, 64, 0), (464, 464, 64, 0),
            (136, 464, 64, 0)))

    def test_name_avoids_icons_crossed_by_the_edge(self):
        """手で置いたアイコンの途中を縁が通る辺には、名前を書かないこと。"""
        def slid(icon, down):
            left, top, right, bottom = icon["rect"]
            return {**icon, "name": f"{icon['name']}-{down}", "y": icon["y"] + down,
                    "rect": (left, top + down, right, bottom + down)}

        mine = desk([(0, 1), (3, 3)])
        above, below = desk([(1, 0), (2, 4)])
        above, below = slid(above, 48), slid(below, -53)
        registered = [{"name": "仕事", "items": ["n0", "n1"]}]
        for others, place in (((), (0, 80, 337, 104)),
                              ((above,), (0, 370, 337, 394)),
                              ((below,), (0, 80, 337, 104)),
                              ((above, below), None)):
            whole, = (area for area in areas_from_positions(
                [*mine, *others], [screen()], rule={"together": True},
                registered=registered) if area.get("registered"))
            with self.subTest(others=len(others)):
                self.assertEqual(whole["name_place"], place)

    def test_frame_inside_another_stays_clear_of_its_border(self):
        shapes = [box_corners((200, 200, 500, 500)),
                  box_corners((200, 200, 278, 270)),
                  box_corners((380, 380, 458, 450))]
        outer, corner, middle = lay_frames(
            shapes, (), (0, 0, 1000, 1000), 24, widths=[3, 3, 3])
        self.assertEqual(outer.rect, (176, 176, 524, 524))
        self.assertEqual(corner.rect, (200, 200, 302, 294))
        self.assertEqual(middle.rect, (356, 356, 482, 474))
        # 外の枠が画面の端まで寄っていれば、中の枠はその内側に収める。
        outer, corner, _middle = lay_frames(
            shapes, (), (200, 200, 1000, 1000), 24)
        self.assertEqual(outer.rect, (200, 200, 524, 524))
        self.assertEqual(corner.rect, (204, 204, 302, 294))

    def test_outlines_in_motion_never_touch(self):
        """動く輪郭が、隣の枠にも、ほかのアイコンにも重ならないこと。"""
        from PIL import Image, ImageChops, ImageDraw

        view = (900, 700)
        for number, (_seed, _rule, icons, made) in enumerate(self.layouts(12, 1.0)):
            mode = MODES[number % 2]
            sim = EffectSim(mode, number)
            sim.update([AreaPanel(
                name=area["name"], rect=area["rect"], bounds=(0, 0, 1024, 768),
                color=(1, 2, 3), items=("x",), edges=area["edges"])
                for area in made])
            for _look in range(5):
                for _step in range(7):
                    sim.step(0.05)
                taken = Image.new("1", view)
                for area, body in zip(made, sim.bodies):
                    mask = Image.new("1", view)
                    ImageDraw.Draw(mask).polygon(
                        [tuple(point) for point in sim.outline(body)], fill=1)
                    self.assertIsNone(
                        ImageChops.logical_and(taken, mask).getbbox())
                    for icon in icons:
                        if icon["name"] not in area["items"]:
                            self.assertIsNone(
                                mask.crop(shrunk(icon["rect"], 3)).getbbox())
                    taken = ImageChops.logical_or(taken, mask)


class CurveTest(unittest.TestCase):
    def test_points_spread_out_step_by_step(self):
        for length in (0.5, 7, 40, 333, 5000):
            for fine, coarse in ((2, 5), (3, math.inf), (1, 60)):
                places = [0, *spaced(length, fine, coarse), length]
                gaps = [b - a for a, b in zip(places, places[1:])]
                with self.subTest(length=length, fine=fine, coarse=coarse):
                    self.assertGreater(min(gaps), 0)
                    self.assertLessEqual(max(gaps), coarse + 1e-9)
                    self.assertLessEqual(gaps[0], fine + 1e-9)
                    for a, b in zip(gaps, gaps[1:]):
                        self.assertLessEqual(max(a, b) / min(a, b), 5)

    def test_rounded_line_stays_inside_the_frame(self):
        bent = [(0, 0, 9, 9), (60, 0, 9, 9), (60, 100, 9, 9), (400, 100, 9, 9),
                (400, 240, 9, 9), (0, 240, 9, 9)]
        for inset in (0, 2.5):
            points = rounded(bent, 18, inset)
            for x, y in points:
                self.assertTrue(inset <= x <= 400 - inset
                                and inset <= y <= 240 - inset)
            self.assertLess(min(math.dist(point, (60, 100)) for point in points), 9)
            self.assertGreater(min(math.dist(point, (0, 0)) for point in points), 6)

    def test_square_corners_are_kept(self):
        bent = [(0, 0, 9, 9), (60, 0, 9, 9), (60, 100, 9, 9), (400, 100, 9, 9),
                (400, 240, 9, 9), (0, 240, 9, 9)]
        self.assertEqual(rounded(bent, 0), [edge[:2] for edge in bent])
        self.assertEqual(rounded(bent, 0, 2), [
            (2, 2), (58, 2), (58, 102), (398, 102), (398, 238), (2, 238)])


class RenamedTest(unittest.TestCase):
    """拡張子の表示を切り替えて名前が変わっても、同じアイコンとみなすこと。"""

    def test_same_icon(self):
        self.assertTrue(same_icon("見積もり.xlsx", "見積もり"))
        self.assertTrue(same_icon("Memo", "memo.TXT"))
        for one, other in (("v1", "v1.2"), ("a.txt", "a.pdf"), ("a", "b"),
                           ("報告.第2版", "報告")):
            self.assertFalse(same_icon(one, other), (one, other))

    def test_exact_name_comes_first(self):
        groups = normalize_groups([{"name": "A", "items": ["memo", "表.xlsx"]},
                                   {"name": "B", "items": ["memo.txt"]}])
        self.assertEqual(find_groups(["memo", "memo.txt", "表"], groups), [0, 1, 0])
        self.assertEqual(find_groups(["memo.md"], groups[:1]), [0])
        self.assertEqual(find_groups(["memo", "memo.md"], groups[:1]), [0, None])
        # 拡張子が違う物は、登録した物が無くなっても、代わりにしない。
        self.assertEqual(find_groups(["表.pdf", "表.png"], groups), [None, None])


if __name__ == "__main__":
    unittest.main()
