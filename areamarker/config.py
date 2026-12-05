"""設定ファイル areamarker.json の読み込み。

ファイルが無ければ既定値を使う。持てる上書きは次の通り。

- width / height: 出力解像度の上書き（どちらも正の整数。無ければ画面サイズ）
- output: 出力先 PNG のパス
- colors: エリア名 -> 色 ("#RRGGBB") の上書き
- watch_interval: watch コマンドがデスクトップを見張る間隔（秒、正の数）
- animation_frames: 壁紙が切り替わるときのフェードのフレーム数（2 以上の整数）
- animation_enabled: フェードアニメーションを使うかどうか（真偽値、既定は有効）
"""

from __future__ import annotations

import json
from pathlib import Path

CONFIG_FILENAME = "areamarker.json"
DEFAULT_OUTPUT = "areamarker-wallpaper.png"
DEFAULT_WATCH_INTERVAL = 1.0
DEFAULT_ANIMATION_FRAMES = 12
DEFAULT_ANIMATION_ENABLED = True


def default_config() -> dict:
    """既定の設定を新しい dict で返す。"""
    return {
        "width": None,
        "height": None,
        "output": DEFAULT_OUTPUT,
        "colors": {},
        "watch_interval": DEFAULT_WATCH_INTERVAL,
        "animation_frames": DEFAULT_ANIMATION_FRAMES,
        "animation_enabled": DEFAULT_ANIMATION_ENABLED,
    }


def _positive_int(value):
    """正の整数ならその値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None


def _positive_number(value):
    """正の数なら float にした値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def load_config(path=None) -> dict:
    """設定を読み込む。

    path が無ければカレントディレクトリの areamarker.json を探す。
    ファイルが無ければ既定値を返す。JSON が壊れている場合は
    ValueError を投げる（黙って既定値にすると利用者が気付けないため）。
    """
    cfg = default_config()
    if path is not None:
        config_path = Path(path)
    else:
        config_path = Path.cwd() / CONFIG_FILENAME
    if not config_path.is_file():
        return cfg
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"設定ファイルが壊れています: {config_path}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"設定ファイルは JSON オブジェクトにしてください: {config_path}"
        )
    cfg["width"] = _positive_int(data.get("width"))
    cfg["height"] = _positive_int(data.get("height"))
    output = data.get("output")
    if isinstance(output, str) and output:
        cfg["output"] = output
    colors = data.get("colors")
    if isinstance(colors, dict):
        cfg["colors"] = {
            str(name): str(color)
            for name, color in colors.items()
            if isinstance(color, str)
        }
    interval = _positive_number(data.get("watch_interval"))
    if interval is not None:
        cfg["watch_interval"] = interval
    frames = _positive_int(data.get("animation_frames"))
    if frames is not None and frames >= 2:
        cfg["animation_frames"] = frames
    enabled = data.get("animation_enabled")
    if isinstance(enabled, bool):
        cfg["animation_enabled"] = enabled
    return cfg


def resolution(cfg: dict, fallback: tuple[int, int]) -> tuple[int, int]:
    """設定の解像度上書きと fallback から最終的な (幅, 高さ) を決める。"""
    width = _positive_int(cfg.get("width")) or fallback[0]
    height = _positive_int(cfg.get("height")) or fallback[1]
    return (width, height)


def output_path(cfg: dict) -> Path:
    """設定から出力先のパスを取り出す。"""
    output = cfg.get("output")
    if isinstance(output, str) and output:
        return Path(output)
    return Path(DEFAULT_OUTPUT)


def color_overrides(cfg: dict) -> dict:
    """設定からエリアの色の上書きを取り出す。"""
    colors = cfg.get("colors")
    if isinstance(colors, dict):
        return dict(colors)
    return {}


def watch_interval(cfg: dict) -> float:
    """設定から watch の見張り間隔（秒）を取り出す。"""
    value = _positive_number(cfg.get("watch_interval"))
    if value is None:
        return DEFAULT_WATCH_INTERVAL
    return value


def animation_frames(cfg: dict) -> int:
    """設定からフェードのフレーム数を取り出す（2 未満は既定値）。"""
    value = _positive_int(cfg.get("animation_frames"))
    if value is None or value < 2:
        return DEFAULT_ANIMATION_FRAMES
    return value


def animation_enabled(cfg: dict) -> bool:
    """設定からフェードアニメーションの有効／無効を取り出す。

    真偽値で無い値や未設定の場合は既定（有効）に倒す。
    """
    value = cfg.get("animation_enabled")
    if isinstance(value, bool):
        return value
    return DEFAULT_ANIMATION_ENABLED
