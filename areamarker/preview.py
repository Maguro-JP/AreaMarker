"""設定の画面に出す、動く見本。小さなデスクトップを 1 コマずつ画像にする。

デスクトップの表示と同じ部品（area_layer・EffectScene・EffectLook・EffectSim・
StillLook）で描き、Direct2D の面の代わりに、同じ呼び出し口を持つ Canvas へ
描かせる。まねた絵ではないので、見た目を変えれば見本も一緒に変わる。
Windows の API は、利用者の壁紙を読むときにだけ使い、設定は変えない。

- Preview … 動く見本。configure() で設定を渡し、frame() で 1 コマを受け取る
- thumbnail … 見た目を選ぶカードに載せる、動かない小さな絵
- Canvas … d2d.Surface と同じ呼び出し口で、Pillow の画像へ描く面

見本の中の座標は、縦 1080 画素の画面の一部を切り取った物とみなす。名前の
文字が読める大きさになるよう、画面の全体ではなく VIEW の広さだけを映す。
"""
from __future__ import annotations

import json
import logging
import math
import random
import threading
import time
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageOps

from . import config as _config
from . import wallpaper as _wallpaper
from .animated_effects import (
    AreaLayer, EffectScene, LayerPainter, Picture, ScreenLayout, area_layer,
)
from .areas import DEFAULT_AREAS, area_for_kind
from .d2d import IDENTITY
from .grouping import normalize_grouping, normalize_groups
from .monitors import Monitor, list_monitors
from .positions import areas_from_positions
from .scan import (
    KIND_APP, KIND_ARCHIVE, KIND_DOCUMENT, KIND_FOLDER, KIND_IMAGE, KIND_OTHER,
)

__all__ = ["Preview", "thumbnail", "ARRANGEMENTS", "THUMBNAIL_LOOKS"]

logger = logging.getLogger(__name__)

#: 見本に映す広さ（デスクトップの画素）。縦横比が違うときは、足りない側を広げる。
VIEW = (800, 450)
#: カードの絵に映す広さ。エリア 1 つが入る。
_CARD_VIEW = (356, 200)
_TASKBAR = 40

#: アイコンの升目と、絵と名前を囲む矩形の大きさ。本物のデスクトップの、表示の
#: 拡大率が 100% で、名前が 1 行のときに合わせる。
_CELL, _BOX = (78, 98), (78, 70)


def _placed(left, top, rows) -> tuple:
    """升目の図からアイコンの並び (名前, 種類, 左, 上) を作る。"""
    return tuple((name, _KINDS[kind], left + _CELL[0] * column, top + _CELL[1] * row)
                 for row, line in enumerate(rows)
                 for column, (name, kind) in enumerate(zip(line[::2], line[1::2]))
                 if name != ".")


_KINDS = {"p": KIND_APP, "d": KIND_DOCUMENT, "i": KIND_IMAGE,
          "f": KIND_FOLDER, "z": KIND_ARCHIVE, "o": KIND_OTHER}
#: 並べるアイコン。1 つは「名前と種類」の 2 文字で、「..」は空いた升目。
#: 近い物どうしが 1 つのエリアになる。
_ICONS = _placed(52, 46, (
    "apbp....edfdgd..", "cpdp............", "............hiii"))
#: 残りの 3 種類のエリアを見せるときのアイコン。
_MORE_ICONS = _placed(52, 46, (
    "afbf....ezfzgz..", "cfdf............", "............hoio"))
#: まとめ方の違いが見える並び。横・縦・斜めの隣と、1 マス空いた物、L 字に
#: 並んだ物がある。
_GROUP_ICONS = _placed(52, 40, (
    "apbp......ei....", "....cpdd..fi..gf", "io..........jfhf"))
#: 見本で、登録したグループに入っていることにするアイコン。本物の名前は
#: 見本に無いので、上から順のグループに、この組を割り当てる。最初の組には、
#: 離れた物と L 字の並びがあり、枠の形と付け方の違いが見える。
_GROUP_MEMBERS = (("f", "g", "h", "j"), ("a", "b"), ("c", "d"), ("e",), ("i",))
#: 見本に出せるグループの数。
SAMPLE_GROUPS = len(_GROUP_MEMBERS)
#: 見本の並び。icons と more はアイコンを囲むふだんのエリアで、載る種類が違う。
#: group は、まとめ方と登録したグループの違いが見える並び。
#: list は、アイコンの場所を使わず種類別に並べ、中身の一覧も描く。
ARRANGEMENTS = ("icons", "more", "group", "list")
#: list に並べるエリア: (種類, 中の物の名前)。
_LISTED = ((KIND_APP, ("ゲーム", "表計算", "地図", "音楽")),
           (KIND_DOCUMENT, ("日記", "見積もり", "予定表")),
           (KIND_IMAGE, ("海", "山の朝")))
#: list の文字の大きさ。縮めた見本でも 12px 以上になるようにする。
_LISTED_TEXT = {"title_size": 26, "item_size": 21}
_CARD_ICONS = _placed(100, 58, ("apbp",))

#: カードにできる見た目。config.MONITOR_MODES のうち、inherit 以外。
THUMBNAIL_LOOKS = tuple(
    mode for mode in _config.MONITOR_MODES if mode != "inherit")

_INK, _PAPER = (17, 18, 21), (236, 233, 227)
_ORANGE, _RED, _GRAY = (255, 122, 26), (214, 48, 36), (92, 95, 102)

#: 縁をなめらかにするため、形を何倍の細かさで描いてから縮めるか。
_FINE = 4
#: Image.radial_gradient の絵で、中心から縁の中央まで（半径 1）の値。
_EDGE = Image.radial_gradient("L").getpixel((0, 128))
#: 動画の最初のコマを待つ時間の上限（秒）。
_VIDEO_WAIT = 20.0
#: 写真のフォルダの名前が変わらなくなってから、中を調べ始めるまでの秒数。
_FOLDER_PAUSE = 0.5


# ---------------------------------------------------------------------------
# 描画の面
# ---------------------------------------------------------------------------

def _joined(first, second) -> tuple:
    """first のあとに second を行う変換を、(a, b, c, d, e, f) で返す。"""
    a, b, c, d, e, f = first
    p, q, r, s, t, u = second
    return (a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s,
            e * p + f * r + t, e * q + f * s + u)


def _parts(matrix) -> tuple:
    return tuple(getattr(matrix, name) for name in "abcdef")


def _ramp(stops, last=255) -> list:
    """色の並びを 256 段の RGBA にする。位置 1 は last 段目で、先は同じ色。"""
    made = []
    for step in range(256):
        at = min(1.0, step / last)
        left = max((s for s in stops if s[0] <= at),
                   key=lambda s: s[0], default=stops[0])
        right = min((s for s in stops if s[0] >= at),
                    key=lambda s: s[0], default=stops[-1])
        part = (at - left[0]) / (right[0] - left[0]) \
            if right[0] > left[0] else 0.0
        made.append(tuple(round(255 * (one + (other - one) * part))
                          for one, other in zip(left[1], right[1])))
    return made


class _Solid:
    """1 色の筆。"""

    def __init__(self, color):
        self.color = tuple(round(255 * value) for value in color[:3])
        self.alpha = color[3]
        self.opacity = 1.0


class _Gradient:
    """色が変わる筆。texture の画素は、texture_matrix で筆の座標から決まる。"""

    def __init__(self, texture, texture_matrix):
        self.texture = texture
        self.texture_matrix = texture_matrix
        self.matrix = _parts(IDENTITY)
        self.opacity = 1.0

    def paint(self, box, world) -> Image.Image:
        """面の box の範囲を塗る RGBA 画像。world は図形にも効く変換。"""
        a, b, c, d, e, f = _joined(self.matrix, world)
        size = a * d - b * c
        back = (d / size, -b / size, -c / size, a / size,
                (c * f - d * e) / size, (b * e - a * f) / size)
        a, b, c, d, e, f = _joined(back, self.texture_matrix)
        left, top, right, bottom = box
        return self.texture.transform(
            (right - left, bottom - top), Image.Transform.AFFINE,
            (a, c, e + a * left + c * top, b, d, f + b * left + d * top),
            Image.Resampling.NEAREST)


class _Curve:
    """面の画素で表した閉じた形。線の太さの分だけ広げた形も作る。

    hole は、中をくり抜く形の点。sharp は、角のある折れ線か。
    """

    def __init__(self, points, hole=None, sharp=False):
        self.points = points
        self.hole = hole
        self._sharp = sharp
        self._sides = None

    def widened(self, half) -> tuple:
        """線の外側と内側の輪郭。half は太さの半分。"""
        points = self.points
        if self._sides is None:
            area, sides = 0.0, []
            (bx, by), (x, y) = points[-2], points[-1]
            for nx, ny in points:
                area += x * ny - nx * y
                if self._sharp:
                    # 角では、両側の辺を同じだけ動かした線の、交わる所へ寄せる。
                    (ax, ay), (cx, cy) = (
                        (dx / math.hypot(dx, dy), dy / math.hypot(dx, dy))
                        for dx, dy in ((x - bx, y - by), (nx - x, ny - y)))
                    size = 1 + ax * cx + ay * cy
                    dx, dy = ax + cx, ay + cy
                else:
                    dx, dy = nx - bx, ny - by
                    size = math.hypot(dx, dy) or 1.0
                sides.append((dy / size, -dx / size))
                bx, by, x, y = x, y, nx, ny
            sides.append(sides.pop(0))
            sign = 1 if area > 0 else -1
            self._sides = [(sign * x, sign * y) for x, y in sides]
        return tuple(
            [(x + nx * reach, y + ny * reach)
             for (x, y), (nx, ny) in zip(points, self._sides)]
            for reach in (half, -half))


class _Bitmap:
    """面へ渡された画像。大きさごとに縮めた物を覚えておく。"""

    def __init__(self, image):
        self.image = image
        self._scaled = {}

    def scaled(self, size, box=None) -> Image.Image:
        key = size, box
        if key not in self._scaled:
            whole = (0, 0, *self.image.size)
            self._scaled[key] = self.image \
                if size == self.image.size and box in (None, whole) \
                else self.image.resize(size, Image.Resampling.LANCZOS, box)
        return self._scaled[key]


class Canvas:
    """d2d.Surface と同じ呼び出し口で、Pillow の画像へ描く面。

    size は画像の画素数、zoom は見本の座標を画像の画素へ直す倍率、fine は
    縁をなめらかにする細かさ（_FINE を参照）。
    映すのは 1 画面だけなので、切り抜きは面の全体とみなす。
    """

    generation = 1

    def __init__(self, size, zoom, fine=_FINE):
        self.size = size
        self.image = None
        self._fine = fine
        self._zoom = (zoom, 0.0, 0.0, zoom, 0.0, 0.0)
        self._world = self._zoom

    # -- 筆・画像・形 -----------------------------------------------------

    @staticmethod
    def solid_brush(color):
        return _Solid(color)

    @staticmethod
    def linear_brush(stops, start, end):
        # 1 行の画像の、中央の 256 画素に色の変化を、両脇に端の色を置く。
        ramp = _ramp(stops)
        texture = Image.new("RGBA", (768, 1))
        texture.putdata([ramp[0]] * 256 + ramp + [ramp[-1]] * 256)
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = (dx * dx + dy * dy) / 256
        return _Gradient(texture, (
            dx / length, 0.0, dy / length, 0.0,
            256 - (start[0] * dx + start[1] * dy) / length, 0.5))

    @staticmethod
    def radial_brush(stops, center=(0, 0), radius=(1, 1), offset=(0, 0)):
        if offset != (0, 0):
            raise ValueError("中心のずれた筆には対応していません")
        ramp = _ramp(stops, _EDGE)
        circle = Image.radial_gradient("L")
        texture = Image.new("RGBA", (512, 512), ramp[-1])
        texture.paste(Image.merge("RGBA", [
            circle.point([color[channel] for color in ramp])
            for channel in range(4)]), (128, 128))
        across, down = 128 / radius[0], 128 / radius[1]
        return _Gradient(texture, (
            across, 0.0, 0.0, down,
            256 - center[0] * across, 256 - center[1] * down))

    @staticmethod
    def place_brush(brush, matrix) -> None:
        if isinstance(brush, _Gradient):
            brush.matrix = _parts(matrix)

    @staticmethod
    def fade_brush(brush, opacity) -> None:
        brush.opacity = opacity

    @staticmethod
    def bitmap(data, width, height, opaque=False):
        if opaque:
            return _Bitmap(Image.frombytes(
                "RGB", (width, height), bytes(data), "raw", "BGRX"))
        return _Bitmap(Image.frombytes(
            "RGBA", (width, height), bytes(data), "raw", "BGRa"))

    def discard(self, thing) -> None:
        """手放す物は無い。使われなくなれば、Python が片付ける。"""

    def closed_curve(self, points, hole=None, keep=False, sharp=False):
        """点をなめらかに（sharp ならまっすぐに）つないだ形。hole の中は、くり抜く。

        今の変換で画素に直すので、同じ変換のまま描くこと。
        """
        join = self._placed if sharp else self._smooth
        return _Curve(join(points), hole and join(hole), sharp)

    def _placed(self, points) -> list:
        """今の変換で、画素に直した点。"""
        a, b, c, d, e, f = self._world
        return [(x * a + y * c + e, x * b + y * d + f) for x, y in points]

    def _smooth(self, points) -> list:
        """d2d.smooth_segments と同じ曲線を通る、細かい折れ線。"""
        points = self._placed(points)
        made = []
        (bx, by), (sx, sy), (ex, ey) = points[-1], points[0], points[1]
        for index in range(len(points)):
            ax, ay = points[(index + 2) % len(points)]
            made.append((sx, sy))
            # 中央が、両端を結ぶ線から離れる幅。大きいほど細かく折る。
            out = math.hypot(sx + ex - bx - ax, sy + ey - by - ay) / 16
            if out <= 1:
                made.append(((9 * (sx + ex) - bx - ax) / 16,
                             (9 * (sy + ey) - by - ay) / 16))
            else:
                count = math.ceil(2 * math.sqrt(out))
                for t in (step / count for step in range(1, count)):
                    u = 1 - t
                    made.append(tuple(
                        s * u * u * (1 + 2 * t) + e * t * t * (3 - 2 * t)
                        + t * u * (u * (e - b) - t * (a - s)) / 2
                        for b, s, e, a in ((bx, sx, ex, ax), (by, sy, ey, ay))))
            bx, by, sx, sy, ex, ey = sx, sy, ex, ey, ax, ay
        return made

    @staticmethod
    def release_shape(path) -> None:
        """手放す物は無い。"""

    # -- 描画 -------------------------------------------------------------

    def begin(self, picture) -> None:
        """RGB 画像 picture の上に描き始める。"""
        self.image = picture.copy()
        self._world = self._zoom

    def push_clip(self, *_rect) -> None:
        """1 画面だけなので、切り抜かない。"""

    def pop_clip(self) -> None:
        """push_clip を参照。"""

    def fill(self, color) -> None:
        self.image.paste(tuple(round(255 * value) for value in color[:3]),
                         (0, 0, *self.size))

    def transform(self, matrix=IDENTITY) -> None:
        self._world = _joined(_parts(matrix), self._zoom)

    def _paint(self, brush, bounds, draw) -> None:
        """draw(筆記具, 点を細かい画素へ直す関数, 濃さ) の形を、筆で塗る。"""
        x0, y0, x1, y1 = bounds
        box = (max(0, math.floor(x0) - 1), max(0, math.floor(y0) - 1),
               min(self.size[0], math.ceil(x1) + 1),
               min(self.size[1], math.ceil(y1) + 1))
        left, top, right, bottom = box
        if left >= right or top >= bottom:
            return
        solid, fine = isinstance(brush, _Solid), self._fine
        mask = Image.new(
            "L", ((right - left) * fine, (bottom - top) * fine))
        draw(ImageDraw.Draw(mask), lambda points: [
            ((x - left) * fine, (y - top) * fine) for x, y in points],
            round(255 * brush.opacity * (brush.alpha if solid else 1)))
        mask = mask.reduce(fine)
        if solid:
            self.image.paste(brush.color, box, mask)
            return
        ink = brush.paint(box, self._world)
        self.image.paste(
            ink, box, ImageChops.multiply(mask, ink.getchannel("A")))

    def fill_shape(self, path, brush) -> None:
        def draw(pen, place, alpha):
            pen.polygon(place(path.points), fill=alpha)
            if path.hole:
                pen.polygon(place(path.hole), fill=0)

        self._paint(brush, _bounds(path.points), draw)

    def draw_shape(self, path, brush, width) -> None:
        outer, inner = path.widened(width * self._zoom[0] / 2)

        def draw(pen, place, alpha):
            pen.polygon(place(outer), fill=alpha)
            pen.polygon(place(inner), fill=0)

        self._paint(brush, _bounds(outer), draw)

    def fill_ellipse(self, ellipse, brush) -> None:
        x, y = ellipse.center.x, ellipse.center.y
        a, b, c, d, e, f = self._world
        points = []
        for step in range(32):
            angle = math.tau * step / 32
            px = x + ellipse.radius_x * math.cos(angle)
            py = y + ellipse.radius_y * math.sin(angle)
            points.append((px * a + py * c + e, px * b + py * d + f))
        self.fill_shape(_Curve(points), brush)

    def rounded_rect(self, rect, radius, brush, width=None) -> None:
        zoom = self._zoom[0]

        def ring(reach):
            """辺を reach 画素だけ外へ動かした矩形と、角の丸み。"""
            x0, y0, x1, y1 = (value * zoom for value in rect)
            return ([(x0 - reach, y0 - reach), (x1 + reach, y1 + reach)],
                    max(0.0, radius * zoom + reach) if radius else 0.0)

        half = 0.0 if width is None else width * zoom / 2

        def draw(pen, place, alpha):
            for reach, value in ((half, alpha), (-half, 0)):
                corners, round_by = ring(reach)
                (x0, y0), (x1, y1) = place(corners)
                # 右と下の端の画素は塗る範囲に入るので、1 画素手前にする。
                if x1 - 1 >= x0 and y1 - 1 >= y0:
                    place_at = (x0, y0, x1 - 1, y1 - 1)
                    if round_by:
                        pen.rounded_rectangle(
                            place_at, round_by * self._fine, fill=value)
                    else:
                        pen.rectangle(place_at, fill=value)
                if not half:
                    break

        self._paint(brush, _bounds(ring(half)[0]), draw)

    def draw_bitmap(self, bitmap, left, top, width, height,
                    opacity=1.0) -> None:
        zoom = self._zoom[0]
        place = round(left * zoom), round(top * zoom)
        image = bitmap.scaled((max(1, round(width * zoom)),
                               max(1, round(height * zoom))))
        if image.mode == "RGB":
            self.image.paste(image, place)
            return
        mask = image.getchannel("A")
        if opacity < 1:
            mask = mask.point([round(value * opacity) for value in range(256)])
        self.image.paste(image, place, mask)

    def draw_cover(self, bitmap, size, left, top, width, height) -> None:
        scale = max(width / size[0], height / size[1])
        x = (size[0] - width / scale) / 2
        y = (size[1] - height / scale) / 2
        zoom = self._zoom[0]
        target = (max(1, round(width * zoom)), max(1, round(height * zoom)))
        # 半画素より小さな端数のために、縮め直してぼかさない。
        box = None if x < 0.5 and y < 0.5 else (x, y, size[0] - x, size[1] - y)
        self.image.paste(bitmap.scaled(target, box),
                         (round(left * zoom), round(top * zoom)))


def _bounds(points) -> tuple:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


# ---------------------------------------------------------------------------
# 見本の絵（アイコンと背景）。どれもこのアプリのために描いた形だけを使う
# ---------------------------------------------------------------------------

class _Pen:
    """見本の座標で描き、細かい画素へ直す筆記具。"""

    def __init__(self, size, zoom, mode="RGBA"):
        # 大きな絵は、画素が多くて縁の粗さが目立たないので、細かさを抑える。
        fine = _FINE if size[0] <= 1000 else 2
        self._size, self._zoom = size, zoom * fine
        self.image = Image.new(mode, tuple(value * fine for value in size))
        self._draw = ImageDraw.Draw(self.image)

    def _place(self, points):
        return [(x * self._zoom, y * self._zoom) for x, y in points]

    def box(self, x, y, width, height, radius, color) -> None:
        (x0, y0), (x1, y1) = self._place([(x, y), (x + width, y + height)])
        # 端数のまま渡すと、大きさによっては Pillow が角を描けずに失敗する。
        x0, y0, x1, y1 = map(round, (x0, y0, x1, y1))
        self._draw.rounded_rectangle(
            (x0, y0, max(x0, x1), max(y0, y1)), round(radius * self._zoom),
            fill=color)

    def shape(self, points, color) -> None:
        self._draw.polygon(self._place(points), fill=color)

    def circle(self, x, y, radius, color, width=None) -> None:
        box = [value for point in self._place(
            [(x - radius, y - radius), (x + radius, y + radius)])
            for value in point]
        if width is None:
            self._draw.ellipse(box, fill=color)
        else:
            self._draw.ellipse(
                box, outline=color, width=max(1, round(width * self._zoom)))

    def done(self) -> Image.Image:
        # RGBA の画像は、縮めるときに透明な所の色が縁へにじまない。
        return self.image.resize(self._size, Image.Resampling.BOX)


def _draw_icon(pen, name, kind, x, y) -> None:
    """アイコン 1 つと、その名前の代わりの帯を描く。x, y は升目の左上。"""
    x += (_CELL[0] - 48) / 2
    y += 2
    if kind == KIND_APP:
        back, mark = {
            "a": (_PAPER, _INK), "b": (_ORANGE, _INK),
            "c": ((62, 65, 72), _ORANGE), "d": (_RED, _PAPER)}[name]
        pen.box(x + 2, y + 2, 44, 44, 11, back)
        if name == "a":
            pen.shape([(x + 17, y + 13), (x + 36, y + 24), (x + 17, y + 35)], mark)
        elif name == "b":
            pen.circle(x + 24, y + 24, 11, mark, 4.5)
        elif name == "c":
            for step, height in enumerate((9, 17, 24)):
                pen.box(x + 13 + 8 * step, y + 36 - height, 5.5, height, 1.5, mark)
        else:
            pen.box(x + 13, y + 14, 22, 5, 2.5, mark)
            pen.box(x + 13, y + 22, 22, 5, 2.5, mark)
            pen.box(x + 13, y + 30, 13, 5, 2.5, mark)
    elif kind == KIND_DOCUMENT:
        pen.shape([(x + 8, y + 1), (x + 30, y + 1), (x + 41, y + 12),
                   (x + 41, y + 47), (x + 8, y + 47)], _PAPER)
        pen.shape([(x + 30, y + 1), (x + 41, y + 12), (x + 30, y + 12)],
                  (176, 172, 164))
        pen.box(x + 14, y + 19, 13, 4, 1, _ORANGE)
        for row in range(3):
            pen.box(x + 14, y + 27 + 6 * row, 21 - 7 * (row == 2), 2.5, 1, _GRAY)
    elif kind == KIND_FOLDER:
        pen.box(x + 3, y + 7, 20, 12, 3, (190, 86, 14))
        pen.box(x + 3, y + 12, 42, 31, 4, (190, 86, 14))
        pen.box(x + 3, y + 17, 42, 26, 4, _ORANGE)
        pen.box(x + 9, y + 35, 14, 3, 1.5, (*_INK, 150))
    elif kind == KIND_ARCHIVE:
        pen.box(x + 6, y + 4, 36, 40, 5, _GRAY)
        pen.box(x + 6, y + 4, 36, 11, 5, (62, 65, 72))
        for row in range(5):
            pen.box(x + 20 + 4 * (row % 2), y + 8 + 5 * row, 4, 5, 0, _PAPER)
        pen.box(x + 19, y + 32, 10, 8, 2, _ORANGE)
    elif kind == KIND_OTHER:
        pen.box(x + 5, y + 5, 38, 38, 7, (62, 65, 72))
        for step, color in enumerate((_PAPER, _ORANGE, _PAPER)):
            pen.circle(x + 14 + 10 * step, y + 24, 3.4, color)
    else:
        pen.box(x + 1, y + 5, 46, 38, 4, _PAPER)
        pen.box(x + 4, y + 8, 40, 32, 2, (38, 40, 46))
        pen.circle(x + 33, y + 17, 4.5, _ORANGE)
        pen.shape([(x + 4, y + 40), (x + 18, y + 20), (x + 31, y + 40)],
                  _RED if name == "h" else _GRAY)
        pen.shape([(x + 22, y + 40), (x + 32, y + 28), (x + 43, y + 40)],
                  (150, 152, 158))
    wide = 38 + 10 * (ord(name) % 3 == 0)
    left = x + 24 - wide / 2
    pen.box(left - 1.5, y + 57.5, wide + 3, 9, 4.5, (0, 0, 0, 110))
    pen.box(left, y + 59, wide, 6, 3, (*_PAPER, 235))


def _front(size, view, zoom, icons, taskbar) -> Image.Image:
    """エリアより手前に重なる物（アイコンとタスクバー）の RGBA 画像。"""
    pen = _Pen(size, zoom)
    for icon in icons:
        _draw_icon(pen, *icon)
    if taskbar:
        width, height = view
        top = height - _TASKBAR
        pen.box(0, top, width + 2, _TASKBAR + 2, 0, (17, 18, 21, 232))
        pen.box(0, top, width + 2, 1.2, 0, (255, 255, 255, 34))
        left = width / 2 - 86
        pen.circle(left + 12, top + 20, 7.5, _ORANGE, 3)
        for step, color in enumerate((_PAPER, _ORANGE, _GRAY, _RED)):
            pen.box(left + 40 + 34 * step, top + 11, 18, 18, 5, color)
        pen.box(left + 45 + 34, top + 34, 8, 2.4, 1.2, _ORANGE)
        for row, wide in enumerate((34, 46)):
            pen.box(width - 16 - wide, top + 12 + 10 * row, wide, 5, 2.5,
                    (*_PAPER, 200))
    return pen.done()


def _glow(image, center, radius, color, strength) -> None:
    """image に、丸くにじむ光を足す。"""
    width, height = image.size
    x, y = center[0] * width, center[1] * height
    reach = max(1, round(radius * width))
    light = Image.radial_gradient("L").point(
        [round(strength * 255 * max(0.0, 1 - value / _EDGE) ** 2)
         for value in range(256)]
    ).resize((2 * reach, 2 * reach))
    image.paste(color, (round(x) - reach, round(y) - reach), light)


def _shade(size, top, bottom) -> Image.Image:
    """上から下へ色が変わる背景。"""
    return Image.composite(
        Image.new("RGB", size, bottom), Image.new("RGB", size, top),
        Image.linear_gradient("L").resize(size))


def _plain_wallpaper(size) -> Image.Image:
    """利用者の壁紙が分からないときに敷く、落ち着いた背景。"""
    image = _shade(size, (13, 14, 17), (27, 27, 31))
    _glow(image, (0.92, 1.05), 0.62, _RED, 0.55)
    _glow(image, (0.98, 1.10), 0.34, _ORANGE, 0.60)
    pen = _Pen(size, size[0])           # 横幅を 1 とする座標
    ratio = size[1] / size[0]
    for step in range(5):
        pen.circle(0.94, ratio * 1.08, 0.26 + 0.11 * step,
                   (255, 205, 170, 62 - 10 * step), 0.0022)
    lines = pen.done()
    image.paste(lines, (0, 0), lines)
    return image


def _film_scene(size) -> Image.Image:
    """動画のカードの背景。流れる光の帯と、再生の印。"""
    image = _shade(size, (22, 12, 14), (12, 13, 17))
    pen, ratio = _Pen(size, size[0]), size[1] / size[0]
    for step in range(9):
        at, thick = -0.18 + 0.15 * step, 0.018 + 0.011 * (step * 5 % 4)
        color = _mix(_RED, _ORANGE, (step * 3 % 7) / 6)
        pen.shape([(at + 0.34, 0), (at + 0.34 + thick, 0),
                   (at + thick, ratio), (at, ratio)],
                  (*color, 90 + 26 * (step * 2 % 5)))
    _badge(pen, ratio)
    x, y = 0.905, ratio - 0.095
    pen.shape([(x - 0.017, y - 0.028), (x + 0.031, y), (x - 0.017, y + 0.028)],
              _PAPER)
    front = pen.done()
    image.paste(front, (0, 0), front)
    return image


def _photo_scene(size) -> Image.Image:
    """写真のカードの背景。夕暮れの山と、写真の印。"""
    image = _shade(size, (58, 30, 38), (226, 112, 52))
    pen, ratio = _Pen(size, size[0]), size[1] / size[0]
    pen.circle(0.70, ratio * 0.52, 0.062, (255, 214, 160, 255))
    for color, points in (
            ((120, 50, 44), ((0, 0.62), (0.22, 0.40), (0.42, 0.66), (0.64, 0.46),
                             (0.86, 0.68), (1, 0.58))),
            ((58, 28, 32), ((0, 0.80), (0.16, 0.66), (0.36, 0.84), (0.58, 0.70),
                            (0.80, 0.86), (1, 0.74))),
            ((24, 17, 21), ((0, 0.94), (0.30, 0.84), (0.62, 0.95), (1, 0.86)))):
        pen.shape([(0, ratio), *((x, y * ratio) for x, y in points), (1, ratio)],
                  color)
    _badge(pen, ratio)
    x, y = 0.905, ratio - 0.095
    pen.box(x - 0.034, y - 0.026, 0.068, 0.052, 0.006, _PAPER)
    pen.shape([(x - 0.026, y + 0.018), (x - 0.006, y - 0.012), (x + 0.014, y + 0.018)],
              _INK)
    pen.circle(x + 0.017, y - 0.009, 0.007, _ORANGE)
    front = pen.done()
    image.paste(front, (0, 0), front)
    return image


def _badge(pen, ratio) -> None:
    pen.circle(0.905, ratio - 0.095, 0.064, (*_INK, 225))


def _mix(one, other, part) -> tuple:
    return tuple(round(a + (b - a) * part) for a, b in zip(one, other))


# ---------------------------------------------------------------------------
# 見本のデスクトップ
# ---------------------------------------------------------------------------

class _Desk:
    """見本のデスクトップ 1 つの、画素数・置き場所・アイコン。"""

    def __init__(self, size, scale, view, icons, taskbar):
        self.size = tuple(max(1, round(value * scale)) for value in size)
        zoom = min(self.size[0] / view[0], self.size[1] / view[1])
        self.view = tuple(max(1, round(value / zoom)) for value in self.size)
        self.monitor = Monitor(0, 0, *self.view, id="sample", primary=True)
        # 画素の細かい画面では縁の粗さが目立たないので、その分を軽くする。
        self.canvas = Canvas(
            self.size, zoom, min(_FINE, max(2, round(_FINE / scale))))
        self.arrangement = "icons"
        self._listed = [
            {"name": area.name, "color": area.color, "items": list(items)}
            for area, items in ((area_for_kind(kind), items)
                                for kind, items in _LISTED)]
        self._fronts = {}
        self._front_of = lambda shown: _front(
            self.size, self.view, zoom, shown, taskbar)
        self._icons = {"icons": icons, "more": _MORE_ICONS,
                       "group": _GROUP_ICONS, "list": ()}

    def scene(self, cfg, content, sims=None, seed=None) -> EffectScene:
        """設定 cfg で、内容 content を出す場面。sims は続きから揺らす体。"""
        if self.arrangement == "list":
            cfg = {**cfg, **_LISTED_TEXT}
        layout = ScreenLayout(
            0, 0, *self.view, (self.monitor,), (content,))
        scene = EffectScene(layout, cfg, seed)
        if sims is not None:
            for mode, sim in scene.sims.items():
                sims[mode].firmness = sim.firmness
            scene.sims = sims
        layer = area_layer(self._colored(cfg), layout, cfg)
        # 縦 1080 画素の画面の一部とみなすので、揺れや光の大きさは等倍にする。
        scene.set_areas(AreaLayer({
            look: tuple(replace(panel, scale=1.0) for panel in panels)
            for look, panels in layer.panels.items()}, layer.tiles))
        return scene

    def _grouped(self, cfg) -> list:
        """今の並びのアイコンを、設定のまとめ方でエリアにする。"""
        if self.arrangement == "list":
            return self._listed
        rule = normalize_grouping(cfg.get("grouping"))
        registered = []
        if self.arrangement == "group" or rule["unit"] == "groups":
            shown = [group for group in normalize_groups(cfg.get("groups"))
                     if group["enabled"]]
            registered = [{**group, "items": members}
                          for group, members in zip(shown, _GROUP_MEMBERS)]
        return areas_from_positions(
            [{"name": icon, "kind": kind, "x": x, "y": y, "cell": _CELL,
              "rect": (x, y, x + _BOX[0], y + _BOX[1])}
             for icon, kind, x, y in self._icons[self.arrangement]],
            [self.monitor], rule=rule, registered=registered,
            names=_config.name_enabled(cfg), hidden=_config.hidden_areas(cfg),
            bubble_shape=_config.bubble_shape(cfg))

    def _colored(self, cfg) -> list:
        """エリアごとの色とオンオフを、設定から付ける。"""
        colors = _config.color_overrides(cfg)
        areas = _config.area_overrides(cfg)
        return [group if group.get("registered") else
                {**group, "enabled": _config.area_enabled(cfg, group["name"]),
                 "color": areas.get(group["name"], {}).get("color")
                 or colors.get(group["name"], group["color"])}
                for group in self._grouped(cfg)]

    def draw(self, scene, wallpaper) -> Image.Image:
        """壁紙・エリア・アイコンの順に重ねた 1 コマ。"""
        self.canvas.begin(wallpaper)
        scene.draw(self.canvas)
        name = self.arrangement
        if name not in self._fronts:
            self._fronts[name] = self._front_of(self._icons[name])
        front = self._fronts[name]
        self.canvas.image.paste(front, (0, 0), front)
        return self.canvas.image


class _NotShown(Exception):
    """背景を映せない。文には、使う人が次にすることまで書く。"""


class Preview:
    """動く見本。全て同じスレッド（設定の画面）から呼ぶ。

    size は画面の上での大きさ、scale は表示の拡大率（150% なら 1.5）で、
    frame() の画像は size × scale 画素になる。背景の画像・写真・動画は別の
    スレッドで読み、届くまでは前の背景を見せるので、呼び出しは待たされない。
    使い終わったら close() を呼ぶ。seed を渡すと、毎回同じ動きになる。

    largest は、このあと resize() で変える大きさの上限。背景はこの大きさで
    1 度だけ読んでおくので、大きさを変えてもファイルを読み直さない。
    """

    def __init__(self, size=(480, 270), scale=1.0, seed=None, largest=None):
        self._scale = scale
        self._largest = tuple(
            max(1, round(value * scale)) for value in largest or size)
        self._desk = _Desk(size, scale, VIEW, _ICONS, True)
        self.size = self._desk.size
        self._seed = seed
        self._given = None          # 前の configure() に渡された物
        self._scene = None
        self._own_image = None      # 読んだ利用者の壁紙。分からなければ None
        self._chosen = None         # 読んだ背景の絵。選ばれていなければ None
        self._fit()
        self._wanted = None         # 要る背景。(content, 写真の節, モニター, 出力先)
        self._shown = None          # 今見せている背景
        self._problem = ""
        self._last = None           # 前のコマ。変わらない間は使い回す
        self._closed = threading.Event()
        self._own = {}              # モニター -> 利用者の壁紙（読むスレッドだけが使う）
        self._settled = None        # 入力が落ち着いた写真のフォルダ
        self._loader = None

    @property
    def loading(self) -> bool:
        """選ばれた背景を、まだ読んでいる途中か。"""
        return self._wanted != self._shown

    @property
    def problem(self) -> str:
        """選ばれた背景を映せない理由。無ければ空の文字列。"""
        return "" if self.loading else self._problem

    @property
    def moving(self) -> bool:
        """時間がたつと絵が変わるか。False の間は frame() を急がなくてよい。"""
        return self.loading or (self._scene is not None and self._scene.moving)

    def configure(self, cfg, content=None, monitor=None,
                  arrangement="icons") -> None:
        """設定を差し替える。揺れは続き、次の frame() から新しい見た目になる。

        cfg は設定ファイルと同じ形の dict（保存前の物でよい）。content は
        config.MonitorContent で、無ければ cfg から monitor の分を決める。
        monitor は選ばれたモニター（monitors.Monitor）で、その壁紙を敷く。
        無ければ、全体の設定と主モニターの壁紙を使う。arrangement は
        ARRANGEMENTS のどれかで、見せるエリアの種類と並べ方が変わる。
        """
        self._given = cfg, content, monitor, arrangement
        cfg = dict(cfg or {})
        if arrangement != self._desk.arrangement:
            # 別のエリアになるので、前の揺れは引き継がない。
            self._desk.arrangement, self._scene = arrangement, None
        if content is None:
            content = _config.monitor_content(
                cfg, monitor or self._desk.monitor)
        sims = None if self._scene is None else self._scene.sims
        self._scene = self._desk.scene(cfg, content, sims, self._seed)
        self._place_picture()
        self._last = None
        # 見た目だけの違いでは、背景を読み直さない。
        photos = _config.photoframe_config(cfg)
        section = json.dumps(photos, sort_keys=True) \
            if content.background == "photo" else None
        wanted = (replace(content, look="still"), section, monitor,
                  str(_config.output_path(cfg)))
        if wanted == self._wanted or self._closed.is_set():
            return
        if self._wanted is None:
            self._settled = photos["source_folder"]
        self._wanted = wanted
        if self._loader is None:
            self._loader = LayerPainter(self._load, name="見本の背景")
            self._loader.start()
        else:
            self._loader.request()

    def frame(self, dt) -> Image.Image:
        """dt 秒進めた 1 コマを、size 画素の RGB 画像で返す。

        絵が変わらなければ、前と同じ画像をそのまま返す。返した画像は
        書き換えないこと。
        """
        if self._scene is None:
            self.configure({})
        made = None if self._loader is None else self._loader.take()
        if made is not None and made[0] == self._wanted:
            self._shown, self._own_image, self._chosen, self._problem = made
            self._fit()
            self._place_picture()
            self._last = None
        if self._last is None or self._scene.moving:
            self._scene.advance(dt)
            self._last = self._desk.draw(self._scene, self._wallpaper)
        return self._last

    def poke(self, x, y) -> bool:
        """frame() の画像の (x, y) に触れる。泡は割れ、ゼリーは揺れる。"""
        if self._scene is None:
            return False
        wide, high = self._desk.view
        return self._scene.poke(x * wide / self.size[0], y * high / self.size[1])

    def resize(self, size) -> None:
        """大きさを変える。size は __init__ と同じ、画面の上での大きさ。

        揺れは続き、読んである背景もそのまま使う。
        """
        desk = _Desk(size, self._scale, VIEW, _ICONS, True)
        desk.arrangement = self._desk.arrangement
        self._desk, self.size = desk, desk.size
        self._fit()
        if self._given is not None:
            self.configure(*self._given)

    def _fit(self) -> None:
        """読んである背景を、今の大きさに合わせる。"""
        def fitted(image):
            return image if image.size == self.size else ImageOps.fit(
                image, self.size, Image.Resampling.LANCZOS)

        self._wallpaper = _plain_wallpaper(self.size) \
            if self._own_image is None else fitted(self._own_image)
        #: エリアの後ろの Picture。無ければ、利用者の壁紙を見せる。
        self._picture = None if self._chosen is None else (
            Picture.from_image(fitted(self._chosen)))

    def close(self) -> None:
        """背景を読むスレッドを止める。何度呼んでもよい。"""
        self._closed.set()
        if self._loader is not None:
            self._loader.stop()

    def _place_picture(self) -> None:
        picture = self._picture or Picture.from_image(self._wallpaper)
        self._scene.set_pictures(
            {EffectScene.place_key(self._desk.monitor): picture})

    # -- 背景を読む（別のスレッド） ---------------------------------------

    def _load(self):
        """要る背景を読む。(要る背景, 利用者の壁紙, 背景, 映せない理由)。"""
        wanted = self._wanted
        content, section, monitor, output = wanted
        own = self._own_wallpaper(monitor, output)
        image, problem = None, ""
        try:
            if content.background == "image":
                image = self._chosen_image(content.path)
            elif content.background == "photo":
                image = self._first_photo(json.loads(section), wanted)
            elif content.background == "video":
                image = self._first_frame(content.path, wanted)
        except _NotShown as exc:
            logger.info("見本の背景を用意できません: %s", exc.__cause__ or exc)
            problem = str(exc)
        except Exception as exc:
            logger.info("見本の背景を用意できません: %s", exc)
            problem = "別のファイルを選んでください。"
        if self._dropped(wanted):
            return None                 # 読む間に、別の背景が選ばれた
        return wanted, own, image, problem

    def _dropped(self, wanted) -> bool:
        """読んでいる背景が、もう要らなくなったか。"""
        return self._closed.is_set() or self._wanted is not wanted

    def _own_wallpaper(self, monitor, output):
        """利用者の壁紙。モニターを読めない環境では None。"""
        key = monitor, output
        if key not in self._own:
            self._own[key] = self._read_wallpaper(monitor, output)
        return self._own[key]

    def _read_wallpaper(self, monitor, output):
        monitors = list_monitors()
        if not monitors:
            return None
        index = next((n for n, m in enumerate(monitors) if (
            m.primary if monitor is None else m.id == monitor.id)), 0)
        found = _wallpaper.read_wallpapers(monitors, output)[index]
        try:
            image = _wallpaper.paint_wallpaper(
                found, monitors[index], monitors, quick=True)
        except OSError as exc:
            logger.info("見本に使う壁紙を読めません: %s", exc)
            return Image.new("RGB", self._largest, found.color)
        return self._covering(image)

    def _covering(self, image) -> Image.Image:
        """画像を、縦横比を保って見本いっぱいに敷く形にする。"""
        from .photoframe_player import fit_image

        return fit_image(image, self._largest, "cover")

    def _chosen_image(self, path) -> Image.Image:
        chosen = _wallpaper.chosen_image(path)
        if chosen is None:
            raise _NotShown(_missing(path))
        screen = Monitor(0, 0, *self._largest, primary=True)
        try:
            return _wallpaper.paint_wallpaper(
                chosen, screen, [screen], quick=True)
        except OSError as exc:
            raise _NotShown(_unreadable(path, "画像")) from exc

    def _first_photo(self, section, wanted):
        """最初に開けた写真。待つ間に要らなくなったら None。"""
        from .photoframe import build_playlist
        from .photoframe_player import SlideImageError, load_slide_image

        # 1 字ずつ打ち込む途中の、「C:\\」のような広い所は調べない。
        if section["source_folder"] != self._settled:
            ready = time.monotonic() + _FOLDER_PAUSE
            while time.monotonic() < ready:
                if self._dropped(wanted):
                    return None
                self._closed.wait(0.02)
            self._settled = section["source_folder"]
        slides = build_playlist(section, random.Random(0),
                                lambda: self._dropped(wanted))
        for slide in slides:
            if self._dropped(wanted):
                return None
            try:
                return load_slide_image(slide, self._largest, quick=True)
            except SlideImageError as exc:
                logger.info("見本に使う写真を読めません: %s", exc)
        raise _NotShown("写真を 1 枚も開けません。別の写真を選んでください。"
                        if slides else "写真が見つかりません。"
                        "「写真」のページで、写真のあるフォルダを選んでください。")

    def _first_frame(self, path, wanted):
        """動画の最初のコマ。待つ間に要らなくなったら None。"""
        from .video import VideoStream, probe

        if path is None:
            raise _NotShown("動画のファイルを選んでください。")
        if not Path(path).is_file():
            raise _NotShown(_missing(path))
        reasons = []
        stream = VideoStream(path, self._largest, on_error=reasons.append)
        stream.start()
        try:
            deadline = time.monotonic() + _VIDEO_WAIT
            while time.monotonic() < deadline:
                if self._dropped(wanted):
                    return None
                frame = stream.frame(time.monotonic())
                if frame is not None:
                    return self._covering(Image.frombytes(
                        "RGB", (frame.width, frame.height), bytes(frame.data),
                        "raw", "BGRX"))
                if reasons:
                    raise _NotShown(
                        _unreadable(path, "動画") if probe().ok else
                        "動画を流すには ffmpeg（動画を読むための無料のソフト）が"
                        "必要です。") from OSError(reasons[0])
                self._closed.wait(0.02)
        finally:
            stream.stop()
        raise _NotShown("動画の最初のコマを読むのに時間が掛かっています。"
                        "別の動画も試してください。")


def _missing(path) -> str:
    return f"「{Path(path).name}」が見つかりません。ファイルを選び直してください。"


def _unreadable(path, kind) -> str:
    return (f"「{Path(path).name}」は、壊れているか、対応していない形式です。"
            f"別の{kind}を選んでください。")


def thumbnail(look, size=(160, 90), scale=1.0, shape="round",
              corner="square") -> Image.Image:
    """見た目 look（THUMBNAIL_LOOKS のどれか）のカードに載せる RGB 画像。

    大きさは size × scale 画素。どの環境でも同じ絵になる。小さくて読めない
    ので、エリアの名前は描かない。shape は泡の形（config.BUBBLE_SHAPES）、
    corner は枠の角（config.CORNER_SHAPES）。
    """
    if look not in THUMBNAIL_LOOKS:
        raise ValueError(f"知らない見た目です: {look!r}")
    desk = _Desk(size, scale, _CARD_VIEW, _CARD_ICONS, False)
    cfg = {"name_enabled": False, "area_opacity": 30, "animated_effect": "off",
           "bubble_shape": shape, "corner_shape": corner,
           "colors": {area.name: "#ff7a1a" for area in DEFAULT_AREAS}}
    content = _config.MonitorContent(
        None if look == "off" else
        look if look in _config.ANIMATED_EFFECTS else "still")
    scene = desk.scene(cfg, content, seed=3)
    for _ in range(45):                 # ゼリーの大きな揺れが収まるころまで
        scene.advance(1 / 30)
    background = {"video": _film_scene, "photo": _photo_scene}.get(
        look, _plain_wallpaper)(desk.size)
    scene.set_pictures({EffectScene.place_key(desk.monitor):
                        Picture.from_image(background)})
    return desk.draw(scene, background)
