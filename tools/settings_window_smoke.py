"""設定画面を本物の画面に出し、ページごとの画像を残して見本の動きを確かめる。

使い方: python -m tools.settings_window_smoke --out <画像を置くディレクトリ>

Windows の文字と拡大率での見え方は、ほかの OS の試験では分からないため、CI で
動かす。設定は一時のディレクトリに書き、利用者の設定には触れない。
"""
from __future__ import annotations

import argparse
import tempfile
import time
import tkinter as tk
from pathlib import Path

from PIL import ImageChops, ImageGrab

from areamarker import dpi, settings_window
from areamarker.config import load_config

#: 大きさが落ち着いて、見本が出るまでの時間（秒）。
SETTLE = 1.5


def pump(root, seconds):
    """seconds の間、ウィンドウを動かす。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.005)


def grab(widget, path=None):
    """widget のある所の、画面の画像。"""
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    image = ImageGrab.grab(
        (x, y, x + widget.winfo_width(), y + widget.winfo_height()))
    if path is not None:
        image.save(path)
    return image.convert("RGB")


def _register_group(root, window, out):
    """グループを作り、デスクトップのアイコンを全て入れて、その内容を返す。"""
    window.show_page("group")
    page = window.pages["group"]
    page.add()
    for index in range(len(page.free)):
        page.others.choose(index)
    names = list(page.free)
    print(f"desktop icons {names}", flush=True)
    if names:
        page.put()
    page.one["name"].set("Smoke")
    pump(root, SETTLE)
    page.frame.see(page.put_button)
    pump(root, SETTLE)
    grab(root, out / "settings-group-registered.png")
    return {"name": "Smoke", "color": page.one["color"].get(),
            "enabled": True, "items": names}


def check(root, window, config, out):
    """見つけた問題の一覧を返す。"""
    problems = []
    pump(root, SETTLE)
    print(f"window {root.winfo_width()}x{root.winfo_height()} "
          f"screen {root.winfo_screenwidth()}x{root.winfo_screenheight()} "
          f"scale {window.theme.scale:g}", flush=True)
    window.v["animated_effect"].set("bubble")
    window.v["name_enabled"].set(False)
    for number, key in enumerate(window.pages, 1):
        window.show_page(key)
        pump(root, SETTLE)
        if not window.pages[key].frame.winfo_ismapped():
            problems.append(f"{key} のページが出ていません")
        grab(root, out / f"settings-{number}-{key}.png")
    first = window._shown
    pump(root, 0.5)
    if window._shown is first or ImageChops.difference(
            window._shown.convert("RGB"), first.convert("RGB")
            ).getbbox() is None:
        problems.append("見本の泡が動いていません")
    group = _register_group(root, window, out)
    if not window.save():
        problems.append("保存できません")
    pump(root, SETTLE)
    saved = load_config(config)
    if saved["name_enabled"] or saved["animated_effect"] != "bubble":
        problems.append("選んだ内容が保存されていません")
    if saved["groups"] != [group]:
        problems.append(f"グループが保存されていません: {saved['groups']}")
    if saved["grouping"]["horizontal"] is not True \
            or saved["grouping"]["diagonal"] is not False:
        problems.append("つなげる向きの既定が違います")
    grab(root, out / "settings-saved.png")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args(argv).out
    out.mkdir(parents=True, exist_ok=True)
    with (tempfile.TemporaryDirectory() as folder,
          dpi.main_screen_pixels()):
        config = Path(folder) / "areamarker.json"
        root = tk.Tk()
        try:
            window = settings_window.SettingsWindow(root, config)
            problems = check(root, window, config, out)
        finally:
            root.destroy()
    for text in problems:
        print(f"NG {text}", flush=True)
    if not problems:
        print("OK: 全てのページを開き、見本の動きと保存を確認しました")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
