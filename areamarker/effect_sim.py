"""泡・ゼリーの動きの計算。エリア 1 つを、揺れる輪郭 1 つとして扱う。

描画も Windows の呼び出しも持たないので、どの環境でも動き、試験できる。
エリアの矩形から角の丸い輪郭（AreaShape）を作り、輪郭に沿った波で外側へ
押し引きする。波の高さは前のコマからの経過時間で進め、録画や繰り返しの
絵は使わない。

- 泡 … 高さの違うゆるい波が、輪郭をゆっくり回る
- ゼリー … 波ごとのばねが揺れて収まる。収まっても、小さな揺れは残る

エリアの矩形は、アイコンの並びに沿った多角形（frames.Frame）でもよい。
丸い泡の集まり（bubbles.Bubble）を持つエリアは、bubble_sim の縁で描く。

守ること: 輪郭は枠の辺より INWARD 画素を超えて内側へ入らず、角でも、余白の
ある枠を CORNER_ROOM 画素縮めた範囲を必ず囲む。アイコンはその内側にある。
余白の欠けた角は、EDGE_RADIUS まで丸みを小さくする。外へは、辺ごとに決まった
幅（隣の枠との間の半分など）を超えて出ない。
座標は、描く面の左上を (0, 0) とする実画素で、y は下へ増える。
"""
from __future__ import annotations

import math
import random
from bisect import bisect_right
from dataclasses import dataclass, replace

from .bubble_sim import Foam
from .burst import AWAY, Burst
from .frames import (
    BOTTOM, LEFT, RIGHT, TOP, arc, box_corners, edge_side, spaced,
)

MODES = ("bubble", "jelly")

# 遅れたコマは追いかけず、1 コマで進める時間をここまでにする（秒）。
MAX_STEP = 0.1

# 辺が矩形より内側へ入ってよい幅。拡大率 1 のときの画素。
INWARD = 2.0
# 角の丸みで欠けてよい幅。枠はアイコンの外側に USUAL_PAD 画素の余白を持つ
# ので、それより小さくする。余白がこれと違う角では、同じ割合で変える。
CORNER_ROOM = 20.0
USUAL_PAD = 24.0
# 余白の無い角の丸み（拡大率 1 のときの画素）。角の欠けは対角の向きで
# この約 3 分の 1 になり、縁ぎりぎりに置いたアイコンも数画素の差で収まる。
EDGE_RADIUS = 14.0

#: 縦（横長でないときは横）がこの画素数の画面を、細かさ 1 とする。
USUAL_HEIGHT = 1080

# 輪郭が外へ出る幅の上限（細かさ 1 のときの画素）。いつもの張り出し、辺の
# 中央の膨らみ、波の順。
_MARGIN, _BOW, _OUTWARD = 3.0, 12.0, {"bubble": 6.0, "jelly": 18.0}
#: その合計の、いちばん大きい値。
MAX_BULGE = _MARGIN + _BOW + max(_OUTWARD.values())

# 角の丸め方。2 で円、大きいほど四角に近い。
_CORNER_POWER = 2.5
_CORNER_STEPS = 14      # 長さを測るための細かさ
_CORNER_POINTS = 6      # 描くときに角 1 つへ置く点の数
_SIDE_POINTS = 64       # 辺 1 つへ置く点の数の上限。毎コマの計算を抑える
_ALL_SIDE_POINTS = 200  # 辺の全部へ置く点の数の、おおよその上限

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
#: ゼリーの硬さの範囲と、ふつうの硬さ。
FIRMNESS, USUAL_FIRMNESS = (0, 100), 50
# いちばん硬いゼリーの、ふつうの硬さに比べた、揺れの速さ・大きさ・収まり
# やすさの倍率。いちばん柔らかいゼリーでは、逆数にする。
_FIRM_PACE, _FIRM_HEIGHT, _FIRM_DAMPING = 1.7, 0.45, 1.8
#: 触れられたゼリーの揺れの、置き直したときに比べた大きさ。
_POKED = 1.7
# 波の高さの合計の上限。輪郭が外へ出てよい幅に対する割合。
_MOST_WAVES = 1.5
#: 割れた泡が、元の大きさまで膨らむ秒数（枠の形の泡）。
_REGROWING = 0.6

# 光の筋と点が、輪郭からどこまで内側に届くか。小さなエリアでは縮む。
LIGHT_DEPTH = 17.0
SPOT_DEPTH = 25.0
SPOT_SIZE = 8.0         # 光の点の半径


@dataclass(frozen=True)
class AreaPanel:
    """エリア 1 つの、置き場所と中身。

    bounds は輪郭が出てはいけない範囲（エリアのあるモニター）。scale は
    画面の細かさの倍率で、縦 1080 画素の画面を 1 とする。edges は枠の形で、
    frames.Frame の物と同じ。無ければ rect をそのまま枠とする。bubbles は
    エリアを包む丸い泡（bubbles.Bubble）で、無ければ泡も枠の形にする。
    """

    name: str
    rect: tuple            # (左, 上, 右, 下)
    bounds: tuple          # (左, 上, 右, 下)
    color: tuple           # (r, g, b)、0〜255
    items: tuple = ()
    scale: float = 1.0
    title: tuple = ()      # 名前を描く範囲 (左, 上, 右, 下)。光がよける
    edges: tuple = ()
    bubbles: tuple = ()

    @property
    def frame(self) -> tuple:
        """枠の辺の並び。1 辺は (始まりの x, y, 余白, 外へ動いてよい幅)。"""
        if self.edges:
            return self.edges
        # 画面の縁に触れる辺は、余白が欠けているとみなす。
        left, top, right, bottom = self.rect
        rooms = (top - self.bounds[1], self.bounds[2] - right,
                 self.bounds[3] - bottom, left - self.bounds[0])
        return tuple((*corner, USUAL_PAD if room > 0 else 0.0, room)
                     for corner, room in zip(box_corners(self.rect), rooms))

    def moved(self, dx, dy) -> "AreaPanel":
        """(dx, dy) だけずらした物。"""
        def by(place):
            return tuple(value + (dy if index % 2 else dx)
                         for index, value in enumerate(place))

        return replace(self, **{name: by(getattr(self, name)) for name in (
            "rect", "bounds", "title")}, edges=tuple(
                (x + dx, y + dy, *rest) for x, y, *rest in self.edges),
            bubbles=tuple(bubble.moved(dx, dy) for bubble in self.bubbles))


def _roundest(across, down, least, most) -> float:
    """角の丸みの大きさ。枠の角から (across, down) の点が、丸みで欠けない
    いちばん大きい物を、least から most の間で返す。
    """
    low, high = max(least, across, down), most
    if low >= high:
        return high
    for _ in range(12):
        middle = (low + high) / 2
        if ((1 - across / middle) ** _CORNER_POWER
                + (1 - down / middle) ** _CORNER_POWER) <= 1:
            low = middle
        else:
            high = middle
    return low


def _thickness(corners, sides) -> float:
    """枠のいちばん細い所の幅。"""
    spans = {TOP: [], RIGHT: [], BOTTOM: [], LEFT: []}
    for start, end, side in zip(corners, corners[1:] + corners[:1], sides):
        flat = side in (TOP, BOTTOM)
        spans[side].append((start[1 if flat else 0], *sorted(
            (start[0 if flat else 1], end[0 if flat else 1]))))
    return min((far - near for one, other in ((TOP, BOTTOM), (LEFT, RIGHT))
                for near, low, high in spans[one]
                for far, less, more in spans[other]
                if far > near and less < high and low < more), default=1.0)


class AreaShape:
    """揺れる前の輪郭と、揺れてよい幅。枠が変わるまで使い回す。"""

    def __init__(self, panel, mode):
        left, top, right, bottom = panel.rect
        self.center = ((left + right) / 2, (top + bottom) / 2)
        self.half = ((right - left) / 2, (bottom - top) / 2)
        self.bounds = panel.bounds
        scale = panel.scale
        corners = [edge[:2] for edge in panel.frame]
        ends = corners[1:] + corners[:1]
        self._sides = [edge_side(*pair) for pair in zip(corners, ends)]
        lengths = [math.dist(*pair) for pair in zip(corners, ends)]
        #: いちばん細い所の幅。
        self.short = short = _thickness(corners, self._sides)
        self.inward = min(INWARD * scale, 0.05 * short)
        self._margin = margin = min(_MARGIN * scale, 0.05 * short)
        bow = min(0.05 * short, _BOW * scale)
        jelly = mode == "jelly"
        # outward は波で外へ出てよい幅、idle はいつもの揺れの高さ。
        self.outward = min((0.12 if jelly else 0.05) * short,
                           _OUTWARD[mode] * scale)
        self.idle = min((0.03 if jelly else 0.02) * short,
                        (4.5 if jelly else 2.4) * scale)
        self.kick = min(0.11 * short, 15 * scale)

        pads, rooms = zip(*(edge[2:] for edge in panel.frame))
        count, radii, dents = len(corners), [], set()
        for index in range(count):
            spare = pads[index - 1], pads[index]
            if self._sides[index] != (self._sides[index - 1] + 1) % 4:
                # へこんだ角の丸みは枠の外へ出るので、外の空きで決める。
                dents.add(index)
                spare = (min(rooms[index - 1], rooms[index]),) * 2
            radii.append(_roundest(
                *(max(0.0, room * CORNER_ROOM / USUAL_PAD - self.inward)
                  for room in spare), EDGE_RADIUS * scale,
                min(0.45 * short, 0.48 * lengths[index - 1],
                    0.48 * lengths[index])))
        #: これより深く内側へ寄せると、張り出した角がとがる。
        self.deepest = 0.8 * min(radius for index, radius in enumerate(radii)
                                 if index not in dents)
        # 辺ごとの、揺れの大きさの割合。外の空きが足りない辺では弱める。
        # 縁で切ると、丸い角がとがってしまうため。へこんだ角では、丸みより
        # 大きく動くと線が交わるので、そこでも弱める。
        most = margin + bow + self.outward
        parts = [min([1.0, max(0.0, room) / most] + [
                     0.6 * radii[at] / (margin + self.outward)
                     for at in (index, (index + 1) % count) if at in dents])
                 for index, room in enumerate(rooms)]
        # 辺ごとの (中央の座標, 半分の長さ, 中央の膨らみ, 揺れの割合)。
        self._spans = [
            ((start[side % 2] + end[side % 2]) / 2, length / 2,
             min(bow, 0.06 * length), part)
            for start, end, side, length, part in zip(
                corners, ends, self._sides, lengths, parts)]
        self._trace(corners, radii)
        self.outline = self.samples(self._stops())
        self._light_up(corners, lengths, panel)

    def _light_up(self, corners, lengths, panel) -> None:
        """光を置く点を決める。"""
        def turn(before, after, pick):
            """before から after へ曲がる角のうち、pick で選んだ角の番号。"""
            return pick((index for index in range(len(corners))
                         if self._sides[index - 1] == before
                         and self._sides[index] == after),
                        key=lambda index: sum(corners[index]))

        def reach(upright, level):
            return (min(0.42 * lengths[upright], 110 * scale),
                    min(0.30 * lengths[level], 70 * scale))

        scale = panel.scale
        size = min(1.0, self.short / (90 * scale)) * scale
        # 左上の光の筋。角を挟んで、左の辺と上の辺へ少しずつ伸ばす。
        first = turn(LEFT, TOP, min)
        corner = sum(self._corners[first - 1]) / 2
        up, across = reach(first - 1, first)
        self.shine = self._light(
            corner - up, corner + across, 12, LIGHT_DEPTH * size, 2 * scale,
            panel)
        # 光の点は角の内側に置く。
        self.spot = self._light(
            corner, corner, 1, SPOT_DEPTH * size, SPOT_SIZE * size, panel)
        # 右下の淡い照り返し。左上の筋の反対側に置く。
        last = turn(RIGHT, BOTTOM, max)
        corner = sum(self._corners[last - 1]) / 2
        up, across = reach(last - 1, last)
        self.glow = self._light(
            corner - 0.7 * across, corner + 0.7 * up, 10,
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

    def _trace(self, corners, radii) -> None:
        """最初の辺（上の辺）の中央から右回りに、輪郭を細かい折れ線でたどる。"""
        points = [((corners[0][0] + corners[1][0]) / 2, corners[0][1],
                   0.0, -1.0, 0.0, -1.0)]
        order = [*range(1, len(corners)), 0]
        #: 角の丸み。2 番目の角から右回りで、矩形なら右上から。
        self.radii = tuple(radii[index] for index in order)
        for index in order:
            points += arc(corners[index], self._sides[index - 1],
                          self._sides[index], radii[index], _CORNER_STEPS,
                          _CORNER_POWER)
        points.append(points[0])
        self._path = points
        self._lengths = [0.0]
        for before, after in zip(points, points[1:]):
            self._lengths.append(self._lengths[-1] + math.hypot(
                after[0] - before[0], after[1] - before[1]))
        self.length = self._lengths[-1]
        # 角ごとの、始まりと終わりの距離。並びは radii と同じ。
        size = _CORNER_STEPS + 1
        self._corners = [
            (self._lengths[1 + size * index], self._lengths[size * (index + 1)])
            for index in range(len(corners))]

    def _stops(self) -> list:
        """輪郭に置く点の、上の辺の中央からの距離。

        角は細かく、まっすぐな辺は粗く置く。
        """
        stops = []
        coarse = self.length / _ALL_SIDE_POINTS
        before = self._corners[-1]
        place, spread = before[1] - self.length, before[1] - before[0]
        for start, end in self._corners:
            fine = min(spread, end - start) / _CORNER_POINTS
            side = start - place
            if side > 0:
                stops += [place, *(place + far for far in spaced(side, fine, max(
                    2.5 * fine, coarse, side / _SIDE_POINTS)))]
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
        size = _CORNER_STEPS + 1
        made = []
        for distance in distances:
            distance %= self.length
            index = min(bisect_right(self._lengths, distance),
                        len(self._path) - 1)
            start, end = self._lengths[index - 1], self._lengths[index]
            part = (distance - start) / (end - start) if end > start else 0.0
            x, y, nx, ny, ux, uy = (a + (b - a) * part for a, b in zip(
                self._path[index - 1], self._path[index]))
            long = math.hypot(nx, ny)
            nx, ny = nx / long, ny / long
            # この点を挟む 2 つの辺。横の辺（偶数番）と縦の辺が交互に並ぶ。
            after = (index - 1 + size - 1) // size
            level, upright = (self._spans[(after - back) % len(self._spans)]
                              for back in (after % 2, 1 - after % 2))
            # 辺の中央ほど外へ膨らませ、張りのある形にする。
            base = self._margin + sum(
                share * share * bow * max(0.0, 1 - ((at - middle) / half) ** 2)
                for share, at, (middle, half, bow, _part) in (
                    (ny, x, level), (nx, y, upright)))
            angle = _TAU * distance / self.length
            waves = tuple(value for wave in _WAVES for value in (
                math.cos(wave * angle), math.sin(wave * angle)))
            made.append((x, y, ux, uy, base, waves,
                         nx * upright[3], ny * level[3]))
        return tuple(made)


def _same_place(one, other) -> bool:
    """2 つの枠が同じか。原点をずらしたときの端数の違いは無視する。"""
    first, second = one.frame, other.frame
    return len(first) == len(second) and all(
        math.dist(a[:2], b[:2]) < 0.5 for a, b in zip(first, second))


def _holds(outline, x, y) -> bool:
    """点の並びで囲んだ形の中に、(x, y) があるか。"""
    inside = False
    for (x0, y0), (x1, y1) in zip(outline, (*outline[1:], outline[0])):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


class Body:
    """エリア 1 つの、今の揺れ。"""

    def __init__(self, panel, mode, rng, time=None, before=()):
        self.phases = tuple(rng.uniform(0, _TAU) for _ in range(5))
        self.modes = [0.0] * (2 * len(_WAVES))      # 波の高さ（cos, sin の順）
        self.speeds = [0.0] * (2 * len(_WAVES))
        self.back = -math.inf    # 割れた枠の形の泡が、膨らみ始める時刻
        self.size = 1.0          # 膨らむ途中の大きさの割合
        self.place(panel, mode, time, before)

    def place(self, panel, mode, time=None, before=()) -> None:
        """panel の所へ置く。time と before は Foam を参照。"""
        self.panel = panel
        self.shape = Foam(panel, time, before) \
            if mode == "bubble" and panel.bubbles else AreaShape(panel, mode)


class EffectSim:
    """全てのエリアの揺れを、実際の経過時間で進める。

    seed を渡すと毎回同じ動きになる（試験用）。firmness はゼリーの硬さで、
    FIRMNESS の範囲の数。途中で変えてもよい。
    """

    def __init__(self, mode, seed=None, firmness=USUAL_FIRMNESS):
        if mode not in MODES:
            raise ValueError(f"知らない演出です: {mode!r}")
        self.mode = mode
        self.time = 0.0
        self.firmness = firmness
        self.bodies: list[Body] = []
        self.bursts: list[Burst] = []
        self._rng = random.Random(seed)

    def update(self, panels) -> None:
        """エリアの一覧を差し替える。続きのエリアは揺れを引き継ぐ。

        増えた・動いた・大きさや中身が変わったエリアだけを揺らす。
        """
        panels = list(panels)
        bodies = []
        round_ones = [shape for body in self.bodies
                      if isinstance(body.shape, Foam) for shape in body.shape.shapes]
        for panel, body in zip(panels, self._match(panels)):
            if body is None:
                body = Body(panel, self.mode, self._rng, self.time, round_ones)
                self._push(body, (0.0, 0.0))
            else:
                old = body.panel
                if panel != old:
                    body.place(panel, self.mode, self.time, round_ones)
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
        self.bursts = []
        for body in self.bodies:
            body.place(body.panel.moved(dx, dy), self.mode)

    def _firm(self, most) -> float:
        """硬さから決まる倍率。most は、いちばん硬いときの値。"""
        low, high = FIRMNESS
        return most ** ((self.firmness - USUAL_FIRMNESS) * 2 / (high - low))

    def poke(self, x, y) -> bool:
        """(x, y) に触れる。泡は割れ、ゼリーは揺れる。何も無ければ False。

        重なっている所では、手前の物に触れる。
        """
        for body in reversed(self.bodies):
            panel = body.panel
            if isinstance(body.shape, Foam):
                left, top, right, bottom = panel.bounds
                if not (left <= x < right and top <= y < bottom):
                    continue
                for shape in reversed(body.shape.shapes):
                    now = shape.now(self.time)
                    if now is not None and math.dist(
                            (x, y), (now.x, now.y)) < now.radius:
                        self._burst(panel, now.outline(self.time), (x, y))
                        shape.pop(self.time)
                        return True
            elif body.size > 0:
                outline = self.outline(body)
                if not _holds(outline, x, y):
                    continue
                if self.mode == "jelly":
                    middle = body.shape.center
                    self._push(body, (middle[0] - x, middle[1] - y), _POKED)
                else:
                    self._burst(panel, outline, (x, y))
                    body.back, body.size = self.time + AWAY, 0.0
                return True
        return False

    def _burst(self, panel, outline, spot) -> None:
        self.bursts.append(Burst(outline, spot, panel.color, panel.bounds,
                                 panel.scale, self.time, self._rng))

    def _push(self, body, moved, power=1.0) -> None:
        """ゼリーを「ぷるん」と揺らす。moved は動いた向き、power は強さ。"""
        if self.mode != "jelly":
            return
        rng = self._rng
        distance = math.hypot(*moved)
        kick = body.shape.kick * power * self._firm(_FIRM_HEIGHT) \
            * self._firm(_FIRM_PACE)
        for index, (omega, share, _idle, _rate) in enumerate(_SPRINGS):
            speed = kick * share * omega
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
        self.bursts = [
            burst for burst in self.bursts if not burst.over(self.time)]
        if self.mode == "jelly":
            self._ring(dt)
            return
        for body in self.bodies:
            if body.size < 1:
                part = (self.time - body.back) / _REGROWING
                body.size = 1 - (1 - min(1.0, max(0.0, part))) ** 3

    def _ring(self, dt) -> None:
        """ばねの揺れを進める。式の解を使うので、刻み方で結果が変わらない。"""
        damping = _DAMPING * self._firm(_FIRM_DAMPING)
        for index, (omega, *_rest) in enumerate(_SPRINGS):
            omega *= self._firm(_FIRM_PACE)
            fade = damping * omega
            swing = omega * math.sqrt(1 - damping ** 2)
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
        idle *= self._firm(_FIRM_HEIGHT)
        for index, (_omega, _share, share, rate) in enumerate(_SPRINGS):
            phase = phases[index]
            # 強まったり弱まったりさせ、同じ揺れの繰り返しに見せない。
            size = idle * share * (0.7 + 0.3 * math.sin(0.47 * time + 3 * phase))
            heights[2 * index] += size * math.sin(rate * time + phase)
            heights[2 * index + 1] += size * math.sin(0.83 * rate * time + 2 * phase)
        # 大きく揺れるときは、波の全体を同じ割合で抑える。点ごとに限りで止める
        # だけでは、山の頂が平らになり、輪郭がごつごつする。
        total = sum(map(abs, heights))
        most = _MOST_WAVES * body.shape.outward
        if total:
            part = most * math.tanh(total / most) / total
            heights = [height * part for height in heights]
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
        if body.size < 1:
            # 割れた泡が、また膨らむ途中。
            size, (across, down) = body.size, body.shape.center
            return [(across + (x - across) * size, down + (y - down) * size)
                    for x, y in made]
        return made

    def outline(self, body, inset=0.0) -> list:
        """今の輪郭を、右回りの点の並びで返す。"""
        samples = body.shape.outline
        return self.points(body, samples, self.bend(body, samples), inset)
