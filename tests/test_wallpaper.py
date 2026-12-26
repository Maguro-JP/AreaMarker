"""wallpaper.py の試験: 利用者の壁紙と同じ見た目になること、読むだけで済むこと。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from areamarker import wallpaper
from areamarker.monitors import Monitor
from areamarker.wallpaper import (
    CENTER, FILL, FIT, SPAN, STRETCH, TILE, Wallpaper, chosen_image,
    is_own_output, paint_wallpaper, read_wallpapers,
)

MAIN = Monitor(0, 0, 100, 60, primary=True)
RIGHT = Monitor(100, 0, 100, 60)
RED, BLUE, GRAY = (255, 0, 0), (0, 0, 255), (9, 9, 9)


class FolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def picture(self, size, name="user.png", left=RED, right=BLUE):
        image = Image.new("RGB", size, left)
        image.paste(right, (size[0] // 2, 0, *size))
        image.save(self.folder / name)
        return str(self.folder / name)


class PaintTest(FolderTest):
    def paint(self, size, position, monitor=MAIN):
        found = Wallpaper(self.picture(size), position, GRAY)
        image = paint_wallpaper(found, monitor, [MAIN, RIGHT])
        self.assertEqual(image.size, (100, 60))
        return image

    def test_center_keeps_the_size(self):
        image = self.paint((40, 20), CENTER)
        self.assertEqual(image.getpixel((29, 30)), GRAY)
        self.assertEqual(image.getpixel((30, 20)), RED)
        self.assertEqual(image.getpixel((69, 39)), BLUE)
        self.assertEqual(image.getpixel((69, 40)), GRAY)

    def test_center_cuts_a_large_picture_evenly(self):
        image = self.paint((300, 200), CENTER)
        self.assertEqual(image.getpixel((49, 0)), RED)
        self.assertEqual(image.getpixel((50, 59)), BLUE)

    def test_tile_starts_at_the_corner(self):
        image = self.paint((40, 40), TILE)
        for x, color in ((0, RED), (20, BLUE), (40, RED), (99, RED)):
            self.assertEqual(image.getpixel((x, 45)), color)

    def test_tile_goes_on_across_the_monitors(self):
        """主モニターの左上から並べた 1 枚の続きが、どのモニターにも映る。"""
        whole = [(RED if (x % 70) < 35 else BLUE) for x in range(-130, 270)]
        for x in (-130, 0, 100, 170):
            image = self.paint((70, 40), TILE, Monitor(x, -30, 100, 60))
            self.assertEqual([image.getpixel((at, 45)) for at in range(100)],
                             whole[x + 130:x + 230])

    def test_stretch_fit_fill(self):
        self.assertEqual(self.paint((50, 50), STRETCH).getpixel((1, 59)), RED)
        image = self.paint((50, 50), FIT)
        self.assertEqual(image.getpixel((19, 30)), GRAY)
        self.assertEqual(image.getpixel((21, 30)), RED)
        image = self.paint((50, 50), FILL)
        self.assertEqual(image.getpixel((0, 0)), RED)
        self.assertEqual(image.getpixel((99, 59)), BLUE)

    def test_span_covers_all_monitors_with_one_picture(self):
        self.assertEqual(self.paint((200, 60), SPAN).getpixel((99, 30)), RED)
        self.assertEqual(
            self.paint((200, 60), SPAN, RIGHT).getpixel((0, 30)), BLUE)

    def test_very_thin_picture_never_becomes_a_giant_one(self):
        """見える所だけを拡大する。全体を拡大すると、メモリーを使い切る。"""
        thin = self.folder / "thin.png"
        Image.new("RGB", (1, 5000), RED).save(thin)
        made, resize = [], Image.Image.resize

        def watched(image, *args, **options):
            made.append(resize(image, *args, **options))
            return made[-1]

        with patch.object(Image.Image, "resize", watched):
            for position in (FILL, SPAN):
                painted = paint_wallpaper(
                    Wallpaper(str(thin), position), MAIN, [MAIN, RIGHT])
                self.assertEqual(painted.getpixel((50, 30)), RED)
        self.assertEqual({image.size for image in made},
                         {(MAIN.width, MAIN.height)})

    def test_quick_reading_gives_the_same_picture(self):
        path = self.folder / "big.jpg"
        picture = Image.new("RGB", (1600, 1200), RED)
        picture.paste(BLUE, (800, 0, 1600, 1200))
        picture.save(path, quality=95)
        whole, quick = (
            paint_wallpaper(chosen_image(path), MAIN, [MAIN], quick=quick)
            for quick in (False, True))
        for x in (5, 40, 60, 95):
            for one, other in zip(whole.getpixel((x, 30)),
                                  quick.getpixel((x, 30))):
                self.assertAlmostEqual(one, other, delta=4)

    def test_no_picture_is_the_desktop_colour(self):
        image = paint_wallpaper(Wallpaper(color=GRAY), MAIN, [MAIN])
        self.assertEqual(image.getcolors(), [(6000, GRAY)])

    def test_unreadable_picture_is_an_error(self):
        path = self.folder / "broken.png"
        path.write_bytes(b"not an image")
        with self.assertRaisesRegex(OSError, "画像を開けません"):
            paint_wallpaper(Wallpaper(str(path)), MAIN, [MAIN])


class OwnOutputTest(unittest.TestCase):
    """以前の版が壁紙に設定した画像を、背景にして二重に描かないこと。"""

    def test_default_names_anywhere(self):
        for name in ("areamarker-wallpaper.png", "AreaMarker-Wallpaper.png",
                     "areamarker-wallpaper-previous.png",
                     "areamarker-wallpaper-videoframe.png",
                     "areamarker-wallpaper-frames/frame_003.png"):
            self.assertTrue(is_own_output(Path("/old/place") / name), name)

    def test_chosen_output_only_in_its_place(self):
        self.assertTrue(is_own_output("/a/wall.png", "/a/wall.png"))
        self.assertFalse(is_own_output("/b/wall.png", "/a/wall.png"))
        self.assertFalse(is_own_output("/a/holiday.jpg", "/a/wall.png"))


class ReadTest(FolderTest):
    def read(self, *found, output="areamarker-wallpaper.png", copy=None):
        with patch.object(wallpaper.sys, "platform", "win32"), \
             patch.object(wallpaper, "_read_per_monitor",
                          return_value=list(found)), \
             patch.object(wallpaper, "_windows_copy", return_value=copy):
            return read_wallpapers([MAIN, RIGHT][:len(found)], output)

    def test_every_monitor_has_its_own(self):
        one = self.picture((8, 8), "one.png")
        two = self.picture((8, 8), "two.png")
        found = self.read(Wallpaper(one, FIT, GRAY), Wallpaper(two, FIT, GRAY))
        self.assertEqual([w.path for w in found], [one, two])
        self.assertTrue(all(w.position == FIT and w.stamp for w in found))

    def test_replaced_file_is_noticed(self):
        path = self.picture((8, 8))
        before, = self.read(Wallpaper(path))
        self.assertEqual(self.read(Wallpaper(path)), [before])
        self.picture((90, 90))
        self.assertNotEqual(self.read(Wallpaper(path)), [before])

    def test_own_picture_becomes_the_colour(self):
        path = self.picture((8, 8), "areamarker-wallpaper.png")
        self.assertEqual(self.read(Wallpaper(path, FILL, GRAY)),
                         [Wallpaper(color=GRAY)])
        self.assertTrue(Path(path).exists())

    def test_leftover_picture_is_told_apart_from_the_users_own(self):
        for name, own in (("areamarker-wallpaper.png", True),
                          ("holiday.png", False)):
            with patch.object(wallpaper.sys, "platform", "win32"), \
                 patch.object(wallpaper, "_read_per_monitor", return_value=[
                     Wallpaper(), Wallpaper(f"/x/{name}")]):
                self.assertIs(wallpaper.shows_own_output([MAIN, RIGHT]), own)

    def test_deleted_file_is_replaced_by_the_copy_windows_keeps(self):
        copy = self.picture((8, 8), "TranscodedWallpaper.png")
        gone = str(self.folder / "gone.png")
        found, = self.read(Wallpaper(gone, FIT, GRAY), copy=copy)
        self.assertEqual((found.path, found.position), (copy, FIT))
        found, = self.read(Wallpaper(gone, FIT, GRAY))
        self.assertEqual(found, Wallpaper(color=GRAY))
        # モニターごとに違うときは、控えがどちらの物か分からない。
        other = self.picture((8, 8), "other.png")
        found = self.read(Wallpaper(gone, FIT, GRAY),
                          Wallpaper(other, FIT, GRAY), copy=copy)
        self.assertEqual([w.path for w in found], [None, other])

    def test_one_setting_for_all_when_the_monitors_cannot_be_asked(self):
        path = self.picture((8, 8))
        with patch.object(wallpaper.sys, "platform", "win32"), \
             patch.object(wallpaper, "_read_per_monitor", side_effect=OSError), \
             patch.object(wallpaper, "_read_common",
                          return_value=Wallpaper(path, TILE, GRAY)):
            found = read_wallpapers([MAIN, RIGHT])
        self.assertEqual([(w.path, w.position) for w in found],
                         [(path, TILE)] * 2)

    def test_chosen_image_fills_the_screen(self):
        self.assertEqual(chosen_image(self.picture((8, 8))).position, FILL)
        self.assertIsNone(chosen_image(self.folder / "none.png"))


if __name__ == "__main__":
    unittest.main()
