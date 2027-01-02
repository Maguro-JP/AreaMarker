"""Wallpaper rendering for AreaMarker.

Draws the desktop areas produced by the grouping step (``group_items``)
as a grid of translucent, rounded panels over a dark background.  Each
panel shows the area name as a heading followed by the names of the
items that belong to that area.

The input is intentionally permissive so it can consume whatever shape
the grouping code produces:

* each group may be a mapping ``{"area": area, "items": [...]}``, a flat
  mapping ``{"name": ..., "color": ..., "items": [...]}``, an object with
  ``area``/``items`` (or ``name``/``color``/``items``) attributes, or a
  two-element ``(area, items)`` pair;
* an area may be a mapping, an object with ``name``/``color``
  attributes, or a plain string (just the name);
* a colour may be a ``"#rrggbb"`` string, an ``(r, g, b)`` tuple/list,
  or a CSS colour name;
* an item may be a string, a mapping with a ``name`` key, or an object
  with a ``name`` attribute;
* a group (or its area) may carry a ``rect`` — an ``(x0, y0, x1, y1)``
  tuple in image coordinates, as produced by
  :mod:`areamarker.positions`.  Groups with a rect are drawn at that
  position; groups without one are laid out in the grid as before;
* a group (or its area) may carry ``enabled``; groups with
  ``enabled`` set to a false value are not drawn.

Style options understood by :func:`render_wallpaper`'s ``config``
(on top of :data:`DEFAULT_CONFIG`):

* ``background_image``: path or PIL image laid under the panels
  (cover-fitted).  A ``background`` value that is a path to an
  existing image file is treated the same way.
* ``area_opacity``: fill opacity as a percent (0-100); ``None``
  keeps the legacy ``fill_alpha``.
* ``fill_enabled`` / ``border_enabled``: switch the panel fill and
  the panel border on or off independently.
* ``name_enabled`` / ``items_enabled``: draw the area names and the item
  lists, independently.  ``text_enabled`` is the older switch for both,
  used when the newer key is absent.
* ``border_color``: one colour for every border; ``None`` uses each
  area's own colour.
* ``border_width``: border thickness; ``None`` keeps
  ``outline_width``.
* ``border_opacity``: border opacity as a percent (0-100); ``None``
  keeps the legacy ``outline_alpha``.
* ``widget_layer``: callable ``(image, area_rects)`` invoked last,
  after the panels and texts are drawn, so a widget layer (see
  :mod:`areamarker.widgets`) can draw on top.  ``area_rects`` maps
  each drawn area name to its ``(x0, y0, x1, y1)`` panel rect.  It is
  not called when there are no areas (the empty message is shown).
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .config import items_enabled, name_enabled
from .frames import name_below, rounded

__all__ = ["render_wallpaper", "DEFAULT_CONFIG"]

#: Fallback colours used for areas that do not carry their own colour.
PALETTE = [
    (66, 135, 245),    # blue
    (52, 199, 123),    # green
    (245, 166, 35),    # amber
    (171, 71, 188),    # purple
    (239, 83, 80),     # red
    (38, 198, 218),    # cyan
    (255, 112, 67),    # orange
    (158, 204, 81),    # lime
]

DEFAULT_CONFIG = {
    "background": (24, 26, 32),   # dark solid background
    "margin": 32,                 # gap between screen edge and grid
    "gap": 24,                    # gap between panels
    "padding": 20,                # inner padding of a panel
    "radius": 24,                 # corner radius of a panel
    "corner_shape": "square",     # "square" ignores the radius, "round" uses it
    "fill_alpha": 56,             # translucency of the panel fill
    "outline_alpha": 200,         # translucency of the panel outline
    "outline_width": 3,
    "background_image": None,     # image laid under the panels
    "area_opacity": None,         # fill opacity percent (None -> fill_alpha)
    "fill_enabled": True,         # draw the panel fill
    "border_enabled": True,       # draw the panel border
    "border_color": None,         # one border colour (None -> area colour)
    "border_width": None,         # border thickness (None -> outline_width)
    "border_opacity": None,       # border opacity percent (None -> outline_alpha)
    "name_enabled": True,         # draw area names
    "items_enabled": True,        # draw item lists
    "max_items": 12,              # item names drawn per area
    "title_size": None,           # None -> derived from height
    "item_size": None,            # None -> derived from height
    "title_color": (255, 255, 255),
    "item_color": (225, 228, 235),
    "muted_color": (160, 165, 178),
    "widget_layer": None,         # callable (image, area_rects) drawn last
    "empty_message": "表示するエリアがありません",
    "empty_submessage": "デスクトップに物が置かれると、ここにエリア分けが表示されます",
}


def _windows_fonts(*names):
    """Windows のフォントフォルダにある候補の絶対パスを返す。

    Windows 以外では空を返し、無い場所を探し回らないようにする。
    名前だけを渡すと Pillow は大文字と小文字を区別して探すので、
    区別しない OS の側に任せられる絶対パスにする。
    """
    if os.name != "nt":
        return ()
    folder = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    return tuple(os.path.join(folder, name) for name in names)


# 游ゴシックと MS ゴシックは Windows 11 の標準、メイリオは日本語の追加機能。
# https://learn.microsoft.com/typography/fonts/windows_11_font_list
_WINDOWS_FONTS = _windows_fonts("YuGothM.ttc", "meiryo.ttc", "msgothic.ttc")
_WINDOWS_BOLD_FONTS = _windows_fonts(
    "YuGothB.ttc", "meiryob.ttc", "msgothic.ttc")

# Windows では英数字も日本語と同じ書体にする。文字の種類で書体が変わらず、
# 文字列を渡さずにフォントを選ぶウィジェット（ctx.font）でも日本語が出る。
_FONT_CANDIDATES = _WINDOWS_FONTS + (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSans.ttf",
)
_FONT_BOLD_CANDIDATES = _WINDOWS_BOLD_FONTS + (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "DejaVuSans-Bold.ttf",
)
# DejaVu has no Japanese glyphs, so strings containing CJK characters
# fall back to a CJK font when one is installed.
_CJK_FONT_CANDIDATES = _WINDOWS_FONTS + (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "NotoSansCJK-Regular.ttc",
)
_CJK_FONT_BOLD_CANDIDATES = _WINDOWS_BOLD_FONTS + (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "NotoSansCJK-Bold.ttc",
)

_FONT_CACHE = {}


def _find_font(candidates, size):
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, IOError):
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # very old Pillow without size support
        return ImageFont.load_default()


def _has_cjk(text):
    return any("\u3000" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"
               or "\uff00" <= ch <= "\uffef" for ch in text)


def _font_for(text, size, bold=False):
    """Pick a font that can actually draw ``text``.

    Windows uses its own Japanese fonts for everything.  Elsewhere
    DejaVuSans is preferred; if the text contains CJK characters and a
    CJK font (Noto Sans CJK) is available, that is used instead so the
    characters do not turn into boxes.
    """
    cjk = _has_cjk(text)
    key = (size, bold, cjk)
    if key not in _FONT_CACHE:
        if cjk:
            candidates = _CJK_FONT_BOLD_CANDIDATES if bold \
                else _CJK_FONT_CANDIDATES
            font = None
            for path in candidates:
                try:
                    font = ImageFont.truetype(path, size)
                    break
                except (OSError, IOError):
                    continue
            if font is None:
                candidates = _FONT_BOLD_CANDIDATES if bold \
                    else _FONT_CANDIDATES
                font = _find_font(candidates, size)
        else:
            candidates = _FONT_BOLD_CANDIDATES if bold \
                else _FONT_CANDIDATES
            font = _find_font(candidates, size)
        _FONT_CACHE[key] = font
    return _FONT_CACHE[key]


# アイコンを囲むエリアの名前。余白のうち、文字に使う割合。残りは縁に
# 掛からない分。
_NAME_BAND = 5 / 6
# 枠の線に掛からないように縮めるのは、この大きさ（細かさ 1 のときの画素）まで。
_NAME_LEAST = 12
# 文字の高さを測る字。フォントの寸法は、字の形より上下に広いことがある。
_TALL_CJK, _TALL_LATIN = "国", "lg"
# 名前の左右に空ける幅（細かさ 1 のときの画素）。丸い角に掛からない分。
_NAME_SIDE = 18
# 幅の狭い枠では、左右に空けるのを、枠の幅のこの割合までにする。
_NAME_SIDE_MOST = 0.12
# 長い名前は、省略する前に、余白に入る大きさのこの割合まで縮める。
_NAME_SHRINK = 0.6


def _get(obj, *names, default=None):
    """Read the first present key/attribute among ``names`` from obj."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return default


def _parse_color(value, fallback):
    """Normalise a colour spec to an ``(r, g, b)`` tuple."""
    if value is None:
        return fallback
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(int(c) for c in value[:3])
    if isinstance(value, str):
        try:
            return ImageColor.getrgb(value)
        except ValueError:
            return fallback
    return fallback


def _parse_rect(value):
    """Normalise a rect spec to an ``(x0, y0, x1, y1)`` int tuple."""
    if value is None:
        return None
    try:
        parts = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    if len(parts) != 4:
        return None
    x0, y0, x1, y1 = (int(round(v)) for v in parts)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _clamp_rect(rect, width, height):
    """Clamp ``rect`` so it lies inside a ``width`` x ``height`` image."""
    x0, y0, x1, y1 = rect
    x0 = max(0, min(x0, width - 1))
    y0 = max(0, min(y0, height - 1))
    x1 = max(x0 + 1, min(x1, width))
    y1 = max(y0 + 1, min(y1, height))
    return x0, y0, x1, y1


def _item_name(item):
    if isinstance(item, str):
        return item
    name = _get(item, "name", "title", "label", "filename", "path")
    return str(name) if name is not None else str(item)


def _percent_alpha(value, fallback):
    """Convert an opacity percent (0-100) to a 0-255 alpha value."""
    try:
        pct = float(value)
    except (TypeError, ValueError):
        return fallback
    pct = min(100.0, max(0.0, pct))
    return int(round(255 * pct / 100.0))


def _load_background_image(cfg, width, height):
    """Return the background image cover-fitted to (width, height).

    The source is ``background_image`` (a path or a PIL image), or a
    ``background`` value that points at an existing image file.
    Returns ``None`` when there is no usable background image.
    """
    source = cfg.get("background_image")
    if source is None:
        candidate = cfg.get("background")
        if isinstance(candidate, (str, os.PathLike)) \
                and os.path.isfile(candidate):
            source = candidate
    if source is None:
        return None
    try:
        if isinstance(source, Image.Image):
            img = source.convert("RGB")
        else:
            with Image.open(source) as opened:
                img = opened.convert("RGB")
    except (OSError, IOError, ValueError):
        return None
    if img.size == (width, height):
        return img
    scale = max(width / img.width, height / img.height)
    size = (max(1, round(img.width * scale)),
            max(1, round(img.height * scale)))
    img = img.resize(size, Image.LANCZOS)
    x = (img.width - width) // 2
    y = (img.height - height) // 2
    return img.crop((x, y, x + width, y + height))


def backdrop(width, height, config=None):
    """Return the picture behind the areas as an RGB image.

    The background image cover-fitted to the size when there is a usable
    one, a plain colour otherwise.
    """
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update(config)
    image = _load_background_image(cfg, width, height)
    if image is None:
        color = _parse_color(cfg["background"], (24, 26, 32))
        image = Image.new("RGB", (width, height), color)
    return image


def _normalise_group(group, index):
    """Return ``(name, (r, g, b), [item names], rect, enabled)``.

    ``rect`` is the group's ``(x0, y0, x1, y1)`` position when the
    group (or its area) carries one, else ``None``.  ``enabled`` is
    False when the group (or its area) carries a false ``enabled``.
    """
    if isinstance(group, (tuple, list)) and len(group) == 2 \
            and not isinstance(group, str):
        area, items = group
    else:
        area = _get(group, "area", "group", default=group)
        items = _get(group, "items", "entries", "files", default=())
        # Flat mapping/object: the group itself describes the area.
        if area is group and _get(group, "name", "title") is not None:
            area = group
    if isinstance(area, str):
        name, color = area, None
    else:
        name = _get(area, "name", "title", "label", default="")
        color = _get(area, "color", "colour", "rgb")
    fallback = PALETTE[index % len(PALETTE)]
    names = [_item_name(it) for it in (items or ())]
    rect = _parse_rect(_get(group, "rect", "bounds", "bbox"))
    if rect is None and not isinstance(area, str):
        rect = _parse_rect(_get(area, "rect", "bounds", "bbox"))
    enabled = _get(group, "enabled")
    if enabled is None and not isinstance(area, str):
        enabled = _get(area, "enabled")
    enabled = True if enabled is None else bool(enabled)
    return str(name), _parse_color(color, fallback), names, rect, enabled


def _fit_text(draw, text, font, max_width):
    """Truncate ``text`` with an ellipsis so it fits ``max_width``."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ellipsis, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def _layout_panels(groups, width, height, config=None):
    """エリアのパネル配置を決め、(cfg, panels) を返す（純粋関数）。

    panels は (x0, y0, x1, y1, 名前, 色, 物の並び, 元のグループ) の並び。
    描画と area_rects の両方がこの配置を使うため、描くエリアと、
    ウィジェットの area 配置は必ず一致する。
    """
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update(config)
        cfg["name_enabled"] = name_enabled(config)
        cfg["items_enabled"] = items_enabled(config)
    width = int(width)
    height = int(height)

    normalised = []
    for index, group in enumerate(groups or ()):
        name, color, items, rect, enabled = _normalise_group(
            group, index
        )
        if items and enabled:
            normalised.append((name, color, items, rect, group))

    margin = int(cfg["margin"])
    gap = int(cfg["gap"])
    # rect を持つグループはその位置に、残りは格子に描く。
    grid_total = sum(1 for entry in normalised if entry[3] is None)
    cols = rows = 0
    cell_w = cell_h = 0.0
    if grid_total:
        cols = max(1, math.ceil(
            math.sqrt(grid_total * width / max(1, height))))
        rows = math.ceil(grid_total / cols)
        cell_w = (width - 2 * margin - (cols - 1) * gap) / cols
        cell_h = (height - 2 * margin - (rows - 1) * gap) / rows

    panels = []
    grid_i = 0
    for name, color, items, rect, group in normalised:
        if rect is not None:
            x0, y0, x1, y1 = _clamp_rect(rect, width, height)
        else:
            col, row = grid_i % cols, grid_i // cols
            grid_i += 1
            x0 = margin + col * (cell_w + gap)
            y0 = margin + row * (cell_h + gap)
            x1, y1 = x0 + cell_w, y0 + cell_h
        panels.append((x0, y0, x1, y1, name, color, items, group))
    return cfg, panels


def area_rects(groups, width, height, config=None):
    """エリア名 -> パネル矩形 (x0, y0, x1, y1) の対応を返す（純粋関数）。

    配置は描画と同じ規則（_layout_panels を共用）。
    ウィジェットの area 配置が使う。
    """
    return _named_rects(_layout_panels(groups, width, height, config)[1])


def _named_rects(panels):
    return {
        name: (int(round(x0)), int(round(y0)),
               int(round(x1)), int(round(y1)))
        for x0, y0, x1, y1, name, *_rest in panels
    }


def line_width(cfg):
    """枠の線の太さ。線を描かない設定なら 0。"""
    if not cfg["border_enabled"]:
        return 0
    width = cfg["border_width"]
    return int(cfg["outline_width"] if width is None else width)


def corner_radius(cfg) -> int:
    """設定から決まる、枠の角の丸み（画素）。角張った四角なら 0。"""
    return int(cfg["radius"]) if cfg["corner_shape"] == "round" else 0


def draw_name(draw, place, name, cfg, size, scale=1.0, below=False, lined=True):
    """アイコンを囲むエリアの名前を、余白の範囲 place に描く。

    枠の線とアイコンの間の、中央に置く。大きすぎる文字は、そこに入る大きさまで
    小さくする。線が太くて読める大きさでは入らないときは、アイコンではなく線に
    重ねる。below は、線が place の下の端を通るかどうか（でなければ上の端）。
    lined が偽なら、線も丸い角も place の外にあるとみなし、幅を全部使って、
    アイコンから遠い側へ寄せる。
    返すのは描いた範囲 (左, 上, 右, 下)。名前を出さない設定と、書ける余白が
    無い（place が無い）ときは、何も描かずに None を返す。
    """
    if not cfg["name_enabled"] or not place:
        return None
    left, top, right, bottom = place
    size = min(size, max(1, round((bottom - top) * _NAME_BAND)))
    line = line_width(cfg) if lined else 0
    top, bottom = (top, bottom - line) if below else (top + line, bottom)
    tall = _TALL_CJK if _has_cjk(name) else _TALL_LATIN
    while True:
        font = _font_for(name, size, bold=True)
        _left, high, _right, low = font.getbbox(tall, anchor="ms")
        if low - high <= bottom - top - 2 \
                or size <= _NAME_LEAST * max(1.0, scale):
            break
        size -= 1
    # 名前の長さで大きさが変わっても、文字の下の線はそろえる。
    lowest, highest = math.floor(bottom - 1 - low), math.ceil(top + 1 - high)
    baseline = round((top + bottom - high - low) / 2) if lined \
        else lowest if below else highest
    baseline = max(baseline, highest) if below else min(baseline, lowest)
    side = round(min(_NAME_SIDE * scale, _NAME_SIDE_MOST * (right - left))) \
        if lined else 0
    room = right - left - 2 * side
    smallest = max(1, math.ceil(size * _NAME_SHRINK))
    while size > smallest and draw.textlength(name, font=font) > room:
        size -= 1
        font = _font_for(name, size, bold=True)
    entry = {"xy": ((left + right) / 2, baseline), "font": font, "anchor": "ms",
             "text": _fit_text(draw, name, font, room)}
    draw.text(**entry, fill=_parse_color(cfg["title_color"], (255, 255, 255)))
    return draw.textbbox(**entry)


def draw_panel_text(draw, place, name, items, cfg, title_size, item_size):
    """エリア 1 つの見出しと物の一覧を描く。place は (左, 上, 右)。

    設定の name_enabled と items_enabled がオフの物は描かず、その分を詰める。
    返すのは、描いた最初の行の範囲 (左, 上, 右, 下)。何も描かなければ None。
    壁紙のファイルとデスクトップの表示が、同じ並べ方を使うための部品。
    """
    x0, y0, x1 = place
    title_fill = _parse_color(cfg["title_color"], (255, 255, 255)) \
        + (255,)
    item_fill = _parse_color(cfg["item_color"], (225, 228, 235)) \
        + (255,)
    muted_fill = _parse_color(cfg["muted_color"], (160, 165, 178)) \
        + (255,)
    padding = int(cfg["padding"])
    max_items = int(cfg["max_items"])
    tx = x0 + padding
    inner_w = (x1 - x0) - 2 * padding
    y = y0 + padding
    first_box = None
    if cfg["name_enabled"]:
        title_font = _font_for(name, title_size, bold=True)
        heading = _fit_text(draw, name, title_font, inner_w)
        draw.text((tx, y), heading, font=title_font, fill=title_fill)
        first_box = draw.textbbox((tx, y), heading, font=title_font)
        y += title_size + max(8, title_size // 3)
    if not cfg["items_enabled"]:
        return first_box
    shown = items[:max_items]
    line_h = item_size + max(6, item_size // 3)
    for item_name in shown:
        raw = "• " + item_name
        item_font = _font_for(raw, item_size)
        line = _fit_text(draw, raw, item_font, inner_w)
        draw.text((tx, y), line, font=item_font, fill=item_fill)
        if first_box is None:
            first_box = draw.textbbox((tx, y), line, font=item_font)
        y += line_h
    rest = len(items) - len(shown)
    if rest > 0:
        more = f"+{rest}件"
        draw.text((tx, y), more,
                  font=_font_for(more, item_size),
                  fill=muted_fill)
    return first_box


def render_wallpaper(groups, width, height, config=None):
    """Render the area layout as a wallpaper image.

    :param groups: sequence of groups as produced by ``group_items``
        (area + item names).  Areas without items are skipped.
    :param width: image width in pixels.
    :param height: image height in pixels.
    :param config: optional mapping overriding :data:`DEFAULT_CONFIG`.
        See the module docstring for the style options
        (``background_image``, ``area_opacity``, ``fill_enabled``,
        ``border_enabled``, ``border_color``, ``border_width``,
        ``border_opacity``).
    :returns: a :class:`PIL.Image.Image` in RGB mode.
    """
    width = int(width)
    height = int(height)
    cfg, placed = _layout_panels(groups, width, height, config)

    image = backdrop(width, height, cfg)
    draw = ImageDraw.Draw(image)

    title_size = cfg["title_size"] or max(20, height // 34)
    item_size = cfg["item_size"] or max(15, height // 52)

    if not placed:
        _draw_empty_message(draw, width, height, cfg,
                            title_size, item_size)
        return image

    fill_alpha = int(cfg["fill_alpha"])
    if cfg.get("area_opacity") is not None:
        fill_alpha = _percent_alpha(cfg["area_opacity"], fill_alpha)
    outline_alpha = int(cfg["outline_alpha"])
    if cfg.get("border_opacity") is not None:
        outline_alpha = _percent_alpha(cfg["border_opacity"],
                                       outline_alpha)
    border_rgb = None
    if cfg.get("border_color") is not None:
        border_rgb = _parse_color(cfg["border_color"], None)

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    radius = corner_radius(cfg)
    for x0, y0, x1, y1, _name, color, _items, group in placed:
        fill = color + (fill_alpha,) if cfg["fill_enabled"] else None
        outline = None
        if cfg["border_enabled"]:
            outline_rgb = border_rgb if border_rgb is not None else color
            outline = outline_rgb + (outline_alpha,)
        if fill is None and outline is None:
            # Pillow draws a white frame even for fill=None/outline=None,
            # so skip the call entirely when both are off.
            continue
        look = {"fill": fill, "outline": outline,
                "width": line_width(cfg) if outline is not None else 1}
        edges = _get(group, "edges", default=())
        if len(edges) > 4 and radius:
            odraw.polygon(rounded(edges, radius), **look)
        elif len(edges) > 4:
            if fill is not None:
                odraw.polygon(rounded(edges, 0), fill=fill)
            if outline is not None:
                # 太い線の多角形は、へこむ角が欠けるので、内側を抜いた形で塗る。
                line = Image.new("L", image.size, 0)
                pen = ImageDraw.Draw(line)
                pen.polygon(rounded(edges, 0), fill=255)
                pen.polygon(rounded(edges, 0, look["width"]), fill=0)
                odraw.bitmap((0, 0), line, fill=outline)
        else:
            odraw.rounded_rectangle([x0, y0, x1, y1], radius=radius, **look)
    image = Image.alpha_composite(image.convert("RGBA"), overlay) \
        .convert("RGB")
    draw = ImageDraw.Draw(image)

    for x0, y0, x1, _y1, name, _color, items, group in placed:
        text = cfg
        if _get(group, "edges"):
            # 名前は、アイコンに重ならない余白に出す。一覧は、枠からはみ出さない
            # よう、いちばん上の辺の下に並べる。そこに名前があれば、その下から。
            place = _get(group, "name_place")
            named = draw_name(draw, place, name, cfg, title_size,
                              below=name_below(group["edges"], place))
            text = {**cfg, "name_enabled": False}
            (x0, y0, *_), (x1, *_) = group["edges"][:2]
            if named and place[1] == y0:
                y0 = max(y0, place[3] - int(cfg["padding"]))
        draw_panel_text(draw, (x0, y0, x1), name, items, text,
                        title_size, item_size)

    widget_layer = cfg.get("widget_layer")
    if callable(widget_layer):
        widget_layer(image, _named_rects(placed))
    return image


def _draw_empty_message(draw, width, height, cfg, title_size, item_size):
    message = cfg["empty_message"]
    sub = cfg["empty_submessage"]
    title_font = _font_for(message, title_size, bold=True)
    mw = draw.textlength(message, font=title_font)
    draw.text(((width - mw) / 2, height / 2 - 40), message,
              font=title_font, fill=cfg["title_color"])
    if sub:
        item_font = _font_for(sub, item_size)
        sw = draw.textlength(sub, font=item_font)
        draw.text(((width - sw) / 2, height / 2 + 8), sub,
                  font=item_font, fill=cfg["muted_color"])


if __name__ == "__main__":  # pragma: no cover - manual sample
    sample = [
        {"name": "Work", "color": "#4287f5",
         "items": ["report.docx", "slides.pptx", "budget.xlsx"]},
        {"name": "Games", "color": "#34c77b",
         "items": ["game-a.lnk", "game-b.lnk"]},
    ]
    render_wallpaper(sample, 1280, 720).save(
        os.path.join(os.path.dirname(__file__), os.pardir,
                     "sample_wallpaper.png"))
