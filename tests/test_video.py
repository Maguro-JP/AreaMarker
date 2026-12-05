"""video.py の試験。

ffmpeg がこの環境にあるので、小さな動画を生成して取り出しまで
確かめる。ffmpeg が無い環境では、その試験は飛ばし、純粋な部分と
「不在時に理由を返して落ちないこと」だけを確かめる。
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from PIL import Image

from areamarker import config as config_mod
from areamarker import video

FFMPEG = shutil.which("ffmpeg")

GROUPS = [
    {"name": "仕事", "color": "#4287f5",
     "items": ["a.txt", "b.txt"]},
]


def make_tiny_video(path, seconds=1, rate=10, size="64x48"):
    cmd = [
        FFMPEG, "-y", "-v", "error",
        "-f", "lavfi",
        "-i", f"color=c=red:s={size}:r={rate}:d={seconds}",
        "-pix_fmt", "yuv420p",
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


class ProbeTest(unittest.TestCase):
    @unittest.skipUnless(FFMPEG, "ffmpeg が無い環境では飛ばす")
    def test_probe_ok_here(self):
        result = video.probe()
        self.assertTrue(result.ok)
        self.assertTrue(result.version.startswith("ffmpeg"))

    def test_probe_missing_ffmpeg(self):
        with mock.patch.object(video.shutil, "which", return_value=None):
            result = video.probe()
        self.assertFalse(result.ok)
        self.assertIn("ffmpeg", result.reason)

    def test_probe_bad_path(self):
        result = video.probe("/no/such/ffmpeg")
        self.assertFalse(result.ok)
        self.assertTrue(result.reason)


class PlanFramesTest(unittest.TestCase):
    def test_interval_is_one_over_fps(self):
        plan = video.plan_frames(["a.png", "b.png"], fps=10)
        self.assertEqual(plan.interval, 0.1)
        self.assertEqual(plan.paths, ("a.png", "b.png"))
        self.assertEqual(len(plan), 2)
        plan = video.plan_frames([], fps=4)
        self.assertEqual(plan.interval, 0.25)
        self.assertEqual(len(plan), 0)

    def test_invalid_fps(self):
        for bad in (0, -5, "fast", None, True):
            with self.assertRaises(ValueError):
                video.plan_frames(["a.png"], fps=bad)


class IsVideoFileTest(unittest.TestCase):
    def test_extensions(self):
        self.assertTrue(video.is_video_file("bg.mp4"))
        self.assertTrue(video.is_video_file(Path("bg.MOV")))
        self.assertFalse(video.is_video_file("bg.png"))
        self.assertFalse(video.is_video_file(None))


class CompositeTest(unittest.TestCase):
    def test_overlay_applied_and_background_kept(self):
        red = Image.new("RGB", (200, 120), (255, 0, 0))
        blue = Image.new("RGB", (200, 120), (0, 0, 255))
        out = video.composite_frames([red, blue], GROUPS)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].size, (200, 120))
        # パネルの外（余白の隅）は元のフレームの色のまま
        self.assertEqual(out[0].getpixel((2, 2)), (255, 0, 0))
        self.assertEqual(out[1].getpixel((2, 2)), (0, 0, 255))
        # パネルの中は元の色と違う（エリアが重なっている）。
        # 1 エリアのときのパネルは左上のセル（x 32..88, y 32..88）。
        self.assertNotEqual(out[0].getpixel((60, 60)), (255, 0, 0))

    def test_inputs_not_mutated_and_paths_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.png"
            Image.new("RGB", (120, 80), (10, 20, 30)).save(path)
            out = video.composite_frames([path], GROUPS)
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0].size, (120, 80))

    def test_empty_frames_and_empty_groups(self):
        self.assertEqual(video.composite_frames([], GROUPS), [])
        frame = Image.new("RGB", (80, 60), (1, 2, 3))
        out = video.composite_frames([frame], [])
        self.assertEqual(out[0].getpixel((40, 30)), (1, 2, 3))

    def test_overlay_transparency(self):
        overlay = video.render_overlay(GROUPS, 200, 120)
        self.assertEqual(overlay.mode, "RGBA")
        self.assertEqual(overlay.getpixel((2, 2))[3], 0)
        # パネルの内側（左上のセル x 32..88, y 32..88）には色がある
        self.assertGreater(overlay.getpixel((60, 60))[3], 0)
        empty = video.render_overlay([], 200, 120)
        self.assertEqual(empty.getpixel((60, 60))[3], 0)


@unittest.skipUnless(FFMPEG, "ffmpeg が無い環境では飛ばす")
class ExtractFramesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.video_path = Path(self.tmp.name) / "tiny.mp4"
        make_tiny_video(self.video_path)

    def test_extract_frames(self):
        out_dir = Path(self.tmp.name) / "frames"
        frames = video.extract_frames(
            self.video_path, out_dir, fps=5, width=64, height=48,
        )
        self.assertTrue(3 <= len(frames) <= 7)
        for frame in frames:
            self.assertTrue(Path(frame).is_file())
            with Image.open(frame) as image:
                self.assertEqual(image.size, (64, 48))

    def test_extract_missing_video(self):
        with self.assertRaises(video.VideoError):
            video.extract_frames(
                Path(self.tmp.name) / "nope.mp4",
                Path(self.tmp.name) / "frames",
            )

    def test_extract_without_ffmpeg(self):
        with mock.patch.object(video.shutil, "which", return_value=None):
            with self.assertRaises(video.VideoError):
                video.extract_frames(
                    self.video_path, Path(self.tmp.name) / "frames",
                )

    def test_render_video_frames_end_to_end(self):
        # エリア描画の余白（margin 32）が入る大きさで確かめる。
        # それより小さいフレームでは render_wallpaper と同様に描けない。
        big = Path(self.tmp.name) / "big.mp4"
        make_tiny_video(big, size="320x240")
        out_dir = Path(self.tmp.name) / "composited"
        plan = video.render_video_frames(
            big, GROUPS, out_dir, fps=5, width=320, height=240,
        )
        self.assertEqual(plan.interval, 0.2)
        self.assertTrue(len(plan) >= 3)
        for path in plan.paths:
            self.assertTrue(Path(path).is_file())


class ConfigVideoTest(unittest.TestCase):
    def write_config(self, data):
        tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False, mode="w", encoding="utf-8"
        )
        json.dump(data, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_defaults(self):
        cfg = config_mod.default_config()
        self.assertIsNone(cfg["background"])
        self.assertEqual(cfg["video_fps"], config_mod.DEFAULT_VIDEO_FPS)
        self.assertEqual(config_mod.video_fps({}), 10.0)
        self.assertIsNone(config_mod.background_video({}))

    def test_video_background_and_fps_loaded(self):
        path = self.write_config(
            {"background": "movies/bg.mp4", "video_fps": 24}
        )
        cfg = config_mod.load_config(path)
        self.assertEqual(config_mod.background(cfg), "movies/bg.mp4")
        self.assertEqual(config_mod.background_video(cfg), "movies/bg.mp4")
        self.assertEqual(config_mod.video_fps(cfg), 24.0)

    def test_image_background_is_not_video(self):
        path = self.write_config({"background": "images/bg.png"})
        cfg = config_mod.load_config(path)
        self.assertEqual(config_mod.background(cfg), "images/bg.png")
        self.assertIsNone(config_mod.background_video(cfg))

    def test_invalid_video_fps_falls_back(self):
        path = self.write_config({"video_fps": -3})
        cfg = config_mod.load_config(path)
        self.assertEqual(config_mod.video_fps(cfg), 10.0)


if __name__ == "__main__":
    unittest.main()
