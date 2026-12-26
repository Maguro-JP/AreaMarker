"""利用者の Windows の壁紙を読み、同じ見た目の絵を作る。

読むだけで、壁紙の設定は変えない。まずモニターごとの壁紙を教える
IDesktopWallpaper に聞き、使えなければ全体で 1 つの設定をレジストリと
SystemParametersInfo から読む。どちらも駄目なら、デスクトップの色になる。

以前の版の AreaMarker は、エリアを描いた画像を壁紙に設定していた。それが
残っているときに背景に使うとエリアが二重に見えるので、画像の代わりに
デスクトップの色を使う。
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from .config import DEFAULT_OUTPUT

_log = logging.getLogger(__name__)

# 合わせ方。番号は DESKTOP_WALLPAPER_POSITION と同じ。
CENTER, TILE, STRETCH, FIT, FILL, SPAN = range(6)
# レジストリの WallpaperStyle との対応。0 は TileWallpaper で並べるかが決まる。
_STYLES = {"0": CENTER, "2": STRETCH, "6": FIT, "10": FILL, "22": SPAN}

_SPI_GETDESKWALLPAPER = 0x0073
_COLOR_DESKTOP = 1
_MAX_PATH = 260

# IDesktopWallpaper の、読むだけの関数の番号。
_GET_WALLPAPER = 4
_GET_BACKGROUND_COLOR = 9
_GET_POSITION = 11
_CLSCTX_ALL = 0x17
_COINIT_MULTITHREADED = 0


@dataclass(frozen=True)
class Wallpaper:
    """モニター 1 台の壁紙。path が None なら color だけ。

    stamp は画像の (更新時刻, 大きさ)。同じパスのまま中身が替わったことに
    気付くために持つ。
    """

    path: str | None = None
    position: int = FILL
    color: tuple = (0, 0, 0)
    stamp: tuple | None = None


def is_own_output(path, output=DEFAULT_OUTPUT) -> bool:
    """AreaMarker がエリアを描いて書き出した画像か。

    既定の名前はどこにあっても、設定した出力先はその場所の物だけを数える。
    """
    target = Path(path)
    for own, anywhere in ((Path(DEFAULT_OUTPUT), True), (Path(output), False)):
        folder = target.parent
        if folder.name == f"{own.stem}-frames":
            folder = folder.parent      # 切り替わりの途中の 1 枚
        elif target.name.casefold() not in {name.casefold() for name in (
                own.name, f"{own.stem}-previous.png",
                f"{own.stem}-videoframe.png")}:
            continue
        if anywhere or os.path.normcase(os.path.abspath(folder)) \
                == os.path.normcase(os.path.abspath(own.parent)):
            return True
    return False


def read_wallpapers(monitors, output=DEFAULT_OUTPUT) -> list:
    """モニターごとの Wallpaper を、monitors と同じ順で返す。"""
    if not sys.platform.startswith("win"):
        return [Wallpaper()] * len(monitors)
    found = _read(monitors)
    # 元の画像が消されても、Pillow の読めない形式でも、Windows の控えは
    # 読める。どのモニターの物かは分からないので、1 枚だけのときに使う。
    copy = _windows_copy() if len({w.path for w in found}) == 1 else None
    return [_checked(wallpaper, output, copy) for wallpaper in found]


def shows_own_output(monitors, output=DEFAULT_OUTPUT) -> bool:
    """どれかのモニターの壁紙が、AreaMarker の書き出した画像のままか。"""
    if not sys.platform.startswith("win"):
        return False
    return any(wallpaper.path and is_own_output(wallpaper.path, output)
               for wallpaper in _read(monitors))


def _read(monitors) -> list:
    """設定されているままの Wallpaper を、monitors と同じ順で返す。"""
    try:
        return _read_per_monitor(monitors)
    except OSError as exc:
        _log.debug("モニターごとの壁紙を読めません: %s", exc)
        return [_read_common()] * len(monitors)


def _checked(wallpaper, output, copy) -> Wallpaper:
    """使えない画像なら色だけにし、使えるなら更新時刻を添える。"""
    path = wallpaper.path
    if not path or is_own_output(path, output):
        return Wallpaper(color=wallpaper.color)
    for candidate in (path, copy):
        try:
            if candidate:
                found = os.stat(candidate)
                Image.open(candidate).close()
                return Wallpaper(str(candidate), wallpaper.position,
                                 wallpaper.color,
                                 (found.st_mtime_ns, found.st_size))
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            _log.debug("壁紙の画像を使えません: %s: %s", candidate, exc)
    return Wallpaper(color=wallpaper.color)


def chosen_image(path):
    """背景に選んだ画像を、画面いっぱいに敷く Wallpaper にする。

    ファイルが無ければ None。
    """
    try:
        found = os.stat(path)
    except OSError:
        return None
    return Wallpaper(str(path), FILL, (0, 0, 0),
                     (found.st_mtime_ns, found.st_size))


def _windows_copy():
    folder = os.environ.get("APPDATA")
    return folder and os.path.join(
        folder, "Microsoft", "Windows", "Themes", "TranscodedWallpaper")


def _rgb(value) -> tuple:
    """COLORREF（0x00BBGGRR）を (r, g, b) に直す。"""
    return value & 0xFF, value >> 8 & 0xFF, value >> 16 & 0xFF


@contextmanager
def _desktop_wallpaper():
    """IDesktopWallpaper の関数を (番号, 引数の型...) で取り出す関数を渡す。"""
    from .d2d import GUID, _method, _release

    ole32 = ctypes.WinDLL("ole32")
    started = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED) >= 0
    pointer = ctypes.c_void_p()
    try:
        create = ole32.CoCreateInstance
        create.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p,
                           ctypes.c_uint32, ctypes.POINTER(GUID),
                           ctypes.POINTER(ctypes.c_void_p)]
        create.restype = ctypes.c_int32
        code = create(
            GUID.parse("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD"), None,
            _CLSCTX_ALL, GUID.parse("B92B56A9-8B55-4E14-9A89-0199BBB6F93B"),
            ctypes.byref(pointer))
        if code < 0:
            raise OSError(f"エラー 0x{code & 0xFFFFFFFF:08X}")
        yield lambda index, *types: _method(
            pointer, index, ctypes.c_int32, *types)
    finally:
        _release(pointer)
        if started:
            ole32.CoUninitialize()


def _read_per_monitor(monitors) -> list:
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    with _desktop_wallpaper() as method:
        color, position = ctypes.c_uint32(), ctypes.c_int()
        method(_GET_BACKGROUND_COLOR, ctypes.POINTER(ctypes.c_uint32))(
            ctypes.byref(color))
        if method(_GET_POSITION, ctypes.POINTER(ctypes.c_int))(
                ctypes.byref(position)) < 0:
            position.value = FILL
        get = method(_GET_WALLPAPER, ctypes.c_wchar_p,
                     ctypes.POINTER(ctypes.c_void_p))
        found = []
        for monitor in monitors:
            text = ctypes.c_void_p()
            if get(monitor.id or None, ctypes.byref(text)) < 0:
                raise OSError(f"{monitor.device} の壁紙が分かりません")
            path = ctypes.wstring_at(text.value) if text.value else ""
            ole32.CoTaskMemFree(text)
            found.append(Wallpaper(path or None, position.value,
                                   _rgb(color.value)))
        return found


def _read_common() -> Wallpaper:
    """全体で 1 つの壁紙の設定を読む。"""
    import winreg

    user32 = ctypes.WinDLL("user32")
    text = ctypes.create_unicode_buffer(_MAX_PATH)
    user32.SystemParametersInfoW(
        _SPI_GETDESKWALLPAPER, _MAX_PATH, text, 0)
    values = {}
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
            for name in ("WallPaper", "WallpaperStyle", "TileWallpaper"):
                try:
                    values[name] = str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    pass
    except OSError as exc:
        _log.debug("壁紙の設定を読めません: %s", exc)
    position = _STYLES.get(values.get("WallpaperStyle"), FILL)
    if position == CENTER and values.get("TileWallpaper") == "1":
        position = TILE
    return Wallpaper(text.value or values.get("WallPaper") or None, position,
                     _rgb(user32.GetSysColor(_COLOR_DESKTOP)))


def _contained(image, size) -> Image.Image:
    """縦横比を保って size に収める。"""
    scale = min(size[0] / image.width, size[1] / image.height)
    return image.resize((max(1, round(image.width * scale)),
                         max(1, round(image.height * scale))),
                        Image.Resampling.LANCZOS)


def _covered(image, whole, view) -> Image.Image:
    """whole の大きさを覆う絵のうち、view（左, 上, 幅, 高さ）の所だけを作る。

    全体を拡大してから切ると、とても細長い画像で巨大な絵ができてしまう。
    """
    scale = max(whole[0] / image.width, whole[1] / image.height)
    left = (image.width - whole[0] / scale) / 2 + view[0] / scale
    top = (image.height - whole[1] / scale) / 2 + view[1] / scale
    return image.resize(view[2:], Image.Resampling.LANCZOS, (
        max(0, left), max(0, top),
        min(image.width, left + view[2] / scale),
        min(image.height, top + view[3] / scale)))


def paint_wallpaper(wallpaper, monitor, monitors, quick=False) -> Image.Image:
    """monitor に映る絵を、その大きさの RGB 画像で作る。

    Windows の合わせ方をまねる。画像を開けなければ OSError。quick なら、
    大きな JPEG を縮めながら読み、見本に要らない細かさの分の負担を省く。
    """
    size = monitor.width, monitor.height
    canvas = Image.new("RGB", size, wallpaper.color)
    if wallpaper.path is None:
        return canvas
    try:
        with Image.open(wallpaper.path) as opened:
            if quick and wallpaper.position in (FILL, FIT, STRETCH):
                # 横向きに直す前なので、縦と横のどちらにも足りる大きさにする。
                opened.draft(None, (max(size), max(size)))
            image = ImageOps.exif_transpose(opened).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise OSError(f"画像を開けません: {wallpaper.path}: {exc}") from exc
    position = wallpaper.position
    left = top = 0
    if position == SPAN:
        x = min(m.x for m in monitors)
        y = min(m.y for m in monitors)
        whole = (max(m.right for m in monitors) - x,
                 max(m.bottom for m in monitors) - y)
        image = _covered(
            image, whole, (monitor.x - x, monitor.y - y, *size))
    elif position == TILE:
        # 全モニターを通して、主モニターの左上（画面の座標の原点）から並べる。
        for top in range(-(monitor.y % image.height), size[1], image.height):
            for left in range(-(monitor.x % image.width), size[0], image.width):
                canvas.paste(image, (left, top), image)
        return canvas
    else:
        if position == STRETCH:
            image = image.resize(size, Image.Resampling.LANCZOS)
        elif position == FILL:
            image = _covered(image, size, (0, 0, *size))
        elif position == FIT:
            image = _contained(image, size)
        left = (size[0] - image.width) // 2
        top = (size[1] - image.height) // 2
    canvas.paste(image, (left, top), image)
    return canvas
