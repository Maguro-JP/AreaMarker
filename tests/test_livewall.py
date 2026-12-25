"""livewall.py の試験。

試験するのは、窓を置く場所を選ぶ純粋な部分と、Windows 以外では例外なく
「対応していません」が返ること。窓を動かす流れは test_effect_runtime.py が
確かめる。
"""

import os
import sys
import unittest

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import livewall


class SpawnMessageTest(unittest.TestCase):
    def test_message_number_and_arguments(self):
        self.assertEqual(livewall.WM_SPAWN_WORKERW, 0x052C)
        self.assertEqual(livewall.SPAWN_WORKERW_ARGS, (0xD, 0x1))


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


class ChoosePlaceTest(unittest.TestCase):
    NO_REDIRECTION = 0x00200000
    CHILDREN = [(110, "SHELLDLL_DefView", False), (120, "WorkerW", False)]
    # Progman より後ろにある、壁紙と関係のない WorkerW
    TOP = [(100, "Progman", True), (200, "WorkerW", False)]

    def test_raised_desktop_is_told_by_the_style_of_progman(self):
        place = livewall.choose_place(
            100, self.NO_REDIRECTION | 0x80, self.TOP, self.CHILDREN)
        self.assertEqual(place, livewall.DesktopPlace("raised", 100, 110))

    def test_raised_desktop_without_icons_yet_is_not_ready(self):
        self.assertIsNone(livewall.choose_place(
            100, self.NO_REDIRECTION, self.TOP, [(120, "WorkerW", False)]))

    def test_classic_desktop(self):
        top = [(300, "WorkerW", True), (200, "WorkerW", False), (100, "Progman", False)]
        self.assertEqual(livewall.choose_place(100, 0x80, top, []),
                         livewall.DesktopPlace("classic", 200))

    def test_worker_beside_the_icons_wins_over_an_unrelated_one(self):
        self.assertEqual(
            livewall.choose_place(100, 0, self.TOP, self.CHILDREN),
            livewall.DesktopPlace("classic", 120))

    def test_none_without_candidates(self):
        self.assertIsNone(livewall.choose_place(100, 0, [], []))


class NonWindowsTest(unittest.TestCase):
    """Windows 以外では例外なく ok=False が返ること。"""

    def setUp(self):
        if livewall._is_windows():
            self.skipTest("Windows ではこの試験は対象外")

    def test_find_desktop_returns_none(self):
        self.assertIsNone(livewall.find_desktop())

    def test_start_returns_not_supported(self):
        session = livewall.LiveWallpaper()
        result = session.start()
        self.assertFalse(result.ok)
        self.assertIn("対応していません", result.message)


if __name__ == "__main__":
    unittest.main()
