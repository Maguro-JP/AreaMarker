"""モニターの一覧と、その並びの計算。

座標は、主モニターの左上を (0, 0) とする画面の座標で、左や上のモニターでは
負になる。Windows のモニターは、デバイス インターフェイスのパス（EDID と
つなぎ口から決まる文字列）で見分ける。このパスは再起動しても変わらず、
壁紙を読む IDesktopWallpaper も同じ物を使う。

Windows 以外では、一覧は空になる。
"""
from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from . import dpi as _dpi

_log = logging.getLogger(__name__)

_MONITORINFOF_PRIMARY = 1
_EDD_GET_DEVICE_INTERFACE_NAME = 1
_BASE_DPI = 96


@dataclass(frozen=True)
class Monitor:
    """モニター 1 台。

    id は設定ファイルのキーに使う、変わらない名前。device は「\\\\.\\DISPLAY1」の
    形の名前で、つなぎ方で変わることがある。scale は表示の拡大率（150% は 1.5）。
    work は、タスクバーを除いた範囲 (左, 上, 右, 下)。分からなければ None。
    """

    x: int
    y: int
    width: int
    height: int
    id: str = ""
    device: str = ""
    name: str = ""
    primary: bool = False
    scale: float = 1.0
    work: tuple | None = None

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def rect(self) -> tuple:
        """(左, 上, 右, 下)。"""
        return self.x, self.y, self.right, self.bottom

    @property
    def usable(self) -> tuple:
        """タスクバーを除いた範囲。分からなければ、モニターの全体。"""
        return self.work or self.rect

    @property
    def number(self) -> int:
        """Windows が付けた番号。分からなければ 0。"""
        found = re.search(r"(\d+)$", self.device)
        return int(found[1]) if found else 0

    @property
    def label(self) -> str:
        """設定画面に出す名前。例: モニター 2（DELL U2720Q、3840×2160、メイン）"""
        details = [self.name] if self.name else []
        details.append(f"{self.width}×{self.height}")
        if self.primary:
            details.append("メイン")
        return f"モニター {self.number or '?'}（{'、'.join(details)}）"


def _coerce_monitor(entry):
    """いろいろな形のモニターの情報を Monitor にそろえる。駄目なら None。

    受け付ける形: Monitor、{"x"/"left", "y"/"top", "width", "height"} の
    マッピング、(x, y, width, height) の 4 つ組。
    """
    if isinstance(entry, Monitor):
        return entry if entry.width > 0 and entry.height > 0 else None
    try:
        if isinstance(entry, Mapping):
            entry = (entry.get("x", entry.get("left")),
                     entry.get("y", entry.get("top")),
                     entry.get("width"), entry.get("height"))
        x, y, width, height = map(int, entry)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return Monitor(x, y, width, height, primary=(x, y) == (0, 0))


def normalize_monitors(entries) -> list:
    """モニターの情報の集まりを Monitor のリストにする（不正な物は除く）。"""
    monitors = (_coerce_monitor(entry) for entry in entries or ())
    return [monitor for monitor in monitors if monitor is not None]


def virtual_screen_rect(monitors):
    """全モニターを囲む矩形（仮想画面）を (x, y, 幅, 高さ) で返す。

    モニターが無ければ None。
    """
    monitors = normalize_monitors(monitors)
    if not monitors:
        return None
    left, top = min(m.x for m in monitors), min(m.y for m in monitors)
    return (left, top, max(m.right for m in monitors) - left,
            max(m.bottom for m in monitors) - top)


def home_of(rect, monitors):
    """rect（左, 上, 右, 下）が一番広く載っているモニターの番号。

    どれにも載っていなければ None。
    """
    x0, y0, x1, y1 = rect

    def overlap(index):
        m = monitors[index]
        return (max(0, min(x1, m.right) - max(x0, m.x))
                * max(0, min(y1, m.bottom) - max(y0, m.y)))

    if not monitors:
        return None
    home = max(range(len(monitors)), key=overlap)
    return home if overlap(home) > 0 else None


def list_monitors() -> list:
    """つながっているモニターを、番号の順に実画素の大きさで返す。

    読めないときと Windows 以外では空のリスト。
    """
    if not sys.platform.startswith("win"):
        return []
    try:
        with _dpi.physical_pixels():
            found = _list_monitors_windows()
    except Exception as exc:
        _log.warning("モニターの一覧を読めませんでした: %s", exc)
        return []
    return sorted(found, key=lambda monitor: (monitor.number, monitor.device))


def _list_monitors_windows() -> list:
    import ctypes
    from ctypes import wintypes as w

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT),
                    ("rcWork", w.RECT), ("dwFlags", w.DWORD),
                    ("szDevice", w.WCHAR * 32)]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("DeviceName", w.WCHAR * 32),
                    ("DeviceString", w.WCHAR * 128), ("StateFlags", w.DWORD),
                    ("DeviceID", w.WCHAR * 128), ("DeviceKey", w.WCHAR * 128)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(
        w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [
        w.HDC, ctypes.c_void_p, callback, w.LPARAM]
    user32.EnumDisplayMonitors.restype = w.BOOL
    user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = w.BOOL
    user32.EnumDisplayDevicesW.argtypes = [
        w.LPCWSTR, w.DWORD, ctypes.c_void_p, w.DWORD]
    user32.EnumDisplayDevicesW.restype = w.BOOL
    handles = []

    def collect(handle, _hdc, _rect, _lparam):
        handles.append(handle)
        return True

    user32.EnumDisplayMonitors(None, None, callback(collect), 0)
    monitors = []
    for handle in handles:
        info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
        if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            continue            # 数えている間に外された
        screen = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
        user32.EnumDisplayDevicesW(info.szDevice, 0, ctypes.byref(screen),
                                   _EDD_GET_DEVICE_INTERFACE_NAME)
        rect = info.rcMonitor
        monitors.append(Monitor(
            rect.left, rect.top, rect.right - rect.left,
            rect.bottom - rect.top, id=screen.DeviceID or info.szDevice,
            device=info.szDevice, name=screen.DeviceString,
            primary=bool(info.dwFlags & _MONITORINFOF_PRIMARY),
            scale=_monitor_scale(handle),
            work=(info.rcWork.left, info.rcWork.top,
                  info.rcWork.right, info.rcWork.bottom)))
    return normalize_monitors(monitors)


def _monitor_scale(handle) -> float:
    """モニターの拡大率。Windows 8.1 より前など、分からないときは 1。"""
    import ctypes
    from ctypes import wintypes as w

    across, down = w.UINT(), w.UINT()
    try:
        read = ctypes.WinDLL("shcore").GetDpiForMonitor
        read.argtypes = [w.HMONITOR, ctypes.c_int, ctypes.POINTER(w.UINT),
                         ctypes.POINTER(w.UINT)]
        read.restype = ctypes.c_long
        result = read(handle, 0, ctypes.byref(across), ctypes.byref(down))
    except (OSError, AttributeError):
        return 1.0
    return across.value / _BASE_DPI if result == 0 and across.value else 1.0
