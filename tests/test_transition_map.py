"""transition_map の試験: 核（photoframe）の演出名が描画側
（transitions）へ解決できることを確かめる。
"""

import unittest

from PIL import Image

from areamarker import photoframe, transition_map, transitions


class ResolveTest(unittest.TestCase):
    def test_every_core_name_resolves(self):
        for name in photoframe.TRANSITION_NAMES:
            with self.subTest(name=name):
                resolved = transition_map.resolve_render_name(name)
                if resolved is None:
                    self.assertEqual(name, "cut")
                    continue
                self.assertIn(resolved, transitions.AVAILABLE)
                # 描画側の解決でも受理されること
                self.assertEqual(
                    transitions.resolve_transition(resolved), resolved
                )

    def test_map_covers_exactly_the_core_vocabulary(self):
        self.assertEqual(
            set(transition_map.CORE_TO_RENDER),
            set(photoframe.TRANSITION_NAMES),
        )

    def test_pinned_pairs(self):
        self.assertIsNone(transition_map.resolve_render_name("cut"))
        self.assertEqual(
            transition_map.resolve_render_name("fadeout"), "fade_black"
        )
        self.assertEqual(
            transition_map.resolve_render_name("zoom"), "zoom_in"
        )
        self.assertEqual(transition_map.resolve_render_name("blur"), "fade")

    def test_same_names_pass_through(self):
        for name in (
            "fade",
            "slide_left",
            "slide_right",
            "slide_up",
            "slide_down",
            "wipe_left",
            "wipe_right",
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    transition_map.resolve_render_name(name), name
                )

    def test_unknown_name_raises(self):
        with self.assertRaises(ValueError):
            transition_map.resolve_render_name("spin")


class TransitionForTest(unittest.TestCase):
    def setUp(self):
        self.old = Image.new("RGB", (64, 48), (200, 30, 30))
        self.new = Image.new("RGB", (64, 48), (30, 30, 200))

    def test_cut_has_nothing_in_between(self):
        self.assertIsNone(
            transition_map.transition_for(self.old, self.new, "cut"))

    def test_every_core_name_can_be_drawn(self):
        for name in photoframe.TRANSITION_NAMES:
            if name == "cut":
                continue
            with self.subTest(name=name):
                paint = transition_map.transition_for(
                    self.old, self.new, name, seed=1)
                # 両端は入力と一致する（transitions の保証）
                self.assertEqual(paint(0).tobytes(), self.old.tobytes())
                self.assertEqual(paint(1).tobytes(), self.new.tobytes())
                self.assertEqual(paint(0.5).size, self.new.size)


if __name__ == "__main__":
    unittest.main()
