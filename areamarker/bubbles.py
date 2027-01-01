"""泡の並べ方を決める。

石けんの膜は、いつもいちばん小さい面積に縮もうとする。だから、1 つだけの泡は球
（画面の上では円）になり、くっついた泡の間の膜は平らになる。ここでは、エリアに
入るアイコンの矩形から、その形に並んだ泡を作る。

- 正方形に近いかたまりは 1 つの泡で囲む。細長い並びは、丸い泡がいくつか
  くっついた形になる。分け方は、膜の長さと使う場所の合計が小さい物を選ぶ
- 名前は、入れても泡があまり大きくならず、隣ともぶつからない所に置く
- 自分のエリアに入らないアイコンには、膜を掛けない。泡どうしが当たる所の形は
  bubble_walls が決める

設定で、アイコン 1 個に泡 1 つの並べ方（each）も選べる。その場合も、当たる所は
同じ決まりで仕切るので、並んだ泡は角の丸い升目に近い形になる。

描くことにも Windows にも関わらない、座標の計算だけを置く。座標は実画素で、
y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .bubble_walls import (
    APART, LOOSE, Draft, bare_length, enclosing_circle, hull, nearest, parting, press,
)
from .frames import bounds_of, box_corners

# ここからの幅は、拡大率 100% のときの画素。
_TOUCH = 8              # 矩形の重なりを、触れているだけとみなす幅
_KISS = 3               # くっついて見えるために、円が重なる幅
_SWELL = 8              # 隣の泡に届かせるために、半径を足してよい幅
#: くっついた 2 つの円の交わる所で、半径どうしが作る角。60 度なら、3 枚の膜が
#: 120 度ずつで出会う。
_MEETING = math.radians(60)
#: そこまで膨らませるときの、足してよい幅の上限を決める長さ。アイコン 1 個の泡
#: （半径がおよそ 58）なら 40 画素で、大きい泡ほど少なくする。
_FULLEST = 48
_UNEVEN = 6             # くっついた泡どうしの、足す幅の差の上限
_NAME = 24              # 名前を書く余白の高さ
_BLANK = 12             # アイコンの矩形の、絵の左右の空き

#: 場所の広さを、膜の長さと比べる物差し（升目の大きさを 1 とする）。大きいほど
#: 1 つの泡に多くのアイコンが入る。
_ROOMY = 1.0
#: 隣に触れていないのに平らになる長さを、膜の長さの何倍に数えるか。
_BARE = 8.0
#: 名前を下に置くことの、上に置くことに比べた選ばれにくさ（膜の長さ）。
_BELOW = 80
# 名前の上か下に別の泡のアイコンが迫る所の、選ばれにくさ。そのアイコンの
# 名前に見えてしまうため。
_CROWDED = 160
#: 分け方を全て試す、アイコンの数の上限。
_SEARCHED = 14
#: 名前を置く泡を、上から何番目まで調べるか。
_NAMED = 12
#: 膜で切られて残った広さを調べる向き。
_DIRECTIONS = tuple((math.cos(math.tau * step / 24), math.sin(math.tau * step / 24))
                    for step in range(24))


@dataclass(frozen=True)
class Cluster:
    """エリア 1 つを包む泡の集まり。

    name_place は名前を書く範囲か None。name_below は、名前がアイコンの下に
    あるか（でなければ上）。
    """

    bubbles: tuple
    name_place: tuple | None = None
    name_below: bool = False


@dataclass(frozen=True)
class Members:
    """エリア 1 つに入る物。

    boxes はアイコンの矩形、cell は升目の大きさ。name_width は、文字の高さを
    1 としたときの名前の幅で、名前を出さなければ 0。whole なら、ほかの
    アイコンに掛かっても 1 つの泡で包む。
    """

    boxes: tuple
    cell: tuple
    name_width: float = 0.0
    whole: bool = False


def _icon_shape(box, unit) -> tuple:
    """アイコンの矩形のうち、絵と文字のある所を囲む角。

    絵は文字より狭く、文字は下の段ほど短いので、四隅は空いている。
    """
    x0, y0, x1, y1 = box
    wide, tall = x1 - x0, y1 - y0
    side, edge = min(_BLANK * unit, 0.25 * wide), 0.1 * wide
    return ((x0 + side, y0), (x1 - side, y0), (x1, y0 + 0.55 * tall),
            (x1, y1 - 0.1 * tall), (x1 - edge, y1), (x0 + edge, y1),
            (x0, y1 - 0.1 * tall), (x0, y0 + 0.55 * tall))


@dataclass(frozen=True)
class _Wrap:
    """かたまり 1 つを包む泡と、そう包むことの選ばれにくさ。

    blocked は、膜を掛けずには包めないほかのアイコンの数。cost は、形の
    悪さを膜の長さに直した物。
    """

    draft: Draft
    blocked: int
    cost: float


class _Divider:
    """エリア 1 つのアイコンを、1 つの泡で包むかたまりに分ける。

    others は、包まないアイコンの形。screen は、泡の見える範囲。
    """

    def __init__(self, members, others, screen, clear, unit):
        self._boxes, self._cell = members.boxes, members.cell
        self._shapes = [_icon_shape(box, unit) for box in members.boxes]
        self._others, self._screen = others, screen
        self._clear, self._unit = clear, unit
        self._roomy = _ROOMY * sum(members.cell) / 2
        self._wraps, self._plans, self._bares = {}, {}, {}

    def wrap(self, part) -> _Wrap:
        """かたまり part（boxes の番号の組）を 1 つの泡で包んだとき。"""
        if part not in self._wraps:
            self._wraps[part] = self.around(part)
        return self._wraps[part]

    def around(self, part, name=None) -> _Wrap:
        """かたまり part と、名前の矩形 name を 1 つの泡で包んだとき。"""
        points = hull([*(point for i in part for point in self._shapes[i]),
                       *(box_corners(name) if name else ())])
        x, y, radius = enclosing_circle(points)
        radius += self._clear
        left, top, right, bottom = self._screen
        walls = [(-1, 0, x - left), (0, -1, y - top), (1, 0, right - x),
                 (0, 1, bottom - y)]
        blocked = 0
        for other in self._others:
            near = nearest(other, x, y)
            if math.dist(near, (x, y)) >= radius:
                continue
            nx, ny, inner, outer = parting(points, other, math.atan2(
                near[1] - y, near[0] - x), LOOSE * self._unit)
            if outer - inner < -_TOUCH * self._unit:
                blocked += 1
            else:
                walls.append((nx, ny, (inner + outer) / 2 - x * nx - y * ny))
        seen = [radius] * len(_DIRECTIONS)
        for nx, ny, far in walls:
            far = max(0.0, far)
            for index, (dx, dy) in enumerate(_DIRECTIONS if far < radius else ()):
                ahead = dx * nx + dy * ny
                if ahead * seen[index] > far:
                    seen[index] = far / ahead
        # 膜が短く、場所を取らず、ほかの物や画面の端で切れても丸い物がよい。
        kept = sum(far * far for far in seen) / (len(seen) * radius ** 2)
        return _Wrap(Draft(points, x, y, radius), blocked, (
            math.tau * radius + math.pi * radius ** 2 / self._roomy)
            / max(0.05, kept) ** 2)

    def _bare(self, one, other) -> float:
        """2 つのかたまりの間の、触れていないのに平らになる長さ。"""
        key = one, other
        if key not in self._bares:
            self._bares[key] = bare_length(
                self.wrap(one).draft, self.wrap(other).draft, self._unit)
        return self._bares[key]

    def _whole(self, part) -> tuple:
        """part を分けずに包むときの (包めない数, 選ばれにくさ, かたまりの組)。"""
        wrap = self.wrap(part)
        return wrap.blocked, wrap.cost, (part,)

    def _both(self, one, other) -> tuple:
        """2 つの分け方を並べた物。形は _whole と同じ。"""
        return one[0] + other[0], one[1] + other[1] + _BARE * sum(
            self._bare(a, b) for a in one[2] for b in other[2]), one[2] + other[2]

    def _cuts(self, part):
        """縦か横に 2 つへ切り分けた組を、順に返す。"""
        now = self.wrap(part)
        for axis in (0, 1):
            middles = {i: (self._boxes[i][axis] + self._boxes[i][axis + 2]) / 2
                       for i in part}
            order = sorted(part, key=lambda i: (middles[i], i))
            for at in range(1, len(order)):
                step = middles[order[at]] - middles[order[at - 1]]
                if step < 0.35 * self._cell[axis]:      # 同じ列や段では切らない
                    continue
                halves = tuple(sorted(order[:at])), tuple(sorted(order[at:]))
                # 離れた泡に分けてよいのは、間にほかの物があるときだけ。
                if now.blocked or self._joined(*halves):
                    yield halves

    def _joined(self, one, other) -> bool:
        """2 つのかたまりの泡が、少し膨らませればくっつくか。"""
        return _short(self.wrap(one).draft, self.wrap(other).draft,
                      self._unit) <= 2 * _SWELL * self._unit

    def _plan(self, part) -> tuple:
        """part のいちばんよい分け方。形は _whole と同じ。"""
        if part not in self._plans:
            plans = [self._whole(part)]
            cuts = list(self._cuts(part))
            if cuts and len(part) > _SEARCHED:
                # 数が多いときは、2 つに分けたときの値打ちだけで切る所を決める。
                best = min((self._both(*map(self._whole, halves))[:2], halves)
                           for halves in cuts)
                cuts = [best[1]] if best[0] < plans[0][:2] else []
            plans += [self._both(*map(self._plan, halves)) for halves in cuts]
            self._plans[part] = min(plans)
        return self._plans[part]

    def parts(self) -> list:
        """分けたかたまり。1 つは、boxes の番号の組。"""
        return self._connected(sorted(
            self._plan(tuple(range(len(self._boxes))))[2]))

    def _connected(self, parts) -> list:
        """分けるうちに離れてしまった泡を、いちばん近い泡と 1 つに戻す。"""
        def apart(one, other):
            first, second = self.wrap(one).draft, self.wrap(other).draft
            return math.hypot(first.x - second.x, first.y - second.y)

        while len(parts) > 1:
            group, todo = {parts[0]}, [parts[0]]
            while todo:
                part = todo.pop()
                near = {other for other in parts
                        if other not in group and self._joined(part, other)}
                group |= near
                todo += near
            for _far, one, other in sorted(
                    (apart(one, other), one, other) for one in group
                    for other in parts if other not in group):
                both = tuple(sorted(one + other))
                if not self.wrap(both).blocked:
                    parts = sorted({*parts, both} - {one, other})
                    break
            else:
                break
        return parts


def _short(one, other, unit) -> float:
    """2 つの泡がくっついて見えるまでに、足りない長さ。"""
    return math.hypot(one.x - other.x, one.y - other.y) + _KISS * unit \
        - one.radius - other.radius


def _swollen(drafts, others, loose, unit) -> list:
    """同じエリアの泡を、外の膜と境の膜が 120 度に近い角で出会うまで膨らませる。

    others はほかのエリアの泡、loose は囲まないアイコンの形で、それに届く所
    までは膨らませない。隣に少しだけ届かない泡は、いつもくっつける。
    """
    grown, near = [], []
    for one in drafts:
        least, wanted, beside = 0.0, math.inf, []
        for number, other in enumerate(drafts):
            short = _short(one, other, unit)
            if other is one or short > 2 * _SWELL * unit:
                continue
            beside.append(number)
            least = max(least, short / 2)
            # 2 つの円の交わる所で、半径どうしが _MEETING の角を作る大きさ。
            a, b = one.radius, other.radius
            size = math.hypot(one.x - other.x, one.y - other.y) / math.sqrt(
                a * a + b * b - 2 * a * b * math.cos(_MEETING))
            wanted = min(wanted, (size - 1) * a)
        if wanted < math.inf:
            room = min([(math.hypot(one.x - other.x, one.y - other.y)
                         - one.radius - other.radius - APART * unit) / 2
                        for other in others]
                       + [math.dist(nearest(points, one.x, one.y), (one.x, one.y))
                          - one.radius - LOOSE * unit for points in loose],
                       default=math.inf)
            wanted = max(least, min(wanted, room, (_FULLEST * unit) ** 2 / one.radius))
        else:
            wanted = 0.0
        grown.append((least, wanted))
        near.append(beside)
    made = [wanted for _least, wanted in grown]
    # 片方だけが膨らむと、境の膜が隣に届かない所まで平らになる。
    for _ in drafts if len(drafts) < 9 else range(8):
        made = [max(least, min([more, *(made[number] + _UNEVEN * unit
                                        for number in beside)]))
                for (least, _wanted), more, beside in zip(grown, made, near)]
    return [replace(one, radius=one.radius + more) for one, more in zip(drafts, made)]


def _overlap(one, other) -> bool:
    return one[0] < other[2] and other[0] < one[2] \
        and one[1] < other[3] and other[1] < one[3]


def _name_spot(members, parts, divider, busy, usable, pad, unit):
    """名前を置く (かたまりの番号, 範囲, アイコンの下か)。置けなければ None。

    busy は、名前を重ねてはいけない矩形。
    """
    if members.name_width <= 0:
        return None
    high, found = _NAME * unit, []
    places = {index: bounds_of([members.boxes[i] for i in part])
              for index, part in enumerate(parts)}
    for index in sorted(places, key=lambda index: places[index][1::-1])[:_NAMED]:
        left, top, right, bottom = places[index]
        wrap = divider.wrap(parts[index])
        half = min(members.name_width * high * 5 / 6 + 4 * unit,
                   right - left + 2 * pad) / 2
        least, most = min(left - pad + half, wrap.draft.x), \
            max(right + pad - half, wrap.draft.x)
        for below, y in ((False, top - high), (True, bottom)):
            if not usable[1] <= y <= usable[3] - high:
                continue
            for x in {wrap.draft.x, (wrap.draft.x + least) / 2, least,
                      (wrap.draft.x + most) / 2, most}:
                x = min(max(x, usable[0] + half), usable[2] - half)
                place = x - half, y, x + half, y + high
                if not any(_overlap(place, box) for box in busy):
                    named = divider.around(parts[index], place)
                    own = {members.boxes[i] for i in parts[index]}
                    near = (place[0], y - high / 2, place[2], y + 1.5 * high)
                    crowded = any(_overlap(near, box) for box in busy
                                  if box not in own)
                    found.append((
                        named.blocked, round(
                            named.cost - wrap.cost + _BELOW * unit * below
                            + _CROWDED * unit * crowded
                            + abs(x - wrap.draft.x)),
                        top, left, index, place, below))
    return min(found)[4:] if found else None


def lay_bubbles(groups, loose, pad, screen, unit=1.0, each=False) -> list:
    """1 つのモニターの上の泡を、エリアごとに決める。

    :param groups: エリアごとの Members。
    :param loose: どのエリアにも入らないアイコンの矩形。
    :param pad: アイコンと枠の間に空けたい余白（実画素）。
    :param screen: 泡が見えて、名前を置いてよい範囲。
    :param unit: モニターの拡大率。
    :param each: アイコンを 1 個ずつ別の泡で包むか。
    :returns: groups と同じ順の Cluster のリスト。
    """
    clear = 2 * unit + pad / 6
    busy = [*loose, *(box for members in groups for box in members.boxes)]
    loose = [_icon_shape(box, unit) for box in loose]
    shapes = [[_icon_shape(box, unit) for box in members.boxes]
              for members in groups]
    drafts, spots = [], []
    for owner, members in enumerate(groups):
        divider = _Divider(members, () if members.whole else [
            *loose, *(shape for index, others in enumerate(shapes)
                      if index != owner for shape in others)], screen, clear, unit)
        numbers = range(len(members.boxes))
        parts = [tuple(numbers)] if members.whole \
            else [(index,) for index in numbers] if each else divider.parts()
        spot = _name_spot(members, parts, divider, busy, screen, pad, unit)
        if spot:
            busy.append(spot[1])
            spots.append((len(drafts) + spot[0], *spot[1:]))
        else:
            spots.append(None)
        made = [replace((divider.around(part, spot[1]) if spot and spot[0] == index
                         else divider.wrap(part)).draft, owner=owner)
                for index, part in enumerate(parts)]
        drafts += made

    drafts = [draft for owner, members in enumerate(groups) for draft in _swollen(
        [one for one in drafts if one.owner == owner],
        [one for one in drafts if one.owner != owner],
        loose, unit)]
    bubbles = press(drafts, loose, unit, clear, {
        owner for owner, members in enumerate(groups) if members.whole})
    made = []
    for owner, spot in enumerate(spots):
        place = None
        if spot:
            index, (left, top, right, bottom), _below = spot
            low, high = bubbles[index].across(top, bottom, clear)
            half = min(right - left, high - low) / 2
            middle = min(max((left + right) / 2, low + half), high - half)
            if half > 0:
                place = middle - half, top, middle + half, bottom
        made.append(Cluster(tuple(
            bubble for bubble, draft in zip(bubbles, drafts)
            if draft.owner == owner), place, bool(place) and spot[2]))
    return made
