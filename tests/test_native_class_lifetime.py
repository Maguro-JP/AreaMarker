import ctypes
import unittest
from unittest.mock import Mock

from areamarker import livewall


class NativeClassTest(unittest.TestCase):
    def test_registration_names_and_callback_lifetimes_are_independent(self):
        proc_type = ctypes.CFUNCTYPE(ctypes.c_int)

        class ClassInfo(ctypes.Structure):
            _fields_ = [("lpszClassName", ctypes.c_wchar_p),
                        ("lpfnWndProc", proc_type),
                        ("hInstance", ctypes.c_void_p)]

        windows = Mock()
        windows.RegisterClassExW.return_value = 1
        windows.UnregisterClassW.return_value = 1
        template = ClassInfo(hInstance=23)
        first = livewall._register_owned_class(windows, template, "Area", proc_type(lambda: 1))
        second = livewall._register_owned_class(windows, template, "Area", proc_type(lambda: 2))
        try:
            self.assertNotEqual(first, second)
            self.assertEqual(livewall._NATIVE_CLASS_CALLBACKS[first](), 1)
            self.assertEqual(livewall._NATIVE_CLASS_CALLBACKS[second](), 2)
            windows.UnregisterClassW.return_value = 0
            self.assertEqual(livewall._unregister_owned_class(windows, first), first)
            self.assertIn(first, livewall._NATIVE_CLASS_CALLBACKS)
        finally:
            windows.UnregisterClassW.return_value = 1
            self.assertIsNone(livewall._unregister_owned_class(windows, first))
            self.assertIn(second, livewall._NATIVE_CLASS_CALLBACKS)
            self.assertIsNone(livewall._unregister_owned_class(windows, second))
        self.assertNotIn(first, livewall._NATIVE_CLASS_CALLBACKS)
        self.assertNotIn(second, livewall._NATIVE_CLASS_CALLBACKS)

    def test_failed_registration_does_not_hold_callback(self):
        proc_type = ctypes.CFUNCTYPE(ctypes.c_int)

        class ClassInfo(ctypes.Structure):
            _fields_ = [("lpszClassName", ctypes.c_wchar_p),
                        ("lpfnWndProc", proc_type),
                        ("hInstance", ctypes.c_void_p)]

        windows = Mock()
        windows.RegisterClassExW.return_value = 0
        previous = dict(livewall._NATIVE_CLASS_CALLBACKS)
        result = livewall._register_owned_class(windows, ClassInfo(), "Area", proc_type(lambda: 1))
        self.assertIsNone(result)
        self.assertEqual(previous, livewall._NATIVE_CLASS_CALLBACKS)
