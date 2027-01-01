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
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from . import dpi as _dpi
from .areas import DEFAULT_AREAS, area_for_kind
from .bubbles import Members, lay_bubbles
from .effect_sim import MAX_BULGE, USUAL_HEIGHT
from .frames import lay_frames
from .grouping import (
    DEFAULT_GROUPING, clusters, find_groups, may_cover, normalize_grouping,
    normalize_groups, one_frame,
)
from .monitors import Monitor, home_of
from .scan import KIND_OTHER

__all__ = [
    "PositionedItem",
    "read_icon_positions",
    "areas_from_positions",
    "place_on_still",
]

#: エリア矩形に付ける既定の余白（ピクセル、拡大率 100% のとき）。
DEFAULT_PADDING = DEFAULT_GROUPING["padding"]

#: 矩形を読めないアイコン 1 個が占める大きさ (幅, 高さ)。文字を含む、
#: 標準的な升目の寸法（拡大率 100% のとき）。
DEFAULT_ICON_SIZE = (76, 100)

#: 段と段の間に、いつも空いているとみなす高さ（升目の高さを 1 とする）。
_ROW_GAP = 0.13

#: モニターを渡されなかったときの、端の無い画面。
_ANYWHERE = Monitor(-10 ** 6, -10 ** 6, 2 * 10 ** 6, 2 * 10 ** 6)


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

    選んだアイコンは長い名前を全部出すので、下は次の段の手前までとする。
    選ぶたびにエリアの形が変わらないようにするため。
    """
    if member.rect is None:
        return (member.x, member.y, member.x + cell[0], member.y + cell[1])
    left, top, right, bottom = member.rect
    return left, top, right, min(bottom, top + round((1 - _ROW_GAP) * cell[1]))


def _name_width(name) -> float:
    """文字の高さを 1 としたときの、名前のおおよその幅。"""
    return sum(1.0 if unicodedata.east_asian_width(letter) in "WFA" else 0.55
               for letter in name)


def _bulge(monitor) -> int:
    """泡・ゼリーが外へ動くことのある幅。画面の細かさで変わる。"""
    if monitor is _ANYWHERE:
        return math.ceil(MAX_BULGE)
    fine = min(monitor.width, monitor.height) / USUAL_HEIGHT
    return math.ceil(MAX_BULGE * max(1.0, fine))


def areas_from_positions(items_with_xy, monitors=(), areas=DEFAULT_AREAS,
                         rule=None, registered=(), names=True, hidden=(),
                         bubble_shape="round"):
    """アイコンを隣どうしでまとめ、枠の形が付いたエリア一覧を返す。

    :param items_with_xy: 座標を持つ物の集まり（:func:`_coerce_positioned`
        が受け付ける形）。
    :param monitors: モニターの一覧（monitors.Monitor）。渡すとモニター
        ごとにまとめ、枠もそのモニターの中に収める。どのモニターにも
        載っていないアイコンは見えていないので除く。
    :param areas: エリア定義（名前と色の決定に使う）。
    :param rule: まとめ方（grouping.normalize_grouping が受け付ける形）。
    :param registered: 登録したグループ（grouping.normalize_groups が
        受け付ける形）。入っているアイコンは、同じグループの物とだけまとめる。
    :param names: エリアの名前を出すか。出すなら、書く余白を空ける。
    :param hidden: 見せないエリアの名前。そのアイコンも、見せないグループの
        アイコンも、枠の付かないアイコンと同じに扱う。
    :param bubble_shape: 泡の形（config.BUBBLE_SHAPES のどれか）。
    :returns: ``{"name", "color", "kind", "items", "rect", "edges",
        "name_place"}`` のマッピングのリスト。``items`` は物の名前のリスト、
        ``rect`` は枠を囲む ``(x0, y0, x1, y1)``。``edges`` と
        ``name_place`` は frames.Frame を参照。登録したグループには
        ``"registered": True`` も付く。泡の形が ``"frame"`` でなければ、
        丸い泡の集まり ``"bubbles"``（bubbles.Cluster）も付く。並びは
        矩形の上端・左端の順（読み順）。
    """
    rule = normalize_grouping(rule)
    registered = normalize_groups(registered)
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
        if monitors:
            # 端に掛かるアイコンは、見えている所だけを囲む。幅か高さの半分も
            # 見えない物は、画面の外の物と同じに扱う。
            view = monitors[home]
            seen = (max(box[0], view.x), max(box[1], view.y),
                    min(box[2], view.right), min(box[3], view.bottom))
            if any(2 * (seen[at + 2] - seen[at]) < box[at + 2] - box[at]
                   for at in (0, 1)):
                continue
            box = seen
        members.append(member)
        boxes.append(box)
        homes.append(home)
        cells.append(cell)

    def key_of(member, index):
        """まとめてよい相手を示す値（grouping.clusters の keys）。"""
        if index is not None:
            return ("group", index) if registered[index]["enabled"] else None
        if rule["unit"] == "kind":
            return "kind", area_for_kind(member.kind, areas).kind
        return ("near",) if rule["unit"] == "near" else None

    keys = [key_of(member, index) for member, index in zip(members, find_groups(
        [member.name for member in members], registered))]
    #: モニターごとの、アイコンと枠の間に空けたい余白（実画素）。
    pads = [round(rule["padding"] * monitor.scale)
            for monitor in monitors or (_ANYWHERE,)]
    found = []
    for indexes, corners in clusters(
            [(member.x, member.y) for member in members],
            boxes, cells, homes, keys, [pads[home] for home in homes], rule):
        kind = _majority_kind([members[i] for i in indexes], areas)
        key = keys[indexes[0]]
        if key[0] == "group":
            group = registered[key[1]]
            look = {"name": group["name"], "color": group["color"],
                    "registered": True}
        else:
            area = area_for_kind(kind, areas)
            if area.name in hidden:
                continue
            look = {"name": area.name, "color": area.color}
        found.append((indexes, corners, {
            **look, "kind": kind, "items": [members[i].name for i in indexes]}))
    # 自分の枠の縁で、ほかの枠から離れているアイコン。残りは、枠に入って
    # いない物と、ほかの枠を中に囲むことのある枠の物。
    safe = {index for indexes, *_rest in found for index in indexes
            if not may_cover(keys[index], rule)}

    groups = []
    for home in sorted(set(homes)):
        here = [entry for entry in found if homes[entry[0][0]] == home]
        monitor = monitors[home] if monitors else _ANYWHERE
        widths = [_name_width(look["name"]) if names else 0
                  for *_rest, look in here]
        frames = lay_frames(
            [corners for _indexes, corners, _look in here],
            [box for index, box in enumerate(boxes)
             if homes[index] == home and index not in safe],
            monitor.usable, pads[home], monitor.scale, widths, _bulge(monitor))
        made = [{**look, "rect": frame.rect, "edges": frame.edges,
                 "name_place": frame.name_place}
                for (*_rest, look), frame in zip(here, frames)]
        if bubble_shape != "frame":
            shown = {index for indexes, *_rest in here for index in indexes}
            clusters_here = lay_bubbles(
                [Members(tuple(boxes[index] for index in indexes),
                         cells[indexes[0]], width,
                         one_frame(keys[indexes[0]], rule))
                 for (indexes, *_rest), width in zip(here, widths)],
                [box for index, box in enumerate(boxes)
                 if homes[index] == home and index not in shown],
                pads[home], monitor.usable, monitor.scale,
                bubble_shape == "each")
            made = [{**group, "bubbles": cluster}
                    for group, cluster in zip(made, clusters_here)]
        groups += made
    groups.sort(key=lambda g: (g["rect"][1], g["rect"][0]))
    return groups


def place_on_still(groups, monitors, image_size) -> list:
    """エリアの場所を、壁紙のファイルにする画像の中の座標に直す。

    Windows は 1 枚の画像を各モニターに 1 回ずつ映すので、画像全体が
    主モニターに当たる。ほかのモニターのエリアは、描くと主モニターの
    無関係な場所にも映ってしまうため除く。
    """
    screen = next(monitor for monitor in monitors if monitor.primary)
    across = image_size[0] / screen.width
    down = image_size[1] / screen.height

    def moved(place):
        return tuple(round((value - start) * times) for value, start, times in zip(
            place, (screen.x, screen.y) * 2, (across, down) * 2))

    return [{**group, "rect": moved(group["rect"]),
             "edges": tuple((*moved(edge[:2]), *edge[2:])
                            for edge in group["edges"]),
             "name_place": group["name_place"] and moved(group["name_place"])}
            for group in groups if home_of(group["rect"], [screen]) is not None]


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
