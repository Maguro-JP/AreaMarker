"""エリア 1 つを、泡 1 つで包む。

石けんの膜は、いちばん小さい面積に縮もうとするので、1 つだけの泡は球（画面の
上では円）になる。エリアの並びが正方形に近ければ円で、細長ければ、4 つの辺が
同じだけ膨らんだ長い泡で包む。正方形の 4 つの辺を膨らませると、ちょうど円になる。

ほかのアイコンや隣の泡に当たる辺は、当たらなくなるまで膨らみを減らす。ほかの
アイコンが並びの中に入り込んでいて、それでも包めないエリアは、None を返す。
呼ぶ側は、アイコンの並びに沿った枠の形で描く。

座標の計算だけを置く。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math

from .bubble_walls import APART, LOOSE, Arc, Bubble, enclosing_circle
from .frames import bounds_of

# 拡大率 100% のときの幅（画素）。
_BEND = 34              # 角の丸みの上限
_SHARPER = 3            # 辺を中へ 1 画素寄せるごとに、丸みを減らす幅
_BLANK = 4              # アイコンの矩形の、左右の端の空き
_TIGHT = 6              # 隣に押されたときに、アイコンの矩形の中へ寄せてよい幅
_STEP = 1.5             # 一度に寄せる幅
#: 円で包んでよい、円の広さの上限（並びを囲む四角の広さを 1 とする）。
_WIDE = 2.1
_FRAMED = 6             # 枠の形にしたエリアのアイコンとの間
_LESS = 0.85            # 当たったときに、辺の膨らみを減らす割合
_ROUNDS = 60
#: 平らな辺の、膨らみの下限（辺の長さに対する割合）。
_FLAT = 0.002
_EVERY = math.pi / 16   # 当たりを調べる点の、向きの間隔の上限

_TOP, _RIGHT, _BOTTOM, _LEFT = range(4)


def swelling(wide, tall) -> float:
    """4 つの辺が同じだけ膨らみ、角の無い形になるときの、辺の膨らみ。"""
    both = wide + tall
    return (math.sqrt(both * both + 4 * wide * tall) - both) / 4


def arcs_around(rect, swells, bend) -> list:
    """四角 rect の辺を swells（上・右・下・左）だけ膨らませた縁の (円弧, 辺)。

    角は半径 bend で丸める。角の円弧の辺は None。座標は rect の中心から測る。
    """
    x0, y0, x1, y1 = rect
    half = (x1 - x0) / 2, (y1 - y0) / 2
    made = []
    # 右回り。外向きの角度は、右が 0、下が 90 度。
    for side in (_RIGHT, _BOTTOM, _LEFT, _TOP):
        facing = (side - _RIGHT) % 4 * math.pi / 2
        out, along = half if side % 2 else half[::-1]
        lean = 2 * math.atan(max(_FLAT, swells[side] / along))
        following = swells[(side + 1) % 4] / out
        size = along / math.sin(lean)
        back = out - size * math.cos(lean)
        nx, ny = round(math.cos(facing)), round(math.sin(facing))
        made.append((Arc(nx * back, ny * back, size + bend, facing - lean,
                         2 * lean), side))
        left = math.pi / 2 - lean - 2 * math.atan(max(_FLAT, following))
        if left > 1e-3:
            made.append((Arc(nx * out - ny * along, ny * out + nx * along,
                             bend, facing + lean, left), None))
    return made


def _grown(rect, by) -> tuple:
    return rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by


def _meet(one, other) -> bool:
    return one[0] < other[2] and other[0] < one[2] \
        and one[1] < other[3] and other[1] < one[3]


def _inside(points, x, y) -> bool:
    """右回りの、へこみの無い形 points の中に (x, y) があるか。"""
    return all((bx - ax) * (y - ay) >= (by - ay) * (x - ax)
               for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]))


class _Round:
    """エリア 1 つの泡を、決めていく途中。"""

    def __init__(self, box, points, clear, unit):
        self.box, self.unit, self.clear = box, unit, clear
        self._circle = enclosing_circle(points)
        wide, tall = box[2] - box[0], box[3] - box[1]
        self.is_circle = math.pi * self._circle[2] ** 2 <= _WIDE * wide * tall
        self.swells = [swelling(wide, tall)] * 4
        #: 辺ごとの、アイコンの矩形から外へ空ける幅。
        self.out = [clear] * 4
        self.held = set()
        self.lost = False
        self._make()

    def _make(self) -> None:
        if self.is_circle:
            x, y, radius = self._circle
            self.middle, self.arcs = (x, y), [
                (Arc(0.0, 0.0, radius + self.clear, 0.0, math.tau), None)]
        else:
            x0, y0, x1, y1 = self.box
            # 中へ寄せた辺の角では、名前の端が丸みの外へ出ないように小さくする。
            tight = min(0.0, *self.out)
            bend = min(_BEND * self.unit + _SHARPER * tight,
                       0.4 * (x1 - x0), 0.4 * (y1 - y0))
            out = [value - bend for value in self.out]
            rect = (x0 - out[_LEFT], y0 - out[_TOP],
                    x1 + out[_RIGHT], y1 + out[_BOTTOM])
            self.middle = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
            # これより膨らむと、となりの辺とのつなぎ目がへこむ。
            most = swelling(rect[2] - rect[0], rect[3] - rect[1])
            self.arcs = arcs_around(
                rect, [min(most, swell) for swell in self.swells], bend)
        self.points = self.line()
        self.bounds = bounds_of([(x, y, x, y) for x, y in self.points])

    def line(self, more=0.0) -> list:
        """縁の点。more だけ外へ広げる。"""
        x, y = self.middle
        made = []
        for arc, _side in self.arcs:
            count = max(2, math.ceil(arc.turn / _EVERY))
            if arc.size * arc.turn > 24 * count * self.unit:
                count = math.ceil(arc.size * arc.turn / (24 * self.unit))
            for step in range(count):
                angle = arc.first + arc.turn * step / count
                made.append((x + arc.x + (arc.size + more) * math.cos(angle),
                             y + arc.y + (arc.size + more) * math.sin(angle)))
        return made

    def hits_box(self, box, margin) -> bool:
        box = _grown(box, margin)
        if not _meet(self.bounds, box):
            return False
        x0, y0, x1, y1 = box
        return any(x0 < x < x1 and y0 < y < y1 for x, y in self.points) or any(
            _inside(self.points, x, y)
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))

    def hits(self, other, margin) -> bool:
        if not _meet(_grown(self.bounds, margin), other.bounds):
            return False
        return any(_inside(other.points, x, y) for x, y in self.line(margin)) \
            or any(_inside(self.points, x, y) for x, y in other.line(margin))

    def facing(self, box) -> list:
        """box に向いた辺を、間の広い順に。box が並びの中に入り込んでいれば空。"""
        x0, y0, x1, y1 = self.box
        apart = (y0 - box[3], box[0] - x1, box[1] - y1, x0 - box[2])
        return sorted((side for side, far in enumerate(apart)
                       if far > -2 * _TIGHT * self.unit),
                      key=lambda side: -apart[side])

    def _movable(self, side) -> bool:
        return self.swells[side] > self.unit \
            or self.out[side] > -_TIGHT * self.unit

    def yielding(self, boxes) -> set:
        """boxes をよけるために引く辺。

        斜めの隣には 2 つの辺が向くが、間の広い方だけを引けば離れられる。
        両方を引くと、何にも触れていない辺まで平らになる。
        """
        return {next((side for side in sides if self._movable(side)), sides[0])
                for sides in map(self.facing, boxes) if sides}

    def shrink(self, sides) -> bool:
        """辺 sides の膨らみを少し減らす。減らせたか。"""
        if self.is_circle:
            self.is_circle = False
            self._make()
            return True
        moved = False
        for side in sides:
            if self.swells[side] > self.unit:
                self.swells[side] *= _LESS
                moved = True
            elif self.out[side] > -_TIGHT * self.unit:
                self.swells[side] = 0.0
                self.out[side] -= _STEP * self.unit
                moved = True
        self.held.update(sides)
        if moved:
            self._make()
        return moved

    def bubble(self) -> Bubble:
        x, y = self.middle
        if self.is_circle:
            return Bubble(x, y, self.arcs[0][0].size, clear=self.clear)
        area = abs(sum(ax * by - ay * bx for (ax, ay), (bx, by) in zip(
            self.points, self.points[1:] + self.points[:1]))) / 2
        left, top, right, bottom = self.bounds
        radius = min(math.sqrt(area / math.pi), 0.6 * min(right - left, bottom - top))
        return Bubble(x, y, radius, clear=self.clear, arcs=tuple(
            arc for arc, _side in self.arcs), held=tuple(
            side in self.held for _arc, side in self.arcs))

    def across(self, top, bottom) -> tuple:
        """高さが top から bottom までの帯のうち、泡の中に入る (左, 右)。"""
        left, right = -math.inf, math.inf
        for y in (top, bottom):
            cuts = [ax + (bx - ax) * (y - ay) / (by - ay)
                    for (ax, ay), (bx, by) in zip(
                        self.points, self.points[1:] + self.points[:1])
                    if (ay <= y) != (by <= y)]
            if not cuts:
                return 0.0, -1.0
            left, right = max(left, min(cuts)), min(right, max(cuts))
        return left + self.clear, right - self.clear


def wrap_areas(areas, loose, clear, unit) -> list:
    """エリアごとに、泡 1 つの形を決める。包めないエリアは None。

    :param areas: エリアごとの (アイコンの矩形の並び, 名前の範囲か None,
        中に入れておく点, ほかの物に掛かってもよいか)。
    :param loose: どのエリアにも入らないアイコンの矩形。
    :param clear: 中の物と縁の間に空けたい幅。
    :returns: areas と同じ順の _Round のリスト。
    """
    blank = _BLANK * unit

    def trimmed(box):
        return box[0] + blank, box[1], box[2] - blank, box[3]

    made = [_Round(bounds_of([*boxes, *([name] if name else ())]), points, clear, unit)
            for boxes, name, points, _free in areas]
    icons = [(owner, trimmed(box)) for owner, (boxes, *_rest) in enumerate(areas)
             for box in boxes] + [(-1, trimmed(box)) for box in loose]
    bound = [index for index, (*_rest, free) in enumerate(areas) if not free]
    for index in bound:
        # ほかのアイコンが割り込んだ並びは、どう縮めても包めない。先に外して、
        # 隣のエリアを巻き込まないようにする。
        made[index].lost = any(
            owner != index and (owner < 0 or not areas[owner][-1])
            and not made[index].facing(box) for owner, box in icons)

    def larger(indexes):
        """枠の形にする方。入っているアイコンの多い方。"""
        return max(indexes, key=lambda index: (len(areas[index][0]), index))

    for _ in range(_ROUNDS):
        pushed = {}
        shown = [index for index in bound if not made[index].lost]
        for index in shown:
            one = made[index]
            for owner, box in icons:
                if owner != index and (owner < 0 or not areas[owner][-1]) \
                        and one.hits_box(box, unit * (
                            _FRAMED if owner >= 0 and made[owner].lost else LOOSE)):
                    pushed.setdefault(index, []).append(box)
            for other in shown:
                if other == index or made[other].lost or one.lost \
                        or not one.hits(made[other], APART * unit):
                    continue
                if not one.facing(made[other].box):
                    # 並びどうしが入り組んでいて、間に膜を通せない。
                    made[larger((index, other))].lost = True
                else:
                    pushed.setdefault(index, []).append(made[other].box)
                    pushed.setdefault(other, []).append(one.box)
        if not pushed and not any(made[index].lost for index in shown):
            break
        moved = False
        for index, boxes in pushed.items():
            one = made[index]
            if one.lost:
                moved = True
            elif one.is_circle or all(map(one.facing, boxes)):
                moved |= one.shrink(one.yielding(boxes))
            else:
                moved = one.lost = True
        if pushed and not moved:
            # どちらも引けないときは、大きい方を枠の形にする。
            made[larger(pushed)].lost = True
    else:
        for index in pushed:
            made[index].lost = True
    return [None if one.lost else one for one in made]
