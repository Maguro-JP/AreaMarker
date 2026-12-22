"""tools.native_workerw_smoke の、絵の判定と実行の守りの試験。"""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from areamarker.render import render_wallpaper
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
    """実際の描き方（render）で描いた枠を、道具が読めること。"""

    def draw(self, rect):
        return render_wallpaper(smoke.area_group(rect), *SIZE, {
            "border_color": smoke.BORDER_COLOR,
            "border_width": smoke.BORDER_WIDTH, "border_opacity": 100})

    def test_area_at_the_rect_is_found(self):
        self.assertTrue(self.fits(self.draw(RECT)))

    def fits(self, image, hidden=None):
        visible = Image.new("L", image.size, 255)
        if hidden:
            visible.paste(0, hidden)
            image.paste((255, 255, 255), hidden)
        return smoke.border_fits(smoke.border_shares(image, RECT, visible))

    def test_sides_behind_another_window_are_not_judged(self):
        x0, y0, x1, y1 = RECT
        image = self.draw(RECT)
        self.assertTrue(self.fits(image, (x0 - 20, y1 - 20, x1 + 20, y1 + 60)))
        self.assertFalse(self.fits(image, (x0 - 20, y0 - 20, x1 + 20, y1 + 20)))

    def test_shifted_or_scaled_area_is_rejected(self):
        for rect in ((304, 64, 484, 174), (320, 64, 512, 181)):
            with self.subTest(rect=rect):
                self.assertFalse(self.fits(self.draw(rect)))

    def test_two_test_areas_do_not_overlap(self):
        first, second = smoke.sample_rects(SCREEN)
        self.assertLess(first[3], second[1])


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


if __name__ == "__main__":
    unittest.main()
