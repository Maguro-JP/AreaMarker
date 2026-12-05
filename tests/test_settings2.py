"""settings.py の拡張分（塗り・枠・背景・エリアのオンオフ）の試験。

GUI そのものは開かず、変換と読み書きを確かめる。
"""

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


class StyleConversionTest(unittest.TestCase):
    def test_parse_opacity_accepts_int_and_string(self):
        self.assertEqual(settings_mod.parse_opacity(0), 0)
        self.assertEqual(settings_mod.parse_opacity(100), 100)
        self.assertEqual(settings_mod.parse_opacity(55), 55)
        self.assertEqual(settings_mod.parse_opacity("55"), 55)
        self.assertEqual(settings_mod.parse_opacity(" 30 "), 30)

    def test_parse_opacity_rejects_bad_values(self):
        for bad in [101, -1, "101", "-5", "abc", "", None, True, 50.5]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_opacity(bad)

    def test_parse_border_width(self):
        self.assertEqual(settings_mod.parse_border_width(3), 3)
        self.assertEqual(settings_mod.parse_border_width("5"), 5)
        self.assertEqual(settings_mod.parse_border_width(" 2 "), 2)

    def test_parse_border_width_rejects_bad_values(self):
        for bad in [0, -1, "0", "-2", "abc", "", None, True, "1.5"]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_border_width(bad)

    def test_parse_background(self):
        self.assertIsNone(settings_mod.parse_background(None))
        self.assertIsNone(settings_mod.parse_background(""))
        self.assertIsNone(settings_mod.parse_background("   "))
        self.assertEqual(
            settings_mod.parse_background(" pics/bg.png "), "pics/bg.png"
        )
        self.assertEqual(
            settings_mod.parse_background("movie.mp4"), "movie.mp4"
        )

    def test_format_background(self):
        self.assertEqual(settings_mod.format_background(None), "")
        self.assertEqual(settings_mod.format_background("a.png"), "a.png")


class StyleDefaultsTest(unittest.TestCase):
    def test_default_settings_have_style_keys(self):
        settings = settings_mod.default_settings()
        self.assertEqual(
            settings["area_opacity"], settings_mod.DEFAULT_AREA_OPACITY
        )
        self.assertTrue(settings["fill_enabled"])
        self.assertTrue(settings["border_enabled"])
        self.assertEqual(
            settings["border_color"], settings_mod.DEFAULT_BORDER_COLOR
        )
        self.assertEqual(
            settings["border_width"], settings_mod.DEFAULT_BORDER_WIDTH
        )
        self.assertEqual(
            settings["border_opacity"], settings_mod.DEFAULT_BORDER_OPACITY
        )
        self.assertIsNone(settings["background"])

    def test_default_areas_all_enabled(self):
        settings = settings_mod.default_settings()
        self.assertEqual(
            set(settings["areas"]), {area.name for area in DEFAULT_AREAS}
        )
        for entry in settings["areas"].values():
            self.assertEqual(entry, {"enabled": True})

    def test_areas_to_config_accepts_both_forms(self):
        result = settings_mod.areas_to_config(
            {"アプリ": {"enabled": False}, "文書": True}
        )
        self.assertEqual(
            result,
            {"アプリ": {"enabled": False}, "文書": {"enabled": True}},
        )
        self.assertEqual(settings_mod.areas_to_config(None), {})


class StyleLoadSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "areamarker.json"

    def test_load_reads_style_keys(self):
        self.path.write_text(
            json.dumps(
                {
                    "area_opacity": 40,
                    "fill_enabled": False,
                    "border_enabled": False,
                    "border_color": "#112233",
                    "border_width": 6,
                    "border_opacity": 90,
                    "background": "pics/bg.mp4",
                    "areas": {
                        "アプリ": {"enabled": False},
                        "画像": {"enabled": True},
                    },
                }
            ),
            encoding="utf-8",
        )
        settings = settings_mod.load_settings(self.path)
        self.assertEqual(settings["area_opacity"], 40)
        self.assertFalse(settings["fill_enabled"])
        self.assertFalse(settings["border_enabled"])
        self.assertEqual(settings["border_color"], "#112233")
        self.assertEqual(settings["border_width"], 6)
        self.assertEqual(settings["border_opacity"], 90)
        self.assertEqual(settings["background"], "pics/bg.mp4")
        self.assertFalse(settings["areas"]["アプリ"]["enabled"])
        self.assertTrue(settings["areas"]["画像"]["enabled"])
        # 書かれていないエリアは既定（オン）のまま。
        self.assertTrue(settings["areas"]["文書"]["enabled"])

    def test_load_accepts_area_bool_shorthand(self):
        self.path.write_text(
            json.dumps({"areas": {"フォルダ": False}}),
            encoding="utf-8",
        )
        settings = settings_mod.load_settings(self.path)
        self.assertFalse(settings["areas"]["フォルダ"]["enabled"])

    def test_load_ignores_bad_style_values(self):
        self.path.write_text(
            json.dumps(
                {
                    "area_opacity": 150,
                    "fill_enabled": "yes",
                    "border_color": "blue",
                    "border_width": 0,
                    "border_opacity": -3,
                    "background": 42,
                    "areas": {"アプリ": {"enabled": "no"}},
                }
            ),
            encoding="utf-8",
        )
        settings = settings_mod.load_settings(self.path)
        defaults = settings_mod.default_settings()
        self.assertEqual(settings["area_opacity"], defaults["area_opacity"])
        self.assertEqual(settings["fill_enabled"], defaults["fill_enabled"])
        self.assertEqual(settings["border_color"], defaults["border_color"])
        self.assertEqual(settings["border_width"], defaults["border_width"])
        self.assertEqual(
            settings["border_opacity"], defaults["border_opacity"]
        )
        self.assertIsNone(settings["background"])
        self.assertTrue(settings["areas"]["アプリ"]["enabled"])

    def test_load_background_null_means_none(self):
        self.path.write_text(
            json.dumps({"background": None}), encoding="utf-8"
        )
        settings = settings_mod.load_settings(self.path)
        self.assertIsNone(settings["background"])

    def test_save_load_round_trip_with_style(self):
        settings = settings_mod.default_settings()
        settings["area_opacity"] = 65
        settings["fill_enabled"] = False
        settings["border_enabled"] = True
        settings["border_color"] = "#0A0B0C"
        settings["border_width"] = 4
        settings["border_opacity"] = 33
        settings["background"] = "bg/写真.jpg"
        settings["areas"]["圧縮"]["enabled"] = False
        settings_mod.save_settings(settings, self.path)
        loaded = settings_mod.load_settings(self.path)
        self.assertEqual(loaded, settings)

    def test_saved_style_keys_are_in_file(self):
        settings = settings_mod.default_settings()
        settings["area_opacity"] = 10
        settings["background"] = "movie.webm"
        settings["areas"]["その他"]["enabled"] = False
        settings_mod.save_settings(settings, self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["area_opacity"], 10)
        self.assertEqual(data["fill_enabled"], True)
        self.assertEqual(data["border_enabled"], True)
        self.assertEqual(data["border_color"], "#FFFFFF")
        self.assertEqual(data["border_width"], 3)
        self.assertEqual(data["border_opacity"], 78)
        self.assertEqual(data["background"], "movie.webm")
        self.assertEqual(data["areas"]["その他"], {"enabled": False})
        self.assertEqual(data["areas"]["アプリ"], {"enabled": True})

    def test_saved_file_still_readable_by_config_module(self):
        settings = settings_mod.default_settings()
        settings["background"] = "bg.png"
        settings_mod.save_settings(settings, self.path)
        cfg = config_mod.load_config(self.path)
        self.assertEqual(cfg["output"], settings["output"])


class StyleFormConversionTest(unittest.TestCase):
    def test_form_round_trip_with_style(self):
        settings = settings_mod.default_settings()
        settings["area_opacity"] = 45
        settings["fill_enabled"] = False
        settings["border_enabled"] = False
        settings["border_color"] = "#123456"
        settings["border_width"] = 7
        settings["border_opacity"] = 12
        settings["background"] = "videos/loop.mp4"
        settings["areas"]["フォルダ"]["enabled"] = False
        values = settings_mod.form_values(settings)
        self.assertEqual(values["area_opacity"], 45)
        self.assertFalse(values["fill_enabled"])
        self.assertFalse(values["border_enabled"])
        self.assertEqual(values["border_color"], "#123456")
        self.assertEqual(values["border_width"], "7")
        self.assertEqual(values["border_opacity"], 12)
        self.assertEqual(values["background"], "videos/loop.mp4")
        self.assertFalse(values["area_enabled"]["フォルダ"])
        self.assertTrue(values["area_enabled"]["アプリ"])
        back = settings_mod.settings_from_form(values)
        self.assertEqual(back, settings)

    def test_form_background_empty_means_none(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        self.assertEqual(values["background"], "")
        settings = settings_mod.settings_from_form(values)
        self.assertIsNone(settings["background"])

    def test_settings_from_form_parses_style_strings(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["area_opacity"] = "80"
        values["border_opacity"] = "5"
        values["border_width"] = "9"
        values["border_color"] = "#abcdef"
        values["background"] = " bg.png "
        values["area_enabled"]["文書"] = False
        settings = settings_mod.settings_from_form(values)
        self.assertEqual(settings["area_opacity"], 80)
        self.assertEqual(settings["border_opacity"], 5)
        self.assertEqual(settings["border_width"], 9)
        self.assertEqual(settings["border_color"], "#ABCDEF")
        self.assertEqual(settings["background"], "bg.png")
        self.assertFalse(settings["areas"]["文書"]["enabled"])

    def test_settings_from_form_rejects_bad_style_input(self):
        base = settings_mod.form_values(settings_mod.default_settings())
        for key, bad in [
            ("area_opacity", 101),
            ("area_opacity", "high"),
            ("border_opacity", -1),
            ("border_width", "0"),
            ("border_width", "thick"),
            ("border_color", "white"),
        ]:
            values = dict(base, **{key: bad})
            with self.assertRaises(ValueError, msg=f"{key}={bad}"):
                settings_mod.settings_from_form(values)


class StyleApplyFormTest(unittest.TestCase):
    def test_apply_form_passes_style_to_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            calls = []

            def stub_rebuild(cfg):
                calls.append(cfg)
                return Path(tmp) / "wall.png"

            values = settings_mod.form_values(settings_mod.default_settings())
            values["area_opacity"] = 25
            values["fill_enabled"] = False
            values["border_color"] = "#010101"
            values["background"] = "bg.mp4"
            values["area_enabled"]["画像"] = False
            out = settings_mod.apply_form(values, path, rebuild=stub_rebuild)
            self.assertEqual(out, Path(tmp) / "wall.png")
            self.assertEqual(len(calls), 1)
            cfg = calls[0]
            self.assertEqual(cfg["area_opacity"], 25)
            self.assertFalse(cfg["fill_enabled"])
            self.assertEqual(cfg["border_color"], "#010101")
            self.assertEqual(cfg["background"], "bg.mp4")
            self.assertEqual(cfg["areas"]["画像"], {"enabled": False})
            loaded = settings_mod.load_settings(path)
            self.assertEqual(loaded["area_opacity"], 25)
            self.assertFalse(loaded["areas"]["画像"]["enabled"])

    def test_apply_form_bad_style_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            values = settings_mod.form_values(settings_mod.default_settings())
            values["area_opacity"] = 200
            with self.assertRaises(ValueError):
                settings_mod.apply_form(
                    values, path, rebuild=lambda cfg: Path("x.png")
                )
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
