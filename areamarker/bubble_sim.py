"""丸い泡 1 つの縁と、その動き。

泡の膜は、押されてもすぐに丸へ戻ろうとする。だから、円のまわりで、縦や横に少し
つぶれては戻る動き（山が 2 つと 3 つの波）だけをさせる。大きい泡ほどゆっくり
揺れる。現れる泡は、小さな丸から膨らむ。

- BubbleShape … 揺れる前の縁。いつも円
- Foam … エリア 1 つを包む泡の集まり（effect_sim.AreaShape の代わりになる）

描画も Windows の呼び出しも持たない。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
from dataclasses import replace

from .burst import AWAY

# ここからの長さは、縦 1080 画素の画面での画素。
_USUAL_RADIUS = 62.0    # アイコン 1 個を包む泡の半径。揺れの速さの物差し
_MOST_SWING = 4.5       # 揺れで縁が動く幅の上限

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


class BubbleShape:
    """泡 1 つの、揺れる前の縁。並べ直すまで使い回す。

    samples の 1 点は (x, y, 外向きの nx, ny, 山が 2 つの波の cos と sin,
    山が 3 つの波の cos と sin)。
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
        count = 16 if self.radius < 200 * scale else 24
        self.samples = tuple(self._sample(_TAU * step / count)
                             for step in range(count))
        #: 光を置く点。左上の三日月、右下の淡い照り返し、筋の先の小さな点。
        #: 置ける所が無ければ空。
        angle, self.shine = self._light(_UPPER_LEFT, _SHINE)
        self.spot = self._lit([angle + 0.5 * _SHINE + 0.24]) if self.shine else ()
        self.glow = self._light(_LOWER_RIGHT, _GLOW)[1]
        self._born, self._start = -math.inf, (self.x, self.y, self.radius)

    def grow(self, time, before) -> None:
        """time から、今の大きさまで膨らませる。

        before は、それまでの泡。中心がその中にある泡は、そこから形を変えて
        いく。無ければ、何も無い所から、泡ごとに少しずれて膨らむ。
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

    def pop(self, time) -> None:
        """time に割れた泡にする。間を置いて、また膨らむ。"""
        self._start = self.x, self.y, 0.0
        self._born = time + AWAY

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
        """今の大きさの泡。膨らみきっていれば自分自身、まだ見えなければ None。"""
        x, y, radius = self.size_at(time)
        if (x, y, radius) == (self.x, self.y, self.radius):
            return self
        if radius < 2 * self.scale:
            return None
        return BubbleShape(replace(self._bubble, x=x, y=y, radius=radius),
                           self._bounds, self.scale, self._title, self._phases)

    def _sample(self, angle) -> tuple:
        """縁の、向きが angle の点。形は samples と同じ。"""
        nx, ny = math.cos(angle), math.sin(angle)
        return (self.x + self.radius * nx, self.y + self.radius * ny, nx, ny,
                math.cos(2 * angle), math.sin(2 * angle),
                math.cos(3 * angle), math.sin(3 * angle))

    def _lit(self, angles) -> tuple:
        """縁の、向きが angles の点。画面の外か名前に掛かるときは、空で返す。"""
        made = []
        left, top, right, bottom = self._bounds
        title, clear = self._title, 3 * self.scale
        for angle in angles:
            point = self._sample(angle)
            for depth in (0.04 * self.radius, 0.16 * self.radius):
                x, y = point[0] - point[2] * depth, point[1] - point[3] * depth
                if not (left <= x <= right and top <= y <= bottom) or (
                        title and title[0] - clear < x < title[2] + clear
                        and title[1] - clear < y < title[3] + clear):
                    return ()
            made.append(point)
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
        one, two, three, four = self._phases
        pace, high = self.pace, self.swing
        slow, fast = pace * time, _FASTER * pace * time
        # 2 つの向きを違う速さで揺らし、同じ形の繰り返しに見せない。
        return (0.50 * high * math.sin(slow + one),
                0.42 * high * math.sin(0.83 * slow + two),
                0.22 * high * math.sin(fast + three),
                0.18 * high * math.sin(0.79 * fast + four))

    @staticmethod
    def points(samples, waves, inset=0.0) -> list:
        """揺らした点の並び。inset は内側へ寄せる幅（点ごとの列でもよい）。"""
        c2, s2, c3, s3 = waves
        insets = inset if isinstance(inset, (list, tuple)) \
            else [inset] * len(samples)
        made = []
        for (x, y, nx, ny, p2, q2, p3, q3), depth in zip(samples, insets):
            out = c2 * p2 + s2 * q2 + c3 * p3 + s3 * q3 - depth
            made.append((x + nx * out, y + ny * out))
        return made

    def outline(self, time, count=72) -> list:
        """今の縁を、細かい点の並びで返す。"""
        return self.points([self._sample(_TAU * step / count)
                            for step in range(count)], self.waves(time))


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
