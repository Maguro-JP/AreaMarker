"""tools.native_workerw_smoke の、絵の判定と実行の守りの試験。"""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image, ImageDraw

from areamarker.animated_effects import EffectScene, ScreenLayout, area_layer
from areamarker.bubble_sim import BubbleShape
from areamarker.bubble_walls import Bubble
from areamarker.config import items_enabled, monitor_content, name_enabled
from areamarker.effect_sim import MODES, AreaPanel, EffectSim
from areamarker.monitors import Monitor
from areamarker.preview import Canvas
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
            def __init__(self, groups, config, stop_event):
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


class RoundOutlineTest(unittest.TestCase):
    """泡の縁が丸い形に沿っているかを、写っている絵で判定すること。"""

    def share(self, draw):
        image = _plain((150, 90, 20))
        draw(ImageDraw.Draw(image))
        shape = BubbleShape(Bubble(300, 200, 80), SCREEN)
        return smoke.outline_share(image, shape.samples, _everywhere())

    def test_circle_is_told_from_a_frame(self):
        rim = {"outline": smoke.BORDER_COLOR, "width": smoke.BORDER_WIDTH}
        self.assertEqual(self.share(
            lambda draw: draw.ellipse((220, 120, 380, 280), **rim)), 1)
        self.assertEqual(self.share(
            lambda draw: draw.ellipse((224, 116, 384, 276), **rim)), 1)
        self.assertLess(self.share(
            lambda draw: draw.rounded_rectangle((220, 120, 380, 280), 20, **rim)),
            smoke.ROUND_MIN)
        self.assertEqual(self.share(lambda draw: None), 0)

    def test_hidden_outline_is_not_judged(self):
        shape = BubbleShape(Bubble(300, 200, 80), SCREEN)
        self.assertIsNone(smoke.outline_share(
            _plain((0, 0, 0)), shape.samples, Image.new("L", SIZE, 0)))


class IconPlaceTest(unittest.TestCase):
    """エリアがアイコンを包んでいるかを、写っている絵で判定すること。"""

    ICON = (40, 40, 100, 120)

    def problems(self, drawn, area, icon=ICON):
        image = _plain((150, 90, 20))
        image.paste((255, 255, 255), drawn)
        return smoke.icon_problems(image, [icon], [area])

    def test_enclosed(self):
        self.assertEqual(self.problems((50, 45, 90, 110), (16, 16, 124, 144)), [])

    def test_misread_place_is_noticed_even_if_the_numbers_agree(self):
        # 読んだ矩形とエリアは合っているのに、絵は別の所にある。
        problems = self.problems((300, 45, 340, 110), (16, 16, 124, 144))
        self.assertEqual(len(problems), 1)
        self.assertIn("写っていません", problems[0])

    def test_icon_sticking_out_of_the_area(self):
        problems = self.problems((50, 45, 90, 150), (16, 16, 124, 144))
        self.assertEqual(len(problems), 1)
        self.assertIn("はみ出しています", problems[0])
        problems = self.problems((50, 45, 90, 110), (60, 16, 124, 144))
        self.assertEqual(len(problems), 2)


class StillAreaTest(unittest.TestCase):
    RECT = (100, 60, 400, 260)

    def image(self, **config):
        """デスクトップに出る物と同じ部品で描いた、動かないエリア。"""
        config = {"border_color": smoke.BORDER_COLOR, "border_opacity": 100,
                  "border_width": smoke.BORDER_WIDTH, **config}
        layout = ScreenLayout.from_monitors([SCREEN], config)
        scene, canvas = EffectScene(layout, config, seed=1), Canvas(SIZE, 1.0)
        scene.set_areas(area_layer(smoke.area_group(self.RECT), layout, config))
        canvas.begin(_plain((150, 90, 20)))
        scene.draw(canvas)
        return canvas.image

    def test_text_is_told_from_an_empty_area(self):
        self.assertTrue(smoke.has_text(self.image(), self.RECT))
        self.assertFalse(smoke.has_text(self.image(name_enabled=False), self.RECT))

    def test_surroundings_leave_out_the_area(self):
        rest = smoke.outside(_everywhere(), [self.RECT], 4)
        self.assertEqual(rest.getpixel((97, 100)), 0)
        self.assertEqual(rest.getpixel((95, 100)), 255)
        self.assertEqual(rest.getpixel((404, 263)), 255)


class BentAreaTest(unittest.TestCase):
    """L 字の枠を、四角の枠や、枠の無い画面と見分けること。"""

    RECT = (60, 40, 420, 260)

    def problems(self, groups):
        def drawn(groups):
            return render_wallpaper(
                groups, *SIZE, {"border_color": smoke.BORDER_COLOR,
                                "border_width": smoke.BORDER_WIDTH,
                                "border_opacity": 100})

        return smoke.bent_problems(drawn(smoke.area_group((0, 0, 1, 1))),
                                   drawn(groups), self.RECT, _everywhere())

    def test_bent_frame_is_told_from_a_box(self):
        self.assertEqual(self.problems(smoke.bent_group(self.RECT)), [])
        self.assertEqual(len(self.problems(smoke.area_group(self.RECT))), 2)
        nothing = self.problems(smoke.area_group((0, 0, 1, 1)))
        self.assertEqual(len(nothing), 1)
        self.assertIn("沿っていません", nothing[0])


class ScenarioTest(unittest.TestCase):
    """実機の確認で使う設定が、名前の通りの表示になること。"""

    def test_config_of_every_scenario(self):
        monitor = Monitor(0, 0, *SIZE, primary=True)
        with tempfile.TemporaryDirectory() as folder:
            for mode, look, background, name in (
                    ("areas", "still", "image", True),
                    ("no-names", "still", "image", False),
                    ("own-wallpaper", "still", "wallpaper", True),
                    ("bubble", "bubble", "image", True),
                    ("jelly", "jelly", "image", True),
                    ("video", "still", "video", True)):
                with self.subTest(mode=mode):
                    config, _observe = smoke.scenario(
                        mode, _plain((0, 0, 80)), Path(folder), "sample.mp4")
                    content = monitor_content(config, monitor)
                    self.assertEqual((content.look, content.background),
                                     (look, background))
                    self.assertEqual(name_enabled(config), name)
                    self.assertTrue(items_enabled(config))

    def test_changed_setting_is_reported(self):
        original = ("a.jpg", {"WallpaperStyle": "10"})
        with mock.patch.object(smoke, "wallpaper_setting",
                               side_effect=[original, ("b.png", {})]):
            self.assertEqual(smoke.setting_problems(original, "あと"), [])
            self.assertIn("変わっています",
                          smoke.setting_problems(original, "あと")[0])

    def test_no_video_without_ffmpeg(self):
        with mock.patch.object(smoke.shutil, "which", return_value=None):
            self.assertIsNone(smoke.make_video(_plain((0, 0, 80)), Path("x")))


if __name__ == "__main__":
    unittest.main()
