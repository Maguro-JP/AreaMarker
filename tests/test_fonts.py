"""日本語が同じ四角の並びにならないことの試験。

Windows の CI で必ず回す。文字を持つフォントが見つからないと、
どの文字も同じ形（四角）になるので、形の違いで見分ける。
"""

import os
import unittest

from PIL import Image, ImageDraw

from areamarker import render
from areamarker.widgets import WidgetContext

SAMPLE = "アプリフォルダ仕事写真あい"


def _shape(font, ch):
    """文字の形だけを比べられるよう、余白を除いた画素を返す。"""
    mask = font.getmask(ch, mode="L")
    return mask.size, bytes(mask)


def _japanese_font_installed():
    return any(os.path.exists(path) for path in render._CJK_FONT_CANDIDATES)


class JapaneseGlyphTests(unittest.TestCase):
    def setUp(self):
        # Windows では見つからないこと自体が不具合なので、飛ばさない。
        if os.name != "nt" and not _japanese_font_installed():
            self.skipTest("日本語フォントの無い環境")

    def assert_readable(self, font):
        shapes = {_shape(font, ch) for ch in SAMPLE}
        self.assertEqual(len(shapes), len(set(SAMPLE)),
                         f"同じ形の文字があります: {font.getname()}")

    def test_area_text_is_readable(self):
        for bold in (False, True):
            with self.subTest(bold=bold):
                font = render._font_for(SAMPLE, 30, bold=bold)
                print(f"font bold={bold}: {font.path} {font.getname()}")
                self.assert_readable(font)

    @unittest.skipUnless(os.name == "nt", "Windows のフォントの選び方")
    def test_widget_font_without_text_is_readable(self):
        image = Image.new("RGB", (100, 100))
        ctx = WidgetContext(image=image, draw=ImageDraw.Draw(image),
                            rect=(0, 0, 100, 100))
        for bold in (False, True):
            with self.subTest(bold=bold):
                self.assert_readable(ctx.font(30, bold=bold))


class WindowsFontPathTests(unittest.TestCase):
    def test_paths_are_absolute_only_on_windows(self):
        paths = render._windows_fonts("YuGothM.ttc")
        if os.name == "nt":
            self.assertTrue(os.path.isabs(paths[0]))
        else:
            self.assertEqual(paths, ())


if __name__ == "__main__":
    unittest.main()
