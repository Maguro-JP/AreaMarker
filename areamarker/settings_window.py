"""設定画面のウィンドウ。左にページの一覧、中央に設定、右に動く見本を置く。

役目の分け方:

- settings … 値の変換、確かめ、読み書き。画面を持たない
- settings_pages … ページごとの部品の並び
- settings_window（ここ）… ウィンドウの枠、見本、保存、閉じるときの確認

画面の値はすべて tk の変数に持ち、どれかが変わると refresh() が 1 度だけ動いて、
見本と「まだ保存していない」の印をそろえる。見本は preview.Preview が描いた
Pillow の画像を、このスレッドで tk の絵に直して見せる。

ウィンドウは、メインのモニターの拡大率で作る（dpi.main_screen_pixels）。効くのは、
このウィンドウを動かすスレッドだけで、保存の反映（on_saved）は別のスレッドで動かす。
"""
from __future__ import annotations

import gc
import json
import logging
import threading
import time
import tkinter as tk

from . import __version__
from . import dpi as _dpi
from . import settings as _settings
from . import ui_kit as ui
from .config import MonitorContent, load_config, monitor_content, video_fps
from .monitors import list_monitors
from .preview import SAMPLE_GROUPS, Preview
from .settings_pages import PAGES, Note

_log = logging.getLogger(__name__)

#: ウィンドウの大きさとページを覚えておくファイル。設定ファイルの隣に置く。
STATE_FILENAME = "areamarker-window.json"

# 大きさは、どれも 100% 表示での画素。
_SIDEBAR = 188
_DEFAULT_SIZE = (1280, 690)
_MIN_SIZE = (940, 430)
#: 題名の帯とタスクバーに空けておく高さ。
_SCREEN_EDGE = 84
_CONTROLS = (430, 640)         # 設定の並びの幅の (最小, 最大)
_SAMPLE_WIDTHS = (256, 960)    # 見本の幅の (最小, 最大)
_SAMPLE_PAD = 24
_MARKS = 20                    # Picture が四隅の印に使う幅（両側の合計）

_FRAME = 1 / 24                # 見本の 1 コマの長さ（秒）
_IDLE_FRAME = 1 / 8            # ほかのウィンドウを使っている間の、1 コマの長さ
_SETTLED = 120                 # 大きさが変わり終わったとみなす時間（ミリ秒）

_LOOK_NAMES = {"still": "動かないエリア", "bubble": "泡", "jelly": "ゼリー",
               None: "何も出さない"}
_BACK_NAMES = {"wallpaper": "今の壁紙", "image": "選んだ画像",
               "video": "選んだ動画", "photo": "選んだ写真"}
_TITLE = "AreaMarker 設定"


class SettingsWindow:
    """設定画面 1 枚。run() から作り、閉じると root も無くなる。"""

    def __init__(self, root, config_path=None, on_saved=None,
                 startup_command=None):
        self.root = root
        self.config_path, self.on_saved = config_path, on_saved
        loaded = _settings.load_settings(config_path)
        self.initial = _settings.form_values(loaded)
        fps = video_fps(load_config(config_path))
        self.video_fps = "" if fps is None else f"{fps:g}"
        self.monitors = list_monitors()
        self.output = loaded["output"]
        self.startup_command = startup_command
        self._state = _read_state(config_path)

        self.theme = ui.Theme.install(root, _fitting_scale(root))
        self._ready = False           # 組み立ての途中は、変化に答えない
        self._refreshing = None       # 予約した refresh
        self._ticking = None          # 予約した見本の次のコマ
        self._sizing = None           # 予約した見本の作り直し
        self._busy = False
        self._close_when_done = False
        self._remind = False          # 「まだ保存していない」を出しているか
        self._offered = None          # 「元に戻す」を出したときの snapshot()
        self._refused = False         # 誤りがあって保存できず、印を付けている
        self._saved_message = ""      # 保存できたときの知らせ。次の変更で消す
        self._problems = []           # 起動の登録など、保存のあとに添える知らせ
        self.preview: Preview | None = None
        self._shown = None
        self._clock = time.perf_counter()
        self.aim = "common"           # 見本に映す物。_sample_content を参照
        self.arrangement = "icons"
        self.moving = tk.BooleanVar(root, True)
        self._watched = []
        self._make_variables()

        root.title(_TITLE)
        root.withdraw()               # 組み立てが終わるまで見せない
        self._build()
        self.saved = self.snapshot()
        self._ready = True
        first = self._state.get("page")
        self.page.set(first if first in self.pages else PAGES[0].key)
        self.sample_cfg = _settings.sample_config(self.gather())
        self._layout()
        self.show_page()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-s>", lambda _e: self.save())
        root.bind("<Configure>", self._resized, add="+")
        root.bind("<Map>", self._mapped, add="+")
        root.bind("<Destroy>", self._destroyed, add="+")
        root.deiconify()
        # ふつうの大きさで出し終えてから広げると、最大化を解いたときにそこへ戻る。
        if self._state.get("zoomed") and root.tk.call(
                "tk", "windowingsystem") == "win32":
            root.after(20, root.state, "zoomed")

    # ---------------------------------------------------------------- 値

    def var(self, value, changed=None):
        """画面の値 1 つ。変わると見本と印に届く。"""
        kind = (tk.BooleanVar if isinstance(value, bool)
                else tk.IntVar if isinstance(value, int) else tk.StringVar)
        made = kind(self.root, value)
        return self.watch(made, lambda: self.changed(changed))

    def watch(self, variable, command):
        """variable が変わるたびに command を呼ぶ。閉じるときに外す。

        外さないと、Tcl が command を持ち続け、閉じた設定画面が丸ごと残る。
        """
        variable.trace_add("write", lambda *_: command())
        self._watched.append(variable)
        return variable

    def _make_variables(self):
        values = self.initial
        self.v = {key: self.var(values[key]) for key in (
            "width", "height", "output", "area_opacity", "fill_enabled",
            "border_enabled", "border_color", "border_width", "border_opacity",
            "background", "name_enabled", "watch_interval",
            "animation_enabled", "animated_effect", "bubble_shape",
            "corner_shape", "jelly_firmness", "click_effect",
            "animation_frames")}
        self.v["items_enabled"] = self.var(values["items_enabled"], "list")
        self.v["video_fps"] = self.var(self.video_fps)
        shown = {area.name for area in _settings.DEFAULT_AREAS
                 if area.kind in ("app", "document", "image")}
        self.colors, self.area_on = {}, {}
        for area in _settings.DEFAULT_AREAS:
            view = "icons" if area.name in shown else "more"
            self.colors[area.name] = self.var(values["colors"][area.name], view)
            self.area_on[area.name] = self.var(
                values["area_enabled"][area.name], view)
        self.page = tk.StringVar(self.root)

    def gather(self) -> dict:
        """画面の今の値。settings.settings_from_form に渡せる形。"""
        values = {key: var.get() for key, var in self.v.items()}
        if values["video_fps"].strip() == self.video_fps:
            del values["video_fps"]
        values["colors"] = {**self.initial["colors"], **{
            name: var.get() for name, var in self.colors.items()}}
        values["area_enabled"] = {**self.initial["area_enabled"], **{
            name: var.get() for name, var in self.area_on.items()}}
        values["monitors"] = self.initial["monitors"]
        for page in self.pages.values():
            values.update(page.values())
        return values

    def snapshot(self) -> str:
        """保存した内容と比べるための控え。"""
        return json.dumps(
            [self.gather(), *(page.draft() for page in self.pages.values())],
            ensure_ascii=False, sort_keys=True)

    @property
    def dirty(self) -> bool:
        """まだ保存していない変更があるか。"""
        return self.snapshot() != self.saved

    def changed(self, arrangement=None) -> None:
        """値が変わった。続けて何度呼ばれても、refresh は 1 度にまとめる。"""
        if not self._ready:
            return
        if arrangement:
            self.arrangement = arrangement
        elif self.arrangement == "list":
            self.arrangement = "icons"
        if self._refreshing is None:
            self._refreshing = self.root.after_idle(self.refresh)

    def refresh(self) -> None:
        """画面の値に、見本と説明と印をそろえる。"""
        if self._refreshing is not None:
            self.root.after_cancel(self._refreshing)
            self._refreshing = None
        values = self.gather()
        self.sample_cfg = _settings.sample_config(values)
        for page in self.pages.values():
            if page.built:
                page.refresh(values)
        self._show_sample()
        self._clear_marks(values)
        now = self.snapshot()
        if self._offered is not None and self._offered != now:
            # ほかの物も変えたあとに押すと、それまで一緒に戻ってしまう。
            self._offered = None
            self.status.clear()
        dirty = now != self.saved
        if dirty and self.status.message in ("", self._saved_message):
            self.status.show("まだ保存していない変更があります。", timeout=None)
            self._remind = True
        elif not dirty and self._remind:
            self.status.clear()
            self._remind = False

    # ---------------------------------------------------------------- 組み立て

    def _build(self):
        root, px = self.root, self.theme.px
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self.pages = {page.key: page(self) for page in PAGES}
        self.sidebar = ui.Sidebar(
            root, [ui.Choice(page.key, page.title, icon=page.icon)
                   for page in PAGES],
            self.page, title="AreaMarker", helper=f"設定　{__version__}",
            width=_SIDEBAR, command=self.show_page, ui_id="nav")
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="ns")
        self.main = tk.Frame(root, bg=ui.BG)
        self.main.grid(row=0, column=1, sticky="nsew")
        self._build_sample()
        self.notice = Notice(root)
        self.notice.place_with(row=1, column=1, columnspan=2, sticky="ew")

        foot = tk.Frame(root, bg=ui.SIDEBAR)
        foot.grid(row=2, column=1, columnspan=2, sticky="ew")
        tk.Frame(foot, bg=ui.LINE, height=px(1)).pack(fill="x")
        self.status = ui.StatusBar(foot, ui_id="status")
        self.close_button = ui.Button(foot, "閉じる", self.close, ui_id="close")
        self.save_button = ui.Button(
            foot, "保存する", self.save, kind="primary", icon="check",
            ui_id="save")
        # 先に置いた物から場所を取るので、幅が足りなくてもボタンは残る。
        self.save_button.pack(side="right", padx=(px(8), px(20)), pady=px(10))
        self.close_button.pack(side="right", pady=px(10))
        self.status.pack(side="left", fill="x", expand=True, padx=px(20))

        width, height = _screen(root, self.theme.scale)
        size = self._state.get("size") or _DEFAULT_SIZE
        least = min(_MIN_SIZE[0], width), min(_MIN_SIZE[1], height)
        wide, tall = (max(low, min(want, room)) for low, want, room in zip(
            least, size, (width, height)))
        root.minsize(*map(px, least))
        left = max(0, (root.winfo_screenwidth() - px(wide)) // 2)
        top = max(0, (root.winfo_screenheight() - px(tall + _SCREEN_EDGE)) // 2)
        root.geometry(f"{px(wide)}x{px(tall)}+{left}+{top}")
        self._now = wide, tall         # 今の大きさ。100% 表示での画素
        self._normal = wide, tall      # 最大化していないときの大きさ

    def _build_sample(self):
        px = self.theme.px
        self.side = tk.Frame(self.root, bg=ui.BG)
        self.side.grid(row=0, column=2, sticky="ns")
        self.side.pack_propagate(False)     # 幅は _layout が決める
        tk.Frame(self.side, bg=ui.LINE, width=px(1)).pack(side="left", fill="y")
        inner = tk.Frame(self.side, bg=ui.BG)
        inner.pack(fill="both", expand=True, padx=px(_SAMPLE_PAD),
                   pady=(px(20), 0))
        head = tk.Frame(inner, bg=ui.BG)
        head.pack(fill="x")
        ui.Text(head, "見本", "section", wrap=False).pack(side="left")
        self.where = ui.Text(head, "", "helper", wrap=False)
        self.where.pack(side="left", padx=(px(12), 0))
        self.pause = ui.Button(head, "動きを止める", self.toggle_motion,
                               kind="text", icon="pause", ui_id="pause")
        head.configure(height=px(ui.CONTROL_HEIGHT))
        head.pack_propagate(False)      # ボタンの有無で見本をずらさない
        self.stage = tk.Frame(inner, bg=ui.BG)
        self.stage.pack(anchor="w", pady=(px(8), 0))
        self.picture = None
        self.caption = Note(inner)
        self.caption.pack(fill="x", pady=(px(10), 0))
        self.readout = Readout(inner)
        self._side_inner = inner

    # ---------------------------------------------------------------- 大きさ

    def _resized(self, event):
        # 縁を引いている間は何度も届くので、止まってから 1 度だけ並べ直す。
        if event.widget is self.root:
            if self._sizing is not None:
                self.root.after_cancel(self._sizing)
            self._sizing = self.root.after(_SETTLED, self._layout)

    def _layout(self):
        """ウィンドウの大きさに、見本の大きさを合わせる。"""
        if self._sizing is not None:
            self.root.after_cancel(self._sizing)
            self._sizing = None
        scale = self.theme.scale
        if self.root.winfo_ismapped():
            self._now = (self.root.winfo_width() / scale,
                         self.root.winfo_height() / scale)
            if self.root.state() == "normal":
                self._normal = self._now
        width, height = self._now
        controls = min(_CONTROLS[1], max(_CONTROLS[0], width * 0.425))
        edges = _MARKS + _SAMPLE_PAD * 2 + 1
        room = width - _SIDEBAR - controls - edges
        room = min(room, (height - 64 - 130) * 16 / 9, _SAMPLE_WIDTHS[1])
        wide = int(max(_SAMPLE_WIDTHS[0], room)) // 16 * 16
        #: 設定の並びの幅。札の大きさを決めるのに使う。
        self.controls_width = width - _SIDEBAR - wide - edges
        self.side.configure(width=self.theme.px(wide + edges))
        size = wide, wide * 9 // 16
        if self.picture is None or size != self.sample_size:
            self.sample_size = size
            self._make_picture(size)
        self.readout.pack_forget()
        need = size[1] + _MARKS + 110 + self.readout.height / scale
        if height - 64 >= need:
            self.readout.pack(fill="x", pady=(self.theme.px(14), 0))
        if self.page.get():
            self.pages[self.page.get()].fit()

    def _make_picture(self, size):
        """見本の画面を size にする。背景を読む Preview は、作り直さない。"""
        if self.preview is None:
            widest = _SAMPLE_WIDTHS[1]
            self.preview = Preview(size, self.theme.scale,
                                   largest=(widest, widest * 9 // 16))
        else:
            self.preview.resize(size)
        if self.picture is not None:
            self.picture.destroy()
        self.picture = ui.Picture(self.stage, *size, ui_id="sample")
        self.picture.pack()
        self.picture.bind("<Button-3>", self._poke)
        self._shown = None
        self._show_sample()
        self._draw()

    # ---------------------------------------------------------------- ページ

    def show_page(self, key=None) -> None:
        """ページを切り替える。初めて開くページは、ここで組み立てる。"""
        if key is not None:
            self.page.set(key)
        page = self.pages[self.page.get()]
        page.open()
        page.fit()
        for other in self.pages.values():
            if other.built and other is not page:
                other.frame.pack_forget()
        page.frame.pack(fill="both", expand=True)
        if page.aim:
            self.aim = page.aim
        elif self.aim == "photo":
            self.aim = "common"
        self.arrangement = page.arrangement
        self.refresh()

    # ---------------------------------------------------------------- 見本

    def _sample_content(self):
        """(映す物の名前, MonitorContent, モニター) を決める。"""
        cfg = self.sample_cfg
        photos = cfg["photoframe"]
        if self.arrangement == "list":
            name = "種類別に並べたとき"
        else:
            name = "共通の設定"
        # モニターごとの内容を抜くと、どのモニターでも共通の設定になる。
        common = monitor_content({**cfg, "monitors": {}}, _NO_MONITOR)
        if self.aim == "photo" and (
                photos["source_folder"] or photos["images"]):
            return "写真", MonitorContent("still", "photo"), None
        chosen = self.pages["monitor"].chosen
        if self.aim == "monitor" and chosen is not None:
            content = monitor_content(cfg, chosen)
            if content.look is not None or self.page.get() == "monitor":
                return (name if self.arrangement == "list" else
                        f"モニター {chosen.number or '?'}"), content, chosen
        return name, common, None

    def _show_sample(self):
        if self.preview is None:
            return
        where, content, monitor = self._sample_content()
        self.preview.configure(self.sample_cfg, content, monitor,
                               self.arrangement)
        self.where.configure(text=where)
        cfg = self.sample_cfg

        def shown(on):
            return ("出ません" if content.look is None else
                    "表示する" if on else "表示しない")

        self.readout.show((
            ("見た目", _LOOK_NAMES[content.look]),
            ("背景", _BACK_NAMES[content.background]),
            ("エリアの名前", shown(cfg["name_enabled"])),
            ("中身の一覧", "並べたときだけ" if cfg["items_enabled"]
             and content.look is not None
             and self.arrangement != "list" else shown(cfg["items_enabled"]))))
        self._say()
        # 止める物が無いときは、止めるボタンも出さない。
        if content.look in ("bubble", "jelly"):
            self.pause.pack(side="right")
        else:
            self.pause.pack_forget()
        self.wake()

    def _say(self):
        """見本の下の文。映せない理由があれば、それを出す。"""
        problem = "" if self.preview is None else self.preview.problem
        if problem:
            self.caption.show(f"背景を見本に映せません。{problem}", "error")
        elif self.arrangement == "list":
            self.caption.show("アイコンの場所を読めないときと、書き出す画像の"
                              "並びです。ふだんの表示に、一覧は出ません。")
        elif self.arrangement == "group":
            shown = sum(group["enabled"] for group in self.sample_cfg["groups"])
            self.caption.show(
                "保存する前の見え方です。グループの中身は、"
                "見本用のアイコンに置き換えています。"
                + (f"出るのは、上から {SAMPLE_GROUPS} つのグループです。"
                   if shown > SAMPLE_GROUPS else ""))
        else:
            self.caption.show("保存する前の見え方です。アイコンは見本用の物です。")

    def toggle_motion(self) -> None:
        """見本の動きを止める・動かす。デスクトップの表示には関わらない。"""
        moving = not self.moving.get()
        self.moving.set(moving)
        self.pause.icon = "pause" if moving else "play"
        self.pause.set_text("動きを止める" if moving else "動かす")
        self.wake()

    def wake(self) -> None:
        """見本を描き始める。描いている途中なら何もしない。"""
        if self._ticking is None:
            self._clock = time.perf_counter()
            self._ticking = self.root.after(1, self._tick)

    @property
    def drawing(self) -> bool:
        """見本の次のコマを予約しているか。"""
        return self._ticking is not None

    def _tick(self):
        self._ticking = None
        if self.preview is None or self.root.state() in ("iconic", "withdrawn"):
            return                      # <Map> で描き直す
        start = time.perf_counter()
        self._draw()
        if self.preview.loading or (
                self.moving.get() and self.preview.moving):
            # 遅い PC でも、見本に使う時間は半分までにして操作を優先する。
            # ほかのウィンドウを使っている間は、枚数を減らして負担を抑える。
            spent = time.perf_counter() - start
            pace = _FRAME if self.focused else _IDLE_FRAME
            wait = max(pace - spent, spent, 0.001)
            self._ticking = self.root.after(int(wait * 1000), self._tick)

    @property
    def focused(self) -> bool:
        """このウィンドウを使っている途中か。"""
        return self.root.tk.call("focus") != ""

    def _poke(self, event):
        """見本の泡を割り、ゼリーを揺らす。止めてある間は何もしない。"""
        if self.moving.get() and self.preview.poke(
                *self.picture.place_of(event.x, event.y)):
            self.wake()

    def _draw(self):
        """見本を、前に描いてからの時間だけ進めて映す。"""
        now = time.perf_counter()
        image = self.preview.frame(
            now - self._clock if self.moving.get() else 0)
        self._clock = now
        if image is not self._shown:
            self._shown = image
            self.picture.show(image)
            self._say()

    def _mapped(self, event):
        if event.widget is self.root:
            self.wake()

    # ---------------------------------------------------------------- 保存

    def save(self) -> bool:
        """保存して、デスクトップに反映する。保存できたら True。"""
        if self._busy or self.asking:
            return False
        self.notice.hide()
        self._problems, self._saved = [], False
        for page in self.pages.values():
            page.commit()
        if not self._check():
            return False
        self._busy = True
        self.save_button.set_enabled(False)
        try:
            _settings.save_and_report(
                self.gather(), self.config_path,
                self.on_saved and self._reflect, self, self.root,
                after_save=self._after_save)
        finally:
            self._busy = False
            self.save_button.set_enabled(True)
        # 知らせることが残っていれば、読めるように開いたままにする。
        closing, self._close_when_done = self._close_when_done, False
        if closing and self._saved and not self._problems:
            self.close()            # 反映の間に変えた物があれば、ここで尋ねる
        return self._saved

    def _clear_marks(self, values):
        """誤りが全て直ったら、ページの印と知らせを消す。"""
        if not self._refused or self.pages["widget"].pending:
            return
        try:
            _settings.settings_from_form(values)
        except ValueError:
            return
        for key in self.pages:
            self.sidebar.set_mark(key, False)
        self._refused = False
        self.status.clear()

    def _check(self) -> bool:
        """全ての欄を確かめ、誤りがあれば 1 つめの欄まで移る。"""
        try:
            _settings.settings_from_form(self.gather())
            wrong = {key: page.problems() if page.built else []
                     for key, page in self.pages.items()}
        except ValueError as exc:
            for page in self.pages.values():
                page.open()
            wrong = {key: page.problems() for key, page in self.pages.items()}
            if not any(wrong.values()):
                self.showerror(_TITLE, str(exc))
                return False
        for key in self.pages:
            self.sidebar.set_mark(key, bool(wrong[key]))
        first = next((key for key in wrong if wrong[key]), None)
        self._refused = first is not None
        if first is None:
            return True
        self.show_page(first)
        field = wrong[first][0]
        self.pages[first].frame.see(field)
        if isinstance(field, ui.TextField):
            field.invoke()
        count = sum(map(len, wrong.values()))
        self._tell(f"まだ保存していません。直す所が {count} つあります。", "error")
        return False

    def _after_save(self):
        self.video_fps = self.v["video_fps"].get().strip()
        startup = self.pages["other"].save_startup()
        if startup:
            self._problems.append(startup)
        self.saved = self.snapshot()
        self._saved = True

    def _reflect(self) -> str:
        """on_saved を別のスレッドで動かし、終わるまで画面を動かし続ける。"""
        self._tell("設定を保存しました。デスクトップに反映しています。", timeout=None)
        done = {}

        def work():
            try:
                done["message"] = self.on_saved()
            except Exception as exc:    # 画面のスレッドで受け取り直す
                done["error"] = exc

        worker = threading.Thread(target=work, name="設定の反映", daemon=True)
        worker.start()
        while worker.is_alive():
            self.root.update()
            worker.join(0.01)
        if "error" in done:
            raise done["error"]
        return done["message"]

    # save_and_report に渡す、知らせの出し先（tkinter.messagebox と同じ形）。

    def showerror(self, _title, message, parent=None) -> None:
        head, _, rest = message.partition("\n")
        self._tell(head, "error")
        self._detail(rest, "error")

    def showinfo(self, _title, message, parent=None) -> None:
        head, _, rest = message.partition("\n")
        self._saved_message = head or "設定を保存しました。"
        self._tell(self._saved_message, "ok")
        self._detail("\n\n".join(filter(None, (rest.strip(), *self._problems))),
                     "error" if self._problems else "info")

    def askretrycancel(self, _title, message, parent=None) -> bool:
        """反映できなかった理由と「再試行」を出す。その場では待たない。"""
        head, _, rest = message.partition("\n")
        self._tell(head, "error", action=("再試行", self.save))
        self._detail("\n\n".join((rest.strip(), *self._problems)), "error")
        self._close_when_done = False
        return False

    def _tell(self, message, kind="info", **options):
        self._remind, self._offered = False, None
        self.status.show(message, kind, **options)

    def _detail(self, message, kind):
        if message.strip():
            self.notice.show(message.strip(), kind)

    def offer_undo(self, message: str, undo) -> None:
        """済んだことを知らせ、「元に戻す」を添える。

        undo はページの値をまとめて戻すので、ほかの物が変わるまでの間だけ出す。
        """
        self._tell(message, "ok", timeout=12000, action=("元に戻す", undo))
        self._offered = self.snapshot()

    # ---------------------------------------------------------------- 閉じる

    asking = None

    def close(self) -> None:
        """閉じる。保存していない変更があれば、1 度だけ尋ねる。"""
        if self.asking:
            return
        if self._busy:
            self._close_when_done = True
            self._tell("反映が終わったら閉じます。", timeout=None)
        elif self.dirty:
            text = "このまま閉じると、変えた内容は無くなります。"
            if self.on_saved is None:
                text += ("保存した内容は、タスクトレイのメニューの"
                         "「今すぐ作り直す」で反映できます。")
            self._back_to = ui.focused_part(self.root)
            self.asking = Question(
                self.root, "変更をまだ保存していません", text, (
                    ("保存して閉じる", "primary", self._save_and_close),
                    ("保存せずに閉じる", "danger", self._finish),
                    ("戻る", "text", self._stay)))
        else:
            self._finish()

    def _stay(self):
        self.asking.destroy()
        self.asking = None
        if self._back_to is not None and self._back_to.winfo_exists():
            self._back_to.focus_set()

    def _save_and_close(self):
        self._stay()
        self._close_when_done = True
        self.save()
        self._close_when_done = False

    def _finish(self):
        self._remember()
        self.root.destroy()

    def _remember(self):
        """ウィンドウの大きさとページを、次に開くときのために残す。"""
        path = _state_path(self.config_path)
        if not _settings._config_path(self.config_path).is_file():
            return                  # 1 度も保存していない所には、何も置かない
        if self._sizing is not None:
            self._layout()
        zoomed = self.root.state() == "zoomed"
        size = [round(value) for value in self._normal]
        try:
            _settings._atomic_write_text(path, json.dumps(
                {"size": size, "zoomed": zoomed, "page": self.page.get()}))
        except OSError as exc:
            _log.info("ウィンドウの大きさを残せません: %s", exc)

    def _destroyed(self, event):
        if event.widget is not self.root or self.preview is None:
            return
        for waiting in (self._refreshing, self._ticking, self._sizing):
            if waiting is not None:
                self.root.after_cancel(waiting)
        self.preview.close()
        self.preview = None
        for variable in self._watched:
            for modes, name in variable.trace_info():
                variable.trace_remove(modes, name)


class Notice(tk.Frame):
    """長い知らせを出す帯。無いときは場所を取らない。"""

    def __init__(self, parent):
        px = ui.Theme.of(parent).px
        super().__init__(parent, bg=ui.SURFACE)
        self._edge = tk.Frame(self, bg=ui.ACCENT, width=px(3))
        self._edge.pack(side="left", fill="y")
        self._close = ui.Button(self, "閉じる", self.hide, kind="text",
                                ui_id="notice.close")
        self._close.pack(side="right", anchor="n", padx=px(20), pady=px(8))
        self.text = ui.Text(self, "", "helper", ui.TEXT)
        self.text.pack(side="left", fill="x", expand=True, padx=px(20),
                       pady=px(14))

    def place_with(self, **where):
        self.grid(**where)
        self.grid_remove()

    @property
    def message(self) -> str:
        return self.text.cget("text") if self.winfo_manager() else ""

    def show(self, message: str, kind: str = "info") -> None:
        self._edge.configure(
            bg=ui.DANGER if kind == "error" else ui.ACCENT)
        self.text.configure(text=message)
        self.grid()

    def hide(self) -> None:
        self.grid_remove()


class Question(tk.Frame):
    """答えが要るときだけ、ウィンドウの中いっぱいに出す問い。"""

    def __init__(self, root, title, text, answers):
        px = ui.Theme.of(root).px
        super().__init__(root, bg=ui.BG)
        self.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.lift(self)
        holder = tk.Frame(self, bg=ui.BG, width=px(560), height=px(190 if len(text) < 40 else 210))
        holder.place(relx=0.5, rely=0.45, anchor="center")
        holder.pack_propagate(False)
        card = ui.Card(holder, title, text)
        card.pack(fill="both", expand=True)
        row = tk.Frame(card.body, bg=ui.SURFACE)
        row.pack(side="bottom", fill="x")
        self.buttons = []
        for name, kind, command in answers:
            button = ui.Button(row, name, command, kind=kind,
                               ui_id=f"question.{name}")
            button.pack(side="left", padx=(0, px(10)))
            self.buttons.append(button)
        for index, button in enumerate(self.buttons):
            # 後ろに隠れている部品へは移らせない。
            for key, step in (("<Tab>", 1), ("<Shift-Tab>", -1)):
                button.bind(key, lambda _e, at=index + step: self._move(at))
            button.bind("<Escape>", lambda _e: self.buttons[-1].invoke())
        self.buttons[0].focus_set()

    def _move(self, index):
        self.buttons[index % len(self.buttons)].focus_set()
        return "break"


class Readout(tk.Frame):
    """見本に映している物を、名前と値の並びで見せる。"""

    ROWS = 4

    def __init__(self, parent):
        self.theme = ui.Theme.of(parent)
        px = self.theme.px
        super().__init__(parent, bg=ui.BG)
        self.columnconfigure(1, weight=1)
        self.cells = []
        for row in range(self.ROWS):
            tk.Frame(self, bg=ui.LINE, height=px(1)).grid(
                row=row * 2, column=0, columnspan=2, sticky="ew")
            name = ui.Text(self, "", "small", wrap=False)
            value = ui.Text(self, "", "body", wrap=False)
            name.grid(row=row * 2 + 1, column=0, sticky="w", pady=px(7),
                      padx=(0, px(24)))
            value.grid(row=row * 2 + 1, column=1, sticky="e")
            self.cells.append((name, value))
        self.update_idletasks()
        self.height = self.winfo_reqheight()

    def show(self, rows) -> None:
        for (name, value), (label, text) in zip(self.cells, rows):
            name.configure(text=label)
            value.configure(text=text)


class _NoMonitor:
    id, device = "", ""


_NO_MONITOR = _NoMonitor()


# ---------------------------------------------------------------- 大きさの控え

def _state_path(config_path):
    return _settings._config_path(config_path).with_name(STATE_FILENAME)


def _read_state(config_path) -> dict:
    """前に閉じたときの大きさとページ。読めない項目は無かったことにする。"""
    try:
        raw = json.loads(_state_path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    size = raw.get("size")
    good = (isinstance(size, list) and len(size) == 2
            and all(type(value) is int and 0 < value < 20000 for value in size))
    page = raw.get("page")
    return {"size": size if good else None, "zoomed": raw.get("zoomed") is True,
            "page": page if isinstance(page, str) else None}


def _screen(root, scale) -> tuple:
    """ウィンドウの中身に使える (幅, 高さ)。100% 表示での画素。"""
    return (int(root.winfo_screenwidth() / scale),
            int(root.winfo_screenheight() / scale) - _SCREEN_EDGE)


def _fitting_scale(root) -> float:
    """このウィンドウの拡大率。画面に入り切らないときは下げる。"""
    return max(ui.MIN_SCALE, min(
        ui.detect_scale(root), root.winfo_screenwidth() / _MIN_SIZE[0],
        root.winfo_screenheight() / (_MIN_SIZE[1] + _SCREEN_EDGE)))


# ---------------------------------------------------------------- 入り口

def run(config_path=None, on_saved=None, startup_command=None) -> None:
    """設定画面を開き、閉じられるまで待つ。引数は settings.open_settings と同じ。"""
    try:
        _run(config_path, on_saved, startup_command)
    finally:
        # 残った tk の物を、作ったこのスレッドで片付ける。別のスレッドが
        # 後から片付けると、Tcl がアプリごと止めることがある。
        gc.collect()


def _run(config_path, on_saved, startup_command):
    with _dpi.main_screen_pixels():
        root = tk.Tk()
        try:
            SettingsWindow(root, config_path, on_saved, startup_command)
        except BaseException:
            root.destroy()
            raise
        root.mainloop()
