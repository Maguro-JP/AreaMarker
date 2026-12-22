"""画面の実画素と表示の拡大率（DPI）を扱う。

Windows は、DPI に対応すると宣言していないプログラムに、拡大率で割った
小さい画面の大きさを教え、描いた絵をあとから引き伸ばす。physical_pixels()
の中では、呼んだスレッドだけが本当の画素で画面を扱える。アプリ全体には
宣言しない（静止画の壁紙と設定画面の大きさを変えないため）。

Windows 以外と、この仕組みが無い古い Windows では、何もしない。
"""
from __future__ import annotations

import contextlib
import ctypes
import sys

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 と、それより古い版の同じ物。
_PER_MONITOR_CONTEXTS = (-4, -3)
_BASE_DPI = 96


def _load_user32():
    """この仕組みの関数を呼べる user32。使えなければ None。"""
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.WinDLL("user32")
    if not hasattr(user32, "SetThreadDpiAwarenessContext"):
        return None
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
    user32.GetDpiForWindow.restype = ctypes.c_uint
    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = ctypes.c_uint
    return user32


@contextlib.contextmanager
def physical_pixels():
    """この中では、呼んだスレッドの座標と大きさが実画素になる。

    抜けると元の扱いに戻す。入れ子にしてもよい。
    """
    user32 = _load_user32()
    previous = None
    if user32 is not None:
        for context in _PER_MONITOR_CONTEXTS:
            # 対応していない値なら NULL が返り、スレッドの扱いは変わらない。
            previous = user32.SetThreadDpiAwarenessContext(context)
            if previous:
                break
    try:
        yield
    finally:
        if previous:
            user32.SetThreadDpiAwarenessContext(previous)


def desktop_scale() -> float:
    """デスクトップの拡大率を返す（100% は 1.0、150% は 1.5）。

    アイコンの間隔は Explorer が決めるので、Explorer の窓（Progman）の
    DPI を先に見る。分からないときは Windows 全体の DPI、それも駄目なら
    1.0 とする。
    """
    user32 = _load_user32()
    if user32 is None:
        return 1.0
    progman = user32.FindWindowW("Progman", None)
    dpi = user32.GetDpiForWindow(progman) if progman else 0
    if not dpi:
        with physical_pixels():
            dpi = user32.GetDpiForSystem()
    return dpi / _BASE_DPI if dpi else 1.0
