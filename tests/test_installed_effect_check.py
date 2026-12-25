"""tools.installed_effect_check の、ログの読み取りと実行の守りの試験。"""
import os
import unittest
from unittest import mock

from tools import installed_effect_check as check

START = "2026-01-02 03:04:05,500 INFO areamarker.cli: 泡の再生を始めました (形式: raised)\n"


class ReadPlayTests(unittest.TestCase):
    def test_average_rate_and_form(self):
        log = START + ("2026-01-02 03:04:15,500 INFO areamarker.cli: "
                       "泡の再生を終えました (理由: None, コマ数: 500)\n")
        self.assertEqual(check.read_play(log), ("raised", 50.0, None))

    def test_reason_is_kept(self):
        log = START + ("2026-01-02 03:04:06,500 INFO areamarker.cli: "
                       "泡の再生を終えました (理由: 描画先が消えました, コマ数: 3)\n")
        self.assertEqual(check.read_play(log)[2], "描画先が消えました")

    def test_still_playing_has_no_rate(self):
        self.assertEqual(check.read_play(START), ("raised", None, None))


class StartupTests(unittest.TestCase):
    def test_only_new_entries_of_this_app_are_reported(self):
        before = {("HKEY_CURRENT_USER", "Other"): "old.exe"}
        after = {("HKEY_CURRENT_USER", "Other"): "new.exe",
                 ("HKEY_CURRENT_USER", "AreaMarker"): '"C:\\x.exe" --startup'}
        self.assertEqual(check.new_run_values(before, before), {})
        self.assertEqual(
            list(check.new_run_values(before, after)),
            [("HKEY_CURRENT_USER", "AreaMarker")])
        self.assertEqual(check.new_run_values(after, after), {})


class GuardTests(unittest.TestCase):
    def test_refuses_outside_ci(self):
        with mock.patch.dict(os.environ, {"CI": ""}), \
                mock.patch.object(check, "install") as install:
            with self.assertRaises(RuntimeError):
                check.main(["setup.exe"])
        install.assert_not_called()
