"""画面を実画素で扱う（DPI への対応）。

Windows は、DPI に対応すると宣言していないプログラムに、拡大率で割った
小さい画面の大きさを教え、描いた絵をあとから引き伸ばす。physical_pixels()
の中では、呼んだスレッドだけが本当の画素で画面を扱える。アプリ全体には
宣言しない（静止画の壁紙の大きさを変えないため）。

main_screen_pixels() の中で作ったウィンドウは、メインのモニターの拡大率で
くっきり描ける。拡大率の違うモニターへ移すと、Windows がちょうどよい大きさに
引き伸ばす。拡大率の変化に自分で答えない、ふつうのウィンドウに使う。

Windows 以外と、この仕組みが無い古い Windows では、何もしない。
"""
from __future__ import annotations

import contextlib
import ctypes
import sys

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 と、それより古い版の同じ物。
_PER_MONITOR_CONTEXTS = (-4, -3)
# DPI_AWARENESS_CONTEXT_SYSTEM_AWARE。
_MAIN_SCREEN_CONTEXTS = (-2,)


def _load_user32():
    """この仕組みの関数を呼べる user32。使えなければ None。"""
    if not sys.platform.startswith("win"):
        return None
    user32 = ctypes.WinDLL("user32")
    if not hasattr(user32, "SetThreadDpiAwarenessContext"):
        return None
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    return user32


def physical_pixels():
    """この中では、呼んだスレッドの座標と大きさが実画素になる。

    抜けると元の扱いに戻す。入れ子にしてもよい。
    """
    return _thread_context(_PER_MONITOR_CONTEXTS)


def main_screen_pixels():
    """この中では、呼んだスレッドがメインのモニターの画素で画面を扱う。

    抜けると元の扱いに戻す。入れ子にしてもよい。
    """
    return _thread_context(_MAIN_SCREEN_CONTEXTS)


@contextlib.contextmanager
def _thread_context(contexts):
    user32 = _load_user32()
    previous = None
    if user32 is not None:
        for context in contexts:
            # 対応していない値なら NULL が返り、スレッドの扱いは変わらない。
            previous = user32.SetThreadDpiAwarenessContext(context)
            if previous:
                break
    try:
        yield
    finally:
        if previous:
            user32.SetThreadDpiAwarenessContext(previous)
