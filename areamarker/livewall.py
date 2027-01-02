"""デスクトップの表示。アイコンの後ろに自分の窓を置き、そこへ描く。

利用者の Windows の壁紙の設定は変えない。窓はその手前に重なるだけなので、
止めれば元の壁紙がそのまま見える。窓を置く場所は Windows の版で違うので、
find_desktop が見分ける。

- raised（Windows 11 24H2 以降）: Progman（デスクトップの窓）が
  WS_EX_NOREDIRECTIONBITMAP を持つ。自分の窓は Progman の子にし、
  アイコンの層（SHELLDLL_DefView）のすぐ下に置く。Progman 自身は絵を
  持たないため、子の窓は WS_EX_LAYERED（不透明度 255）でないと映らない。
- classic（それより前）: Progman に未公開メッセージ 0x052C を送ると、
  アイコンの後ろに WorkerW という窓ができる。自分の窓はその子にする。

Explorer が再起動するとどちらの親も消え、自分の窓も一緒に消える。
動いている間は 1 秒ごとに見張り、消えていたら作り直して付け直す。

窓は 1 つで、全てのモニターを覆う。何も出さないモニター（"off"）の所は
窓に穴をあけ、本物の壁紙を見せる。1 コマの中身は animated_effects が
持ち、ここは窓とデスクトップとの関係と、背景（利用者の壁紙・画像・動画・
写真）を用意する物の出し入れを受け持つ。描くのは絵が変わるときだけで、
泡・ゼリーは画面の更新に、動画は動画のコマに合わせる。

窓を作る・描く・片付けるは全て start() を呼んだスレッドで行い、
stop() と update_groups() だけは、ほかのスレッドから呼んでもよい。
Windows 以外・失敗時は例外にせず LiveResult(ok=False) で理由を返す。
"""

from __future__ import annotations

import functools
import logging
import sys
import threading
import time
from dataclasses import dataclass
from uuid import uuid4

from . import config as _config
from . import dpi as _dpi
from . import monitors as _monitors
from . import wallpaper as _wallpaper
from .photoframe_player import PhotoPlayer
from .video import VideoStream

logger = logging.getLogger(__name__)

__all__ = [
    "LiveResult",
    "LiveWallpaper",
    "DesktopPlace",
    "find_desktop",
    "find_candidates",
    "choose_place",
    "WM_SPAWN_WORKERW",
]

#: Progman に WorkerW を作らせる未公開メッセージ
WM_SPAWN_WORKERW = 0x052C

#: そのメッセージに付ける値 (wParam, lParam)。新旧どちらの並びでも通じる
SPAWN_WORKERW_ARGS = (0xD, 0x1)

#: 描画ウィンドウのクラス名
WINDOW_CLASS_NAME = "AreaMarkerLiveWallpaper"

# Win32 の定数（Windows 経路でのみ使う）
_WS_CHILD = 0x40000000
_WS_POPUP = 0x80000000
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOREDIRECTIONBITMAP = 0x00200000
_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_PAINT = 0x000F
_WM_ERASEBKGND = 0x0014
_WM_DISPLAYCHANGE = 0x007E
_SMTO_NORMAL = 0x0000
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040
_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_GW_HWNDPREV = 3
_LWA_ALPHA = 0x00000002
_GA_ROOT = 2
_SM_SWAPBUTTON = 23
_VK_LBUTTON, _VK_RBUTTON = 0x01, 0x02
_RDW_ALL = 0x0001 | 0x0004 | 0x0080   # INVALIDATE | ERASE | ALLCHILDREN
_RGN_OR = 2
_QS_ALLINPUT = 0x04FF
_MWMO_INPUTAVAILABLE = 0x0004

# 見張りと、描けなくなったときの待ち方（秒）
_CHECK_INTERVAL = 1.0
_RETRY_INTERVAL = 0.25
_IDLE_WAIT = 0.2
# 利用者の壁紙と背景の画像が替わっていないかを確かめる間隔（秒）
_BACKGROUND_INTERVAL = 3.0
# 動画の次のコマが届いていないときに、もう一度見るまでの時間（秒）
_LATE_WAIT = 0.03
# 窓はあるのに描けない状態がこれだけ続いたら、直らない失敗とみなす。
# 画面の切り替えや GPU の復帰の間は、短い失敗が普通に起きるため待つ。
_TROUBLE_LIMIT = 5.0
# 1 回の失敗で上の時間に足す上限。描き直しの間隔より長くとる。
_TROUBLE_STEP = 1.0
# 描いても誰にも見えない状態: 画面のロック中と、全画面の Direct3D
_HIDDEN_STATES = (1, 3)


@dataclass
class LiveResult:
    """表示の開始結果。ok が False のとき message に理由が入る。"""

    ok: bool
    message: str


def _is_windows() -> bool:
    return sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# 純粋な部分（試験できる形）
#
# ウィンドウの事実は (hwnd, クラス名, SHELLDLL_DefView を子に持つか) の
# 3 つ組で表す。top_windows は EnumWindows の列挙順（Z オーダー順）、
# progman_children は Progman の子の列挙順。
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DesktopPlace:
    """窓を置く場所。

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


# ---------------------------------------------------------------------------
# Windows 経路（ctypes）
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
    user32.SetWindowRgn.argtypes = [
        wintypes.HWND, wintypes.HANDLE, wintypes.BOOL,
    ]
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    return user32


def _region(rects):
    """(左, 上, 幅, 高さ) の矩形を合わせた、窓の形を作る。"""
    import ctypes
    from ctypes import wintypes

    gdi32 = _library("gdi32")
    gdi32.CreateRectRgn.restype = wintypes.HANDLE
    gdi32.CombineRgn.argtypes = [
        wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE, ctypes.c_int]
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    whole = gdi32.CreateRectRgn(0, 0, 0, 0)
    for left, top, width, height in rects:
        part = gdi32.CreateRectRgn(left, top, left + width, top + height)
        gdi32.CombineRgn(whole, whole, part, _RGN_OR)
        gdi32.DeleteObject(part)
    return whole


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


class _RightButton:
    """デスクトップの右クリックを見張る。

    ボタンの状態を読むだけで、押した知らせは奪わない。デスクトップのメニューは
    いつもどおり出る。
    """

    def __init__(self, user32):
        self._user32 = user32
        self._held = False

    def pressed(self):
        """前に呼んでから、デスクトップで押されたら、仮想画面での (x, y)。"""
        from ctypes import byref, wintypes

        user32 = self._user32
        # 読めるのは左右を入れ替える前のボタンなので、設定に合わせて選ぶ。
        state = user32.GetAsyncKeyState(
            _VK_LBUTTON if user32.GetSystemMetrics(_SM_SWAPBUTTON)
            else _VK_RBUTTON)
        held, self._held = self._held, bool(state & 0x8000)
        # 下の桁は、見ていない間に押して離されたことを表す。
        if not (state & 1 or (self._held and not held)):
            return None
        point = wintypes.POINT()
        if not user32.GetCursorPos(byref(point)):
            return None
        root = user32.GetAncestor(user32.WindowFromPoint(point), _GA_ROOT)
        if not root or _class_name(user32, root) not in ("Progman", "WorkerW"):
            return None          # ほかのアプリの窓の上
        return point.x, point.y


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
    """デスクトップの表示 1 回分。

    start() で窓をデスクトップに付けて最初の 1 コマを描き、
    pump_messages() が描き続ける。run() は 2 つを続けて行う。stop() で
    終わる。Windows 以外では start() が LiveResult(ok=False) を返す。

    - groups: エリアの一覧。rect は、主モニターの左上を (0, 0) とする
      実画素の座標（positions.areas_from_positions の形）
    - config: 設定（config.load_config の形）。モニターごとの内容も持つ
    - monitor_lister: モニターの一覧を返す関数（monitors.list_monitors の形）
    - stop_event: 止める合図の Event。自分から止まったときには立てない
    - widget_layer: (image, area_rects) へウィジェットを描く関数
    - widget_interval: それを描き直す間隔（秒）
    - on_problem: 動画を再生できないなど、一部だけ出せない理由を受け取る
      関数。同じ理由では 1 度しか呼ばない。別のスレッドから呼ぶ

    次の 3 つは外から読んでよい。

    - form: 窓を置いた場所の形式（"raised" か "classic"）
    - frame_count: 描いたコマの数
    - failure: 途中で自分から止まった理由。無ければ None
    """

    def __init__(self, groups=None, config=None, *, monitor_lister=None,
                 widget_layer=None, widget_interval=None, stop_event=None,
                 on_problem=None):
        self.groups = groups
        self.config = config or {}
        self.form = None
        self.frame_count = 0
        self.failure = None
        self.hwnd = None
        self.workerw = None          # 親にした窓（raised では Progman）
        self._below = None           # この窓のすぐ下に置く（raised だけ）
        self._monitor_lister = monitor_lister or _monitors.list_monitors
        self._widget_layer = widget_layer
        self._widget_interval = widget_interval
        self._on_problem = on_problem or (lambda reason: None)
        self._reported = set()       # もう伝えた理由
        self._stop_event = stop_event if stop_event is not None else threading.Event()
        self._window_class_registration = None
        self._shape = None           # 今の窓の形。穴が無ければ None
        self._scene = None           # animated_effects.EffectScene
        self._surface = None         # d2d.Surface。描けない間は None
        self._painters = {}          # 層の名前 -> LayerPainter
        self._backgrounds = None     # 最後に用意した背景の (並び, 元, 絵)
        self._videos = {}            # 動画のパス -> VideoStream
        self._photos = None          # PhotoPlayer
        self._photo_sizes = set()
        self._ended = set()          # 止まった、動く背景の種類とパス
        self._owner_thread = None    # 窓を作ったスレッド
        self._check_at = 0.0         # 次にデスクトップを確かめる時刻
        self._trouble_at = None      # 最後に描けなかった時刻
        self._trouble_time = 0.0     # 描けないまま過ぎた秒数
        self._resting = False        # 見えないので描画を休んでいる
        self._repaint = False        # 絵が変わっていなくても描き直す

    def start(self) -> LiveResult:
        """窓を付ける。最初の 1 コマが描けてから成功を返す。"""
        if not _is_windows():
            return LiveResult(
                False,
                f"この OS ({sys.platform}) ではデスクトップの表示に対応していません",
            )
        self._owner_thread = threading.get_native_id()
        try:
            with _dpi.physical_pixels():
                self._open()
        except Exception as exc:
            logger.exception("デスクトップの表示を開始できません")
            self._close()
            return LiveResult(False, f"デスクトップの表示を開始できません: {exc}")
        return LiveResult(
            True, f"デスクトップの表示を開始しました（形式: {self.form}）")

    def _open(self) -> None:
        from .animated_effects import EffectScene

        place = find_desktop()
        if place is None:
            raise OSError("デスクトップの窓が見つかりません")
        self._scene = EffectScene(self._screen_layout(), self.config)
        # 窓を出してから待たせないよう、画像は先に作る。
        self._start_painters()
        self._take_layers()
        self._sync_sources()
        self._open_window(place)
        # 面は、できた直後に作り直しを求めることがある。
        for _ in range(3):
            self._take_layers()
            if self._draw_frame(0):
                return
        raise OSError("最初の 1 コマを描けませんでした")

    def _screen_layout(self):
        """今のモニターの並び。大きさが分からなければ ValueError。"""
        from .animated_effects import ScreenLayout

        return ScreenLayout.from_monitors(self._monitor_lister(), self.config)

    def update_groups(self, groups) -> None:
        """エリアの一覧を差し替える。どのスレッドから呼んでもよい。

        エリアとウィジェットの層だけを裏で作り直し、でき次第差し替える。
        変わっていないエリアの揺れは止まらず、最初にも戻らない。
        """
        self.groups = groups
        for name in ("areas", "widgets"):
            painter = self._painters.get(name)
            if painter is not None:
                painter.request()

    def _wake(self) -> None:
        """描くスレッドが待っていたら起こす。どのスレッドから呼んでもよい。"""
        _user32().PostThreadMessageW(self._owner_thread, _WM_NULL, 0, 0)

    def _report(self, reason) -> None:
        if reason not in self._reported:
            self._reported.add(reason)
            logger.warning("%s", reason)
            self._on_problem(reason)

    # -- 層と背景 --------------------------------------------------------

    def _start_painters(self) -> None:
        """エリア・背景・ウィジェットを別スレッドで描き始め、最初の分を待つ。"""
        from .animated_effects import LayerPainter, area_layer, widget_tiles

        # 層は、どの並びに合わせて作ったかと組にして渡す（_take_layers）。
        def paint_areas():
            layout = self._scene.layout
            return layout, area_layer(self.groups, layout, self.config)

        def paint_widgets():
            layout = self._scene.layout
            return layout, widget_tiles(
                self._widget_layer, self.groups, layout, self.config)

        self._painters = {
            "areas": LayerPainter(paint_areas, name="エリア", made=self._wake),
            "backgrounds": LayerPainter(
                self._paint_backgrounds, _BACKGROUND_INTERVAL, name="背景",
                made=self._wake),
        }
        if self._widget_layer is not None:
            self._painters["widgets"] = LayerPainter(
                paint_widgets, max(0.1, self._widget_interval or 60.0),
                name="ウィジェット", made=self._wake)
        for painter in self._painters.values():
            painter.start()
        for name, label in (("areas", "エリア"), ("backgrounds", "背景")):
            painter = self._painters[name]
            if not painter.wait_first(10):
                raise OSError(f"{label}の用意が終わりません")
            if painter.error is not None:
                raise painter.error
        # ウィジェットは利用者の作った物もあり、遅くても待ち続けない。
        if "widgets" in self._painters:
            self._painters["widgets"].wait_first(1)

    def _paint_backgrounds(self):
        """モニターごとの、動かない背景を作る。変わっていなければ None。

        動画と写真のモニターにも利用者の壁紙を用意し、始まる前と、再生
        できないときに見せる。
        """
        from .animated_effects import Picture

        layout = self._scene.layout
        output = _config.output_path(self.config)
        sources = {}
        found = _wallpaper.read_wallpapers(layout.monitors, output)
        for monitor, content, wallpaper in zip(
                layout.monitors, layout.contents, found):
            if content.look is None:
                continue
            chosen = wallpaper
            if content.background == "image":
                image = _wallpaper.chosen_image(content.path)
                if image is None:
                    self._report(f"背景の画像がありません: {content.path}")
                chosen = image or wallpaper
            sources[self._scene.place_key(monitor)] = (
                chosen, monitor.rect, wallpaper)
        last = self._backgrounds
        if last is not None and last[:2] == (layout, sources):
            return None
        kept = {} if last is None or last[0] != layout else {
            last[1][key]: picture for key, picture in last[2].items()}
        pictures = {}
        by_key = {self._scene.place_key(m): m for m in layout.monitors}
        for key, source in sources.items():
            if source not in kept:
                kept[source] = Picture.from_image(self._paint_background(
                    source, by_key[key], layout.monitors))
            pictures[key] = kept[source]
        self._backgrounds = layout, sources, pictures
        return layout, pictures

    def _paint_background(self, source, monitor, monitors):
        """背景の画像を開けなければ利用者の壁紙、それも駄目なら色にする。"""
        chosen, _rect, wallpaper = source
        for candidate in dict.fromkeys((chosen, wallpaper)):
            try:
                return _wallpaper.paint_wallpaper(candidate, monitor, monitors)
            except OSError as exc:
                if candidate is not wallpaper:
                    self._report(f"背景の画像を使えません。\n{exc}")
                else:
                    logger.warning("壁紙を読めません: %s", exc)
        return _wallpaper.paint_wallpaper(
            _wallpaper.Wallpaper(color=wallpaper.color), monitor, monitors)

    def _take_layers(self) -> bool:
        """でき上がった層を受け取る。古い並びに合わせた物は捨てる。"""
        changed = False
        for name, painter in self._painters.items():
            made = painter.take()
            if made is None or made[0] != self._scene.layout:
                continue
            changed = True
            if name == "areas":
                self._scene.set_areas(made[1])
            elif name == "backgrounds":
                self._scene.set_pictures(made[1])
            else:
                self._scene.set_tiles(name, made[1])
        return changed

    # -- 動く背景（動画と写真） ------------------------------------------

    def _sync_sources(self) -> None:
        """今の並びで要る動画と写真だけを動かす。

        同じ動画を映すモニターがいくつあっても、取り出すのは 1 回にする。
        """
        layout = self._scene.layout
        boxes, sizes = {}, set()
        for monitor, content in zip(layout.monitors, layout.contents):
            size = monitor.width, monitor.height
            key = self._scene.live_key(content, monitor)
            if key is None:
                continue
            if key[0] == "photo":
                sizes.add(size)
            elif content.path is None:
                self._report("動画のモニターに、動画ファイルが指定されていません")
            else:
                boxes[content.path] = tuple(map(
                    max, boxes.get(content.path, size), size))
        for path in list(self._videos):
            if boxes.get(path) != self._videos[path].box:
                self._videos.pop(path).stop()
            if path not in boxes:
                self._scene.set_live(("video", path), None)
        for path in set(boxes) - set(self._videos):
            stream = self._videos[path] = VideoStream(
                path, boxes[path], _config.video_fps(self.config),
                functools.partial(self._source_ended, ("video", path)))
            stream.start()
        if sizes != self._photo_sizes:
            self._stop_photos()
            self._photo_sizes = sizes
            if sizes:
                self._photos = PhotoPlayer(
                    _config.photoframe_config(self.config), sizes,
                    _config.animation_enabled(self.config),
                    functools.partial(self._source_ended, ("photo", None)),
                    self._wake)
                self._photos.start()

    def _stop_photos(self) -> None:
        photos, self._photos = self._photos, None
        if photos is not None:
            photos.stop()
        for size in self._photo_sizes:
            self._scene.set_live(("photo", size), None)
        self._photo_sizes = set()

    def _source_ended(self, name, reason) -> None:
        """動画か写真が続けられなくなった。別のスレッドから呼ばれる。"""
        self._report(reason)
        self._ended.add(name)
        self._wake()

    def _take_live(self, now) -> bool:
        """描く時刻になった動画のコマと、新しい写真を受け取る。"""
        from .animated_effects import Picture

        changed = False
        for path, stream in self._videos.items():
            frame = stream.frame(now)
            if frame is not None:
                self._scene.set_live(("video", path), frame)
                changed = True
        if self._photos is not None:
            for size, image in self._photos.take().items():
                self._scene.set_live(("photo", size), Picture(
                    *size, data=bytearray(image.tobytes("raw", "BGRX"))))
                changed = True
        while self._ended:
            kind, path = self._ended.pop()
            names = [("video", path)] if kind == "video" else [
                ("photo", size) for size in self._photo_sizes]
            for name in names:
                self._scene.set_live(name, None)
            changed = True
        return changed

    def _live_wait(self, now) -> float:
        """次に描く動画のコマまでの秒数。動画が無ければ、見張りの間隔。"""
        waits = [_CHECK_INTERVAL]
        for path, stream in self._videos.items():
            if not stream.failed:
                waits.append(_LATE_WAIT if stream.due is None
                             or stream.due <= now else stream.due - now)
        return min(waits)

    # -- 窓 --------------------------------------------------------------

    def _use_place(self, place) -> None:
        self.form, self.workerw = place.form, place.parent
        self._below = place.below

    def _open_window(self, place) -> None:
        """場所に合わせた窓を新しく作って付け、描く面を用意する。"""
        self._use_place(place)
        self._destroy_window()
        self._create_window()
        self._attach()
        if _user32().GetParent(self.hwnd) != self.workerw:
            raise OSError("窓をデスクトップに接続できません")
        self._open_surface()

    def _create_window(self) -> None:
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
                raise OSError("描画ウィンドウクラスを登録できません")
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
            raise OSError(f"描画ウィンドウを作れませんでした"
                          f"（エラー {ctypes.get_last_error()}）")
        self.hwnd = hwnd

    def _attach(self) -> None:
        """描画ウィンドウを親の子にして、全てのモニターを覆う。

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
            raise OSError(f"描画ウィンドウを不透明にできません"
                          f"（エラー {ctypes.get_last_error()}）")
        user32.SetParent(self.hwnd, self.workerw)
        self._shape = None
        self._shape_window()
        layout = self._scene.layout
        user32.SetWindowPos(
            self.hwnd, self._below, *self._child_origin(),
            layout.width, layout.height, _SWP_NOACTIVATE | _SWP_SHOWWINDOW,
        )
        if not user32.IsWindow(self.workerw):
            raise OSError("デスクトップの窓が既に消えています")

    def _shape_window(self) -> None:
        """何も出さないモニターの所だけ窓に穴をあけ、本物の壁紙を見せる。

        つないだばかりで背景がまだ届いていないモニターも、届くまで同じ。
        """
        scene, layout = self._scene, self._scene.layout
        shape = [layout.screen(index) for index in layout.shown()
                 if scene.ready(index)]
        if len(shape) == len(layout.monitors):
            shape = None
        if shape == self._shape:
            return
        if not _user32().SetWindowRgn(
                self.hwnd, None if shape is None else _region(shape), True):
            raise OSError("窓の形を決められません")
        self._shape = shape

    def _open_surface(self) -> None:
        from .d2d import Surface

        layout = self._scene.layout
        self._surface = Surface(self.hwnd, layout.width, layout.height)
        self._repaint = True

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
        self._scene.advance(seconds)
        self._surface.begin()
        self._scene.draw(self._surface)
        if not self._surface.end():
            return False
        self._shape_window()    # 背景が届いた所を、描き終えてから見せる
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
            self._fail(f"壁紙を描画できません: {reason}")

    def _fail(self, reason) -> None:
        logger.error("デスクトップの表示を止めます: %s", reason)
        self.failure = reason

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
                    self._shape_window()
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
        self._sync_sources()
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
        if (rect.left, rect.top, rect.right, rect.bottom) != (
                layout.left, layout.top, layout.left + layout.width,
                layout.top + layout.height):
            user32.SetWindowPos(
                self.hwnd, self._below, *self._child_origin(),
                layout.width, layout.height, _SWP_NOACTIVATE)

    def _child_origin(self) -> tuple:
        """仮想画面の左上が、親の窓の中でどこに当たるか。"""
        from ctypes import byref, wintypes

        layout = self._scene.layout
        point = wintypes.POINT(layout.left, layout.top)
        _user32().MapWindowPoints(None, self.workerw, byref(point), 1)
        return point.x, point.y

    def _window_proc(self, hwnd, msg, wparam, lparam):
        user32 = _user32()
        if msg == _WM_PAINT:
            # 絵は描画のループが出す。ここでは頼まれた印だけを残す。
            user32.ValidateRect(hwnd, None)
            self._repaint = True
            return 0
        if msg in (_WM_DISPLAYCHANGE, _WM_DESTROY):
            # 次の見張りを待たずに、大きさや付けた先を確かめ直す。
            self._check_at = 0.0
        if msg == _WM_ERASEBKGND:
            return 1
        if msg == _WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -- 描き続ける ------------------------------------------------------

    def run(self) -> LiveResult:
        """start() してから、終わるまで描き続ける（コマンド用）。

        stop() が別スレッドから呼ばれるか、KeyboardInterrupt で終わる。
        """
        result = self.start()
        if not result.ok:
            return result
        try:
            self.pump_messages()
        except KeyboardInterrupt:
            pass
        if self.failure is not None:
            return LiveResult(False, self.failure)
        return LiveResult(True, "デスクトップの表示を終了しました")

    def pump_messages(self) -> None:
        """stop() されるか描けなくなるまで描き続け、最後に片付ける。

        start() と同じスレッドで呼ぶ。自分から止まったときは、戻った
        あとの failure に理由が入っている。
        """
        if threading.get_native_id() != self._owner_thread:
            raise RuntimeError("start() と同じスレッドで呼んでください")
        try:
            with _dpi.physical_pixels():
                self._loop()
        except Exception as exc:
            logger.exception("デスクトップの表示が止まりました")
            self._fail(f"デスクトップの表示を続けられません: {exc}")
        finally:
            self._close()

    def _loop(self) -> None:
        from .animated_effects import FramePacer

        user32 = _user32()
        clock = time.perf_counter
        pacer = FramePacer(_dwm_flush, clock)
        self._check_at = clock()
        last = None         # 前の動くコマの時刻。止まっていたあとは None
        button = _RightButton(user32)

        def rest(seconds):
            user32.MsgWaitForMultipleObjectsEx(
                0, None, max(1, int(seconds * 1000)),
                _QS_ALLINPUT, _MWMO_INPUTAVAILABLE)

        while self.failure is None and not self._stop_event.is_set():
            # 親が Explorer の窓なので、メッセージを溜めるとデスクトップの
            # 操作まで待たせる。毎回空にする。
            _dispatch_messages(user32)
            pressed = button.pressed()
            now = clock()
            if now >= self._check_at:
                self._check_at = now + _CHECK_INTERVAL
                self._check_desktop(now)
            if self._surface is None or (self._resting and not self._repaint):
                rest(_IDLE_WAIT)
                last = None         # 休んだ時間は、動きを進めない
                continue
            changed = self._take_layers()
            if pressed is not None:
                layout = self._scene.layout
                self._scene.poke(pressed[0] - layout.left, pressed[1] - layout.top)
            changed = self._take_live(now) or changed or self._repaint
            moving = self._scene.moving
            if changed or moving:
                # 動き出しの最初のコマは、待っていた時間の分を進めない。
                resumed = not moving or last is None
                if not self._try_frame(0.0 if resumed else now - last, now):
                    self._repaint = True
                    pacer.wait()
            last = now if moving else None
            if moving:
                pacer.wait()
            elif not self._repaint:
                wait = min(self._live_wait(now), self._check_at - now)
                # 短い待ちは画面の更新で計る。Windows の普段の時計は粗い。
                if wait <= _LATE_WAIT / 2:
                    pacer.wait()
                else:
                    rest(wait - _LATE_WAIT / 2 if self._videos else wait)

    def _close(self) -> None:
        """窓・描く面・別スレッドを片付ける。何度呼んでもよい。"""
        for painter in self._painters.values():
            painter.stop()
        self._painters = {}
        for stream in self._videos.values():
            stream.stop()
        self._videos = {}
        if self._scene is not None:
            self._stop_photos()
        had_window = bool(self.hwnd)
        self._destroy_window()
        user32 = _user32()
        self._window_class_registration = _unregister_owned_class(
            user32, self._window_class_registration)
        if had_window and user32.IsWindow(self.workerw):
            # 最後の 1 コマが残らないよう、親に壁紙を描き直させる。
            user32.RedrawWindow(self.workerw, None, None, _RDW_ALL)

    def stop(self) -> None:
        """表示を終え、窓を片付ける。

        窓は作ったスレッドしか壊せない。ほかのスレッドから止めたときは
        合図だけを送り、片付けは描画のループが行う。
        """
        self._stop_event.set()
        if self._owner_thread is None:
            return
        if threading.get_native_id() == self._owner_thread:
            self._close()
        else:
            self._wake()
