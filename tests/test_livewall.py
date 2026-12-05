"""livewall.py の試験。

Windows 実機でしか動かない経路（WorkerW への付け込み、mpv の
埋め込み、GDI 描画）はここでは実行しない。試験するのは純粋な部分
（探索手順の分岐、候補の選択、再生手段の決定、フレーム番号）と、
Windows 以外では例外なく「対応していません」が返ること。
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import livewall


class MessageVariantsTest(unittest.TestCase):
    def test_classic_first_then_raised(self):
        variants = livewall.message_variants()
        self.assertEqual(variants[0], ("classic", 0, 0))
        self.assertEqual(variants[1], ("raised", 0xD, 0x1))

    def test_message_number(self):
        self.assertEqual(livewall.WM_SPAWN_WORKERW, 0x052C)


class FindCandidatesClassicTest(unittest.TestCase):
    def test_workerw_after_defview_host(self):
        top = [
            (100, "Progman", True),
            (200, "WorkerW", False),
            (300, "Shell_TrayWnd", False),
        ]
        candidates = livewall.find_candidates(top, [])
        self.assertEqual(candidates["classic"], 200)

    def test_workerw_before_defview_host_is_not_chosen(self):
        top = [
            (200, "WorkerW", False),
            (100, "Progman", True),
        ]
        candidates = livewall.find_candidates(top, [])
        self.assertIsNone(candidates["classic"])

    def test_first_workerw_after_host_wins(self):
        top = [
            (100, "Progman", True),
            (200, "WorkerW", False),
            (201, "WorkerW", False),
        ]
        candidates = livewall.find_candidates(top, [])
        self.assertEqual(candidates["classic"], 200)

    def test_no_defview_host_no_candidate(self):
        top = [(200, "WorkerW", False)]
        candidates = livewall.find_candidates(top, [])
        self.assertIsNone(candidates["classic"])

    def test_empty_input(self):
        candidates = livewall.find_candidates([], [])
        self.assertEqual(candidates, {"classic": None, "raised": None})
        candidates = livewall.find_candidates(None, None)
        self.assertEqual(candidates, {"classic": None, "raised": None})


class FindCandidatesRaisedTest(unittest.TestCase):
    def test_workerw_child_of_progman(self):
        children = [
            (110, "SHELLDLL_DefView", False),
            (120, "WorkerW", False),
        ]
        candidates = livewall.find_candidates([], children)
        self.assertEqual(candidates["raised"], 120)

    def test_workerw_with_defview_is_not_chosen(self):
        children = [
            (110, "SHELLDLL_DefView", False),
            (120, "WorkerW", True),
            (121, "WorkerW", False),
        ]
        candidates = livewall.find_candidates([], children)
        self.assertEqual(candidates["raised"], 121)

    def test_no_defview_child_of_progman_no_raised(self):
        children = [(120, "WorkerW", False)]
        candidates = livewall.find_candidates([], children)
        self.assertIsNone(candidates["raised"])


class ChooseWorkerwTest(unittest.TestCase):
    def test_prefer_classic(self):
        candidates = {"classic": 200, "raised": 120}
        self.assertEqual(
            livewall.choose_workerw(candidates, "classic"),
            ("classic", 200),
        )

    def test_prefer_raised(self):
        candidates = {"classic": 200, "raised": 120}
        self.assertEqual(
            livewall.choose_workerw(candidates, "raised"),
            ("raised", 120),
        )

    def test_falls_back_to_the_other(self):
        candidates = {"classic": None, "raised": 120}
        self.assertEqual(
            livewall.choose_workerw(candidates, "classic"),
            ("raised", 120),
        )

    def test_none_when_no_candidates(self):
        candidates = {"classic": None, "raised": None}
        self.assertEqual(
            livewall.choose_workerw(candidates, "raised"), (None, None)
        )


class ChooseBackendTest(unittest.TestCase):
    def test_mpv_wins(self):
        backend, reason = livewall.choose_backend("/usr/bin/mpv", True)
        self.assertEqual(backend, "mpv")
        self.assertEqual(reason, "")

    def test_frames_when_no_mpv_but_ffmpeg(self):
        backend, _reason = livewall.choose_backend(None, True)
        self.assertEqual(backend, "frames")

    def test_none_when_neither(self):
        backend, reason = livewall.choose_backend(None, False)
        self.assertIsNone(backend)
        self.assertTrue(reason)


class FrameIndexAtTest(unittest.TestCase):
    def test_advances_and_wraps(self):
        self.assertEqual(livewall.frame_index_at(0.0, 0.1, 30), 0)
        self.assertEqual(livewall.frame_index_at(0.25, 0.1, 30), 2)
        self.assertEqual(livewall.frame_index_at(3.05, 0.1, 30), 0)
        self.assertEqual(livewall.frame_index_at(3.15, 0.1, 30), 1)

    def test_invalid_inputs_give_zero(self):
        self.assertEqual(livewall.frame_index_at(1.0, 0.1, 0), 0)
        self.assertEqual(livewall.frame_index_at(1.0, 0, 30), 0)
        self.assertEqual(livewall.frame_index_at(-1.0, 0.1, 30), 0)


class NonWindowsTest(unittest.TestCase):
    """Windows 以外では例外なく ok=False が返ること。"""

    def setUp(self):
        if livewall._is_windows():
            self.skipTest("Windows ではこの試験は対象外")

    def test_find_workerw_returns_none(self):
        self.assertEqual(livewall.find_workerw(), (None, None))

    def test_start_returns_not_supported(self):
        session = livewall.LiveWallpaper("movie.mp4")
        result = session.start()
        self.assertFalse(result.ok)
        self.assertIn("対応していません", result.message)

    def test_start_live_wallpaper_returns_result(self):
        result = livewall.start_live_wallpaper("movie.mp4")
        self.assertIsInstance(result, livewall.LiveResult)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
