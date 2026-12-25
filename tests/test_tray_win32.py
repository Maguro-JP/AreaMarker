"""Exercise the production tray callback with simulated Win64 API values."""

import ctypes
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from areamarker import tray


class Api:
    """Model ctypes' integer defaults unless function signatures are bound."""

    def __init__(self, func):
        self.func = func
        self.restype = ctypes.c_int
        self.argtypes = None

    def __call__(self, *args):
        if self.argtypes is None:
            args = tuple(ctypes.c_int(x).value if isinstance(x, int) else x for x in args)
        result = self.func(*args)
        if result is not None and self.restype is ctypes.c_int:
            return ctypes.c_int(result).value
        return result


class Library:
    def __init__(self, **handlers):
        self.handlers = handlers

    def __getattr__(self, name):
        api = Api(self.handlers.get(name, lambda *_: 1))
        setattr(self, name, api)
        return api


class TrayWin64Test(unittest.TestCase):
    def run_popup(self, *, append_fails=False, command=tray.MENU_OPEN_SETTINGS, wide_window=False, watching=None,
                  event=tray._WM_RBUTTONUP, before_popup=None,
                  handlers=None, icon_results=(), **options):
        hwnd, module, icon = (0x123400000012, 0x234500000056, 0x678900000078) if wide_window else (0x12, 0x56, 0x78)
        menu = 0x567800000034
        wndproc = []
        added, destroyed, posted, errors, selected = [], [], [], [], []
        self.notified = []
        self.timers = []
        icon_results = iter(icon_results)
        pending = iter((1, 0))

        def register(ptr):
            wndproc.append(ctypes.cast(ptr._obj.lpfnWndProc, callback_type))
            return 1

        def append(handle, flags, item, label):
            if handle != menu or append_fails:
                return 0
            added.append((item, label))
            return 1

        def track(handle, flags, x, y, reserved, owner, rect):
            return command if handle == menu and owner == hwnd and len(added) == 4 else 0

        def dispatch(_):
            if before_popup is not None:
                wndproc[0](hwnd, before_popup, 0, 0)
            wndproc[0](hwnd, tray._CALLBACK_MESSAGE, 0, event)
            return 0

        callback_type = ctypes.CFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
            ctypes.c_size_t, ctypes.c_ssize_t,
        )
        def notify(action, ptr):
            self.assertEqual(ptr._obj.hWnd, hwnd)
            self.assertEqual(ptr._obj.hIcon, icon)
            self.notified.append(action)
            return next(icon_results, 1)

        user = Library(
            RegisterClassW=register,
            RegisterWindowMessageW=lambda _: 0xC123,
            CreateWindowExW=lambda *a: hwnd if a[-2] == module else 0,
            CreatePopupMenu=lambda: menu,
            AppendMenuW=append,
            TrackPopupMenu=track,
            DestroyMenu=lambda h: destroyed.append(h) or 1,
            PostMessageW=lambda *a: posted.append(a) or 1,
            SetTimer=lambda *a: self.timers.append("set") or 1,
            KillTimer=lambda *a: self.timers.append("kill") or 1,
            LoadImageW=lambda *a: icon,
            LoadIconW=lambda *a: icon,
            GetMessageW=lambda *a: next(pending),
            DispatchMessageW=dispatch,
            MessageBoxW=lambda *a: errors.append(a) or 1,
        )
        dlls = {"user32": user,
                "kernel32": Library(GetModuleHandleW=lambda _: module),
                "shell32": Library(Shell_NotifyIconW=notify)}
        with (
            patch.object(tray, "_is_windows", return_value=True),
            patch.object(ctypes, "WinDLL", side_effect=lambda name, **_: dlls[name], create=True),
            patch.object(ctypes, "windll", SimpleNamespace(**dlls), create=True),
            patch.object(ctypes, "WINFUNCTYPE", create=True) as winfun,
            patch.object(ctypes, "get_last_error", return_value=0, create=True),
        ):
            # Keep the callback thunk alive just as run_tray does.
            winfun.side_effect = lambda *types: ctypes.CFUNCTYPE(*types)
            result = tray.run_tray({tray.ACTION_OPEN_SETTINGS: lambda: selected.append("settings"),
                                    **(handlers or {})},
                                   watching=watching, **options)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(destroyed, [menu])
        return added, posted, errors, selected

    def test_64_bit_handles_preserved_and_settings_dispatched(self):
        added, posted, errors, selected = self.run_popup()
        self.assertEqual(added, [(x.command_id, x.label) for x in tray.build_menu(False)])
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][1], 0)
        self.assertEqual(errors, [])
        self.assertEqual(selected, ["settings"])

    def test_popup_reads_authoritative_running_state(self):
        added, _, errors, _ = self.run_popup(watching=lambda: True)
        self.assertEqual(added, [(x.command_id, x.label) for x in tray.build_menu(True)])
        self.assertEqual(errors, [])

    def test_left_click_opens_the_same_menu(self):
        _, _, errors, selected = self.run_popup(event=tray._WM_LBUTTONUP)
        self.assertEqual(errors, [])
        self.assertEqual(selected, ["settings"])

    def test_menu_uses_activity_name(self):
        added, _, _, _ = self.run_popup(watching=lambda: True, activity=lambda: "泡の再生")
        self.assertIn("泡の再生を停止", [label for _, label in added])

    def test_icon_is_registered_again_after_explorer_restart(self):
        self.run_popup(before_popup=0xC123)
        self.assertEqual(self.notified, [tray._NIM_ADD, tray._NIM_ADD, tray._NIM_DELETE])

    def test_icon_is_retried_while_the_taskbar_is_not_ready(self):
        _, _, errors, selected = self.run_popup(
            icon_results=(0, 0), before_popup=tray._WM_TIMER)
        self.assertEqual(self.notified, [tray._NIM_ADD, tray._NIM_MODIFY,
                                         tray._NIM_ADD, tray._NIM_DELETE])
        self.assertEqual(self.timers, ["set", "kill"])
        self.assertEqual(errors, [])
        self.assertEqual(selected, ["settings"])

    def test_icon_added_despite_a_reported_failure_is_not_retried(self):
        self.run_popup(icon_results=(0, 1))
        self.assertEqual(self.notified, [tray._NIM_ADD, tray._NIM_MODIFY,
                                         tray._NIM_DELETE])
        self.assertEqual(self.timers, ["kill"])

    def test_ready_failure_is_visible_and_tray_keeps_running(self):
        def on_ready():
            self.assertEqual(self.notified, [tray._NIM_ADD])
            raise RuntimeError("開始できません")

        _, _, errors, selected = self.run_popup(on_ready=on_ready)
        self.assertEqual([e[1] for e in errors], ["開始できません"])
        self.assertEqual(selected, ["settings"])

    def test_quit_ends_the_loop_unless_the_handler_refuses(self):
        def refuse():
            raise RuntimeError("設定画面を閉じてから終了してください。")

        def ends(posted):
            return tray._WM_DESTROY in [message for _, message, _, _ in posted]

        _, posted, errors, _ = self.run_popup(command=tray.MENU_QUIT)
        self.assertTrue(ends(posted))
        self.assertEqual(errors, [])
        _, posted, errors, _ = self.run_popup(
            command=tray.MENU_QUIT, handlers={tray.ACTION_QUIT: refuse})
        self.assertFalse(ends(posted))
        self.assertEqual([e[1] for e in errors],
                         ["設定画面を閉じてから終了してください。"])

    def test_wide_module_window_and_icon_handles_preserved(self):
        added, _, errors, selected = self.run_popup(wide_window=True)
        self.assertEqual(len(added), 4)
        self.assertEqual(errors, [])
        self.assertEqual(selected, ["settings"])

    def test_append_failure_is_visible_and_no_command_runs(self):
        added, posted, errors, selected = self.run_popup(append_fails=True)
        self.assertEqual(added, [])
        self.assertEqual(posted, [])
        self.assertEqual(selected, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("追加できません", errors[0][1])

    def test_cancel_never_dispatches(self):
        _, _, errors, selected = self.run_popup(command=0)
        self.assertEqual(errors, [])
        self.assertEqual(selected, [])

    def single_instance(self, handle, error):
        closed = []
        kernel = Library(CreateMutexW=lambda *a: handle,
                         CloseHandle=lambda h: closed.append(h) or 1)
        with (
            patch.object(tray, "_is_windows", return_value=True),
            patch.object(ctypes, "WinDLL", return_value=kernel, create=True),
            patch.object(ctypes, "set_last_error", create=True),
            patch.object(ctypes, "get_last_error", return_value=error, create=True),
            tray.single_instance() as first,
        ):
            self.assertEqual(closed, [])
        return first, closed

    def test_second_instance_is_detected(self):
        wide = 0x123400000012
        self.assertEqual(self.single_instance(wide, 0), (True, [wide]))
        self.assertEqual(self.single_instance(wide, 183), (False, [wide]))
        # An elevated first instance: the mutex exists but cannot be opened.
        self.assertEqual(self.single_instance(None, 5), (False, []))

    @unittest.skipUnless(tray._is_windows(), "Windows native HMENU test")
    def test_native_menu_has_expected_items(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        tray._bind_user32(user32)
        user32.GetMenuItemCount.argtypes = [ctypes.c_void_p]
        user32.GetMenuItemCount.restype = ctypes.c_int
        user32.GetMenuItemID.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetMenuItemID.restype = ctypes.c_uint
        menu = tray._create_menu(user32, False)
        try:
            self.assertEqual(user32.GetMenuItemCount(menu), 4)
            self.assertEqual([user32.GetMenuItemID(menu, i) for i in range(4)],
                             [x.command_id for x in tray.build_menu(False)])
        finally:
            user32.DestroyMenu(menu)
