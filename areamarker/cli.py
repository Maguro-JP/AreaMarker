"""コマンドラインの入り口。

- ``python -m areamarker build``: 走査 → 振り分け → 描画 → PNG 保存
- ``python -m areamarker apply``: build して壁紙に設定
- ``python -m areamarker watch``: デスクトップを見張り続け、変化が
  あったら再生成してフェードアニメーションつきで壁紙に設定する。
  背景に動画が指定されている場合や、リアルタイム演出（泡・ゼリー）を
  選んでいる場合は、動く壁紙の再生を見張りに連動させる
- ``python -m areamarker live``: 背景の動画を動く壁紙として再生する

フォトフレーム（photoframe 節）が有効な場合は、watch / live /
tray のいずれでも動画や静止画の監視よりフォトフレームの再生を
優先する。
- ``python -m areamarker settings``: 設定画面を開く
- ``python -m areamarker tray``: タスクトレイに常駐し、メニューから
  作り直し・設定・監視の開始／停止ができるようにする
- ``python -m areamarker`` (引数なし): 既定の動作として tray と
  同じくタスクトレイに常駐する。exe をそのまま起動した場合も
  この経路になる

走査 (scan)・振り分け (areas)・描画 (render)・監視 (watch)・
アニメーション (animate)・位置 (positions)・設定画面 (settings)・
トレイ (tray) は別モジュールが担う。
ここでは共通仕様の関数名で呼び出すだけにする。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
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
    animation_enabled,
    animation_frames,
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
    load_config,
    output_path,
    photoframe_config,
    photoframe_enabled,
    resolution,
    video_fps,
    watch_interval,
    widgets_config,
)

_log = logging.getLogger(__name__)

LOG_FILENAME = "areamarker.log"


def _item_field(item, field):
    """物 (Item オブジェクトでも辞書でも) から項目を取り出す。"""
    if isinstance(item, dict):
        return item.get(field)
    return getattr(item, field, None)


class _IconReader:
    """アイコンの位置を読む。読めていた位置が一時的に消えたことも見分ける。"""

    def __init__(self):
        self._seen = False

    def latest(self):
        """今の位置を返す。読めなければ None。"""
        try:
            from .positions import read_icon_positions

            positions = read_icon_positions()
        except Exception:
            return None
        if positions is not None:
            self._seen = True
        return positions

    def for_update(self):
        """エリアを作り直すための位置を返す。

        前に読めていたのに今だけ読めないときは RetryLater を出す。
        位置に合わせた今のエリアを、種類別の並びで置き換えないため。
        """
        positions = self.latest()
        if positions is None and self._seen:
            from .watch import RetryLater

            raise RetryLater("アイコンの位置を一時的に読めません")
        return positions


def _positioned_groups(items, overrides, cfg=None, place=None, icons=None):
    """アイコンの実際の位置が読めれば、位置に合わせたエリア一覧を返す。

    positions.read_icon_positions が位置を返した場合だけ、走査した物と
    名前で突き合わせて種類を決め、areas_from_positions で近さごとに
    まとめる。色の上書きはエリア名に対してここでも反映する。
    cfg があれば、エリアごとの上書き (areas の color) を colors より
    優先し、各グループに enabled (エリアのオンオフ) を付ける。
    位置が読めない環境 (Windows 以外・読み取り失敗・例外) では
    None を返し、呼び出し側は種類別のエリアに落とす。
    place は、実画素の座標とアイコンの大きさを受け取り、描く先の座標と
    縮尺の組（直せなければ None）を返す関数。省略すると実画素のまま使う。
    アイコンの間隔と大きさは表示の拡大率に比例するので、近さ・余白・
    アイコンの大きさには拡大率と縮尺を掛ける。
    icons を渡すと、位置を一時的に読めないときに RetryLater を出す
    （_IconReader.for_update を参照）。
    """
    from .positions import (
        DEFAULT_ICON_SIZE,
        DEFAULT_LINK_DISTANCE,
        DEFAULT_PADDING,
        areas_from_positions,
    )

    positions = _IconReader().latest() if icons is None else icons.for_update()
    if not positions:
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
    entries = []
    for pos in positions:
        if isinstance(pos, dict):
            name, x, y = pos.get("name"), pos.get("x"), pos.get("y")
        else:
            name = getattr(pos, "name", None)
            x = getattr(pos, "x", None)
            y = getattr(pos, "y", None)
        if not name or x is None or y is None:
            continue
        entries.append((name, kind_by_name.get(name, "other"), x, y))
    if not entries:
        return None
    from .dpi import desktop_scale

    scale = desktop_scale()
    ratio = (1.0, 1.0)
    if place is not None:
        placed = place(entries, tuple(edge * scale for edge in DEFAULT_ICON_SIZE))
        if placed is None:
            return None
        entries, ratio = placed
    # 縦横の縮尺が違うときも、近さと余白は 1 つの値で決める。
    spread = scale * (ratio[0] * ratio[1]) ** 0.5
    groups = areas_from_positions(
        entries,
        link_distance=DEFAULT_LINK_DISTANCE * spread,
        padding=round(DEFAULT_PADDING * spread),
        icon_size=tuple(round(edge * scale * r)
                        for edge, r in zip(DEFAULT_ICON_SIZE, ratio)),
    )
    if not groups:
        # 描く先に載るアイコンが無い（全部が別のモニターにあるなど）。
        return None
    for group in groups:
        if group.get("name") in overrides:
            group["color"] = overrides[group["name"]]
        if cfg is not None:
            entry = area_overrides(cfg).get(group.get("name"), {})
            if entry.get("color"):
                group["color"] = entry["color"]
            group["enabled"] = area_enabled(cfg, group.get("name"))
    return groups


def _desktop_placer(cfg: dict, video: bool):
    """実画素の座標を、静止画か動画の壁紙の座標に直す関数を返す。

    モニターの並びが分からなければ、その関数は None を返す。ずれた場所に
    描くより、位置に頼らない種類別のエリアの方がよいため。
    """
    def place(entries, icon_size):
        from .positions import (
            place_on_still,
            place_on_video,
            read_desktop_geometry,
        )

        geometry = read_desktop_geometry()
        if geometry is None:
            return None
        if video:
            return place_on_video(entries, geometry, icon_size)
        return place_on_still(
            entries, geometry, resolution(cfg, screen_size()), icon_size)

    return place


def _current_groups(cfg: dict, physical: bool = False, video: bool = False,
                    icons=None) -> list:
    """現在のデスクトップ状態からエリア一覧を作る (描画はしない)。

    アイコンの実際の位置が読める環境では位置に合わせたエリアを、
    読めなければ種類別のエリアを使う。どちらの場合も、エリア定義の
    色に設定ファイルの色の上書き (colors、次いで areas の color) を
    反映し、各グループに enabled (エリアのオンオフ) を付ける。
    矩形の座標は描く先で決まる。既定は静止画・写真の画像の中、video は
    動画の窓の中、physical は演出が使う仮想画面の実画素。
    icons は _positioned_groups を参照。
    """
    from .areas import DEFAULT_AREAS, group_items
    from .scan import scan_desktop

    items = scan_desktop()
    overrides = color_overrides(cfg)
    place = None if physical else _desktop_placer(cfg, video)
    groups = _positioned_groups(items, overrides, cfg, place, icons)
    if groups is not None:
        return groups
    grouped = group_items(items)
    area_cfg = area_overrides(cfg)
    groups = []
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
    """描画 (render_wallpaper / 動画の重ね描き) へ渡す見た目の設定。

    透明度・塗りと枠のオンオフ・枠の色と太さなど、設定ファイルの
    見た目のキーを描画側の config の形にそろえる。背景が画像なら
    background_image にそのパスを入れる (動画の場合は入れない。
    静止画側では build_wallpaper が最初のフレームを別途使う)。
    """
    style = {
        "area_opacity": area_opacity(cfg),
        "fill_enabled": fill_enabled(cfg),
        "border_enabled": border_enabled(cfg),
        "border_color": border_color(cfg),
        "border_width": border_width(cfg),
        "border_opacity": border_opacity(cfg),
        "video_fps": video_fps(cfg),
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
    from .video import probe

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
            text=True,
            timeout=120,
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

    ライブ壁紙のウィジェット更新タイマーの間隔に使う。読み込み段の
    例外は握って None に倒す（タイマーが張られなくても、開始時の
    描画は widget_layer 側で行われる）。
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
    """ライブ壁紙へ渡すウィジェットの引数を作る（節が無ければ空）。"""
    if not widgets_config(cfg):
        return {}
    return {
        "widget_layer": _make_widget_layer(cfg, config_path),
        "widget_interval": _widget_refresh_interval(cfg, config_path),
    }


def build_wallpaper(config: dict | None = None, icons=None) -> Path:
    """壁紙画像を作って保存し、保存先のパスを返す。

    エリアの決め方は _current_groups、見た目は _style_config に従う。
    背景に動画が指定されている場合は、最初のフレームを取り出して
    背景に使う (取り出せなければ単色背景)。
    render_wallpaper が画像オブジェクト (save を持つ) を返した場合は
    ここで設定の出力先へ保存する。パスのような物を返した場合は、
    描画側で保存済みとみなしてそのパスを返す。
    icons は _positioned_groups を参照。
    """
    from .render import render_wallpaper

    cfg = config if config is not None else load_config()
    groups = _current_groups(cfg, icons=icons)
    size = resolution(cfg, screen_size())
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


def _render_slide(slide, cfg: dict):
    """フォトフレームの Slide 1 枚分の壁紙画像を作る。

    Slide の画像を fit に合わせて画面いっぱいに敷き、その上に
    現在のデスクトップ状態のエリアを描く。エリアは呼び出すたびに
    作り直すため、デスクトップの変化は次のスライドから反映される。
    背景の設定（画像・動画）より Slide の画像が優先される。
    """
    from .photoframe_player import load_slide_image
    from .render import render_wallpaper

    size = resolution(cfg, screen_size())
    style = _style_config(cfg)
    style["background_image"] = load_slide_image(slide, size)
    return render_wallpaper(_current_groups(cfg), size[0], size[1], style)


def _apply_slide(image, frames, cfg: dict, stop_event=None):
    """スライドの壁紙を、演出フレームを挟んで設定する。

    演出フレームは出力先と同じフォルダの <名前>-frames に書き出し、
    順に壁紙へ設定してから最後に本物の壁紙を設定する。設定で
    アニメーションが無効な場合はフレームを挟まずそのまま設定する。
    返り値は最後の set_wallpaper の結果（ApplyResult）。stop_event が
    フレームを出す前に立っていたら何も設定せず None を返す。切替の途中で
    立ったら残りのフレームを飛ばし、混ざった画面を残さないよう最終画像だけ
    設定して None を返す（停止として扱い、表示枚数には数えない）。
    """

    def stopped() -> bool:
        return stop_event is not None and stop_event.is_set()

    if stopped():
        return None
    out = output_path(cfg)
    if out.parent != Path(""):
        out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    if frames and animation_enabled(cfg):
        frames_dir = out.parent / (out.stem + "-frames")
        frames_dir.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(frames):
            if stopped():
                if index > 0:
                    _finish_slide(out)
                return None
            frame_path = frames_dir / f"frame_{index:03d}.png"
            frame.save(frame_path)
            set_wallpaper(frame_path)
            time.sleep(1 / 30)
    if stopped():
        if frames and animation_enabled(cfg):
            _finish_slide(out)
        return None
    return _finish_slide(out)


def _finish_slide(out: Path):
    result = set_wallpaper(out)
    previous = out.parent / (out.stem + "-previous.png")
    if result.ok:
        _remember_previous(out, previous)
    return result


def _own_outputs(cfg: dict) -> list[Path]:
    """Files the app itself writes; the watcher must not react to them."""
    out = output_path(cfg)
    return [
        out,
        out.parent / (out.stem + "-previous.png"),
        out.parent / (out.stem + "-frames"),
        out.parent / (out.stem + "-videoframe.png"),
    ]


def _run_photoframe(cfg: dict, stop_event=None) -> int:
    """フォトフレームの再生を回し、表示した枚数を返す。

    対象画像が無ければ、その旨を出して 0 を返す。stop_event を
    渡すと、立った時点で待機の途中でも止まる（トレイ用）。
    """
    from .photoframe import collect_images
    from .photoframe_player import run_photoframe_cycle

    section = photoframe_config(cfg)
    if not collect_images(section):
        print(
            "フォトフレームの対象画像がありません"
            "（対象フォルダや画像の設定を確認してください）"
        )
        return 0

    def render_slide(slide):
        return _render_slide(slide, cfg)

    def apply_slide(image, frames):
        result = _apply_slide(image, frames, cfg, stop_event)
        if result is None:
            return False
        if not result.ok:
            print(result.message)
        return result.ok

    return run_photoframe_cycle(
        section, render_slide, apply_slide, stop_event=stop_event
    )


def _start_live(cfg: dict, config_path=None, groups=None):
    """背景の動画で動く壁紙を始める。

    成功したら開始済みの LiveWallpaper を、始められなければ
    LiveResult (ok=False) を返す。エリアは groups、省略時は現在の
    デスクトップ状態から作り、見た目は _style_config を渡す。widgets 節があれば、
    静止画側と同じ widget_layer と更新間隔も渡す。
    """
    from .livewall import start_live_wallpaper

    if groups is None:
        groups = _current_groups(cfg, video=True)
    return start_live_wallpaper(
        background_video(cfg),
        groups=groups,
        config=_style_config(cfg),
        **_live_widget_args(cfg, config_path),
    )


def _pump_live(session):
    """開始済みセッションのメッセージループを別スレッドで回す。

    watch とトレイは開始と常駐が別経路のため、この pump が無いと
    フレーム描画とウィジェット更新のタイマーの合図が届かない。
    戻り値はスレッド。セッションの stop() でループは終わる。
    pump_messages を持たないセッションでは何もせず None を返す。
    """
    pump = getattr(session, "pump_messages", None)
    if not callable(pump):
        return None
    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return thread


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


def _remember_previous(new_path, previous):
    """今回の壁紙を、次回のフェード元としてコピーしておく。"""
    try:
        shutil.copyfile(new_path, previous)
    except OSError:
        pass


def _animated_apply(new_path, cfg):
    """新しい壁紙をフェードアニメーションつきで設定する。

    前回の壁紙のコピー（出力先と同じフォルダの <名前>-previous.png）が
    残っていればそこからフェードし、無ければ黒からフェードする。
    適用できたら、今回の壁紙を次回のフェード元としてコピーしておく。
    設定でアニメーションが無効になっている場合は、フェードせずに
    そのまま設定する（フェード元のコピーは同じく残す）。
    返り値は最後に呼んだ set_wallpaper の結果（ApplyResult）。
    """
    from .animate import apply_animated

    new_path = Path(new_path)
    previous = new_path.parent / (new_path.stem + "-previous.png")
    if not animation_enabled(cfg):
        result = set_wallpaper(new_path)
        if result.ok:
            _remember_previous(new_path, previous)
        return result
    frames_dir = new_path.parent / (new_path.stem + "-frames")
    old = previous if previous.is_file() else None
    results = []

    def set_fn(path):
        results.append(set_wallpaper(path))

    apply_animated(
        new_path,
        set_fn,
        frames_dir,
        old_image_path=old,
        count=animation_frames(cfg),
    )
    result = results[-1] if results else None
    if result is not None and result.ok:
        _remember_previous(new_path, previous)
    return result


def _cmd_watch(args) -> int:
    """デスクトップを見張り続け、変化に合わせて壁紙を更新する。

    まず現在の状態で壁紙を作ってアニメーションつきで設定し、
    その後は watch_loop に任せて、変化が落ち着くたびに再生成と
    アニメーションつき設定を繰り返す。Ctrl+C で止まる。

    背景に動画が指定されている場合は、動く壁紙の再生を見張りに
    連動させる: 開始時に再生を始め、デスクトップの変化のたびに
    エリアを作り直して再生を始し直す。動く壁紙が始められない環境
    (Windows 以外・再生手段なし) では、理由を表示して静止画の
    監視に落とす (静止画の背景には動画の最初のフレームを使う)。

    リアルタイム演出を選んでいる場合は、静止画を作らずに演出を再生し、
    デスクトップの変化に合わせてエリアだけを差し替える。
    """
    from .watch import watch_loop

    cfg = load_config(args.config)
    interval = watch_interval(cfg)

    if photoframe_enabled(cfg):
        # フォトフレームが有効なら、動画・静止画の監視より優先する
        print("フォトフレームが有効なため、フォトフレームの再生を優先します")
        try:
            shown = _run_photoframe(cfg)
        except KeyboardInterrupt:
            print("フォトフレームを止めました")
            return 0
        return 0 if shown > 0 else 1

    if active_mode(cfg) == "effect":
        return _watch_effect(cfg, args.config)

    live = None
    if background_video(cfg) is not None:
        from .livewall import LiveResult

        started = _start_live(cfg)
        if isinstance(started, LiveResult):
            print(f"動く壁紙は始められませんでした: {started.message}")
            print("静止画の監視に切り替えます")
        else:
            live = started
            _pump_live(live)
            print("動く壁紙の再生を始めました")

    def refresh_static(success_message, **options):
        out = build_wallpaper(cfg, **options)
        result = _animated_apply(out, cfg)
        if result is not None and result.ok:
            print(f"{success_message}: {out}")
        else:
            detail = result.message if result is not None else "適用結果がありません"
            print(f"壁紙を設定できませんでした: {detail}")

    if live is None:
        refresh_static("壁紙を設定しました")
    icons = _IconReader()
    icons.latest()
    print(
        f"デスクトップの変化を監視しています"
        f"（{interval} 秒間隔、Ctrl+C で終了）"
    )

    def on_change(_snapshot):
        nonlocal live
        if live is not None:
            from .livewall import LiveResult

            # 位置を読めなければここで抜け、再生中の壁紙を残す。
            groups = _current_groups(cfg, video=True, icons=icons)
            live.stop()
            started = _start_live(cfg, groups=groups)
            if isinstance(started, LiveResult):
                live = None
                print(
                    f"動く壁紙を始し直せませんでした: {started.message}"
                )
                refresh_static("静止画の壁紙に切り替えました", icons=icons)
            else:
                live = started
                _pump_live(live)
                print("変化を検出して動く壁紙を作り直しました")
            return
        refresh_static("変化を検出して壁紙を更新しました", icons=icons)

    try:
        watch_loop(on_change=on_change, interval=interval,
                   ignore=_own_outputs(cfg))
    except KeyboardInterrupt:
        print("監視を止めました")
    finally:
        if live is not None:
            live.stop()
    return 0


def _cmd_live(args) -> int:
    """背景の動画を動く壁紙として再生し続ける。

    エリアは開始時点のデスクトップ状態で作る (変化への追従は
    watch の担当)。Ctrl+C で止まる。背景に動画が指定されて
    いなければ、その旨を出して終了コード 1。
    """
    from .livewall import LiveWallpaper

    cfg = load_config(args.config)
    if photoframe_enabled(cfg):
        # フォトフレームが有効なら、動画の再生より優先する
        print(
            "フォトフレームが有効なため、動画よりフォトフレームの"
            "再生を優先します"
        )
        try:
            shown = _run_photoframe(cfg)
        except KeyboardInterrupt:
            print("フォトフレームを止めました")
            return 0
        return 0 if shown > 0 else 1
    video = background_video(cfg)
    if video is None:
        print(
            "背景に動画が指定されていません"
            "（areamarker.json の background に動画ファイルを指定してください）"
        )
        return 1
    session = LiveWallpaper(
        video,
        groups=_current_groups(cfg, video=True),
        config=_style_config(cfg),
        **_live_widget_args(cfg, args.config),
    )
    print(f"動く壁紙を再生します: {video}（Ctrl+C で終了）")
    result = session.run()
    print(result.message)
    return 0 if result.ok else 1


def _effect_session(cfg, config_path, effect, stop_event=None):
    from .livewall import LiveWallpaper

    style = _style_config(cfg)
    style["animated_effect"] = effect
    return LiveWallpaper(
        None, groups=_current_groups(cfg, physical=True), config=style,
        stop_event=stop_event, **_live_widget_args(cfg, config_path),
    )


def _desktop_observer(cfg: dict):
    """デスクトップの中身とアイコンの位置をまとめて返す関数を作る。

    ファイルの状態だけではアイコンの移動に気付けないため、読めた位置も
    watch.Snapshot の形にそろえて足す。位置を一時的に読めない間
    （Explorer の再起動中など）は、最後に読めた位置のままとみなす。
    返す関数の icons は位置の読み手で、エリアの作り直しと共有する。
    """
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
                f"icon:{p['name']}:{p['x']}:{p['y']}": ("icon", p["x"], p["y"])
                for p in positions
            }
        return {**state, **known}

    observe.icons = reader
    return observe


def _follow_desktop(session, cfg: dict, stop_event, observe, baseline):
    """演出の再生中にデスクトップを見張り、エリアだけを差し替える。

    別スレッドで回し、そのスレッドを返す。baseline には、session へ渡した
    エリアの一覧を作る前の状態を渡す。
    """
    from .watch import watch_loop

    def on_change(_snapshot):
        groups = _current_groups(cfg, physical=True, icons=observe.icons)
        if not stop_event.is_set():
            session.update_groups(groups)

    def on_error(exc):
        # 今のエリアのまま再生を続け、次の変化でもう一度試す。
        _log.warning("演出のエリアを更新できませんでした: %s", exc)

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


def _watch_effect(cfg: dict, config_path=None) -> int:
    """演出を再生し、終わるまでデスクトップの変化に追従する。"""
    stopped = threading.Event()
    observe = _desktop_observer(cfg)
    baseline = observe()
    session = _effect_session(cfg, config_path, animated_effect(cfg), stopped)
    print(f"{_effect_label(cfg)}を再生します（Ctrl+C で終了）")
    _follow_desktop(session, cfg, stopped, observe, baseline)
    try:
        result = session.run()
    finally:
        stopped.set()
    print(result.message)
    return 0 if result.ok else 1


def _cmd_effect(args) -> int:
    """通常の動画・写真設定を変更せず、明示的にエフェクトを再生する。"""
    cfg = load_config(args.config)
    effect = args.style if args.style is not None else animated_effect(cfg)
    if effect not in ("bubble", "jelly"):
        print("エフェクトを --style bubble または --style jelly で指定してください")
        return 1
    result = _effect_session(cfg, args.config, effect).run()
    print(result.message)
    return 0 if result.ok else 1


def _cmd_settings(args) -> int:
    """設定画面 (settings.open_settings) を開く。"""
    from .settings import open_settings

    try:
        open_settings(args.config)
    except Exception as exc:  # 表示環境が無い等は理由を出して終わる
        print(f"設定画面を開けませんでした: {exc}")
        return 1
    return 0


# 終了のとき、演出が自分の窓を片付けるのを待つ秒数。
_QUIT_EFFECT_WAIT = 2.0


class _WorkerBusyError(RuntimeError):
    """前の壁紙のスレッドがまだ終わっていない。待てば解ける。"""


class _TrayController:
    """トレイのメニュー動作の実処理。

    監視は別スレッドで watch_loop を回し、「監視の開始／停止」で
    開始と停止を切り替える。トレイ側 (tray.run_tray) はメニューの
    ラベルもこのコントローラーの実際の稼働状態を読む。

    背景に動画が指定されている場合は、「作り直し」が動く壁紙の
    始し直しになり、「監視の開始／停止」が動く壁紙の再生の
    開始／停止になる (静止画の監視スレッドは使わない)。

    フォトフレームが有効な場合はそれより優先し、「作り直し」が
    フォトフレーム再生の始し直し、「監視の開始／停止」が再生の
    開始／停止になる (再生は別スレッドで回す)。

    リアルタイム演出（泡・ゼリー）は、写真と動画のどちらも無いときに
    動く。壁紙の画像は作らず、再生中のデスクトップの変化にはエリアの
    差し替えで追従する。

    notify は、別スレッドで後から分かった失敗を画面に出す関数。
    """

    def __init__(self, config_path=None, notify=None):
        self._config_path = config_path
        self._notify = notify if notify is not None else _show_message_later
        self._cfg = load_config(config_path)
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._live = None
        self._live_thread: threading.Thread | None = None
        self._pf_stop: threading.Event | None = None
        self._pf_thread: threading.Thread | None = None
        self._effect_stop: threading.Event | None = None
        # 演出の session は、自分の失敗でも _effect_stop を立てることがある。
        # 利用者が止めたのかどうかは、こちらの印で見分ける。
        self._effect_cancelled: threading.Event | None = None
        self._effect_thread: threading.Thread | None = None
        # Set while a settings change still has to be applied (the stop of the
        # old wallpaper failed). Holds whether it should be running after.
        self._pending_restart: bool | None = None
        # One static build at a time (tray "rebuild" vs. the watch thread).
        self._build_lock = threading.Lock()
        self._settings_open = False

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
        if self._live is not None:
            return True
        if self._pf_thread is not None and self._pf_thread.is_alive():
            return True
        return any(t is not None and t.is_alive() for t in (
            self._thread, self._live_thread, self._effect_thread,
        ))

    def _mode(self):
        return active_mode(self._cfg)

    def activity(self) -> str:
        """メニューの「〜を開始／停止」に入れる、動かす物の呼び名。"""
        mode = self._mode()
        if mode == "photo":
            return "フォトフレームの再生"
        if mode == "video":
            return "動画の再生"
        if mode == "effect":
            return f"{_effect_label(self._cfg)}の再生"
        return "監視"

    @staticmethod
    def _wait_worker(thread):
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
            if thread.is_alive():
                raise _WorkerBusyError(
                    "前の壁紙の処理を停止中です。少し待ってから、もう一度お試しください。"
                )

    def _stop_static(self):
        if self._stop_event is not None:
            self._stop_event.set()
        self._wait_worker(self._thread)
        self._thread = None
        self._stop_event = None

    def _signal_all(self):
        if self._stop_event is not None:
            self._stop_event.set()
        if self._pf_stop is not None:
            self._pf_stop.set()
        self._signal_effect_stop()

    def _stop_all(self):
        # Send all stop signals before waiting on whichever backend was active.
        self._signal_all()
        self._stop_live()
        self._stop_photoframe()
        self._stop_static()
        self._stop_effect()

    def _signal_effect_stop(self):
        if self._effect_cancelled is not None:
            self._effect_cancelled.set()
        if self._effect_stop is not None:
            self._effect_stop.set()

    def _stop_effect(self):
        self._signal_effect_stop()
        self._wait_worker(self._effect_thread)
        self._effect_thread = None
        self._effect_stop = None
        self._effect_cancelled = None

    def _start_effect(self) -> bool:
        """演出を始める。1 秒以内に開始を確かめられたら True を返す。

        すぐに失敗したときは RuntimeError。準備が長引くときは False を
        返して待たずに戻り、あとで失敗したら notify で知らせる。
        """
        # Create, pump and destroy the WorkerW child on the same OS thread.
        from .livewall import LiveResult

        self._stop_effect()
        stopped, cancelled = threading.Event(), threading.Event()
        ready, timed_out = threading.Event(), threading.Event()
        # 待つのをやめる瞬間と結果が出る瞬間が重なっても、失敗を
        # 「呼び出し側」か「notify」のどちらか一方で必ず伝える。
        handoff = threading.Lock()
        cfg, path = self._cfg, self._config_path
        label = _effect_label(cfg)
        result = None

        def settle(value) -> bool:
            """開始の結果を渡す。待つ側がもう戻っていたら True。"""
            nonlocal result
            with handoff:
                result = value
                ready.set()
                return timed_out.is_set()

        def failed_to_start(value):
            """開始の失敗を渡し、notify で伝える文（不要なら None）を返す。"""
            _log.warning("アニメーション壁紙を開始できません: %s", value.message)
            if settle(value) and not cancelled.is_set():
                return f"{label}の再生を始められませんでした。\n{value.message}"
            return None

        def play(session, observe, baseline):
            """再生が終わるまで回し、notify で伝える文（不要なら None）を返す。"""
            started = session.start()
            if not started.ok:
                return failed_to_start(started)
            settle(started)
            _log.info("%sの再生を始めました (形式: %s)",
                      label, getattr(session, "form", None))
            if not stopped.is_set():
                _follow_desktop(session, cfg, stopped, observe, baseline)
                session.pump_messages()
            failure = getattr(session, "failure", None)
            _log.info("%sの再生を終えました (理由: %s, コマ数: %s)",
                      label, failure, getattr(session, "frame_count", None))
            if cancelled.is_set():
                return None
            return self._stopped_message(
                label, failure or "理由を取得できませんでした。")

        def run():
            session = None
            problem = None
            try:
                # 一覧を作っている間の変化も拾えるよう、起点を先に取る。
                observe = _desktop_observer(cfg)
                baseline = observe()
                session = _effect_session(cfg, path, animated_effect(cfg), stopped)
                if not stopped.is_set():
                    problem = play(session, observe, baseline)
            except Exception as exc:
                if not ready.is_set():
                    problem = failed_to_start(LiveResult(False, str(exc)))
                else:
                    _log.exception("アニメーション壁紙を停止しました")
                    if not cancelled.is_set():
                        problem = self._stopped_message(label, str(exc))
            finally:
                stopped.set()
                try:
                    if session is not None:
                        session.stop()
                finally:
                    ready.set()
                    if problem is not None:
                        self._notify(problem)

        self._effect_stop = stopped
        self._effect_cancelled = cancelled
        self._effect_thread = threading.Thread(target=run, daemon=True)
        self._effect_thread.start()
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
            raise RuntimeError(result.message if result is not None else "アニメーション壁紙を開始できません")
        return True

    @staticmethod
    def _stopped_message(label, reason) -> str:
        return (
            f"{label}の再生が途中で止まりました。\n{reason}\n\n"
            "もう一度始めるには、タスクトレイのアイコンを右クリックして"
            f"「{label}の再生を開始」を選んでください。"
        )

    def _stop_photoframe(self):
        if self._pf_stop is not None:
            self._pf_stop.set()
        self._wait_worker(self._pf_thread)
        self._pf_thread = None
        self._pf_stop = None

    def _start_photoframe(self):
        """フォトフレームの再生を別スレッドで始める。"""
        self._stop_photoframe()
        self._pf_stop = threading.Event()
        stop_event = self._pf_stop
        cfg = self._cfg

        def run():
            _run_photoframe(cfg, stop_event=stop_event)

        self._pf_thread = threading.Thread(target=run, daemon=True)
        self._pf_thread.start()

    def _stop_live(self):
        if self._live is not None:
            self._live.stop()
            self._live = None
        self._wait_worker(self._live_thread)
        self._live_thread = None

    def _restart_live(self):
        """動く壁紙を現在の設定とデスクトップ状態で始し直す。"""
        from .livewall import LiveResult

        self._stop_live()
        started = _start_live(self._cfg)
        if isinstance(started, LiveResult):
            raise RuntimeError(started.message)
        else:
            self._live = started
            # トレイの常駐ではセッションのメッセージループが回らない
            # ため、タイマーの合図を届ける pump を別スレッドで回す。
            self._live_thread = _pump_live(started)

    def rebuild(self):
        # 設定画面だけを別に開いて保存した内容も、ここで反映する。
        new = load_config(self._config_path)
        if new != self._cfg or self._pending_restart is not None:
            self._apply(new)
            return
        mode = self._mode()
        if mode != "static":
            self._stop_all()
            self._start_current()
            return
        # A normal static rebuild need not stop its own watch worker.
        self._stop_live()
        self._stop_photoframe()
        self._stop_effect()
        self._build_static()

    def _build_static(self) -> Path:
        """静止画の壁紙を作って設定し、画像の場所を返す。"""
        with self._build_lock:
            out = build_wallpaper(self._cfg)
            result = _animated_apply(out, self._cfg)
        if result is not None and not result.ok:
            raise RuntimeError(result.message)
        return out

    def _apply(self, cfg) -> str:
        """設定を cfg に入れ替えて壁紙へ反映し、結果の文を返す。

        写真・動画・演出は、止まっていても再生を始める。静止画は 1 回
        作って設定し、監視は動いていたときだけ続ける。前の壁紙が
        まだ止まらないときは _WorkerBusyError を投げ、次の機会
        （再試行・設定画面を閉じたとき・作り直し）に反映できるよう
        _pending_restart を残す。
        """
        self._cfg = cfg
        if self._pending_restart is None:
            self._pending_restart = self.watching
        self._stop_all()
        keep_watching = self._pending_restart
        self._pending_restart = None
        mode = self._mode()
        if mode == "static":
            return self._apply_static(keep_watching)
        confirmed = self._start_current()
        if mode == "effect":
            label = _effect_label(cfg)
            if confirmed:
                return f"設定を保存し、{label}の再生を始めました。"
            return (
                f"設定を保存しました。{label}の再生を準備しています。\n"
                "始められなかったときは、あらためてお知らせします。"
            )
        from .settings import effect_priority_note

        return (
            f"設定を保存し、{self.activity()}を始めました。"
            f"{effect_priority_note(cfg)}"
        )

    def _apply_static(self, keep_watching) -> str:
        baseline = None
        if keep_watching:
            from .watch import snapshot

            baseline = snapshot(ignore=_own_outputs(self._cfg))
        try:
            out = self._build_static()
        finally:
            # 今回作れなくても、次の変化で作り直せるよう監視は続ける。
            if keep_watching:
                self._start_watch(baseline)
        return f"保存して壁紙を作り直し、デスクトップに設定しました: {out}"

    def apply_saved(self) -> str:
        """設定画面で保存した内容を反映し、画面に出す文を返す。"""
        cfg = load_config(self._config_path)
        if active_mode(cfg) == "photo":
            from .photoframe import collect_images

            # 対象が無いと再生はすぐ終わる。始めたとは伝えられない。
            if not collect_images(photoframe_config(cfg)):
                raise RuntimeError(
                    "フォトフレームの対象画像がありません"
                    "（対象フォルダや画像の設定を確認してください）"
                )
        return self._apply(cfg)

    def open_settings(self):
        from .settings import open_settings

        # 設定画面が開いている間も、トレイのメニューは操作できる。
        if self._settings_open:
            raise RuntimeError("設定画面はすでに開いています。")
        self._settings_open = True
        try:
            open_settings(self._config_path, on_saved=self.apply_saved)
        finally:
            self._settings_open = False
        new = load_config(self._config_path)
        if new == self._cfg and self._pending_restart is None:
            return
        try:
            self._apply(new)
        except _WorkerBusyError as exc:
            raise RuntimeError(
                "設定は保存しましたが、壁紙にはまだ反映できていません。\n"
                f"{exc}\n"
                "タスクトレイのメニューの「今すぐ作り直す」で反映できます。"
            ) from exc

    def toggle_watch(self):
        if self.watching:
            self._stop_all()
            self._pending_restart = None
            return
        self._stop_all()
        self._pending_restart = None
        self._start_current()

    def start_saved_effect(self):
        """トレイの起動時に、選んである演出を始める。ほかの壁紙は始めない。"""
        if self._mode() == "effect" and not self.watching:
            self._start_current()

    def _start_current(self):
        """今の設定の壁紙を始める。演出では開始を確かめられたかを返す。"""
        mode = self._mode()
        if mode == "photo":
            return self._start_photoframe()
        if mode == "video":
            return self._restart_live()
        if mode == "effect":
            return self._start_effect()
        return self._start_watch()

    def _start_watch(self, baseline=None):
        """静止画の監視を始める。

        baseline が無ければ、まず今の設定で壁紙を作って設定する。
        作り終えているときは、作る前に取った状態を baseline に渡す。
        """
        from .watch import watch_loop

        self._stop_event = threading.Event()

        cfg = self._cfg
        stop_event = self._stop_event

        build_lock = self._build_lock

        icons = _IconReader()

        def on_change(_snapshot):
            with build_lock:
                if not stop_event.is_set():
                    out = build_wallpaper(cfg, icons=icons)
                    if not stop_event.is_set():
                        _animated_apply(out, cfg)

        def on_error(exc):
            # Keep watching; the last good wallpaper stays on the desktop and
            # the next folder change tries again.
            _log.warning("壁紙を作り直せませんでした: %s", exc)

        options = {} if baseline is None else {"baseline": baseline}

        def run():
            # Apply the current settings right away (e.g. a theme just saved),
            # then follow folder changes.
            if baseline is None:
                try:
                    on_change(None)
                except Exception as exc:
                    on_error(exc)
            icons.latest()
            watch_loop(
                on_change=on_change,
                interval=watch_interval(cfg),
                stop_event=stop_event,
                ignore=_own_outputs(cfg),
                on_error=on_error,
                **options,
            )

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def quit(self):
        """動いている物を止める。止まり切らなくても、終了は妨げない。

        設定画面が開いている間は RuntimeError で断る。設定画面はトレイと
        同じスレッドで動くため、終了の合図を設定画面が受け取ってしまう。
        """
        if self._settings_open:
            raise RuntimeError("設定画面を閉じてから終了してください。")
        self._signal_all()
        effect = self._effect_thread
        if effect is not None:
            # 壁紙の窓は、作ったスレッドにしか片付けられない。
            effect.join(timeout=_QUIT_EFFECT_WAIT)
        for stop in (self._stop_live, self._stop_photoframe,
                     self._stop_static, self._stop_effect):
            try:
                stop()
            except _WorkerBusyError:
                # 残ったスレッドは daemon なので、アプリと一緒に終わる。
                _log.info("停止を待たずに終了します: %s", stop.__name__)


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

    メニューからは「今すぐ作り直す」「設定を開く」「監視の開始／停止」
    「終了」が使える。リアルタイム演出を選んである場合は、起動した
    時点で再生を始める。すでに常駐していれば、その旨を出して
    終了コード 0 で終わる。Windows 以外では対応していない旨が出て
    終了コード 1 で終わる。
    """
    from .tray import single_instance

    with single_instance() as first:
        if not first:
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

    controller = _TrayController(args.config)
    result = run_tray(
        controller.handlers(),
        watching=lambda: controller.watching,
        activity=controller.activity,
        on_ready=controller.start_saved_effect,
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
            _show_message(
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
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("build", help="壁紙画像を作って PNG で保存する")
    sub.add_parser("apply", help="壁紙画像を作ってデスクトップに設定する")
    sub.add_parser(
        "watch",
        help="デスクトップを見張り、変化に合わせて壁紙を更新し続ける",
    )
    sub.add_parser(
        "live",
        help="背景の動画を動く壁紙として再生し続ける (Windows のみ)",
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
