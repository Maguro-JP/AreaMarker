"""Windows のタスクトレイ常駐。

ctypes で Shell_NotifyIcon を使い、トレイにアイコンと右クリック
メニューを出す。メニューの定義（項目・ラベル・動作の対応）は
build_menu / dispatch という純粋な関数に分けてあり、トレイを
開かなくても試験できる。

Windows 以外では例外を出さず、返り値で「対応していない」ことを
知らせる（apply.py と同じ流儀）。
"""

from __future__ import annotations

import ctypes
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass

# メニューのコマンド ID
MENU_REBUILD = 1001
MENU_OPEN_SETTINGS = 1002
MENU_TOGGLE_WATCH = 1003
MENU_QUIT = 1004

# 動作の名前（handlers のキーと一致させる）。
ACTION_REBUILD = "rebuild"
ACTION_OPEN_SETTINGS = "open_settings"
ACTION_TOGGLE_WATCH = "toggle_watch"
ACTION_QUIT = "quit"


@dataclass(frozen=True)
class MenuItem:
    """メニュー項目 1 つ。action は handlers のキー。"""

    command_id: int
    label: str
    action: str


@dataclass
class TrayResult:
    """トレイ常駐の結果。ok が False のとき message に理由が入る。"""

    ok: bool
    message: str


def build_menu(watching: bool, activity: str = "監視") -> tuple[MenuItem, ...]:
    """現在の状態に応じたメニュー項目の一覧を返す。

    動いているかどうかで「監視を開始／停止」のラベルが切り替わる。
    activity は動かす物の呼び名（「監視」「泡の再生」など）。
    """
    return (
        MenuItem(MENU_REBUILD, "今すぐ作り直す", ACTION_REBUILD),
        MenuItem(MENU_OPEN_SETTINGS, "設定を開く", ACTION_OPEN_SETTINGS),
        MenuItem(
            MENU_TOGGLE_WATCH,
            f"{activity}を停止" if watching else f"{activity}を開始",
            ACTION_TOGGLE_WATCH,
        ),
        MenuItem(MENU_QUIT, "終了", ACTION_QUIT),
    )


def dispatch(command_id: int, handlers, watching: bool = False) -> str | None:
    """コマンド ID に対応する動作を呼び、動作の名前を返す。

    handlers は動作の名前 -> 引数なし呼び出し可能オブジェクトの辞書。
    未知の ID や、handlers に無い動作では何も呼ばず、未知の ID では
    None を、handlers に無い既知の ID では動作の名前だけを返す。
    """
    for item in build_menu(watching):
        if item.command_id == command_id:
            handler = (handlers or {}).get(item.action)
            if handler is not None:
                handler()
            return item.action
    return None


def icon_path() -> str:
    """同梱アイコン (icon.ico) の絶対パスを返す。"""
    return os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico"
    )


def _is_windows() -> bool:
    return sys.platform.startswith("win")


#: 二重起動を見分けるための名前付きミューテックスの名前。
INSTANCE_MUTEX = "MaguroJP.AreaMarker.Tray"
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183


@contextmanager
def single_instance():
    """トレイが 1 つだけ動くようにする。先に動いていれば False を渡す。

    名前付きミューテックスは、持ち主のプロセスが異常終了しても
    Windows が片付けるので、ロックファイルと違い古い印が残らない。
    Windows 以外ではトレイ自体が動かないため、常に True を渡す。
    """
    if not _is_windows():
        yield True
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _bind(kernel32, "CreateMutexW", ctypes.c_void_p,
          ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    _bind(kernel32, "CloseHandle", ctypes.c_int, ctypes.c_void_p)
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, 0, INSTANCE_MUTEX)
    # 管理者として動いている先客のミューテックスは、開けずに拒否される。
    exists = ctypes.get_last_error() in (_ERROR_ALREADY_EXISTS, _ERROR_ACCESS_DENIED)
    try:
        yield not exists
    finally:
        if handle:
            kernel32.CloseHandle(handle)


# --- Windows 実装（ctypes） -------------------------------------------

# Win32 の定数
_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_TIMER = 0x0113
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONUP = 0x0205
_WM_APP = 0x8000
_CALLBACK_MESSAGE = _WM_APP + 1
_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_MF_STRING = 0x00000000
_TPM_RIGHTBUTTON = 0x0002
_TPM_RETURNCMD = 0x0100
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_IDI_APPLICATION = 32512
_TRAY_UID = 1
# アイコンを出せなかったときに、出し直すまでの間隔（ミリ秒）。
_ICON_RETRY_MS = 1000


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint),
        ("uFlags", ctypes.c_uint),
        ("uCallbackMessage", ctypes.c_uint),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", ctypes.c_uint),
        ("dwStateMask", ctypes.c_uint),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", ctypes.c_uint),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", ctypes.c_uint),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt", _POINT),
    ]


def _bind(dll, api: str, result, *args) -> None:
    function = getattr(dll, api)
    function.restype = result
    function.argtypes = args


def _bind_user32(user32) -> None:
    # ctypes assumes C int unless told otherwise. Win64 handles, WPARAM,
    # LPARAM and LRESULT are pointer-sized, including inside the callback.
    h, u, i = ctypes.c_void_p, ctypes.c_uint, ctypes.c_int
    w, l = ctypes.c_size_t, ctypes.c_ssize_t
    ws, wp = ctypes.c_wchar_p, ctypes.c_void_p
    pmsg = ctypes.POINTER(_MSG)
    _bind(user32, "CreatePopupMenu", h)
    _bind(user32, "AppendMenuW", i, h, u, w, ws)
    _bind(user32, "TrackPopupMenu", i, h, u, i, i, i, h, wp)
    _bind(user32, "DestroyMenu", i, h)
    _bind(user32, "GetCursorPos", i, ctypes.POINTER(_POINT))
    _bind(user32, "SetForegroundWindow", i, h)
    _bind(user32, "PostMessageW", i, h, u, w, l)
    _bind(user32, "PostQuitMessage", None, i)
    _bind(user32, "DefWindowProcW", l, h, u, w, l)
    _bind(user32, "RegisterClassW", ctypes.c_ushort, ctypes.POINTER(_WNDCLASSW))
    _bind(user32, "CreateWindowExW", h, u, ws, ws, u, i, i, i, i, h, h, h, wp)
    _bind(user32, "DestroyWindow", i, h)
    _bind(user32, "GetMessageW", i, pmsg, h, u, u)
    _bind(user32, "TranslateMessage", i, pmsg)
    _bind(user32, "DispatchMessageW", l, pmsg)
    _bind(user32, "LoadImageW", h, h, ws, u, i, i, u)
    _bind(user32, "LoadIconW", h, h, wp)
    _bind(user32, "MessageBoxW", i, h, ws, ws, u)
    _bind(user32, "RegisterWindowMessageW", u, ws)
    _bind(user32, "SetTimer", w, h, w, u, wp)
    _bind(user32, "KillTimer", i, h, w)


def _create_menu(user32, watching: bool, activity: str = "監視"):
    menu = user32.CreatePopupMenu()
    if not menu:
        raise OSError("トレイメニューを作成できませんでした")
    try:
        for item in build_menu(watching, activity):
            if not user32.AppendMenuW(menu, _MF_STRING, item.command_id, item.label):
                raise OSError(f"メニュー項目「{item.label}」を追加できませんでした")
    except Exception:
        user32.DestroyMenu(menu)
        raise
    return menu


def _load_icon(user32) -> int:
    """同梱アイコンを読み込む。失敗したら標準アイコンに落とす。"""
    path = icon_path()
    if os.path.isfile(path):
        handle = user32.LoadImageW(
            None, path, _IMAGE_ICON, 0, 0, _LR_LOADFROMFILE | _LR_DEFAULTSIZE
        )
        if handle:
            return handle
    return user32.LoadIconW(None, _IDI_APPLICATION)


def run_tray(handlers=None, *, watching=None, activity=None,
             on_ready=None) -> TrayResult:
    """タスクトレイに常駐し、終了が選ばれるまでメッセージループを回す。

    handlers は動作の名前 -> 引数なし呼び出し可能オブジェクトの辞書。
    「終了」では handlers の quit を呼んだ上でループを抜ける。
    「監視の開始／停止」では内部の監視状態を反転させ、次回の
    メニューのラベルに反映する。watching を指定した場合は実際の稼働状態を表示する。
    activity は動かす物の呼び名を返す関数（build_menu を参照）。
    on_ready は常駐の準備ができたあとに 1 回だけ呼ぶ関数。
    サインインの直後などタスクバーがまだ無いときは、出せるように
    なるまで待たずに常駐を始め、アイコンはあとから出す。
    Windows 以外では例外にせず TrayResult(ok=False) で知らせる。
    """
    if not _is_windows():
        return TrayResult(
            False, f"この OS ({sys.platform}) ではタスクトレイに対応していません"
        )

    handlers = dict(handlers or {})
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _bind_user32(user32)
    _bind(kernel32, "GetModuleHandleW", ctypes.c_void_p, ctypes.c_wchar_p)
    _bind(shell32, "Shell_NotifyIconW", ctypes.c_int,
          ctypes.c_uint, ctypes.POINTER(_NOTIFYICONDATAW))

    state = {"watching": False, "hwnd": None, "icon": None}
    # Explorer が再起動するとアイコンは消える。この合図で登録し直す。
    taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

    def show_icon() -> None:
        icon = ctypes.byref(state["icon"])
        # 混み合っていると、出せていても失敗が返ることがある。更新が
        # 通れば、アイコンはもう出ている。
        if (shell32.Shell_NotifyIconW(_NIM_ADD, icon)
                or shell32.Shell_NotifyIconW(_NIM_MODIFY, icon)):
            user32.KillTimer(state["hwnd"], _TRAY_UID)
        else:
            user32.SetTimer(state["hwnd"], _TRAY_UID, _ICON_RETRY_MS, None)

    def is_watching():
        return bool(watching()) if watching is not None else state["watching"]

    def show_menu(hwnd) -> None:
        point = _POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            raise OSError("メニューを開く位置を取得できませんでした")
        menu = _create_menu(
            user32, is_watching(), activity() if activity is not None else "監視"
        )
        try:
            user32.SetForegroundWindow(hwnd)
            command = user32.TrackPopupMenu(
                menu, _TPM_RIGHTBUTTON | _TPM_RETURNCMD, point.x, point.y, 0, hwnd, None
            )
        finally:
            user32.DestroyMenu(menu)
            # Win32 requires a benign posted message after a tray popup.
            user32.PostMessageW(hwnd, _WM_NULL, 0, 0)
        if not command:
            return
        action = dispatch(int(command), handlers, is_watching())
        if action == ACTION_TOGGLE_WATCH and watching is None:
            state["watching"] = not state["watching"]
        elif action == ACTION_QUIT:
            user32.PostMessageW(hwnd, _WM_DESTROY, 0, 0)

    wndproc_type = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    )

    def _wndproc(hwnd, message, wparam, lparam):
        if message == _CALLBACK_MESSAGE:
            if lparam in (_WM_LBUTTONUP, _WM_RBUTTONUP):
                try:
                    show_menu(hwnd)
                except Exception as exc:
                    # The packaged app has no console. Don't silently swallow
                    # menu creation errors (or an exception in a selected item).
                    user32.MessageBoxW(hwnd, str(exc), "AreaMarker", 0x10)
            return 0
        if message in (taskbar_created, _WM_TIMER) and state["icon"] is not None:
            show_icon()
            return 0
        if message == _WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    wndproc = wndproc_type(_wndproc)

    class_name = "AreaMarkerTrayWindow"
    hinstance = kernel32.GetModuleHandleW(None)
    wndclass = _WNDCLASSW()
    wndclass.lpfnWndProc = ctypes.cast(wndproc, ctypes.c_void_p)
    wndclass.hInstance = hinstance
    wndclass.lpszClassName = class_name
    if not user32.RegisterClassW(ctypes.byref(wndclass)):
        code = ctypes.get_last_error()
        if code != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            return TrayResult(False, f"ウィンドウクラスの登録に失敗しました (エラー {code})")

    hwnd = user32.CreateWindowExW(
        0, class_name, "AreaMarker", 0, 0, 0, 0, 0, None, None, hinstance, None
    )
    if not hwnd:
        code = ctypes.get_last_error()
        return TrayResult(False, f"トレイ用ウィンドウの作成に失敗しました (エラー {code})")
    state["hwnd"] = hwnd

    hicon = _load_icon(user32)
    data = _NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
    data.hWnd = hwnd
    data.uID = _TRAY_UID
    data.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
    data.uCallbackMessage = _CALLBACK_MESSAGE
    data.hIcon = hicon
    data.szTip = "AreaMarker"
    state["icon"] = data

    try:
        show_icon()
        if on_ready is not None:
            try:
                on_ready()
            except Exception as exc:
                user32.MessageBoxW(hwnd, str(exc), "AreaMarker", 0x10)
        message = _MSG()
        while True:
            result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
            if result <= 0:  # 0: WM_QUIT / -1: エラー
                break
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
    finally:
        shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(data))
        user32.DestroyWindow(hwnd)
    return TrayResult(True, "タスクトレイを終了しました")
