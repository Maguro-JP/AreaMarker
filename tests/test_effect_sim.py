"""泡・ゼリーの揺れの計算（effect_sim）の試験。"""
import dataclasses
import math
import unittest

from areamarker.bubbles import _icon_shape
from areamarker.d2d import smooth_segments
from areamarker.effect_sim import (
    CORNER_ROOM, INWARD, MAX_STEP, MODES, AreaPanel, EffectSim,
)

SCREEN = (0, 0, 1920, 1080)
RECTS = {
    "アイコン 1 つ": (400, 300, 520, 430),
    "縦 1 列": (400, 100, 520, 900),
    "横長": (200, 300, 1500, 460),
    "広い": (200, 100, 1500, 900),
}


def panel(name="A", rect=(400, 300, 700, 520), **changes):
    return AreaPanel(**{"name": name, "rect": rect, "bounds": SCREEN,
                        "color": (66, 135, 245), "items": ("x",), **changes})


def running(mode, *panels, seed=1, seconds=0.0):
    sim = EffectSim(mode, seed)
    sim.update(panels or [panel()])
    run(sim, seconds)
    return sim


def run(sim, seconds, dt=0.05):
    for _ in range(round(seconds / dt)):
        sim.step(dt)


def inside(point, outline):
    """点が、閉じた折れ線の内側にあるか。"""
    x, y = point
    odd = False
    for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            odd = not odd
    return odd


def drawn(points):
    """点の並びから実際に描かれる曲線を、細かい折れ線にして返す。"""
    made, (x0, y0) = [], points[0]
    for s in smooth_segments(points):
        for t in (0.25, 0.5, 0.75, 1.0):
            a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
            made.append((a * x0 + b * s.p1.x + c * s.p2.x + d * s.p3.x,
                         a * y0 + b * s.p1.y + c * s.p2.y + d * s.p3.y))
        x0, y0 = s.p3.x, s.p3.y
    return made


def shrunk_edge(rect, depth):
    """rect を depth だけ縮めた矩形の、四隅と辺の上の点。"""
    x0, y0, x1, y1 = rect[0] + depth, rect[1] + depth, rect[2] - depth, rect[3] - depth
    for step in range(11):
        x, y = x0 + (x1 - x0) * step / 10, y0 + (y1 - y0) * step / 10
        yield from ((x, y0), (x, y1), (x0, y), (x1, y))


def distance(first, second):
    """2 つの輪郭で、同じ番号の点が一番離れている距離。"""
    return max(math.dist(a, b) for a, b in zip(first, second))


class OutlineTest(unittest.TestCase):
    def test_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            EffectSim("smoke")

    def test_outline_always_wraps_the_area(self):
        """押された直後から収まったあとまで、中の物を外へ出さない。"""
        for mode in MODES:
            for scale in (1.0, 2.0):
                for name, rect in RECTS.items():
                    sim = running(mode, panel(rect=rect, scale=scale))
                    body = sim.bodies[0]
                    for frame in range(160):
                        sim.step(0.05)
                        outline = drawn(sim.outline(body))
                        with self.subTest(mode=mode, scale=scale, area=name,
                                          frame=frame):
                            for point in shrunk_edge(rect, CORNER_ROOM):
                                self.assertTrue(inside(point, outline), point)

    def test_sides_stay_within_a_few_pixels_inside_and_a_bounded_way_outside(self):
        for mode in MODES:
            for rect in RECTS.values():
                sim = running(mode, panel(rect=rect))
                shape = sim.bodies[0].shape
                for _ in range(200):
                    sim.step(0.05)
                    for push, sample in zip(
                            sim.bend(sim.bodies[0], shape.outline), shape.outline):
                        self.assertGreaterEqual(push, -INWARD - 1e-9)
                        self.assertLessEqual(push, sample[4] + shape.outward + 1e-9)
                        self.assertLessEqual(push, 33)

    def test_corners_are_round_and_the_line_has_no_kinks(self):
        for mode in MODES:
            for rect in RECTS.values():
                sim = running(mode, panel(rect=rect), seconds=1)
                outline = drawn(sim.outline(sim.bodies[0]))
                self.assertFalse(inside((rect[0] + 3, rect[1] + 3), outline))
                turns = []
                for a, b, c in zip(outline, outline[1:] + outline[:1],
                                   outline[2:] + outline[:2]):
                    turn = math.atan2(c[1] - b[1], c[0] - b[0]) \
                        - math.atan2(b[1] - a[1], b[0] - a[0])
                    turns.append((turn + math.pi) % (2 * math.pi) - math.pi)
                self.assertAlmostEqual(sum(turns), 2 * math.pi, places=6)
                self.assertLess(max(map(abs, turns)), math.radians(20))

    def test_bent_frames_keep_the_same_promises(self):
        """段のある枠でも、アイコンを囲み、滑らかで、決めた幅より外へ出ない。"""
        steps = ((100, 100, 24, 33), (202, 100, 24, 33), (202, 198, 11, 2),
                 (420, 198, 24, 33), (420, 420, 24, 33), (100, 420, 24, 14))
        slit = ((100, 100, 24, 33), (226, 100, 24, 15), (226, 300, 24, 15),
                (256, 300, 24, 15), (256, 100, 24, 15), (382, 100, 24, 33),
                (382, 420, 24, 33), (100, 420, 24, 33))
        for mode in MODES:
            for edges in (steps, slit):
                bent = panel(rect=(100, 100, edges[-3][0], 420), edges=edges)
                sim = running(mode, bent)
                body = sim.bodies[0]
                for frame in range(120):
                    sim.step(0.05)
                    outline = drawn(sim.outline(body))
                    with self.subTest(mode=mode, frame=frame, edges=len(edges)):
                        turns = []
                        for a, b, c in zip(outline, outline[1:] + outline[:1],
                                           outline[2:] + outline[:2]):
                            turn = math.atan2(c[1] - b[1], c[0] - b[0]) \
                                - math.atan2(b[1] - a[1], b[0] - a[0])
                            turns.append(
                                (turn + math.pi) % (2 * math.pi) - math.pi)
                        self.assertAlmostEqual(sum(turns), 2 * math.pi, places=6)
                        self.assertLess(max(map(abs, turns)), math.radians(30))
                        for x, y in outline:
                            self.assertTrue(70 <= x and 66 <= y <= 454)
                            if edges is steps and 240 < x < 390:
                                self.assertGreater(y, 195)
                            if edges is slit and 238 < x < 244:
                                self.assertGreater(y, 285)

    def test_outline_stays_on_its_monitor(self):
        for mode in MODES:
            sim = running(mode, panel(rect=(0, 0, 150, 1080)))
            for _ in range(60):
                sim.step(0.05)
                for x, y in sim.outline(sim.bodies[0], 2):
                    self.assertGreaterEqual(min(x, y), 2)
                    self.assertLessEqual(y, 1078)

    def test_icons_at_the_edge_of_the_screen_stay_inside(self):
        """画面の角に置いたアイコンでも、角の丸みで外へ出るのは数画素まで。

        泡の丸みは、絵の左右や名前の端の、何も無い隅を通ってよい。
        """
        def missing(mode, x, y):
            sim = running(mode, panel(
                rect=(max(0, x - 24), max(0, y - 24), x + 100, y + 124)))
            box = x, y, x + 76, y + 100
            held = _icon_shape(box, 1) if mode == "bubble" else shrunk_edge(box, 0)
            worst = 0
            for _ in range(60):
                sim.step(0.05)
                outline = drawn(sim.outline(sim.bodies[0]))
                worst = max([worst] + [
                    min(math.dist(point, edge) for edge in outline)
                    for point in held
                    if not inside(point, outline)])
            return worst
        for mode in MODES:
            for (x, y), most in (((21, 2), 1), ((13, 2), 2.5), ((0, 0), 5.5)):
                with self.subTest(mode=mode, icon=(x, y)):
                    self.assertLess(missing(mode, x, y), most)

    def test_pressed_corners_of_a_bubble_are_rounder_than_jelly(self):
        """余白の無い角でも、泡は四角く見えない。"""
        def chipped(mode):
            shape = running(mode, panel(rect=(300, 300, 452, 496), edges=tuple(
                (x, y, 2, 2) for x, y in ((300, 300), (452, 300), (452, 496),
                                          (300, 496))))).bodies[0].shape
            return min(math.dist((x, y), corner) for x, y, *_rest in shape.outline
                       for corner in ((300, 300), (452, 300), (452, 496), (300, 496)))
        self.assertGreater(chipped("bubble"), 1.3 * chipped("jelly"))

    def test_corner_pressed_to_the_edge_of_the_screen_stays_round(self):
        for mode in MODES:
            for rect in ((300, 0, 420, 200), (300, 4, 420, 200), (0, 0, 121, 1000)):
                sim = running(mode, panel(rect=rect))
                # 縁の影は、輪郭より内側へ寄せた線で描く。
                for frame in range(80):
                    sim.step(0.05)
                    outline = drawn(sim.outline(
                        sim.bodies[0], 10 if frame % 2 else 1.5))
                    for a, b, c in zip(outline, outline[1:] + outline[:1],
                                       outline[2:] + outline[:2]):
                        turn = math.atan2(c[1] - b[1], c[0] - b[0]) \
                            - math.atan2(b[1] - a[1], b[0] - a[0])
                        turn = (turn + math.pi) % (2 * math.pi) - math.pi
                        self.assertLess(abs(turn), math.radians(40))

    def test_thin_areas_do_not_need_many_points(self):
        for rect in ((400, 0, 401, 1000), (0, 500, 1900, 502), (400, 0, 520, 1080)):
            for mode in MODES:
                shape = running(mode, panel(rect=rect)).bodies[0].shape
                self.assertLess(len(shape.outline), 300)

    def test_light_keeps_clear_of_the_name(self):
        """光の筋・点・照り返しは、上下どちらの余白の名前にも掛からない。"""
        for mode in MODES:
            for width in (80, 123, 212, 400):
                for top in (6, 108):
                    title = (418, 300 + top, 400 + width - 18, 316 + top)
                    sim = running(mode, panel(
                        rect=(400, 300, 400 + width, 434), title=title))
                    body = sim.bodies[0]
                    for name, depth, near in (("shine", 15.5, 0), ("glow", 13.5, 0),
                                              ("spot", 24.5, 6)):
                        samples = getattr(body.shape, name)
                        for _ in range(20):
                            sim.step(0.1)
                            for x, y in sim.points(
                                    body, samples, sim.bend(body, samples), depth):
                                with self.subTest(mode=mode, width=width, light=name):
                                    self.assertFalse(
                                        title[0] - near < x < title[2] + near
                                        and title[1] - near < y < title[3] + near)

    def test_tiny_area_is_not_a_problem(self):
        for mode in MODES:
            sim = running(mode, panel(rect=(10, 10, 11, 12)), seconds=1)
            for x, y in sim.outline(sim.bodies[0]):
                self.assertTrue(math.isfinite(x) and math.isfinite(y))


class MotionTest(unittest.TestCase):
    def test_never_stands_still(self):
        """作ってから長く経っても、0.5 秒ごとに輪郭が目に見えて動く。"""
        for mode, least in (("bubble", 0.4), ("jelly", 1.5)):
            for scale in (1.0, 2.0):
                rect = tuple(value * scale for value in (400, 300, 700, 520))
                sim = running(mode, panel(rect=rect, scale=scale), seconds=60)
                body = sim.bodies[0]
                for _ in range(40):
                    before = sim.outline(body)
                    run(sim, 0.5)
                    with self.subTest(mode=mode, scale=scale):
                        self.assertGreater(
                            distance(before, sim.outline(body)), least * scale)

    def test_result_does_not_depend_on_the_frame_rate(self):
        for mode in MODES:
            slow, fast, uneven = (running(mode) for _ in range(3))
            run(slow, 3, 0.1)
            run(fast, 3, 1 / 240)
            for _ in range(60):
                uneven.step(0.01)
                uneven.step(0.04)
            outline = slow.outline(slow.bodies[0])
            for other in (fast, uneven):
                with self.subTest(mode=mode):
                    self.assertLess(
                        distance(outline, other.outline(other.bodies[0])), 1e-6)

    def test_areas_move_differently(self):
        for mode in MODES:
            sim = running(mode, panel("A"), panel("B"), seconds=2)
            self.assertGreater(distance(*map(sim.outline, sim.bodies)), 0.5)

    def test_late_frames_are_not_caught_up_and_bad_times_do_nothing(self):
        sim = running("jelly")
        sim.step(5)
        self.assertAlmostEqual(sim.time, MAX_STEP)
        for dt in (0, -1, float("nan"), float("inf"), None, "1"):
            sim.step(dt)
        self.assertAlmostEqual(sim.time, MAX_STEP)

    def test_seed_repeats_the_motion(self):
        for mode in MODES:
            same, again, other = (
                sim.outline(sim.bodies[0])
                for sim in (running(mode, seed=seed, seconds=1) for seed in (1, 1, 2)))
            self.assertEqual(same, again)
            self.assertNotEqual(same, other)


class ChangeTest(unittest.TestCase):
    """エリアの差し替えと、ゼリーの「ぷるん」。"""

    @staticmethod
    def swing(sim, name="A"):
        """ばねの揺れの大きさ（画素）。いつもの揺れは含まない。"""
        body = next(b for b in sim.bodies if b.panel.name == name)
        return math.hypot(*body.modes)

    def largest(self, sim, name="A", seconds=0.5):
        biggest = 0
        for _ in range(round(seconds * 60)):
            sim.step(1 / 60)
            biggest = max(biggest, self.swing(sim, name))
        return biggest

    def test_new_jelly_swings_then_settles_to_the_idle_wobble(self):
        sim = running("jelly")
        first = self.largest(sim)
        self.assertGreater(first, 8)
        run(sim, 3)
        later = self.largest(sim)
        self.assertLess(later, first / 5)
        run(sim, 60)
        self.assertLess(self.swing(sim), 0.01)
        # 収まっても、いつもの揺れは残る。
        self.assertGreater(math.hypot(*sim.waves(sim.bodies[0])[1]), 0.5)

    def test_moved_resized_or_refilled_jelly_swings_again(self):
        changes = {
            "動いた": {"rect": (460, 300, 760, 520)},
            "大きさ": {"rect": (400, 300, 760, 520)},
            "中身": {"items": ("x", "y")},
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                sim = running("jelly", panel(), panel("B"), seconds=60)
                others = sim.bodies[1]
                sim.update([panel(**change), panel("B")])
                self.assertGreater(self.largest(sim), 8)
                self.assertIs(sim.bodies[1], others)
                self.assertLess(self.swing(sim, "B"), 0.01)

    def test_moved_jelly_overshoots_in_the_direction_of_the_move(self):
        sim = running("jelly", seconds=60)
        sim.update([panel(rect=(500, 300, 800, 520))])
        run(sim, 0.1)
        self.assertGreater(sim.bodies[0].modes[1], 0)     # 右側が外へ
        self.assertAlmostEqual(sim.bodies[0].modes[0], 0, places=3)

    def test_unchanged_areas_keep_their_motion(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                sim = running(mode, panel("A"), panel("B"), seconds=0.3)
                alone = running(mode, panel("A"), panel("B"), seconds=0.3)
                first, second = sim.bodies
                before = [sim.outline(body) for body in (first, second)]
                sim.update([panel("C"), panel("B"), panel("A")])
                self.assertEqual(sim.bodies[1:], [second, first])
                self.assertEqual([sim.outline(b) for b in (first, second)], before)
                run(sim, 1)
                run(alone, 1)
                self.assertEqual(sim.outline(first), alone.outline(alone.bodies[0]))
                sim.update([panel("B")])
                self.assertEqual(sim.bodies, [second])

    def test_new_colour_does_not_shake_the_area(self):
        sim = running("jelly", seconds=60)
        body, before = sim.bodies[0], sim.outline(sim.bodies[0])
        sim.update([panel(color=(1, 2, 3))])
        self.assertIs(sim.bodies[0], body)
        self.assertEqual(body.panel.color, (1, 2, 3))
        self.assertEqual(body.speeds, running("jelly", seconds=60).bodies[0].speeds)
        self.assertEqual(sim.outline(body), before)

    def test_areas_with_the_same_name_are_told_apart(self):
        one, two = panel(rect=(0, 0, 200, 200)), panel(rect=(300, 0, 500, 200))
        sim = running("jelly", one, two, seconds=60)
        bodies = list(sim.bodies)
        sim.update([one, two])
        self.assertEqual(sim.bodies, bodies)
        self.assertLess(self.largest(sim), 0.01)

    def test_same_name_areas_are_not_mixed_up_when_one_comes_or_goes(self):
        def spot(x, y, *items):
            return panel(rect=(x, y, x + 124, y + 148), items=items)
        low, high, new = spot(576, 476, "a"), spot(1176, 676, "b"), spot(876, 76, "c")
        for mode in MODES:
            with self.subTest(mode=mode):
                sim = running(mode, low, high, seconds=60)
                first, second = sim.bodies
                before = [sim.outline(b) for b in (first, second)]
                sim.update([new, low, high])
                self.assertEqual(sim.bodies[1:], [first, second])
                self.assertEqual([sim.outline(b) for b in (first, second)], before)
                run(sim, 60)
                sim.update([low, high])
                self.assertEqual(sim.bodies, [first, second])
                sim.update([high])
                self.assertEqual(sim.bodies, [second])
                self.assertLess(math.hypot(*second.speeds), 0.1)

    def test_changed_area_is_followed_by_its_contents_then_by_its_place(self):
        one = panel(rect=(0, 0, 200, 200), items=("a", "b"))
        two = panel(rect=(600, 0, 800, 200), items=("c", "d"))
        sim = running("jelly", one, two, seconds=60)
        first, second = sim.bodies
        # 中身をほぼ保って入れ替わった。
        sim.update([panel(rect=(0, 0, 210, 200), items=("c", "d", "e")),
                    panel(rect=(600, 0, 810, 200), items=("a",))])
        self.assertEqual(sim.bodies, [second, first])
        # 同じ物が無ければ、近い方の続きにする。
        sim.update([panel(rect=(590, 0, 800, 200), items=("x",)),
                    panel(rect=(10, 0, 210, 200), items=("y",))])
        self.assertEqual(sim.bodies, [first, second])

    def test_shifted_origin_is_not_a_move(self):
        sim = running("jelly", panel(rect=(1 / 3, 10, 200, 200)), seconds=60)
        body, before = sim.bodies[0], sim.outline(sim.bodies[0])
        sim.shift(1920, -50)
        for (x, y), (old_x, old_y) in zip(sim.outline(body), before):
            self.assertAlmostEqual(x, old_x + 1920)
            self.assertAlmostEqual(y, old_y - 50)
        sim.update([panel(rect=(1920.33, -40, 2120, 150))])
        self.assertIs(sim.bodies[0], body)
        self.assertLess(self.largest(sim), 0.01)

    def test_bubble_is_not_shaken(self):
        sim = running("bubble", seconds=1)
        sim.update([dataclasses.replace(panel(), items=("x", "y"))])
        self.assertEqual(self.largest(sim), 0)


if __name__ == "__main__":
    unittest.main()
