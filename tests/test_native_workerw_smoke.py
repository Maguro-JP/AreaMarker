"""tools.native_workerw_smoke の、絵の判定と実行の守りの試験。"""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from areamarker.effect_sim import MODES, AreaPanel, EffectSim
from tools import native_workerw_smoke as smoke

SIZE = (640, 400)
SCREEN = (0, 0, *SIZE)
RECT = (300, 60, 480, 170)


def _plain(color):
    return Image.new("RGB", SIZE, color)


def _everywhere():
    return Image.new("L", SIZE, 255)


class GuardTests(unittest.TestCase):
    def test_refuses_outside_ci(self):
        with mock.patch.dict(os.environ, {"CI": ""}), \
                mock.patch.object(smoke, "Desktop") as desktop:
            with self.assertRaises(RuntimeError):
                smoke.main([])
        desktop.assert_not_called()

    @unittest.skipIf(os.name == "nt", "Windows 以外での守り")
    def test_refuses_other_systems_even_in_ci(self):
        with mock.patch.dict(os.environ, {"CI": "true"}):
            with self.assertRaises(RuntimeError):
                smoke.main([])


class CoverageTests(unittest.TestCase):
    def problems(self, after, visible=None):
        mask = smoke.changed_mask(_plain((0, 0, 80)), after, smoke.CHANGED)
        return smoke.coverage_problems(mask, visible or _everywhere(), SCREEN)

    def test_full_cover_passes_with_icons_and_taskbar(self):
        after = _plain((150, 90, 20))
        draw = ImageDraw.Draw(after)
        draw.rectangle([20, 20, 60, 70], fill=(0, 0, 80))
        draw.rectangle([0, 360, 640, 400], fill=(0, 0, 80))
        visible = _everywhere()
        visible.paste(0, (0, 360, 640, 400))
        self.assertEqual(self.problems(after, visible), [])

    def test_quarter_cover_fails(self):
        after = _plain((0, 0, 80))
        after.paste((150, 90, 20), (0, 0, 320, 200))
        self.assertTrue(self.problems(after))

    def test_thin_gap_at_the_edge_fails(self):
        after = _plain((150, 90, 20))
        after.paste((0, 0, 80), (637, 0, 640, 400))
        problems = self.problems(after)
        self.assertEqual(len(problems), 1)
        self.assertIn("右端", problems[0])

    def test_hidden_desktop_is_not_a_pass(self):
        problems = self.problems(_plain((150, 90, 20)),
                                 Image.new("L", SIZE, 0))
        self.assertIn("判定できません", problems[0])


class AreaTests(unittest.TestCase):
    """実際の輪郭の計算（effect_sim）で描いた枠を、道具が読めること。"""

    def draw(self, rect, mode="jelly", seconds=0.0):
        sim = EffectSim(mode, seed=1)
        sim.update([AreaPanel("A", rect, SCREEN, (0, 255, 0), ("x",))])
        for _ in range(round(seconds / 0.05)):
            sim.step(0.05)
        image = _plain((150, 90, 20))
        points = sim.outline(sim.bodies[0], smoke.BORDER_WIDTH / 2)
        ImageDraw.Draw(image).line(
            points + points[:2], fill=smoke.BORDER_COLOR,
            width=smoke.BORDER_WIDTH, joint="curve")
        return image

    def test_wobbling_area_at_the_rect_is_found_at_any_moment(self):
        for mode in MODES:
            for step in range(20):
                with self.subTest(mode=mode, step=step):
                    self.assertTrue(self.fits(self.draw(RECT, mode, step * 0.15)))

    def test_fine_screens_are_judged_with_wider_bands(self):
        self.assertEqual(smoke.fineness((0, 0, 1024, 768)), 1)
        for size in ((3840, 2160), (2160, 3840)):
            screen = (0, 0, *size)
            scale = smoke.fineness(screen)
            self.assertEqual(scale, 2)
            visible = Image.new("L", size, 255)
            for mode in MODES:
                for rect in smoke.sample_rects(screen):
                    for step in range(7):
                        sim = EffectSim(mode, seed=1)
                        sim.update([AreaPanel(
                            "A", rect, screen, (0, 255, 0), ("x",), scale)])
                        for _ in range(step * 10):
                            sim.step(0.05)
                        image = Image.new("RGB", size, (150, 90, 20))
                        points = sim.outline(sim.bodies[0], smoke.BORDER_WIDTH / 2)
                        ImageDraw.Draw(image).line(
                            points + points[:2], fill=smoke.BORDER_COLOR,
                            width=smoke.BORDER_WIDTH, joint="curve")
                        with self.subTest(size=size, mode=mode, rect=rect, step=step):
                            self.assertTrue(smoke.border_fits(
                                smoke.border_shares(image, rect, visible, scale)))

    def test_motion_is_measured_around_the_outline(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                first, later = (self.draw(RECT, mode, t) for t in (3, 3.25))
                self.assertGreaterEqual(
                    smoke.outline_motion(first, later, _everywhere()),
                    smoke.MOTION_MIN)
                self.assertEqual(
                    smoke.outline_motion(first, first, _everywhere()), 0)
        # 縁が見つからない画面と、縁から離れた所の変化は、動きに数えない。
        self.assertEqual(smoke.outline_motion(
            _plain((9, 9, 9)), later, _everywhere()), 0)
        far = first.copy()
        far.paste((255, 255, 255), (0, 300, 200, 400))
        self.assertEqual(smoke.outline_motion(first, far, _everywhere()), 0)

    def fits(self, image, hidden=None):
        visible = Image.new("L", image.size, 255)
        if hidden:
            visible.paste(0, hidden)
            image.paste((255, 255, 255), hidden)
        return smoke.border_fits(smoke.border_shares(image, RECT, visible))

    def test_sides_behind_another_window_are_not_judged(self):
        x0, y0, x1, y1 = RECT
        image = self.draw(RECT)
        self.assertTrue(self.fits(image, (x0 - 50, y1 - 20, x1 + 50, y1 + 60)))
        self.assertFalse(self.fits(image, (x0 - 50, y0 - 50, x1 + 50, y1 + 50)))

    def test_shifted_or_scaled_area_is_rejected(self):
        for rect in ((360, 120, 540, 230), (375, 75, 600, 212)):
            with self.subTest(rect=rect):
                self.assertFalse(self.fits(self.draw(rect)))

    def test_two_test_areas_do_not_overlap(self):
        # CI の画面の大きさで、縁を探す帯どうしも重ならないこと。
        first, second = smoke.sample_rects((0, 0, 1024, 768))
        self.assertLess(first[3] + smoke.BORDER_OUT, second[1] - smoke.BORDER_OUT)


class SessionTests(unittest.TestCase):
    def test_everything_runs_on_one_thread(self):
        threads = []

        class Fake:
            def __init__(self, video, groups, config, stop_event):
                self.stop_event = stop_event
                threads.append(smoke.threading.get_ident())

            def start(self):
                threads.append(smoke.threading.get_ident())
                return SimpleNamespace(ok=True)

            def pump_messages(self):
                threads.append(smoke.threading.get_ident())
                self.stop_event.wait(5)

            def stop(self):
                threads.append(smoke.threading.get_ident())

        session = smoke.Session(Fake, [], {})
        session.start()
        self.assertTrue(session.started.wait(5))
        session.stopping.set()
        session.join(5)
        self.assertFalse(session.is_alive())
        self.assertEqual(len(threads), 4)
        self.assertEqual(set(threads), {session.ident})

    def test_failure_to_start_is_reported_not_raised(self):
        session = smoke.Session(mock.Mock(side_effect=OSError("boom")), [], {})
        session.start()
        session.join(5)
        self.assertTrue(session.started.is_set())
        self.assertIn("boom", session.error)


class IconLayersTest(unittest.TestCase):
    """アイコンがエリアの手前に残るかの判定。"""

    RECT = (10, 10, 110, 110)

    def _desktop(self, wall, icon=None):
        image = Image.new("RGB", (120, 120), wall)
        if icon:
            image.paste(icon, (40, 40, 70, 70))
        return image

    def test_area_behind_icons_keeps_them_and_paints_the_rest(self):
        before = self._desktop((150, 90, 20), (255, 255, 255))
        after = self._desktop((60, 200, 40), (255, 255, 255))
        kept, behind = smoke.icon_layers(before, after, self.RECT)
        self.assertEqual((kept, behind), (1.0, 1.0))

    def test_area_over_icons_is_told_apart(self):
        before = self._desktop((150, 90, 20), (255, 255, 255))
        after = self._desktop((60, 200, 40))
        kept, behind = smoke.icon_layers(before, after, self.RECT)
        self.assertEqual((kept, behind), (0.0, 1.0))

    def test_missing_area_is_told_apart(self):
        before = self._desktop((150, 90, 20), (255, 255, 255))
        kept, behind = smoke.icon_layers(before, before, self.RECT)
        self.assertEqual((kept, behind), (1.0, 0.0))

    def test_no_icon_in_the_rect_gives_none(self):
        before = self._desktop((150, 90, 20))
        self.assertIsNone(smoke.icon_layers(before, before, self.RECT))

    def test_icon_rect_wraps_the_icons_inside_the_monitor(self):
        rect = smoke.icon_rect([(21, 2), (21, 302)], (0, 0, 1024, 768))
        self.assertEqual(rect, (0, 0, 121, 412))


if __name__ == "__main__":
    unittest.main()
