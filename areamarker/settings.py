"""設定画面 (Tkinter) と、設定値の変換・読み書き。

画面で編集できる項目:

- エリアごとの色（アプリ／フォルダ／文書／画像／圧縮／その他。
  色の選択ダイアログで変更）
- 解像度（幅・高さ。空欄なら自動）
- 出力先
- 監視の間隔（秒）
- 切り替わりアニメーションの有無とフレーム数

読み書きは config.py の areamarker.json 形式に合わせる。config.py が
持つ width / height / output / colors に加えて、監視とアニメーションの
キーを足して保存する（config.load_config は知らないキーを無視するので、
既存の読み込みは壊れない）。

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


# ------------------------------------------------------------ 設定の形


def default_settings() -> dict:
    """設定画面が扱う設定一式を既定値で返す。

    colors は全エリア分の "#RRGGBB" を持つ（画面で常に色を見せるため）。
    """
    return {
        "width": None,
        "height": None,
        "output": DEFAULT_OUTPUT,
        "colors": {area.name: rgb_to_hex(area.color) for area in DEFAULT_AREAS},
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
    監視とアニメーションのキーは生の JSON から読む。ファイルが無ければ
    既定値、JSON が壊れていれば ValueError（config 側と同じ扱い）。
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
    return settings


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


def form_values(settings: dict) -> dict:
    """設定一式を画面の入力欄の値（文字列中心）にする。"""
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
    output = str(values.get("output", "")).strip()
    return {
        "width": parse_dimension(values.get("width", "")),
        "height": parse_dimension(values.get("height", "")),
        "output": output or DEFAULT_OUTPUT,
        "colors": colors,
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
    from tkinter import colorchooser, messagebox

    settings = load_settings(config_path)
    values = form_values(settings)

    root = tk.Tk()
    root.title("AreaMarker 設定")

    color_vars: dict[str, tk.StringVar] = {}
    swatches: dict[str, tk.Label] = {}

    def pick_color(name: str) -> None:
        current = color_vars[name].get()
        rgb, hex_color = colorchooser.askcolor(
            color=current, title=f"{name} の色"
        )
        if hex_color:
            color_vars[name].set(color_to_hex(hex_color))
            swatches[name].configure(bg=color_vars[name].get())

    colors_frame = tk.LabelFrame(root, text="エリアの色")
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

    tk.Label(root, text="幅（空欄で自動）").grid(
        row=1, column=0, sticky="w", padx=8, pady=2
    )
    width_var = tk.StringVar(value=values["width"])
    tk.Entry(root, textvariable=width_var, width=12).grid(
        row=1, column=1, sticky="w", pady=2
    )
    tk.Label(root, text="高さ（空欄で自動）").grid(
        row=2, column=0, sticky="w", padx=8, pady=2
    )
    height_var = tk.StringVar(value=values["height"])
    tk.Entry(root, textvariable=height_var, width=12).grid(
        row=2, column=1, sticky="w", pady=2
    )

    tk.Label(root, text="出力先").grid(
        row=3, column=0, sticky="w", padx=8, pady=2
    )
    output_var = tk.StringVar(value=values["output"])
    tk.Entry(root, textvariable=output_var, width=40).grid(
        row=3, column=1, columnspan=2, sticky="w", pady=2
    )

    tk.Label(root, text="監視の間隔（秒）").grid(
        row=4, column=0, sticky="w", padx=8, pady=2
    )
    interval_var = tk.StringVar(value=values["watch_interval"])
    tk.Entry(root, textvariable=interval_var, width=12).grid(
        row=4, column=1, sticky="w", pady=2
    )

    animation_var = tk.BooleanVar(value=values["animation_enabled"])
    tk.Checkbutton(root, text="切り替わりアニメーション", variable=animation_var).grid(
        row=5, column=0, sticky="w", padx=8, pady=2
    )
    tk.Label(root, text="フレーム数").grid(
        row=5, column=1, sticky="e", pady=2
    )
    frames_var = tk.StringVar(value=values["animation_frames"])
    tk.Entry(root, textvariable=frames_var, width=8).grid(
        row=5, column=2, sticky="w", pady=2
    )

    def gather() -> dict:
        return {
            "width": width_var.get(),
            "height": height_var.get(),
            "output": output_var.get(),
            "colors": {name: var.get() for name, var in color_vars.items()},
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
    buttons.grid(row=6, column=0, columnspan=3, pady=8)
    tk.Button(buttons, text="保存して壁紙を作り直す", command=on_save).pack(
        side="left", padx=4
    )
    tk.Button(buttons, text="閉じる", command=root.destroy).pack(
        side="left", padx=4
    )

    root.mainloop()
