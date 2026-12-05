"""config.py の試験。"""

import json
import os
import sys
import tempfile
import unittest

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
        self.assertEqual(str(config_mod.output_path(cfg)), "a/b.png")
        self.assertEqual(config_mod.color_overrides(cfg), {"x": "#000000"})
        self.assertEqual(
            str(config_mod.output_path({})), config_mod.DEFAULT_OUTPUT
        )
        self.assertEqual(config_mod.color_overrides({}), {})


if __name__ == "__main__":
    unittest.main()
