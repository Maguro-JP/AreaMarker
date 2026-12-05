"""settings.py のフォトフレーム節の試験。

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


def sample_photoframe() -> dict:
    """設定画面の内部の形のフォトフレーム設定（上書きつき）。"""
    return {
        "enabled": True,
        "source_folder": "pics/family",
        "images": ["pics/a.jpg", "pics/b.jpg", "pics/c.jpg"],
        "order": "random",
        "interval": 15.0,
        "transition": "slide_left",
        "transition_seconds": 0.8,
        "fit": "contain",
        "per_image": {
            "pics/b.jpg": {
                "interval": 60.0,
                "transition": "zoom",
                "transition_seconds": None,
                "fit": None,
                "enabled": True,
            },
            "pics/c.jpg": {
                "interval": None,
                "transition": None,
                "transition_seconds": None,
                "fit": None,
                "enabled": False,
            },
        },
    }


class PhotoframeConversionTest(unittest.TestCase):
    def test_parse_order(self):
        for ok in settings_mod.PHOTOFRAME_ORDERS:
            self.assertEqual(settings_mod.parse_order(ok), ok)
        self.assertEqual(settings_mod.parse_order(" random "), "random")

    def test_parse_order_rejects_bad_values(self):
        for bad in ["", "shuffle", "順番", None, 3]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_order(bad)

    def test_parse_transition(self):
        for ok in settings_mod.PHOTOFRAME_TRANSITIONS:
            self.assertEqual(settings_mod.parse_transition(ok), ok)

    def test_parse_transition_rejects_bad_values(self):
        for bad in ["", "spin", None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_transition(bad)

    def test_parse_fit(self):
        for ok in settings_mod.PHOTOFRAME_FITS:
            self.assertEqual(settings_mod.parse_fit(ok), ok)

    def test_parse_fit_rejects_bad_values(self):
        for bad in ["", "tile", None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_fit(bad)

    def test_parse_seconds(self):
        self.assertEqual(settings_mod.parse_seconds("30"), 30.0)
        self.assertEqual(settings_mod.parse_seconds(" 2.5 "), 2.5)
        self.assertEqual(settings_mod.parse_seconds(10), 10.0)

    def test_parse_seconds_rejects_bad_values(self):
        for bad in ["", "0", "-1", "abc", None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_seconds(bad)

    def test_parse_transition_seconds_allows_zero(self):
        self.assertEqual(
            settings_mod.parse_transition_seconds("0"), 0.0
        )
        self.assertEqual(
            settings_mod.parse_transition_seconds("1.5"), 1.5
        )

    def test_parse_transition_seconds_rejects_bad_values(self):
        for bad in ["", "-0.5", "abc", None]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.parse_transition_seconds(bad)

    def test_normalize_images(self):
        self.assertEqual(
            settings_mod.normalize_images(
                [" a.jpg ", "", "b.jpg", "a.jpg", "  "]
            ),
            ["a.jpg", "b.jpg"],
        )
        self.assertEqual(settings_mod.normalize_images(None), [])
        self.assertEqual(settings_mod.normalize_images([]), [])

    def test_normalize_images_rejects_bad_values(self):
        for bad in ["a.jpg", 3, ["ok.jpg", 5]]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                settings_mod.normalize_images(bad)


class PhotoframeConfigTest(unittest.TestCase):
    def test_default_photoframe(self):
        pf = settings_mod.default_photoframe()
        self.assertFalse(pf["enabled"])
        self.assertIsNone(pf["source_folder"])
        self.assertEqual(pf["images"], [])
        self.assertEqual(pf["order"], settings_mod.DEFAULT_PHOTOFRAME_ORDER)
        self.assertEqual(
            pf["interval"], settings_mod.DEFAULT_PHOTOFRAME_INTERVAL
        )
        self.assertEqual(
            pf["transition"], settings_mod.DEFAULT_PHOTOFRAME_TRANSITION
        )
        self.assertEqual(
            pf["transition_seconds"],
            settings_mod.DEFAULT_PHOTOFRAME_TRANSITION_SECONDS,
        )
        self.assertEqual(pf["fit"], settings_mod.DEFAULT_PHOTOFRAME_FIT)
        self.assertEqual(pf["per_image"], {})

    def test_default_settings_have_photoframe(self):
        settings = settings_mod.default_settings()
        self.assertEqual(
            settings["photoframe"], settings_mod.default_photoframe()
        )

    def test_photoframe_to_config_cleans_per_image(self):
        cfg = settings_mod.photoframe_to_config(sample_photoframe())
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["source_folder"], "pics/family")
        self.assertEqual(
            cfg["images"], ["pics/a.jpg", "pics/b.jpg", "pics/c.jpg"]
        )
        self.assertEqual(cfg["order"], "random")
        self.assertEqual(cfg["interval"], 15.0)
        self.assertEqual(cfg["transition"], "slide_left")
        # 未設定の項目と既定の enabled は書かれない。
        self.assertEqual(
            cfg["per_image"]["pics/b.jpg"],
            {"interval": 60.0, "transition": "zoom"},
        )
        self.assertEqual(
            cfg["per_image"]["pics/c.jpg"], {"enabled": False}
        )

    def test_photoframe_to_config_drops_empty_override(self):
        pf = sample_photoframe()
        pf["per_image"]["pics/a.jpg"] = {
            "interval": None,
            "transition": None,
            "transition_seconds": None,
            "fit": None,
            "enabled": True,
        }
        cfg = settings_mod.photoframe_to_config(pf)
        self.assertNotIn("pics/a.jpg", cfg["per_image"])

    def test_photoframe_to_config_rejects_bad_values(self):
        pf = sample_photoframe()
        pf["interval"] = 0
        with self.assertRaises(ValueError):
            settings_mod.photoframe_to_config(pf)
        pf = sample_photoframe()
        pf["order"] = "shuffle"
        with self.assertRaises(ValueError):
            settings_mod.photoframe_to_config(pf)
        pf = sample_photoframe()
        pf["per_image"]["pics/a.jpg"] = {"interval": -3}
        with self.assertRaises(ValueError):
            settings_mod.photoframe_to_config(pf)

    def test_image_override_round_trip(self):
        entry = {
            "interval": 5.0,
            "transition": "fade",
            "transition_seconds": 0.25,
            "fit": "stretch",
            "enabled": False,
        }
        cfg = settings_mod.image_override_to_config(entry)
        self.assertEqual(cfg, entry)
        self.assertEqual(
            settings_mod.normalize_image_override(cfg), entry
        )


class PhotoframeLoadSaveTest(unittest.TestCase):
    def _write_config(self, directory: Path, data: dict) -> Path:
        path = directory / config_mod.CONFIG_FILENAME
        path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        return path

    def test_save_load_round_trip_with_photoframe(self):
        settings = settings_mod.default_settings()
        settings["photoframe"] = sample_photoframe()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / config_mod.CONFIG_FILENAME
            settings_mod.save_settings(settings, path)
            loaded = settings_mod.load_settings(path)
        pf = loaded["photoframe"]
        self.assertTrue(pf["enabled"])
        self.assertEqual(pf["source_folder"], "pics/family")
        self.assertEqual(
            pf["images"], ["pics/a.jpg", "pics/b.jpg", "pics/c.jpg"]
        )
        self.assertEqual(pf["order"], "random")
        self.assertEqual(pf["interval"], 15.0)
        self.assertEqual(pf["transition"], "slide_left")
        self.assertEqual(pf["transition_seconds"], 0.8)
        self.assertEqual(pf["fit"], "contain")
        self.assertEqual(
            pf["per_image"]["pics/b.jpg"],
            {
                "interval": 60.0,
                "transition": "zoom",
                "transition_seconds": None,
                "fit": None,
                "enabled": True,
            },
        )
        self.assertFalse(pf["per_image"]["pics/c.jpg"]["enabled"])

    def test_saved_file_has_photoframe_section(self):
        settings = settings_mod.default_settings()
        settings["photoframe"] = sample_photoframe()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / config_mod.CONFIG_FILENAME
            settings_mod.save_settings(settings, path)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("photoframe", data)
        self.assertEqual(data["photoframe"]["order"], "random")
        self.assertEqual(
            data["photoframe"]["per_image"]["pics/c.jpg"],
            {"enabled": False},
        )

    def test_saved_file_still_readable_by_config_module(self):
        settings = settings_mod.default_settings()
        settings["photoframe"] = sample_photoframe()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / config_mod.CONFIG_FILENAME
            settings_mod.save_settings(settings, path)
            cfg = config_mod.load_config(path)
        self.assertEqual(cfg["output"], settings["output"])

    def test_load_without_photoframe_section_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_config(Path(tmp), {"output": "x.png"})
            loaded = settings_mod.load_settings(path)
        self.assertEqual(
            loaded["photoframe"], settings_mod.default_photoframe()
        )

    def test_load_ignores_bad_photoframe_values(self):
        data = {
            "photoframe": {
                "enabled": "yes",
                "order": "shuffle",
                "interval": -5,
                "transition": "spin",
                "transition_seconds": "long",
                "fit": "tile",
                "images": "not-a-list",
                "per_image": {
                    "pics/a.jpg": {"interval": "soon"},
                    "pics/b.jpg": {"interval": 9},
                },
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_config(Path(tmp), data)
            loaded = settings_mod.load_settings(path)
        pf = loaded["photoframe"]
        defaults = settings_mod.default_photoframe()
        self.assertEqual(pf["enabled"], defaults["enabled"])
        self.assertEqual(pf["order"], defaults["order"])
        self.assertEqual(pf["interval"], defaults["interval"])
        self.assertEqual(pf["transition"], defaults["transition"])
        self.assertEqual(pf["fit"], defaults["fit"])
        self.assertNotIn("pics/a.jpg", pf["per_image"])
        self.assertEqual(
            pf["per_image"]["pics/b.jpg"]["interval"], 9.0
        )


class PhotoframeFormTest(unittest.TestCase):
    def test_form_round_trip_with_photoframe(self):
        settings = settings_mod.default_settings()
        settings["photoframe"] = sample_photoframe()
        values = settings_mod.form_values(settings)
        pf_values = values["photoframe"]
        self.assertEqual(pf_values["interval"], "15")
        self.assertEqual(pf_values["transition_seconds"], "0.8")
        self.assertEqual(
            pf_values["per_image"]["pics/b.jpg"]["interval"], "60"
        )
        self.assertEqual(
            pf_values["per_image"]["pics/b.jpg"]["transition_seconds"], ""
        )
        back = settings_mod.settings_from_form(values)
        self.assertEqual(back["photoframe"], settings["photoframe"])

    def test_form_empty_override_is_dropped(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["images"] = ["pics/a.jpg"]
        values["photoframe"]["per_image"] = {
            "pics/a.jpg": {
                "interval": "",
                "transition": "",
                "transition_seconds": "",
                "fit": "",
                "enabled": True,
            }
        }
        settings = settings_mod.settings_from_form(values)
        self.assertEqual(settings["photoframe"]["per_image"], {})

    def test_form_disabled_only_override_is_kept(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["images"] = ["pics/a.jpg"]
        values["photoframe"]["per_image"] = {
            "pics/a.jpg": {
                "interval": "",
                "transition": "",
                "transition_seconds": "",
                "fit": "",
                "enabled": False,
            }
        }
        settings = settings_mod.settings_from_form(values)
        entry = settings["photoframe"]["per_image"]["pics/a.jpg"]
        self.assertFalse(entry["enabled"])
        self.assertIsNone(entry["interval"])

    def test_form_rejects_bad_photoframe_input(self):
        base = settings_mod.form_values(settings_mod.default_settings())
        for key, bad in [
            ("interval", "abc"),
            ("interval", "0"),
            ("transition_seconds", "-1"),
            ("order", "shuffle"),
            ("transition", "spin"),
            ("fit", "tile"),
        ]:
            values = json.loads(json.dumps(base))
            values["photoframe"][key] = bad
            with self.assertRaises(ValueError, msg=f"{key}={bad}"):
                settings_mod.settings_from_form(values)

    def test_form_rejects_bad_per_image_input(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["images"] = ["pics/a.jpg"]
        values["photoframe"]["per_image"] = {
            "pics/a.jpg": {
                "interval": "-2",
                "transition": "",
                "transition_seconds": "",
                "fit": "",
                "enabled": True,
            }
        }
        with self.assertRaises(ValueError):
            settings_mod.settings_from_form(values)

    def test_form_without_photoframe_key_uses_defaults(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        del values["photoframe"]
        settings = settings_mod.settings_from_form(values)
        self.assertEqual(
            settings["photoframe"], settings_mod.default_photoframe()
        )

    def test_clear_image_override(self):
        pf = sample_photoframe()
        cleared = settings_mod.clear_image_override(pf, "pics/b.jpg")
        self.assertNotIn("pics/b.jpg", cleared["per_image"])
        self.assertIn("pics/c.jpg", cleared["per_image"])
        # 元の設定は変わらない。
        self.assertIn("pics/b.jpg", pf["per_image"])
        unchanged = settings_mod.clear_image_override(pf, "pics/zzz.jpg")
        self.assertEqual(unchanged["per_image"], pf["per_image"])

    def test_apply_form_passes_photoframe_to_rebuild(self):
        captured = {}

        def fake_rebuild(cfg):
            captured.update(cfg)
            return Path("wall.png")

        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["enabled"] = True
        values["photoframe"]["images"] = ["pics/a.jpg"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / config_mod.CONFIG_FILENAME
            out = settings_mod.apply_form(
                values, path, rebuild=fake_rebuild
            )
        self.assertEqual(out, Path("wall.png"))
        self.assertTrue(captured["photoframe"]["enabled"])
        self.assertEqual(
            captured["photoframe"]["images"], ["pics/a.jpg"]
        )


class PhotoframeOmakaseBulkTest(unittest.TestCase):
    def test_omakase_photoframe(self):
        pf = settings_mod.omakase_photoframe(sample_photoframe())
        self.assertEqual(pf["order"], "omakase")
        self.assertEqual(pf["transition"], "omakase")
        self.assertEqual(pf["per_image"], {})
        # フォルダと一覧とオンオフは引き継ぐ。
        self.assertEqual(pf["source_folder"], "pics/family")
        self.assertEqual(
            pf["images"], ["pics/a.jpg", "pics/b.jpg", "pics/c.jpg"]
        )
        self.assertTrue(pf["enabled"])

    def test_omakase_form_values(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["enabled"] = True
        values["photoframe"]["images"] = ["pics/a.jpg"]
        values["photoframe"]["order"] = "sequential"
        updated = settings_mod.omakase_form_values(values)
        pf = updated["photoframe"]
        self.assertEqual(pf["order"], "omakase")
        self.assertEqual(pf["transition"], "omakase")
        self.assertEqual(pf["images"], ["pics/a.jpg"])
        self.assertTrue(pf["enabled"])
        # 元の入力は変わらない。
        self.assertEqual(values["photoframe"]["order"], "sequential")

    def test_bulk_applies_global_values_to_all_images(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["images"] = ["pics/a.jpg", "pics/b.jpg"]
        values["photoframe"]["interval"] = "45"
        values["photoframe"]["transition"] = "zoom"
        updated = settings_mod.bulk_photoframe_form_values(values)
        per_image = updated["photoframe"]["per_image"]
        for path in ("pics/a.jpg", "pics/b.jpg"):
            self.assertEqual(per_image[path]["interval"], "45")
            self.assertEqual(per_image[path]["transition"], "zoom")
        settings = settings_mod.settings_from_form(updated)
        self.assertEqual(
            settings["photoframe"]["per_image"]["pics/a.jpg"]["interval"],
            45.0,
        )
        # 元の入力は変わらない。
        self.assertEqual(values["photoframe"]["per_image"], {})

    def test_bulk_keeps_per_image_enabled(self):
        values = settings_mod.form_values(settings_mod.default_settings())
        values["photoframe"]["images"] = ["pics/a.jpg"]
        values["photoframe"]["per_image"] = {
            "pics/a.jpg": {
                "interval": "",
                "transition": "",
                "transition_seconds": "",
                "fit": "",
                "enabled": False,
            }
        }
        updated = settings_mod.bulk_photoframe_form_values(values)
        entry = updated["photoframe"]["per_image"]["pics/a.jpg"]
        self.assertFalse(entry["enabled"])
        self.assertEqual(entry["interval"], "30")


if __name__ == "__main__":
    unittest.main()
