"""photoframe_player の試験: fit の整え方と再生の流れを、
実時間も壁紙設定も使わずに確かめる。
"""

import random
import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

from areamarker import photoframe_player
from areamarker.photoframe import Slide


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

    def test_input_is_not_modified(self):
        img = Image.new("RGB", (100, 50), (255, 0, 0))
        photoframe_player.fit_image(img, (40, 40), "cover")
        self.assertEqual(img.size, (100, 50))


class FramesBetweenTest(unittest.TestCase):
    def _slide(self, transition):
        return Slide(
            path="x.png", interval=1.0, transition=transition,
            transition_seconds=0.2, fit="cover",
        )

    def test_first_slide_has_no_frames(self):
        new = Image.new("RGB", (32, 32), (0, 0, 0))
        self.assertEqual(
            photoframe_player.frames_between(None, new, self._slide("fade")),
            [],
        )

    def test_cut_has_no_frames(self):
        old = Image.new("RGB", (32, 32), (255, 0, 0))
        new = Image.new("RGB", (32, 32), (0, 0, 255))
        self.assertEqual(
            photoframe_player.frames_between(old, new, self._slide("cut")),
            [],
        )

    def test_fade_makes_frames(self):
        old = Image.new("RGB", (32, 32), (255, 0, 0))
        new = Image.new("RGB", (32, 32), (0, 0, 255))
        frames = photoframe_player.frames_between(
            old, new, self._slide("fade")
        )
        self.assertGreaterEqual(len(frames), 2)


class CycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.folder = root / "photos"
        self.folder.mkdir()
        _save_image(self.folder / "a.png", (80, 60), (255, 0, 0))
        _save_image(self.folder / "b.png", (80, 60), (0, 255, 0))
        _save_image(self.folder / "c.png", (80, 60), (0, 0, 255))
        self.applied = []

    def tearDown(self):
        self.tmp.cleanup()

    def _render(self, slide):
        with Image.open(slide.path) as img:
            return img.convert("RGB").resize((80, 60))

    def _apply(self, image, frames):
        self.applied.append((image, frames))

    def test_cycle_shows_slides_with_transition_frames(self):
        section = {
            "enabled": True,
            "source_folder": str(self.folder),
            "interval": 5.0,
            "transition": "fade",
            "transition_seconds": 0.2,
        }
        shown = photoframe_player.run_photoframe_cycle(
            section, self._render, self._apply,
            sleep_fn=lambda _s: None, max_slides=3, seed=1,
        )
        self.assertEqual(shown, 3)
        self.assertEqual(len(self.applied), 3)
        # 最初の1枚は演出フレームなし、2枚目以降は fade のフレームつき
        self.assertEqual(self.applied[0][1], [])
        self.assertGreaterEqual(len(self.applied[1][1]), 2)
        self.assertGreaterEqual(len(self.applied[2][1]), 2)

    def test_cycle_with_cut_never_makes_frames(self):
        section = {
            "enabled": True,
            "source_folder": str(self.folder),
            "transition": "cut",
        }
        shown = photoframe_player.run_photoframe_cycle(
            section, self._render, self._apply,
            sleep_fn=lambda _s: None, max_slides=2, seed=1,
        )
        self.assertEqual(shown, 2)
        self.assertTrue(all(frames == [] for _img, frames in self.applied))

    def test_empty_folder_shows_nothing(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        shown = photoframe_player.run_photoframe_cycle(
            {"enabled": True, "source_folder": str(empty)},
            self._render, self._apply, sleep_fn=lambda _s: None,
        )
        self.assertEqual(shown, 0)
        self.assertEqual(self.applied, [])

    def test_cycle_ends_cleanly_when_folder_is_emptied_after_last_slide(self):
        def empty_after_third_slide(_seconds):
            if len(self.applied) == 3:
                for path in self.folder.iterdir():
                    path.unlink()

        shown = photoframe_player.run_photoframe_cycle(
            {"enabled": True, "source_folder": str(self.folder), "transition": "cut"},
            self._render, self._apply, sleep_fn=empty_after_third_slide,
        )
        self.assertEqual(shown, 3)
        self.assertEqual(len(self.applied), 3)

    def test_stop_event_stops_cycle(self):
        stop = threading.Event()
        stop.set()
        shown = photoframe_player.run_photoframe_cycle(
            {"enabled": True, "source_folder": str(self.folder)},
            self._render, self._apply, stop_event=stop,
        )
        self.assertEqual(shown, 0)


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
