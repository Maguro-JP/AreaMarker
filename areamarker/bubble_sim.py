"""丸い泡 1 つの縁の形と、その動き。

泡の膜は、押されてもすぐに丸へ戻ろうとする。だから、円のまわりで、縦や横に少し
つぶれては戻る動き（山が 2 つと 3 つの波）だけをさせる。大きい泡ほどゆっくり
揺れる。隣の泡と分け合う膜は、両端を止めたまま、両側の泡で同じ向きに膨らんでは
戻る。現れる泡は、小さな丸から膨らむ。

- BubbleShape … 揺れる前の縁。円のままの所、平らな膜、その間の角をたどる
- Foam … エリア 1 つを包む泡の集まり（effect_sim.AreaShape の代わりになる）

描画も Windows の呼び出しも持たない。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import NamedTuple

from .bubble_walls import Arc, bend, vertices
from .frames import spaced

# ここからの長さは、縦 1080 画素の画面での画素。
_SHARP = 2.0            # 分け合う膜の端で、これより小さい丸みは角にする
_CORNER = 15.0          # 円と平らな膜の間の、角の丸み
_USUAL_RADIUS = 62.0    # アイコン 1 個を包む泡の半径。揺れの速さの物差し
_MOST_SWING = 4.5       # 揺れで縁が動く幅の上限

#: 平らな膜の、縁の線の太さの割合。分け合う膜は、両側の泡が半分ずつ描いて、
#: 外の膜と同じ太さの 1 本にする。
_SHARED_RIM, _PRESSED_RIM = 0.5, 0.6
_SPACED = 36.0          # 円弧の縁に並べる点の、間隔の上限
_STILL = 0.5            # 隣に押されて動かない所の目印にする、線の太さの割合
_MET = 4.0              # 隣の泡が届いていない長さが、これより短ければ気にしない
#: 分け合う膜が揺れで動く幅の上限（画素）と、膜の長さに対する割合の上限。
_MOST_BOW, _BOW = 3.0, 0.05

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


def _mitre(joint, rim, after) -> tuple:
    """丸みの無い角の点。(x, y, 外向きの角度, 線の太さの割合, 線の内側へ寄せる向き)。

    寄せる向きは、太さの違う 2 本の線の内側どうしが、ちょうど出会う長さにする。
    """
    turn = _turn(joint.first, joint.last)
    (ax, ay), (bx, by) = ((math.cos(angle), math.sin(angle))
                          for angle in (joint.first, joint.last))
    cross = math.sin(turn)
    inward = ((rim * by - after * ay) / cross, (after * ax - rim * bx) / cross) \
        if abs(cross) > 0.05 else (max(rim, after) * ax, max(rim, after) * ay)
    return joint.x, joint.y, joint.first + turn / 2, min(rim, after), inward


def _room(wall, before, after, start, end) -> float:
    """角の点 start から end までの縁のうち、2 つの丸みの間に残る長さ。

    膜では長さ、円では角度で返す。丸みどうしが重なるときは負になる。
    """
    if wall:
        return (after.y - before.y) * wall.nx - (after.x - before.x) * wall.ny
    first, last = (math.atan2(y, x) for x, y in (start, end))
    return (last - first) % _TAU \
        - _turn(first, before.last) - _turn(after.first, last)


def _rim(wall) -> float:
    return 1.0 if wall is None else _SHARED_RIM if wall.shared else _PRESSED_RIM


def _along(arc, fine, rim=1.0, after=1.0) -> list:
    """円弧の上に並ぶ (x, y, 外向きの角度, 線の太さの割合)。終わりは含めない。"""
    x, y, size, first, turn, *_rest = arc
    length = size * turn
    return [(x + size * math.cos(first + along / size),
             y + size * math.sin(first + along / size), first + along / size,
             rim + (after - rim) * along / length if length else rim)
            # 大きな円では、間隔の変わり目で膨らんで見えるので、少しずつ広げる。
            for along in (0.0, *spaced(length, fine, 0.3 * size, 1.6))]


class BubbleShape:
    """泡 1 つの、揺れる前の縁。並べ直すまで使い回す。

    samples の 1 点は (x, y, 外向きの nx, ny, 線の太さの割合, 山が 2 つの波の
    cos と sin, 山が 3 つの波の cos と sin, 線の内側へ寄せる向きの x, y,
    分け合う膜の番号, その膜の動きやすさ)。波の値にも、その点の動きやすさを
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
        #: 場所で決まる 0 から 1 の値。
        self.beat = self._phases[0] / _TAU
        #: 揺れで縁が動く幅。中の物に掛からない所までにする。
        self.swing = min(0.045 * self.radius, _MOST_SWING * scale,
                         0.8 * bubble.clear)
        self.pace = _PACE * min(1.25, max(
            0.2, (_USUAL_RADIUS * scale / self.radius) ** 1.5))
        nearest = min((wall.far for wall in bubble.walls), default=math.inf)
        #: いちばん小さい角の丸み。縁をこれより深く寄せると、角がとがる。
        self.corner = min(_CORNER * scale, 0.3 * self.radius, 0.6 * nearest)
        #: 分け合う膜ごとの、揺れの (幅, 始まり)。両側の泡で同じ値になる。
        self._bows = []
        #: 分け合う膜ごとの (膜, samples の中の始まりと終わり)。
        self.flats = []
        self.samples, self._arcs = self._follow(bubble.arcs, bubble.held) \
            if bubble.arcs else self._trace(bubble.walls)
        #: 中心から縁までの、横と縦の長さ。
        self.reach = tuple(max(abs(sample[axis] - middle) for sample in self.samples)
                           for axis, middle in enumerate((self.x, self.y))) \
            if bubble.arcs else (self.radius, self.radius)
        #: 縁に、揺れる所があるか。
        self.moves = any(sample[5] or sample[6] for sample in self.samples)
        #: 光を置く点。左上の三日月、右下の淡い照り返し、筋の先の小さな点。
        #: 置ける所が無ければ空。
        angle, self.shine = self._light(_UPPER_LEFT, _SHINE)
        self.spot = self._lit([angle + 0.5 * _SHINE + 0.24]) if self.shine else ()
        self.glow = self._light(_LOWER_RIGHT, _GLOW)[1]
        self._born, self._start = -math.inf, (self.x, self.y, self.radius)

    def grow(self, time, before, late=None) -> None:
        """time から、今の大きさまで膨らませる。

        before は、それまでの泡。中心がその中にある泡は、そこから形を変えて
        いく。無ければ、何も無い所から膨らむ。late は、膨らみ始めのずれ
        （0 から 1）。くっついている泡には、同じ値を渡す。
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
            self._born = time + _LATE * (
                self._phases[0] / _TAU if late is None else late)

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
        grown = radius / self.radius
        # 何も無い所から膨らむ間は、隣も同じ割合で膨らんでいる。
        size = 1.0 if self._start[2] else grown
        return BubbleShape(replace(
            self._bubble, x=x, y=y, radius=radius, walls=tuple(
                wall.growing(size).moved(x - self.x, y - self.y)
                for wall in self._bubble.walls), arcs=tuple(
                arc._replace(x=arc.x * grown, y=arc.y * grown, size=arc.size * grown)
                for arc in self._bubble.arcs)),
            self._bounds, self.scale, self._title, self._phases)

    def _trace(self, walls) -> tuple:
        """縁を右回りにたどった点と、その中の円弧。"""
        radius, fine = self.radius, 0.45 * self.corner
        corners = vertices(radius, walls)
        if not corners:
            count = 16 if radius < 200 * self.scale else 24
            circle = Arc(0.0, 0.0, radius, 0.0, _TAU)
            return tuple(self._sample(circle, _TAU * step / count)
                         for step in range(count)), (circle,)
        # sides[k] は corners[k - 1] から corners[k] まで、joints[k] はその次。
        sides = [_side(radius, walls, start, end) for start, end in zip(
            corners[-1:] + corners[:-1], corners)]
        joints, rooms = self._joints(corners, sides)
        path, arcs = [], []
        # 隣の泡が届いていない所では、膜は平らにならず、外へ膨らむ。
        loose = [self._loosened(wall, corners[index - 1], corners[index],
                                joints[index - 1], joints[index])
                 for index, wall in enumerate(sides)]

        def bow(arc, *rims, cornered=False):
            # 角の点は、もう置いてある。
            start = len(path) - cornered
            path.extend(_along(arc, fine, *rims)[cornered:])
            arcs.append((arc, start, len(path)))

        for index, (wall, room) in enumerate(zip(sides, rooms)):
            before, after = joints[index - 1], joints[index]
            lead, tail = loose[index]
            if wall is None:
                bow(Arc(0.0, 0.0, radius, before.last, room),
                    cornered=not before.size)
            else:
                at = before.y * wall.nx - before.x * wall.ny
                end = at + room
                if lead:
                    bow(lead, cornered=True)
                    at = wall.first
                    path.append(_mitre(_Joint(
                        wall.nx * wall.far - wall.ny * at,
                        wall.ny * wall.far + wall.nx * at, 0.0,
                        lead.first + lead.turn, before.last), 1.0, _rim(wall)))
                room = (wall.last if tail else end) - at
                if wall.shared:
                    self.flats.append((wall, len(path)))
                path += [(wall.nx * wall.far - wall.ny * (at + along),
                          wall.ny * wall.far + wall.nx * (at + along),
                          before.last, _rim(wall))
                         for along in ((0.0,) if before.size else ()) + tuple(
                             spaced(room, fine, min(0.5 * radius, max(
                                 fine, room / 6))))]
                if wall.shared:
                    self.flats[-1] += len(path),
                if tail:
                    path.append(_mitre(_Joint(
                        wall.nx * wall.far - wall.ny * wall.last,
                        wall.ny * wall.far + wall.nx * wall.last, 0.0,
                        before.last, tail.first), _rim(wall), 1.0))
                    bow(tail, cornered=True)
            following = sides[(index + 1) % len(sides)]
            if not after.size:
                ahead = loose[(index + 1) % len(sides)][0]
                path.append(_mitre(after._replace(
                    first=tail.first + tail.turn if tail else after.first,
                    last=ahead.first if ahead else after.last),
                    1.0 if tail else _rim(wall), 1.0 if ahead else _rim(following)))
                continue
            turn = (after.last - after.first) % _TAU
            bow(Arc(after.x, after.y, after.size, after.first,
                     # 端数で、ほんの少し戻ることがある。
                     turn if turn < 1.5 * math.pi else 0.0),
                _rim(wall), _rim(following))
        return self._loosen(path, arcs)

    def _follow(self, outline, held) -> tuple:
        """円弧の並び outline をたどった点と円弧。held の円弧の所は動かさない。"""
        path, arcs = [], []
        for arc, still in zip(outline, held):
            start = len(path)
            # 間隔が急に変わると、そこが角ばって見えるので、同じ長さで並べる。
            count = max(2, math.ceil(arc.size * arc.turn / min(
                0.35 * arc.size, _SPACED * self.scale)))
            for step in range(count):
                angle = arc.first + arc.turn * step / count
                path.append((arc.x + arc.size * math.cos(angle),
                             arc.y + arc.size * math.sin(angle), angle,
                             _STILL if still else 1.0))
            arcs.append((arc, start, len(path)))
        samples, arcs = self._loosen(path, arcs)
        return tuple((*sample[:4], 1.0, *sample[5:9], *sample[2:4], *sample[11:])
                     for sample in samples), arcs

    def _loosen(self, path, arcs) -> tuple:
        """縁の点と円弧に、動きやすさを付ける。線の細い所は動かさない。"""
        # 平らな膜からの道のり。平らな所は動かさず、離れるほど動きやすくする。
        far = [0.0 if point[3] < 1 else math.inf for point in path]
        for order in (range(len(path)), range(len(path) - 1, -1, -1)) * 2:
            last = order[-1]
            for index in order:
                far[index] = min(far[index], far[last] + math.dist(
                    path[index][:2], path[last][:2]))
                last = index
        return tuple(self._moving(*point[:4], along, *point[4:])
                     for point, along in zip(path, far)), tuple(
            arc._replace(before=far[start], after=far[end % len(path)])
            for arc, start, end in arcs)

    def _loosened(self, wall, start, end, before, after) -> tuple:
        """膜の前と後ろの、隣の泡が届いていない所の円弧。無ければ None。"""
        if wall is None or not wall.shared:
            return None, None
        low, high = (y * wall.nx - x * wall.ny for x, y in (start, end))

        def arc(first, last):
            long = last - first
            size = max(self.radius, long)
            half = math.asin(long / (2 * size))
            out, along = wall.far - size * math.cos(half), (first + last) / 2
            return Arc(wall.nx * out - wall.ny * along,
                        wall.ny * out + wall.nx * along, size,
                        math.atan2(wall.ny, wall.nx) - half, 2 * half)

        least = _MET * self.scale
        if not low + least < wall.last or not wall.first < high - least:
            return None, None
        # 膜と膜の角でなければ、丸みを付けて円へ戻す（_joints）。
        return (arc(low, wall.first)
                if not before.size and wall.first > low + least else None,
                arc(wall.last, high)
                if not after.size and wall.last < high - least else None)

    def _joints(self, corners, sides) -> tuple:
        """角ごとの丸みと、縁ごとの、丸みの間に残る長さ。

        3 枚の膜が出会う所は、丸めずに角にする。分け合わない膜と円の間は、
        平らな所の端から円へなめらかに戻る大きさにする。丸みどうしが重なる
        ときは、重ならなくなるまで小さくする。
        """
        def size(one, other):
            back = 0.0 if one and other \
                else bend(self.radius, one.far, max(0.0, one.high)) if one \
                else bend(self.radius, other.far, max(0.0, -other.low))
            if any(wall and wall.shared for wall in (one, other)):
                return back if back > _SHARP * self.scale else 0.0
            return max(self.corner, back)

        pairs = list(zip(sides, sides[1:] + sides[:1]))
        sizes = [size(*pair) for pair in pairs]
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
        self.corner = min([self.corner, *filter(None, sizes)])
        return joints, [max(0.0, room) for room in rooms]

    def _moving(self, x, y, angle, rim, far, inward=None) -> tuple:
        """縁の点 1 つの、samples での形。far は平らな膜からの道のり。"""
        loose = 1 - (1 - min(1.0, far / (0.6 * self.radius))) ** 2
        around = math.atan2(y, x)
        inward = inward or (rim * math.cos(angle), rim * math.sin(angle))
        return (self.x + x, self.y + y, math.cos(angle), math.sin(angle), rim,
                loose * math.cos(2 * around), loose * math.sin(2 * around),
                loose * math.cos(3 * around), loose * math.sin(3 * around),
                *inward, 0, 0.0)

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

    def bow(self, first, last, place, low, high, tall, start) -> None:
        """samples の first から last の前までの平らな膜を、揺れるようにする。

        place は、点から膜に沿った場所を出す関数。low から high までの間が、
        両端を止めたまま、tall の幅で膨らむ。tall の正負は膨らむ側、start は
        揺れの始まり。
        """
        made = list(self.samples)
        for index in range(first, last):
            part = (place(*made[index][:2]) - low) / (high - low)
            if 0 < part < 1:
                made[index] = *made[index][:-2], len(self._bows), \
                    math.copysign(math.sin(math.pi * part), tall)
        self.samples = tuple(made)
        self._bows.append((abs(tall), start))

    def waves(self, time) -> tuple:
        """今の波の高さ。

        (山が 2 つの cos と sin, 山が 3 つの cos と sin, 分け合う膜ごとの高さ…)。
        """
        # 隣と同じ動きになるように、泡の大きさには依らない速さで揺らす。
        # 膨らみきってから、少しずつ揺らし始める。
        rise = min(1.0, max(0.0, time - self._born - _GROWING))
        bows = [rise * high * math.sin(_PACE * time + start) for high, start in self._bows]
        if not self.moves:
            return 0.0, 0.0, 0.0, 0.0, *bows
        one, two, three, four = self._phases
        pace, high = self.pace, self.swing
        slow, fast = pace * time, _FASTER * pace * time
        # 2 つの向きを違う速さで揺らし、同じ形の繰り返しに見せない。
        return (0.50 * high * math.sin(slow + one),
                0.42 * high * math.sin(0.83 * slow + two),
                0.22 * high * math.sin(fast + three),
                0.18 * high * math.sin(0.79 * fast + four), *bows)

    @staticmethod
    def points(samples, waves, inset=0.0, taper=0.0) -> list:
        """揺らした点の並び。

        inset は内側へ寄せる幅（点ごとの列でもよい）。taper は、線の太さの
        割合を掛けて、さらに寄せる幅。
        """
        (c2, s2, c3, s3), bows = waves[:4], waves[4:]
        insets = inset if isinstance(inset, (list, tuple)) \
            else [inset] * len(samples)
        made = []
        for (x, y, nx, ny, _rim, p2, q2, p3, q3, ix, iy, bow, weight), depth \
                in zip(samples, insets):
            out = c2 * p2 + s2 * q2 + c3 * p3 + s3 * q3 \
                + (bows[bow] * weight if bows else 0.0) - depth
            made.append((x + nx * out - taper * ix, y + ny * out - taper * iy))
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
        self._join(panel.scale)
        if time is not None:
            # くっついた泡は一緒に膨らませる。別々だと、隣がまだ無い所が
            # 平らになる。
            late = min((shape.beat for shape in self.shapes), default=0.0)
            for shape in self.shapes:
                shape.grow(time, before, late)
        left, top, right, bottom = panel.bounds
        #: 画面の外へはみ出す泡があるか。隣のモニターには描かない。
        self.beyond = any(
            shape.x - shape.reach[0] < left or shape.x + shape.reach[0] > right
            or shape.y - shape.reach[1] < top or shape.y + shape.reach[1] > bottom
            for shape in self.shapes)

    def _join(self, scale) -> None:
        """分け合う膜を、両側の泡で同じように揺れるようにする。"""
        seen = {}
        for shape in self.shapes:
            for wall, first, last in shape.flats:
                # 両側で同じになる向き。外向きは、片側だけ逆になる。
                way = 1 if (round(wall.nx, 6), round(wall.ny, 6)) > (0, 0) else -1
                nx, ny = way * wall.nx, way * wall.ny
                line = way * wall.far + nx * shape.x + ny * shape.y
                key = tuple(round(value, 3) + 0.0 for value in (nx, ny, line))

                def place(x, y, nx=nx, ny=ny):
                    return y * nx - x * ny

                if last - first < 3:
                    continue
                ends = [place(*shape.samples[index][:2])
                        for index in (first, last - 1)]
                seen.setdefault(key, []).append(
                    (shape, first, last, place, sorted(ends), way, wall))
        for sides in seen.values():
            if len(sides) != 2:
                continue
            low = max(side[4][0] for side in sides)
            high = min(side[4][1] for side in sides)
            tall = min(_MOST_BOW * scale, _BOW * (high - low),
                       sides[0][-1].slack - scale)
            if tall > 0.2 * scale:
                for shape, first, last, place, _ends, way, wall in sides:
                    shape.bow(first, last, place, low, high, way * tall,
                              _TAU * wall.beat)
