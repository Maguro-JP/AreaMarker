import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from areamarker import settings


class WallpaperRebuildFailureTest(unittest.TestCase):
    def test_settings_saved_but_png_failed_then_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            config = folder / "settings.json"
            config.write_text('{"width": 400, "video_fps": 30}', encoding="utf-8")
            blocked_parent = folder / "blocked"
            blocked_parent.write_bytes(b"keep")
            values = settings.form_values(settings.default_settings())
            values.update(width="320", height="240", output=str(blocked_parent / "wall.png"))
            with patch("areamarker.cli._current_groups", return_value=[]), \
                 patch("areamarker.cli.screen_size", return_value=(320, 240)):
                with self.assertRaises(settings.SettingsWallpaperBuildError) as caught:
                    settings.apply_form(values, config)
                self.assertIsInstance(caught.exception.__cause__, OSError)
                saved = json.loads(config.read_text(encoding="utf-8"))
                self.assertEqual((saved["width"], saved["video_fps"]), (320, 30))
                self.assertEqual(blocked_parent.read_bytes(), b"keep")
                destination = folder / "retry.png"
                values["output"] = str(destination)
                self.assertEqual(settings.apply_form(values, config), destination)
                with Image.open(destination) as png:
                    self.assertEqual((png.format, png.size), ("PNG", (320, 240)))

    def test_save_button_does_not_show_success_when_only_settings_saved(self):
        tree = ast.parse(Path(settings.__file__).read_text(encoding="utf-8"))
        opening = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                       and n.name == "open_settings")
        callback = next(n for n in opening.body if isinstance(n, ast.FunctionDef)
                        and n.name == "on_save")
        messagebox = Mock()
        fake_root = object()
        namespace = dict(vars(settings), messagebox=messagebox, root=fake_root,
                         gather=lambda: {}, config_path=None,
                         apply_form=Mock(wraps=settings.apply_form))
        exec(compile(ast.Module(body=[callback], type_ignores=[]),
                     settings.__file__, "exec"), namespace)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            output = folder / "blocked"
            output.write_bytes(b"keep")
            values = settings.form_values(settings.default_settings())
            values.update(width="320", height="240", output=str(output / "wall.png"))
            namespace.update(gather=lambda: values, config_path=folder / "settings.json")
            with patch("areamarker.cli._current_groups", return_value=[]), \
                 patch("areamarker.cli.screen_size", return_value=(320, 240)):
                namespace["on_save"]()
        title, message = messagebox.showerror.call_args.args
        self.assertEqual(title, "AreaMarker 設定")
        self.assertTrue(message.startswith("設定は保存しましたが、壁紙画像を作り直せませんでした: "))
        self.assertEqual(messagebox.showerror.call_args.kwargs, {"parent": fake_root})
        messagebox.showinfo.assert_not_called()

