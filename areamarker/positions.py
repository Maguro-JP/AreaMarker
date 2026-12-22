"""実アイコン位置の読み取りと、位置ベースのエリア化。

0.1.0 のエリア分けは種類（kind）ごとに固定だった。このモジュールは
0.3.0 向けに、デスクトップ上の実際のアイコン配置からエリアを作る。

* :func:`read_icon_positions` — Windows でデスクトップのリストビュー
  （Progman / WorkerW 配下の SysListView32）から各アイコンの名前と
  座標を読む。別プロセスのメモリを読む必要があるため、開けない・
  読めない場合は例外にせず ``None`` を返す（呼び出し側は種類別の
  固定エリアに落とす前提）。Windows 以外でも ``None`` を返す。
* :func:`areas_from_positions` — 座標を持つ物を近さでまとめて
  エリア化する純粋関数。プラットフォームに依存しない。

注意: ``read_icon_positions`` の Windows 実装は、この開発環境
（Linux）では実行できない。実機の Windows での位置読み取りは
未検証である。
"""

from __future__ import annotations

import math
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass

from .areas import DEFAULT_AREAS, area_for_kind
from .scan import KIND_OTHER

__all__ = [
    "PositionedItem",
    "read_icon_positions",
    "areas_from_positions",
]

#: アイコン同士を「近い」とみなす既定の距離（ピクセル、中心ではなく
#: リストビューが返す左上座標同士のユークリッド距離）。
DEFAULT_LINK_DISTANCE = 180

#: エリア矩形に付ける既定の余白（ピクセル）。
DEFAULT_PADDING = 24

#: アイコン 1 個が占める既定の大きさ (幅, 高さ)。リストビューの座標は
#: アイコンの左上なので、矩形の右下はこの分だけ広げる。ラベル込みの
#: 標準的なセル寸法。
DEFAULT_ICON_SIZE = (76, 100)


@dataclass(frozen=True)
class PositionedItem:
    """座標を持つ物 1 件。"""

    name: str
    kind: str
    x: int
    y: int
    path: str = ""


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


def areas_from_positions(items_with_xy, link_distance=DEFAULT_LINK_DISTANCE,
                         padding=DEFAULT_PADDING,
                         icon_size=DEFAULT_ICON_SIZE,
                         areas=DEFAULT_AREAS):
    """座標を持つ物を近さでまとめ、矩形つきのエリア一覧を返す。

    :param items_with_xy: 座標を持つ物の集まり（:func:`_coerce_positioned`
        が受け付ける形）。
    :param link_distance: この距離以内にある物同士を同じエリアに
        つなげる（ピクセル）。
    :param padding: エリア矩形に付ける余白（ピクセル）。
    :param icon_size: アイコン 1 個の大きさ ``(幅, 高さ)``。矩形の
        右下を決めるのに使う。
    :param areas: エリア定義（名前と色の決定に使う）。
    :returns: ``{"name", "color", "kind", "items", "rect"}`` の
        マッピングのリスト。``items`` は物の名前のリスト、``rect`` は
        ``(x0, y0, x1, y1)``。並びは矩形の上端・左端の順（読み順）。
    """
    members = [_coerce_positioned(entry) for entry in (items_with_xy or ())]
    if not members:
        return []

    # 近い物同士をつなげる（union-find）。
    parent = list(range(len(members)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(members)):
        for j in range(i + 1, len(members)):
            dx = members[i].x - members[j].x
            dy = members[i].y - members[j].y
            if math.hypot(dx, dy) <= link_distance:
                union(i, j)

    clusters: dict[int, list[PositionedItem]] = {}
    for i, member in enumerate(members):
        clusters.setdefault(find(i), []).append(member)

    icon_w, icon_h = int(icon_size[0]), int(icon_size[1])
    pad = int(padding)
    groups = []
    for cluster in clusters.values():
        kind = _majority_kind(cluster, areas)
        area = area_for_kind(kind, areas)
        x0 = max(0, min(m.x for m in cluster) - pad)
        y0 = max(0, min(m.y for m in cluster) - pad)
        x1 = max(m.x for m in cluster) + icon_w + pad
        y1 = max(m.y for m in cluster) + icon_h + pad
        groups.append({
            "name": area.name,
            "color": area.color,
            "kind": kind,
            "items": [m.name for m in cluster],
            "rect": (x0, y0, x1, y1),
        })
    groups.sort(key=lambda g: (g["rect"][1], g["rect"][0]))
    return groups


# ---------------------------------------------------------------------------
# Windows: デスクトップのリストビューからアイコン位置を読む
# ---------------------------------------------------------------------------

_LVM_FIRST = 0x1000
_LVM_GETITEMCOUNT = _LVM_FIRST + 4
_LVM_GETITEMPOSITION = _LVM_FIRST + 16
_LVM_GETITEMTEXTW = _LVM_FIRST + 115
_LVIF_TEXT = 0x0001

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

    :returns: ``{"name": str, "x": int, "y": int}`` のリスト。
        読めない場合（Windows 以外、リストビューが見つからない、
        プロセスを開けない等）は例外にせず ``None`` を返す。
        アイコンが 1 つも無い場合は空リストを返す。
    """
    if os.name != "nt":
        return None
    try:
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

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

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
    point_offset = item_size + text_bytes
    total = point_offset + ctypes.sizeof(POINT)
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
                                remote + point_offset)
            point = POINT.from_buffer_copy(
                read_remote(point_offset, ctypes.sizeof(POINT)))
            results.append({"name": name, "x": int(point.x),
                            "y": int(point.y)})
        return results
    finally:
        kernel32.VirtualFreeEx(process, remote, 0, _MEM_RELEASE)
        kernel32.CloseHandle(process)
