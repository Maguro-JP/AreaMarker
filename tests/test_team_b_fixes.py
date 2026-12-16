"""修正班Bの再現試験。

(1) フォトフレーム: source_folder のサブフォルダ内の画像も集めること。
(2) 動画壁紙: 複数モニタの全てを対象にすること（モックで再現）。

どちらも修正前は失敗し、修正後に合格する想定で書いている。
Windows 実機は使わない: (2) はモニタ情報と user32 をモックで差し替え、
配置計算（純粋な部分）と _attach の SetWindowPos 呼び出しだけを見る。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import livewall
from areamarker import photoframe as pf


def _touch(folder: Path, name: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"dummy")
    return path


class RecursiveCollectTest(unittest.TestCase):
    """(1) サブフォルダ内の画像が集まらないことの再現。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "photos"
        self.folder.mkdir()
        _touch(self.folder, "a.png")
        _touch(self.folder, "b.jpg")
        _touch(self.folder, "sub/inner.jpg")
        _touch(self.folder, "sub/deep/deeper.webp")
        _touch(self.folder, "sub/note.txt")
        _touch(self.folder, "sub/.secret.jpg")
        _touch(self.folder, ".hidden/hidden.jpg")

    def _relative_names(self, section):
        return [
            Path(p).relative_to(self.folder).as_posix()
            for p in pf.collect_images(section)
        ]

    def test_subfolder_images_are_collected(self):
        section = {"source_folder": str(self.folder)}
        self.assertEqual(
            self._relative_names(section),
            ["a.png", "b.jpg", "sub/deep/deeper.webp", "sub/inner.jpg"],
        )

    def test_top_level_order_is_unchanged_prefix(self):
        # 直下の画像同士の名前順（従来の決まり）は壊さない。
        section = {"source_folder": str(self.folder)}
        names = [Path(p).name for p in pf.collect_images(section)]
        self.assertEqual(names[:2], ["a.png", "b.jpg"])

    def test_non_images_and_hidden_are_still_skipped(self):
        section = {"source_folder": str(self.folder)}
        result = pf.collect_images(section)
        names = [Path(p).name for p in result]
        self.assertNotIn("note.txt", names)
        self.assertNotIn(".secret.jpg", names)
        self.assertNotIn("hidden.jpg", names)

    def test_per_image_disabled_in_subfolder_is_excluded(self):
        target = str(self.folder / "sub" / "inner.jpg")
        section = {
            "source_folder": str(self.folder),
            "per_image": {target: {"enabled": False}},
        }
        names = [Path(p).name for p in pf.collect_images(section)]
        self.assertNotIn("inner.jpg", names)
        self.assertIn("deeper.webp", names)

    def test_listed_subfolder_image_is_not_duplicated(self):
        listed = str(self.folder / "sub" / "inner.jpg")
        section = {
            "source_folder": str(self.folder),
            "images": [listed],
        }
        result = pf.collect_images(section)
        self.assertEqual(result.count(listed), 1)


class MonitorModelTest(unittest.TestCase):
    """(2) モニタ列挙と配置計算（純粋な部分）の再現。"""

    TWO = [
        {"x": 0, "y": 0, "width": 1920, "height": 1080},
        {"x": 1920, "y": 0, "width": 1920, "height": 1080},
    ]

    def test_normalize_monitors_coerces_and_drops_invalid(self):
        monitors = livewall.normalize_monitors(
            self.TWO + [(0, 1080, 1280, 720), {"x": 0, "y": 0,
                                               "width": 0, "height": 100},
                        None, "junk"]
        )
        self.assertEqual(
            monitors,
            [
                livewall.Monitor(0, 0, 1920, 1080),
                livewall.Monitor(1920, 0, 1920, 1080),
                livewall.Monitor(0, 1080, 1280, 720),
            ],
        )

    def test_virtual_screen_spans_all_monitors(self):
        monitors = livewall.normalize_monitors(self.TWO)
        self.assertEqual(
            livewall.virtual_screen_rect(monitors), (0, 0, 3840, 1080)
        )

    def test_virtual_screen_includes_negative_origin(self):
        monitors = livewall.normalize_monitors([
            {"x": -1920, "y": 0, "width": 1920, "height": 1080},
            {"x": 0, "y": 0, "width": 1920, "height": 1080},
        ])
        self.assertEqual(
            livewall.virtual_screen_rect(monitors), (-1920, 0, 3840, 1080)
        )

    def test_monitor_placements_cover_every_monitor(self):
        monitors = livewall.normalize_monitors(self.TWO)
        self.assertEqual(
            livewall.monitor_placements(monitors),
            [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)],
        )

    def test_single_monitor_matches_legacy_primary(self):
        monitors = livewall.normalize_monitors(
            [{"x": 0, "y": 0, "width": 1920, "height": 1080}]
        )
        self.assertEqual(
            livewall.virtual_screen_rect(monitors), (0, 0, 1920, 1080)
        )
        self.assertEqual(
            livewall.monitor_placements(monitors), [(0, 0, 1920, 1080)]
        )

    def test_enumerate_monitors_uses_injected_lister(self):
        monitors = livewall.enumerate_monitors(lister=lambda: self.TWO)
        self.assertEqual(len(monitors), 2)
        self.assertEqual(monitors[1], livewall.Monitor(1920, 0, 1920, 1080))

    def test_empty_monitors_have_no_rect(self):
        self.assertIsNone(livewall.virtual_screen_rect([]))
        self.assertEqual(livewall.monitor_placements([]), [])


class FakeUser32:
    """_attach が使う user32 のモック。GetSystemMetrics は主画面だけ。"""

    def __init__(self):
        self.pos_calls = []
        self.parent_calls = []

    def SetParent(self, hwnd, parent):
        self.parent_calls.append((hwnd, parent))
        return 0

    def GetWindowLongW(self, hwnd, index):
        return 0

    def SetWindowLongW(self, hwnd, index, value):
        return 0

    def GetSystemMetrics(self, index):
        return (1920, 1080)[index]

    def SetWindowPos(self, hwnd, after, x, y, width, height, flags):
        self.pos_calls.append((hwnd, after, x, y, width, height, flags))
        return True

    def IsWindow(self, hwnd):
        return True


class MultiMonitorAttachTest(unittest.TestCase):
    """(2) _attach が全モニタ分の範囲を対象にすることの再現。"""

    def _attach_with(self, monitors):
        fake = FakeUser32()
        session = livewall.LiveWallpaper("movie.mp4", monitors=monitors)
        session.hwnd = 111
        session.workerw = 222
        with mock.patch.object(livewall, "_user32", return_value=fake):
            result = session._attach()
        self.assertTrue(result.ok)
        return fake

    def test_attach_spans_both_monitors(self):
        fake = self._attach_with([
            {"x": 0, "y": 0, "width": 1920, "height": 1080},
            {"x": 1920, "y": 0, "width": 1920, "height": 1080},
        ])
        self.assertEqual(len(fake.pos_calls), 1)
        _hwnd, _after, x, y, width, height, _flags = fake.pos_calls[0]
        self.assertEqual((x, y, width, height), (0, 0, 3840, 1080))

    def test_attach_single_monitor_is_legacy_rect(self):
        fake = self._attach_with([
            {"x": 0, "y": 0, "width": 1920, "height": 1080},
        ])
        _hwnd, _after, x, y, width, height, _flags = fake.pos_calls[0]
        self.assertEqual((x, y, width, height), (0, 0, 1920, 1080))

    def test_session_cover_rect_spans_all_monitors(self):
        session = livewall.LiveWallpaper(
            "movie.mp4",
            monitors=[
                {"x": -1920, "y": 0, "width": 1920, "height": 1080},
                {"x": 0, "y": 0, "width": 1920, "height": 1080},
            ],
        )
        self.assertEqual(session.cover_rect(), (-1920, 0, 3840, 1080))


if __name__ == "__main__":
    unittest.main()
