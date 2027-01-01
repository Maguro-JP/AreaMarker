"""丸い泡 1 つの縁の形と、その動き。

泡の膜は、押されてもすぐに丸へ戻ろうとする。だから、円のまわりで、縦や横に少し
つぶれては戻る動き（山が 2 つと 3 つの波）だけをさせる。大きい泡ほどゆっくり
揺れる。ほかの泡とくっついた平らな膜は、両側から同じ力で押されているので
動かさない。現れる泡は、小さな丸から膨らむ。

- BubbleShape … 揺れる前の縁。円のままの所、平らな膜、その間の丸い角をたどる
- Foam … エリア 1 つを包む泡の集まり（effect_sim.AreaShape の代わりになる）

描画も Windows の呼び出しも持たない。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import NamedTuple

from .bubble_walls import bend, vertices
from .frames import spaced

# ここからの長さは、縦 1080 画素の画面での画素。
_CORNER = 15.0          # 円と平らな膜の間の、角の丸み
_USUAL_RADIUS = 62.0    # アイコン 1 個を包む泡の半径。揺れの速さの物差し
_MOST_SWING = 4.5       # 揺れで縁が動く幅の上限

#: 平らな膜の、縁の線の太さの割合。同じエリアの泡との間 / ほかの物との間。
_SHARED_RIM, _PRESSED_RIM = 0.3, 0.6

#: 半径 _USUAL_RADIUS の泡の、山が 2 つの波の速さ（rad/s）。
_PACE = 2.1
#: 山が 3 つの波の速さ。中と外が同じ空気の泡では、2 つの波の約 1.9 倍になる。
_FASTER = 1.89

#: 膨らみきるまでの秒数と、膨らみ始めの、泡ごとのずれの上限。
_GROWING, _LATE = 0.6, 0.35

_TAU = math.tau

# 光を置く向きと、縁に沿った広さ（ラジアン）。
_UPPER_LEFT, _LOWER_RIGHT = 1.25 * math.pi, 0.25 * math.pi
_SHINE, _GLOW = 0.98, 0.80
#: 光を置いてよい縁の、丸みの下限（泡の半径を 1 とする）。
_GENTLE = 0.35


def _turn(first, last) -> float:
    """角度 first から last までの、近い方の回り方での差。"""
    return (last - first + math.pi) % _TAU - math.pi


def _side(radius, walls, start, end):
    """角の点 start から end までの縁になっている膜。円のままなら None。"""
    first, last = (math.atan2(y, x) for x, y in (start, end))
    middle = first + (last - first) % _TAU / 2
    ux, uy = math.cos(middle), math.sin(middle)
    found, reach = None, radius - 1e-9
    for wall in walls:
        part = wall.nx * ux + wall.ny * uy
        if part > 1e-9 and wall.far / part < reach:
            found, reach = wall, wall.far / part
    return found


class _Joint(NamedTuple):
    """続く 2 つの縁をつなぐ丸み。中心と半径、外向きの角度の始まりと終わり。"""

    x: float
    y: float
    size: float
    first: float
    last: float


def _joint(radius, size, one, other) -> _Joint:
    """縁 one から other（膜か、円のままなら None）へ移る、半径 size の丸み。"""
    if one and other:
        turn = one.nx * other.ny - one.ny * other.nx
        near, far = one.far - size, other.far - size
        x = (near * other.ny - far * one.ny) / turn
        y = (far * one.nx - near * other.nx) / turn
    else:
        wall = one or other
        out = wall.far - size
        along = math.sqrt(max(0.0, (radius - size) ** 2 - out ** 2)) \
            * (1 if one else -1)
        x = wall.nx * out - wall.ny * along
        y = wall.ny * out + wall.nx * along
    return _Joint(x, y, size, *(
        math.atan2(wall.ny, wall.nx) if wall else math.atan2(y, x)
        for wall in (one, other)))


def _room(wall, before, after, start, end) -> float:
    """角の点 start から end までの縁のうち、2 つの丸みの間に残る長さ。

    膜では長さ、円では角度で返す。丸みどうしが重なるときは負になる。
    """
    if wall:
        return (after.y - before.y) * wall.nx - (after.x - before.x) * wall.ny
    first, last = (math.atan2(y, x) for x, y in (start, end))
    return (last - first) % _TAU \
        - _turn(first, before.last) - _turn(after.first, last)


class _Arc(NamedTuple):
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


def _rim(wall) -> float:
    return 1.0 if wall is None else _SHARED_RIM if wall.shared else _PRESSED_RIM


def _along(arc, fine, rim=1.0, after=1.0) -> list:
    """円弧の上に並ぶ (x, y, 外向きの角度, 線の太さの割合)。終わりは含めない。"""
    x, y, size, first, turn, *_rest = arc
    length = size * turn
    return [(x + size * math.cos(first + along / size),
             y + size * math.sin(first + along / size), first + along / size,
             rim + (after - rim) * along / length if length else rim)
            for along in (0.0, *spaced(length, fine, 0.4 * size))]


class BubbleShape:
    """泡 1 つの、揺れる前の縁。並べ直すまで使い回す。

    samples の 1 点は (x, y, 外向きの nx, ny, 線の太さの割合, 山が 2 つの波の
    cos と sin, 山が 3 つの波の cos と sin)。波の値には、その点の動きやすさを
    掛けてある。
    """

    def __init__(self, bubble, bounds, scale=1.0, title=(), phases=None):
        self.x, self.y, self.radius = bubble.x, bubble.y, bubble.radius
        self.scale = scale
        self._bubble, self._bounds, self._title = bubble, bounds, title
        # 揺れの始まりは場所で決める。同じ場所の泡は、作り直しても続きから揺れる。
        spread = 12.9898 * (self.x - bounds[0]) + 78.233 * (self.y - bounds[1])
        self._phases = phases or tuple(_TAU * (43758.5453 * math.sin(
            spread + 37.719 * index) % 1) for index in range(4))
        #: 揺れで縁が動く幅。中の物に掛からない所までにする。
        self.swing = min(0.045 * self.radius, _MOST_SWING * scale,
                         0.8 * bubble.clear)
        self.pace = _PACE * min(1.25, max(
            0.2, (_USUAL_RADIUS * scale / self.radius) ** 1.5))
        nearest = min((wall.far for wall in bubble.walls), default=math.inf)
        #: いちばん小さい角の丸み。縁をこれより深く寄せると、角がとがる。
        self.corner = min(_CORNER * scale, 0.3 * self.radius, 0.6 * nearest)
        self.samples, self._arcs = self._trace(bubble.walls)
        #: 縁に、揺れる所があるか。周りを全て平らな膜で囲まれた泡は揺れない。
        self.moves = any(sample[5] or sample[6] for sample in self.samples)
        #: 光を置く点。左上の三日月、右下の淡い照り返し、筋の先の小さな点。
        #: 置ける所が無ければ空。
        angle, self.shine = self._light(_UPPER_LEFT, _SHINE)
        self.spot = self._lit([angle + 0.5 * _SHINE + 0.24]) if self.shine else ()
        self.glow = self._light(_LOWER_RIGHT, _GLOW)[1]
        self._born, self._start = -math.inf, (self.x, self.y, self.radius)

    def grow(self, time, before) -> None:
        """time から、今の大きさまで膨らませる。

        before は、それまでの泡。中心がその中にある泡は、そこから形を変えて
        いく。無ければ、何も無い所から膨らむ。
        """
        inside = [shape for shape in (old.now(time) for old in before)
                  if shape is not None and math.dist(
                      (shape.x, shape.y), (self.x, self.y)) < shape.radius]
        if inside:
            nearest = min(inside, key=lambda shape: math.dist(
                (shape.x, shape.y, shape.radius), (self.x, self.y, self.radius)))
            self._start = nearest.x, nearest.y, nearest.radius
            self._born = time
        else:
            self._start = self.x, self.y, 0.0
            self._born = time + _LATE * self._phases[0] / _TAU

    def size_at(self, time) -> tuple:
        """膨らむ途中の (中心の x, y, 半径)。"""
        ends = self.x, self.y, self.radius
        left = 1 - (time - self._born) / _GROWING
        if left <= 0:
            return ends
        left = min(1.0, left) ** 3
        return tuple(end + (start - end) * left
                     for start, end in zip(self._start, ends))

    def now(self, time):
        """今の大きさの泡。膨らみきっていれば自分自身、まだ見えなければ None。

        途中の泡は、隣との境に届くまで丸く、届いた所から平らになる。
        """
        x, y, radius = self.size_at(time)
        if (x, y, radius) == (self.x, self.y, self.radius):
            return self
        if radius < 2 * self.scale:
            return None
        return BubbleShape(replace(
            self._bubble, x=x, y=y, radius=radius, walls=tuple(
                wall.moved(x - self.x, y - self.y) for wall in self._bubble.walls)),
            self._bounds, self.scale, self._title, self._phases)

    def _trace(self, walls) -> tuple:
        """縁を右回りにたどった点と、その中の円弧。"""
        radius, fine = self.radius, 0.45 * self.corner
        corners = vertices(radius, walls)
        if not corners:
            count = 16 if radius < 200 * self.scale else 24
            circle = _Arc(0.0, 0.0, radius, 0.0, _TAU)
            return tuple(self._sample(circle, _TAU * step / count)
                         for step in range(count)), (circle,)
        # sides[k] は corners[k - 1] から corners[k] まで、joints[k] はその次。
        sides = [_side(radius, walls, start, end) for start, end in zip(
            corners[-1:] + corners[:-1], corners)]
        joints, rooms = self._joints(corners, sides)
        path, arcs = [], []

        def bow(arc, *rims):
            start = len(path)
            path.extend(_along(arc, fine, *rims))
            arcs.append((arc, start, len(path)))

        for index, (wall, room) in enumerate(zip(sides, rooms)):
            before, after = joints[index - 1], joints[index]
            if wall is None:
                bow(_Arc(0.0, 0.0, radius, before.last, room))
            else:
                at = before.y * wall.nx - before.x * wall.ny
                path += [(wall.nx * wall.far - wall.ny * (at + along),
                          wall.ny * wall.far + wall.nx * (at + along),
                          before.last, _rim(wall))
                         for along in (0.0, *spaced(room, fine, 0.5 * radius))]
            turn = (after.last - after.first) % _TAU
            bow(_Arc(after.x, after.y, after.size, after.first,
                     # 端数で、ほんの少し戻ることがある。
                     turn if turn < 1.5 * math.pi else 0.0),
                _rim(wall), _rim(sides[(index + 1) % len(sides)]))
        # 平らな膜からの道のり。平らな所は動かさず、離れるほど動きやすくする。
        far = [0.0 if rim < 1 else math.inf for *_rest, rim in path]
        for order in (range(len(path)), range(len(path) - 1, -1, -1)) * 2:
            last = order[-1]
            for index in order:
                far[index] = min(far[index], far[last] + math.dist(
                    path[index][:2], path[last][:2]))
                last = index
        return tuple(self._moving(*point, along) for point, along in zip(
            path, far)), tuple(
            arc._replace(before=far[start], after=far[end % len(path)])
            for arc, start, end in arcs)

    def _joints(self, corners, sides) -> tuple:
        """角ごとの丸みと、縁ごとの、丸みの間に残る長さ。

        膜と円の間は、平らな所の端から円へなめらかに戻る大きさにする。丸み
        どうしが重なるときは、重ならなくなるまで小さくする。
        """
        pairs = list(zip(sides, sides[1:] + sides[:1]))
        sizes = [max(
            self.corner,
            bend(self.radius, one.far, max(0.0, one.high)) if one and not other
            else bend(self.radius, other.far, max(0.0, -other.low))
            if other and not one else 0.0) for one, other in pairs]
        for _ in range(16):
            joints = [_joint(self.radius, size, *pair)
                      for size, pair in zip(sizes, pairs)]
            rooms = [_room(side, joints[index - 1], joints[index],
                           corners[index - 1], corners[index])
                     for index, side in enumerate(sides)]
            tight = [index for index, room in enumerate(rooms) if room < -1e-6]
            for index in tight:
                sizes[index - 1] *= 0.75
                sizes[index] *= 0.75
            if not tight:
                break
        self.corner = min(self.corner, *sizes)
        return joints, [max(0.0, room) for room in rooms]

    def _moving(self, x, y, angle, rim, far) -> tuple:
        """縁の点 1 つの、samples での形。far は平らな膜からの道のり。"""
        loose = 1 - (1 - min(1.0, far / (0.6 * self.radius))) ** 2
        around = math.atan2(y, x)
        return (self.x + x, self.y + y, math.cos(angle), math.sin(angle), rim,
                loose * math.cos(2 * around), loose * math.sin(2 * around),
                loose * math.cos(3 * around), loose * math.sin(3 * around))

    def _sample(self, arc, angle) -> tuple:
        """円弧の上の、外向きの角度が angle の点。形は samples と同じ。"""
        along = arc.size * ((angle - arc.first) % _TAU)
        return self._moving(
            arc.x + arc.size * math.cos(angle), arc.y + arc.size * math.sin(angle),
            angle, 1.0, min(arc.before + along,
                            arc.after + arc.size * arc.turn - along))

    def _lit(self, angles) -> tuple:
        """縁の、外向きの角度が angles の点。

        平らな膜、急に曲がる所、画面の外、名前に掛かるときは、空で返す。
        """
        made, last = [], None
        left, top, right, bottom = self._bounds
        title, clear = self._title, 3 * self.scale
        for angle in angles:
            arc = next((arc for arc in self._arcs
                        if arc.size >= _GENTLE * self.radius
                        and (angle - arc.first) % _TAU <= arc.turn), None)
            if arc is None:
                return ()
            point = self._sample(arc, angle)
            # 間に平らな膜があると、点が丸みの分より離れる。
            if made and math.dist(point[:2], made[-1][:2]) \
                    > 1.05 * self.radius * (angle - last):
                return ()
            for depth in (0.04 * self.radius, 0.16 * self.radius):
                x, y = point[0] - point[2] * depth, point[1] - point[3] * depth
                if not (left <= x <= right and top <= y <= bottom) or (
                        title and title[0] - clear < x < title[2] + clear
                        and title[1] - clear < y < title[3] + clear):
                    return ()
            made.append(point)
            last = angle
        return tuple(made)

    def _light(self, wanted, span, count=12) -> tuple:
        """縁に沿って span の広さに並ぶ光の (中央の向き, 点)。

        wanted に近い向きから順に、置ける所を探す。無ければ点は空。
        """
        for step in range(13):
            for middle in (wanted + 0.1 * step, wanted - 0.1 * step):
                points = self._lit([
                    middle + span * (index / (count - 1) - 0.5)
                    for index in range(count)])
                if points:
                    return middle, points
        return wanted, ()

    def waves(self, time) -> tuple:
        """今の波の高さ。(山が 2 つの cos と sin, 山が 3 つの cos と sin)。"""
        if not self.moves:
            return 0.0, 0.0, 0.0, 0.0
        one, two, three, four = self._phases
        pace, high = self.pace, self.swing
        slow, fast = pace * time, _FASTER * pace * time
        # 2 つの向きを違う速さで揺らし、同じ形の繰り返しに見せない。
        return (0.50 * high * math.sin(slow + one),
                0.42 * high * math.sin(0.83 * slow + two),
                0.22 * high * math.sin(fast + three),
                0.18 * high * math.sin(0.79 * fast + four))

    @staticmethod
    def points(samples, waves, inset=0.0, taper=0.0) -> list:
        """揺らした点の並び。

        inset は内側へ寄せる幅（点ごとの列でもよい）。taper は、線の太さの
        割合を掛けて、さらに寄せる幅。
        """
        c2, s2, c3, s3 = waves
        insets = inset if isinstance(inset, (list, tuple)) \
            else [inset] * len(samples)
        made = []
        for (x, y, nx, ny, rim, p2, q2, p3, q3), depth in zip(samples, insets):
            out = c2 * p2 + s2 * q2 + c3 * p3 + s3 * q3 - depth - taper * rim
            made.append((x + nx * out, y + ny * out))
        return made


class Foam:
    """エリア 1 つを包む泡の集まり。

    time を渡すと、その時から膨らませる。before は、それまでの全ての泡。
    """

    def __init__(self, panel, time=None, before=()):
        self.bounds = panel.bounds
        self.shapes = tuple(
            BubbleShape(bubble, panel.bounds, panel.scale, panel.title)
            for bubble in panel.bubbles)
        if time is not None:
            for shape in self.shapes:
                shape.grow(time, before)
        left, top, right, bottom = panel.bounds
        #: 画面の外へはみ出す泡があるか。隣のモニターには描かない。
        self.beyond = any(
            shape.x - shape.radius < left or shape.x + shape.radius > right
            or shape.y - shape.radius < top or shape.y + shape.radius > bottom
            for shape in self.shapes)
