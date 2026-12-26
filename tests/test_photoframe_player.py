"""photoframe_player の試験: fit の整え方と再生の流れを、
画面を使わずに確かめる。
"""

import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from areamarker import photoframe_player


def _save_image(path, size, color):
    Image.new("RGB", size, color).save(path)
    return str(path)


class FitImageTest(unittest.TestCase):
    def test_cover_fills_and_crops(self):
        img = Image.new("RGB", (100, 50), (255, 0, 0))
        out = photoframe_player.fit_image(img, (40, 40), "cover")
        self.assertEqual(out.size, (40, 40))
        self.assertEqual(out.getpixel((20, 20)), (255, 0, 0))

    def test_contain_letterboxes(self):
        img = Image.new("RGB", (100, 50), (255, 0, 0))
        out = photoframe_player.fit_image(img, (40, 40), "contain")
        self.assertEqual(out.size, (40, 40))
        # 上下は地の色、中央は画像の色
        self.assertEqual(
            out.getpixel((20, 0)), photoframe_player.DEFAULT_BACKGROUND
        )
        self.assertEqual(out.getpixel((20, 20)), (255, 0, 0))

    def test_stretch_ignores_aspect(self):
        img = Image.new("RGB", (100, 50), (0, 255, 0))
        out = photoframe_player.fit_image(img, (30, 70), "stretch")
        self.assertEqual(out.size, (30, 70))
        self.assertEqual(out.getpixel((15, 35)), (0, 255, 0))

    def test_unknown_fit_falls_back_to_cover(self):
        img = Image.new("RGB", (100, 50), (0, 0, 255))
        out = photoframe_player.fit_image(img, (40, 40), "fill")
        self.assertEqual(out.size, (40, 40))

    def test_very_thin_picture_never_becomes_a_giant_one(self):
        with patch.object(Image.Image, "resize", autospec=True,
                          side_effect=Image.Image.resize) as resize:
            out = photoframe_player.fit_image(
                Image.new("RGB", (1, 5000), (255, 0, 0)), (40, 40), "cover")
        self.assertEqual(out.getpixel((20, 20)), (255, 0, 0))
        self.assertEqual([call.args[1] for call in resize.call_args_list],
                         [(40, 40)])

    def test_input_is_not_modified(self):
        img = Image.new("RGB", (100, 50), (255, 0, 0))
        photoframe_player.fit_image(img, (40, 40), "cover")
        self.assertEqual(img.size, (100, 50))


class CycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "photos"
        self.folder.mkdir()
        _save_image(self.folder / "a.png", (80, 60), (255, 0, 0))
        _save_image(self.folder / "b.png", (80, 60), (0, 255, 0))
        _save_image(self.folder / "c.png", (80, 60), (0, 0, 255))
        self.shown = []

    def cycle(self, folder=None, **options):
        options.setdefault("sleep_fn", lambda _s: None)
        return photoframe_player.run_photoframe_cycle(
            {"enabled": True, "source_folder": str(folder or self.folder),
             "interval": 5.0},
            lambda slide: self.shown.append(Path(slide.path).name),
            seed=1, **options)

    def test_cycle_shows_every_slide_in_order(self):
        waited = []
        self.assertEqual(self.cycle(max_slides=4, sleep_fn=waited.append), 4)
        self.assertEqual(self.shown, ["a.png", "b.png", "c.png", "a.png"])
        self.assertEqual(waited, [5.0] * 3)

    def test_empty_folder_shows_nothing(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertEqual(self.cycle(empty), 0)
        self.assertEqual(self.shown, [])

    def test_cycle_ends_cleanly_when_folder_is_emptied_after_last_slide(self):
        def empty_after_third_slide(_seconds):
            if len(self.shown) == 3:
                for path in self.folder.iterdir():
                    path.unlink()

        self.assertEqual(self.cycle(sleep_fn=empty_after_third_slide), 3)
        self.assertEqual(len(self.shown), 3)

    def test_stop_event_stops_cycle(self):
        stop = threading.Event()
        stop.set()
        self.assertEqual(self.cycle(stop_event=stop), 0)


class PhotoPlayerTest(unittest.TestCase):
    """別のスレッドで進む写真を、モニターの大きさで受け取れること。"""

    SIZES = ((80, 60), (60, 80))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.changed = threading.Event()
        self.errors = []

    def player(self, transitions=True, **section):
        player = photoframe_player.PhotoPlayer(
            {"enabled": True, "source_folder": str(self.folder), **section},
            self.SIZES, transitions=transitions, on_error=self.errors.append,
            on_change=self.changed.set)
        self.addCleanup(player._thread.join, 5)
        self.addCleanup(player.stop)
        player.start()
        return player

    def colors(self, player, seconds):
        """seconds の間に出てきた、(80, 60) の絵の左端の色。"""
        seen, until = [], time.monotonic() + seconds
        while time.monotonic() < until:
            self.changed.wait(0.05)
            self.changed.clear()
            for size, image in player.take().items():
                self.assertEqual(image.size, size)
                if size == self.SIZES[0]:
                    seen.append(image.getpixel((0, 0)))
        return seen

    def test_transition_is_drawn_between_two_photos(self):
        _save_image(self.folder / "a.png", (80, 60), (200, 0, 0))
        _save_image(self.folder / "b.png", (80, 60), (0, 0, 200))
        player = self.player(interval=0.2, transition="fade",
                             transition_seconds=0.4)
        seen = self.colors(player, 0.9)
        self.assertEqual(seen[0], (200, 0, 0))
        self.assertTrue(any(0 < red < 200 and 0 < blue < 200
                            for red, _green, blue in seen))
        self.assertIn((0, 0, 200), seen)
        self.assertEqual(self.errors, [])

    def test_transitions_can_be_turned_off(self):
        _save_image(self.folder / "a.png", (80, 60), (200, 0, 0))
        _save_image(self.folder / "b.png", (80, 60), (0, 0, 200))
        player = self.player(transitions=False, interval=0.2,
                             transition="fade", transition_seconds=0.4)
        self.assertLessEqual(set(self.colors(player, 0.7)),
                             {(200, 0, 0), (0, 0, 200)})

    def test_nothing_to_show_is_told_once(self):
        with patch.object(photoframe_player.PhotoPlayer, "RETRY_INTERVAL", 0.01):
            player = self.player()
            self.assertEqual(self.colors(player, 0.3), [])
        self.assertEqual(len(self.errors), 1)
        self.assertIn("対象画像がありません", self.errors[0])

    def test_photos_that_appear_later_are_shown(self):
        with patch.object(photoframe_player.PhotoPlayer, "RETRY_INTERVAL", 0.05):
            player = self.player()
            self.assertEqual(self.colors(player, 0.2), [])
            # 書いている途中の画像を読ませないよう、できた物を移す。
            with tempfile.TemporaryDirectory(dir=self.folder.parent) as other:
                _save_image(Path(other) / "a.png", (80, 60), (200, 0, 0))
                (Path(other) / "a.png").rename(self.folder / "a.png")
            self.assertEqual(set(self.colors(player, 1)), {(200, 0, 0)})
        self.assertEqual(len(self.errors), 1)

    def test_unreadable_photos_are_told_once(self):
        (self.folder / "a.png").write_bytes(b"not an image")
        with self.assertLogs("areamarker.photoframe_player", "WARNING"):
            self.player()._thread.join(5)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("1 枚も開けません", self.errors[0])


class SettingsVocabularyTest(unittest.TestCase):
    """設定画面の語彙（none / random / omakase / stretch）が、
    核を通して再生まで届くことを確かめる。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        _save_image(self.folder / "a.png", (80, 60), (255, 0, 0))
        _save_image(self.folder / "b.png", (80, 60), (0, 255, 0))

    def tearDown(self):
        self.tmp.cleanup()

    def test_none_becomes_cut(self):
        from areamarker.photoframe import build_playlist

        slides = build_playlist(
            {
                "source_folder": str(self.folder),
                "transition": "none",
            }
        )
        self.assertTrue(slides)
        self.assertTrue(
            all(s.transition == "cut" for s in slides)
        )

    def test_random_transition_resolves_to_concrete_names(self):
        from areamarker import photoframe

        slides = photoframe.build_playlist(
            {
                "source_folder": str(self.folder),
                "transition": "random",
            },
            rng=random.Random(3),
        )
        self.assertTrue(slides)
        for slide in slides:
            self.assertIn(slide.transition, photoframe.TRANSITION_NAMES)

    def test_stretch_fit_survives(self):
        from areamarker.photoframe import build_playlist

        slides = build_playlist(
            {"source_folder": str(self.folder), "fit": "stretch"}
        )
        self.assertTrue(slides)
        self.assertTrue(all(s.fit == "stretch" for s in slides))


if __name__ == "__main__":
    unittest.main()
