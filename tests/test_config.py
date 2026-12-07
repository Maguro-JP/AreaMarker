"""config.py の試験。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import config as config_mod


class LoadConfigTest(unittest.TestCase):
    def write_config(self, data):
        tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False, mode="w", encoding="utf-8"
        )
        if isinstance(data, str):
            tmp.write(data)
        else:
            json.dump(data, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_missing_file_gives_defaults(self):
        cfg = config_mod.load_config("/no/such/areamarker.json")
        self.assertEqual(cfg, config_mod.default_config())

    def test_overrides_are_loaded(self):
        path = self.write_config(
            {
                "width": 2560,
                "height": 1440,
                "output": "out/wall.png",
                "colors": {"仕事": "#112233"},
            }
        )
        cfg = config_mod.load_config(path)
        self.assertEqual(cfg["width"], 2560)
        self.assertEqual(cfg["height"], 1440)
        self.assertEqual(cfg["output"], "out/wall.png")
        self.assertEqual(cfg["colors"], {"仕事": "#112233"})

    def test_invalid_values_fall_back_to_defaults(self):
        path = self.write_config(
            {"width": -5, "height": "wide", "output": "", "colors": []}
        )
        cfg = config_mod.load_config(path)
        self.assertIsNone(cfg["width"])
        self.assertIsNone(cfg["height"])
        self.assertEqual(cfg["output"], config_mod.DEFAULT_OUTPUT)
        self.assertEqual(cfg["colors"], {})

    def test_broken_json_raises(self):
        path = self.write_config("{not json")
        with self.assertRaises(ValueError):
            config_mod.load_config(path)


class WatchSettingsTest(unittest.TestCase):
    def write_config(self, data):
        tmp = tempfile.NamedTemporaryFile(
            suffix=".json", delete=False, mode="w", encoding="utf-8"
        )
        json.dump(data, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_defaults_have_watch_settings(self):
        cfg = config_mod.default_config()
        self.assertEqual(cfg["watch_interval"], 1.0)
        self.assertEqual(cfg["animation_frames"], 12)

    def test_watch_settings_are_loaded(self):
        path = self.write_config(
            {"watch_interval": 0.25, "animation_frames": 20}
        )
        cfg = config_mod.load_config(path)
        self.assertEqual(cfg["watch_interval"], 0.25)
        self.assertEqual(cfg["animation_frames"], 20)

    def test_watch_interval_accepts_int_and_float(self):
        path = self.write_config({"watch_interval": 3})
        cfg = config_mod.load_config(path)
        self.assertEqual(cfg["watch_interval"], 3.0)

    def test_invalid_watch_settings_fall_back_to_defaults(self):
        path = self.write_config(
            {"watch_interval": -1, "animation_frames": 1}
        )
        cfg = config_mod.load_config(path)
        self.assertEqual(cfg["watch_interval"], 1.0)
        self.assertEqual(cfg["animation_frames"], 12)
        path = self.write_config(
            {"watch_interval": "fast", "animation_frames": 2.5}
        )
        cfg = config_mod.load_config(path)
        self.assertEqual(cfg["watch_interval"], 1.0)
        self.assertEqual(cfg["animation_frames"], 12)

    def test_animation_enabled_default_and_load(self):
        self.assertTrue(config_mod.default_config()["animation_enabled"])
        path = self.write_config({"animation_enabled": False})
        self.assertFalse(config_mod.load_config(path)["animation_enabled"])

    def test_animation_enabled_invalid_falls_back(self):
        path = self.write_config({"animation_enabled": "yes"})
        self.assertTrue(config_mod.load_config(path)["animation_enabled"])
        self.assertTrue(config_mod.animation_enabled({}))
        self.assertFalse(
            config_mod.animation_enabled({"animation_enabled": False})
        )
        self.assertTrue(
            config_mod.animation_enabled({"animation_enabled": 1})
        )

    def test_watch_helpers(self):
        self.assertEqual(config_mod.watch_interval({}), 1.0)
        self.assertEqual(config_mod.watch_interval({"watch_interval": 3}), 3.0)
        self.assertEqual(
            config_mod.watch_interval({"watch_interval": -2}), 1.0
        )
        self.assertEqual(config_mod.animation_frames({}), 12)
        self.assertEqual(config_mod.animation_frames({"animation_frames": 1}), 12)
        self.assertEqual(
            config_mod.animation_frames({"animation_frames": 30}), 30
        )


class HelpersTest(unittest.TestCase):
    def test_resolution_uses_overrides_then_fallback(self):
        cfg = {"width": 800, "height": None}
        self.assertEqual(
            config_mod.resolution(cfg, (1920, 1080)), (800, 1080)
        )
        self.assertEqual(
            config_mod.resolution({}, (1920, 1080)), (1920, 1080)
        )

    def test_output_path_and_colors(self):
        cfg = {"output": "a/b.png", "colors": {"x": "#000000"}}
        self.assertEqual(config_mod.output_path(cfg), Path("a") / "b.png")
        self.assertEqual(config_mod.color_overrides(cfg), {"x": "#000000"})
        self.assertEqual(
            str(config_mod.output_path({})), config_mod.DEFAULT_OUTPUT
        )
        self.assertEqual(config_mod.color_overrides({}), {})


if __name__ == "__main__":
    unittest.main()
