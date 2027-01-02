"""設定の画面に出す見本の試験。絵は、描かれた画素そのもので確かめる。"""
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops

from areamarker import preview as preview_mod
from areamarker import photoframe, video, wallpaper
from areamarker.config import BUBBLE_SHAPES, MonitorContent, default_config
from areamarker.d2d import Ellipse, Matrix, Point, Surface
from areamarker.monitors import Monitor
from areamarker.preview import (
    ARRANGEMENTS, THUMBNAIL_LOOKS, Canvas, Preview, thumbnail,
)

#: 480x270 の見本で、アプリのエリアの塗りだけが見える所と、文書のエリアの物。
APPS, DOCUMENTS = (74, 97), (195, 97)


def far(one, other):
    return max(abs(a - b) for a, b in zip(one, other))


def differs(one, other):
    """2 枚の違う範囲。同じなら None。"""
    return ImageChops.difference(one, other).getbbox()


class PreviewCase(unittest.TestCase):
    def preview(self, cfg=None, content=None, size=(480, 270), **options):
        made = Preview(size, seed=1, **options)
        self.addCleanup(made.close)
        made.configure({**default_config(), **(cfg or {})}, content)
        return made

    def loaded(self, preview, timeout=30):
        deadline = time.monotonic() + timeout
        image = preview.frame(0)
        while preview.loading and time.monotonic() < deadline:
            time.sleep(0.01)
            image = preview.frame(0)
        self.assertFalse(preview.loading)
        return image

    def grown(self, preview):
        """背景がそろい、泡が膨らみきった後の絵。"""
        image = self.loaded(preview)
        for _ in range(15):
            image = preview.frame(0.1)
        return image


class LookTest(PreviewCase):
    def test_size_follows_the_display_scale(self):
        image = self.preview(scale=1.5).frame(0)
        self.assertEqual((image.mode, image.size), ("RGB", (720, 405)))

    def test_every_shape_of_window_shows_all_areas(self):
        for size in ((480, 270), (240, 400), (600, 200), (1, 1)):
            with self.subTest(size=size):
                self.assertEqual(self.preview(size=size).frame(0).size, size)

    def test_icons_can_be_drawn_at_every_size_of_the_window(self):
        for width in range(256, 641, 32):
            for scale in (1, 1.25, 1.5, 2):
                for arrangement in ARRANGEMENTS:
                    with self.subTest(width=width, scale=scale,
                                      arrangement=arrangement):
                        made = Preview((width, width * 9 // 16), scale)
                        self.addCleanup(made.close)
                        made.configure({}, MonitorContent("still"),
                                       arrangement=arrangement)
                        self.assertEqual(made.frame(0).size, made.size)

    def test_still_areas_do_not_use_time(self):
        preview = self.preview()
        image = self.loaded(preview)
        self.assertFalse(preview.moving)
        self.assertIs(preview.frame(1), image)

    def test_effects_move(self):
        for effect in ("bubble", "jelly"):
            preview = self.preview({"animated_effect": effect})
            before = self.loaded(preview)
            self.assertTrue(preview.moving)
            self.assertTrue(differs(before, preview.frame(0.1)))

    def test_colour_reaches_the_area(self):
        for effect in ("off", "bubble", "jelly"):
            cfg = {"animated_effect": effect, "area_opacity": 90,
                   "colors": {"アプリ": "#ff0000"},
                   "areas": {"アプリ": {"color": "#00ff00"}}}
            red, green, blue = self.grown(self.preview(cfg)).getpixel(APPS)
            with self.subTest(effect=effect):
                self.assertGreater(green, red + 8)
                self.assertGreater(green, blue + 8)

    def test_disabled_area_is_missing_and_the_others_stay(self):
        usual = self.loaded(self.preview())
        without = self.loaded(self.preview(
            {"areas": {"アプリ": {"enabled": False}}}))
        self.assertTrue(far(usual.getpixel(APPS), without.getpixel(APPS)) > 15)
        self.assertEqual(usual.getpixel(DOCUMENTS), without.getpixel(DOCUMENTS))

    def test_fill_and_border_are_switched_independently(self):
        bare = {"fill_enabled": False, "border_enabled": False,
                "name_enabled": False}
        empty = self.loaded(self.preview(bare))
        off = self.loaded(self.preview(bare, MonitorContent(None)))
        self.assertIsNone(differs(empty, off))
        border = self.loaded(self.preview({**bare, "border_enabled": True}))
        fill = self.loaded(self.preview({**bare, "fill_enabled": True}))
        self.assertEqual(border.getpixel(APPS), empty.getpixel(APPS))
        self.assertGreater(far(fill.getpixel(APPS), empty.getpixel(APPS)), 15)
        self.assertTrue(differs(border, empty))

    def test_only_the_name_disappears(self):
        one = {"areas": {"文書": {"enabled": False}, "画像": {"enabled": False}}}
        left, top, right, bottom = differs(
            self.loaded(self.preview(one)),
            self.loaded(self.preview({**one, "name_enabled": False})))
        # 名前は、アイコンの上の余白（縮める前の 22〜46）の中央にある。
        self.assertGreaterEqual(top, 22 * 0.6)
        self.assertLessEqual(bottom, 46 * 0.6)
        self.assertAlmostEqual((left + right) / 2, 130 * 0.6, delta=3)

    def test_icons_are_in_front_of_the_areas(self):
        """塗りを濃くしても、アイコンの画素は変わらない。"""
        for effect in ("off", "bubble", "jelly"):
            images = [self.grown(self.preview(
                {"animated_effect": effect, "area_opacity": 100,
                 "areas": {"アプリ": {"enabled": enabled}}}))
                for enabled in (True, False)]
            with self.subTest(effect=effect):
                for spot in ((50, 50), (94, 50), (106, 110)):
                    self.assertEqual(*(im.getpixel(spot) for im in images))
                self.assertNotEqual(*(im.getpixel(APPS) for im in images))

    def test_items_switch_changes_nothing_where_icons_are_seen(self):
        self.assertIsNone(differs(
            self.loaded(self.preview()),
            self.loaded(self.preview({"items_enabled": False}))))


class ConfigureTest(PreviewCase):
    def test_colour_changes_at_once_and_the_motion_goes_on(self):
        cfg = {"animated_effect": "jelly", "name_enabled": False}
        kept, changed = self.preview(cfg), self.preview(cfg)
        self.loaded(kept), self.loaded(changed)
        for _ in range(5):
            kept.frame(0.04), changed.frame(0.04)
        before = changed.frame(0)
        changed.configure({**default_config(), **cfg, "area_opacity": 90,
                           "colors": {"アプリ": "#ff0000"}})
        self.assertGreater(changed.frame(0).getpixel(APPS)[0],
                           before.getpixel(APPS)[0] + 60)
        # 元の設定に戻すと、色を変えなかった見本と同じ形になっている。
        changed.configure({**default_config(), **cfg})
        self.assertIsNone(differs(kept.frame(0.04), changed.frame(0.04)))

    def test_look_change_does_not_read_the_background_again(self):
        with mock.patch.object(Preview, "_load", autospec=True,
                               side_effect=Preview._load) as load:
            preview = self.preview()
            self.loaded(preview)
            for effect in ("bubble", "jelly", "off"):
                preview.configure({"animated_effect": effect})
            self.assertFalse(preview.loading)
            self.assertEqual(load.call_count, 1)

    def test_slow_picture_does_not_block_and_the_old_one_stays(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "green.png"
            Image.new("RGB", (64, 64), (0, 200, 0)).save(path)
            preview = self.preview()
            before = self.loaded(preview)
            real = Preview._chosen_image

            def slow(self, path):
                release.wait(10)
                return real(self, path)

            with mock.patch.object(Preview, "_chosen_image", slow):
                began = time.monotonic()
                preview.configure({**default_config(), "background": str(path)})
                image = preview.frame(0.05)
                self.assertLess(time.monotonic() - began, 1)
                self.assertTrue(preview.loading and preview.moving)
                self.assertIsNone(differs(image, before))
                release.set()
                image = self.loaded(preview)
        self.assertEqual(image.getpixel((270, 200)), (0, 200, 0))

    def test_close_can_be_called_twice(self):
        preview = Preview()
        preview.close()
        preview.configure({})
        self.assertEqual(preview.frame(0).size, (480, 270))
        preview.close()


class BackgroundTest(PreviewCase):
    #: エリアもアイコンも無い所。
    BARE = (270, 200)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def picture(self, name, color):
        path = self.folder / name
        Image.new("RGB", (90, 160), color).save(path)
        return str(path)

    def test_missing_picture_gives_a_reason_and_the_wallpaper(self):
        for content in (MonitorContent("still", "image", str(self.folder / "no.png")),
                        MonitorContent("still", "photo"),
                        MonitorContent("still", "video"),
                        MonitorContent("still", "video", str(self.folder / "no.mp4"))):
            preview = self.preview(content=content)
            with self.subTest(content=content):
                self.assertIsNone(differs(
                    self.loaded(preview), self.loaded(self.preview())))
                self.assertIn("ください。", preview.problem)
        self.assertEqual(self.preview().problem, "")

    def test_first_readable_photo(self):
        (self.folder / "a.png").write_text("壊れた画像", encoding="utf-8")
        self.picture("b.png", (10, 20, 200))
        preview = self.preview({"photoframe": {
            "enabled": True, "source_folder": str(self.folder),
            "order": "sequential", "fit": "cover"}})
        self.assertEqual(self.loaded(preview).getpixel(self.BARE), (10, 20, 200))
        self.assertEqual(preview.problem, "")

    def test_broken_file_is_told_without_the_text_of_the_library(self):
        kinds = [("image", "だめ.png"), ("video", "だめ.mp4")]
        for kind, name in kinds[:2 if video.probe().ok else 1]:
            path = self.folder / name
            path.write_text("画像ではない", encoding="utf-8")
            with self.subTest(kind):
                preview = self.preview(
                    content=MonitorContent("still", kind, str(path)))
                self.loaded(preview)
                self.assertIn(f"「{name}」", preview.problem)
                self.assertNotIn(str(self.folder), preview.problem)
                self.assertIsNone(re.search("[a-z]{5}", preview.problem))

    def test_resizing_does_not_read_the_file_again(self):
        path = self.picture("a.png", (0, 200, 0))
        with mock.patch.object(Preview, "_chosen_image", autospec=True,
                               side_effect=Preview._chosen_image) as read:
            preview = self.preview({"background": path}, largest=(960, 540))
            self.loaded(preview)
            for size in ((256, 144), (960, 540), (480, 270)):
                preview.resize(size)
                image = preview.frame(0)
                self.assertFalse(preview.loading)
                self.assertEqual(image.size, size)
                self.assertEqual(image.getpixel(
                    (size[0] * 9 // 16, size[1] * 20 // 27)), (0, 200, 0))
            self.assertEqual(read.call_count, 1)

    def folder_of(self, path):
        return {**default_config(), "photoframe": {
            "enabled": True, "source_folder": str(path),
            "order": "sequential", "fit": "cover"}}

    def test_folder_is_read_once_after_the_typing_stops(self):
        self.picture("a.png", (10, 20, 200))
        read = []
        real = photoframe._folder_images

        def folder_images(root, stopped):
            read.append(str(root))
            return real(root, stopped)

        with mock.patch.object(photoframe, "_folder_images", folder_images):
            preview = self.preview()
            self.loaded(preview)
            text = str(self.folder)
            for end in range(1, len(text) + 1):
                preview.configure(self.folder_of(text[:end]))
                time.sleep(0.01)
            image = self.loaded(preview)
        self.assertEqual(image.getpixel(self.BARE), (10, 20, 200))
        self.assertEqual(read, [text])

    def test_folder_is_left_when_the_sample_is_closed(self):
        started, left = threading.Event(), threading.Event()

        def walk(_root):
            started.set()
            while True:             # いつまでも終わらない、広いフォルダ
                time.sleep(0.005)
                yield str(self.folder), [], []

        def folder_images(root, stopped, real=photoframe._folder_images):
            try:
                return real(root, stopped)
            finally:
                left.set()

        with mock.patch.object(photoframe.os, "walk", walk), \
                mock.patch.object(photoframe, "_folder_images", folder_images):
            preview = self.preview(self.folder_of(self.folder))
            self.assertTrue(started.wait(5))
            preview.close()
            self.assertTrue(left.wait(5))

    def test_users_wallpaper_of_the_chosen_monitor(self):
        monitors = [Monitor(0, 0, 160, 90, id="A", primary=True),
                    Monitor(160, 0, 90, 160, id="B")]
        found = [wallpaper.Wallpaper(color=(1, 2, 90)),
                 wallpaper.Wallpaper(self.picture("b.png", (90, 40, 3)))]
        with mock.patch.object(preview_mod, "list_monitors",
                               return_value=monitors), \
                mock.patch.object(wallpaper, "read_wallpapers",
                                  return_value=found):
            for monitor, color in ((None, (1, 2, 90)), (monitors[1], (90, 40, 3))):
                for look in ("still", None):
                    preview = Preview()
                    self.addCleanup(preview.close)
                    preview.configure({}, MonitorContent(look), monitor)
                    self.assertEqual(
                        self.loaded(preview).getpixel(self.BARE), color)

    def test_wallpaper_that_cannot_be_opened_becomes_its_colour(self):
        bad = wallpaper.Wallpaper(str(self.folder / "gone.png"), color=(9, 80, 7))
        with mock.patch.object(preview_mod, "list_monitors",
                               return_value=[Monitor(0, 0, 160, 90, primary=True)]), \
                mock.patch.object(wallpaper, "read_wallpapers", return_value=[bad]):
            self.assertEqual(
                self.loaded(self.preview()).getpixel(self.BARE), (9, 80, 7))

    @unittest.skipUnless(video.probe().ok, "ffmpeg がありません")
    def test_first_frame_of_a_video(self):
        path = self.folder / "a.mp4"
        video.subprocess.run(
            [video.probe().path, "-v", "error", "-f", "lavfi", "-i",
             "color=c=blue:s=320x180:r=10:d=1", "-pix_fmt", "yuv420p", str(path)],
            check=True, timeout=60)
        preview = self.preview({"background": str(path)})
        red, green, blue = self.loaded(preview).getpixel(self.BARE)
        self.assertGreater(blue, 200)
        self.assertLess(max(red, green), 40)


class CanvasTest(unittest.TestCase):
    """Direct2D と同じ意味で描くこと。"""

    def canvas(self, size=(40, 40), zoom=1.0):
        canvas = Canvas(size, zoom)
        canvas.begin(Image.new("RGB", size))
        return canvas

    def test_has_every_call_the_looks_use(self):
        for name in vars(Surface):
            if name in ("recreate", "resize", "close", "max_bitmap_size",
                        "end", "update_bitmap") or name.startswith("_"):
                continue
            self.assertTrue(hasattr(Canvas, name), name)

    def test_rounded_rect_covers_exactly_its_place(self):
        canvas = self.canvas(zoom=2.0)
        canvas.rounded_rect((5, 5, 15, 15), 2, canvas.solid_brush((1, 1, 1, 1)))
        self.assertEqual(canvas.image.getbbox(), (10, 10, 30, 30))
        self.assertEqual(canvas.image.getpixel((20, 20)), (255, 255, 255))
        self.assertLess(canvas.image.getpixel((10, 10))[0], 255)
        canvas = self.canvas()
        canvas.rounded_rect((10, 10, 30, 30), 0, canvas.solid_brush((1, 1, 1, 0.5)), 4)
        self.assertEqual(canvas.image.getbbox(), (8, 8, 32, 32))
        self.assertEqual(canvas.image.getpixel((9, 20)), (128, 128, 128))
        self.assertEqual(canvas.image.getpixel((20, 20)), (0, 0, 0))

    def test_sharp_line_keeps_its_width_and_corners(self):
        canvas = self.canvas()
        shape = canvas.closed_curve(
            [(10, 10), (30, 10), (30, 20), (20, 20), (20, 30), (10, 30)], sharp=True)
        canvas.draw_shape(shape, canvas.solid_brush((1, 1, 1, 1)), 4)
        # 端の外の画素は、細かく描いて縮めるときに、わずかに色が付くことがある。
        self.assertEqual(canvas.image.convert("L").point(
            lambda value: 255 * (value > 127)).getbbox(), (8, 8, 32, 32))
        for spot in ((8, 8), (31, 8), (31, 21), (21, 21), (18, 18), (21, 31), (8, 20)):
            self.assertGreater(canvas.image.getpixel(spot)[0], 127, spot)
        for spot in ((12, 12), (22, 22), (17, 25)):
            self.assertLess(canvas.image.getpixel(spot)[0], 128, spot)

    def test_opacity_of_a_brush(self):
        canvas = self.canvas()
        brush = canvas.solid_brush((1, 0, 0, 0.5))
        canvas.fade_brush(brush, 0.5)
        canvas.rounded_rect((0, 0, 40, 40), 0, brush)
        self.assertAlmostEqual(canvas.image.getpixel((20, 20))[0], 64, delta=1)

    def test_radial_brush_reaches_its_last_colour_at_the_radius(self):
        canvas = self.canvas((100, 100))
        brush = canvas.radial_brush(((0, (1, 0, 0, 1)), (1, (0, 0, 1, 1))))
        canvas.place_brush(brush, Matrix(40, 0, 0, 40, 50, 50))
        canvas.rounded_rect((0, 0, 100, 100), 0, brush)
        for x, blue in ((50, 0), (70, 128), (89, 250), (98, 255)):
            red, _green, seen = canvas.image.getpixel((x, 50))
            self.assertAlmostEqual(seen, blue, delta=8)
            self.assertAlmostEqual(red, 255 - blue, delta=8)

    def test_linear_brush_follows_the_matrix(self):
        canvas = self.canvas((100, 100))
        brush = canvas.linear_brush(
            ((0, (0, 0, 0, 1)), (1, (1, 1, 1, 1))), (-1, 0), (1, 0))
        # 90 度回して、上から下へ変わるようにする。
        canvas.place_brush(brush, Matrix(0, 40, -40, 0, 50, 50))
        canvas.rounded_rect((0, 0, 100, 100), 0, brush)
        for y, level in ((2, 0), (30, 64), (50, 128), (70, 191), (97, 255)):
            for x in (5, 95):
                self.assertAlmostEqual(
                    canvas.image.getpixel((x, y))[0], level, delta=6)

    def test_ellipse_is_drawn_through_the_transform(self):
        canvas = self.canvas((60, 60), 2.0)
        canvas.transform(Matrix(5, 0, 0, 3, 15, 10))
        canvas.fill_ellipse(Ellipse(Point(0, 0), 1, 1),
                            canvas.solid_brush((1, 1, 1, 1)))
        for seen, wanted in zip(canvas.image.getbbox(), (20, 14, 40, 26)):
            self.assertAlmostEqual(seen, wanted, delta=1)

    def test_stroke_has_its_width_on_both_sides(self):
        for points in ([(10, 10), (50, 10), (50, 50), (10, 50)],
                       [(10, 50), (50, 50), (50, 10), (10, 10)]):
            canvas = self.canvas((60, 60))
            wide = self.canvas((60, 60))
            path = canvas.closed_curve(points)
            canvas.fill_shape(path, canvas.solid_brush((1, 1, 1, 1)))
            wide.draw_shape(path, wide.solid_brush((1, 1, 1, 1)), 6)
            inner, outer = canvas.image.getbbox(), wide.image.getbbox()
            self.assertAlmostEqual(inner[0] - outer[0], 3, delta=1)
            self.assertEqual(wide.image.getpixel((30, 30)), (0, 0, 0))

    def test_bitmap_is_premultiplied_bgra(self):
        canvas = self.canvas()
        image = canvas.bitmap(bytes((25, 50, 100, 128)) * 16, 4, 4)
        canvas.draw_bitmap(image, 10, 10, 4, 4)
        canvas.draw_bitmap(image, 20, 10, 4, 4, 0.5)
        self.assertLess(far(canvas.image.getpixel((11, 11)), (100, 50, 25)), 3)
        self.assertLess(far(canvas.image.getpixel((21, 11)), (50, 25, 12)), 3)

    def test_cover_keeps_the_ratio_and_cuts_both_ends(self):
        canvas = self.canvas((40, 40))
        data = b"".join(
            bytes((0, 0, 255, 0) if 20 <= x < 60 else (255, 0, 0, 0))
            for _y in range(40) for x in range(80))
        canvas.draw_cover(canvas.bitmap(data, 80, 40, opaque=True), (80, 40),
                          0, 0, 40, 40)
        self.assertEqual({canvas.image.getpixel((x, 20)) for x in (3, 20, 36)},
                         {(255, 0, 0)})


class ArrangementTest(PreviewCase):
    CONTENT = MonitorContent("still")

    def picture(self, arrangement, **cfg):
        made = self.preview()
        self.loaded(made)
        made.configure({**default_config(), **cfg}, self.CONTENT,
                       arrangement=arrangement)
        return made.frame(0)

    def test_colour_of_the_other_areas_reaches_the_sample(self):
        for name in ("フォルダ", "圧縮", "その他"):
            changed = {"colors": {name: "#ff0000"}}
            self.assertIsNone(differs(self.picture("icons"),
                                      self.picture("icons", **changed)))
            self.assertTrue(differs(self.picture("more"),
                                    self.picture("more", **changed)))

    def test_item_list_is_shown_only_in_the_list_arrangement(self):
        hidden = {"items_enabled": False}
        self.assertIsNone(differs(self.picture("icons"),
                                  self.picture("icons", **hidden)))
        self.assertTrue(differs(self.picture("list"),
                                self.picture("list", **hidden)))


class ThumbnailTest(unittest.TestCase):
    def test_every_look_has_its_own_picture(self):
        self.assertEqual(set(THUMBNAIL_LOOKS),
                         {"areas", "bubble", "jelly", "video", "photo", "off"})
        made = {look: thumbnail(look) for look in THUMBNAIL_LOOKS}
        self.assertEqual({im.size for im in made.values()}, {(160, 90)})
        self.assertEqual(len({im.tobytes() for im in made.values()}), 6)
        self.assertEqual(thumbnail("jelly").tobytes(), made["jelly"].tobytes())
        self.assertEqual(thumbnail("off", (100, 50), 2).size, (200, 100))

    def test_every_shape_of_bubbles_has_its_own_picture(self):
        made = {shape: thumbnail("bubble", shape=shape).tobytes()
                for shape in BUBBLE_SHAPES}
        self.assertEqual(len(set(made.values())), len(BUBBLE_SHAPES))
        self.assertEqual(made["round"], thumbnail("bubble").tobytes())

    def test_unknown_look(self):
        for look in ("inherit", "party"):
            with self.assertRaises(ValueError):
                thumbnail(look)


if __name__ == "__main__":
    unittest.main()
