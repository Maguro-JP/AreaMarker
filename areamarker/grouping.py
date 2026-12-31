"""アイコンを、どうまとめてエリアにするか。

設定ファイルの 2 つの節を扱う。どちらも、無い値やおかしい値は既定にする。

grouping … まとめ方
- unit: "near"（近くの物どうし）/ "kind"（同じ種類の物どうし）/
  "groups"（登録したグループだけを囲む）
- horizontal / vertical / diagonal: 横・縦・斜めの隣とつなげるか
- gap: つなげるときに、間に空いていてよい升目の数（0 は、すぐ隣だけ）
- singles: 1 個だけのアイコンも囲むか
- shape: 枠の形。"fit"（アイコンに沿わせる）/ "box"（いつも四角）
- clear: "box" のとき、ほかのエリアのアイコンが枠に入らないように分けるか
- together: 登録したグループを、離れていても 1 つの枠で囲むか
- padding: アイコンと枠の間の余白（拡大率 100% のときの画素）

groups … 登録したグループの並び
- {"name", "color", "enabled", "items"}。items はアイコンの名前。
  1 つのアイコンは 1 つのグループにだけ入り、先に書いた方を使う。

ここは画面にも Windows にも触れず、升目の計算だけをする。余白を付けて枠の形に
するのは frames。
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from itertools import combinations

from .frames import bounds_of, box_corners, corners_of, notches

UNITS = ("near", "kind", "groups")
SHAPES = ("fit", "box")
MAX_GAP = 3
MAX_PADDING = 64
DEFAULT_GROUP_COLOR = "#FF7A1A"

#: 矩形の重なりを、触れているだけとみなす幅（升目の幅を 1 とする）。
_TOUCH = 0.1
#: これより狭い切れ込みは、余白を付けると線の隙間にしか見えないので埋める
#: （升目の幅と高さを 1 とする）。
_NOTCH = 0.6
#: 両側に余白を付けたあとの隙間が、これより狭くなる切れ込みも埋める（同じく）。
_SLIT = 0.15

DEFAULT_GROUPING = {
    "unit": "near",
    "horizontal": True,
    "vertical": True,
    "diagonal": False,
    "gap": 0,
    "singles": True,
    "shape": "fit",
    "clear": True,
    "together": False,
    "padding": 24,
}


def normalize_grouping(raw) -> dict:
    """まとめ方の節を、全てのキーがそろった dict にする。"""
    made = dict(DEFAULT_GROUPING)
    if not isinstance(raw, dict):
        return made
    for key, known in (("unit", UNITS), ("shape", SHAPES)):
        if raw.get(key) in known:
            made[key] = raw[key]
    for key, usual in DEFAULT_GROUPING.items():
        if isinstance(usual, bool) and isinstance(raw.get(key), bool):
            made[key] = raw[key]
    for key, most in (("gap", MAX_GAP), ("padding", MAX_PADDING)):
        value = raw.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) \
                and 0 <= value <= most:
            made[key] = int(value)
    return made


def tidy_name(text) -> str:
    """グループの名前にする文字。1 行で描くので、改行は空白にする。"""
    return " ".join(str(text or "").split())


def item_key(name) -> str:
    """アイコンの名前を比べるための形。大文字と小文字は区別しない。"""
    return str(name).strip().casefold()


def normalize_groups(raw) -> list[dict]:
    """登録したグループの節を、名前とアイコンが重ならない並びにする。"""
    made, names, taken = [], set(), set()
    for entry in raw if isinstance(raw, (list, tuple)) else ():
        if not isinstance(entry, dict):
            continue
        name = tidy_name(entry.get("name"))
        if not name or name in names:
            continue
        names.add(name)
        items = []
        listed = entry.get("items")
        for item in listed if isinstance(listed, (list, tuple)) else ():
            key = item_key(item)
            if key and key not in taken:
                taken.add(key)
                items.append(str(item).strip())
        color = str(entry.get("color") or "")
        made.append({
            "name": name,
            "color": color.upper() if re.fullmatch(r"#[0-9a-fA-F]{6}", color)
            else DEFAULT_GROUP_COLOR,
            "enabled": entry.get("enabled") is not False,
            "items": items,
        })
    return made


def group_index(groups) -> dict[str, int]:
    """{アイコンの名前（item_key の形）: グループの番号}。"""
    return {item_key(item): index for index, group in enumerate(groups)
            for item in group["items"]}


def _plain(key):
    """item_key の形の名前から、拡張子を除いた物。拡張子が無ければ None。"""
    stem, _dot, end = key.rpartition(".")
    return stem if stem and re.fullmatch(
        r"(?=.*[a-z])[a-z0-9]{1,8}", end) else None


def same_icon(one, other) -> bool:
    """2 つの名前が、同じアイコンを指すか。拡張子の有無の違いは無視する。"""
    one, other = item_key(one), item_key(other)
    return one == other or _plain(one) == other or one == _plain(other)


def find_groups(names, groups) -> list:
    """アイコンの名前ごとに、入っているグループの番号（無ければ None）を返す。

    Windows の設定で拡張子の表示を切り替えると、アイコンの名前も変わる。
    登録した名前のアイコンが見当たらないときは、拡張子の有無だけが違う物を、
    そのアイコンとみなす。
    """
    listed = group_index(groups)
    keys = [item_key(name) for name in names]
    there = set(keys)
    missing = {key: index for key, index in listed.items() if key not in there}
    shorter = {}                # 見当たらない名前から、拡張子を除いた物
    for key, index in missing.items():
        shorter.setdefault(_plain(key), index)
    return [listed[key] if key in listed
            else shorter.get(key, missing.get(_plain(key))) for key in keys]


def _linked(one, other, cell, rule):
    """左上の座標が one と other の 2 つの、つながる向き。

    "across"（横）/ "down"（縦）/ "slant"（斜め）/ None（つなげない）。
    """
    across = abs(one[0] - other[0]) / max(1, cell[0])
    down = abs(one[1] - other[1]) / max(1, cell[1])
    # 半マスより近いずれは、同じ列・同じ段とみなす。
    if across < 0.5 and down < 0.5:
        return "across" if across >= down else "down"
    reach = rule["gap"] + 1.5
    if down < 0.5:
        return "across" if rule["horizontal"] and across < reach else None
    if across < 0.5:
        return "down" if rule["vertical"] and down < reach else None
    return "slant" if rule["diagonal"] and across < reach and down < reach \
        else None


def _bounds(boxes, indexes) -> tuple:
    return bounds_of([boxes[i] for i in indexes])


def _middle(box) -> tuple:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _size(rect) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _overlap(one, other, touch=0) -> bool:
    """2 つの矩形が、touch の幅より深く重なっているか。"""
    return (min(one[2], other[2]) - max(one[0], other[0]) > touch
            and min(one[3], other[3]) - max(one[1], other[1]) > touch)


def _holds(rect, box) -> bool:
    """box の中心が rect の中にあるか。"""
    x, y = _middle(box)
    return rect[0] < x < rect[2] and rect[1] < y < rect[3]


class _Desk:
    """1 回のまとめに使う、アイコンの並び。範囲から矩形を探せる。"""

    def __init__(self, places, boxes, cells, homes, keys, pads):
        self.places, self.boxes, self.cells = places, boxes, cells
        self.homes, self.keys, self.pads = homes, keys, pads
        #: 矩形の重なりを、触れているだけとみなす幅。
        self.touch = _TOUCH * min((cell[0] for cell in cells), default=0)
        self._order = sorted(range(len(boxes)), key=lambda i: boxes[i][0])
        self._lefts = [boxes[i][0] for i in self._order]
        self._widest = max((box[2] - box[0] for box in boxes), default=0)

    def under(self, rect, home) -> list:
        """rect と重なる、モニター home のアイコンの番号。"""
        return [i for i in self._order[
                    bisect_left(self._lefts, rect[0] - self._widest):
                    bisect_right(self._lefts, rect[2])]
                if self.homes[i] == home
                and _overlap(self.boxes[i], rect, self.touch)]


def _surrounding(indexes, desk) -> tuple:
    """まとまりを囲む四角。

    中に入る別のアイコンがあれば、それが縁からはみ出さない所まで広げる。
    """
    rect, home = _bounds(desk.boxes, indexes), desk.homes[indexes[0]]
    while True:
        grown = bounds_of([rect, *(desk.boxes[i] for i in desk.under(rect, home)
                                   if _holds(rect, desk.boxes[i]))])
        if grown == rect:
            return rect
        rect = grown


def _split(indexes, boxes):
    """まとまりを縦か横に 2 つに切り分けた組。切れなければ None。

    切る場所は、できた枠の広さの合計がいちばん小さくなる所にする。
    """
    best = None
    for axis in (0, 1):
        order = sorted(indexes, key=lambda i: _middle(boxes[i])[axis])
        for at in range(1, len(order)):
            here, there = (_middle(boxes[order[i]])[axis] for i in (at - 1, at))
            if there - here < 1:
                continue                # 同じ列や段の途中では切らない
            parts = order[:at], order[at:]
            cost = sum(_size(_bounds(boxes, part)) for part in parts)
            if best is None or cost < best[0]:
                best = cost, parts
    return None if best is None else best[1]


def _cut(indexes, desk) -> list[list[int]]:
    """別のアイコンを囲まなくなるまで、四角の枠のまとまりを切り分ける。"""
    inside = set(indexes)
    covers = any(i not in inside for i in desk.under(
        _bounds(desk.boxes, indexes), desk.homes[indexes[0]]))
    parts = _split(indexes, desk.boxes) if covers else None
    if parts is None:
        return [indexes]
    return [piece for part in parts for piece in _cut(part, desk)]


def _uncross(pieces, desk, fixed) -> list[list[int]]:
    """空いた升目の上で枠が交わらなくなるまで、広い方を切り分ける。

    fixed は、切ってはいけないまとまりかどうかを返す関数。
    """
    pieces = list(pieces)
    while True:
        rects = [_surrounding(piece, desk) for piece in pieces]
        crossing = [
            index for i in range(len(pieces)) for j in range(i + 1, len(pieces))
            if desk.homes[pieces[i][0]] == desk.homes[pieces[j][0]]
            and _overlap(rects[i], rects[j], desk.touch)
            for index in (i, j) if not fixed(pieces[index])]
        for index in sorted(crossing, key=lambda at: -_size(rects[at])):
            parts = _split(pieces[index], desk.boxes)
            if parts is not None:
                pieces[index:index + 1] = parts
                break
        else:
            return pieces


def _band(one, other, way) -> tuple:
    """横か縦に並ぶ 2 つの矩形の、間を埋める帯。"""
    at = 0 if way == "across" else 1
    ends = sorted((min(one[at + 2], other[at + 2]), max(one[at], other[at])))
    sides = max(one[1 - at], other[1 - at]), min(one[3 - at], other[3 - at])
    return (ends[0], sides[0], ends[1], sides[1]) if way == "across" \
        else (sides[0], ends[0], sides[1], ends[1])


def _routes(one, other, way) -> list:
    """2 つの矩形をつなぐ道の候補。1 つの道は矩形の並び。"""
    if way != "slant":
        return [[_band(one, other, way)]]
    # 斜めは、間の角の升目を通る L 字でつなぐ。
    level, upright = ((other[0], one[1], other[2], one[3]),
                      (one[0], other[1], one[2], other[3]))
    return [[_band(one, level, "across"), level, _band(level, other, "down")],
            [_band(one, upright, "down"), upright, _band(upright, other, "across")]]


def _links(desk, rule, walls) -> dict:
    """つなげる相手を {番号: {相手: 2 つをつなぐ道}} で返す。

    道の上には、別のまとまりのアイコンも、別のまとまりの道も無い。枠を四角に
    するときは道を使わず、四角に入る物をあとで切り分ける。walls は、離れて
    いても 1 つにする枠の (モニター, 登録したグループの key, 矩形) で、別の
    物が、その縁をまたいでつながることは無い。
    """
    places, boxes, homes, keys = desk.places, desk.boxes, desk.homes, desk.keys
    links = {index: {} for index in range(len(places))}
    heads = list(range(len(places)))

    def head(i):
        while heads[i] != i:
            heads[i] = heads[heads[i]]
            i = heads[i]
        return i

    def way(i, j):
        return _linked(places[i], places[j], desk.cells[i], rule)

    order = sorted((places[i][0], i) for i in links if keys[i] is not None)
    reach = (rule["gap"] + 1.5) * max((cell[0] for cell in desk.cells), default=1)
    pairs = []
    for at, (x, i) in enumerate(order):
        for there, j in order[at + 1:]:
            if there - x > reach:
                break
            if keys[i] == keys[j] and homes[i] == homes[j] and way(i, j) \
                    and not any(
                        home == homes[i] and key != keys[i]
                        and _holds(rect, boxes[i]) != _holds(rect, boxes[j])
                        for home, key, rect in walls):
                across = (there - x) / max(1, desk.cells[i][0])
                down = abs(places[i][1] - places[j][1]) / max(1, desk.cells[i][1])
                pairs.append((across + down, i, j))
    crossing = []               # 空いた升目の上を通る道の矩形
    for far, i, j in sorted(pairs):
        if rule["shape"] == "fit" and way(i, j) == "slant" and head(i) == head(j):
            continue            # 横と縦だけで、もうつながっている

        if _overlap(boxes[i], boxes[j], desk.touch):
            links[i][j] = links[j][i] = []      # 重なっていて、間は無い
            heads[head(j)] = head(i)
            continue

        def passable(k):
            """道の上にあってよいか。同じまとまりになる物だけを通す。"""
            return k in (i, j) or keys[k] == keys[i] and any(
                way(k, end) in ("across", "down") for end in (i, j))

        if rule["shape"] == "box":
            # すぐ隣なら、間に物は無い。
            whole = _bounds(boxes, (i, j))
            routes = [[whole]] if not rule["gap"] or all(
                keys[k] == keys[i] for k in desk.under(whole, homes[i])) else []
        else:
            routes = [route for route in _routes(boxes[i], boxes[j], way(i, j))
                      if all(passable(k) for rect in route
                             for k in desk.under(rect, homes[i]))]
        for route in routes:
            if far > 1.2 and any(
                    homes[k] == homes[i] and head(k) not in (head(i), head(j))
                    and _overlap(rect, other)
                    for rect in route for other, k in crossing):
                continue
            links[i][j] = links[j][i] = route
            crossing += [(rect, i) for rect in route] if far > 1.2 else []
            heads[head(j)] = head(i)
            break
    return links


def _even(values, near, largest) -> dict:
    """near より近い値どうしをそろえる、置き換えの表。

    largest なら大きい方に、そうでなければ小さい方にそろえる。そろえたあとの
    値どうしは、near より離れている。
    """
    table, line = {}, None
    for value in sorted(values, reverse=largest):
        if line is None or abs(value - line) > near:
            line = value
        table[value] = line
    return table


def _evened(rects, cell) -> list:
    """文字の行数や置き方の少しの違いで縁が段にならないよう、線をそろえる。"""
    tables = [_even({rect[at] for rect in rects}, 0.25 * cell[at % 2], at > 1)
              for at in range(4)]
    return [tuple(table[edge] for table, edge in zip(tables, rect))
            for rect in rects]


@dataclass
class _Piece:
    """アイコンに沿う枠 1 つ。rects は合わせると枠の形になる矩形。

    plain は、線をそろえる前の矩形。corners は角の並び（frames.corners_of）。
    """

    part: list
    rects: list
    plain: list
    corners: list


def _connected(indexes, links) -> list[list[int]]:
    """つながっている物どうしに分ける。"""
    left, made = set(indexes), []
    for start in indexes:
        if start not in left:
            continue
        left.discard(start)
        part = [start]
        for index in part:
            for near in links[index]:
                if near in left:
                    left.discard(near)
                    part.append(near)
        made.append(sorted(part))
    return made


def _fitted(part, desk, links) -> list[_Piece]:
    """アイコンに沿う形を作る。別の物を輪で囲むときは、輪を切り分ける。"""
    boxes, inside, home = desk.boxes, set(part), desk.homes[part[0]]
    plain = [boxes[i] for i in part] + [
        rect for i in part for j, route in links[i].items()
        if i < j and j in inside for rect in route]
    cell, pad = desk.cells[part[0]], desk.pads[part[0]]
    widths = [max(_NOTCH * edge, _SLIT * edge + 2 * pad) for edge in cell]
    around = [_middle(boxes[k]) for k in desk.under(bounds_of(plain), home)
              if k not in inside]

    def clear(rect):
        return not around or all(k in inside for k in desk.under(rect, home))

    for rects in (_evened(plain, cell), plain):
        corners = corners_of(rects, around) if all(map(clear, rects)) else None
        if corners is None:
            continue
        whole, closed = rects, corners
        while closed is not None:
            rects, corners = whole, closed
            thin = [rect for rect in notches(corners, *widths) if clear(rect)]
            whole = rects + thin
            closed = corners_of(whole, around) if thin else None
        return [_Piece(part, rects, plain, corners)]
    halves = _split(part, boxes)
    if halves is None:
        rects = [_bounds(boxes, part)]
        return [_Piece(part, rects, rects, box_corners(rects[0]))]
    return [piece for half in halves for less in _connected(sorted(half), links)
            for piece in _fitted(less, desk, links)]


def _loosened(pieces, desk) -> list[_Piece]:
    """線をそろえたために枠どうしが重なった所は、そろえる前の形に戻す。"""
    bounds = [bounds_of(piece.rects) for piece in pieces]
    back = {index for i, j in combinations(range(len(pieces)), 2)
            if _overlap(bounds[i], bounds[j], desk.touch)
            and desk.homes[pieces[i].part[0]] == desk.homes[pieces[j].part[0]]
            and any(_overlap(one, other, desk.touch) for one in pieces[i].rects
                    for other in pieces[j].rects)
            for index in (i, j)}
    return [replace(piece, corners=corners_of(piece.plain))
            if index in back else piece for index, piece in enumerate(pieces)]


def _one_frame(key, rule) -> bool:
    """離れていても 1 つの枠で囲むまとまりか。"""
    return rule["together"] and key[0] == "group"


def may_cover(key, rule) -> bool:
    """key のまとまりの枠が、ほかのアイコンの上を通ることがあるか。"""
    return _one_frame(key, rule) or rule["shape"] == "box" and not rule["clear"]


def clusters(places, boxes, cells, homes, keys, pads, rule) -> list[tuple]:
    """アイコンをエリアごとに分け、(番号の並び, 覆う形) の並びを返す。

    places は左上の座標、boxes は絵と文字の矩形、cells は升目の大きさ、
    homes は載っているモニター。keys はまとめてよい相手を示す値で、同じ値の
    物どうしだけをつなげる。None は、どのエリアにも入れない物。登録した
    グループの key は ("group", 番号) とする。pads は、あとで付ける余白。
    覆う形は、右回りの角の並び（frames.corners_of を参照）で、余白はまだ
    付いていない。
    """
    desk = _Desk(places, boxes, cells, homes, keys, pads)

    def one_frame(indexes):
        return _one_frame(keys[indexes[0]], rule)

    together: dict = {}
    apart = []
    for index, key in enumerate(keys):
        if key is None:
            continue
        if one_frame([index]):
            together.setdefault((homes[index], key), []).append(index)
        else:
            apart.append(index)
    links = _links(desk, rule, [
        (home, key, _surrounding(part, desk)) for (home, key), part in
        together.items()])
    whole, made = list(together.values()), []
    if rule["shape"] == "fit":
        made = [(piece.part, piece.corners) for piece in _loosened([
            piece for part in _connected(apart, links)
            for piece in _fitted(part, desk, links)], desk)]
    else:
        whole += _connected(apart, links)
        if rule["clear"]:
            whole = _uncross([
                piece for part in whole for piece in (
                    [part] if one_frame(part) else _cut(part, desk))],
                desk, one_frame)
    made += [(sorted(part), box_corners(_surrounding(part, desk)))
             for part in whole]
    return [(part, corners) for part, corners in made
            if rule["singles"] or len(part) > 1]
