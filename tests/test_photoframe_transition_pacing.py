from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from areamarker import cli


class PhotoFrameTransitionPacing(unittest.TestCase):
    def play(self, delay, *, stop_after_first=False, stopped=False):
        elapsed = [0.0]
        shown, final = [], []
        event = Event()
        if stopped:
            event.set()

        def advance(seconds):
            elapsed[0] += seconds

        def apply(path):
            shown.append(int(path.stem.split("_")[1]))
            advance(delay)
            if stop_after_first:
                event.set()

        def finish(path):
            final.append(elapsed[0])
            return "finished"

        with TemporaryDirectory() as temp:
            fake_time = SimpleNamespace(monotonic=lambda: elapsed[0], sleep=advance)
            with (
                patch.object(cli, "time", fake_time),
                patch.object(cli, "output_path", return_value=Path(temp) / "out.png"),
                patch.object(cli, "animation_enabled", return_value=True),
                patch.object(cli, "set_wallpaper", side_effect=apply),
                patch.object(cli, "_finish_slide", side_effect=finish),
            ):
                initial = SimpleNamespace(save=lambda _: None)
                frame = SimpleNamespace(save=lambda _: advance(delay))
                result = cli._apply_slide(initial, [frame] * 30, {}, event)
        return shown, final, result

    def test_no_overhead_shows_every_frame_in_order(self):
        shown, final, result = self.play(0)
        self.assertEqual(shown, list(range(30)))
        self.assertEqual(result, "finished")
        self.assertAlmostEqual(final[0], 1.0)

    def test_slow_frame_operations_do_not_add_fixed_delay(self):
        for delay, count in [(0.020, 25), (0.050, 10)]:
            with self.subTest(delay=delay):
                shown, final, result = self.play(delay)
                self.assertEqual(len(shown), count)
                self.assertEqual(shown, sorted(set(shown)))
                self.assertEqual(result, "finished")
                self.assertEqual(len(final), 1)
                self.assertAlmostEqual(final[0], 1.0)

    def test_interrupted_transition_finishes_image_once_but_reports_stop(self):
        shown, final, result = self.play(0.050, stop_after_first=True)
        self.assertEqual(shown, [0])
        self.assertEqual(len(final), 1)
        self.assertIsNone(result)

    def test_already_stopped_never_applies(self):
        self.assertEqual(self.play(0, stopped=True), ([], [], None))
