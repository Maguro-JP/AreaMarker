"""泡の並べ方を決める。

石けんの膜は、いつもいちばん小さい面積に縮もうとするので、泡は球（画面の上では
円）になる。並びの形にも隣の物にも関わらず、泡はいつも円にする。角の丸い四角は
ゼリーの形なので、泡では使わない。

- エリア 1 つを、中の物が全部入るいちばん小さい円 1 つで包む
- 設定（each）で、アイコンを 1 個ずつ円で包むこともできる
- 近くの円どうしは、透けて重なる。押し合って平らになることはない
- 名前は、円の中の、どのアイコンにも重ならない所に置く

描くことにも Windows にも関わらない、座標の計算だけを置く。座標は実画素で、
y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .frames import bounds_of, box_corners

# ここからの幅は、拡大率 100% のときの画素。
_RIM = 4                # 名前と泡の縁の間
_NAME = 24              # 名前を書く余白の高さ
_BLANK = 12             # アイコンの矩形の、絵の左右の空き


@dataclass(frozen=True)
class Bubble:
    """泡 1 つ。中心 (x, y)、半径 radius の円。clear は、中の物と円の間の幅。"""

    x: float
    y: float
    radius: float
    clear: float = 4.0

    def moved(self, dx, dy) -> "Bubble":
        return replace(self, x=self.x + dx, y=self.y + dy)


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

    boxes はアイコンの矩形。name_width は、文字の高さを 1 としたときの名前の
    幅で、名前を出さなければ 0。
    """

    boxes: tuple
    name_width: float = 0.0


def hull(points) -> tuple:
    """点を全て囲む、へこみの無い形の角。"""
    points, made = sorted(set(points)), []
    for way in (points, points[::-1]):
        side = []
        for point in way:
            while len(side) > 1 and (
                    (side[-1][0] - side[-2][0]) * (point[1] - side[-2][1])
                    - (side[-1][1] - side[-2][1]) * (point[0] - side[-2][0])) <= 0:
                side.pop()
            side.append(point)
        made += side[:-1]
    return tuple(made)


def enclosing_circle(points) -> tuple:
    """点を全て囲む、いちばん小さい円の (中心の x, y, 半径)。"""
    def across(a, b):
        return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, math.dist(a, b) / 2)

    def through(a, b, c):
        bx, by, cx, cy = b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]
        twice = 2 * (bx * cy - by * cx)
        if abs(twice) < 1e-9:
            return max(across(a, b), across(b, c), across(a, c),
                       key=lambda circle: circle[2])
        ux = (cy * (bx * bx + by * by) - by * (cx * cx + cy * cy)) / twice
        uy = (bx * (cx * cx + cy * cy) - cx * (bx * bx + by * by)) / twice
        return a[0] + ux, a[1] + uy, math.hypot(ux, uy)

    def outside(circle, point):
        return math.dist(circle[:2], point) > circle[2] + 1e-6

    # 遠い点から足すと、円はほとんど作り直さずに済む。
    middle = [sum(values) / len(points) for values in zip(*points)]
    points = sorted(points, key=lambda point: -math.dist(point, middle))
    circle = (*points[0], 0.0)
    for i, first in enumerate(points):
        if not outside(circle, first):
            continue
        circle = (*first, 0.0)
        for j, second in enumerate(points[:i]):
            if not outside(circle, second):
                continue
            circle = across(first, second)
            for third in points[:j]:
                if outside(circle, third):
                    circle = through(first, second, third)
    return circle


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


def _overlap(one, other) -> bool:
    return one[0] < other[2] and other[0] < one[2] \
        and one[1] < other[3] and other[1] < one[3]


def _edge_spot(members, others, screen, pad, unit):
    """エリア全体の上か下の、名前を置く (範囲, 下か, 近くに others があるか)。

    others は、ほかのアイコンと、先に決めた名前の矩形。上を選び、そこがふさがって
    いるか、別のアイコンの名前に見えるほど近ければ、下にする。置けなければ None。
    """
    high, found = _NAME * unit, []
    left, top, right, bottom = bounds_of(members.boxes)
    half = min(members.name_width * high * 5 / 6 + 4 * unit,
               right - left + 2 * pad) / 2
    middle = min(max((left + right) / 2, screen[0] + half), screen[2] - half)
    for below, y in ((False, top - high), (True, bottom)):
        place = middle - half, y, middle + half, y + high
        if screen[1] <= y <= screen[3] - high \
                and not any(_overlap(place, box) for box in others):
            near = place[0], y - high / 2, place[2], y + 1.5 * high
            found.append((any(_overlap(near, box) for box in others), below, place))
    if not found:
        return None
    crowded, below, place = min(found)
    return place, below, crowded


def _spare_spot(circle, members, others, rivals, screen, unit):
    """円の中の空いた所のうち、中のアイコンにいちばん近い、名前の範囲。

    長い並びを包む円では、並びの横が広く空く。rivals はほかのエリアの円で、
    どちらの名前か分かるように、重なっていない所を先に選ぶ。
    """
    x, y, radius = circle.x, circle.y, circle.radius
    high = _NAME * unit
    half = members.name_width * high * 5 / 12 + 2 * unit
    near, found = high / 3, []
    for row in range(math.ceil(2 * radius / high)):
        top = y - radius + row * high
        for column in range(math.ceil(2 * radius / high)):
            left = x - radius + column * high
            place = left, top, left + 2 * half, top + high
            if place[0] < screen[0] or place[1] < screen[1] \
                    or place[2] > screen[2] or place[3] > screen[3] \
                    or any(math.dist(corner, (x, y)) > radius - _RIM * unit
                           for corner in box_corners(place)):
                continue
            around = (left - near, top - near, place[2] + near, place[3] + near)
            if any(_overlap(around, box) for box in (*others, *members.boxes)):
                continue
            middle = left + half, top + high / 2
            covered = any(math.dist(middle, (rival.x, rival.y)) < rival.radius
                          for rival in rivals)
            found.append((covered, min(math.dist(middle, (
                min(max(middle[0], box[0]), box[2]), min(max(middle[1], box[1]), box[3])))
                for box in members.boxes), top, place))
    return min(found)[-1] if found else None


def _around(boxes, clear, unit, name=None) -> Bubble:
    """boxes と、あれば名前の矩形 name を包む、いちばん小さい円。"""
    x, y, radius = enclosing_circle(hull([
        *(point for box in boxes for point in _icon_shape(box, unit)),
        *(box_corners(name) if name else ())]))
    return Bubble(x, y, radius + clear, clear)


def lay_bubbles(groups, loose, pad, screen, unit=1.0, each=False) -> list:
    """1 つのモニターの上の泡を、エリアごとに決める。

    :param groups: エリアごとの Members。
    :param loose: どのエリアにも入らないアイコンの矩形。
    :param pad: アイコンと枠の間に空けたい余白（実画素）。
    :param screen: 名前を置いてよい範囲。
    :param unit: モニターの拡大率。
    :param each: アイコンを 1 個ずつ別の泡で包むか。
    :returns: groups と同じ順の Cluster のリスト。
    """
    clear = 2 * unit + pad / 6
    circles = [_around(members.boxes, clear, unit) for members in groups]
    named, made = [], []
    for index, members in enumerate(groups):
        others = [*loose, *named, *(box for other in groups if other is not members
                                    for box in other.boxes)]
        place, below = None, False
        if members.name_width > 0:
            spot = _edge_spot(members, others, screen, pad, unit)
            if not each and (not spot or spot[2]):
                place = _spare_spot(circles[index], members, others, [
                    circle for number, circle in enumerate(circles)
                    if number != index], screen, unit)
            if spot and not place:
                place, below, _crowded = spot
                circles[index] = _around(members.boxes, clear, unit, place)
        if place:
            named.append(place)
        made.append(Cluster(
            tuple(_around((box,), clear, unit) for box in members.boxes) if each
            else (circles[index],), place, below))
    return made
