"""泡・ゼリーの 1 コマの組み立て（層・モニターの並び・コマの間隔）の試験。"""
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

from areamarker import animated_effects as effects
from areamarker.animated_effects import (
    EffectScene, FramePacer, LayerPainter, ScreenLayout, area_tiles,
    cut_tiles, widget_area_rects, widget_tiles,
)
from areamarker.render import backdrop, render_wallpaper

FULL_HD = ScreenLayout.from_monitors([(0, 0, 1920, 1080)])
GROUPS = [
    {"name": "Apps", "items": ["Editor", "Browser"], "rect": (100, 100, 400, 500)},
    {"name": "Photos", "items": ["trip.jpg"], "rect": (1520, 580, 1820, 980)},
    {"name": "Tools", "items": ["Calc"]},
]


def put(canvas, tiles):
    """Tile を、描画の面と同じ計算（乗算済みの重ね合わせ）で canvas に置く。"""
    for tile in tiles:
        size = (tile.width, tile.height)
        blue, green, red, alpha = Image.frombytes("RGBA", size, tile.data).split()
        box = (tile.left, tile.top, tile.left + tile.width, tile.top + tile.height)
        behind = ImageChops.multiply(
            canvas.crop(box), Image.merge("RGB", [ImageChops.invert(alpha)] * 3))
        canvas.paste(ImageChops.add(
            behind, Image.merge("RGB", (red, green, blue))), box)
    return canvas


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
    def test_same_picture_as_the_still_wallpaper(self):
        gradient = Image.linear_gradient("L").resize((1920, 1080))
        photo = Image.merge("RGB", (gradient, ImageChops.invert(gradient), gradient))
        for config in ({}, {"background_image": photo, "area_opacity": 40}):
            with self.subTest(config=config):
                still = render_wallpaper(GROUPS, 1920, 1080, config)
                layered = put(backdrop(1920, 1080, config),
                              area_tiles(GROUPS, FULL_HD, config))
                difference = ImageChops.difference(still, layered).convert("L")
                counts = difference.histogram()
                # 塗りと枠は丸めの差だけ。文字の縁だけは、透明な層へ描いてから
                # 重ねるぶん少し違ってよい。
                # 縁の画素の数は、OS ごとに違うフォントの太さで変わる。
                self.assertLess(sum(counts[4:]), 0.002 * 1920 * 1080)
                self.assertLess(difference.getextrema()[1], 48)

    def test_an_area_stays_at_its_screen_position(self):
        for size in ((1366, 768), (1920, 1080), (3840, 2160)):
            layout = ScreenLayout.from_monitors([(0, 0, *size)])
            rect = (size[0] - 300, size[1] - 200, size[0] - 100, size[1] - 50)
            tiles = area_tiles([{"name": "A", "items": ["x"], "rect": rect}], layout)
            self.assertEqual(bounds(tiles), [(*rect[:2], rect[2] + 1, rect[3] + 1)])

    def test_several_monitors(self):
        layout = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (-1280, 0, 1280, 2160)])
        with patch.object(effects, "build_overlay_image",
                          wraps=effects.build_overlay_image) as build:
            tiles = area_tiles([
                {"name": "Left", "items": ["x"], "rect": (50, 1500, 350, 1700)},
                {"name": "Grid", "items": ["x"]},
            ], layout)
        boxes = bounds(tiles)
        # 格子のエリアは主モニター（右）の中、rect は仮想画面の座標のまま。
        self.assertIn((50, 1500, 351, 1701), boxes)
        grid = next(box for box in boxes if box[0] >= 1280)
        self.assertGreaterEqual(grid[0], 1280)
        self.assertLessEqual(grid[3], 1080)
        # 文字の大きさは、縦に長い仮想画面ではなく主モニターで決まる。
        for call in build.call_args_list:
            self.assertEqual(call.args[3]["title_size"], 1080 // 34)

    def test_default_colour_does_not_depend_on_the_monitor_count(self):
        groups = [{"name": "Grid", "items": ["x"]},
                  {"name": "Pinned", "items": ["x"], "rect": (10, 10, 210, 210)}]
        two = ScreenLayout.from_monitors([(0, 0, 1920, 1080), (1920, 0, 1920, 1080)])

        def border(tiles):
            canvas = put(Image.new("RGB", (3840, 1080)), tiles)
            return canvas.getpixel((11, 110))

        one = put(Image.new("RGB", (1920, 1080)), area_tiles(groups, FULL_HD))
        self.assertEqual(one.getpixel((11, 110)), border(area_tiles(groups, two)))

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
    """描かれた順を覚える、描画の面の代わり。"""

    def __init__(self):
        self.generation = 1
        self.calls = []
        self.discarded = []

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


class FakeLook:
    made = []

    def __init__(self, surface, sim, origin):
        self.surface, self.origin = surface, origin
        FakeLook.made.append(self)

    def draw(self, sim):
        self.surface.calls.append(("bodies", self.origin))


class SceneTest(unittest.TestCase):
    def setUp(self):
        FakeLook.made = []
        look = patch.object(effects, "EffectLook", FakeLook)
        look.start()
        self.addCleanup(look.stop)

    def test_layers_are_drawn_back_to_front_on_every_monitor(self):
        two = ScreenLayout.from_monitors([(0, 0, 320, 200), (320, 0, 200, 200)])
        scene = EffectScene("bubble", two, {"background": (255, 0, 51)})
        scene.set_tiles("widgets", cut_tiles(
            Image.new("RGBA", (5, 5), (1, 1, 1, 255)), 1, 1, two))
        scene.set_tiles("areas", cut_tiles(
            Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0, two))
        surface = FakeSurface()
        scene.draw(surface)
        self.assertEqual(surface.calls, [
            ("clip", (0, 0, 320, 200)), ("fill", (1.0, 0.0, 0.2, 1)),
            ("bodies", (0, 0)), ("unclip",),
            ("clip", (320, 0, 200, 200)), ("fill", (1.0, 0.0, 0.2, 1)),
            ("bodies", (320, 0)), ("unclip",),
            ("image", (0, 0, 9, 9)), ("image", (1, 1, 5, 5)),
        ])

    def test_background_photo_is_loaded_once_and_not_scaled(self):
        layout = ScreenLayout.from_monitors([(0, 0, 320, 200)])
        photo = Image.linear_gradient("L").convert("RGB")
        with patch.object(effects._render, "backdrop",
                          wraps=effects._render.backdrop) as load:
            scene = EffectScene("jelly", layout, {"background_image": photo})
            for surface in (FakeSurface(), FakeSurface()):   # 面の作り直し
                scene.draw(surface)
                self.assertIn(("image", (0, 0, 320, 200)), surface.calls)
        self.assertEqual(load.call_count, 1)

    def test_pictures_are_remade_only_when_needed(self):
        layout = ScreenLayout.from_monitors([(0, 0, 320, 200)])
        scene = EffectScene("bubble", layout)
        tiles = cut_tiles(Image.new("RGBA", (9, 9), (1, 1, 1, 255)), 0, 0, layout)
        scene.set_tiles("areas", tiles)
        surface = FakeSurface()
        with patch.object(surface, "bitmap", wraps=surface.bitmap) as bitmap:
            for _ in range(3):
                scene.draw(surface)
            scene.set_tiles("areas", tuple(tiles))       # 同じ絵
            scene.draw(surface)
            self.assertEqual(bitmap.call_count, 1)
            surface.generation += 1                      # GPU の側の都合
            scene.draw(surface)
            self.assertEqual((bitmap.call_count, len(FakeLook.made)), (2, 2))
            scene.set_tiles("areas", ())
            self.assertEqual(len(surface.discarded), 1)

    def test_motion_goes_on_when_monitors_or_areas_change(self):
        one = ScreenLayout.from_monitors([(0, 0, 320, 200)])
        two = ScreenLayout.from_monitors([(0, 0, 320, 200), (-640, 0, 640, 200)])
        scene = EffectScene("jelly", one)
        scene.advance(0.05)
        sim = scene.sims[0]
        scene.set_tiles("areas", ())
        scene.relayout(two)
        self.assertIs(scene.sims[0], sim)
        self.assertAlmostEqual(sim.time, 0.05)
        self.assertEqual([s.width for s in scene.sims], [320, 640])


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
