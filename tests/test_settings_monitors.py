"""設定画面の、モニターごとの表示・文字・スタートアップの値の試験。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from areamarker import autostart, config, settings
from areamarker.monitors import Monitor

LEFT = Monitor(0, 0, 3840, 2160, id=r"\\?\DISPLAY#A", device=r"\\.\DISPLAY1",
               name="U2720Q", primary=True)
RIGHT = Monitor(3840, 0, 1920, 1080, id=r"\\?\DISPLAY#B",
                device=r"\\.\DISPLAY2")
AWAY = r"\\?\DISPLAY#GONE"


class MonitorRowsTest(unittest.TestCase):
    def test_one_row_per_connected_monitor(self):
        saved = {RIGHT.id: {"mode": "video", "background": "a.mp4"},
                 AWAY: {"mode": "jelly", "background": None}}
        rows = settings.monitor_rows([LEFT, RIGHT], saved)
        self.assertEqual(
            [(row["key"], row["mode"], row["background"]) for row in rows],
            [(LEFT.id, "inherit", ""), (RIGHT.id, "video", "a.mp4")])
        for part in ("モニター 1", "U2720Q", "3840×2160", "メイン"):
            self.assertIn(part, rows[0]["label"])
        self.assertIn("1 台分", settings.away_note(rows, saved))
        self.assertEqual(settings.away_note(rows, {}), "")

    def test_existing_key_is_reused(self):
        for key in (LEFT.device, LEFT.id.lower()):
            row, = settings.monitor_rows([LEFT], {key: {"mode": "off"}})
            self.assertEqual((row["key"], row["mode"]), (key, "off"))

    def test_every_mode_has_a_name_and_an_explanation(self):
        self.assertEqual(tuple(settings.MONITOR_MODE_LABELS), config.MONITOR_MODES)
        for mode in config.MONITOR_MODES:
            self.assertTrue(settings.monitor_hint(mode, ""))
        self.assertIn("Windows の壁紙", settings.monitor_hint("bubble", ""))
        self.assertIn("選んでください", settings.monitor_hint("video", "", "a.png"))
        self.assertIn("共通の設定", settings.monitor_hint("video", "", "a.mp4"))


class MonitorsFromFormTest(unittest.TestCase):
    def convert(self, mode, background="", saved=None, **options):
        row, = settings.monitor_rows([LEFT], saved or {})
        row.update(mode=mode, background=background)
        return settings.monitors_from_form(saved or {}, [row], **options)

    def test_disconnected_monitor_is_kept(self):
        saved = {AWAY: {"mode": "jelly", "background": "sea.png"}}
        self.assertEqual(self.convert("bubble", " back.png ", saved),
                         {**saved, LEFT.id: {"mode": "bubble",
                                             "background": "back.png"}})

    def test_common_setting_needs_no_entry(self):
        saved = {LEFT.id: {"mode": "bubble", "background": None}}
        self.assertEqual(self.convert("inherit", "", saved), {})
        # 共通の設定に戻しても、選んだファイルは次のために覚えておく。
        self.assertEqual(self.convert("inherit", "a.mp4", saved)[LEFT.id],
                         {"mode": "inherit", "background": "a.mp4"})

    def test_missing_choices_are_refused_with_the_monitor_name(self):
        for mode, background, options in (
            ("video", "", {}),
            ("video", "", {"common_background": "a.png"}),
            ("video", "a.png", {"common_background": "a.mp4"}),
            ("photo", "", {}),
            ("photo", "", {"photoframe": {"images": [], "source_folder": None}}),
        ):
            with self.subTest(mode=mode, background=background), \
                 self.assertRaisesRegex(ValueError, "モニター 1"):
                self.convert(mode, background, **options)

    def test_enough_choices_are_accepted(self):
        self.convert("video", "A.MP4")
        self.convert("video", "", common_background="a.mp4")
        self.convert("photo", photoframe={"source_folder": "pics"})
        self.convert("photo", photoframe={"images": ["a.png"]})


class SavedFileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "areamarker.json"

    def test_window_round_trip(self):
        away = {"mode": "photo", "background": None}
        self.path.write_text(json.dumps({"monitors": {AWAY: away}}),
                             encoding="utf-8")
        values = settings.form_values(settings.load_settings(self.path))
        rows = settings.monitor_rows([LEFT, RIGHT], values["monitors"])
        rows[0].update(mode="jelly")
        rows[1].update(mode="video", background="a.mp4")
        values.update(monitor_rows=rows, name_enabled=False, items_enabled=False)
        settings.save_form(values, self.path)
        cfg = config.load_config(self.path)
        self.assertFalse(config.text_enabled(cfg))
        self.assertEqual(cfg["monitors"][AWAY], away)
        self.assertEqual(config.monitor_content(cfg, LEFT).look, "jelly")
        self.assertEqual(config.monitor_content(cfg, RIGHT).path, "a.mp4")

    def test_untouched_file_keeps_its_meaning(self):
        self.path.write_text('{"animated_effect": "bubble"}', encoding="utf-8")
        values = settings.form_values(settings.load_settings(self.path))
        values["monitor_rows"] = settings.monitor_rows([LEFT, RIGHT], {})
        cfg = settings.save_form(values, self.path)
        self.assertEqual(cfg["monitors"], {})
        self.assertTrue(cfg["name_enabled"])
        self.assertTrue(cfg["items_enabled"])
        self.assertEqual(config.monitor_content(cfg, RIGHT),
                         config.MonitorContent("bubble"))


class WindowValuesTest(unittest.TestCase):
    """設定画面のページが使う、値の変換。"""

    def values(self, **changes):
        return {**settings.form_values(settings.default_settings()), **changes}

    def test_names_and_lists_are_saved_apart(self):
        for name, items in ((False, True), (True, False)):
            with self.subTest(name=name, items=items):
                cfg = settings.settings_from_form(self.values(
                    name_enabled=name, items_enabled=items))
                self.assertIs(config.name_enabled(cfg), name)
                self.assertIs(config.items_enabled(cfg), items)

    def test_file_of_the_former_version_hides_both(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "areamarker.json"
            path.write_text('{"text_enabled": false}', encoding="utf-8")
            loaded = settings.load_settings(path)
            self.assertFalse(loaded["name_enabled"])
            self.assertFalse(loaded["items_enabled"])
            settings.save_form(settings.form_values(loaded), path)
            self.assertFalse(config.name_enabled(config.load_config(path)))

    def test_frame_limit(self):
        self.assertIsNone(settings.parse_video_fps(" "))
        self.assertEqual(settings.parse_video_fps("24"), 24)
        for text in ("0", "-1", "nan", "はやく"):
            with self.subTest(text), self.assertRaises(ValueError):
                settings.parse_video_fps(text)

    def test_theme_is_found_from_the_colors(self):
        values = self.values()
        self.assertEqual(settings.matching_theme(values), "標準")
        values["colors"]["アプリ"] = "#010203"
        self.assertEqual(settings.matching_theme(values), "")

    def test_sample_accepts_input_that_is_still_being_typed(self):
        cfg = settings.sample_config(self.values(
            width="12x", watch_interval="", border_width=5,
            name_enabled=False))
        self.assertEqual(config.border_width(cfg), 5)
        self.assertFalse(config.name_enabled(cfg))


class StartupViewTest(unittest.TestCase):
    COMMAND = '"C:\\x\\AreaMarker.exe" --startup'

    def registry(self, run=None, approved=None):
        values = {(autostart.RUN_KEY, "AreaMarker"): run,
                  (autostart.APPROVED_KEY, "AreaMarker"): approved}
        registry = Mock()
        registry.read.side_effect = lambda key, name: values.get((key, name))
        registry.write.side_effect = (
            lambda key, name, text: values.update({(key, name): text}))
        registry.delete.side_effect = lambda key, name: values.pop((key, name))
        return registry

    def test_real_state_is_shown(self):
        for run, approved, checked, note in (
            (None, None, False, ""),
            (self.COMMAND, None, True, ""),
            (self.COMMAND, b"\x03", True, "タスク マネージャー"),
            ('"D:\\old.exe"', None, False, "別の場所"),
            (self.COMMAND + ' "D:\\other"', None, True, "別のディレクトリ"),
        ):
            with self.subTest(run=run, approved=approved):
                registry = self.registry(run, approved)
                view = settings.read_startup(self.COMMAND, registry)
                self.assertEqual((view.checked, view.usable), (checked, True))
                self.assertIn(note, view.note)
                self.assertEqual(view.foreign, note == "別の場所")
                self.assertEqual(bool(view.note), bool(note))
                registry.write.assert_not_called()

    def test_change_returns_the_state_after_it(self):
        registry = self.registry(approved=b"\x03")
        view = settings.change_startup(self.COMMAND, True, registry)
        self.assertTrue(view.checked)
        self.assertIn("無効になっています", view.note)
        self.assertFalse(
            settings.change_startup(self.COMMAND, False, registry).checked)

    def test_unreadable_state_is_explained(self):
        registry = Mock()
        registry.read.side_effect = OSError("拒否されました")
        view = settings.read_startup(self.COMMAND, registry)
        self.assertFalse(view.usable)
        self.assertIn("拒否されました", view.note)


if __name__ == "__main__":
    unittest.main()
