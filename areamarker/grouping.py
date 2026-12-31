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

ここは画面にも Windows にも触れず、升目の計算だけをする。
"""

from __future__ import annotations

import re

UNITS = ("near", "kind", "groups")
SHAPES = ("fit", "box")
MAX_GAP = 3
MAX_PADDING = 64
DEFAULT_GROUP_COLOR = "#FF7A1A"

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


def item_key(name) -> str:
    """アイコンの名前を比べるための形。大文字と小文字は区別しない。"""
    return str(name).strip().casefold()


def normalize_groups(raw) -> list[dict]:
    """登録したグループの節を、名前とアイコンが重ならない並びにする。"""
    made, names, taken = [], set(), set()
    for entry in raw if isinstance(raw, (list, tuple)) else ():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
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
    there, missing = set(keys), {}
    for key, index in listed.items():
        if key not in there:
            missing.setdefault(_plain(key) or key, index)
    return [listed[key] if key in listed
            else missing.get(key, missing.get(_plain(key))) for key in keys]


def _linked(one, other, cell, rule) -> bool:
    """左上の座標が one と other の 2 つを、つなげるか。"""
    across = abs(one[0] - other[0]) / max(1, cell[0])
    down = abs(one[1] - other[1]) / max(1, cell[1])
    # 半マスより近いずれは、同じ列・同じ段とみなす。
    if across < 0.5 and down < 0.5:
        return True
    reach = rule["gap"] + 1.5
    if down < 0.5:
        return rule["horizontal"] and across < reach
    if across < 0.5:
        return rule["vertical"] and down < reach
    return rule["diagonal"] and across < reach and down < reach


def _bounds(boxes, indexes) -> tuple:
    return (min(boxes[i][0] for i in indexes), min(boxes[i][1] for i in indexes),
            max(boxes[i][2] for i in indexes), max(boxes[i][3] for i in indexes))


def _middle(box) -> tuple:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _inside(box, rect) -> bool:
    x, y = _middle(box)
    return rect[0] < x < rect[2] and rect[1] < y < rect[3]


def _size(rect) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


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


def _cut(indexes, others, boxes) -> list[list[int]]:
    """others のアイコンを囲まなくなるまで、まとまりを切り分ける。"""
    rect = _bounds(boxes, indexes)
    parts = _split(indexes, boxes) if any(
        _inside(boxes[i], rect) for i in others) else None
    if parts is None:
        return [indexes]
    return [piece for part in parts for piece in _cut(part, others, boxes)]


def _uncross(pieces, boxes, homes, fixed) -> list[list[int]]:
    """空いた升目の上で枠が交わらなくなるまで、広い方を切り分ける。

    fixed は、切ってはいけないまとまりかどうかを返す関数。
    """
    pieces = list(pieces)
    while True:
        rects = [_bounds(boxes, piece) for piece in pieces]
        crossing = [
            index for i in range(len(pieces)) for j in range(i + 1, len(pieces))
            if homes[pieces[i][0]] == homes[pieces[j][0]]
            and rects[i][0] < rects[j][2] and rects[j][0] < rects[i][2]
            and rects[i][1] < rects[j][3] and rects[j][1] < rects[i][3]
            for index in (i, j) if not fixed(pieces[index])]
        for index in sorted(crossing, key=lambda at: -_size(rects[at])):
            parts = _split(pieces[index], boxes)
            if parts is not None:
                pieces[index:index + 1] = parts
                break
        else:
            return pieces


def clusters(places, boxes, cells, homes, keys, rule) -> list[list[int]]:
    """アイコンの番号を、エリアごとのまとまりに分ける。

    places は左上の座標、boxes は絵と文字の矩形、cells は升目の大きさ、
    homes は載っているモニター。keys はまとめてよい相手を示す値で、同じ値の
    物どうしだけをつなげる。None は、どのエリアにも入れない物。登録した
    グループの key は ("group", 番号) とする。
    """
    count = len(places)
    parent = list(range(count))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def one_frame(key):
        return rule["together"] and key[0] == "group"

    def blocked(i, j):
        """空いた升目に、別のエリアのアイコンがあるか。"""
        rect = _bounds(boxes, (i, j))
        return any(homes[k] == homes[i] and keys[k] != keys[i]
                   and _inside(boxes[k], rect) for k in range(count))

    for i in range(count):
        for j in range(i + 1, count):
            if (keys[i] is None or keys[i] != keys[j] or homes[i] != homes[j]
                    or find(i) == find(j)):
                continue
            if one_frame(keys[i]) or (
                    _linked(places[i], places[j], cells[i], rule)
                    and not (rule["gap"] and blocked(i, j))):
                parent[find(j)] = find(i)

    found: dict[int, list[int]] = {}
    for i in range(count):
        if keys[i] is not None:
            found.setdefault(find(i), []).append(i)
    def fixed(indexes):
        return one_frame(keys[indexes[0]])

    made = list(found.values())
    if rule["clear"]:
        pieces = []
        for indexes in made:
            inside = set(indexes)
            pieces += [indexes] if fixed(indexes) else _cut(indexes, [
                k for k in range(count)
                if k not in inside and homes[k] == homes[indexes[0]]], boxes)
        made = _uncross(pieces, boxes, homes, fixed)
    return [sorted(indexes) for indexes in made
            if rule["singles"] or len(indexes) > 1]


def spread_apart(bares, padded, homes, space=2) -> list[tuple]:
    """余白が重なった枠どうしを、間の真ん中で離す。

    bares はアイコンだけを囲む矩形、padded は余白を付けた矩形。アイコンの
    矩形どうしが重なっているときは、離しようが無いのでそのままにする。
    """
    made = [list(rect) for rect in padded]
    for i, one in enumerate(bares):
        for j in range(i + 1, len(bares)):
            other = bares[j]
            if homes[i] != homes[j] or not (
                    padded[i][0] < padded[j][2] and padded[j][0] < padded[i][2]
                    and padded[i][1] < padded[j][3]
                    and padded[j][1] < padded[i][3]):
                continue
            # (間の広さ, 軸, 手前の枠, 奥の枠)。広く空いている向きで離す。
            room, axis, near, far = max(
                (second[axis] - first[axis + 2], axis, a, b)
                for axis in (0, 1)
                for a, b, first, second in ((i, j, one, other),
                                            (j, i, other, one)))
            if room < 0:
                continue
            middle = (bares[near][axis + 2] + bares[far][axis]) / 2
            half = min(space, room / 2)
            made[near][axis + 2] = min(made[near][axis + 2],
                                       int(middle - half))
            made[far][axis] = max(made[far][axis], -int(-(middle + half) // 1))
    # 端数を落としても、アイコンには食い込ませない。
    return [(min(rect[0], bare[0]), min(rect[1], bare[1]),
             max(rect[2], bare[2]), max(rect[3], bare[3]))
            for rect, bare in zip(made, bares)]
