"""泡が割れる動き（burst）と、触れたときの動き（EffectSim.poke）の試験。"""
import math
import random
import unittest

from areamarker.bubbles import Bubble
from areamarker.burst import AWAY, LASTING, OPENING, Burst
from areamarker.effect_sim import AreaPanel, EffectSim

SCREEN = (0, 0, 1920, 1080)
CIRCLE = [(500 + 100 * math.cos(math.tau * n / 60),
           400 + 100 * math.sin(math.tau * n / 60)) for n in range(60)]


def panel(name="A", rect=(400, 300, 700, 520), **changes):
    return AreaPanel(**{"name": name, "rect": rect, "bounds": SCREEN,
                        "color": (66, 135, 245), "items": ("x",), **changes})


def running(mode, *panels, seconds=6.0, **options):
    sim = EffectSim(mode, 1, **options)
    sim.update(panels or [panel()])
    run(sim, seconds)
    return sim


def run(sim, seconds, dt=0.02):
    for _ in range(round(seconds / dt)):
        sim.step(dt)


def swing(sim, seconds=1.0):
    """ばねの波の、seconds 秒の間のいちばん大きい高さ。"""
    most = 0.0
    for _ in range(round(seconds / 0.02)):
        sim.step(0.02)
        most = max(most, *map(abs, sim.waves(sim.bodies[0])[1]))
    return most


class BurstTest(unittest.TestCase):
    def setUp(self):
        self.burst = Burst(CIRCLE, (530, 400), (1, 2, 3), SCREEN, 1.0, 10.0,
                           random.Random(1))

    def test_hole_opens_from_the_touched_point_to_the_edge(self):
        before = 0.0
        for part in (0.05, 0.4, 0.7):
            _edge, hole = self.burst.film(10 + OPENING * part)
            nearest = min(math.dist((530, 400), point) for point in hole)
            self.assertGreater(nearest, before)
            before = nearest
            for point, end in zip(hole, CIRCLE):
                self.assertLessEqual(math.dist((530, 400), point),
                                     math.dist((530, 400), end) + 1e-9)
        self.assertIsNone(self.burst.film(10 + OPENING))

    def test_rim_is_a_narrow_band(self):
        _edge, hole = self.burst.film(10.0, 3.0)
        for point, end in zip(hole, CIRCLE):
            self.assertAlmostEqual(math.dist(point, end), 3.0)

    def test_drops_fly_out_and_vanish(self):
        early, later = (self.burst.drops(10 + at) for at in (0.15, 0.3))
        self.assertGreater(len(early), 10)

        def spread(drops):
            return sum(math.dist((500, 400), drop[:2]) for drop in drops) / len(drops)

        self.assertGreater(spread(later), spread(early))
        self.assertGreater(spread(early), 100)
        self.assertEqual(self.burst.drops(10 + LASTING), [])
        self.assertTrue(self.burst.over(10.01 + LASTING))
        self.assertFalse(self.burst.over(10 + LASTING / 2))


class PokeBubbleTest(unittest.TestCase):
    def test_only_the_touched_bubble_pops_and_comes_back(self):
        sim = running("bubble", panel(bubbles=(
            Bubble(500, 400, 60, 6.0), Bubble(900, 400, 60, 6.0))))
        one, other = sim.bodies[0].shape.shapes
        self.assertTrue(sim.poke(510, 410))
        self.assertEqual(len(sim.bursts), 1)
        self.assertIsNone(one.now(sim.time))
        self.assertIs(other.now(sim.time), other)
        self.assertFalse(sim.poke(510, 410))        # もう割れている
        run(sim, AWAY + 0.2)
        self.assertEqual(sim.bursts, [])
        self.assertLess(one.now(sim.time).radius, 60)
        run(sim, 1.0)
        self.assertIs(one.now(sim.time), one)

    def test_bubble_in_the_shape_of_the_frame_pops_too(self):
        sim = running("bubble")
        body = sim.bodies[0]
        whole = sim.outline(body)
        self.assertTrue(sim.poke(550, 410))
        self.assertEqual(body.size, 0)
        self.assertFalse(sim.poke(550, 410))
        run(sim, AWAY + 0.1)
        part = sim.outline(body)
        self.assertLess(max(x for x, _y in part), max(x for x, _y in whole) - 5)
        run(sim, 1.0)
        self.assertEqual(body.size, 1)

    def test_nothing_happens_outside(self):
        for mode in ("bubble", "jelly"):
            sim = running(mode)
            self.assertFalse(sim.poke(100, 100))
            self.assertEqual(sim.bursts, [])

    def test_hidden_part_of_a_bubble_beyond_the_screen_is_not_touched(self):
        sim = running("bubble", panel(bubbles=(Bubble(20, 400, 60, 6.0),)))
        self.assertFalse(sim.poke(-10, 400))
        self.assertTrue(sim.poke(10, 400))


class PokeJellyTest(unittest.TestCase):
    def test_touched_jelly_shakes_and_settles(self):
        sim = running("jelly", panel("A"), panel("B", (900, 300, 1200, 520)))
        calm, neighbour = swing(sim), list(sim.bodies[1].speeds)
        self.assertTrue(sim.poke(420, 320))
        self.assertEqual(sim.bodies[1].speeds, neighbour)
        self.assertGreater(swing(sim), 2 * calm)
        run(sim, 8)
        self.assertLess(max(map(abs, sim.bodies[0].modes)), 1.0)

    def test_soft_jelly_shakes_longer_and_slower_than_firm_jelly(self):
        left, turns = [], []
        for firmness in (0, 50, 100):
            sim = running("jelly", firmness=firmness)
            sim.poke(420, 320)
            count, before = 0, 0.0
            for _ in range(100):
                sim.step(0.01)
                now = sim.bodies[0].modes[2]
                count += now * before < 0
                before = now
            turns.append(count)
            left.append(max(map(abs, sim.bodies[0].modes)))
        self.assertEqual(turns, sorted(set(turns)))
        self.assertEqual(left, sorted(left, reverse=True))
        self.assertGreater(left[0], 3 * left[2])

    def test_hard_shake_never_leaves_the_allowed_range(self):
        for firmness in (0, 50, 100):
            sim = running("jelly", firmness=firmness)
            body = sim.bodies[0]
            for _ in range(60):
                sim.poke(420, 320)
                sim.step(0.05)
                for push, sample in zip(sim.bend(body, body.shape.outline),
                                        body.shape.outline):
                    self.assertLessEqual(push, sample[4] + body.shape.outward)
                    self.assertGreaterEqual(push, -body.shape.inward - 1e-9)


if __name__ == "__main__":
    unittest.main()
