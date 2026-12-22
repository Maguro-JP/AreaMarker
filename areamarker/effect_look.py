"""泡・ゼリーの見た目。effect_sim の今の状態を、d2d の面へ描く。

どの体も「中心が (0, 0)、半径が 1」の座標で描き、位置と大きさは座標の変換で
合わせる。筆は色ごとに 1 度だけ作れば済み、画面の解像度が変わっても見た目は
変わらない。
"""
from __future__ import annotations

import math

from .d2d import Ellipse, Matrix, Point

_WHITE = (1.0, 1.0, 1.0)


def _tint(color, toward, amount):
    """color を toward へ amount（0〜1）だけ近づけた色。"""
    return tuple(c + (t - c) * amount for c, t in zip(color, toward))


def _unit(color):
    return tuple(channel / 255 for channel in color)


def placed(x, y, scale_x, scale_y, degrees=0.0):
    """単位の円を (x, y) へ置く変換。先に傾け、次に拡大する。"""
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return Matrix(cos * scale_x, sin * scale_y, -sin * scale_x, cos * scale_y, x, y)


_UNIT_CIRCLE = Ellipse(Point(0, 0), 1, 1)


class EffectLook:
    """面 1 つの上で、泡・ゼリーを描く筆の一式。

    origin は、sim の (0, 0) を置く面の上の位置（モニターの左上）。
    """

    def __init__(self, surface, sim, origin=(0, 0)):
        self._surface = surface
        self._left, self._top = origin
        self._mode = sim.mode
        self._generation = None
        self._colors = sorted({body.color for body in sim.bodies})
        self._sheen = {}
        self._prepare()

    def _prepare(self) -> None:
        """筆を作る。面が作り直されたら、筆も作り直す。"""
        surface = self._surface
        self._generation = surface.generation
        make = self._bubble_brushes if self._mode == "bubble" else self._jelly_brushes
        self._brushes = {
            color: make(_unit(color), _unit(self._colors[index - 1]))
            for index, color in enumerate(self._colors)
        }
        # 光の反射は色によらない。
        self._glint = surface.radial_brush(
            ((0, (*_WHITE, 0.92)), (0.45, (*_WHITE, 0.55)), (1, (*_WHITE, 0))))
        self._glow = surface.radial_brush(
            ((0, (*_WHITE, 0.34)), (0.6, (*_WHITE, 0.12)), (1, (*_WHITE, 0))))
        self._shadow = surface.radial_brush(
            ((0, (0, 0, 0, 0.30)), (0.72, (0, 0, 0, 0.22)), (1, (0, 0, 0, 0))))

    def _bubble_brushes(self, color, partner):
        """石けん膜: 中は透け、縁へ向かって色が付く。縁の色は場所で変わる。"""
        surface = self._surface
        light = _tint(color, _WHITE, 0.45)
        film = surface.radial_brush((
            (0.00, (*light, 0.05)),
            (0.55, (*color, 0.08)),
            (0.82, (*color, 0.22)),
            (0.94, (*light, 0.48)),
            (1.00, (*light, 0.30)),
        ))
        rim = surface.linear_brush((
            (0.0, (*_WHITE, 0.95)),
            (0.35, (*light, 0.80)),
            (0.7, (*_tint(partner, _WHITE, 0.25), 0.70)),
            (1.0, (*_WHITE, 0.85)),
        ), (-0.7, -0.75), (0.7, 0.75))
        return film, rim

    def _jelly_brushes(self, color, _partner):
        """半透明の固まり: 左上が明るく、縁へ向かって濃くなる。"""
        surface = self._surface
        deep = tuple(channel * 0.62 for channel in color)
        body = surface.radial_brush((
            (0.00, (*_tint(color, _WHITE, 0.55), 0.90)),
            (0.45, (*_tint(color, _WHITE, 0.12), 0.88)),
            (0.85, (*_tint(color, deep, 0.55), 0.90)),
            (1.00, (*deep, 0.94)),
        ), radius=(1.12, 1.12), offset=(-0.34, -0.42))
        rim = surface.linear_brush((
            (0.0, (*_WHITE, 0.75)),
            (0.5, (*_tint(color, _WHITE, 0.35), 0.35)),
            (1.0, (*_tint(color, _WHITE, 0.55), 0.60)),
        ), (-0.6, -0.8), (0.5, 0.85))
        return body, rim

    def draw(self, sim) -> None:
        """今の状態の体を全て描く。begin() と end() の間で呼ぶ。"""
        if self._generation != self._surface.generation:
            self._prepare()
        if self._mode == "bubble":
            for body in sim.bodies:
                self._draw_bubble(sim, body)
        else:
            # 影を先に全て描き、隣の体の上に影が落ちないようにする。
            for body in sim.bodies:
                self._draw_shadow(body)
            for body in sim.bodies:
                self._draw_jelly(sim, body)
        self._surface.transform()

    def _spot(self, body, x, y, width, height, degrees, brush) -> None:
        """体の (x, y) に、傾いた楕円の光を置く（長さは半径が 1）。"""
        radius = body.radius
        angle = math.radians(degrees)
        cos, sin = math.cos(angle) * radius, math.sin(angle) * radius
        self._surface.transform(Matrix(
            cos * width, sin * width, -sin * height, cos * height,
            self._left + body.x + x * radius, self._top + body.y + y * radius))
        self._surface.fill_ellipse(_UNIT_CIRCLE, brush)

    def _draw_bubble(self, sim, body) -> None:
        surface = self._surface
        film, rim = self._brushes[body.color]
        radius_x, radius_y = sim.axes(body)
        # 膜の色の向きを、ゆっくり回す。
        turn = 14 * math.sin(0.35 * sim.time + body.phase)
        surface.transform(placed(
            self._left + body.x, self._top + body.y, radius_x, radius_y, turn))
        surface.fill_ellipse(_UNIT_CIRCLE, film)
        line = 0.012 + 1.1 / body.radius
        inner = 1 - line / 2
        surface.draw_ellipse(Ellipse(Point(0, 0), inner, inner), rim, line)
        self._spot(body, -0.42, -0.50, 0.27, 0.13, -42, self._glint)
        self._spot(body, 0.46, 0.52, 0.20, 0.09, -42, self._glow)

    def _draw_shadow(self, body) -> None:
        self._spot(body, 0.05, 0.16, 1.10, 1.06, 0, self._shadow)

    def _draw_jelly(self, sim, body) -> None:
        surface = self._surface
        fill, rim = self._brushes[body.color]
        radius = body.radius
        points = [((x - body.x) / radius, (y - body.y) / radius)
                  for x, y in sim.outline(body, 24)]
        shape = surface.closed_curve(points)
        try:
            surface.transform(Matrix(
                radius, 0, 0, radius,
                self._left + body.x, self._top + body.y))
            surface.fill_shape(shape, fill)
            surface.draw_shape(shape, rim, 0.018 + 0.9 / radius)
        finally:
            surface.release_shape(shape)
        # 形の揺れに合わせて、光の位置も少し動かす。
        wobble_x, wobble_y = sim.harmonics(body)[:2]
        self._spot(body, -0.30 + 0.6 * wobble_x, -0.52 - 0.8 * wobble_x,
                   0.40, 0.18, -24 + 40 * wobble_y, self._glint)
        self._spot(body, 0.12, 0.50 + 0.6 * wobble_x, 0.52, 0.30, -12, self._glow)
