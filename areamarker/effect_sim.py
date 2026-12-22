"""泡・ゼリーの動きの計算。エリア 1 つを、揺れる輪郭 1 つとして扱う。

描画も Windows の呼び出しも持たないので、どの環境でも動き、試験できる。
エリアの矩形から角の丸い輪郭（AreaShape）を作り、輪郭に沿った波で外側へ
押し引きする。波の高さは前のコマからの経過時間で進め、録画や繰り返しの
絵は使わない。

- 泡 … 高さの違うゆるい波が、輪郭をゆっくり回る
- ゼリー … 波ごとのばねが揺れて収まる。収まっても、小さな揺れは残る

守ること: 輪郭は矩形の辺より INWARD 画素を超えて内側へ入らず、角でも
矩形を CORNER_ROOM 画素縮めた範囲を必ず囲む。アイコンはその内側にある。
画面の縁に触れる角は余白が欠けているので、EDGE_RADIUS まで丸みを小さくする。
座標は、描く面の左上を (0, 0) とする実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
import random
from bisect import bisect_right
from dataclasses import dataclass, replace

MODES = ("bubble", "jelly")

# 遅れたコマは追いかけず、1 コマで進める時間をここまでにする（秒）。
MAX_STEP = 0.1

# 辺が矩形より内側へ入ってよい幅。拡大率 1 のときの画素。
INWARD = 2.0
# 角の丸みで欠けてよい幅。エリアの矩形はアイコンの外側に 24 画素の余白を
# 持つ（positions.DEFAULT_PADDING）ので、それより小さくする。
CORNER_ROOM = 20.0
# 画面の縁に触れる角の丸み（拡大率 1 のときの画素）。角の欠けは対角の向きで
# この約 3 分の 1 になり、縁ぎりぎりに置いたアイコンも数画素の差で収まる。
EDGE_RADIUS = 14.0

# 角の丸め方。2 で円、大きいほど四角に近い。
_CORNER_POWER = 2.5
_CORNER_CUT = 1 - 2 ** (-1 / _CORNER_POWER)
_CORNER_STEPS = 14      # 長さを測るための細かさ
_CORNER_POINTS = 6      # 描くときに角 1 つへ置く点の数
_SIDE_POINTS = 64       # 辺 1 つへ置く点の数の上限。毎コマの計算を抑える

_TAU = 2 * math.pi

# 波の種類。輪郭 1 周の山の数で、2 は縦横の伸び縮みになる。
_WAVES = (1, 2, 3, 4)

# 泡の波: 高さの割合と、輪郭を回る速さ（rad/s）。
_DRIFT = ((0.45, 0.55), (1.0, 0.80), (0.70, -0.95), (0.40, 1.25))
# ゼリーの波: ばねの速さ（rad/s）、押されたときの高さの割合、
# いつもの揺れの高さの割合と速さ。
_SPRINGS = ((8.0, 0.55, 0.40, 2.1), (9.0, 1.00, 1.00, 4.2),
            (13.0, 0.50, 0.60, 6.1), (17.0, 0.25, 0.30, 7.7))
_DAMPING = 0.10

# 光の筋と点が、輪郭からどこまで内側に届くか。小さなエリアでは縮む。
LIGHT_DEPTH = 17.0
SPOT_DEPTH = 25.0
SPOT_SIZE = 8.0         # 光の点の半径


@dataclass(frozen=True)
class AreaPanel:
    """エリア 1 つの、置き場所と中身。

    bounds は輪郭が出てはいけない範囲（エリアのあるモニター）。scale は
    画面の細かさの倍率で、縦 1080 画素の画面を 1 とする。
    """

    name: str
    rect: tuple            # (左, 上, 右, 下)
    bounds: tuple          # (左, 上, 右, 下)
    color: tuple           # (r, g, b)、0〜255
    items: tuple = ()
    scale: float = 1.0
    title: tuple = ()      # 名前を描く範囲 (左, 上, 右, 下)。光がよける


class AreaShape:
    """揺れる前の輪郭と、揺れてよい幅。矩形が変わるまで使い回す。"""

    def __init__(self, panel, mode):
        left, top, right, bottom = panel.rect
        width, height = right - left, bottom - top
        short, scale = min(width, height), panel.scale
        self.center = ((left + right) / 2, (top + bottom) / 2)
        self.half = (width / 2, height / 2)
        self.bounds = panel.bounds
        self.inward = min(INWARD * scale, 0.05 * short)
        self.radius = min(
            0.45 * short, (CORNER_ROOM - self.inward) / _CORNER_CUT)
        near = min(self.radius, EDGE_RADIUS * scale)
        out_left, out_top = left <= panel.bounds[0], top <= panel.bounds[1]
        out_right = right >= panel.bounds[2]
        out_bottom = bottom >= panel.bounds[3]
        # 右上から右回りの、角ごとの丸み。
        self.radii = tuple(near if out else self.radius for out in (
            out_top or out_right, out_right or out_bottom,
            out_bottom or out_left, out_left or out_top))
        self._margin = min(3 * scale, 0.05 * short)
        self._bow = min(0.05 * short, 12 * scale)
        jelly = mode == "jelly"
        # outward は波で外へ出てよい幅、idle はいつもの揺れの高さ。
        self.outward = min((0.12 if jelly else 0.05) * short,
                           (18 if jelly else 6) * scale)
        self.idle = min((0.03 if jelly else 0.02) * short,
                        (4.5 if jelly else 2.4) * scale)
        self.kick = min(0.11 * short, 15 * scale)
        # 左・上・右・下へ出てよい割合。画面の縁までの空きが足りない側では
        # 揺れを弱める。縁で切ると、丸い角がとがってしまうため。
        most = self._margin + self._bow + self.outward
        self._room = tuple(min(1.0, max(0.0, gap) / most) for gap in (
            left - panel.bounds[0], top - panel.bounds[1],
            panel.bounds[2] - right, panel.bounds[3] - bottom))
        self._trace()
        self.outline = self.samples(self._stops())
        # 左上の光の筋。角を挟んで、左の辺と上の辺へ少しずつ伸ばす。
        size = min(1.0, short / (90 * scale)) * scale
        corner = sum(self._corners[3]) / 2
        reach = min(0.42 * height, 110 * scale), min(0.30 * width, 70 * scale)
        self.shine = self._light(
            corner - reach[0], corner + reach[1], 12, LIGHT_DEPTH * size,
            2 * scale, panel)
        # 光の点は角の内側に置く。
        self.spot = self._light(
            corner, corner, 1, SPOT_DEPTH * size, SPOT_SIZE * size, panel)
        # 右下の淡い照り返し。左上の筋の反対側に置く。
        corner = sum(self._corners[1]) / 2
        self.glow = self._light(
            corner - 0.7 * reach[1], corner + 0.7 * reach[0], 10,
            LIGHT_DEPTH * size, 2 * scale, panel)

    def _light(self, start, end, count, depth, clear, panel) -> tuple:
        """輪郭に沿って start から end まで、光を置く点を count 個並べる。

        depth（輪郭からの深さ）までの間に名前が掛かるときは、名前から clear
        画素だけ離れるまで輪郭を左回りに戻し、横の辺へ逃がす。逃げ切れない
        小さなエリアでは元の場所に置く。
        """
        def place(back):
            # 筋は、半分の長さになるまでは縮め、その先は滑らせる。
            first = start - max(0.0, back - (end - start) / 2)
            return [first + (end - back - first) * step / max(1, count - 1)
                    for step in range(count)]

        def covers_title(points):
            left, top, right, bottom = panel.title
            return any(
                left - clear < x - ux * deep < right + clear
                and top - clear < y - uy * deep < bottom + clear
                for x, y, ux, uy, *_rest in points
                for deep in (0.0, depth / 2, depth))

        first = made = self.samples(place(0.0))
        if not panel.title:
            return made
        stride = 3 * panel.scale
        for step in range(1, int(min(self.length / 4, 160 * panel.scale)
                                 / stride) + 1):
            if not covers_title(made):
                return made
            made = self.samples(place(step * stride))
        return first

    def _trace(self) -> None:
        """上の辺の中央から右回りに、輪郭を細かい折れ線でたどる。"""
        half_x, half_y = self.half
        points = [(0.0, -half_y, 0.0, -1.0, 0.0, -1.0)]
        for sign_x, sign_y, back, radius in zip(
                (1, 1, -1, -1), (-1, 1, 1, -1), (False, True, False, True),
                self.radii):
            quarter = self._quarter(radius)
            points += [tuple(value * sign for value, sign in zip(
                           point, (sign_x, sign_y) * 3))
                       for point in (reversed(quarter) if back else quarter)]
        points.append(points[0])
        self._path = points
        self._lengths = [0.0]
        for before, after in zip(points, points[1:]):
            self._lengths.append(self._lengths[-1] + math.hypot(
                after[0] - before[0], after[1] - before[1]))
        self.length = self._lengths[-1]
        # 角ごとの、始まりと終わりの距離。
        size = _CORNER_STEPS + 1
        self._corners = [
            (self._lengths[1 + size * index], self._lengths[size * (index + 1)])
            for index in range(4)]

    def _quarter(self, radius) -> list:
        """中心から見て右下の角 1 つを、縦の向きから横の向きへたどる点。

        1 点は (x, y, 外向きの nx, ny, 内側へ寄せるときに戻る向きの ux, uy)。
        """
        flat_x, flat_y = self.half[0] - radius, self.half[1] - radius
        bend = 2 / _CORNER_POWER
        quarter = []
        for step in range(_CORNER_STEPS + 1):
            angle = math.pi / 2 * step / _CORNER_STEPS
            sin, cos = math.sin(angle), max(0.0, math.cos(angle))
            nx, ny = sin ** (2 - bend), cos ** (2 - bend)
            size = math.hypot(nx, ny)
            ux, uy = sin ** bend, cos ** bend
            quarter.append((flat_x + radius * ux, flat_y + radius * uy,
                            nx / size, ny / size, ux, uy))
        return quarter

    def _stops(self) -> list:
        """輪郭に置く点の、上の辺の中央からの距離。

        角は細かく、まっすぐな辺は粗く置く。長い辺の両端には角と同じ細かさの
        点を足し、点をつないだ曲線が角で行き過ぎないようにする。
        """
        stops = []
        before = self._corners[3]
        place, spread = before[1] - self.length, before[1] - before[0]
        for start, end in self._corners:
            fine = min(spread, end - start) / _CORNER_POINTS
            side = start - place
            if side > 4 * fine:
                stops.append(place)
                place, side = place + fine, side - 2 * fine
            count = min(_SIDE_POINTS, max(1, math.ceil(side / (2.5 * fine))))
            stops += [place + side * step / count for step in range(count)]
            if place + side < start:
                stops.append(place + side)
            spread = end - start
            stops += [start + spread * step / _CORNER_POINTS
                      for step in range(_CORNER_POINTS)]
            place = end
        return stops

    def samples(self, distances) -> tuple:
        """輪郭に沿った距離ごとの点。揺れの計算に要る値を先に求めておく。

        1 点は (x, y, 内側へ寄せる向きの逆の ux, uy, ふだんの張り出し,
        波ごとの cos と sin, 揺れで動く向きの mx, my)。ux, uy は角の丸みを
        その中心へ縮める向きで、丸みより浅ければ、寄せた線が交わらない。
        """
        half_x, half_y = self.half
        room_left, room_top, room_right, room_bottom = self._room
        made = []
        for distance in distances:
            distance %= self.length
            index = min(bisect_right(self._lengths, distance),
                        len(self._path) - 1)
            start, end = self._lengths[index - 1], self._lengths[index]
            part = (distance - start) / (end - start) if end > start else 0.0
            x, y, nx, ny, ux, uy = (a + (b - a) * part for a, b in zip(
                self._path[index - 1], self._path[index]))
            size = math.hypot(nx, ny)
            nx, ny = nx / size, ny / size
            # 辺の中央ほど外へ膨らませ、張りのある形にする。
            swell = (ny * ny * (1 - (x / half_x) ** 2)
                     + nx * nx * (1 - (y / half_y) ** 2))
            angle = _TAU * distance / self.length
            waves = tuple(value for wave in _WAVES for value in (
                math.cos(wave * angle), math.sin(wave * angle)))
            made.append((x + self.center[0], y + self.center[1], ux, uy,
                         self._margin + self._bow * swell, waves,
                         nx * (room_left if nx < 0 else room_right),
                         ny * (room_top if ny < 0 else room_bottom)))
        return tuple(made)


def _same_place(one, other) -> bool:
    """2 つの矩形が同じか。原点をずらしたときの端数の違いは無視する。"""
    return all(abs(a - b) < 0.5 for a, b in zip(one.rect, other.rect))


class Body:
    """エリア 1 つの、今の揺れ。"""

    def __init__(self, panel, mode, rng):
        self.phases = tuple(rng.uniform(0, _TAU) for _ in range(5))
        self.modes = [0.0] * (2 * len(_WAVES))      # 波の高さ（cos, sin の順）
        self.speeds = [0.0] * (2 * len(_WAVES))
        self.place(panel, mode)

    def place(self, panel, mode) -> None:
        self.panel = panel
        self.shape = AreaShape(panel, mode)


class EffectSim:
    """全てのエリアの揺れを、実際の経過時間で進める。

    seed を渡すと毎回同じ動きになる（試験用）。
    """

    def __init__(self, mode, seed=None):
        if mode not in MODES:
            raise ValueError(f"知らない演出です: {mode!r}")
        self.mode = mode
        self.time = 0.0
        self.bodies: list[Body] = []
        self._rng = random.Random(seed)

    def update(self, panels) -> None:
        """エリアの一覧を差し替える。続きのエリアは揺れを引き継ぐ。

        増えた・動いた・大きさや中身が変わったエリアだけを揺らす。
        """
        panels = list(panels)
        bodies = []
        for panel, body in zip(panels, self._match(panels)):
            if body is None:
                body = Body(panel, self.mode, self._rng)
                self._push(body, (0.0, 0.0))
            else:
                old = body.panel
                if panel != old:
                    body.place(panel, self.mode)
                if panel.items != old.items or not _same_place(panel, old):
                    self._push(body, (
                        panel.rect[0] + panel.rect[2] - old.rect[0] - old.rect[2],
                        panel.rect[1] + panel.rect[3] - old.rect[1] - old.rect[3]))
            bodies.append(body)
        self.bodies = bodies

    def _match(self, panels) -> list:
        """panels のそれぞれの続きになる体を選ぶ。新しいエリアは None。

        名前は種類から付くので、同じ名前のエリアが並ぶことがある。場所も中身も
        同じ物、場所だけが同じ物の順に決め、残りは中身と場所の近い物どうしを
        組にする。変わっていないエリアの揺れを、ほかのエリアへ渡さないため。
        """
        found = [None] * len(panels)
        free = {}
        for body in self.bodies:
            free.setdefault(body.panel.name, []).append(body)
        for same_items in (True, False):
            for index, panel in enumerate(panels):
                if found[index] is not None:
                    continue
                for body in free.get(panel.name, ()):
                    old = body.panel
                    if _same_place(panel, old) and (
                            not same_items or panel.items == old.items):
                        found[index] = body
                        free[panel.name].remove(body)
                        break
        for name, bodies in free.items():
            pairs = []
            for index, panel in enumerate(panels):
                if found[index] is None and panel.name == name:
                    items = set(panel.items)
                    pairs += [
                        (-len(items.intersection(body.panel.items)),
                         math.dist(panel.rect, body.panel.rect), index, order)
                        for order, body in enumerate(bodies)]
            used = set()
            for _shared, _far, index, order in sorted(pairs):
                if found[index] is None and order not in used:
                    found[index] = bodies[order]
                    used.add(order)
        return found

    def shift(self, dx, dy) -> None:
        """座標の原点が動いたぶん、全てのエリアをずらす。揺れは変えない。"""
        for body in self.bodies:
            panel = body.panel
            body.place(replace(panel, **{
                name: tuple(value + (dy if index % 2 else dx)
                            for index, value in enumerate(getattr(panel, name)))
                for name in ("rect", "bounds", "title")}), self.mode)

    def _push(self, body, moved) -> None:
        """ゼリーを「ぷるん」と揺らす。moved は動いた向き。"""
        if self.mode != "jelly":
            return
        rng = self._rng
        distance = math.hypot(*moved)
        for index, (omega, share, _idle, _rate) in enumerate(_SPRINGS):
            speed = body.shape.kick * share * omega
            if index == 0:
                # 動いた向きへ行き過ぎて戻る。動いていなければ揺らさない。
                turn = (-moved[1] / distance, moved[0] / distance) \
                    if distance else (0.0, 0.0)
            elif index == 1:
                turn = (rng.choice((-1.0, 1.0)), 0.0)    # 縦横の伸び縮み
            else:
                angle = rng.uniform(0, _TAU)
                turn = (math.cos(angle), math.sin(angle))
            body.speeds[2 * index] = speed * turn[0]
            body.speeds[2 * index + 1] = speed * turn[1]

    def step(self, dt: float) -> None:
        """実際の時間で dt 秒進める。"""
        if not isinstance(dt, (int, float)) or not math.isfinite(dt) or dt <= 0:
            return
        dt = min(float(dt), MAX_STEP)
        self.time += dt
        if self.mode == "jelly":
            self._ring(dt)

    def _ring(self, dt) -> None:
        """ばねの揺れを進める。式の解を使うので、刻み方で結果が変わらない。"""
        for index, (omega, *_rest) in enumerate(_SPRINGS):
            fade = _DAMPING * omega
            swing = omega * math.sqrt(1 - _DAMPING ** 2)
            left = math.exp(-fade * dt)
            cos, sin = left * math.cos(swing * dt), left * math.sin(swing * dt)
            for body in self.bodies:
                modes, speeds = body.modes, body.speeds
                for slot in (2 * index, 2 * index + 1):
                    height, speed = modes[slot], speeds[slot]
                    modes[slot] = (height * (cos + fade / swing * sin)
                                   + speed * sin / swing)
                    speeds[slot] = (speed * (cos - fade / swing * sin)
                                    - height * omega * omega / swing * sin)

    def waves(self, body):
        """今の波の高さ。(全体の膨らみ, 波ごとの cos と sin の高さ)。"""
        time, phases, idle = self.time, body.phases, body.shape.idle
        if self.mode == "bubble":
            breath = 0.5 * idle * math.sin(0.9 * time + phases[4])
            heights = []
            for (share, rate), phase in zip(_DRIFT, phases):
                angle = rate * time + phase
                heights += (idle * share * math.cos(angle),
                            idle * share * math.sin(angle))
            return breath, heights
        heights = list(body.modes)
        for index, (_omega, _share, share, rate) in enumerate(_SPRINGS):
            phase = phases[index]
            # 強まったり弱まったりさせ、同じ揺れの繰り返しに見せない。
            size = idle * share * (0.7 + 0.3 * math.sin(0.47 * time + 3 * phase))
            heights[2 * index] += size * math.sin(rate * time + phase)
            heights[2 * index + 1] += size * math.sin(0.83 * rate * time + 2 * phase)
        return 0.0, heights

    def bend(self, body, samples) -> list:
        """samples の各点を、輪郭から外へ何画素動かすか。"""
        breath, (c1, s1, c2, s2, c3, s3, c4, s4) = self.waves(body)
        shape = body.shape
        outward, inward, tanh = shape.outward, shape.inward, math.tanh
        made = []
        for (_x, _y, _ux, _uy, base, (p1, q1, p2, q2, p3, q3, p4, q4),
             _mx, _my) in samples:
            push = (breath + c1 * p1 + s1 * q1 + c2 * p2 + s2 * q2
                    + c3 * p3 + s3 * q3 + c4 * p4 + s4 * q4)
            # 限りに近づくほど動きにくくし、角ばらせずに範囲へ収める。
            limit = outward if push > 0 else base + inward
            made.append(base + limit * tanh(push / limit))
        return made

    @staticmethod
    def points(body, samples, bend, inset=0.0) -> list:
        """揺らした点の並び。inset は内側へ寄せる幅（点ごとの列でもよい）。

        画面の外へは出さない。
        """
        left, top, right, bottom = body.shape.bounds
        insets = inset if isinstance(inset, (list, tuple)) \
            else [inset] * len(samples)
        made = []
        for (x, y, ux, uy, _base, _waves, mx, my), push, depth in zip(
                samples, bend, insets):
            made.append((
                min(max(x + mx * push - ux * depth, left + depth), right - depth),
                min(max(y + my * push - uy * depth, top + depth), bottom - depth)))
        return made

    def outline(self, body, inset=0.0) -> list:
        """今の輪郭を、右回りの点の並びで返す。"""
        samples = body.shape.outline
        return self.points(body, samples, self.bend(body, samples), inset)
