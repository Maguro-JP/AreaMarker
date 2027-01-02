"""d2d.py が COM の表の正しい番号を、正しい形の値で呼ぶことの試験。

本物の Direct2D の代わりに、番号ごとに呼ばれたことを記録する表を渡す。
見た目そのものは Windows でしか確かめられない。
"""
import ctypes
import unittest
from ctypes import POINTER, c_float, c_int32, c_uint32, c_void_p

from areamarker import d2d


class FakeCom:
    """番号ごとに関数を差し替えられる COM の物。"""

    def __init__(self, log, name, methods=None):
        table = (c_void_p * 60)()
        self._keep = [table]
        # 呼ばれない番号にも、空の番地が残らないよう何もしない関数を置く。
        prototypes = {index: (c_uint32, []) for index in range(60)}
        prototypes.update({
            index: (result, arguments)
            for index, (result, arguments, _call) in (methods or {}).items()})
        for index, (result, arguments) in prototypes.items():
            action = (methods or {}).get(index, (None, None, None))[2]

            def call(_this, *values, index=index, action=action):
                log.append((name, index))
                return action(*values) if action else 0
            function = d2d._PROTOTYPE(result, c_void_p, *arguments)(call)
            self._keep.append(function)
            table[index] = ctypes.cast(function, c_void_p).value
        self._pointer = c_void_p(ctypes.addressof(table))
        self.address = ctypes.addressof(self._pointer)


class SurfaceTest(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.end_results = []
        self.create_results = []
        self.kinds = []
        self.seen = {}

        def clip(rect, mode):
            r = rect.contents
            self.seen["clip"] = (r.left, r.top, r.right, r.bottom, mode)

        def clear(color):
            c = color.contents
            self.seen["clear"] = (c.r, c.g, c.b, c.a)

        # 形の描き口。閉じる結果は sink_results で変えられる。
        self.sink_results = []
        self.sink = FakeCom(self.log, "sink", {
            5: (None, [d2d.Point, c_uint32],
                lambda start, kind: self.seen.update(begin=(start.x, start.y, kind))),
            6: (None, [POINTER(d2d.Point), c_uint32],
                lambda ends, count: self.seen.update(
                    lines=[(ends[i].x, ends[i].y) for i in range(count)])),
            7: (None, [POINTER(d2d.Bezier), c_uint32],
                lambda _segments, count: self.seen.update(beziers=count)),
            8: (None, [c_uint32], lambda end: self.seen.update(end=end)),
            9: (c_int32, [],
                lambda: self.sink_results.pop(0) if self.sink_results else 0),
        })
        self.path = FakeCom(self.log, "path", {
            17: (c_int32, [POINTER(c_void_p)], self.hand_out(self.sink)),
        })
        self.image = FakeCom(self.log, "image", {
            10: (c_int32, [c_void_p, c_void_p, c_uint32],
                 lambda _area, data, pitch: self.seen.update(
                     copied=(ctypes.string_at(data, 16), pitch)) or 0),
        })

        def draw_bitmap(_image, area, opacity, mode, source):
            corners = [part and tuple(getattr(part[0], name) for name in (
                "left", "top", "right", "bottom")) for part in (area, source)]
            self.seen["drawn"] = (corners[0], opacity, mode, corners[1] or None)

        def rounded(shape, *_rest):
            s = shape.contents
            self.seen["rounded"] = (
                s.rect.left, s.rect.top, s.rect.right, s.rect.bottom,
                s.radius_x, s.radius_y)

        self.target = FakeCom(self.log, "target", {
            4: (c_int32, [d2d.SizeU, c_void_p, c_uint32, POINTER(d2d.BitmapProperties),
                          POINTER(c_void_p)], self.hand_out(self.image)),
            18: (None, [POINTER(d2d.RoundedRect), c_void_p, c_float, c_void_p],
                 rounded),
            19: (None, [POINTER(d2d.RoundedRect), c_void_p], rounded),
            26: (None, [c_void_p, POINTER(d2d.Rect), c_float, c_uint32,
                        POINTER(d2d.Rect)], draw_bitmap),
            30: (None, [c_void_p], None),
            45: (None, [POINTER(d2d.Rect), c_uint32], clip),
            46: (None, [], None),
            47: (None, [POINTER(d2d.Color)], clear),
            48: (None, [], None),
            49: (c_int32, [c_void_p, c_void_p],
                 lambda *_: self.end_results.pop(0) if self.end_results else 0),
        })

        def create_target(properties, window, out):
            p, w = properties.contents, window.contents
            self.kinds.append(p.type)
            self.seen["target"] = (
                p.dpi_x, p.dpi_y, w.hwnd, w.pixel_size.width, w.pixel_size.height,
                w.present_options)
            result = self.create_results.pop(0) if self.create_results else 0
            out[0] = self.target.address if result >= 0 else None
            return result

        self.factory = FakeCom(self.log, "factory", {
            10: (c_int32, [POINTER(c_void_p)], self.hand_out(self.path)),
            14: (c_int32, [POINTER(d2d.RenderTargetProperties),
                           POINTER(d2d.HwndRenderTargetProperties), POINTER(c_void_p)],
                 create_target),
        })

        class Library:
            @staticmethod
            def D2D1CreateFactory(_type, _iid, _options, out):
                out._obj.value = self.factory.address
                return 0
        self.library = Library
        self.library.D2D1CreateFactory = _Function(self.library.D2D1CreateFactory)

    @staticmethod
    def hand_out(thing):
        """作った物を、最後の引数の置き場所へ渡す関数。"""
        def create(*args):
            args[-1][0] = thing.address
            return 0
        return create

    def surface(self):
        return d2d.Surface(1234, 640, 360, _library=self.library)

    def released(self, name):
        return self.log.count((name, 2))

    def test_surface_is_in_real_pixels_and_never_waits(self):
        self.surface()
        self.assertEqual(self.seen["target"], (96, 96, 1234, 640, 360, 2))

    def test_clip_and_fill(self):
        surface = self.surface()
        del self.log[:]
        surface.push_clip(10, 20, 30, 40)
        surface.fill((0.5, 0.25, 0, 1))
        surface.pop_clip()
        self.assertEqual([index for _name, index in self.log], [30, 45, 47, 46])
        self.assertEqual(self.seen["clip"], (10, 20, 40, 60, 1))
        self.assertEqual(self.seen["clear"], (0.5, 0.25, 0, 1))

    def test_surface_is_remade_when_the_gpu_side_changed(self):
        surface = self.surface()
        self.end_results = [ctypes.c_int32(d2d.RECREATE_TARGET).value]
        surface.begin()
        self.assertFalse(surface.end())
        self.assertEqual((surface.generation, self.released("target")), (2, 1))
        surface.begin()
        self.assertTrue(surface.end())

    def test_shape_is_begun_closed_and_its_sink_let_go(self):
        """毎コマ作る物なので、描き口も形も 1 つ残らず手放す。"""
        surface = self.surface()
        del self.log[:]
        shape = surface.closed_curve([(1, 2), (5, 2), (5, 6), (1, 6)])
        self.assertEqual(self.log, [
            ("factory", 10), ("path", 17),
            ("sink", 5), ("sink", 7), ("sink", 8), ("sink", 9), ("sink", 2)])
        self.assertEqual(self.seen["begin"], (1, 2, 0))
        self.assertEqual((self.seen["beziers"], self.seen["end"]), (4, 1))
        surface.release_shape(shape)
        self.assertEqual(self.released("path"), 1)

    def test_sharp_shape_is_made_of_straight_lines(self):
        self.surface().closed_curve([(1, 2), (5, 2), (5, 6), (1, 6)], sharp=True)
        self.assertEqual(self.seen["begin"], (1, 2, 0))
        self.assertEqual(self.seen["lines"], [(5, 2), (5, 6), (1, 6)])
        self.assertNotIn("beziers", self.seen)

    def test_kept_ring_is_two_figures_and_goes_with_the_surface(self):
        """次のコマでも使う形。面が作り直されるか、要らなくなれば手放す。"""
        surface = self.surface()
        square = [(1, 2), (9, 2), (9, 8), (1, 8)]
        del self.log[:]
        ring = surface.closed_curve(square, [(3, 4), (6, 4), (6, 6)], keep=True)
        self.assertEqual([index for name, index in self.log if name == "sink"],
                         [5, 7, 8, 5, 7, 8, 9, 2])
        self.assertEqual(self.seen["begin"], (3, 4, 0))
        self.assertEqual(self.released("path"), 0)
        surface.discard(ring)
        surface.discard(ring)
        self.assertEqual(self.released("path"), 1)
        surface.closed_curve(square, keep=True)
        surface.close()
        self.assertEqual(self.released("path"), 2)

    def test_shape_that_cannot_be_made_leaves_nothing(self):
        surface = self.surface()
        self.sink_results = [-1]
        with self.assertRaises(d2d.D2DError):
            surface.closed_curve([(1, 2), (5, 2), (5, 6)])
        self.assertEqual((self.released("sink"), self.released("path")), (1, 1))

    def test_brush_is_placed_with_a_matrix(self):
        def place(matrix):
            m = matrix.contents
            self.seen["brush"] = (m.a, m.d, m.e, m.f)

        brush = FakeCom(self.log, "brush", {
            5: (None, [POINTER(d2d.Matrix)], place)})
        d2d.Surface.place_brush(
            c_void_p(brush.address), d2d.Matrix(2, 0, 0, 3, 40, 50))
        self.assertIn(("brush", 5), self.log)
        self.assertEqual(self.seen["brush"], (2, 3, 40, 50))

    def test_each_image_is_let_go_exactly_once(self):
        surface = self.surface()
        old = surface.bitmap(bytes(16), 2, 2)
        surface.discard(old)
        self.assertEqual(self.released("image"), 1)
        surface.discard(old)
        self.assertEqual(self.released("image"), 1)
        surface.bitmap(bytes(16), 2, 2)
        surface.close()
        self.assertEqual(self.released("image"), 2)

    def test_video_frame_replaces_the_pixels_and_covers_the_area(self):
        surface = self.surface()
        image = surface.bitmap(bytearray(16), 2, 2, opaque=True)
        surface.update_bitmap(image, bytearray(range(16)), 2)
        self.assertEqual(self.seen["copied"], (bytes(range(16)), 8))
        # 正方形の絵を横長の場所へ。上下を同じだけ切り落とす。
        surface.draw_cover(image, (2, 2), 10, 20, 40, 20)
        self.assertEqual(self.seen["drawn"],
                         ((10, 20, 50, 40), 1.0, 1, (0, 0.5, 2, 1.5)))

    def test_picture_is_drawn_as_it_is_with_an_opacity(self):
        surface = self.surface()
        image = surface.bitmap(bytes(16), 2, 2)
        surface.draw_bitmap(image, 3, 4, 2, 2, 0.5)
        self.assertEqual(self.seen["drawn"], ((3, 4, 5, 6), 0.5, 0, None))

    def test_rounded_rect_is_filled_or_outlined(self):
        surface = self.surface()
        for width, index in ((None, 19), (3, 18)):
            surface.rounded_rect((1, 2, 30, 40), 6, None, width)
            self.assertEqual(self.log[-1], ("target", index))
            self.assertEqual(self.seen["rounded"], (1, 2, 30, 40, 6, 6))

    def test_other_failures_carry_the_code(self):
        surface = self.surface()
        self.end_results = [-2147467259]
        surface.begin()
        with self.assertRaises(d2d.D2DError) as caught:
            surface.end()
        self.assertEqual(caught.exception.code, 0x80004005)

    def test_falls_back_to_the_cpu_and_cleans_up_when_nothing_works(self):
        self.create_results = [-1]
        self.surface().close()
        self.assertEqual(self.kinds, [0, 1])
        self.assertEqual(self.released("factory"), 1)
        self.create_results = [-1, -1]
        with self.assertRaises(d2d.D2DError):
            self.surface()
        self.assertEqual(self.released("factory"), 2)

    def test_structures_have_the_size_windows_expects(self):
        for structure, size in (
                (d2d.RenderTargetProperties, 28), (d2d.BitmapProperties, 16),
                (d2d.GradientStop, 20), (d2d.RadialGradient, 24), (d2d.Matrix, 24),
                (d2d.Bezier, 24), (d2d.Ellipse, 16),
                (d2d.RoundedRect, 24), (d2d.GUID, 16)):
            self.assertEqual(ctypes.sizeof(structure), size, structure.__name__)
        if ctypes.sizeof(c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(d2d.HwndRenderTargetProperties), 24)
        self.assertEqual(ctypes.sizeof(c_float), 4)


class _Function:
    """argtypes と restype を書き込める関数の代わり。"""

    def __init__(self, call):
        self._call = call

    def __call__(self, *args):
        return self._call(*args)


class SmoothCurveTest(unittest.TestCase):
    def test_passes_every_point_and_closes(self):
        points = [(0, 0), (4, 0), (4, 4), (0, 4)]
        ends = [(s.p3.x, s.p3.y) for s in d2d.smooth_segments(points)]
        self.assertEqual(ends, points[1:] + points[:1])
        # 角の前後の点を結ぶ向きに、辺の 1/6 だけ出た所が曲げ具合を決める。
        first = d2d.smooth_segments(points)[0]
        self.assertAlmostEqual(first.p1.x, 4 / 6, places=5)
        self.assertAlmostEqual(first.p1.y, -4 / 6, places=5)
        self.assertAlmostEqual(first.p2.x, 4 - 4 / 6, places=5)
        self.assertAlmostEqual(first.p2.y, -4 / 6, places=5)
        with self.assertRaises(ValueError):
            d2d.smooth_segments(points[:2])


if __name__ == "__main__":
    unittest.main()
