"""video.py の試験。

ffmpeg があれば小さな動画を作り、取り出しまで確かめる。無い環境では
その試験を飛ばし、受け取り方と進み方、理由の伝え方だけを確かめる。
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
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


def bmp_stream(*images):
    """ffmpeg が書き出すのと同じ、続けて並べた 32bit の BMP。"""
    stream = b""
    for image in images:
        # ffmpeg の出力は、上からの並びを vflip で実現している。
        flipped = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        buffer = io.BytesIO()
        flipped.convert("RGBA").save(buffer, "BMP")
        stream += buffer.getvalue()
    return io.BytesIO(stream)


class ReadFrameTest(unittest.TestCase):
    def test_frames_follow_each_other(self):
        first = Image.new("RGB", (3, 2), (10, 20, 30))
        first.putpixel((2, 0), (200, 100, 50))
        pipe = bmp_stream(first, Image.new("RGB", (4, 5), (1, 2, 3)))
        frame = video.read_frame(pipe)
        self.assertEqual((frame.width, frame.height), (3, 2))
        # 上の行の左から、BGRA の順。
        self.assertEqual(bytes(frame.data[:3]), bytes((30, 20, 10)))
        self.assertEqual(bytes(frame.data[8:11]), bytes((50, 100, 200)))
        frame = video.read_frame(pipe)
        self.assertEqual((frame.width, frame.height), (4, 5))
        self.assertIsNone(video.read_frame(pipe))

    def test_cut_off_and_foreign_data(self):
        whole = bmp_stream(Image.new("RGB", (8, 8))).getvalue()
        self.assertIsNone(video.read_frame(io.BytesIO(whole[:-10])))
        with self.assertRaises(video.VideoError):
            video.read_frame(io.BytesIO(b"x" * 200))


class StreamTest(unittest.TestCase):
    """コマを取り出す側と描く側の、進み方の決まり。"""

    def test_frames_come_at_the_rate_of_the_video(self):
        stream = video.VideoStream("movie.mp4", (64, 48))
        stream._gap = 0.1
        for value in ("one", "two"):
            stream._frames.put(value)
        self.assertEqual(stream.frame(5.0), "one")
        self.assertIsNone(stream.frame(5.05))
        self.assertEqual(stream.frame(5.11), "two")
        self.assertAlmostEqual(stream.due, 5.2)
        # 続きがまだ届いていないだけなら、止まった扱いにしない。
        self.assertIsNone(stream.frame(5.3))
        self.assertFalse(stream.failed)

    def test_long_rest_is_not_made_up_for(self):
        stream = video.VideoStream("movie.mp4", (64, 48))
        stream._gap = 0.1
        for value in ("one", "two"):
            stream._frames.put(value)
        stream.frame(5.0)
        self.assertEqual(stream.frame(60.0), "two")
        self.assertAlmostEqual(stream.due, 60.1)

    def fail(self, path):
        errors = []
        stream = video.VideoStream(path, (64, 48), on_error=errors.append)
        self.addCleanup(stream._thread.join, 10)
        self.addCleanup(stream.stop)
        stream.start()
        wait_until(lambda: errors)
        self.assertTrue(stream.failed)
        self.assertIn("動画を再生できません", errors[0])
        time.sleep(0.1)
        self.assertEqual(len(errors), 1)
        return stream, errors[0]

    def test_missing_file_is_told_once_while_waiting(self):
        with mock.patch.object(video, "RETRY_INTERVAL", 0.01):
            stream, reason = self.fail("/no/such/movie.mp4")
            self.assertIn("動画ファイルがありません", reason)
            stream.stop()
            stream._thread.join(5)
        self.assertFalse(stream._thread.is_alive())

    def test_missing_ffmpeg_is_one_reason_for_every_video(self):
        reasons = set()
        with mock.patch.object(video.shutil, "which", return_value=None):
            for _ in range(2):
                with tempfile.NamedTemporaryFile(suffix=".mp4") as movie:
                    stream, reason = self.fail(movie.name)
                    stream._thread.join(5)
                self.assertFalse(stream._thread.is_alive())
                reasons.add(reason)
        reason, = reasons
        self.assertIn("ffmpeg が見つかりません", reason)


def wait_until(done, seconds=20):
    until = time.monotonic() + seconds
    while not done():
        if time.monotonic() > until:
            raise AssertionError("時間内に終わらない")
        time.sleep(0.01)


@unittest.skipUnless(FFMPEG, "ffmpeg が無い環境では飛ばす")
class DecodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "tiny.mp4"
        make_tiny_video(self.path, rate=10, size="64x48")

    def play(self, frames, box=(64, 48), **options):
        errors = []
        stream = video.VideoStream(
            self.path, box, on_error=errors.append, **options)
        stream.start()
        self.addCleanup(stream._thread.join, 10)
        self.addCleanup(stream.stop)
        found, until = [], time.monotonic() + 20
        while len(found) < frames and time.monotonic() < until:
            # 時計を進めて、待たずに続きを受け取る。
            frame = stream.frame(float("inf") if stream.due else 0.0)
            if frame is None:
                time.sleep(0.01)
            else:
                found.append(frame)
        self.assertEqual(errors, [])
        self.assertEqual(len(found), frames)
        return stream, found

    def test_plays_past_the_end(self):
        # 1 秒で 10 コマの動画から、2 周目の分まで続けて受け取れる。
        stream, frames = self.play(25)
        self.assertAlmostEqual(stream._gap, 0.1)
        blue, green, red = frames[-1].data[:3]
        self.assertGreater(red, 200)
        self.assertLess(max(blue, green), 40)
        self.assertLessEqual(stream._frames.qsize(), video.QUEUED)
        stream.stop()
        stream._thread.join(10)
        self.assertFalse(stream._thread.is_alive())

    def test_large_video_is_shrunk_to_cover_the_screen(self):
        make_tiny_video(self.path, size="640x360")
        _stream, frames = self.play(1, box=(100, 100))
        self.assertEqual(frames[0].height, 100)
        self.assertGreaterEqual(frames[0].width, 100)

    def test_size_of_a_frame_is_bounded_whatever_its_shape(self):
        limit = 40_000
        with mock.patch.object(video, "LARGEST", limit):
            for size, box in (("360x640", (640, 360)), ("360x640", (360, 640)),
                              ("640x360", (640, 360)), ("120x900", (640, 360))):
                with self.subTest(size=size, box=box):
                    make_tiny_video(self.path, size=size)
                    _stream, (frame,) = self.play(1, box=box)
                    width, height = map(int, size.split("x"))
                    self.assertLessEqual(frame.width * frame.height, limit * 1.02)
                    self.assertGreater(frame.width * frame.height, limit * 0.95)
                    self.assertAlmostEqual(
                        frame.width / frame.height, width / height, delta=0.02)

    def test_file_that_appears_later_is_played(self):
        waiting = self.path.with_name("later.mp4")
        errors = []
        with mock.patch.object(video, "RETRY_INTERVAL", 0.05):
            stream = video.VideoStream(waiting, (64, 48), on_error=errors.append)
            self.addCleanup(stream._thread.join, 10)
            self.addCleanup(stream.stop)
            stream.start()
            wait_until(lambda: errors)
            self.path.rename(waiting)
            wait_until(lambda: stream.frame(0.0) is not None)
        self.assertFalse(stream.failed)
        self.assertEqual(len(errors), 1)

    def test_small_video_keeps_its_size_and_rate_can_be_limited(self):
        stream, frames = self.play(1, box=(1920, 1080), fps=5)
        self.assertEqual((frames[0].width, frames[0].height), (64, 48))
        self.assertAlmostEqual(stream._gap, 0.2)

    def test_broken_file(self):
        self.path.write_bytes(b"not a movie" * 100)
        errors = []
        stream = video.VideoStream(
            self.path, (64, 48), on_error=errors.append)
        stream.start()
        stream._thread.join(20)
        self.assertEqual(len(errors), 1)
        self.assertTrue(stream.failed)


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
        # 枚数を決めなければ、動画そのままの速さで流す。
        self.assertIsNone(config_mod.video_fps(cfg))
        self.assertIsNone(config_mod.video_fps({}))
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
        self.assertIsNone(config_mod.video_fps(cfg))


if __name__ == "__main__":
    unittest.main()
