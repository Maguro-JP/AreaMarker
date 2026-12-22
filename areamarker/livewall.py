"""デスクトップの上で動く壁紙。泡・ゼリーと、動画の 2 種類がある。

どちらも、アイコンの後ろ・静止画の壁紙の手前に自分の窓を置いて描く。
窓を置く場所は Windows の版で違うので、find_desktop が見分ける。

- raised（Windows 11 24H2 以降）: Progman（デスクトップの窓）が
  WS_EX_NOREDIRECTIONBITMAP を持つ。自分の窓は Progman の子にし、
  アイコンの層（SHELLDLL_DefView）のすぐ下に置く。Progman 自身は絵を
  持たないため、子の窓は WS_EX_LAYERED（不透明度 255）でないと映らない。
- classic（それより前）: Progman に未公開メッセージ 0x052C を送ると、
  アイコンの後ろに WorkerW という窓ができる。自分の窓はその子にする。

Explorer が再起動するとどちらの親も消え、自分の窓も一緒に消える。
動いている間は 1 秒ごとに見張り、消えていたら作り直して付け直す。

泡・ゼリーについて: 画像も動画も作らず、毎コマ Direct2D で窓へ直接
描く。1 コマの中身は animated_effects、動きは effect_sim、見た目は
effect_look が持ち、ここは窓とデスクトップとの関係だけを持つ。
窓を作る・描く・片付けるは全て start() を呼んだスレッドで行い、
stop() と update_groups() だけは、ほかのスレッドから呼んでもよい。

動画について: mpv があれば --wid で埋め込み、無ければ ffmpeg で
取り出したフレームを順に描く（video.py の取り出しと重ね描きを使う
落とし先）。

注意: 本物の Windows での動作は未確認。Win32 の呼び出しは薄く保ち、
場所の見分け方や再生計画などの純粋な部分を分けて試験する。
Windows 以外・失敗時は例外にせず LiveResult(ok=False) で理由を返す。

マルチモニタについて: モニタは Monitor の列として列挙し
（enumerate_monitors、Windows では EnumDisplayMonitors）、描画
ウィンドウと重ね表示の窓は全モニタを覆う仮想画面全体に広げる。
列挙できない場合は GetSystemMetrics の主画面に倒れる。

動画の上のエリアについて: フレーム方式の落とし先では
video.composite_frames で動画フレームの上にエリアを重ねる。
mpv 方式では、動画の窓とは別の layered な窓を同じ親の子として
動画の窓より手前に置き、video.render_overlay が作るエリアだけの
透明画像を UpdateLayeredWindow で表示する。区切りは render_overlay
の規則で決まるため、静止画の壁紙と一致する。重ね表示の窓には
クリックを素通りさせる拡張スタイル（WS_EX_TRANSPARENT 等）を付け、
どちらの窓もアイコン層の後ろにあるため、アイコンの操作は妨げない。

動画の上のウィジェットについて: 静止画側と同じ widget_layer（cli が
widgets 節から作る描画関数）で、ウィジェットだけを透明な層に描き
（refresh_widgets）、フレームか重ね表示の画像へ合成する。タイマー
（_TIMER_WIDGETS）が最小の更新間隔で鳴るたびに層を作り直すため、
時計やカレンダーは手動の操作なしに新しい時刻・日付へ追従する。
"""

from __future__ import annotations

import functools
import logging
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

from . import dpi as _dpi
from . import video as _video

logger = logging.getLogger(__name__)

__all__ = [
    "LiveResult",
    "LiveWallpaper",
    "Monitor",
    "normalize_monitors",
    "virtual_screen_rect",
    "monitor_placements",
    "enumerate_monitors",
    "start_live_wallpaper",
    "DesktopPlace",
    "find_desktop",
    "find_candidates",
    "choose_place",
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

#: そのメッセージに付ける値 (wParam, lParam)。新旧どちらの並びでも通じる
SPAWN_WORKERW_ARGS = (0xD, 0x1)

#: 描画ウィンドウのクラス名
WINDOW_CLASS_NAME = "AreaMarkerLiveWallpaper"

#: エリア重ね表示用の描画ウィンドウのクラス名
OVERLAY_WINDOW_CLASS_NAME = "AreaMarkerLiveWallpaperOverlay"

# Win32 の定数（Windows 経路でのみ使う）
_WS_CHILD = 0x40000000
_WS_VISIBLE = 0x10000000
_WS_POPUP = 0x80000000
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOREDIRECTIONBITMAP = 0x00200000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_NOACTIVATE = 0x08000000
_WM_DESTROY = 0x0002
_WM_PAINT = 0x000F
_WM_TIMER = 0x0113
_WM_ERASEBKGND = 0x0014
_WM_DISPLAYCHANGE = 0x007E
_TIMER_FRAME = 1
_TIMER_WATCH = 2
_TIMER_WIDGETS = 3
_WATCH_INTERVAL_MS = 1000
_SMTO_NORMAL = 0x0000
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040
_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_GW_HWNDPREV = 3
_LWA_ALPHA = 0x00000002
_RDW_ALL = 0x0001 | 0x0004 | 0x0080   # INVALIDATE | ERASE | ALLCHILDREN
_QS_ALLINPUT = 0x04FF
_MWMO_INPUTAVAILABLE = 0x0004

# 泡・ゼリーの見張りと、描けなくなったときの待ち方（秒）
_CHECK_INTERVAL = 1.0
_RETRY_INTERVAL = 0.25
_IDLE_WAIT = 0.2
# 窓はあるのに描けない状態がこれだけ続いたら、直らない失敗とみなす。
# 画面の切り替えや GPU の復帰の間は、短い失敗が普通に起きるため待つ。
_TROUBLE_LIMIT = 5.0
# 1 回の失敗で上の時間に足す上限。描き直しの間隔より長くとる。
_TROUBLE_STEP = 1.0
# 描いても誰にも見えない状態: 画面のロック中と、全画面の Direct3D
_HIDDEN_STATES = (1, 3)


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

@dataclass(frozen=True)
class DesktopPlace:
    """動く壁紙の窓を置く場所。

    form は "raised" か "classic"。parent は親にする窓。below は、この窓の
    すぐ下に置く相手（raised のアイコンの層。classic では None）。
    """

    form: str
    parent: int
    below: int | None = None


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


def choose_place(progman, ex_style, top_windows, progman_children):
    """窓の事実から DesktopPlace を決める（純粋関数）。無ければ None。

    並びは Windows の版の番号ではなく、Progman の拡張スタイル
    ex_style で見分ける。raised のときは、最上位の WorkerW を探さない
    （壁紙と関係のない窓を掴むため）。
    """
    if ex_style & _WS_EX_NOREDIRECTIONBITMAP:
        for hwnd, class_name, _has in progman_children or ():
            if class_name == "SHELLDLL_DefView":
                return DesktopPlace("raised", progman, hwnd)
        return None
    candidates = find_candidates(top_windows, progman_children)
    # アイコンの層が Progman に残っているなら、その隣の WorkerW が確か。
    parent = candidates["raised"] or candidates["classic"]
    return DesktopPlace("classic", parent) if parent else None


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

@functools.lru_cache(maxsize=1)
def _user32():
    """user32 に、このモジュールが使う関数の型を付けて返す。

    共用の ctypes.windll ではなく自分用に読み込む。use_last_error を
    付けないと、ctypes.get_last_error() が失敗の番号を返さないため。
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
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
    user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD,
    ]
    user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.RECT),
    ]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MapWindowPoints.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.POINTER(wintypes.POINT),
        wintypes.UINT,
    ]
    user32.ValidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.RedrawWindow.argtypes = [
        wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT,
    ]
    user32.MsgWaitForMultipleObjectsEx.argtypes = [
        wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD,
    ]
    user32.MsgWaitForMultipleObjectsEx.restype = wintypes.DWORD
    return user32


@functools.lru_cache(maxsize=None)
def _library(name):
    """毎コマ呼ぶ関数のために、読み込んだ DLL を使い回す。"""
    import ctypes

    return ctypes.WinDLL(name)


def _dwm_flush() -> bool:
    """画面の次の更新まで待つ。待てなければ False。"""
    try:
        return _library("dwmapi").DwmFlush() == 0
    except (OSError, AttributeError):
        return False


def _screen_is_hidden() -> bool:
    """画面のロック中か、全画面の Direct3D のアプリが動いているか。

    全画面の普通の窓（2）は、別のモニターに壁紙が見えていることが
    あるので含めない。
    """
    import ctypes

    state = ctypes.c_int(0)
    try:
        result = _library("shell32").SHQueryUserNotificationState(
            ctypes.byref(state))
    except (OSError, AttributeError):
        return False
    return result == 0 and state.value in _HIDDEN_STATES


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


def find_desktop():
    """窓を置く場所を探して DesktopPlace を返す（Windows 専用）。

    デスクトップがまだ無い（Explorer の再起動中など）ときと、Windows
    以外では None。
    """
    if not _is_windows():
        return None
    import ctypes

    user32 = _user32()
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return None
    result = ctypes.c_size_t(0)
    user32.SendMessageTimeoutW(
        progman, WM_SPAWN_WORKERW, *SPAWN_WORKERW_ARGS,
        _SMTO_NORMAL, 1000, ctypes.byref(result),
    )
    progman, top_windows, children = _gather_facts(user32)
    if not progman:
        return None
    ex_style = user32.GetWindowLongW(progman, _GWL_EXSTYLE)
    return choose_place(progman, ex_style, top_windows, children)


def _dispatch_messages(user32, limit=None) -> int:
    """このスレッドに届いているメッセージを処理し、その数を返す。"""
    import ctypes
    from ctypes import wintypes

    message = wintypes.MSG()
    count = 0
    while (limit is None or count < limit) and user32.PeekMessageW(
            ctypes.byref(message), None, 0, 0, 0x0001):  # PM_REMOVE
        user32.TranslateMessage(ctypes.byref(message))
        user32.DispatchMessageW(ctypes.byref(message))
        count += 1
    return count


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

    start() で描画ウィンドウをデスクトップに付け、再生を始める。
    run() はメッセージループを回し続け、付けた先が消えたら
    （Explorer の再起動）付け直す。stop() で終わる。
    Windows 以外では start() が LiveResult(ok=False) を返す。

    video_path が None なら、config の animated_effect（"bubble" か
    "jelly"）を描く。次の 3 つは外から読んでよい。

    - form: 窓を置いた場所の形式（"raised" か "classic"）
    - frame_count: 泡・ゼリーを描いたコマの数
    - failure: 泡・ゼリーが途中で自分から止まった理由。無ければ None
    """

    def __init__(self, video_path, groups=None, config=None,
                 fps=None, work_dir=None, monitors=None,
                 monitor_lister=None, widget_layer=None,
                 widget_interval=None, stop_event=None):
        # monitors / monitor_lister はモニタ情報の差し替え口（試験用）。
        # 省略時は enumerate_monitors() で実機のモニタを列挙する。
        self._monitors_override = monitors
        self._monitor_lister = monitor_lister
        self.video_path = Path(video_path) if video_path is not None else None
        self._effect_mode = (config or {}).get("animated_effect", "off")
        self.failure = None
        self.frame_count = 0
        self._scene = None           # animated_effects.EffectScene
        self._surface = None         # d2d.Surface。描けない間は None
        self._painters = {}          # 層の名前 -> LayerPainter
        self._owner_thread = None    # 窓を作ったスレッド
        self._check_at = 0.0         # 次にデスクトップを確かめる時刻
        self._trouble_at = None      # 最後に描けなかった時刻
        self._trouble_time = 0.0     # 描けないまま過ぎた秒数
        self._resting = False        # 見えないので描画を休んでいる
        self._repaint = False        # 休んでいる間に描き直しを頼まれた
        self.groups = groups
        # 泡・ゼリーのエリアと、その座標を読んだときの主モニターの位置の組。
        self._placed_groups = (groups, (0, 0))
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
        self.workerw = None        # 親にした窓（raised では Progman）
        self._below = None         # この窓のすぐ下に置く（raised だけ）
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

        place = find_desktop()
        if place is None:
            return LiveResult(
                False, "WorkerW が見つかりませんでした（探索に失敗）"
            )
        self._use_place(place)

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
        message = f"動く壁紙を開始しました（形式: {self.form}、再生: {backend}）"
        if backend == "mpv":
            if self.overlay_hwnd:
                message += "。エリアの重ね表示つき"
            else:
                message += "。エリアの重ね表示なし"
        return LiveResult(True, message)

    def update_groups(self, groups) -> None:
        """エリアの一覧を差し替える。どのスレッドから呼んでもよい。

        泡・ゼリーでは、エリアとウィジェットの層だけを裏で作り直し、
        でき次第差し替える。変わっていないエリアの揺れは止まらず、
        最初にも戻らない。変わったエリアは、ゼリーなら大きく揺れる。
        動画では、次に重ね表示を作り直すときから使われる。
        """
        self.groups = groups
        if self._scene is not None:
            self._placed_groups = (groups, self._primary_origin())
        for painter in list(self._painters.values()):
            painter.request()

    def _use_place(self, place) -> None:
        self.form, self.workerw = place.form, place.parent
        self._below = place.below

    # -- 泡・ゼリー ------------------------------------------------------

    def _start_effect(self) -> LiveResult:
        """泡・ゼリーを始める。最初の 1 コマが描けてから成功を返す。"""
        if self._effect_mode not in ("bubble", "jelly"):
            return LiveResult(False, "アニメーションの種類を指定してください")
        self.backend = "effect"
        self._owner_thread = threading.get_ident()
        try:
            with _dpi.physical_pixels():
                self._open_effect()
        except Exception as exc:
            logger.exception("アニメーション壁紙を開始できません")
            self.stop()
            return LiveResult(False, f"アニメーション壁紙を開始できません: {exc}")
        return LiveResult(
            True, f"アニメーション壁紙を開始しました（形式: {self.form}）")

    def _open_effect(self) -> None:
        from .animated_effects import EffectScene

        place = find_desktop()
        if place is None:
            raise OSError("デスクトップの窓が見つかりません")
        self._scene = EffectScene(
            self._effect_mode, self._screen_layout(), self.config)
        self._placed_groups = (self.groups, self._scene.layout.primary[:2])
        # 窓を出してから待たせないよう、画像は先に作る。
        self._start_painters()
        self._open_window(place)
        # 面は、できた直後に作り直しを求めることがある。
        for _ in range(3):
            if self._draw_frame(0):
                return
        raise OSError("最初の 1 コマを描けませんでした")

    def _screen_layout(self):
        """今のモニターの並び。大きさが分からなければ ValueError。"""
        from .animated_effects import ScreenLayout

        return ScreenLayout.from_monitors(
            self.monitors() or [self.cover_rect()])

    def _primary_origin(self) -> tuple:
        """エリアの座標の中で、主モニターの左上が今どこにあるか。"""
        try:
            with _dpi.physical_pixels():
                layout = self._screen_layout()
        except ValueError:
            layout = self._scene.layout     # 画面の切り替えの途中
        return layout.primary[:2]

    def _groups_on(self, layout):
        """エリアの一覧を、layout の座標に直して返す。

        エリアの座標は仮想画面の左上から測るので、左や上にモニターが増減
        すると、置き場所が同じでも値がずれる。読んだときと描くときの違いを
        ここで埋め、並びが変わった直後に別の場所へ描かないようにする。
        """
        from .animated_effects import shift_groups

        groups, (left, top) = self._placed_groups
        dx, dy = layout.primary[0] - left, layout.primary[1] - top
        return shift_groups(groups, dx, dy) if dx or dy else groups

    def _start_painters(self) -> None:
        """エリアとウィジェットを別スレッドで描き始め、最初の分を待つ。"""
        from .animated_effects import LayerPainter, area_layer, widget_tiles

        # 層は、どの並びに合わせて作ったかと組にして渡す（_take_layers）。
        def paint_areas():
            layout = self._scene.layout
            return layout, area_layer(
                self._groups_on(layout), layout, self.config)

        def draw_widgets(image, rects):
            self._call_widget_layer(image, rects, None)

        def paint_widgets():
            layout = self._scene.layout
            return layout, widget_tiles(
                draw_widgets, self._groups_on(layout), layout, self.config)

        areas = LayerPainter(paint_areas, name="エリア")
        self._painters = {"areas": areas}
        interval = self.widget_refresh_interval()
        if interval is not None:
            self._painters["widgets"] = LayerPainter(
                paint_widgets, max(0.1, interval), name="ウィジェット")
        for painter in self._painters.values():
            painter.start()
        if not areas.wait_first(10):
            raise OSError("エリアの用意が終わりません")
        if areas.error is not None:
            raise areas.error
        # ウィジェットは利用者の作った物もあり、遅くても待ち続けない。
        if interval is not None:
            self._painters["widgets"].wait_first(1)

    def _take_layers(self) -> None:
        """でき上がった層を受け取る。古い並びに合わせた物は捨てる。"""
        for name, painter in self._painters.items():
            made = painter.take()
            if made is None or made[0] != self._scene.layout:
                continue
            if name == "areas":
                self._scene.set_areas(made[1])
            else:
                self._scene.set_tiles(name, made[1])

    def _open_window(self, place) -> None:
        """場所に合わせた窓を新しく作って付け、描く面を用意する。"""
        self._use_place(place)
        self._destroy_window()
        for step in (self._create_window, self._attach):
            result = step()
            if not result.ok:
                raise OSError(result.message)
        if _user32().GetParent(self.hwnd) != self.workerw:
            raise OSError("アニメーション壁紙をデスクトップに接続できません")
        self._open_surface()

    def _open_surface(self) -> None:
        from .d2d import Surface

        layout = self._scene.layout
        self._surface = Surface(self.hwnd, layout.width, layout.height)

    def _drop_surface(self) -> None:
        surface, self._surface = self._surface, None
        if surface is not None:
            surface.close()

    def _destroy_window(self) -> None:
        self._drop_surface()
        hwnd, self.hwnd = self.hwnd, None
        if hwnd and _user32().IsWindow(hwnd):
            _user32().DestroyWindow(hwnd)

    def _window_is_placed(self) -> bool:
        """窓と親が両方生きていて、つながっているか。"""
        user32 = _user32()
        return bool(
            self.hwnd and user32.IsWindow(self.hwnd)
            and self.workerw and user32.IsWindow(self.workerw)
            and user32.GetParent(self.hwnd) == self.workerw)

    def _draw_frame(self, seconds) -> bool:
        """動きを seconds 秒進めて 1 コマ描く。False なら描き直しが要る。"""
        self._take_layers()
        self._scene.advance(seconds)
        self._surface.begin()
        self._scene.draw(self._surface)
        if not self._surface.end():
            return False
        self.frame_count += 1
        self._repaint = False
        return True

    def _try_frame(self, seconds, now) -> bool:
        """1 コマ描く。描けなければ、直し方を決めて False を返す。

        親ごと消えたのなら付け直しに任せる。デスクトップがあるのに
        描けない状態が _TROUBLE_LIMIT 秒続いたら、failure に理由を
        入れて終わる。
        """
        reason = "描画の面が定まりません"
        try:
            if self._draw_frame(seconds):
                self._trouble_at = None
                return True
        except OSError as exc:
            reason = str(exc)
            self._drop_surface()
        self._note_trouble(reason, now)
        return False

    def _note_trouble(self, reason, now) -> None:
        """描けなかったことを記し、長く続いていたら終わらせる。

        PC が眠っていた時間も時計は進む。起きた直後の GPU の立ち直りを
        待てるよう、1 回の失敗で足す時間には上限を付ける。
        """
        self._check_at = min(self._check_at, now + _RETRY_INTERVAL)
        if not _user32().IsWindow(self.workerw):
            self._trouble_at = None
            return
        if self._trouble_at is None:
            self._trouble_time = 0.0
        else:
            self._trouble_time += min(now - self._trouble_at, _TROUBLE_STEP)
        self._trouble_at = now
        if self._trouble_time >= _TROUBLE_LIMIT:
            self._fail(f"アニメーションを描画できません: {reason}")

    def _fail(self, reason) -> None:
        logger.error("アニメーション壁紙を止めます: %s", reason)
        self.failure = reason
        self._stop_event.set()

    def _check_desktop(self, now) -> None:
        """窓がデスクトップの正しい場所にあるか確かめ、違えば直す。"""
        self._resting = _screen_is_hidden()
        if self._resting:
            self._trouble_at = None
        try:
            if not self._window_is_placed():
                self._drop_surface()
                place = find_desktop()
                if place is None:
                    return          # Explorer が戻るまで待つ
                self._refresh_layout()
                self._open_window(place)
            else:
                self._keep_order()
                if self._refresh_layout():
                    self._drop_surface()
                self._fit_window()
                if self._surface is None:
                    self._open_surface()
        except OSError as exc:
            self._drop_surface()
            self._note_trouble(str(exc), now)

    def _refresh_layout(self) -> bool:
        """モニターの並びが変わっていたら合わせる。変わったかを返す。"""
        try:
            layout = self._screen_layout()
        except ValueError:
            return False            # 画面の切り替えの途中。次の回に任せる
        if layout == self._scene.layout:
            return False
        self._scene.relayout(layout)
        for painter in self._painters.values():
            painter.request()
        return True

    def _keep_order(self) -> None:
        """raised で、アイコンの層のすぐ下にいるようにする。"""
        if self.form != "raised":
            return
        user32 = _user32()
        if not user32.IsWindow(self._below):
            self._below = user32.FindWindowExW(
                self.workerw, None, "SHELLDLL_DefView", None)
        if self._below and \
                user32.GetWindow(self.hwnd, _GW_HWNDPREV) != self._below:
            user32.SetWindowPos(
                self.hwnd, self._below, 0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)

    def _fit_window(self) -> None:
        """窓の場所と大きさを、モニターの並びに合わせる。

        窓は親と一緒に動く。Explorer が親を動かすのは、モニターの並びが
        変わったあとになることがあるので、大きさだけでなく、今いる画面上の
        場所も毎回確かめる。
        """
        from ctypes import byref, wintypes

        user32 = _user32()
        rect = wintypes.RECT()
        user32.GetWindowRect(self.hwnd, byref(rect))
        layout = self._scene.layout
        left, top, _width, _height = self.cover_rect()
        if (rect.left, rect.top, rect.right, rect.bottom) != (
                left, top, left + layout.width, top + layout.height):
            user32.SetWindowPos(
                self.hwnd, self._below, *self._child_origin(),
                layout.width, layout.height, _SWP_NOACTIVATE)

    def _child_origin(self) -> tuple:
        """仮想画面の左上が、親の窓の中でどこに当たるか。"""
        from ctypes import byref, wintypes

        x, y, _width, _height = self.cover_rect()
        point = wintypes.POINT(x, y)
        _user32().MapWindowPoints(None, self.workerw, byref(point), 1)
        return point.x, point.y

    def _run_effect(self) -> None:
        """stop() されるか描けなくなるまで描き続け、最後に片付ける。"""
        if threading.get_ident() != self._owner_thread:
            raise RuntimeError("start() と同じスレッドで呼んでください")
        try:
            with _dpi.physical_pixels():
                self._effect_loop()
        except Exception as exc:
            logger.exception("アニメーション壁紙が止まりました")
            self._fail(f"アニメーションを続けられません: {exc}")
        finally:
            self.stop()

    def _effect_loop(self) -> None:
        from .animated_effects import FramePacer

        user32 = _user32()
        clock = time.perf_counter
        pacer = FramePacer(_dwm_flush, clock)
        self._check_at = last = clock()
        while not self._stop_event.is_set():
            # 親が Explorer の窓なので、メッセージを溜めるとデスクトップの
            # 操作まで待たせる。毎コマ空にする。
            _dispatch_messages(user32)
            now = clock()
            if now >= self._check_at:
                self._check_at = now + _CHECK_INTERVAL
                self._check_desktop(now)
            if self._surface is None or (self._resting and not self._repaint):
                user32.MsgWaitForMultipleObjectsEx(
                    0, None, int(_IDLE_WAIT * 1000),
                    _QS_ALLINPUT, _MWMO_INPUTAVAILABLE)
                last = clock()      # 休んだ時間は、動きを進めない
                continue
            self._try_frame(now - last, now)
            last = now
            pacer.wait()

    def _close_effect(self) -> None:
        """窓・描く面・別スレッドを片付ける。何度呼んでもよい。"""
        for painter in self._painters.values():
            painter.stop()
        self._painters = {}
        had_window = bool(self.hwnd)
        self._destroy_window()
        user32 = _user32()
        self._window_class_registration = _unregister_owned_class(
            user32, self._window_class_registration)
        if had_window and user32.IsWindow(self.workerw):
            # 最後の 1 コマが残らないよう、親に壁紙を描き直させる。
            user32.RedrawWindow(self.workerw, None, None, _RDW_ALL)

    def stop(self) -> None:
        """再生を止め、描画ウィンドウを片付ける。

        窓は作ったスレッドしか壊せない。泡・ゼリーをほかのスレッドから
        止めたときは合図だけを送り、片付けは描画のループが行う。
        """
        self._stop_event.set()
        if self.backend == "effect":
            if threading.get_ident() == self._owner_thread:
                self._close_effect()
            return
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
            self.pump_messages()
        except KeyboardInterrupt:
            pass
        except OSError as exc:
            return LiveResult(False, str(exc))
        finally:
            self.stop()
        if self.failure is not None:
            return LiveResult(False, self.failure)
        return LiveResult(True, "動く壁紙を終了しました")

    def pump_messages(self) -> None:
        """開始済みセッションのメッセージループだけを回す。

        run() と違い start() は呼ばない。watch やトレイのように
        開始（start_live_wallpaper）と常駐を別々に扱う経路が、
        別スレッドでこれを回すことで、フレーム描画とウィジェット
        更新のタイマーの合図をセッションへ届ける。stop() で終わる。
        泡・ゼリーでは start() と同じスレッドで呼ぶ。自分から止まった
        ときは、戻ったあとの failure に理由が入っている。
        """
        if self.backend == "effect":
            self._run_effect()
        else:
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
        """描画ウィンドウを親の子にして、画面いっぱいに広げる。

        子の窓としての形は、SetParent より先に整える。あとから変えると、
        Windows が親の側の扱い（座標や重なり）を直さないため。
        """
        import ctypes

        user32 = _user32()
        style = user32.GetWindowLongW(self.hwnd, _GWL_STYLE)
        user32.SetWindowLongW(
            self.hwnd, _GWL_STYLE, (style & ~_WS_POPUP) | _WS_CHILD,
        )
        if self.form == "raised" and not user32.SetLayeredWindowAttributes(
                self.hwnd, 0, 255, _LWA_ALPHA):
            return LiveResult(
                False,
                f"描画ウィンドウを不透明にできません"
                f"（エラー {ctypes.get_last_error()}）",
            )
        user32.SetParent(self.hwnd, self.workerw)
        # 親のクライアント原点は仮想画面の原点に当たるので、(0, 0) から
        # 仮想画面全体の大きさに広げる。
        _vx, _vy, width, height = self.cover_rect()
        x, y = self._child_origin() if self.backend == "effect" else (0, 0)
        user32.SetWindowPos(
            self.hwnd, self._below, x, y, width, height,
            _SWP_NOACTIVATE | _SWP_SHOWWINDOW,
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
        """重ね表示の窓を動画の窓と同じ親に付け、その手前に置く。"""
        user32 = _user32()
        user32.SetParent(self.overlay_hwnd, self.workerw)
        style = user32.GetWindowLongW(self.overlay_hwnd, _GWL_STYLE)
        user32.SetWindowLongW(
            self.overlay_hwnd, _GWL_STYLE,
            (style & ~_WS_POPUP) | _WS_CHILD | _WS_VISIBLE,
        )
        # 動画の窓と同じく、全モニタを覆う仮想画面全体に広げる。
        _vx, _vy, width, height = self.cover_rect()
        # 同じ親の中で一番手前（raised ではアイコンの層のすぐ下）に
        # して、動画の窓より上に描かれるようにする。
        user32.SetWindowPos(
            self.overlay_hwnd, self._below, 0, 0, width, height,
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
            return
        was_mpv = self.backend == "mpv" and self._mpv_process is not None
        mpv_path = shutil.which("mpv") if was_mpv else None
        self._stop_mpv()
        place = find_desktop()
        if place is None:
            self.workerw = None
            return
        self._use_place(place)
        if not self.hwnd or not user32.IsWindow(self.hwnd):
            self._create_window()
        self._attach()
        if was_mpv and mpv_path:
            self._start_mpv(mpv_path)
        self._ensure_overlay_attached()
        self._started_at = time.monotonic()

    def _window_proc(self, hwnd, msg, wparam, lparam):
        user32 = _user32()
        if msg == _WM_PAINT:
            if self.backend == "effect":
                # 絵は描画のループが出す。ここでは頼まれた印だけを残す。
                user32.ValidateRect(hwnd, None)
                self._repaint = True
            else:
                self._paint()
            return 0
        if msg in (_WM_DISPLAYCHANGE, _WM_DESTROY):
            # 次の見張りを待たずに、大きさや付けた先を確かめ直す。
            self._check_at = 0.0
        if msg == _WM_ERASEBKGND:
            return 1
        if msg == _WM_TIMER:
            if wparam == _TIMER_FRAME:
                self._paint()
            elif wparam == _TIMER_WATCH:
                self._ensure_attached()
            elif wparam == _TIMER_WIDGETS:
                self._on_widget_timer()
            return 0
        if msg == _WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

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
        user32 = _user32()
        user32.SetTimer(self.hwnd, _TIMER_WATCH, _WATCH_INTERVAL_MS, None)
        if self.backend == "frames" and self._plan is not None:
            interval_ms = max(10, int(self._plan.interval * 1000))
            user32.SetTimer(self.hwnd, _TIMER_FRAME, interval_ms, None)
        widget_interval = self.widget_refresh_interval()
        if widget_interval is not None:
            widget_ms = max(100, int(widget_interval * 1000))
            user32.SetTimer(self.hwnd, _TIMER_WIDGETS, widget_ms, None)

        while not self._stop_event.is_set():
            if not _dispatch_messages(user32, limit=1):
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
