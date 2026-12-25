"""設定画面 (Tkinter) と、設定値の変換・読み書き。

画面で編集できる項目:

- エリアごとの色（アプリ／フォルダ／文書／画像／圧縮／その他。
  色の選択ダイアログで変更）
- エリアごとのオンオフ（areas の enabled）
- エリアの塗りの不透明度（area_opacity、0〜100 のスライダー）と
  塗りのオンオフ（fill_enabled）
- 枠のオンオフ（border_enabled）、枠の色（border_color、
  色の選択ダイアログで変更）、枠の太さ（border_width）、
  枠の不透明度（border_opacity、0〜100 のスライダー）
- 背景（background。画像または動画ファイルを選ぶ。無しなら利用者の
  Windows の壁紙がそのまま見える）
- モニターごとの表示（monitors 節。つながっているモニターだけを並べ、
  つながっていないモニターの設定はそのまま残す）
- エリアの文字（名前と一覧）を表示するかどうか（text_enabled）
- Windows の起動時に始めるかどうか（設定ファイルではなく、autostart が
  読み書きするレジストリの状態をそのまま見せる）
- フォトフレーム（photoframe 節。対象フォルダと画像の一覧を、
  スクリーンセーバーのように順番・ランダム・おまかせで切り替える。
  間隔・演出・写り方（fit）は全体と画像ごとに設定できる）
- ウィジェット（widgets 節。時計・カレンダー・システム情報・メモの
  組み込みと、自作プラグイン（plugin:<名前>）の一覧。追加・削除・
  有効／無効の切り替えと、選択中のウィジェットの JSON 編集ができる）
- build / apply コマンドが書き出す画像の解像度（空欄なら自動）と出力先
- 監視の間隔（秒）
- 切り替わりアニメーションの有無とフレーム数

読み書きは config.py の areamarker.json 形式に合わせる。config.py が
持つ width / height / output / colors に加えて、監視とアニメーションと
見た目（塗り・枠・背景・エリアのオンオフ）のキーを足して保存する
（保存したキーは config.load_config がすべて読む。片方だけに
足すと、保存した設定が動作に反映されない）。見た目のキーの名前と形は描画側と共通。

値の変換（文字列 ⇔ 設定値、色の #RRGGBB ⇔ RGB）と読み書きは
GUI を開かずに試験できる関数に分けてある。GUI はそれを呼ぶだけにする。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import autostart
from .areas import DEFAULT_AREAS
from .config import (
    ANIMATED_EFFECTS,
    CONFIG_FILENAME,
    DEFAULT_OUTPUT,
    MONITOR_MODES,
    VIDEO_EXTENSIONS,
    active_mode,
    animated_effect,
    background_video,
    load_config,
    monitor_key,
    monitors_config,
)

# 監視とアニメーションの既定値。
DEFAULT_WATCH_INTERVAL = 2.0
DEFAULT_ANIMATION_ENABLED = True
DEFAULT_ANIMATION_FRAMES = 12

# 見た目（塗り・枠・背景）の既定値。描画側と共通のキーで保存する。
# 不透明度は 0〜100 のパーセント。塗りの 22 と枠の 78 は、描画側の
# 既定の薄さ（fill_alpha 56/255、outline_alpha 200/255）に合わせた。
DEFAULT_AREA_OPACITY = 22
DEFAULT_FILL_ENABLED = True
DEFAULT_BORDER_ENABLED = True
DEFAULT_BORDER_COLOR = "#FFFFFF"
DEFAULT_BORDER_WIDTH = 3
DEFAULT_BORDER_OPACITY = 78
DEFAULT_BACKGROUND = None
DEFAULT_AREA_ENABLED = True
DEFAULT_TEXT_ENABLED = True

EFFECT_LABELS = dict(zip(ANIMATED_EFFECTS, ("なし", "泡", "ゼリー")))
MONITOR_MODE_LABELS = dict(zip(MONITOR_MODES, (
    "共通の設定", "エリアだけ", "泡", "ゼリー", "動画", "写真", "何も出さない")))
#: 画像か動画のファイルを使う内容。ほかの内容ではファイルを選ばせない。
MONITOR_FILE_MODES = ("areas", "bubble", "jelly", "video")
_THEME_NAMES = ("アプリ", "フォルダ", "文書", "画像", "圧縮", "その他")
_STYLE_THEMES = {
    "夜明け": (("#6685C5", "#D59056", "#62967E", "#B6779E", "#9F7E62", "#8793AC"), "#FFE9D3", 25, 72, 2),
    "深海": (("#367DBC", "#45A6AA", "#6D9D89", "#7F79BC", "#426B93", "#8097AF"), "#AFE9F0", 25, 68, 2),
    "墨と紙": (("#686563", "#857565", "#626F68", "#756D7C", "#946E63", "#7D7D7D"), "#EAE2D9", 13, 84, 2),
}


def theme_style(name: str) -> dict:
    """Return a fresh appearance-only preset; no source or effects settings."""
    if name == "標準":
        return dict(colors={a.name: rgb_to_hex(a.color) for a in DEFAULT_AREAS},
                    border_color=DEFAULT_BORDER_COLOR, area_opacity=DEFAULT_AREA_OPACITY,
                    border_opacity=DEFAULT_BORDER_OPACITY, border_width=DEFAULT_BORDER_WIDTH)
    colors, border, fill, opacity, width = _STYLE_THEMES[name]
    return dict(colors=dict(zip(_THEME_NAMES, colors)), border_color=border,
                area_opacity=fill, border_opacity=opacity, border_width=width)


def _animated_effect(value) -> str:
    return animated_effect({"animated_effect": value})

# フォトフレームの既定値。areamarker.json では photoframe 節に
# まとめて保存する（実行側＝班Lと共通の形）。
# order は sequential（順番どおり）/ random（ランダム）/
# omakase（おまかせ）。transition は演出の名前で、random は毎回
# 抽選、omakase は自動で選ぶ。fit は cover（全面、はみ出しは
# 切り取る）/ contain（全体を表示、余白あり）/ stretch（引き伸ばす）。
DEFAULT_PHOTOFRAME_ENABLED = False
DEFAULT_PHOTOFRAME_SOURCE_FOLDER = None
PHOTOFRAME_ORDERS = ("sequential", "random", "omakase")
DEFAULT_PHOTOFRAME_ORDER = "sequential"
DEFAULT_PHOTOFRAME_INTERVAL = 30.0
PHOTOFRAME_TRANSITIONS = (
    "fade",
    "slide_left",
    "slide_right",
    "slide_up",
    "slide_down",
    "zoom",
    "none",
    "random",
    "omakase",
)
DEFAULT_PHOTOFRAME_TRANSITION = "fade"
DEFAULT_PHOTOFRAME_TRANSITION_SECONDS = 1.0
PHOTOFRAME_FITS = ("cover", "contain", "stretch")
DEFAULT_PHOTOFRAME_FIT = "cover"
DEFAULT_PHOTOFRAME_IMAGE_ENABLED = True


# ---------------------------------------------------------------- 色の変換


def rgb_to_hex(rgb) -> str:
    """RGB の 3 つ組を "#RRGGBB" にする。範囲外は ValueError。"""
    try:
        r, g, b = rgb
    except (TypeError, ValueError) as exc:
        raise ValueError(f"色は RGB の 3 つ組にしてください: {rgb!r}") from exc
    for value in (r, g, b):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"色の成分は整数にしてください: {rgb!r}")
        if not 0 <= value <= 255:
            raise ValueError(f"色の成分は 0〜255 にしてください: {rgb!r}")
    return f"#{r:02X}{g:02X}{b:02X}"


def hex_to_rgb(text) -> tuple[int, int, int]:
    """"#RRGGBB"（# は無くてもよい）を RGB の 3 つ組にする。"""
    if not isinstance(text, str):
        raise ValueError(f"色は #RRGGBB の文字列にしてください: {text!r}")
    body = text.strip()
    if body.startswith("#"):
        body = body[1:]
    if len(body) != 6:
        raise ValueError(f"色は #RRGGBB の形にしてください: {text!r}")
    try:
        return (
            int(body[0:2], 16),
            int(body[2:4], 16),
            int(body[4:6], 16),
        )
    except ValueError as exc:
        raise ValueError(f"色は #RRGGBB の形にしてください: {text!r}") from exc


def color_to_hex(color) -> str:
    """色（RGB の 3 つ組でも #RRGGBB でも）を "#RRGGBB" にそろえる。"""
    if isinstance(color, str):
        return rgb_to_hex(hex_to_rgb(color))
    return rgb_to_hex(color)


# ------------------------------------------------------------ 数値の変換


def parse_dimension(text) -> int | None:
    """解像度の入力欄を解釈する。空欄は None（自動）、正の整数以外は
    ValueError。"""
    if text is None:
        return None
    body = str(text).strip()
    if not body:
        return None
    try:
        value = int(body, 10)
    except ValueError as exc:
        raise ValueError(f"解像度は整数で入力してください: {text!r}") from exc
    if value <= 0:
        raise ValueError(f"解像度は正の整数で入力してください: {text!r}")
    return value


def format_dimension(value) -> str:
    """解像度の設定値を入力欄の文字列にする。None（自動）は空欄。"""
    if value is None:
        return ""
    return str(int(value))


def parse_interval(text) -> float:
    """監視の間隔（秒）の入力欄を解釈する。正の数以外は ValueError。"""
    body = str(text).strip() if text is not None else ""
    try:
        value = float(body)
    except ValueError as exc:
        raise ValueError(
            f"監視の間隔は秒数で入力してください: {text!r}"
        ) from exc
    if value <= 0:
        raise ValueError(f"監視の間隔は正の数にしてください: {text!r}")
    return value


def parse_frames(text) -> int:
    """アニメーションのフレーム数の入力欄を解釈する。

    補間には最低 2 フレーム要るため、2 以上でないと ValueError。
    """
    body = str(text).strip() if text is not None else ""
    try:
        value = int(body, 10)
    except ValueError as exc:
        raise ValueError(
            f"フレーム数は整数で入力してください: {text!r}"
        ) from exc
    if value < 2:
        raise ValueError(f"フレーム数は 2 以上にしてください: {text!r}")
    return value


def parse_opacity(value, label="不透明度") -> int:
    """不透明度（0〜100）を解釈する。スライダーの int でも入力欄の
    文字列でも受ける。範囲外や数でない物は ValueError。"""
    if isinstance(value, bool):
        raise ValueError(f"{label}は 0〜100 の整数で入力してください: {value!r}")
    if isinstance(value, int):
        result = value
    else:
        body = str(value).strip() if value is not None else ""
        try:
            result = int(body, 10)
        except ValueError as exc:
            raise ValueError(
                f"{label}は 0〜100 の整数で入力してください: {value!r}"
            ) from exc
    if not 0 <= result <= 100:
        raise ValueError(f"{label}は 0〜100 にしてください: {value!r}")
    return result


def parse_border_width(value) -> int:
    """枠の太さ（ピクセル）を解釈する。正の整数以外は ValueError。"""
    if isinstance(value, bool):
        raise ValueError(f"枠の太さは正の整数で入力してください: {value!r}")
    if isinstance(value, int):
        result = value
    else:
        body = str(value).strip() if value is not None else ""
        try:
            result = int(body, 10)
        except ValueError as exc:
            raise ValueError(
                f"枠の太さは正の整数で入力してください: {value!r}"
            ) from exc
    if result <= 0:
        raise ValueError(f"枠の太さは正の整数で入力してください: {value!r}")
    return result


def parse_background(value) -> str | None:
    """背景の入力欄を解釈する。空欄は None（背景なし）、それ以外は
    前後の空白を取り除いたパス文字列。"""
    if value is None:
        return None
    body = str(value).strip()
    if not body:
        return None
    return body


def format_background(value) -> str:
    """背景の設定値を入力欄の文字列にする。None（背景なし）は空欄。"""
    if value is None:
        return ""
    return str(value)


# ------------------------------------------------- フォトフレームの変換


def parse_order(value) -> str:
    """フォトフレームの順番を解釈する。PHOTOFRAME_ORDERS の
    いずれかでなければ ValueError。"""
    body = str(value).strip() if value is not None else ""
    if body not in PHOTOFRAME_ORDERS:
        raise ValueError(
            f"順番は {' / '.join(PHOTOFRAME_ORDERS)} のいずれかに"
            f"してください: {value!r}"
        )
    return body


def parse_transition(value) -> str:
    """フォトフレームの演出を解釈する。PHOTOFRAME_TRANSITIONS の
    いずれかでなければ ValueError。"""
    body = str(value).strip() if value is not None else ""
    if body not in PHOTOFRAME_TRANSITIONS:
        raise ValueError(
            f"演出は {' / '.join(PHOTOFRAME_TRANSITIONS)} のいずれかに"
            f"してください: {value!r}"
        )
    return body


def parse_fit(value) -> str:
    """フォトフレームの写り方（fit）を解釈する。PHOTOFRAME_FITS の
    いずれかでなければ ValueError。"""
    body = str(value).strip() if value is not None else ""
    if body not in PHOTOFRAME_FITS:
        raise ValueError(
            f"写り方は {' / '.join(PHOTOFRAME_FITS)} のいずれかに"
            f"してください: {value!r}"
        )
    return body


def parse_seconds(text, label="間隔") -> float:
    """秒数の入力欄を解釈する。正の数以外は ValueError。"""
    body = str(text).strip() if text is not None else ""
    try:
        value = float(body)
    except ValueError as exc:
        raise ValueError(
            f"{label}は秒数で入力してください: {text!r}"
        ) from exc
    if value <= 0:
        raise ValueError(f"{label}は正の数にしてください: {text!r}")
    return value


def parse_transition_seconds(text) -> float:
    """演出の長さ（秒）を解釈する。0（即座に切り替え）は許し、
    負の数と数でない物は ValueError。"""
    body = str(text).strip() if text is not None else ""
    try:
        value = float(body)
    except ValueError as exc:
        raise ValueError(
            f"演出の長さは秒数で入力してください: {text!r}"
        ) from exc
    if value < 0:
        raise ValueError(f"演出の長さは 0 以上にしてください: {text!r}")
    return value


def normalize_images(images) -> list:
    """画像のパスの並びを整える。前後の空白を取り除き、空の物は
    落とし、重複は最初の物だけ残す。文字列でない物があれば
    ValueError。"""
    if images is None:
        return []
    if isinstance(images, (str, bytes)) or not isinstance(
        images, (list, tuple)
    ):
        raise ValueError(f"画像の一覧はパスの並びにしてください: {images!r}")
    result = []
    seen = set()
    for entry in images:
        if not isinstance(entry, str):
            raise ValueError(
                f"画像のパスは文字列にしてください: {entry!r}"
            )
        body = entry.strip()
        if body and body not in seen:
            seen.add(body)
            result.append(body)
    return result


def _override_or_none(value, parser):
    """画像ごとの上書きの1項目を解釈する。None（未設定）は None の
    まま、それ以外は parser で検証する。"""
    if value is None:
        return None
    return parser(value)


def normalize_image_override(entry) -> dict:
    """画像ごとの上書きを内部の形にそろえる。

    内部の形は {"interval": float|None, "transition": str|None,
    "transition_seconds": float|None, "fit": str|None,
    "enabled": bool}。None は「全体の設定を使う」。dict でない物や
    型のおかしい値は ValueError。
    """
    if entry is None:
        entry = {}
    if not isinstance(entry, dict):
        raise ValueError(f"画像ごとの設定は dict にしてください: {entry!r}")
    interval = entry.get("interval")
    if interval is not None:
        if isinstance(interval, bool) or not isinstance(
            interval, (int, float)
        ):
            raise ValueError(
                f"画像ごとの間隔は秒数にしてください: {interval!r}"
            )
        if interval <= 0:
            raise ValueError(
                f"画像ごとの間隔は正の数にしてください: {interval!r}"
            )
        interval = float(interval)
    seconds = entry.get("transition_seconds")
    if seconds is not None:
        if isinstance(seconds, bool) or not isinstance(
            seconds, (int, float)
        ):
            raise ValueError(
                f"画像ごとの演出の長さは秒数にしてください: {seconds!r}"
            )
        if seconds < 0:
            raise ValueError(
                f"画像ごとの演出の長さは 0 以上にしてください: {seconds!r}"
            )
        seconds = float(seconds)
    transition = entry.get("transition")
    if transition is not None:
        transition = parse_transition(transition)
    fit = entry.get("fit")
    if fit is not None:
        fit = parse_fit(fit)
    enabled = entry.get("enabled", DEFAULT_PHOTOFRAME_IMAGE_ENABLED)
    if not isinstance(enabled, bool):
        raise ValueError(
            f"画像ごとの有効は真偽値にしてください: {enabled!r}"
        )
    return {
        "interval": interval,
        "transition": transition,
        "transition_seconds": seconds,
        "fit": fit,
        "enabled": enabled,
    }


def image_override_to_config(entry) -> dict:
    """画像ごとの上書きを areamarker.json に書く形にする。

    未設定（None）の項目は書かず、enabled は既定（オン）のときは
    書かない。上書きが何も無ければ空の dict になる。
    """
    normalized = normalize_image_override(entry)
    result = {}
    if normalized["interval"] is not None:
        result["interval"] = normalized["interval"]
    if normalized["transition"] is not None:
        result["transition"] = normalized["transition"]
    if normalized["transition_seconds"] is not None:
        result["transition_seconds"] = normalized["transition_seconds"]
    if normalized["fit"] is not None:
        result["fit"] = normalized["fit"]
    if normalized["enabled"] != DEFAULT_PHOTOFRAME_IMAGE_ENABLED:
        result["enabled"] = normalized["enabled"]
    return result


def default_photoframe() -> dict:
    """フォトフレームの設定を既定値で返す（設定画面の内部の形）。"""
    return {
        "enabled": DEFAULT_PHOTOFRAME_ENABLED,
        "source_folder": DEFAULT_PHOTOFRAME_SOURCE_FOLDER,
        "images": [],
        "order": DEFAULT_PHOTOFRAME_ORDER,
        "interval": DEFAULT_PHOTOFRAME_INTERVAL,
        "transition": DEFAULT_PHOTOFRAME_TRANSITION,
        "transition_seconds": DEFAULT_PHOTOFRAME_TRANSITION_SECONDS,
        "fit": DEFAULT_PHOTOFRAME_FIT,
        "per_image": {},
    }


def photoframe_to_config(photoframe) -> dict:
    """フォトフレームの設定を areamarker.json の photoframe 節の
    形にする。値がおかしければ ValueError。

    per_image は上書きのある画像だけを残し、各項目は
    image_override_to_config の形（未設定の項目は書かない）にする。
    """
    pf = default_photoframe()
    if photoframe is not None:
        if not isinstance(photoframe, dict):
            raise ValueError(
                f"フォトフレームの設定は dict にしてください: {photoframe!r}"
            )
        pf.update(photoframe)
    interval = pf.get("interval")
    if isinstance(interval, bool) or not isinstance(interval, (int, float)):
        raise ValueError(
            f"フォトフレームの間隔は秒数にしてください: {interval!r}"
        )
    if interval <= 0:
        raise ValueError(
            f"フォトフレームの間隔は正の数にしてください: {interval!r}"
        )
    seconds = pf.get("transition_seconds")
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise ValueError(
            f"演出の長さは秒数にしてください: {seconds!r}"
        )
    if seconds < 0:
        raise ValueError(f"演出の長さは 0 以上にしてください: {seconds!r}")
    per_image = {}
    raw_per_image = pf.get("per_image") or {}
    if not isinstance(raw_per_image, dict):
        raise ValueError(
            f"画像ごとの設定は dict にしてください: {raw_per_image!r}"
        )
    for path, entry in raw_per_image.items():
        cleaned = image_override_to_config(entry)
        if cleaned:
            per_image[str(path)] = cleaned
    return {
        "enabled": bool(pf.get("enabled", DEFAULT_PHOTOFRAME_ENABLED)),
        "source_folder": parse_background(pf.get("source_folder")),
        "images": normalize_images(pf.get("images")),
        "order": parse_order(pf.get("order", DEFAULT_PHOTOFRAME_ORDER)),
        "interval": float(interval),
        "transition": parse_transition(
            pf.get("transition", DEFAULT_PHOTOFRAME_TRANSITION)
        ),
        "transition_seconds": float(seconds),
        "fit": parse_fit(pf.get("fit", DEFAULT_PHOTOFRAME_FIT)),
        "per_image": per_image,
    }


def omakase_photoframe(photoframe=None) -> dict:
    """フォトフレーム全体をおまかせ（自動）の値にした設定を返す。

    順番と演出をおまかせにし、間隔と演出の長さと写り方を既定値に
    戻し、画像ごとの上書きは全て外す。対象フォルダと画像の一覧は
    渡された設定から引き継ぎ、オンオフも引き継ぐ（渡されなければ
    オンにする）。
    """
    pf = default_photoframe()
    if isinstance(photoframe, dict):
        pf["enabled"] = bool(
            photoframe.get("enabled", DEFAULT_PHOTOFRAME_ENABLED)
        )
        pf["source_folder"] = parse_background(
            photoframe.get("source_folder")
        )
        pf["images"] = normalize_images(photoframe.get("images"))
    else:
        pf["enabled"] = True
    pf["order"] = "omakase"
    pf["transition"] = "omakase"
    pf["per_image"] = {}
    return pf


def clear_image_override(photoframe: dict, path: str) -> dict:
    """画像ごとの上書きを1件外したフォトフレーム設定を返す。

    元の設定は変更しない。対象が無ければそのまま返す。
    """
    pf = dict(photoframe or {})
    per_image = dict(pf.get("per_image") or {})
    per_image.pop(str(path), None)
    pf["per_image"] = per_image
    return pf


# --------------------------------------- フォトフレームと画面の変換


def _format_seconds(value) -> str:
    """秒数の設定値を入力欄の文字列にする。"""
    return "%g" % float(value)


def _format_optional_seconds(value) -> str:
    """画像ごとの秒数を入力欄の文字列にする。未設定（None）は空欄。"""
    if value is None:
        return ""
    return "%g" % float(value)


def photoframe_form_values(photoframe) -> dict:
    """フォトフレームの設定を画面の入力欄の値にする。

    文字入力の欄は文字列、チェックは bool、画像の一覧は文字列の
    並びで持つ。画像ごとの上書きは per_image（{パス: {項目: 値}}）で、
    未設定の項目は空欄（transition と fit）または空文字列にし、
    enabled は bool で持つ。
    """
    pf = photoframe_to_config(photoframe)
    per_image = {}
    raw = (photoframe or {}).get("per_image") or {}
    for path in pf["per_image"]:
        entry = normalize_image_override(raw.get(path))
        per_image[str(path)] = {
            "interval": _format_optional_seconds(entry["interval"]),
            "transition": entry["transition"] or "",
            "transition_seconds": _format_optional_seconds(
                entry["transition_seconds"]
            ),
            "fit": entry["fit"] or "",
            "enabled": entry["enabled"],
        }
    return {
        "enabled": pf["enabled"],
        "source_folder": format_background(pf["source_folder"]),
        "images": list(pf["images"]),
        "order": pf["order"],
        "interval": _format_seconds(pf["interval"]),
        "transition": pf["transition"],
        "transition_seconds": _format_seconds(pf["transition_seconds"]),
        "fit": pf["fit"],
        "per_image": per_image,
    }


def _override_from_form(entry) -> dict | None:
    """画面の画像ごとの入力から上書き（内部の形）を作る。

    全ての項目が未設定で enabled も既定（オン）なら上書き自体が
    不要なので None を返す。入力がおかしければ ValueError。
    """
    if entry is None:
        entry = {}
    if not isinstance(entry, dict):
        raise ValueError(
            f"画像ごとの入力は dict にしてください: {entry!r}"
        )
    interval_text = str(entry.get("interval", "") or "").strip()
    seconds_text = str(entry.get("transition_seconds", "") or "").strip()
    transition_text = str(entry.get("transition", "") or "").strip()
    fit_text = str(entry.get("fit", "") or "").strip()
    enabled = bool(
        entry.get("enabled", DEFAULT_PHOTOFRAME_IMAGE_ENABLED)
    )
    if (
        not interval_text
        and not seconds_text
        and not transition_text
        and not fit_text
        and enabled == DEFAULT_PHOTOFRAME_IMAGE_ENABLED
    ):
        return None
    return {
        "interval": (
            parse_seconds(interval_text, "画像ごとの間隔")
            if interval_text
            else None
        ),
        "transition": (
            parse_transition(transition_text) if transition_text else None
        ),
        "transition_seconds": (
            parse_transition_seconds(seconds_text) if seconds_text else None
        ),
        "fit": parse_fit(fit_text) if fit_text else None,
        "enabled": enabled,
    }


def photoframe_from_form(values) -> dict:
    """画面の入力欄の値からフォトフレームの設定を作る。

    入力がおかしければ ValueError（画面側で理由を見せる）。
    """
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError(
            f"フォトフレームの入力は dict にしてください: {values!r}"
        )
    # 欠けている項目は既定の画面の値で補う（古い入力一式でも壊れない）。
    merged = photoframe_form_values(None)
    merged.update(values)
    values = merged
    per_image = {}
    raw_per_image = values.get("per_image") or {}
    if not isinstance(raw_per_image, dict):
        raise ValueError(
            f"画像ごとの入力は dict にしてください: {raw_per_image!r}"
        )
    for path, entry in raw_per_image.items():
        override = _override_from_form(entry)
        if override is not None:
            per_image[str(path)] = override
    return {
        "enabled": bool(values.get("enabled", DEFAULT_PHOTOFRAME_ENABLED)),
        "source_folder": parse_background(values.get("source_folder", "")),
        "images": normalize_images(values.get("images")),
        "order": parse_order(values.get("order", DEFAULT_PHOTOFRAME_ORDER)),
        "interval": parse_seconds(values.get("interval", ""), "切り替え間隔"),
        "transition": parse_transition(
            values.get("transition", DEFAULT_PHOTOFRAME_TRANSITION)
        ),
        "transition_seconds": parse_transition_seconds(
            values.get("transition_seconds", "")
        ),
        "fit": parse_fit(values.get("fit", DEFAULT_PHOTOFRAME_FIT)),
        "per_image": per_image,
    }


def omakase_form_values(values: dict) -> dict:
    """画面の入力一式のフォトフレーム節をおまかせの値に差し替える。

    対象フォルダと画像の一覧とオンオフは今の入力から引き継ぐ。
    元の dict は変更しない。
    """
    result = dict(values or {})
    current = photoframe_from_form(result.get("photoframe"))
    result["photoframe"] = photoframe_form_values(
        omakase_photoframe(current)
    )
    return result


def bulk_photoframe_form_values(values: dict) -> dict:
    """全体の間隔・演出・長さ・写り方を、全画像の上書きへ一括で
    反映した画面の入力一式を返す（まとめて設定）。

    対象は画像の一覧にある全画像で、有効のオンオフは各画像の
    今の値（無ければ既定のオン）を保つ。元の dict は変更しない。
    """
    result = dict(values or {})
    pf_values = dict(result.get("photoframe") or {})
    current = photoframe_from_form(pf_values)
    per_image = {}
    for path in current["images"]:
        existing = current["per_image"].get(path) or {}
        per_image[path] = {
            "interval": current["interval"],
            "transition": current["transition"],
            "transition_seconds": current["transition_seconds"],
            "fit": current["fit"],
            "enabled": existing.get(
                "enabled", DEFAULT_PHOTOFRAME_IMAGE_ENABLED
            ),
        }
    pf_values["per_image"] = {
        path: {
            "interval": _format_seconds(entry["interval"]),
            "transition": entry["transition"],
            "transition_seconds": _format_seconds(
                entry["transition_seconds"]
            ),
            "fit": entry["fit"],
            "enabled": entry["enabled"],
        }
        for path, entry in per_image.items()
    }
    result["photoframe"] = pf_values
    return result


# ------------------------------------------------- ウィジェットの変換

#: 組み込みウィジェットの種別（widgets モジュールの語彙と揃える）。
WIDGET_TYPES = ("clock", "calendar", "sysinfo", "memo")
#: 自作プラグインを選ぶときの種別の目印（実際の type は
#: "plugin:<名前>" になる）。
WIDGET_TYPE_PLUGIN = "plugin"


def _normalize_widgets(raw) -> list:
    """widgets モジュールの正規化でウィジェットの並びを整える。

    widgets モジュールは別担当の新規モジュールなので、import は
    使う時点まで遅らせる。
    """
    from .widgets import normalize_widgets

    return normalize_widgets(raw)


def widgets_to_config(widgets) -> list:
    """ウィジェットの並びを areamarker.json の widgets 節の形にする
    （widgets.normalize_widgets の正規化形そのまま）。"""
    return _normalize_widgets(widgets)


def _unique_widget_id(existing_ids, base: str) -> str:
    """base から始まる、既存と重ならないウィジェット ID を作る。"""
    candidate = base
    number = 2
    while candidate in existing_ids:
        candidate = f"{base}{number}"
        number += 1
    return candidate


def add_widget(widgets, type_, plugin_name="") -> list:
    """ウィジェットを 1 件追加した並びを返す（元の並びは変更しない）。

    type_ は組み込み種別（WIDGET_TYPES）または WIDGET_TYPE_PLUGIN。
    プラグインのときは plugin_name が必須で、type は
    "plugin:<名前>" になる。ID は種別（プラグインはその名前）から
    重ならないように自動で付ける。種別がおかしい場合と、プラグイン
    の名前が空の場合は ValueError。
    """
    current = _normalize_widgets(widgets)
    body = str(type_).strip() if type_ is not None else ""
    if body == WIDGET_TYPE_PLUGIN:
        name = str(plugin_name).strip() if plugin_name is not None else ""
        if not name:
            raise ValueError("プラグインの名前を入力してください")
        widget_type = f"{WIDGET_TYPE_PLUGIN}:{name}"
        base = name
    elif body in WIDGET_TYPES:
        widget_type = body
        base = body
    else:
        raise ValueError(
            f"ウィジェットの種別は {' / '.join(WIDGET_TYPES)} / "
            f"{WIDGET_TYPE_PLUGIN} のいずれかにしてください: {type_!r}"
        )
    widget_id = _unique_widget_id({w["id"] for w in current}, base)
    current.append(
        {
            "id": widget_id,
            "type": widget_type,
            "enabled": True,
            "area": None,
            "rect": None,
            "interval": None,
            "options": {},
        }
    )
    return _normalize_widgets(current)


def remove_widget(widgets, widget_id) -> list:
    """ID のウィジェットを 1 件外した並びを返す（元の並びは
    変更しない）。対象が無ければそのまま返す。"""
    target = str(widget_id)
    return [
        dict(entry)
        for entry in _normalize_widgets(widgets)
        if entry["id"] != target
    ]


def set_widget_enabled(widgets, widget_id, enabled) -> list:
    """ID のウィジェットの有効／無効を切り替えた並びを返す
    （元の並びは変更しない）。対象が無ければそのまま返す。"""
    target = str(widget_id)
    result = []
    for entry in _normalize_widgets(widgets):
        entry = dict(entry)
        if entry["id"] == target:
            entry["enabled"] = bool(enabled)
        result.append(entry)
    return result


# --------------------------------------- ウィジェットと画面の変換


def widgets_form_values(widgets) -> dict:
    """ウィジェットの並びを画面の入力欄の値にする。

    画面では widgets_json（整形済み JSON テキスト）1 欄で持ち、
    一覧の表示や追加・削除はこの JSON との変換で賄う。
    """
    return {
        "widgets_json": json.dumps(
            _normalize_widgets(widgets), ensure_ascii=False, indent=2
        )
    }


def widgets_from_form(values) -> list:
    """画面の入力欄の値からウィジェットの並びを作る。

    widgets_json が空欄なら空の並び。JSON が壊れている場合と、
    JSON が一覧（[...]）でない場合は ValueError（画面側で理由を
    見せる）。通った JSON は widgets.normalize_widgets で正規化する。
    """
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise ValueError(
            f"ウィジェットの入力は dict にしてください: {values!r}"
        )
    # 欠けている項目は既定の画面の値で補う（古い入力一式でも壊れない）。
    merged = widgets_form_values(None)
    merged.update(values)
    text = merged.get("widgets_json", "")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise ValueError(
            f"ウィジェットの JSON は文字列にしてください: {text!r}"
        )
    body = text.strip()
    if not body:
        return []
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"ウィジェットの JSON が壊れています: {exc}"
        ) from exc
    if not isinstance(parsed, list):
        raise ValueError(
            "ウィジェットの JSON は一覧（[...]）にしてください"
        )
    return _normalize_widgets(parsed)


# ------------------------------------------------- モニターごとの表示


def monitor_rows(monitors, saved) -> list:
    """つながっているモニターを、設定画面の 1 行ずつの値にする。

    saved は設定ファイルの monitors 節。key は保存するときのキーで、
    すでに設定があるモニターでは、そのキーを使い続ける。
    """
    saved = monitors_config({"monitors": saved})
    rows = []
    for monitor in monitors:
        key = monitor_key(saved, monitor)
        entry = saved.get(key, {"mode": "inherit", "background": None})
        rows.append({
            "key": key,
            "label": monitor.label,
            "mode": entry["mode"],
            "background": format_background(entry["background"]),
        })
    return rows


def away_note(rows, saved) -> str:
    """つながっていないモニターの設定が残っていることを伝える文。"""
    away = len(set(monitors_config({"monitors": saved}))
               - {row["key"] for row in rows})
    if not away:
        return ""
    return (f"今つながっていないモニター {away} 台分の設定も残しています。"
            "つなぐと、その設定に戻ります。")


def monitor_hint(mode: str, background, common_background=None) -> str:
    """モニターの行に添える、選んだ内容で何が映るかの説明。"""
    if mode == "inherit":
        return "上の「共通の設定」と同じ物を出します。"
    if mode == "off":
        return "AreaMarker は何も描きません。Windows の壁紙だけが見えます。"
    if mode == "photo":
        return "下の「フォトフレーム」で選んだ写真を出します。"
    if parse_background(background) is not None:
        return "選んだファイルの上に、エリアを描きます。"
    if mode == "video":
        if background_video({"background": parse_background(common_background)}):
            return "「共通の設定」の動画を出します。"
        return "「ファイルを選ぶ」で、動画を選んでください。"
    return "後ろには、今の Windows の壁紙がそのまま見えます。"


def monitors_from_form(saved, rows, common_background=None,
                       photoframe=None) -> dict:
    """画面の行から monitors 節を作る。行の無いモニターの設定は残す。

    選んだ内容に要る物が足りなければ ValueError。
    """
    result = monitors_config({"monitors": saved})
    photoframe = photoframe or {}
    for row in rows or ():
        label, mode = row["label"], row["mode"]
        path = parse_background(row["background"])
        if mode == "video":
            if path is None and not background_video(
                    {"background": common_background}):
                raise ValueError(
                    f"{label}で流す動画が選ばれていません。\n"
                    "「ファイルを選ぶ」で動画を選んでください。")
            if path is not None and not background_video({"background": path}):
                raise ValueError(
                    f"{label}に選んだファイルは動画ではありません。\n{path}\n"
                    f"使える動画は {'、'.join(VIDEO_EXTENSIONS)} です。")
        if mode == "photo" and not (photoframe.get("source_folder")
                                    or photoframe.get("images")):
            raise ValueError(
                f"{label}に出す写真が選ばれていません。\n"
                "「フォトフレーム」で、対象フォルダか画像を選んでください。")
        if mode == "inherit" and path is None:
            result.pop(row["key"], None)
        else:
            result[row["key"]] = {"mode": mode, "background": path}
    return result


# ------------------------------------------------- Windows の起動時に始める


@dataclass(frozen=True)
class StartupView:
    """「Windows の起動時に始める」のチェックに見せる物。"""

    checked: bool
    note: str = ""
    usable: bool = True
    foreign: bool = False       # 別の場所の AreaMarker の登録か


def _startup_view(state: str) -> StartupView:
    return StartupView(
        state in (autostart.ON, autostart.BLOCKED, autostart.ELSEWHERE),
        autostart.NOTES.get(state, ""),
        usable=state != autostart.UNSUPPORTED,
        foreign=state == autostart.OTHER)


def read_startup(command: str, registry=None) -> StartupView:
    """今の登録の状態を読む。読めなければ、理由を添えて操作を止める。"""
    try:
        return _startup_view(autostart.query(command, registry))
    except OSError as exc:
        return StartupView(False, f"今の状態を読めませんでした: {exc}", False)


def change_startup(command: str, wanted: bool, registry=None) -> StartupView:
    """登録を wanted に合わせ、そのあとの状態を返す。

    パスが長すぎるときは ValueError、書き込めなければ OSError。
    """
    change = autostart.enable if wanted else autostart.disable
    return _startup_view(change(command, registry))


# ------------------------------------------------------------ 設定の形


def default_areas() -> dict:
    """エリアごとの設定（オンオフ）を既定値で返す。

    形は {エリア名: {"enabled": bool}} で、全エリア分を持つ。
    """
    return {
        area.name: {"enabled": DEFAULT_AREA_ENABLED} for area in DEFAULT_AREAS
    }


def default_settings() -> dict:
    """設定画面が扱う設定一式を既定値で返す。

    colors と areas は全エリア分を持つ（画面で常に全エリアを見せるため）。
    """
    return {
        "width": None,
        "height": None,
        "output": DEFAULT_OUTPUT,
        "colors": {area.name: rgb_to_hex(area.color) for area in DEFAULT_AREAS},
        "areas": default_areas(),
        "area_opacity": DEFAULT_AREA_OPACITY,
        "fill_enabled": DEFAULT_FILL_ENABLED,
        "border_enabled": DEFAULT_BORDER_ENABLED,
        "border_color": DEFAULT_BORDER_COLOR,
        "border_width": DEFAULT_BORDER_WIDTH,
        "border_opacity": DEFAULT_BORDER_OPACITY,
        "background": DEFAULT_BACKGROUND,
        "monitors": {},
        "text_enabled": DEFAULT_TEXT_ENABLED,
        "photoframe": default_photoframe(),
        "widgets": [],
        "watch_interval": DEFAULT_WATCH_INTERVAL,
        "animation_enabled": DEFAULT_ANIMATION_ENABLED,
        "animated_effect": "off",
        "animation_frames": DEFAULT_ANIMATION_FRAMES,
    }


def _config_path(path) -> Path:
    if path is not None:
        return Path(path)
    return Path.cwd() / CONFIG_FILENAME


def load_settings(path=None) -> dict:
    """areamarker.json から設定画面用の設定一式を読み込む。

    width / height / output / colors / monitors / text_enabled は
    config.load_config の検証を通し、監視とアニメーションと見た目のキーは生の JSON から読む。
    ファイルが無ければ既定値、JSON が壊れていれば ValueError
    （config 側と同じ扱い）。
    """
    settings = default_settings()
    cfg = load_config(path)
    settings["width"] = cfg["width"]
    settings["height"] = cfg["height"]
    settings["output"] = cfg["output"]
    settings["monitors"] = cfg["monitors"]
    settings["text_enabled"] = cfg["text_enabled"]
    for name, color in cfg["colors"].items():
        try:
            settings["colors"][name] = color_to_hex(color)
        except ValueError:
            continue
    config_path = _config_path(path)
    if config_path.is_file():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            interval = data.get("watch_interval")
            if (
                isinstance(interval, (int, float))
                and not isinstance(interval, bool)
                and interval > 0
            ):
                settings["watch_interval"] = float(interval)
            enabled = data.get("animation_enabled")
            if isinstance(enabled, bool):
                settings["animation_enabled"] = enabled
            frames = data.get("animation_frames")
            if (
                isinstance(frames, int)
                and not isinstance(frames, bool)
                and frames >= 2
            ):
                settings["animation_frames"] = frames
            settings["animated_effect"] = _animated_effect(data.get("animated_effect"))
            _load_style(settings, data)
            _load_areas(settings, data)
            _load_photoframe(settings, data)
            _load_widgets(settings, data)
    return settings


def _load_widgets(settings: dict, data: dict) -> None:
    """生の JSON から widgets 節を読み込む。

    正規化は widgets.normalize_widgets に任せる（不正な項目は
    そちらで落とし・既定値に倒す。_load_photoframe と同じ考え方）。
    """
    if "widgets" not in data:
        return
    settings["widgets"] = _normalize_widgets(data.get("widgets"))


def _load_photoframe(settings: dict, data: dict) -> None:
    """生の JSON から photoframe 節を読み込む。

    型や範囲がおかしい値は項目ごとに黙って既定値のままにする
    （_load_style と同じ考え方）。per_image は項目ごとに検証し、
    おかしい項目だけ落とす。
    """
    raw = data.get("photoframe")
    if not isinstance(raw, dict):
        return
    pf = default_photoframe()
    if isinstance(raw.get("enabled"), bool):
        pf["enabled"] = raw["enabled"]
    folder = raw.get("source_folder")
    if isinstance(folder, str):
        pf["source_folder"] = parse_background(folder)
    elif folder is None:
        pf["source_folder"] = None
    try:
        pf["images"] = normalize_images(raw.get("images"))
    except ValueError:
        pass
    order = raw.get("order")
    if isinstance(order, str) and order.strip() in PHOTOFRAME_ORDERS:
        pf["order"] = order.strip()
    interval = raw.get("interval")
    if (
        isinstance(interval, (int, float))
        and not isinstance(interval, bool)
        and interval > 0
    ):
        pf["interval"] = float(interval)
    transition = raw.get("transition")
    if (
        isinstance(transition, str)
        and transition.strip() in PHOTOFRAME_TRANSITIONS
    ):
        pf["transition"] = transition.strip()
    seconds = raw.get("transition_seconds")
    if (
        isinstance(seconds, (int, float))
        and not isinstance(seconds, bool)
        and seconds >= 0
    ):
        pf["transition_seconds"] = float(seconds)
    fit = raw.get("fit")
    if isinstance(fit, str) and fit.strip() in PHOTOFRAME_FITS:
        pf["fit"] = fit.strip()
    per_image = {}
    raw_per_image = raw.get("per_image")
    if isinstance(raw_per_image, dict):
        for path, entry in raw_per_image.items():
            try:
                cleaned = image_override_to_config(entry)
            except ValueError:
                continue
            if cleaned:
                per_image[str(path)] = normalize_image_override(cleaned)
    pf["per_image"] = per_image
    settings["photoframe"] = pf


def _load_style(settings: dict, data: dict) -> None:
    """生の JSON から見た目（塗り・枠・背景）のキーを読み込む。

    型や範囲がおかしい値は黙って既定値のままにする（load_config の
    未知キー無視と同じ考え方）。
    """
    opacity = data.get("area_opacity")
    if (
        isinstance(opacity, int)
        and not isinstance(opacity, bool)
        and 0 <= opacity <= 100
    ):
        settings["area_opacity"] = opacity
    fill_enabled = data.get("fill_enabled")
    if isinstance(fill_enabled, bool):
        settings["fill_enabled"] = fill_enabled
    border_enabled = data.get("border_enabled")
    if isinstance(border_enabled, bool):
        settings["border_enabled"] = border_enabled
    border_color = data.get("border_color")
    if border_color is not None:
        try:
            settings["border_color"] = color_to_hex(border_color)
        except ValueError:
            pass
    border_width = data.get("border_width")
    if (
        isinstance(border_width, int)
        and not isinstance(border_width, bool)
        and border_width > 0
    ):
        settings["border_width"] = border_width
    border_opacity = data.get("border_opacity")
    if (
        isinstance(border_opacity, int)
        and not isinstance(border_opacity, bool)
        and 0 <= border_opacity <= 100
    ):
        settings["border_opacity"] = border_opacity
    background = data.get("background")
    if isinstance(background, str):
        settings["background"] = parse_background(background)
    elif background is None:
        settings["background"] = None


def _load_areas(settings: dict, data: dict) -> None:
    """生の JSON からエリアごとのオンオフ（areas の enabled）を読み込む。

    値は {"enabled": bool} の dict でも、bool そのままでも受ける。
    """
    areas = data.get("areas")
    if not isinstance(areas, dict):
        return
    for name, entry in areas.items():
        enabled = None
        if isinstance(entry, dict):
            if isinstance(entry.get("enabled"), bool):
                enabled = entry["enabled"]
        elif isinstance(entry, bool):
            enabled = entry
        if enabled is not None:
            settings["areas"][str(name)] = {"enabled": enabled}


def areas_to_config(areas) -> dict:
    """エリアごとの設定を areamarker.json に書く形にする。

    戻り値は {エリア名: {"enabled": bool}}。入力は同じ形でも
    {エリア名: bool} でも受ける。
    """
    result = {}
    for name, entry in (areas or {}).items():
        if isinstance(entry, dict):
            enabled = entry.get("enabled", DEFAULT_AREA_ENABLED)
        else:
            enabled = entry
        result[str(name)] = {"enabled": bool(enabled)}
    return result


def settings_to_config(settings: dict) -> dict:
    """設定画面の設定一式を areamarker.json に書く形（dict）にする。"""
    colors = {}
    for name, color in settings.get("colors", {}).items():
        colors[str(name)] = color_to_hex(color)
    return {
        "width": settings.get("width"),
        "height": settings.get("height"),
        "output": settings.get("output") or DEFAULT_OUTPUT,
        "colors": colors,
        "areas": areas_to_config(settings.get("areas")),
        "area_opacity": parse_opacity(
            settings.get("area_opacity", DEFAULT_AREA_OPACITY), "エリアの不透明度"
        ),
        "fill_enabled": bool(
            settings.get("fill_enabled", DEFAULT_FILL_ENABLED)
        ),
        "border_enabled": bool(
            settings.get("border_enabled", DEFAULT_BORDER_ENABLED)
        ),
        "border_color": color_to_hex(
            settings.get("border_color", DEFAULT_BORDER_COLOR)
        ),
        "border_width": parse_border_width(
            settings.get("border_width", DEFAULT_BORDER_WIDTH)
        ),
        "border_opacity": parse_opacity(
            settings.get("border_opacity", DEFAULT_BORDER_OPACITY),
            "枠の不透明度",
        ),
        "background": parse_background(settings.get("background")),
        "monitors": monitors_config(settings),
        "text_enabled": bool(
            settings.get("text_enabled", DEFAULT_TEXT_ENABLED)
        ),
        "photoframe": photoframe_to_config(settings.get("photoframe")),
        "widgets": widgets_to_config(settings.get("widgets")),
        "watch_interval": float(
            settings.get("watch_interval", DEFAULT_WATCH_INTERVAL)
        ),
        "animation_enabled": bool(
            settings.get("animation_enabled", DEFAULT_ANIMATION_ENABLED)
        ),
        "animated_effect": _animated_effect(settings.get("animated_effect")),
        "animation_frames": int(
            settings.get("animation_frames", DEFAULT_ANIMATION_FRAMES)
        ),
    }


def _write_settings(settings: dict, path=None) -> tuple[Path, dict]:
    config_path = _config_path(path)
    data = settings_to_config(settings)
    # The form has no video FPS field. Keep the current on-disk preference,
    # not a snapshot from when the form was opened.
    try:
        existing = json.loads(config_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        existing = None
    if isinstance(existing, dict) and "video_fps" in existing:
        data["video_fps"] = existing["video_fps"]
    if config_path.parent != Path(""):
        config_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(
        config_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    )
    return config_path, data


class SettingsSaveError(Exception):
    """The settings file could not be written; the previous file is kept."""


def _atomic_write_text(path: Path, text: str) -> None:
    """Write to a temp file in the same folder, then swap it in.

    A failed write (disk full, permission) leaves the previous file intact.
    """
    import os
    import tempfile

    folder = path.parent if str(path.parent) else Path(".")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=folder
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_settings(settings: dict, path=None) -> Path:
    """設定一式を areamarker.json へ書き出し、書き出し先を返す。"""
    config_path, _ = _write_settings(settings, path)
    return config_path


# ------------------------------------------------------------ 画面との変換


def _area_enabled_map(settings: dict) -> dict:
    """設定一式から {エリア名: オンオフ} を作る。全エリア分を持ち、
    設定に無いエリアは既定（オン）、未知のエリア名も保持する。"""
    areas = areas_to_config(settings.get("areas"))
    enabled = {}
    for area in DEFAULT_AREAS:
        entry = areas.get(area.name)
        enabled[area.name] = (
            entry["enabled"] if entry is not None else DEFAULT_AREA_ENABLED
        )
    for name, entry in areas.items():
        if name not in enabled:
            enabled[name] = entry["enabled"]
    return enabled


def form_values(settings: dict) -> dict:
    """設定一式を画面の入力欄の値にする。

    文字入力の欄は文字列、チェックは bool、スライダーは int で持つ。
    エリアのオンオフは area_enabled（{エリア名: bool}）に平らにする。
    monitors は保存してある全てのモニターの分で、画面で変えた行は
    monitor_rows（monitor_rows 関数の形）として足す。
    """
    colors = {}
    for area in DEFAULT_AREAS:
        color = settings.get("colors", {}).get(area.name, area.color)
        colors[area.name] = color_to_hex(color)
    for name, color in settings.get("colors", {}).items():
        if name not in colors:
            colors[name] = color_to_hex(color)
    return {
        "width": format_dimension(settings.get("width")),
        "height": format_dimension(settings.get("height")),
        "output": settings.get("output") or DEFAULT_OUTPUT,
        "colors": colors,
        "area_enabled": _area_enabled_map(settings),
        "area_opacity": parse_opacity(
            settings.get("area_opacity", DEFAULT_AREA_OPACITY),
            "エリアの不透明度",
        ),
        "fill_enabled": bool(
            settings.get("fill_enabled", DEFAULT_FILL_ENABLED)
        ),
        "border_enabled": bool(
            settings.get("border_enabled", DEFAULT_BORDER_ENABLED)
        ),
        "border_color": color_to_hex(
            settings.get("border_color", DEFAULT_BORDER_COLOR)
        ),
        "border_width": str(
            parse_border_width(
                settings.get("border_width", DEFAULT_BORDER_WIDTH)
            )
        ),
        "border_opacity": parse_opacity(
            settings.get("border_opacity", DEFAULT_BORDER_OPACITY),
            "枠の不透明度",
        ),
        "background": format_background(settings.get("background")),
        "monitors": monitors_config(settings),
        "text_enabled": bool(
            settings.get("text_enabled", DEFAULT_TEXT_ENABLED)
        ),
        "photoframe": photoframe_form_values(settings.get("photoframe")),
        "widgets": widgets_form_values(settings.get("widgets")),
        "watch_interval": "%g"
        % float(settings.get("watch_interval", DEFAULT_WATCH_INTERVAL)),
        "animation_enabled": bool(
            settings.get("animation_enabled", DEFAULT_ANIMATION_ENABLED)
        ),
        "animated_effect": _animated_effect(settings.get("animated_effect")),
        "animation_frames": str(
            int(settings.get("animation_frames", DEFAULT_ANIMATION_FRAMES))
        ),
    }


def settings_from_form(values: dict) -> dict:
    """画面の入力欄の値から設定一式を作る。

    入力がおかしければ ValueError（画面側で理由を見せる）。
    """
    colors = {}
    for name, color in values.get("colors", {}).items():
        colors[str(name)] = color_to_hex(color)
    areas = {}
    for name, enabled in values.get("area_enabled", {}).items():
        areas[str(name)] = {"enabled": bool(enabled)}
    output = str(values.get("output", "")).strip()
    background = parse_background(values.get("background", ""))
    photoframe = photoframe_from_form(values.get("photoframe"))
    return {
        "width": parse_dimension(values.get("width", "")),
        "height": parse_dimension(values.get("height", "")),
        "output": output or DEFAULT_OUTPUT,
        "colors": colors,
        "areas": areas,
        "area_opacity": parse_opacity(
            values.get("area_opacity", DEFAULT_AREA_OPACITY),
            "エリアの不透明度",
        ),
        "fill_enabled": bool(
            values.get("fill_enabled", DEFAULT_FILL_ENABLED)
        ),
        "border_enabled": bool(
            values.get("border_enabled", DEFAULT_BORDER_ENABLED)
        ),
        "border_color": color_to_hex(
            values.get("border_color", DEFAULT_BORDER_COLOR)
        ),
        "border_width": parse_border_width(
            values.get("border_width", str(DEFAULT_BORDER_WIDTH))
        ),
        "border_opacity": parse_opacity(
            values.get("border_opacity", DEFAULT_BORDER_OPACITY),
            "枠の不透明度",
        ),
        "background": background,
        "monitors": monitors_from_form(
            values.get("monitors"), values.get("monitor_rows"),
            background, photoframe),
        "text_enabled": bool(
            values.get("text_enabled", DEFAULT_TEXT_ENABLED)
        ),
        "photoframe": photoframe,
        "widgets": widgets_from_form(values.get("widgets")),
        "watch_interval": parse_interval(values.get("watch_interval", "")),
        "animation_enabled": bool(values.get("animation_enabled", True)),
        "animated_effect": _animated_effect(values.get("animated_effect")),
        "animation_frames": parse_frames(values.get("animation_frames", "")),
    }


def save_form(values: dict, path=None) -> dict:
    """入力欄の値を保存し、書き出した config 形式の dict を返す。

    入力がおかしければ ValueError、書き込めなければ SettingsSaveError。
    """
    settings = settings_from_form(values)
    try:
        _, cfg = _write_settings(settings, path)
    except OSError as exc:
        raise SettingsSaveError(str(exc)) from exc
    return cfg


def effect_priority_note(cfg: dict) -> str:
    """選んだ演出より優先される壁紙があるとき、それを伝える文を返す。

    演出が「なし」、または演出がそのまま動くときは空文字列。
    """
    effect = animated_effect(cfg)
    mode = active_mode(cfg)
    if effect == "off" or mode == "effect":
        return ""
    label = EFFECT_LABELS[effect]
    # モニターごとに選んだ物は、この優先順位に左右されない。
    where = "\n\n" + ("共通の設定のモニターでは、" if any(
        entry["mode"] != "inherit"
        for entry in monitors_config(cfg).values()) else "")
    if mode == "photo":
        return (
            f"{where}フォトフレームが優先されるため、{label}は動きません。"
            f"{label}を動かすには、フォトフレームを無効にして保存してください。"
        )
    return (
        f"{where}背景の動画が優先されるため、{label}は動きません。"
        f"{label}を動かすには、背景を画像か空欄にして保存してください。"
    )


def reflect_saved(cfg: dict, on_saved=None) -> str:
    """保存した設定をデスクトップへ反映し、画面に出す文を返す。

    on_saved はトレイが渡す関数で、反映まで行って結果の文を返す。
    無いとき（設定画面だけを開いたとき）は、表示は常駐しているトレイが
    受け持つので、始め方を伝える。
    """
    if on_saved is not None:
        return on_saved()
    return (
        "設定を保存しました。デスクトップには、まだ反映していません。\n\n"
        "AreaMarker をまだ起動していないときは、起動すると反映します。\n"
        "すでに起動しているときは、タスクトレイのアイコンを"
        "右クリックして「今すぐ作り直す」を選んでください。"
        f"{effect_priority_note(cfg)}"
    )


def save_and_report(values: dict, path, on_saved, messagebox, parent=None,
                    after_save=None) -> None:
    """保存ボタンの処理。保存の失敗と反映の失敗を分けて伝える。

    messagebox は tkinter.messagebox と同じ関数を持つ物。反映に失敗しても
    設定は保存できているので、入力し直さずに反映だけを再試行できる。
    after_save は、保存できたときに、反映の前に 1 度だけ呼ぶ。
    """
    title = "AreaMarker 設定"
    try:
        cfg = save_form(values, path)
    except ValueError as exc:
        messagebox.showerror(title, str(exc), parent=parent)
        return
    except SettingsSaveError as exc:
        messagebox.showerror(
            title,
            f"設定を保存できませんでした。前の設定はそのまま残っています: {exc}",
            parent=parent,
        )
        return
    if after_save is not None:
        after_save()
    while True:
        try:
            message = reflect_saved(cfg, on_saved)
        except Exception as exc:
            if messagebox.askretrycancel(
                title,
                "設定は保存しました。ただし、デスクトップに反映できませんでした。\n\n"
                f"{exc}\n\n「再試行」を押すと、もう一度反映します。",
                parent=parent,
            ):
                continue
            return
        messagebox.showinfo(title, message, parent=parent)
        return


# ---------------------------------------------------------------- GUI

# フォトフレームの選択肢の表示名。保存する値は左側の英語の名前。
PHOTOFRAME_ORDER_LABELS = {
    "sequential": "順番どおり",
    "random": "ランダム",
    "omakase": "おまかせ",
}
PHOTOFRAME_TRANSITION_LABELS = {
    "fade": "フェード",
    "slide_left": "スライド（左へ）",
    "slide_right": "スライド（右へ）",
    "slide_up": "スライド（上へ）",
    "slide_down": "スライド（下へ）",
    "zoom": "ズーム",
    "none": "なし",
    "random": "ランダム",
    "omakase": "おまかせ",
}
PHOTOFRAME_FIT_LABELS = {
    "cover": "全面（はみ出しは切り取る）",
    "contain": "全体を表示（余白あり）",
    "stretch": "引き伸ばす",
}
PHOTOFRAME_INHERIT_LABEL = "（全体と同じ）"


def _label_for(labels: dict, value: str) -> str:
    return labels.get(value, value)


def _value_for(labels: dict, label: str) -> str:
    for value, text in labels.items():
        if text == label:
            return value
    return label


_IMAGE_TYPES = ("画像ファイル", "*.png *.jpg *.jpeg *.gif *.bmp *.webp")
_VIDEO_TYPES = ("動画ファイル", " ".join(f"*{ext}" for ext in VIDEO_EXTENSIONS))
_NOTE_WIDTH = 560  # 説明の文を折り返す幅


def _note(tk, parent, text=""):
    """小さめの幅で折り返す説明の文を作る。"""
    return tk.Label(parent, text=text, fg="#555555", justify="left",
                    anchor="w", wraplength=_NOTE_WIDTH)


def _pick_file(filedialog, var, title, *types) -> None:
    """ファイルを選んでもらい、選ばれたら var に入れる。"""
    chosen = filedialog.askopenfilename(
        title=title, filetypes=[*types, ("すべてのファイル", "*.*")])
    if chosen:
        var.set(chosen)


def _monitor_section(tk, filedialog, parent, rows, common_background):
    """モニターごとの表示を選ぶ行を並べ、今の値を返す関数を返す。

    common_background は共通の背景の StringVar。動画の説明に使う。
    """
    fields = []

    def add(row):
        frame = tk.Frame(parent)
        frame.pack(fill="x", padx=4, pady=(4, 6))
        tk.Label(frame, text=row["label"]).grid(
            row=0, column=0, columnspan=4, sticky="w")
        mode = tk.StringVar(value=MONITOR_MODE_LABELS[row["mode"]])
        path = tk.StringVar(value=row["background"])
        menu = tk.OptionMenu(frame, mode, *MONITOR_MODE_LABELS.values())
        menu.configure(width=12)
        menu.grid(row=1, column=0, sticky="w")
        entry = tk.Entry(frame, textvariable=path, width=30)
        entry.grid(row=1, column=1, padx=2)

        def pick():
            video = _value_for(MONITOR_MODE_LABELS, mode.get()) == "video"
            types = (_VIDEO_TYPES,) if video else (_IMAGE_TYPES, _VIDEO_TYPES)
            _pick_file(filedialog, path, f"{row['label']}のファイル", *types)

        choose = tk.Button(frame, text="ファイルを選ぶ", command=pick)
        choose.grid(row=1, column=2, padx=2)
        clear = tk.Button(frame, text="無し", command=lambda: path.set(""))
        clear.grid(row=1, column=3, padx=2)
        hint = _note(tk, frame)
        hint.grid(row=2, column=0, columnspan=4, sticky="w")

        def refresh(*_):
            value = _value_for(MONITOR_MODE_LABELS, mode.get())
            state = "normal" if value in MONITOR_FILE_MODES else "disabled"
            for widget in (entry, choose, clear):
                widget.configure(state=state)
            hint.configure(text=monitor_hint(
                value, path.get(), common_background.get()))

        for var in (mode, path, common_background):
            var.trace_add("write", refresh)
        refresh()
        fields.append((row, mode, path))

    for row in rows:
        add(row)
    return lambda: [
        {**row, "mode": _value_for(MONITOR_MODE_LABELS, mode.get()),
         "background": path.get()} for row, mode, path in fields]


def _startup_section(tk, messagebox, root, parent, command):
    """「Windows の起動時に始める」のチェックを置き、保存する関数を返す。

    チェックには、いつもレジストリの本当の状態を見せる。別の場所の
    AreaMarker の登録があるときだけ、それを消すボタンも出す。
    """
    view = read_startup(command)
    var = tk.BooleanVar(value=view.checked)
    check = tk.Checkbutton(parent, text="Windows の起動時に始める", variable=var)
    check.pack(anchor="w", padx=4)
    note = _note(tk, parent)
    note.pack(anchor="w", padx=8, fill="x")

    def remove():
        try:
            show(change_startup(command, False))
        except OSError as exc:
            messagebox.showerror(
                "AreaMarker 設定", f"登録を消せませんでした。\n\n{exc}", parent=root)

    remove_button = tk.Button(parent, text="別の場所の登録を消す", command=remove)

    def show(new):
        nonlocal view
        view = new
        var.set(new.checked)
        check.configure(state="normal" if new.usable else "disabled")
        note.configure(text=new.note)
        if new.foreign:
            remove_button.pack(anchor="w", padx=8, after=note)
        else:
            remove_button.pack_forget()

    def save():
        wanted = var.get()
        if wanted == view.checked:
            show(read_startup(command))
            return
        try:
            show(change_startup(command, wanted))
        except (OSError, ValueError) as exc:
            show(read_startup(command))
            messagebox.showerror(
                "AreaMarker 設定",
                "「Windows の起動時に始める」を変更できませんでした。\n"
                f"ほかの設定は保存しました。\n\n{exc}", parent=root)
            return
        if wanted and view.note:
            # 登録しても、Windows の側で止められていると始まらない。
            messagebox.showwarning("AreaMarker 設定", view.note, parent=root)

    show(view)
    return save


def _wallpaper_note(monitors, output) -> str:
    """AreaMarker の画像が Windows の壁紙に残っているとき、戻し方を伝える文。"""
    from .wallpaper import shows_own_output

    if not shows_own_output(monitors, output):
        return ""
    return (
        "今の Windows の壁紙は、AreaMarker が作った画像です。代わりに"
        "デスクトップの色を背景に使っています。元の壁紙に戻すには、"
        "Windows の「設定」の「個人用設定」から「背景」を開き、"
        "画像を選び直してください。"
    )


def open_settings(config_path=None, on_saved=None, startup_command=None) -> None:
    """設定画面を開く（Tkinter）。保存すると、その場で表示に反映する。

    on_saved は、保存のあとに反映を行って結果の文を返す関数
    （reflect_saved を参照）。startup_command は、Windows の起動時に
    動かすコマンド（autostart.startup_command の結果）。無ければ、その
    チェックを出さない。
    """
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox

    from .monitors import list_monitors

    settings = load_settings(config_path)
    values = form_values(settings)
    connected = list_monitors()

    root = tk.Tk()
    root.title("AreaMarker 設定")

    root.rowconfigure(0, weight=1)
    root.columnconfigure(0, weight=1)
    viewport = tk.Frame(root)
    viewport.grid(row=0, column=0, sticky="nsew")
    viewport.rowconfigure(0, weight=1)
    viewport.columnconfigure(0, weight=1)

    canvas = tk.Canvas(viewport, highlightthickness=0)
    canvas.grid(row=0, column=0, sticky="nsew")
    vertical = tk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal = tk.Scrollbar(viewport, orient="horizontal", command=canvas.xview)
    horizontal.grid(row=1, column=0, sticky="ew")
    canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

    form = tk.Frame(canvas)
    canvas.create_window(0, 0, window=form, anchor="nw")
    form.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))

    def on_wheel(event) -> None:
        # 一覧と文字の欄は、自分の中身を動かす。
        if not isinstance(event.widget, (tk.Listbox, tk.Text)):
            steps = max(1, abs(event.delta) // 120)
            canvas.yview_scroll(-steps if event.delta > 0 else steps, "units")

    root.bind("<MouseWheel>", on_wheel)

    # ------------------------------------------------ 共通とモニターごと
    common_frame = tk.LabelFrame(form, text="共通の設定")
    common_frame.grid(row=0, column=0, sticky="ew", padx=8, pady=4)
    tk.Label(common_frame, text="リアルタイム演出").grid(
        row=0, column=0, sticky="w", padx=4, pady=2
    )
    effect_var = tk.StringVar(value=EFFECT_LABELS[values["animated_effect"]])
    tk.OptionMenu(common_frame, effect_var, *EFFECT_LABELS.values()).grid(
        row=0, column=1, sticky="w", pady=2
    )
    tk.Label(common_frame, text="背景（画像・動画）").grid(
        row=1, column=0, sticky="w", padx=4, pady=2
    )
    background_var = tk.StringVar(value=values["background"])
    tk.Entry(common_frame, textvariable=background_var, width=34).grid(
        row=1, column=1, sticky="w", pady=2
    )
    tk.Button(
        common_frame, text="ファイルを選ぶ",
        command=lambda: _pick_file(
            filedialog, background_var, "背景のファイル",
            _IMAGE_TYPES, _VIDEO_TYPES),
    ).grid(row=1, column=2, padx=2, pady=2)
    tk.Button(
        common_frame, text="無し", command=lambda: background_var.set("")
    ).grid(row=1, column=3, padx=2, pady=2)
    notes = [
        "背景を選ばなければ、今の Windows の壁紙がそのまま見えます。"
        "AreaMarker は Windows の壁紙の設定を変えません。",
        _wallpaper_note(connected, settings["output"]),
        "" if shutil.which("ffmpeg") else
        "動画を流すには ffmpeg が必要ですが、この PC では見つかりません。",
    ]
    _note(tk, common_frame, "\n".join(filter(None, notes))).grid(
        row=2, column=0, columnspan=4, sticky="w", padx=4, pady=2
    )

    monitors_frame = tk.LabelFrame(form, text="モニターごとの表示")
    monitors_frame.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
    rows = monitor_rows(connected, values["monitors"])
    gather_monitors = _monitor_section(
        tk, filedialog, monitors_frame, rows, background_var)
    away = away_note(rows, values["monitors"]) if rows else (
        "モニターの一覧を読めませんでした。保存してある設定はそのまま残ります。")
    if away:
        _note(tk, monitors_frame, away).pack(anchor="w", padx=4, pady=2)

    basic_frame = tk.LabelFrame(form, text="文字と起動")
    basic_frame.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
    text_var = tk.BooleanVar(value=values["text_enabled"])
    tk.Checkbutton(
        basic_frame, text="エリアの文字を表示する", variable=text_var
    ).pack(anchor="w", padx=4)
    save_startup = None if startup_command is None else _startup_section(
        tk, messagebox, root, basic_frame, startup_command)

    color_vars: dict[str, tk.StringVar] = {}
    swatches: dict[str, tk.Label] = {}
    area_enabled_vars: dict[str, tk.BooleanVar] = {}

    def pick_color(name: str) -> None:
        current = color_vars[name].get()
        rgb, hex_color = colorchooser.askcolor(
            color=current, title=f"{name} の色"
        )
        if hex_color:
            color_vars[name].set(color_to_hex(hex_color))
            swatches[name].configure(bg=color_vars[name].get())

    colors_frame = tk.LabelFrame(form, text="エリアの色と表示")
    colors_frame.grid(row=3, column=0, sticky="ew", padx=8, pady=4)
    for row, area in enumerate(DEFAULT_AREAS):
        tk.Label(colors_frame, text=area.name).grid(
            row=row, column=0, sticky="w", padx=4, pady=2
        )
        var = tk.StringVar(value=values["colors"][area.name])
        color_vars[area.name] = var
        swatch = tk.Label(
            colors_frame, bg=var.get(), width=4, relief="sunken"
        )
        swatch.grid(row=row, column=1, padx=4, pady=2)
        swatches[area.name] = swatch
        tk.Button(
            colors_frame,
            text="色を変更",
            command=lambda n=area.name: pick_color(n),
        ).grid(row=row, column=2, padx=4, pady=2)
        enabled_var = tk.BooleanVar(
            value=values["area_enabled"].get(area.name, DEFAULT_AREA_ENABLED)
        )
        area_enabled_vars[area.name] = enabled_var
        tk.Checkbutton(colors_frame, text="表示", variable=enabled_var).grid(
            row=row, column=3, padx=4, pady=2
        )

    style_frame = tk.LabelFrame(form, text="塗りと枠")
    style_frame.grid(row=4, column=0, sticky="ew", padx=8, pady=4)

    fill_var = tk.BooleanVar(value=values["fill_enabled"])
    tk.Checkbutton(style_frame, text="塗り", variable=fill_var).grid(
        row=0, column=0, sticky="w", padx=4, pady=2
    )
    tk.Label(style_frame, text="不透明度").grid(
        row=0, column=1, sticky="e", pady=2
    )
    area_opacity_var = tk.IntVar(value=values["area_opacity"])
    tk.Scale(
        style_frame,
        variable=area_opacity_var,
        from_=0,
        to=100,
        orient="horizontal",
        length=160,
    ).grid(row=0, column=2, sticky="w", pady=2)

    border_var = tk.BooleanVar(value=values["border_enabled"])
    tk.Checkbutton(style_frame, text="枠", variable=border_var).grid(
        row=1, column=0, sticky="w", padx=4, pady=2
    )
    border_color_var = tk.StringVar(value=values["border_color"])
    border_swatch = tk.Label(
        style_frame, bg=border_color_var.get(), width=4, relief="sunken"
    )
    border_swatch.grid(row=1, column=1, padx=4, pady=2)

    def pick_border_color() -> None:
        rgb, hex_color = colorchooser.askcolor(
            color=border_color_var.get(), title="枠の色"
        )
        if hex_color:
            border_color_var.set(color_to_hex(hex_color))
            border_swatch.configure(bg=border_color_var.get())

    tk.Button(
        style_frame, text="枠の色を変更", command=pick_border_color
    ).grid(row=1, column=2, sticky="w", padx=4, pady=2)
    tk.Label(style_frame, text="太さ").grid(
        row=1, column=3, sticky="e", pady=2
    )
    border_width_var = tk.StringVar(value=values["border_width"])
    tk.Entry(style_frame, textvariable=border_width_var, width=6).grid(
        row=1, column=4, sticky="w", pady=2
    )
    tk.Label(style_frame, text="不透明度").grid(
        row=1, column=5, sticky="e", pady=2
    )
    border_opacity_var = tk.IntVar(value=values["border_opacity"])
    tk.Scale(
        style_frame,
        variable=border_opacity_var,
        from_=0,
        to=100,
        orient="horizontal",
        length=160,
    ).grid(row=1, column=6, sticky="w", pady=2)

    design_frame = tk.Frame(style_frame)
    design_frame.grid(row=2, column=0, columnspan=7, sticky="w", padx=4, pady=4)
    tk.Label(design_frame, text="デザインテーマ").pack(side="left")
    theme_var = tk.StringVar(value="標準")
    tk.OptionMenu(design_frame, theme_var, "標準", *_STYLE_THEMES).pack(side="left")

    def preview_theme() -> None:
        style = theme_style(theme_var.get())
        for name, color in style["colors"].items():
            color_vars[name].set(color)
            swatches[name].configure(bg=color)
        border_color_var.set(style["border_color"])
        border_swatch.configure(bg=style["border_color"])
        area_opacity_var.set(style["area_opacity"])
        border_opacity_var.set(style["border_opacity"])
        border_width_var.set(str(style["border_width"]))

    tk.Button(design_frame, text="配色を反映", command=preview_theme).pack(side="left", padx=4)

    # ---------------------------------------------------- フォトフレーム
    pf_values = values["photoframe"]
    pf_frame = tk.LabelFrame(form, text="フォトフレーム")
    pf_frame.grid(row=5, column=0, sticky="ew", padx=8, pady=4)

    pf_enabled_var = tk.BooleanVar(value=pf_values["enabled"])
    tk.Checkbutton(
        pf_frame, text="フォトフレームを使う", variable=pf_enabled_var
    ).grid(row=0, column=0, sticky="w", padx=4, pady=2)

    tk.Label(pf_frame, text="対象フォルダ").grid(
        row=1, column=0, sticky="w", padx=4, pady=2
    )
    pf_folder_var = tk.StringVar(value=pf_values["source_folder"])
    tk.Entry(pf_frame, textvariable=pf_folder_var, width=44).grid(
        row=1, column=1, sticky="w", pady=2
    )
    pf_folder_buttons = tk.Frame(pf_frame)
    pf_folder_buttons.grid(row=1, column=2, sticky="w", pady=2)

    def pick_pf_folder() -> None:
        chosen = filedialog.askdirectory(title="フォトフレームの対象フォルダ")
        if chosen:
            pf_folder_var.set(chosen)

    tk.Button(
        pf_folder_buttons, text="フォルダを選ぶ", command=pick_pf_folder
    ).pack(side="left", padx=2)
    tk.Button(
        pf_folder_buttons,
        text="無し",
        command=lambda: pf_folder_var.set(""),
    ).pack(side="left", padx=2)

    tk.Label(pf_frame, text="画像の一覧").grid(
        row=2, column=0, sticky="nw", padx=4, pady=2
    )
    pf_images_box = tk.Listbox(pf_frame, height=5, width=56)
    pf_images_box.grid(row=2, column=1, sticky="w", pady=2)
    for image_path in pf_values["images"]:
        pf_images_box.insert("end", image_path)
    pf_image_buttons = tk.Frame(pf_frame)
    pf_image_buttons.grid(row=2, column=2, sticky="nw", pady=2)

    # 画像ごとの上書き（画面の入力の形で保持する）。
    pf_override_state: dict = {
        path: dict(entry)
        for path, entry in pf_values["per_image"].items()
    }
    pf_selected = {"path": None}

    def pf_image_paths() -> list:
        return list(pf_images_box.get(0, "end"))

    def add_pf_images() -> None:
        chosen = filedialog.askopenfilenames(
            title="フォトフレームの画像",
            filetypes=[
                ("画像ファイル", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                ("すべてのファイル", "*.*"),
            ],
        )
        existing = pf_image_paths()
        for path in chosen:
            if path not in existing:
                pf_images_box.insert("end", path)
                existing.append(path)

    def remove_pf_image() -> None:
        selection = pf_images_box.curselection()
        if not selection:
            return
        index = selection[0]
        path = pf_images_box.get(index)
        pf_images_box.delete(index)
        pf_override_state.pop(path, None)
        if pf_selected["path"] == path:
            pf_selected["path"] = None
            load_pf_image_panel()

    tk.Button(
        pf_image_buttons, text="画像を追加", command=add_pf_images
    ).pack(anchor="w", padx=2, pady=2)
    tk.Button(
        pf_image_buttons, text="選んだ画像を削除", command=remove_pf_image
    ).pack(anchor="w", padx=2, pady=2)

    tk.Label(pf_frame, text="順番").grid(
        row=3, column=0, sticky="w", padx=4, pady=2
    )
    pf_order_var = tk.StringVar(
        value=_label_for(PHOTOFRAME_ORDER_LABELS, pf_values["order"])
    )
    tk.OptionMenu(
        pf_frame,
        pf_order_var,
        *PHOTOFRAME_ORDER_LABELS.values(),
    ).grid(row=3, column=1, sticky="w", pady=2)

    tk.Label(pf_frame, text="切り替え間隔（秒）").grid(
        row=4, column=0, sticky="w", padx=4, pady=2
    )
    pf_interval_var = tk.StringVar(value=pf_values["interval"])
    tk.Entry(pf_frame, textvariable=pf_interval_var, width=12).grid(
        row=4, column=1, sticky="w", pady=2
    )

    tk.Label(pf_frame, text="演出").grid(
        row=5, column=0, sticky="w", padx=4, pady=2
    )
    pf_transition_var = tk.StringVar(
        value=_label_for(
            PHOTOFRAME_TRANSITION_LABELS, pf_values["transition"]
        )
    )
    tk.OptionMenu(
        pf_frame,
        pf_transition_var,
        *PHOTOFRAME_TRANSITION_LABELS.values(),
    ).grid(row=5, column=1, sticky="w", pady=2)

    tk.Label(pf_frame, text="演出の長さ（秒）").grid(
        row=6, column=0, sticky="w", padx=4, pady=2
    )
    pf_seconds_var = tk.StringVar(value=pf_values["transition_seconds"])
    tk.Entry(pf_frame, textvariable=pf_seconds_var, width=12).grid(
        row=6, column=1, sticky="w", pady=2
    )

    tk.Label(pf_frame, text="写り方").grid(
        row=7, column=0, sticky="w", padx=4, pady=2
    )
    pf_fit_var = tk.StringVar(
        value=_label_for(PHOTOFRAME_FIT_LABELS, pf_values["fit"])
    )
    tk.OptionMenu(
        pf_frame,
        pf_fit_var,
        *PHOTOFRAME_FIT_LABELS.values(),
    ).grid(row=7, column=1, sticky="w", pady=2)

    # 画像ごとの設定（選んだ画像だけの上書き）。
    pi_frame = tk.LabelFrame(pf_frame, text="画像ごとの設定")
    pi_frame.grid(
        row=8, column=0, columnspan=3, sticky="ew", padx=4, pady=4
    )
    pi_name_var = tk.StringVar(value="（画像が選ばれていません）")
    tk.Label(pi_frame, textvariable=pi_name_var).grid(
        row=0, column=0, columnspan=4, sticky="w", padx=4, pady=2
    )
    tk.Label(pi_frame, text="間隔（秒、空欄で全体と同じ）").grid(
        row=1, column=0, sticky="w", padx=4, pady=2
    )
    pi_interval_var = tk.StringVar(value="")
    tk.Entry(pi_frame, textvariable=pi_interval_var, width=12).grid(
        row=1, column=1, sticky="w", pady=2
    )
    tk.Label(pi_frame, text="演出").grid(
        row=1, column=2, sticky="e", pady=2
    )
    pi_transition_var = tk.StringVar(value=PHOTOFRAME_INHERIT_LABEL)
    tk.OptionMenu(
        pi_frame,
        pi_transition_var,
        PHOTOFRAME_INHERIT_LABEL,
        *PHOTOFRAME_TRANSITION_LABELS.values(),
    ).grid(row=1, column=3, sticky="w", pady=2)
    tk.Label(pi_frame, text="演出の長さ（秒、空欄で全体と同じ）").grid(
        row=2, column=0, sticky="w", padx=4, pady=2
    )
    pi_seconds_var = tk.StringVar(value="")
    tk.Entry(pi_frame, textvariable=pi_seconds_var, width=12).grid(
        row=2, column=1, sticky="w", pady=2
    )
    tk.Label(pi_frame, text="写り方").grid(
        row=2, column=2, sticky="e", pady=2
    )
    pi_fit_var = tk.StringVar(value=PHOTOFRAME_INHERIT_LABEL)
    tk.OptionMenu(
        pi_frame,
        pi_fit_var,
        PHOTOFRAME_INHERIT_LABEL,
        *PHOTOFRAME_FIT_LABELS.values(),
    ).grid(row=2, column=3, sticky="w", pady=2)
    pi_enabled_var = tk.BooleanVar(value=True)
    tk.Checkbutton(pi_frame, text="この画像を使う", variable=pi_enabled_var).grid(
        row=3, column=0, sticky="w", padx=4, pady=2
    )
    pi_buttons = tk.Frame(pi_frame)
    pi_buttons.grid(row=3, column=1, columnspan=3, sticky="w", pady=2)

    def load_pf_image_panel() -> None:
        path = pf_selected["path"]
        if path is None:
            pi_name_var.set("（画像が選ばれていません）")
            pi_interval_var.set("")
            pi_transition_var.set(PHOTOFRAME_INHERIT_LABEL)
            pi_seconds_var.set("")
            pi_fit_var.set(PHOTOFRAME_INHERIT_LABEL)
            pi_enabled_var.set(True)
            return
        pi_name_var.set(path)
        entry = pf_override_state.get(path) or {}
        pi_interval_var.set(entry.get("interval", ""))
        transition = entry.get("transition", "")
        pi_transition_var.set(
            _label_for(PHOTOFRAME_TRANSITION_LABELS, transition)
            if transition
            else PHOTOFRAME_INHERIT_LABEL
        )
        pi_seconds_var.set(entry.get("transition_seconds", ""))
        fit = entry.get("fit", "")
        pi_fit_var.set(
            _label_for(PHOTOFRAME_FIT_LABELS, fit)
            if fit
            else PHOTOFRAME_INHERIT_LABEL
        )
        pi_enabled_var.set(entry.get("enabled", True))

    def on_pf_image_select(_event=None) -> None:
        selection = pf_images_box.curselection()
        if not selection:
            return
        pf_selected["path"] = pf_images_box.get(selection[0])
        load_pf_image_panel()

    pf_images_box.bind("<<ListboxSelect>>", on_pf_image_select)

    def apply_pf_image() -> None:
        path = pf_selected["path"]
        if path is None:
            return
        transition_label = pi_transition_var.get()
        fit_label = pi_fit_var.get()
        pf_override_state[path] = {
            "interval": pi_interval_var.get(),
            "transition": (
                ""
                if transition_label == PHOTOFRAME_INHERIT_LABEL
                else _value_for(PHOTOFRAME_TRANSITION_LABELS, transition_label)
            ),
            "transition_seconds": pi_seconds_var.get(),
            "fit": (
                ""
                if fit_label == PHOTOFRAME_INHERIT_LABEL
                else _value_for(PHOTOFRAME_FIT_LABELS, fit_label)
            ),
            "enabled": pi_enabled_var.get(),
        }

    def clear_pf_image() -> None:
        path = pf_selected["path"]
        if path is None:
            return
        pf_override_state.pop(path, None)
        load_pf_image_panel()

    tk.Button(
        pi_buttons, text="この画像に適用", command=apply_pf_image
    ).pack(side="left", padx=2)
    tk.Button(
        pi_buttons, text="個別設定を解除", command=clear_pf_image
    ).pack(side="left", padx=2)

    def gather_photoframe() -> dict:
        return {
            "enabled": pf_enabled_var.get(),
            "source_folder": pf_folder_var.get(),
            "images": pf_image_paths(),
            "order": _value_for(
                PHOTOFRAME_ORDER_LABELS, pf_order_var.get()
            ),
            "interval": pf_interval_var.get(),
            "transition": _value_for(
                PHOTOFRAME_TRANSITION_LABELS, pf_transition_var.get()
            ),
            "transition_seconds": pf_seconds_var.get(),
            "fit": _value_for(PHOTOFRAME_FIT_LABELS, pf_fit_var.get()),
            "per_image": {
                path: dict(entry)
                for path, entry in pf_override_state.items()
            },
        }

    def show_photoframe(pf_form: dict) -> None:
        pf_enabled_var.set(pf_form["enabled"])
        pf_folder_var.set(pf_form["source_folder"])
        pf_images_box.delete(0, "end")
        for image_path in pf_form["images"]:
            pf_images_box.insert("end", image_path)
        pf_order_var.set(
            _label_for(PHOTOFRAME_ORDER_LABELS, pf_form["order"])
        )
        pf_interval_var.set(pf_form["interval"])
        pf_transition_var.set(
            _label_for(PHOTOFRAME_TRANSITION_LABELS, pf_form["transition"])
        )
        pf_seconds_var.set(pf_form["transition_seconds"])
        pf_fit_var.set(_label_for(PHOTOFRAME_FIT_LABELS, pf_form["fit"]))
        pf_override_state.clear()
        pf_override_state.update(
            {
                path: dict(entry)
                for path, entry in pf_form["per_image"].items()
            }
        )
        pf_selected["path"] = None
        load_pf_image_panel()

    pf_action_buttons = tk.Frame(pf_frame)
    pf_action_buttons.grid(
        row=9, column=0, columnspan=3, sticky="w", padx=4, pady=4
    )

    def apply_omakase() -> None:
        try:
            updated = omakase_form_values(
                {"photoframe": gather_photoframe()}
            )
        except ValueError as exc:
            messagebox.showerror("AreaMarker 設定", str(exc), parent=root)
            return
        show_photoframe(updated["photoframe"])

    def apply_bulk() -> None:
        try:
            updated = bulk_photoframe_form_values(
                {"photoframe": gather_photoframe()}
            )
        except ValueError as exc:
            messagebox.showerror("AreaMarker 設定", str(exc), parent=root)
            return
        show_photoframe(updated["photoframe"])

    tk.Button(
        pf_action_buttons, text="おまかせ", command=apply_omakase
    ).pack(side="left", padx=2)
    tk.Button(
        pf_action_buttons,
        text="全体の設定を全画像に反映",
        command=apply_bulk,
    ).pack(side="left", padx=2)

    load_pf_image_panel()

    # ---------------------------------------------------- ウィジェット
    widget_frame = tk.LabelFrame(form, text="ウィジェット")
    widget_frame.grid(row=6, column=0, sticky="ew", padx=8, pady=4)

    # ウィジェットの並びは内部の形（正規化済み）で保持し、一覧と
    # JSON 編集はこの状態との変換で賄う（変換は非 GUI の関数に寄せる）。
    widget_state: dict = {"items": widgets_from_form(values["widgets"])}

    tk.Label(widget_frame, text="ウィジェットの一覧").grid(
        row=0, column=0, sticky="nw", padx=4, pady=2
    )
    widgets_box = tk.Listbox(widget_frame, height=5, width=56)
    widgets_box.grid(row=0, column=1, sticky="w", pady=2)
    widget_buttons = tk.Frame(widget_frame)
    widget_buttons.grid(row=0, column=2, sticky="nw", pady=2)

    tk.Label(widget_frame, text="種別").grid(
        row=1, column=0, sticky="w", padx=4, pady=2
    )
    widget_type_var = tk.StringVar(value=WIDGET_TYPES[0])
    tk.OptionMenu(
        widget_frame,
        widget_type_var,
        *WIDGET_TYPES,
        WIDGET_TYPE_PLUGIN,
    ).grid(row=1, column=1, sticky="w", pady=2)
    plugin_name_var = tk.StringVar(value="")
    tk.Entry(widget_frame, textvariable=plugin_name_var, width=20).grid(
        row=1, column=2, sticky="w", pady=2
    )
    tk.Label(widget_frame, text="（plugin のとき名前）").grid(
        row=1, column=3, sticky="w", pady=2
    )

    tk.Label(widget_frame, text="選択中の JSON").grid(
        row=2, column=0, sticky="nw", padx=4, pady=2
    )
    widget_json_text = tk.Text(widget_frame, height=6, width=56)
    widget_json_text.grid(row=2, column=1, sticky="w", pady=2)
    widget_json_buttons = tk.Frame(widget_frame)
    widget_json_buttons.grid(row=2, column=2, sticky="nw", pady=2)

    def widget_label(entry: dict) -> str:
        state = "有効" if entry["enabled"] else "無効"
        return f"{entry['id']} / {entry['type']} / {state}"

    def selected_widget_index():
        selection = widgets_box.curselection()
        if not selection:
            return None
        index = selection[0]
        if index >= len(widget_state["items"]):
            return None
        return index

    def load_widget_panel() -> None:
        index = selected_widget_index()
        widget_json_text.delete("1.0", "end")
        if index is None:
            return
        widget_json_text.insert(
            "1.0",
            json.dumps(
                widget_state["items"][index],
                ensure_ascii=False,
                indent=2,
            ),
        )

    def refresh_widgets(keep_index=None) -> None:
        widgets_box.delete(0, "end")
        for entry in widget_state["items"]:
            widgets_box.insert("end", widget_label(entry))
        if keep_index is not None and 0 <= keep_index < len(
            widget_state["items"]
        ):
            widgets_box.selection_set(keep_index)
        load_widget_panel()

    def on_widget_select(_event=None) -> None:
        load_widget_panel()

    widgets_box.bind("<<ListboxSelect>>", on_widget_select)

    def add_widget_gui() -> None:
        try:
            widget_state["items"] = add_widget(
                widget_state["items"],
                widget_type_var.get(),
                plugin_name_var.get(),
            )
        except ValueError as exc:
            messagebox.showerror("AreaMarker 設定", str(exc), parent=root)
            return
        refresh_widgets(keep_index=len(widget_state["items"]) - 1)

    def remove_widget_gui() -> None:
        index = selected_widget_index()
        if index is None:
            return
        widget_id = widget_state["items"][index]["id"]
        widget_state["items"] = remove_widget(
            widget_state["items"], widget_id
        )
        refresh_widgets()

    def toggle_widget_gui() -> None:
        index = selected_widget_index()
        if index is None:
            return
        entry = widget_state["items"][index]
        widget_state["items"] = set_widget_enabled(
            widget_state["items"], entry["id"], not entry["enabled"]
        )
        refresh_widgets(keep_index=index)

    def apply_widget_json() -> None:
        index = selected_widget_index()
        if index is None:
            return
        text = widget_json_text.get("1.0", "end").strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            messagebox.showerror(
                "AreaMarker 設定",
                f"ウィジェットの JSON が壊れています: {exc}",
                parent=root,
            )
            return
        if not isinstance(parsed, dict):
            messagebox.showerror(
                "AreaMarker 設定",
                "ウィジェットの JSON は 1 件分のオブジェクト"
                "（{...}）にしてください",
                parent=root,
            )
            return
        items = [dict(entry) for entry in widget_state["items"]]
        items[index] = parsed
        widget_state["items"] = widgets_from_form(
            {"widgets_json": json.dumps(items, ensure_ascii=False)}
        )
        refresh_widgets(keep_index=index)

    tk.Button(
        widget_buttons, text="追加", command=add_widget_gui
    ).pack(anchor="w", padx=2, pady=2)
    tk.Button(
        widget_buttons, text="選んだウィジェットを削除",
        command=remove_widget_gui,
    ).pack(anchor="w", padx=2, pady=2)
    tk.Button(
        widget_buttons, text="有効／無効を切り替え",
        command=toggle_widget_gui,
    ).pack(anchor="w", padx=2, pady=2)
    tk.Button(
        widget_json_buttons, text="JSON を反映", command=apply_widget_json
    ).pack(anchor="w", padx=2, pady=2)

    refresh_widgets()

    # ---------------------------------------------------- 細かい設定
    detail_frame = tk.LabelFrame(form, text="細かい設定")
    detail_frame.grid(row=7, column=0, sticky="ew", padx=8, pady=4)
    tk.Label(detail_frame, text="監視の間隔（秒）").grid(
        row=0, column=0, sticky="w", padx=4, pady=2
    )
    interval_var = tk.StringVar(value=values["watch_interval"])
    tk.Entry(detail_frame, textvariable=interval_var, width=12).grid(
        row=0, column=1, sticky="w", pady=2
    )
    animation_var = tk.BooleanVar(value=values["animation_enabled"])
    tk.Checkbutton(
        detail_frame, text="切り替わりアニメーション", variable=animation_var
    ).grid(row=1, column=0, sticky="w", padx=4, pady=2)
    tk.Label(detail_frame, text="フレーム数").grid(
        row=1, column=1, sticky="e", pady=2
    )
    frames_var = tk.StringVar(value=values["animation_frames"])
    tk.Entry(detail_frame, textvariable=frames_var, width=8).grid(
        row=1, column=2, sticky="w", pady=2
    )

    output_frame = tk.LabelFrame(
        form, text="画像の書き出し（build / apply コマンド用）")
    output_frame.grid(row=8, column=0, sticky="ew", padx=8, pady=4)
    width_var = tk.StringVar(value=values["width"])
    height_var = tk.StringVar(value=values["height"])
    output_var = tk.StringVar(value=values["output"])
    for row, (text, var, width) in enumerate((
        ("幅（空欄で自動）", width_var, 12),
        ("高さ（空欄で自動）", height_var, 12),
        ("出力先", output_var, 40),
    )):
        tk.Label(output_frame, text=text).grid(
            row=row, column=0, sticky="w", padx=4, pady=2
        )
        tk.Entry(output_frame, textvariable=var, width=width).grid(
            row=row, column=1, sticky="w", pady=2
        )

    def gather() -> dict:
        return {
            "width": width_var.get(),
            "height": height_var.get(),
            "output": output_var.get(),
            "colors": {name: var.get() for name, var in color_vars.items()},
            "area_enabled": {
                name: var.get() for name, var in area_enabled_vars.items()
            },
            "area_opacity": area_opacity_var.get(),
            "fill_enabled": fill_var.get(),
            "border_enabled": border_var.get(),
            "border_color": border_color_var.get(),
            "border_width": border_width_var.get(),
            "border_opacity": border_opacity_var.get(),
            "background": background_var.get(),
            "monitors": values["monitors"],
            "monitor_rows": gather_monitors(),
            "text_enabled": text_var.get(),
            "photoframe": gather_photoframe(),
            "widgets": widgets_form_values(widget_state["items"]),
            "watch_interval": interval_var.get(),
            "animation_enabled": animation_var.get(),
            "animated_effect": next((k for k, label in EFFECT_LABELS.items() if label == effect_var.get()), "off"),
            "animation_frames": frames_var.get(),
        }

    def on_save() -> None:
        save_and_report(gather(), config_path, on_saved, messagebox, root,
                        after_save=save_startup)

    buttons = tk.Frame(root)
    buttons.grid(row=1, column=0, pady=8)
    tk.Button(buttons, text="保存する", command=on_save).pack(
        side="left", padx=4
    )
    tk.Button(buttons, text="閉じる", command=root.destroy).pack(
        side="left", padx=4
    )

    root.update_idletasks()
    width = min(form.winfo_reqwidth() + vertical.winfo_reqwidth() + 12,
                int(root.winfo_screenwidth() * 0.9))
    height = min(form.winfo_reqheight() + buttons.winfo_reqheight() + 36,
                 int(root.winfo_screenheight() * 0.85))
    root.geometry(f"{width}x{height}")
    root.mainloop()
