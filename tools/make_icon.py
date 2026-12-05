"""AreaMarker のアプリアイコンを生成する。

モチーフは「色分けされたエリアの格子」。壁紙の背景と同じ濃色の地に、
既定エリアの色（areamarker.areas.DEFAULT_AREAS）の角丸パネルを
2 列 × 3 行に並べ、各パネルに小さな物の点を置く。

使い方:
    python3 tools/make_icon.py

生成物:
    areamarker/assets/icon.png  (256×256)
    areamarker/assets/icon.ico  (16/24/32/48/64/128/256 の複数サイズ入り)
"""

from __future__ import annotations

import os
import sys

# リポジトリ直下からでも import できるようにする。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from PIL import Image, ImageDraw  # noqa: E402

from areamarker.areas import DEFAULT_AREAS  # noqa: E402

# 壁紙の背景色に合わせる（areamarker.render の background と同じ）。
BACKGROUND = (24, 26, 32)
# パネルの中の「物」を表す点の色。
DOT_COLOR = (245, 245, 245)

ICON_SIZE = 256
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

# 各パネルに置く物の点の数（パネルの並び順に対応）。
_DOT_COUNTS = (3, 2, 4, 1, 2, 3)


def draw_icon(size: int = ICON_SIZE) -> Image.Image:
    """アイコン画像を描いて返す。size は一辺のピクセル数。"""
    scale = size / ICON_SIZE
    image = Image.new("RGBA", (size, size), BACKGROUND + (255,))
    draw = ImageDraw.Draw(image)

    # 地の角丸（アイコン全体を少し丸める）。
    radius = int(36 * scale)
    draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=BACKGROUND + (255,))

    margin = 24 * scale
    gap = 14 * scale
    cols, rows = 2, 3
    panel_w = (size - margin * 2 - gap * (cols - 1)) / cols
    panel_h = (size - margin * 2 - gap * (rows - 1)) / rows
    panel_radius = max(2, int(12 * scale))

    areas = list(DEFAULT_AREAS)
    for index, area in enumerate(areas[: cols * rows]):
        col, row = index % cols, index // cols
        x0 = margin + col * (panel_w + gap)
        y0 = margin + row * (panel_h + gap)
        x1, y1 = x0 + panel_w, y0 + panel_h
        draw.rounded_rectangle(
            [x0, y0, x1, y1], radius=panel_radius, fill=area.color + (255,)
        )
        # パネルの中に小さな物の点を並べる。
        count = _DOT_COUNTS[index % len(_DOT_COUNTS)]
        dot_r = max(1.5, 6 * scale)
        dot_gap = 16 * scale
        dots_w = count * dot_r * 2 + (count - 1) * (dot_gap - dot_r * 2)
        start_x = x0 + (panel_w - dots_w) / 2
        cy = y0 + panel_h / 2
        for n in range(count):
            cx = start_x + dot_r + n * dot_gap
            draw.ellipse(
                [cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r],
                fill=DOT_COLOR + (255,),
            )
    return image


def asset_paths() -> tuple[str, str]:
    """生成先 (icon.png, icon.ico) の絶対パスを返す。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assets = os.path.join(root, "areamarker", "assets")
    return os.path.join(assets, "icon.png"), os.path.join(assets, "icon.ico")


def main() -> int:
    png_path, ico_path = asset_paths()
    os.makedirs(os.path.dirname(png_path), exist_ok=True)
    image = draw_icon(ICON_SIZE)
    image.save(png_path, format="PNG")
    image.save(ico_path, format="ICO", sizes=ICO_SIZES)
    print(f"生成しました: {png_path}")
    print(f"生成しました: {ico_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
