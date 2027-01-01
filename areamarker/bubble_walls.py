"""並べた丸い泡が当たる所を、平らな膜で仕切る。

くっついた泡は、1 枚の膜を分け合う。膜は平らになり、2 つの円の交わる所を通って、
そこで外の膜と角を作って出会う。中の物を切らないように、膜は中の物どうしの間を
通す。ほかのエリアの泡や、囲まないアイコンとは膜を分け合わず、間を空ける。その
手前の膜は、向かい合う所だけが平らになり、大きな丸みで円へ戻る。

座標の計算だけを置く。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import NamedTuple

# 拡大率 100% のときの幅（画素）。
APART = 4               # 別のエリアの泡との間
LOOSE = 3               # 囲まないアイコンとの間


class Wall(NamedTuple):
    """隣の物と向かい合う、平らな膜。

    外向きの (nx, ny) と、泡の中心からの距離 far で決まる線の上にある。平らな
    のは low から high までで、中心から線へ下ろした足を 0 とし、(-ny, nx) の
    向きに測る。その先は丸みを付けて円へ戻す。shared は、同じエリアの泡と
    分け合う膜か。分け合う膜は、両側の泡で同じ場所にあり、次の値を持つ。
    slack は、中の物に掛からずに膜が動ける幅。beat は、揺れの始まり（0 から 1）
    で、両側で同じ。span は、膜の向きに測った 2 つの泡の中心の間。first と last
    は、隣の泡が届いている範囲で、low と high と同じ測り方をする。
    """

    nx: float
    ny: float
    far: float
    shared: bool = False
    low: float = -math.inf
    high: float = math.inf
    slack: float = 0.0
    beat: float = 0.0
    span: float = 0.0
    first: float = -math.inf
    last: float = math.inf

    def growing(self, size) -> "Wall":
        """両側の泡の半径が、どちらも size 倍（1 まで）のときの膜。"""
        if not self.shared:
            return self
        half = self.span / 2
        return self._replace(far=half + size ** 2 * (self.far - half))

    def moved(self, dx, dy) -> "Wall":
        """泡の中心が (dx, dy) だけ動いたときの、同じ場所の膜。"""
        along = self.nx * dy - self.ny * dx
        return self._replace(far=self.far - self.nx * dx - self.ny * dy,
                             low=self.low - along, high=self.high - along,
                             first=self.first - along, last=self.last - along)


class Arc(NamedTuple):
    """縁のうちの円弧。中心と半径、外向きの角度の始まりと、回る角度。

    before と after は、始まりと終わりから、いちばん近い平らな膜までの道のり。
    """

    x: float
    y: float
    size: float
    first: float
    turn: float
    before: float = math.inf
    after: float = math.inf


@dataclass(frozen=True)
class Bubble:
    """泡 1 つ。中心 (x, y)、半径 radius の円を、膜 walls で切った形。

    clear は、中の物と円の間に空けてある幅。arcs があれば、円の代わりに、
    なめらかに続く円弧の並びを縁にする。座標は中心から測り、右回りに並べる。
    held は、隣に押されていて動かない円弧か。そのとき radius は、揺れの速さと
    光の大きさを決める目安になる。
    """

    x: float
    y: float
    radius: float
    walls: tuple = ()
    clear: float = 4.0
    arcs: tuple = ()
    held: tuple = ()

    def moved(self, dx, dy) -> "Bubble":
        return replace(self, x=self.x + dx, y=self.y + dy)

    def across(self, top, bottom, inset=0.0) -> tuple:
        """高さが top から bottom までの帯のうち、泡の中に入る (左, 右)。

        inset は、円から離す幅。入る所が無ければ、左が右より大きくなる。
        """
        left, right = -math.inf, math.inf
        for y in (top - self.y, bottom - self.y):
            half = math.sqrt(max(0.0, (self.radius - inset) ** 2 - y * y))
            left, right = max(left, -half), min(right, half)
            for wall in self.walls:
                room = wall.far - wall.ny * y
                if wall.nx > 1e-6:
                    right = min(right, room / wall.nx)
                elif wall.nx < -1e-6:
                    left = max(left, room / wall.nx)
                elif room < 0:
                    left, right = 0.0, -1.0
        return self.x + left, self.x + right


@dataclass(frozen=True)
class Draft:
    """仕切る前の泡。

    points は中に入れておく物の角、owner は泡が包むエリアの番号。
    """

    points: tuple
    x: float
    y: float
    radius: float
    owner: int = 0


# ---------------------------------------------------------------------------
# 円と直線
# ---------------------------------------------------------------------------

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


def vertices(radius, walls) -> list:
    """円を膜 walls でまっすぐ切った形の、角の点を角度の順に返す。

    座標は円の中心から測る。
    """
    def inside(x, y, *skip):
        return math.hypot(x, y) <= radius + 1e-6 and all(
            wall.nx * x + wall.ny * y <= wall.far + 1e-6
            for index, wall in enumerate(walls) if index not in skip)

    found = []
    for index, (nx, ny, far, *_rest) in enumerate(walls):
        if far >= radius - 1e-3:        # かすっているだけ
            continue
        half = math.sqrt(radius ** 2 - far ** 2)
        for side in (-half, half):
            x, y = nx * far - ny * side, ny * far + nx * side
            if inside(x, y, index):
                found.append((x, y))
        for before in range(index):
            mx, my, near, *_rest = walls[before]
            turn = nx * my - ny * mx
            if abs(turn) < 1e-9:
                continue
            x, y = (far * my - near * ny) / turn, (near * nx - far * mx) / turn
            if inside(x, y, index, before):
                found.append((x, y))
    found.sort(key=lambda point: math.atan2(point[1], point[0]))
    apart = []
    for point in found:
        if not apart or math.dist(point, apart[-1]) > 1e-6:
            apart.append(point)
    if len(apart) > 1 and math.dist(apart[0], apart[-1]) <= 1e-6:
        apart.pop()
    return apart


def bend(radius, far, end) -> float:
    """平らな膜の端 end から円へ戻る、丸みの半径。

    膜にも円にもなめらかに続く円弧は 1 つに決まる。end が円の縁なら 0。
    """
    return max(0.0, (radius + far) / 2 * (
        1 - end ** 2 / max(1e-9, radius ** 2 - far ** 2)))


def parting(mine, other, toward, margin) -> tuple:
    """2 つの点の集まりの間を通る直線の (nx, ny, 手前の端, 向こうの端)。

    端は、直線に垂直な (nx, ny) の向きに測った位置。toward（角度）に近い向き
    から順に、間が margin の 2 倍あく物を探す。無ければ、いちばん広くあく物。
    """
    best = None
    for step in range(13):
        for angle in {toward + step * math.pi / 24, toward - step * math.pi / 24}:
            nx, ny = math.cos(angle), math.sin(angle)
            near = max(x * nx + y * ny for x, y in mine)
            far = min(x * nx + y * ny for x, y in other)
            if best is None or far - near > best[3] - best[2] + 1e-6:
                best = nx, ny, near, far
            if far - near >= 2 * margin:
                return nx, ny, near, far
    return best


def nearest(points, x, y) -> tuple:
    """へこみの無い形 points の中で、(x, y) にいちばん近い点。"""
    best, within = None, True
    for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
        dx, dy = bx - ax, by - ay
        across = (x - ax) * dx + (y - ay) * dy
        within = within and dx * (y - ay) - dy * (x - ax) >= 0
        part = min(1.0, max(0.0, across / (dx * dx + dy * dy)))
        spot = ax + dx * part, ay + dy * part
        if best is None or math.dist(spot, (x, y)) < math.dist(best, (x, y)):
            best = spot
    return (x, y) if within else best


# ---------------------------------------------------------------------------
# 膜
# ---------------------------------------------------------------------------

def _aside(same, unit) -> float:
    """泡と泡の間の膜を、片側によける幅。同じエリアなら、1 枚を分け合う。"""
    return 0.0 if same else APART / 2 * unit


def _pressed(drafts, loose, unit, alone) -> list:
    """泡ごとの (膜, 向こうにある泡の番号かアイコンの形) の並び。"""
    walls = [[] for _ in drafts]

    def add(index, nx, ny, at, same, other, *joined):
        draft = drafts[index]
        far = at - draft.x * nx - draft.y * ny
        if far < draft.radius:
            # 物どうしが重なっていて分けられない所でも、泡は無くさない。
            walls[index].append((
                Wall(nx, ny, max(far, 0.15 * draft.radius), same,
                     -math.inf, math.inf, *joined), other))

    for i, one in enumerate(drafts):
        for j in range(i + 1, len(drafts)):
            other = drafts[j]
            far = math.hypot(other.x - one.x, other.y - one.y)
            same = one.owner == other.owner
            if far >= one.radius + other.radius or far < 1e-6 \
                    or not same and (one.owner in alone or other.owner in alone):
                continue
            nx, ny, near, end = parting(one.points, other.points, math.atan2(
                other.y - one.y, other.x - one.x), 0.0)
            # 2 つの円の交わる所を通す。中に入れておく物は切らない。
            along = (far + (one.radius ** 2 - other.radius ** 2) / far) / 2
            at = (one.x + (other.x - one.x) * along / far) * nx \
                + (one.y + (other.y - one.y) * along / far) * ny
            at = min(max(at, near), end) if near <= end else (near + end) / 2
            aside = _aside(same, unit)
            joined = (max(0.0, min(at - near, end - at)), 43758.5453 * math.sin(
                0.129898 * (one.x + other.x) + 0.78233 * (one.y + other.y)) % 1,
                (other.x - one.x) * nx + (other.y - one.y) * ny) if same else ()
            add(i, nx, ny, at - aside, same, j, *joined)
            add(j, -nx, -ny, -at - aside, same, i, *joined)
        for points in () if one.owner in alone else loose:
            spot = nearest(points, one.x, one.y)
            if math.dist(spot, (one.x, one.y)) < one.radius:
                nx, ny, _near, end = parting(one.points, points, math.atan2(
                    spot[1] - one.y, spot[0] - one.x), LOOSE * unit / 2)
                add(i, nx, ny, end - LOOSE * unit, False, points)
    return walls


def _gather(drafts, walls) -> None:
    """3 つの泡が集まる所で、3 枚の膜を 1 つの点に集める。

    中の物をよけて動かした膜は、ほかの 2 枚と 1 点で交わらず、間に穴が空く。
    いちばん離れた 2 つの泡の間の膜を、ほかの 2 枚の交わる点へ寄せる。
    """
    def place(index, other):
        return next((at for at, (wall, there) in enumerate(walls[index])
                     if there == other and wall.shared), None)

    def line(index, other):
        at = place(index, other)
        if at is None:
            return None
        wall, draft = walls[index][at][0], drafts[index]
        return wall.nx, wall.ny, wall.far + draft.x * wall.nx + draft.y * wall.ny

    pairs = sorted(((math.hypot(drafts[j].x - one.x, drafts[j].y - one.y), i, j)
                    for i, one in enumerate(drafts) for j in range(i + 1, len(drafts))
                    if place(i, j) is not None), reverse=True)
    for _far, i, j in pairs:
        for k in range(len(drafts)):
            first, second = (line(i, k), line(j, k)) if k not in (i, j) \
                else (None, None)
            if not first or not second:
                continue
            (ax, ay, a), (bx, by, b) = first, second
            turn = ax * by - ay * bx
            if abs(turn) < 0.1:
                continue
            x, y = (a * by - b * ay) / turn, (b * ax - a * bx) / turn
            if any(math.hypot(x - drafts[n].x, y - drafts[n].y) >= drafts[n].radius
                   for n in (i, j, k)):
                continue
            nx, ny, at = line(i, j)
            toward = math.atan2(ny, nx)
            for step in range(37):
                turned = toward + (step + 1) // 2 * (-1) ** step * math.pi / 72
                nx, ny = math.cos(turned), math.sin(turned)
                near = max(px * nx + py * ny for px, py in drafts[i].points)
                end = min(px * nx + py * ny for px, py in drafts[j].points)
                at = x * nx + y * ny
                if near <= at <= end:
                    break
            else:
                continue
            for index, other, way in ((i, j, 1), (j, i, -1)):
                draft, to = drafts[index], drafts[other]
                number = place(index, other)
                walls[index][number] = walls[index][number][0]._replace(
                    nx=way * nx, ny=way * ny,
                    far=way * (at - draft.x * nx - draft.y * ny),
                    slack=min(at - near, end - at),
                    span=way * ((to.x - draft.x) * nx + (to.y - draft.y) * ny),
                ), other
            break


def _reach(radius, walls, nx, ny) -> float:
    """円を膜 walls で切った形が、中心から (nx, ny) の向きへ届く長さ。"""
    if all(radius * (nx * wall.nx + ny * wall.ny) <= wall.far for wall in walls):
        return radius
    return max((x * nx + y * ny for x, y in vertices(radius, walls)),
               default=radius)


def _relax(drafts, walls, unit) -> None:
    """向こうの泡に触れていない膜を、触れる所まで押し広げる。

    2 つの円が重なる所でも、向こうの泡がほかの物に切られていれば、そこには
    何も無い。残しておくと、何にも触れていないのに平らな所ができる。
    """
    for draft, around in zip(drafts, walls):
        for index, (wall, other) in enumerate(around):
            if not isinstance(other, int):
                continue
            there, (nx, ny, far, *_rest) = drafts[other], wall
            free = (there.x - draft.x) * nx + (there.y - draft.y) * ny \
                - _reach(there.radius, [one for one, _other in walls[other]],
                         -nx, -ny) - 2 * _aside(wall.shared, unit)
            if free > far + 0.5:
                around[index] = wall._replace(far=free), other


def _along(draft, wall, x, y) -> tuple:
    """点を膜の向きで測った (中心から膜へ向かう長さ, 膜に沿った位置)。"""
    x, y = x - draft.x, y - draft.y
    return x * wall.nx + y * wall.ny, y * wall.nx - x * wall.ny


def _touched(draft, wall, other) -> Wall:
    """膜の平らな所を、向こうの物 other に触れている範囲にする。"""
    if isinstance(other, Draft):
        out, middle = _along(draft, wall, other.x, other.y)
        half = math.sqrt(max(0.0, other.radius ** 2 - (out - wall.far) ** 2))
        low, high = middle - half, middle + half
    else:
        ends = [_along(draft, wall, x, y)[1] for x, y in other]
        low, high = min(ends), max(ends)
    most = math.sqrt(max(0.0, draft.radius ** 2 - wall.far ** 2))
    return wall._replace(low=min(max(low, -most), 0.0),
                         high=max(min(high, most), 0.0), first=low, last=high)


def _fitted(draft, wall) -> Wall:
    """丸みが中の物に掛からなくなる所まで、膜の平らな所を伸ばす。"""
    far, most = wall.far, draft.radius ** 2 - wall.far ** 2
    inner = [_along(draft, wall, x, y) for x, y in draft.points]

    def flat(end, side):
        for out, along in inner:
            along *= side
            size = bend(draft.radius, far, end)
            x, y = out - far + size, along - end
            if math.hypot(x, y) <= size or not \
                    0 < math.atan2(y, x) < math.atan2(end, far - size):
                continue
            # この点が、ちょうど丸みの上に来る端。
            deep = (far - out) * (draft.radius + far)
            part = 1 + deep / most
            root = along ** 2 - part * (along ** 2 + (far - out) ** 2 - deep)
            end = max(end, min(math.sqrt(most), (
                along - math.sqrt(root)) / part if root > 0 else math.inf))
        return end

    return wall._replace(low=-flat(abs(wall.low), -1), high=flat(wall.high, 1))


def press(drafts, loose, unit, clear, alone=()) -> list:
    """並べた泡を互いに押し合わせて、Bubble のリストにする。

    :param loose: どの泡にも入れず、膜を掛けない物の形（角の点の並び）。
    :param unit: モニターの拡大率。
    :param clear: 中の物と円の間に空けてある幅。
    :param alone: ほかの物に掛かっても切らないエリアの番号。
    """
    walls = _pressed(drafts, loose, unit, alone)
    _gather(drafts, walls)
    _relax(drafts, walls, unit)
    return [Bubble(draft.x, draft.y, draft.radius, tuple(
        _fitted(draft, _touched(draft, wall, drafts[other] if isinstance(
            other, int) else other))
        for wall, other in around if wall.far < draft.radius), clear)
        for draft, around in zip(drafts, walls)]
