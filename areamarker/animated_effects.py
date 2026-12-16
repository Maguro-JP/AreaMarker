"""Deterministic bounded rendering for live wallpaper effects."""
import math
import random

from PIL import Image, ImageDraw

_PALETTES = ((97, 213, 250), (173, 130, 249), (92, 249, 204),
             (255, 157, 171), (120, 176, 255), (246, 202, 141))
_TAU = 2 * math.pi


class AnimatedEffect:
    """Render an RGBA frame at a monotonic elapsed time, independent of FPS."""

    MODES = ("bubble", "jelly")
    MAX_WORK_PIXELS = 960 * 540
    MAX_WORK_EDGE = 1280

    def __init__(self, mode, size, seed=0):
        if mode not in self.MODES:
            raise ValueError(f"Unknown animated effect: {mode!r}")
        width, height = size
        if not all(isinstance(v, int) and v > 0 for v in size):
            raise ValueError("Effect size must contain two positive integers")
        self.mode = mode
        self.size = width, height
        scale = min(1, math.sqrt(self.MAX_WORK_PIXELS / (width * height)),
                    self.MAX_WORK_EDGE / max(width, height))
        self.work_size = max(1, int(width * scale)), max(1, int(height * scale))
        rng = random.Random(seed)
        self._phases = tuple(rng.uniform(0, _TAU) for _ in _PALETTES)
        self._angles = tuple((math.cos(i * _TAU / 32), math.sin(i * _TAU / 32))
                             for i in range(32))

    def render(self, elapsed_seconds, *, native=True):
        """Return native-sized RGBA, or bounded buffer for native UI scaling.

        Bodies are written in painter order with replacement (not blend).
        The optional native expansion uses nearest ownership, so RGB is never
        interpolated between different bodies, even at a contact boundary.
        """
        if not math.isfinite(elapsed_seconds):
            raise ValueError("Effect time must be finite")
        t = max(0, elapsed_seconds)
        w, h = self.work_size
        frame = Image.new("RGBA", self.work_size)
        draw = ImageDraw.Draw(frame)
        span = min(w, h)
        for index, (color, phase) in enumerate(zip(_PALETTES, self._phases)):
            cx = w * (0.18 + (index % 3) * 0.32) + span * 0.12 * math.sin(t * .60 + phase)
            cy = h * (0.30 + (index // 3) * 0.40) + span * 0.12 * math.sin(t * .83 + phase)
            radius = span * (.087 + (index % 3) * .009)
            squash = .09 * math.sin(t * 1.7 + phase)
            if self.mode == "bubble":
                rx, ry = radius * (1 + squash), radius * (1 - squash)
                bounds = cx - rx, cy - ry, cx + rx, cy + ry
                edge = max(1, round(radius * .05))
                draw.ellipse(bounds, fill=(*color, 48), outline=(*color, 226), width=edge)
                if radius >= 5:
                    draw.arc(bounds, 205, 277, fill=(249, 254, 255, 235), width=edge)
                    draw.ellipse((cx-rx*.53, cy-ry*.56, cx-rx*.40, cy-ry*.43),
                                 fill=(255, 255, 255, 208))
            else:
                # Harmonics retain a single closed outline without state drift.
                wave = math.sin(t * 2.1 + phase)
                roll = math.cos(t * 1.35 + phase)
                points = []
                for x, y in self._angles:
                    radius_factor = 1 + .13 * wave * (x*x-y*y) + .07 * roll * y
                    points.append((cx + radius * x * radius_factor * (1 + squash),
                                   cy + radius * y * radius_factor * (1 - squash)))
                draw.polygon(points, fill=(*color, 202), outline=(*color, 255),
                             width=max(1, round(radius * .05)))
                if radius >= 5:
                    shine = (cx-radius*.45, cy-radius*.45,
                             cx+radius*.20, cy-radius*.17)
                    draw.ellipse(shine, fill=tuple((v + 510) // 3 for v in color) + (222,))
        return frame.resize(self.size, Image.Resampling.NEAREST) if native and frame.size != self.size else frame
