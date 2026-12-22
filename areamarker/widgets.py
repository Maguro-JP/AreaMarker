"""ウィジェットのエンジン: 設定の正規化・読み込み・描画。

壁紙の上に小さな情報パネル（時計・カレンダー・メモなど）を重ねる
ための仕組みの核。設定は areamarker.json の ``widgets`` 節（リスト）
で与える。1 件は次の形に正規化される:

    {"id": "clock1", "type": "clock", "enabled": True,
     "area": "エリア名 または None", "rect": [x0, y0, x1, y1] または None,
     "interval": 1.0, "options": {}}

- ``type``: 組み込み種別（``clock`` / ``calendar`` / ``sysinfo`` /
  ``memo``。実装は :mod:`areamarker.builtin_widgets`）または自作
  プラグイン ``"plugin:<名前>"``。
- 配置の優先順位: ``rect``（壁紙全体の座標）→ ``area``（そのエリアの
  パネル矩形の内側）→ 既定位置（画面右下に縦積み）。
- ``interval``: 更新間隔（秒）。None は種別ごとの既定を使う。

プラグインは、設定ファイルと同じフォルダの ``widgets/`` サブ
フォルダに ``<名前>.py`` を置く形式。モジュール契約は ``draw(ctx)``
関数（必須）と、任意の ``WIDGET_NAME`` / ``DEFAULT_INTERVAL`` /
``DEFAULT_OPTIONS``。詳しくはリポジトリ直下の ``WIDGETS.md``。

読み込みや描画の失敗は例外にせず、失敗として記録して他の
ウィジェットと壁紙全体を止めない（photoframe と同じ流儀）。
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import ImageDraw

from .render import _clamp_rect, _fit_text, _font_for, _parse_rect

__all__ = [
    "BUILTIN_TYPES",
    "DEFAULT_INTERVAL",
    "WidgetContext",
    "WidgetInstance",
    "default_plugin_dir",
    "default_widgets",
    "discover_plugins",
    "draw_widgets",
    "load_widget_instances",
    "min_refresh_interval",
    "normalize_widgets",
]

logger = logging.getLogger("areamarker.widgets")

#: 組み込みウィジェットの種別（実装は builtin_widgets 側）。
BUILTIN_TYPES = ("clock", "calendar", "sysinfo", "memo")

#: 種別ごとの既定が無い場合の更新間隔（秒）。
DEFAULT_INTERVAL = 60.0

#: プラグイン種別の接頭辞。
PLUGIN_PREFIX = "plugin:"

#: area 配置のとき、エリア矩形の内側に取る余白（ピクセル）。
AREA_PADDING = 12

#: 既定配置（右下の縦積み）の 1 件分の大きさと余白。
DEFAULT_WIDTH = 360
DEFAULT_HEIGHT = 140
DEFAULT_MARGIN = 24
DEFAULT_GAP = 12


# ---------------------------------------------------------------------------
# 設定の正規化
# ---------------------------------------------------------------------------

def default_widgets() -> list:
    """widgets 節の既定値を新しい list で返す（既定は空）。"""
    return []


def _positive_number(value):
    """正の数なら float にした値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def _normalize_rect(value):
    """rect を [x0, y0, x1, y1]（int のリスト）に正規化する。"""
    rect = _parse_rect(value)
    if rect is None:
        return None
    return [int(v) for v in rect]


def normalize_widgets(raw) -> list:
    """widgets 節の生データを正規化する。

    リストで無い入力は空リストに倒す。要素が dict で無い、または
    ``type`` が文字列で無い要素は落とす。不正な項目は photoframe と
    同じ流儀で黙って安全な既定に倒す。``id`` が無ければ ``type`` と
    連番から生成し、重複は連番を付け直して避ける。
    """
    if not isinstance(raw, list):
        return []
    result: list = []
    used_ids: set = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        wtype = entry.get("type")
        if not isinstance(wtype, str) or not wtype.strip():
            continue
        wtype = wtype.strip()
        wid = entry.get("id")
        if not isinstance(wid, str) or not wid.strip():
            wid = f"{wtype.replace(':', '-')}-{index + 1}"
        else:
            wid = wid.strip()
        base, suffix = wid, 2
        while wid in used_ids:
            wid = f"{base}-{suffix}"
            suffix += 1
        used_ids.add(wid)
        enabled = entry.get("enabled")
        if not isinstance(enabled, bool):
            enabled = True
        area = entry.get("area")
        if not isinstance(area, str) or not area.strip():
            area = None
        else:
            area = area.strip()
        options = entry.get("options")
        if not isinstance(options, dict):
            options = {}
        result.append({
            "id": wid,
            "type": wtype,
            "enabled": enabled,
            "area": area,
            "rect": _normalize_rect(entry.get("rect")),
            "interval": _positive_number(entry.get("interval")),
            "options": dict(options),
        })
    return result


# ---------------------------------------------------------------------------
# 描画コンテキスト
# ---------------------------------------------------------------------------

class WidgetContext:
    """ウィジェットの ``draw(ctx)`` に渡す描画の道具一式。

    - ``image``: 描画先の PIL 画像（壁紙全体）
    - ``draw``: ``image`` に対する ``ImageDraw``
    - ``rect``: このウィジェットに割り当てられた (x0, y0, x1, y1)
    - ``width`` / ``height``: ``rect`` の幅と高さ
    - ``now``: 描画時刻（datetime）
    - ``options``: 設定の ``options``（種別の既定と合成済み）
    - ``widget_id`` / ``widget_type``: 設定の id と type
    """

    def __init__(self, image, draw, rect, now=None, options=None,
                 widget_id="", widget_type=""):
        self.image = image
        self.draw = draw
        self.rect = tuple(int(v) for v in rect)
        self.now = now if now is not None else datetime.now()
        self.options = dict(options) if isinstance(options, dict) else {}
        self.widget_id = widget_id
        self.widget_type = widget_type

    @property
    def width(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> int:
        return self.rect[3] - self.rect[1]

    def font(self, size, bold=False):
        """大きさ ``size`` のフォントを返す（render の選択規則を共用）。"""
        size = max(8, int(size))
        return _font_for("", size, bold=bold)

    def text(self, xy, s, size=20, color=(255, 255, 255), bold=False):
        """文字列 ``s`` を ``xy``（rect 左上からの相対座標も可）に描く。

        ``xy`` はそのまま ``ImageDraw.text`` の座標として使う。
        利用側は通常 ``(ctx.rect[0] + 余白, ctx.rect[1] + 余白)`` の
        ように絶対座標で渡す。
        """
        s = str(s)
        self.draw.text(xy, s, font=_font_for(s, max(8, int(size)),
                                             bold=bold),
                       fill=color)

    def log(self, message):
        """標準の logging（areamarker.widgets ロガー）へ記録する。"""
        logger.info("[%s] %s", self.widget_id or self.widget_type,
                    message)


# ---------------------------------------------------------------------------
# 読み込んだウィジェット
# ---------------------------------------------------------------------------

@dataclass
class WidgetInstance:
    """読み込み済みウィジェット 1 件。

    ``draw`` は ``draw(ctx)`` を呼べる物（関数、または ``draw``
    メソッドを持つオブジェクトをそのメソッドに解決した物）。
    読み込みに失敗した場合は ``draw`` が None で ``error`` に理由が
    入る。``interval`` は実効の更新間隔（秒）。
    """

    spec: dict
    draw: object = None
    error: str | None = None
    interval: float = DEFAULT_INTERVAL
    options: dict = field(default_factory=dict)

    @property
    def widget_id(self) -> str:
        return str(self.spec.get("id", ""))

    @property
    def widget_type(self) -> str:
        return str(self.spec.get("type", ""))

    @property
    def enabled(self) -> bool:
        return bool(self.spec.get("enabled", True))


def _coerce_entry(entry):
    """ウィジェット実装の表現を (draw, interval, options) に揃える。

    受け付ける形: 関数そのもの／``draw`` メソッドを持つオブジェクト／
    ``{"draw": ..., "interval": ..., "options": ...}`` の dict。
    揃えられない場合は (None, None, {})。
    """
    if entry is None:
        return None, None, {}
    if isinstance(entry, dict):
        draw = entry.get("draw")
        interval = _positive_number(
            entry.get("interval", entry.get("default_interval")))
        options = entry.get("options", entry.get("default_options"))
        if not isinstance(options, dict):
            options = {}
        draw, _sub_interval, sub_options = _coerce_entry(draw) \
            if not callable(draw) else (draw, None, {})
        if draw is None:
            return None, interval, options
        merged = dict(sub_options)
        merged.update(options)
        return draw, interval, merged
    if callable(entry):
        return entry, None, {}
    draw = getattr(entry, "draw", None)
    if callable(draw):
        return draw, None, {}
    return None, None, {}


# ---------------------------------------------------------------------------
# 組み込みウィジェットの解決
# ---------------------------------------------------------------------------

def _resolve_builtin(wtype):
    """組み込み種別を (draw, interval, options, error) に解決する。

    builtin_widgets モジュール（班B）の公開形の揺れを吸収する:
    ``BUILTIN_WIDGETS`` 等の dict、``get_widget`` 等の取得関数、
    種別名の関数／クラスを順に探す。import は遅延させるので、
    モジュールが無くてもプラグインだけは使える。文字列で指す import は
    PyInstaller が見つけられず exe から抜けるので、import 文で書く。
    """
    try:
        from . import builtin_widgets as module
    except Exception as exc:  # モジュール自体が無い・壊れている
        return None, None, {}, \
            f"組み込みウィジェット {wtype} を読み込めません: {exc}"
    entry = None
    for attr in ("BUILTIN_WIDGETS", "WIDGETS", "REGISTRY",
                 "BUILTIN_WIDGET_TYPES"):
        table = getattr(module, attr, None)
        if isinstance(table, dict) and wtype in table:
            entry = table[wtype]
            break
    if entry is None:
        for getter_name in ("get_widget", "create_widget", "resolve",
                            "get_builtin_widget"):
            getter = getattr(module, getter_name, None)
            if callable(getter):
                try:
                    entry = getter(wtype)
                except Exception:
                    entry = None
                if entry is not None:
                    break
    if entry is None:
        for name in (f"draw_{wtype}", wtype, f"{wtype}_widget",
                     f"{wtype.capitalize()}Widget"):
            candidate = getattr(module, name, None)
            if candidate is not None:
                entry = candidate
                break
    if entry is None:
        return None, None, {}, \
            f"組み込みウィジェット {wtype} が見つかりません"
    if isinstance(entry, type):  # クラスならインスタンス化する
        try:
            entry = entry()
        except Exception as exc:
            return None, None, {}, \
                f"組み込みウィジェット {wtype} の初期化に失敗: {exc}"
    draw, interval, options = _coerce_entry(entry)
    if interval is None:
        # 実装オブジェクト自身が持つ既定（ClockWidget.DEFAULT_INTERVAL
        # など）を拾う。
        interval = _positive_number(
            getattr(entry, "DEFAULT_INTERVAL", None))
    if interval is None:
        table = getattr(module, "DEFAULT_INTERVALS", None)
        if not isinstance(table, dict):
            table = getattr(module, "WIDGET_INTERVALS", None)
        if isinstance(table, dict):
            interval = _positive_number(table.get(wtype))
    if interval is None:
        interval = _positive_number(
            getattr(module, f"{wtype.upper()}_DEFAULT_INTERVAL", None))
    if draw is None:
        return None, interval, options, \
            f"組み込みウィジェット {wtype} に draw がありません"
    return draw, interval, options, None


# ---------------------------------------------------------------------------
# プラグインの発見と読み込み
# ---------------------------------------------------------------------------

def default_plugin_dir(config_path=None) -> Path:
    """プラグインフォルダの既定位置を返す。

    設定ファイル（areamarker.json）と同じフォルダの ``widgets/``
    サブフォルダ。``config_path`` が無ければカレントディレクトリを
    設定ファイルのあるフォルダとみなす。
    """
    if config_path is not None:
        base = Path(config_path).expanduser()
        folder = base if base.is_dir() else base.parent
    else:
        folder = Path.cwd()
    return folder / "widgets"


def discover_plugins(folder) -> dict:
    """フォルダ内のプラグインを 名前 -> パス の dict で返す。

    ``.py`` ファイルが対象で、隠しファイルと ``__init__`` は除く。
    フォルダが無ければ空 dict。
    """
    found: dict = {}
    try:
        base = Path(folder)
        if not base.is_dir():
            return found
        entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return found
    for entry in entries:
        if entry.suffix.lower() != ".py" or not entry.is_file():
            continue
        name = entry.stem
        if not name or name.startswith(".") or name == "__init__":
            continue
        found[name] = str(entry)
    return found


def _load_plugin_module(name, path):
    """プラグインファイルをモジュールとして読み込む。

    失敗したら例外を投げる（呼び出し側で失敗として記録する）。
    モジュール名にはパスのハッシュを混ぜ、同名プラグインの
    フォルダ違いが衝突しないようにする。
    """
    digest = hashlib.sha1(str(Path(path).resolve()).encode("utf-8")) \
        .hexdigest()[:12]
    module_name = f"areamarker_plugin_{name}_{digest}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"プラグインを読み込めません: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolve_plugin(name, plugin_dirs):
    """プラグインを (draw, interval, options, error) に解決する。"""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None, None, {}, f"プラグイン名が不正です: {name!r}"
    path = None
    for folder in plugin_dirs:
        found = discover_plugins(folder)
        if name in found:
            path = found[name]
            break
    if path is None:
        return None, None, {}, \
            f"プラグイン {name}.py が見つかりません" \
            f"（探した場所: {', '.join(str(d) for d in plugin_dirs)}）"
    try:
        module = _load_plugin_module(name, path)
    except Exception as exc:
        return None, None, {}, f"プラグイン {name} の読み込みに失敗: {exc}"
    draw = getattr(module, "draw", None)
    if not callable(draw):
        return None, None, {}, \
            f"プラグイン {name} に draw(ctx) 関数がありません"
    interval = _positive_number(getattr(module, "DEFAULT_INTERVAL", None))
    options = getattr(module, "DEFAULT_OPTIONS", None)
    if not isinstance(options, dict):
        options = {}
    return draw, interval, dict(options), None


# ---------------------------------------------------------------------------
# 読み込み
# ---------------------------------------------------------------------------

def load_widget_instances(specs, plugin_dirs=()) -> list:
    """正規化済み spec の並びからウィジェットを読み込む。

    読み込みに失敗した spec も、``draw=None`` かつ ``error`` に理由を
    入れたインスタンスとして返す（例外は投げない）。
    ``plugin_dirs`` が空なら :func:`default_plugin_dir` の場所を使う。
    """
    specs = normalize_widgets(specs)
    if plugin_dirs:
        dirs = [Path(d) for d in plugin_dirs]
    else:
        dirs = [default_plugin_dir()]
    loaded: list = []
    for spec in specs:
        wtype = spec["type"]
        if wtype.startswith(PLUGIN_PREFIX):
            draw, default_interval, default_options, error = \
                _resolve_plugin(wtype[len(PLUGIN_PREFIX):], dirs)
        elif wtype in BUILTIN_TYPES:
            draw, default_interval, default_options, error = \
                _resolve_builtin(wtype)
        else:
            draw, default_interval, default_options, error = \
                None, None, {}, f"未知のウィジェット種別です: {wtype}"
        options = dict(default_options)
        options.update(spec.get("options") or {})
        interval = spec.get("interval")
        if interval is None:
            interval = default_interval
        if interval is None:
            interval = DEFAULT_INTERVAL
        instance = WidgetInstance(
            spec=spec, draw=draw, error=error,
            interval=float(interval), options=options,
        )
        if error is not None:
            logger.warning("ウィジェット %s (%s) を読み込めません: %s",
                           spec["id"], wtype, error)
        loaded.append(instance)
    return loaded


def min_refresh_interval(loaded):
    """有効で読み込めたウィジェットの更新間隔の最小値を返す。

    対象が無ければ None。
    """
    values = []
    for instance in loaded or ():
        if not instance.enabled or instance.draw is None:
            continue
        interval = _positive_number(getattr(instance, "interval", None))
        if interval is not None:
            values.append(interval)
    return min(values) if values else None


# ---------------------------------------------------------------------------
# 描画
# ---------------------------------------------------------------------------

def _place_default(index, total, width, height):
    """既定配置（右下の縦積み）の ``index`` 件目の矩形を返す。

    積み重ね全体が画面の右下に収まるよう、開始位置を全体の高さから
    逆算し、上から下へ順に並べる。
    """
    w = max(40, min(DEFAULT_WIDTH, width - 2 * DEFAULT_MARGIN))
    h = max(30, min(DEFAULT_HEIGHT, height - 2 * DEFAULT_MARGIN))
    total_h = total * h + max(0, total - 1) * DEFAULT_GAP
    x1 = width - DEFAULT_MARGIN
    x0 = x1 - w
    top = height - DEFAULT_MARGIN - total_h
    y0 = max(DEFAULT_MARGIN, top) + index * (h + DEFAULT_GAP)
    y1 = y0 + h
    if y1 > height:
        y1 = height
    return (x0, y0, x1, y1)


def _resolve_rect(instance, area_rects, image_size,
                  default_index, default_total):
    """ウィジェットの描画矩形を決める（rect → area → 既定の順）。"""
    width, height = image_size
    spec = instance.spec
    if spec.get("rect") is not None:
        rect = _parse_rect(spec["rect"])
        if rect is not None:
            return _clamp_rect(rect, width, height)
    area = spec.get("area")
    if area and area_rects and area in area_rects:
        base = _parse_rect(area_rects[area])
        if base is not None:
            x0, y0, x1, y1 = base
            inset = (x0 + AREA_PADDING, y0 + AREA_PADDING,
                     x1 - AREA_PADDING, y1 - AREA_PADDING)
            if inset[2] > inset[0] and inset[3] > inset[1]:
                return _clamp_rect(inset, width, height)
            return _clamp_rect(base, width, height)
    return _place_default(default_index, default_total, width, height)


def _draw_error(image, rect, instance, message):
    """失敗したウィジェットの矩形にエラー表示を描く。"""
    draw = ImageDraw.Draw(image)
    x0, y0, x1, y1 = rect
    draw.rounded_rectangle([x0, y0, x1, y1], radius=10,
                           fill=(70, 30, 34), outline=(239, 83, 80),
                           width=2)
    name = instance.widget_id or instance.widget_type
    inner_w = max(10, (x1 - x0) - 16)
    title = f"ウィジェットを表示できません: {name}"
    title_font = _font_for(title, 15, bold=True)
    draw.text((x0 + 8, y0 + 6), _fit_text(draw, title, title_font,
                                          inner_w),
              font=title_font, fill=(255, 205, 205))
    summary = " ".join(str(message).split())
    body_font = _font_for(summary, 13)
    draw.text((x0 + 8, y0 + 28),
              _fit_text(draw, summary, body_font, inner_w),
              font=body_font, fill=(255, 235, 235))


def draw_widgets(image, loaded, area_rects, now=None) -> list:
    """読み込み済みウィジェットを壁紙画像へ描く。

    各ウィジェットは try/except で隔離し、失敗してもその矩形に
    エラー表示を出して続行する。``enabled=False`` は描かない。
    戻り値は 1 件ごとの結果 dict のリスト
    （``id`` / ``type`` / ``ok`` / ``skipped`` / ``error`` / ``rect``）。
    """
    if now is None:
        now = datetime.now()
    area_rects = area_rects or {}
    instances = list(loaded or ())
    # 既定配置の件数を先に数え、右下の縦積みの開始位置を決める。
    default_total = 0
    for instance in instances:
        if not instance.enabled:
            continue
        spec = instance.spec
        if spec.get("rect") is not None:
            continue
        if spec.get("area") and spec["area"] in area_rects:
            continue
        default_total += 1
    draw = ImageDraw.Draw(image)
    results: list = []
    default_index = 0
    for instance in instances:
        result = {
            "id": instance.widget_id,
            "type": instance.widget_type,
            "ok": False,
            "skipped": False,
            "error": None,
            "rect": None,
        }
        results.append(result)
        if not instance.enabled:
            result["skipped"] = True
            result["ok"] = True
            continue
        uses_default = not (
            instance.spec.get("rect") is not None
            or (instance.spec.get("area")
                and instance.spec["area"] in area_rects)
        )
        rect = _resolve_rect(instance, area_rects, image.size,
                             default_index, max(1, default_total))
        if uses_default:
            default_index += 1
        result["rect"] = rect
        if instance.draw is None:
            message = instance.error or "読み込めませんでした"
            result["error"] = message
            _draw_error(image, rect, instance, message)
            continue
        ctx = WidgetContext(
            image=image, draw=draw, rect=rect, now=now,
            options=instance.options or instance.spec.get("options"),
            widget_id=instance.widget_id,
            widget_type=instance.widget_type,
        )
        try:
            instance.draw(ctx)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            result["error"] = message
            logger.warning("ウィジェット %s (%s) の描画に失敗: %s",
                           instance.widget_id, instance.widget_type,
                           message)
            try:
                _draw_error(image, rect, instance, message)
            except Exception:
                logger.exception("エラー表示の描画にも失敗しました")
            continue
        result["ok"] = True
    return results
