import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from areamarker import cli, photoframe
from areamarker.photoframe_player import run_photoframe_cycle


class PathIdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.album = Path(tmp.name) / "album"
        self.album.mkdir()
        self.photo = self.album / "photo.png"
        Image.new("RGB", (4, 4)).save(self.photo)
        self.alias = str(self.album / ".." / "album" / "photo.png")

    def test_alias_is_not_duplicated(self):
        section = {"source_folder": str(self.album), "images": [self.alias]}
        self.assertEqual(photoframe.collect_images(section), [str(self.photo)])

    def test_disabled_photo_is_not_played_via_alias(self):
        section = {"source_folder": str(self.album), "images": [self.alias],
                   "per_image": {str(self.photo): {"enabled": False}}}
        self.assertEqual(photoframe.collect_images(section), [])

    def test_disabled_by_alias_key(self):
        section = {"images": [str(self.photo)],
                   "per_image": {self.alias: {"enabled": False}}}
        self.assertEqual(photoframe.collect_images(section), [])


class StopDuringSlideTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        Image.new("RGB", (4, 4)).save(self.dir / "a.png")
        self.section = {"source_folder": str(self.dir)}

    def test_stop_during_render_skips_apply(self):
        stop = threading.Event()
        apply = mock.Mock(return_value=True)

        def render(_slide):
            stop.set()
            return Image.new("RGB", (4, 4))

        shown = run_photoframe_cycle(self.section, render, apply, stop_event=stop)
        self.assertEqual(shown, 0)
        apply.assert_not_called()

    def test_apply_slide_stops_between_frames(self):
        stop = threading.Event()
        calls = []

        def fake_set(path):
            calls.append(Path(path).name)
            stop.set()
            return mock.Mock(ok=True)

        cfg = {"output": str(self.dir / "out.png")}
        frames = [Image.new("RGB", (4, 4)) for _ in range(3)]
        with mock.patch.object(cli, "set_wallpaper", fake_set), \
             mock.patch.object(cli, "animation_enabled", return_value=True), \
             mock.patch.object(cli.time, "sleep"):
            result = cli._apply_slide(Image.new("RGB", (4, 4)), frames, cfg, stop)
        self.assertIsNone(result)
        # Remaining frames are skipped; the final image replaces the blend.
        self.assertEqual(calls, ["frame_000.png", "out.png"])

    def test_apply_slide_not_started_when_already_stopped(self):
        stop = threading.Event()
        stop.set()
        with mock.patch.object(cli, "set_wallpaper") as setter:
            self.assertIsNone(cli._apply_slide(Image.new("RGB", (4, 4)), [], {}, stop))
        setter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
