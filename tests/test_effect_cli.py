import contextlib
import io
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from areamarker import cli, config


class EffectCliTest(unittest.TestCase):
    def invoke(self, args, cfg, ok=True):
        with (
            patch.object(cli, "load_config", return_value=cfg) as load,
            patch.object(cli, "_current_groups", return_value=[]) as groups,
            patch.object(cli, "_desktop_observer", return_value=dict),
            patch.object(cli, "_follow_desktop"),
            patch("areamarker.livewall.LiveWallpaper") as player,
            contextlib.redirect_stdout(io.StringIO()) as message,
        ):
            player.return_value.run.return_value = SimpleNamespace(ok=ok, message="session result")
            status = cli.main(["--config", "sample.json", "effect", *args])
            return status, load.call_args, groups.call_args, player, message.getvalue()

    def test_off_does_not_start_live_session(self):
        status, _, groups, player, message = self.invoke([], {})
        self.assertEqual(status, 1)
        self.assertIsNone(groups)
        player.assert_not_called()
        self.assertIn("--style bubble", message)

    def test_saved_effect_is_used_and_override_does_not_mutate_config(self):
        cfg = {"animated_effect": "jelly", "background": "a.mp4",
               "monitors": {"x": {"mode": "off"}}}
        for args, expected in [([], "jelly"), (["--style", "bubble"], "bubble")]:
            status, _, _, player, _ = self.invoke(args, cfg)
            self.assertEqual(status, 0)
            self.assertEqual(player.call_args.args[1]["animated_effect"], expected)
            player.return_value.run.assert_called_once_with()
            # 動画やモニターごとの設定があっても、演出が動く。
            self.assertEqual(config.active_mode(player.call_args.args[1]), "effect")
            self.assertEqual(player.call_args.args[1]["monitors"], {})
        self.assertEqual(cfg["background"], "a.mp4")
        self.assertEqual(cfg["animated_effect"], "jelly")

    def test_runtime_failure_is_not_success(self):
        status, _, _, _, message = self.invoke(["--style", "bubble"], {}, ok=False)
        self.assertEqual(status, 1)
        self.assertIn("session result", message)
