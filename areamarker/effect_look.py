"""エリアの見た目。動かないエリアと、effect_sim の輪郭（泡・ゼリー）を描く。

丸い泡（bubble_sim.Foam）は、透けた中・虹色の縁・映り込む光を 1 つずつ描く。
泡・ゼリーの輪郭は動きに合わせて作り直すが、筆は色ごとに 1 度だけ作って使い
回す。色の変化は「中心が (0, 0)、半径が 1」の座標で決め、大きさには筆の変換で
合わせる。

アイコンはこの窓より手前にあり、隠れない。アイコンの名前の文字と背景が
読めるよう、泡は薄い膜に、ゼリーは半透明にとどめる。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

from . import render as _render
from .bubble_sim import BubbleShape, Foam
from .d2d import Ellipse, Matrix, Point
from .frames import rounded

#: 動かない枠の輪郭。毎コマ同じ形なので、作った物を使い回す。
_outline = lru_cache(maxsize=512)(rounded)

_WHITE = (1.0, 1.0, 1.0)
_UNIT_CIRCLE = Ellipse(Point(0, 0), 1, 1)

# 泡の縁に出る虹色。エリアの色を混ぜて使う。
_RAINBOW = ((1.0, 1.0, 1.0), (0.45, 0.88, 1.0), (0.78, 0.58, 1.0),
            (1.0, 0.64, 0.82), (1.0, 0.92, 0.60), (0.55, 1.0, 0.82),
            (1.0, 1.0, 1.0))

#: 泡の形を作り直す揺れの幅（細かさ 1 のときの画素）と、1 コマに作り直す数。
_SEEN, _MOST_MADE = 0.15, 24


def _tint(color, toward, amount):
    """color を toward へ amount（0〜1）だけ近づけた色。"""
    return tuple(c + (t - c) * amount for c, t in zip(color, toward))


def _unit(color):
    return tuple(channel / 255 for channel in color)


@dataclass(frozen=True)
class AreaStyle:
    """設定から決まる、塗りと縁の強さ。

    fill は塗りの濃さの倍率で、設定が無いときの濃さを 1 とする（0 は塗らない）。
    border は縁の不透明度（0〜1。0 は描かない）。radius は、動かない枠の角の丸み。
    """

    fill: float
    border: float
    border_width: float
    border_color: tuple | None
    radius: int = 0

    @property
    def visible(self) -> bool:
        """塗りと縁の、どちらかでも描くか。"""
        return self.fill > 0 or self.border > 0

    @classmethod
    def from_config(cls, config=None) -> "AreaStyle":
        """既定値と「無ければ」の規則は、静止画の壁紙と同じにする。"""
        cfg = {**_render.DEFAULT_CONFIG, **(config or {})}
        usual = _render.DEFAULT_CONFIG["fill_alpha"]
        fill = _render._percent_alpha(cfg["area_opacity"], cfg["fill_alpha"])
        border = _render._percent_alpha(
            cfg["border_opacity"], cfg["outline_alpha"])
        width = cfg["border_width"]
        if width is None:
            width = cfg["outline_width"]
        color = _render._parse_color(cfg["border_color"], None)
        return cls(
            fill=fill / usual if cfg["fill_enabled"] else 0.0,
            border=border / 255 if cfg["border_enabled"] and width > 0 else 0.0,
            border_width=float(width),
            border_color=color and color[:3],
            radius=_render.corner_radius(cfg))


class StillLook:
    """動かないエリアを、壁紙のファイルと同じ見た目の枠で描く。"""

    def __init__(self, surface, style):
        self._surface = surface
        self._style = style
        self._brushes = {}

    def _brush(self, color, opacity):
        if color not in self._brushes:
            self._brushes[color] = self._surface.solid_brush((*_unit(color), 1))
        self._surface.fade_brush(self._brushes[color], opacity)
        return self._brushes[color]

    def draw(self, panel, opacity=1.0) -> None:
        """panel 1 つを描く。opacity は、現れたり消えたりする途中の濃さ。"""
        style, usual = self._style, _render.DEFAULT_CONFIG
        radius = style.radius * max(1.0, panel.scale)
        if style.fill > 0:
            alpha = min(1.0, usual["fill_alpha"] / 255 * style.fill)
            self._shape(panel, radius, 0.0,
                        self._brush(panel.color, alpha * opacity))
        if style.border > 0:
            # 線は中心から両側へ太るので、枠の外へ出ないよう内側へ寄せる。
            self._shape(panel, radius, style.border_width / 2,
                        self._brush(style.border_color or panel.color,
                                    style.border * opacity), style.border_width)

    def _shape(self, panel, radius, inset, brush, width=None) -> None:
        """枠を inset だけ内側へ寄せて描く。width があれば線、無ければ塗り。"""
        surface, (left, top, right, bottom) = self._surface, panel.rect
        if len(panel.frame) == 4:
            radius = min(radius, (right - left) / 2, (bottom - top) / 2)
            surface.rounded_rect(
                (left + inset, top + inset, right - inset, bottom - inset),
                max(0.0, radius - inset), brush, width)
            return
        path = surface.closed_curve(
            _outline(panel.edges, radius, inset), sharp=radius <= 0)
        try:
            if width is None:
                surface.fill_shape(path, brush)
            else:
                surface.draw_shape(path, brush, width)
        finally:
            surface.release_shape(path)


@dataclass(frozen=True)
class _Drawn:
    """丸い泡 1 つを描く形。面に覚えさせ、次のコマでも使う。

    shape は形を作ったときの大きさの泡（まだ見えなければ None）で、waves は
    そのときの波の高さ。paths は（膜, 縁, 内側の帯, 左上の光, 右下の光）で、
    描かない物は None。spot は光の点の場所（無ければ空）。
    """

    shape: BubbleShape | None
    waves: tuple = ()
    paths: tuple = ()
    spot: tuple = ()


class EffectLook:
    """面 1 つの上で、泡・ゼリーを描く筆の一式。

    面が作り直されたら筆も使えなくなるので、このクラスごと作り直す。
    """

    def __init__(self, surface, mode, style):
        self._surface = surface
        self._mode = mode
        self._style = style
        self._brushes = {}
        self._films = {}
        self._drops = {}         # 割れた泡の色 -> (しずく, 膜) の筆
        self._drawn = {}         # bubble_sim.BubbleShape -> _Drawn
        self._glint = surface.radial_brush(
            ((0, (*_WHITE, 0.95)), (0.45, (*_WHITE, 0.60)), (1, (*_WHITE, 0))))
        self._shine = surface.solid_brush(
            (*_WHITE, 0.70 if mode == "bubble" else 0.62))
        self._glow = surface.solid_brush((*_WHITE, 0.26))

    # -- 筆 ---------------------------------------------------------------

    def _fill_stops(self, stops):
        """塗りの濃さの設定を掛けた、色の並び。"""
        return [(at, (*color, min(0.95, alpha * self._style.fill)))
                for at, color, alpha in stops]

    def _brushes_of(self, color):
        """(塗り, 縁の内側の影, 縁) の筆。色ごとに最初の 1 度だけ作る。"""
        made = self._brushes.get(color)
        if made is None:
            make = self._bubble_brushes if self._mode == "bubble" \
                else self._jelly_brushes
            made = self._brushes[color] = make(_unit(color))
        return made

    def _bubble_brushes(self, color):
        """石けん膜: 中は透け、縁へ向かって色が付く。"""
        surface, style = self._surface, self._style
        light = _tint(color, _WHITE, 0.45)
        film = surface.radial_brush(self._fill_stops((
            (0.00, light, 0.05), (0.55, color, 0.09),
            (0.80, color, 0.15), (1.00, light, 0.30))))
        edge = surface.solid_brush((*color, min(0.6, 0.09 * style.fill)))
        last = len(_RAINBOW) - 1

        def rainbow(alpha):
            return surface.linear_brush(
                [(index / last, (*_tint(hue, color, 0.45), alpha))
                 for index, hue in enumerate(_RAINBOW)], (-1, -1), (1, 1))

        rim = rainbow(style.border) if style.border_color is None \
            else surface.solid_brush((*_unit(style.border_color), style.border))
        return film, edge, rim, rainbow(0.75 * style.border)

    def _film_of(self, color):
        """丸い泡の中。膜を斜めに見通す縁ほど、色が濃く見える。"""
        if color not in self._films:
            paint = _unit(color)
            light = _tint(paint, _WHITE, 0.40)
            self._films[color] = self._surface.radial_brush(self._fill_stops((
                (0.00, light, 0.06), (0.50, paint, 0.10), (0.78, paint, 0.18),
                (0.92, light, 0.32), (1.00, light, 0.50))))
        return self._films[color]

    def _jelly_brushes(self, color):
        """半透明の固まり: 左上が明るく、右下と縁へ向かって濃くなる。"""
        surface, style = self._surface, self._style
        deep = tuple(channel * 0.55 for channel in color)
        gel = surface.linear_brush(self._fill_stops((
            (0.0, _tint(color, _WHITE, 0.40), 0.36), (0.45, color, 0.42),
            (1.0, _tint(color, deep, 0.45), 0.54))), (-0.8, -1), (0.8, 1))
        edge = surface.solid_brush((*deep, min(0.6, 0.12 * style.fill)))
        border = _tint(color, _WHITE, 0.15) if style.border_color is None \
            else _unit(style.border_color)
        return gel, edge, surface.solid_brush((*border, style.border)), None

    # -- 描画 -------------------------------------------------------------

    def draw(self, sim) -> None:
        """今の輪郭を全て描く。begin() と end() の間で呼ぶ。"""
        if not self._style.visible:
            return               # 塗りも枠も無しなら、静止画と同じく描かない
        self._surface.transform()
        self._refresh([shape for body in sim.bodies if isinstance(body.shape, Foam)
                       for shape in body.shape.shapes], sim.time)
        for body in sim.bodies:
            if isinstance(body.shape, Foam):
                self._draw_foam(sim, body)
            elif body.size > 0:
                self._draw_body(sim, body)
        for burst in sim.bursts:
            self._draw_burst(burst, sim.time)
        self._surface.transform()

    def _place(self, brush, shape, degrees=0.0) -> None:
        """単位の座標で決めた筆を、エリアの大きさに合わせる。"""
        angle = math.radians(degrees)
        cos, sin = math.cos(angle), math.sin(angle)
        # 角まで色の変化が続くよう、矩形より少し大きく広げる。
        wide, high = (1.15 * half for half in shape.half)
        self._surface.place_brush(brush, Matrix(
            cos * wide, sin * high, -sin * wide, cos * high, *shape.center))

    # -- 丸い泡 -----------------------------------------------------------

    def _refresh(self, shapes, time) -> None:
        """泡の形を、今の揺れに合わせて作り直す。

        形を作るのは手間が掛かり、泡の揺れはゆっくりなので、目に見えるだけ
        動いた泡だけを、大きく動いた物から順に作り直す。
        """
        for shape in self._drawn.keys() - set(shapes):
            self._forget(shape)
        due = []
        for index, shape in enumerate(shapes):
            drawn = self._drawn.get(shape)
            radius = shape.size_at(time)[2]
            if drawn is None:
                far = math.inf
            elif drawn.shape is shape and radius == shape.radius:
                far = sum(abs(new - old) for new, old in zip(
                    shape.waves(time), drawn.waves)) / shape.scale
            else:
                # 割れたか、膨らむ途中。膨らみきったら、揺れを付けるために
                # 必ず作り直す。
                far = max(_SEEN if radius == shape.radius else 0.0, abs(
                    radius - (drawn.shape.radius if drawn.shape else 0.0)))
            if far >= _SEEN:
                due.append((-far, index))
        for order, (far, index) in enumerate(sorted(due)):
            if order < _MOST_MADE or far == -math.inf:
                shape = shapes[index]
                now = shape.now(time)
                self._forget(shape)
                self._drawn[shape] = _Drawn(None) if now is None \
                    else self._shape_bubble(now, now.waves(time))

    def _forget(self, shape) -> None:
        drawn = self._drawn.pop(shape, None)
        for path in drawn.paths if drawn is not None else ():
            if path is not None:
                self._surface.discard(path)

    def _shape_bubble(self, shape, waves) -> _Drawn:
        """泡 1 つを描く形を作る。"""
        style, scale, radius = self._style, shape.scale, shape.radius
        width = min(style.border_width, 0.3 * radius) if style.border > 0 else 0.0

        def ring(near, far=None):
            """縁から near だけ寄せた線の内側。far を渡すと、far までの帯。"""
            lines = [shape.points(shape.samples, waves, inset)
                     for inset in (near, far) if inset is not None]
            return self._surface.closed_curve(*lines, keep=True)

        def crescent(samples, thick):
            """縁に沿った、両端の細い三日月形の光。"""
            if not samples:
                return None
            last = len(samples) - 1
            outer = shape.points(samples, waves, depth)
            inner = shape.points(samples, waves, [
                depth + thick * math.sin(math.pi * index / last)
                for index in range(last + 1)])
            return self._surface.closed_curve(outer + inner[-2:0:-1], keep=True)

        depth = width + 0.05 * radius
        rainbow = width and style.border_color is None \
            and width + 3 * scale < 0.3 * radius
        return _Drawn(shape, waves, (
            ring(0.0) if style.fill > 0 else None,
            ring(0.0, width) if width else None,
            # 縁の内側に、色のずれた細い帯をもう 1 本重ねる。
            ring(width + 1.2 * scale, width + 2.8 * scale)
            if rainbow else None,
            crescent(shape.shine, min(0.085 * radius, 9 * scale)),
            crescent(shape.glow, min(0.06 * radius, 7 * scale))),
            tuple(shape.points(shape.spot, waves, depth + 0.05 * radius)))

    def _draw_foam(self, sim, body) -> None:
        """丸い泡の集まり。画面の外へ出る泡は、画面の端で切れて見える。"""
        surface, foam = self._surface, body.shape
        if foam.beyond:
            left, top, right, bottom = foam.bounds
            surface.push_clip(left, top, right - left, bottom - top)
            surface.transform()
        for index, shape in enumerate(foam.shapes):
            drawn = self._drawn[shape]
            if drawn.shape is not None:
                # 膜の色の向きを、泡ごとに違う所から、ゆっくり回す。
                self._draw_bubble(drawn, body.panel.color, 40 * math.sin(
                    0.31 * sim.time + body.phases[0] + 1.7 * index))
        if foam.beyond:
            surface.pop_clip()

    def _draw_bubble(self, drawn, color, turn) -> None:
        """泡 1 つ。turn は膜の色の向き（度）。"""
        surface, shape, radius = self._surface, drawn.shape, drawn.shape.radius
        film, rim, ring, shine, glow = drawn.paths

        def place(brush, degrees=0.0):
            angle = math.radians(degrees)
            cos, sin = radius * math.cos(angle), radius * math.sin(angle)
            surface.place_brush(brush, Matrix(
                cos, sin, -sin, cos, shape.x, shape.y))
            return brush

        if film is not None:
            surface.fill_shape(film, place(self._film_of(color)))
        if rim is not None:
            _film, _edge, border, inner = self._brushes_of(color)
            if self._style.border_color is None:
                place(border, turn)
            surface.fill_shape(rim, border)
            if ring is not None:
                surface.fill_shape(ring, place(inner, turn + 90))
        if shine is not None:
            surface.fill_shape(shine, self._shine)
        if glow is not None:
            surface.fill_shape(glow, self._glow)
        for x, y in drawn.spot:
            size = min(0.055 * radius, 5 * shape.scale)
            surface.transform(Matrix(size, 0, 0, size, x, y))
            surface.fill_ellipse(_UNIT_CIRCLE, self._glint)
            surface.transform()

    def _draw_burst(self, burst, time) -> None:
        """割れた泡。縮んでいく膜と、飛び散るしずく。"""
        surface, style, scale = self._surface, self._style, burst.scale
        left, top, right, bottom = burst.clip
        color = burst.color if style.border_color is None else style.border_color
        if color not in self._drops:
            paint = _unit(color)
            self._drops[color] = (
                surface.solid_brush((*_tint(paint, _WHITE, 0.55), 0.85)),
                surface.solid_brush((*_tint(paint, _WHITE, 0.25), 0.26)))
        drop, film = self._drops[color]
        surface.push_clip(left, top, right - left, bottom - top)
        surface.transform()
        for width, brush in ((None, film), (2.5 * scale, drop)):
            rest = burst.film(time, width)
            if rest is not None:
                path = surface.closed_curve(*rest, sharp=True)
                try:
                    surface.fill_shape(path, brush)
                finally:
                    surface.release_shape(path)
        for x, y, size in burst.drops(time):
            surface.transform(Matrix(size, 0, 0, size, x, y))
            surface.fill_ellipse(_UNIT_CIRCLE, drop)
        surface.transform()
        surface.pop_clip()

    # -- 枠の形の泡とゼリー -----------------------------------------------

    def _draw_body(self, sim, body) -> None:
        surface, style, shape = self._surface, self._style, body.shape
        scale = body.panel.scale
        fill, edge, rim, ring = self._brushes_of(body.panel.color)
        samples = shape.outline
        bend = sim.bend(body, samples)

        def curve(inset, strokes, filled=None):
            inset = min(inset, shape.deepest)
            path = surface.closed_curve(sim.points(body, samples, bend, inset))
            try:
                if filled is not None:
                    surface.fill_shape(path, filled)
                for brush, width in strokes:
                    surface.draw_shape(path, brush, width)
            finally:
                surface.release_shape(path)

        # 膜の色の向きを、ゆっくり回す。
        turn = 40 * math.sin(0.31 * sim.time + body.phases[0])
        width = style.border_width if style.border > 0 else 0.0
        strokes = []
        if style.fill > 0:
            self._place(fill, shape)
        if style.border > 0:
            strokes.append((rim, width))
            if ring is not None and style.border_color is None:
                self._place(rim, shape, turn)
        curve(width / 2, strokes, fill if style.fill > 0 else None)
        if style.fill > 0:
            # 太さの違う線を重ね、縁へ向かって濃くなる影にする。
            soft = min((5 if self._mode == "bubble" else 7) * scale,
                       0.08 * shape.short)
            curve(width + soft, [
                (edge, part * soft) for part in (2.0, 1.4, 0.8)])
        if style.border > 0 and ring is not None:
            self._place(ring, shape, turn + 90)
            curve(width + 1.2 * scale, ((ring, 1.4 * scale),))
        self._draw_light(sim, body, width)

    def _draw_light(self, sim, body, border) -> None:
        """左上の光の筋と点、右下の照り返し。輪郭と一緒に揺れる。"""
        shape, scale = body.shape, body.panel.scale
        size = min(1.0, shape.short / (90 * scale)) * scale
        bubble = self._mode == "bubble"
        depth = border + (3.5 if bubble else 4.5) * size
        self._crescent(sim, body, shape.shine, depth,
                       (4.5 if bubble else 8.0) * size, self._shine)
        self._crescent(sim, body, shape.glow, depth,
                       (3.0 if bubble else 6.0) * size, self._glow)
        # 光の点は、角の筋のすぐ内側に置く。
        (x, y), = sim.points(body, shape.spot, sim.bend(body, shape.spot),
                             depth + (13 if bubble else 17) * size)
        self._surface.transform(Matrix(
            7 * size, -4 * size, 3 * size, 5 * size, x, y))
        self._surface.fill_ellipse(_UNIT_CIRCLE, self._glint)
        self._surface.transform()

    def _crescent(self, sim, body, samples, depth, thick, brush) -> None:
        """輪郭に沿った、両端の細い三日月形の光。"""
        bend = sim.bend(body, samples)
        last = len(samples) - 1
        outer = sim.points(body, samples, bend, depth)
        inner = sim.points(body, samples, bend, [
            depth + thick * math.sin(math.pi * index / last)
            for index in range(last + 1)])
        # 両端の点は重なるので、片方だけを使う。
        path = self._surface.closed_curve(outer + inner[-2:0:-1])
        try:
            self._surface.fill_shape(path, brush)
        finally:
            self._surface.release_shape(path)
