"""0.4.0 統合の配線の試験。

- build_wallpaper が見た目の設定 (透明度・塗りと枠のオンオフ・
  エリアごとの上書き) を描画へ渡すこと
- 背景が動画のとき、watch が動く壁紙の再生を見張りに連動させること
  (始められない場合は静止画の監視に落ちること)
- live コマンドの振る舞い
- トレイの常駐動作で、背景が動画なら作り直しと開始／停止が
  動く壁紙へつながること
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
from areamarker.apply import ApplyResult
from areamarker.config import (
    background_video,
    load_config,
    video_fps,
)


class FakeLive:
    """LiveWallpaper の代わり。stop で止まったことを記録する。"""

    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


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
            "fill_enabled": False,
            "border_color": "#010203",
            "areas": {"文書": {"enabled": False}},
        }
        cli.build_wallpaper(cfg)
        groups, _w, _h, style = self.render_calls[0]
        self.assertEqual(style["area_opacity"], 40)
        self.assertFalse(style["fill_enabled"])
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


class WatchVideoTest(unittest.TestCase):
    """背景が動画の watch: 動く壁紙の再生が見張りに連動すること。"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.out = os.path.join(self.tmpdir.name, "wall.png")
        self.config = {
            "width": 800,
            "height": 600,
            "output": self.out,
            "colors": {},
            "background": "movie.mp4",
            "watch_interval": 0.25,
        }
        self.lives = []
        self.built = []

    def _run_watch(self, start_live, behavior="change"):
        def fake_loop(on_change=None, interval=None, **_kw):
            if behavior == "change":
                on_change({})
            raise KeyboardInterrupt

        with mock.patch.object(
            cli, "load_config", return_value=self.config
        ), mock.patch.object(
            cli, "_start_live", start_live
        ), mock.patch.object(
            cli,
            "build_wallpaper",
            lambda cfg: self.built.append(cfg) or self.out,
        ), mock.patch.object(
            cli,
            "_animated_apply",
            lambda path, cfg: ApplyResult(True, "ok"),
        ), mock.patch(
            "areamarker.watch.watch_loop", fake_loop
        ):
            return cli.main(["watch"])

    def test_watch_starts_live_and_restarts_on_change(self):
        def start_live(cfg, **_):
            live = FakeLive()
            self.lives.append(live)
            return live

        code = self._run_watch(start_live)
        self.assertEqual(code, 0)
        # 初回 + 変化時 の 2 回始めて、両方とも止まっている
        self.assertEqual(len(self.lives), 2)
        self.assertTrue(all(live.stopped for live in self.lives))
        # 静止画の作り直しは通らない
        self.assertEqual(self.built, [])

    def test_watch_falls_back_to_static_when_live_unavailable(self):
        from areamarker.livewall import LiveResult

        def start_live(cfg):
            return LiveResult(False, "対応していません")

        code = self._run_watch(start_live, behavior="still")
        self.assertEqual(code, 0)
        self.assertTrue(self.built)


class LiveCommandTest(unittest.TestCase):
    """live コマンド: 動画が無ければ 1、再生できなければ 1。"""

    def _config_file(self, data):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = os.path.join(tmpdir.name, "areamarker.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        return path

    def test_live_without_video_gives_exit_1(self):
        path = self._config_file({})
        code = cli.main(["--config", path, "live"])
        self.assertEqual(code, 1)

    def test_live_with_video_but_unsupported_os_gives_exit_1(self):
        # この環境 (Linux) では LiveWallpaper が始められないため、
        # 理由が出て終了コード 1 になる (Windows 実機では再生される)
        path = self._config_file({"background": "movie.mp4"})
        with mock.patch.object(cli, "_current_groups", return_value=[]) as groups:
            code = cli.main(["--config", path, "live"])
        self.assertEqual(code, 1)
        self.assertTrue(groups.call_args.kwargs["video"])

    def test_live_started_from_the_tray_uses_video_coordinates(self):
        with mock.patch.object(cli, "_current_groups", return_value=[]) as groups, \
             mock.patch("areamarker.livewall.start_live_wallpaper"):
            cli._start_live({"background": "movie.mp4"})
        self.assertTrue(groups.call_args.kwargs["video"])


class TrayVideoTest(unittest.TestCase):
    """トレイ: 背景が動画なら handlers が動く壁紙へつながること。"""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        config_path = os.path.join(self.tmpdir.name, "areamarker.json")
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump({"background": "movie.mp4"}, fh)
        self.controller = cli._TrayController(config_path)
        self.lives = []

        def start_live(cfg, **_):
            live = FakeLive()
            self.lives.append(live)
            return live

        patcher = mock.patch.object(cli, "_start_live", start_live)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rebuild_restarts_live(self):
        self.controller.rebuild()
        self.controller.rebuild()
        self.assertEqual(len(self.lives), 2)
        self.assertTrue(self.lives[0].stopped)
        self.assertFalse(self.lives[1].stopped)

    def test_toggle_watch_toggles_live(self):
        self.controller.toggle_watch()
        self.assertEqual(len(self.lives), 1)
        self.controller.toggle_watch()
        self.assertTrue(self.lives[0].stopped)

    def test_quit_stops_live(self):
        self.controller.rebuild()
        self.controller.quit()
        self.assertTrue(self.lives[0].stopped)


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
        self.assertEqual(video_fps(cfg), 10.0)


if __name__ == "__main__":
    unittest.main()
