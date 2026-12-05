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


class FramesForTest(unittest.TestCase):
    def setUp(self):
        self.old = Image.new("RGB", (64, 48), (200, 30, 30))
        self.new = Image.new("RGB", (64, 48), (30, 30, 200))

    def test_cut_makes_no_frames(self):
        self.assertEqual(
            transition_map.transition_frames_for(
                self.old, self.new, "cut", seconds=1.0
            ),
            [],
        )

    def test_every_core_name_makes_frames(self):
        for name in photoframe.TRANSITION_NAMES:
            if name == "cut":
                continue
            with self.subTest(name=name):
                frames = transition_map.transition_frames_for(
                    self.old, self.new, name, seconds=0.2, seed=1
                )
                self.assertGreaterEqual(len(frames), 2)
                self.assertEqual(frames[0].size, self.new.size)
                # 端のフレームは入力と一致する（transitions の保証）
                self.assertEqual(
                    list(frames[0].getdata()), list(self.old.getdata())
                )
                self.assertEqual(
                    list(frames[-1].getdata()), list(self.new.getdata())
                )


if __name__ == "__main__":
    unittest.main()
