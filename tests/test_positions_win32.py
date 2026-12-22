"""アイコンの位置を読む Windows の呼び出しの型を確かめる。"""
import ctypes
import inspect
import os
import re
import unittest
from unittest.mock import MagicMock

from areamarker import positions

#: 32bit に収まらない番地。64bit の Explorer での確保先に相当する。
HIGH_ADDRESS = 0x1_2345_0000


class DeclarationTest(unittest.TestCase):
    def test_every_called_function_is_declared(self):
        user32, kernel32 = MagicMock(), MagicMock()
        positions._declare_functions(user32, kernel32)
        source = inspect.getsource(positions._read_icon_positions_windows)
        source += inspect.getsource(positions._find_desktop_listview)
        called = set(re.findall(r"(user32|kernel32)\.(\w+)\(", source))
        called.discard(("user32", "EnumWindows"))  # 小さな数とコールバックだけを渡す
        self.assertGreater(len(called), 8)
        for library, name in called:
            function = getattr(dict(user32=user32, kernel32=kernel32)[library], name)
            self.assertIsInstance(function.argtypes, list, name)

    @unittest.skipUnless(os.name == "nt", "Windows の関数を呼ぶ")
    def test_memory_above_4gb_round_trips(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        positions._declare_functions(user32, kernel32)
        process = kernel32.OpenProcess(0x0438, False, os.getpid())
        self.assertTrue(process)
        self.addCleanup(kernel32.CloseHandle, process)
        remote = kernel32.VirtualAllocEx(process, HIGH_ADDRESS, 4096, 0x3000, 0x04)
        self.assertGreater(remote or 0, 0xFFFFFFFF)
        self.addCleanup(kernel32.VirtualFreeEx, process, remote, 0, 0x8000)
        done, buffer = ctypes.c_size_t(), ctypes.create_string_buffer(4)
        self.assertTrue(kernel32.WriteProcessMemory(
            process, remote + 8, b"icon", 4, ctypes.byref(done)))
        self.assertTrue(kernel32.ReadProcessMemory(
            process, remote + 8, buffer, 4, ctypes.byref(done)))
        self.assertEqual(buffer.raw, b"icon")


if __name__ == "__main__":
    unittest.main()
