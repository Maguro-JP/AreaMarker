"""animate.py の試験。画像は小さな単色で作り、壁紙設定は記録用の関数で替える。"""

import os
import sys
import tempfile
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from PIL import Image

from areamarker import animate


def solid(color, size=(16, 12)):
    return Image.new("RGB", size, color)


class FramesTest(unittest.TestCase):
    def setUp(self):
        self.old = solid((0, 0, 0))
        self.new = solid((200, 100, 40))

    def test_default_count_is_12(self):
        result = animate.frames(self.old, self.new)
        self.assertEqual(len(result), animate.DEFAULT_FRAME_COUNT)
        self.assertEqual(len(result), 12)

    def test_count_and_size(self):
        result = animate.frames(self.old, self.new, 5)
        self.assertEqual(len(result), 5)
        for frame in result:
            self.assertEqual(frame.size, self.old.size)
            self.assertEqual(frame.mode, "RGB")

    def test_first_and_last_match_inputs(self):
        result = animate.frames(self.old, self.new, 6)
        self.assertEqual(list(result[0].getdata()), list(self.old.getdata()))
        self.assertEqual(list(result[-1].getdata()), list(self.new.getdata()))

    def test_middle_frame_is_between(self):
        result = animate.frames(self.old, self.new, 5)
        r, g, b = result[2].getpixel((0, 0))
        self.assertTrue(0 < r < 200)
        self.assertTrue(0 < g < 100)
        self.assertTrue(0 < b < 40)

    def test_ease_in_out_slower_at_ends(self):
        # 端のフレームは元画像に近く、中ほどで大きく動くこと
        result = animate.frames(self.old, self.new, 12)
        first_step = result[1].getpixel((0, 0))[0] - result[0].getpixel((0, 0))[0]
        mid_step = result[6].getpixel((0, 0))[0] - result[5].getpixel((0, 0))[0]
        last_step = result[-1].getpixel((0, 0))[0] - result[-2].getpixel((0, 0))[0]
        self.assertLess(first_step, mid_step)
        self.assertLess(last_step, mid_step)

    def test_inputs_are_not_mutated(self):
        old_before = list(self.old.getdata())
        new_before = list(self.new.getdata())
        animate.frames(self.old, self.new, 4)
        self.assertEqual(list(self.old.getdata()), old_before)
        self.assertEqual(list(self.new.getdata()), new_before)

    def test_different_sizes_are_matched(self):
        bigger = solid((10, 20, 30), size=(32, 24))
        result = animate.frames(self.old, bigger, 3)
        for frame in result:
            self.assertEqual(frame.size, self.old.size)
        self.assertEqual(
            list(result[-1].getdata()), list(bigger.resize(self.old.size).getdata())
        )

    def test_count_below_two_raises(self):
        with self.assertRaises(ValueError):
            animate.frames(self.old, self.new, 1)


class ApplyAnimatedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.new_path = os.path.join(self.tmp.name, "new.png")
        solid((200, 100, 40), size=(20, 10)).save(self.new_path)
        self.old_path = os.path.join(self.tmp.name, "old.png")
        solid((0, 0, 0), size=(20, 10)).save(self.old_path)
        self.frames_dir = os.path.join(self.tmp.name, "frames")
        self.calls = []
        self.sleeps = []

    def run_apply(self, **kwargs):
        kwargs.setdefault("count", 4)
        kwargs.setdefault("interval", 0.25)
        return animate.apply_animated(
            self.new_path,
            self.calls.append,
            self.frames_dir,
            sleep_fn=self.sleeps.append,
            **kwargs,
        )

    def test_sets_frames_in_order_then_final(self):
        returned = self.run_apply(old_image_path=self.old_path)
        expected_frames = [
            os.path.join(self.frames_dir, f"frame_{i:03d}.png") for i in range(4)
        ]
        self.assertEqual(self.calls, expected_frames + [self.new_path])
        self.assertEqual(returned, self.calls)

    def test_frame_files_are_written(self):
        self.run_apply(old_image_path=self.old_path)
        for i in range(4):
            path = os.path.join(self.frames_dir, f"frame_{i:03d}.png")
            self.assertTrue(os.path.isfile(path))
            with Image.open(path) as img:
                self.assertEqual(img.size, (20, 10))

    def test_first_frame_is_old_and_last_frame_is_new(self):
        self.run_apply(old_image_path=self.old_path)
        with Image.open(os.path.join(self.frames_dir, "frame_000.png")) as img:
            self.assertEqual(img.convert("RGB").getpixel((0, 0)), (0, 0, 0))
        with Image.open(os.path.join(self.frames_dir, "frame_003.png")) as img:
            self.assertEqual(img.convert("RGB").getpixel((0, 0)), (200, 100, 40))

    def test_sleeps_between_frames(self):
        self.run_apply(old_image_path=self.old_path)
        self.assertEqual(self.sleeps, [0.25, 0.25, 0.25, 0.25])

    def test_without_old_image_fades_from_black(self):
        self.run_apply()
        with Image.open(os.path.join(self.frames_dir, "frame_000.png")) as img:
            self.assertEqual(img.convert("RGB").getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(self.calls[-1], self.new_path)

    def test_missing_old_image_fades_from_black(self):
        missing = os.path.join(self.tmp.name, "no-such-old.png")
        self.run_apply(old_image_path=missing)
        with Image.open(os.path.join(self.frames_dir, "frame_000.png")) as img:
            self.assertEqual(img.convert("RGB").getpixel((0, 0)), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
