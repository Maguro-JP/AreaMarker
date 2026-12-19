"""Start the installed shortcut entry point on an isolated Windows CI desktop."""
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import time


# Hardcoded release UI contract, never inferred from the source under test.
_EXPECTED = (
    (1001, "今すぐ作り直す"),
    (1002, "設定を開く"),
    (1003, "監視を開始"),
    (1004, "終了"),
)


class MenuBarInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("rcBar", w.RECT), ("hMenu", w.HMENU),
        ("hwndMenu", w.HWND), ("flags", w.DWORD),
    ]


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("flags", w.DWORD),
        ("hwndActive", w.HWND), ("hwndFocus", w.HWND),
        ("hwndCapture", w.HWND), ("hwndMenuOwner", w.HWND),
        ("hwndMoveSize", w.HWND), ("hwndCaret", w.HWND), ("rcCaret", w.RECT),
    ]


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD), ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class InputUnion(ctypes.Union):
    # MOUSEINPUT is the largest member on both Windows architectures.
    _fields_ = [("mi", MouseInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", InputUnion)]


def _bind_menu(user, enum_callback):
    for name, restype, args in (
        ("EnumThreadWindows", w.BOOL, (w.DWORD, enum_callback, w.LPARAM)),
        ("IsWindowVisible", w.BOOL, (w.HWND,)),
        ("GetClassNameW", ctypes.c_int, (w.HWND, w.LPWSTR, ctypes.c_int)),
        ("GetGUIThreadInfo", w.BOOL, (w.DWORD, ctypes.POINTER(GuiThreadInfo))),
        ("GetMenuBarInfo", w.BOOL, (w.HWND, w.LONG, w.LONG, ctypes.POINTER(MenuBarInfo))),
        ("GetMenuItemCount", ctypes.c_int, (w.HMENU,)),
        ("GetMenuItemID", w.UINT, (w.HMENU, ctypes.c_int)),
        ("GetMenuStringW", ctypes.c_int, (w.HMENU, w.UINT, w.LPWSTR, ctypes.c_int, w.UINT)),
        ("GetMenuItemRect", w.BOOL, (w.HWND, w.HMENU, w.UINT, ctypes.POINTER(w.RECT))),
        ("WindowFromPoint", w.HWND, (w.POINT,)),
        ("GetCursorPos", w.BOOL, (ctypes.POINTER(w.POINT),)),
        ("SetCursorPos", w.BOOL, (ctypes.c_int, ctypes.c_int)),
        ("SystemParametersInfoW", w.BOOL, (w.UINT, w.UINT, ctypes.c_void_p, w.UINT)),
        ("AllowSetForegroundWindow", w.BOOL, (w.DWORD,)),
        ("SetProcessDPIAware", w.BOOL, ()),
        ("SendInput", w.UINT, (w.UINT, ctypes.POINTER(Input), ctypes.c_int)),
    ):
        f = getattr(user, name)
        f.restype, f.argtypes = restype, args


def _center(rect):
    return w.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)


def _painted_row(image):
    # Ignore popup borders through the caller's inset. A white or dark flat
    # row cannot pass. The OS HMENU test separately checks real item text.
    counts = image.convert("L").histogram()
    total = sum(counts)
    if not total:
        return False
    dominant = max(range(256), key=counts.__getitem__)
    contrast = sum(v for i, v in enumerate(counts) if abs(i - dominant) >= 36)
    return 8 <= contrast < total // 2


def _popup(user, owner, tid, enum_callback):
    gui = GuiThreadInfo(cbSize=ctypes.sizeof(GuiThreadInfo))
    if not user.GetGUIThreadInfo(tid, ctypes.byref(gui)):
        return None
    if gui.hwndMenuOwner != owner or not gui.flags & 0x10:  # GUI_POPUPMENUMODE
        return None
    found = []

    @enum_callback
    def collect(hwnd, _):
        name = ctypes.create_unicode_buffer(64)
        if (user.IsWindowVisible(hwnd) and user.GetClassNameW(hwnd, name, len(name))
                and name.value == "#32768"):
            info = MenuBarInfo(cbSize=ctypes.sizeof(MenuBarInfo))
            if user.GetMenuBarInfo(hwnd, -4, 0, ctypes.byref(info)) and info.hMenu:  # OBJID_CLIENT
                found.append((hwnd, info.hMenu))
        return True

    user.EnumThreadWindows(tid, collect, 0)
    # The probe must not interact with any arbitrary or unowned window.
    return found[0] if len(found) == 1 else None


def _inspect_popup(user, popup, menu):
    if user.GetMenuItemCount(menu) != len(_EXPECTED):
        raise RuntimeError("Installed popup does not have four native menu items")
    rects = []
    for i, (expected_id, label) in enumerate(_EXPECTED):
        name = ctypes.create_unicode_buffer(128)
        got = user.GetMenuStringW(menu, i, name, len(name), 0x400)  # MF_BYPOSITION
        if not got or name.value != label or user.GetMenuItemID(menu, i) != expected_id:
            raise RuntimeError(f"Unexpected installed menu item {i}: {name.value!r}")
        rect = w.RECT()
        if (not user.GetMenuItemRect(None, menu, i, ctypes.byref(rect))
                or rect.right - rect.left < 64 or rect.bottom - rect.top < 14
                or (rects and rect.top < rects[-1].bottom)
                or user.WindowFromPoint(_center(rect)) != popup):
            raise RuntimeError(f"Menu item {i} is not distinctly visible on screen")
        rects.append(rect)
    return rects


def _select_exit_from_popup(user, owner, tid, process, enum_callback):
    from PIL import ImageGrab

    saved = w.POINT()
    work = w.RECT()
    if (not user.GetCursorPos(ctypes.byref(saved))
            or not user.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)):
        raise RuntimeError("BLOCKED: no interactive mouse/work area")
    anchor = _center(work)
    try:
        if not user.SetCursorPos(anchor.x, anchor.y):
            raise RuntimeError("BLOCKED: unable to move cursor on CI desktop")
        # Deliver the same callback message as the notification icon's right-up.
        # The CI probe does not click Explorer's taskbar icon or its overflow UI.
        user.AllowSetForegroundWindow(process.pid)
        if not user.PostMessageW(owner, 0x8001, 1, 0x0205):
            raise ctypes.WinError(ctypes.get_last_error())
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Installed process exited before showing its tray menu")
            pair = _popup(user, owner, tid, enum_callback)
            if pair:
                break
            time.sleep(.03)
        else:
            raise RuntimeError("Installed tray did not show an owned native popup")
        popup, menu = pair
        rects = _inspect_popup(user, popup, menu)
        # Allow native show animation to settle. Fail on a blank-looking menu,
        # not just wrong labels in app source or an unrendered HMENU.
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if any(user.WindowFromPoint(_center(r)) != popup for r in rects):
                raise RuntimeError("Native popup closed or was obscured before capture")
            if all(_painted_row(ImageGrab.grab(
                bbox=(r.left + 28, r.top + 3, r.right - 8, r.bottom - 3),
                all_screens=True,
            )) for r in rects):
                break
            time.sleep(.04)
        else:
            raise RuntimeError("Installed native popup has a blank-looking menu row")
        target = _center(rects[-1])
        if not user.SetCursorPos(target.x, target.y) or user.WindowFromPoint(target) != popup:
            raise RuntimeError("The installed popup's Exit row cannot receive input")
        events = (Input * 2)(
            Input(type=0, u=InputUnion(mi=MouseInput(dwFlags=0x0002))),  # LEFTDOWN
            Input(type=0, u=InputUnion(mi=MouseInput(dwFlags=0x0004))),  # LEFTUP
        )
        if user.SendInput(len(events), events, ctypes.sizeof(Input)) != len(events):
            raise RuntimeError("BLOCKED: Windows could not deliver native menu selection")
        if process.wait(timeout=8) != 0:
            raise RuntimeError(f"Installed popup Exit failed: {process.returncode}")
    finally:
        user.SetCursorPos(saved.x, saved.y)


def main(exe: Path) -> None:
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise RuntimeError("Only run on an isolated Windows CI runner")
    exe = exe.resolve(strict=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.FindWindowW.argtypes = (w.LPCWSTR, w.LPCWSTR)
    user.FindWindowW.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    user.GetWindowThreadProcessId.restype = w.DWORD
    user.SendMessageTimeoutW.argtypes = (
        w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    user.SendMessageTimeoutW.restype = w.LPARAM
    user.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user.PostMessageW.restype = w.BOOL
    enum_callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    _bind_menu(user, enum_callback)
    user.SetProcessDPIAware()
    if not user.FindWindowW("Progman", None):
        raise RuntimeError("BLOCKED: no interactive Explorer desktop")
    if user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker"):
        raise RuntimeError("Runner already has an AreaMarker tray process")
    with subprocess.Popen([str(exe), "--installed"], cwd=exe.parent) as process:
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Installed tray exited early: {process.returncode}")
                hwnd = user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker")
                if hwnd:
                    pid = w.DWORD()
                    tid = user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if tid and pid.value == process.pid:
                        break
                time.sleep(0.05)
            else:
                raise RuntimeError("Installed shortcut did not create its tray window")
            result = ctypes.c_size_t()
            if not user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 3000, ctypes.byref(result)):
                raise RuntimeError("Installed tray message loop is not responding")
            _select_exit_from_popup(user, hwnd, tid, process, enum_callback)
            if user.FindWindowW("AreaMarkerTrayWindow", "AreaMarker"):
                raise RuntimeError("Tray window remained after the process closed")
            print("Installed shortcut entry: native popup, four painted items and Exit selected", flush=True)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=8)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
