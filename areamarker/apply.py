"""壁紙の設定と画面サイズの取得。

Windows では ctypes 経由で Win32 API を使う。それ以外の OS では
例外を出さず、返り値で「対応していない」ことを知らせる。
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass

# Win32 の定数
SPI_SETDESKWALLPAPER = 20
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDWININICHANGE = 0x02
SM_CXSCREEN = 0
SM_CYSCREEN = 1

# Windows 以外・取得失敗時の既定の画面サイズ
DEFAULT_SCREEN_SIZE = (1920, 1080)


@dataclass
class ApplyResult:
    """壁紙設定の結果。ok が False のとき message に理由が入る。"""

    ok: bool
    message: str


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def screen_size() -> tuple[int, int]:
    """画面の大きさ (幅, 高さ) を返す。

    Windows では GetSystemMetrics で取得する。それ以外では
    DEFAULT_SCREEN_SIZE を返す。
    """
    if not _is_windows():
        return DEFAULT_SCREEN_SIZE
    user32 = ctypes.windll.user32
    width = int(user32.GetSystemMetrics(SM_CXSCREEN))
    height = int(user32.GetSystemMetrics(SM_CYSCREEN))
    if width <= 0 or height <= 0:
        return DEFAULT_SCREEN_SIZE
    return (width, height)


def set_wallpaper(image_path) -> ApplyResult:
    """画像をデスクトップの壁紙に設定する。

    Windows 以外では例外にせず、ApplyResult(ok=False) で
    対応していない旨を知らせる。
    """
    if not _is_windows():
        return ApplyResult(
            False,
            f"この OS ({sys.platform}) では壁紙の設定に対応していません",
        )
    path = os.path.abspath(os.fspath(image_path))
    if not os.path.isfile(path):
        return ApplyResult(False, f"画像ファイルが見つかりません: {path}")
    flags = SPIF_UPDATEINIFILE | SPIF_SENDWININICHANGE
    ok = ctypes.windll.user32.SystemParametersInfoW(
        SPI_SETDESKWALLPAPER, 0, path, flags
    )
    if ok:
        return ApplyResult(True, f"壁紙を設定しました: {path}")
    code = ctypes.get_last_error()
    return ApplyResult(
        False, f"壁紙の設定に失敗しました (エラー {code}): {path}"
    )
