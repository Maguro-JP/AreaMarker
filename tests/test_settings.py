"""settings.py の試験。GUI そのものは開かず、変換と読み書きを確かめる。"""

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
from areamarker import settings as settings_mod
from areamarker.areas import DEFAULT_AREAS


class ColorConversionTest(unittest.TestCase):
    def test_rgb_to_hex(self):
        self.assertEqual(settings_mod.rgb_to_hex((64, 128, 255)), "#4080FF")
        self.assertEqual(settings_mod.rgb_to_hex((0, 0, 0)), "#000000")
        self.assertEqual(settings_mod.rgb_to_hex((255, 255, 255)), "#FFFFFF")

    def test_rgb_to_hex_rejects_bad_values(self):
        for bad in [(256, 0, 0), (-1, 0, 0), (1, 2), "red", (1.5, 0, 0)]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.rgb_to_hex(bad)

    def test_hex_to_rgb(self):
        self.assertEqual(settings_mod.hex_to_rgb("#4080FF"), (64, 128, 255))
        self.assertEqual(settings_mod.hex_to_rgb("4080ff"), (64, 128, 255))
        self.assertEqual(settings_mod.hex_to_rgb(" #000000 "), (0, 0, 0))

    def test_hex_to_rgb_rejects_bad_values(self):
        for bad in ["#12345", "#1234567", "#GGGGGG", "", 123, None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.hex_to_rgb(bad)

    def test_round_trip(self):
        for area in DEFAULT_AREAS:
            self.assertEqual(
                settings_mod.hex_to_rgb(settings_mod.rgb_to_hex(area.color)),
                area.color,
            )

    def test_color_to_hex_accepts_both_forms(self):
        self.assertEqual(settings_mod.color_to_hex((64, 128, 255)), "#4080FF")
        self.assertEqual(settings_mod.color_to_hex("#4080ff"), "#4080FF")


class NumberConversionTest(unittest.TestCase):
    def test_parse_dimension(self):
        self.assertIsNone(settings_mod.parse_dimension(""))
        self.assertIsNone(settings_mod.parse_dimension("  "))
        self.assertIsNone(settings_mod.parse_dimension(None))
        self.assertEqual(settings_mod.parse_dimension("1920"), 1920)
        self.assertEqual(settings_mod.parse_dimension(" 1080 "), 1080)

    def test_parse_dimension_rejects_bad_values(self):
        for bad in ["abc", "0", "-5", "1.5"]:
            with self.assertRaises(ValueError, msg=bad):
                settings_mod.parse_dimension(bad)

    def test_format_dimension(self):
        self.assertEqual(settings_mod.format_dimension(None), "")
        self.assertEqual(settings_mod.format_dimension(1920), "1920")

    def test_parse_interval(self):
        self.assertEqual(settings_mod.parse_interval("2"), 2.0)
        self.assertEqual(settings_mod.parse_interval("0.5"), 0.5)
        for bad in ["", "abc", "0", "-1"]:
            with self.assertRaises(ValueError, msg=bad):
                settings_mod.parse_interval(bad)

    def test_parse_frames(self):
        self.assertEqual(settings_mod.parse_frames("12"), 12)
        self.assertEqual(settings_mod.parse_frames("2"), 2)
        for bad in ["", "abc", "1", "0", "2.5"]:
            with self.assertRaises(ValueError, msg=bad):
                settings_mod.parse_frames(bad)


class DefaultsTest(unittest.TestCase):
    def test_default_settings_cover_all_areas(self):
        settings = settings_mod.default_settings()
        self.assertEqual(
            set(settings["colors"]), {area.name for area in DEFAULT_AREAS}
        )
        for area in DEFAULT_AREAS:
            self.assertEqual(
                settings["colors"][area.name],
                settings_mod.rgb_to_hex(area.color),
            )
        self.assertIsNone(settings["width"])
        self.assertIsNone(settings["height"])
        self.assertEqual(settings["output"], config_mod.DEFAULT_OUTPUT)


class LoadSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "areamarker.json"

    def test_load_missing_file_gives_defaults(self):
        settings = settings_mod.load_settings(self.path)
        self.assertEqual(settings, settings_mod.default_settings())

    def test_load_reads_existing_config_format(self):
        self.path.write_text(
            json.dumps(
                {
                    "width": 2560,
                    "height": None,
                    "output": "out/wall.png",
                    "colors": {"アプリ": "#112233"},
                    "watch_interval": 5,
                    "animation_enabled": False,
                    "animation_frames": 20,
                }
            ),
            encoding="utf-8",
        )
        settings = settings_mod.load_settings(self.path)
        self.assertEqual(settings["width"], 2560)
        self.assertIsNone(settings["height"])
        self.assertEqual(settings["output"], "out/wall.png")
        self.assertEqual(settings["colors"]["アプリ"], "#112233")
        # 上書きの無いエリアは既定の色のまま。
        folder = next(a for a in DEFAULT_AREAS if a.name == "フォルダ")
        self.assertEqual(
            settings["colors"]["フォルダ"],
            settings_mod.rgb_to_hex(folder.color),
        )
        self.assertEqual(settings["watch_interval"], 5.0)
        self.assertFalse(settings["animation_enabled"])
        self.assertEqual(settings["animation_frames"], 20)

    def test_load_broken_json_raises(self):
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            settings_mod.load_settings(self.path)

    def test_save_load_round_trip(self):
        settings = settings_mod.default_settings()
        settings["width"] = 1920
        settings["height"] = 1080
        settings["output"] = "pics/wall.png"
        settings["colors"]["文書"] = "#010203"
        settings["watch_interval"] = 3.5
        settings["animation_enabled"] = False
        settings["animation_frames"] = 8
        written = settings_mod.save_settings(settings, self.path)
        self.assertEqual(written, self.path)
        loaded = settings_mod.load_settings(self.path)
        self.assertEqual(loaded, settings)

    def test_saved_file_is_readable_by_config_module(self):
        settings = settings_mod.default_settings()
        settings["width"] = 1600
        settings["colors"]["画像"] = "#A0B0C0"
        settings_mod.save_settings(settings, self.path)
        cfg = config_mod.load_config(self.path)
        self.assertEqual(cfg["width"], 1600)
        self.assertEqual(cfg["colors"]["画像"], "#A0B0C0")
        self.assertEqual(cfg["output"], settings["output"])


class FormConversionTest(unittest.TestCase):
    def test_form_round_trip(self):
        settings = settings_mod.default_settings()
        settings["width"] = 1920
        settings["watch_interval"] = 1.5
        settings["animation_frames"] = 16
        values = settings_mod.form_values(settings)
        self.assertEqual(values["width"], "1920")
        self.assertEqual(values["height"], "")
        self.assertEqual(values["watch_interval"], "1.5")
        self.assertEqual(values["animation_frames"], "16")
        self.assertTrue(values["animation_enabled"])
        back = settings_mod.settings_from_form(values)
        self.assertEqual(back, settings)

    def test_settings_from_form_parses_strings(self):
        values = {
            "width": " 1280 ",
            "height": "",
            "output": " x.png ",
            "colors": {"アプリ": "#4080ff"},
            "watch_interval": "4",
            "animation_enabled": False,
            "animation_frames": "10",
        }
        settings = settings_mod.settings_from_form(values)
        self.assertEqual(settings["width"], 1280)
        self.assertIsNone(settings["height"])
        self.assertEqual(settings["output"], "x.png")
        self.assertEqual(settings["colors"], {"アプリ": "#4080FF"})
        self.assertEqual(settings["watch_interval"], 4.0)
        self.assertFalse(settings["animation_enabled"])
        self.assertEqual(settings["animation_frames"], 10)

    def test_settings_from_form_rejects_bad_input(self):
        base = settings_mod.form_values(settings_mod.default_settings())
        for key, bad in [
            ("width", "abc"),
            ("height", "-1"),
            ("watch_interval", "soon"),
            ("animation_frames", "1"),
        ]:
            values = dict(base, **{key: bad})
            with self.assertRaises(ValueError, msg=f"{key}={bad}"):
                settings_mod.settings_from_form(values)
        values = dict(base)
        values["colors"] = {"アプリ": "blue"}
        with self.assertRaises(ValueError):
            settings_mod.settings_from_form(values)


class ApplyFormTest(unittest.TestCase):
    def test_apply_form_saves_and_rebuilds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            calls = []

            def stub_rebuild(cfg):
                calls.append(cfg)
                return Path(tmp) / "wall.png"

            values = settings_mod.form_values(settings_mod.default_settings())
            values["width"] = "1920"
            values["colors"]["アプリ"] = "#000001"
            out = settings_mod.apply_form(values, path, rebuild=stub_rebuild)
            self.assertEqual(out, Path(tmp) / "wall.png")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["width"], 1920)
            self.assertEqual(calls[0]["colors"]["アプリ"], "#000001")
            # 保存されたファイルも同じ内容で読める。
            loaded = settings_mod.load_settings(path)
            self.assertEqual(loaded["width"], 1920)
            self.assertEqual(loaded["colors"]["アプリ"], "#000001")

    def test_apply_form_retains_latest_json_only_video_fps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            path.write_text('{"video_fps": 24, "width": 1280}', encoding="utf-8")
            values = settings_mod.form_values(settings_mod.load_settings(path))
            # Another process may edit options that the form does not expose.
            path.write_text('{"video_fps": 29.97, "width": 1280}', encoding="utf-8")
            values["width"] = "1920"
            rebuild_configs = []

            def rebuild(cfg):
                rebuild_configs.append(cfg)
                return path.with_suffix(".png")

            self.assertEqual(settings_mod.apply_form(values, path, rebuild), path.with_suffix(".png"))
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved.get("video_fps"), 29.97)
            self.assertEqual(saved["width"], 1920)
            self.assertEqual(config_mod.video_fps(config_mod.load_config(path)), 29.97)
            self.assertEqual(rebuild_configs, [saved])

    def test_save_preserves_fps_without_adding_it_to_new_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            defaults = settings_mod.default_settings()
            self.assertEqual(settings_mod.save_settings(defaults, path), path)
            self.assertNotIn("video_fps", json.loads(path.read_text(encoding="utf-8")))
            path.write_text('{"video_fps": 24}', encoding="utf-8")
            self.assertEqual(settings_mod.save_settings(defaults, path), path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")).get("video_fps"), 24)

    def test_apply_form_bad_input_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            values = settings_mod.form_values(settings_mod.default_settings())
            values["animation_frames"] = "0"
            with self.assertRaises(ValueError):
                settings_mod.apply_form(
                    values, path, rebuild=lambda cfg: Path("x.png")
                )
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
