"""Check the real CLI with actual directories; mock only command dispatch."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from areamarker import cli, settings


class InstalledPathTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.initial = base / "installed"
        self.initial.mkdir()
        self.data = base / "local data"
        self.profile = self.data / "Maguro-JP" / "AreaMarker"
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.initial)
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)

    def run_tray(self, *argv):
        paths = []
        def observe(args):
            paths.append((Path.cwd().resolve(), args.config))
            return 0
        with patch.object(cli, "_cmd_tray", side_effect=observe):
            self.assertEqual(cli.main(list(argv)), 0)
        return paths

    def test_clean_shortcut(self):
        self.assertEqual(self.run_tray("--installed"), [(self.profile.resolve(), None)])
        self.assertTrue(self.profile.is_dir())
        saved = settings.load_settings()
        saved["width"] = 640
        self.assertEqual(settings.save_settings(saved).resolve(), (self.profile / "areamarker.json").resolve())
        self.assertEqual(settings.load_settings()["width"], 640)
        self.assertFalse((self.initial / "areamarker.json").exists())

    def test_portable_and_explicit_config(self):
        self.assertEqual(self.run_tray(), [(self.initial.resolve(), None)])
        self.assertEqual(self.run_tray("--installed", "--config", "other.json"),
                         [(self.initial.resolve(), "other.json")])
        self.assertFalse(self.profile.exists())

    def test_upgrade_loads_then_saves_in_profile_without_touching_legacy(self):
        legacy = self.initial / "areamarker.json"
        original = b'{"width":800,"background":"assets/back.png","output":"result.png","photoframe":{"source_folder":"photos","images":["photos/a.png"],"per_image":{"photos/a.png":{"enabled":false}}}}'
        legacy.write_bytes(original)
        self.assertEqual(self.run_tray("--installed"), [(self.profile.resolve(), None)])
        saved = settings.load_settings()
        self.assertEqual(saved["width"], 800)
        self.assertEqual(saved["background"], str(self.initial / "assets/back.png"))
        photo_path = str(self.initial / "photos/a.png")
        self.assertEqual(saved["photoframe"]["source_folder"], str(self.initial / "photos"))
        self.assertEqual(saved["photoframe"]["images"], [photo_path])
        self.assertFalse(saved["photoframe"]["per_image"][photo_path]["enabled"])
        self.assertEqual(json.loads((self.profile / "areamarker.json").read_text())["output"], "result.png")
        saved["width"] = 640
        settings.save_settings(saved)
        os.chdir(self.initial)
        self.assertEqual(self.run_tray("--installed"), [(self.profile.resolve(), None)])
        self.assertEqual(settings.load_settings()["width"], 640)
        self.assertEqual(legacy.read_bytes(), original)

    def test_malformed_legacy_is_not_replaced(self):
        legacy = self.initial / "areamarker.json"
        legacy.write_bytes(b"[")
        # A non-object JSON is kept untouched; launch continues with defaults.
        with patch.object(cli, "_cmd_tray", return_value=0) as tray, \
                patch.object(cli, "_show_message") as message:
            self.assertEqual(cli.main(["--installed"]), 0)
            tray.assert_called_once()
            message.assert_called_once()
        self.assertEqual(legacy.read_bytes(), b"[")
        self.assertFalse((self.profile / "areamarker.json").exists())

    def test_upgrade_does_not_copy_or_execute_legacy_widget(self):
        from areamarker.widgets import default_plugin_dir, load_widget_instances

        legacy_config = self.initial / "areamarker.json"
        original = b'{"widgets":[{"id":"legacy","type":"plugin:legacy"}]}'
        legacy_config.write_bytes(original)
        old_widgets = self.initial / "widgets"
        old_widgets.mkdir()
        old_file = old_widgets / "legacy.py"
        # Valid module; an unexpected import is detected by the loader spy.
        old_file.write_bytes(b"def draw(ctx): pass\n")
        self.assertEqual(self.run_tray("--installed"), [(self.profile.resolve(), None)])
        self.assertEqual(default_plugin_dir(), self.profile / "widgets")
        self.assertFalse((self.profile / "widgets").exists())
        with patch("areamarker.widgets._load_plugin_module") as importer:
            load_widget_instances(cli.load_config()["widgets"])
            importer.assert_not_called()
        self.assertEqual(old_file.read_bytes(), b"def draw(ctx): pass\n")
        self.assertEqual(legacy_config.read_bytes(), original)
        self.assertEqual(default_plugin_dir(legacy_config), old_widgets)

        # Confirm the documented copy restores the original configured widget.
        restored = default_plugin_dir()
        restored.mkdir()
        (restored / old_file.name).write_bytes(old_file.read_bytes())
        [widget] = load_widget_instances(cli.load_config()["widgets"])
        self.assertIsNone(widget.error)
        self.assertTrue(callable(widget.draw))

    def test_invalid_or_blocked_directory_does_not_launch_tray(self):
        self.data.write_bytes(b"not a directory")
        for value in ("", "relative/path", str(self.data)):
            with self.subTest(value=value), patch.dict(os.environ, {"LOCALAPPDATA": value}), \
                    patch.object(cli, "_cmd_tray") as tray, \
                    patch.object(cli, "_show_installed_path_error") as error:
                self.assertEqual(cli.main(["--installed"]), 1)
                tray.assert_not_called()
                error.assert_called_once()
                self.assertEqual(Path.cwd().resolve(), self.initial.resolve())

    def test_broken_legacy_config_still_opens_tray_and_settings(self):
        legacy = self.initial / "areamarker.json"
        legacy.write_bytes(b"{")
        for argv, name in ((["--installed"], "_cmd_tray"),
                           (["--installed"], "_cmd_tray"),
                           (["--installed", "settings"], "_cmd_settings")):
            os.chdir(self.initial)
            with self.subTest(argv=argv), patch.object(cli, name, return_value=0) as cmd, \
                    patch.object(cli, "_show_message") as message:
                self.assertEqual(cli.main(argv), 0)
                cmd.assert_called_once()
                message.assert_called_once()
                self.assertIn("既定の設定", message.call_args.args[0])
                self.assertEqual(Path.cwd().resolve(), self.profile.resolve())
        self.assertEqual(legacy.read_bytes(), b"{")
        self.assertFalse((self.profile / "areamarker.json").exists())
        self.assertEqual([p.name for p in self.profile.iterdir()], [])

    def test_help_does_not_create_profile(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            cli.main(["--installed", "--help"])
        self.assertEqual(stopped.exception.code, 0)
        self.assertFalse(self.profile.exists())

    def test_shortcut_and_postinstall_parameters(self):
        script = (Path(__file__).resolve().parents[1] / "installer" / "areamarker.iss").read_text(
            encoding="utf-8"
        )
        entries = [line for line in script.splitlines() if 'Filename: "{app}' in line]
        self.assertEqual(len(entries), 3)
        self.assertTrue(all('Parameters: "--installed"' in entry for entry in entries))
        self.assertTrue(all('WorkingDir: "{app}"' in entry for entry in entries))
        self.assertTrue(all("{localappdata}" not in entry.lower() for entry in entries))
