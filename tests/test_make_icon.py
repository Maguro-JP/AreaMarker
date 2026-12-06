"""tools/make_icon.py の試験: 採用済みアイコン「アイコンA」と
生成物の見た目 (構図・色・形) が一致することを、機械的に
確かめられる範囲で確認する。

アイコンA = 濃色の角丸パネルの上に、色のついたガラスの菱形
パネル 4 枚 (上=青、左=紫、右=橙、下=緑) が中心で重なる形。
ピクセルの完全一致は求めず、領域ごとの平均色・明るい部分の
広がり・全体の平均色差で比べる。
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from PIL import Image  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_make_icon():
    """tools/make_icon.py をモジュールとして読み込む。"""
    path = os.path.join(ROOT, "tools", "make_icon.py")
    spec = importlib.util.spec_from_file_location("make_icon_for_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _region_average(image: Image.Image, box) -> tuple[int, int, int]:
    x0, y0, x1, y1 = box
    pixels = [
        image.getpixel((x, y)) for y in range(y0, y1) for x in range(x0, x1)
    ]
    n = len(pixels)
    return tuple(sum(p[i] for p in pixels) // n for i in range(3))


def _bright_bbox(image: Image.Image):
    """明るい画素 (ガラスパネル部分) の広がりを返す。"""
    pts = [
        (x, y)
        for y in range(image.size[1])
        for x in range(image.size[0])
        if sum(image.getpixel((x, y))) > 260
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), max(xs), min(ys), max(ys)


# パネル中央付近の領域 (256×256 基準)。
REGIONS = {
    "top": (100, 40, 156, 100),
    "left": (40, 100, 100, 156),
    "right": (156, 100, 216, 156),
    "bottom": (100, 156, 156, 216),
    "center": (112, 112, 144, 144),
}


class DrawIconDesignTest(unittest.TestCase):
    """生成物そのものの構造 (採用済みアイコンのデザイン) を見る。"""

    @classmethod
    def setUpClass(cls):
        cls.image = _load_make_icon().draw_icon(256).convert("RGB")

    def test_corners_are_dark(self):
        for xy in [(4, 4), (251, 4), (4, 251), (251, 251)]:
            pixel = self.image.getpixel(xy)
            self.assertTrue(
                all(c < 70 for c in pixel), f"隅 {xy} が濃色でない: {pixel}"
            )

    def test_four_panels_have_expected_hues(self):
        top = self.image.getpixel((128, 70))
        left = self.image.getpixel((70, 128))
        right = self.image.getpixel((186, 128))
        bottom = self.image.getpixel((128, 186))
        # 上は青: B が最大。
        self.assertTrue(top[2] > top[0] and top[2] > top[1], f"上: {top}")
        # 左は紫: B と R が G より大きい。
        self.assertTrue(left[2] > left[1] and left[0] > left[1], f"左: {left}")
        # 右は橙: R > G > B。
        self.assertTrue(right[0] > right[1] > right[2], f"右: {right}")
        # 下は緑: G が最大。
        self.assertTrue(bottom[1] > bottom[0] and bottom[1] > bottom[2], f"下: {bottom}")

    def test_center_is_brighter_than_corner(self):
        center = _region_average(self.image, REGIONS["center"])
        corner = _region_average(self.image, (0, 0, 24, 24))
        self.assertGreater(sum(center), sum(corner) + 150)

    def test_no_grid_of_rectangles(self):
        # 旧デザイン (2列×3行のベタ塗り長方形+白い点) でないこと:
        # 旧生成物は明るい画素が格子状に画面いっぱいへ広がっていた。
        # 採用済みは菱形の集まりなので、明るい部分は中央寄りに収まる。
        min_x, max_x, min_y, max_y = _bright_bbox(self.image)
        self.assertGreaterEqual(min_x, 20)
        self.assertLessEqual(max_x, 236)
        self.assertGreaterEqual(min_y, 20)
        self.assertLessEqual(max_y, 236)


class GeneratedMatchesAdoptedTest(unittest.TestCase):
    """生成物と同梱の採用済みアイコン (assets/icon.png) を比べる。"""

    @classmethod
    def setUpClass(cls):
        cls.generated = _load_make_icon().draw_icon(256).convert("RGB")
        adopted_path = os.path.join(ROOT, "areamarker", "assets", "icon.png")
        with Image.open(adopted_path) as adopted:
            cls.adopted = adopted.convert("RGB")

    def test_same_size(self):
        self.assertEqual(self.generated.size, self.adopted.size)

    def test_region_averages_are_close(self):
        for name, box in REGIONS.items():
            gen = _region_average(self.generated, box)
            ref = _region_average(self.adopted, box)
            for i in range(3):
                self.assertLessEqual(
                    abs(gen[i] - ref[i]),
                    60,
                    f"{name} の平均色がずれている: 生成 {gen} / 採用済み {ref}",
                )

    def test_bright_area_spread_is_close(self):
        gen = _bright_bbox(self.generated)
        ref = _bright_bbox(self.adopted)
        for g, r in zip(gen, ref):
            self.assertLessEqual(abs(g - r), 12, f"明るい部分の広がり: {gen} / {ref}")

    def test_mean_difference_is_small(self):
        w, h = self.generated.size
        total = 0
        for y in range(h):
            for x in range(w):
                g = self.generated.getpixel((x, y))
                r = self.adopted.getpixel((x, y))
                total += abs(g[0] - r[0]) + abs(g[1] - r[1]) + abs(g[2] - r[2])
        mean = total / (w * h * 3)
        self.assertLess(mean, 25.0, f"1 チャンネルあたりの平均色差が大きい: {mean:.1f}")


class IcoOutputTest(unittest.TestCase):
    def test_ico_has_all_sizes(self):
        make_icon = _load_make_icon()
        image = make_icon.draw_icon(256)
        with tempfile.TemporaryDirectory() as tmp:
            ico_path = os.path.join(tmp, "icon.ico")
            image.save(ico_path, format="ICO", sizes=make_icon.ICO_SIZES)
            with Image.open(ico_path) as ico:
                sizes = ico.info.get("sizes", set())
        for expected in [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]:
            self.assertIn(expected, sizes)


if __name__ == "__main__":
    unittest.main()
