"""実アイコン位置の読み取りと、位置ベースのエリア化。

デスクトップ上の実際のアイコンの配置からエリアを作る。

* :func:`read_icon_positions` — Windows でデスクトップのリストビュー
  （Progman / WorkerW 配下の SysListView32）から各アイコンの名前と、
  絵と文字を合わせた矩形、並びの間隔を読む。別プロセスのメモリを読む
  必要があるため、開けない・読めない場合は例外にせず ``None`` を返す
  （呼び出し側は種類別の固定エリアに落とす前提）。Windows 以外でも
  ``None`` を返す。
* :func:`areas_from_positions` — アイコンを近さでまとめてエリア化する
  純粋関数。プラットフォームに依存しない。
* :func:`place_on_still` — 作ったエリアを、静止画のファイルの中の座標に
  直す純粋関数。

座標はどれも、主モニターの左上を (0, 0) とする実画素の画面の座標。
左や上のモニターにある物は負になる。
"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

from . import dpi as _dpi
from .areas import DEFAULT_AREAS, area_for_kind
from .monitors import home_of
from .scan import KIND_OTHER

__all__ = [
    "PositionedItem",
    "read_icon_positions",
    "areas_from_positions",
    "place_on_still",
]

#: 標準の間隔（DEFAULT_ICON_SIZE）で並ぶアイコン同士を「近い」とみなす、
#: 左上から左上までの距離（ピクセル）。実際の間隔に比例して伸び縮みする。
DEFAULT_LINK_DISTANCE = 180

#: エリア矩形に付ける既定の余白（ピクセル、拡大率 100% のとき）。
DEFAULT_PADDING = 24

#: 矩形を読めないアイコン 1 個が占める大きさ (幅, 高さ)。文字を含む、
#: 標準的な升目の寸法（拡大率 100% のとき）。
DEFAULT_ICON_SIZE = (76, 100)


@dataclass(frozen=True)
class PositionedItem:
    """座標を持つ物 1 件。

    rect は絵と文字を合わせた (左, 上, 右, 下)、cell は並びの間隔
    (横, 縦)。どちらも読めていなければ None で、標準の大きさとみなす。
    """

    name: str
    kind: str
    x: int
    y: int
    path: str = ""
    rect: tuple | None = None
    cell: tuple | None = None


def _coerce_positioned(entry) -> PositionedItem:
    """いろいろな形の入力を PositionedItem にそろえる。

    受け付ける形:

    * PositionedItem そのもの、または name / kind / x / y 属性を持つ物
    * ``{"name": ..., "kind": ..., "x": ..., "y": ...}`` のマッピング
    * ``(item, x, y)`` の 3 つ組（item は name / kind を持つ物か文字列）
    * ``(name, kind, x, y)`` の 4 つ組
    """
    if isinstance(entry, PositionedItem):
        return entry
    if isinstance(entry, Mapping):
        return PositionedItem(
            name=str(entry.get("name", "")),
            kind=str(entry.get("kind", KIND_OTHER)),
            x=int(entry["x"]),
            y=int(entry["y"]),
            path=str(entry.get("path", "")),
            rect=entry.get("rect"),
            cell=entry.get("cell"),
        )
    if isinstance(entry, (tuple, list)):
        if len(entry) == 3:
            item, x, y = entry
            if isinstance(item, str):
                name, kind, path = item, KIND_OTHER, ""
            else:
                name = str(getattr(item, "name", item))
                kind = str(getattr(item, "kind", KIND_OTHER))
                path = str(getattr(item, "path", ""))
            return PositionedItem(name=name, kind=kind,
                                  x=int(x), y=int(y), path=path)
        if len(entry) == 4:
            name, kind, x, y = entry
            return PositionedItem(name=str(name), kind=str(kind),
                                   x=int(x), y=int(y))
        raise ValueError(f"位置つきの物は 3 つ組か 4 つ組です: {entry!r}")
    return PositionedItem(
        name=str(getattr(entry, "name", entry)),
        kind=str(getattr(entry, "kind", KIND_OTHER)),
        x=int(getattr(entry, "x")),
        y=int(getattr(entry, "y")),
        path=str(getattr(entry, "path", "")),
    )


def _majority_kind(members, areas):
    """集まりの中で最も多い種類を返す。

    同数のときはエリア定義の並び順で先に来る種類を優先し、入力順に
    依らず決まるようにする。
    """
    counts: dict[str, int] = {}
    for member in members:
        counts[member.kind] = counts.get(member.kind, 0) + 1
    order = {area.kind: i for i, area in enumerate(areas)}
    return max(counts, key=lambda k: (counts[k], -order.get(k, len(order))))


def _box_of(member, cell) -> tuple:
    """アイコンの絵と文字を囲む矩形。

    選んだアイコンは長い名前を全部出すので、下は次の行までとする。
    選ぶたびにエリアの大きさが変わらないようにするため。
    """
    if member.rect is None:
        return (member.x, member.y, member.x + cell[0], member.y + cell[1])
    left, top, right, bottom = member.rect
    return left, top, right, min(bottom, max(top, member.y) + cell[1])


def areas_from_positions(items_with_xy, monitors=(), areas=DEFAULT_AREAS):
    """アイコンを近さでまとめ、矩形つきのエリア一覧を返す。

    :param items_with_xy: 座標を持つ物の集まり（:func:`_coerce_positioned`
        が受け付ける形）。
    :param monitors: モニターの一覧（monitors.Monitor）。渡すとモニター
        ごとにまとめ、矩形もそのモニターの中に収める。どのモニターにも
        載っていないアイコンは見えていないので除く。
    :param areas: エリア定義（名前と色の決定に使う）。
    :returns: ``{"name", "color", "kind", "items", "rect", "pad"}`` の
        マッピングのリスト。``items`` は物の名前のリスト、``rect`` は
        ``(x0, y0, x1, y1)``、``pad`` はアイコンの上に空けた余白。
        並びは矩形の上端・左端の順（読み順）。
    """
    members, boxes, homes, cells = [], [], [], []
    for entry in items_with_xy or ():
        member = _coerce_positioned(entry)
        scale = 1.0
        if member.cell is None and monitors:
            home = home_of((member.x, member.y, member.x + 1, member.y + 1),
                           monitors)
            scale = monitors[home or 0].scale
        cell = member.cell or tuple(
            round(edge * scale) for edge in DEFAULT_ICON_SIZE)
        box = _box_of(member, cell)
        home = home_of(box, monitors) if monitors else 0
        if home is None:
            continue
        members.append(member)
        boxes.append(box)
        homes.append(home)
        cells.append(cell)

    # 同じモニターの、近い物同士をつなげる（union-find）。
    parent = list(range(len(members)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    usual = math.sqrt(DEFAULT_ICON_SIZE[0] * DEFAULT_ICON_SIZE[1])
    for i, (one, box) in enumerate(zip(members, boxes)):
        reach = DEFAULT_LINK_DISTANCE * math.sqrt(
            cells[i][0] * cells[i][1]) / usual
        for j in range(i + 1, len(members)):
            other = members[j]
            if homes[i] == homes[j] and math.hypot(
                    one.x - other.x, one.y - other.y) <= reach:
                parent[find(j)] = find(i)

    clusters: dict[int, list[int]] = {}
    for i in range(len(members)):
        clusters.setdefault(find(i), []).append(i)

    groups = []
    for indexes in clusters.values():
        cluster = [members[i] for i in indexes]
        kind = _majority_kind(cluster, areas)
        area = area_for_kind(kind, areas)
        x0, y0 = (min(boxes[i][edge] for i in indexes) for edge in (0, 1))
        x1, y1 = (max(boxes[i][edge] for i in indexes) for edge in (2, 3))
        pad = DEFAULT_PADDING
        rect = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        if monitors:
            screen = monitors[homes[indexes[0]]]
            pad = round(DEFAULT_PADDING * screen.scale)
            rect = (max(screen.x, x0 - pad), max(screen.y, y0 - pad),
                    min(screen.right, x1 + pad), min(screen.bottom, y1 + pad))
        groups.append({
            "name": area.name,
            "color": area.color,
            "kind": kind,
            "items": [member.name for member in cluster],
            "rect": rect,
            "pad": pad,
        })
    groups.sort(key=lambda g: (g["rect"][1], g["rect"][0]))
    return groups


def place_on_still(groups, monitors, image_size) -> list:
    """エリアの矩形を、壁紙のファイルにする画像の中の座標に直す。

    Windows は 1 枚の画像を各モニターに 1 回ずつ映すので、画像全体が
    主モニターに当たる。ほかのモニターのエリアは、描くと主モニターの
    無関係な場所にも映ってしまうため除く。
    """
    screen = next(monitor for monitor in monitors if monitor.primary)
    across = image_size[0] / screen.width
    down = image_size[1] / screen.height
    placed = []
    for group in groups:
        x0, y0, x1, y1 = group["rect"]
        if home_of(group["rect"], [screen]) is not None:
            placed.append({**group, "rect": (
                round((x0 - screen.x) * across), round((y0 - screen.y) * down),
                round((x1 - screen.x) * across), round((y1 - screen.y) * down),
            )})
    return placed


# ---------------------------------------------------------------------------
# Windows: デスクトップのリストビューからアイコン位置を読む
# ---------------------------------------------------------------------------

_LVM_FIRST = 0x1000
_LVM_GETITEMCOUNT = _LVM_FIRST + 4
_LVM_GETITEMRECT = _LVM_FIRST + 14
_LVM_GETITEMPOSITION = _LVM_FIRST + 16
_LVM_GETITEMSPACING = _LVM_FIRST + 51
_LVM_GETITEMTEXTW = _LVM_FIRST + 115
_LVIF_TEXT = 0x0001
_LVIR_BOUNDS = 0          # 絵と文字の全体

_log = logging.getLogger(__name__)

_PROCESS_VM_OPERATION = 0x0008
_PROCESS_VM_READ = 0x0010
_PROCESS_VM_WRITE = 0x0020
_PROCESS_QUERY_INFORMATION = 0x0400
_MEM_COMMIT = 0x1000
_MEM_RESERVE = 0x2000
_MEM_RELEASE = 0x8000
_PAGE_READWRITE = 0x04

_MAX_TEXT_CHARS = 260


def read_icon_positions():
    """デスクトップのアイコンの名前と座標を読む。

    :returns: ``{"name", "x", "y", "rect", "cell"}`` のリスト。``x`` と
        ``y`` は絵の左上、``rect`` と ``cell`` は :class:`PositionedItem`
        と同じ。座標は実画素の画面の座標。
        読めない場合（Windows 以外、リストビューが見つからない、
        プロセスを開けない等）は例外にせず ``None`` を返す。
        アイコンが 1 つも無い場合は空リストを返す。
    """
    if os.name != "nt":
        return None
    try:
        # 画面の座標への変換が、表示の拡大率に左右されないようにする。
        with _dpi.physical_pixels():
            return _read_icon_positions_windows()
    except Exception as exc:
        # 種類別の並びで続けられるが、理由が残らないと原因を追えない。
        _log.warning("アイコンの位置を読めませんでした: %s", exc)
        return None


def _find_desktop_listview(user32):
    """Progman / WorkerW 配下の SysListView32 のハンドルを探す。"""
    import ctypes

    def listview_under(parent):
        view = user32.FindWindowExW(parent, None, "SHELLDLL_DefView", None)
        if not view:
            return None
        return user32.FindWindowExW(view, None, "SysListView32", None) \
            or None

    progman = user32.FindWindowW("Progman", None)
    if progman:
        hwnd = listview_under(progman)
        if hwnd:
            return hwnd

    found = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p,
                                       ctypes.c_void_p)

    def _enum_proc(hwnd, _lparam):
        hwnd_lv = listview_under(hwnd)
        if hwnd_lv:
            found.append(hwnd_lv)
            return False
        return True

    user32.EnumWindows(callback_type(_enum_proc), 0)
    return found[0] if found else None


def _declare_functions(user32, kernel32):
    """呼び出す Windows の関数に、引数と戻り値の型を宣言する。

    宣言の無い整数を ctypes は 32bit として渡す。64bit の Windows では
    Explorer 側の確保先が 4GB より上になり、宣言が欠けると
    読み書きの呼び出しが例外になってアイコンの位置を読めない。
    """
    import ctypes
    from ctypes import wintypes

    handle, address, size = wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t
    done = ctypes.POINTER(ctypes.c_size_t)
    window, text = wintypes.HWND, wintypes.LPCWSTR
    for function, result, arguments in (
        (user32.SendMessageW, ctypes.c_ssize_t,
         [window, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        (user32.FindWindowW, window, [text, text]),
        (user32.FindWindowExW, window, [window, window, text, text]),
        (user32.ClientToScreen, wintypes.BOOL,
         [window, ctypes.POINTER(wintypes.POINT)]),
        (user32.GetWindowThreadProcessId, wintypes.DWORD,
         [window, ctypes.POINTER(wintypes.DWORD)]),
        (kernel32.OpenProcess, handle,
         [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
        (kernel32.VirtualAllocEx, address,
         [handle, address, size, wintypes.DWORD, wintypes.DWORD]),
        (kernel32.VirtualFreeEx, wintypes.BOOL,
         [handle, address, size, wintypes.DWORD]),
        (kernel32.ReadProcessMemory, wintypes.BOOL,
         [handle, address, address, size, done]),
        (kernel32.WriteProcessMemory, wintypes.BOOL,
         [handle, address, address, size, done]),
        (kernel32.CloseHandle, wintypes.BOOL, [handle]),
    ):
        function.restype = result
        function.argtypes = arguments


def _read_icon_positions_windows():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _declare_functions(user32, kernel32)

    hwnd = _find_desktop_listview(user32)
    if not hwnd:
        return None

    count = user32.SendMessageW(hwnd, _LVM_GETITEMCOUNT, 0, 0)
    if count < 0:
        return None
    if count == 0:
        return []

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    access = (_PROCESS_VM_OPERATION | _PROCESS_VM_READ
              | _PROCESS_VM_WRITE | _PROCESS_QUERY_INFORMATION)
    process = kernel32.OpenProcess(access, False, pid.value)
    if not process:
        return None

    # リストビューが返すのは自分の左上からの位置。左上は、仮想画面の左上に
    # あることが多いが、決まりではないので毎回読む。
    origin = wintypes.POINT()
    if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        kernel32.CloseHandle(process)
        return None
    spacing = user32.SendMessageW(hwnd, _LVM_GETITEMSPACING, 0, 0)
    cell = (spacing & 0xFFFF, spacing >> 16 & 0xFFFF)
    if not all(cell):
        cell = None

    class LVITEMW(ctypes.Structure):
        _fields_ = [
            ("mask", wintypes.UINT),
            ("iItem", ctypes.c_int),
            ("iSubItem", ctypes.c_int),
            ("state", wintypes.UINT),
            ("stateMask", wintypes.UINT),
            ("pszText", ctypes.c_void_p),
            ("cchTextMax", ctypes.c_int),
            ("iImage", ctypes.c_int),
            ("lParam", ctypes.c_void_p),
            ("iIndent", ctypes.c_int),
            ("iGroupId", ctypes.c_int),
            ("cColumns", wintypes.UINT),
            ("puColumns", ctypes.c_void_p),
            ("piColFmt", ctypes.c_void_p),
            ("iGroup", ctypes.c_int),
        ]

    text_bytes = _MAX_TEXT_CHARS * ctypes.sizeof(wintypes.WCHAR)
    item_size = ctypes.sizeof(LVITEMW)
    place_offset = item_size + text_bytes
    total = place_offset + ctypes.sizeof(wintypes.RECT)
    remote = kernel32.VirtualAllocEx(process, None, total,
                                     _MEM_COMMIT | _MEM_RESERVE,
                                     _PAGE_READWRITE)
    if not remote:
        kernel32.CloseHandle(process)
        return None

    def write_remote(offset, data: bytes):
        written = ctypes.c_size_t()
        ok = kernel32.WriteProcessMemory(
            process, remote + offset, data, len(data),
            ctypes.byref(written))
        return bool(ok) and written.value == len(data)

    def read_remote(offset, size) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        read = ctypes.c_size_t()
        ok = kernel32.ReadProcessMemory(
            process, remote + offset, buffer, size, ctypes.byref(read))
        if not ok or read.value != size:
            raise OSError("ReadProcessMemory に失敗しました")
        return buffer.raw

    try:
        results = []
        for index in range(count):
            item = LVITEMW()
            item.mask = _LVIF_TEXT
            item.iItem = index
            item.iSubItem = 0
            item.pszText = remote + item_size
            item.cchTextMax = _MAX_TEXT_CHARS
            raw_item = ctypes.string_at(ctypes.addressof(item), item_size)
            if not write_remote(0, raw_item):
                return None
            user32.SendMessageW(hwnd, _LVM_GETITEMTEXTW, index, remote)
            raw = read_remote(item_size, text_bytes)
            name = raw.decode("utf-16-le", errors="replace")
            name = name.split("\x00", 1)[0]
            user32.SendMessageW(hwnd, _LVM_GETITEMPOSITION, index,
                                remote + place_offset)
            point = wintypes.POINT.from_buffer_copy(
                read_remote(place_offset, ctypes.sizeof(wintypes.POINT)))
            # 欲しい範囲の種類を左の欄に入れて渡すと、矩形に置き換わる。
            wanted = bytes(wintypes.RECT(_LVIR_BOUNDS, 0, 0, 0))
            rect = None
            if write_remote(place_offset, wanted) and user32.SendMessageW(
                    hwnd, _LVM_GETITEMRECT, index, remote + place_offset):
                box = wintypes.RECT.from_buffer_copy(
                    read_remote(place_offset, len(wanted)))
                if box.right > box.left and box.bottom > box.top:
                    rect = (box.left + origin.x, box.top + origin.y,
                            box.right + origin.x, box.bottom + origin.y)
            results.append({"name": name, "x": point.x + origin.x,
                            "y": point.y + origin.y, "rect": rect,
                            "cell": cell})
        return results
    finally:
        kernel32.VirtualFreeEx(process, remote, 0, _MEM_RELEASE)
        kernel32.CloseHandle(process)
