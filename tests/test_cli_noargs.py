"""引数なし起動の既定動作の試験。

引数なしで main() を呼んだら tray サブコマンド相当 (トレイ常駐) の
経路に入ることを、tray の実起動をモックして確かめる。
実 GUI / 実トレイは起動しない (Linux 環境では表示も確認できないため)。
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(__file__), os.pardir)
)

from areamarker import cli


class NoArgsDefaultTest(unittest.TestCase):
    """引数なし起動が tray 経路に入ること。"""

    def _run_capturing_tray(self, argv_marker):
        """_cmd_tray をモックして main を呼び、呼ばれた args を返す。"""
        captured = {}

        def fake_cmd_tray(args):
            captured["args"] = args
            return 0

        with mock.patch.object(cli, "_cmd_tray", fake_cmd_tray):
            if argv_marker == "empty_list":
                code = cli.main([])
            elif argv_marker == "none":
                # python -m areamarker (引数なし) は main() を引数なしで呼ぶ
                with mock.patch.object(sys, "argv", ["areamarker"]):
                    code = cli.main()
            elif argv_marker == "config_only":
                code = cli.main(["--config", "my.json"])
            else:  # pragma: no cover
                raise AssertionError(argv_marker)
        return code, captured

    def test_no_args_empty_list_enters_tray(self):
        code, captured = self._run_capturing_tray("empty_list")
        self.assertEqual(code, 0)
        self.assertIn("args", captured)
        self.assertEqual(captured["args"].command, "tray")

    def test_no_args_main_without_argv_enters_tray(self):
        code, captured = self._run_capturing_tray("none")
        self.assertEqual(code, 0)
        self.assertIn("args", captured)
        self.assertEqual(captured["args"].command, "tray")

    def test_config_only_enters_tray_with_config(self):
        code, captured = self._run_capturing_tray("config_only")
        self.assertEqual(code, 0)
        self.assertIn("args", captured)
        self.assertEqual(captured["args"].command, "tray")
        self.assertEqual(captured["args"].config, "my.json")

    def test_help_does_not_enter_tray(self):
        with mock.patch.object(cli, "_cmd_tray") as tray_mock:
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        tray_mock.assert_not_called()

    def test_explicit_tray_still_enters_tray(self):
        captured = {}

        def fake_cmd_tray(args):
            captured["args"] = args
            return 0

        with mock.patch.object(cli, "_cmd_tray", fake_cmd_tray):
            code = cli.main(["tray"])
        self.assertEqual(code, 0)
        self.assertEqual(captured["args"].command, "tray")


if __name__ == "__main__":
    unittest.main()
