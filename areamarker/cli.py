"""コマンドラインの入り口。

- ``python -m areamarker build``: 走査 → 振り分け → 描画 → PNG 保存
- ``python -m areamarker apply``: build して壁紙に設定
- ``python -m areamarker watch``: デスクトップを見張り続け、変化が
  あったら再生成してフェードアニメーションつきで壁紙に設定する。
  背景に動画が指定されている場合は、動く壁紙の再生を見張りに連動させる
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
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .apply import screen_size, set_wallpaper
from .config import (
    CONFIG_FILENAME,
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


def _item_field(item, field):
    """物 (Item オブジェクトでも辞書でも) から項目を取り出す。"""
    if isinstance(item, dict):
        return item.get(field)
    return getattr(item, field, None)


def _positioned_groups(items, overrides, cfg=None):
    """アイコンの実際の位置が読めれば、位置に合わせたエリア一覧を返す。

    positions.read_icon_positions が位置を返した場合だけ、走査した物と
    名前で突き合わせて種類を決め、areas_from_positions で近さごとに
    まとめる。色の上書きはエリア名に対してここでも反映する。
    cfg があれば、エリアごとの上書き (areas の color) を colors より
    優先し、各グループに enabled (エリアのオンオフ) を付ける。
    位置が読めない環境 (Windows 以外・読み取り失敗・例外) では
    None を返し、呼び出し側は種類別のエリアに落とす。
    """
    try:
        from .positions import areas_from_positions, read_icon_positions

        positions = read_icon_positions()
    except Exception:
        return None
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
    groups = areas_from_positions(entries)
    for group in groups:
        if group.get("name") in overrides:
            group["color"] = overrides[group["name"]]
        if cfg is not None:
            entry = area_overrides(cfg).get(group.get("name"), {})
            if entry.get("color"):
                group["color"] = entry["color"]
            group["enabled"] = area_enabled(cfg, group.get("name"))
    return groups


def _current_groups(cfg: dict) -> list:
    """現在のデスクトップ状態からエリア一覧を作る (描画はしない)。

    アイコンの実際の位置が読める環境では位置に合わせたエリアを、
    読めなければ種類別のエリアを使う。どちらの場合も、エリア定義の
    色に設定ファイルの色の上書き (colors、次いで areas の color) を
    反映し、各グループに enabled (エリアのオンオフ) を付ける。
    """
    from .areas import DEFAULT_AREAS, group_items
    from .scan import scan_desktop

    items = scan_desktop()
    overrides = color_overrides(cfg)
    groups = _positioned_groups(items, overrides, cfg)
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
    groups = _current_groups(cfg)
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


class _VideoWallpaperWorker:
    """Own a Windows video window and all its native operations on one thread."""

    def __init__(self, cfg, config_path):
        self.stopped = threading.Event()
        self.ready = threading.Event()
        self.result = None
        self.error = None
        self.thread = threading.Thread(
            target=self._run, args=(cfg, config_path), daemon=True,
        )

    def _run(self, cfg, config_path):
        from .livewall import LiveWallpaper, LiveResult

        session = None
        try:
            session = LiveWallpaper(
                background_video(cfg),
                groups=_current_groups(cfg),
                config=_style_config(cfg),
                stop_event=self.stopped,
                **_live_widget_args(cfg, config_path),
            )
            if self.stopped.is_set():
                return
            self.result = session.start()
            if self.result.ok and not self.stopped.is_set():
                self.ready.set()
                session.pump_messages()
        except Exception as exc:
            if self.ready.is_set():
                self.error = str(exc) or type(exc).__name__
                import logging
                logging.getLogger(__name__).exception("動画壁紙を停止しました")
            else:
                self.result = LiveResult(False, str(exc) or type(exc).__name__)
        finally:
            try:
                if session is not None:
                    session.stop()
            except Exception as exc:
                self.error = str(exc) or type(exc).__name__
                import logging
                logging.getLogger(__name__).exception("動画壁紙を片付けられませんでした")
            finally:
                self.ready.set()

    def start(self):
        self.thread.start()
        try:
            self.ready.wait()  # ffmpeg startup can take longer than a UI-frame budget.
        except BaseException:
            self.stopped.set()
            raise
        if self.result is None or not self.result.ok:
            message = self.result.message if self.result is not None else "動画壁紙を開始できません"
            raise RuntimeError(message)
        if self.error is not None:
            raise RuntimeError(self.error)

    def stop(self):
        # Never call LiveWallpaper.stop() from the caller: it destroys the HWND.
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join(timeout=4)
            if self.thread.is_alive():
                raise RuntimeError("前の動画壁紙を停止中です。少し待って再試行してください")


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

    live = None
    if background_video(cfg) is not None:
        live = _VideoWallpaperWorker(cfg, args.config)
        try:
            live.start()
        except RuntimeError as exc:
            # Do not switch while the native worker still owns a window.
            live.stop()
            live = None
            print(f"動く壁紙は始められませんでした: {exc}")
            print("静止画の監視に切り替えます")
        else:
            print("動く壁紙の再生を始めました")

    def refresh_static(success_message):
        out = build_wallpaper(cfg)
        result = _animated_apply(out, cfg)
        if result is not None and result.ok:
            print(f"{success_message}: {out}")
        else:
            detail = result.message if result is not None else "適用結果がありません"
            print(f"壁紙を設定できませんでした: {detail}")

    if live is None:
        refresh_static("壁紙を設定しました")
    print(
        f"デスクトップの変化を監視しています"
        f"（{interval} 秒間隔、Ctrl+C で終了）"
    )

    def on_change(_snapshot):
        nonlocal live
        if live is not None:
            live.stop()
            live = _VideoWallpaperWorker(cfg, args.config)
            try:
                live.start()
            except RuntimeError as exc:
                live.stop()
                live = None
                print(f"動く壁紙を始し直せませんでした: {exc}")
                refresh_static("静止画の壁紙に切り替えました")
            else:
                print("変化を検出して動く壁紙を作り直しました")
            return
        refresh_static("変化を検出して壁紙を更新しました")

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
        groups=_current_groups(cfg),
        config=_style_config(cfg),
        **_live_widget_args(cfg, args.config),
    )
    print(f"動く壁紙を再生します: {video}（Ctrl+C で終了）")
    result = session.run()
    print(result.message)
    return 0 if result.ok else 1


def _effect_session(cfg, config_path, effect, stop_event=None):
    from .livewall import LiveWallpaper

    from .watch import snapshot

    style = _style_config(cfg)
    style["animated_effect"] = effect
    last_snapshot = None

    def read_changed_groups():
        nonlocal last_snapshot
        # Take the snapshot first so changes while grouping are detected next time.
        current = snapshot()
        if current == last_snapshot:
            return None
        groups = _current_groups(cfg)
        last_snapshot = current
        return groups

    return LiveWallpaper(
        None, groups=_current_groups(cfg), config=style, stop_event=stop_event,
        effect_group_reader=read_changed_groups, effect_group_interval=watch_interval(cfg),
        **_live_widget_args(cfg, config_path),
    )


def _cmd_effect(args) -> int:
    """通常の動画・写真設定を変更せず、明示的にエフェクトを再生する。"""
    cfg = load_config(args.config)
    effect = args.style if args.style is not None else cfg.get("animated_effect", "off")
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
    """

    def __init__(self, config_path=None):
        self._config_path = config_path
        self._cfg = load_config(config_path)
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._live: _VideoWallpaperWorker | None = None
        self._pf_stop: threading.Event | None = None
        self._pf_thread: threading.Thread | None = None
        self._effect_stop: threading.Event | None = None
        self._effect_thread: threading.Thread | None = None
        # Set while a settings change still has to be applied (the stop of the
        # old wallpaper failed). Holds whether it should be running after.
        self._pending_restart: bool | None = None
        # One static build at a time (tray "rebuild" vs. the watch thread).
        self._build_lock = threading.Lock()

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
        if self._live is not None and self._live.thread.is_alive():
            return True
        if self._pf_thread is not None and self._pf_thread.is_alive():
            return True
        return any(t is not None and t.is_alive() for t in (
            self._thread, self._effect_thread,
        ))

    def _mode(self):
        if photoframe_enabled(self._cfg):
            return "photo"
        if background_video(self._cfg) is not None:
            return "video"
        if self._cfg.get("animated_effect") in ("bubble", "jelly"):
            return "effect"
        return "static"

    @staticmethod
    def _wait_worker(thread):
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
            if thread.is_alive():
                raise RuntimeError("前の壁紙処理を停止中です。少し待って再試行してください")

    def _stop_static(self):
        if self._stop_event is not None:
            self._stop_event.set()
        self._wait_worker(self._thread)
        self._thread = None
        self._stop_event = None

    def _stop_all(self):
        # Send all stop signals before waiting on whichever backend was active.
        if self._stop_event is not None:
            self._stop_event.set()
        if self._pf_stop is not None:
            self._pf_stop.set()
        if self._effect_stop is not None:
            self._effect_stop.set()
        if self._live is not None:
            self._live.stopped.set()
        self._stop_live()
        self._stop_photoframe()
        self._stop_static()
        self._stop_effect()

    def _stop_effect(self):
        if self._effect_stop is not None:
            self._effect_stop.set()
        self._wait_worker(self._effect_thread)
        self._effect_thread = None
        self._effect_stop = None

    def _start_effect(self):
        # Create, pump and destroy the WorkerW child on the same OS thread.
        from .livewall import LiveResult

        self._stop_effect()
        stopped, ready, timed_out = threading.Event(), threading.Event(), threading.Event()
        cfg, path = self._cfg, self._config_path
        result = None

        def run():
            nonlocal result
            session = None
            try:
                session = _effect_session(cfg, path, cfg["animated_effect"], stopped)
                if not stopped.is_set():
                    result = session.start()
                if timed_out.is_set() and result is not None and not result.ok:
                    # The tray already returned; leave a record of why.
                    import logging
                    logging.getLogger(__name__).warning(
                        "アニメーション壁紙を開始できません: %s", result.message)
                ready.set()
                if result is not None and result.ok and not stopped.is_set():
                    session.pump_messages()
            except Exception as exc:
                if not ready.is_set():
                    result = LiveResult(False, str(exc))
                    import logging
                    logging.getLogger(__name__).warning("アニメーション壁紙を開始できません: %s", exc)
                else:
                    import logging
                    logging.getLogger(__name__).exception("アニメーション壁紙を停止しました")
            finally:
                if session is not None:
                    session.stop()
                ready.set()

        self._effect_stop = stopped
        self._effect_thread = threading.Thread(target=run, daemon=True)
        self._effect_thread.start()
        if not ready.wait(1):
            timed_out.set()
            # Slow desktop discovery is normal on some PCs. Leave the worker
            # running: it starts drawing when ready, or cleans up and logs if
            # start fails. The tray stays responsive and can still stop it.
            return
        if result is None or not result.ok:
            raise RuntimeError(result.message if result is not None else "アニメーション壁紙を開始できません")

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

    def _restart_live(self):
        """動く壁紙を現在の設定とデスクトップ状態で始し直す。"""
        self._stop_live()
        self._live = _VideoWallpaperWorker(self._cfg, self._config_path)
        try:
            self._live.start()
        except RuntimeError:
            # Retain this worker until it has released its native window.
            if not self._live.thread.is_alive():
                self._live = None
            raise

    def rebuild(self):
        mode = self._mode()
        if mode != "static":
            self._stop_all()
            self._pending_restart = None
            self._start_current()
            return
        # A normal static rebuild need not stop its own watch worker.
        self._stop_live()
        self._stop_photoframe()
        self._stop_effect()
        with self._build_lock:
            out = build_wallpaper(self._cfg)
            _animated_apply(out, self._cfg)

    def open_settings(self):
        from .settings import open_settings

        old = self._cfg
        was_running = self.watching
        open_settings(self._config_path)
        new = load_config(self._config_path)
        if old == new and self._pending_restart is None:
            return
        self._cfg = new
        if self._pending_restart is None:
            self._pending_restart = was_running
        self._stop_all()
        should_run = self._pending_restart
        self._pending_restart = None
        if should_run:
            self._start_current()

    def toggle_watch(self):
        if self.watching:
            self._stop_all()
            self._pending_restart = None
            return
        self._stop_all()
        self._pending_restart = None
        self._start_current()

    def _start_current(self):
        mode = self._mode()
        if mode == "photo":
            self._start_photoframe()
            return
        if mode == "video":
            self._restart_live()
            return
        if mode == "effect":
            self._start_effect()
            return
        from .watch import watch_loop

        self._stop_event = threading.Event()

        cfg = self._cfg
        stop_event = self._stop_event

        build_lock = self._build_lock

        def on_change(_snapshot):
            with build_lock:
                if not stop_event.is_set():
                    out = build_wallpaper(cfg)
                    if not stop_event.is_set():
                        _animated_apply(out, cfg)

        def on_error(exc):
            # Keep watching; the last good wallpaper stays on the desktop and
            # the next folder change tries again.
            import logging
            logging.getLogger(__name__).warning("壁紙を作り直せませんでした: %s", exc)

        def run():
            # Apply the current settings right away (e.g. a theme just saved),
            # then follow folder changes.
            try:
                on_change(None)
            except Exception as exc:
                on_error(exc)
            watch_loop(
                on_change=on_change,
                interval=watch_interval(cfg),
                stop_event=stop_event,
                ignore=_own_outputs(cfg),
                on_error=on_error,
            )

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def quit(self):
        self._stop_all()


def _cmd_tray(args) -> int:
    """タスクトレイに常駐する (tray.run_tray)。

    メニューからは「今すぐ作り直す」「設定を開く」「監視の開始／停止」
    「終了」が使える。Windows 以外では対応していない旨が出て
    終了コード 1 で終わる。
    """
    from .tray import run_tray

    controller = _TrayController(args.config)
    result = run_tray(controller.handlers(), watching=lambda: controller.watching)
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
