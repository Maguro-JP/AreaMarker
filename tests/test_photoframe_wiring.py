"""フォトフレームの配線の試験: config の photoframe 節と、
watch / live / tray がフォトフレームを優先することを確かめる。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from areamarker import cli
from areamarker.config import load_config, photoframe_config, photoframe_enabled


def _write_config(root, data):
    path = Path(root) / "areamarker.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def _make_photos(root):
    folder = Path(root) / "photos"
    folder.mkdir()
    Image.new("RGB", (80, 60), (255, 0, 0)).save(folder / "a.png")
    Image.new("RGB", (80, 60), (0, 0, 255)).save(folder / "b.png")
    return str(folder)


class ConfigTest(unittest.TestCase):
    def test_default_config_has_photoframe_disabled(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = load_config(_write_config(root, {}))
        self.assertFalse(photoframe_enabled(cfg))
        self.assertEqual(photoframe_config(cfg)["order"], "sequential")

    def test_settings_vocabulary_is_translated(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = load_config(
                _write_config(
                    root,
                    {
                        "photoframe": {
                            "enabled": True,
                            "transition": "none",
                            "fit": "stretch",
                        }
                    },
                )
            )
        self.assertTrue(photoframe_enabled(cfg))
        section = photoframe_config(cfg)
        self.assertEqual(section["transition"], "cut")
        self.assertEqual(section["fit"], "stretch")


class PriorityTest(unittest.TestCase):
    """watch / live でフォトフレームが動画より優先されること。"""

    def _config(self, root, extra):
        photos = _make_photos(root)
        data = {
            "photoframe": {"enabled": True, "source_folder": photos},
        }
        data.update(extra)
        return _write_config(root, data)

    def test_watch_prefers_photoframe(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._config(root, {})
            with mock.patch.object(
                cli, "_run_photoframe", return_value=2
            ) as run:
                rc = cli.main(["--config", path, "watch"])
        self.assertEqual(rc, 0)
        run.assert_called_once()

    def test_watch_photoframe_without_images_fails(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._config(root, {})
            with mock.patch.object(
                cli, "_run_photoframe", return_value=0
            ):
                rc = cli.main(["--config", path, "watch"])
        self.assertEqual(rc, 1)

    def test_live_prefers_photoframe_over_video(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._config(root, {"background": "movie.mp4"})
            with mock.patch.object(
                cli, "_run_photoframe", return_value=1
            ) as run:
                rc = cli.main(["--config", path, "live"])
        self.assertEqual(rc, 0)
        run.assert_called_once()


class TrayPhotoframeTest(unittest.TestCase):
    def test_rebuild_and_toggle_drive_the_cycle_thread(self):
        import time

        with tempfile.TemporaryDirectory() as root:
            photos = _make_photos(root)
            path = _write_config(
                root,
                {"photoframe": {"enabled": True, "source_folder": photos}},
            )

            def fake_run(cfg, stop_event=None):
                # 止められるまで待つだけの再生の代わり
                stop_event.wait(5)
                return 0

            with mock.patch.object(cli, "_run_photoframe", fake_run):
                controller = cli._TrayController(path)
                self.assertFalse(controller.watching)
                controller.rebuild()
                deadline = time.time() + 5
                while not controller.watching and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(controller.watching)
                controller.toggle_watch()
                self.assertFalse(controller.watching)
                controller.quit()


if __name__ == "__main__":
    unittest.main()
