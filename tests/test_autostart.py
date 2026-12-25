"""areamarker.autostart（スタートアップの登録）の試験。"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from areamarker import autostart

ROOT = Path(__file__).resolve().parents[1]
COMMAND = '"C:\\Program Files\\AreaMarker\\AreaMarker.exe" --installed --startup'
RUN = (autostart.RUN_KEY, "AreaMarker")
APPROVED = (autostart.APPROVED_KEY, "AreaMarker")


class FakeRegistry:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def read(self, key, name):
        return self.values.get((key, name))

    def write(self, key, name, text):
        self.values[key, name] = text

    def delete(self, key, name):
        self.values.pop((key, name), None)


class RegistrationTest(unittest.TestCase):
    def test_reading_the_state_writes_nothing(self):
        registry = FakeRegistry()
        self.assertEqual(autostart.query(COMMAND, registry), autostart.OFF)
        self.assertEqual(registry.values, {})

    def test_enable_and_disable_touch_only_our_value(self):
        other = {(autostart.RUN_KEY, "Another"): "keep"}
        registry = FakeRegistry(other)
        self.assertEqual(autostart.enable(COMMAND, registry), autostart.ON)
        self.assertEqual(registry.values, {**other, RUN: COMMAND})
        self.assertEqual(autostart.disable(COMMAND, registry), autostart.OFF)
        self.assertEqual(registry.values, other)
        self.assertEqual(autostart.disable(COMMAND, registry), autostart.OFF)

    def test_first_approved_byte_decides_enabled_or_disabled(self):
        for first, state in ((0x02, autostart.ON), (0x06, autostart.ON),
                             (0x03, autostart.BLOCKED), (0x07, autostart.BLOCKED)):
            with self.subTest(first=first):
                registry = FakeRegistry(
                    {RUN: COMMAND, APPROVED: bytes([first]) + bytes(11)})
                self.assertEqual(autostart.query(COMMAND, registry), state)
        registry = FakeRegistry({RUN: COMMAND, APPROVED: b""})
        self.assertEqual(autostart.query(COMMAND, registry), autostart.ON)

    def test_task_manager_choice_is_never_overwritten(self):
        blocked = b"\x03" + bytes(11)
        registry = FakeRegistry({APPROVED: blocked})
        self.assertEqual(autostart.query(COMMAND, registry), autostart.OFF)
        self.assertEqual(autostart.enable(COMMAND, registry), autostart.BLOCKED)
        self.assertEqual(registry.values, {RUN: COMMAND, APPROVED: blocked})
        autostart.disable(COMMAND, registry)
        self.assertEqual(registry.values, {APPROVED: blocked})

    def test_another_copy_is_reported_and_replaced_only_on_enable(self):
        registry = FakeRegistry({RUN: '"D:\\old\\AreaMarker.exe" --startup "D:\\old"'})
        self.assertEqual(autostart.query(COMMAND, registry), autostart.OTHER)
        self.assertEqual(autostart.enable(COMMAND, registry), autostart.ON)
        self.assertEqual(registry.values, {RUN: COMMAND})

    def test_same_program_with_other_settings_is_ours(self):
        """別のディレクトリで開いても、動かす物が同じなら自分の登録。"""
        for program in ('"D:\\a b\\AreaMarker.exe"',
                        '"C:\\py\\pythonw.exe" "D:\\src\\areamarker\\__main__.py"'):
            command = f'{program} --startup "D:\\one"'
            other = f'{program.upper()} --config "D:\\c.json" --startup "D:\\two"'
            registry = FakeRegistry({RUN: other})
            self.assertEqual(
                autostart.query(command, registry), autostart.ELSEWHERE)
            registry.values[APPROVED] = b"\x03" + bytes(11)
            self.assertEqual(
                autostart.query(command, registry), autostart.BLOCKED)
            self.assertEqual(autostart.disable(command, registry), autostart.OFF)
            self.assertNotIn(RUN, registry.values)
        one, two = ('"C:\\py\\python.exe" "D:\\%s\\__main__.py" --startup' % name
                    for name in "ab")
        self.assertEqual(
            autostart.query(one, FakeRegistry({RUN: two})), autostart.OTHER)

    def test_path_case_does_not_matter(self):
        registry = FakeRegistry({RUN: COMMAND.lower()})
        self.assertEqual(autostart.query(COMMAND, registry), autostart.ON)

    def test_command_windows_would_not_accept_is_refused(self):
        registry = FakeRegistry()
        with self.assertRaisesRegex(ValueError, "長すぎる"):
            autostart.enable("x" * 261, registry)
        self.assertEqual(registry.values, {})
        self.assertEqual(autostart.enable("x" * 260, registry), autostart.ON)

    @unittest.skipIf(sys.platform == "win32", "Windows 以外での動作")
    def test_other_systems_are_unsupported(self):
        for action in (autostart.query, autostart.enable, autostart.disable):
            self.assertEqual(action(COMMAND), autostart.UNSUPPORTED)

    @unittest.skipUnless(sys.platform == "win32", "実際のレジストリを使う")
    def test_real_registry_round_trip(self):
        import winreg

        # 利用者の Run キーは触らず、試験だけのキーで読み書きを確かめる。
        key = rf"Software\AreaMarkerTest-{uuid.uuid4().hex}"
        with patch.object(autostart, "RUN_KEY", key), \
             patch.object(autostart, "APPROVED_KEY", key + r"\Approved"):
            self.assertEqual(autostart.query(COMMAND), autostart.OFF)
            self.assertEqual(autostart.disable(COMMAND), autostart.OFF)
            try:
                self.assertEqual(autostart.enable(COMMAND), autostart.ON)
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                    self.assertEqual(winreg.QueryValueEx(handle, "AreaMarker"),
                                     (COMMAND, winreg.REG_SZ))
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                                      key + r"\Approved") as handle:
                    winreg.SetValueEx(handle, "AreaMarker", 0,
                                      winreg.REG_BINARY, b"\x03" + bytes(11))
                self.assertEqual(autostart.query(COMMAND), autostart.BLOCKED)
                self.assertEqual(autostart.disable(COMMAND), autostart.OFF)
            finally:
                for name in (key + r"\Approved", key):
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, name)
                    except FileNotFoundError:
                        pass


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="area marker ")).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)

    def frozen(self, **options):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", str(self.dir / "AreaMarker.exe")):
            return autostart.startup_command(**options)

    def test_installed(self):
        self.assertEqual(self.frozen(installed=True),
                         f'"{self.dir / "AreaMarker.exe"}" --installed --startup')

    def test_portable_carries_its_working_directory(self):
        self.assertEqual(self.frozen(),
                         f'"{self.dir / "AreaMarker.exe"}" --startup "{self.dir}"')

    def test_config_path_becomes_absolute(self):
        config = self.dir / "sub dir" / "my.json"
        for installed, flag in ((False, ""), (True, " --installed")):
            self.assertEqual(
                self.frozen(installed=installed,
                            config_path=os.path.join("sub dir", "my.json")),
                f'"{self.dir / "AreaMarker.exe"}"{flag} --config "{config}"'
                f' --startup "{self.dir}"')

    def test_trailing_backslash_does_not_escape_the_quote(self):
        self.assertEqual(autostart._quote("D:\\"), '"D:\\\\"')
        self.assertEqual(autostart._quote("D:\\a b"), '"D:\\a b"')

    def test_source_run_prefers_the_windowless_python(self):
        python = self.dir / "python.exe"
        main = ROOT / "areamarker" / "__main__.py"
        with patch.object(sys, "executable", str(python)):
            self.assertEqual(autostart.startup_command(),
                             f'"{python}" "{main}" --startup "{self.dir}"')
            (self.dir / "pythonw.exe").touch()
            self.assertTrue(autostart.startup_command().startswith(
                f'"{self.dir / "pythonw.exe"}" "{main}"'))

    def test_source_entry_starts_from_an_unrelated_directory(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "areamarker" / "__main__.py"), "--help"],
            cwd=self.dir, capture_output=True, timeout=60,
            env={**os.environ, "PYTHONPATH": "", "PYTHONUTF8": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"areamarker", result.stdout)


class WaitForDesktopTest(unittest.TestCase):
    def wait(self, *readings, **options):
        """readings を 1 秒ごとに返し、結果とかかった秒数を返す。"""
        now = [0.0]

        def read():
            value = readings[min(int(now[0]), len(readings) - 1)]
            if isinstance(value, Exception):
                raise value
            return value

        def sleep(seconds):
            now[0] += seconds

        return (autostart.wait_for_desktop(
            read, clock=lambda: now[0], sleep=sleep, **options), now[0])

    def test_waits_until_the_icons_stop_changing(self):
        one, two = [{"name": "a"}], [{"name": "a"}, {"name": "b"}]
        self.assertEqual(self.wait(None, OSError(), [], one, two), (True, 6.0))

    def test_empty_desktop_is_accepted_after_a_longer_wait(self):
        self.assertEqual(self.wait([]), (True, 9.0))

    def test_gives_up_when_explorer_never_appears(self):
        self.assertEqual(self.wait(None, timeout=5), (False, 5.0))


if __name__ == "__main__":
    unittest.main()
