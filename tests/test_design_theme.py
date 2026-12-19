import json
import unittest
from pathlib import Path
from unittest.mock import patch

from areamarker import settings


class DesignThemeTest(unittest.TestCase):
    def test_palette_presets_are_distinct_and_isolated(self):
        standard = settings.default_settings()
        self.assertEqual(settings.theme_style("標準")["colors"], standard["colors"])
        themes = [settings.theme_style(name) for name in ("標準", *settings._STYLE_THEMES)]
        self.assertEqual(len({tuple(t["colors"].values()) for t in themes}), 4)
        for t in themes:
            self.assertEqual(set(t["colors"]), set(standard["colors"]))
            for color in (*t["colors"].values(), t["border_color"]):
                self.assertEqual(settings.color_to_hex(color), color)
        themes[1]["colors"].clear()
        self.assertTrue(settings.theme_style("夜明け")["colors"])

    def test_saved_style_and_effect_round_trip_independently(self):
        original = settings.form_values(settings.default_settings())
        original.update(background="kept.png", output="kept-output.png",
                        animated_effect="jelly")
        original["area_enabled"]["アプリ"] = False
        preset = settings.theme_style("深海")
        original.update(preset)
        cfg = settings.settings_from_form(original)
        file = Path("areamarker.json")
        with patch.object(Path, "is_file", return_value=True), \
             patch.object(settings, "_atomic_write_text") as write:
            settings.save_settings(cfg, file)
            payload = write.call_args.args[1]
            with patch.object(Path, "read_text", return_value=payload):
                loaded = settings.load_settings(file)
        self.assertEqual(loaded["animated_effect"], "jelly")
        self.assertEqual(loaded["background"], "kept.png")
        self.assertEqual(loaded["output"], "kept-output.png")
        self.assertFalse(loaded["areas"]["アプリ"]["enabled"])
        self.assertEqual(loaded["colors"], preset["colors"])
        self.assertEqual(json.loads(payload)["border_width"], 2)

    def test_missing_or_unrecognized_effect_is_off(self):
        self.assertEqual(settings.default_settings()["animated_effect"], "off")
        for value in ("", "unknown", None, []):
            cfg = dict(settings.default_settings(), animated_effect=value)
            self.assertEqual(settings.settings_to_config(cfg)["animated_effect"], "off")
