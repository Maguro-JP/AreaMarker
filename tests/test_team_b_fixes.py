"""フォトフレームが、フォルダーの中のフォルダーの画像も集めることの試験。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import photoframe as pf


def _touch(folder: Path, name: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"dummy")
    return path


class RecursiveCollectTest(unittest.TestCase):
    """サブフォルダ内の画像も集まること。"""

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


if __name__ == "__main__":
    unittest.main()
