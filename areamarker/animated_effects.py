"""泡・ゼリーの壁紙の 1 コマを組み立てる。

奥から順に、背景 → 泡・ゼリー → エリア → ウィジェットを重ねる。動くのは
泡・ゼリーだけなので、それだけを毎コマ描き、ほかは画面と同じ画素数の
画像として、変わったときにだけ作る（拡大も縮小もしない）。

- ScreenLayout … モニターの並びを、面の上の矩形として持つ
- area_tiles / widget_tiles … エリアとウィジェットの画像を作る
- LayerPainter … その画像作りを別のスレッドで行い、描画を待たせない
- EffectScene … 1 コマぶんを d2d.Surface へ描く

座標は、全てのモニターを囲む矩形（仮想画面）の左上を (0, 0) とする実画素。
窓を作ること、デスクトップへ付けること、コマの間隔は livewall が受け持つ。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from . import render as _render
from . import video as _video
from .effect_look import EffectLook
from .effect_sim import EffectSim
from .livewall import (
    build_overlay_image,
    layered_bitmap_bytes,
    normalize_monitors,
    virtual_screen_rect,
)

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


def _split_groups(groups):
    """場所（rect）を持つエリアと、格子に並べるエリアに分ける。"""
    pinned, grid = [], []
    for index, group in enumerate(groups or ()):
        has_rect = _render._normalise_group(group, index)[3] is not None
        pinned.append(group if has_rect else _BLANK_GROUP)
        grid.append(_BLANK_GROUP if has_rect else group)
    return pinned, grid


def _sized_config(config, layout) -> dict:
    """文字の大きさを、主モニターの高さで決めた値に固定した設定。

    決め方は静止画の壁紙と同じ。仮想画面の高さで決めると、縦に並べた
    モニターで文字が大きくなり過ぎる。
    """
    sized = dict(config or {})
    height = layout.primary[3]
    sized["title_size"] = sized.get("title_size") or max(20, height // 34)
    sized["item_size"] = sized.get("item_size") or max(15, height // 52)
    return sized


def area_tiles(groups, layout, config=None) -> tuple:
    """エリアの層。場所を持つ物はその場所へ、残りは主モニターの格子へ描く。"""
    config = _sized_config(config, layout)
    left, top, width, height = layout.primary
    if layout.screens == (layout.primary,):
        placed = [(groups, 0, 0, width, height)]
    else:
        pinned, grid = _split_groups(groups)
        placed = [(grid, left, top, width, height),
                  (pinned, 0, 0, layout.width, layout.height)]
    tiles = ()
    for part, x, y, part_width, part_height in placed:
        image = build_overlay_image(part, part_width, part_height, config)
        if image is not None:
            tiles += cut_tiles(image, x, y, layout)
    return tiles


def widget_area_rects(groups, layout, config=None) -> dict:
    """ウィジェットを載せられるエリアの矩形を、主モニターの座標で返す。

    ウィジェットは主モニターに描くので、別のモニターにあるエリアは除く
    （そこを指すウィジェットは、既定の位置に出る）。
    """
    left, top, width, height = layout.primary
    pinned, grid = _split_groups(groups)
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


class _Screen:
    """モニター 1 台ぶんの、動きと背景。"""

    def __init__(self, rect, sim, background):
        self.rect = rect
        self.sim = sim
        self.background = background   # 色 (r, g, b) か、BGRX のバイト列


class EffectScene:
    """泡・ゼリーの壁紙の、今の 1 コマ。

    advance() で動きを進め、draw() で面へ描く。どちらも描画のスレッド
    から呼ぶ。面が作り直されたら、筆と画像は draw() が作り直す。
    """

    # 描く順（奥から）
    LAYERS = ("areas", "widgets")

    def __init__(self, mode, layout, config=None, seed=None):
        self.mode = mode
        self._config = config
        self._seed = seed
        self._backgrounds = {}
        self._screens = []
        self._tiles = {name: () for name in self.LAYERS}
        self._surface = None
        self._generation = None
        self._images = {}        # 層の名前 -> [(画像, Tile)]
        self.relayout(layout)

    @property
    def sims(self) -> list:
        return [screen.sim for screen in self._screens]

    def relayout(self, layout) -> None:
        """モニターの並びを替える。大きさが同じモニターの動きは続ける。"""
        kept = {}
        for screen in self._screens:
            kept.setdefault(screen.rect[2:], []).append(screen.sim)
        sizes = {rect[2:] for rect in layout.screens}
        self._backgrounds = {
            size: self._backgrounds.get(size) or self._make_background(size)
            for size in sizes}
        self._screens = []
        for rect in layout.screens:
            size = rect[2:]
            sims = kept.get(size)
            sim = sims.pop(0) if sims else EffectSim(self.mode, size, self._seed)
            self._screens.append(_Screen(rect, sim, self._backgrounds[size]))
        self.layout = layout
        self._surface = None     # 背景と筆を作り直させる

    def _make_background(self, size):
        """静止画の壁紙と同じ背景。1 色だけなら、画像を持たずに色で返す。"""
        image = _render.backdrop(*size, self._config)
        extrema = image.getextrema()
        if all(low == high for low, high in extrema):
            return tuple(low for low, _high in extrema)
        return image.tobytes("raw", "BGRX")

    def set_tiles(self, name, tiles) -> None:
        """エリアかウィジェットの層を差し替える。動きには触らない。"""
        if tiles == self._tiles[name]:
            return
        self._tiles[name] = tiles
        if self._surface is not None:
            for image, _tile in self._images.pop(name, ()):
                self._surface.discard(image)

    def advance(self, seconds) -> None:
        for screen in self._screens:
            screen.sim.step(seconds)

    def _prepare(self, surface) -> None:
        """この面で使う筆と画像をそろえる。"""
        if (surface is not self._surface
                or surface.generation != self._generation):
            self._images = {}
            self._looks = []
            self._pictures = {}
            for screen in self._screens:
                size = screen.rect[2:]
                self._looks.append(
                    EffectLook(surface, screen.sim, screen.rect[:2]))
                if isinstance(screen.background, bytes) \
                        and size not in self._pictures:
                    self._pictures[size] = surface.bitmap(
                        screen.background, *size, opaque=True)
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
        for screen, look in zip(self._screens, self._looks):
            # 泡は画面の外から入って来るので、隣のモニターへはみ出させない。
            surface.push_clip(*screen.rect)
            picture = self._pictures.get(screen.rect[2:])
            if picture is not None:
                surface.draw_bitmap(picture, *screen.rect)
            else:
                surface.fill(
                    (*(value / 255 for value in screen.background), 1))
            look.draw(screen.sim)
            surface.pop_clip()
        surface.transform()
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
