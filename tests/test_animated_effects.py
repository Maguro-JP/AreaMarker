"""泡・ゼリーの 1 コマの組み立て（層・モニターの並び・コマの間隔）の試験。"""
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from areamarker import animated_effects as effects
from areamarker.animated_effects import (
    AreaLayer, EffectScene, FramePacer, LayerPainter, ScreenLayout,
    area_layer, cut_tiles, widget_area_rects, widget_tiles,
)
from areamarker.effect_look import AreaStyle
from areamarker.effect_sim import MODES
from areamarker.positions import areas_from_positions

FULL_HD = ScreenLayout.from_monitors([(0, 0, 1920, 1080)])
GROUPS = [
    {"name": "Apps", "color": "#336699", "items": ["Editor", "Browser"], "rect": (100, 100, 400, 500)},
    {"name": "Photos", "items": ["trip.jpg"], "rect": (1520, 580, 1820, 980)},
    {"name": "Tools", "items": ["Calc"]},
]


def bounds(tiles):
    return [(t.left, t.top, t.left + t.width, t.top + t.height) for t in tiles]


class LayoutTest(unittest.TestCase):
    def test_origin_is_the_corner_of_all_monitors(self):
        layout = ScreenLayout.from_monitors(
            [(0, 0, 1920, 1080), (-1280, -200, 1280, 1024)])
        self.assertEqual((layout.width, layout.height), (3200, 1280))
        self.assertEqual(layout.screens, ((1280, 200, 1920, 1080), (0, 0, 1280, 1024)))
        self.assertEqual(layout.primary, (1280, 200, 1920, 1080))

    def test_mirrored_monitor_counts_once_and_no_monitor_is_an_error(self):
        self.assertEqual(ScreenLayout.from_monitors([(0, 0, 800, 600)] * 2).screens,
                         ((0, 0, 800, 600),))
        with self.assertRaises(ValueError):
            ScreenLayout.from_monitors([(0, 0, 0, 0)])


class AreaLayerTest(unittest.TestCase):
    @staticmethod
    def panels(groups, layout, config=None):
        return {p.name: p for p in area_layer(groups, layout, config).panels}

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
        def title_of(*icons, screens=((0, 0, 1920, 1080),)):
            layout = ScreenLayout.from_monitors(screens)
            groups = areas_from_positions(
                [(f"{n}", "shortcut", *icon) for n, icon in enumerate(icons)])
            layer = area_layer(groups, layout)
            (left, top, right, bottom), = bounds(layer.tiles)
            for x, y in icons:
                self.assertFalse(left < x + 76 and right > x
                                 and top < y + 100 and bottom > y)
            x0, y0, x1, y1 = layer.panels[0].rect
            self.assertTrue(x0 <= left and right <= x1 and y0 <= top and bottom <= y1)
            return top
        self.assertGreater(title_of((21, 2), (21, 102), (21, 202)), 300)
        self.assertGreater(title_of((21, 0)), 100)
        self.assertLess(title_of((300, 300)), 300)
        # 上にもモニターがあり、余白だけがそちらへ掛かっている。
        self.assertGreater(title_of(
            (21, 1082), screens=((0, 0, 1920, 1080), (0, -1080, 1920, 1080))), 1100)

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
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-1280, 0, 1280, 1080)])
        panel, = area_layer([{"name": "A", "items": ["x"],
                              "rect": (1277, 0, 1401, 326)}], layout).panels
        self.assertEqual(panel.rect, (1280, 0, 1401, 326))
        self.assertEqual(panel.bounds, (1280, 0, 3200, 1080))

    def test_text_is_as_fine_as_the_screen(self):
        rect = (300, 200, 1100, 600)
        for height, least in ((1080, 14), (2160, 28)):
            layout = ScreenLayout.from_monitors([(0, 0, height * 16 // 9, height)])
            (_l, top, _r, bottom), = bounds(area_layer(
                [{"name": "Apps", "items": ["x"], "rect": rect}], layout).tiles)
            self.assertGreater(bottom - top, least)

    def test_several_monitors(self):
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-1280, 0, 1280, 2160)])
        panels = self.panels([
            {"name": "Left", "items": ["x"], "rect": (50, 1500, 350, 1700)},
            {"name": "Both", "items": ["x"], "rect": (1200, 100, 1400, 300)},
            {"name": "Grid", "items": ["x"]},
        ], layout)
        # rect は仮想画面の座標のまま、格子のエリアは主モニター（右）の中。
        self.assertEqual(panels["Left"].rect, (50, 1500, 350, 1700))
        self.assertEqual(panels["Left"].bounds, (0, 0, 1280, 2160))
        self.assertEqual(panels["Both"].bounds, (0, 0, 3200, 2160))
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

    def test_a_layer_is_cut_at_the_edges_of_the_monitors(self):
        two = ScreenLayout.from_monitors([(0, 0, 100, 100), (100, 0, 100, 100)])
        tiles = cut_tiles(Image.new("RGBA", (120, 20), (9, 9, 9, 255)), 40, 10, two)
        self.assertEqual(bounds(tiles), [(40, 10, 100, 30), (100, 10, 160, 30)])
        self.assertEqual(cut_tiles(Image.new("RGBA", (50, 50)), 0, 0, two), ())


class WidgetLayerTest(unittest.TestCase):
    def test_drawn_on_the_primary_monitor_in_its_own_pixels(self):
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-800, 0, 800, 600)])
        groups = [
            {"name": "Here", "items": ["x"], "rect": (900, 100, 1200, 300)},
            {"name": "Elsewhere", "items": ["x"], "rect": (10, 10, 210, 210)},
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

    def bitmap(self, data, width, height, opaque=False):
        assert len(data) == width * height * 4
        return object()

    def discard(self, image):
        self.discarded.append(image)

    def push_clip(self, *rect):
        self.calls.append(("clip", rect))

    def pop_clip(self):
        self.calls.append(("unclip",))

    def fill(self, color):
        self.calls.append(("fill", color))

    def draw_bitmap(self, image, *rect):
        self.calls.append(("image", rect))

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

    def closed_curve(self, points):
        self.open_shapes += 1
        return tuple(points)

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
SMALL = ScreenLayout.from_monitors([(0, 0, 320, 200)])


class LookTest(unittest.TestCase):
    """設定が、体の描き方に届くこと。"""

    def draw(self, mode, groups=ONE, **config):
        scene = EffectScene(mode, SMALL, config, seed=1)
        scene.set_areas(area_layer(groups, SMALL, config))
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
            scene = EffectScene(mode, SMALL, seed=1)
            surface = FakeSurface()
            scene.set_areas(area_layer(ONE, SMALL))
            scene.draw(surface)
            count = len(surface.brushes)
            for _ in range(5):
                scene.advance(1 / 60)
                scene.draw(surface)
            scene.set_areas(area_layer([dict(ONE[0], rect=(50, 50, 200, 150))], SMALL))
            scene.draw(surface)
            self.assertEqual(len(surface.brushes), count)


class SceneTest(unittest.TestCase):
    def test_layers_are_drawn_back_to_front_on_every_monitor(self):
        two = ScreenLayout.from_monitors([(0, 0, 320, 200), (320, 0, 200, 200)])
        scene = EffectScene("bubble", two, {"background": (255, 0, 51)})
        scene.set_tiles("widgets", cut_tiles(
            Image.new("RGBA", (5, 5), (1, 1, 1, 255)), 1, 1, two))
        scene.set_areas(AreaLayer(area_layer(ONE, two).panels, cut_tiles(
            Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0, two)))
        surface = FakeSurface()
        scene.draw(surface)
        self.assertEqual(surface.calls[:6], [
            ("clip", (0, 0, 320, 200)), ("fill", (1.0, 0.0, 0.2, 1)), ("unclip",),
            ("clip", (320, 0, 200, 200)), ("fill", (1.0, 0.0, 0.2, 1)), ("unclip",),
        ])
        self.assertEqual({call[0] for call in surface.calls[6:-2]},
                         {"shape", "line", "spot"})
        self.assertEqual(surface.calls[-2:], [
            ("image", (0, 0, 9, 9)), ("image", (1, 1, 5, 5))])

    def test_background_photo_is_loaded_once_and_not_scaled(self):
        photo = Image.linear_gradient("L").convert("RGB")
        with patch.object(effects._render, "backdrop",
                          wraps=effects._render.backdrop) as load:
            scene = EffectScene("jelly", SMALL, {"background_image": photo})
            for surface in (FakeSurface(), FakeSurface()):   # 面の作り直し
                scene.draw(surface)
                self.assertIn(("image", (0, 0, 320, 200)), surface.calls)
        self.assertEqual(load.call_count, 1)

    def test_pictures_are_remade_only_when_needed(self):
        scene = EffectScene("bubble", SMALL)
        tiles = cut_tiles(Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0, SMALL)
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
            scene = EffectScene(mode, SMALL, seed=1)
            scene.set_areas(area_layer(ONE, SMALL))
            shapes = []
            for _ in range(3):
                surface = FakeSurface()
                scene.draw(surface)
                shapes.append(surface.named("shape")[0][1])
                scene.advance(0.1)
            self.assertEqual(len(set(shapes)), 3)

    def test_motion_goes_on_when_monitors_or_areas_change(self):
        two = ScreenLayout.from_monitors([(0, 0, 320, 200), (-640, 0, 640, 200)])
        scene = EffectScene("jelly", SMALL)
        scene.set_areas(area_layer(ONE, SMALL))
        scene.advance(0.05)
        body, modes = scene.sim.bodies[0], list(scene.sim.bodies[0].modes)
        scene.relayout(two)
        scene.set_areas(area_layer([dict(ONE[0], rect=(680, 40, 880, 160))], two))
        self.assertIs(scene.sim.bodies[0], body)
        self.assertEqual(body.modes, modes)
        self.assertAlmostEqual(scene.sim.time, 0.05)
        self.assertEqual(body.shape.bounds, (640, 0, 960, 200))


    def test_a_new_monitor_on_the_left_does_not_shake_the_areas(self):
        """原点が動いて値が変わっても、主モニターから見て同じ所なら動いていない。"""
        def layer(shift, layout):
            groups = areas_from_positions(
                [("a", "other", 21 + shift, 2), ("b", "other", 900 + shift, 500)])
            return area_layer([*groups, {"name": "Grid", "items": ["x"]}], layout)
        wide = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)])
        scene = EffectScene("jelly", FULL_HD, seed=1)
        scene.set_areas(layer(0, FULL_HD))
        for layout, shift in ((wide, 1920), (FULL_HD, 0)):
            for _ in range(600):
                scene.advance(0.1)
            bodies = list(scene.sim.bodies)
            before = [body.panel.rect for body in bodies]
            tile = scene._tiles["areas"][0]
            step = layout.primary[0] - scene.layout.primary[0]
            scene.relayout(layout)
            self.assertEqual([body.panel.rect[0] for body in bodies],
                             [rect[0] + step for rect in before])
            self.assertEqual(scene._tiles["areas"][0].left, tile.left + step)
            scene.set_areas(layer(shift, layout))
            self.assertEqual(scene.sim.bodies, bodies)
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
