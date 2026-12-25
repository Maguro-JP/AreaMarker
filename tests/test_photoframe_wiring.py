"""フォトフレームの配線の試験: 設定の photoframe 節と live コマンド。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from areamarker import cli
from areamarker.config import load_config, photoframe_config, photoframe_enabled


def _write_config(root, data):
    path = Path(root) / "areamarker.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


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


class LiveCommandTest(unittest.TestCase):
    """live は、写真か動画が選ばれているときだけ再生を始める。"""

    def live(self, data):
        with tempfile.TemporaryDirectory() as root, \
             mock.patch.object(cli, "_run_in_foreground", return_value=0) as run:
            code = cli.main(["--config", _write_config(root, data), "live"])
        return code, run

    def test_photo_and_video_are_played(self):
        for data in ({"photoframe": {"enabled": True}},
                     {"background": "movie.mp4"}):
            with self.subTest(data=data):
                code, run = self.live(data)
                self.assertEqual(code, 0)
                run.assert_called_once()

    def test_nothing_to_play_gives_exit_1(self):
        code, run = self.live({"animated_effect": "bubble"})
        self.assertEqual(code, 1)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
