"""丸い泡 1 つの縁と、その動き（bubble_sim）の試験。"""
import math
import random
import unittest

from areamarker.bubble_sim import BubbleShape, Foam
from areamarker.bubble_walls import Bubble, Wall
from areamarker.bubbles import Members, lay_bubbles
from areamarker.effect_sim import AreaPanel, EffectSim

SCREEN = (0, 0, 1920, 1080)


def shape_of(radius=60.0, *walls, at=(500, 400), **options):
    return BubbleShape(Bubble(*at, radius, walls, 6.0), SCREEN, **options)


def press(far, turn=0.0, half=None, shared=True):
    """中心から far の所の膜。turn は向き（度）、half は平らな所の半分の長さ。

    分け合う膜の向こうには、同じ大きさの泡がある。
    """
    angle = math.radians(turn)
    half = math.inf if half is None else half
    return Wall(math.cos(angle), math.sin(angle), far, shared, -half, half, 5.0, 0.3, 2 * far)


def area(points):
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1]
                     for a, b in zip(points, points[1:] + points[:1]))


def panel(*bubbles, name="A", **changes):
    return AreaPanel(**{
        "name": name, "rect": (440, 340, 560, 460), "bounds": SCREEN,
        "color": (66, 135, 245), "items": ("x",), "bubbles": bubbles, **changes})


class OutlineTest(unittest.TestCase):
    def test_alone_it_is_a_full_circle(self):
        shape = shape_of(60)
        self.assertGreaterEqual(len(shape.samples), 16)
        for x, y, nx, ny, rim, *_rest in shape.samples:
            self.assertAlmostEqual(math.dist((x, y), (500, 400)), 60)
            self.assertAlmostEqual((x - 500) * nx + (y - 400) * ny, 60)
            self.assertEqual(rim, 1)

    def test_flat_wall_returns_to_the_circle_smoothly(self):
        """膜を分け合わない物の手前では、角を作らずに円へ戻る。"""
        for walls in (((40,),), ((40, 0, 10),), ((40,), (35, 90)),
                      ((30,), (30, 120), (30, 240))):
            walls = [press(*wall, shared=False) for wall in walls]
            with self.subTest(walls=walls):
                shape = shape_of(60, *walls)
                samples = shape.samples
                flat = [s for s in samples if s[4] < 1]
                self.assertTrue(flat)
                for one, two in zip(samples, samples[1:] + samples[:1]):
                    size = math.dist(one[:2], two[:2])
                    turn = math.acos(max(-1.0, min(
                        1.0, one[2] * two[2] + one[3] * two[3])))
                    # 角の丸みより急には曲がらない。
                    self.assertLessEqual(turn * shape.corner, size * 1.1 + 0.01)

    def test_shared_wall_meets_the_circle_at_a_corner(self):
        """3 枚の膜は、丸まらずに 1 つの点で出会う。"""
        half = math.sqrt(60 ** 2 - 30 ** 2)
        samples = shape_of(60, press(30)).samples
        for end in (-half, half):
            self.assertLess(min(math.dist(sample[:2], (530, 400 + end))
                                for sample in samples), 0.01)
        # 円の中心どうしの間が半径と同じなら、どの 2 枚の間も 120 度になる。
        turns = [math.atan2(a[2] * b[3] - a[3] * b[2], a[2] * b[2] + a[3] * b[3])
                 for a, b in zip(samples, samples[2:] + samples[:2])]
        self.assertAlmostEqual(math.degrees(max(turns)), 60, delta=8)

    def test_two_halves_of_a_shared_wall_make_one_rim(self):
        """両側の泡が半分ずつ描いて、外の膜と同じ太さの 1 本になる。"""
        shape = shape_of(60, press(30))
        inner = shape.points(shape.samples, (0, 0, 0, 0), 0.0, 4.0)
        self.assertAlmostEqual(max(x for x, _y in inner), 528, places=3)
        self.assertAlmostEqual(min(x for x, _y in inner), 444, delta=1)
        for x, y in inner:
            self.assertLess(math.dist((x, y), (500, 400)), 56.01)

    def test_outline_does_not_depend_on_the_order_of_walls(self):
        walls = [press(40), press(35, 90), press(45, 200)]
        one, other = shape_of(60, *walls), shape_of(60, *walls[::-1])
        self.assertAlmostEqual(area([s[:2] for s in one.samples]),
                               area([s[:2] for s in other.samples]), delta=5)


class WobbleTest(unittest.TestCase):
    def test_wobble_is_small_and_keeps_the_size(self):
        for radius in (30, 60, 250):
            shape = shape_of(radius)
            usual = area(shape.points(shape.samples, (0, 0, 0, 0)))
            most = 0.0
            for step in range(200):
                points = shape.points(shape.samples, shape.waves(step * 0.13))
                self.assertAlmostEqual(area(points) / usual, 1, delta=0.01)
                most = max(most, *(
                    abs(math.dist(point, (500, 400)) - radius) for point in points))
            self.assertLessEqual(most, 1.4 * shape.swing)
            self.assertGreater(most, 0.3 * shape.swing)
            self.assertLessEqual(shape.swing, 4.8)

    def test_pressed_walls_stay_where_they_are(self):
        shape = shape_of(60, press(40, shared=False))
        still = [index for index, sample in enumerate(shape.samples) if sample[4] < 0.61]
        self.assertTrue(still)
        for step in range(40):
            points = shape.points(shape.samples, shape.waves(step * 0.3))
            for index in still:
                self.assertLess(math.dist(points[index], shape.samples[index][:2]), 0.6)

    def test_both_sides_of_a_shared_wall_move_together(self):
        box = [(300, 200 + 98 * row, 376, 285 + 98 * row) for row in range(3)]
        (cluster,) = lay_bubbles([Members(tuple(box), (76, 98))], (), 24, SCREEN, each=True)
        foam = Foam(panel(*cluster.bubbles))
        self.assertEqual(len(foam.shapes), 3)
        upper, lower = foam.shapes[:2]
        edge = upper.y + upper.flats[0][0].far
        seen = []
        for step in range(40):
            one, other = (shape.points(shape.samples, shape.waves(step * 0.3))
                          for shape in (upper, lower))
            middle = [min((point for point in line if abs(point[1] - edge) < 5),
                          key=lambda point: abs(point[0] - upper.x))[1]
                      for line in (one, other)]
            self.assertAlmostEqual(*middle, delta=0.1)
            seen.append(middle[0] - edge)
        self.assertLess(min(seen), -0.5)
        self.assertGreater(max(seen), 0.5)
        self.assertLess(max(map(abs, seen)), 4)

    def test_big_bubbles_are_slower(self):
        small, usual, big = (shape_of(radius).pace for radius in (40, 62, 250))
        self.assertGreater(small, usual)
        self.assertGreater(usual, 2 * big)

    def test_enclosed_bubble_does_not_move(self):
        """周りを全て泡に押されていれば、膜は釣り合って動かない。"""
        shape = shape_of(60, *(press(38, 90 * side) for side in range(4)))
        self.assertFalse(shape.moves)
        self.assertEqual(shape.waves(3.0), (0.0, 0.0, 0.0, 0.0))

    def test_icons_stay_inside_at_any_moment(self):
        box = 400, 300, 476, 385
        (cluster,) = lay_bubbles([Members((box,), (76, 98))], (), 24, SCREEN)
        shape = BubbleShape(cluster.bubbles[0], SCREEN)
        corners = (412, 300), (464, 300), (400, 376), (476, 376)
        for step in range(300):
            points = shape.points(shape.samples, shape.waves(step * 0.11))
            for corner in corners:
                nearest = min(points, key=lambda point: math.dist(point, corner))
                self.assertLess(math.dist(corner, (shape.x, shape.y)),
                                math.dist(nearest, (shape.x, shape.y)) + 0.5)


class GrowthTest(unittest.TestCase):
    def test_new_bubble_grows_from_nothing(self):
        shape = shape_of(60, press(40))
        shape.grow(10.0, ())
        self.assertIsNone(shape.now(10.0))
        sizes = [shape.size_at(10 + step / 60)[2] for step in range(70)]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(sizes[0], 0)
        self.assertEqual(sizes[-1], 60)
        self.assertIs(shape.now(11.2), shape)

    def test_growing_bubble_is_round_until_it_touches(self):
        shape = shape_of(60, press(40))
        shape.grow(0.0, ())
        seen = set()
        for step in range(70):
            now = shape.now(step / 60)
            if now is None:
                continue
            flat = any(sample[4] < 1 for sample in now.samples)
            seen.add(flat)
            self.assertEqual(flat, now.radius > 40)
        self.assertEqual(seen, {False, True})

    def test_changed_bubble_starts_from_the_old_one(self):
        old = shape_of(60)
        new = shape_of(100, at=(520, 400))
        new.grow(5.0, [shape_of(30, at=(900, 800)), old])
        self.assertEqual(new.size_at(5.0), (500, 400, 60))
        x, _y, radius = new.size_at(5.1)
        self.assertTrue(500 < x < 520 and 60 < radius < 100)
        self.assertEqual(new.size_at(6.0), (520, 400, 100))

    def test_sim_grows_new_areas_and_keeps_the_others(self):
        sim = EffectSim("bubble", 1)
        first = panel(Bubble(500, 400, 60, (), 6.0))
        sim.update([first])
        kept, = sim.bodies[0].shape.shapes
        for _ in range(30):
            sim.step(0.05)
        self.assertIs(kept.now(sim.time), kept)
        second = panel(Bubble(900, 400, 60, (), 6.0), name="B",
                       rect=(840, 340, 960, 460))
        sim.update([first, second])
        self.assertIs(sim.bodies[0].shape.shapes[0], kept)
        new, = sim.bodies[1].shape.shapes
        self.assertIsNone(new.now(sim.time))
        for _ in range(30):
            sim.step(0.05)
        self.assertIs(new.now(sim.time), new)

    def test_jelly_keeps_the_frame(self):
        """ゼリーは形を保つ物なので、丸い泡にはしない。"""
        sim = EffectSim("jelly", 1)
        sim.update([panel(Bubble(500, 400, 60, (), 6.0))])
        self.assertNotIsInstance(sim.bodies[0].shape, Foam)


class LightTest(unittest.TestCase):
    def lights(self, shape):
        return shape.shine, shape.glow, shape.spot

    def test_lights_sit_on_the_outline(self):
        rng = random.Random(4)
        found = 0
        for _ in range(60):
            walls = [press(rng.uniform(25, 55), rng.uniform(0, 360),
                           rng.choice((None, 15))) for _ in range(rng.randint(0, 3))]
            shape = shape_of(60, *walls)
            line = [sample[:2] for sample in shape.samples]
            for light in self.lights(shape):
                for x, y, *_rest in light:
                    found += 1
                    near = min(
                        abs((bx - ax) * (ay - y) - (ax - x) * (by - ay))
                        / max(1e-9, math.dist((ax, ay), (bx, by)))
                        for (ax, ay), (bx, by) in zip(line, line[1:] + line[:1])
                        if min(math.dist((x, y), (ax, ay)),
                               math.dist((x, y), (bx, by))) < 26)
                    self.assertLess(near, 2.5)
        self.assertGreater(found, 600)

    def test_lights_come_from_the_upper_left(self):
        shape = shape_of(60)
        x, y = (sum(values) / len(shape.shine) for values in zip(
            *(point[:2] for point in shape.shine)))
        self.assertTrue(x < 480 and y < 380)
        x, y = (sum(values) / len(shape.glow) for values in zip(
            *(point[:2] for point in shape.glow)))
        self.assertTrue(x > 520 and y > 420)

    def test_lights_avoid_the_name_and_the_edge_of_the_screen(self):
        title = (455, 340, 545, 362)
        shape = shape_of(60, title=title)
        self.assertTrue(shape.shine)
        for light in self.lights(shape):
            for x, y, *_rest in light:
                self.assertFalse(title[0] < x < title[2] and title[1] < y < title[3])
        corner = shape_of(60, at=(20, 20))
        for light in self.lights(corner):
            for x, y, *_rest in light:
                self.assertTrue(x >= 0 and y >= 0)

    def test_no_light_where_everything_is_flat(self):
        shape = shape_of(60, *(press(38, 90 * side) for side in range(4)))
        self.assertEqual(self.lights(shape), ((), (), ()))


class FoamTest(unittest.TestCase):
    def test_beyond_tells_whether_it_leaves_the_screen(self):
        self.assertFalse(Foam(panel(Bubble(500, 400, 60))).beyond)
        self.assertTrue(Foam(panel(Bubble(500, 400, 60), Bubble(30, 400, 60))).beyond)


if __name__ == "__main__":
    unittest.main()
