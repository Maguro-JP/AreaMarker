"""動画を再生する「動く壁紙」（WorkerW 方式）。

方式（Wallpaper Engine / Lively Wallpaper が使う確立した技術）:

1. Progman に未公開メッセージ 0x052C を送ると、アイコン層
   （SHELLDLL_DefView）の後ろに WorkerW ウィンドウが作られる。
2. 自分の描画ウィンドウを SetParent でその WorkerW の子にすると、
   アイコンの後ろ・静止画の壁紙の手前に描ける。
3. そのウィンドウの中で動画を再生する。mpv があれば --wid で
   埋め込み、無ければ ffmpeg で取り出したフレームを順に描く
   （video.py の取り出しと重ね描きを使う落とし先）。
4. Windows 11 の raised desktop（SHELLDLL_DefView が layered な
   子になる形）では 0x052C の wParam=0xD, lParam=0x1 が必要で、
   描画ウィンドウに WS_EX_LAYERED が要る場合がある。
5. Explorer が再起動すると WorkerW は消えるので、常駐中は見張って
   付け直す。

注意: このモジュールの Windows 経路は実機での動作が未検証。
開発環境（Linux）では実行できないため、探索手順の分岐や再生計画
などの純粋な部分を分けて試験し、Win32 の呼び出しは薄く保つ。
Windows 以外・失敗時は例外にせず LiveResult(ok=False) で理由を返す。

マルチモニタについて: モニタは Monitor の列として列挙し
（enumerate_monitors、Windows では EnumDisplayMonitors）、描画
ウィンドウと重ね表示の窓は全モニタを覆う仮想画面全体に広げる。
モニタが 1 台のときは仮想画面 = 主画面で、従来と同じ配置になる。
列挙できない場合は GetSystemMetrics の主画面に倒れる。

エリアの描画について: フレーム方式の落とし先では
video.composite_frames で動画フレームの上にエリアを重ねる。
mpv 方式では、動画の窓とは別の layered な窓を同じ WorkerW の子
として動画の窓より手前に置き、video.render_overlay が作る
エリアだけの透明画像を UpdateLayeredWindow で表示する。
区切りは render_overlay の規則で決まるため、静止画の壁紙や
フレーム方式と一致する。重ね表示の窓にはクリックを素通りさせる
拡張スタイル（WS_EX_TRANSPARENT 等）を付け、どちらの窓も
アイコン層の後ろにあるため、アイコンの操作は妨げない。

ウィジェットについて: 静止画側と同じ widget_layer（cli が
widgets 節から作る描画関数）を渡すと、ライブ壁紙にもウィジェット
が描かれる。ウィジェットだけを透明な層に描き（refresh_widgets）、
フレーム方式では描画のたびに現在のフレームへ合成し、mpv 方式では
エリアの重ね表示の画像へ合成する。タイマー（_TIMER_WIDGETS）が
ウィジェットの最小の更新間隔で鳴り、そのたびに層を作り直すため、
時計やカレンダーは手動の操作なしに新しい時刻・日付へ追従する。
"""

from __future__ import annotations

import logging
import math
import shutil
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import video as _video

__all__ = [
    "LiveResult",
    "LiveWallpaper",
    "Monitor",
    "normalize_monitors",
    "virtual_screen_rect",
    "monitor_placements",
    "enumerate_monitors",
    "start_live_wallpaper",
    "find_workerw",
    "message_variants",
    "find_candidates",
    "choose_workerw",
    "choose_backend",
    "frame_index_at",
    "needs_area_overlay",
    "overlay_ex_style",
    "build_overlay_image",
    "layered_bitmap_bytes",
    "composite_widget_layer",
    "combine_overlay_images",
    "WM_SPAWN_WORKERW",
    "OVERLAY_WINDOW_CLASS_NAME",
]

#: Progman に WorkerW を作らせる未公開メッセージ
WM_SPAWN_WORKERW = 0x052C

#: 描画ウィンドウのクラス名
WINDOW_CLASS_NAME = "AreaMarkerLiveWallpaper"

#: エリア重ね表示用の描画ウィンドウのクラス名
OVERLAY_WINDOW_CLASS_NAME = "AreaMarkerLiveWallpaperOverlay"

# Win32 の定数（Windows 経路でのみ使う）
_WS_CHILD = 0x40000000
_WS_VISIBLE = 0x10000000
_WS_POPUP = 0x80000000
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_NOACTIVATE = 0x08000000
_WM_DESTROY = 0x0002
_WM_PAINT = 0x000F
_WM_TIMER = 0x0113
_WM_ERASEBKGND = 0x0014
_TIMER_FRAME = 1
_TIMER_WATCH = 2
_TIMER_WIDGETS = 3
_WATCH_INTERVAL_MS = 1000
_EFFECT_GROUP_SCAN_LOCK = threading.Lock()  # At most one inventory read across effects.
_SMTO_NORMAL = 0x0000
_SWP_NOACTIVATE = 0x0010
_SWP_NOZORDER = 0x0004


@dataclass
class LiveResult:
    """動く壁紙の開始結果。ok が False のとき message に理由が入る。"""

    ok: bool
    message: str


def _is_windows() -> bool:
    return sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# モニタ情報（マルチモニタ対応）
#
# 従来は GetSystemMetrics(0/1) の主画面 1 台だけを対象にしていた。
# ここではモニタを (x, y, width, height) の矩形の列として抽象化し、
# 全モニタを覆う仮想画面の矩形で窓を広げる。モニタが 1 台だけの
# ときは仮想画面 = そのモニタ = 従来の主画面の矩形になる。
# 列挙そのもの（Windows の EnumDisplayMonitors）は薄い経路に閉じ、
# 配置計算は純粋関数にしてモックで試験できる形にする。
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Monitor:
    """モニタ 1 台の矩形。x, y は仮想画面座標（負にもなる）。"""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height


def _coerce_monitor(entry):
    """いろいろな形のモニタ情報を Monitor にそろえる。駄目なら None。

    受け付ける形: Monitor、マッピング {"x"/"left", "y"/"top",
    "width", "height"}、(x, y, width, height) の 4 つ組、x/y/width/
    height（または left/top）属性を持つ物。
    """
    if entry is None:
        return None
    try:
        if isinstance(entry, Monitor):
            x, y = entry.x, entry.y
            width, height = entry.width, entry.height
        elif isinstance(entry, Mapping):
            x = entry.get("x", entry.get("left"))
            y = entry.get("y", entry.get("top"))
            width, height = entry.get("width"), entry.get("height")
        elif isinstance(entry, (tuple, list)) and len(entry) == 4:
            x, y, width, height = entry
        else:
            x = getattr(entry, "x", getattr(entry, "left", None))
            y = getattr(entry, "y", getattr(entry, "top", None))
            width = getattr(entry, "width", None)
            height = getattr(entry, "height", None)
        x, y, width, height = int(x), int(y), int(width), int(height)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return Monitor(x, y, width, height)


def normalize_monitors(entries) -> list:
    """モニタ情報の集まりを Monitor のリストにする（不正な物は除く）。"""
    result = []
    for entry in entries or ():
        monitor = _coerce_monitor(entry)
        if monitor is not None:
            result.append(monitor)
    return result


def virtual_screen_rect(monitors):
    """全モニタを覆う仮想画面の矩形 (x, y, width, height) を返す。

    モニタが無ければ None。1 台ならそのモニタの矩形そのもの。
    """
    monitors = normalize_monitors(monitors)
    if not monitors:
        return None
    x0 = min(m.x for m in monitors)
    y0 = min(m.y for m in monitors)
    x1 = max(m.right for m in monitors)
    y1 = max(m.bottom for m in monitors)
    return (x0, y0, x1 - x0, y1 - y0)


def monitor_placements(monitors) -> list:
    """モニタごとの配置 (x, y, width, height) の列を返す。

    座標は仮想画面の原点を (0, 0) とした相対値で、WorkerW の子窓
    の配置（親のクライアント原点 = 仮想画面の原点）にそのまま
    使える形にする。
    """
    monitors = normalize_monitors(monitors)
    if not monitors:
        return []
    x0 = min(m.x for m in monitors)
    y0 = min(m.y for m in monitors)
    return [(m.x - x0, m.y - y0, m.width, m.height) for m in monitors]


def enumerate_monitors(lister=None) -> list:
    """モニタの一覧を Monitor のリストで返す。

    lister（モニタ情報の集まりを返す呼び出し可能物）を渡すとそれを
    使う（試験用）。省略時は Windows では EnumDisplayMonitors で
    列挙し、それ以外・失敗時は空リストを返す（呼び出し側は主画面
    へのフォールバックを持つ）。
    """
    if lister is not None:
        return normalize_monitors(lister())
    if not _is_windows():
        return []
    try:
        return _enumerate_monitors_windows()
    except Exception:
        return []


def _enumerate_monitors_windows(user32=None) -> list:
    """EnumDisplayMonitors で全モニタの矩形を集める（Windows 専用）。"""
    import ctypes
    from ctypes import wintypes

    if not hasattr(ctypes, "WINFUNCTYPE"):
        return []
    user32 = user32 or _user32()
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [
        wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM,
    ]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG), ("top", wintypes.LONG),
            ("right", wintypes.LONG), ("bottom", wintypes.LONG),
        ]

    rects = []
    enum_proc_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
        ctypes.POINTER(RECT), wintypes.LPARAM,
    )

    def enum_proc(_hmonitor, _hdc, lprect, _lparam):
        rect = lprect.contents
        rects.append((
            int(rect.left), int(rect.top),
            int(rect.right - rect.left), int(rect.bottom - rect.top),
        ))
        return True

    user32.EnumDisplayMonitors(
        None, None, enum_proc_type(enum_proc), 0
    )
    return normalize_monitors(rects)


# ---------------------------------------------------------------------------
# 純粋な部分（試験できる形）
#
# ウィンドウの事実は (hwnd, クラス名, SHELLDLL_DefView を子に持つか) の
# 3 つ組で表す。top_windows は EnumWindows の列挙順（Z オーダー順）、
# progman_children は Progman の子の列挙順。
# ---------------------------------------------------------------------------

def message_variants():
    """0x052C に試す (形式名, wParam, lParam) の並びを返す。

    先頭が従来形 (0, 0)、次が Windows 11 の raised desktop 形
    (0xD, 0x1)。探索はこの順に試す。
    """
    return (
        ("classic", 0, 0),
        ("raised", 0xD, 0x1),
    )


def find_candidates(top_windows, progman_children):
    """ウィンドウの事実から WorkerW の候補を探す（純粋関数）。

    戻り値は {"classic": hwnd|None, "raised": hwnd|None}。

    - classic: SHELLDLL_DefView を子に持つ最前面側のウィンドウより
      後ろ（列挙順で後）にある、最初の最上位 WorkerW。
    - raised: Progman の直接の子に SHELLDLL_DefView があり、かつ
      DefView を子に持たない WorkerW が Progman の子にある場合、
      その最初の WorkerW。
    """
    classic = None
    seen_defview_host = False
    for hwnd, class_name, has_defview in top_windows or ():
        if has_defview:
            seen_defview_host = True
            continue
        if seen_defview_host and class_name == "WorkerW":
            classic = hwnd
            break

    raised = None
    children = list(progman_children or ())
    progman_has_defview = any(
        class_name == "SHELLDLL_DefView"
        for _hwnd, class_name, _has in children
    )
    if progman_has_defview:
        for hwnd, class_name, has_defview in children:
            if class_name == "WorkerW" and not has_defview:
                raised = hwnd
                break
    return {"classic": classic, "raised": raised}


def choose_workerw(candidates, prefer):
    """候補と優先する形式から (形式名, hwnd) を決める（純粋関数）。

    prefer の形式を先に取り、無ければもう一方に落とす。
    どちらも無ければ (None, None)。
    """
    order = ("raised", "classic") if prefer == "raised" \
        else ("classic", "raised")
    for form in order:
        hwnd = candidates.get(form)
        if hwnd:
            return (form, hwnd)
    return (None, None)


def choose_backend(mpv_path, ffmpeg_ok):
    """動画の再生手段を決める（純粋関数）。

    戻り値は (手段, 理由)。mpv があれば "mpv"、無ければ ffmpeg が
    使える場合に "frames"（フレームを順に描く落とし先）、どちらも
    無ければ (None, 理由)。
    """
    if mpv_path:
        return ("mpv", "")
    if ffmpeg_ok:
        return ("frames", "")
    return (
        None,
        "動画を再生する手段がありません"
        "（mpv が無く、ffmpeg も使えません）",
    )


def frame_index_at(elapsed, interval, frame_count):
    """経過秒から、今描くべきフレームの番号を返す（純粋関数）。

    interval ごとに 1 枚進み、最後まで行ったら先頭に戻る。
    枚数や間隔が不正な場合は 0。
    """
    if frame_count <= 0 or interval <= 0 or elapsed < 0:
        return 0
    return int(elapsed // interval) % frame_count


def needs_area_overlay(backend):
    """エリアの重ね表示の窓が要る再生手段かどうか（純粋関数）。

    フレーム方式は取り出したフレームへ既にエリアを合成している
    ため要らない。mpv 方式は mpv が動画だけを描くため、エリアは
    別の窓で重ねる必要がある。
    """
    return backend == "mpv"


def overlay_ex_style():
    """エリア重ね表示の窓に付ける拡張スタイル（純粋関数）。

    layered（ピクセル単位の透明度で動画の上に重ねる）、
    transparent（クリックが素通りする）、noactivate（前面に出て
    こない・フォーカスを奪わない）を組み合わせた値。
    """
    return _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE


def build_overlay_image(groups, width, height, config=None):
    """動画の上に重ねるエリアだけの RGBA 画像を作る（純粋関数）。

    描画は video.render_overlay に任せるため、区切り（枠の位置と
    名前）は静止画の壁紙やフレーム方式と一致する。エリアが無い
    など、描く物が全て透明な場合は None を返す。
    """
    image = _video.render_overlay(groups, width, height, config)
    if image.getchannel("A").getextrema()[1] == 0:
        return None
    return image


def composite_widget_layer(base_image, widget_image):
    """動画フレームの上にウィジェットの層を合成した RGB 画像を返す。

    widget_image が None、または大きさが合わない場合は base_image
    をそのまま返す（入力は変更しない）。
    """
    if widget_image is None or base_image is None:
        return base_image
    if widget_image.size != base_image.size:
        return base_image
    from PIL import Image

    return Image.alpha_composite(
        base_image.convert("RGBA"), widget_image
    ).convert("RGB")


def combine_overlay_images(area_image, widget_image):
    """エリアの重ね表示とウィジェットの層を 1 枚に合成する（純粋関数）。

    どちらか一方だけでもよい。両方 None なら None、合成した結果が
    全て透明なら None を返す。大きさが違う場合は widget_image 側を
    area_image に合わせて伸縮する。
    """
    from PIL import Image

    combined = None
    for image in (area_image, widget_image):
        if image is None:
            continue
        if combined is None:
            combined = image
            continue
        layer = image
        if layer.size != combined.size:
            layer = layer.resize(combined.size)
        combined = Image.alpha_composite(combined, layer)
    if combined is None:
        return None
    if combined.getchannel("A").getextrema()[1] == 0:
        return None
    return combined


def layered_bitmap_bytes(image):
    """RGBA 画像を UpdateLayeredWindow 用のバイト列に変える（純粋関数）。

    戻り値は (バイト列, 幅, 高さ)。DIB のピクセルは BGRA の順で、
    AC_SRC_ALPHA で使うため色はアルファで事前に乗算
    （premultiply）した値にする。行の並びは画像の上から下の順で、
    渡す側が DIB の高さを負にして上向きとして扱う想定。
    """
    from PIL import Image, ImageChops

    rgba = image.convert("RGBA")
    red, green, blue, alpha = rgba.split()
    # Image.merge のバンド順に青・緑・赤を入れ替えると、バイト列は
    # BGRA の順になる（モード名は RGBA のまま目印として使う）。
    bgra = Image.merge(
        "RGBA",
        (
            ImageChops.multiply(blue, alpha),
            ImageChops.multiply(green, alpha),
            ImageChops.multiply(red, alpha),
            alpha,
        ),
    )
    return bgra.tobytes(), rgba.width, rgba.height


# ---------------------------------------------------------------------------
# Windows 経路（ctypes）。実機未検証。
# ---------------------------------------------------------------------------

def _user32():
    """ctypes.windll.user32 に、このモジュールが使う関数の型を付けて返す。"""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    user32.FindWindowExW.argtypes = [
        wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
    ]
    user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [
        wintypes.HWND, wintypes.LPWSTR, ctypes.c_int,
    ]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.SetParent.restype = wintypes.HWND
    user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.SetWindowLongW.restype = wintypes.LONG
    user32.SetWindowLongW.argtypes = [
        wintypes.HWND, ctypes.c_int, wintypes.LONG,
    ]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DefWindowProcW.restype = wintypes.LPARAM
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.restype = ctypes.c_int
    user32.SetTimer.restype = ctypes.c_size_t
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.restype = wintypes.LPARAM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
    ]
    user32.RegisterClassExW.argtypes = [ctypes.c_void_p]
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.SetTimer.argtypes = [
        wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p,
    ]
    user32.PeekMessageW.argtypes = [
        ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    user32.TranslateMessage.argtypes = [ctypes.c_void_p]
    user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
    return user32


def _class_name(user32, hwnd):
    import ctypes

    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _has_defview_child(user32, hwnd):
    return bool(
        user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
    )


def _gather_facts(user32):
    """最上位ウィンドウと Progman の子の事実を集める（Windows 専用）。"""
    import ctypes
    from ctypes import wintypes

    top_windows = []
    enum_proc_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    def enum_top(hwnd, _lparam):
        top_windows.append(
            (
                hwnd,
                _class_name(user32, hwnd),
                _has_defview_child(user32, hwnd),
            )
        )
        return True

    user32.EnumWindows(enum_proc_type(enum_top), 0)

    progman = user32.FindWindowW("Progman", None)
    children = []
    if progman:
        def enum_child(hwnd, _lparam):
            children.append(
                (
                    hwnd,
                    _class_name(user32, hwnd),
                    _has_defview_child(user32, hwnd),
                )
            )
            return True

        user32.EnumChildWindows(
            progman, enum_proc_type(enum_child), 0
        )
    return progman, top_windows, children


def find_workerw():
    """WorkerW を探して (形式名, hwnd) を返す（Windows 専用）。

    見つからなければ (None, None)。message_variants() の順に
    0x052C を送ってから事実を集め直し、直前に送った形式を優先して
    choose_workerw で決める。Windows 以外では (None, None)。
    """
    if not _is_windows():
        return (None, None)
    import ctypes

    user32 = _user32()
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return (None, None)
    for form, wparam, lparam in message_variants():
        result = ctypes.c_size_t(0)
        user32.SendMessageTimeoutW(
            progman, WM_SPAWN_WORKERW, wparam, lparam,
            _SMTO_NORMAL, 1000, ctypes.byref(result),
        )
        _progman, top_windows, children = _gather_facts(user32)
        candidates = find_candidates(top_windows, children)
        chosen_form, hwnd = choose_workerw(candidates, prefer=form)
        if hwnd:
            return (chosen_form, hwnd)
    return (None, None)


# Keep callbacks alive even if Windows refuses to unregister a live class.
_NATIVE_CLASS_CALLBACKS = {}


def _register_owned_class(user32, template, prefix, callback):
    name = f"{prefix}_{uuid4().hex}"
    template.lpszClassName = name
    template.lpfnWndProc = callback
    import ctypes

    if not user32.RegisterClassExW(ctypes.byref(template)):
        return None
    registration = (name, template.hInstance)
    _NATIVE_CLASS_CALLBACKS[registration] = callback
    return registration


def _unregister_owned_class(user32, registration):
    if registration is not None and user32.UnregisterClassW(*registration):
        _NATIVE_CLASS_CALLBACKS.pop(registration, None)
        return None
    return registration


class LiveWallpaper:
    """動く壁紙の常駐セッション。

    start() で WorkerW を探して描画ウィンドウを付け、動画の再生を
    始める。run() はメッセージループを回し続け、WorkerW が消えたら
    （Explorer の再起動）付け直す。stop() で終わる。
    Windows 以外では start() が LiveResult(ok=False) を返す。
    """

    def __init__(self, video_path, groups=None, config=None,
                 fps=None, work_dir=None, monitors=None,
                 monitor_lister=None, widget_layer=None,
                 widget_interval=None, stop_event=None,
                 effect_group_reader=None, effect_group_interval=1.0):
        # monitors / monitor_lister はモニタ情報の差し替え口（試験用）。
        # 省略時は enumerate_monitors() で実機のモニタを列挙する。
        self._monitors_override = monitors
        self._monitor_lister = monitor_lister
        self.video_path = Path(video_path) if video_path is not None else None
        self._effect_mode = (config or {}).get("animated_effect", "off")
        self._effect = None
        self._effect_base = None
        self._effect_overlay = None
        self._effect_bitmap = None
        self._effect_error = None
        self._effect_display_size = None
        self._effect_cover_rect = None
        self._effect_frame = -1
        self._effect_user32 = None
        self._effect_group_reader = effect_group_reader
        interval = effect_group_interval
        self._effect_group_interval = (
            max(1.0, interval) if math.isfinite(interval)
            and interval <= threading.TIMEOUT_MAX else 1.0
        )
        self._effect_group_thread = None
        self._effect_group_lock = threading.Lock()
        self._effect_pending_groups = None
        self._effect_retry_groups = None
        self.groups = groups
        self.config = config
        # widget_layer は静止画側と同じ (image, area_rects) へ描く
        # 呼び出し可能物（cli._make_widget_layer の形）。now を受ける
        # 3 引数の形でもよい。widget_interval は更新間隔（秒）で、
        # 省略時は widgets 側の既定に倒す。
        self._widget_layer = widget_layer
        self._widget_interval = widget_interval
        self._widget_image = None    # ウィジェットだけの透明な層
        self._widget_layer_takes_now = None  # 引数の形の判定結果
        if fps is not None:
            self.fps = float(fps)
        elif config is not None:
            from .config import video_fps

            self.fps = video_fps(config)
        else:
            self.fps = _video.DEFAULT_VIDEO_FPS
        self.work_dir = Path(work_dir) if work_dir else None
        self.backend = None
        self.workerw = None
        self.form = None
        self.hwnd = None
        self.overlay_hwnd = None   # エリア重ね表示の窓（mpv 方式のみ）
        self._overlay_image = None  # 重ね表示に出す RGBA 画像
        self._overlay_class_registration = None
        self._mpv_process = None
        self._frames = []          # フレーム方式の PIL Image 列
        self._plan = None          # video.FramePlan
        self._started_at = None
        self._stop_event = stop_event if stop_event is not None else threading.Event()
        self._window_class_registration = None
        self._temp_dir = None

    # -- モニタ情報 ------------------------------------------------------

    def monitors(self) -> list:
        """対象モニタの一覧（Monitor のリスト）を返す。

        差し替え口があればそれを使い、無ければ実機から列挙する。
        列挙できなければ空リスト（cover_rect が主画面に倒れる）。
        """
        if self._monitors_override is not None:
            return normalize_monitors(self._monitors_override)
        return enumerate_monitors(self._monitor_lister)

    def cover_rect(self):
        """全モニタを覆う仮想画面の矩形 (x, y, width, height)。

        モニタが 1 台なら従来どおり主画面の矩形。列挙できない場合は
        GetSystemMetrics の主画面に倒す（従来の単一モニタ経路）。
        """
        rect = virtual_screen_rect(self.monitors())
        if rect is not None:
            return rect
        if _is_windows():
            user32 = _user32()
            return (
                0, 0,
                int(user32.GetSystemMetrics(0)),
                int(user32.GetSystemMetrics(1)),
            )
        return (0, 0, 0, 0)

    # -- ウィジェット ---------------------------------------------------

    def widget_refresh_interval(self):
        """ウィジェットの更新間隔（秒）を返す。対象が無ければ None。

        widget_layer が渡されていない場合は None。間隔の指定が
        無い・不正な場合は widgets 側の既定（DEFAULT_INTERVAL）に倒す。
        """
        if self._widget_layer is None:
            return None
        interval = self._widget_interval
        if isinstance(interval, (int, float)) \
                and not isinstance(interval, bool) and interval > 0:
            return float(interval)
        from .widgets import DEFAULT_INTERVAL

        return float(DEFAULT_INTERVAL)

    def _widget_canvas_size(self):
        """ウィジェットの層の大きさ (幅, 高さ) を決める。

        フレーム方式では合成先のフレームの大きさに合わせ、それ以外
        （mpv 方式の重ね表示）は全モニタを覆う仮想画面の大きさにする。
        """
        if self.backend == "frames" and self._frames:
            return self._frames[0].size
        if self.backend == "effect" and self._effect is not None:
            return self._effect.size
        _x, _y, width, height = self.cover_rect()
        return (width, height)

    def refresh_widgets(self, now=None):
        """ウィジェットだけを透明な層に描き直して返す。

        描画は widget_layer（静止画側と共用）に任せ、エリアの矩形は
        video.area_rects で重ね表示と同じ規則で求める。層の作り直し
        全体が失敗した場合は前回の層を保持して返す（1 つの失敗で
        ウィジェット表示全体を落とさない。個別ウィジェットの失敗は
        描画側の draw_widgets が隔離する）。
        widget_layer が無ければ None。
        """
        if self._widget_layer is None:
            return None
        width, height = self._widget_canvas_size()
        if width <= 0 or height <= 0:
            return self._widget_image
        from PIL import Image

        layer_image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        rects = _video.area_rects(self.groups, width, height, self.config)
        try:
            self._call_widget_layer(layer_image, rects, now)
        except Exception:
            return self._widget_image
        self._widget_image = layer_image
        return layer_image

    def _call_widget_layer(self, image, area_rects, now):
        """widget_layer を呼ぶ（now を受ける形と受けない形の両対応）。

        引数の形は最初の呼び出しで判定して覚える。now を渡すのは、
        タイマーの合図の時刻で描き直すため（試験では時刻を差し替えて
        表示が追従することを確かめる）。
        """
        if self._widget_layer_takes_now is None:
            import inspect

            try:
                params = inspect.signature(
                    self._widget_layer).parameters
                takes_now = len([
                    p for p in params.values()
                    if p.kind in (p.POSITIONAL_ONLY,
                                  p.POSITIONAL_OR_KEYWORD)
                ]) >= 3 or any(
                    p.kind == p.VAR_POSITIONAL for p in params.values()
                )
            except (TypeError, ValueError):
                takes_now = False
            self._widget_layer_takes_now = takes_now
        if self._widget_layer_takes_now:
            self._widget_layer(image, area_rects, now)
        else:
            self._widget_layer(image, area_rects)

    def _on_widget_timer(self) -> None:
        """ウィジェットのタイマーの合図で層を作り直して再表示する。"""
        image = self.refresh_widgets()
        if image is None:
            return
        if self.backend == "frames":
            self._paint()
        elif self.backend == "mpv":
            self._refresh_overlay_widgets()

    def _build_full_overlay(self):
        """重ね表示に出す画像（エリア＋ウィジェット）を組み立てる。

        描く物が全て透明なら None。ウィジェットの層が未用意か
        大きさが合わなければ作り直す。
        """
        _x, _y, width, height = self.cover_rect()
        area_image = build_overlay_image(
            self.groups, width, height, self.config
        )
        widget_image = self._widget_image
        if self._widget_layer is not None and (
            widget_image is None or widget_image.size != (width, height)
        ):
            widget_image = self.refresh_widgets()
        return combine_overlay_images(area_image, widget_image)

    def _refresh_overlay_widgets(self) -> None:
        """mpv 方式で、ウィジェットの更新を重ね表示へ反映する。"""
        combined = self._build_full_overlay()
        self._overlay_image = combined
        if combined is None:
            return
        user32 = _user32()
        if self.overlay_hwnd and user32.IsWindow(self.overlay_hwnd):
            self._update_overlay()
        else:
            self.overlay_hwnd = None
            if self._create_overlay_window():
                self._attach_overlay()

    # -- 公開 API ------------------------------------------------------

    def start(self) -> LiveResult:
        """WorkerW へ付け、動画の再生を始める。"""
        if not _is_windows():
            return LiveResult(
                False,
                f"この OS ({sys.platform}) では動く壁紙に対応していません",
            )
        if self.video_path is None:
            return self._start_effect()
        if not self.video_path.is_file():
            return LiveResult(
                False, f"動画ファイルがありません: {self.video_path}"
            )
        mpv_path = shutil.which("mpv")
        probe = _video.probe()
        backend, reason = choose_backend(mpv_path, probe.ok)
        if backend is None:
            return LiveResult(False, reason)
        self.backend = backend

        form, workerw = find_workerw()
        if not workerw:
            return LiveResult(
                False, "WorkerW が見つかりませんでした（探索に失敗）"
            )
        self.form, self.workerw = form, workerw

        if backend == "frames":
            prepared = self._prepare_frames()
            if not prepared.ok:
                return prepared
        created = self._create_window()
        if not created.ok:
            return created
        attached = self._attach()
        if not attached.ok:
            return attached
        if backend == "mpv":
            played = self._start_mpv(mpv_path)
            if not played.ok:
                return played
            self._start_overlay()
        if backend == "frames":
            # 最初の描画からウィジェットが出るよう、層を用意する
            # （mpv 方式では _start_overlay の中で用意される）。
            self.refresh_widgets()
        self._started_at = time.monotonic()
        message = f"動く壁紙を開始しました（形式: {form}、再生: {backend}）"
        if backend == "mpv":
            if self.overlay_hwnd:
                message += "。エリアの重ね表示つき"
            else:
                message += "。エリアの重ね表示なし"
        return LiveResult(True, message)

    def _start_effect(self) -> LiveResult:
        """Start an explicitly requested, video-free effect."""
        if self._effect_mode not in ("bubble", "jelly"):
            return LiveResult(False, "アニメーションの種類を指定してください")
        self.backend = "effect"
        self._effect_user32 = _user32()
        self.form, self.workerw = find_workerw()
        if not self.workerw:
            return LiveResult(False, "WorkerW が見つかりませんでした（探索に失敗）")
        try:
            self._prepare_effect()
            result = self._create_window()
            if result.ok:
                result = self._attach()
            if result.ok and self._effect_user32.GetParent(self.hwnd) != self.workerw:
                result = LiveResult(False, "アニメーション壁紙をデスクトップに接続できません")
            if result.ok and not self._enable_effect_window():
                result = LiveResult(False, "アニメーション壁紙の描画を初期化できません")
            if not result.ok:
                self.stop()
                return result
            self._started_at = time.monotonic()
            return LiveResult(True, "アニメーション壁紙を開始しました")
        except (OSError, ValueError, ImportError) as exc:
            self.stop()
            return LiveResult(False, f"アニメーション壁紙を開始できません: {exc}")

    def _prepare_effect(self, cover=None) -> None:
        from PIL import Image, ImageOps
        from .animated_effects import AnimatedEffect

        cover = self.cover_rect() if cover is None else cover
        _, _, width, height = cover
        if width <= 0 or height <= 0:
            raise ValueError("有効なモニター領域がありません")
        scale = min(1.0, 960 / max(width, height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        self._effect = AnimatedEffect(self._effect_mode, size)
        self._effect_display_size = (width, height)
        self._effect_base = Image.new("RGBA", size, (17, 24, 39, 255))
        background = (self.config or {}).get("background_image")
        if background:
            with Image.open(background) as source:
                fitted = ImageOps.fit(source.convert("RGBA"), size, Image.Resampling.LANCZOS)
                self._effect_base.alpha_composite(fitted)
        self._effect_overlay = build_overlay_image(self.groups, *size, self.config)
        self._widget_image = None
        self.refresh_widgets()
        self._effect_frame = -1
        self._effect_bitmap = None
        self._effect_cover_rect = cover

    def _start_effect_group_worker(self) -> None:
        if (self._effect_group_reader is None or self._effect_group_thread is not None
                or self._stop_event.is_set()):
            return
        self._effect_group_thread = threading.Thread(
            target=self._poll_effect_groups, name="AreaMarker effect inventory", daemon=True,
        )
        self._effect_group_thread.start()

    def _poll_effect_groups(self) -> None:
        """Gather inventory off the wallpaper window's message thread."""
        failed = False
        while not self._stop_event.wait(self._effect_group_interval):
            if not _EFFECT_GROUP_SCAN_LOCK.acquire(blocking=False):
                continue
            try:
                groups = self._effect_group_reader()
                failed = False
            except Exception:
                if not failed:
                    logging.getLogger(__name__).exception("アニメーション壁紙の一覧を取得できません")
                failed = True
                continue
            finally:
                _EFFECT_GROUP_SCAN_LOCK.release()
            if groups is not None:
                with self._effect_group_lock:
                    if not self._stop_event.is_set():
                        self._effect_pending_groups = groups

    def _refresh_effect_groups(self) -> None:
        """Take the latest inventory on the wallpaper window's thread."""
        with self._effect_group_lock:
            groups = self._effect_pending_groups
            self._effect_pending_groups = None
        if (groups is None or groups == self.groups or self._effect is None
                or self._stop_event.is_set()):
            return
        try:
            overlay = build_overlay_image(groups, *self._effect.size, self.config)
        except Exception:
            if self._effect_retry_groups is not groups:
                logging.getLogger(__name__).exception("アニメーション壁紙のエリアを更新できません")
                with self._effect_group_lock:
                    if self._effect_pending_groups is None and not self._stop_event.is_set():
                        self._effect_pending_groups = groups
                        self._effect_retry_groups = groups
            return
        if not self._stop_event.is_set():
            self._effect_retry_groups = None
            self.groups = groups
            self._effect_overlay = overlay
            try:
                self.refresh_widgets()
            except Exception:
                logging.getLogger(__name__).exception("アニメーション壁紙のウィジェットを更新できません")

    def _enable_effect_window(self) -> bool:
        if self.form != "raised":
            return True
        from ctypes import wintypes

        fn = _user32().SetLayeredWindowAttributes
        fn.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
        fn.restype = wintypes.BOOL
        return bool(fn(self.hwnd, 0, 255, 2))  # LWA_ALPHA, opaque GDI surface

    def _effect_timer(self, user32) -> None:
        if not user32.SetTimer(self.hwnd, _TIMER_FRAME, 34, None):
            raise OSError("アニメーション用タイマーを開始できません")

    def stop(self) -> None:
        """再生を止め、描画ウィンドウを片付ける。"""
        self._stop_event.set()
        worker = self._effect_group_thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=0.15)
        with self._effect_group_lock:
            self._effect_pending_groups = None
        self._stop_mpv()
        if self.overlay_hwnd and _is_windows():
            import ctypes

            user32 = _user32()
            if user32.IsWindow(self.overlay_hwnd):
                user32.DestroyWindow(self.overlay_hwnd)
            self.overlay_hwnd = None
        if self.hwnd and _is_windows():
            import ctypes

            user32 = _user32()
            if user32.IsWindow(self.hwnd):
                user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        if _is_windows() and (
            self._overlay_class_registration is not None
            or self._window_class_registration is not None
        ):
            user32 = _user32()
            self._overlay_class_registration = _unregister_owned_class(
                user32, self._overlay_class_registration,
            )
            self._window_class_registration = _unregister_owned_class(
                user32, self._window_class_registration,
            )
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def run(self) -> LiveResult:
        """start() してメッセージループを回し続ける（常駐用）。

        stop() が別スレッドから呼ばれるか、KeyboardInterrupt で
        終わる。ループ中は WorkerW の生存を見張り、消えていたら
        付け直す（Explorer の再起動への追従）。
        """
        result = self.start()
        if not result.ok:
            return result
        try:
            self._message_loop()
        except KeyboardInterrupt:
            pass
        except OSError as exc:
            return LiveResult(False, str(exc))
        finally:
            self.stop()
        if self._effect_error is not None:
            return LiveResult(False, self._effect_error)
        return LiveResult(True, "動く壁紙を終了しました")

    def pump_messages(self) -> None:
        """開始済みセッションのメッセージループだけを回す。

        start() と同じスレッドで呼ぶ。Windows のメッセージと
        タイマーはウィンドウを作ったスレッドで処理される。
        別スレッドからは stop_event で終了を通知し、所有側で
        stop() を呼んでウィンドウを片付ける。
        """
        self._message_loop()

    # -- フレーム方式の用意 --------------------------------------------

    def _prepare_frames(self) -> LiveResult:
        """ffmpeg でフレームを取り出し、エリアを重ねて保持する。"""
        if self.work_dir is not None:
            base = self.work_dir
            base.mkdir(parents=True, exist_ok=True)
        else:
            self._temp_dir = tempfile.TemporaryDirectory(
                prefix="areamarker-live-"
            )
            base = Path(self._temp_dir.name)
        try:
            raw = _video.extract_frames(
                self.video_path, base / "raw", fps=self.fps,
            )
        except _video.VideoError as exc:
            return LiveResult(False, str(exc))
        self._plan = _video.plan_frames(raw, fps=self.fps)
        self._frames = _video.composite_frames(
            raw, self.groups, self.config
        )
        if not self._frames:
            return LiveResult(False, "フレームを用意できませんでした")
        return LiveResult(True, "")

    # -- 描画ウィンドウ（Windows 専用、実機未検証） ---------------------

    def _create_window(self) -> LiveResult:
        import ctypes
        from ctypes import wintypes

        user32 = _user32()
        kernel32 = ctypes.windll.kernel32
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinstance = kernel32.GetModuleHandleW(None)

        wndproc = ctypes.WINFUNCTYPE(
            wintypes.LPARAM, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        )

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        wcex = WNDCLASSEXW()
        wcex.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wcex.hInstance = hinstance
        if self._window_class_registration is None:
            self._window_class_registration = _register_owned_class(
                user32, wcex, WINDOW_CLASS_NAME, wndproc(self._window_proc),
            )
            if self._window_class_registration is None:
                return LiveResult(False, "描画ウィンドウクラスを登録できません")
        class_name, hinstance = self._window_class_registration

        ex_style = _WS_EX_LAYERED if self.form == "raised" else 0
        hwnd = user32.CreateWindowExW(
            ex_style, class_name, None, _WS_POPUP,
            0, 0, 1, 1, None, None, hinstance, None,
        )
        if not hwnd:
            self._window_class_registration = _unregister_owned_class(
                user32, self._window_class_registration,
            )
            return LiveResult(
                False,
                f"描画ウィンドウを作れませんでした"
                f"（エラー {ctypes.get_last_error()}）",
            )
        self.hwnd = hwnd
        return LiveResult(True, "")

    def _attach(self) -> LiveResult:
        """描画ウィンドウを WorkerW の子にして画面いっぱいに広げる。"""
        import ctypes

        user32 = _user32()
        _GWL_STYLE = -16
        user32.SetParent(self.hwnd, self.workerw)
        style = user32.GetWindowLongW(self.hwnd, _GWL_STYLE)
        user32.SetWindowLongW(
            self.hwnd, _GWL_STYLE,
            (style & ~_WS_POPUP) | _WS_CHILD | _WS_VISIBLE,
        )
        # 子窓の座標は親（WorkerW）のクライアント原点基準で、その
        # 原点は仮想画面の原点に当たる。全モニタを覆うよう、原点
        # (0, 0) から仮想画面全体の大きさに広げる。モニタ 1 台では
        # 従来どおり主画面いっぱいになる。
        _vx, _vy, width, height = self.cover_rect()
        user32.SetWindowPos(
            self.hwnd, None, 0, 0, width, height, _SWP_NOACTIVATE,
        )
        if not user32.IsWindow(self.workerw):
            return LiveResult(False, "WorkerW が既に消えています")
        return LiveResult(True, "")

    # -- エリアの重ね表示の窓（mpv 方式、Windows 専用、実機未検証） --

    def _start_overlay(self) -> None:
        """mpv 方式で、エリアの重ね表示の窓を用意する。

        重ねる物（エリア・ウィジェット）が無ければ窓は作らない。
        窓が作れなくても動画の再生は続ける（重ね表示の有無は
        self.overlay_hwnd と開始メッセージで分かる形にする）。
        """
        if not needs_area_overlay(self.backend):
            return
        self._overlay_image = self._build_full_overlay()
        if self._overlay_image is None:
            return
        if self._create_overlay_window():
            self._attach_overlay()

    def _create_overlay_window(self) -> bool:
        import ctypes
        from ctypes import wintypes

        user32 = _user32()
        kernel32 = ctypes.windll.kernel32
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinstance = kernel32.GetModuleHandleW(None)

        wndproc = ctypes.WINFUNCTYPE(
            wintypes.LPARAM, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM,
        )

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        wcex = WNDCLASSEXW()
        wcex.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wcex.hInstance = hinstance
        if self._overlay_class_registration is None:
            self._overlay_class_registration = _register_owned_class(
                user32, wcex, OVERLAY_WINDOW_CLASS_NAME, wndproc(self._overlay_window_proc),
            )
            if self._overlay_class_registration is None:
                return False
        class_name, hinstance = self._overlay_class_registration

        hwnd = user32.CreateWindowExW(
            overlay_ex_style(), class_name, None,
            _WS_POPUP, 0, 0, 1, 1, None, None, hinstance, None,
        )
        if not hwnd:
            self._overlay_class_registration = _unregister_owned_class(
                user32, self._overlay_class_registration,
            )
            return False
        self.overlay_hwnd = hwnd
        return True

    def _attach_overlay(self) -> None:
        """重ね表示の窓を WorkerW の子にし、動画の窓より手前に置く。"""
        user32 = _user32()
        _GWL_STYLE = -16
        _HWND_TOP = 0
        user32.SetParent(self.overlay_hwnd, self.workerw)
        style = user32.GetWindowLongW(self.overlay_hwnd, _GWL_STYLE)
        user32.SetWindowLongW(
            self.overlay_hwnd, _GWL_STYLE,
            (style & ~_WS_POPUP) | _WS_CHILD | _WS_VISIBLE,
        )
        # 動画の窓と同じく、全モニタを覆う仮想画面全体に広げる。
        _vx, _vy, width, height = self.cover_rect()
        # 同じ親の中での重なり順を一番手前にして、動画の窓より
        # 上に描かれるようにする。
        user32.SetWindowPos(
            self.overlay_hwnd, _HWND_TOP, 0, 0, width, height,
            _SWP_NOACTIVATE,
        )
        self._update_overlay()

    def _ensure_overlay_attached(self) -> None:
        """付け直しの際に、重ね表示の窓も新しい WorkerW へ付け直す。"""
        if not needs_area_overlay(self.backend):
            return
        if self._overlay_image is None:
            return
        user32 = _user32()
        if not self.overlay_hwnd or \
                not user32.IsWindow(self.overlay_hwnd):
            if not self._create_overlay_window():
                return
        self._attach_overlay()

    def _overlay_window_proc(self, hwnd, msg, wparam, lparam):
        import ctypes

        user32 = _user32()
        if msg in (_WM_PAINT, _WM_ERASEBKGND, _WM_DESTROY):
            # 表示は UpdateLayeredWindow が担うので、ここでは
            # 描き直さない。
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _update_overlay(self) -> None:
        """重ね表示の窓へ、エリアの画像を layered 表示する。"""
        import ctypes
        from ctypes import wintypes

        if not self.overlay_hwnd or self._overlay_image is None:
            return
        user32 = _user32()
        gdi32 = ctypes.windll.gdi32
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.c_void_p,
            wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        user32.UpdateLayeredWindow.restype = wintypes.BOOL
        user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC,
            ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
            ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
            ctypes.c_void_p, wintypes.DWORD,
        ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte),
                ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte),
            ]

        data, width, height = layered_bitmap_bytes(self._overlay_image)
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            return
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not mem_dc:
            user32.ReleaseDC(None, screen_dc)
            return
        bitmap = None
        old = None
        try:
            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height  # 負で上向き（行は上から下の順）
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biSizeImage = len(data)
            bits = ctypes.c_void_p()
            bitmap = gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits),
                None, 0,
            )
            if not bitmap or not bits:
                return
            ctypes.memmove(bits, data, len(data))
            old = gdi32.SelectObject(mem_dc, bitmap)
            src = wintypes.POINT(0, 0)
            size = wintypes.SIZE(width, height)
            blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER / ALPHA
            user32.UpdateLayeredWindow(
                self.overlay_hwnd, screen_dc, None, ctypes.byref(size),
                mem_dc, ctypes.byref(src), 0, ctypes.addressof(blend),
                0x00000002,  # ULW_ALPHA
            )
        finally:
            if old:
                gdi32.SelectObject(mem_dc, old)
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)

    def _ensure_attached(self) -> None:
        """WorkerW が消えていたら探し直して付け直す（ループ用）。"""
        user32 = _user32()
        alive = self.workerw and user32.IsWindow(self.workerw)
        parent_ok = alive and self.hwnd and \
            user32.GetParent(self.hwnd) == self.workerw
        if parent_ok:
            if self.backend == "effect":
                self._resize_effect_if_needed(user32)
            return
        was_mpv = self.backend == "mpv" and self._mpv_process is not None
        mpv_path = shutil.which("mpv") if was_mpv else None
        self._stop_mpv()
        form, workerw = find_workerw()
        if not workerw:
            self.workerw = None
            return
        self.form, self.workerw = form, workerw
        if self.backend == "effect":
            try:
                if not self.hwnd or not user32.IsWindow(self.hwnd):
                    created = self._create_window()
                    if not created.ok:
                        raise OSError(created.message)
                attached = self._attach()
                if not attached.ok:
                    raise OSError(attached.message)
                if user32.GetParent(self.hwnd) != self.workerw:
                    raise OSError("アニメーション壁紙をデスクトップに再接続できません")
                self._prepare_effect()
                if not self._enable_effect_window():
                    raise OSError("アニメーション壁紙の描画を再初期化できません")
                self._effect_timer(user32)
            except (OSError, ValueError) as exc:
                self._effect_error = str(exc)
                self._stop_event.set()
            return
        if not self.hwnd or not user32.IsWindow(self.hwnd):
            self._create_window()
        self._attach()
        if was_mpv and mpv_path:
            self._start_mpv(mpv_path)
        self._ensure_overlay_attached()
        self._started_at = time.monotonic()

    def _resize_effect_if_needed(self, user32) -> None:
        """Refresh the effect canvas if the same desktop changes size."""
        cover = self.cover_rect()
        _, _, width, height = cover
        if cover == self._effect_cover_rect or min(width, height) <= 0:
            return
        if not user32.SetWindowPos(
            self.hwnd, None, 0, 0, width, height,
            _SWP_NOACTIVATE | _SWP_NOZORDER,
        ):
            return  # Leave the previous frame intact and retry on the next watch.
        try:
            self._prepare_effect(cover)
        except (OSError, ValueError, ImportError) as exc:
            self._effect_error = f"アニメーション壁紙の新しい画面を準備できません: {exc}"
            self._stop_event.set()

    def _window_proc(self, hwnd, msg, wparam, lparam):
        import ctypes

        user32 = self._effect_user32 if self.backend == "effect" else _user32()
        if msg == _WM_PAINT:
            if self.backend == "effect":
                from ctypes import wintypes
                user32.ValidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
                user32.ValidateRect(hwnd, None)
                self._paint_effect(repaint=True)
            else:
                self._paint()
            return 0
        if msg == _WM_ERASEBKGND:
            return 1
        if msg == _WM_TIMER:
            if wparam == _TIMER_FRAME:
                if self.backend == "effect":
                    self._paint_effect()
                else:
                    self._paint()
            elif wparam == _TIMER_WATCH:
                self._ensure_attached()
            elif wparam == _TIMER_WIDGETS:
                self._on_widget_timer()
            return 0
        if msg == _WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _paint_effect(self, repaint=False) -> None:
        try:
            self._draw_effect(repaint)
        except Exception as exc:
            self._effect_error = f"アニメーションを描画できません: {exc}"
            self._stop_event.set()

    def _draw_effect(self, repaint=False) -> None:
        if (self._effect is None or self._started_at is None
                or self._stop_event.is_set() or not self.hwnd):
            return
        from PIL import Image, ImageWin

        user32 = self._effect_user32
        if not (self.workerw and user32.IsWindow(self.workerw)
                and user32.IsWindow(self.hwnd)):
            return
        elapsed = max(0.0, time.monotonic() - self._started_at)
        frame = int(elapsed * 30)
        if frame != self._effect_frame:
            image = Image.alpha_composite(self._effect_base, self._effect.render(elapsed))
            if self._effect_overlay is not None:
                image.alpha_composite(self._effect_overlay)
            if self._widget_image is not None and self._widget_image.size == image.size:
                image.alpha_composite(self._widget_image)
            self._effect_bitmap = ImageWin.Dib(image.convert("RGB"))
            self._effect_frame = frame
        elif not repaint:
            return
        dc = user32.GetDC(self.hwnd)
        if dc:
            try:
                self._effect_bitmap.draw(dc, (0, 0, *self._effect_display_size))
            finally:
                user32.ReleaseDC(self.hwnd, dc)

    def _paint(self) -> None:
        """フレーム方式のとき、今のフレームをウィンドウへ描く。

        mpv 方式では mpv が自分で描くので何もしない。
        layered なウィンドウ（raised 形式）では通常の GDI 描画が
        そのまま表示されない場合がある（PROGRESS の残りを参照）。
        """
        if self.backend != "frames" or not self._frames:
            return
        if self._started_at is None or self._plan is None:
            return
        elapsed = time.monotonic() - self._started_at
        index = frame_index_at(elapsed, self._plan.interval,
                               len(self._frames))
        image = composite_widget_layer(
            self._frames[index], self._widget_image
        )
        try:
            from PIL import ImageWin
        except ImportError:
            return
        user32 = _user32()
        hdc = user32.GetDC(self.hwnd)
        if not hdc:
            return
        try:
            dib = ImageWin.Dib(image)
            dib.draw(hdc, (0, 0, image.width, image.height))
        finally:
            user32.ReleaseDC(self.hwnd, hdc)

    def _message_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = _user32()
        if self.backend == "effect":
            self._effect_timer(user32)
            self._start_effect_group_worker()
        else:
            user32.SetTimer(self.hwnd, _TIMER_WATCH, _WATCH_INTERVAL_MS, None)
        if self.backend == "frames" and self._plan is not None:
            interval_ms = max(10, int(self._plan.interval * 1000))
            user32.SetTimer(self.hwnd, _TIMER_FRAME, interval_ms, None)
        widget_interval = self.widget_refresh_interval()
        if widget_interval is not None:
            widget_ms = max(100, int(widget_interval * 1000))
            user32.SetTimer(self.hwnd, _TIMER_WIDGETS, widget_ms, None)

        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("message", wintypes.UINT),
                ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD),
                ("pt", wintypes.POINT),
            ]

        msg = MSG()
        check_at = 0.0
        while not self._stop_event.is_set():
            if self.backend == "effect":
                now = time.monotonic()
                if now >= check_at:
                    self._ensure_attached()
                    if self._effect_group_reader is not None:
                        self._refresh_effect_groups()
                    check_at = now + _WATCH_INTERVAL_MS / 1000
            has = user32.PeekMessageW(
                ctypes.byref(msg), None, 0, 0, 0x0001  # PM_REMOVE
            )
            if has:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                time.sleep(0.01)

    # -- mpv ------------------------------------------------------------

    def _start_mpv(self, mpv_path) -> LiveResult:
        cmd = [
            mpv_path,
            f"--wid={self.hwnd}",
            "--loop-file=inf",
            "--no-audio",
            "--no-osc",
            "--no-osd-bar",
            "--really-quiet",
            str(self.video_path),
        ]
        try:
            self._mpv_process = subprocess.Popen(cmd)
        except OSError as exc:
            return LiveResult(False, f"mpv を起動できませんでした: {exc}")
        return LiveResult(True, "")

    def _stop_mpv(self) -> None:
        if self._mpv_process is not None:
            try:
                self._mpv_process.terminate()
                self._mpv_process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self._mpv_process.kill()
                except OSError:
                    pass
            self._mpv_process = None


def start_live_wallpaper(video_path, groups=None, config=None,
                         fps=None, monitors=None, monitor_lister=None,
                         widget_layer=None,
                         widget_interval=None) -> LiveWallpaper | LiveResult:
    """動く壁紙を始める入口。

    成功したら開始済みの LiveWallpaper を返し（run() で常駐、
    stop() で終了）、始められなければ LiveResult(ok=False) を返す。
    monitors / monitor_lister はモニタ情報の差し替え口（試験用）。
    widget_layer / widget_interval はウィジェットの描画関数と
    更新間隔（秒）で、静止画側と共用する。
    """
    session = LiveWallpaper(
        video_path, groups=groups, config=config, fps=fps,
        monitors=monitors, monitor_lister=monitor_lister,
        widget_layer=widget_layer, widget_interval=widget_interval,
    )
    result = session.start()
    if not result.ok:
        return result
    return session
