"""AreaMarker のアプリアイコンを生成する。

モチーフは採用済みアイコン「アイコンA」: 濃色の角丸パネルの上に、
色のついたガラスの菱形パネル 4 枚（上=青、左=紫、右=橙、下=緑）が
中心で重なり合う形。各パネルは半透明のガラス質で、上側に光沢が
入り、重なった部分は色が混ざって明るくなる。周囲にはパネルの色の
柔らかなグロー（にじみ）を敷く。

以前の生成コードは「色分けされたエリアの格子」（2 列 × 3 行の
ベタ塗り長方形＋白い点）という旧デザインを描いていたため、
採用済みアイコンに合わせて描き直した（2026-12-06、修正班C）。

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

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

ICON_SIZE = 256
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

# 描画は 4 倍の大きさで行い、最後に縮小して輪郭を滑らかにする。
_SUPERSAMPLE = 4

# 外側の地（アイコン全体の余白部分）と内側の角丸パネルの色。
# 採用済みアイコンの実測: 隅はおよそ (24, 26, 30)、内側パネルは
# およそ (33, 35, 39) で、上から下へわずかに暗くなる。
OUTER_TOP = (27, 29, 34)
OUTER_BOTTOM = (21, 23, 27)
PANEL_TOP = (36, 38, 43)
PANEL_BOTTOM = (29, 31, 35)
PANEL_INSET = 11  # 内側パネルの余白 (256 基準)
PANEL_RADIUS = 40  # 内側パネルの角丸 (256 基準)

# ガラスパネル 4 枚の定義: (中心のずれ, 上の色, 下の色)。
# 中心 (128, 128) から上下左右に 45 ずれた位置に、半対角 50 の
# 菱形を置く。色は採用済みアイコンの各パネルの実測に合わせた
# 上 (明) → 下 (濃) のグラデーション。
PANEL_OFFSET = 45
PANEL_HALF = 50
PANEL_ALPHA = 208  # ガラスの不透明度。重なりで色が混ざるよう少し透かす。
PANELS = (
    # 下 (緑): 後ろから描く。
    ((0, PANEL_OFFSET), (196, 236, 198), (68, 138, 82)),
    # 左 (紫)
    ((-PANEL_OFFSET, 0), (202, 168, 230), (94, 68, 146)),
    # 右 (橙)
    ((PANEL_OFFSET, 0), (248, 212, 156), (176, 104, 42)),
    # 上 (青): 最後に描いて前面に出す。
    ((0, -PANEL_OFFSET), (184, 220, 244), (64, 114, 170)),
)


def _vertical_gradient(width: int, height: int, top, bottom) -> Image.Image:
    """上から下への 2 色グラデーション (RGB) を作る。"""
    base = Image.new("RGB", (1, height))
    for y in range(height):
        t = y / max(1, height - 1)
        base.putpixel(
            (0, y),
            tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)),
        )
    return base.resize((width, height))


def _rounded_diamond_points(cx: float, cy: float, half: float, radius: float):
    """角丸の菱形 (45 度回した正方形) の輪郭点列を返す。

    各頂点の前後で辺を radius 分だけ切り取り、頂点を制御点とする
    二次ベジェでつないで角を丸める。
    """
    verts = [(cx, cy - half), (cx + half, cy), (cx, cy + half), (cx - half, cy)]
    points: list[tuple[float, float]] = []
    count = len(verts)
    for i in range(count):
        vx, vy = verts[i]
        px, py = verts[i - 1]
        nx, ny = verts[(i + 1) % count]
        # 前の頂点側・次の頂点側へ辺に沿って radius 分進んだ点。
        def _trim(tx: float, ty: float):
            dx, dy = tx - vx, ty - vy
            length = (dx * dx + dy * dy) ** 0.5
            return (vx + dx / length * radius, vy + dy / length * radius)

        start = _trim(px, py)
        end = _trim(nx, ny)
        points.append(start)
        steps = 10
        for s in range(1, steps + 1):
            t = s / steps
            x = (1 - t) ** 2 * start[0] + 2 * (1 - t) * t * vx + t**2 * end[0]
            y = (1 - t) ** 2 * start[1] + 2 * (1 - t) * t * vy + t**2 * end[1]
            points.append((x, y))
    return points


def _draw_glass_panel(base: Image.Image, center, top, bottom, unit: float) -> None:
    """ガラスパネル 1 枚を base (RGBA) の上に重ねる。"""
    size = base.size[0]
    cx = (ICON_SIZE // 2 + center[0]) * unit
    cy = (ICON_SIZE // 2 + center[1]) * unit
    half = PANEL_HALF * unit
    radius = 11 * unit

    points = _rounded_diamond_points(cx, cy, half, radius)
    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.polygon(points, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(0.9 * unit))

    # パネル本体: 上 (明) → 下 (濃) のグラデーションを菱形で切り抜く。
    body = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = _vertical_gradient(
        size, size, top, bottom
    ).crop((0, int(cy - half), size, int(cy + half)))
    full_gradient = Image.new("RGB", (size, size), top)
    full_gradient.paste(gradient, (0, int(cy - half)))
    body.paste(full_gradient, (0, 0))
    body.putalpha(mask.point(lambda v: v * PANEL_ALPHA // 255))
    base.alpha_composite(body)

    # 光沢: 上半分に白のグラデーションを薄く重ねる (ガラスの反射)。
    sheen_alpha = Image.new("L", (size, size), 0)
    sheen_grad = Image.linear_gradient("L").resize((size, size))
    # 上が明るく、中央付近で消えるようにする。
    sheen_grad = sheen_grad.point(lambda v: max(0, (v - 110)) * 90 // 145)
    sheen = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    sheen.putalpha(
        Image.composite(
            sheen_grad, Image.new("L", (size, size), 0), mask
        )
    )
    base.alpha_composite(sheen)

    # 縁の光: 輪郭に細く白を乗せてガラスの厚みを出す。
    edge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    edge_draw = ImageDraw.Draw(edge)
    edge_draw.line(points + [points[0]], fill=(255, 255, 255, 64), width=max(1, int(1.1 * unit)))
    edge.putalpha(
        Image.composite(edge.getchannel("A"), Image.new("L", (size, size), 0), mask)
    )
    base.alpha_composite(edge)


def draw_icon(size: int = ICON_SIZE) -> Image.Image:
    """アイコン画像を描いて返す。size は一辺のピクセル数 (RGBA)。"""
    unit = _SUPERSAMPLE * size / ICON_SIZE
    work = int(ICON_SIZE * unit)

    # 地: 全面のグラデーションの上に、内側の角丸パネルを置く。
    image = _vertical_gradient(work, work, OUTER_TOP, OUTER_BOTTOM).convert("RGBA")
    inset = PANEL_INSET * unit
    radius = PANEL_RADIUS * unit
    panel = _vertical_gradient(work, work, PANEL_TOP, PANEL_BOTTOM).convert("RGBA")
    panel_mask = Image.new("L", (work, work), 0)
    panel_draw = ImageDraw.Draw(panel_mask)
    panel_draw.rounded_rectangle(
        [inset, inset, work - inset, work - inset], radius=radius, fill=255
    )
    image.paste(panel, (0, 0), panel_mask)
    # パネル上端の縁の光 (薄い別レイヤーを合成する。本体へ直接描くと
    # RGBA のアルファを置き換えて縁が白く浮くため)。
    edge_layer = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    edge_draw = ImageDraw.Draw(edge_layer)
    edge_draw.rounded_rectangle(
        [inset, inset, work - inset, work - inset],
        radius=radius,
        outline=(255, 255, 255, 20),
        width=max(1, int(unit)),
    )
    image.alpha_composite(edge_layer)

    # グロー: パネルの色をぼかして敷き、周囲へのにじみを作る。
    glow = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    for (dx, dy), top, bottom in PANELS:
        cx = (ICON_SIZE // 2 + dx) * unit
        cy = (ICON_SIZE // 2 + dy) * unit
        mid = tuple((top[i] + bottom[i]) // 2 for i in range(3))
        glow_draw.polygon(
            _rounded_diamond_points(cx, cy, PANEL_HALF * unit, 11 * unit),
            fill=mid + (150,),
        )
    glow = glow.filter(ImageFilter.GaussianBlur(11 * unit))
    image.alpha_composite(glow)

    # ガラスパネル 4 枚 (定義順 = 後ろから前)。
    for center, top, bottom in PANELS:
        _draw_glass_panel(image, center, top, bottom, unit)

    # 中心の明るさ: 4 枚が重なる中心は、採用済みアイコンでは色が
    # 混ざって淡く明るくなる。柔らかな白の光を中心に薄く重ねる。
    center_glow = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    center_draw = ImageDraw.Draw(center_glow)
    c = ICON_SIZE // 2 * unit
    r = 34 * unit
    center_draw.ellipse([c - r, c - r, c + r, c + r], fill=(235, 245, 250, 58))
    center_glow = center_glow.filter(ImageFilter.GaussianBlur(16 * unit))
    image.alpha_composite(center_glow)

    return image.resize((size, size), Image.LANCZOS)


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
