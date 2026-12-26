"""見た目と動画の設定の配線の試験。

- build_wallpaper が見た目の設定 (透明度・塗りと枠のオンオフ・
  エリアごとの上書き) を描画へ渡すこと
- config の動画キー (background / video_fps) の読み込み
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import cli
from areamarker.config import (
    background_video,
    load_config,
    video_fps,
)


class StyleWiringTest(unittest.TestCase):
    """build_wallpaper がスタイル設定を render へ渡すことを確かめる。"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.render_calls = []

        class FakeImage:
            def save(self, path):
                with open(path, "wb") as fh:
                    fh.write(b"fake-png")

        def fake_render(groups, width, height, config=None):
            self.render_calls.append((groups, width, height, config))
            return FakeImage()

        from areamarker.scan import Item

        patchers = [
            mock.patch.object(cli, "_positioned_groups", return_value=None),
            mock.patch.object(
                cli, "screen_size", return_value=(800, 600)
            ),
            mock.patch(
                "areamarker.scan.scan_desktop",
                return_value=[Item("a.txt", "document", "/x/a.txt")],
            ),
            mock.patch(
                "areamarker.render.render_wallpaper", fake_render
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_style_config_and_enabled_reach_render(self):
        cfg = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {},
            "area_opacity": 40,
            "name_enabled": False,
            "fill_enabled": False,
            "border_color": "#010203",
            "areas": {"文書": {"enabled": False}},
        }
        cli.build_wallpaper(cfg)
        groups, _w, _h, style = self.render_calls[0]
        self.assertEqual(style["area_opacity"], 40)
        self.assertFalse(style["fill_enabled"])
        self.assertFalse(style["name_enabled"])
        self.assertTrue(style["items_enabled"])
        self.assertEqual(style["border_color"], "#010203")
        by_name = {g["name"]: g for g in groups}
        self.assertFalse(by_name["文書"]["enabled"])
        self.assertTrue(by_name["アプリ"]["enabled"])

    def test_area_color_beats_colors_override(self):
        cfg = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {"文書": "#111111"},
            "areas": {"文書": {"color": "#222222"}},
        }
        cli.build_wallpaper(cfg)
        groups = self.render_calls[0][0]
        by_name = {g["name"]: g for g in groups}
        self.assertEqual(by_name["文書"]["color"], "#222222")


class VideoConfigTest(unittest.TestCase):
    """config の動画キー: background の振り分けと video_fps。"""

    def _load(self, data):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = os.path.join(tmpdir.name, "areamarker.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return load_config(path)

    def test_video_background_is_detected(self):
        cfg = self._load({"background": "clip.MP4", "video_fps": 24})
        self.assertEqual(background_video(cfg), "clip.MP4")
        self.assertEqual(video_fps(cfg), 24.0)

    def test_image_background_is_not_video(self):
        cfg = self._load({"background": "photo.png"})
        self.assertIsNone(background_video(cfg))
        self.assertIsNone(video_fps(cfg))


if __name__ == "__main__":
    unittest.main()
