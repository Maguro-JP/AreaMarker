"""コマンドラインの入り口。

- ``python -m areamarker`` (引数なし) と ``tray``: タスクトレイに常駐し、
  保存してある設定の表示を始める。exe をそのまま起動した場合も同じ
- ``watch``: 常駐せずに同じ表示を始め、Ctrl+C まで続ける
- ``live``: watch と同じ。動画の背景も写真も選ばれていなければ始めない
- ``effect``: 設定に関わらず、泡かゼリーを表示する
- ``settings``: 設定画面を開く
- ``build``: 走査 → 振り分け → 描画 → PNG 保存
- ``apply``: build した画像を、Windows の壁紙に設定する

表示は、どの設定でも livewall がアイコンの後ろに置く窓で行い、Windows の
壁紙の設定は変えない。設定を変えるのは、それが目的の apply だけ。

走査 (scan)・振り分け (areas)・描画 (render)・表示 (livewall)・監視
(watch)・位置 (positions)・設定画面 (settings)・トレイ (tray) は別モジュール
が担う。ここでは共通仕様の関数名で呼び出すだけにする。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .apply import screen_size, set_wallpaper
from .config import (
    CONFIG_FILENAME,
    active_mode,
    animated_effect,
    area_enabled,
    area_opacity,
    area_overrides,
    background_path,
    background_video,
    border_color,
    border_enabled,
    border_opacity,
    border_width,
    color_overrides,
    fill_enabled,
    items_enabled,
    load_config,
    monitor_content,
    monitors_config,
    name_enabled,
    output_path,
    photoframe_config,
    resolution,
    watch_interval,
    widgets_config,
)
from .grouping import (
    group_index, item_key, normalize_grouping, normalize_groups,
)

_log = logging.getLogger(__name__)

LOG_FILENAME = "areamarker.log"


def _item_field(item, field):
    """物 (Item オブジェクトでも辞書でも) から項目を取り出す。"""
    if isinstance(item, dict):
        return item.get(field)
    return getattr(item, field, None)


# 並んでいたアイコンが全て消えたとき、本当に無くなったとみなすまでの秒数。
_EMPTY_WAIT = 10.0


class _IconReader:
    """アイコンの位置を読む。読めていた位置が一時的に消えたことも見分ける。"""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._seen = False          # 1 度でも読めたか
        self._had_icons = False     # アイコンが 1 つでもあったか
        self._empty_since = None    # 続けて空になり始めた時刻

    def latest(self):
        """今の位置を返す。読めなければ None。"""
        try:
            from .positions import read_icon_positions

            positions = read_icon_positions()
        except Exception:
            return None
        if positions is not None:
            self._seen = True
        if positions:
            self._had_icons = True
        if positions or positions is None:
            self._empty_since = None
        elif self._empty_since is None:
            self._empty_since = self._clock()
        return positions

    def for_update(self):
        """エリアを作り直すための位置を返す。

        前に読めていたのに今だけ読めないときは RetryLater を出す。
        位置に合わせた今のエリアを、種類別の並びで置き換えないため。
        再起動した Explorer はアイコンを並べ終えるまで空の一覧を返すので、
        アイコンがあったのに空になったときも、_EMPTY_WAIT 秒続くまで待つ。
        """
        from .watch import RetryLater

        positions = self.latest()
        if positions is None and self._seen:
            raise RetryLater("アイコンの位置を一時的に読めません")
        if (self._had_icons and self._empty_since is not None
                and self._clock() - self._empty_since < _EMPTY_WAIT):
            raise RetryLater("アイコンがまだ並んでいません")
        return positions


def _positioned_groups(items, overrides, cfg=None, image_size=None, icons=None):
    """アイコンの実際の位置が読めれば、位置に合わせたエリア一覧を返す。

    positions.read_icon_positions が位置を返した場合だけ、走査した物と
    名前で突き合わせて種類を決め、areas_from_positions で近さごとに
    まとめる。色の上書きはエリア名に対してここでも反映する。
    cfg があれば、エリアごとの上書き (areas の color) を colors より
    優先し、各グループに enabled (エリアのオンオフ) を付ける。
    位置かモニターの並びが分からない環境 (Windows 以外・読み取り失敗・
    例外) では None を返し、呼び出し側は種類別のエリアに落とす。ずれた
    場所に描くより、位置に頼らないエリアの方がよいため。
    アイコンが 1 つも無いと分かったときは、囲む物が無いので空の一覧を返す。
    矩形は画面の座標。image_size を渡すと、その大きさの画像の中の座標に
    直す（positions.place_on_still を参照）。
    icons を渡すと、位置を一時的に読めないときに RetryLater を出す
    （_IconReader.for_update を参照）。
    """
    from .monitors import list_monitors
    from .positions import areas_from_positions, place_on_still

    positions = _IconReader().latest() if icons is None else icons.for_update()
    monitors = list_monitors() if positions is not None else ()
    if not monitors:
        return None
    kind_by_name: dict[str, str] = {}
    for item in items:
        name = _item_field(item, "name")
        kind = _item_field(item, "kind") or "other"
        if not name:
            continue
        kind_by_name.setdefault(name, kind)
        path = _item_field(item, "path")
        if path:
            kind_by_name.setdefault(Path(str(path)).name, kind)
            kind_by_name.setdefault(Path(str(path)).stem, kind)
    groups = areas_from_positions(
        [{**place, "kind": kind_by_name.get(place["name"], "other")}
         for place in positions if place["name"]], monitors,
        rule=(cfg or {}).get("grouping"),
        registered=(cfg or {}).get("groups"))
    if image_size is not None:
        groups = place_on_still(groups, monitors, image_size)
        if positions and not groups:
            # 画像に載るアイコンが無い（全部が別のモニターにある）。
            return None
    for group in groups:
        if group.get("registered"):
            continue                    # 色とオンオフは、グループの側で決まる
        if group.get("name") in overrides:
            group["color"] = overrides[group["name"]]
        if cfg is not None:
            entry = area_overrides(cfg).get(group.get("name"), {})
            if entry.get("color"):
                group["color"] = entry["color"]
            group["enabled"] = area_enabled(cfg, group.get("name"))
    return groups


def _registered_groups(items, cfg) -> tuple:
    """登録したグループの一覧と、どのグループにも入っていない物を返す。"""
    registered = normalize_groups(cfg.get("groups"))
    listed = group_index(registered)
    groups = [{**group, "items": []} for group in registered]
    rest = []
    for item in items:
        path = Path(str(_item_field(item, "path") or ""))
        names = (_item_field(item, "name"), path.name, path.stem)
        index = next((listed[item_key(name)] for name in names
                      if name and item_key(name) in listed), None)
        if index is None:
            rest.append(item)
        else:
            groups[index]["items"].append(item)
    return groups, rest


def _current_groups(cfg: dict, image_size=None, icons=None) -> list:
    """現在のデスクトップ状態からエリア一覧を作る (描画はしない)。

    アイコンの実際の位置が読める環境では位置に合わせたエリアを、
    読めなければ種類別のエリアを使う。どちらの場合も、エリア定義の
    色に設定ファイルの色の上書き (colors、次いで areas の color) を
    反映し、各グループに enabled (エリアのオンオフ) を付ける。
    image_size と icons は _positioned_groups を参照。
    """
    from .areas import DEFAULT_AREAS, group_items
    from .scan import scan_desktop

    items = scan_desktop()
    overrides = color_overrides(cfg)
    groups = _positioned_groups(items, overrides, cfg, image_size, icons)
    if groups is not None:
        return groups
    groups, items = _registered_groups(items, cfg)
    if normalize_grouping(cfg.get("grouping"))["unit"] == "groups":
        return groups
    grouped = group_items(items)
    area_cfg = area_overrides(cfg)
    known = set()
    for area in DEFAULT_AREAS:
        known.add(area.name)
        entry = area_cfg.get(area.name, {})
        groups.append(
            {
                "name": area.name,
                "color": entry.get(
                    "color", overrides.get(area.name, area.color)
                ),
                "items": grouped.get(area.name, []),
                "enabled": area_enabled(cfg, area.name),
            }
        )
    for name, members in grouped.items():
        if name not in known:
            entry = area_cfg.get(name, {})
            groups.append(
                {
                    "name": name,
                    "color": entry.get("color", overrides.get(name)),
                    "items": members,
                    "enabled": area_enabled(cfg, name),
                }
            )
    return groups


def _style_config(cfg: dict) -> dict:
    """壁紙の画像の描画 (render_wallpaper) へ渡す見た目の設定。

    透明度・塗りと枠のオンオフ・枠の色と太さなど、設定ファイルの
    見た目のキーを描画側の config の形にそろえる。背景が画像なら
    background_image にそのパスを入れる (動画の場合は入れない。
    build_wallpaper が最初のフレームを別途使う)。
    """
    style = {
        "area_opacity": area_opacity(cfg),
        "fill_enabled": fill_enabled(cfg),
        "border_enabled": border_enabled(cfg),
        "border_color": border_color(cfg),
        "border_width": border_width(cfg),
        "border_opacity": border_opacity(cfg),
        "name_enabled": name_enabled(cfg),
        "items_enabled": items_enabled(cfg),
    }
    background = background_path(cfg)
    if background is not None and background_video(cfg) is None:
        style["background_image"] = background
    return style


def _first_video_frame(video_path, out: Path) -> Path | None:
    """動画の最初のフレームを PNG に取り出して返す (失敗したら None)。

    静止画の壁紙で動画の背景が指定された場合に、その動画らしい
    背景として使う。取り出した画像は出力先と同じフォルダの
    <名前>-videoframe.png に置く。ffmpeg が無い・失敗した場合は
    None を返し、呼び出し側は単色背景に落とす。
    """
    from .video import NO_WINDOW, probe

    result = probe()
    if not result.ok:
        return None
    frame_path = out.parent / (out.stem + "-videoframe.png")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                result.path, "-y", "-v", "error",
                "-i", str(video_path),
                "-frames:v", "1",
                str(frame_path),
            ],
            capture_output=True,
            timeout=120,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not frame_path.is_file():
        return None
    return frame_path


def _make_widget_layer(cfg: dict, config_path=None):
    """cfg の widgets 節を描く widget_layer 関数を作る。

    render_wallpaper の config に "widget_layer" として渡す関数で、
    呼ばれたらプラグインを読み込んで壁紙画像へウィジェットを描く。
    プラグインの置き場所（設定ファイルと同じ場所の widgets/
    フォルダ）の決定は widgets.default_plugin_dir に任せる。
    読み込み段の例外は壁紙生成全体を落とさないよう、ここで握って
    警告表示に留める（描画中の個別ウィジェットの失敗は
    draw_widgets 側が隔離する前提）。
    """
    specs = widgets_config(cfg)

    def widget_layer(image, area_rects, now=None):
        try:
            from .widgets import (
                default_plugin_dir,
                draw_widgets,
                load_widget_instances,
            )

            plugin_dir = default_plugin_dir(config_path)
            plugin_dirs = (plugin_dir,) if plugin_dir else ()
            loaded = load_widget_instances(specs, plugin_dirs=plugin_dirs)
            draw_widgets(image, loaded, area_rects, now=now)
        except Exception as exc:  # ウィジェットの失敗で全体は落とさない
            print(f"ウィジェットを描けませんでした: {exc}")
        return image

    return widget_layer


def _widget_refresh_interval(cfg: dict, config_path=None):
    """widgets 節の実効の更新間隔の最小値（秒）を返す。無ければ None。

    デスクトップの表示で、ウィジェットを描き直す間隔に使う。読み込み段の
    例外は握って None に倒す（開始時の描画は widget_layer 側で行われる）。
    """
    specs = widgets_config(cfg)
    if not specs:
        return None
    try:
        from .widgets import (
            default_plugin_dir,
            load_widget_instances,
            min_refresh_interval,
        )

        plugin_dir = default_plugin_dir(config_path)
        plugin_dirs = (plugin_dir,) if plugin_dir else ()
        loaded = load_widget_instances(specs, plugin_dirs=plugin_dirs)
        return min_refresh_interval(loaded)
    except Exception:
        return None


def _live_widget_args(cfg: dict, config_path=None) -> dict:
    """デスクトップの表示へ渡すウィジェットの引数を作る（節が無ければ空）。"""
    if not widgets_config(cfg):
        return {}
    return {
        "widget_layer": _make_widget_layer(cfg, config_path),
        "widget_interval": _widget_refresh_interval(cfg, config_path),
    }


def build_wallpaper(config: dict | None = None) -> Path:
    """壁紙画像を作って保存し、保存先のパスを返す。

    エリアの決め方は _current_groups、見た目は _style_config に従う。
    背景に動画が指定されている場合は、最初のフレームを取り出して
    背景に使う (取り出せなければ単色背景)。
    render_wallpaper が画像オブジェクト (save を持つ) を返した場合は
    ここで設定の出力先へ保存する。パスのような物を返した場合は、
    描画側で保存済みとみなしてそのパスを返す。
    """
    from .render import render_wallpaper

    cfg = config if config is not None else load_config()
    size = resolution(cfg, screen_size())
    groups = _current_groups(cfg, image_size=size)
    style = _style_config(cfg)
    if widgets_config(cfg):
        style["widget_layer"] = _make_widget_layer(cfg)
    out = output_path(cfg)
    video = background_video(cfg)
    if video is not None:
        frame = _first_video_frame(video, out)
        if frame is not None:
            style["background_image"] = frame
    image = render_wallpaper(groups, size[0], size[1], style)
    if hasattr(image, "save"):
        if out.parent != Path(""):
            out.parent.mkdir(parents=True, exist_ok=True)
        image.save(out)
        return out
    return Path(image)


def _own_outputs(cfg: dict) -> list[Path]:
    """Files the app itself writes; the watcher must not react to them."""
    out = output_path(cfg)
    return [out, out.parent / (out.stem + "-videoframe.png")]


def _cmd_build(args) -> int:
    cfg = load_config(args.config)
    out = build_wallpaper(cfg)
    print(f"壁紙画像を作りました: {out}")
    return 0


def _cmd_apply(args) -> int:
    cfg = load_config(args.config)
    out = build_wallpaper(cfg)
    result = set_wallpaper(out)
    print(result.message)
    return 0 if result.ok else 1


def _cmd_watch(args) -> int:
    return _run_in_foreground(load_config(args.config), args.config)


def _cmd_live(args) -> int:
    """背景の動画か写真を再生し続ける。どちらも無ければ終了コード 1。"""
    cfg = load_config(args.config)
    if active_mode(cfg) not in ("photo", "video"):
        print(
            "背景に動画が指定されていません"
            "（areamarker.json の background に動画ファイルを指定してください）"
        )
        return 1
    return _run_in_foreground(cfg, args.config)


def _cmd_effect(args) -> int:
    """設定ファイルを変えずに、全てのモニターで泡かゼリーを動かす。"""
    cfg = load_config(args.config)
    effect = args.style if args.style is not None else animated_effect(cfg)
    if effect == "off":
        print("エフェクトを --style bubble または --style jelly で指定してください")
        return 1
    cfg = {**cfg, "animated_effect": effect, "monitors": {}, "photoframe": None}
    if background_video(cfg) is not None:
        cfg["background"] = None
    return _run_in_foreground(cfg, args.config)


def _run_in_foreground(cfg: dict, config_path=None) -> int:
    """設定の表示を始め、終わるまでデスクトップの変化に追従する。"""
    stopped = threading.Event()
    observe = _desktop_observer(cfg)
    baseline = observe()
    session = _desktop_session(cfg, config_path, stopped, print)
    print(f"{_activity(cfg)}を始めます（Ctrl+C で終了）")
    _follow_desktop(session, cfg, stopped, observe, baseline)
    try:
        result = session.run()
    finally:
        stopped.set()
    print(result.message)
    return 0 if result.ok else 1


def _desktop_session(cfg, config_path, stop_event, on_problem):
    """設定の内容をデスクトップに出す LiveWallpaper を作る。"""
    from .livewall import LiveWallpaper

    return LiveWallpaper(
        _current_groups(cfg), cfg, stop_event=stop_event,
        on_problem=on_problem, **_live_widget_args(cfg, config_path),
    )


def _desktop_observer(cfg: dict):
    """デスクトップの中身・アイコンの位置・モニターの並びを返す関数を作る。

    ファイルの状態だけではアイコンの移動や大きさの変更に気付けないため、
    読めた位置も watch.Snapshot の形にそろえて足す。位置を一時的に読めない間
    （Explorer の再起動中など）は、最後に読めた位置のままとみなす。
    返す関数の icons は位置の読み手で、エリアの作り直しと共有する。
    """
    from .monitors import list_monitors
    from .watch import snapshot

    ignore = _own_outputs(cfg)
    reader = _IconReader()
    known = {}

    def observe():
        nonlocal known
        state = snapshot(ignore=ignore)
        positions = reader.latest()
        if positions is not None:
            known = {
                f"icon:{p['name']}:{p['x']}:{p['y']}": (p["rect"], p["cell"])
                for p in positions
            }
        screens = {f"monitor:{index}": monitor
                   for index, monitor in enumerate(list_monitors())}
        return {**state, **known, **screens}

    observe.icons = reader
    return observe


def _follow_desktop(session, cfg: dict, stop_event, observe, baseline):
    """表示の間デスクトップを見張り、エリアだけを差し替える。

    別スレッドで回し、そのスレッドを返す。baseline には、session へ渡した
    エリアの一覧を作る前の状態を渡す。
    """
    from .watch import watch_loop

    def on_change(_snapshot):
        groups = _current_groups(cfg, icons=observe.icons)
        if not stop_event.is_set():
            session.update_groups(groups)

    def on_error(exc):
        # 今のエリアのまま表示を続け、次の変化でもう一度試す。
        _log.warning("エリアを更新できませんでした: %s", exc)

    thread = threading.Thread(
        target=watch_loop,
        kwargs=dict(
            on_change=on_change,
            interval=watch_interval(cfg),
            stop_event=stop_event,
            on_error=on_error,
            baseline=baseline,
            observe=observe,
        ),
        daemon=True,
    )
    thread.start()
    return thread


def _effect_label(cfg: dict) -> str:
    """選んでいる演出の表示名（泡・ゼリー）を返す。"""
    from .settings import EFFECT_LABELS

    return EFFECT_LABELS[animated_effect(cfg)]


def _activity(cfg: dict) -> str:
    """この設定で動かす物の呼び名。メニューの「〜を開始／停止」に入る。"""
    if any(entry["mode"] != "inherit"
           for entry in monitors_config(cfg).values()):
        return "壁紙の表示"      # モニターごとに違う物を出す
    mode = active_mode(cfg)
    if mode == "photo":
        return "フォトフレームの再生"
    if mode == "video":
        return "動画の再生"
    if mode == "effect":
        return f"{_effect_label(cfg)}の再生"
    return "エリアの表示"


def _shows_only_photos(cfg: dict) -> bool:
    """つながっているモニターに出す物が、写真だけか。"""
    from .monitors import list_monitors

    shown = [content.background for content in (
        monitor_content(cfg, monitor) for monitor in list_monitors())
        if content.look is not None]
    return set(shown) == {"photo"} if shown else active_mode(cfg) == "photo"


def _startup_command(args) -> str:
    """今と同じ設定で、Windows の起動時に始めるためのコマンド。

    作業ディレクトリが決まったあと（_prepare_installed_cwd のあと）に呼ぶ。
    """
    from .autostart import startup_command

    return startup_command(installed=args.installed, config_path=args.config)


def _cmd_settings(args) -> int:
    """設定画面 (settings.open_settings) を開く。"""
    from .settings import open_settings

    try:
        open_settings(args.config, startup_command=_startup_command(args))
    except Exception as exc:  # 表示環境が無い等は理由を出して終わる
        print(f"設定画面を開けませんでした: {exc}")
        return 1
    return 0


# 終了のとき、表示が自分の窓を片付けるのを待つ秒数。
_QUIT_WAIT = 2.0
# サインインの直後に始められなかったとき、やり直すまでの秒数の並び。
_LOGIN_RETRIES = (5.0,) * 12


class _WorkerBusyError(RuntimeError):
    """前の表示のスレッドがまだ終わっていない。待てば解ける。"""


class _TrayController:
    """トレイのメニュー動作の実処理。

    どの設定でも、livewall の窓 1 つを別スレッドで動かす。「〜の開始／
    停止」はその窓を出す・片付ける、「作り直し」は始め直しになる。
    デスクトップの変化には、動かしたままエリアの差し替えで追従する。
    トレイ側 (tray.run_tray) はメニューのラベルも、このコントローラーの
    実際の稼働状態を読む。

    notify は、別スレッドで後から分かった失敗を画面に出す関数。
    startup_command は、設定画面へそのまま渡す（open_settings を参照）。
    """

    def __init__(self, config_path=None, notify=None, startup_command=None):
        self._config_path = config_path
        self._startup_command = startup_command
        self._notify = notify if notify is not None else _show_message_later
        self._cfg = load_config(config_path)
        # 利用者が止めたことの合図。表示が自分から終わったときは立たない。
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        # 設定の変更を、前の表示が止まらずにまだ反映できていない。
        self._pending_restart = False
        self._settings_open = False
        # 設定画面は、保存の反映を別のスレッドで動かす。その間もトレイの
        # メニューは押せるので、始め直しが 2 つ重ならないようにする。
        self._changing = threading.Lock()

    def handlers(self) -> dict:
        from .tray import (
            ACTION_OPEN_SETTINGS,
            ACTION_QUIT,
            ACTION_REBUILD,
            ACTION_TOGGLE_WATCH,
        )

        return {
            ACTION_REBUILD: self.rebuild,
            ACTION_OPEN_SETTINGS: self.open_settings,
            ACTION_TOGGLE_WATCH: self.toggle_watch,
            ACTION_QUIT: self.quit,
        }

    @property
    def watching(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def activity(self) -> str:
        return _activity(self._cfg)

    @contextmanager
    def _alone(self):
        """表示の始め直しを 1 つずつにする。重なったら待たずに断る。"""
        if not self._changing.acquire(blocking=False):
            raise RuntimeError(
                "保存した設定を反映しています。"
                "少し待ってから、もう一度お試しください。")
        try:
            yield
        finally:
            self._changing.release()

    def _stop(self, wait=0.5):
        """今の表示を止める。wait 秒で終わらなければ _WorkerBusyError。"""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=wait)
            if self._thread.is_alive():
                raise _WorkerBusyError(
                    "前の表示を停止中です。少し待ってから、もう一度お試しください。"
                )
        self._thread = None
        self._stop_event = None

    def _start(self, at_login=False) -> bool:
        """今の設定の表示を始める。1 秒以内に確かめられたら True を返す。

        すぐに失敗したときは RuntimeError。準備が長引くときは False を
        返して待たずに戻り、あとで失敗したら notify で知らせる。
        at_login では、デスクトップの用意ができるのを裏で待ってから始め、
        始められない間（準備の途中の例外も含む）はやり直し、それでも
        駄目なら記録だけを残す。
        """
        from .livewall import LiveResult

        self._stop()
        stopped = threading.Event()
        ready, timed_out = threading.Event(), threading.Event()
        # 待つのをやめる瞬間と結果が出る瞬間が重なっても、失敗を
        # 「呼び出し側」か「notify」のどちらか一方で必ず伝える。
        handoff = threading.Lock()
        cfg, path = self._cfg, self._config_path
        label = _activity(cfg)
        result = None

        def settle(value) -> bool:
            """開始の結果を渡す。待つ側がもう戻っていたら True。"""
            nonlocal result
            with handoff:
                result = value
                ready.set()
                return timed_out.is_set()

        def notify(message):
            if not stopped.is_set():
                self._notify(message)

        def failed_to_start(value):
            _log.warning("%sを始められません: %s", label, value.message)
            if settle(value) and not at_login:
                notify(f"{label}を始められませんでした。\n{value.message}")

        def play(finished, retry) -> bool:
            """終わるまで表示する。始められず、やり直すなら False。"""
            # 一覧を作っている間の変化も拾えるよう、起点を先に取る。
            observe = _desktop_observer(cfg)
            baseline = observe()
            session = _desktop_session(
                cfg, path, stopped, _log.info if at_login else notify)
            if stopped.is_set():
                return True
            started = session.start()
            if not started.ok:
                if not retry:
                    failed_to_start(started)
                return not retry
            settle(started)
            _log.info("%sを始めました (形式: %s)", label, session.form)
            _follow_desktop(session, cfg, finished, observe, baseline)
            try:
                session.pump_messages()
            finally:
                finished.set()
            _log.info("%sを終えました (理由: %s, コマ数: %s)",
                      label, session.failure, session.frame_count)
            notify(self._stopped_message(
                label, session.failure or "理由を取得できませんでした。"))
            return True

        def play_at_login(finished) -> bool:
            """やり直せる 1 回分。始める前の例外も、始められない扱いにする。"""
            try:
                return play(finished, retry=True)
            except Exception as exc:
                if ready.is_set():
                    raise
                _log.warning("%sを始める準備ができません: %s", label, exc)
                return False

        def run():
            # エリアの見張りを、表示がどう終わっても止めるための合図。
            finished = threading.Event()
            try:
                if at_login and not _wait_for_login(stopped):
                    return
                for pause in _LOGIN_RETRIES if at_login else ():
                    if play_at_login(finished) or stopped.wait(pause):
                        return
                play(finished, retry=False)
            except Exception as exc:
                if not ready.is_set():
                    failed_to_start(LiveResult(False, str(exc)))
                else:
                    _log.exception("表示が止まりました")
                    notify(self._stopped_message(label, str(exc)))
            finally:
                ready.set()

        self._stop_event = stopped
        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        if at_login:
            timed_out.set()
            return False
        if not ready.wait(1):
            with handoff:
                if not ready.is_set():
                    # Slow desktop discovery is normal on some PCs. Leave the
                    # worker running: it starts drawing when ready, or cleans
                    # up and notifies if start fails. The tray stays
                    # responsive and can still stop it.
                    timed_out.set()
                    return False
        if result is None or not result.ok:
            raise RuntimeError(result.message if result is not None
                               else f"{label}を始められません")
        return True

    @staticmethod
    def _stopped_message(label, reason) -> str:
        return (
            f"{label}が途中で止まりました。\n{reason}\n\n"
            "もう一度始めるには、タスクトレイのアイコンを右クリックして"
            f"「{label}を開始」を選んでください。"
        )

    def rebuild(self):
        # 設定画面だけを別に開いて保存した内容も、ここで反映する。
        with self._alone():
            self._apply(load_config(self._config_path))

    def _apply(self, cfg) -> str:
        """設定を cfg に入れ替えて表示を始め直し、結果の文を返す。

        前の表示がまだ止まらないときは _WorkerBusyError を投げ、次の機会
        （再試行・設定画面を閉じたとき・作り直し）に反映できるよう
        _pending_restart を残す。
        """
        from .settings import effect_priority_note

        self._cfg = cfg
        self._pending_restart = True
        self._stop()
        self._pending_restart = False
        label = self.activity()
        if not self._start():
            return (
                f"設定を保存しました。{label}を準備しています。\n"
                "始められなかったときは、あらためてお知らせします。"
            )
        return f"設定を保存し、{label}を始めました。{effect_priority_note(cfg)}"

    def apply_saved(self) -> str:
        """設定画面で保存した内容を反映し、画面に出す文を返す。"""
        from .photoframe import collect_images

        cfg = load_config(self._config_path)
        # 写真のほかに出す物が無ければ、始めたとは伝えられない。ほかの物を
        # 出すモニターがあれば始め、写真が無いことは表示の側が知らせる。
        if _shows_only_photos(cfg) and not collect_images(
                photoframe_config(cfg)):
            raise RuntimeError(
                "フォトフレームの対象画像がありません"
                "（対象フォルダや画像の設定を確認してください）"
            )
        with self._alone():
            return self._apply(cfg)

    def open_settings(self):
        from .settings import open_settings

        # 設定画面が開いている間も、トレイのメニューは操作できる。
        if self._settings_open:
            raise RuntimeError("設定画面はすでに開いています。")
        self._settings_open = True
        try:
            open_settings(self._config_path, on_saved=self.apply_saved,
                          startup_command=self._startup_command)
        finally:
            self._settings_open = False
        new = load_config(self._config_path)
        if new == self._cfg and not self._pending_restart:
            return
        try:
            self._apply(new)
        except _WorkerBusyError as exc:
            raise RuntimeError(
                "設定は保存しましたが、デスクトップにはまだ反映できていません。\n"
                f"{exc}\n"
                "タスクトレイのメニューの「今すぐ作り直す」で反映できます。"
            ) from exc

    def toggle_watch(self):
        with self._alone():
            running = self.watching
            self._stop()
            self._pending_restart = False
            if not running:
                self._start()

    def start_saved(self):
        """トレイの起動時に、保存してある設定の表示を始める。"""
        if not self.watching:
            self._start()

    def start_at_login(self):
        """サインイン時の起動で、保存してある設定の表示を始める。"""
        if not self.watching:
            self._start(at_login=True)

    def quit(self):
        """動いている物を止める。止まり切らなくても、終了は妨げない。

        設定画面が開いている間は RuntimeError で断る。設定画面はトレイと
        同じスレッドで動くため、終了の合図を設定画面が受け取ってしまう。
        """
        if self._settings_open:
            raise RuntimeError("設定画面を閉じてから終了してください。")
        try:
            # 窓は、作ったスレッドにしか片付けられない。
            self._stop(_QUIT_WAIT)
        except _WorkerBusyError:
            # 残ったスレッドは daemon なので、アプリと一緒に終わる。
            _log.info("停止を待たずに終了します")


def _wait_for_login(stopped) -> bool:
    """サインインの直後に、アイコンが並び終わるまで待つ。

    待ち切れなくても始めてよい。stopped が立ったら False を返す。
    """
    from .autostart import wait_for_desktop

    class Stopped(Exception):
        pass

    reader = _IconReader()

    def read():
        if stopped.is_set():
            raise Stopped
        return reader.latest()

    try:
        if not wait_for_desktop(read, sleep=stopped.wait):
            _log.info("アイコンの用意を待ち切れないため、このまま始めます")
    except Stopped:
        return False
    return True


@contextmanager
def _file_log(path: Path):
    """AreaMarker の記録を path のファイルにも残す。

    インストール版は画面に出力先が無く、記録が無いと止まった理由を
    あとから調べられない。大きくなりすぎないよう 2 世代で回す。
    """
    from logging.handlers import RotatingFileHandler

    try:
        handler = RotatingFileHandler(
            path, maxBytes=512 * 1024, backupCount=1, encoding="utf-8")
    except OSError as exc:
        # 記録できないだけなので、アプリは動かす。
        _log.warning("ログのファイルを開けません: %s", exc)
        yield
        return
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger = logging.getLogger("areamarker")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        logger.setLevel(level)
        logger.removeHandler(handler)
        handler.close()


def _cmd_tray(args) -> int:
    """タスクトレイに常駐する (tray.run_tray)。

    メニューからは「今すぐ作り直す」「設定を開く」表示の開始／停止
    「終了」が使える。保存してある設定の表示は、起動した時点で始める。
    すでに常駐していれば、その旨を出して終了コード 0 で終わる
    （サインイン時の起動では黙って終わる）。Windows 以外では対応して
    いない旨が出て終了コード 1 で終わる。
    """
    from .tray import single_instance

    with single_instance() as first:
        if not first:
            if args.startup is not None:
                return 0
            _show_message(
                "AreaMarker はすでに起動しています。\n"
                "タスクトレイのアイコンから操作してください。"
                "見当たらないときは、タスクバーの「^」を開くと表示されます。",
                icon=0x40,
            )
            return 0
        if args.installed and args.config is None:
            # _prepare_installed_cwd が利用者ごとのフォルダーへ移動済み。
            with _file_log(Path.cwd() / LOG_FILENAME):
                return _run_tray_controller(args)
        return _run_tray_controller(args)


def _run_tray_controller(args) -> int:
    from .tray import run_tray

    try:
        controller = _TrayController(
            args.config, startup_command=_startup_command(args))
    except (OSError, ValueError) as exc:
        _log.warning("設定を読めないため終わります: %s", exc)
        if args.startup is None:
            _show_message(
                "設定を読み込めないため、AreaMarker を始められません。\n"
                "設定ファイルを直すか、別の場所へ移してから起動し直してください。\n"
                f"{exc}",
                icon=0x10,
            )
        return 1
    result = run_tray(
        controller.handlers(),
        watching=lambda: controller.watching,
        activity=controller.activity,
        on_ready=(controller.start_saved if args.startup is None
                  else controller.start_at_login),
    )
    print(result.message)
    return 0 if result.ok else 1


class LegacyConfigError(OSError):
    """The old install-folder settings could not be read; it is left untouched."""


def _seed_installed_config(legacy: Path, target: Path) -> None:
    """Seed a new user profile without modifying the source or replacing a profile."""
    try:
        data = json.loads(legacy.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON object required")

        def original_path(value, expand_user=False):
            if not isinstance(value, str) or not value:
                return value
            path = Path(value)
            if expand_user:
                path = path.expanduser()
            return value if path.is_absolute() else str(legacy.parent / path)

        if "background" in data:
            data["background"] = original_path(data["background"])
        photos = data.get("photoframe")
        if isinstance(photos, dict):
            if "source_folder" in photos:
                photos["source_folder"] = original_path(photos["source_folder"], True)
            if isinstance(photos.get("images"), list):
                photos["images"] = [original_path(p, True) for p in photos["images"]]
            if isinstance(photos.get("per_image"), dict):
                photos["per_image"] = {
                    original_path(p, True): value for p, value in photos["per_image"].items()
                }
        # Relative output remains relative: new rendered files belong in the user profile.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.close()
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    if not target.is_file():
                        raise
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
    except (ValueError, RuntimeError) as exc:
        raise LegacyConfigError(f"旧設定を読み込めません: {legacy}: {exc}") from exc


def _prepare_installed_cwd(args) -> None:
    """Resolve the launching user's folder, not the installer account's."""
    if not args.installed or args.config is not None:
        return
    data_root = os.environ.get("LOCALAPPDATA")
    if not data_root or not Path(data_root).is_absolute():
        raise OSError("LOCALAPPDATA を取得できません")
    profile = Path(data_root) / "Maguro-JP" / "AreaMarker"
    legacy = Path.cwd() / CONFIG_FILENAME
    target = profile / CONFIG_FILENAME
    profile.mkdir(parents=True, exist_ok=True)
    if not target.is_file() and legacy.is_file():
        try:
            _seed_installed_config(legacy, target)
        except LegacyConfigError as exc:
            # Keep the broken file as-is and start from defaults so the user
            # can still open settings; saving there creates the new profile.
            show = _show_message if args.startup is None else (
                lambda message, icon: _log.warning("%s", message))
            show(
                "以前の設定ファイルを読み込めなかったため、既定の設定で起動します。\n"
                "元のファイルは変更していません。設定画面で保存すると新しい設定が作られます。\n"
                f"{exc}",
                icon=0x30,
            )
    os.chdir(profile)


def _show_installed_path_error(error: OSError) -> None:
    _show_message(f"AreaMarker の作業フォルダーを開けません。\n{error}", icon=0x10)


def _show_message(message: str, icon: int) -> None:
    if os.name == "nt":
        from ctypes import c_uint, c_void_p, c_wchar_p, windll

        show = windll.user32.MessageBoxW
        show.argtypes = (c_void_p, c_wchar_p, c_wchar_p, c_uint)
        show(None, message, "AreaMarker", icon)
    else:
        print(message)


def _show_message_later(message: str) -> None:
    """別スレッドから、呼び出し元を待たせずに知らせる。

    0x30 は警告の印。0x10000 と 0x40000 は前面に出す指定で、ほかの
    ウィンドウの後ろに隠れて気付かれないのを防ぐ。
    """
    threading.Thread(
        target=_show_message, args=(message, 0x30 | 0x10000 | 0x40000), daemon=True,
    ).start()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="areamarker",
        description="デスクトップの配置からエリア分けした壁紙を作る",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="設定ファイルのパス (既定: ./areamarker.json)",
    )
    parser.add_argument("--installed", action="store_true", help=argparse.SUPPRESS)
    # サインイン時の起動（autostart.startup_command）。値は作業ディレクトリ。
    parser.add_argument("--startup", nargs="?", const="", default=None,
                        help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("build", help="壁紙画像を作って PNG で保存する")
    sub.add_parser("apply", help="壁紙画像を作り、Windows の壁紙に設定する")
    sub.add_parser(
        "watch",
        help="設定の表示を始め、デスクトップの変化に合わせ続ける (Windows のみ)",
    )
    sub.add_parser(
        "live",
        help="背景の動画か写真を再生し続ける (Windows のみ)",
    )
    effect_parser = sub.add_parser(
        "effect", help="泡・ゼリーをリアルタイムの壁紙として再生 (Windows のみ)",
    )
    effect_parser.add_argument("--style", choices=("bubble", "jelly"))
    sub.add_parser("settings", help="設定画面を開く")
    sub.add_parser(
        "tray",
        help="タスクトレイに常駐する (Windows のみ)",
    )
    args = parser.parse_args(argv)
    if args.startup:
        try:
            os.chdir(args.startup)
        except OSError as exc:
            # 外したドライブに置いてあるなど。サインインのたびには知らせない。
            _log.warning("作業ディレクトリを開けません: %s", exc)
            return 1
    try:
        _prepare_installed_cwd(args)
    except OSError as exc:
        _show_installed_path_error(exc)
        return 1
    if args.command is None:
        # 引数なし起動 (exe の直接起動を含む) の既定動作はトレイ常駐
        args.command = "tray"
    if args.command == "build":
        return _cmd_build(args)
    if args.command == "watch":
        return _cmd_watch(args)
    if args.command == "live":
        return _cmd_live(args)
    if args.command == "effect":
        return _cmd_effect(args)
    if args.command == "settings":
        return _cmd_settings(args)
    if args.command == "tray":
        return _cmd_tray(args)
    return _cmd_apply(args)
