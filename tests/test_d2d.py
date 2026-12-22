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

        self.target = FakeCom(self.log, "target", {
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
                (d2d.Bezier, 24), (d2d.Ellipse, 16), (d2d.GUID, 16)):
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
        with self.assertRaises(ValueError):
            d2d.smooth_segments(points[:2])


if __name__ == "__main__":
    unittest.main()
