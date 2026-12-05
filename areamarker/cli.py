"""コマンドラインの入り口。

- ``python -m areamarker build``: 走査 → 振り分け → 描画 → PNG 保存
- ``python -m areamarker apply``: build して壁紙に設定
- ``python -m areamarker watch``: デスクトップを見張り続け、変化が
  あったら再生成してフェードアニメーションつきで壁紙に設定する
- ``python -m areamarker settings``: 設定画面を開く
- ``python -m areamarker tray``: タスクトレイに常駐し、メニューから
  作り直し・設定・監視の開始／停止ができるようにする

走査 (scan)・振り分け (areas)・描画 (render)・監視 (watch)・
アニメーション (animate)・位置 (positions)・設定画面 (settings)・
トレイ (tray) は別モジュールが担う。
ここでは共通仕様の関数名で呼び出すだけにする。
"""

from __future__ import annotations

import argparse
import shutil
import threading
from pathlib import Path

from .apply import screen_size, set_wallpaper
from .config import (
    animation_enabled,
    animation_frames,
    color_overrides,
    load_config,
    output_path,
    resolution,
    watch_interval,
)


def _item_field(item, field):
    """物 (Item オブジェクトでも辞書でも) から項目を取り出す。"""
    if isinstance(item, dict):
        return item.get(field)
    return getattr(item, field, None)


def _positioned_groups(items, overrides):
    """アイコンの実際の位置が読めれば、位置に合わせたエリア一覧を返す。

    positions.read_icon_positions が位置を返した場合だけ、走査した物と
    名前で突き合わせて種類を決め、areas_from_positions で近さごとに
    まとめる。色の上書きはエリア名に対してここでも反映する。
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
    return groups


def build_wallpaper(config: dict | None = None) -> Path:
    """壁紙画像を作って保存し、保存先のパスを返す。

    アイコンの実際の位置が読める環境では位置に合わせたエリアを、
    読めなければ種類別のエリアを使う。どちらの場合も、エリア定義の
    色に設定ファイルの色の上書きを反映してから描画へ渡す。
    render_wallpaper が画像オブジェクト (save を持つ) を返した場合は
    ここで設定の出力先へ保存する。パスのような物を返した場合は、
    描画側で保存済みとみなしてそのパスを返す。
    """
    from .areas import DEFAULT_AREAS, group_items
    from .render import render_wallpaper
    from .scan import scan_desktop

    cfg = config if config is not None else load_config()
    items = scan_desktop()
    size = resolution(cfg, screen_size())
    overrides = color_overrides(cfg)
    groups = _positioned_groups(items, overrides)
    if groups is None:
        grouped = group_items(items)
        groups = []
        known = set()
        for area in DEFAULT_AREAS:
            known.add(area.name)
            groups.append(
                {
                    "name": area.name,
                    "color": overrides.get(area.name, area.color),
                    "items": grouped.get(area.name, []),
                }
            )
        for name, members in grouped.items():
            if name not in known:
                groups.append(
                    {
                        "name": name,
                        "color": overrides.get(name),
                        "items": members,
                    }
                )
    image = render_wallpaper(groups, size[0], size[1])
    out = output_path(cfg)
    if hasattr(image, "save"):
        if out.parent != Path(""):
            out.parent.mkdir(parents=True, exist_ok=True)
        image.save(out)
        return out
    return Path(image)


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
    _remember_previous(new_path, previous)
    return results[-1] if results else None


def _cmd_watch(args) -> int:
    """デスクトップを見張り続け、変化に合わせて壁紙を更新する。

    まず現在の状態で壁紙を作ってアニメーションつきで設定し、
    その後は watch_loop に任せて、変化が落ち着くたびに再生成と
    アニメーションつき設定を繰り返す。Ctrl+C で止まる。
    """
    from .watch import watch_loop

    cfg = load_config(args.config)
    interval = watch_interval(cfg)

    out = build_wallpaper(cfg)
    result = _animated_apply(out, cfg)
    print(f"壁紙を設定しました: {out}")
    if result is not None and not result.ok:
        print(result.message)
    print(
        f"デスクトップの変化を監視しています"
        f"（{interval} 秒間隔、Ctrl+C で終了）"
    )

    def on_change(_snapshot):
        updated = build_wallpaper(cfg)
        _animated_apply(updated, cfg)
        print(f"変化を検出して壁紙を更新しました: {updated}")

    try:
        watch_loop(on_change=on_change, interval=interval)
    except KeyboardInterrupt:
        print("監視を止めました")
    return 0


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
    ラベル用の状態を自分で持つため、ここでは実際の開始／停止だけを
    状態に合わせて行う。
    """

    def __init__(self, config_path=None):
        self._config_path = config_path
        self._cfg = load_config(config_path)
        self._stop_event: threading.Event | None = None
        self._thread: threading.Thread | None = None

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

    def rebuild(self):
        out = build_wallpaper(self._cfg)
        _animated_apply(out, self._cfg)

    def open_settings(self):
        from .settings import open_settings

        open_settings(self._config_path)
        # 設定が変わっているかもしれないので読み直す
        self._cfg = load_config(self._config_path)

    def toggle_watch(self):
        if self.watching:
            self._stop_event.set()
            self._thread = None
            self._stop_event = None
            return
        from .watch import watch_loop

        self._stop_event = threading.Event()

        def on_change(_snapshot):
            self.rebuild()

        self._thread = threading.Thread(
            target=watch_loop,
            kwargs={
                "on_change": on_change,
                "interval": watch_interval(self._cfg),
                "stop_event": self._stop_event,
            },
            daemon=True,
        )
        self._thread.start()

    def quit(self):
        if self._stop_event is not None:
            self._stop_event.set()


def _cmd_tray(args) -> int:
    """タスクトレイに常駐する (tray.run_tray)。

    メニューからは「今すぐ作り直す」「設定を開く」「監視の開始／停止」
    「終了」が使える。Windows 以外では対応していない旨が出て
    終了コード 1 で終わる。
    """
    from .tray import run_tray

    controller = _TrayController(args.config)
    result = run_tray(controller.handlers())
    print(result.message)
    return 0 if result.ok else 1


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
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="壁紙画像を作って PNG で保存する")
    sub.add_parser("apply", help="壁紙画像を作ってデスクトップに設定する")
    sub.add_parser(
        "watch",
        help="デスクトップを見張り、変化に合わせて壁紙を更新し続ける",
    )
    sub.add_parser("settings", help="設定画面を開く")
    sub.add_parser(
        "tray",
        help="タスクトレイに常駐する (Windows のみ)",
    )
    args = parser.parse_args(argv)
    if args.command == "build":
        return _cmd_build(args)
    if args.command == "watch":
        return _cmd_watch(args)
    if args.command == "settings":
        return _cmd_settings(args)
    if args.command == "tray":
        return _cmd_tray(args)
    return _cmd_apply(args)
