"""設定画面のウィンドウを本当に開き、見本・保存・閉じ方を確かめる。"""

import gc
import json
import tempfile
import threading
import time
import tkinter as tk
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from areamarker import (
    autostart, config, settings, settings_pages, settings_window, tray, ui_kit,
)
from areamarker.monitors import Monitor
from areamarker.preview import SAMPLE_GROUPS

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


class WindowTestCase(unittest.TestCase):
    screens = SCREENS
    scale = 1.0

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.path = self.dir / "areamarker.json"
        self.registry = FakeRegistry()
        self.made = []
        original = settings_window.SettingsWindow

        def remember(*args):
            self.made.append(original(*args))
            return self.made[-1]

        for patcher in (
            patch.object(settings_window, "list_monitors",
                         lambda: list(self.screens)),
            # この PC の本物のスタートアップの登録には触れない。
            patch.object(autostart, "_registry", lambda _given: self.registry),
            patch.object(settings_window, "SettingsWindow", remember),
            patch.object(ui_kit, "detect_scale", lambda _root: self.scale),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, inspect, **options):
        """設定画面を開き、待ち受けの代わりに inspect(window) を動かす。"""
        def loop(root):
            root.update()
            try:
                inspect(self.made.pop())
            finally:
                try:
                    root.destroy()
                except tk.TclError:
                    pass            # inspect の中で閉じた

        with patch.object(tk.Tk, "mainloop", loop):
            try:
                settings.open_settings(self.path, **options)
            except tk.TclError as exc:
                if not tray._is_windows() and (
                    "no display" in str(exc) or "connect to display" in str(exc)
                ):
                    self.skipTest(str(exc))
                raise

    def saved(self):
        return config.load_config(self.path)

    def pump(self, window, until, seconds=20.0):
        end = time.monotonic() + seconds
        while not until():
            self.assertLess(time.monotonic(), end, "時間内に変わりません")
            window.root.update()
            time.sleep(0.005)

    def closed(self, window):
        try:
            return not window.root.winfo_exists()
        except tk.TclError:
            return True

    def find(self, window, ui_id):
        return ui_kit.find(window.root, ui_id)


class SaveTest(WindowTestCase):
    def test_save_and_close_are_reachable_in_compact_window(self):
        def inspect(window):
            root = window.root
            root.minsize(1, 1)
            root.geometry("760x420")
            root.update()
            for button in (window.save_button, window.close_button):
                top = button.winfo_rooty() - root.winfo_rooty()
                left = button.winfo_rootx() - root.winfo_rootx()
                self.assertTrue(button.winfo_ismapped())
                self.assertGreaterEqual(top, 0)
                self.assertLessEqual(top + button.winfo_height(),
                                     root.winfo_height())
                self.assertLessEqual(left + button.winfo_width(),
                                     root.winfo_width())
            for key, page in window.pages.items():
                window.show_page(key)
                root.update()
                canvas = page.frame.canvas
                canvas.yview_moveto(1)
                self.assertAlmostEqual(canvas.yview()[1], 1.0, places=2)
                self.assertTrue(window.save_button.winfo_ismapped())

        self.open(inspect, startup_command=COMMAND)

    def test_choices_in_the_window_reach_the_file_and_the_registry(self):
        def inspect(window):
            self.find(window, "name_enabled").invoke()
            window.show_page("other")
            self.find(window, "startup").invoke()
            self.assertEqual(self.registry.values, {})
            window.show_page("monitor")
            self.find(window, "monitors").choose(1)
            self.find(window, "monitor.1.mode").choose("video")
            window.show_page("look")

            self.assertFalse(window.save())
            self.assertFalse(self.path.exists())
            self.assertEqual(self.registry.values, {})
            self.assertEqual(window.page.get(), "monitor")
            field = window.pages["monitor"].panels[1].path.field
            self.assertIn("動画が選ばれていません", field.error)
            self.assertEqual(window.status.kind, "error")
            self.assertTrue(window.pages["monitor"].panels[1].winfo_manager())

            field.choose("a.mp4")
            window.root.update()
            self.assertEqual(field.error, "")
            self.assertTrue(window.save())
            self.assertEqual(window.status.message, "反映しました")
            self.assertFalse(window.dirty)

        self.open(inspect, on_saved=lambda: "反映しました", startup_command=COMMAND)
        cfg = self.saved()
        self.assertFalse(config.name_enabled(cfg))
        self.assertTrue(config.items_enabled(cfg))
        self.assertEqual(cfg["monitors"],
                         {"B": {"mode": "video", "background": "a.mp4"}})
        self.assertEqual(self.registry.values,
                         {(autostart.RUN_KEY, "AreaMarker"): COMMAND})

    def test_registration_of_another_copy_can_be_removed(self):
        key = autostart.RUN_KEY, "AreaMarker"
        self.registry.values[key] = '"D:\\old\\AreaMarker.exe" --startup'

        def inspect(window):
            window.show_page("other")
            button = self.find(window, "startup.remove")
            self.assertTrue(button.winfo_manager())
            button.invoke()
            self.assertEqual(self.registry.values, {})
            self.assertFalse(button.winfo_manager())

        self.open(inspect, startup_command=COMMAND)

    def test_failed_startup_change_is_shown_and_the_switch_goes_back(self):
        def inspect(window):
            window.show_page("other")
            switch = self.find(window, "startup")
            switch.invoke()
            with patch.object(self.registry, "write", side_effect=OSError("拒否")):
                self.assertTrue(window.save())
            self.assertIn("拒否", window.notice.message)
            self.assertFalse(switch.value)

        self.open(inspect, on_saved=lambda: "", startup_command=COMMAND)
        self.assertTrue(self.path.exists())

    def test_every_page_marks_its_own_mistakes_and_keeps_the_input(self):
        def inspect(window):
            window.v["watch_interval"].set("はやく")
            window.pages["photo"].v["interval"].set("-1")
            self.assertFalse(window.save())
            self.assertEqual(window.page.get(), "photo")
            self.assertTrue(self.find(window, "photo.interval").error)
            field = self.find(window, "watch_interval")
            self.assertTrue(field.error)
            self.assertEqual(field.value, "はやく")
            window.v["watch_interval"].set("3")
            window.pages["photo"].v["interval"].set("20")
            window.root.update()
            self.assertFalse(window._refused)
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertEqual(self.saved()["watch_interval"], 3)

    def test_window_keeps_answering_while_the_desktop_is_changed(self):
        release, threads, seen = threading.Event(), [], []

        def on_saved():
            threads.append(threading.current_thread())
            release.wait(5)
            return "始めました"

        def inspect(window):
            def meanwhile():
                seen.append((window.status.message, window.save()))
                release.set()

            window.root.after(30, meanwhile)
            self.assertTrue(window.save())
            self.assertEqual(window.status.message, "始めました")

        self.open(inspect, on_saved=on_saved)
        self.assertIn("反映しています", seen[0][0])
        self.assertFalse(seen[0][1])
        self.assertIsNot(threads[0], threading.main_thread())

    def test_failed_change_of_the_desktop_can_be_tried_again(self):
        answers = [RuntimeError("前の表示を停止中です。"), "始めました"]

        def on_saved():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        def inspect(window):
            self.assertTrue(window.save())
            self.assertIn("停止中", window.notice.message)
            self.assertEqual(window.status.kind, "error")
            window.status.button.invoke()
            self.assertEqual(window.status.message, "始めました")
            self.assertEqual(window.notice.message, "")

        self.open(inspect, on_saved=on_saved)

    def test_field_that_cannot_be_used_does_not_refuse_saving(self):
        def inspect(window):
            window.show_page("other")
            field = self.find(window, "animation_frames")
            before = field.value
            field.choose("")
            window.root.update()
            self.assertTrue(field.error)
            self.assertEqual(field.value, "")
            self.find(window, "animation_enabled").invoke()
            window.root.update()
            self.assertFalse(field.enabled)
            self.assertEqual((field.value, field.error), (before, ""))
            self.assertTrue(window.save(), window.status.message)

        self.open(inspect)

    def test_untouched_frame_limit_stays_as_written(self):
        self.path.write_text('{"video_fps": 24}', encoding="utf-8")

        def inspect(window):
            self.assertEqual(window.v["video_fps"].get(), "24")
            self.assertTrue(window.save())
            self.assertEqual(self.saved()["video_fps"], 24)
            window.v["video_fps"].set("")
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertIsNone(config.video_fps(self.saved()))


class SampleTest(WindowTestCase):
    def shown(self, window):
        """今の設定で描いた見本。予約してある描き直しが済むまで待つ。"""
        waiting = window._ticking
        self.pump(window, lambda: not window.preview.loading
                  and window._shown is not None and window._refreshing is None
                  and (waiting is None or window._ticking != waiting))
        window.root.update()
        return window._shown

    def test_sample_follows_every_choice_before_saving(self):
        picture = self.dir / "back.png"
        Image.new("RGB", (64, 36), "#ff0000").save(picture)

        def inspect(window):
            window.toggle_motion()
            before = self.shown(window).tobytes()
            for change in (
                lambda: self.find(window, "name_enabled").invoke(),
                lambda: self.find(window, "theme").choose("深海"),
                lambda: window.colors["アプリ"].set("#ff00ff"),
                lambda: window.area_on["文書"].set(False),
                lambda: window.area_on["圧縮"].set(False),
                lambda: window.v["area_opacity"].set(90),
                lambda: window.v["fill_enabled"].set(False),
                lambda: window.v["border_width"].set(9),
                lambda: window.v["border_enabled"].set(False),
                lambda: window.v["background"].set(str(picture)),
                lambda: self.find(window, "items_enabled").invoke(),
                lambda: self.find(window, "animated_effect").choose("jelly"),
            ):
                change()
                window.root.update()
                window.wake()
                after = self.shown(window).tobytes()
                self.assertNotEqual(after, before)
                before = after
            self.assertFalse(self.path.exists())

        self.open(inspect)

    def test_sample_follows_the_chosen_monitor(self):
        def inspect(window):
            window.show_page("monitor")
            self.find(window, "monitors").choose(1)
            self.find(window, "monitor.1.mode").choose("bubble")
            window.root.update()
            self.assertEqual(window._sample_content()[1].look, "bubble")
            self.assertEqual(window.where.cget("text"), "モニター 2")
            self.find(window, "monitors").choose(0)
            window.root.update()
            self.assertEqual(window._sample_content()[1].look, "still")

        self.open(inspect)

    def test_bubble_shape_is_offered_only_where_bubbles_are_used(self):
        def inspect(window):
            page = window.pages["look"]
            self.assertFalse(page.bubbles.winfo_manager())
            self.find(window, "animated_effect").choose("bubble")
            window.root.update()
            self.assertTrue(page.bubbles.winfo_manager())
            notes = [page.bubble_note.message]
            for shape in ("each", "round"):
                self.find(window, "bubble_shape").choose(shape)
                window.root.update()
                notes.append(page.bubble_note.message)
                self.assertEqual(window.sample_cfg["bubble_shape"], shape)
            self.assertEqual(len(set(notes)), 2)
            self.find(window, "bubble_shape").choose("each")
            self.find(window, "animated_effect").choose("jelly")
            window.root.update()
            self.assertFalse(page.bubbles.winfo_manager())
            window.show_page("monitor")
            self.find(window, "monitors").choose(1)
            self.find(window, "monitor.1.mode").choose("bubble")
            window.show_page("look")
            window.root.update()
            self.assertTrue(page.bubbles.winfo_manager())
            # 「モニター」のページの絵も、選んだ形になる。
            self.assertEqual(window.pages["monitor"].look_of(1),
                             ("bubble", "each"))
            cards = window.pages["monitor"].panels[1].cards
            bubble = next(c for c in cards.choices if c.value == "bubble")
            self.assertEqual(
                bubble.image(144, 81).tobytes(),
                settings_pages._look_picture(
                    "bubble", 144, 81, 1.0, "each").tobytes())
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertEqual(self.saved()["bubble_shape"], "each")

    def test_corner_is_offered_only_where_still_areas_are_used(self):
        def inspect(window):
            page = window.pages["look"]
            self.assertTrue(page.corners.winfo_manager())
            self.find(window, "corner_shape").choose("round")
            window.root.update()
            self.assertEqual(window.sample_cfg["corner_shape"], "round")
            self.find(window, "animated_effect").choose("jelly")
            window.root.update()
            self.assertFalse(page.corners.winfo_manager())
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertEqual(self.saved()["corner_shape"], "round")

    def test_firmness_and_touch_are_offered_only_for_what_they_change(self):
        def inspect(window):
            page = window.pages["look"]
            for look, firmness, touch in (("off", False, False),
                                          ("bubble", False, True),
                                          ("jelly", True, True)):
                self.find(window, "animated_effect").choose(look)
                window.root.update()
                with self.subTest(look=look):
                    self.assertEqual(bool(page.jelly.winfo_manager()), firmness)
                    self.assertEqual(bool(page.touch.winfo_manager()), touch)
            window.v["jelly_firmness"].set(90)
            window.v["click_effect"].set(False)
            window.root.update()
            self.assertEqual(window.sample_cfg["jelly_firmness"], 90)
            self.assertFalse(window.sample_cfg["click_effect"])
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertEqual(self.saved()["jelly_firmness"], 90)
        self.assertIs(self.saved()["click_effect"], False)

    def test_right_click_on_the_sample_pops_the_bubble(self):
        def inspect(window):
            self.find(window, "animated_effect").choose("bubble")
            window.root.update()
            sim = window.preview._scene.sims["bubble"]
            for _ in range(30):
                sim.step(0.05)
            bubble = sim.bodies[0].shape.shapes[0]
            wide, high = window.preview._desk.view
            size, edge = window.preview.size, window.picture._margin
            window.picture.event_generate(
                "<Button-3>", x=round(bubble.x * size[0] / wide) + edge,
                y=round(bubble.y * size[1] / high) + edge)
            window.root.update()
            self.assertLess(bubble.size_at(sim.time)[2], bubble.radius)

        self.open(inspect)

    def test_sample_rests_when_nothing_moves_and_when_hidden(self):
        def inspect(window):
            self.pump(window, lambda: not window.drawing)
            window.v["animated_effect"].set("bubble")
            self.pump(window, lambda: window.drawing)
            window.root.withdraw()
            self.pump(window, lambda: not window.drawing)
            window.root.deiconify()
            self.pump(window, lambda: window.drawing)
            window.toggle_motion()
            self.pump(window, lambda: not window.drawing)

        self.open(inspect)

    def test_sample_is_drawn_less_often_behind_other_windows(self):
        def inspect(window):
            window.v["animated_effect"].set("jelly")
            self.shown(window)
            drawn, counts = [], {}
            draw = window._draw
            window._draw = lambda: (drawn.append(1), draw())
            for focused in (False, True):
                drawn.clear()
                with patch.object(type(window), "focused", focused):
                    end = time.monotonic() + 0.8
                    while time.monotonic() < end:
                        window.root.update()
                        time.sleep(0.002)
                counts[focused] = len(drawn)
            # 遅い PC では枚数が減るので、下限は決めずに 2 つを比べる。
            self.assertTrue(1 <= counts[False] <= 8, counts)
            self.assertGreater(counts[True], counts[False])

        self.open(inspect)

    def test_one_sample_serves_every_size_of_the_window(self):
        def inspect(window):
            before = window.preview
            sizes = {window.sample_size}
            # Windows は画面より大きくさせない。幅 1024 の画面でも 3 通りになる。
            for size in ("1700x950", "940x600", "1000x700"):
                window.root.geometry(size)
                window.root.update()
                window._layout()
                sizes.add(window.sample_size)
                self.assertIs(window.preview, before)
                self.assertEqual(window.preview.size, window.sample_size)
                self.assertEqual(self.shown(window).size, window.sample_size)
            self.assertGreater(len(sizes), 2)

        self.open(inspect)

    def test_layout_waits_until_the_edge_stops_moving(self):
        def drag(window):
            for width in range(940, 1020, 10):
                window.root.geometry(f"{width}x600")
                window.root.update()

        def inspect(window):
            with patch.object(window, "_layout", wraps=window._layout) as layout:
                # 遅い PC でも結果が変わらないよう、待つ時間を十分に長くする。
                with patch.object(settings_window, "_SETTLED", 600_000):
                    drag(window)
                    layout.assert_not_called()
                    self.assertIsNotNone(window._sizing)
                with patch.object(settings_window, "_SETTLED", 1):
                    window.root.geometry("940x600")
                    end = time.monotonic() + 10
                    while not layout.called and time.monotonic() < end:
                        window.root.update()
                layout.assert_called()

        self.open(inspect)

    def test_readout_agrees_with_an_empty_sample(self):
        def inspect(window):
            window.show_page("monitor")
            self.find(window, "monitor.0.mode").choose("off")
            window.root.update()
            values = [value.cget("text") for _name, value in
                      window.readout.cells]
            self.assertEqual(values,
                             ["何も出さない", "今の壁紙", "出ません", "出ません"])

        self.open(inspect)

    def test_everything_is_released_on_the_thread_that_made_it(self):
        kept = []

        def inspect(window):
            kept.extend((weakref.ref(window), window.preview))
            for key in window.pages:
                window.show_page(key)
            with patch.object(window.preview, "close",
                              wraps=window.preview.close) as close:
                window.close()
            close.assert_called_once()

        gc.disable()
        try:
            self.open(inspect)
            self.assertIsNone(kept[0]())
        finally:
            gc.enable()


class CloseTest(WindowTestCase):
    def answer(self, name, on_saved=None):
        state = {}

        def inspect(window):
            self.find(window, "name_enabled").invoke()
            window.close()
            window.close()              # 続けて押しても、尋ねるのは 1 度
            names = [button.text for button in window.asking.buttons]
            self.assertEqual(names, ["保存して閉じる", "保存せずに閉じる", "戻る"])
            window.asking.buttons[names.index(name)].invoke()
            state["closed"] = self.closed(window)
            if not state["closed"]:
                state["name"] = window.v["name_enabled"].get()

        self.open(inspect, on_saved=on_saved)
        return state

    def test_unsaved_changes_are_asked_about_once(self):
        self.assertEqual(self.answer("戻る"), {"closed": False, "name": False})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.answer("保存せずに閉じる"), {"closed": True})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.answer("保存して閉じる"), {"closed": True})
        self.assertFalse(config.name_enabled(self.saved()))

    def test_window_stays_open_when_the_desktop_could_not_follow(self):
        def on_saved():
            raise RuntimeError("始められません")

        self.assertFalse(self.answer("保存して閉じる", on_saved)["closed"])

    def test_nothing_is_asked_without_changes(self):
        def inspect(window):
            for key in window.pages:
                window.show_page(key)
            window.close()
            self.assertTrue(self.closed(window))

        self.open(inspect, startup_command=COMMAND)
        # 1 度も保存していない所には、控えも作らない。
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_closing_during_the_change_waits_for_it(self):
        closing = threading.Event()

        def on_saved():
            closing.wait(20)
            return "始めました"

        def inspect(window):
            window.root.after(30, lambda: (window.close(), closing.set()))
            self.assertTrue(window.save())
            self.assertTrue(self.closed(window))

        self.open(inspect, on_saved=on_saved)

    def test_change_made_during_the_reflection_is_asked_about(self):
        closing = threading.Event()

        def on_saved():
            closing.wait(20)
            return "始めました"

        def inspect(window):
            self.find(window, "name_enabled").invoke()
            window.root.after(
                40, lambda: self.find(window, "items_enabled").invoke())
            window.root.after(120, lambda: (window.close(), closing.set()))
            self.assertTrue(window.save())
            self.assertFalse(self.closed(window))
            self.assertTrue(window.asking)
            window.asking.buttons[0].invoke()
            self.assertTrue(self.closed(window))

        self.open(inspect, on_saved=on_saved)
        self.assertFalse(config.name_enabled(self.saved()))
        self.assertFalse(config.items_enabled(self.saved()))

    def test_going_back_returns_to_the_same_field(self):
        def inspect(window):
            window.root.focus_force()
            entry = self.find(window, "background").entry
            entry.focus_set()
            window.v["name_enabled"].set(False)
            window.root.update()
            window.close()
            window.root.update()
            window.asking.buttons[-1].invoke()
            window.root.update()
            self.assertIs(window.root.focus_get(), entry)

        self.open(inspect)

    def test_size_before_maximising_is_kept(self):
        self.path.write_text("{}", encoding="utf-8")

        def inspect(window):
            root = window.root
            root.geometry("1000x520")
            root.update()
            window._layout()
            with patch.object(root, "state", lambda *_: "zoomed"):
                root.geometry("1200x600")
                root.update()
                window._layout()
                window.close()

        self.open(inspect)
        state = json.loads((self.dir / settings_window.STATE_FILENAME)
                           .read_text("utf-8"))
        self.assertEqual((state["size"], state["zoomed"]), ([1000, 520], True))

    def test_size_and_page_are_kept_next_to_the_settings(self):
        self.path.write_text("{}", encoding="utf-8")

        def first(window):
            window.root.geometry("1000x520")
            window.show_page("area")
            window.root.update()
            window._layout()
            window.close()

        def second(window):
            self.assertEqual(window.page.get(), "area")
            self.assertEqual((window.root.winfo_width(),
                              window.root.winfo_height()), (1000, 520))

        self.open(first)
        state = self.dir / settings_window.STATE_FILENAME
        self.assertEqual(json.loads(state.read_text("utf-8"))["page"], "area")
        self.open(second)
        for broken in ("{", "[]", '{"size": ["a", 1], "page": 3}',
                       '{"page": []}', '{"page": {"a": 1}}'):
            state.write_text(broken, encoding="utf-8")
            self.open(lambda window: self.assertEqual(window.page.get(), "look"))


class PagesTest(WindowTestCase):
    def test_every_setting_has_a_control(self):
        ids = {
            "look": ("animated_effect", "name_enabled", "items_enabled",
                     "theme", "background", "background.clear"),
            "monitor": ("monitors", "monitor.0.mode", "monitor.1.path"),
            "area": (*(f"color.{a.name}" for a in settings.DEFAULT_AREAS),
                     *(f"area.{a.name}" for a in settings.DEFAULT_AREAS),
                     "fill_enabled", "area_opacity", "border_enabled",
                     "border_color", "border_width", "border_opacity"),
            "group": ("group.unit", "group.horizontal", "group.vertical",
                      "group.diagonal", "group.gap", "groups", "group.add",
                      "group.remove", "group.together", "group.name",
                      "group.color", "group.enabled", "group.members",
                      "group.take", "group.others", "group.put",
                      "group.reload", "group.singles", "group.shape",
                      "group.padding"),
            "photo": ("photo.enabled", "photo.folder", "photo.folder.clear",
                      "photo.images", "photo.add", "photo.remove",
                      "photo.order", "photo.interval", "photo.transition",
                      "photo.seconds", "photo.fit", "photo.omakase",
                      "photo.bulk", "one.enabled", "one.interval",
                      "one.transition", "one.seconds", "one.fit", "one.reset"),
            "widget": ("widgets", "widget.toggle", "widget.remove",
                       "widget.kind", "widget.add", "widget.plugin",
                       "widget.json", "widget.apply"),
            "other": ("startup", "startup.remove", "animation_enabled",
                      "animation_frames", "video_fps", "watch_interval",
                      "width", "height", "output"),
        }

        def inspect(window):
            self.assertEqual(list(ids), list(window.pages))
            for key, names in ids.items():
                window.show_page(key)
                for name in names:
                    with self.subTest(name):
                        control = self.find(window, name)
                        self.assertTrue(str(control).startswith(
                            str(window.pages[key].frame)))

        self.open(inspect, startup_command=COMMAND)

    def test_name_switch_is_in_sight_on_the_first_page(self):
        for self.scale in (1.0, 1.5):
            with self.subTest(self.scale):
                self.open(self.name_switch_in_sight)

    def name_switch_in_sight(self, window):
        self.assertEqual(window.page.get(), "look")
        switch = self.find(window, "name_enabled")
        canvas = window.pages["look"].frame.canvas
        self.assertLessEqual(
            switch.winfo_rooty() + switch.winfo_height(),
            canvas.winfo_rooty() + canvas.winfo_height())
        self.assertLessEqual(window.root.winfo_width(),
                             window.root.winfo_screenwidth())

    def test_switches_of_the_areas_stay_whole_in_the_smallest_window(self):
        def inspect(window):
            window.root.geometry("%dx%d" % window.root.minsize())
            window.show_page("area")
            window.root.update()
            window._layout()
            window.root.update()
            for area in settings.DEFAULT_AREAS:
                switch = self.find(window, f"area.{area.name}")
                self.assertGreaterEqual(switch.winfo_width(),
                                        window.theme.px(108))
            # Tab では、見た目と同じ順に、色から切り替えへ移る。
            swatch = self.find(window, f"color.{area.name}")
            self.assertIs(swatch.tk_focusNext(), switch)

        self.open(inspect)

    def test_cards_stay_in_one_row_when_the_window_shrinks(self):
        def inspect(window):
            least = "%dx%d" % window.root.minsize()
            for size in ("1700x900", least):
                window.root.geometry(size)
                window.root.update()
                window._layout()
                window.root.update()
                cards = self.find(window, "animated_effect")
                self.assertEqual(cards._shown_columns, 3, size)

        self.open(inspect)

    def test_width_and_height_share_the_row_at_every_width(self):
        def inspect(window):
            window.show_page("other")
            window.root.update()
            fields = [self.find(window, name) for name in ("width", "height")]
            for width in range(940, 1500, 37):
                window.root.geometry(f"{width}x600")
                window.root.update()
                wide, other = (field.winfo_width() for field in fields)
                self.assertAlmostEqual(wide, other, delta=1)

        self.open(inspect)

    def test_undo_goes_away_when_something_else_changes(self):
        paths = [str(self.dir / name) for name in ("a.png", "b.png")]
        self.path.write_text(json.dumps({"photoframe": {"images": paths}}),
                             encoding="utf-8")

        def inspect(window):
            window.show_page("photo")
            page = window.pages["photo"]
            page.list.choose(0)
            self.find(window, "photo.remove").invoke()
            window.root.update()
            self.assertIsNotNone(window.status.button)
            self.find(window, "photo.interval").choose("77")
            window.root.update()
            self.assertIsNone(window.status.button)
            self.assertEqual((page.images, page.v["interval"].get()),
                             (paths[1:], "77"))
            self.assertIn("まだ保存していない", window.status.message)

        self.open(inspect)

    def test_theme_can_be_taken_back(self):
        def inspect(window):
            before = window.gather()
            self.find(window, "theme").choose("夜明け")
            window.root.update()
            self.assertEqual(settings.matching_theme(window.gather()), "夜明け")
            window.status.button.invoke()
            window.root.update()
            self.assertEqual(window.gather(), before)
            self.assertEqual(window.pages["look"].theme.get(), "標準")

        self.open(inspect)

    def test_photos_and_their_own_settings(self):
        paths = [str(self.dir / name) for name in ("a.png", "b.png")]

        def inspect(window):
            window.show_page("photo")
            page = window.pages["photo"]
            with patch.object(settings_pages.filedialog, "askopenfilenames",
                              return_value=paths):
                self.find(window, "photo.add").invoke()
            page.list.choose(1)
            page.one["interval"].set("9")
            page.list.choose(0)
            self.assertEqual(page.one["interval"].get(), "")
            self.find(window, "photo.remove").invoke()
            self.assertEqual(page.images, paths[1:])
            window.status.button.invoke()
            self.assertEqual(page.images, paths)
            page.v["enabled"].set(True)
            self.assertTrue(window.save(), window.status.message)

        self.open(inspect)
        saved = config.photoframe_config(self.saved())
        self.assertEqual(saved["images"], paths)
        self.assertEqual(saved["per_image"][paths[1]]["interval"], 9)
        self.assertNotIn(paths[0], saved["per_image"])

    def test_widgets_are_added_edited_and_removed(self):
        def inspect(window):
            window.show_page("widget")
            page = window.pages["widget"]
            self.find(window, "widget.add").invoke()
            page.text.set("{")
            self.assertFalse(window.save())
            self.assertEqual(page.wrong.kind, "error")
            self.assertEqual(page.text.value.strip(), "{")
            page.text.set(page.loaded.replace('"interval": null',
                                              '"interval": 5'))
            self.assertTrue(window.save())      # 書きかけも取り込む
            self.assertEqual(self.saved()["widgets"][0]["interval"], 5)
            self.find(window, "widget.remove").invoke()
            self.assertTrue(window.dirty)
            window.status.button.invoke()
            self.assertFalse(window.dirty)

        self.open(inspect)

    def test_monitors_of_the_same_size_all_keep_their_pictures(self):
        self.screens = [
            Monitor(0, 0, 3840, 2160, id="A", primary=True),
            Monitor(3840, 0, 1920, 1080, id="B"),
            Monitor(3840, 1080, 1920, 1080, id="C")]

        def inspect(window):
            window.show_page("monitor")
            chart = self.find(window, "monitors")
            for look in ("off", "bubble", "jelly"):
                window.v["animated_effect"].set(look)
                window.root.update()
                alive = window.root.tk.splitlist(
                    window.root.tk.call("image", "names"))
                shown = [chart.itemcget(item, "image")
                         for item in chart.find_all()
                         if chart.type(item) == "image"]
                self.assertEqual(len(shown), 3)
                self.assertLessEqual(set(shown), set(alive))

        self.open(inspect)

    def test_icons_can_be_registered_to_a_named_group(self):
        def inspect(window):
            names = ["Alpha", "Beta", "Gamma"]
            with patch.object(settings, "desktop_icon_names", lambda: names):
                window.show_page("group")
                page = window.pages["group"]
                self.assertFalse(window.dirty)
                self.find(window, "group.add").invoke()
                self.find(window, "group.others").choose(0)
                self.find(window, "group.others").choose(2)
                self.find(window, "group.put").invoke()
                self.assertEqual(page.others.items, ["Beta"])
                self.find(window, "group.name").choose("Work")
                page.one["color"].set("#123456")
                self.find(window, "group.diagonal").invoke()
                window.root.update()
                self.assertTrue(window.save())
                self.assertEqual(self.saved()["groups"], [
                    {"name": "Work", "color": "#123456", "enabled": True,
                     "items": ["Alpha", "Gamma"]}])
                self.assertTrue(self.saved()["grouping"]["diagonal"])
                # 入れた物は外せて、グループごと消しても元に戻せる。
                self.find(window, "group.members").choose(0)
                self.find(window, "group.take").invoke()
                self.assertEqual(page.groups[0]["items"], ["Gamma"])
                self.find(window, "group.remove").invoke()
                self.assertEqual(page.groups, [])
                window.root.update()
                window.status.button.invoke()
                self.assertEqual(page.groups[0]["items"], ["Gamma"])

        self.open(inspect)

    def test_registered_icon_is_found_under_its_other_name(self):
        """拡張子の表示を切り替えたあとも、登録した物として扱うこと。"""
        def inspect(window):
            with patch.object(settings, "desktop_icon_names",
                              lambda: ["memo", "table"]):
                window.show_page("group")
                page = window.pages["group"]
                page.groups = [{"name": "Work", "color": "#123456",
                                "enabled": True, "items": ["memo.txt", "gone"]}]
                page._list(0)
                self.assertEqual(page.members.items,
                                 ["memo.txt", "gone（今のデスクトップに無い）"])
                self.assertEqual(page.others.items, ["table"])

        self.open(inspect)

    def test_name_pasted_with_a_line_break_becomes_one_line(self):
        def inspect(window):
            with patch.object(settings, "desktop_icon_names", list):
                window.show_page("group")
            page = window.pages["group"]
            page.add()
            page.one["name"].set("仕事\n 用 ")
            window.root.update()
            self.assertIn("仕事 用（0 個）", page.list.items[0])
            self.assertEqual(page.problems(), [])
            names = [group["name"] for group in
                     window.preview._desk._grouped(window.sample_cfg)]
            self.assertIn("仕事 用", names)
            self.assertTrue(window.save())
            self.assertEqual(self.saved()["groups"][0]["name"], "仕事 用")

        self.open(inspect)

    def test_every_group_shows_in_the_sample_or_is_told_not_to(self):
        def inspect(window):
            with patch.object(settings, "desktop_icon_names", list):
                window.show_page("group")
            page = window.pages["group"]
            for count in range(1, SAMPLE_GROUPS + 2):
                page.add()
                window.root.update()
                names = {group["name"] for group in
                         window.preview._desk._grouped(window.sample_cfg)}
                shown = min(count, SAMPLE_GROUPS)
                self.assertLessEqual(
                    {f"グループ {index + 1}" for index in range(shown)}, names)
                self.assertEqual("上から" in window.caption.message,
                                 count > SAMPLE_GROUPS)

        self.open(inspect)

    def test_choices_for_boxes_show_only_for_boxes(self):
        def inspect(window):
            with patch.object(settings, "desktop_icon_names", list):
                window.show_page("group")
            page = window.pages["group"]
            window.root.update()
            self.assertFalse(page.clear.winfo_ismapped())
            page.v["shape"].set("box")
            window.root.update()
            self.assertTrue(page.clear.winfo_manager())
            self.assertTrue(window.save())
            self.assertEqual(self.saved()["grouping"]["shape"], "box")

        self.open(inspect)

    def test_a_group_needs_a_name_of_its_own(self):
        def inspect(window):
            with patch.object(settings, "desktop_icon_names", list):
                window.show_page("group")
                page = window.pages["group"]
                page.add()
                page.add()
                self.assertEqual([group["name"] for group in page.groups],
                                 ["グループ 1", "グループ 2"])
                for wrong in ("", "グループ 1"):
                    page.one["name"].set(wrong)
                    self.assertFalse(window.save())
                    self.assertTrue(page.name.error)
                    page.list.choose(0)
                    self.assertEqual(page.at, 1)    # 直すまで移らない
                page.one["name"].set("Work")
                self.assertTrue(window.save())
                self.assertEqual([group["name"] for group in self.saved()["groups"]],
                                 ["グループ 1", "Work"])

        self.open(inspect)

    def test_sample_follows_the_way_of_grouping(self):
        def inspect(window):
            with patch.object(settings, "desktop_icon_names", list):
                window.show_page("group")

            def frames():
                window.root.update()
                return {"".join(group["items"]): group["name"] for group in
                        window.preview._desk._colored(window.sample_cfg)}

            page = window.pages["group"]
            page.v["unit"].set("near")
            self.assertIn("ab", frames())
            page.v["diagonal"].set(True)
            self.assertIn("abcd", frames())
            page.v["diagonal"].set(False)
            page.v["unit"].set("groups")
            self.assertEqual(frames(), {})
            page.add()
            page.v["together"].set(True)
            self.assertEqual(frames(), {"fgjh": "グループ 1"})

        self.open(inspect)

    def test_nothing_is_lost_when_monitors_cannot_be_read(self):
        kept = {"X": {"mode": "bubble", "background": None}}
        self.path.write_text(json.dumps({"monitors": kept}), encoding="utf-8")
        self.screens = []

        def inspect(window):
            window.show_page("monitor")
            self.assertTrue(window.save())

        self.open(inspect)
        self.assertEqual(self.saved()["monitors"], kept)


class FoldTest(unittest.TestCase):
    def test_japanese_lines_are_filled_and_words_stay_whole(self):
        def fold(text, width):
            return ui_kit.fold(text, len, width).split("\n")

        self.assertEqual(fold("今の Windows の壁紙です。", 12),
                         ["今の Windows の", "壁紙です。"])
        self.assertEqual(fold("あいうえ。お", 4), ["あいう", "え。お"])
        self.assertEqual(fold("a" * 9, 4), ["aaaa", "aaaa", "a"])
        self.assertEqual(fold("一\n二", 9), ["一", "二"])


if __name__ == "__main__":
    unittest.main()
