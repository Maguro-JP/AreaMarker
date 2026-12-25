import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

from areamarker import photoframe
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
    def test_slide_stopped_halfway_is_not_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            Image.new("RGB", (4, 4)).save(Path(folder) / "a.png")
            stop = threading.Event()

            def show(_slide):
                stop.set()
                return False

            self.assertEqual(run_photoframe_cycle(
                {"source_folder": folder}, show, stop_event=stop), 0)


if __name__ == "__main__":
    unittest.main()
