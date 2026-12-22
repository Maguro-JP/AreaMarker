"""tray.py（タスクトレイ）とアイコン生成の試験。

トレイそのものは Windows 専用なので、ここでは開かずに確かめられる
部分だけを見る: アイコンファイルの生成と、メニュー定義（項目・
ラベル・動作の対応）と dispatch の振る舞い。
"""

from __future__ import annotations

import importlib.util
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from PIL import Image  # noqa: E402

from areamarker import tray  # noqa: E402


def _load_make_icon():
    """tools/make_icon.py をモジュールとして読み込む。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "tools", "make_icon.py")
    spec = importlib.util.spec_from_file_location("make_icon", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class IconGenerationTest(unittest.TestCase):
    def test_draw_icon_size_and_mode(self):
        make_icon = _load_make_icon()
        image = make_icon.draw_icon(256)
        self.assertEqual(image.size, (256, 256))
        self.assertEqual(image.mode, "RGBA")

    def test_draw_icon_uses_adopted_panel_colors(self):
        # 採用済みアイコン「アイコンA」は 4 枚のガラスパネル
        # (上=青、左=紫、右=橙、下=緑) のデザイン。旧デザインの
        # 「エリア色のベタ塗り格子」の確認はデザイン変更に合わせて
        # 置き換えた (詳細は tests/test_make_icon.py)。
        make_icon = _load_make_icon()
        image = make_icon.draw_icon(256).convert("RGB")
        top = image.getpixel((128, 70))
        left = image.getpixel((70, 128))
        right = image.getpixel((186, 128))
        bottom = image.getpixel((128, 186))
        self.assertTrue(top[2] > top[0] and top[2] > top[1], f"上 (青): {top}")
        self.assertTrue(left[2] > left[1] and left[0] > left[1], f"左 (紫): {left}")
        self.assertTrue(right[0] > right[1] > right[2], f"右 (橙): {right}")
        self.assertTrue(bottom[1] > bottom[0] and bottom[1] > bottom[2], f"下 (緑): {bottom}")

    def test_asset_files_exist_and_match(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        png_path = os.path.join(root, "areamarker", "assets", "icon.png")
        ico_path = os.path.join(root, "areamarker", "assets", "icon.ico")
        self.assertTrue(os.path.isfile(png_path))
        self.assertTrue(os.path.isfile(ico_path))
        with Image.open(png_path) as png:
            self.assertEqual(png.format, "PNG")
            self.assertEqual(png.size, (256, 256))
        with Image.open(ico_path) as ico:
            self.assertEqual(ico.format, "ICO")
            sizes = ico.info.get("sizes", set())
            for expected in [(16, 16), (32, 32), (48, 48), (256, 256)]:
                self.assertIn(expected, sizes)

    def test_tray_icon_path_points_at_asset(self):
        path = tray.icon_path()
        self.assertTrue(path.endswith(os.path.join("assets", "icon.ico")))
        self.assertTrue(os.path.isfile(path))


class MenuDefinitionTest(unittest.TestCase):
    def test_menu_has_four_items_in_order(self):
        items = tray.build_menu(watching=False)
        self.assertEqual(
            [item.action for item in items],
            ["rebuild", "open_settings", "toggle_watch", "quit"],
        )
        self.assertEqual(
            [item.command_id for item in items],
            [tray.MENU_REBUILD, tray.MENU_OPEN_SETTINGS, tray.MENU_TOGGLE_WATCH, tray.MENU_QUIT],
        )

    def test_menu_labels(self):
        labels = {item.action: item.label for item in tray.build_menu(watching=False)}
        self.assertEqual(labels["rebuild"], "今すぐ作り直す")
        self.assertEqual(labels["open_settings"], "設定を開く")
        self.assertEqual(labels["quit"], "終了")

    def test_watch_label_switches_with_state(self):
        off = {item.action: item.label for item in tray.build_menu(watching=False)}
        on = {item.action: item.label for item in tray.build_menu(watching=True)}
        self.assertEqual(off["toggle_watch"], "監視を開始")
        self.assertEqual(on["toggle_watch"], "監視を停止")

    def test_toggle_label_names_the_running_kind(self):
        labels = [tray.build_menu(on, "泡の再生")[2].label for on in (False, True)]
        self.assertEqual(labels, ["泡の再生を開始", "泡の再生を停止"])


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.handlers = {
            name: (lambda n=name: self.calls.append(n))
            for name in ("rebuild", "open_settings", "toggle_watch", "quit")
        }

    def test_dispatch_calls_matching_handler(self):
        for command_id, action in [
            (tray.MENU_REBUILD, "rebuild"),
            (tray.MENU_OPEN_SETTINGS, "open_settings"),
            (tray.MENU_TOGGLE_WATCH, "toggle_watch"),
            (tray.MENU_QUIT, "quit"),
        ]:
            self.assertEqual(tray.dispatch(command_id, self.handlers), action)
        self.assertEqual(
            self.calls, ["rebuild", "open_settings", "toggle_watch", "quit"]
        )

    def test_dispatch_unknown_id_calls_nothing(self):
        self.assertIsNone(tray.dispatch(9999, self.handlers))
        self.assertEqual(self.calls, [])

    def test_dispatch_without_handler_returns_action_only(self):
        self.assertEqual(tray.dispatch(tray.MENU_REBUILD, {}), "rebuild")
        self.assertEqual(tray.dispatch(tray.MENU_REBUILD, None), "rebuild")


class RunTrayUnsupportedTest(unittest.TestCase):
    def test_run_tray_reports_unsupported_off_windows(self):
        if tray._is_windows():
            self.skipTest("Windows ではトレイが開いてしまうため省略")
        result = tray.run_tray({})
        self.assertFalse(result.ok)
        self.assertIn("対応していません", result.message)


if __name__ == "__main__":
    unittest.main()
