"""設定画面のページ。どのページに、何を、どの順で置くかを決める。

ページは Page を継いで作る。窓の側（settings_window.SettingsWindow）から見た
約束は次のとおり。

- fill(body) … 部品を並べる。初めて開いたときに 1 度だけ呼ばれる
- refresh(values) … 値が変わるたびに、説明や使える・使えないをそろえる
- values() … このページだけが持つ値を、保存する形で返す
- problems() … 誤りのある部品を返す。欄のそばに理由も出す
- draft() … まだ反映していない、書きかけの内容
- commit() … 書きかけの内容を、保存の前に取り込む
"""
from __future__ import annotations

import json
import shutil
import tkinter as tk
from functools import lru_cache
from pathlib import Path
from tkinter import filedialog

from PIL import Image, ImageDraw

from . import settings as _settings
from . import ui_kit as ui
from .areas import DEFAULT_AREAS
from .config import VIDEO_EXTENSIONS, monitor_content
from .grouping import (
    DEFAULT_GROUP_COLOR, MAX_GAP, MAX_PADDING, find_groups,
    normalize_grouping, normalize_groups, same_icon, tidy_name,
)
from .monitors import virtual_screen_rect
from .preview import thumbnail

_IMAGE_TYPES = ("画像ファイル", "*.png *.jpg *.jpeg *.gif *.bmp *.webp")
_VIDEO_TYPES = ("動画ファイル", " ".join(f"*{ext}" for ext in VIDEO_EXTENSIONS))

_LOOKS = {"off": "動かない", "bubble": "泡", "jelly": "ゼリー"}
#: 泡の形の (札の名前, 選んだときに出す説明)。
_BUBBLES = {
    "round": ("まとめて丸く", "エリア 1 つを、いつもまん丸の泡 1 つで包みます。"
              "近くの泡とは重なります。"),
    "each": ("1 個ずつ丸く", "アイコンを 1 個ずつ、小さな泡で包みます。"),
}
_CORNERS = {"square": "角張った四角", "round": "角の丸い四角"}


def _firmness(value) -> str:
    """ゼリーの硬さの数に、感じの分かる言葉を添える。"""
    words = ("とても柔らかい", "柔らかめ", "ふつう", "硬め", "とても硬い")
    return f"{words[min(4, int(value) // 20)]}（{int(value)}）"


_WIDGET_NAMES = {"clock": "時計", "calendar": "カレンダー",
                 "sysinfo": "システム情報", "memo": "メモ",
                 _settings.WIDGET_TYPE_PLUGIN: "自作のプラグイン"}


# ---------------------------------------------------------------- 絵

@lru_cache(maxsize=64)
def _look_picture(mode, width, height, scale, shape="round", corner="square"):
    return thumbnail(mode, (width / scale, height / scale), scale, shape, corner)


def _theme_picture(name, width, height) -> Image.Image:
    """配色の札の絵。6 種類のエリアの色を、枠の色で縁取って並べる。"""
    style = _settings.theme_style(name)
    fine = 4
    image = Image.new("RGB", (width * fine, height * fine), "#141416")
    draw = ImageDraw.Draw(image)
    gap = height * fine * 0.12
    wide = (width * fine - gap * 4) / 3
    tall = (height * fine - gap * 3) / 2
    for index, color in enumerate(style["colors"].values()):
        x = gap + (index % 3) * (wide + gap)
        y = gap + (index // 3) * (tall + gap)
        box = tuple(map(round, (x, y, x + wide, y + tall)))
        draw.rounded_rectangle(box, round(tall * 0.22),
                               fill=color, outline=style["border_color"],
                               width=max(1, round(height * fine * 0.022)))
    return image.resize((width, height), Image.Resampling.BOX)


def mode_of(cfg: dict) -> str:
    """共通の設定で出す物を、モニターごとの内容と同じ名前で返す。"""
    content = monitor_content({**cfg, "monitors": {}}, _Nowhere)
    if content.background in ("photo", "video"):
        return content.background
    return "areas" if content.look == "still" else content.look


class _Nowhere:
    """どのモニターでもない物。共通の設定の内容を調べるのに使う。"""

    id = device = ""


# ---------------------------------------------------------------- 部品

class Note(ui.Text):
    """説明の文。直す所があるときは、赤い印を付ける。"""

    def __init__(self, parent, text=""):
        super().__init__(parent, text, "helper")
        self.message, self.kind = text, "info"

    def show(self, message: str, kind: str = "info") -> None:
        if (message, kind) == (self.message, self.kind):
            return
        self.message, self.kind = message, kind
        wrong = kind == "error"
        icon = ui.Theme.of(self).icon("alert", 16, ui.DANGER) if wrong else ""
        self.configure(text=(" " if wrong else "") + message, image=icon,
                       compound="left", fg=ui.DANGER if wrong else ui.MUTED)


def _show_when(widget, visible: bool, **where) -> None:
    """visible のときだけ、pack で置く。"""
    if visible and not widget.winfo_manager():
        widget.pack(**where)
    elif not visible and widget.winfo_manager():
        widget.pack_forget()


def _rule(parse):
    """settings の parse_* を、欄のすぐ下に出す短い文で断る形にする。"""
    def check(text):
        try:
            return parse(text)
        except ValueError as exc:
            raise ValueError(str(exc).split(": ")[0] + "。") from exc
    return check


class PathField(tk.Frame):
    """ファイルかフォルダの欄。選んであるときだけ、外すボタンも出す。"""

    def __init__(self, parent, text, variable, pick, *, clear, helper="",
                 button="ファイルを選ぶ", ui_id=None):
        super().__init__(parent, bg=parent.cget("bg"))
        self.variable = variable
        self.field = ui.TextField(self, text, variable, helper=helper,
                                  button=(button, pick), ui_id=ui_id)
        self.field.pack(fill="x")
        self.clear = ui.Button(self, clear, lambda: variable.set(""),
                               kind="text", icon="close",
                               ui_id=f"{ui_id}.clear")
        self.refresh()

    def refresh(self):
        _show_when(self.clear, bool(self.variable.get().strip()), anchor="w")


def _pick_file(root, variable, title, *types) -> None:
    """今のファイルのある所から、ファイルを選んでもらう。"""
    now = variable.get().strip()
    folder = Path(now).parent if now else None
    chosen = filedialog.askopenfilename(
        parent=root, title=title, filetypes=[*types, ("すべてのファイル", "*.*")],
        **({"initialdir": str(folder)} if folder and folder.is_dir() else {}))
    if chosen:
        variable.set(chosen)


class MonitorMap(ui.Chooser):
    """モニターの並びの図。押すと、設定するモニターが変わる。"""

    HEIGHT = 132

    def __init__(self, parent, monitors, variable, picture, **rest):
        self.monitors, self.picture = monitors, picture
        self._photos = {}
        super().__init__(parent, [
            (index, f"モニター {monitor.number or index + 1}")
            for index, monitor in enumerate(monitors)], variable,
            height=ui.Theme.of(parent).px(self.HEIGHT), **rest)
        self.redraw()

    def paint(self):
        px = self.theme.px
        width, height = self.area
        left, top, wide, tall = virtual_screen_rect(self.monitors)
        zoom = min((width - px(8)) / wide, (height - px(8)) / tall)
        zoom = min(zoom, px(256) / max(m.width for m in self.monitors))
        x_at = (width - wide * zoom) / 2 - left * zoom
        y_at = (height - tall * zoom) / 2 - top * zoom
        self._boxes = []
        gap, used = px(3), {}
        for index, monitor in enumerate(self.monitors):
            x0, y0, x1, y1 = (round(value) for value in (
                x_at + monitor.x * zoom + gap, y_at + monitor.y * zoom + gap,
                x_at + monitor.right * zoom - gap,
                y_at + monitor.bottom * zoom - gap))
            self._boxes.append((x0, y0, x1, y1))
            chosen, hot = index == self.index, index == self._hot
            border = (ui.FOCUS if chosen and self.ring else ui.ACCENT if chosen
                      else ui.TEXT if hot else ui.BORDER)
            line = 3 if chosen else 1
            self.create_rectangle(x0, y0, x1, y1, fill=border, width=0)
            edge = px(line)
            size = max(1, x1 - x0 - edge * 2), max(1, y1 - y0 - edge * 2)
            key = (*self.picture(index), size)
            # 同じ絵のモニターが並んでも、絵は 1 つだけ作る。置き換えると、
            # 先に置いた方の絵が片付けられて、灰色の四角になる。
            used[key] = used.get(key) or self._photos.get(key) or (
                self.theme.photo(_look_picture(
                    key[0], *size, self.theme.scale, key[1])))
            self.create_image(x0 + edge, y0 + edge, image=used[key], anchor="nw")
            side = px(26)
            self.create_rectangle(
                x0 + edge, y0 + edge, x0 + edge + side, y0 + edge + side,
                width=0, fill=ui.ACCENT if chosen else ui.RAISED)
            self.draw_text(
                x0 + edge + side // 2, y0 + edge + side // 2,
                str(monitor.number or index + 1), "strong",
                ui.ON_ACCENT if chosen else ui.TEXT, "center")
        self._photos = used


# ---------------------------------------------------------------- ページ

class Page:
    """ページの土台。"""

    key = title = helper = icon = ""
    #: このページで見本に映す物。空なら、前のページのまま。
    aim = ""
    #: このページを開いたときの、見本のアイコンの並び（preview.ARRANGEMENTS）。
    arrangement = "icons"

    def __init__(self, window):
        self.window = window
        self.built = False
        self._sized = []            # 幅に合わせて絵の大きさを変える札

    def open(self):
        """まだなら組み立てる。"""
        if self.built:
            return
        self.frame = ui.ScrollPage(self.window.main, padding=24, max_width=640,
                                   ui_id=f"page.{self.key}")
        ui.PageHeader(self.frame.body, self.title, self.helper).pack(
            fill="x")
        self.fill(self.frame.body)
        self.built = True

    def card(self, title="", helper=""):
        px = self.window.theme.px
        card = ui.Card(self.frame.body, title, helper)
        card.pack(fill="x", pady=(0, px(ui.SPACE_M)))
        card.body.card = card
        return card.body

    def divide(self, body):
        px = self.window.theme.px
        ui.Divider(body).pack(fill="x", pady=px(6))

    def field(self, body, key, text, parse, **options):
        """入力欄。左に寄せ、数の欄は短くする。"""
        made = ui.TextField(body, text, self.window.v[key], validate=_rule(parse),
                            ui_id=key, **options)
        made.pack(fill="x", pady=(0, self.window.theme.px(ui.SPACE_M)))
        return made

    def labelled(self, body, text, make):
        """名前を上に付けた選択。"""
        px = self.window.theme.px
        holder = tk.Frame(body, bg=body.cget("bg"))
        ui.Text(holder, text).pack(fill="x", pady=(0, px(6)))
        made = make(holder)
        made.pack(anchor="w")
        holder.control = made
        return holder

    def thumb(self, count, least=84, most=132):
        """1 段に count 枚が並ぶ、札の絵の大きさ。"""
        width = min(640, self.window.controls_width - 64) - 40
        wide = (width - 12 * (count - 1)) // count - 12
        wide = max(least, min(most, wide))
        return wide, wide * 9 // 16

    def cards(self, parent, options, variable, room, **rest):
        """絵を見て選ぶ札。room は thumb に渡す引数。"""
        made = ui.ChoiceCards(parent, options, variable,
                              thumb=self.thumb(*room), **rest)
        self._sized.append((made, room))
        return made

    def fit(self):
        """札の絵を、今の幅に 1 段で並ぶ大きさにする。"""
        for made, room in self._sized:
            made.set_thumb(self.thumb(*room))

    def fill(self, body):
        raise NotImplementedError

    def refresh(self, values):
        pass

    def values(self) -> dict:
        return {}

    def problems(self) -> list:
        return []

    def draft(self):
        return None

    def commit(self):
        pass


class LookPage(Page):
    key, title, icon = "look", "見た目", "style"
    helper = "エリアの見せ方を選びます。右の見本に、すぐ映ります。"
    aim = "common"

    def fill(self, body):
        window, px = self.window, self.window.theme.px
        v = window.v
        card = self.card()
        scale = window.theme.scale
        self.looks = self.cards(card, [
            ui.Choice(value, label, lambda w, h, mode=value: _look_picture(
                "areas" if mode == "off" else mode, w, h, scale))
            for value, label in _LOOKS.items()], v["animated_effect"],
            (3,), ui_id="animated_effect")
        self.looks.pack(fill="x")
        self.bubbles = tk.Frame(card, bg=ui.SURFACE)
        ui.Text(self.bubbles, "泡の形").pack(fill="x", pady=(0, px(6)))
        self.cards(self.bubbles, [
            ui.Choice(value, label, lambda w, h, shape=value: _look_picture(
                "bubble", w, h, scale, shape))
            for value, (label, _note) in _BUBBLES.items()], v["bubble_shape"],
            (3,), ui_id="bubble_shape").pack(fill="x")
        self.corners = tk.Frame(card, bg=ui.SURFACE)
        ui.Text(self.corners, "枠の角").pack(fill="x", pady=(0, px(6)))
        self.cards(self.corners, [
            ui.Choice(value, label, lambda w, h, corner=value: _look_picture(
                "areas", w, h, scale, corner=corner))
            for value, label in _CORNERS.items()], v["corner_shape"],
            (3,), ui_id="corner_shape").pack(fill="x")
        self.jelly = ui.Slider(
            card, "ゼリーの硬さ", v["jelly_firmness"], formatter=_firmness,
            ui_id="jelly_firmness")
        self.touch = ui.Toggle(
            card, "右クリックで割る・揺らす", v["click_effect"],
            helper="泡は割れてまた膨らみ、ゼリーは揺れます。メニューも"
                   "いつもどおり出ます。見本でも試せます。",
            ui_id="click_effect")
        self.bubble_note = Note(self.bubbles)
        self.bubble_note.pack(fill="x", pady=(px(8), 0))
        self.priority = Note(card)
        self.others = tk.Frame(card, bg=ui.SURFACE)
        self.others_note = Note(self.others)
        self.others_note.pack(fill="x")
        ui.Button(self.others, "モニターのページを開く",
                  lambda: window.show_page("monitor"), kind="text",
                  ui_id="open.monitor").pack(anchor="w")
        self.line = ui.Divider(card)
        self.line.pack(fill="x", pady=(px(14), px(4)))
        ui.Toggle(card, "エリアの名前を表示する", v["name_enabled"],
                  helper="「アプリ」「文書」などの文字です。",
                  ui_id="name_enabled").pack(fill="x")
        self.divide(card)
        ui.Toggle(card, "中身の一覧を表示する", v["items_enabled"],
                  helper="ふだんは出ません。アイコンの場所を読めないときと、"
                         "書き出す画像に出ます。",
                  ui_id="items_enabled").pack(fill="x")

        card = self.card("配色", "エリアの色と枠を、まとめて変えます。")
        self.theme = tk.StringVar(window.root, _settings.matching_theme(
            window.gather()))
        self.before = None
        self.cards(card, [
            ui.Choice(name, name, lambda w, h, name=name:
                      _theme_picture(name, w, h))
            for name in _settings.THEME_NAMES], self.theme,
            (4, 72, 108), command=self.apply_theme,
            ui_id="theme").pack(fill="x")
        self.own = Note(card)

        card = self.card("背景", "エリアの後ろに映す物です。")
        self.background = PathField(
            card, "画像か動画のファイル", v["background"], self.pick_background,
            clear="背景を外して壁紙に戻す", ui_id="background")
        self.background.pack(fill="x")
        notes = [
            "選ばなければ、今の Windows の壁紙がそのまま見えます。"
            "Windows の壁紙の設定は変えません。",
            _settings.wallpaper_note(window.monitors, window.output),
            "" if shutil.which("ffmpeg") else
            "動画を流すには ffmpeg（動画を読むための無料のソフト）が必要です。"
            "この PC では見つかりません。"]
        for text in filter(None, notes):
            Note(card, text).pack(fill="x", pady=(px(8), 0))

    def pick_background(self):
        _pick_file(self.window.root, self.window.v["background"],
                   "背景のファイル", _IMAGE_TYPES, _VIDEO_TYPES)

    def _style_variables(self):
        v = self.window.v
        return {**{("colors", name): var
                   for name, var in self.window.colors.items()},
                **{key: v[key] for key in (
                    "border_color", "area_opacity", "border_opacity",
                    "border_width")}}

    def apply_theme(self):
        variables = self._style_variables()
        before = {key: var.get() for key, var in variables.items()}
        style = _settings.theme_style(self.theme.get())
        for key, var in variables.items():
            var.set(style["colors"][key[1]] if isinstance(key, tuple)
                    else style[key])
        self.window.arrangement = "icons"

        def undo():
            for key, value in before.items():
                variables[key].set(value)
            self.window.arrangement = "icons"

        self.window.offer_undo(f"配色を「{self.theme.get()}」にしました。", undo)

    def refresh(self, values):
        px = self.window.theme.px
        name = _settings.matching_theme(values)
        if name != self.theme.get():
            self.theme.set(name)
        self.own.show("今は、自分で決めた色です。上から選ぶと置き換わります。")
        _show_when(self.own, not name, fill="x", pady=(px(10), 0))
        self.background.refresh()
        # どこかのモニターで泡を使うときだけ、形を選ばせる。
        self.bubble_note.show(_BUBBLES[values["bubble_shape"]][1])
        modes = [row["mode"] for row in values["monitor_rows"]]
        used = {values["animated_effect"], *modes}
        _show_when(self.touch, not used.isdisjoint({"bubble", "jelly"}),
                   fill="x", pady=(px(14), 0), after=self.looks)
        _show_when(self.jelly, "jelly" in used,
                   fill="x", pady=(px(14), 0), after=self.looks)
        _show_when(self.bubbles, "bubble" in (values["animated_effect"], *modes),
                   fill="x", pady=(px(14), 0), after=self.looks)
        # 同じく、動かない枠を使うときだけ、角を選ばせる。動画と写真の上も同じ枠。
        _show_when(self.corners, values["animated_effect"] == "off"
                   or not {"areas", "video", "photo"}.isdisjoint(modes),
                   fill="x", pady=(px(14), 0), after=self.looks)
        cfg = self.window.sample_cfg
        note = _settings.effect_priority_note({**cfg, "monitors": {}}).strip()
        self.priority.show(note)
        _show_when(self.priority, bool(note), fill="x", pady=(px(10), 0),
                   before=self.line)
        apart = [f"モニター {monitor.number or '?'}" for row, monitor in zip(
            values["monitor_rows"], self.window.monitors)
            if row["mode"] != "inherit"]
        self.others_note.show(
            f"{'、'.join(apart)}は個別の設定なので、ここで選んだ見た目は出ません。")
        _show_when(self.others, bool(apart), fill="x", pady=(px(10), 0),
                   before=self.line)


class MonitorPage(Page):
    key, title, icon = "monitor", "モニター", "monitor"
    helper = "モニターごとに、出す物を選びます。"
    aim = "monitor"

    def __init__(self, window):
        super().__init__(window)
        self.saved = window.initial["monitors"]
        self.rows = _settings.monitor_rows(window.monitors, self.saved)
        self.modes = [window.var(row["mode"]) for row in self.rows]
        self.paths = [window.var(row["background"]) for row in self.rows]
        self.selected = tk.IntVar(window.root, 0)
        self.common, self.shape = "areas", "round"

    @property
    def chosen(self):
        """選んでいるモニター。"""
        monitors = self.window.monitors
        return monitors[self.selected.get()] if monitors else None

    def values(self):
        return {"monitor_rows": [
            {**row, "mode": mode.get(), "background": path.get()}
            for row, mode, path in zip(self.rows, self.modes, self.paths)]}

    def fill(self, body):
        window, px = self.window, self.window.theme.px
        self.panels = []
        if not self.rows:
            Note(self.card(), "モニターの一覧を読めませんでした。保存してある"
                 "設定はそのまま残ります。").pack(fill="x")
            return
        self.common = mode_of(window.sample_cfg)
        self.shape = window.sample_cfg["bubble_shape"]
        card = self.card("並び", "図のモニターを選ぶと、見本もそのモニターになります。"
                         if len(self.rows) > 1 else "")
        self.map = MonitorMap(card, window.monitors, self.selected,
                              self.look_of, command=self.select,
                              ui_id="monitors")
        self.map.pack(fill="x")
        away = _settings.away_note(self.rows, self.saved)
        if away:
            Note(card, away).pack(fill="x", pady=(px(10), 0))
        self.holder = self.card("出す物", " ")
        for index in range(len(self.rows)):
            self.panels.append(self._panel(index))
        self.select()

    def look_of(self, index):
        """図に載せる絵の (見た目の名前, 泡の形)。"""
        mode = self.modes[index].get()
        return self.common if mode == "inherit" else mode, self.shape

    def _panel(self, index):
        window, px = self.window, self.window.theme.px
        scale = window.theme.scale
        panel = tk.Frame(self.holder, bg=ui.SURFACE)
        path = self.paths[index]
        panel.cards = self.cards(panel, [
            ui.Choice(mode, label, lambda w, h, mode=mode: _look_picture(
                self.common if mode == "inherit" else mode, w, h, scale,
                self.shape))
            for mode, label in _settings.MONITOR_MODE_LABELS.items()],
            self.modes[index], (4, 72, 104),
            ui_id=f"monitor.{index}.mode")
        panel.cards.pack(fill="x")
        panel.shown = self.common, self.shape
        panel.refused = False       # 保存しようとして、足りない物があった
        panel.hint = Note(panel)
        panel.hint.pack(fill="x", pady=(px(12), 0))

        def pick():
            video = self.modes[index].get() == "video"
            _pick_file(
                window.root, path, f"{self.rows[index]['label']}のファイル",
                *(() if video else (_IMAGE_TYPES,)), _VIDEO_TYPES)

        panel.path = PathField(panel, "後ろに映す画像か動画", path, pick,
                               clear="ファイルを外す",
                               ui_id=f"monitor.{index}.path")
        return panel

    def select(self):
        index = self.selected.get()
        for panel in self.panels:
            panel.pack_forget()
        self.panels[index].pack(fill="x")
        self.holder.card.helper.configure(text=self.rows[index]["label"])
        self.window.changed()

    def refresh(self, values):
        self.common = mode_of(self.window.sample_cfg)
        self.shape = self.window.sample_cfg["bubble_shape"]
        px = self.window.theme.px
        scale = self.window.theme.scale
        for panel, row in zip(self.panels, values["monitor_rows"]):
            mode = row["mode"]
            if panel.shown != (self.common, self.shape):
                panel.shown = self.common, self.shape
                for look, picture in (("inherit", self.common),
                                      ("bubble", "bubble")):
                    panel.cards.set_image(
                        look, lambda w, h, picture=picture: _look_picture(
                            picture, w, h, scale, self.shape))
            panel.path.field.label.configure(
                text="流す動画のファイル" if mode == "video"
                else "後ろに映す画像か動画")
            _show_when(panel.path, mode in _settings.MONITOR_FILE_MODES,
                       fill="x", pady=(px(14), 0))
            panel.path.refresh()
            wrong = self._problem(row, values)
            if not wrong:
                panel.path.field.set_error("")
                panel.refused = False
            if panel.refused and mode != "video":
                panel.hint.show(wrong, "error")
            else:
                panel.hint.show(_settings.monitor_hint(
                    mode, row["background"], values["background"]))
        if self.panels:
            self.map.redraw()

    @staticmethod
    def _problem(row, values):
        try:
            _settings.check_monitor_row(
                row, values["background"], values["photoframe"])
        except ValueError as exc:
            # どのモニターかは、欄の上にもう出ている。
            return (str(exc).replace(row["label"], "このモニター")
                    .replace("\n", ""))
        return ""

    def problems(self):
        wrong, values = [], self.window.gather()
        for index, (panel, row) in enumerate(
                zip(self.panels, values["monitor_rows"])):
            message = self._problem(row, values)
            panel.refused = bool(message)
            if not message:
                continue
            if not wrong:
                self.selected.set(index)
                self.select()
                self.refresh(values)
            if row["mode"] == "video":
                panel.path.field.set_error(message)
                wrong.append(panel.path.field)
            else:
                panel.hint.show(message, "error")
                wrong.append(panel.hint)
        return wrong


class AreaPage(Page):
    key, title, icon = "area", "エリア", "area"
    helper = "種類ごとの色と、塗りと枠を細かく決めます。"

    def fill(self, body):
        window, px = self.window, self.window.theme.px
        v = window.v
        card = self.card("色と表示", "オフにした種類のエリアは描きません。")
        for index, area in enumerate(DEFAULT_AREAS):
            if index:
                ui.Divider(card).pack(fill="x", pady=px(2))
            row = tk.Frame(card, bg=ui.SURFACE)
            row.pack(fill="x")
            swatch = ui.ColorSwatch(row, area.name, window.colors[area.name],
                                    ui_id=f"color.{area.name}")
            switch = ui.Toggle(row, "", window.area_on[area.name],
                               ui_id=f"area.{area.name}")
            switch.configure(width=px(108))
            # 先に置いた物から場所を取る。狭くても、切り替えは切れない。
            switch.pack(side="right", padx=(px(12), 0))
            swatch.pack(side="left", fill="x", expand=True)
            ui.Tooltip(switch, f"「{area.name}」のエリアを表示する")

        card = self.card("塗り")
        ui.Toggle(card, "エリアの中を塗る", v["fill_enabled"],
                  ui_id="fill_enabled").pack(fill="x")
        self.fill_opacity = ui.Slider(
            card, "塗りの濃さ", v["area_opacity"], unit="%",
            ui_id="area_opacity")
        self.fill_opacity.pack(fill="x", pady=(px(8), 0))

        card = self.card("枠")
        ui.Toggle(card, "枠を描く", v["border_enabled"],
                  ui_id="border_enabled").pack(fill="x")
        width = int(window.initial["border_width"])
        self.border = [
            ui.ColorSwatch(card, "枠の色", v["border_color"],
                           ui_id="border_color"),
            ui.Slider(card, "枠の太さ", v["border_width"], from_=1,
                      to=max(16, width), unit="画素", ui_id="border_width"),
            ui.Slider(card, "枠の濃さ", v["border_opacity"], unit="%",
                      ui_id="border_opacity")]
        for control in self.border:
            control.pack(fill="x", pady=(px(8), 0))

    def refresh(self, values):
        self.fill_opacity.set_enabled(values["fill_enabled"])
        for control in self.border:
            control.set_enabled(values["border_enabled"])


class GroupPage(Page):
    key, title, icon = "group", "グループ", "group"
    helper = "どのアイコンを 1 つの枠にまとめるかを決めます。"
    arrangement = "group"

    #: 新しいグループに順に付ける色。
    COLORS = (DEFAULT_GROUP_COLOR, "#E53935", "#FFC24B", "#F2EEE6", "#9AA0AA")

    def __init__(self, window):
        super().__init__(window)
        self.v = {key: window.var(value, "group") for key, value in
                  normalize_grouping(window.initial["grouping"]).items()}
        self.groups = normalize_groups(window.initial["groups"])
        self.at = None              # 中身を見せているグループ
        self.one = {"name": tk.StringVar(window.root),
                    "color": tk.StringVar(window.root, DEFAULT_GROUP_COLOR),
                    "enabled": tk.BooleanVar(window.root, True)}
        self.loading = False
        for var in self.one.values():
            window.watch(var, self._one_changed)
        self.icons = []             # 今のデスクトップのアイコンの名前
        self.free = []              # そのうち、足す一覧に出している物

    def values(self):
        return {"grouping": {key: var.get() for key, var in self.v.items()},
                "groups": [{**group, "items": list(group["items"])}
                           for group in self.groups]}

    def fill(self, body):
        px = self.window.theme.px
        card = self.card("登録したグループ",
                         "名前を付けて、好きなアイコンを入れます。入れた"
                         "アイコンは、種類に関わらずそのグループになります。")
        self.list = ui.ListBox(
            card, rows=4, on_select=self._selected, ui_id="groups",
            empty_text="まだありません。「グループを作る」で足せます。")
        self.list.pack(fill="x")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x", pady=(px(8), 0))
        ui.Button(row, "グループを作る", self.add, icon="plus",
                  ui_id="group.add").pack(side="left")
        self.remove_button = ui.Button(row, "選んだグループを消す", self.remove,
                                       ui_id="group.remove")
        self.remove_button.pack(side="left", padx=(px(8), 0))
        self.divide(card)
        ui.Toggle(card, "離れていても 1 つの枠で囲む", self.v["together"],
                  helper="オフなら、同じグループでも離れた物は別の枠になります。",
                  ui_id="group.together").pack(fill="x")

        card = self.card("選んだグループの中身")
        self.empty = Note(card, "上の一覧でグループを選ぶと、名前や色、"
                                "入れるアイコンを決められます。")
        self.panel = tk.Frame(card, bg=ui.SURFACE)
        self.name = ui.TextField(self.panel, "名前", self.one["name"],
                                 validate=self._check_name, ui_id="group.name")
        self.name.pack(fill="x", pady=(0, px(14)))
        ui.ColorSwatch(self.panel, "色", self.one["color"],
                       ui_id="group.color").pack(fill="x")
        ui.Toggle(self.panel, "このグループを表示する", self.one["enabled"],
                  ui_id="group.enabled").pack(fill="x", pady=px(8))
        self.members = self._icon_list(
            "入っているアイコン", "まだ入っていません。下の一覧から入れます。",
            "group.members")
        self.take_button = ui.Button(self.panel, "選んだアイコンを外す", self.take,
                                     ui_id="group.take")
        self.take_button.pack(anchor="w", pady=(px(8), px(14)))
        self.others = self._icon_list(
            "入れられるアイコン", "ほかのグループに入っていないアイコンはありません。",
            "group.others")
        row = tk.Frame(self.panel, bg=ui.SURFACE)
        row.pack(fill="x", pady=(px(8), 0))
        self.put_button = ui.Button(row, "選んだアイコンを入れる", self.put,
                                    icon="plus", ui_id="group.put")
        self.put_button.pack(side="left")
        ui.Button(row, "読み直す", self.reload, kind="text", icon="undo",
                  ui_id="group.reload").pack(side="left", padx=(px(8), 0))

        card = self.card("まとめ方")
        ui.Segmented(card, {"near": "近い物どうし", "kind": "同じ種類どうし",
                            "groups": "登録した物だけ"}, self.v["unit"],
                     ui_id="group.unit").pack(anchor="w")
        self.unit_note = Note(card)
        self.unit_note.pack(fill="x", pady=(px(8), 0))

        card = self.card("つなげる向き",
                         "オンにした向きで隣り合うアイコンを、1 つの枠にします。")
        self.ways = [ui.Toggle(card, text, self.v[key], ui_id=f"group.{key}")
                     for key, text in (("horizontal", "横の隣"),
                                       ("vertical", "縦の隣"),
                                       ("diagonal", "斜めの隣"))]
        for index, switch in enumerate(self.ways):
            if index:
                ui.Divider(card).pack(fill="x", pady=px(2))
            switch.pack(fill="x")
        self.labelled(card, "間に空いていてもよいマス", lambda parent: ui.Segmented(
            parent, [(count, f"{count} マス" if count else "なし")
                     for count in range(MAX_GAP + 1)], self.v["gap"],
            ui_id="group.gap")).pack(fill="x", pady=(px(14), 0))

        card = self.card("枠")
        self.shape = self.labelled(card, "枠の形", lambda parent: ui.Segmented(
            parent, {"fit": "アイコンに沿わせる", "box": "いつも四角"},
            self.v["shape"], ui_id="group.shape"))
        self.shape.pack(fill="x")
        self.clear = ui.Toggle(
            card, "ほかのアイコンが入らないように枠を分ける", self.v["clear"],
            helper="オフにすると、L 字に並んだ物も 1 つの四角で囲み、"
                   "間のアイコンが枠に入ることがあります。",
            ui_id="group.clear")
        self.singles = ui.Toggle(card, "1 個だけのアイコンも囲む",
                                 self.v["singles"], ui_id="group.singles")
        self.singles.pack(fill="x", pady=(px(8), 0))
        ui.Slider(card, "アイコンと枠の間", self.v["padding"], to=MAX_PADDING,
                  unit="画素", ui_id="group.padding").pack(
                      fill="x", pady=(px(8), 0))
        self.icons = _settings.desktop_icon_names()
        self._list(None)

    def _icon_list(self, title, empty, ui_id):
        px = self.window.theme.px
        ui.Text(self.panel, title).pack(fill="x", pady=(0, px(6)))
        made = ui.ListBox(self.panel, rows=5, many=True, empty_text=empty,
                          on_select=self._buttons, ui_id=ui_id)
        made.pack(fill="x")
        return made

    def refresh(self, values):
        unit = values["grouping"]["unit"]
        self.unit_note.show({
            "near": "隣り合うアイコンを、種類を混ぜて 1 つの枠にします。"
                    "名前と色は、いちばん多い種類の物になります。",
            "kind": "隣り合っていても、種類が違えば別の枠にします。",
            "groups": "上で登録したグループだけを囲みます。"
                      "ほかのアイコンには枠が付きません。"}[unit])
        _show_when(self.clear, values["grouping"]["shape"] == "box", fill="x",
                   pady=(self.window.theme.px(8), 0), after=self.shape)

    # グループの一覧

    @staticmethod
    def label(group):
        return (f"{'オン' if group['enabled'] else 'オフ'}　{group['name']}"
                f"（{len(group['items'])} 個）")

    def _list(self, index):
        self.list.set_items(map(self.label, self.groups), index)
        self._open(index)

    def _selected(self):
        if self.at is not None and not self.name.check():
            self.list.select(self.at)   # 直すまで、名前の途中の行に留まる
            return
        self._open(self.list.index)

    def _open(self, index):
        """index のグループの中身を見せる。None なら何も選んでいない。"""
        self.at = index
        chosen = index is not None
        if chosen:
            self.loading = True
            for key, var in self.one.items():
                var.set(self.groups[index][key])
            self.loading = False
            self.name.check()
            self._show_icons()
        self.remove_button.set_enabled(chosen)
        _show_when(self.empty, not chosen, fill="x")
        _show_when(self.panel, chosen, fill="x")

    def _show_icons(self):
        self.members.set_items(
            name if not self.icons
            or any(same_icon(name, icon) for icon in self.icons)
            else f"{name}（今のデスクトップに無い）"
            for name in self.groups[self.at]["items"])
        self.free = [name for name, taken in zip(
            self.icons, find_groups(self.icons, self.groups)) if taken is None]
        self.others.set_items(self.free)
        self._buttons()

    def _buttons(self):
        self.take_button.set_enabled(bool(self.members.chosen))
        self.put_button.set_enabled(bool(self.others.chosen))

    def _check_name(self, text):
        name = tidy_name(text)
        if not name:
            raise ValueError("名前を入れてください。")
        if any(index != self.at and group["name"] == name
               for index, group in enumerate(self.groups)):
            raise ValueError("同じ名前のグループがあります。")

    def _one_changed(self):
        if self.loading or self.at is None:
            return
        group = self.groups[self.at]
        group.update({key: var.get() for key, var in self.one.items()})
        group["name"] = tidy_name(group["name"])
        self.list.set_items(map(self.label, self.groups), self.at)
        self.window.changed("group")

    def _replace(self, groups, index):
        self.groups = groups
        self._list(index)
        self.window.changed("group")

    def add(self):
        if self.at is not None and not self.name.check():
            self.name.invoke()
            return
        names = {group["name"] for group in self.groups}
        number = next(count for count in range(1, len(names) + 2)
                      if f"グループ {count}" not in names)
        self._replace([*self.groups, {
            "name": f"グループ {number}", "enabled": True, "items": [],
            "color": self.COLORS[len(self.groups) % len(self.COLORS)]}],
            len(self.groups))

    def remove(self):
        before, at = self.groups, self.at
        name = before[at]["name"]
        self._replace([*before[:at], *before[at + 1:]], None)
        self.window.offer_undo(f"「{name}」を消しました。",
                               lambda: self._replace(before, at))

    def _set_items(self, items):
        group = {**self.groups[self.at], "items": items}
        self._replace([*self.groups[:self.at], group,
                       *self.groups[self.at + 1:]], self.at)

    def put(self):
        self._set_items([*self.groups[self.at]["items"],
                         *(self.free[index] for index in self.others.chosen)])

    def take(self):
        gone = set(self.members.chosen)
        self._set_items([name for index, name in enumerate(
            self.groups[self.at]["items"]) if index not in gone])

    def reload(self):
        self.icons = _settings.desktop_icon_names()
        self._show_icons()

    def problems(self):
        return [] if self.at is None or self.name.check() else [self.name]


class PhotoPage(Page):
    key, title, icon = "photo", "写真", "photoframe"
    helper = "選んだ写真を、エリアの後ろで順に映します。"
    aim = "photo"

    def __init__(self, window):
        super().__init__(window)
        start = window.initial["photoframe"]
        self.v = {key: window.var(start[key]) for key in (
            "enabled", "source_folder", "order", "interval", "transition",
            "transition_seconds", "fit")}
        self.images = list(start["images"])
        self.overrides = {path: dict(entry)
                          for path, entry in start["per_image"].items()}
        self.path = None            # 個別の設定を見せている画像
        self.one = {key: tk.StringVar(window.root) for key in (
            "interval", "transition", "transition_seconds", "fit")}
        self.one["enabled"] = tk.BooleanVar(window.root, True)
        self.loading = False
        for var in self.one.values():
            window.watch(var, self._one_changed)

    def values(self):
        return {"photoframe": {
            **{key: var.get() for key, var in self.v.items()},
            "images": list(self.images),
            "per_image": {path: dict(entry)
                          for path, entry in self.overrides.items()}}}

    def show(self, form):
        """写真の値をまとめて差し替える。"""
        for key, var in self.v.items():
            var.set(form[key])
        self.images = list(form["images"])
        self.overrides = {path: dict(entry)
                          for path, entry in form["per_image"].items()}
        self._list(self.path)
        self.window.changed()

    def fill(self, body):
        px = self.window.theme.px
        card = self.card()
        ui.Toggle(card, "フォトフレームを使う", self.v["enabled"],
                  helper="共通の設定のモニター全てに映します。特定の"
                         "モニターだけなら、オフのまま「モニター」で選びます。",
                  ui_id="photo.enabled").pack(fill="x")
        self.divide(card)
        self.folder = PathField(
            card, "写真のフォルダ", self.v["source_folder"], self.pick_folder,
            clear="フォルダを外す", button="フォルダを選ぶ",
            helper="中のフォルダの写真も使います。", ui_id="photo.folder")
        self.folder.pack(fill="x", pady=(px(8), px(14)))
        ui.Text(card, "1 枚ずつ足した画像").pack(fill="x", pady=(0, px(6)))
        self.list = ui.ListBox(
            card, rows=4, on_select=self._selected, ui_id="photo.images",
            empty_text="まだありません。「画像を足す」で選べます。")
        self.list.pack(fill="x")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x", pady=(px(8), 0))
        ui.Button(row, "画像を足す", self.add, icon="plus",
                  ui_id="photo.add").pack(side="left")
        self.remove_button = ui.Button(row, "選んだ画像を外す", self.remove,
                                       ui_id="photo.remove")
        self.remove_button.pack(side="left", padx=(px(8), 0))

        card = self.card("切り替え方")
        self.labelled(card, "順番", lambda parent: ui.Segmented(
            parent, _settings.PHOTOFRAME_ORDER_LABELS, self.v["order"],
            ui_id="photo.order")).pack(fill="x", pady=(0, px(14)))
        self.fields = self._pair(card, self.v, "photo")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x", pady=(px(4), 0))
        ui.Button(row, "おまかせにする", self.omakase,
                  ui_id="photo.omakase").pack(side="left")
        self.bulk_button = ui.Button(row, "全ての画像にこの設定を使う", self.bulk,
                                     kind="text", ui_id="photo.bulk")
        self.bulk_button.pack(side="left", padx=(px(8), 0))

        card = self.card("選んだ画像だけの設定")
        self.empty = Note(
            card, "上の一覧で画像を選ぶと、その画像だけの設定を決められます。")
        self.panel = tk.Frame(card, bg=ui.SURFACE)
        self.name = Note(self.panel)
        self.name.pack(fill="x", pady=(0, px(6)))
        ui.Toggle(self.panel, "この画像を使う", self.one["enabled"],
                  ui_id="one.enabled").pack(fill="x", pady=(0, px(8)))
        self.one_fields = self._pair(self.panel, self.one, "one")
        ui.Button(self.panel, "全体と同じ設定に戻す", self.reset, kind="text",
                  icon="undo", ui_id="one.reset").pack(anchor="w")
        self._list(None)

    def _pair(self, card, variables, prefix):
        """間隔・演出・長さ・写り方。全体と画像ごとで同じ並びにする。"""
        px = self.window.theme.px
        own = prefix == "one"

        def rule(parse, label):
            def check(text):
                if own and not text.strip():
                    return None
                return parse(text) if label is None else parse(text, label)
            return _rule(check)

        def choices(labels):
            inherit = {"": "全体と同じ"} if own else {}
            return {**inherit, **labels}

        grid = tk.Frame(card, bg=ui.SURFACE)
        grid.pack(fill="x")
        grid.columnconfigure((0, 1), weight=1, uniform="half")
        blank = "空欄なら全体と同じです。" if own else ""
        fields = [
            ui.TextField(grid, "切り替えの間隔", variables["interval"],
                         unit="秒", helper=blank, validate=rule(
                             _settings.parse_seconds, "間隔"),
                         ui_id=f"{prefix}.interval"),
            ui.TextField(grid, "演出の長さ", variables["transition_seconds"],
                         unit="秒", helper=blank, validate=rule(
                             _settings.parse_transition_seconds, None),
                         ui_id=f"{prefix}.seconds")]
        menus = [self.labelled(grid, text, lambda parent, key=key, labels=labels:
                               ui.Dropdown(parent, choices(labels),
                                           variables[key], width=196,
                                           ui_id=f"{prefix}.{key}"))
                 for text, key, labels in (
                     ("演出", "transition",
                      _settings.PHOTOFRAME_TRANSITION_LABELS),
                     ("写り方", "fit", _settings.PHOTOFRAME_FIT_LABELS))]
        for index, (field, menu) in enumerate(zip(fields, menus)):
            # 数は 2 つ並べ、名前の長い選択は 1 段ずつ使う。
            field.grid(row=0, column=index, sticky="new",
                       padx=(0, px(8)) if index == 0 else (px(8), 0))
            menu.grid(row=index + 1, column=0, columnspan=2, sticky="ew",
                      pady=(px(14), 0))
            menu.control.pack_configure(fill="x")
        grid.pack_configure(pady=(0, px(14)))
        return fields

    def refresh(self, values):
        self.folder.refresh()
        self.bulk_button.set_enabled(bool(self.images))

    # 画像の一覧

    def _list(self, path):
        """一覧を作り直し、path を選んだ状態にする。"""
        if not self.list_ready:
            return
        index = self.images.index(path) if path in self.images else None
        self.list.set_items([Path(path).name or path for path in self.images],
                            index)
        self._open(None if index is None else path)

    @property
    def list_ready(self):
        return hasattr(self, "panel")

    def _selected(self):
        index = self.list.index
        self._open(None if index is None else self.images[index])

    def _open(self, path):
        """path の画像だけの設定を見せる。None なら何も選んでいない。"""
        self.loading, self.path = True, path
        entry = self.overrides.get(path) or {}
        for key, var in self.one.items():
            var.set(entry.get(key, True if key == "enabled" else ""))
        self.loading = False
        self.remove_button.set_enabled(path is not None)
        for field in self.one_fields:
            field.check()
        self.name.show(path or "")
        for widget, visible in ((self.empty, path is None),
                                (self.panel, path is not None)):
            _show_when(widget, visible, fill="x")

    def _one_changed(self):
        if self.loading or self.path is None:
            return
        entry = {key: var.get() for key, var in self.one.items()}
        plain = entry["enabled"] and not any(
            str(value).strip() for key, value in entry.items()
            if key != "enabled")
        if plain:
            self.overrides.pop(self.path, None)
        else:
            self.overrides[self.path] = entry
        self.window.changed()

    def reset(self):
        self.overrides.pop(self.path, None)
        self._open(self.path)
        self.window.changed()

    def pick_folder(self):
        now = self.v["source_folder"].get().strip()
        chosen = filedialog.askdirectory(
            title="写真のフォルダ", parent=self.window.root,
            **({"initialdir": now} if now and Path(now).is_dir() else {}))
        if chosen:
            self.v["source_folder"].set(chosen)

    def add(self):
        chosen = filedialog.askopenfilenames(
            title="足す画像", parent=self.window.root,
            filetypes=[_IMAGE_TYPES, ("すべてのファイル", "*.*")])
        fresh = [path for path in dict.fromkeys(chosen)
                 if path not in self.images]
        if fresh:
            self.images += fresh
            self._list(self.path)
            self.window.changed()

    def _with_undo(self, message, change):
        before = self.values()["photoframe"]
        change()
        self.window.changed()
        self.window.offer_undo(message, lambda: self.show(before))

    def remove(self):
        path = self.path

        def change():
            self.images.remove(path)
            self.overrides.pop(path, None)
            self._list(None)

        self._with_undo(f"「{Path(path).name}」を一覧から外しました。", change)

    def _convert(self, make, message):
        if self.problems():
            self.window.showerror("", "先に、赤い印の欄を直してください。")
            return
        form = make(self.values())["photoframe"]
        self._with_undo(message, lambda: self.show(form))

    def omakase(self):
        self._convert(_settings.omakase_form_values, "おまかせにしました。")

    def bulk(self):
        self._convert(_settings.bulk_photoframe_form_values,
                      f"{len(self.images)} 枚の画像に、この設定を入れました。")

    def problems(self):
        wrong = [field for field in self.fields if not field.check()]
        for path, entry in self.overrides.items():
            try:
                _settings._override_from_form(entry)
            except ValueError:
                if path not in self.images:
                    continue        # 一覧に無い画像の設定は、画面からは直せない
                self._list(path)
                wrong += [field for field in self.one_fields
                          if not field.check()]
                break
        return wrong


class WidgetPage(Page):
    key, title, icon = "widget", "ウィジェット", "widget"
    helper = "時計やメモを、メインのモニターに置きます。見本には出ません。"

    def __init__(self, window):
        super().__init__(window)
        self.items = _settings.widgets_from_form(window.initial["widgets"])
        self.kind = tk.StringVar(window.root, _settings.WIDGET_TYPES[0])
        window.watch(self.kind, lambda: self.built and self._look())
        self.plugin = tk.StringVar(window.root)
        self.loaded = ""            # 書き始める前の内容
        self.at = None              # 内容を見せている行

    def values(self):
        return {"widgets": _settings.widgets_form_values(self.items)}

    def draft(self):
        return self.text.value.strip() if self.pending else None

    @property
    def pending(self):
        """書きかけで、まだ取り込んでいないか。"""
        return (self.built and self.at is not None
                and self.text.value.strip() != self.loaded)

    def fill(self, body):
        px = self.window.theme.px
        card = self.card("置いてある物")
        self.list = ui.ListBox(
            card, rows=4, on_select=self._selected, ui_id="widgets",
            empty_text="まだありません。下で種類を選んで「足す」を押してください。")
        self.list.pack(fill="x")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x", pady=(px(8), 0))
        self.toggle_button = ui.Button(row, "表示をオフにする", self.toggle,
                                       ui_id="widget.toggle")
        self.toggle_button.pack(side="left")
        self.remove_button = ui.Button(row, "選んだ物を外す", self.remove,
                                       ui_id="widget.remove")
        self.remove_button.pack(side="left", padx=(px(8), 0))

        card = self.card("新しく足す")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x")
        ui.Dropdown(row, _WIDGET_NAMES, self.kind, width=220,
                    ui_id="widget.kind").pack(side="left")
        ui.Button(row, "足す", self.add, icon="plus",
                  ui_id="widget.add").pack(side="left", padx=(px(8), 0))
        self.plugin_field = ui.TextField(
            card, "プラグインの名前", self.plugin,
            helper="設定ファイルの隣の「widgets」に置いた、Python のファイルの名前です。",
            ui_id="widget.plugin")

        card = self.card("選んだ物の細かい設定",
                         "置く場所や更新の間隔を、JSON の形で書き換えます。")
        self.hint = Note(card, "上の一覧で選ぶと、内容が出ます。")
        self.editor = tk.Frame(card, bg=ui.SURFACE)
        self.text = ui.TextArea(self.editor, rows=9, ui_id="widget.json")
        self.text.pack(fill="x")
        for sequence in ("<KeyRelease>", "<<Paste>>", "<<Cut>>", "<<Undo>>"):
            self.text.text.bind(
                sequence, lambda _e: self.window.changed(), add="+")
        self.wrong = Note(self.editor)
        ui.Button(self.editor, "この内容にする", self.apply,
                  ui_id="widget.apply").pack(anchor="w", pady=(px(8), 0))
        self._look()
        self._list(None)

    def _look(self):
        px = self.window.theme.px
        _show_when(self.plugin_field,
                   self.kind.get() == _settings.WIDGET_TYPE_PLUGIN,
                   fill="x", pady=(px(14), 0))

    @staticmethod
    def name(entry):
        kind = entry["type"]
        if kind.startswith("plugin:"):
            name = f"プラグイン {kind.partition(':')[2]}"
        else:
            name = _WIDGET_NAMES.get(kind, kind)
        return f"{name}（{entry['id']}）"

    @classmethod
    def label(cls, entry):
        # 長い名前を省いても読めるよう、オンとオフは頭に置く。
        return f"{'オン' if entry['enabled'] else 'オフ'}　{cls.name(entry)}"

    def _list(self, index):
        self.list.set_items(map(self.label, self.items), index)
        self._open(index)

    def _open(self, index):
        self.at = index
        chosen = index is not None
        self.loaded = json.dumps(
            self.items[index], ensure_ascii=False, indent=2) if chosen else ""
        self.text.set(self.loaded)
        self.wrong.show("")
        for button in (self.toggle_button, self.remove_button):
            button.set_enabled(chosen)
        self.toggle_button.set_text(
            "表示をオンにする" if chosen and not self.items[index]["enabled"]
            else "表示をオフにする")
        _show_when(self.wrong, False)
        _show_when(self.hint, not chosen, fill="x")
        _show_when(self.editor, chosen, fill="x")

    def _selected(self):
        index = self.list.index
        if index == self.at:
            return
        if not self.apply():
            self.list.select(self.at)   # 直すまで、書きかけの行に留まる
            return
        self.list.select(index)
        self._open(index)

    def add(self):
        if not self.apply():
            return
        kind = self.kind.get()
        if kind == _settings.WIDGET_TYPE_PLUGIN and not self.plugin.get().strip():
            self.plugin_field.set_error("プラグインの名前を入れてください。")
            self.plugin_field.invoke()
            return
        self.plugin_field.set_error("")
        self.items = _settings.add_widget(self.items, kind, self.plugin.get())
        self._list(len(self.items) - 1)
        self.window.changed()

    def _replace(self, items, index):
        self.items = items
        self._list(index)
        self.window.changed()

    def toggle(self):
        if not self.apply():
            return
        entry = self.items[self.at]
        self._replace(_settings.set_widget_enabled(
            self.items, entry["id"], not entry["enabled"]), self.at)

    def remove(self):
        before, at = self.items, self.at
        name = self.name(before[at])
        self._replace(_settings.remove_widget(before, before[at]["id"]), None)
        self.window.offer_undo(f"{name}を外しました。",
                               lambda: self._replace(before, at))

    def apply(self) -> bool:
        """書き換えた内容を取り込む。誤りがあれば理由を出して False。"""
        if not self.pending:
            return True
        try:
            entry = json.loads(self.text.value)
            if not isinstance(entry, dict):
                raise ValueError("全体を { と } で囲んでください。")
            items = [*self.items[:self.at], entry, *self.items[self.at + 1:]]
            made = _settings.widgets_from_form(
                {"widgets_json": json.dumps(items, ensure_ascii=False)})
            if len(made) != len(items):
                raise ValueError("id と type を、ほかの物と重ならないように"
                                 "書いてください。")
        except json.JSONDecodeError as exc:
            self._refuse(f"{exc.lineno} 行目の近くを読めません。"
                         "かっこ、「\"」、「,」の抜けを確かめてください。")
            return False
        except ValueError as exc:
            self._refuse(str(exc))
            return False
        self._replace(made, self.at)
        return True

    def _refuse(self, message):
        self.wrong.show(message, "error")
        _show_when(self.wrong, True, fill="x",
                   pady=(self.window.theme.px(8), 0),
                   after=self.text)

    def commit(self):
        self.apply()

    def problems(self):
        return [] if self.apply() else [self.wrong]


class OtherPage(Page):
    key, title, icon = "other", "その他", "gear"
    helper = "起動のしかたと、細かい調整です。"

    def __init__(self, window):
        super().__init__(window)
        self.command = window.startup_command
        self.startup = None if self.command is None else (
            _settings.read_startup(self.command))
        self.wanted = window.var(bool(self.startup and self.startup.checked))
        self.good_frames = window.initial["animation_frames"]

    def draft(self):
        return self.wanted.get()

    def fill(self, body):
        window, px = self.window, self.window.theme.px
        v = window.v
        if self.command is not None:
            card = self.card("起動")
            self.switch = ui.Toggle(
                card, "Windows の起動時に始める", self.wanted,
                helper="サインインすると、保存してある表示を自動で始めます。",
                ui_id="startup")
            self.switch.pack(fill="x")
            self.note = Note(card)
            self.remove_button = ui.Button(
                card, "別の場所の登録を消す", self.remove_other, kind="danger",
                ui_id="startup.remove")
            self._show_startup(self.startup)

        card = self.card("切り替わりの動き",
                         "エリアが変わるときに、前の絵からゆっくり移ります。")
        ui.Toggle(card, "切り替わりアニメーション", v["animation_enabled"],
                  ui_id="animation_enabled").pack(fill="x", pady=(0, px(8)))
        self.frames = self.field(
            card, "animation_frames", "フレーム数", _settings.parse_frames,
            width=160, helper="多いほど滑らかに変わります。2 以上にします。")

        card = self.card("動画と見張り")
        self.checked = [
            self.field(card, "video_fps", "動画を 1 秒に描く枚数の上限",
                       _settings.parse_video_fps, unit="枚", width=160,
                       helper="空欄なら動画のままです。減らすと PC の負担が軽くなります。"),
            self.field(card, "watch_interval", "デスクトップの変化を見る間隔",
                       _settings.parse_interval, unit="秒", width=160,
                       helper="短いほど、アイコンを動かしたあとの追い付きが早くなります。")]

        card = self.card("画像の書き出し",
                         "コマンド（build、apply）で作る画像の設定です。"
                         "ふだんの表示には関わりません。")
        row = tk.Frame(card, bg=ui.SURFACE)
        row.pack(fill="x", pady=(0, px(ui.SPACE_M)))
        row.columnconfigure((0, 1), weight=1, uniform="half")
        for index, (key, text) in enumerate((("width", "幅"), ("height", "高さ"))):
            field = ui.TextField(
                row, text, v[key], unit="画素",
                helper="空欄なら画面に合わせます。",
                validate=_rule(_settings.parse_dimension), ui_id=key)
            field.grid(row=0, column=index, sticky="new",
                       padx=(0, px(8)) if index == 0 else (px(8), 0))
            self.checked.append(field)
        self.field(card, "output", "出力先のファイル", str)

    def refresh(self, values):
        # 使えない欄に誤りを残すと、直せないまま保存を断ることになる。
        if self.frames.valid:
            self.good_frames = self.frames.value
        elif not values["animation_enabled"]:
            self.window.v["animation_frames"].set(self.good_frames)
        self.frames.set_enabled(values["animation_enabled"])

    def problems(self):
        return [field for field in (self.frames, *self.checked)
                if not field.check()]

    # 起動時に始める

    def _show_startup(self, view):
        """レジストリの本当の状態を、切り替えと説明に出す。"""
        px = self.window.theme.px
        self.startup = view
        self.wanted.set(view.checked)
        if not hasattr(self, "switch"):
            return                      # まだ開いていないページ
        self.switch.set_enabled(view.usable)
        self.note.show(view.note)
        _show_when(self.note, bool(view.note), fill="x", pady=(px(6), 0))
        _show_when(self.remove_button, view.foreign, anchor="w",
                   pady=(px(8), 0))

    def remove_other(self):
        try:
            self._show_startup(_settings.change_startup(self.command, False))
        except OSError as exc:
            self.window.showerror("", f"登録を消せませんでした。\n{exc}")

    def save_startup(self) -> str:
        """切り替えの通りに登録を変える。知らせることがあれば文を返す。"""
        if self.command is None:
            return ""
        wanted = self.wanted.get()
        if wanted == self.startup.checked:
            self._show_startup(_settings.read_startup(self.command))
            return ""
        try:
            self._show_startup(_settings.change_startup(self.command, wanted))
        except (OSError, ValueError) as exc:
            self._show_startup(_settings.read_startup(self.command))
            return ("「Windows の起動時に始める」を変更できませんでした。"
                    f"ほかの設定は保存しました。\n{exc}")
        # 登録しても、Windows の側で止められていると始まらない。
        return self.startup.note if wanted else ""


#: ページの並び。先頭が、最初に開くページになる。
PAGES = (LookPage, MonitorPage, AreaPage, GroupPage, PhotoPage, WidgetPage,
         OtherPage)
