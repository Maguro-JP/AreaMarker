"""scan.py の試験。一時フォルダにダミーファイルを作って分類を確かめる。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from areamarker.scan import Item, classify, default_desktop_paths, scan_desktop


class ScanDesktopTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for name in (
            "shortcut.lnk",
            "program.exe",
            "page.url",
            "photo.png",
            "PHOTO2.JPG",
            "doc.pdf",
            "notes.txt",
            "sheet.xlsx",
            "pack.zip",
            "data.7z",
            "mystery.xyz",
            "noext",
        ):
            (self.root / name).write_bytes(b"dummy")
        (self.root / "myfolder").mkdir()
        # 除外対象
        (self.root / ".hidden").write_bytes(b"dummy")
        (self.root / "desktop.ini").write_bytes(b"dummy")

    def tearDown(self):
        self._tmp.cleanup()

    def _by_name(self):
        return {item.name: item for item in scan_desktop([self.root])}

    def test_returns_items(self):
        items = scan_desktop([self.root])
        self.assertTrue(all(isinstance(i, Item) for i in items))
        self.assertEqual(len(items), 13)

    def test_app_kinds(self):
        by_name = self._by_name()
        self.assertEqual(by_name["shortcut.lnk"].kind, "app")
        self.assertEqual(by_name["program.exe"].kind, "app")
        self.assertEqual(by_name["page.url"].kind, "app")

    def test_folder_kind(self):
        self.assertEqual(self._by_name()["myfolder"].kind, "folder")

    def test_image_kinds_case_insensitive(self):
        by_name = self._by_name()
        self.assertEqual(by_name["photo.png"].kind, "image")
        self.assertEqual(by_name["PHOTO2.JPG"].kind, "image")

    def test_document_kinds(self):
        by_name = self._by_name()
        self.assertEqual(by_name["doc.pdf"].kind, "document")
        self.assertEqual(by_name["notes.txt"].kind, "document")
        self.assertEqual(by_name["sheet.xlsx"].kind, "document")

    def test_archive_kinds(self):
        by_name = self._by_name()
        self.assertEqual(by_name["pack.zip"].kind, "archive")
        self.assertEqual(by_name["data.7z"].kind, "archive")

    def test_other_kinds(self):
        by_name = self._by_name()
        self.assertEqual(by_name["mystery.xyz"].kind, "other")
        self.assertEqual(by_name["noext"].kind, "other")

    def test_hidden_and_desktop_ini_excluded(self):
        names = {item.name for item in scan_desktop([self.root])}
        self.assertNotIn(".hidden", names)
        self.assertNotIn("desktop.ini", names)

    def test_path_is_full_path(self):
        by_name = self._by_name()
        self.assertEqual(by_name["photo.png"].path, str(self.root / "photo.png"))

    def test_missing_dir_is_skipped(self):
        self.assertEqual(scan_desktop([self.root / "does-not-exist"]), [])

    def test_classify_folder_beats_extension(self):
        folder = self.root / "looks.png"
        folder.mkdir()
        self.assertEqual(classify(folder), "folder")


class DefaultPathsTest(unittest.TestCase):
    def test_public_desktop_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            public = Path(tmp) / "Public"
            (public / "Desktop").mkdir(parents=True)
            old = os.environ.get("PUBLIC")
            os.environ["PUBLIC"] = str(public)
            try:
                paths = default_desktop_paths()
            finally:
                if old is None:
                    os.environ.pop("PUBLIC", None)
                else:
                    os.environ["PUBLIC"] = old
            self.assertIn(public / "Desktop", paths)

    def test_scan_with_no_paths_does_not_crash(self):
        # 既定の走査先が無い環境でも例外なく一覧（空でも可）を返す。
        self.assertIsInstance(scan_desktop(), list)


if __name__ == "__main__":
    unittest.main()
