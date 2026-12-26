"""設定画面の部品（ui_kit）が、変数・マウス・キーボードで正しく動くか。"""
from __future__ import annotations

import gc
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

from PIL import Image, ImageGrab

from areamarker import ui_kit as ui


class ColorTest(unittest.TestCase):
    def test_every_text_is_readable_on_its_ground(self):
        grounds = (ui.BG, ui.SIDEBAR, ui.SURFACE, ui.FIELD, ui.RAISED, ui.HOVER,
                   ui.PRESSED)
        pairs = [(color, ground) for color in (ui.TEXT, ui.MUTED, ui.DANGER)
                 for ground in grounds]
        pairs += [(ui.DISABLED, ground) for ground in (
            ui.BG, ui.SURFACE, ui.FIELD, ui.PRESSED)]
        pairs += [(ui.ON_ACCENT, ground) for ground in (
            ui.ACCENT, ui.ACCENT_HOVER, ui.ACCENT_PRESSED)]
        pairs += [(ui.TEXT, ui.ACCENT_SOFT), (ui.TEXT, ui.SELECTED),
                  (ui.DANGER, ui.DANGER_SOFT)]
        for color, ground in pairs:
            with self.subTest(color=color, ground=ground):
                self.assertGreaterEqual(ui.contrast(color, ground), 4.5)

    def test_outlines_and_ring_stand_out(self):
        for ground in (ui.BG, ui.SURFACE, ui.FIELD, ui.RAISED):
            for color in (ui.BORDER, ui.FOCUS, ui.ACCENT):
                with self.subTest(color=color, ground=ground):
                    self.assertGreaterEqual(ui.contrast(color, ground), 3)

    def test_contrast_matches_known_values(self):
        self.assertAlmostEqual(ui.contrast("#000000", "#FFFFFF"), 21)
        self.assertAlmostEqual(ui.contrast("#777777", "#FFFFFF"), 4.48, 2)

    def test_no_text_is_smaller_than_12(self):
        self.assertGreaterEqual(min(s for s, _w in ui.FONT_ROLES.values()), 12)


class IconTest(unittest.TestCase):
    def test_every_icon_draws_at_every_scale(self):
        for name in ui.ICONS:
            for pixels in (16, 24, 48):
                with self.subTest(name=name, pixels=pixels):
                    image = ui.icon_image(name, pixels, ui.TEXT)
                    self.assertEqual(image.size, (pixels, pixels))
                    self.assertGreater(image.getchannel("A").getextrema()[1], 200)


class FakeCall:
    def __init__(self, function):
        self.function = function

    def __call__(self, *args):
        return self.function(*args)


class FakeLibrary:
    def __init__(self, **functions):
        for name, function in functions.items():
            setattr(self, name, FakeCall(function))


class FakeWindow:
    def winfo_id(self):
        return 7

    def wm_frame(self):
        return "0x2a"

    def winfo_fpixels(self, _length):
        return 96.0


class WindowsTest(unittest.TestCase):
    def libraries(self, **by_name):
        return patch.object(ui, "_windows_library", by_name.get)

    def test_scale_follows_the_window(self):
        for dpi, scale in ((96, 1.0), (144, 1.5), (192, 2.0), (0, 1.0)):
            with self.subTest(dpi=dpi), self.libraries(
                    user32=FakeLibrary(GetDpiForWindow=lambda _h, d=dpi: d)):
                self.assertEqual(ui.detect_scale(FakeWindow()), scale)

    def test_scale_survives_old_windows(self):
        with self.libraries(user32=FakeLibrary()):
            self.assertEqual(ui.detect_scale(FakeWindow()), 1.0)

    def test_title_bar_touches_only_the_given_window(self):
        calls, moved = [], []

        def attribute(handle, number, _value, _size):
            calls.append((handle.value, number))
            return 0

        def position(handle, _after, *rest):
            moved.append((handle.value, *rest))

        with self.libraries(
                dwmapi=FakeLibrary(DwmSetWindowAttribute=attribute),
                user32=FakeLibrary(SetWindowPos=position)):
            self.assertTrue(ui.dark_title_bar(FakeWindow()))
        self.assertEqual({handle for handle, _n in calls}, {0x2A})
        self.assertEqual(moved, [(0x2A, 0, 0, 0, 0, 0x0037)])

    def test_title_bar_failure_is_ignored(self):
        def broken(*_args):
            raise OSError("no dwm")

        with self.libraries(
                dwmapi=FakeLibrary(DwmSetWindowAttribute=broken),
                user32=FakeLibrary()):
            self.assertFalse(ui.dark_title_bar(FakeWindow()))
        with self.libraries():
            self.assertFalse(ui.dark_title_bar(FakeWindow()))


class KitCase(unittest.TestCase):
    scale = 1.0

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            if sys.platform.startswith("win"):
                raise
            self.skipTest(str(exc))
        self.addCleanup(self.close)
        self.errors = []
        self.root.report_callback_exception = (
            lambda *args: self.errors.append(args[1]))
        self.root.geometry("800x600+0+0")
        self.theme = ui.Theme.install(self.root, self.scale)
        self.calls = []

    def close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        finally:
            # 残った変数を、後の試験の別のスレッドに片付けさせない。
            gc.collect()
        self.assertEqual(self.errors, [])

    def called(self):
        self.calls.append(1)

    def show(self, widget, **pack):
        widget.pack(**{"fill": "x", **pack})
        self.root.update()
        return widget

    def focus(self, widget):
        self.root.focus_force()
        widget.focus_force()
        self.root.update()

    def press(self, *keys):
        for key in keys:
            widget = self.root.focus_get()
            widget.event_generate(f"<KeyPress-{key}>")
            self.root.update()

    def click(self, widget, x=5, y=5):
        widget.event_generate("<ButtonPress-1>", x=x, y=y)
        widget.event_generate("<ButtonRelease-1>", x=x, y=y)
        self.root.update()

    def wheel(self, widget, notches):
        """その部品の上で、ホイールを下へ notches 目盛り回す。"""
        if self.theme._wheel_buttons:
            for _ in range(abs(notches)):
                widget.event_generate(
                    "<Button-5>" if notches > 0 else "<Button-4>", x=3, y=3)
        else:
            widget.event_generate("<MouseWheel>", delta=-120 * notches, x=3, y=3)
        self.root.update()


class ThemeTest(KitCase):
    def test_one_theme_per_root(self):
        frame = tk.Frame(self.root)
        self.assertIs(ui.Theme.of(frame), self.theme)
        self.assertIs(ui.Theme.install(self.root), self.theme)

    def test_find_by_id_and_after_destroy(self):
        button = ui.Button(self.root, "保存する", ui_id="save")
        self.assertIs(ui.find(self.root, "save"), button)
        with self.assertRaises(ValueError):
            ui.Button(self.root, "保存する", ui_id="save")
        button.destroy()
        with self.assertRaises(KeyError):
            ui.find(self.root, "save")
        self.assertIsNone(ui.find(self.root, "save", None))
        ui.Button(self.root, "保存する", ui_id="save")
        self.assertEqual(self.theme.ids(), ["save"])

    def test_variables_outlive_destroyed_widgets(self):
        flag = tk.BooleanVar(self.root, False)
        text = tk.StringVar(self.root, "1")
        for widget in (ui.Toggle(self.root, "切り替え", flag),
                       ui.Slider(self.root, "幅", text),
                       ui.TextField(self.root, "数", text),
                       ui.Dropdown(self.root, "123", text)):
            self.show(widget).destroy()
        flag.set(True)
        text.set("2")
        self.assertEqual(flag.trace_info(), [])
        self.assertEqual(
            [t for t in text.trace_info() if "write" in t[0]], [])


class ButtonTest(KitCase):
    def test_mouse_keyboard_and_invoke(self):
        button = self.show(ui.Button(self.root, "保存する", self.called,
                                     kind="primary", icon="check"), fill="none")
        self.click(button)
        self.focus(button)
        self.press("space", "Return")
        button.invoke()
        self.assertEqual(len(self.calls), 4)

    def test_release_outside_cancels(self):
        button = self.show(ui.Button(self.root, "保存する", self.called))
        button.event_generate("<ButtonPress-1>", x=5, y=5)
        button.event_generate("<ButtonRelease-1>", x=5, y=500)
        self.assertEqual(self.calls, [])

    def test_disabled_does_nothing_and_leaves_tab_order(self):
        button = self.show(ui.Button(self.root, "保存する", self.called))
        button.configure(state="disabled")
        self.click(button)
        button.invoke()
        self.assertEqual(self.calls, [])
        self.assertEqual(button.cget("state"), "disabled")
        self.assertEqual(str(button.cget("takefocus")), "0")
        button["state"] = "normal"
        button.invoke()
        self.assertEqual(self.calls, [1])

    def test_text_can_change(self):
        button = ui.Button(self.root, "止める")
        width = button.winfo_reqwidth()
        button.configure(text="もう一度動かして確かめる")
        self.assertEqual(button.cget("text"), "もう一度動かして確かめる")
        self.assertGreater(button.winfo_reqwidth(), width)

    def test_ring_only_for_keyboard(self):
        button = self.show(ui.Button(self.root, "保存する"))
        self.focus(button)
        self.assertTrue(button.ring)
        self.click(button)
        self.assertFalse(button.ring)
        self.press("Shift_L")
        self.assertTrue(button.ring)


class ToggleTest(KitCase):
    def test_both_ways(self):
        flag = tk.BooleanVar(self.root, True)
        toggle = self.show(ui.Toggle(self.root, "名称を表示する", flag,
                                     helper="説明", command=self.called))
        self.click(toggle)
        self.assertFalse(flag.get())
        self.focus(toggle)
        self.press("space")
        self.assertTrue(flag.get())
        self.assertEqual(len(self.calls), 2)
        flag.set(False)
        self.assertFalse(toggle.value)
        self.assertEqual(len(self.calls), 2)
        texts = [toggle.itemcget(i, "text") for i in toggle.find_all()
                 if toggle.type(i) == "text"]
        self.assertIn("オフ", texts)

    def test_long_helper_makes_room(self):
        toggle = self.show(ui.Toggle(
            self.root, "名称", tk.BooleanVar(self.root), helper="長い説明。" * 60))
        self.assertGreater(toggle.winfo_height(), 80)


class ChoiceTest(KitCase):
    OPTIONS = {"left": "左", "center": "中央", "right": "右"}

    def test_segmented(self):
        value = tk.StringVar(self.root, "left")
        seg = self.show(ui.Segmented(self.root, self.OPTIONS, value,
                                     command=self.called), fill="none")
        x0, y0, x1, y1 = seg._boxes[2]
        self.click(seg, (x0 + x1) // 2, (y0 + y1) // 2)
        self.assertEqual(value.get(), "right")
        self.focus(seg)
        self.press("Right", "Left")
        self.assertEqual(value.get(), "center")
        self.press("Home")
        self.assertEqual(value.get(), "left")
        self.assertEqual(len(self.calls), 3)
        seg.choose("right")
        self.assertEqual(seg.value, "right")
        with self.assertRaises(ValueError):
            seg.choose("nowhere")
        value.set("unknown")
        self.assertIsNone(seg.value)

    def test_numbers_in_int_variable(self):
        value = tk.IntVar(self.root, 2)
        seg = ui.Segmented(self.root, [(1, "1"), (2, "2")], value)
        seg.choose(1)
        self.assertEqual(value.get(), 1)

    def test_cards_wrap_and_move_in_two_directions(self):
        value = tk.StringVar(self.root, "0")
        sizes = []

        def picture(width, height):
            sizes.append((width, height))
            return Image.new("RGB", (width, height), "red")

        cards = self.show(ui.ChoiceCards(
            self.root, [ui.Choice(str(i), f"見本 {i}", picture)
                        for i in range(7)], value, columns=3, ui_id="cards"))
        self.assertEqual(set(sizes), {cards.thumb_pixels})
        self.assertEqual(len(sizes), 7)   # 描き直しても作り直さない
        self.focus(cards)
        self.press("Down", "Right", "Up")
        self.assertEqual(value.get(), "1")
        self.press("End", "Down")
        self.assertEqual(value.get(), "6")
        self.assertEqual(cards._boxes[3][0], cards._boxes[0][0])
        cards.set_image("6", Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
        cards.pack(fill="none")
        cards.configure(width=200)
        self.root.update()
        self.assertEqual(cards._shown_columns, 1)

    def test_empty_choices(self):
        value = tk.StringVar(self.root)
        cards = self.show(ui.ChoiceCards(self.root, [], value))
        self.focus(cards)
        self.press("Down", "space", "End")
        drop = self.show(ui.Dropdown(self.root, [], value))
        drop.open()
        self.assertIsNone(drop.menu)

    def test_dropdown_keyboard(self):
        value = tk.StringVar(self.root, "3")
        drop = self.show(ui.Dropdown(
            self.root, [(str(i), f"項目 {i}") for i in range(20)], value,
            command=self.called), fill="none")
        self.focus(drop)
        self.press("Down")
        self.assertEqual(value.get(), "4")
        self.press("space")
        self.assertIsNotNone(drop.menu)
        self.press("End", "Up", "Escape")
        self.assertIsNone(drop.menu)
        self.assertEqual(value.get(), "4")
        self.assertIs(self.root.focus_get(), drop)
        self.press("Return", "Home", "Return")
        self.assertEqual(value.get(), "0")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(drop.cget("text"), "項目 0")

    def test_dropdown_mouse(self):
        value = tk.StringVar(self.root, "b")
        drop = self.show(ui.Dropdown(self.root, "abc", value), fill="none")
        self.click(drop)
        menu = drop.menu
        self.assertGreaterEqual(menu.winfo_rooty(),
                                drop.winfo_rooty() + drop.winfo_height())
        self.click(menu, 40, menu._boxes[2][1] + 5)
        self.assertEqual(value.get(), "c")
        self.click(drop)
        self.click(drop)
        self.assertIsNone(drop.menu)
        self.click(drop)
        self.click(self.root, 700, 500)
        self.assertIsNone(drop.menu)

    def test_dropdown_opens_upward_and_stays_inside(self):
        value = tk.StringVar(self.root, "0")
        drop = self.show(ui.Dropdown(self.root, [str(i) for i in range(30)],
                                     value), side="bottom", fill="none")
        drop.open()
        self.root.update()
        top = drop.menu.winfo_rooty() - self.root.winfo_rooty()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(drop.menu.winfo_rooty() + drop.menu.winfo_height(),
                             drop.winfo_rooty())
        drop.destroy()
        self.root.update()

    def test_sidebar(self):
        page = tk.StringVar(self.root, "a")
        side = self.show(ui.Sidebar(
            self.root, [ui.Choice("a", "エリア", icon="area"),
                        ui.Choice("b", "動き", icon="effect")], page,
            title="AreaMarker", ui_id="nav"), side="left", fill="y")
        self.focus(ui.find(self.root, "nav"))
        self.press("Down")
        self.assertEqual(page.get(), "b")
        before = len(side.nav.find_all())
        side.set_mark("a", True)
        self.assertEqual(len(side.nav.find_all()), before + 1)
        side.set_mark("a", False)
        self.assertEqual(len(side.nav.find_all()), before)


class SliderTest(KitCase):
    def make(self, variable, **options):
        return self.show(ui.Slider(self.root, "不透明度", variable,
                                   command=self.called, **options))

    def test_keyboard(self):
        value = tk.IntVar(self.root, 50)
        self.focus(self.make(value, unit="%"))
        self.press("Right", "Up", "Left")
        self.assertEqual(value.get(), 51)
        self.press("Prior")
        self.assertEqual(value.get(), 61)
        self.press("End", "Right")
        self.assertEqual(value.get(), 100)
        self.press("Home")
        self.assertEqual(value.get(), 0)

    def test_mouse(self):
        value = tk.IntVar(self.root, 50)
        slider = self.make(value)
        left, right = slider._track()
        self.click(slider, 20, 5)   # 名前の所では動かない
        self.assertEqual(value.get(), 50)
        slider.event_generate("<ButtonPress-1>", x=left, y=42)
        self.assertEqual(value.get(), 0)
        slider.event_generate("<B1-Motion>", x=right + 300, y=42)
        self.assertEqual(value.get(), 100)
        slider.event_generate("<ButtonRelease-1>", x=right, y=42)

    def test_steps_and_string_variable(self):
        value = tk.StringVar(self.root, "0.5")
        slider = self.make(value, from_=0.1, to=3, step=0.1,
                           formatter=lambda v: f"{v:.1f}")
        slider.choose(0.72)
        self.assertEqual(value.get(), "0.7")
        self.assertEqual(slider.readout, "0.7")
        slider.choose(99)
        self.assertEqual(value.get(), "3")
        for bad in ("", "abc", "nan"):
            value.set(bad)
            self.assertIsNone(slider.value)
            self.assertEqual(slider.readout, "—")

    def test_end_is_reachable_when_steps_do_not_fit(self):
        value = tk.IntVar(self.root, 0)
        slider = self.make(value, from_=0, to=10, step=4)
        slider.choose(10)
        self.assertEqual(value.get(), 10)

    def test_bad_range(self):
        with self.assertRaises(ValueError):
            ui.Slider(self.root, "幅", tk.IntVar(self.root), from_=1, to=1)


class TextFieldTest(KitCase):
    @staticmethod
    def number(text):
        if not text.isdigit():
            raise ValueError("数で入れてください。")
        return int(text)

    def test_error_appears_on_leave_and_clears_on_fix(self):
        value = tk.StringVar(self.root, "30")
        field = self.show(ui.TextField(
            self.root, "間隔", value, unit="秒", helper="1 秒から",
            validate=self.number, command=self.called, ui_id="interval"))
        other = self.show(ui.Button(self.root, "保存する"))
        self.focus(field.entry)
        value.set("abc")
        self.assertEqual(field.error, "")
        self.focus(other)
        self.assertEqual(field.error, "数で入れてください。")
        self.assertIn("数で入れてください。", field.note.cget("text"))
        self.assertEqual(value.get(), "abc")   # 入力は消さない
        value.set("12")
        self.assertEqual(field.error, "")
        self.assertEqual(field.note.cget("text"), "1 秒から")
        field.commit()
        self.assertEqual(len(self.calls), 2)

    def test_set_error_choose_and_disable(self):
        value = tk.StringVar(self.root, "a")
        field = self.show(ui.TextField(
            self.root, "ファイル", value, button=("ファイルを選ぶ", self.called),
            ui_id="file"))
        field.set_error("ファイルが見つかりません。")
        self.assertFalse(field.error == "")
        field.choose("b")
        self.assertEqual((value.get(), field.error), ("b", ""))
        ui.find(self.root, "file.button").invoke()
        field.set_enabled(False)
        ui.find(self.root, "file.button").invoke()
        field.choose("c")
        self.assertEqual(value.get(), "b")
        self.assertEqual(self.calls, [1])


class SwatchTest(KitCase):
    def test_choose_and_cancel(self):
        value = tk.StringVar(self.root, "")
        answers = ["#ff7a1a", None]
        swatch = self.show(ui.ColorSwatch(
            self.root, "枠の色", value, command=self.called,
            chooser=lambda _now, _parent: answers.pop(0)))
        self.assertIsNone(swatch.color)
        self.click(swatch)
        self.assertEqual((value.get(), swatch.color), ("#FF7A1A", "#FF7A1A"))
        swatch.invoke()
        self.assertEqual(value.get(), "#FF7A1A")
        self.assertEqual(self.calls, [1])
        value.set("色ではない")
        self.assertIsNone(swatch.color)


class ListTest(KitCase):
    def test_list_box(self):
        box = self.show(ui.ListBox(self.root, ["a", "b"], empty_text="空です",
                                   on_select=self.called, ui_id="list"))
        self.assertIsNone(box.index)
        self.focus(box.listbox)
        self.press("Down")
        self.assertEqual(box.index, 1)
        box.set_items(["x", "y", "z"], index=2)
        self.assertEqual((box.items, box.index), (["x", "y", "z"], 2))
        calls = len(self.calls)
        box.choose(0)
        self.assertEqual((box.index, len(self.calls)), (0, calls + 1))
        box.set_enabled(False)
        box.set_items([])
        self.root.update()
        self.assertTrue(box._empty.winfo_ismapped())

    def test_long_row_keeps_both_ends(self):
        names = [f"家族旅行のときに撮った写真{'_とても長い名前' * 6}_{n:03}.png"
                 for n in range(3)]
        box = ui.ListBox(self.root, names, rows=2)
        box.place(x=0, y=0, width=300)
        self.root.update()
        box.choose(2)
        rows = box.listbox.get(0, "end")
        self.assertEqual(len(set(rows)), 3)
        for row, name in zip(rows, names):
            self.assertIn("…", row)
            self.assertTrue(row.startswith("家族") and row.endswith(name[-7:]))
            self.assertLessEqual(self.theme.fonts["body"].measure(row),
                                 box.listbox.winfo_width())
        self.assertEqual((box.items, box.index), (names, 2))
        box.place_configure(width=200)
        self.root.update()
        self.assertEqual((box.items, box.index), (names, 2))
        self.assertLess(len(box.listbox.get(0)), len(rows[0]))

    def test_undo_does_not_erase_what_was_loaded(self):
        area = self.show(ui.TextArea(self.root))
        area.set("読み込んだ文")
        with self.assertRaises(tk.TclError):
            area.text.edit_undo()
        self.assertEqual(area.value, "読み込んだ文")
        area.text.insert("end", "と書き足し")
        area.text.edit_undo()
        self.assertEqual(area.value, "読み込んだ文")

    def test_text_area_tab_moves_on(self):
        area = self.show(ui.TextArea(self.root))
        button = self.show(ui.Button(self.root, "保存する"))
        area.set("1 行目\n2 行目")
        self.assertEqual(area.value, "1 行目\n2 行目")
        self.focus(area.text)
        self.press("Tab")
        self.assertIs(self.root.focus_get(), button)


class TextTest(KitCase):
    def test_wrapped_text_never_asks_for_a_width(self):
        """望む幅が折り方で変わると、並べる計算が終わらなくなる。"""
        text = ui.Text(self.root, "短い")
        text.pack(fill="x")
        wanted = text.winfo_reqwidth()
        text.configure(text="とても長い説明の文です。" * 12)
        for width in (300, 640, 200):
            self.root.geometry(f"{width}x400")
            self.root.update()
            self.assertEqual(text.winfo_reqwidth(), wanted)
            self.assertEqual(text.winfo_width(), width)

    def test_toggle_folds_like_the_other_texts(self):
        toggle = ui.Toggle(
            self.root, "切り替え", tk.BooleanVar(self.root),
            helper="共通の設定のモニター全てに映します。特定のモニターだけなら、"
                   "オフのまま「モニター」で選びます。")
        toggle.place(x=0, y=0)
        for width in range(200, 460, 7):
            toggle.place_configure(width=width)
            self.root.update()
            for item in toggle.find_all():
                if toggle.type(item) == "text":
                    self.assertEqual(toggle.itemcget(item, "width"), "0")
                    for line in toggle.itemcget(item, "text").split("\n"):
                        self.assertNotIn(line[:1], tuple("。、」"))


class ScrollTest(KitCase):
    def setUp(self):
        super().setUp()
        self.page = ui.ScrollPage(self.root, ui_id="page")
        self.page.pack(fill="both", expand=True)

    def fill(self, count=20):
        toggles = [ui.Toggle(self.page.body, f"項目 {i}",
                             tk.BooleanVar(self.root)) for i in range(count)]
        for toggle in toggles:
            toggle.pack(fill="x", pady=10)
        self.root.update()
        return toggles

    def test_contents_stay_in_the_middle_of_a_wide_window(self):
        self.fill(2)
        self.root.geometry("1400x600")
        self.root.update()
        left = self.page.body.winfo_x()
        right = (self.page.canvas.winfo_width() - left
                 - self.page.body.winfo_width())
        self.assertEqual(self.page.body.winfo_width(), 760)
        self.assertAlmostEqual(left, right, delta=1)
        self.assertGreater(left, 100)

    def test_wheel_over_children(self):
        toggles = self.fill()
        self.wheel(toggles[1], 2)
        self.assertEqual(self.page.offset, 2 * self.page.WHEEL_STEP)
        self.wheel(toggles[1], -5)
        self.assertEqual(self.page.offset, 0)

    def test_short_page_does_not_move(self):
        toggles = self.fill(2)
        self.assertFalse(self.page.scrollable)
        self.wheel(toggles[0], 3)
        self.page.page(1)
        self.assertEqual(self.page.offset, 0)

    def test_inner_list_keeps_its_wheel(self):
        long = ui.ListBox(self.page.body, map(str, range(50)), rows=4)
        short = ui.ListBox(self.page.body, ["1"], rows=4)
        long.pack(fill="x")
        short.pack(fill="x")
        self.fill()
        self.wheel(long.listbox, 1)
        self.assertEqual(self.page.offset, 0)
        self.assertGreater(long.listbox.yview()[0], 0)
        self.wheel(short.listbox, 1)
        self.assertGreater(self.page.offset, 0)

    def test_wheel_does_not_change_values(self):
        value = tk.IntVar(self.root, 50)
        slider = ui.Slider(self.page.body, "幅", value)
        slider.pack(fill="x")
        self.fill()
        self.wheel(slider, 1)
        self.assertEqual(value.get(), 50)
        self.assertGreater(self.page.offset, 0)

    def test_tab_brings_the_next_control_into_view(self):
        toggles = self.fill()
        self.focus(toggles[0])
        self.press(*["Tab"] * 15)
        self.assertIs(self.root.focus_get(), toggles[15])
        height = self.page.canvas.winfo_height()
        top = toggles[15].winfo_rooty() - self.page.canvas.winfo_rooty()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + toggles[15].winfo_height(), height)

    def test_page_keys_and_bar(self):
        toggles = self.fill()
        self.focus(toggles[0])
        self.press("Next")
        self.assertGreater(self.page.offset, 0)
        self.press("Prior")
        self.assertEqual(self.page.offset, 0)
        self.page.bar.event_generate("<ButtonPress-1>", x=5, y=20)
        self.page.bar.event_generate("<B1-Motion>", x=5, y=2000)
        self.page.bar.event_generate("<ButtonRelease-1>", x=5, y=2000)
        self.assertAlmostEqual(self.page.canvas.yview()[1], 1.0, 2)

    def test_wheel_closes_an_open_menu(self):
        drop = ui.Dropdown(self.page.body, "abc", tk.StringVar(self.root, "a"))
        drop.pack()
        toggles = self.fill()
        drop.open()
        self.root.update()
        self.wheel(toggles[1], 1)
        self.assertIsNone(drop.menu)

    def test_wide_window_keeps_body_width(self):
        self.root.geometry("1200x600")
        self.fill(1)
        self.assertEqual(self.page.body.winfo_width(), 760)


class StatusTest(KitCase):
    def test_show_replace_and_undo(self):
        status = self.show(ui.StatusBar(self.root, ui_id="status"))
        height = status.winfo_height()
        status.show("消しました。", "ok", action=("元に戻す", self.called))
        self.root.update()
        self.assertEqual(status.winfo_height(), height)
        status.button.invoke()
        self.assertEqual((self.calls, status.message), ([1], ""))
        status.show("保存できませんでした。", "error")
        self.assertIsNone(status._timer)
        self.assertEqual(status.kind, "error")

    def test_ok_goes_away(self):
        status = self.show(ui.StatusBar(self.root))
        status.show("保存しました。", "ok", timeout=10)
        done = tk.BooleanVar(self.root)
        self.root.after(200, lambda: done.set(True))
        self.root.wait_variable(done)
        self.assertEqual(status.message, "")
        status.show("保存しました。", "ok")
        status.destroy()   # 待っている時計も止まる

    def test_tooltip(self):
        button = self.show(ui.Button(self.root, "保存する"))
        tip = ui.Tooltip(button, "今の内容を残します。")
        tip.show()
        self.root.update()
        self.assertTrue(tip.label.winfo_ismapped())
        button.destroy()
        self.assertIsNone(tip.label)


class LookTest(KitCase):
    """150% と 200% でも、作れて、大きさが比例するか。"""

    def test_sizes_follow_the_scale(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            self.close()
            self.scale = scale
            KitCase.setUp(self)
            with self.subTest(scale=scale):
                button = self.show(ui.Button(self.root, "保存する"), fill="none")
                self.assertEqual(button.winfo_height(), round(40 * scale))
                self.assertEqual(
                    self.theme.fonts["body"].cget("size"), -round(14 * scale))
                picture = self.show(ui.Picture(self.root, 100, 60), fill="none")
                self.assertEqual(picture.pixel_size,
                                 (round(100 * scale), round(60 * scale)))
                picture.show(Image.new("RGB", (300, 300), "red"))
                card = self.show(ui.Card(self.root, "題名", "説明"))
                self.show(ui.PageHeader(card.body, "題名", "説明" * 80))
                self.show(ui.Divider(card.body))

    @unittest.skipUnless(sys.platform.startswith("linux"), "X の画面だけで見る")
    def test_selected_toggle_is_orange_on_screen(self):
        flag = tk.BooleanVar(self.root, True)
        toggle = self.show(ui.Toggle(self.root, "名称", flag))
        try:
            shot = ImageGrab.grab(xdisplay="")
        except OSError as exc:
            self.skipTest(str(exc))
        x = toggle.winfo_rootx() + toggle.winfo_width() - 40
        y = toggle.winfo_rooty() + toggle.winfo_height() // 2
        self.assertEqual(shot.convert("RGB").getpixel((x, y)), (255, 122, 26))


if __name__ == "__main__":
    unittest.main()
