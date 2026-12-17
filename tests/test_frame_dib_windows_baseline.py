import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import unittest
import ast, sys, threading, types
from unittest.mock import patch

@unittest.skipUnless(sys.platform == 'win32', 'requires native Windows GDI')
class FrameDibBaselineTest(unittest.TestCase):
    def test_draws_all_baseline_frames_into_memory_dc(self):
        from PIL import Image, ImageWin
        from areamarker import livewall as lw

        g = c.WinDLL('gdi32', use_last_error=True)
        def api(lib, name, ret, *args):
            f = getattr(lib, name)
            f.restype, f.argtypes = ret, args
            return f

        create_dc = api(g, 'CreateCompatibleDC', w.HDC, w.HDC)
        delete_dc = api(g, 'DeleteDC', w.BOOL, w.HDC)
        create_bitmap = api(g, 'CreateBitmap', w.HANDLE, c.c_int, c.c_int, w.UINT, w.UINT, c.c_void_p)
        select = api(g, 'SelectObject', w.HANDLE, w.HDC, w.HGDIOBJ)
        delete = api(g, 'DeleteObject', w.BOOL, w.HGDIOBJ)
        pixel = api(g, 'GetPixel', w.DWORD, w.HDC, c.c_int, c.c_int)

        owners = [getattr(lw, cls.name) for cls in
                  ast.parse(Path(lw.__file__).read_text(encoding='utf-8')).body
                  if isinstance(cls, ast.ClassDef) and
                  any(isinstance(m, ast.FunctionDef) and m.name == '_paint' for m in cls.body)]
        assert len(owners) == 1
        session = owners[0].__new__(owners[0])
        clock = [0.]
        session.__dict__.update(backend='frames', _frames=[
            Image.new('RGB', (64,64), (255,0,0)),
            Image.new('RGB', (64,64), (0,255,0))],
            _widget_layer=None, _widget_image=None, _started_at=0.,
            _plan=types.SimpleNamespace(interval=1.), _cache_lock=threading.Lock(),
            _stop_event=threading.Event(), _frame_dib_cache=None)
        real_dib = ImageWin.Dib
        alloc = []
        def dib(image):
            alloc.append(image.size)
            return real_dib(image)
        dc = create_dc(None)
        assert dc
        bmp = old = None
        calls = []
        def get(hwnd):
            calls.append(("get", hwnd))
            return dc
        def release(hwnd, handle):
            assert handle == dc
            calls.append(("release", hwnd))
            return 1
        try:
            bmp = create_bitmap(96, 96, 1, 32, None)
            assert bmp
            old = select(dc, bmp)
            assert old and old != c.c_void_p(-1).value
            with patch.object(ImageWin, 'Dib', side_effect=dib), patch.object(
                    lw, 'time', types.SimpleNamespace(monotonic=lambda: clock[0])), patch.object(
                    lw, '_user32', return_value=types.SimpleNamespace(GetDC=get, ReleaseDC=release)):
                for i in range(240):
                    session.hwnd = 1 if i < 120 else 2
                    clock[0] = i // 30 + 0.125
                    session._paint()
                    actual = pixel(dc, 20, 20)
                    want = (0x0000ff, 0x00ff00)[(i // 30) % 2]
                    assert actual == want, (i, hex(actual), hex(want))
                assert len(alloc) == 240, len(alloc)
                expected = [call for i in range(240) for call in
                            (("get", 1 if i < 120 else 2), ("release", 1 if i < 120 else 2))]
                assert calls == expected
            print(f'240 native pixel matches; {len(alloc)} native DIB creations')
        finally:
            if old and old != c.c_void_p(-1).value:
                select(dc, old)
            if bmp:
                delete(bmp)
            delete_dc(dc)
