from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from areamarker.photoframe_player import load_slide_image, run_photoframe_cycle


class UnreadableSlideTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.first, self.bad, self.last = [root / f"{name}.png" for name in ("a", "b", "c")]
        self.bad.write_bytes(b"not an image")
        Image.new("RGB", (30, 12), "red").save(self.first)
        Image.new("RGB", (30, 12), "blue").save(self.last)

    def play(self, paths, apply_slide, **kwargs):
        return run_photoframe_cycle(
            {"images": [str(p) for p in paths], "transition": "cut", "fit": "contain"},
            lambda slide: load_slide_image(slide, (30, 30)),
            apply_slide,
            sleep_fn=lambda _: None,
            **kwargs,
        )

    def test_valid_slides_survive_unreadable_middle(self):
        shown = []
        with self.assertLogs("areamarker.photoframe_player", level="WARNING") as logs:
            count = self.play(
                [self.first, self.bad, self.last],
                lambda image, frames: shown.append(image.getpixel((15, 15))),
                max_slides=2,
            )
        self.assertEqual(count, 2)
        self.assertEqual(shown, [(255, 0, 0), (0, 0, 255)])
        self.assertIn(self.bad.name, logs.output[0])

    def test_all_unreadable_return_without_waiting(self):
        second_bad = self.last
        second_bad.write_bytes(b"still not an image")
        with self.assertLogs("areamarker.photoframe_player", level="WARNING") as logs:
            self.assertEqual(self.play([self.bad, second_bad], lambda *args: self.fail()), 0)
        self.assertEqual(len(logs.output), 2)

    def test_wallpaper_apply_failure_still_propagates(self):
        def failed_apply(*args):
            raise OSError("wallpaper write failed")
        with self.assertRaisesRegex(OSError, "wallpaper write failed"):
            self.play([self.first], failed_apply)

    def test_rescan_drops_failed_paths_from_previous_cycle(self):
        self.last.unlink()
        root = self.first.parent
        new_bad = root / "d.png"
        new_good = root / "e.png"
        shown = []

        def apply(image, frames):
            shown.append(image.getpixel((15, 15)))
            if len(shown) == 1:
                self.first.unlink()
                self.bad.unlink()
                new_bad.write_bytes(b"broken new photo")
                Image.new("RGB", (30, 12), "blue").save(new_good)

        with self.assertLogs("areamarker.photoframe_player", level="WARNING") as logs:
            count = run_photoframe_cycle(
                {"source_folder": str(root), "order": "sequential",
                 "transition": "cut", "fit": "contain"},
                lambda slide: load_slide_image(slide, (30, 30)),
                apply, sleep_fn=lambda _: None, max_slides=2,
            )
        self.assertEqual(count, 2)
        self.assertEqual(shown, [(255, 0, 0), (0, 0, 255)])
        self.assertEqual(len(logs.output), 2)
        self.assertIn("b.png", logs.output[0])
        self.assertIn("d.png", logs.output[1])
