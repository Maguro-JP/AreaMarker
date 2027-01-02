"""設定画面の部品。黒地に白い文字、オレンジの差し色でそろえた tkinter の部品集。

使い方の流れは次のとおり。

    root = tk.Tk()
    theme = Theme.install(root)          # 色、文字、拡大率を決める
    page = ScrollPage(root)
    page.pack(fill="both", expand=True)
    card = Card(page.body, "表示", "エリアの見せ方を選びます。")
    card.pack(fill="x")
    Toggle(card.body, "名称を表示する", variable, ui_id="show_name").pack(fill="x")

約束ごと:

- 大きさはすべて 100% 表示での画素で渡す。拡大率はここで掛ける。
- 値は tk の変数とつなぐ。変数を書き換えると部品に、部品を操作すると変数に届く。
- command は、使う人が操作して値が変わったときだけ引数なしで呼ぶ。
- 操作できる部品には ui_id を付けられる。find(root, ui_id) で取り出し、
  invoke() や choose() で操作できる。
- Tab で移り、Space、Enter、矢印で操作できる。
"""
from __future__ import annotations

import ctypes
import io
import math
import re
import sys
import tkinter as tk
from dataclasses import dataclass
from tkinter import colorchooser
from tkinter import font as tkfont
from typing import Any, Callable

from PIL import Image, ImageColor, ImageDraw, ImageOps

# --- 色 -------------------------------------------------------------------
# 文字と背景の組は、すべて 4.5:1 以上になるよう選んである（試験で確かめる）。

BG = "#0B0B0C"            # ウィンドウの地
SIDEBAR = "#101012"       # 左の一覧の地
SURFACE = "#161618"       # カードの地
FIELD = "#0F0F11"         # 入力欄、一覧の地
RAISED = "#242428"        # 押せる物の地
HOVER = "#303036"         # 押せる物に重ねたとき
PRESSED = "#1B1B1E"       # 押している間
LINE = "#2A2A2F"          # 飾りの線
BORDER = "#74747C"        # 押せる物の輪郭
TEXT = "#F4F1EC"          # 主な文字
MUTED = "#B3AFA8"         # 補足の文字
DISABLED = "#8A8780"      # 使えない物の文字
ACCENT = "#FF7A1A"        # 差し色
ACCENT_HOVER = "#FF9445"
ACCENT_PRESSED = "#E8660A"
ACCENT_SOFT = "#2C1A0D"   # 選択中の地
SELECTED = "#5A2F10"      # 一覧で選んでいる行の地
ON_ACCENT = "#170A00"     # 差し色に載せる文字
DANGER = "#FF6A5E"        # 警告の文字と印（警告だけに使う）
DANGER_SOFT = "#2C1412"
FOCUS = "#F4F1EC"         # フォーカスの輪

# --- 間隔（100% 表示での画素） ----------------------------------------------

SPACE_XS = 4
SPACE_S = 8
SPACE_M = 12
SPACE_L = 20
SPACE_XL = 32
RADIUS = 4                # 押せる物の角
CARD_RADIUS = 8
CONTROL_HEIGHT = 40

# --- 文字 -----------------------------------------------------------------

UI_FAMILIES = (
    "Yu Gothic UI", "Meiryo UI", "Meiryo", "Hiragino Sans",
    "Noto Sans CJK JP", "Noto Sans JP", "IPAPGothic", "IPAGothic",
)
NUMBER_FAMILIES = ("Bahnschrift", "Segoe UI")
FONT_ROLES = {            # 役目: (大きさ, 太さ)
    "title": (24, "bold"),
    "section": (16, "bold"),
    "body": (14, "normal"),
    "strong": (14, "bold"),
    "helper": (13, "normal"),
    "small": (12, "normal"),
    "number": (18, "normal"),
}
MIN_SCALE = 1.0
MAX_SCALE = 3.0
_SUPERSAMPLE = 8


def contrast(first: str, second: str) -> float:
    """2 つの色のコントラスト比（WCAG の計算）。"""
    def luminance(color: str) -> float:
        parts = []
        for channel in ImageColor.getrgb(color)[:3]:
            c = channel / 255
            parts.append(c / 12.92 if c <= 0.04045
                         else ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# --- Windows のウィンドウ -----------------------------------------------------

def _windows_library(name: str):
    if not sys.platform.startswith("win"):
        return None
    return ctypes.WinDLL(name)


def _window_handle(window) -> int:
    """枠まで含めたウィンドウのハンドル。"""
    return int(window.wm_frame(), 16)


def detect_scale(window) -> float:
    """このウィンドウに要る拡大率。1.0 が 100%。

    Windows が引き伸ばして見せるウィンドウでは 96 dpi が返るので、1.0 になる。
    二重に大きくはならない。
    """
    dpi = 96.0
    try:
        user32 = _windows_library("user32")
        if user32 is not None:
            user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
            user32.GetDpiForWindow.restype = ctypes.c_uint
            dpi = float(user32.GetDpiForWindow(window.winfo_id())) or 96.0
    except (OSError, AttributeError):
        dpi = float(window.winfo_fpixels("1i"))
    return min(MAX_SCALE, max(MIN_SCALE, dpi / 96.0))


def dark_title_bar(window) -> bool:
    """渡したウィンドウだけ、題名の帯を暗くする。できなければ何もしない。"""
    try:
        dwmapi = _windows_library("dwmapi")
        user32 = _windows_library("user32")
        if dwmapi is None or user32 is None:
            return False
        handle = ctypes.c_void_p(_window_handle(window))
        on = ctypes.c_int(1)
        # 20 が今の番号、19 は Windows 10 の古い版の番号。
        done = False
        for attribute in (20, 19):
            if dwmapi.DwmSetWindowAttribute(
                    handle, attribute, ctypes.byref(on), 4) == 0:
                done = True
                break
        red, green, blue = ImageColor.getrgb(BG)
        color = ctypes.c_int(red | green << 8 | blue << 16)
        # 35 は題名の帯の色。Windows 11 だけで効く。
        dwmapi.DwmSetWindowAttribute(handle, 35, ctypes.byref(color), 4)
        # 枠だけを描き直す（位置、大きさ、重なり、選択中の状態は変えない）。
        user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0037)
        return done
    except (OSError, AttributeError, ValueError, tk.TclError):
        return False


# --- 線のアイコン ------------------------------------------------------------
# 24 x 24 のます目に置く。("l", 点の並び) は折れ線、("p", ...) は閉じた線、
# ("o", 囲み) は円、("a", 囲み, 始, 終) は弧、("d", x, y) は点、
# ("r", 囲み) は四角。

ICONS: dict[str, tuple] = {
    "area": (("l", 3, 8, 3, 4, 8, 4), ("l", 16, 4, 21, 4, 21, 8),
             ("l", 21, 16, 21, 20, 16, 20), ("l", 8, 20, 3, 20, 3, 16),
             ("l", 8, 12, 16, 12)),
    "effect": (("l", 2, 12, 6, 12, 9, 4, 14, 20, 17, 12, 22, 12),),
    "style": (("l", 4, 6, 20, 6), ("l", 4, 12, 20, 12), ("l", 4, 18, 20, 18),
              ("k", 8, 6), ("k", 16, 12), ("k", 11, 18)),
    "image": (("r", 3, 4, 21, 20), ("l", 3, 17, 9, 11, 13, 15, 16, 12, 21, 17),
              ("d", 15.5, 8.5)),
    "photoframe": (("r", 2, 4, 22, 20), ("r", 6, 8, 18, 16)),
    "video": (("r", 3, 5, 21, 19), ("p", 10, 9, 15, 12, 10, 15)),
    "group": (("r", 2, 3, 22, 21), ("r", 5, 7, 11, 13), ("r", 13, 7, 19, 13),
              ("l", 6, 17, 18, 17)),
    "widget": (("r", 3, 3, 10, 13), ("r", 14, 3, 21, 9),
               ("r", 14, 13, 21, 21), ("r", 3, 17, 10, 21)),
    "monitor": (("r", 2, 4, 22, 16), ("l", 12, 16, 12, 20),
                ("l", 7, 20, 17, 20)),
    "power": (("a", 4, 5, 20, 21, -50, 230), ("l", 12, 3, 12, 11)),
    "clock": (("o", 3, 3, 21, 21), ("l", 12, 7, 12, 12, 16, 14)),
    "text": (("l", 5, 8, 5, 5, 19, 5, 19, 8), ("l", 12, 5, 12, 19),
             ("l", 9, 19, 15, 19)),
    "folder": (("p", 3, 5, 9, 5, 11, 8, 21, 8, 21, 19, 3, 19),),
    "eye": (("p", 2, 12, 6, 7, 12, 5, 18, 7, 22, 12, 18, 17, 12, 19, 6, 17),
            ("o", 9, 9, 15, 15)),
    "eye_off": (("p", 2, 12, 6, 7, 12, 5, 18, 7, 22, 12, 18, 17, 12, 19, 6, 17),
                ("l", 4, 20, 20, 4)),
    "gear": (("o", 8, 8, 16, 16), ("l", 12, 2, 12, 8), ("l", 12, 16, 12, 22),
             ("l", 2, 12, 8, 12), ("l", 16, 12, 22, 12)),
    "play": (("p", 7, 4, 19, 12, 7, 20),),
    "pause": (("l", 8, 5, 8, 19), ("l", 16, 5, 16, 19)),
    "plus": (("l", 12, 4, 12, 20), ("l", 4, 12, 20, 12)),
    "minus": (("l", 4, 12, 20, 12),),
    "close": (("l", 5, 5, 19, 19), ("l", 19, 5, 5, 19)),
    "check": (("l", 4, 12, 10, 18, 20, 6),),
    "undo": (("l", 8, 4, 3, 9, 8, 14), ("l", 3, 9, 15, 9),
             ("a", 9, 9, 21, 19, -90, 90), ("l", 15, 19, 8, 19)),
    "trash": (("l", 3, 6, 21, 6), ("l", 9, 6, 9, 3, 15, 3, 15, 6),
              ("l", 5, 6, 6, 21, 18, 21, 19, 6)),
    "up": (("l", 5, 15, 12, 8, 19, 15),),
    "down": (("l", 5, 9, 12, 16, 19, 9),),
    "info": (("o", 3, 3, 21, 21), ("l", 12, 11, 12, 17), ("d", 12, 7.5)),
    "alert": (("p", 12, 3, 22, 20, 2, 20), ("l", 12, 9, 12, 14),
              ("d", 12, 17)),
}


def icon_image(name: str, pixels: int, color: str) -> Image.Image:
    """線のアイコンを、指定の画素数で描く。"""
    zoom = max(4, math.ceil(96 / pixels))
    side = pixels * zoom
    unit = side / 24
    # 小さく描くときも線が細りすぎないよう、1.3 画素を下限にする。
    width = max(round(1.7 * unit), round(1.3 * zoom))
    image = Image.new("RGBA", (side, side), (*ImageColor.getrgb(color), 0))
    draw = ImageDraw.Draw(image)

    def dot(x, y, r):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def line(points, closed=False):
        pts = [(x * unit, y * unit) for x, y in zip(points[::2], points[1::2])]
        if closed:
            pts.append(pts[0])
        draw.line(pts, fill=color, width=width)
        for x, y in pts:
            dot(x, y, width / 2)

    for kind, *a in ICONS[name]:
        if kind == "l":
            line(a)
        elif kind == "p":
            line(a, closed=True)
        elif kind == "r":
            line((a[0], a[1], a[2], a[1], a[2], a[3], a[0], a[3]), closed=True)
        elif kind == "d":
            dot(a[0] * unit, a[1] * unit, width * 0.8)
        elif kind == "k":
            dot(a[0] * unit, a[1] * unit, width * 1.6)
        else:
            half = width / 2
            box = (a[0] * unit - half, a[1] * unit - half,
                   a[2] * unit + half, a[3] * unit + half)
            if kind == "o":
                draw.ellipse(box, outline=color, width=width)
            else:
                draw.arc(box, a[4], a[5], fill=color, width=width)
    return image.resize((pixels, pixels), Image.Resampling.LANCZOS)


def _corner_image(radius: int, fill: str, border: str, line: int) -> Image.Image:
    """角の丸い四角の、左上の角だけの絵。外側は透ける。"""
    zoom = _SUPERSAMPLE
    size = radius * zoom
    image = Image.new("RGBA", (size, size), (*ImageColor.getrgb(border), 0))
    draw = ImageDraw.Draw(image)
    # 2 倍の円の左上 4 分の 1 が、そのまま角になる。
    draw.ellipse((0, 0, size * 2 - 1, size * 2 - 1), fill=border)
    inset = line * zoom
    if line < radius:
        draw.ellipse((inset, inset, size * 2 - 1 - inset, size * 2 - 1 - inset),
                     fill=fill)
    return image.resize((radius, radius), Image.Resampling.LANCZOS)


# --- 土台 -----------------------------------------------------------------

class Theme:
    """1 つのルートに 1 つだけある、大きさ・文字・絵の置き場。"""

    def __init__(self, root: tk.Tk, scale: float | None = None):
        self.root = root
        self.scale = detect_scale(root) if scale is None else float(scale)
        installed = set(tkfont.families(root))
        self.family = next(
            (name for name in UI_FAMILIES if name in installed),
            tkfont.nametofont("TkDefaultFont", root=root).actual("family"))
        self.number_family = next(
            (name for name in NUMBER_FAMILIES if name in installed), self.family)
        self.fonts = {
            # 負の大きさは画素の指定。OS の拡大率を二重に掛けないため。
            role: tkfont.Font(
                root=root, size=-self.px(size), weight=weight,
                family=self.number_family if role == "number" else self.family)
            for role, (size, weight) in FONT_ROLES.items()
        }
        self.keyboard = True   # 直前の操作がキーボードなら輪を見せる
        self._photos: dict[tuple, tk.PhotoImage] = {}
        self._ids: dict[str, Any] = {}
        self._popup = None
        root.configure(bg=BG)
        # 「all」に付けると、より細かい Tab の割り当てに負けて届かない。
        root.bind("<KeyPress>", self._on_key, add="+")
        root.bind_all("<ButtonPress>", self._on_press, add="+")
        root.bind_all("<FocusIn>", self._on_focus, add="+")
        # X では、ホイールが 4 番と 5 番のボタンとして届く。
        self._wheel_buttons = (
            (4, 5) if root.tk.call("tk", "windowingsystem") == "x11" else ())
        for sequence in ("<MouseWheel>",
                         *(f"<Button-{n}>" for n in self._wheel_buttons)):
            root.bind_all(sequence, self._on_wheel, add="+")
        root.bind_all("<Prior>", lambda e: self._page_key(e, -1), add="+")
        root.bind_all("<Next>", lambda e: self._page_key(e, 1), add="+")
        self._title_bar_done = False
        root.bind("<Map>", self._on_map, add="+")

    @classmethod
    def install(cls, root: tk.Tk, scale: float | None = None) -> "Theme":
        """root に用意する。用意済みなら、それを返す。"""
        found = getattr(root, "_ui_theme", None)
        if found is None:
            found = root._ui_theme = cls(root, scale)
        return found

    @classmethod
    def of(cls, widget) -> "Theme":
        """その部品が載っているルートの Theme。無ければ用意する。"""
        return cls.install(widget._root())

    # 大きさと絵

    def px(self, value: float) -> int:
        """100% 表示での画素を、今の拡大率の画素に直す。"""
        if value == 0:
            return 0
        return max(1, int(value * self.scale + 0.5))

    def photo(self, image: Image.Image) -> tk.PhotoImage:
        """Pillow の絵を tk の絵にする。返った物は呼んだ側で持ち続ける。"""
        buffer = io.BytesIO()
        if image.mode == "RGB":
            image.save(buffer, "PPM")
        else:
            image.convert("RGBA").save(buffer, "PNG", compress_level=1)
        return tk.PhotoImage(master=self.root, data=buffer.getvalue())

    def icon(self, name: str, size: float, color: str) -> tk.PhotoImage:
        """線のアイコン。size は 100% 表示での画素。"""
        key = ("icon", name, self.px(size), color)
        if key not in self._photos:
            self._photos[key] = self.photo(icon_image(*key[1:]))
        return self._photos[key]

    def _corners(self, radius, fill, border, line) -> list[tk.PhotoImage]:
        photos = []
        for index in range(4):
            key = ("corner", radius, fill, border, line, index)
            if key not in self._photos:
                image = _corner_image(radius, fill, border, line)
                if index in (1, 3):
                    image = ImageOps.mirror(image)
                if index in (2, 3):
                    image = ImageOps.flip(image)
                self._photos[key] = self.photo(image)
            photos.append(self._photos[key])
        return photos

    def round_rect(self, canvas, x0, y0, x1, y1, *, radius=RADIUS, fill=RAISED,
                   border=None, line=1, tags=()):
        """角の丸い四角を描く。座標は実際の画素、radius と line は 100% での値。

        角だけを絵にするので、大きさが変わっても作り直さずに済む。
        """
        edge = border or fill
        r = max(1, min(self.px(radius), int((x1 - x0) // 2), int((y1 - y0) // 2)))
        w = self.px(line)
        nw, ne, sw, se = self._corners(r, fill, edge, w)

        def rect(ax, ay, bx, by, color):
            if bx > ax and by > ay:
                canvas.create_rectangle(ax, ay, bx, by, fill=color, width=0,
                                        tags=tags)

        rect(x0 + r, y0, x1 - r, y1, fill)
        rect(x0, y0 + r, x1, y1 - r, fill)
        if edge != fill:
            rect(x0 + r, y0, x1 - r, y0 + w, edge)
            rect(x0 + r, y1 - w, x1 - r, y1, edge)
            rect(x0, y0 + r, x0 + w, y1 - r, edge)
            rect(x1 - w, y0 + r, x1, y1 - r, edge)
        for photo, x, y in ((nw, x0, y0), (ne, x1 - r, y0),
                            (sw, x0, y1 - r), (se, x1 - r, y1 - r)):
            canvas.create_image(x, y, image=photo, anchor="nw", tags=tags)

    def control_rect(self, canvas, x0, y0, x1, y1, *, focus=False, gap=SURFACE,
                     radius=RADIUS, **look):
        """押せる物の形。focus なら、外側に輪、その内側に隙間を入れる。"""
        if focus:
            self.round_rect(canvas, x0, y0, x1, y1, radius=radius,
                            fill=gap, border=FOCUS, line=2)
            inset = self.px(4)
            x0, y0, x1, y1 = x0 + inset, y0 + inset, x1 - inset, y1 - inset
            radius = max(2, radius - 2)
        self.round_rect(canvas, x0, y0, x1, y1, radius=radius, **look)

    def elide(self, role: str, text: str, width: int, *,
              keep_end: bool = False) -> str:
        """幅に入らない文字を「…」で詰める。

        ふだんは末尾を、keep_end なら中ほどを省く。番号や拡張子で見分ける
        ファイル名には、後の方を使う。
        """
        font = self.fonts[role]
        if font.measure(text) <= width:
            return text

        def short(count):
            tail = count // 2 if keep_end else 0
            return text[:count - tail] + "…" + text[len(text) - tail:]

        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if font.measure(short(middle)) <= width:
                low = middle
            else:
                high = middle - 1
        return short(low)

    # 部品の名簿

    def register(self, ui_id: str | None, widget) -> None:
        if not ui_id:
            return
        if self.find(ui_id, None) is not None:
            raise ValueError(f"ui_id が重なっています: {ui_id}")
        self._ids[ui_id] = widget

    def find(self, ui_id: str, *default):
        """ui_id の部品。無ければ default、それも無ければ KeyError。"""
        widget = self._ids.get(ui_id)
        if widget is not None:
            try:
                if widget.winfo_exists():
                    return widget
            except tk.TclError:
                pass
            del self._ids[ui_id]
        if default:
            return default[0]
        raise KeyError(ui_id)

    def ids(self) -> list[str]:
        """今ある部品の ui_id を、作った順に返す。"""
        return [key for key in list(self._ids) if self.find(key, None)]

    # 画面全体の出来事

    def _on_map(self, event):
        if event.widget is self.root and not self._title_bar_done:
            self._title_bar_done = True
            dark_title_bar(self.root)

    def _on_key(self, _event=None):
        if not self.keyboard:
            self.keyboard = True
            focused = focused_part(self.root)
            if isinstance(focused, _Control):
                focused.redraw()

    def _on_press(self, event):
        if event.num in self._wheel_buttons:
            return
        self.keyboard = False
        popup = self._popup
        if popup and event.widget not in (popup, popup.owner):
            popup.close(refocus=False)

    def _on_focus(self, event):
        # 入れ物にも同じ出来事が届くので、フォーカスを持つ部品だけを見る。
        if self.keyboard and isinstance(event.widget, tk.Misc) and (
                focused_part(self.root) is event.widget):
            self.reveal(event.widget)

    def reveal(self, widget) -> None:
        """スクロールの中にある部品を、見える所まで送る。"""
        page = widget.master
        while page is not None:
            if isinstance(page, ScrollPage):
                page.see(widget)
                return
            page = page.master

    def _on_wheel(self, event):
        if event.num in self._wheel_buttons:
            notches = 1.0 if event.num == 5 else -1.0
        elif sys.platform == "darwin":
            notches = -float(event.delta)
        else:
            notches = -event.delta / 120
        widget = event.widget
        while isinstance(widget, tk.Misc):
            if isinstance(widget, (tk.Listbox, tk.Text)):
                # 中の一覧が送れるときは、一覧だけが動く。
                if tuple(widget.yview()) != (0.0, 1.0):
                    return
            elif hasattr(widget, "wheel"):
                if self._popup and widget is not self._popup:
                    self._popup.close(refocus=False)
                widget.wheel(notches)
                return
            widget = widget.master

    def _page_key(self, event, direction):
        widget = event.widget
        if isinstance(widget, (tk.Listbox, tk.Text)):
            return
        while isinstance(widget, tk.Misc):
            if isinstance(widget, ScrollPage):
                widget.page(direction)
                return
            widget = widget.master


def find(widget, ui_id: str, *default):
    """widget と同じ画面にある、ui_id の部品を返す。"""
    return Theme.of(widget).find(ui_id, *default)


def focused_part(root):
    """今フォーカスのある部品。ほかのウィンドウに移っているときは None。"""
    try:
        return root.focus_get()
    except (KeyError, tk.TclError):
        return None   # OS の窓が開いている間は、部品として引けない


def _bg(widget) -> str:
    return str(widget.cget("bg"))


def _watch(widget, variable, callback) -> None:
    """変数が書き換わるたびに callback を呼ぶ。部品が消えたらやめる。"""
    if variable is None:
        return
    trace = variable.trace_add("write", lambda *_: callback())

    def stop(event):
        if event.widget is widget:
            try:
                variable.trace_remove("write", trace)
            except tk.TclError:
                pass

    widget.bind("<Destroy>", stop, add="+")


class _Control(tk.Canvas):
    """1 枚の Canvas に描く、押せる部品の土台。"""

    def __init__(self, parent, *, ui_id=None, command=None, width=1, height=1,
                 focusable=True):
        self.theme = Theme.of(parent)
        self.ui_id = ui_id
        self.command = command
        self._enabled = True
        self._over = False
        self._down = False
        self._focusable = focusable
        self._size = (width, height)
        super().__init__(parent, bg=_bg(parent), highlightthickness=0, bd=0,
                         width=width, height=height,
                         takefocus=1 if focusable else 0, cursor="hand2")
        self.theme.register(ui_id, self)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Motion>", self._on_motion)
        self.bind("<ButtonPress-1>", self._on_button_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_button_release)
        self.bind("<FocusIn>", lambda _e: self.redraw())
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<KeyPress>", self._on_key_press)

    # 状態

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self._over = self._down = False
        super().configure(takefocus=1 if enabled and self._focusable else 0,
                          cursor="hand2" if enabled else "arrow")
        self.redraw()

    @property
    def ring(self) -> bool:
        """フォーカスの輪を見せるか。"""
        return (self._enabled and self.theme.keyboard
                and focused_part(self) is self)

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str) or not (cnf or options):
            return super().configure(cnf)
        options = {**(cnf or {}), **options}
        if "state" in options:
            self.set_enabled(str(options.pop("state")) != "disabled")
        if "text" in options:
            self.set_text(options.pop("text"))
        if "command" in options:
            self.command = options.pop("command")
        if "width" in options or "height" in options:
            self._size = (int(options.get("width", self._size[0])),
                          int(options.get("height", self._size[1])))
        return super().configure(**options) if options else None

    config = configure

    def cget(self, key):
        if key == "state":
            return "normal" if self._enabled else "disabled"
        if key == "text":
            return self.text
        return super().cget(key)

    text = ""

    def set_text(self, text: str) -> None:
        self.text = str(text)
        self.redraw()

    # 描く

    def resize(self, width=None, height=None):
        """望む大きさを伝える。変わらなければ何もしない。"""
        size = (width or self._size[0], height or self._size[1])
        if size != self._size:
            self._size = size
            super().configure(width=size[0], height=size[1])

    @property
    def area(self) -> tuple[int, int]:
        """今の幅と高さ。画面に出る前は望んだ大きさ。"""
        width, height = self.winfo_width(), self.winfo_height()
        return (width if width > 1 else self._size[0],
                height if height > 1 else self._size[1])

    def redraw(self) -> None:
        self.delete("all")
        self.paint()

    def paint(self) -> None:
        raise NotImplementedError

    def draw_text(self, x, y, text, role="body", color=TEXT, anchor="w",
                  width=0, justify="left"):
        return self.create_text(x, y, text=text, font=self.theme.fonts[role],
                                fill=color, anchor=anchor, width=width,
                                justify=justify)

    def draw_icon(self, x, y, name, size, color, anchor="center"):
        return self.create_image(x, y, image=self.theme.icon(name, size, color),
                                 anchor=anchor)

    # 操作

    def _run(self):
        if self.command is not None:
            self.command()

    def activate(self) -> None:
        """Space、Enter、クリックで起きること。"""

    def invoke(self) -> None:
        """押したのと同じことを起こす。使えない間は何もしない。"""
        if self._enabled:
            self.activate()

    def _on_configure(self, _event):
        self.redraw()

    def _on_enter(self, _event):
        if self._enabled:
            self._over = True
            self.redraw()

    def _on_leave(self, _event):
        if self._over:
            self._over = False
            self.redraw()

    def _on_motion(self, event):
        pass

    def _on_drag(self, event):
        pass

    def _on_button_press(self, _event):
        if self._enabled:
            self._down = True
            self.focus_set()
            self.redraw()

    def _on_button_release(self, event):
        if not self._down:
            return
        self._down = False
        self.redraw()
        width, height = self.area
        if 0 <= event.x < width and 0 <= event.y < height:
            self.clicked(event)

    def clicked(self, _event) -> None:
        self.invoke()

    def _on_focus_out(self, _event):
        self._down = False
        self.redraw()

    def _on_key_press(self, event):
        if not self._enabled:
            return None
        self.theme._on_key()
        return self.key(event)

    def key(self, event):
        if event.keysym in ("space", "Return", "KP_Enter"):
            self.invoke()
            return "break"
        return None


#: 折り返しで離さないひとかたまり。英数字の語はまとめ、行の頭に来ると
#: 読みにくい記号は前の字に、開くかっこは次の字に付ける。
_WORDS = re.compile(
    r"[「『（]*(?:[!-~]+|[^\s!-~])[、。，．・」』）！？ー…ぁぃぅぇぉっゃゅょァィゥェォッャュョ]*"
    r"|\s")


def fold(text: str, measure: Callable[[str], int], width: int) -> str:
    """text を、measure で測った長さが width に収まるよう改行する。

    tk の折り返しは空白を優先するので、日本語に英数字が混ざると行の途中で
    折れてしまう。日本語はどの字でも折れるものとして、行を埋めてから折る。
    """
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in _WORDS.findall(paragraph):
            if line and measure(line + word) > width:
                lines.append(line.rstrip())
                line = ""
                if word.isspace():
                    continue
            while len(word) > 1 and measure(word) > width:
                # 1 行に入らない語（長いパスなど）は、入る所で切る。
                end = next((n for n in range(len(word) - 1, 1, -1)
                            if measure(word[:n]) <= width), 1)
                lines.append(word[:end])
                word = word[end:]
            line += word
        lines.append(line)
    return "\n".join(lines)


class Text(tk.Label):
    """文字。幅に合わせて自動で折り返す。cget("text") は折り返す前の文。

    折り返す文字は、自分からは幅を求めない。求めると、幅と折り方が互いを
    変え合い、並べ方によっては画面の計算が終わらなくなる。置く側で、
    fill や sticky を使って幅を与える。
    """

    COLORS = {"helper": MUTED, "small": MUTED}

    def __init__(self, parent, text="", role="body", color=None, wrap=True,
                 **options):
        theme = Theme.of(parent)
        super().__init__(
            parent, text=text, font=theme.fonts[role], bg=_bg(parent),
            fg=color or self.COLORS.get(role, TEXT), justify="left",
            anchor="w", bd=0, padx=0, pady=0,
            **{**({"width": 1} if wrap else {}), **options})
        self._font, self._full, self._room = theme.fonts[role], text, None
        if wrap:
            self.bind("<Configure>", self._wrap)

    def configure(self, cnf=None, **options):
        options = {**(cnf or {}), **options} if not isinstance(cnf, str) else {}
        if not options:
            return super().configure(cnf)
        fresh = "text" in options or "image" in options
        self._full = str(options.pop("text", self._full))
        if options:
            super().configure(**options)
        if fresh:
            self._fold()

    config = configure

    def cget(self, key):
        return self._full if key == "text" else super().cget(key)

    def _wrap(self, event):
        if event.width > 1 and self._room != event.width:
            self._room = event.width
            self._fold()

    def _fold(self):
        text, room = self._full, self._room
        if room and text:
            image = str(super().cget("image"))
            if image:
                room -= int(self.tk.call("image", "width", image))
            # 先頭の空白は絵との間隔なので、2 行目からも同じだけ空ける。
            gap = " " if text.startswith(" ") else ""
            text = gap + fold(text[len(gap):], self._font.measure, max(
                1, room - self._font.measure(gap))).replace("\n", "\n" + gap)
        super().configure(text=text)


class _Box(tk.Frame):
    """角の丸い枠。中身は普通の子として置く。"""

    def __init__(self, parent, fill=SURFACE, border=LINE, radius=RADIUS):
        self.theme = Theme.of(parent)
        super().__init__(parent, bg=fill, bd=0, highlightthickness=0)
        self._look = dict(fill=fill, border=border, radius=radius, line=1)
        self._back = tk.Canvas(self, bg=_bg(parent), highlightthickness=0, bd=0)
        self._back.place(x=0, y=0, relwidth=1, relheight=1)
        self._back.bind("<Configure>", lambda _e: self._paint())

    def look(self, **changes):
        if any(self._look[key] != value for key, value in changes.items()):
            self._look.update(changes)
            super().configure(bg=self._look["fill"])
            self._paint()

    def _paint(self):
        self._back.delete("all")
        self.theme.round_rect(self._back, 0, 0, self._back.winfo_width(),
                              self._back.winfo_height(), **self._look)


# --- 置く物 ----------------------------------------------------------------

class PageHeader(tk.Frame):
    """ページの題名と説明。下に目盛りの線を引く。"""

    def __init__(self, parent, title: str, helper: str = ""):
        theme = Theme.of(parent)
        super().__init__(parent, bg=_bg(parent))
        self.title = Text(self, title, "title")
        self.title.pack(fill="x")
        self.helper = Text(self, helper, "helper")
        if helper:
            self.helper.pack(fill="x", pady=(theme.px(4), 0))
        self._rule = tk.Canvas(self, bg=_bg(parent), highlightthickness=0,
                               height=theme.px(9), width=1)
        self._rule.pack(fill="x", pady=(theme.px(SPACE_M), theme.px(SPACE_L)))
        self._rule.bind("<Configure>", self._paint)

    def _paint(self, event):
        px = Theme.of(self).px
        rule, line = self._rule, px(1)
        rule.delete("all")
        rule.create_rectangle(0, 0, event.width, line, fill=LINE, width=0)
        step = px(8)
        for index, x in enumerate(range(0, event.width, step)):
            tall = px(9) if index % 10 == 0 else px(4)
            rule.create_rectangle(x, 0, x + line, tall, width=0,
                                  fill=BORDER if index % 10 == 0 else LINE)
        rule.create_rectangle(0, 0, px(40), px(2), fill=ACCENT, width=0)


class Card(_Box):
    """題名と説明の付いた入れ物。中身は body に、題名の横の物は actions に置く。"""

    def __init__(self, parent, title: str = "", helper: str = ""):
        super().__init__(parent, SURFACE, LINE, CARD_RADIUS)
        px = self.theme.px
        inner = tk.Frame(self, bg=SURFACE)
        inner.pack(fill="both", expand=True, padx=px(SPACE_L), pady=px(SPACE_L))
        head = tk.Frame(inner, bg=SURFACE)
        head.columnconfigure(0, weight=1)
        self.title = Text(head, title, "section")
        self.helper = Text(head, helper, "helper")
        self.actions = tk.Frame(head, bg=SURFACE)
        if title:
            self.title.grid(row=0, column=0, sticky="ew")
        self.actions.grid(row=0, column=1, sticky="e")
        if helper:
            self.helper.grid(row=1, column=0, columnspan=2, sticky="ew",
                             pady=(px(4), 0))
        if title or helper:
            head.pack(fill="x", pady=(0, px(SPACE_M)))
        self.body = tk.Frame(inner, bg=SURFACE)
        self.body.pack(fill="both", expand=True)


class Divider(tk.Frame):
    """区切りの細い線。"""

    def __init__(self, parent):
        super().__init__(parent, bg=LINE, height=Theme.of(parent).px(1))


class Picture(tk.Canvas):
    """見本を映す画面。縦横比を保って収め、四隅に印を付ける。

    show() に Pillow の絵を渡す。ちょうどの大きさで描くときは pixel_size を使う。
    """

    def __init__(self, parent, width: int, height: int, ui_id=None,
                 marks: bool = True):
        self.theme = Theme.of(parent)
        px = self.theme.px
        self._margin = px(10) if marks else 0
        self._marks = marks
        self.pixel_size = (px(width), px(height))
        super().__init__(parent, bg=_bg(parent), highlightthickness=0, bd=0,
                         width=self.pixel_size[0] + self._margin * 2,
                         height=self.pixel_size[1] + self._margin * 2)
        self.theme.register(ui_id, self)
        self.image: Image.Image | None = None
        self._photo = None
        x, y = self._margin, self._margin
        self.create_rectangle(x, y, x + self.pixel_size[0],
                              y + self.pixel_size[1], fill=FIELD, width=0)
        self._item = self.create_image(
            x + self.pixel_size[0] // 2, y + self.pixel_size[1] // 2)
        if marks:
            self._draw_marks()

    def place_of(self, x, y) -> tuple:
        """このウィジェットの (x, y) が、絵のどこに当たるか。"""
        return x - self._margin, y - self._margin

    def _draw_marks(self):
        arm, line = self.theme.px(14), self.theme.px(2)
        right = self.pixel_size[0] + self._margin * 2
        bottom = self.pixel_size[1] + self._margin * 2
        for x, dx in ((0, 1), (right, -1)):
            for y, dy in ((0, 1), (bottom, -1)):
                for w, h in ((arm, line), (line, arm)):
                    self.create_rectangle(x, y, x + dx * w, y + dy * h,
                                          fill=BORDER, width=0)

    def show(self, image: Image.Image) -> None:
        self.image = image
        if image.size != self.pixel_size:
            image = ImageOps.contain(image, self.pixel_size,
                                     Image.Resampling.LANCZOS)
        photo = self.theme.photo(image)
        self.itemconfigure(self._item, image=photo)
        self._photo = photo


# --- ボタンと切り替え ---------------------------------------------------------

_BUTTON_LOOKS = {   # 種類: 状態ごとの (地, 輪郭, 文字)
    "primary": {"normal": (ACCENT, None, ON_ACCENT),
                "over": (ACCENT_HOVER, None, ON_ACCENT),
                "down": (ACCENT_PRESSED, None, ON_ACCENT)},
    "secondary": {"normal": (RAISED, BORDER, TEXT),
                  "over": (HOVER, TEXT, TEXT),
                  "down": (PRESSED, BORDER, TEXT)},
    "text": {"normal": (None, None, TEXT),
             "over": (RAISED, None, TEXT),
             "down": (PRESSED, None, TEXT)},
    "danger": {"normal": (None, DANGER, DANGER),
               "over": (DANGER_SOFT, DANGER, DANGER),
               "down": (PRESSED, DANGER, DANGER)},
}


class Button(_Control):
    """ボタン。kind は primary、secondary、text、danger。"""

    def __init__(self, parent, text: str, command: Callable | None = None, *,
                 kind: str = "secondary", icon: str | None = None,
                 ui_id: str | None = None):
        if kind not in _BUTTON_LOOKS:
            raise ValueError(f"ボタンの種類がありません: {kind}")
        self.kind, self.icon = kind, icon
        super().__init__(parent, ui_id=ui_id, command=command)
        self.set_text(text)

    def set_text(self, text):
        px = self.theme.px
        self.text = str(text)
        width = self.theme.fonts["strong"].measure(self.text)
        width += px(24 if self.kind == "text" else 36)
        if self.icon:
            width += px(24 if self.text else 4)
        self.resize(width, px(CONTROL_HEIGHT))
        self.redraw()

    def paint(self):
        width, height = self.area
        px = self.theme.px
        state = "down" if self._down else "over" if self._over else "normal"
        fill, border, color = _BUTTON_LOOKS[self.kind][state]
        page = _bg(self)
        if not self._enabled:
            fill = None if self.kind == "text" else PRESSED
            border = None if self.kind == "text" else LINE
            color = DISABLED
        self.theme.control_rect(self, 0, 0, width, height, focus=self.ring,
                                gap=page, fill=fill or page, border=border)
        role = "body" if self.kind == "text" else "strong"
        text_width = self.theme.fonts[role].measure(self.text)
        total = text_width + (px(24 if self.text else 16) if self.icon else 0)
        x = (width - total) // 2
        if self.icon:
            self.draw_icon(x, height // 2, self.icon, 16, color, "w")
            x += px(24)
        item = self.draw_text(x, height // 2, self.text, role, color)
        if self.kind == "text" and self._enabled:
            # 枠が無くても押せると分かるよう、下線を引く。
            left, _top, right, bottom = self.bbox(item)
            self.create_rectangle(left, bottom, right, bottom + px(1), width=0,
                                  fill=TEXT if self._over else BORDER)

    def activate(self):
        self._run()


class Toggle(_Control):
    """オンとオフの切り替え。行のどこを押しても切り替わる。"""

    def __init__(self, parent, text: str, variable: tk.Variable, *,
                 helper: str = "", command=None, ui_id: str | None = None):
        self.text, self.helper, self.variable = text, helper, variable
        super().__init__(parent, ui_id=ui_id, command=command,
                         width=Theme.of(parent).px(280))
        _watch(self, variable, self.redraw)
        self.redraw()

    @property
    def value(self) -> bool:
        try:
            return bool(self.variable.get())
        except (tk.TclError, ValueError):
            return False

    def set_helper(self, helper: str) -> None:
        self.helper = str(helper)
        self.redraw()

    def paint(self):
        px = self.theme.px
        width = self.area[0]
        on = self.value
        switch_w, switch_h = px(48), px(26)
        room = max(px(80), width - switch_w - px(68))
        pad = px(9)
        color = TEXT if self._enabled else DISABLED
        fonts = self.theme.fonts
        label = self.draw_text(0, pad, fold(
            self.text, fonts["body"].measure, room), "body", color, "nw")
        bottom = self.bbox(label)[3]
        if self.helper:
            note = self.draw_text(
                0, bottom + px(2),
                fold(self.helper, fonts["helper"].measure, room), "helper",
                MUTED if self._enabled else DISABLED, "nw")
            bottom = self.bbox(note)[3]
        height = max(px(44), bottom + pad)
        self.resize(height=height)
        if not self.helper:
            self.move(label, 0, (height - (bottom - pad)) // 2 - pad)

        # 輪の分をいつも空けておき、フォーカスで位置がずれないようにする。
        grow = px(4)
        width -= grow
        x0, y0 = width - switch_w, (height - switch_h) // 2
        if not self._enabled:
            fill, border, knob = PRESSED, LINE, DISABLED
        elif on:
            fill = ACCENT_HOVER if self._over else ACCENT
            border, knob = None, ON_ACCENT
        else:
            fill = HOVER if self._over else FIELD
            border, knob = BORDER, TEXT
        if self.ring:
            self.theme.round_rect(
                self, x0 - grow, y0 - grow, width + grow, y0 + switch_h + grow,
                radius=RADIUS + 2, fill=_bg(self), border=FOCUS, line=2)
        self.theme.round_rect(self, x0, y0, width, y0 + switch_h,
                              fill=fill, border=border)
        inset, knob_w = px(5), px(16)
        knob_x = width - inset - knob_w if on else x0 + inset
        self.theme.round_rect(self, knob_x, y0 + inset, knob_x + knob_w,
                              y0 + switch_h - inset, radius=2, fill=knob)
        self.draw_text(x0 - px(12), height // 2, "オン" if on else "オフ",
                       "small", color if on else (
                           MUTED if self._enabled else DISABLED), "e")

    def activate(self):
        self.variable.set(not self.value)
        self._run()


# --- 選ぶ物 -----------------------------------------------------------------

@dataclass
class Choice:
    """選べる物 1 つ。

    image は Pillow の絵か、(幅, 高さ) の実画素を受け取って絵を返す関数。
    """

    value: Any
    label: str
    image: Image.Image | Callable[[int, int], Image.Image] | None = None
    icon: str | None = None


def _as_choices(options) -> list[Choice]:
    """Choice、(値, 名前) の組、{値: 名前}、文字だけの並びを受け取る。"""
    if isinstance(options, dict):
        options = options.items()
    result = []
    for option in options:
        if isinstance(option, Choice):
            result.append(option)
        elif isinstance(option, str):
            result.append(Choice(option, option))
        else:
            result.append(Choice(*option))
    return result


class Chooser(_Control):
    """並んだ中から 1 つを選ぶ部品の土台。Tab では全体で 1 か所に止まる。"""

    back_keys = ("Left", "Up")
    next_keys = ("Right", "Down")

    def __init__(self, parent, options, variable, **rest):
        self.choices = _as_choices(options)
        self.variable = variable
        self._hot: int | None = None
        self._boxes: list[tuple[int, int, int, int]] = []
        super().__init__(parent, **rest)
        _watch(self, variable, self.redraw)

    @property
    def value(self):
        """選んでいる値。変数の中身が一覧に無ければ None。"""
        index = self.index
        return None if index is None else self.choices[index].value

    @property
    def index(self) -> int | None:
        try:
            current = str(self.variable.get())
        except (tk.TclError, ValueError):
            return None
        return next((i for i, choice in enumerate(self.choices)
                     if str(choice.value) == current), None)

    def set_choices(self, options) -> None:
        self.choices = _as_choices(options)
        self._hot = None
        self.redraw()

    def choose(self, value) -> None:
        """使う人が選んだのと同じことを起こす。一覧に無い値は ValueError。"""
        for index, choice in enumerate(self.choices):
            if str(choice.value) == str(value):
                if self._enabled:
                    self.pick(index)
                return
        raise ValueError(f"選べない値です: {value}")

    def pick(self, index: int) -> None:
        if index == self.index:
            return
        self.variable.set(self.choices[index].value)
        self._run()

    def move_by(self, step: int) -> None:
        if not self.choices:
            return
        now = self.index
        if now is None:
            target = 0
        else:
            target = min(len(self.choices) - 1, max(0, now + step))
        self.pick(target)
        self.theme.reveal(self)

    def hit(self, x, y) -> int | None:
        return next((i for i, (x0, y0, x1, y1) in enumerate(self._boxes)
                     if x0 <= x < x1 and y0 <= y < y1), None)

    def _on_motion(self, event):
        hot = self.hit(event.x, event.y) if self._enabled else None
        if hot != self._hot:
            self._hot = hot
            self.redraw()

    def _on_enter(self, event):
        self._on_motion(event)

    def _on_leave(self, _event):
        if self._hot is not None:
            self._hot = None
            self.redraw()

    def clicked(self, event):
        index = self.hit(event.x, event.y)
        if index is not None:
            self.pick(index)

    def key(self, event):
        if event.keysym in self.back_keys:
            self.move_by(-1)
        elif event.keysym in self.next_keys:
            self.move_by(1)
        elif event.keysym in ("Home", "End") and self.choices:
            self.pick(0 if event.keysym == "Home" else len(self.choices) - 1)
            self.theme.reveal(self)
        elif event.keysym in ("space", "Return", "KP_Enter"):
            if self.index is None and self.choices:
                self.pick(0)
        else:
            return None
        return "break"


class Segmented(Chooser):
    """横に並べた少ない選択肢。2 個から 5 個に向く。"""

    def __init__(self, parent, options, variable, *, command=None,
                 ui_id: str | None = None):
        super().__init__(parent, options, variable, command=command, ui_id=ui_id)
        self.redraw()

    def paint(self):
        px = self.theme.px
        inset = px(4)
        widths = [self.theme.fonts["strong"].measure(c.label) + px(32)
                  for c in self.choices]
        height = px(CONTROL_HEIGHT)
        total = sum(widths) + inset * 2
        self.resize(total, height)
        self.theme.round_rect(self, 0, 0, total, height, fill=FIELD,
                              border=FOCUS if self.ring else
                              BORDER if self._enabled else LINE,
                              line=2 if self.ring else 1)
        self._boxes = []
        x, selected = inset, self.index
        for index, (choice, width) in enumerate(zip(self.choices, widths)):
            self._boxes.append((x, 0, x + width, height))
            color = MUTED
            if index == selected:
                self.theme.round_rect(
                    self, x, inset, x + width, height - inset, radius=2,
                    fill=ACCENT if self._enabled else RAISED)
                color = ON_ACCENT
            elif index == self._hot:
                self.theme.round_rect(self, x, inset, x + width, height - inset,
                                      radius=2, fill=HOVER)
                color = TEXT
            if not self._enabled:
                color = MUTED if index == selected else DISABLED
            self.draw_text(x + width // 2, height // 2, choice.label,
                           "strong" if index == selected else "body",
                           color, "center")
            x += width


class ChoiceCards(Chooser):
    """絵を見て選ぶ札。幅に合わせて折り返す。

    thumb は絵の大きさ（100% 表示での画素）。columns を渡すと列の数の上限になる。
    """

    def __init__(self, parent, options, variable, *, thumb=(144, 81),
                 columns: int | None = None, command=None,
                 ui_id: str | None = None):
        theme = Theme.of(parent)
        self.thumb_pixels = (theme.px(thumb[0]), theme.px(thumb[1]))
        self.columns = columns
        self._photos: dict[int, tk.PhotoImage] = {}
        self._items: dict[int, int] = {}
        self._shown_columns = 1
        count = len(_as_choices(options))
        start = min(count, columns or 3) or 1
        super().__init__(
            parent, options, variable, command=command, ui_id=ui_id,
            width=start * self._card_width(theme) + (start - 1) * theme.px(12))
        self.redraw()

    def _card_width(self, theme):
        return self.thumb_pixels[0] + theme.px(12)

    def set_choices(self, options):
        self._photos.clear()
        super().set_choices(options)

    def set_thumb(self, thumb) -> None:
        """絵の大きさを変える。関数で渡した絵は、その大きさで作り直す。"""
        pixels = self.theme.px(thumb[0]), self.theme.px(thumb[1])
        if pixels != self.thumb_pixels:
            self.thumb_pixels = pixels
            self._photos.clear()
            self.redraw()

    def set_image(self, value, image) -> None:
        """1 枚の絵だけを差し替える。image は Choice と同じ物。"""
        index = next(i for i, c in enumerate(self.choices)
                     if str(c.value) == str(value))
        self.choices[index].image = image
        photo = self._make_photo(image)
        if index in self._items:
            self.itemconfigure(self._items[index], image=photo)
        self._photos[index] = photo

    def _make_photo(self, image) -> tk.PhotoImage:
        if callable(image):
            image = image(*self.thumb_pixels)
        if image.size != self.thumb_pixels:
            image = ImageOps.fit(image, self.thumb_pixels,
                                 Image.Resampling.LANCZOS)
        if image.mode != "RGB":
            base = Image.new("RGBA", image.size, FIELD)
            base.alpha_composite(image.convert("RGBA"))
            image = base.convert("RGB")
        return self.theme.photo(image)

    def paint(self):
        px = self.theme.px
        gap, inset = px(12), px(6)
        card_w = self._card_width(self.theme)
        fit = max(1, (self.area[0] + gap) // (card_w + gap))
        columns = min(fit, self.columns or fit)
        self._shown_columns = columns
        thumb_w, thumb_h = self.thumb_pixels
        line_height = self.theme.fonts["body"].metrics("linespace")
        # 名前が 2 行になる札があれば、同じ段の札だけ高さをそろえる。
        measure = self.theme.fonts["strong"].measure
        rows = []
        y = 0
        for start in range(0, len(self.choices), columns):
            lines = 1 + any(measure(choice.label) > thumb_w - px(4)
                            for choice in self.choices[start:start + columns])
            height = inset + thumb_h + px(8) + line_height * lines + px(10)
            rows.append((y, height, lines))
            y += height + gap
        self.resize(height=max(1, y - gap))
        self._boxes, self._items = [], {}
        selected = self.index
        for index, choice in enumerate(self.choices):
            x = (index % columns) * (card_w + gap)
            y, card_h, lines = rows[index // columns]
            self._boxes.append((x, y, x + card_w, y + card_h))
            chosen, hot = index == selected, index == self._hot
            fill, border, line = RAISED, LINE, 1
            if hot:
                fill, border = HOVER, BORDER
            if chosen:
                fill, border, line = ACCENT_SOFT, ACCENT, 2
            if not self._enabled:
                fill, border = PRESSED, BORDER if chosen else LINE
            focus_here = index == (0 if selected is None else selected)
            self.theme.control_rect(
                self, x, y, x + card_w, y + card_h, radius=6, gap=_bg(self),
                focus=False, fill=fill, border=border, line=line)
            if self.ring and focus_here:
                self.theme.round_rect(self, x, y, x + card_w, y + card_h,
                                      radius=6, fill=fill, border=FOCUS, line=3)
            if choice.image is not None:
                if index not in self._photos:
                    self._photos[index] = self._make_photo(choice.image)
                self._items[index] = self.create_image(
                    x + inset, y + inset, image=self._photos[index], anchor="nw")
            else:
                self.create_rectangle(x + inset, y + inset, x + inset + thumb_w,
                                      y + inset + thumb_h, fill=FIELD, width=0)
                if choice.icon:
                    self.draw_icon(x + card_w // 2, y + inset + thumb_h // 2,
                                   choice.icon, 28, MUTED)
            color = TEXT if chosen or hot else MUTED
            text = choice.label
            if lines == 2:
                text = self.theme.elide("strong", text, int(thumb_w * 1.8))
            self.draw_text(x + inset + px(2), y + inset + thumb_h + px(8), text,
                           "strong" if chosen else "body",
                           color if self._enabled else DISABLED, "nw",
                           thumb_w - px(2))
            if chosen:
                side = px(22)
                bx, by = x + card_w - inset - side, y + inset
                self.create_rectangle(
                    bx, by, bx + side, by + side, width=0,
                    fill=ACCENT if self._enabled else BORDER)
                self.draw_icon(bx + side // 2, by + side // 2, "check", 14,
                               ON_ACCENT)

    def focus_span(self) -> tuple[int, int]:
        """見える所に入れたい縦の範囲。"""
        index = self.index or 0
        if index < len(self._boxes):
            return self._boxes[index][1], self._boxes[index][3]
        return 0, self.area[1]

    def key(self, event):
        if event.keysym in ("Up", "Down") and self.choices:
            step = self._shown_columns * (1 if event.keysym == "Down" else -1)
            now = self.index
            if now is None:
                self.move_by(0)
            elif 0 <= now + step < len(self.choices):
                self.move_by(step)
            return "break"
        return super().key(event)


class _Menu(Chooser):
    """Dropdown の下に開く一覧。ウィンドウの中に重ねる。"""

    MAX_ROWS = 8

    def __init__(self, owner: "Dropdown"):
        self.owner = owner
        self.closed = False
        top = owner.winfo_toplevel()
        px = owner.theme.px
        self.row_height = px(36)
        self.first = 0
        # 選ぶまで元の変数に触れないよう、位置は自分で持つ。
        super().__init__(top, owner.choices, None)
        super().configure(bg=_bg(owner))
        self._hot = owner.index or 0
        top.update_idletasks()
        width = max(owner.winfo_width(), max(
            self.theme.fonts["strong"].measure(c.label)
            for c in self.choices) + px(56))
        width = min(width, top.winfo_width())
        x = owner.winfo_rootx() - top.winfo_rootx()
        y = owner.winfo_rooty() - top.winfo_rooty()
        below = top.winfo_height() - y - owner.winfo_height() - px(8)
        above = y - px(8)
        edge = px(4) * 2
        want = min(len(self.choices), self.MAX_ROWS)
        room = max(below, above) if below < want * self.row_height + edge else below
        self.rows = max(1, min(want, (room - edge) // self.row_height))
        height = self.rows * self.row_height + edge
        if height <= below or below >= above:
            top_y = y + owner.winfo_height() + px(4)
        else:
            top_y = y - height - px(4)
        self.resize(width, height)
        self.place(x=min(x, top.winfo_width() - width), y=top_y)
        tk.Misc.tkraise(self)
        self.show_hot()

    def show_hot(self):
        self.first = min(self._hot, max(self.first, self._hot - self.rows + 1))
        self.redraw()

    @property
    def index(self):
        return self.owner.index

    def paint(self):
        px = self.theme.px
        width, height = self.area
        self.theme.round_rect(self, 0, 0, width, height, fill=RAISED,
                              border=BORDER)
        self._boxes = [(0, 0, 0, 0)] * len(self.choices)
        edge = px(4)
        right = width - (px(10) if len(self.choices) > self.rows else edge)
        for row in range(self.rows):
            index = self.first + row
            if index >= len(self.choices):
                break
            y = edge + row * self.row_height
            self._boxes[index] = (0, y, width, y + self.row_height)
            chosen = index == self.index
            if index == self._hot:
                self.theme.round_rect(self, edge, y, right,
                                      y + self.row_height, radius=2, fill=HOVER,
                                      border=BORDER)
            middle = y + self.row_height // 2
            if chosen:
                self.draw_icon(px(20), middle, "check", 14, ACCENT)
            role = "strong" if chosen else "body"
            self.draw_text(px(36), middle, self.theme.elide(
                role, self.choices[index].label, width - px(48)), role)
        if len(self.choices) > self.rows:
            track = height - edge * 2
            size = track * self.rows // len(self.choices)
            y = edge + track * self.first // len(self.choices)
            self.create_rectangle(width - px(6), y, width - px(3), y + size,
                                  fill=MUTED, width=0)

    def _on_leave(self, _event):
        pass   # 外に出ても、キーボードの位置は残す

    def _on_motion(self, event):
        hot = self.hit(event.x, event.y)
        if hot is not None and hot != self._hot:
            self._hot = hot
            self.redraw()

    def _on_focus_out(self, _event):
        self.close(refocus=False)

    def wheel(self, notches):
        last = max(0, len(self.choices) - self.rows)
        step = 1 if notches > 0 else -1
        self.first = min(last, max(0, self.first + step))
        self.redraw()

    def pick(self, index):
        owner = self.owner
        self.close()
        owner.pick(index)

    def key(self, event):
        last = len(self.choices) - 1
        moves = {"Up": self._hot - 1, "Down": self._hot + 1, "Home": 0,
                 "End": last, "Prior": self._hot - self.rows,
                 "Next": self._hot + self.rows}
        if event.keysym in moves:
            self._hot = min(last, max(0, moves[event.keysym]))
            self.show_hot()
        elif event.keysym in ("space", "Return", "KP_Enter"):
            self.pick(self._hot)
        elif event.keysym in ("Escape", "Tab", "ISO_Left_Tab", "F4"):
            self.close()
        else:
            return None
        return "break"

    def close(self, refocus=True):
        if self.closed:
            return
        self.closed = True
        if self.theme._popup is self:
            self.theme._popup = None
        owner = self.owner
        self.destroy()
        if owner.winfo_exists():
            owner.menu = None
            if refocus:
                owner.focus_set()
            owner.redraw()


class Dropdown(Chooser):
    """押すと一覧が開く選択。項目が多いときに使う。"""

    def __init__(self, parent, options, variable, *, width: int = 240,
                 command=None, ui_id: str | None = None):
        px = Theme.of(parent).px
        self.menu: _Menu | None = None
        super().__init__(parent, options, variable, command=command, ui_id=ui_id,
                         width=px(width), height=px(CONTROL_HEIGHT))
        self.redraw()

    @property
    def text(self) -> str:
        """今見せている名前。一覧に無い値は、変数の中身をそのまま見せる。"""
        index = self.index
        if index is not None:
            return self.choices[index].label
        try:
            return str(self.variable.get())
        except (tk.TclError, ValueError):
            return ""

    def set_choices(self, options):
        if self.menu:
            self.menu.close(refocus=False)
        super().set_choices(options)

    def paint(self):
        px = self.theme.px
        width, height = self.area
        fill, border, color = RAISED, BORDER, TEXT
        if self.menu:
            border = ACCENT
        elif self._hot is not None:
            fill, border = HOVER, TEXT
        if not self._enabled:
            fill, border, color = PRESSED, LINE, DISABLED
        self._boxes = [(0, 0, width, height)]
        self.theme.control_rect(self, 0, 0, width, height, focus=self.ring,
                                gap=_bg(self), fill=fill, border=border)
        self.draw_text(px(14), height // 2, self.theme.elide(
            "body", self.text, width - px(52)), "body", color)
        self.draw_icon(width - px(20), height // 2, "down", 14,
                       MUTED if self._enabled else DISABLED)

    def open(self) -> None:
        if not self._enabled or self.menu or not self.choices:
            return
        if self.theme._popup:
            self.theme._popup.close(refocus=False)
        self.menu = self.theme._popup = _Menu(self)
        self.menu.focus_set()
        self.redraw()

    def close(self) -> None:
        if self.menu:
            self.menu.close()

    def activate(self):
        self.close() if self.menu else self.open()

    def _on_button_press(self, _event):
        # 押した時点で開く。離すまで待つと、外側を押して閉じる動きと重なる。
        self.theme.keyboard = False
        self.invoke()

    def key(self, event):
        alt = event.state & (0x20000 if sys.platform.startswith("win") else 0x8)
        if event.keysym in ("space", "Return", "KP_Enter", "F4") or (
                event.keysym in ("Up", "Down") and alt):
            self.invoke()
            return "break"
        if event.keysym in ("Left", "Right"):
            return None
        return super().key(event)


class _Nav(Chooser):
    """左に縦に並ぶ、ページの切り替え。"""

    def __init__(self, parent, options, variable, width, **rest):
        self.marked: set[str] = set()
        px = Theme.of(parent).px
        super().__init__(parent, options, variable, width=px(width), **rest)
        self.redraw()

    def set_mark(self, value, marked: bool) -> None:
        """直す所があるページに、赤い印を付ける。"""
        (self.marked.add if marked else self.marked.discard)(str(value))
        self.redraw()

    def paint(self):
        px = self.theme.px
        width, row, gap = self.area[0], px(44), px(2)
        self.resize(height=len(self.choices) * (row + gap))
        self._boxes = []
        selected = self.index
        for index, choice in enumerate(self.choices):
            y = index * (row + gap)
            self._boxes.append((0, y, width, y + row))
            chosen = index == selected
            fill = RAISED if chosen else HOVER if index == self._hot else None
            focus = self.ring and index == (selected or 0)
            if fill or focus:
                self.theme.round_rect(
                    self, 0, y, width, y + row, fill=fill or _bg(self),
                    border=FOCUS if focus else None, line=2)
            color = TEXT if chosen or index == self._hot else MUTED
            if choice.icon:
                self.draw_icon(px(24), y + row // 2, choice.icon, 20,
                               ACCENT if chosen else color)
            self.draw_text(px(46), y + row // 2, self.theme.elide(
                "strong", choice.label, width - px(66)),
                "strong" if chosen else "body", color)
            if str(choice.value) in self.marked:
                self.draw_icon(width - px(16), y + row // 2, "alert", 16, DANGER)


class Sidebar(tk.Frame):
    """左の一覧。nav がページの切り替え、footer が下に置く物の場所。"""

    def __init__(self, parent, options, variable, *, title: str = "",
                 helper: str = "", width: int = 208, command=None,
                 ui_id: str | None = None):
        theme = Theme.of(parent)
        px = theme.px
        super().__init__(parent, bg=SIDEBAR)
        tk.Frame(self, bg=LINE, width=px(1)).pack(side="right", fill="y")
        inner = tk.Frame(self, bg=SIDEBAR)
        inner.pack(fill="both", expand=True, padx=px(SPACE_M), pady=px(SPACE_L))
        if title:
            Text(inner, title, "section", wrap=False).pack(
                fill="x", padx=px(SPACE_M))
        if helper:
            Text(inner, helper, "small", wrap=False).pack(
                fill="x", padx=px(SPACE_M))
        self.nav = _Nav(inner, options, variable, width - SPACE_M * 2,
                        command=command, ui_id=ui_id)
        self.nav.pack(fill="x", pady=(px(SPACE_L) if title or helper else 0, 0))
        self.footer = tk.Frame(inner, bg=SIDEBAR)
        self.footer.pack(side="bottom", fill="x")

    def set_mark(self, value, marked: bool) -> None:
        self.nav.set_mark(value, marked)


# --- 数と文字を入れる物 --------------------------------------------------------

class Slider(_Control):
    """つまみで数を決める。右上に今の値を出す。

    unit は値のすぐ後ろに付ける単位。formatter を渡すと、数から見せる文字を作る。
    """

    def __init__(self, parent, text: str, variable: tk.Variable, *,
                 from_: float = 0, to: float = 100, step: float = 1,
                 unit: str = "", formatter: Callable[[float], str] | None = None,
                 command=None, ui_id: str | None = None):
        if to <= from_ or step <= 0:
            raise ValueError("スライダーの範囲か刻みが正しくありません。")
        self.text, self.variable = text, variable
        self.from_, self.to, self.step = from_, to, step
        self.unit, self.formatter = unit, formatter
        px = Theme.of(parent).px
        super().__init__(parent, ui_id=ui_id, command=command, width=px(320),
                         height=px(68))
        _watch(self, variable, self.redraw)
        self.redraw()

    @property
    def value(self) -> float | None:
        """今の数。変数の中身が数でなければ None。"""
        try:
            number = float(self.variable.get())
        except (tk.TclError, ValueError, TypeError):
            return None
        return number if math.isfinite(number) else None

    @property
    def readout(self) -> str:
        """右上に出している文字（単位は含めない）。"""
        value = self.value
        if value is None:
            return "—"
        return self.formatter(value) if self.formatter else f"{value:g}"

    def choose(self, value: float) -> None:
        """使う人が動かしたのと同じことを起こす。範囲と刻みに合わせる。"""
        if not self._enabled:
            return
        if value >= self.to:
            number = self.to
        else:
            steps = math.floor((value - self.from_) / self.step + 0.5)
            number = min(self.to, max(self.from_,
                                      self.from_ + steps * self.step))
        number = round(number, 6)
        if number == int(number):
            number = int(number)
        if number != self.value:
            self.variable.set(number)
            self._run()

    def _track(self) -> tuple[int, int]:
        pad = self.theme.px(9)
        return pad, self.area[0] - pad

    def paint(self):
        px = self.theme.px
        width = self.area[0]
        color = TEXT if self._enabled else DISABLED
        self.draw_text(0, px(14), self.text, "body", color)
        right = width
        if self.unit:
            item = self.draw_text(width, px(15), self.unit, "helper",
                                  MUTED if self._enabled else DISABLED, "e")
            right = self.bbox(item)[0] - px(3)
        self.draw_text(right, px(14), self.readout, "number", color, "e")

        left, end = self._track()
        y, half = px(42), px(2)
        value = self.value
        share = 0.0 if value is None else min(1.0, max(0.0, (
            value - self.from_) / (self.to - self.from_)))
        x = left + round((end - left) * share)
        filled = ACCENT if self._enabled else DISABLED
        self.create_rectangle(left, y - half, end, y + half, fill=HOVER, width=0)
        self.create_rectangle(left, y - half, x, y + half, fill=filled, width=0)
        for mark in range(21):
            mx = left + round((end - left) * mark / 20)
            tall = px(6) if mark % 5 == 0 else px(3)
            self.create_rectangle(mx, y + px(14), mx + px(1), y + px(14) + tall,
                                  width=0, fill=BORDER if mark % 5 == 0 else HOVER)
        knob_w, knob_h = px(6), px(11)
        if self.ring:
            grow = px(4)
            self.theme.round_rect(self, x - knob_w - grow + px(1),
                                  y - knob_h - grow + px(1),
                                  x + knob_w + grow - px(1),
                                  y + knob_h + grow - px(1),
                                  radius=5, fill=_bg(self), border=FOCUS, line=2)
        knob = TEXT if self._enabled else DISABLED
        if self._down:
            knob = ACCENT_HOVER
        elif self._over:
            knob = "#FFFFFF"
        self.theme.round_rect(self, x - knob_w, y - knob_h, x + knob_w,
                              y + knob_h, radius=3, fill=knob)
        line = px(1)
        self.create_rectangle(x - line, y - px(5), x + line, y + px(5),
                              fill=ON_ACCENT, width=0)

    def _move_to(self, x):
        left, end = self._track()
        share = (x - left) / max(1, end - left)
        self.choose(self.from_ + share * (self.to - self.from_))

    def _on_button_press(self, event):
        # 名前や数の所を押しても、値は動かさない。
        if event.y < self.theme.px(26):
            if self._enabled:
                self.focus_set()
            return
        super()._on_button_press(event)
        if self._enabled:
            self._move_to(event.x)

    def _on_drag(self, event):
        if self._down:
            self._move_to(event.x)

    def clicked(self, _event):
        pass

    def key(self, event):
        now = self.from_ if self.value is None else self.value
        moves = {"Left": now - self.step, "Down": now - self.step,
                 "Right": now + self.step, "Up": now + self.step,
                 "Prior": now + self.step * 10, "Next": now - self.step * 10,
                 "Home": self.from_, "End": self.to}
        if event.keysym in moves:
            self.choose(moves[event.keysym])
            return "break"
        return None


class TextField(tk.Frame):
    """名前の付いた 1 行の入力。誤りは欄のすぐ下に出す。

    validate は文字を受け取る関数で、誤りのときは説明の文を持つ ValueError を
    起こす。返した値は使わない。入力の途中では急かさず、欄を離れたときに誤りを
    出し、直ったらすぐに消す。
    """

    def __init__(self, parent, text: str, variable: tk.StringVar, *,
                 helper: str = "", unit: str = "", width: int | None = None,
                 validate: Callable[[str], Any] | None = None, command=None,
                 button: tuple[str, Callable] | None = None,
                 ui_id: str | None = None):
        self.theme = Theme.of(parent)
        px = self.theme.px
        super().__init__(parent, bg=_bg(parent))
        self.variable, self.validate, self.command = variable, validate, command
        self.text, self._helper, self.error = text, helper, ""
        self._enabled = True
        self._committed = str(variable.get())
        self.label = Text(self, text, "body")
        if text:
            self.label.pack(fill="x", pady=(0, px(6)))
            self.label.bind("<Button-1>", lambda _e: self.entry.focus_set())
        row = tk.Frame(self, bg=_bg(parent))
        row.pack(fill="x")
        self._box = _Box(row, FIELD, BORDER)
        self.entry = tk.Entry(
            self._box, textvariable=variable, font=self.theme.fonts["body"],
            bd=0, relief="flat", highlightthickness=0, bg=FIELD, fg=TEXT,
            insertbackground=ACCENT, insertwidth=px(2),
            selectbackground=ACCENT, selectforeground=ON_ACCENT,
            disabledbackground=PRESSED, disabledforeground=DISABLED,
            width=1)
        line = self.theme.fonts["body"].metrics("linespace")
        pad = max(1, (px(CONTROL_HEIGHT) - line - 2) // 2)
        self._unit = Text(self._box, unit, "helper", wrap=False)
        self._unit.configure(bg=FIELD)
        if unit:
            self._unit.pack(side="right", padx=(0, px(12)))
        self.entry.pack(side="left", fill="x", expand=True, padx=px(12), pady=pad)
        if width:
            self._box.pack_propagate(False)
            self._box.configure(width=px(width), height=px(CONTROL_HEIGHT))
            self._box.pack(side="left")
        self.button = None
        if button:
            self.button = Button(row, button[0], button[1],
                                 ui_id=f"{ui_id}.button" if ui_id else None)
            self.button.pack(side="right" if not width else "left",
                             padx=(px(SPACE_S), 0))
        if not width:
            self._box.pack(side="left", fill="x", expand=True)
        self.note = Text(self, helper, "helper")
        self._show_note()
        self.theme.register(ui_id, self)
        self.entry.bind("<FocusIn>", lambda _e: self._refresh())
        self.entry.bind("<FocusOut>", self._on_leave)
        self.entry.bind("<Return>", lambda _e: self.commit())
        _watch(self, variable, self._on_change)

    @property
    def value(self) -> str:
        return str(self.variable.get())

    @property
    def enabled(self) -> bool:
        return self._enabled

    def invoke(self) -> None:
        """入力欄に移る。"""
        self.entry.focus_set()

    def choose(self, value: str) -> None:
        """打ち込んで確かめたのと同じことを起こす。"""
        if self._enabled:
            self.variable.set(value)
            self.commit()

    def commit(self) -> None:
        self.check()
        if self.value != self._committed:
            self._committed = self.value
            if self.command:
                self.command()

    @property
    def valid(self) -> bool:
        """今の中身が正しいか。誤りの文は出さない。"""
        return not self._problem()

    def _problem(self) -> str:
        if self.validate is None:
            return ""
        try:
            self.validate(self.value)
        except ValueError as exc:
            return str(exc) or "入力した内容を確かめてください。"
        return ""

    def check(self) -> bool:
        """今の中身を確かめ、誤りを出すか消す。正しければ True。"""
        self.set_error(self._problem())
        return not self.error

    def set_error(self, message: str) -> None:
        """誤りの文を出す。空の文字を渡すと消す。"""
        self.error = str(message or "")
        self._show_note()
        self._refresh()

    def set_helper(self, helper: str) -> None:
        self._helper = str(helper)
        self._show_note()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.entry.configure(state="normal" if enabled else "disabled")
        self.label.configure(fg=TEXT if enabled else DISABLED)
        if self.button:
            self.button.set_enabled(enabled)
        self._refresh()

    def _show_note(self):
        px = self.theme.px
        message = self.error or self._helper
        self.note.configure(text=(f" {self.error}" if self.error else message),
                            fg=DANGER if self.error else MUTED,
                            image=self.theme.icon("alert", 16, DANGER)
                            if self.error else "", compound="left")
        if message:
            self.note.pack(fill="x", pady=(px(6), 0))
        else:
            self.note.pack_forget()

    def _refresh(self):
        fill = FIELD if self._enabled else PRESSED
        border, line = (BORDER if self._enabled else LINE), 1
        if self.error:
            border = DANGER
        if self._enabled and focused_part(self) is self.entry:
            line = 2
            border = DANGER if self.error else FOCUS
        self._unit.configure(bg=fill, fg=MUTED if self._enabled else DISABLED)
        self._box.look(fill=fill, border=border, line=line)

    def _on_leave(self, _event):
        self.commit()

    def _on_change(self):
        if self.error and not self._problem():
            self.set_error("")


class ColorSwatch(_Control):
    """色の見本と番号が載ったボタン。押すと色を選ぶ窓が開く。

    chooser は (今の色, 親) を受け取り、"#rrggbb" か None（やめた）を返す関数。
    """

    def __init__(self, parent, text: str, variable: tk.StringVar, *,
                 empty_text: str = "無し", chooser=None, command=None,
                 ui_id: str | None = None):
        self.text, self.variable = text, variable
        self.empty_text = empty_text
        self.chooser = chooser or self._ask
        px = Theme.of(parent).px
        super().__init__(parent, ui_id=ui_id, command=command, width=px(280),
                         height=px(44))
        _watch(self, variable, self.redraw)
        self.redraw()

    @property
    def value(self) -> str:
        return str(self.variable.get())

    @property
    def color(self) -> str | None:
        """見本に出している色。色として読めなければ None。"""
        try:
            return "#%02X%02X%02X" % ImageColor.getrgb(self.value.strip())[:3]
        except ValueError:
            return None

    def _ask(self, current, parent):
        return colorchooser.askcolor(color=current, parent=parent,
                                     title=self.text)[1]

    def choose(self, value: str) -> None:
        """使う人が色を選んだのと同じことを起こす。"""
        if self._enabled and value != self.value:
            self.variable.set(value)
            self._run()

    def activate(self):
        chosen = self.chooser(self.color, self)
        if chosen:
            self.choose(str(chosen).upper())

    def paint(self):
        px = self.theme.px
        width, height = self.area
        color = TEXT if self._enabled else DISABLED
        box_w = px(136)
        self.draw_text(0, height // 2, self.theme.elide(
            "body", self.text, max(px(40), width - box_w - px(12))),
            "body", color)
        x0, y0, y1 = width - box_w, (height - px(36)) // 2, (height + px(36)) // 2
        fill, border = (HOVER, TEXT) if self._over else (RAISED, BORDER)
        if self._down:
            fill = PRESSED
        if not self._enabled:
            fill, border = PRESSED, LINE
        self.theme.control_rect(self, x0, y0, width, y1, focus=self.ring,
                                gap=_bg(self), fill=fill, border=border)
        side, sx = px(18), x0 + px(12)
        sy = (height - side) // 2
        shown = self.color
        self.create_rectangle(sx, sy, sx + side, sy + side, width=0,
                              fill=TEXT if self._enabled else DISABLED)
        inner = px(1)
        self.create_rectangle(sx + inner, sy + inner, sx + side - inner,
                              sy + side - inner, width=0, fill=shown or FIELD)
        if shown is None:
            self.create_line(sx + px(3), sy + side - px(3), sx + side - px(3),
                             sy + px(3), fill=MUTED, width=px(1))
        label = shown or self.value.strip() or self.empty_text
        self.draw_text(sx + side + px(10), height // 2, self.theme.elide(
            "body", label, box_w - px(48)), "body", color)


# --- 一覧と長い文字 -----------------------------------------------------------

class _ScrollBar(tk.Canvas):
    """細いスクロールバー。全部見えているときは何も描かない。"""

    def __init__(self, parent, command):
        self.theme = Theme.of(parent)
        px = self.theme.px
        super().__init__(parent, bg=_bg(parent), highlightthickness=0, bd=0,
                         width=px(12), height=1, takefocus=0)
        self.command = command
        self.first, self.last = 0.0, 1.0
        self._over = False
        self._grab: float | None = None
        self.bind("<Configure>", lambda _e: self._paint())
        self.bind("<Enter>", lambda _e: self._hover(True))
        self.bind("<Leave>", lambda _e: self._hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self._paint()

    def _hover(self, over):
        self._over = over
        self._paint()

    def _span(self):
        height = max(1, self.winfo_height())
        size = max(self.theme.px(28), height * (self.last - self.first))
        travel = max(0.0, height - size)
        hidden = 1 - (self.last - self.first)
        start = travel * self.first / hidden if hidden > 0 else 0.0
        return start, size, travel, hidden

    def _paint(self):
        self.delete("all")
        if self.last - self.first >= 1 or self.winfo_height() < 4:
            return
        px = self.theme.px
        start, size, _travel, _hidden = self._span()
        active = self._over or self._grab is not None
        thin = px(3) if active else px(4)
        self.theme.round_rect(
            self, thin, round(start) + px(2), self.winfo_width() - thin,
            round(start + size) - px(2), radius=3,
            fill=MUTED if active else BORDER)

    def _press(self, event):
        start, size, _travel, hidden = self._span()
        if hidden <= 0:
            return
        if start <= event.y <= start + size:
            self._grab = event.y - start
            self._paint()
        else:
            self.command("scroll", -1 if event.y < start else 1, "pages")

    def _drag(self, event):
        if self._grab is None:
            return
        _start, _size, travel, hidden = self._span()
        if travel > 0:
            share = min(1.0, max(0.0, (event.y - self._grab) / travel))
            self.command("moveto", share * hidden)

    def _release(self, _event):
        self._grab = None
        self._paint()


class _Framed(_Box):
    """中の部品にフォーカスがある間、輪郭を強める枠。"""

    def _hold(self, inner):
        px = self.theme.px
        bar = _ScrollBar(self, inner.yview)
        inner.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y", padx=(0, px(3)), pady=px(4))
        inner.pack(side="left", fill="both", expand=True,
                   padx=(px(12), px(4)), pady=px(8))
        inner.bind("<FocusIn>", lambda _e: self.look(border=FOCUS, line=2),
                   add="+")
        inner.bind("<FocusOut>", lambda _e: self.look(border=BORDER, line=1),
                   add="+")
        self.bar = bar


class ListBox(_Framed):
    """1 つを選ぶ一覧。中身の部品は listbox で触れる。

    幅に入らない行は、中ほどを「…」で省いて見せる。items は省く前の文。
    on_select は、使う人が選び直したときに引数なしで呼ぶ。many なら、押した行を
    いくつでも選べ、選んだ行は chosen で分かる。
    """

    def __init__(self, parent, items=(), *, rows: int = 5, empty_text: str = "",
                 on_select=None, many: bool = False, ui_id: str | None = None):
        super().__init__(parent, FIELD, BORDER)
        self.on_select, self.many = on_select, many
        self._items: list[str] = []
        self._room = 0
        self.listbox = tk.Listbox(
            self, height=rows, width=1, font=self.theme.fonts["body"], bd=0,
            relief="flat", highlightthickness=0, activestyle="none", bg=FIELD,
            fg=TEXT, selectbackground=SELECTED, selectforeground=TEXT,
            disabledforeground=DISABLED, exportselection=False,
            selectborderwidth=0)
        if many:
            # 選ぶ行と、キーで動く行が別になるので、今いる行に下線を付ける。
            self.listbox.configure(selectmode="multiple",
                                   activestyle="underline")
        self._hold(self.listbox)
        self._empty = Text(self, empty_text, "helper")
        self.listbox.bind("<<ListboxSelect>>", self._selected)
        self.listbox.bind("<FocusIn>", self._start_somewhere, add="+")
        self.listbox.bind("<Configure>", self._resized)
        self.theme.register(ui_id, self)
        self.set_items(items)

    @property
    def items(self) -> list[str]:
        return list(self._items)

    @property
    def index(self) -> int | None:
        chosen = self.listbox.curselection()
        return int(chosen[0]) if chosen else None

    @property
    def chosen(self) -> list[int]:
        """選んである行の全部。"""
        return [int(index) for index in self.listbox.curselection()]

    def set_items(self, items, index: int | None = None) -> None:
        """中身を入れ替え、index の行を選ぶ。on_select は呼ばない。"""
        self._items = [str(item) for item in items]
        self._fill()
        self.select(index)
        if self.listbox.size() or not self._empty.cget("text"):
            self._empty.place_forget()
        else:
            px = self.theme.px
            self._empty.place(x=px(12), y=px(12), relwidth=1, width=-px(40))

    def _fill(self):
        """今の幅に合わせて、行を書き直す。"""
        rows = self._items
        if self._room:
            rows = [self.theme.elide("body", item, self._room, keep_end=True)
                    for item in rows]
        if rows == list(self.listbox.get(0, "end")):
            return
        state = str(self.listbox.cget("state"))
        self.listbox.configure(state="normal")
        self.listbox.delete(0, "end")
        self.listbox.insert("end", *rows)
        self.listbox.configure(state=state)

    def _resized(self, event):
        room = event.width - self.theme.px(4)
        if event.width > 1 and room != self._room:
            self._room = room
            chosen, top = self.chosen, self.listbox.yview()[0]
            self._fill()
            self.select(None)
            for index in chosen:
                self.listbox.selection_set(index)
            self.listbox.yview_moveto(top)

    def select(self, index: int | None) -> None:
        self.listbox.selection_clear(0, "end")
        if index is not None and 0 <= index < self.listbox.size():
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)

    def choose(self, index: int) -> None:
        """使う人がその行を選んだのと同じことを起こす。"""
        if not 0 <= index < self.listbox.size():
            raise ValueError(f"その行はありません: {index}")
        if str(self.listbox.cget("state")) != "disabled":
            if self.many:
                self.listbox.selection_set(index)
            else:
                self.select(index)
            self._selected()

    def set_enabled(self, enabled: bool) -> None:
        self.listbox.configure(state="normal" if enabled else "disabled")

    def _selected(self, _event=None):
        if self.on_select:
            self.on_select()

    def _start_somewhere(self, _event):
        # キーボードで入ったとき、どの行にいるかが見えるようにする。
        if (self.theme.keyboard and not self.many and self.index is None
                and self.listbox.size()):
            self.choose(0)


class TextArea(_Framed):
    """何行も書ける入力。中身の部品は text で触れる。"""

    def __init__(self, parent, *, rows: int = 6, ui_id: str | None = None):
        super().__init__(parent, FIELD, BORDER)
        px = self.theme.px
        self.text = tk.Text(
            self, height=rows, width=1, font=self.theme.fonts["body"], bd=0,
            relief="flat", highlightthickness=0, bg=FIELD, fg=TEXT, undo=True,
            insertbackground=ACCENT, insertwidth=px(2), wrap="word",
            selectbackground=ACCENT, selectforeground=ON_ACCENT)
        self._hold(self.text)
        # Tab は字下げではなく、次の部品へ移る操作にそろえる。
        self.text.bind("<Tab>", lambda e: self._leave(e.widget.tk_focusNext()))
        for key in ("<Shift-Tab>", "<ISO_Left_Tab>"):
            try:
                self.text.bind(
                    key, lambda e: self._leave(e.widget.tk_focusPrev()))
            except tk.TclError:
                pass   # Windows には 2 つめの名前のキーが無い
        self.theme.register(ui_id, self)

    @staticmethod
    def _leave(widget):
        widget.focus_set()
        return "break"

    @property
    def value(self) -> str:
        return self.text.get("1.0", "end-1c")

    def set(self, value: str) -> None:
        state = str(self.text.cget("state"))
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        # ここで入れた中身は、Ctrl+Z で消える書きかけには数えない。
        self.text.edit_reset()
        self.text.configure(state=state)

    def set_enabled(self, enabled: bool) -> None:
        self.text.configure(state="normal" if enabled else "disabled",
                            fg=TEXT if enabled else DISABLED)


# --- ページ ----------------------------------------------------------------

class ScrollPage(tk.Frame):
    """縦に送れるページ。中身は body に置く。

    max_width より広いウィンドウでは、中身の幅をそこで止め、中央に置く。
    """

    WHEEL_STEP = 72   # ホイール 1 目盛りで送る量

    def __init__(self, parent, *, padding: int = SPACE_XL,
                 max_width: int | None = 760, ui_id: str | None = None):
        self.theme = Theme.of(parent)
        px = self.theme.px
        super().__init__(parent, bg=BG)
        self._padding, self._max_width = px(padding), max_width
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0,
                                yscrollincrement=1, width=1, height=1)
        self.bar = _ScrollBar(self, self._bar_command)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y", padx=(0, px(2)), pady=px(4))
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=BG)
        self._window = self.canvas.create_window(
            self._padding, self._padding, window=self.body, anchor="nw")
        self._rest = 0.0
        self.canvas.bind("<Configure>", self._fit)
        self.body.bind("<Configure>", self._fit)
        self.theme.register(ui_id, self)

    def _fit(self, _event=None):
        whole = self.canvas.winfo_width()
        width = whole - self._padding * 2
        if self._max_width:
            width = min(width, self.theme.px(self._max_width))
        if width > 0:
            self.canvas.itemconfigure(self._window, width=width)
            self.canvas.coords(
                self._window, (whole - width) // 2, self._padding)
        self.canvas.configure(scrollregion=(
            0, 0, self.canvas.winfo_width(), self._content()))
        # 中身が縮んで全部入るようになったら、頭に戻す。
        if not self.scrollable:
            self.canvas.yview_moveto(0)

    def _content(self) -> int:
        return self.body.winfo_reqheight() + self._padding * 2

    @property
    def scrollable(self) -> bool:
        return self._content() > self.canvas.winfo_height()

    @property
    def offset(self) -> int:
        """上に隠れている高さ。"""
        return int(self.canvas.canvasy(0))

    def _by(self, pixels: int):
        if self.scrollable and pixels:
            self.canvas.yview_scroll(pixels, "units")

    def _bar_command(self, action, amount, unit=None):
        if action == "moveto":
            self.canvas.yview_moveto(amount)
        else:
            self.page(int(amount))

    def wheel(self, notches: float) -> None:
        # 細かく届くタッチパッドの分も、端数をためて送る。
        self._rest += notches * self.theme.px(self.WHEEL_STEP)
        whole = int(self._rest)
        self._rest -= whole
        self._by(whole)

    def page(self, direction: int) -> None:
        self._by(int(direction * self.canvas.winfo_height() * 0.85))

    def to_top(self) -> None:
        self.canvas.yview_moveto(0)

    def see(self, widget) -> None:
        """body の中の部品を、見える所まで送る。"""
        self.update_idletasks()
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + widget.winfo_height()
        if hasattr(widget, "focus_span"):
            first, last = widget.focus_span()
            top, bottom = top + first, top + last
        margin, height = self.theme.px(24), self.canvas.winfo_height()
        if top < margin:
            self._by(top - margin)
        elif bottom > height - margin:
            # 高さに収まらない物は、頭を見せる方を優先する。
            self._by(min(bottom - height + margin, top - margin))


# --- 知らせる物 ---------------------------------------------------------------

class StatusBar(tk.Frame):
    """保存できたことや誤りを、作業を止めずに伝える場所。高さは変わらない。

    kind は info、ok、error。error は次の知らせまで残り、ほかは時間で消える。
    """

    LOOKS = {"info": ("info", MUTED, MUTED), "ok": ("check", ACCENT, TEXT),
             "error": ("alert", DANGER, DANGER)}

    def __init__(self, parent, ui_id: str | None = None):
        self.theme = Theme.of(parent)
        px = self.theme.px
        super().__init__(parent, bg=_bg(parent),
                         height=px(CONTROL_HEIGHT + 4), width=1)
        self.pack_propagate(False)
        self.message, self.kind = "", ""
        self._timer = None
        self._icon = tk.Label(self, bg=_bg(parent), bd=0)
        self._text = Text(self, "", "body")
        self.button: Button | None = None
        self.theme.register(ui_id, self)
        self.bind("<Destroy>", self._on_destroy)

    def show(self, message: str, kind: str = "info", *,
             timeout: int | None = 6000,
             action: tuple[str, Callable] | None = None) -> None:
        """知らせを出す。action は (文言, 関数) で、「元に戻す」などに使う。"""
        icon, icon_color, color = self.LOOKS[kind]
        self.clear()
        px = self.theme.px
        self.message, self.kind = message, kind
        self._icon.configure(image=self.theme.icon(icon, 18, icon_color))
        self._icon.pack(side="left", padx=(0, px(8)))
        if action:
            def run():
                self.clear()
                action[1]()

            self.button = Button(self, action[0], run, kind="text")
            self.button.pack(side="right")
        self._text.configure(text=message, fg=color)
        self._text.pack(side="left", fill="x", expand=True)
        if timeout and kind != "error":
            self._timer = self.after(timeout, self.clear)

    def clear(self) -> None:
        self._stop_timer()
        self.message = self.kind = ""
        self._icon.pack_forget()
        self._text.pack_forget()
        if self.button is not None:
            self.button.destroy()
            self.button = None

    def _stop_timer(self):
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def _on_destroy(self, event):
        if event.widget is self:
            self._stop_timer()


class Tooltip:
    """重ねるか、キーボードで移ったときに出る短い説明。操作の邪魔はしない。"""

    DELAY = 500

    def __init__(self, widget, text: str):
        self.widget, self.text = widget, text
        self.label: tk.Label | None = None
        self._timer = None
        for sequence in ("<Enter>", "<FocusIn>"):
            widget.bind(sequence, self._wait, add="+")
        for sequence in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Escape>",
                         "<Destroy>"):
            widget.bind(sequence, self.hide, add="+")

    def _wait(self, event):
        # マウスで押しただけのフォーカスでは出さない。
        if str(event.type) == "FocusIn" and not Theme.of(self.widget).keyboard:
            return
        self.hide()
        self._timer = self.widget.after(self.DELAY, self.show)

    def show(self) -> None:
        self.hide()
        widget, theme = self.widget, Theme.of(self.widget)
        top, px = widget.winfo_toplevel(), theme.px
        self.label = label = tk.Label(
            top, text=self.text, font=theme.fonts["helper"], bg=RAISED, fg=TEXT,
            justify="left", wraplength=px(280), padx=px(10), pady=px(6),
            highlightthickness=px(1), highlightbackground=BORDER)
        x = widget.winfo_rootx() - top.winfo_rootx()
        y = widget.winfo_rooty() - top.winfo_rooty()
        width, height = label.winfo_reqwidth(), label.winfo_reqheight()
        below = y + widget.winfo_height() + px(6)
        if below + height > top.winfo_height():
            below = max(0, y - height - px(6))
        label.place(x=max(0, min(x, top.winfo_width() - width)), y=below)
        label.tkraise()

    def hide(self, _event=None) -> None:
        if self._timer is not None:
            try:
                self.widget.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        if self.label is not None:
            try:
                self.label.destroy()
            except tk.TclError:
                pass
            self.label = None
