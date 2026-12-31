"""デスクトップに出す 1 コマを組み立てる。

奥から順に、モニターごとの背景 → エリア → エリアの文字 → ウィジェットを
重ねる。エリアの見た目は、動かない物（still）・泡・ゼリーの 3 つで、
モニターごとに選べる。泡・ゼリーの体だけは毎コマ形を作り直し、背景と文字と
ウィジェットは、画面と同じ画素数の画像として、変わったときにだけ作る。

- ScreenLayout … モニターの並びと、それぞれに出す物
- area_layer … エリアの置き場所と、その文字の画像を作る
- widget_tiles … ウィジェットの画像を作る
- LayerPainter … その画像作りを別のスレッドで行い、描画を待たせない
- EffectScene … 1 コマぶんを d2d.Surface へ描く

エリアの一覧の座標は、主モニターの左上を (0, 0) とする画面の座標。面の
座標は、全てのモニターを囲む矩形（仮想画面）の左上を (0, 0) とする。
どちらも実画素。窓を作ること、デスクトップへ付けること、コマの間隔は
livewall が受け持つ。
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field, replace

from . import render as _render
from .config import animation_enabled, animation_frames, monitor_content
from .effect_look import AreaStyle, EffectLook, StillLook
from .effect_sim import MODES, AreaPanel, EffectSim
from .monitors import home_of, normalize_monitors, virtual_screen_rect
from .positions import DEFAULT_PADDING

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScreenLayout:
    """モニターの並びと、それぞれに出す物。

    left と top は、仮想画面の左上が画面の座標でどこにあるか。contents は
    monitors と同じ順の config.MonitorContent。
    """

    left: int
    top: int
    width: int
    height: int
    monitors: tuple
    contents: tuple

    @classmethod
    def from_monitors(cls, monitors, config=None) -> "ScreenLayout":
        """モニターの一覧と設定から作る。1 台も無ければ ValueError。"""
        monitors = normalize_monitors(monitors)
        bounds = virtual_screen_rect(monitors)
        if bounds is None:
            raise ValueError("有効なモニター領域がありません")
        # 複製表示では、同じ矩形が 2 回出ることがある。
        monitors = tuple({m.rect: m for m in reversed(monitors)}.values())[::-1]
        return cls(*bounds, monitors, tuple(
            monitor_content(config or {}, monitor) for monitor in monitors))

    @property
    def primary(self):
        """主モニターの番号。"""
        return next((index for index, monitor in enumerate(self.monitors)
                     if monitor.primary), 0)

    def screen(self, index) -> tuple:
        """モニターの、面の上の (左, 上, 幅, 高さ)。"""
        monitor = self.monitors[index]
        return (monitor.x - self.left, monitor.y - self.top,
                monitor.width, monitor.height)

    def shown(self) -> list:
        """何かを描くモニターの番号。"""
        return [index for index, content in enumerate(self.contents)
                if content.look is not None]


@dataclass(frozen=True)
class Tile:
    """面の (left, top) へそのまま置く画像。data は乗算済みの BGRA。"""

    left: int
    top: int
    width: int
    height: int
    data: bytes


@dataclass(frozen=True, eq=False)
class Picture:
    """モニター 1 台の背景。1 色なら color だけ、絵なら BGRX の data を持つ。"""

    width: int
    height: int
    color: tuple | None = None
    data: bytes | bytearray | None = None

    @classmethod
    def from_image(cls, image) -> "Picture":
        """RGB 画像から作る。1 色だけの絵は、画像を持たずに色にする。"""
        extrema = image.getextrema()
        if all(low == high for low, high in extrema):
            return cls(*image.size, color=tuple(low for low, _high in extrema))
        return cls(*image.size, data=image.tobytes("raw", "BGRX"))


def premultiplied(image) -> bytes:
    """RGBA 画像を、色にアルファを掛けた BGRA のバイト列にする。"""
    from PIL import Image, ImageChops

    red, green, blue, alpha = image.split()
    return Image.merge("RGBA", (
        ImageChops.multiply(blue, alpha), ImageChops.multiply(green, alpha),
        ImageChops.multiply(red, alpha), alpha)).tobytes()


def cut_tile(image, left, top) -> tuple:
    """(left, top) に置く RGBA 画像から、何も無い縁を落とした Tile を作る。

    描かれた所が無ければ空の組を返す。
    """
    used = image.getchannel("A").getbbox()
    if used is None:
        return ()
    part = image.crop(used)
    return (Tile(left + used[0], top + used[1], *part.size,
                 premultiplied(part)),)


@dataclass(frozen=True)
class AreaLayer:
    """エリアの層。panels は見た目 -> 体の置き場所、tiles は上に置く文字。"""

    panels: dict = field(default_factory=dict)
    tiles: tuple = ()


#: 縦（横長でないときは横）がこの画素数の画面を、細かさ 1 とする。
_USUAL_HEIGHT = 1080
#: アイコンの上の余白のうち、見出しに使う割合。残りは縁に掛からない分。
_TITLE_BAND = 20 / DEFAULT_PADDING
#: 見出しを書くのに要る、いちばん低い高さ（画素）。これより狭ければ書かない。
_LEAST_TITLE = 8
#: 見出しの左右に空ける幅（細かさ 1 のときの画素）。丸い角に掛からない分。
_TITLE_SIDE = 18
#: 長い名前は、省略する前に、余白に入る大きさのこの割合まで縮める。
_TITLE_SHRINK = 0.6


# 描かないエリアの代わりに置く物。並び順で決まる既定の色をずらさない。
_BLANK_GROUP = {"name": "", "items": ()}


def _pinned(groups, layout):
    """場所を持つエリアを (モニターの番号, 面の上の矩形, 名前, 色, 物, 余白,
    名前を下に書くか) で返す。見えないエリアは除く。"""
    for index, group in enumerate(groups or ()):
        name, color, items, rect, enabled = _render._normalise_group(
            group, index)
        if rect is None or not items or not enabled:
            continue
        home = home_of(rect, layout.monitors)
        if home is None or layout.contents[home].look is None:
            continue
        screen = layout.monitors[home]
        x0, y0, x1, y1 = rect
        yield home, (
            max(x0, screen.x) - layout.left, max(y0, screen.y) - layout.top,
            min(x1, screen.right) - layout.left,
            min(y1, screen.bottom) - layout.top,
        ), name, color, items, _render._get(
            group, "pad", default=DEFAULT_PADDING), bool(
            _render._get(group, "name_below", default=False))


def _grid(groups, layout, config):
    """場所を持たないエリアを、主モニターの格子に並べて返す。

    返すのは (描く設定, 主モニターの中での配置)。
    """
    _left, _top, width, height = layout.screen(layout.primary)
    if layout.contents[layout.primary].look is None:
        groups = ()
    return _render._layout_panels(
        [_BLANK_GROUP if _render._normalise_group(group, index)[3] else group
         for index, group in enumerate(groups or ())], width, height, config)


def _panel_of(rect, name, color, items, screen) -> AreaPanel:
    left, top, width, height = screen
    return AreaPanel(
        name=name, rect=tuple(map(float, rect)),
        bounds=(left, top, left + width, top + height),
        color=tuple(color[:3]), items=tuple(items),
        scale=max(0.5, min(width, height) / _USUAL_HEIGHT))


def _title_only(draw, panel, cfg, size, band, below=False):
    """場所を持つエリアの見出しを、高さ band の余白に描き、範囲を返す。

    丸い角を避けるため中央に置く。余白より大きい文字はアイコンの後ろに
    隠れるので、余白に入る大きさまで小さくする。画面の上端に触れるエリアは
    上の余白が欠けていてアイコンと重なるため、下の余白に描く。below なら、
    いつも下に描く。余白が狭くて読める大きさにならないときは描かない。
    名前を出さない設定なら、何も描かずに None を返す。
    """
    if not cfg["name_enabled"] or band < _LEAST_TITLE:
        return None
    size = min(size, band)
    left, top, right, bottom = panel.rect
    width, height = round(right) - round(left), round(bottom) - round(top)
    room = width - 2 * round(_TITLE_SIDE * panel.scale)
    font = _render._font_for(panel.name, size, bold=True)
    ascent, descent = font.getmetrics()
    at_bottom = below or (
        top <= panel.bounds[1] and bottom < panel.bounds[3])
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
    見えていて、一覧を描くと重なるため。文字の大きさは画面の高さで決める。
    設定の name_enabled がオフなら名前を、items_enabled がオフなら一覧を作らない。
    """
    from PIL import Image, ImageDraw

    cfg, placed = _grid(groups, layout, config)
    panels, tiles = {}, ()

    def add(home, panel, write):
        nonlocal tiles
        if cfg["name_enabled"] or cfg["items_enabled"]:
            height = layout.monitors[home].height
            title_size = cfg["title_size"] or max(20, height // 34)
            # 文字は、格子の端数を落とした画素の上に描く。にじませないため。
            x0, y0, x1, y1 = map(round, panel.rect)
            image = Image.new(
                "RGBA", (max(1, x1 - x0), max(1, y1 - y0)), (0, 0, 0, 0))
            box = write(ImageDraw.Draw(image), panel, title_size,
                        cfg["item_size"] or max(15, height // 52))
            if box is not None:
                panel = replace(panel, title=(
                    x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3]))
                tiles += cut_tile(image, x0, y0)
        look = layout.contents[home].look
        panels[look] = (*panels.get(look, ()), panel)

    home = layout.primary
    screen = layout.screen(home)
    for x0, y0, x1, y1, name, color, items in placed:
        add(home, _panel_of(
            (x0 + screen[0], y0 + screen[1], x1 + screen[0], y1 + screen[1]),
            name, color, items, screen),
            lambda draw, panel, title_size, item_size: _render.draw_panel_text(
                draw, (0, 0, round(panel.rect[2]) - round(panel.rect[0])),
                panel.name, list(panel.items), cfg, title_size, item_size))
    for home, rect, name, color, items, pad, below in _pinned(
            groups, layout):
        add(home, _panel_of(rect, name, color, items, layout.screen(home)),
            lambda draw, panel, title_size, _item_size, pad=pad, below=below:
            _title_only(draw, panel, cfg, title_size,
                        max(1, round(pad * _TITLE_BAND)), below))
    return AreaLayer(panels, tiles)


def widget_tiles(draw_layer, groups, layout, config=None) -> tuple:
    """ウィジェットの層。draw_layer(画像, エリアの矩形) が主モニターへ描く。

    エリアの矩形は {名前: 主モニターの中での矩形}。別のモニターにあるエリアは
    除く（そこを指すウィジェットは、既定の位置に出る）。
    """
    from PIL import Image

    if layout.contents[layout.primary].look is None:
        return ()
    left, top, width, height = layout.screen(layout.primary)
    rects = _render._named_rects(_grid(groups, layout, config)[1])
    for home, (x0, y0, x1, y1), name, *_rest in _pinned(groups, layout):
        if home == layout.primary:
            rects[name] = (x0 - left, y0 - top, x1 - left, y1 - top)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw_layer(image, rects)
    return cut_tile(image, left, top)


class LayerPainter:
    """1 つの層を別のスレッドで作り、できた物を描画のスレッドへ渡す。

    paint() は request() のたびと、interval 秒ごとに呼ばれる。失敗しても
    スレッドは続き、前の層がそのまま残る。None は、変わっていないことを
    表す。
    """

    def __init__(self, paint, interval=None, name="層", made=None):
        self._paint = paint
        self._interval = interval
        self._name = name
        self._made = made or (lambda: None)      # 新しい層ができたら呼ぶ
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
                stopped = self._stopped
            if result is not None and not stopped:
                self._made()


class EffectScene:
    """デスクトップの、今の 1 コマ。

    advance() で動きを進め、draw() で面へ描く。どちらも描画のスレッド
    から呼ぶ。面が作り直されたら、筆と画像は draw() が作り直す。
    """

    # エリアの上に重ねる画像（奥から）。"areas" はエリアの文字、"leaving" は
    # 消えていく途中の文字。
    LAYERS = ("leaving", "areas", "widgets")
    #: エリアの切り替わりに、1 秒に何コマかける物として長さを決めるか。
    FADE_FPS = 30

    def __init__(self, layout, config=None, seed=None):
        config = config or {}
        self.sims = {mode: EffectSim(mode, seed) for mode in MODES}
        self._still = ()         # 動かないエリア
        self._leaving = ()       # 消えていく途中の、動かないエリア
        self._arriving = frozenset()     # 現れる途中のエリアと文字
        self._fade = 1.0         # 切り替わりの進み具合。1 で終わり
        self._fade_time = (animation_frames(config) / self.FADE_FPS
                           if animation_enabled(config) else 0.0)
        self._style = AreaStyle.from_config(config)
        self._tiles = {name: () for name in self.LAYERS}
        self._pictures = {}      # モニターの見分け -> Picture
        self._live = {}          # 動く背景の名前 -> Picture か VideoFrame
        self._surface = None
        self._generation = None
        self._images = {}        # 層の名前 -> [(画像, Tile)]
        self._painted = {}       # Picture -> 画像
        self._live_images = {}   # 動く背景の名前 -> (画像, 今の絵)
        self.layout = layout
        self._ready = False      # エリアを 1 度でも受け取ったか

    @staticmethod
    def place_key(monitor) -> tuple:
        """背景をどのモニターの物か見分ける値。大きさが変われば別の物。"""
        return monitor.id or monitor.rect[:2], monitor.width, monitor.height

    @property
    def moving(self) -> bool:
        """次のコマで絵が変わるか。背景の動画と写真は含まない。"""
        return self._fade < 1 or (self._style.visible and any(
            sim.bodies for sim in self.sims.values()))

    def relayout(self, layout) -> None:
        """モニターの並びを替える。エリアの揺れは続ける。

        新しい並びで作った層が set_areas() に届くまで、エリアは画面の同じ所に
        描く。左や上にモニターが増えると面の原点が動くので、ずらしておかないと、
        動いていないエリアまで動いた物として揺れる。
        """
        dx, dy = self.layout.left - layout.left, self.layout.top - layout.top
        self._end_fade()
        if dx or dy:
            for sim in self.sims.values():
                sim.shift(dx, dy)
            self._still = tuple(replace(
                panel, rect=_moved(panel.rect, dx, dy),
                bounds=_moved(panel.bounds, dx, dy)) for panel in self._still)
            self._tiles = {name: tuple(
                replace(tile, left=tile.left + dx, top=tile.top + dy)
                for tile in tiles) for name, tiles in self._tiles.items()}
            self._images = {}
        self.layout = layout

    def _end_fade(self) -> None:
        self._fade, self._leaving = 1.0, ()
        self._arriving = frozenset()
        self.set_tiles("leaving", ())

    def set_areas(self, layer) -> None:
        """エリアを差し替える。変わっていないエリアの揺れは続く。"""
        for mode, sim in self.sims.items():
            sim.update(layer.panels.get(mode, ()))
        still = tuple(layer.panels.get("still", ()))
        old = {*self._still, *self._tiles["areas"]}
        new = {*still, *layer.tiles}
        if self._ready and self._fade_time and old != new:
            self._leaving = tuple(p for p in self._still if p not in new)
            self._arriving = frozenset(new - old)
            self.set_tiles("leaving", tuple(
                tile for tile in self._tiles["areas"] if tile not in new))
            self._fade = 0.0
        self._ready = True
        self._still = still
        self.set_tiles("areas", layer.tiles)

    def set_tiles(self, name, tiles) -> None:
        """エリアの上に重ねる画像を差し替える。動きには触らない。"""
        if tiles == self._tiles[name]:
            return
        self._tiles[name] = tiles
        if self._surface is not None:
            for image, _tile in self._images.pop(name, ()):
                self._surface.discard(image)

    def set_pictures(self, pictures) -> None:
        """動かない背景を {place_key: Picture} で差し替える。"""
        self._pictures = dict(pictures)
        for picture in set(self._painted) - set(self._pictures.values()):
            self._surface.discard(self._painted.pop(picture))

    def set_live(self, name, picture) -> None:
        """動く背景の今の絵を差し替える。None なら、動かない背景に戻す。"""
        if picture is None:
            self._live.pop(name, None)
        else:
            self._live[name] = picture

    @staticmethod
    def live_key(content, monitor):
        """モニターが映す動く背景の名前。動かない背景なら None。"""
        if content.look is None:
            return None
        if content.background == "video":
            return "video", content.path
        if content.background == "photo":
            return "photo", (monitor.width, monitor.height)
        return None

    def advance(self, seconds) -> None:
        for sim in self.sims.values():
            sim.step(seconds)
        if self._fade < 1:
            self._fade = min(1.0, self._fade + seconds / self._fade_time)
            if self._fade >= 1:
                self._end_fade()

    def _prepare(self, surface) -> None:
        """この面で使う筆と画像をそろえる。"""
        if (surface is not self._surface
                or surface.generation != self._generation):
            self._images, self._painted, self._live_images = {}, {}, {}
            self._looks = {mode: EffectLook(surface, mode, self._style)
                           for mode in self.sims}
            self._still_look = StillLook(surface, self._style)
            self._surface = surface
            self._generation = surface.generation
        for name in self.LAYERS:
            if name not in self._images:
                self._images[name] = [
                    (surface.bitmap(tile.data, tile.width, tile.height), tile)
                    for tile in self._tiles[name]]

    def _picture(self, monitor):
        """モニターに敷く、動かない背景。無ければ None。

        大きさが変わったモニターには、新しい絵が届くまで前の絵を敷く。
        """
        key = self.place_key(monitor)
        return self._pictures.get(key) or next(
            (picture for (name, *_size), picture in self._pictures.items()
             if name == key[0]), None)

    def ready(self, index) -> bool:
        """index 番のモニターに敷く背景が、もうあるか。"""
        monitor = self.layout.monitors[index]
        return (self.live_key(self.layout.contents[index], monitor) in self._live
                or self._picture(monitor) is not None)

    def _live_image(self, surface, name, picture):
        """動く背景の画像を、今の絵にして返す。"""
        image, last = self._live_images.get(name, (None, None))
        if picture is last:
            return image
        if last is not None and (last.width, last.height) == (
                picture.width, picture.height):
            surface.update_bitmap(image, picture.data, picture.width)
        else:
            if image is not None:
                surface.discard(image)
            image = surface.bitmap(
                picture.data, picture.width, picture.height, opaque=True)
        self._live_images[name] = image, picture
        return image

    def _draw_background(self, surface, index) -> None:
        monitor, content = self.layout.monitors[index], self.layout.contents[index]
        rect = self.layout.screen(index)
        # モニターごとに切り抜き、背景をその画面だけに描く。
        surface.push_clip(*rect)
        name = self.live_key(content, monitor)
        if name in self._live:
            picture = self._live[name]
            surface.draw_cover(self._live_image(surface, name, picture),
                               (picture.width, picture.height), *rect)
        else:
            picture = self._picture(monitor)
            if picture is not None and picture.data is not None:
                if picture not in self._painted:
                    self._painted[picture] = surface.bitmap(
                        picture.data, picture.width, picture.height,
                        opaque=True)
                size = picture.width, picture.height
                if size == rect[2:]:
                    surface.draw_bitmap(self._painted[picture], *rect)
                else:
                    surface.draw_cover(self._painted[picture], size, *rect)
            else:
                # 絵がまだ無い所は、窓に穴があいていて見えない。
                color = picture.color if picture is not None else (0, 0, 0)
                surface.fill((*(value / 255 for value in color), 1))
        surface.pop_clip()

    def draw(self, surface) -> None:
        """1 コマを描く。surface.begin() と end() の間で呼ぶ。"""
        self._prepare(surface)
        for index, content in enumerate(self.layout.contents):
            if content.look is not None:
                self._draw_background(surface, index)

        def opacity(entry):
            return self._fade if entry in self._arriving else 1.0

        for panel in self._leaving:
            self._still_look.draw(panel, 1 - self._fade)
        for panel in self._still:
            self._still_look.draw(panel, opacity(panel))
        for mode, sim in self.sims.items():
            self._looks[mode].draw(sim)
        for name in self.LAYERS:
            for image, tile in self._images[name]:
                surface.draw_bitmap(
                    image, tile.left, tile.top, tile.width, tile.height,
                    1 - self._fade if name == "leaving" else opacity(tile))


def _moved(rect, dx, dy) -> tuple:
    return rect[0] + dx, rect[1] + dy, rect[2] + dx, rect[3] + dy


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
