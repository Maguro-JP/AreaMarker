"""コマンドラインの入り口。

- ``python -m areamarker build``: 走査 → 振り分け → 描画 → PNG 保存
- ``python -m areamarker apply``: build して壁紙に設定
- ``python -m areamarker watch``: デスクトップを見張り続け、変化が
  あったら再生成してフェードアニメーションつきで壁紙に設定する

走査 (scan)・振り分け (areas)・描画 (render)・監視 (watch)・
アニメーション (animate) は別モジュールが担う。
ここでは共通仕様の関数名で呼び出すだけにする。
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from .apply import screen_size, set_wallpaper
from .config import (
    animation_frames,
    color_overrides,
    load_config,
    output_path,
    resolution,
    watch_interval,
)


def build_wallpaper(config: dict | None = None) -> Path:
    """壁紙画像を作って保存し、保存先のパスを返す。

    振り分け結果 (エリア名 -> 物の一覧) にエリア定義の色を付け、
    設定ファイルの色の上書きを反映してから描画へ渡す。
    render_wallpaper が画像オブジェクト (save を持つ) を返した場合は
    ここで設定の出力先へ保存する。パスのような物を返した場合は、
    描画側で保存済みとみなしてそのパスを返す。
    """
    from .areas import DEFAULT_AREAS, group_items
    from .render import render_wallpaper
    from .scan import scan_desktop

    cfg = config if config is not None else load_config()
    items = scan_desktop()
    grouped = group_items(items)
    size = resolution(cfg, screen_size())
    overrides = color_overrides(cfg)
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


def _animated_apply(new_path, cfg):
    """新しい壁紙をフェードアニメーションつきで設定する。

    前回の壁紙のコピー（出力先と同じフォルダの <名前>-previous.png）が
    残っていればそこからフェードし、無ければ黒からフェードする。
    適用できたら、今回の壁紙を次回のフェード元としてコピーしておく。
    返り値は最後に呼んだ set_wallpaper の結果（ApplyResult）。
    """
    from .animate import apply_animated

    new_path = Path(new_path)
    frames_dir = new_path.parent / (new_path.stem + "-frames")
    previous = new_path.parent / (new_path.stem + "-previous.png")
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
    try:
        shutil.copyfile(new_path, previous)
    except OSError:
        pass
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
    args = parser.parse_args(argv)
    if args.command == "build":
        return _cmd_build(args)
    if args.command == "watch":
        return _cmd_watch(args)
    return _cmd_apply(args)
