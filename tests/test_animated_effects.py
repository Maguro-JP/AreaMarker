"""Checks for deterministic animation and exclusive body colors."""
import math
import unittest

from areamarker.animated_effects import AnimatedEffect, _PALETTES


class AnimatedEffectTest(unittest.TestCase):
    def test_motion_and_repeatability(self):
        for mode in AnimatedEffect.MODES:
            effect = AnimatedEffect(mode, (320, 180), seed=71)
            before = effect.render(0)
            after = effect.render(.45)
            self.assertNotEqual(before.tobytes(), after.tobytes())
            self.assertEqual(before.tobytes(), effect.render(0).tobytes())
            self.assertEqual(after.tobytes(), AnimatedEffect(mode, (320, 180), 71).render(.45).tobytes())
            self.assertEqual(before.getpixel((0, 0)), (0, 0, 0, 0))
        self.assertNotEqual(AnimatedEffect("jelly", (320, 180)).render(0).tobytes(),
                            AnimatedEffect("bubble", (320, 180)).render(0).tobytes())

    def test_ownership_is_never_interpolated_even_when_upscaled(self):
        # A tall narrow canvas causes bodies within the same row to overlap
        # when their seeded phases bring two centers close.
        for mode in AnimatedEffect.MODES:
            effect = AnimatedEffect(mode, (351, 1801), seed=18)
            colors = {(0, 0, 0, 0)}
            if mode == "bubble":
                colors.update(((*rgb, a) for rgb in _PALETTES for a in (48, 226)))
                colors.update(((249, 254, 255, 235), (255, 255, 255, 208)))
            else:
                colors.update(((*rgb, a) for rgb in _PALETTES for a in (202, 255)))
                colors.update(tuple((v + 510)//3 for v in rgb)+(222,) for rgb in _PALETTES)
            self.assertLessEqual(set(effect.render(2.7).getdata()), colors)

    def test_bounds_and_invalid_inputs(self):
        effect = AnimatedEffect("bubble", (3840, 2160))
        self.assertEqual(effect.render(0, native=False).size, (960, 540))
        self.assertEqual(effect.render(0).size, (3840, 2160))
        for size in ((1, 1), (1, 10000), (10000, 1)):
            self.assertEqual(AnimatedEffect("jelly", size).render(0).size, size)
        with self.assertRaises(ValueError):
            AnimatedEffect("no", (100, 100))
        with self.assertRaises(ValueError):
            AnimatedEffect("bubble", (0, 1))
        with self.assertRaises(ValueError):
            effect.render(math.inf)
