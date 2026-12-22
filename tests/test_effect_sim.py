"""The motion model of the bubble / jelly effects (pure Python)."""
import math
import unittest

from areamarker.effect_sim import MAX_STEP, MODES, PALETTE, EffectSim

SIZES = ((1920, 1080), (3840, 2160), (1366, 768), (1080, 1920), (5760, 1080), (320, 200))


def snapshot(sim):
    return [(b.x, b.y, b.radius, b.vx, b.vy, b.squash, tuple(b.modes)) for b in sim.bodies]


def closest_approach(sim):
    """Smallest free distance between the reach circles of two bodies."""
    worst = math.inf
    bodies = sim.bodies
    for i, a in enumerate(bodies):
        for b in bodies[i + 1:]:
            distance = math.hypot(a.x - b.x, a.y - b.y)
            worst = min(worst, distance - sim.reach(a) - sim.reach(b))
    return worst


class EffectSimSetupTest(unittest.TestCase):
    def test_rejects_unknown_mode_and_bad_size(self):
        with self.assertRaises(ValueError):
            EffectSim("smoke", (100, 100))
        for size in ((0, 100), (100, -1), (100.0, 100), (True, 100), (100,), "ab", None):
            with self.subTest(size=size), self.assertRaises(ValueError):
                EffectSim("bubble", size)

    def test_body_count_and_size_follow_the_surface(self):
        for mode in MODES:
            for size in SIZES:
                with self.subTest(mode=mode, size=size):
                    sim = EffectSim(mode, size, seed=3)
                    self.assertGreaterEqual(len(sim.bodies), 4)
                    self.assertLessEqual(len(sim.bodies), 22)
                    span = min(size)
                    for body in sim.bodies:
                        self.assertGreater(body.radius, 0.02 * span)
                        self.assertLess(body.radius, 0.1 * span)
                        self.assertIn(body.color, PALETTE)

    def test_same_seed_gives_same_motion(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                first, second = EffectSim(mode, (1280, 720), seed=5), EffectSim(mode, (1280, 720), seed=5)
                other = EffectSim(mode, (1280, 720), seed=6)
                for _ in range(240):
                    first.step(1 / 60)
                    second.step(1 / 60)
                    other.step(1 / 60)
                self.assertEqual(snapshot(first), snapshot(second))
                self.assertNotEqual(snapshot(first), snapshot(other))


    def test_every_start_is_different_without_a_seed(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.assertNotEqual(snapshot(EffectSim(mode, (1280, 720))),
                                    snapshot(EffectSim(mode, (1280, 720))))

    def test_bodies_start_spread_out(self):
        # Free room is used: neighbours keep a clear distance from the start.
        for mode, least in (("bubble", 0.05), ("jelly", 0.10)):
            for seed in range(20):
                with self.subTest(mode=mode, seed=seed):
                    sim = EffectSim(mode, (1920, 1080), seed=seed)
                    self.assertGreater(closest_approach(sim), least * sim.span)


class EffectSimMotionTest(unittest.TestCase):
    def test_bodies_move_every_frame(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                sim = EffectSim(mode, (1920, 1080), seed=1)
                before = [(b.x, b.y) for b in sim.bodies]
                sim.step(1 / 60)
                after = [(b.x, b.y) for b in sim.bodies]
                moved = [math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in zip(before, after)]
                self.assertTrue(all(distance > 0 for distance in moved))
                # A single frame is a small, continuous move (no teleporting).
                self.assertLess(max(moved), 0.01 * sim.span)

    def test_bodies_never_overlap_and_stay_on_the_surface(self):
        for mode in MODES:
            for size in SIZES:
                with self.subTest(mode=mode, size=size):
                    sim = EffectSim(mode, size, seed=2)
                    for _ in range(60 * 40):
                        sim.step(1 / 60)
                        self.assertGreaterEqual(closest_approach(sim), -1e-6)
                        for body in sim.bodies:
                            reach = sim.reach(body)
                            self.assertGreaterEqual(body.x, reach - 1e-6)
                            self.assertLessEqual(body.x, sim.width - reach + 1e-6)
                            if mode == "jelly":
                                self.assertGreaterEqual(body.y, reach - 1e-6)
                                self.assertLessEqual(body.y, sim.height - reach + 1e-6)

    def test_outline_stays_inside_its_reach_and_bounds(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                sim = EffectSim(mode, (1920, 1080), seed=4)
                for _ in range(60 * 30):
                    sim.step(1 / 60)
                    for body in sim.bodies:
                        left, top, right, bottom = sim.bounds(body)
                        points = sim.outline(body, 32)
                        self.assertEqual(len(points), 32)
                        for x, y in points:
                            self.assertLessEqual(math.hypot(x - body.x, y - body.y), sim.reach(body) + 1e-6)
                            self.assertTrue(left <= x <= right and top <= y <= bottom)

    def test_bounds_pad_grows_the_box(self):
        sim = EffectSim("jelly", (800, 600), seed=1)
        body = sim.bodies[0]
        left, top, right, bottom = sim.bounds(body)
        wide = sim.bounds(body, pad=5)
        self.assertEqual(wide, (left - 5, top - 5, right + 5, bottom + 5))


class EffectSimTimingTest(unittest.TestCase):
    def test_late_frame_is_not_caught_up(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                stalled, steady = EffectSim(mode, (1920, 1080), seed=9), EffectSim(mode, (1920, 1080), seed=9)
                stalled.step(30.0)          # the machine slept for 30 seconds
                steady.step(MAX_STEP)
                self.assertEqual(snapshot(stalled), snapshot(steady))
                self.assertAlmostEqual(stalled.time, MAX_STEP)

    def test_ignores_non_positive_and_broken_time(self):
        sim = EffectSim("bubble", (640, 480), seed=1)
        before = snapshot(sim)
        for dt in (0, -1, float("nan"), float("inf"), None, "0.1"):
            sim.step(dt)
        self.assertEqual(snapshot(sim), before)
        self.assertEqual(sim.time, 0.0)

    def test_motion_does_not_depend_much_on_frame_rate(self):
        # The same two seconds at 30 fps and at 120 fps end close together,
        # so a slow machine shows the same animation, only less smoothly.
        for mode in ("bubble",):
            slow, fast = EffectSim(mode, (1920, 1080), seed=11), EffectSim(mode, (1920, 1080), seed=11)
            for _ in range(60):
                slow.step(1 / 30)
            for _ in range(240):
                fast.step(1 / 120)
            for a, b in zip(slow.bodies, fast.bodies):
                self.assertLess(math.hypot(a.x - b.x, a.y - b.y), 0.02 * slow.span)


class BubbleTest(unittest.TestCase):
    def test_bubbles_rise_and_come_back_from_below_the_screen(self):
        sim = EffectSim("bubble", (1280, 720), seed=8)
        previous = [(b.x, b.y) for b in sim.bodies]
        returned = 0
        for _ in range(60 * 90):
            sim.step(1 / 60)
            for index, body in enumerate(sim.bodies):
                jump = math.hypot(body.x - previous[index][0], body.y - previous[index][1])
                if jump > 0.05 * sim.span:
                    returned += 1
                    # It re-enters from outside: nothing pops up on screen.
                    self.assertGreaterEqual(body.y - sim.reach(body), sim.height)
                else:
                    self.assertLess(body.vy, 0)   # always rising
                previous[index] = (body.x, body.y)
        self.assertGreater(returned, len(sim.bodies))

    def test_bubble_axes_breathe_within_the_limit(self):
        sim = EffectSim("bubble", (1280, 720), seed=8)
        seen = set()
        for _ in range(600):
            sim.step(1 / 60)
            for body in sim.bodies:
                rx, ry = sim.axes(body)
                self.assertLessEqual(max(rx, ry), sim.reach(body))
                seen.add(round(rx / body.radius, 2))
        self.assertGreater(len(seen), 4)


class JellyTest(unittest.TestCase):
    def test_wall_hit_makes_the_blob_wobble_then_settle(self):
        sim = EffectSim("jelly", (1280, 720), seed=8)
        body = sim.bodies[0]
        sim._dent(body, 1.0, 0.0, 0.05 * sim.span)
        sim._ring(body, 1 / 120)
        self.assertLess(body.modes[0], 0)        # pushed in on the side that was hit
        peak = 0.0
        for _ in range(60):
            sim._ring(body, 1 / 120)
            peak = max(peak, math.hypot(body.modes[0], body.modes[1]))
        self.assertGreater(peak, 0.03)
        self.assertLess(peak, 0.08)              # a normal hit stays below the hard limit
        for _ in range(120 * 8):
            sim._ring(body, 1 / 120)
        self.assertLess(math.hypot(body.modes[0], body.modes[1]), 0.002)

    def test_outline_always_changes_even_without_a_collision(self):
        sim = EffectSim("jelly", (1920, 1080), seed=8)
        body = sim.bodies[0]
        first = [math.hypot(x - body.x, y - body.y) for x, y in sim.outline(body, 16)]
        sim.step(1 / 60)
        second = [math.hypot(x - body.x, y - body.y) for x, y in sim.outline(body, 16)]
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
