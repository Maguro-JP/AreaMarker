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
- 背景（background。画像または動画ファイルを選ぶ。無しも選べる）
- 解像度（幅・高さ。空欄なら自動）
- 出力先
- 監視の間隔（秒）
- 切り替わりアニメーションの有無とフレーム数

読み書きは config.py の areamarker.json 形式に合わせる。config.py が
持つ width / height / output / colors に加えて、監視とアニメーションと
見た目（塗り・枠・背景・エリアのオンオフ）のキーを足して保存する
（config.load_config は知らないキーを無視するので、
既存の読み込みは壊れない）。見た目のキーの名前と形は描画側と共通。

値の変換（文字列 ⇔ 設定値、色の #RRGGBB ⇔ RGB）と読み書きは
GUI を開かずに試験できる関数に分けてある。GUI はそれを呼ぶだけにする。
"""

from __future__ import annotations

import json
from pathlib import Path

from .areas import DEFAULT_AREAS
from .config import CONFIG_FILENAME, DEFAULT_OUTPUT, load_config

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
        "watch_interval": DEFAULT_WATCH_INTERVAL,
        "animation_enabled": DEFAULT_ANIMATION_ENABLED,
        "animation_frames": DEFAULT_ANIMATION_FRAMES,
    }


def _config_path(path) -> Path:
    if path is not None:
        return Path(path)
    return Path.cwd() / CONFIG_FILENAME


def load_settings(path=None) -> dict:
    """areamarker.json から設定画面用の設定一式を読み込む。

    width / height / output / colors は config.load_config の検証を通し、
    監視とアニメーションと見た目のキーは生の JSON から読む。
    ファイルが無ければ既定値、JSON が壊れていれば ValueError
    （config 側と同じ扱い）。
    """
    settings = default_settings()
    cfg = load_config(path)
    settings["width"] = cfg["width"]
    settings["height"] = cfg["height"]
    settings["output"] = cfg["output"]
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
            _load_style(settings, data)
            _load_areas(settings, data)
    return settings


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
        "watch_interval": float(
            settings.get("watch_interval", DEFAULT_WATCH_INTERVAL)
        ),
        "animation_enabled": bool(
            settings.get("animation_enabled", DEFAULT_ANIMATION_ENABLED)
        ),
        "animation_frames": int(
            settings.get("animation_frames", DEFAULT_ANIMATION_FRAMES)
        ),
    }


def save_settings(settings: dict, path=None) -> Path:
    """設定一式を areamarker.json へ書き出し、書き出し先を返す。"""
    config_path = _config_path(path)
    data = settings_to_config(settings)
    if config_path.parent != Path(""):
        config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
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
        "watch_interval": "%g"
        % float(settings.get("watch_interval", DEFAULT_WATCH_INTERVAL)),
        "animation_enabled": bool(
            settings.get("animation_enabled", DEFAULT_ANIMATION_ENABLED)
        ),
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
        "background": parse_background(values.get("background", "")),
        "watch_interval": parse_interval(values.get("watch_interval", "")),
        "animation_enabled": bool(values.get("animation_enabled", True)),
        "animation_frames": parse_frames(values.get("animation_frames", "")),
    }


def apply_form(values: dict, path=None, rebuild=None) -> Path:
    """入力欄の値を保存し、壁紙を作り直して、壁紙のパスを返す。

    rebuild は config 形式の dict を受けて壁紙のパスを返す関数。
    省略時は cli.build_wallpaper を使う（試験では差し替えられる）。
    """
    settings = settings_from_form(values)
    save_settings(settings, path)
    cfg = settings_to_config(settings)
    if rebuild is None:
        from .cli import build_wallpaper

        rebuild = build_wallpaper
    return rebuild(cfg)


# ---------------------------------------------------------------- GUI


def open_settings(config_path=None) -> None:
    """設定画面を開く（Tkinter）。保存すると壁紙を作り直す。"""
    import tkinter as tk
    from tkinter import colorchooser, filedialog, messagebox

    settings = load_settings(config_path)
    values = form_values(settings)

    root = tk.Tk()
    root.title("AreaMarker 設定")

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

    colors_frame = tk.LabelFrame(root, text="エリアの色と表示")
    colors_frame.grid(row=0, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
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

    style_frame = tk.LabelFrame(root, text="塗りと枠")
    style_frame.grid(row=1, column=0, columnspan=3, sticky="ew", padx=8, pady=4)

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

    tk.Label(root, text="背景（画像・動画）").grid(
        row=2, column=0, sticky="w", padx=8, pady=2
    )
    background_var = tk.StringVar(value=values["background"])
    tk.Entry(root, textvariable=background_var, width=40).grid(
        row=2, column=1, sticky="w", pady=2
    )
    background_buttons = tk.Frame(root)
    background_buttons.grid(row=2, column=2, sticky="w", pady=2)

    def pick_background() -> None:
        chosen = filedialog.askopenfilename(
            title="背景のファイル",
            filetypes=[
                ("画像ファイル", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                ("動画ファイル", "*.mp4 *.mov *.webm *.mkv *.avi"),
                ("すべてのファイル", "*.*"),
            ],
        )
        if chosen:
            background_var.set(chosen)

    tk.Button(
        background_buttons, text="ファイルを選ぶ", command=pick_background
    ).pack(side="left", padx=2)
    tk.Button(
        background_buttons,
        text="無し",
        command=lambda: background_var.set(""),
    ).pack(side="left", padx=2)

    tk.Label(root, text="幅（空欄で自動）").grid(
        row=3, column=0, sticky="w", padx=8, pady=2
    )
    width_var = tk.StringVar(value=values["width"])
    tk.Entry(root, textvariable=width_var, width=12).grid(
        row=3, column=1, sticky="w", pady=2
    )
    tk.Label(root, text="高さ（空欄で自動）").grid(
        row=4, column=0, sticky="w", padx=8, pady=2
    )
    height_var = tk.StringVar(value=values["height"])
    tk.Entry(root, textvariable=height_var, width=12).grid(
        row=4, column=1, sticky="w", pady=2
    )

    tk.Label(root, text="出力先").grid(
        row=5, column=0, sticky="w", padx=8, pady=2
    )
    output_var = tk.StringVar(value=values["output"])
    tk.Entry(root, textvariable=output_var, width=40).grid(
        row=5, column=1, columnspan=2, sticky="w", pady=2
    )

    tk.Label(root, text="監視の間隔（秒）").grid(
        row=6, column=0, sticky="w", padx=8, pady=2
    )
    interval_var = tk.StringVar(value=values["watch_interval"])
    tk.Entry(root, textvariable=interval_var, width=12).grid(
        row=6, column=1, sticky="w", pady=2
    )

    animation_var = tk.BooleanVar(value=values["animation_enabled"])
    tk.Checkbutton(root, text="切り替わりアニメーション", variable=animation_var).grid(
        row=7, column=0, sticky="w", padx=8, pady=2
    )
    tk.Label(root, text="フレーム数").grid(
        row=7, column=1, sticky="e", pady=2
    )
    frames_var = tk.StringVar(value=values["animation_frames"])
    tk.Entry(root, textvariable=frames_var, width=8).grid(
        row=7, column=2, sticky="w", pady=2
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
            "watch_interval": interval_var.get(),
            "animation_enabled": animation_var.get(),
            "animation_frames": frames_var.get(),
        }

    def on_save() -> None:
        try:
            out = apply_form(gather(), config_path)
        except ValueError as exc:
            messagebox.showerror("AreaMarker 設定", str(exc), parent=root)
            return
        messagebox.showinfo(
            "AreaMarker 設定",
            f"保存して壁紙を作り直しました: {out}",
            parent=root,
        )

    buttons = tk.Frame(root)
    buttons.grid(row=8, column=0, columnspan=3, pady=8)
    tk.Button(buttons, text="保存して壁紙を作り直す", command=on_save).pack(
        side="left", padx=4
    )
    tk.Button(buttons, text="閉じる", command=root.destroy).pack(
        side="left", padx=4
    )

    root.mainloop()
