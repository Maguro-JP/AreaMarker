"""デスクトップに出す 1 コマの組み立て（層・モニターの並び・コマの間隔）の試験。"""
import math
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from areamarker import animated_effects as effects
from areamarker.animated_effects import (
    AreaLayer, EffectScene, FramePacer, LayerPainter, Picture, ScreenLayout,
    area_layer, cut_tile, premultiplied, widget_tiles,
)
from areamarker.monitors import Monitor
from areamarker.effect_look import AreaStyle
from areamarker.effect_sim import MODES
from areamarker.frames import box_corners
from areamarker.positions import areas_from_positions

EFFECT = {"animated_effect": "bubble"}
FULL_HD = ScreenLayout.from_monitors([(0, 0, 1920, 1080)], EFFECT)


def screens(*rects, **config):
    """(左, 上, 幅, 高さ) の並びから作る。最初の物が主モニターで、id は A, B…。"""
    return ScreenLayout.from_monitors([
        Monitor(*rect, id=name, primary=name == "A")
        for name, rect in zip("ABC", rects)], {**EFFECT, **config})


GROUPS = [
    {"name": "Apps", "color": "#336699", "items": ["Editor", "Browser"], "rect": (100, 100, 400, 500)},
    {"name": "Photos", "items": ["trip.jpg"], "rect": (1520, 580, 1820, 980)},
    {"name": "Tools", "items": ["Calc"]},
]


def panels_of(layer):
    return [panel for panels in layer.panels.values() for panel in panels]


def widget_area_rects(groups, layout):
    seen = []
    widget_tiles(lambda _image, rects: seen.append(rects), groups, layout)
    return seen[0]


def bounds(tiles):
    return [(t.left, t.top, t.left + t.width, t.top + t.height) for t in tiles]


class LayoutTest(unittest.TestCase):
    def test_origin_is_the_corner_of_all_monitors(self):
        layout = ScreenLayout.from_monitors(
            [(0, 0, 1920, 1080), (-1280, -200, 1280, 1024)])
        self.assertEqual((layout.width, layout.height), (3200, 1280))
        self.assertEqual([layout.screen(i) for i in (0, 1)],
                         [(1280, 200, 1920, 1080), (0, 0, 1280, 1024)])
        self.assertEqual(layout.primary, 0)

    def test_mirrored_monitor_counts_once_and_no_monitor_is_an_error(self):
        mirrored = screens((0, 0, 800, 600), (0, 0, 800, 600))
        self.assertEqual([m.id for m in mirrored.monitors], ["A"])
        with self.assertRaises(ValueError):
            ScreenLayout.from_monitors([(0, 0, 0, 0)])


    def test_each_monitor_has_its_own_content(self):
        layout = screens((0, 0, 800, 600), (800, 0, 800, 600), (1600, 0, 800, 600),
                         monitors={"b": {"mode": "off"},
                                   "C": {"mode": "jelly", "background": "x.mp4"}})
        self.assertEqual([content.look for content in layout.contents],
                         ["bubble", None, "jelly"])
        self.assertEqual([layout.screen(index) for index in layout.shown()],
                         [(0, 0, 800, 600), (1600, 0, 800, 600)])


class AreaLayerTest(unittest.TestCase):
    @staticmethod
    def panels(groups, layout, config=None):
        return {p.name: p for p in panels_of(area_layer(groups, layout, config))}

    def test_every_area_becomes_one_panel(self):
        panels = self.panels(GROUPS + [
            {"name": "Off", "items": ["x"], "enabled": False,
             "rect": (0, 0, 100, 100)},
            {"name": "Empty", "items": [], "rect": (0, 0, 100, 100)},
        ], FULL_HD)
        self.assertEqual(set(panels), {"Apps", "Photos", "Tools"})
        self.assertEqual(panels["Apps"].rect, (100, 100, 400, 500))
        self.assertEqual(panels["Apps"].color, (0x33, 0x66, 0x99))
        self.assertEqual(panels["Apps"].items, ("Editor", "Browser"))
        self.assertEqual(panels["Photos"].bounds, (0, 0, 1920, 1080))
        # 場所の無いエリアは、静止画と同じ格子の升目に置く。
        self.assertEqual(
            tuple(map(round, panels["Tools"].rect)),
            widget_area_rects(GROUPS, FULL_HD)["Tools"])

    def test_only_grid_areas_list_their_items(self):
        """場所を持つエリアの文字は、アイコンの上の余白に収まる見出しだけ。"""
        for config in ({}, {"title_size": 60}):
            rect = (300, 200, 700, 600)
            tiles = area_layer(
                [{"name": "Apps", "items": ["x"] * 20, "rect": rect}],
                FULL_HD, config).tiles
            (left, top, right, bottom), = bounds(tiles)
            self.assertGreaterEqual(top, rect[1])
            self.assertLessEqual(bottom, rect[1] + 24)
            self.assertAlmostEqual((left + right) / 2, 500, delta=2)
        (left, top, right, bottom), = bounds(area_layer(
            [{"name": "Apps", "items": ["x"] * 20}], FULL_HD).tiles)
        self.assertGreater(bottom - top, 200)

    def test_name_avoids_the_icon_in_the_top_row_of_the_screen(self):
        """上端のアイコンには上の余白が無いので、名前は下の余白に出す。"""
        def title_of(*icons, monitors=((0, 0, 1920, 1080),)):
            layout = screens(*monitors)
            groups = areas_from_positions(
                [(f"{n}", "shortcut", *icon) for n, icon in enumerate(icons)],
                layout.monitors)
            icons = [(x - layout.left, y - layout.top) for x, y in icons]
            layer = area_layer(groups, layout)
            (left, top, right, bottom), = bounds(layer.tiles)
            for x, y in icons:
                self.assertFalse(left < x + 76 and right > x
                                 and top < y + 100 and bottom > y)
            x0, y0, x1, y1 = panels_of(layer)[0].rect
            self.assertTrue(x0 <= left and right <= x1 and y0 <= top and bottom <= y1)
            return top
        self.assertGreater(title_of((21, 2), (21, 102), (21, 202)), 300)
        self.assertGreater(title_of((21, 0)), 100)
        self.assertLess(title_of((300, 300)), 300)
        # 上にもモニターがあり、余白だけがそちらへ掛かっている。
        self.assertGreater(title_of(
            (21, 2), monitors=((0, 0, 1920, 1080), (0, -1080, 1920, 1080))), 1100)

    def test_long_names_shrink_before_they_are_cut(self):
        def title(name, width):
            with patch.object(effects._render, "_fit_text",
                              wraps=effects._render._fit_text) as fit, \
                    patch.object(ImageDraw.ImageDraw, "text", autospec=True) as text:
                area_layer([{"name": name, "items": ["x"],
                             "rect": (300, 200, 300 + width, 334)}], FULL_HD)
            self.assertTrue(fit.called)
            return text.call_args.kwargs["text"], text.call_args.kwargs["font"].size
        self.assertEqual(title("tiny", 80)[0], "tiny")
        self.assertEqual(title("Apps", 300), ("Apps", 20))
        text, size = title("Documents", 123)
        self.assertEqual(text, "Documents")
        self.assertTrue(12 <= size < 20)
        text, size = title("A very long name of an area", 123)
        self.assertTrue(text.endswith("…"))
        self.assertEqual(size, 12)

    def test_areas_outside_every_monitor_are_not_drawn(self):
        two = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (1920, 540, 800, 600)])
        groups = [{"name": name, "items": ["x"], "rect": rect} for name, rect in (
            ("Right", (3000, 0, 3200, 1000)), ("Hole", (2000, 10, 2200, 300)),
            ("Seen", (100, 100, 300, 300)))]
        self.assertEqual(set(self.panels(groups, two)), {"Seen"})
        self.assertEqual(set(widget_area_rects(groups, two)), {"Seen"})

    def test_margin_alone_does_not_reach_the_next_monitor(self):
        layout = screens((0, 0, 1920, 1080), (-1280, 0, 1280, 1080))
        panel, = panels_of(area_layer([
            {"name": "A", "items": ["x"], "rect": (-3, 0, 121, 326)}], layout))
        self.assertEqual(panel.rect, (1280, 0, 1401, 326))
        self.assertEqual(panel.bounds, (1280, 0, 3200, 1080))

    def test_text_is_as_fine_as_the_screen(self):
        rect, edges = (300, 200, 1100, 600), tuple(
            (*corner, 24, 9) for corner in box_corners((300, 200, 1100, 600)))
        for height, pad, least in ((1080, 24, 14), (2160, 48, 28)):
            layout = ScreenLayout.from_monitors([(0, 0, height * 16 // 9, height)])
            (_l, top, _r, bottom), = bounds(area_layer(
                [{"name": "Apps", "items": ["x"], "rect": rect, "edges": edges,
                  "name_place": (300, 200, 1100, 200 + pad)}],
                layout).tiles)
            self.assertGreater(bottom - top, least)

    def test_several_monitors(self):
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-1280, 0, 1280, 2160)])
        panels = self.panels([
            {"name": "Left", "items": ["x"], "rect": (-1230, 1500, -930, 1700)},
            {"name": "Both", "items": ["x"], "rect": (-80, 100, 160, 300)},
            {"name": "Grid", "items": ["x"]},
        ], layout)
        # 格子のエリアは主モニター（右）の中。2 台には跨がせない。
        self.assertEqual(panels["Left"].rect, (50, 1500, 350, 1700))
        self.assertEqual(panels["Left"].bounds, (0, 0, 1280, 2160))
        self.assertEqual(panels["Both"].rect, (1280, 100, 1440, 300))
        self.assertEqual(panels["Grid"].bounds, (1280, 0, 3200, 1080))
        self.assertGreaterEqual(panels["Grid"].rect[0], 1280)
        self.assertLessEqual(panels["Grid"].rect[3], 1080)
        # 細かさは、そのエリアがあるモニターの短い辺で決まる。
        self.assertAlmostEqual(panels["Left"].scale, 1280 / 1080)
        self.assertEqual(panels["Grid"].scale, 1)

    def test_default_colour_does_not_depend_on_the_monitor_count(self):
        groups = [{"name": "Grid", "items": ["x"]},
                  {"name": "Pinned", "items": ["x"], "rect": (10, 10, 210, 210)}]
        two = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (1920, 0, 1920, 1080)])
        for name in ("Grid", "Pinned"):
            self.assertEqual(self.panels(groups, FULL_HD)[name].color,
                             self.panels(groups, two)[name].color)

    def test_empty_edges_of_a_picture_are_dropped(self):
        image = Image.new("RGBA", (120, 20))
        image.paste((9, 9, 9, 255), (30, 5, 40, 15))
        self.assertEqual(bounds(cut_tile(image, 40, 10)), [(70, 15, 80, 25)])
        self.assertEqual(cut_tile(Image.new("RGBA", (50, 50)), 0, 0), ())

    def test_pixels_are_handed_over_as_premultiplied_bgra(self):
        image = Image.new("RGBA", (1, 1), (200, 100, 50, 128))
        self.assertEqual(premultiplied(image), bytes((25, 50, 100, 128)))

    def test_text_can_be_turned_off(self):
        """文字だけが消え、エリアの場所は変わらない。"""
        shown, hidden = (area_layer(GROUPS, FULL_HD, {"text_enabled": value})
                         for value in (True, False))
        self.assertTrue(shown.tiles)
        self.assertEqual(hidden.tiles, ())
        self.assertEqual([panel.rect for panel in panels_of(shown)],
                         [panel.rect for panel in panels_of(hidden)])
        self.assertFalse(any(panel.title for panel in panels_of(hidden)))

    def test_names_can_be_turned_off_in_every_look(self):
        """名前だけが消え、格子のエリアの一覧は見出しの場所から始まる。"""
        for effect in ("off", "bubble", "jelly"):
            layout = screens((0, 0, 1920, 1080), animated_effect=effect)
            shown = area_layer(GROUPS, layout)
            hidden = area_layer(GROUPS, layout, {"name_enabled": False})
            with self.subTest(effect=effect):
                self.assertEqual(len(shown.tiles), 3)
                (_l, top, _r, bottom), = bounds(hidden.tiles)
                grid = bounds(shown.tiles)[0]
                self.assertLess(top, grid[1] + 10)
                self.assertLess(bottom, grid[3] - 25)
                titles = {p.name: p.title for p in panels_of(hidden)}
                self.assertEqual((titles["Apps"], titles["Photos"]), ((), ()))
                # 光は、代わりに一番上へ来た一覧の行をよける。
                self.assertAlmostEqual(titles["Tools"][1], top, delta=2)

    def test_items_can_be_turned_off_alone(self):
        shown = area_layer(GROUPS, FULL_HD)
        names = area_layer(GROUPS, FULL_HD, {"items_enabled": False})
        self.assertEqual([p.title for p in panels_of(names)],
                         [p.title for p in panels_of(shown)])
        self.assertEqual(names.tiles[1:], shown.tiles[1:])   # 場所を持つエリア
        self.assertLess(names.tiles[0].height, shown.tiles[0].height)

    def test_areas_take_the_look_of_their_monitor(self):
        layout = screens((0, 0, 800, 600), (800, 0, 800, 600), (1600, 0, 800, 600),
                         monitors={"B": {"mode": "off"}, "C": {"mode": "areas"}})
        groups = [{"name": name, "items": ["x"], "rect": (x, 100, x + 200, 300)}
                  for name, x in (("one", 100), ("two", 900), ("three", 1700))]
        layer = area_layer(groups, layout)
        self.assertEqual({look: [panel.name for panel in panels]
                          for look, panels in layer.panels.items()},
                         {"bubble": ["one"], "still": ["three"]})
        # 主モニターに何も出さないなら、格子のエリアとウィジェットも出さない。
        off = screens((0, 0, 800, 600), monitors={"A": {"mode": "off"}})
        self.assertEqual(area_layer([{"name": "G", "items": ["x"]}], off),
                         AreaLayer({}, ()))
        self.assertEqual(widget_tiles(None, groups, off), ())


class WidgetLayerTest(unittest.TestCase):
    def test_drawn_on_the_primary_monitor_in_its_own_pixels(self):
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-800, 0, 800, 600)])
        groups = [
            {"name": "Here", "items": ["x"], "rect": (100, 100, 400, 300)},
            {"name": "Elsewhere", "items": ["x"], "rect": (-790, 10, -590, 210)},
        ]
        seen = []

        def draw(image, rects):
            seen.append((image.size, rects))
            ImageDraw.Draw(image).rectangle((1800, 900, 1859, 939), fill=(1, 2, 3, 255))

        tiles = widget_tiles(draw, groups, layout)
        self.assertEqual(seen, [((1920, 1080), {"Here": (100, 100, 400, 300)})])
        self.assertEqual(bounds(tiles), [(2600, 900, 2660, 940)])

    def test_grid_areas_are_offered_too(self):
        self.assertEqual(set(widget_area_rects(GROUPS, FULL_HD)),
                         {"Apps", "Photos", "Tools"})


class LayerPainterTest(unittest.TestCase):
    def test_paints_on_request_and_keeps_going_after_a_failure(self):
        calls, answers = threading.Semaphore(0), [1, RuntimeError("壊れた"), 3]

        def paint():
            answer = answers.pop(0)
            calls.release()
            if isinstance(answer, Exception):
                raise answer
            return answer

        painter = LayerPainter(paint)
        painter.start()
        try:
            self.assertTrue(painter.wait_first(2))
            self.assertEqual((painter.take(), painter.take()), (1, None))
            with self.assertLogs(effects.logger, "ERROR"):
                painter.request()
                with painter._changed:
                    self.assertTrue(painter._changed.wait_for(lambda: painter.error, 2))
            self.assertIsNone(painter.take())
            painter.request()
            with painter._changed:
                self.assertTrue(painter._changed.wait_for(lambda: painter._result, 2))
            self.assertEqual(painter.take(), 3)
            self.assertIsNone(painter.error)
        finally:
            painter.stop()
            painter._thread.join(2)
        self.assertFalse(painter._thread.is_alive())

    def test_paints_by_itself_at_the_interval(self):
        done = threading.Event()
        count = []

        def paint():
            count.append(1)
            if len(count) == 3:
                done.set()

        painter = LayerPainter(paint, interval=0.01)
        painter.start()
        try:
            self.assertTrue(done.wait(2))
        finally:
            painter.stop()

    def test_a_slow_painter_does_not_hold_up_the_caller(self):
        release = threading.Event()
        painter = LayerPainter(lambda: release.wait(5))
        painter.start()
        self.assertFalse(painter.wait_first(0.05))
        self.assertIsNone(painter.take())
        painter.request()
        painter.stop()
        release.set()


class FakeSurface:
    """描かれた順を覚える、描画の面の代わり。筆は作ったときの色で表す。"""

    def __init__(self):
        self.generation = 1
        self.calls = []
        self.discarded = []
        self.brushes = []
        self.open_shapes = 0
        self.kept = []           # 次のコマでも使うと言われた形

    def bitmap(self, data, width, height, opaque=False):
        assert len(data) == width * height * 4
        return object()

    def update_bitmap(self, image, data, width):
        self.calls.append(("update", width))

    def fade_brush(self, brush, opacity):
        self.faded = opacity

    def rounded_rect(self, rect, radius, brush, width=None):
        self.calls.append(("round", rect, brush, self.faded, width, radius))

    def draw_cover(self, image, size, *rect):
        self.calls.append(("cover", size, rect))

    def discard(self, image):
        if image in self.kept:
            self.kept.remove(image)
        else:
            self.discarded.append(image)

    def push_clip(self, *rect):
        self.calls.append(("clip", rect))

    def pop_clip(self):
        self.calls.append(("unclip",))

    def fill(self, color):
        self.calls.append(("fill", color))

    def draw_bitmap(self, image, *rect):
        self.calls.append(("image", rect[:4], *rect[4:]))

    def transform(self, *args):
        pass

    def place_brush(self, brush, matrix):
        assert brush in self.brushes

    def _brush(self, *colors):
        self.brushes.append(colors)
        return colors

    def solid_brush(self, color):
        return self._brush(color)

    def linear_brush(self, stops, start, end):
        return self._brush(*(color for _at, color in stops))

    def radial_brush(self, stops, **_where):
        return self._brush(*(color for _at, color in stops))

    def closed_curve(self, points, hole=None, keep=False, sharp=False):
        shape = (*points, None, *hole) if hole else tuple(points)
        if keep:
            self.kept.append(shape)
        else:
            self.open_shapes += 1
        return shape

    def release_shape(self, shape):
        self.open_shapes -= 1

    def fill_shape(self, shape, brush):
        self.calls.append(("shape", shape, brush))

    def draw_shape(self, shape, brush, width):
        self.calls.append(("line", shape, brush, width))

    def fill_ellipse(self, ellipse, brush):
        self.calls.append(("spot",))

    def named(self, name):
        return [call for call in self.calls if call[0] == name]


def center(points):
    return tuple((min(v) + max(v)) / 2 for v in zip(*points))


ONE = [{"name": "A", "color": "#336699", "items": ["x"], "rect": (40, 40, 240, 160)}]
SMALL = screens((0, 0, 320, 200))


def small(mode):
    return screens((0, 0, 320, 200), animated_effect=mode)


def scene_of(mode, config=None):
    return EffectScene(small(mode), config, seed=1)


class LookTest(unittest.TestCase):
    """設定が、体の描き方に届くこと。"""

    def draw(self, mode, groups=ONE, **config):
        scene = scene_of(mode, config)
        scene.set_areas(area_layer(groups, scene.layout, config))
        surface = FakeSurface()
        scene.draw(surface)
        self.assertEqual(surface.open_shapes, 0)
        return surface

    @staticmethod
    def inner_alpha(surface):
        """体の塗りの、色ごとの濃さ。塗らないときは None。"""
        big = [call for call in surface.named("shape")
               if max(x for x, _y in call[1]) - min(x for x, _y in call[1]) > 150]
        return [color[3] for color in big[0][2]] if big else None

    def test_one_body_per_area_and_nothing_else(self):
        groups = [dict(ONE[0], name=str(n), rect=rect) for n, rect in enumerate(
            ((10, 10, 100, 90), (120, 20, 300, 180), (10, 110, 90, 190)))]
        for mode in MODES:
            none = self.draw(mode, [])
            self.assertEqual(
                [n for n in ("shape", "line", "spot") if none.named(n)], [])
            surface = self.draw(mode, groups)
            self.assertEqual(len(surface.named("spot")), 3)
            # 描いた形は、どれもどこかのエリアの上にある。
            for call in surface.named("shape") + surface.named("line"):
                x, y = center(call[1])
                self.assertTrue(any(
                    x0 <= x <= x1 and y0 <= y <= y1
                    for x0, y0, x1, y1 in (g["rect"] for g in groups)), (x, y))

    def test_bubble_is_thinner_than_jelly_and_both_let_the_icons_through(self):
        bubble, jelly = (self.inner_alpha(self.draw(mode)) for mode in MODES)
        self.assertLess(bubble[0], 0.1)
        self.assertLess(max(bubble), 0.35)
        self.assertGreater(min(jelly), max(bubble))
        self.assertLess(max(jelly), 0.6)

    def test_area_opacity_scales_the_fill(self):
        for mode in MODES:
            weak, usual, strong = (
                self.inner_alpha(self.draw(mode, area_opacity=value))
                for value in (11, 22, 100))
            for low, middle, high in zip(weak, usual, strong):
                self.assertAlmostEqual(low / middle, 0.5, delta=0.01)
                self.assertGreater(high, middle)
                self.assertLessEqual(high, 0.95)

    def test_fill_off_leaves_the_rim_and_the_light(self):
        for mode in MODES:
            surface = self.draw(mode, fill_enabled=False)
            self.assertIsNone(self.inner_alpha(surface))
            self.assertTrue(surface.named("line"))
            self.assertTrue(surface.named("spot"))

    def test_border_settings_decide_the_rim(self):
        for mode in MODES:
            surface = self.draw(mode, border_color="#ff0000", border_width=6,
                                border_opacity=50)
            rims = [call for call in surface.named("line") if call[3] == 6]
            self.assertEqual(len(rims), 1)
            self.assertEqual(rims[0][2], ((1.0, 0.0, 0.0, 128 / 255),))
            plain = self.draw(mode, border_enabled=False)
            self.assertIsNotNone(self.inner_alpha(plain))
            self.assertFalse([c for c in plain.named("line") if c[3] == 3])

    def test_nothing_is_drawn_when_fill_and_border_are_both_off(self):
        for mode in MODES:
            surface = self.draw(mode, fill_enabled=False, border_enabled=False)
            self.assertEqual({call[0] for call in surface.calls},
                             {"clip", "fill", "unclip", "image"})

    def test_still_areas_look_like_the_wallpaper_file(self):
        fill, line = self.draw("off").named("round")
        self.assertEqual(fill[1], (40, 40, 240, 160))
        self.assertAlmostEqual(fill[3], 56 / 255, delta=0.005)
        # 線は太さの半分だけ内側に引き、エリアの外へはみ出さない。
        self.assertEqual(line[1], (41.5, 41.5, 238.5, 158.5))
        self.assertAlmostEqual(line[3], 200 / 255, delta=0.005)
        self.assertEqual(line[4], 3)
        only, = self.draw("off", fill_enabled=False).named("round")
        self.assertEqual(only[4], 3)
        self.assertEqual(self.draw(
            "off", fill_enabled=False, border_enabled=False).named("round"), [])

    def test_still_corners_follow_the_setting(self):
        for corner, radius in ((None, 0), ("square", 0), ("round", 24)):
            fill, _line = self.draw("off", corner_shape=corner or "square").named("round")
            self.assertEqual(fill[5], radius, corner)

    def test_bent_frame_is_drawn_as_it_is(self):
        """L 字の枠は、へこんだ所を塗らない。"""
        edges = ((40, 40, 24, 9), (120, 40, 24, 9), (120, 100, 9, 9),
                 (240, 100, 24, 9), (240, 160, 24, 9), (40, 160, 24, 9))
        bent = [dict(ONE[0], edges=edges)]
        surface = self.draw("off", bent)
        self.assertEqual(surface.named("round"), [])
        shapes = [surface.named("shape")[0], surface.named("line")[0]]
        for mode in MODES:
            shapes.append(self.draw(mode, bent).named("shape")[0])
        for _kind, points, *_rest in shapes:
            mask = Image.new("1", (320, 200))
            ImageDraw.Draw(mask).polygon(
                [tuple(point) for point in points], fill=1)
            for inside in ((80, 70), (80, 130), (180, 130)):
                self.assertTrue(mask.getpixel(inside))
            self.assertFalse(mask.getpixel((180, 70)))

    def test_area_colour_reaches_the_look(self):
        for mode in MODES:
            red, blue = (
                self.draw(mode, [dict(ONE[0], color=color)]).named("shape")[0][2]
                for color in ("#ff0000", "#0000ff"))
            self.assertGreater(red[1][0], red[1][2])
            self.assertGreater(blue[1][2], blue[1][0])

    def test_defaults_match_the_still_wallpaper(self):
        self.assertEqual(AreaStyle.from_config(None), AreaStyle.from_config(
            {"area_opacity": 22, "border_opacity": 78.4, "border_width": 3}))
        self.assertIsNone(AreaStyle.from_config({"border_color": "?"}).border_color)

    def test_brushes_are_made_once_per_colour(self):
        for mode in MODES:
            scene = scene_of(mode)
            surface = FakeSurface()
            scene.set_areas(area_layer(ONE, scene.layout))
            scene.draw(surface)
            count = len(surface.brushes)
            for _ in range(5):
                scene.advance(1 / 60)
                scene.draw(surface)
            scene.set_areas(area_layer([dict(ONE[0], rect=(50, 50, 200, 150))], scene.layout))
            scene.draw(surface)
            self.assertEqual(len(surface.brushes), count)


class FoamLookTest(unittest.TestCase):
    """アイコンの位置から作ったエリアの泡が、丸く、設定どおりに描かれること。"""

    def scene(self, *icons, size=(640, 480), **config):
        layout = screens((0, 0, *size), animated_effect="bubble")
        self.groups = areas_from_positions([
            {"name": f"{x},{y}", "kind": "app", "x": x, "y": y, "cell": (76, 98),
             "rect": (x, y, x + 76, y + 85)} for x, y in icons or ((280, 200),)],
            layout.monitors, bubble_shape=config.get("bubble_shape", "round"))
        scene = EffectScene(layout, config, seed=1)
        scene.set_areas(area_layer(self.groups, layout, config))
        return scene

    def draw(self, scene, seconds=1.5, surface=None):
        """seconds だけ進めた 1 コマを描く。"""
        for _ in range(round(seconds / 0.05)):
            scene.advance(0.05)
        surface = surface or FakeSurface()
        surface.calls.clear()
        scene.draw(surface)
        self.assertEqual(surface.open_shapes, 0)
        return surface

    @staticmethod
    def ring(shape):
        """縁の帯の、外の線と中の線。"""
        cut = shape.index(None)
        return shape[:cut], shape[cut + 1:]

    def test_film_rim_and_lights_make_a_bubble(self):
        # 名前に掛かる光は出さず、名前の幅はフォントで変わるので、名前を消す。
        surface = self.draw(self.scene(name_enabled=False))
        film, rim, band, shine, glow = surface.named("shape")
        self.assertEqual(len(surface.named("spot")), 1)
        self.assertEqual(surface.named("line"), [])
        x, y = center(film[1])
        sizes = [math.dist(point, (x, y)) for point in film[1]]
        self.assertGreater(min(sizes), 0.85 * max(sizes))
        for ring, thick in ((rim, 3), (band, 1)):
            outer, inner = self.ring(ring[1])
            self.assertEqual(len(outer), len(inner))
            self.assertAlmostEqual(math.dist(outer[0], inner[0]), thick, delta=1)
        # 光は縁の中にある。
        for light in (shine, glow):
            self.assertTrue(all(
                math.dist(point, (x, y)) < max(sizes) for point in light[1]))

    def test_touched_bubble_leaves_only_drops_and_comes_back(self):
        scene = self.scene(name_enabled=False)
        surface = self.draw(scene)
        bubble, = self.groups[0]["bubbles"].bubbles
        self.assertFalse(scene.poke(5, 5))
        self.assertTrue(scene.poke(bubble.x, bubble.y))
        # 穴の広がる途中は、膜と縁の残りが見える。
        popping = self.draw(scene, 0.05, surface)
        self.assertEqual(len(popping.named("shape")), 2)
        sprayed = self.draw(scene, 0.25, surface)
        self.assertEqual(sprayed.named("shape"), [])
        self.assertGreater(len(sprayed.named("spot")), 10)
        self.assertEqual(self.draw(scene, 0.7, surface).named("spot"), [])
        self.assertEqual(len(self.draw(scene, 1.5, surface).named("shape")), 5)

    def test_touch_does_nothing_when_turned_off_or_invisible(self):
        for config in ({"click_effect": False},
                       {"fill_enabled": False, "border_enabled": False}):
            with self.subTest(config=config):
                scene = self.scene(**config)
                self.draw(scene)
                bubble, = self.groups[0]["bubbles"].bubbles
                self.assertFalse(scene.poke(bubble.x, bubble.y))

    def test_film_is_clear_in_the_middle(self):
        """中を見通せて、膜を斜めに見る縁ほど色が濃い。"""
        alphas = [color[3] for color in
                  self.draw(self.scene()).named("shape")[0][2]]
        self.assertLess(alphas[0], 0.1)
        self.assertEqual(alphas, sorted(alphas))
        self.assertGreater(alphas[-1], 4 * alphas[0])

    def test_settings_reach_the_bubble(self):
        def shapes(**config):
            return self.draw(self.scene(**config)).named("shape")

        weak, strong = (shapes(area_opacity=value)[0][2] for value in (11, 44))
        self.assertAlmostEqual(strong[0][3] / weak[0][3], 4, delta=0.1)
        self.assertEqual(len(shapes(fill_enabled=False)), 4)
        self.assertEqual(len(shapes(border_enabled=False)), 3)
        _film, rim, _shine, _glow = shapes(
            border_color="#ff0000", border_width=6, border_opacity=50)
        self.assertEqual(rim[2], ((1.0, 0.0, 0.0, 128 / 255),))
        outer, inner = self.ring(rim[1])
        self.assertAlmostEqual(math.dist(outer[0], inner[0]), 6, delta=1)

    def test_shape_setting_decides_the_number_of_bubbles(self):
        icons = [(40 + 76 * column, 100) for column in range(6)]
        for shape, least, most in (("round", 1, 1), ("each", 6, 6)):
            scene = self.scene(*icons, bubble_shape=shape)
            surface = self.draw(scene)
            count = sum(len(body.shape.shapes) for sim in scene.sims.values()
                        for body in sim.bodies)
            self.assertTrue(least <= count <= most)
            # 光は、置けない泡もある。膜と縁と虹の帯は必ず描く。
            self.assertTrue(3 * count <= len(surface.named("shape")) <= 5 * count)

    def test_bubbles_grow_and_their_shapes_are_let_go(self):
        scene, surface = self.scene(), FakeSurface()
        self.draw(scene, 0, surface)
        self.assertEqual(surface.named("shape"), [])
        wide = []
        for _ in range(30):
            self.draw(scene, 0.05, surface)
            self.assertLessEqual(len(surface.kept), 5)
            for film in surface.named("shape")[:1]:
                wide.append(max(x for x, _y in film[1]) - min(x for x, _y in film[1]))
        self.assertLess(wide[0], 0.8 * wide[-1])
        self.assertEqual(len(surface.kept), 5)
        scene.set_areas(area_layer([], scene.layout))
        self.draw(scene, 0, surface)
        self.assertEqual(surface.kept, [])

    def test_only_what_moved_is_made_again(self):
        """泡が多くても、1 コマに作り直す形の数を抑える。"""
        scene = self.scene(*(
            (76 * column, 98 * row) for column in range(20) for row in range(10)
            if (column + row) % 2), size=(1920, 1080), bubble_shape="each")
        surface = self.draw(scene, 2)
        made = []
        close = surface.closed_curve
        surface.closed_curve = lambda *args, **rest: (
            made.append(1), close(*args, **rest))[1]
        for _ in range(20):
            made.clear()
            self.draw(scene, 1 / 60, surface)
            self.assertLessEqual(len(made), 24 * 5)
            self.assertGreater(len(surface.named("shape")), 300)
        made.clear()
        scene.draw(surface)
        self.assertEqual(made, [])

    def test_bubbles_leave_the_screen_at_its_edge(self):
        surface = self.draw(self.scene((0, 0)))
        self.assertIn(("clip", (0, 0, 640, 480)), surface.calls)
        clips = len(surface.named("clip"))
        self.assertEqual(clips, len(surface.named("unclip")))
        self.assertLess(len(self.draw(self.scene()).named("clip")), clips)

    def test_name_is_written_inside_the_bubble(self):
        scene = self.scene((200, 200), (276, 200), (200, 298), (276, 298))
        (panel,) = panels_of(area_layer(self.groups, scene.layout))
        bubble, = panel.bubbles
        left, top, right, bottom = panel.title
        for corner in ((left, top), (right, top), (left, bottom), (right, bottom)):
            self.assertLess(math.dist(corner, (bubble.x, bubble.y)), bubble.radius)
        self.assertLess(bottom, 202)


class SceneTest(unittest.TestCase):
    def test_layers_are_drawn_back_to_front_on_every_monitor(self):
        two = screens((0, 0, 320, 200), (320, 0, 200, 200))
        scene = EffectScene(two)
        scene.set_pictures({
            scene.place_key(monitor): Picture.from_image(
                Image.new("RGB", (monitor.width, monitor.height), (255, 0, 51)))
            for monitor in two.monitors})
        scene.set_tiles("widgets", cut_tile(
            Image.new("RGBA", (5, 5), (1, 1, 1, 255)), 1, 1))
        scene.set_areas(AreaLayer(area_layer(ONE, two).panels, cut_tile(
            Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0)))
        surface = FakeSurface()
        scene.draw(surface)
        self.assertEqual(surface.calls[:6], [
            ("clip", (0, 0, 320, 200)), ("fill", (1.0, 0.0, 0.2, 1)), ("unclip",),
            ("clip", (320, 0, 200, 200)), ("fill", (1.0, 0.0, 0.2, 1)), ("unclip",),
        ])
        self.assertEqual({call[0] for call in surface.calls[6:-2]},
                         {"shape", "line", "spot"})
        self.assertEqual(surface.calls[-2:], [
            ("image", (0, 0, 9, 9), 1.0), ("image", (1, 1, 5, 5), 1.0)])

    def test_background_picture_is_kept_until_it_changes(self):
        scene = EffectScene(SMALL)
        key = scene.place_key(SMALL.monitors[0])
        photo = Picture.from_image(
            Image.linear_gradient("L").convert("RGB").resize((320, 200)))
        surface = FakeSurface()
        with patch.object(surface, "bitmap", wraps=surface.bitmap) as bitmap:
            for _ in range(3):
                scene.set_pictures({key: photo})
                scene.draw(surface)
            self.assertIn(("image", (0, 0, 320, 200)), surface.calls)
            self.assertEqual(bitmap.call_count, 1)
            scene.set_pictures({key: Picture(320, 200, color=(1, 2, 3))})
            self.assertEqual(len(surface.discarded), 1)

    def test_two_videos_and_an_untouched_monitor(self):
        layout = screens((0, 0, 320, 200), (320, 0, 200, 200), (520, 0, 200, 200),
                         monitors={"A": {"mode": "bubble", "background": "a.mp4"},
                                   "B": {"mode": "video", "background": "b.mp4"},
                                   "C": {"mode": "off"}})
        scene, surface = EffectScene(layout), FakeSurface()
        frames = [Picture(8, 4, data=bytearray(128)) for _ in range(3)]
        scene.set_live(("video", "a.mp4"), frames[0])
        scene.set_live(("video", "b.mp4"), frames[1])
        with patch.object(surface, "bitmap", wraps=surface.bitmap) as bitmap:
            scene.draw(surface)
            self.assertEqual(surface.named("cover"), [
                ("cover", (8, 4), (0, 0, 320, 200)), ("cover", (8, 4), (320, 0, 200, 200))])
            self.assertEqual(len(surface.named("clip")), 2)
            # 次のコマは、同じ画像の中身だけを替える。
            scene.set_live(("video", "b.mp4"), frames[2])
            scene.draw(surface)
            self.assertEqual(surface.named("update"), [("update", 8)])
            self.assertEqual(bitmap.call_count, 2)
        # 再生できなくなったモニターだけが、動かない背景に戻る。
        scene.set_live(("video", "b.mp4"), None)
        surface.calls.clear()
        scene.draw(surface)
        self.assertEqual(len(surface.named("cover")), 1)
        self.assertEqual(len(surface.named("fill")), 1)

    def test_still_areas_ask_for_frames_only_while_they_fade(self):
        scene = scene_of("off", {"animation_frames": 30})
        surface = FakeSurface()
        scene.set_areas(area_layer(ONE, scene.layout))
        self.assertFalse(scene.moving)
        scene.set_areas(area_layer(
            [dict(ONE[0], rect=(50, 50, 200, 150))], scene.layout))
        self.assertTrue(scene.moving)
        scene.advance(0.5)
        scene.draw(surface)
        self.assertEqual(len(surface.named("round")), 4)     # 消える物と現れる物
        for call in surface.named("round")[::2]:
            self.assertAlmostEqual(call[3], 28 / 255, delta=0.005)
        scene.advance(0.6)
        self.assertFalse(scene.moving)
        surface.calls.clear()
        scene.draw(surface)
        self.assertEqual(len(surface.named("round")), 2)
        same = area_layer([dict(ONE[0], rect=(50, 50, 200, 150))], scene.layout)
        scene.set_areas(same)
        self.assertFalse(scene.moving)

    def test_fade_can_be_turned_off(self):
        scene = scene_of("off", {"animation_enabled": False})
        for groups in (ONE, []):
            scene.set_areas(area_layer(groups, scene.layout))
            self.assertFalse(scene.moving)

    def test_effects_rest_when_there_is_nothing_to_move(self):
        scene = scene_of("bubble")
        self.assertFalse(scene.moving)
        scene.set_areas(area_layer(ONE, scene.layout))
        self.assertTrue(scene.moving)

    def test_pictures_are_remade_only_when_needed(self):
        scene = EffectScene(SMALL)
        tiles = cut_tile(Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0)
        scene.set_tiles("areas", tiles)
        surface = FakeSurface()
        with patch.object(surface, "bitmap", wraps=surface.bitmap) as bitmap:
            for _ in range(3):
                scene.draw(surface)
            scene.set_tiles("areas", tuple(tiles))       # 同じ絵
            scene.draw(surface)
            brushes = len(surface.brushes)
            self.assertEqual(bitmap.call_count, 1)
            surface.generation += 1                      # GPU の側の都合
            scene.draw(surface)
            self.assertEqual(bitmap.call_count, 2)
            self.assertEqual(len(surface.brushes), 2 * brushes)
            scene.set_tiles("areas", ())
            self.assertEqual(len(surface.discarded), 1)

    def test_every_frame_draws_a_new_outline(self):
        for mode in MODES:
            scene = scene_of(mode)
            scene.set_areas(area_layer(ONE, scene.layout))
            shapes = []
            for _ in range(3):
                surface = FakeSurface()
                scene.draw(surface)
                shapes.append(surface.named("shape")[0][1])
                scene.advance(0.1)
            self.assertEqual(len(set(shapes)), 3)

    def test_motion_goes_on_when_monitors_or_areas_change(self):
        two = screens((0, 0, 320, 200), (-640, 0, 640, 200), animated_effect="jelly")
        scene = scene_of("jelly")
        sim = scene.sims["jelly"]
        scene.set_areas(area_layer(ONE, scene.layout))
        scene.advance(0.05)
        body, modes = sim.bodies[0], list(sim.bodies[0].modes)
        scene.relayout(two)
        scene.set_areas(area_layer(ONE, two))
        self.assertIs(sim.bodies[0], body)
        self.assertEqual(body.modes, modes)
        self.assertAlmostEqual(sim.time, 0.05)
        self.assertEqual(body.shape.bounds, (640, 0, 960, 200))

    def test_a_new_monitor_on_the_left_does_not_shake_the_areas(self):
        """原点が動いて値が変わっても、主モニターから見て同じ所なら動いていない。"""
        def layer(layout):
            groups = areas_from_positions(
                [("a", "other", 21, 2), ("b", "other", 900, 500)], layout.monitors)
            return area_layer([*groups, {"name": "Grid", "items": ["x"]}], layout)
        wide = screens((0, 0, 1920, 1080), (-1920, 0, 1920, 1080))
        scene = EffectScene(FULL_HD, seed=1)
        sim = scene.sims["bubble"]
        scene.set_areas(layer(FULL_HD))
        for layout in (wide, FULL_HD):
            for _ in range(600):
                scene.advance(0.1)
            bodies = list(sim.bodies)
            before = [body.panel.rect for body in bodies]
            tile = scene._tiles["areas"][0]
            step = scene.layout.left - layout.left
            scene.relayout(layout)
            self.assertEqual([body.panel.rect[0] for body in bodies],
                             [rect[0] + step for rect in before])
            self.assertEqual(scene._tiles["areas"][0].left, tile.left + step)
            scene.set_areas(layer(layout))
            self.assertEqual(sim.bodies, bodies)
            for body in bodies:
                self.assertLess(max(map(abs, body.speeds)), 0.1)


class FramePacerTest(unittest.TestCase):
    def run_pacer(self, period, draw=0.002, frames=60, works=True):
        """更新の間隔が period 秒の画面で動かし、コマの間隔の一覧を返す。"""
        now = [0.0]

        def flush():
            if works:
                now[0] = (int(now[0] / period + 1e-6) + 1) * period
            return works

        def sleep(seconds):
            now[0] += seconds

        pacer = FramePacer(flush, lambda: now[0], sleep)
        times = []
        for _ in range(frames):
            now[0] += draw
            pacer.wait()
            times.append(now[0])
        return [b - a for a, b in zip(times, times[1:])]

    def test_follows_the_refresh_of_the_screen(self):
        for hertz, expected in ((60, 60), (75, 75), (120, 60), (144, 72), (240, 80)):
            with self.subTest(hertz=hertz):
                for gap in self.run_pacer(1 / hertz):
                    self.assertAlmostEqual(gap, 1 / expected, places=6)

    def test_sixty_a_second_without_the_compositor(self):
        for gap in self.run_pacer(1, works=False):
            self.assertAlmostEqual(gap, 1 / 60)

    def test_never_spins_when_the_wait_returns_at_once(self):
        for gap in self.run_pacer(1e-5, draw=0):
            self.assertGreater(gap, 0.0095)

    def test_a_late_frame_is_not_made_up_for(self):
        for gap in self.run_pacer(1, draw=0.05, works=False):
            self.assertAlmostEqual(gap, 0.05)


if __name__ == "__main__":
    unittest.main()
