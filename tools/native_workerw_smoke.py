"""Native WorkerW presentation smoke; run on an isolated Windows CI desktop."""
import ctypes
from ctypes import wintypes as w
import os
import threading
import time

from areamarker.livewall import LiveWallpaper, _user32


def main():
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise RuntimeError("Only run this smoke on an isolated Windows CI runner")
    user = _user32()
    if not user.FindWindowW("Progman", None):
        raise RuntimeError("BLOCKED: no interactive Explorer Progman")
    pixel = ctypes.windll.gdi32.GetPixel
    pixel.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
    pixel.restype = w.COLORREF
    for mode in ("bubble", "jelly"):
        wallpaper = LiveWallpaper(None, groups=[], config={"animated_effect": mode})
        result = wallpaper.start()
        if not result.ok:
            raise RuntimeError(f"{mode}: {result.message}")
        hwnd = wallpaper.hwnd
        errors, frames = [], set()
        if not hwnd or user.GetParent(hwnd) != wallpaper.workerw:
            wallpaper.stop()
            raise RuntimeError(f"{mode}: native child not attached to WorkerW")
        _, _, width, height = wallpaper.cover_rect()

        def observe():
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and len(frames) < 3:
                    time.sleep(0.11)
                    dc = user.GetDC(hwnd)
                    if not dc:
                        continue
                    try:
                        row = tuple(pixel(dc, width * x // 37, height * y // 23)
                                    for y in range(1, 23) for x in range(1, 37))
                    finally:
                        user.ReleaseDC(hwnd, dc)
                    colors = {x for x in row if x != 0xFFFFFFFF}
                    if len(colors) >= 3:
                        frames.add(row)
            except Exception as exc:
                errors.append(str(exc))
            finally:
                wallpaper._stop_event.set()  # only signal from foreign thread

        observer = threading.Thread(target=observe, daemon=True)
        observer.start()
        try:
            wallpaper.pump_messages()
        finally:
            wallpaper.stop()
        observer.join(timeout=4)
        if observer.is_alive() or errors or wallpaper._effect_error or len(frames) < 3:
            raise RuntimeError(f"{mode}: read {len(frames)} changing native frames; errors={errors}; effect={wallpaper._effect_error}")
        if user.IsWindow(hwnd):
            raise RuntimeError(f"{mode}: owned HWND survived stop")
        print(f"{mode}: WorkerW child, changing real GDI pixel samples, destroyed on stop", flush=True)


if __name__ == "__main__":
    main()
