"""Direct2D で窓へ直接描くための、最小限の呼び出し口（ctypes だけで書く）。

Direct2D は Windows に最初から入っている描画の部品で、GPU があれば GPU で、
無ければ CPU で描く。ここには「窓を覆う面を作る」「図形・画像を描く」「面を
作り直す」だけを置き、何を描くか（泡・ゼリーの見た目）は effect_look に置く。

- 使う関数は COM の表（vtable）の番号で呼ぶ。番号は d2d1.h の宣言の順で、
  Windows の版が変わっても変わらない（COM の約束）。
- どの関数も、面を作ったスレッドからだけ呼ぶ。
- import は Windows 以外でもできる（構造体の大きさと番号の試験のため）。
"""
from __future__ import annotations

import ctypes
import uuid
from array import array
from ctypes import POINTER, Structure, byref, c_float, c_uint32, c_void_p

_PROTOTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_HRESULT = ctypes.c_int32

# EndDraw がこれを返したら、GPU の側が変わったので面を作り直す。
RECREATE_TARGET = 0x8899000C

_FORMAT_BGRA = 87                 # DXGI_FORMAT_B8G8R8A8_UNORM
_ALPHA_PREMULTIPLIED = 1
_ALPHA_IGNORE = 3
_TARGET_DEFAULT = 0               # GPU（無ければ自動で CPU）
_TARGET_SOFTWARE = 1
_PRESENT_IMMEDIATELY = 2          # 待たずに渡す。間隔は呼ぶ側が決める
_NEAREST = 0
_LINEAR = 1
_ALIASED = 1                      # 切り抜きの縁をぼかさない


class GUID(Structure):
    _fields_ = [("data1", c_uint32), ("data2", ctypes.c_uint16),
                ("data3", ctypes.c_uint16), ("data4", ctypes.c_uint8 * 8)]

    @classmethod
    def parse(cls, text) -> "GUID":
        """「06152247-6F50-…」の形の文字列から作る。"""
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


IID_ID2D1Factory = GUID.parse("06152247-6F50-465A-9245-118BFD3B6007")


class PixelFormat(Structure):
    _fields_ = [("format", c_uint32), ("alpha_mode", c_uint32)]


class SizeU(Structure):
    _fields_ = [("width", c_uint32), ("height", c_uint32)]


class RenderTargetProperties(Structure):
    _fields_ = [("type", c_uint32), ("pixel_format", PixelFormat),
                ("dpi_x", c_float), ("dpi_y", c_float),
                ("usage", c_uint32), ("min_level", c_uint32)]


class HwndRenderTargetProperties(Structure):
    _fields_ = [("hwnd", c_void_p), ("pixel_size", SizeU),
                ("present_options", c_uint32)]


class BitmapProperties(Structure):
    _fields_ = [("pixel_format", PixelFormat),
                ("dpi_x", c_float), ("dpi_y", c_float)]


class Color(Structure):
    _fields_ = [("r", c_float), ("g", c_float), ("b", c_float), ("a", c_float)]


class Point(Structure):
    _fields_ = [("x", c_float), ("y", c_float)]


class Rect(Structure):
    _fields_ = [("left", c_float), ("top", c_float),
                ("right", c_float), ("bottom", c_float)]


class Ellipse(Structure):
    _fields_ = [("center", Point), ("radius_x", c_float), ("radius_y", c_float)]


class RoundedRect(Structure):
    _fields_ = [("rect", Rect), ("radius_x", c_float), ("radius_y", c_float)]


class GradientStop(Structure):
    _fields_ = [("position", c_float), ("color", Color)]


class LinearGradient(Structure):
    _fields_ = [("start", Point), ("end", Point)]


class RadialGradient(Structure):
    _fields_ = [("center", Point), ("origin_offset", Point),
                ("radius_x", c_float), ("radius_y", c_float)]


class Matrix(Structure):
    """x' = x*a + y*c + e、y' = x*b + y*d + f。"""

    _fields_ = [(name, c_float) for name in "abcdef"]


class Bezier(Structure):
    _fields_ = [("p1", Point), ("p2", Point), ("p3", Point)]


# 関数の番号。IUnknown は 0〜2、ID2D1Resource の GetFactory が 3。
_RELEASE = 2
_FACTORY_CREATE_PATH = 10
_FACTORY_CREATE_HWND_TARGET = 14
_BRUSH_SET_OPACITY = 4
_BRUSH_SET_TRANSFORM = 5
_BITMAP_COPY_FROM_MEMORY = 10
_PATH_OPEN = 17
_SINK_BEGIN_FIGURE = 5
_SINK_ADD_LINES = 6
_SINK_ADD_BEZIERS = 7
_SINK_END_FIGURE = 8
_SINK_CLOSE = 9
_RT_CREATE_BITMAP = 4
_RT_CREATE_SOLID_BRUSH = 8
_RT_CREATE_STOPS = 9
_RT_CREATE_LINEAR_BRUSH = 10
_RT_CREATE_RADIAL_BRUSH = 11
_RT_DRAW_ROUNDED_RECT = 18
_RT_FILL_ROUNDED_RECT = 19
_RT_FILL_ELLIPSE = 21
_RT_DRAW_GEOMETRY = 22
_RT_FILL_GEOMETRY = 23
_RT_DRAW_BITMAP = 26
_RT_SET_TRANSFORM = 30
_RT_PUSH_CLIP = 45
_RT_POP_CLIP = 46
_RT_CLEAR = 47
_RT_BEGIN_DRAW = 48
_RT_END_DRAW = 49
_RT_MAX_BITMAP_SIZE = 55
_RT_RESIZE = 58

IDENTITY = Matrix(1, 0, 0, 1, 0, 0)


class D2DError(OSError):
    """Direct2D の呼び出しの失敗。code は HRESULT（符号なし）。"""

    def __init__(self, what, hresult):
        self.code = hresult & 0xFFFFFFFF
        super().__init__(f"{what}（エラー 0x{self.code:08X}）")


def _check(hresult, what):
    if hresult < 0:
        raise D2DError(what, hresult)


def _method(pointer, index, restype, *argtypes):
    """COM の物の index 番の関数を、呼べる形にして返す。"""
    table = ctypes.cast(pointer, POINTER(POINTER(c_void_p))).contents
    function = _PROTOTYPE(restype, c_void_p, *argtypes)(table[index])
    this = pointer.value
    return lambda *args: function(this, *args)


def _pixels(data):
    """画素の並びを、写しを作らずに渡せる形にする。"""
    if isinstance(data, bytes):
        return data
    return (ctypes.c_char * len(data)).from_buffer(data)


def _release(pointer) -> None:
    if pointer:
        _method(pointer, _RELEASE, c_uint32)()


class Surface:
    """窓 1 つを覆う、描画の面。

    begin() から end() までの間に図形を描く。作った筆・画像・形は面が覚えて
    いて、close() か面の作り直しでまとめて手放す。
    """

    def __init__(self, hwnd, width, height, _library=None):
        self.width, self.height = int(width), int(height)
        self.generation = 0        # 面を作り直すたびに 1 増える
        self._hwnd = hwnd
        self._factory = c_void_p()
        self._target = c_void_p()
        self._owned = {}           # 面と一緒に手放す物。鍵は id()
        library = _library if _library is not None else ctypes.WinDLL("d2d1")
        create = library.D2D1CreateFactory
        create.argtypes = [c_uint32, POINTER(GUID), c_void_p, POINTER(c_void_p)]
        create.restype = _HRESULT
        _check(create(0, byref(IID_ID2D1Factory), None, byref(self._factory)),
               "Direct2D を始められません")
        self._create_path = _method(
            self._factory, _FACTORY_CREATE_PATH, _HRESULT, POINTER(c_void_p))
        try:
            self._create_target()
        except OSError:
            self.close()
            raise

    # -- 面 ---------------------------------------------------------------

    def _create_target(self) -> None:
        create = _method(
            self._factory, _FACTORY_CREATE_HWND_TARGET, _HRESULT,
            POINTER(RenderTargetProperties), POINTER(HwndRenderTargetProperties),
            POINTER(c_void_p))
        window = HwndRenderTargetProperties(
            self._hwnd, SizeU(self.width, self.height), _PRESENT_IMMEDIATELY)
        result = 0
        # GPU の側が壊れているときは、CPU で描く面に切り替える。
        for kind in (_TARGET_DEFAULT, _TARGET_SOFTWARE):
            # dpi を 96 に固定し、座標の 1 を画面の 1 画素にそろえる。
            properties = RenderTargetProperties(
                kind, PixelFormat(_FORMAT_BGRA, _ALPHA_IGNORE), 96, 96, 0, 0)
            result = create(byref(properties), byref(window), byref(self._target))
            if result >= 0:
                break
        _check(result, "描画の面を作れません")
        self.generation += 1
        target = self._target
        self._begin = _method(target, _RT_BEGIN_DRAW, None)
        self._end = _method(target, _RT_END_DRAW, _HRESULT, c_void_p, c_void_p)
        self._clear = _method(target, _RT_CLEAR, None, POINTER(Color))
        self._push_clip = _method(
            target, _RT_PUSH_CLIP, None, POINTER(Rect), c_uint32)
        self._pop_clip = _method(target, _RT_POP_CLIP, None)
        self._set_transform = _method(target, _RT_SET_TRANSFORM, None, POINTER(Matrix))
        self._fill_ellipse = _method(
            target, _RT_FILL_ELLIPSE, None, POINTER(Ellipse), c_void_p)
        self._draw_rounded = _method(
            target, _RT_DRAW_ROUNDED_RECT, None, POINTER(RoundedRect),
            c_void_p, c_float, c_void_p)
        self._fill_rounded = _method(
            target, _RT_FILL_ROUNDED_RECT, None, POINTER(RoundedRect), c_void_p)
        self._fill_geometry = _method(
            target, _RT_FILL_GEOMETRY, None, c_void_p, c_void_p, c_void_p)
        self._draw_geometry = _method(
            target, _RT_DRAW_GEOMETRY, None, c_void_p, c_void_p, c_float, c_void_p)
        self._draw_bitmap = _method(
            target, _RT_DRAW_BITMAP, None, c_void_p, POINTER(Rect), c_float,
            c_uint32, POINTER(Rect))

    def _drop_target(self) -> None:
        for pointer in reversed(self._owned.values()):
            _release(pointer)
        self._owned = {}
        _release(self._target)
        self._target = c_void_p()

    def recreate(self) -> None:
        """面を作り直す。作ってあった筆と画像は全て使えなくなる。

        作れずに例外を投げたあとは、この Surface を close() して捨てる。
        """
        self._drop_target()
        self._create_target()

    def resize(self, width, height) -> None:
        """窓の大きさが変わったときに、面の大きさを合わせる。"""
        width, height = int(width), int(height)
        if (width, height) == (self.width, self.height):
            return
        self.width, self.height = width, height
        self.recreate()

    def max_bitmap_size(self) -> int:
        """画像の 1 辺の上限（画素）。"""
        return _method(self._target, _RT_MAX_BITMAP_SIZE, c_uint32)()

    def close(self) -> None:
        self._drop_target()
        _release(self._factory)
        self._factory = c_void_p()

    # -- 筆・画像・形 -----------------------------------------------------

    def _keep(self, pointer):
        self._owned[id(pointer)] = pointer
        return pointer

    def solid_brush(self, color):
        brush = c_void_p()
        create = _method(self._target, _RT_CREATE_SOLID_BRUSH, _HRESULT,
                         POINTER(Color), c_void_p, POINTER(c_void_p))
        _check(create(byref(Color(*color)), None, byref(brush)), "筆を作れません")
        return self._keep(brush)

    def _stops(self, stops):
        collection = c_void_p()
        array = (GradientStop * len(stops))(
            *(GradientStop(position, Color(*color)) for position, color in stops))
        create = _method(self._target, _RT_CREATE_STOPS, _HRESULT,
                         POINTER(GradientStop), c_uint32, c_uint32, c_uint32,
                         POINTER(c_void_p))
        _check(create(array, len(stops), 0, 0, byref(collection)),
               "色の並びを作れません")
        return self._keep(collection)

    def radial_brush(self, stops, center=(0, 0), radius=(1, 1), offset=(0, 0)):
        """中心から外へ色が変わる筆。stops は (0〜1 の位置, RGBA) の並び。"""
        brush = c_void_p()
        create = _method(self._target, _RT_CREATE_RADIAL_BRUSH, _HRESULT,
                         POINTER(RadialGradient), c_void_p, c_void_p,
                         POINTER(c_void_p))
        shape = RadialGradient(Point(*center), Point(*offset), *radius)
        _check(create(byref(shape), None, self._stops(stops), byref(brush)),
               "筆を作れません")
        return self._keep(brush)

    def linear_brush(self, stops, start, end):
        """start から end へ色が変わる筆。"""
        brush = c_void_p()
        create = _method(self._target, _RT_CREATE_LINEAR_BRUSH, _HRESULT,
                         POINTER(LinearGradient), c_void_p, c_void_p,
                         POINTER(c_void_p))
        shape = LinearGradient(Point(*start), Point(*end))
        _check(create(byref(shape), None, self._stops(stops), byref(brush)),
               "筆を作れません")
        return self._keep(brush)

    @staticmethod
    def place_brush(brush, matrix) -> None:
        """筆の座標から面の座標への変換を決める。次に変えるまで効く。"""
        _method(brush, _BRUSH_SET_TRANSFORM, None, POINTER(Matrix))(byref(matrix))

    @staticmethod
    def fade_brush(brush, opacity) -> None:
        """筆の色に掛ける不透明度（0〜1）を決める。次に変えるまで効く。"""
        _method(brush, _BRUSH_SET_OPACITY, None, c_float)(opacity)

    def bitmap(self, data, width, height, opaque=False):
        """BGRA（アルファを乗算済み）のバイト列から、描ける画像を作る。"""
        if len(data) != width * height * 4:
            raise ValueError("画像の大きさとデータの長さが合いません")
        image = c_void_p()
        create = _method(self._target, _RT_CREATE_BITMAP, _HRESULT,
                         SizeU, c_void_p, c_uint32, POINTER(BitmapProperties),
                         POINTER(c_void_p))
        alpha = _ALPHA_IGNORE if opaque else _ALPHA_PREMULTIPLIED
        properties = BitmapProperties(PixelFormat(_FORMAT_BGRA, alpha), 96, 96)
        _check(create(SizeU(width, height), _pixels(data), width * 4, byref(properties),
                      byref(image)), "画像を描画の面へ渡せません")
        return self._keep(image)

    @staticmethod
    def update_bitmap(image, data, width) -> None:
        """bitmap() で作った画像の中身を、同じ大きさの別の絵に替える。"""
        copy = _method(image, _BITMAP_COPY_FROM_MEMORY, _HRESULT,
                       c_void_p, c_void_p, c_uint32)
        _check(copy(None, _pixels(data), width * 4), "画像を描画の面へ渡せません")

    def discard(self, pointer) -> None:
        """もう描かない筆・画像・形を、面より先に手放す。"""
        if self._owned.pop(id(pointer), None) is not None:
            _release(pointer)

    def closed_curve(self, points, hole=None, keep=False, sharp=False):
        """点の並びをなめらかにつないだ、閉じた形を作る。

        sharp なら、点の間をまっすぐな線でつなぎ、角を残す。

        hole を渡すと、その点をつないだ形を中からくり抜く。そのコマだけで
        使う形は release_shape() で手放す。次のコマでも使うなら keep を付けて
        面に覚えさせ、要らなくなったら discard() で手放す。
        """
        path = c_void_p()
        _check(self._create_path(byref(path)), "形を作れません")
        sink = c_void_p()
        try:
            _check(_method(path, _PATH_OPEN, _HRESULT, POINTER(c_void_p))(byref(sink)),
                   "形を作れません")
            begin = _method(sink, _SINK_BEGIN_FIGURE, None, Point, c_uint32)
            add = _method(sink, _SINK_ADD_LINES, None, POINTER(Point), c_uint32) \
                if sharp else _method(
                    sink, _SINK_ADD_BEZIERS, None, POINTER(Bezier), c_uint32)
            close = _method(sink, _SINK_END_FIGURE, None, c_uint32)
            # 塗り方の既定は、重なった所を抜く（D2D1_FILL_MODE_ALTERNATE）。
            for line in (points, hole):
                if line:
                    segments = (Point * (len(line) - 1))(*line[1:]) if sharp \
                        else smooth_segments(line)
                    begin(Point(*line[0]), 0)
                    add(segments, len(segments))
                    close(1)
            _check(_method(sink, _SINK_CLOSE, _HRESULT)(), "形を作れません")
        except OSError:
            _release(path)
            raise
        finally:
            _release(sink)
        return self._keep(path) if keep else path

    @staticmethod
    def release_shape(path) -> None:
        _release(path)

    # -- 描画 -------------------------------------------------------------

    def begin(self, clear=(0, 0, 0, 1)) -> None:
        self._begin()
        self._set_transform(byref(IDENTITY))
        self._clear(byref(Color(*clear)))

    def push_clip(self, left, top, width, height) -> None:
        """pop_clip() までの描画を、この矩形の中だけに限る。"""
        self._set_transform(byref(IDENTITY))
        self._push_clip(byref(Rect(left, top, left + width, top + height)),
                        _ALIASED)

    def pop_clip(self) -> None:
        self._pop_clip()

    def fill(self, color) -> None:
        """今の切り抜きの中（無ければ面の全体）を 1 色で塗る。"""
        self._clear(byref(Color(*color)))

    def end(self) -> bool:
        """描いた物を窓へ出す。False なら、面を作り直したので描き直す。"""
        result = self._end(None, None)
        if result & 0xFFFFFFFF == RECREATE_TARGET:
            self.recreate()
            return False
        _check(result, "窓へ描けません")
        return True

    def transform(self, matrix=IDENTITY) -> None:
        self._set_transform(byref(matrix))

    def fill_ellipse(self, ellipse, brush) -> None:
        self._fill_ellipse(byref(ellipse), brush)

    def fill_shape(self, path, brush) -> None:
        self._fill_geometry(path, brush, None)

    def draw_shape(self, path, brush, width) -> None:
        self._draw_geometry(path, brush, width, None)

    def rounded_rect(self, rect, radius, brush, width=None) -> None:
        """角の丸い矩形（左, 上, 右, 下）を塗る。width を渡すと線で描く。"""
        shape = RoundedRect(Rect(*rect), radius, radius)
        if width is None:
            self._fill_rounded(byref(shape), brush)
        else:
            self._draw_rounded(byref(shape), brush, width, None)

    def draw_bitmap(self, bitmap, left, top, width, height,
                    opacity=1.0) -> None:
        """画像を、拡大も縮小もせずに (left, top) へ描く。"""
        area = Rect(left, top, left + width, top + height)
        self._draw_bitmap(bitmap, byref(area), opacity, _NEAREST, None)

    def draw_cover(self, bitmap, size, left, top, width, height) -> None:
        """大きさ size の画像を、縦横比を保って矩形いっぱいに描く。

        はみ出す分は、両端から同じだけ切り落とす。
        """
        scale = max(width / size[0], height / size[1])
        x = (size[0] - width / scale) / 2
        y = (size[1] - height / scale) / 2
        self._draw_bitmap(
            bitmap, byref(Rect(left, top, left + width, top + height)), 1.0,
            _LINEAR, byref(Rect(x, y, size[0] - x, size[1] - y)))


def smooth_segments(points):
    """点を全て通る、なめらかな閉曲線をベジェ曲線の並びにして返す。"""
    count = len(points)
    if count < 3:
        raise ValueError("閉じた形には 3 つ以上の点が要ります")
    # 毎コマ、全てのエリアの輪郭で呼ぶ。構造体を 1 つずつ作らず、並びを
    # 数の列で組み立ててまとめて渡す。
    values = array("f")
    (bx, by), (sx, sy), (ex, ey) = points[-1], points[0], points[1]
    for index in range(count):
        ax, ay = points[(index + 2) % count]
        values.extend((
            sx + (ex - bx) / 6, sy + (ey - by) / 6,
            ex - (ax - sx) / 6, ey - (ay - sy) / 6, ex, ey))
        bx, by, sx, sy, ex, ey = sx, sy, ex, ey, ax, ay
    return (Bezier * count).from_buffer(values)
