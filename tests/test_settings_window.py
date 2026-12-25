"""Render the actual settings window and check the controls remain usable."""

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import messagebox
from unittest.mock import patch

from areamarker import autostart, config, monitors, settings, tray
from areamarker.monitors import Monitor

COMMAND = '"C:\\x\\AreaMarker.exe" --startup'
SCREENS = [
    Monitor(0, 0, 1920, 1080, id="A", device=r"\\.\DISPLAY1", primary=True),
    Monitor(1920, 0, 1280, 1024, id="B", device=r"\\.\DISPLAY2"),
]


class FakeRegistry:
    def __init__(self):
        self.values = {}

    def read(self, key, name):
        return self.values.get((key, name))

    def write(self, key, name, text):
        self.values[key, name] = text

    def delete(self, key, name):
        self.values.pop((key, name), None)


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def by_text(root, kind, text):
    return [w for w in descendants(root)
            if isinstance(w, kind) and w.cget("text") == text]


class SettingsWindowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "areamarker.json"
        self.registry = FakeRegistry()
        for patcher in (
            patch.object(monitors, "list_monitors", lambda: list(SCREENS)),
            # この PC の本物のスタートアップの登録には触れない。
            patch.object(autostart, "_registry", lambda _given: self.registry),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, inspect, **options):
        """設定画面を開き、待ち受けの代わりに inspect(root) を動かす。"""
        def loop(root):
            try:
                inspect(root)
            finally:
                root.destroy()

        with patch.object(tk.Tk, "mainloop", loop):
            try:
                settings.open_settings(self.path, **options)
            except tk.TclError as exc:
                if not tray._is_windows() and (
                    "no display" in str(exc) or "connect to display" in str(exc)
                ):
                    self.skipTest(str(exc))
                raise

    def test_save_and_close_are_reachable_in_compact_window(self):
        def inspect(root):
            root.geometry("640x480")
            root.update()
            widgets = list(descendants(root))
            buttons = {
                w.cget("text"): w for w in widgets if isinstance(w, tk.Button)
            }
            for text in ("保存する", "閉じる"):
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

        self.open(inspect, startup_command=COMMAND)

    def test_choices_in_the_window_reach_the_file_and_the_registry(self):
        def inspect(root):
            by_text(root, tk.Checkbutton, "エリアの文字を表示する")[0].invoke()
            by_text(root, tk.Checkbutton, "Windows の起動時に始める")[0].invoke()
            self.assertEqual(self.registry.values, {})
            frame, = by_text(root, tk.LabelFrame, "モニターごとの表示")
            menus = [w for w in descendants(frame) if isinstance(w, tk.OptionMenu)]
            entries = [w for w in descendants(frame) if isinstance(w, tk.Entry)]
            self.assertEqual(len(menus), len(SCREENS))
            self.assertEqual(entries[1].cget("state"), "disabled")
            menus[1]["menu"].invoke("動画")
            self.assertEqual(entries[1].cget("state"), "normal")

            save, = by_text(root, tk.Button, "保存する")
            with patch.object(messagebox, "showerror") as refused:
                save.invoke()
            self.assertIn("モニター 2", refused.call_args.args[1])
            self.assertFalse(self.path.exists())
            self.assertEqual(self.registry.values, {})

            entries[1].insert(0, "a.mp4")
            with patch.object(messagebox, "showinfo") as saved:
                save.invoke()
            saved.assert_called_once()

        self.open(inspect, on_saved=lambda: "反映しました", startup_command=COMMAND)
        cfg = config.load_config(self.path)
        self.assertFalse(cfg["text_enabled"])
        self.assertEqual(cfg["monitors"],
                         {"B": {"mode": "video", "background": "a.mp4"}})
        self.assertEqual(self.registry.values,
                         {(autostart.RUN_KEY, "AreaMarker"): COMMAND})

    def test_registration_of_another_copy_can_be_removed(self):
        key = autostart.RUN_KEY, "AreaMarker"
        self.registry.values[key] = '"D:\\old\\AreaMarker.exe" --startup'

        def inspect(root):
            root.update()
            button, = by_text(root, tk.Button, "別の場所の登録を消す")
            self.assertTrue(button.winfo_manager())
            button.invoke()
            self.assertEqual(self.registry.values, {})
            self.assertFalse(button.winfo_manager())

        self.open(inspect, startup_command=COMMAND)

    def test_failed_startup_change_is_shown_and_the_check_goes_back(self):
        def inspect(root):
            check, = by_text(root, tk.Checkbutton, "Windows の起動時に始める")
            check.invoke()
            save, = by_text(root, tk.Button, "保存する")
            with patch.object(messagebox, "showinfo"), \
                 patch.object(messagebox, "showerror") as error, \
                 patch.object(self.registry, "write", side_effect=OSError("拒否")):
                save.invoke()
            self.assertIn("拒否", error.call_args.args[1])
            self.assertEqual(int(root.getvar(str(check.cget("variable")))), 0)

        self.open(inspect, on_saved=lambda: "", startup_command=COMMAND)
        self.assertTrue(self.path.exists())
