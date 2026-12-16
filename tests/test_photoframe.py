"""フォトフレームの核（収集・順番・画像ごとの設定・再生状態）の試験。"""

import json
import random
import tempfile
import unittest
from pathlib import Path

from areamarker import config as config_mod
from areamarker import photoframe as pf


class FakeRng:
    """決定的な乱数源: shuffle は逆順、choice は先頭から順に返す。"""

    def __init__(self):
        self.choice_calls = 0

    def shuffle(self, values):
        values.reverse()

    def choice(self, options):
        value = options[self.choice_calls % len(options)]
        self.choice_calls += 1
        return value


class RotatingRng:
    """shuffle のたびに回す量が増える乱数源（混ぜ直しの確認用）。"""

    def __init__(self):
        self.shuffle_calls = 0

    def shuffle(self, values):
        self.shuffle_calls += 1
        n = self.shuffle_calls % len(values)
        values[:] = values[n:] + values[:n]

    def choice(self, options):
        return options[0]


def _touch(folder: Path, name: str) -> Path:
    path = folder / name
    path.write_bytes(b"dummy")
    return path


class CollectImagesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "photos"
        self.folder.mkdir()
        _touch(self.folder, "b.jpg")
        _touch(self.folder, "a.png")
        _touch(self.folder, "C.webp")
        _touch(self.folder, "note.txt")
        _touch(self.folder, ".hidden.jpg")
        sub = self.folder / "sub"
        sub.mkdir()
        _touch(sub, "inner.jpg")

    def test_folder_collects_images_sorted_by_name(self):
        # サブフォルダの中も再帰的に集める（相対パス順。直下同士は
        # 従来の名前順のまま）。
        section = {"source_folder": str(self.folder)}
        names = [Path(p).name for p in pf.collect_images(section)]
        self.assertEqual(names, ["a.png", "b.jpg", "C.webp", "inner.jpg"])

    def test_listed_images_keep_their_order_and_skip_bad_ones(self):
        extra = _touch(Path(self._tmp.name), "extra.gif")
        missing = str(Path(self._tmp.name) / "missing.jpg")
        not_image = _touch(Path(self._tmp.name), "data.csv")
        section = {
            "images": [str(extra), missing, str(not_image), str(extra)],
        }
        self.assertEqual(pf.collect_images(section), [str(extra)])

    def test_folder_and_listed_images_combine_without_duplicates(self):
        listed = str(self.folder / "b.jpg")
        extra = _touch(Path(self._tmp.name), "z.bmp")
        section = {
            "source_folder": str(self.folder),
            "images": [listed, str(extra)],
        }
        result = pf.collect_images(section)
        # フォルダ側は再帰収集で 4 枚（直下 3 枚 + sub/inner.jpg）。
        self.assertEqual(len(result), 5)
        self.assertEqual(result[-1], str(extra))
        self.assertEqual(result.count(listed), 1)

    def test_per_image_disabled_is_excluded(self):
        target = str(self.folder / "b.jpg")
        section = {
            "source_folder": str(self.folder),
            "per_image": {target: {"enabled": False}},
        }
        names = [Path(p).name for p in pf.collect_images(section)]
        self.assertEqual(names, ["a.png", "C.webp", "inner.jpg"])

    def test_missing_folder_collects_nothing(self):
        section = {"source_folder": str(Path(self._tmp.name) / "nope")}
        self.assertEqual(pf.collect_images(section), [])


class OrderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        self.paths = [
            str(_touch(folder, name))
            for name in ("1.jpg", "2.jpg", "3.jpg", "4.jpg")
        ]

    def test_sequential_keeps_collected_order(self):
        slides = pf.build_playlist({"images": self.paths})
        self.assertEqual([s.path for s in slides], self.paths)

    def test_random_is_a_permutation_with_seeded_rng(self):
        slides = pf.build_playlist(
            {"images": self.paths, "order": "random"},
            rng=random.Random(42),
        )
        self.assertEqual(sorted(s.path for s in slides), sorted(self.paths))
        self.assertEqual(len(slides), 4)

    def test_random_reshuffles_each_cycle(self):
        frame = pf.PhotoFrame(
            {"images": self.paths, "order": "random"}, rng=RotatingRng()
        )
        first_cycle = [s.path for s in frame.slides()]
        self.assertEqual(first_cycle, self.paths[1:] + self.paths[:1])
        # 一周すると次の周が作られ、並びが混ぜ直される。
        for _ in range(len(self.paths)):
            frame.next_slide()
        second_cycle = [s.path for s in frame.slides()]
        self.assertEqual(second_cycle, self.paths[2:] + self.paths[:2])
        self.assertNotEqual(first_cycle, second_cycle)

    def test_sequential_cycles_in_same_order(self):
        frame = pf.PhotoFrame({"images": self.paths}, rng=FakeRng())
        seen = [frame.current_slide().path]
        for _ in range(len(self.paths)):
            seen.append(frame.next_slide().path)
        self.assertEqual(seen, self.paths + [self.paths[0]])


class EffectiveSettingsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        self.one = str(_touch(folder, "one.jpg"))
        self.two = str(_touch(folder, "two.jpg"))

    def test_global_settings_apply_to_all(self):
        slides = pf.build_playlist(
            {
                "images": [self.one, self.two],
                "interval": 10,
                "transition": "slide_left",
                "transition_seconds": 2.5,
                "fit": "contain",
            }
        )
        for slide in slides:
            self.assertEqual(slide.interval, 10.0)
            self.assertEqual(slide.transition, "slide_left")
            self.assertEqual(slide.transition_seconds, 2.5)
            self.assertEqual(slide.fit, "contain")

    def test_per_image_overrides_global(self):
        slides = pf.build_playlist(
            {
                "images": [self.one, self.two],
                "interval": 10,
                "transition": "fade",
                "fit": "cover",
                "per_image": {
                    self.two: {
                        "interval": 5,
                        "transition": "zoom",
                        "fit": "contain",
                    }
                },
            }
        )
        by_path = {s.path: s for s in slides}
        self.assertEqual(by_path[self.one].interval, 10.0)
        self.assertEqual(by_path[self.one].transition, "fade")
        self.assertEqual(by_path[self.two].interval, 5.0)
        self.assertEqual(by_path[self.two].transition, "zoom")
        self.assertEqual(by_path[self.two].fit, "contain")

    def test_invalid_per_image_values_fall_back_to_global(self):
        slides = pf.build_playlist(
            {
                "images": [self.one],
                "interval": 10,
                "per_image": {
                    self.one: {"interval": -3, "transition": "spin", "fit": "fill"}
                },
            }
        )
        self.assertEqual(slides[0].interval, 10.0)
        self.assertEqual(slides[0].transition, "fade")
        self.assertEqual(slides[0].fit, "cover")

    def test_defaults_when_nothing_is_set(self):
        slides = pf.build_playlist({"images": [self.one]})
        self.assertEqual(slides[0].interval, pf.DEFAULT_INTERVAL)
        self.assertEqual(slides[0].transition, pf.DEFAULT_TRANSITION)
        self.assertEqual(slides[0].transition_seconds, 1.0)
        self.assertEqual(slides[0].fit, "cover")


class OmakaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        self.paths = [
            str(_touch(folder, name)) for name in ("a.jpg", "b.jpg", "c.jpg")
        ]

    def test_omakase_assigns_interval_and_transition_per_image(self):
        slides = pf.build_playlist(
            {"images": self.paths, "order": "omakase"}, rng=FakeRng()
        )
        self.assertEqual(len(slides), 3)
        for slide in slides:
            self.assertIn(slide.interval, pf.OMAKASE_INTERVALS)
            self.assertIn(slide.transition, pf.TRANSITION_NAMES)
        # FakeRng の choice は候補を順に返すので、画像ごとに違う値が付く。
        self.assertGreater(len({s.interval for s in slides}), 1)
        self.assertGreater(len({s.transition for s in slides}), 1)

    def test_omakase_shuffles_order(self):
        slides = pf.build_playlist(
            {"images": self.paths, "order": "omakase"}, rng=FakeRng()
        )
        self.assertEqual([s.path for s in slides], list(reversed(self.paths)))

    def test_explicit_per_image_beats_omakase(self):
        target = self.paths[0]
        slides = pf.build_playlist(
            {
                "images": self.paths,
                "order": "omakase",
                "per_image": {target: {"interval": 99, "transition": "cut"}},
            },
            rng=FakeRng(),
        )
        by_path = {s.path: s for s in slides}
        self.assertEqual(by_path[target].interval, 99.0)
        self.assertEqual(by_path[target].transition, "cut")


class PhotoFrameStateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        folder = Path(self._tmp.name)
        self.paths = [
            str(_touch(folder, name)) for name in ("a.jpg", "b.jpg")
        ]

    def test_empty_frame_returns_none(self):
        frame = pf.PhotoFrame({"images": []})
        self.assertEqual(len(frame), 0)
        self.assertIsNone(frame.current_slide())
        self.assertIsNone(frame.next_slide())

    def test_current_and_next_progress(self):
        frame = pf.PhotoFrame({"images": self.paths})
        self.assertEqual(len(frame), 2)
        self.assertEqual(frame.current_slide().path, self.paths[0])
        self.assertEqual(frame.next_slide().path, self.paths[1])
        self.assertEqual(frame.current_slide().path, self.paths[1])

    def test_next_slide_returns_none_when_cycle_is_emptied(self):
        frame = pf.PhotoFrame({"images": self.paths})
        self.assertEqual(frame.next_slide().path, self.paths[1])
        for path in self.paths:
            Path(path).unlink()

        self.assertIsNone(frame.next_slide())
        self.assertEqual(len(frame), 0)
        self.assertIsNone(frame.current_slide())
        self.assertIsNone(frame.next_slide())

    def test_enabled_flag_comes_from_section(self):
        self.assertTrue(pf.PhotoFrame({"enabled": True}).enabled)
        self.assertFalse(pf.PhotoFrame({}).enabled)


class NormalizeTest(unittest.TestCase):
    def test_non_dict_and_invalid_values_fall_back(self):
        section = pf.normalize_photoframe("not a dict")
        self.assertEqual(section, pf.default_photoframe())
        section = pf.normalize_photoframe(
            {"order": "shuffle", "interval": 0, "fit": "fill", "transition": "x"}
        )
        self.assertEqual(section["order"], "sequential")
        self.assertEqual(section["interval"], 30.0)
        self.assertEqual(section["fit"], "cover")
        self.assertEqual(section["transition"], "fade")


class ConfigIntegrationTest(unittest.TestCase):
    def test_load_config_reads_photoframe_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "areamarker.json"
            path.write_text(
                json.dumps(
                    {
                        "photoframe": {
                            "enabled": True,
                            "source_folder": "/photos",
                            "order": "random",
                            "interval": 12,
                            "transition": "slide_up",
                            "per_image": {"/photos/a.jpg": {"interval": 3}},
                        }
                    }
                ),
                encoding="utf-8",
            )
            cfg = config_mod.load_config(path)
        section = config_mod.photoframe_config(cfg)
        self.assertTrue(config_mod.photoframe_enabled(cfg))
        self.assertEqual(section["source_folder"], "/photos")
        self.assertEqual(section["order"], "random")
        self.assertEqual(section["interval"], 12.0)
        self.assertEqual(section["transition"], "slide_up")
        self.assertEqual(
            section["per_image"]["/photos/a.jpg"], {"interval": 3.0}
        )

    def test_default_config_has_photoframe_disabled(self):
        cfg = config_mod.default_config()
        self.assertFalse(config_mod.photoframe_enabled(cfg))
        self.assertEqual(
            config_mod.photoframe_config(cfg), pf.default_photoframe()
        )


if __name__ == "__main__":
    unittest.main()
