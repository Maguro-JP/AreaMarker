from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from areamarker import cli
from areamarker.apply import ApplyResult


class PhotoApplyResultTest(TestCase):
    def test_failed_first_apply_reports_error_keeps_generated_output_and_prior_success(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            source, output, previous = [root / n for n in
                                        ("photo.png", "out.png", "out-previous.png")]
            Image.new("RGB", (32, 32), "red").save(source)
            Image.new("RGB", (32, 32), "blue").save(previous)
            old = previous.read_bytes()
            cfg = {"width": 32, "height": 32, "output": str(output),
                   "photoframe": {"enabled": True, "images": [str(source)],
                                 "transition": "cut"}}
            stop = Event()

            def failed_apply(path):
                stop.set()  # bound the pre-fix loop as well
                return ApplyResult(False, "OS apply failed")

            with patch.object(cli, "_current_groups", return_value=[]), \
                 patch.object(cli, "set_wallpaper", side_effect=failed_apply) as apply, \
                 patch("builtins.print") as report:
                self.assertEqual(cli._run_photoframe(cfg, stop), 0)
            apply.assert_called_once_with(output)
            report.assert_any_call("OS apply failed")
            self.assertEqual(previous.read_bytes(), old)
            with Image.open(output) as image:
                self.assertEqual(image.getpixel((16, 16)), (255, 0, 0))

    def test_successful_apply_updates_prior_success(self):
        with TemporaryDirectory() as d:
            output = Path(d) / "out.png"
            with patch.object(cli, "set_wallpaper", return_value=ApplyResult(True, "OK")):
                self.assertTrue(cli._apply_slide(Image.new("RGB", (3, 3), "red"), (),
                                                 {"output": str(output)}).ok)
            self.assertEqual((Path(d) / "out-previous.png").read_bytes(), output.read_bytes())
