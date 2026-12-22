"""泡・ゼリーの壁紙の 1 コマを組み立てる。

奥から順に、背景 → エリア → エリアの文字 → ウィジェットを重ねる。エリアは
1 つずつが泡・ゼリーの体で、これだけを毎コマ描く。ほかは画面と同じ画素数の
画像として、変わったときにだけ作る（拡大も縮小もしない）。

- ScreenLayout … モニターの並びを、面の上の矩形として持つ
- area_layer … エリアの置き場所と、その文字の画像を作る
- widget_tiles … ウィジェットの画像を作る
- LayerPainter … その画像作りを別のスレッドで行い、描画を待たせない
- EffectScene … 1 コマぶんを d2d.Surface へ描く

座標は、全てのモニターを囲む矩形（仮想画面）の左上を (0, 0) とする実画素。
窓を作ること、デスクトップへ付けること、コマの間隔は livewall が受け持つ。
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, replace

from . import render as _render
from . import video as _video
from .effect_look import AreaStyle, EffectLook
from .effect_sim import AreaPanel, EffectSim
from .livewall import (
    layered_bitmap_bytes,
    normalize_monitors,
    virtual_screen_rect,
)
from .positions import DEFAULT_PADDING

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScreenLayout:
    """モニターの並び。矩形は (左, 上, 幅, 高さ)。"""

    width: int
    height: int
    screens: tuple
    primary: tuple

    @classmethod
    def from_monitors(cls, monitors) -> "ScreenLayout":
        """仮想画面の座標のモニター一覧から作る。1 台も無ければ ValueError。

        主モニターは、Windows の決まりで左上が (0, 0) にある物。
        """
        monitors = normalize_monitors(monitors)
        bounds = virtual_screen_rect(monitors)
        if bounds is None:
            raise ValueError("有効なモニター領域がありません")
        left, top, width, height = bounds
        # 複製表示では、同じ矩形が 2 回出ることがある。
        screens = tuple(dict.fromkeys(
            (m.x - left, m.y - top, m.width, m.height) for m in monitors))
        primary = next(
            (screen for screen in screens if screen[:2] == (-left, -top)),
            screens[0])
        return cls(width, height, screens, primary)


@dataclass(frozen=True)
class Tile:
    """面の (left, top) へそのまま置く画像。data は乗算済みの BGRA。"""

    left: int
    top: int
    width: int
    height: int
    data: bytes


def cut_tiles(image, left, top, layout) -> tuple:
    """(left, top) に置く RGBA 画像を、モニターごとの Tile に切り分ける。

    何も描かれていない縁は落とす。モニターごとに分けるのは、横に長い
    構成でも、GPU が扱える画像の大きさの上限を超えないようにするため。
    """
    tiles = []
    for x, y, width, height in layout.screens:
        box = (max(0, x - left), max(0, y - top),
               min(image.width, x + width - left),
               min(image.height, y + height - top))
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        part = image if box == (0, 0, *image.size) else image.crop(box)
        used = part.getchannel("A").getbbox()
        if used is None:
            continue
        data, tile_width, tile_height = layered_bitmap_bytes(part.crop(used))
        tiles.append(Tile(left + box[0] + used[0], top + box[1] + used[1],
                          tile_width, tile_height, data))
    return tuple(tiles)


# 描かないエリアの代わりに置く物。並び順で決まる既定の色をずらさない。
_BLANK_GROUP = {"name": "", "items": ()}


def _split_groups(groups, layout):
    """場所（rect）を持つエリアと、格子に並べるエリアに分ける。

    どのモニターにも掛からないエリアは、見えないのでどちらにも入れない。
    """
    pinned, grid = [], []
    for index, group in enumerate(groups or ()):
        rect = _render._normalise_group(group, index)[3]
        pinned.append(group if rect and _overlaps(rect, layout)
                      else _BLANK_GROUP)
        grid.append(_BLANK_GROUP if rect else group)
    return pinned, grid


def shift_groups(groups, dx, dy) -> list:
    """場所を持つエリアを (dx, dy) だけずらした一覧を返す。"""
    moved = []
    for index, group in enumerate(groups or ()):
        name, color, items, rect, enabled = _render._normalise_group(
            group, index)
        if rect is not None:
            x0, y0, x1, y1 = rect
            group = {"name": name, "color": color, "items": items,
                     "enabled": enabled,
                     "rect": (x0 + dx, y0 + dy, x1 + dx, y1 + dy)}
        moved.append(group)
    return moved


@dataclass(frozen=True)
class AreaLayer:
    """エリアの層。panels が体の置き場所、tiles がその上に置く文字。"""

    panels: tuple = ()
    tiles: tuple = ()


#: 縦（横長でないときは横）がこの画素数の画面を、細かさ 1 とする。
_USUAL_HEIGHT = 1080
#: 見出しを収める、矩形とアイコンの間の余白（細かさ 1 のときの画素）。
_TITLE_BAND = 20
#: 見出しの左右に空ける幅（同じ単位）。丸い角と縁に掛からない分。
_TITLE_SIDE = 18
#: 長い名前は、省略する前に、余白に入る大きさのこの割合まで縮める。
_TITLE_SHRINK = 0.6


def _overlaps(rect, layout) -> list:
    """rect が掛かっているモニターを (左, 上, 右, 下) で返す。"""
    x0, y0, x1, y1 = rect
    return [(x, y, x + w, y + h) for x, y, w, h in layout.screens
            if x0 < x + w and x1 > x and y0 < y + h and y1 > y]


def _fineness(screen) -> float:
    left, top, right, bottom = screen
    return max(0.5, min(right - left, bottom - top) / _USUAL_HEIGHT)


def _screens_of(rect, layout) -> list:
    """体を描くモニター。余白だけが掛かっている隣のモニターは除く。"""
    x0, y0, x1, y1 = rect
    found = _overlaps(rect, layout)
    return [s for s in found
            if min(x1, s[2]) - max(x0, s[0]) > DEFAULT_PADDING * _fineness(s)
            and min(y1, s[3]) - max(y0, s[1]) > DEFAULT_PADDING * _fineness(s)
            ] or found[:1]


def _panel_of(rect, name, color, items, layout) -> AreaPanel:
    """体 1 つぶんの置き場所。はみ出してよい範囲と細かさをモニターで決める。"""
    screens = _screens_of(rect, layout)
    bounds = (min(s[0] for s in screens), min(s[1] for s in screens),
              max(s[2] for s in screens), max(s[3] for s in screens))
    x0, y0, x1, y1 = (float(value) for value in rect)
    return AreaPanel(
        name=name,
        rect=(max(x0, bounds[0]), max(y0, bounds[1]),
              min(x1, bounds[2]), min(y1, bounds[3])),
        bounds=bounds, color=tuple(color[:3]), items=tuple(items),
        scale=_fineness(screens[0]))


def _title_only(draw, panel, cfg, size) -> tuple:
    """場所を持つエリアの見出しを余白に描き、描いた範囲を返す。

    丸い角を避けるため中央に置く。余白より大きい文字はアイコンの後ろに
    隠れるので、余白に入る大きさまで小さくする。画面の上端に触れるエリアは
    上の余白が欠けていてアイコンと重なるため、下の余白に描く。
    """
    band = max(_TITLE_BAND, round(_TITLE_BAND * panel.scale))
    size = min(size, band)
    left, top, right, bottom = panel.rect
    width, height = round(right) - round(left), round(bottom) - round(top)
    room = width - 2 * round(_TITLE_SIDE * panel.scale)
    font = _render._font_for(panel.name, size, bold=True)
    ascent, descent = font.getmetrics()
    at_bottom = top <= panel.bounds[1] and bottom < panel.bounds[3]
    # 名前の長さで大きさが変わっても、文字の下の線はそろえる。
    baseline = height - 1 - descent if at_bottom else 1 + ascent
    smallest = max(1, math.ceil(size * _TITLE_SHRINK))
    while size > smallest and draw.textlength(panel.name, font=font) > room:
        size -= 1
        font = _render._font_for(panel.name, size, bold=True)
    text = _render._fit_text(draw, panel.name, font, room)
    place = {"xy": (width / 2, baseline), "text": text, "font": font,
             "anchor": "ms"}
    draw.text(**place, fill=_render._parse_color(
        cfg["title_color"], (255, 255, 255)))
    return draw.textbbox(**place)


def area_layer(groups, layout, config=None) -> AreaLayer:
    """エリアの置き場所と文字を作る。

    場所を持つ物はその場所へ、残りは主モニターの格子へ置く。物の名前の
    一覧は格子のエリアにだけ付ける。場所を持つエリアでは、アイコンそのものが
    見えていて、一覧を描くと重なるため。文字の大きさは静止画の壁紙と同じく
    画面の高さで決める（仮想画面ではなく主モニターの高さを使う）。
    """
    from PIL import Image, ImageDraw

    left, top, width, height = layout.primary
    pinned, grid = _split_groups(groups, layout)
    title_size = (config or {}).get("title_size") or max(20, height // 34)
    item_size = (config or {}).get("item_size") or max(15, height // 52)
    panels, tiles = [], ()
    for part, x, y, part_width, part_height in (
            (grid, left, top, width, height),
            (pinned, 0, 0, layout.width, layout.height)):
        cfg, placed = _video._layout_panels(
            part, part_width, part_height, config)
        for x0, y0, x1, y1, name, color, items in placed:
            panel = _panel_of((x0 + x, y0 + y, x1 + x, y1 + y),
                              name, color, items, layout)
            # 文字は、格子の端数を落とした画素の上に描く。にじませないため。
            x0, y0, x1, y1 = map(round, panel.rect)
            size = max(1, x1 - x0), max(1, y1 - y0)
            image = Image.new("RGBA", size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            if part is pinned:
                box = _title_only(draw, panel, cfg, title_size)
            else:
                box = _video.draw_panel_text(
                    draw, (0, 0, size[0]), name, items, cfg, title_size,
                    item_size)
            panels.append(replace(panel, title=(
                x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3])))
            tiles += cut_tiles(image, x0, y0, layout)
    return AreaLayer(tuple(panels), tiles)


def widget_area_rects(groups, layout, config=None) -> dict:
    """ウィジェットを載せられるエリアの矩形を、主モニターの座標で返す。

    ウィジェットは主モニターに描くので、別のモニターにあるエリアは除く
    （そこを指すウィジェットは、既定の位置に出る）。
    """
    left, top, width, height = layout.primary
    pinned, grid = _split_groups(groups, layout)
    rects = _video.area_rects(grid, width, height, config)
    for name, (x0, y0, x1, y1) in _video.area_rects(
            pinned, layout.width, layout.height, config).items():
        if x0 < left + width and x1 > left and y0 < top + height and y1 > top:
            rects[name] = (x0 - left, y0 - top, x1 - left, y1 - top)
    return rects


def widget_tiles(draw_layer, groups, layout, config=None) -> tuple:
    """ウィジェットの層。draw_layer(画像, エリアの矩形) が主モニターへ描く。"""
    from PIL import Image

    left, top, width, height = layout.primary
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw_layer(image, widget_area_rects(groups, layout, config))
    return cut_tiles(image, left, top, layout)


class LayerPainter:
    """1 つの層を別のスレッドで作り、できた物を描画のスレッドへ渡す。

    paint() は request() のたびと、interval 秒ごとに呼ばれる。失敗しても
    スレッドは続き、前の層がそのまま残る。
    """

    def __init__(self, paint, interval=None, name="層"):
        self._paint = paint
        self._interval = interval
        self._name = name
        self._changed = threading.Condition()
        self._wanted = True
        self._stopped = False
        self._finished = 0       # paint() が終わった回数（失敗も数える）
        self._result = None
        self.error = None        # 最後の失敗。成功すると None に戻る
        self._thread = threading.Thread(
            target=self._run, name=f"areamarker-{name}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def request(self) -> None:
        """今の状態で作り直すよう頼む。どのスレッドからでも呼べる。"""
        with self._changed:
            self._wanted = True
            self._changed.notify_all()

    def take(self):
        """新しくできた層を 1 度だけ返す。無ければ None。"""
        with self._changed:
            result, self._result = self._result, None
            return result

    def wait_first(self, timeout) -> bool:
        """最初の 1 回が終わるまで待つ。時間内に終わったかを返す。"""
        with self._changed:
            return self._changed.wait_for(lambda: self._finished, timeout)

    def stop(self) -> None:
        """終わるよう合図する。描いている途中でも待たない。"""
        with self._changed:
            self._stopped = True
            self._changed.notify_all()

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(
                    lambda: self._wanted or self._stopped, self._interval)
                if self._stopped:
                    return
                self._wanted = False
            result = error = None
            try:
                result = self._paint()
            except Exception as exc:
                logger.exception("%sを描けませんでした", self._name)
                error = exc
            with self._changed:
                self.error = error
                if result is not None:
                    self._result = result
                self._finished += 1
                self._changed.notify_all()


class EffectScene:
    """泡・ゼリーの壁紙の、今の 1 コマ。

    advance() で動きを進め、draw() で面へ描く。どちらも描画のスレッド
    から呼ぶ。面が作り直されたら、筆と画像は draw() が作り直す。
    """

    # 体の上に重ねる画像（奥から）。"areas" はエリアの文字。
    LAYERS = ("areas", "widgets")

    def __init__(self, mode, layout, config=None, seed=None):
        self.sim = EffectSim(mode, seed)
        self._config = config
        self._style = AreaStyle.from_config(config)
        self._backgrounds = {}   # 大きさ -> 色 (r, g, b) か、BGRX のバイト列
        self._tiles = {name: () for name in self.LAYERS}
        self._surface = None
        self._generation = None
        self._images = {}        # 層の名前 -> [(画像, Tile)]
        self.layout = None
        self.relayout(layout)

    def relayout(self, layout) -> None:
        """モニターの並びを替える。エリアの揺れは続ける。

        新しい並びで作った層が set_areas() に届くまで、エリアは主モニターから
        見て前と同じ所に描く。左や上にモニターが増えると座標の原点が動くので、
        ずらしておかないと、動いていないエリアまで動いた物として揺れる。
        """
        before = self.layout or layout
        dx, dy = (layout.primary[axis] - before.primary[axis]
                  for axis in (0, 1))
        if dx or dy:
            self.sim.shift(dx, dy)
            self._tiles = {name: tuple(
                replace(tile, left=tile.left + dx, top=tile.top + dy)
                for tile in tiles) for name, tiles in self._tiles.items()}
        sizes = {rect[2:] for rect in layout.screens}
        self._backgrounds = {
            size: self._backgrounds.get(size) or self._make_background(size)
            for size in sizes}
        self.layout = layout
        self._surface = None     # 背景と筆を作り直させる

    def _make_background(self, size):
        """静止画の壁紙と同じ背景。1 色だけなら、画像を持たずに色で返す。"""
        image = _render.backdrop(*size, self._config)
        extrema = image.getextrema()
        if all(low == high for low, high in extrema):
            return tuple(low for low, _high in extrema)
        return image.tobytes("raw", "BGRX")

    def set_areas(self, layer) -> None:
        """エリアを差し替える。変わっていないエリアの揺れは続く。"""
        self.sim.update(layer.panels)
        self.set_tiles("areas", layer.tiles)

    def set_tiles(self, name, tiles) -> None:
        """体の上に重ねる画像を差し替える。動きには触らない。"""
        if tiles == self._tiles[name]:
            return
        self._tiles[name] = tiles
        if self._surface is not None:
            for image, _tile in self._images.pop(name, ()):
                self._surface.discard(image)

    def advance(self, seconds) -> None:
        self.sim.step(seconds)

    def _prepare(self, surface) -> None:
        """この面で使う筆と画像をそろえる。"""
        if (surface is not self._surface
                or surface.generation != self._generation):
            self._images = {}
            self._look = EffectLook(surface, self.sim.mode, self._style)
            self._pictures = {
                size: surface.bitmap(background, *size, opaque=True)
                for size, background in self._backgrounds.items()
                if isinstance(background, bytes)}
            self._surface = surface
            self._generation = surface.generation
        for name in self.LAYERS:
            if name not in self._images:
                self._images[name] = [
                    (surface.bitmap(tile.data, tile.width, tile.height), tile)
                    for tile in self._tiles[name]]

    def draw(self, surface) -> None:
        """1 コマを描く。surface.begin() と end() の間で呼ぶ。"""
        self._prepare(surface)
        for rect in self.layout.screens:
            size = rect[2:]
            # モニターごとに切り抜き、背景をその画面だけに描く。
            surface.push_clip(*rect)
            if size in self._pictures:
                surface.draw_bitmap(self._pictures[size], *rect)
            else:
                surface.fill((*(value / 255 for value in
                                self._backgrounds[size]), 1))
            surface.pop_clip()
        self._look.draw(self.sim)
        for name in self.LAYERS:
            for image, tile in self._images[name]:
                surface.draw_bitmap(
                    image, tile.left, tile.top, tile.width, tile.height)


class FramePacer:
    """次のコマを描く時まで待つ。

    画面の更新に合わせて待つ関数（flush。成功したら True）を、前のコマ
    から MIN_GAP 秒たつまで呼ぶ。60Hz の画面なら毎回、120Hz や 144Hz なら
    2 回に 1 回になる。flush が使えないときは、毎秒 60 コマの間隔で眠る。
    """

    MIN_GAP = 0.0095
    MAX_FLUSHES = 8
    FALLBACK_GAP = 1 / 60

    def __init__(self, flush, clock=time.perf_counter, sleep=time.sleep):
        self._flush = flush
        self._clock = clock
        self._sleep = sleep
        self._last = clock()

    def wait(self) -> None:
        for _ in range(self.MAX_FLUSHES):
            if not self._flush():
                break
            now = self._clock()
            if now - self._last >= self.MIN_GAP:
                self._last = now
                return
        due = self._last + self.FALLBACK_GAP
        now = self._clock()
        if due > now:
            self._sleep(due - now)
            self._last = due     # 眠り過ぎた分を、次のコマで取り戻す
        else:
            self._last = now     # 遅れたコマは追いかけない
