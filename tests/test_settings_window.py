"""Render the actual settings window and check the controls remain usable."""

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from areamarker import settings, tray


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class SettingsWindowTest(unittest.TestCase):
    def test_save_and_close_are_reachable_in_compact_window(self):
        def inspect(root):
            try:
                root.geometry("640x480")
                root.update()
                widgets = list(descendants(root))
                buttons = {
                    w.cget("text"): w for w in widgets if isinstance(w, tk.Button)
                }
                for text in ("保存して壁紙を作り直す", "閉じる"):
                    button = buttons[text]
                    top = button.winfo_rooty() - root.winfo_rooty()
                    self.assertTrue(button.winfo_ismapped())
                    self.assertGreaterEqual(top, 0)
                    self.assertLessEqual(top + button.winfo_height(), root.winfo_height())

                canvas = next(w for w in widgets if isinstance(w, tk.Canvas))
                self.assertGreater(canvas.bbox("all")[3], canvas.winfo_height())
                canvas.yview_moveto(1)
                root.update()
                self.assertAlmostEqual(canvas.yview()[1], 1.0)
                self.assertTrue(buttons["閉じる"].winfo_ismapped())
            finally:
                root.destroy()

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tk.Tk, "mainloop", inspect):
                try:
                    settings.open_settings(Path(directory) / "areamarker.json")
                except tk.TclError as exc:
                    if not tray._is_windows() and (
                        "no display" in str(exc) or "connect to display" in str(exc)
                    ):
                        self.skipTest(str(exc))
                    raise
