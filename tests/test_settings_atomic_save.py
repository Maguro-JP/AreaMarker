import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from areamarker import settings


class AtomicSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "areamarker.json"
        self.path.write_text('{"video_fps": 30, "width": 1920}\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_failed_write_keeps_previous_file(self):
        before = self.path.read_text(encoding="utf-8")
        real_fdopen = os.fdopen

        def failing_fdopen(fd, *a, **k):
            handle = real_fdopen(fd, *a, **k)
            def boom(_text):
                raise OSError(27, "File too large")
            handle.write = boom
            return handle

        with mock.patch("os.fdopen", failing_fdopen):
            with self.assertRaises(OSError):
                settings._atomic_write_text(self.path, "x" * 1000)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()),
                         ["areamarker.json"])

    def test_failed_replace_keeps_previous_file(self):
        before = self.path.read_text(encoding="utf-8")
        with mock.patch("os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(OSError):
                settings._atomic_write_text(self.path, "{}")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual(len(list(self.path.parent.iterdir())), 1)

    def test_successful_write_replaces_content(self):
        settings._atomic_write_text(self.path, '{"a": 1}\n')
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"a": 1})

    def test_apply_form_reports_save_error_without_rebuild(self):
        rebuild = mock.Mock()
        with mock.patch.object(settings, "settings_from_form", return_value={}), \
             mock.patch.object(settings, "_write_settings", side_effect=OSError("disk full")):
            with self.assertRaises(settings.SettingsSaveError):
                settings.apply_form({}, self.path, rebuild=rebuild)
        rebuild.assert_not_called()


if __name__ == "__main__":
    unittest.main()
