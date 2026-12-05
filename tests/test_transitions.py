"""transitions.py の試験。単色や左右2色の小さな画像で画素を確かめる。"""

import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from PIL import Image

from areamarker import transitions

RED = (200, 0, 0)
BLUE = (0, 0, 200)
GREEN = (0, 180, 0)
YELLOW = (220, 200, 0)
SIZE = (40, 24)


def solid(color, size=SIZE):
    return Image.new("RGB", size, color)


def halves(left, right, size=SIZE):
    """左半分が left、右半分が right の画像。"""
    w, h = size
    img = Image.new("RGB", size, left)
    img.paste(Image.new("RGB", (w - w // 2, h), right), (w // 2, 0))
    return img


def top_bottom(top, bottom, size=SIZE):
    """上半分が top、下半分が bottom の画像。"""
    w, h = size
    img = Image.new("RGB", size, top)
    img.paste(Image.new("RGB", (w, h - h // 2), bottom), (0, h // 2))
    return img


def pixels(img):
    return list(img.getdata())


def assert_near(testcase, pixel, color, tol=40):
    """伸縮で色が多少混ざる前提で、近い色かどうかを確かめる。"""
    for got, want in zip(pixel, color):
        testcase.assertLessEqual(abs(got - want), tol)


class AllEffectsTest(unittest.TestCase):
    """全ての演出に共通の約束（枚数・大きさ・端の一致）。"""

    def setUp(self):
        self.old = solid(RED)
        self.new = solid(BLUE)

    def test_available_names_have_effects(self):
        for name in transitions.AVAILABLE:
            self.assertIn(name, transitions._EFFECTS)

    def test_count_size_and_endpoints(self):
        for name in transitions.AVAILABLE:
            with self.subTest(name=name):
                result = transitions.transition_frames(
                    self.old, self.new, name, seconds=1.0, fps=10, seed=7
                )
                self.assertEqual(len(result), 10)
                for frame in result:
                    self.assertEqual(frame.size, SIZE)
                    self.assertEqual(frame.mode, "RGB")
                self.assertEqual(pixels(result[0]), pixels(self.old))
                self.assertEqual(pixels(result[-1]), pixels(self.new))

    def test_default_is_one_second_at_30fps(self):
        result = transitions.transition_frames(self.old, self.new, "fade")
        self.assertEqual(len(result), 30)

    def test_frame_count_has_minimum_two(self):
        result = transitions.transition_frames(
            self.old, self.new, "fade", seconds=0.01, fps=10
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(pixels(result[0]), pixels(self.old))
        self.assertEqual(pixels(result[-1]), pixels(self.new))

    def test_different_sizes_matched_to_new(self):
        bigger_old = solid(RED, size=(80, 48))
        result = transitions.transition_frames(
            bigger_old, self.new, "slide_left", seconds=0.5, fps=10
        )
        for frame in result:
            self.assertEqual(frame.size, SIZE)
        self.assertEqual(pixels(result[-1]), pixels(self.new))

    def test_inputs_are_not_mutated(self):
        old_before = pixels(self.old)
        new_before = pixels(self.new)
        for name in transitions.AVAILABLE:
            transitions.transition_frames(
                self.old, self.new, name, seconds=0.5, fps=6, seed=3
            )
        self.assertEqual(pixels(self.old), old_before)
        self.assertEqual(pixels(self.new), new_before)

    def test_unknown_name_raises(self):
        with self.assertRaises(ValueError):
            transitions.transition_frames(self.old, self.new, "spin")


class ResolveTest(unittest.TestCase):
    def test_known_name_passes_through(self):
        self.assertEqual(transitions.resolve_transition("fade"), "fade")

    def test_random_picks_from_available(self):
        picked = transitions.resolve_transition("random", seed=42)
        self.assertIn(picked, transitions.AVAILABLE)

    def test_random_is_deterministic_with_seed(self):
        self.assertEqual(
            transitions.resolve_transition("random", seed=42),
            transitions.resolve_transition("random", seed=42),
        )

    def test_random_frames_run(self):
        result = transitions.transition_frames(
            solid(RED), solid(BLUE), "random", seconds=1.0, fps=6, seed=42
        )
        self.assertEqual(len(result), 6)
        self.assertEqual(pixels(result[0]), pixels(solid(RED)))
        self.assertEqual(pixels(result[-1]), pixels(solid(BLUE)))

    def test_unknown_name_raises(self):
        with self.assertRaises(ValueError):
            transitions.resolve_transition("spin")


class FadeTest(unittest.TestCase):
    def test_middle_is_between(self):
        result = transitions.transition_frames(
            solid((0, 0, 0)), solid((200, 100, 40)), "fade",
            seconds=1.0, fps=5,
        )
        r, g, b = result[2].getpixel((0, 0))
        self.assertTrue(0 < r < 200)
        self.assertTrue(0 < g < 100)
        self.assertTrue(0 < b < 40)

    def test_fade_black_middle_is_dark(self):
        # 白から白でも、真ん中は黒に沈むこと
        result = transitions.transition_frames(
            solid((255, 255, 255)), solid((255, 255, 255)), "fade_black",
            seconds=1.0, fps=5,
        )
        self.assertEqual(result[2].getpixel((0, 0)), (0, 0, 0))
        # 沈み切る前と浮かび上がる途中は中間の暗さ
        self.assertLess(result[1].getpixel((0, 0))[0], 255)
        self.assertGreater(result[1].getpixel((0, 0))[0], 0)
        self.assertLess(result[3].getpixel((0, 0))[0], 255)
        self.assertGreater(result[3].getpixel((0, 0))[0], 0)

    def test_fade_white_middle_is_bright(self):
        # 黒から黒でも、真ん中は白に飛ぶこと
        result = transitions.transition_frames(
            solid((0, 0, 0)), solid((0, 0, 0)), "fade_white",
            seconds=1.0, fps=5,
        )
        self.assertEqual(result[2].getpixel((0, 0)), (255, 255, 255))
        self.assertGreater(result[1].getpixel((0, 0))[0], 0)
        self.assertLess(result[3].getpixel((0, 0))[0], 255)


class SlideTest(unittest.TestCase):
    def setUp(self):
        self.old = solid(RED)
        # 新しい画像は左が青・右が黄（どちらがどちら側から来たか分かる）
        self.new = halves(BLUE, YELLOW)
        self.frames = transitions.transition_frames(
            self.old, self.new, "slide_left", seconds=1.0, fps=5
        )

    def test_slide_left_boundary_in_middle(self):
        mid = self.frames[2]
        w, h = SIZE
        # 左端はまだ古い画像、右端は滑り込んだ新しい画像の左端（青）
        self.assertEqual(mid.getpixel((0, h // 2)), RED)
        self.assertEqual(mid.getpixel((w - 1, h // 2)), BLUE)
        # 境目は画面の途中にある（両方の色が同じ行に混ざる）
        row = [mid.getpixel((x, h // 2)) for x in range(w)]
        self.assertIn(RED, row)
        self.assertIn(BLUE, row)

    def test_slide_right_mirror(self):
        frames = transitions.transition_frames(
            self.old, self.new, "slide_right", seconds=1.0, fps=5
        )
        mid = frames[2]
        w, h = SIZE
        # 左から入るので、左端は新しい画像の右端（黄）、右端は古い画像
        self.assertEqual(mid.getpixel((0, h // 2)), YELLOW)
        self.assertEqual(mid.getpixel((w - 1, h // 2)), RED)

    def test_slide_up_and_down(self):
        new = top_bottom(BLUE, YELLOW)
        up = transitions.transition_frames(
            self.old, new, "slide_up", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        self.assertEqual(up.getpixel((w // 2, 0)), RED)
        self.assertEqual(up.getpixel((w // 2, h - 1)), BLUE)
        down = transitions.transition_frames(
            self.old, new, "slide_down", seconds=1.0, fps=5
        )[2]
        self.assertEqual(down.getpixel((w // 2, 0)), YELLOW)
        self.assertEqual(down.getpixel((w // 2, h - 1)), RED)


class PushTest(unittest.TestCase):
    def test_push_left_moves_both(self):
        old = halves(RED, GREEN)     # 左:赤 右:緑
        new = halves(BLUE, YELLOW)   # 左:青 右:黄
        mid = transitions.transition_frames(
            old, new, "push_left", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        # 左半分は押し出される途中の古い画像の右半分（緑）、
        # 右半分は続いて入る新しい画像の左半分（青）
        self.assertEqual(mid.getpixel((w // 4, h // 2)), GREEN)
        self.assertEqual(mid.getpixel((3 * w // 4, h // 2)), BLUE)

    def test_push_up_moves_both(self):
        old = top_bottom(RED, GREEN)
        new = top_bottom(BLUE, YELLOW)
        mid = transitions.transition_frames(
            old, new, "push_up", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        self.assertEqual(mid.getpixel((w // 2, h // 4)), GREEN)
        self.assertEqual(mid.getpixel((w // 2, 3 * h // 4)), BLUE)


class WipeTest(unittest.TestCase):
    def test_wipe_right_reveals_in_place(self):
        old = solid(RED)
        new = halves(BLUE, YELLOW)
        mid = transitions.transition_frames(
            old, new, "wipe_right", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        # 左半分は新しい画像の左半分（青）がその場に現れ、右は古い画像。
        # slide と違い、新しい画像は動かないので右半分は黄にならない
        self.assertEqual(mid.getpixel((w // 4, h // 2)), BLUE)
        self.assertEqual(mid.getpixel((3 * w // 4, h // 2)), RED)

    def test_wipe_left_reveals_in_place(self):
        old = solid(RED)
        new = halves(BLUE, YELLOW)
        mid = transitions.transition_frames(
            old, new, "wipe_left", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        self.assertEqual(mid.getpixel((3 * w // 4, h // 2)), YELLOW)
        self.assertEqual(mid.getpixel((w // 4, h // 2)), RED)


class ZoomTest(unittest.TestCase):
    def test_zoom_in_grows_from_center(self):
        mid = transitions.transition_frames(
            solid(RED), solid(BLUE), "zoom_in", seconds=1.0, fps=5
        )[2]
        w, h = SIZE
        # 中央は新しい画像、四隅はまだ古い画像
        self.assertEqual(mid.getpixel((w // 2, h // 2)), BLUE)
        self.assertEqual(mid.getpixel((0, 0)), RED)
        self.assertEqual(mid.getpixel((w - 1, h - 1)), RED)

    def test_zoom_out_settles(self):
        # 新しい画像の中央だけ色が違う: 拡大時は中央の色が画面の
        # 広い範囲を占め、引くにつれて元の広さに落ち着く
        new = solid(BLUE)
        new.paste(solid(YELLOW, size=(16, 12)), (12, 6))
        frames = transitions.transition_frames(
            solid(RED), new, "zoom_out", seconds=1.0, fps=5
        )
        w, h = SIZE
        early = frames[1]
        assert_near(self, early.getpixel((w // 2, h // 2)), YELLOW)

        def yellowish(img):
            return sum(
                1 for r, g, b in pixels(img) if r > 150 and b < 100
            )

        self.assertGreater(yellowish(early), yellowish(new))
        self.assertEqual(frames[-1].getpixel((0, 0)), BLUE)


class DissolveTest(unittest.TestCase):
    def setUp(self):
        self.old = solid(RED)
        self.new = solid(BLUE)

    def test_same_seed_same_result(self):
        a = transitions.transition_frames(
            self.old, self.new, "dissolve", seconds=1.0, fps=5, seed=99
        )
        b = transitions.transition_frames(
            self.old, self.new, "dissolve", seconds=1.0, fps=5, seed=99
        )
        for fa, fb in zip(a, b):
            self.assertEqual(pixels(fa), pixels(fb))

    def test_middle_is_a_mix_of_both(self):
        frames = transitions.transition_frames(
            self.old, self.new, "dissolve", seconds=1.0, fps=5, seed=99
        )
        mid_colors = set(pixels(frames[2]))
        self.assertIn(RED, mid_colors)
        self.assertIn(BLUE, mid_colors)

    def test_replacement_grows_monotonically(self):
        # 後のフレームほど新しい画像の画素が多い（散らばり方が固定）
        frames = transitions.transition_frames(
            self.old, self.new, "dissolve", seconds=1.0, fps=9, seed=99
        )
        counts = [
            sum(1 for p in pixels(f) if p == BLUE) for f in frames
        ]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(counts[0], 0)
        self.assertEqual(counts[-1], SIZE[0] * SIZE[1])


class PanZoomTest(unittest.TestCase):
    def setUp(self):
        # 中央に目印のある画像
        self.img = solid(BLUE)
        self.img.paste(solid(YELLOW, size=(16, 12)), (12, 6))

    def test_count_and_size(self):
        frames = transitions.pan_zoom_frames(
            self.img, seconds=2.0, fps=10, zoom_to=1.5
        )
        self.assertEqual(len(frames), 20)
        for frame in frames:
            self.assertEqual(frame.size, SIZE)

    def test_first_frame_is_the_image(self):
        frames = transitions.pan_zoom_frames(
            self.img, seconds=1.0, fps=5, zoom_to=1.5
        )
        self.assertEqual(pixels(frames[0]), pixels(self.img))

    def test_last_frame_is_zoomed_in(self):
        frames = transitions.pan_zoom_frames(
            self.img, seconds=1.0, fps=5, zoom_to=2.0
        )
        w, h = SIZE
        # 2倍では中央の目印が広がり、元は目印の外だった場所も
        # 目印の色になる。画面の隅は切り抜きの外周で青いまま
        assert_near(self, frames[-1].getpixel((8, 4)), YELLOW)
        assert_near(self, frames[-1].getpixel((w // 2, h // 2)), YELLOW)
        corner = frames[-1].getpixel((0, 0))
        self.assertGreater(corner[2], 150)
        self.assertLess(corner[0], 80)
        # 元画像の同じ場所は青い（拡大で初めて目印が届く）
        self.assertEqual(self.img.getpixel((8, 4)), BLUE)

    def test_zoom_to_one_keeps_image(self):
        frames = transitions.pan_zoom_frames(
            self.img, seconds=1.0, fps=5, zoom_to=1.0
        )
        for frame in frames:
            self.assertEqual(pixels(frame), pixels(self.img))

    def test_zoom_out_below_one(self):
        frames = transitions.pan_zoom_frames(
            self.img, seconds=1.0, fps=5, zoom_to=0.5
        )
        w, h = SIZE
        # 縮小した画像が中央に収まり、四隅は黒い地
        self.assertEqual(frames[-1].getpixel((0, 0)), (0, 0, 0))
        assert_near(self, frames[-1].getpixel((w // 2, h // 2)), YELLOW)

    def test_input_not_mutated(self):
        before = pixels(self.img)
        transitions.pan_zoom_frames(self.img, seconds=1.0, fps=5, zoom_to=1.5)
        self.assertEqual(pixels(self.img), before)


if __name__ == "__main__":
    unittest.main()
