"""設定ファイル areamarker.json の読み込み。

ファイルが無ければ既定値を使う。持てる上書きは次の通り。

- width / height: 出力解像度の上書き（どちらも正の整数。無ければ画面サイズ）
- output: 出力先 PNG のパス
- colors: エリア名 -> 色 ("#RRGGBB") の上書き
- watch_interval: watch コマンドがデスクトップを見張る間隔（秒、正の数）
- animation_frames: 壁紙が切り替わるときのフェードのフレーム数（2 以上の整数）
- animation_enabled: フェードアニメーションを使うかどうか（真偽値、既定は有効）
- animated_effect: リアルタイム演出（"off" / "bubble" = 泡 /
  "jelly" = ゼリー、既定は "off"）
- bubble_shape: 泡の形。"round" = エリア 1 つを 1 つの円で包む /
  "each" = アイコンを 1 個ずつ丸い泡で包む。既定は "round"
- corner_shape: 動かない枠の角。"square" = 角張った四角 / "round" = 角の丸い
  四角。既定は "square"
- jelly_firmness: ゼリーの硬さ（0〜100）。小さいほど柔らかく、大きく、
  ゆっくり揺れる。既定は 50
- click_effect: デスクトップで右クリックした泡を割り、ゼリーを揺らすか。
  既定は True
- background: 背景の指定。画像のパスならエリアの後ろに敷き、動画の
  拡張子（.mp4 等）のパスなら動画の背景として扱う。無ければ、デスクトップの
  表示では利用者の Windows の壁紙、build / apply の画像では濃い単色になる
- video_fps: 動画の背景を 1 秒に描く枚数の上限（正の数。無ければ動画のまま）
- name_enabled: エリアの名前を描くかどうか（真偽値、既定オン）
- items_enabled: エリアの中身の一覧を描くかどうか（真偽値、既定オン）。
  どちらもウィジェットの文字には影響しない
- text_enabled: 1.2.0 までのキー。上の 2 つが無いときに、両方の値として使う
- monitors: モニターごとの内容。モニターの id（monitors.Monitor.id）->
  {"mode": MONITOR_MODES のどれか, "background": 画像か動画のパスか null}。
  無いモニターと "inherit" は、全体の設定に従う。詳細は monitor_content
- area_opacity: エリアの塗りの不透明度（0〜100、既定 22 = 従来の
  fill_alpha 56/255 相当）
- fill_enabled: エリアの塗りのオンオフ（真偽値、既定オン）
- border_enabled: 枠のオンオフ（真偽値、既定オン）
- border_color: 枠の色 "#RRGGBB"（無ければエリアごとの色を使う）
- border_width: 枠の太さ（正の整数、既定 3）
- border_opacity: 枠の不透明度（0〜100、既定 78 = 従来の
  outline_alpha 200/255 相当）
- areas: エリア名 -> {"enabled": 真偽値, "color": "#RRGGBB"} の上書き。
  enabled が false のエリアは描かない
- grouping: アイコンのまとめ方の節（unit / horizontal / vertical / diagonal /
  gap / singles / clear / together / padding。詳細は grouping モジュール）
- groups: 登録したグループの並び（name / color / enabled / items）
- photoframe: フォトフレーム設定の節（enabled / source_folder / images /
  order / interval / transition / transition_seconds / fit / per_image。
  詳細は photoframe モジュール）
- widgets: ウィジェットの節（id / type / enabled / area / rect /
  interval / options を持つ dict の並び。type は組み込み種別
  （clock / calendar / sysinfo / memo）または "plugin:<名前>"。
  詳細は widgets モジュール）
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .grouping import normalize_grouping, normalize_groups
from .photoframe import default_photoframe, normalize_photoframe

CONFIG_FILENAME = "areamarker.json"
DEFAULT_OUTPUT = "areamarker-wallpaper.png"
DEFAULT_WATCH_INTERVAL = 1.0
DEFAULT_ANIMATION_FRAMES = 12
DEFAULT_ANIMATION_ENABLED = True
DEFAULT_AREA_OPACITY = 22
DEFAULT_BORDER_WIDTH = 3
DEFAULT_BORDER_OPACITY = 78

#: リアルタイム演出として選べる値（off は演出なし）
ANIMATED_EFFECTS = ("off", "bubble", "jelly")

#: 泡の形として選べる値。先頭が既定。
BUBBLE_SHAPES = ("round", "each")

#: 動かない枠の角として選べる値。先頭が既定。
CORNER_SHAPES = ("square", "round")

#: ゼリーの硬さ（0〜100）の既定値
DEFAULT_JELLY_FIRMNESS = 50

#: モニターごとに選べる内容。inherit は全体の設定に従い、areas は動かない
#: エリア、off は何も描かずに利用者の壁紙をそのまま見せる。
MONITOR_MODES = ("inherit", "areas", "bubble", "jelly", "video", "photo", "off")

#: 背景として動画とみなす拡張子（video.VIDEO_EXTENSIONS と揃える）
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")


def _default_widgets() -> list:
    """widgets モジュールの既定値を返す（遅延 import）。

    widgets モジュールは別担当の新規モジュールなので、import は
    使う時点まで遅らせる（photoframe と違い、このモジュールが
    無い状態でも config 自体は import できるようにするため）。
    """
    from .widgets import default_widgets

    return default_widgets()


def _normalize_widgets(raw) -> list:
    """widgets モジュールの正規化でウィジェットの並びを整える
    （遅延 import）。"""
    from .widgets import normalize_widgets

    return normalize_widgets(raw)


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
        "animated_effect": "off",
        "bubble_shape": BUBBLE_SHAPES[0],
        "corner_shape": CORNER_SHAPES[0],
        "jelly_firmness": DEFAULT_JELLY_FIRMNESS,
        "click_effect": True,
        "background": None,
        "video_fps": None,
        "name_enabled": True,
        "items_enabled": True,
        "text_enabled": True,
        "monitors": {},
        "area_opacity": DEFAULT_AREA_OPACITY,
        "fill_enabled": True,
        "border_enabled": True,
        "border_color": None,
        "border_width": DEFAULT_BORDER_WIDTH,
        "border_opacity": DEFAULT_BORDER_OPACITY,
        "areas": {},
        "grouping": normalize_grouping(None),
        "groups": [],
        "photoframe": default_photoframe(),
        "widgets": _default_widgets(),
    }


def _positive_int(value):
    """正の整数ならその値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None


def _percent(value):
    """0〜100 の数なら int に丸めた値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 0 <= value <= 100:
        return int(round(value))
    return None


def _bool_value(value):
    """真偽値ならその値、それ以外は None。"""
    if isinstance(value, bool):
        return value
    return None


def _area_overrides(data):
    """areas の上書きを取り出す。

    エリア名 -> {"enabled": 真偽値, "color": 文字列} の形だけを残す。
    """
    areas = data.get("areas")
    result = {}
    if not isinstance(areas, dict):
        return result
    for name, spec in areas.items():
        if not isinstance(spec, dict):
            continue
        entry = {}
        enabled = _bool_value(spec.get("enabled"))
        if enabled is not None:
            entry["enabled"] = enabled
        color = spec.get("color")
        if isinstance(color, str) and color:
            entry["color"] = color
        if entry:
            result[str(name)] = entry
    return result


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
    cfg["animated_effect"] = animated_effect(data)
    cfg["bubble_shape"] = bubble_shape(data)
    cfg["corner_shape"] = corner_shape(data)
    cfg["jelly_firmness"] = jelly_firmness(data)
    cfg["click_effect"] = click_effect(data)
    background = data.get("background")
    if isinstance(background, str) and background:
        cfg["background"] = background
    video_fps_value = _positive_number(data.get("video_fps"))
    if video_fps_value is not None:
        cfg["video_fps"] = video_fps_value
    cfg["name_enabled"] = name_enabled(data)
    cfg["items_enabled"] = items_enabled(data)
    cfg["text_enabled"] = text_enabled(data)
    cfg["monitors"] = monitors_config(data)
    opacity = _percent(data.get("area_opacity"))
    if opacity is not None:
        cfg["area_opacity"] = opacity
    fill = _bool_value(data.get("fill_enabled"))
    if fill is not None:
        cfg["fill_enabled"] = fill
    border = _bool_value(data.get("border_enabled"))
    if border is not None:
        cfg["border_enabled"] = border
    border_color = data.get("border_color")
    if isinstance(border_color, str) and border_color:
        cfg["border_color"] = border_color
    border_width = _positive_int(data.get("border_width"))
    if border_width is not None:
        cfg["border_width"] = border_width
    border_opacity = _percent(data.get("border_opacity"))
    if border_opacity is not None:
        cfg["border_opacity"] = border_opacity
    cfg["areas"] = _area_overrides(data)
    cfg["grouping"] = normalize_grouping(data.get("grouping"))
    cfg["groups"] = normalize_groups(data.get("groups"))
    cfg["photoframe"] = normalize_photoframe(data.get("photoframe"))
    cfg["widgets"] = _normalize_widgets(data.get("widgets"))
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


def animated_effect(cfg: dict) -> str:
    """設定からリアルタイム演出の種類を取り出す。

    知らない値や未設定の場合は "off"（演出なし）に倒す。
    """
    value = cfg.get("animated_effect")
    if isinstance(value, str) and value in ANIMATED_EFFECTS:
        return value
    return "off"


def bubble_shape(cfg: dict) -> str:
    """設定から泡の形を取り出す。知らない値や未設定の場合は既定に倒す。"""
    value = cfg.get("bubble_shape")
    if isinstance(value, str) and value in BUBBLE_SHAPES:
        return value
    return BUBBLE_SHAPES[0]


def jelly_firmness(cfg: dict) -> int:
    """設定から、ゼリーの硬さを取り出す。正しくない値や未設定なら既定に倒す。"""
    value = cfg.get("jelly_firmness")
    if isinstance(value, int) and not isinstance(value, bool) \
            and 0 <= value <= 100:
        return value
    return DEFAULT_JELLY_FIRMNESS


def click_effect(cfg: dict) -> bool:
    """右クリックで泡を割り、ゼリーを揺らすか。未設定なら True。"""
    value = cfg.get("click_effect")
    return value if isinstance(value, bool) else True


def corner_shape(cfg: dict) -> str:
    """設定から、動かない枠の角を取り出す。知らない値や未設定なら既定に倒す。"""
    value = cfg.get("corner_shape")
    if isinstance(value, str) and value in CORNER_SHAPES:
        return value
    return CORNER_SHAPES[0]


def background(cfg: dict):
    """設定から背景の指定（文字列）を取り出す。無ければ None。"""
    value = cfg.get("background")
    if isinstance(value, str) and value:
        return value
    return None


def background_video(cfg: dict):
    """背景の指定が動画ファイルならそのパス、そうでなければ None。

    background に .mp4 等の動画の拡張子を持つファイルが指定されて
    いるときだけ動画の背景として扱う。画像ファイルは None
    （描画側の担当）。
    """
    value = background(cfg)
    if value is not None and value.lower().endswith(VIDEO_EXTENSIONS):
        return value
    return None


def video_fps(cfg: dict) -> float | None:
    """動画を 1 秒に描く枚数の上限。None なら動画そのままの速さ。"""
    return _positive_number(cfg.get("video_fps"))


def _text_switch(cfg: dict, key: str) -> bool:
    """key の値。無ければ 1.2.0 までの text_enabled、それも無ければオン。"""
    for name in (key, "text_enabled"):
        value = _bool_value(cfg.get(name))
        if value is not None:
            return value
    return True


def name_enabled(cfg: dict) -> bool:
    """エリアの名前を描くかどうか（既定オン）。"""
    return _text_switch(cfg, "name_enabled")


def items_enabled(cfg: dict) -> bool:
    """エリアの中身の一覧を描くかどうか（既定オン）。"""
    return _text_switch(cfg, "items_enabled")


def text_enabled(cfg: dict) -> bool:
    """名前と一覧の、どちらかでも描くか。"""
    return name_enabled(cfg) or items_enabled(cfg)


def monitors_config(cfg: dict) -> dict:
    """モニターごとの内容を {id: {"mode", "background"}} で取り出す。

    知らない mode は "inherit" に倒す。つながっていないモニターの分も残す。
    """
    monitors = cfg.get("monitors")
    result = {}
    if not isinstance(monitors, dict):
        return result
    for name, spec in monitors.items():
        if not isinstance(spec, dict):
            continue
        mode, path = spec.get("mode"), spec.get("background")
        result[str(name)] = {
            "mode": mode if mode in MONITOR_MODES else "inherit",
            "background": path if isinstance(path, str) and path else None,
        }
    return result


def monitor_key(monitors: dict, monitor) -> str:
    """monitors 節の中で、monitor（monitors.Monitor）を表すキー。

    id と、つなぎ口の名前（\\\\.\\DISPLAY1 の形）のどちらで書いてあっても
    見つける。まだ無ければ、新しく書くときに使う id を返す。
    """
    wanted = {monitor.id.casefold(), monitor.device.casefold()} - {""}
    return next((name for name in monitors if name.casefold() in wanted),
                monitor.id)


def background_path(cfg: dict) -> Path | None:
    """設定から背景画像のパスを取り出す（無ければ None）。"""
    background = cfg.get("background")
    if isinstance(background, str) and background:
        return Path(background)
    return None


def area_opacity(cfg: dict) -> int:
    """設定からエリアの塗りの不透明度（0〜100）を取り出す。"""
    value = _percent(cfg.get("area_opacity"))
    if value is None:
        return DEFAULT_AREA_OPACITY
    return value


def fill_enabled(cfg: dict) -> bool:
    """設定からエリアの塗りのオンオフを取り出す（既定オン）。"""
    value = _bool_value(cfg.get("fill_enabled"))
    return True if value is None else value


def border_enabled(cfg: dict) -> bool:
    """設定から枠のオンオフを取り出す（既定オン）。"""
    value = _bool_value(cfg.get("border_enabled"))
    return True if value is None else value


def border_color(cfg: dict) -> str | None:
    """設定から枠の色を取り出す（無ければ None = エリアの色を使う）。"""
    color = cfg.get("border_color")
    if isinstance(color, str) and color:
        return color
    return None


def border_width(cfg: dict) -> int:
    """設定から枠の太さを取り出す。"""
    value = _positive_int(cfg.get("border_width"))
    if value is None:
        return DEFAULT_BORDER_WIDTH
    return value


def border_opacity(cfg: dict) -> int:
    """設定から枠の不透明度（0〜100）を取り出す。"""
    value = _percent(cfg.get("border_opacity"))
    if value is None:
        return DEFAULT_BORDER_OPACITY
    return value


def area_overrides(cfg: dict) -> dict:
    """設定からエリアごとの上書き（エリア名 -> 上書き dict）を取り出す。"""
    areas = cfg.get("areas")
    if isinstance(areas, dict):
        return {str(name): dict(spec) for name, spec in areas.items()
                if isinstance(spec, dict)}
    return {}


def area_enabled(cfg: dict, name: str) -> bool:
    """エリアが有効かどうか。上書きで enabled=false のときだけ無効。"""
    spec = area_overrides(cfg).get(str(name))
    if isinstance(spec, dict):
        enabled = _bool_value(spec.get("enabled"))
        if enabled is not None:
            return enabled
    return True


def hidden_areas(cfg: dict) -> set:
    """設定でオフにしたエリアの名前。"""
    return {name for name in area_overrides(cfg) if not area_enabled(cfg, name)}


def photoframe_config(cfg: dict) -> dict:
    """設定からフォトフレームの節を取り出し、正規化して返す。"""
    return normalize_photoframe(cfg.get("photoframe"))


def photoframe_enabled(cfg: dict) -> bool:
    """フォトフレームが有効かどうかを返す。"""
    return bool(photoframe_config(cfg)["enabled"])


def active_mode(cfg: dict) -> str:
    """この設定で実際に動く壁紙の種類を返す。

    同時に有効なときは、フォトフレーム ("photo")、動画の背景 ("video")、
    リアルタイム演出 ("effect") の順に優先する。どれも無ければ "static"。
    """
    if photoframe_enabled(cfg):
        return "photo"
    if background_video(cfg) is not None:
        return "video"
    if animated_effect(cfg) != "off":
        return "effect"
    return "static"


@dataclass(frozen=True)
class MonitorContent:
    """モニター 1 台に出す物。

    look はエリアの見た目（"still" / "bubble" / "jelly"）で、None なら何も
    描かない。background はエリアの後ろに敷く物（"wallpaper" = 利用者の
    Windows の壁紙 / "image" / "video" / "photo"）、path はその画像か動画。
    """

    look: str | None
    background: str = "wallpaper"
    path: str | None = None


def monitor_content(cfg: dict, monitor) -> MonitorContent:
    """設定から、monitor（monitors.Monitor）に出す物を決める。

    全体の設定に従うモニターでは active_mode の優先順位を守る。モニターに
    background が無ければ利用者の壁紙を敷く。"video" で無いときだけは、
    全体の設定の動画を使う。
    """
    monitors = monitors_config(cfg)
    entry = monitors.get(monitor_key(monitors, monitor))
    if entry is None or entry["mode"] == "inherit":
        path = background(cfg)
        mode = active_mode(cfg)
        look = animated_effect(cfg) if mode == "effect" else "still"
    else:
        mode, path = entry["mode"], entry["background"]
        if mode == "off":
            return MonitorContent(None)
        look = mode if mode in ANIMATED_EFFECTS else "still"
        if mode == "video" and path is None:
            path = background_video(cfg)
    if mode == "photo":
        return MonitorContent(look, "photo")
    if path is None:
        return MonitorContent(look)
    kind = "video" if background_video({"background": path}) else "image"
    return MonitorContent(look, kind, path)


def widgets_config(cfg: dict) -> list:
    """設定からウィジェットの節を取り出し、正規化して返す。

    戻り値は {"id", "type", "enabled", "area", "rect", "interval",
    "options"} を持つ dict の並び（widgets.normalize_widgets の形）。
    """
    return _normalize_widgets(cfg.get("widgets"))
