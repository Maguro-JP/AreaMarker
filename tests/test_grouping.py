"""アイコンのまとめ方と、登録したグループの試験。"""

import itertools
import random
import unittest
from unittest.mock import patch

from areamarker import cli, config, settings
from areamarker.grouping import (
    DEFAULT_GROUPING, normalize_grouping, normalize_groups,
)
from areamarker.monitors import Monitor
from areamarker.positions import areas_from_positions
from areamarker.scan import Item

SCREEN = Monitor(0, 0, 1920, 1080, primary=True)
WIDE, TALL = 100, 110


def desk(*spots, kinds=None):
    """(列, 段) の並びから、升目に置いたアイコンを作る。名前は a, b, c…。"""
    made = []
    for index, (column, row) in enumerate(spots):
        x, y = 200 + column * WIDE, 150 + row * TALL
        made.append({
            "name": chr(ord("a") + index), "x": x, "y": y,
            "kind": kinds[index] if kinds else "app", "cell": (WIDE, TALL),
            "rect": (x - 14, y - 2, x + 60, y + 88)})
    return made


def together(icons, registered=(), **rule):
    """まとまりを、名前をつないだ文字の一覧で返す。"""
    return sorted("".join(sorted(group["items"])) for group in areas_from_positions(
        icons, [SCREEN], rule=rule, registered=registered))


def group(name, *items, **rest):
    return {"name": name, "items": list(items), **rest}


class DirectionTest(unittest.TestCase):
    ACROSS = desk((0, 0), (1, 0))
    DOWN = desk((0, 0), (0, 1))
    SLANT = desk((0, 0), (1, 1))

    def test_side_by_side_joins_and_slanted_does_not_by_default(self):
        self.assertEqual(together(self.ACROSS), ["ab"])
        self.assertEqual(together(self.DOWN), ["ab"])
        self.assertEqual(together(self.SLANT), ["a", "b"])
        self.assertEqual(together(desk((1, 0), (0, 1))), ["a", "b"])

    def test_each_direction_follows_its_own_switch(self):
        cases = {"horizontal": self.ACROSS, "vertical": self.DOWN,
                 "diagonal": self.SLANT}
        for flags in itertools.product((True, False), repeat=3):
            rule = dict(zip(cases, flags))
            for key, icons in cases.items():
                with self.subTest(rule=rule, key=key):
                    self.assertEqual(together(icons, **rule),
                                     ["ab"] if rule[key] else ["a", "b"])

    def test_icons_placed_by_hand_are_judged_by_the_nearest_cell(self):
        icons = desk((0, 0), (1, 0))
        icons[1]["y"] += 40
        icons[1]["rect"] = tuple(
            edge + 40 * (at % 2) for at, edge in enumerate(icons[1]["rect"]))
        self.assertEqual(together(icons), ["ab"])
        self.assertEqual(together(icons, horizontal=False), ["a", "b"])

    def test_gap_reaches_over_empty_cells_only(self):
        apart = desk((0, 0), (2, 0))
        self.assertEqual(together(apart), ["a", "b"])
        self.assertEqual(together(apart, gap=1), ["ab"])
        self.assertEqual(together(desk((0, 0), (3, 0)), gap=1), ["a", "b"])
        # 間に別の種類があるときは、またいでつなげない。
        between = desk((0, 0), (2, 0), (1, 0), kinds=("app", "app", "image"))
        self.assertEqual(together(between, unit="kind", gap=1), ["a", "b", "c"])

    def test_kinds_stay_apart_when_asked(self):
        icons = desk((0, 0), (1, 0), (2, 0), kinds=("app", "app", "image"))
        self.assertEqual(together(icons), ["abc"])
        self.assertEqual(together(icons, unit="kind"), ["ab", "c"])

    def test_single_icons_can_be_left_out(self):
        icons = desk((0, 0), (1, 0), (5, 5))
        self.assertEqual(together(icons), ["ab", "c"])
        self.assertEqual(together(icons, singles=False), ["ab"])

    def test_padding(self):
        for padding, pad in ((0, 0), (40, 40)):
            made, = areas_from_positions(desk((0, 0)), [SCREEN],
                                         rule={"padding": padding})
            self.assertEqual(made["rect"],
                             (186 - pad, 148 - pad, 260 + pad, 238 + pad))
            self.assertEqual(made["pad"], pad)


class FrameTest(unittest.TestCase):
    """枠が、ほかのアイコンにも、ほかの枠にも重ならないこと。"""

    def test_no_frame_covers_the_icon_of_another(self):
        rng = random.Random(4)
        cells = list(itertools.product(range(7), range(5)))
        for number in range(600):
            spots = rng.sample(cells, rng.randint(2, 22))
            icons = desk(*spots, kinds=[
                rng.choice(("app", "image", "folder")) for _ in spots])
            rule = {"unit": rng.choice(("near", "kind")),
                    "vertical": rng.random() < 0.7,
                    "gap": rng.choice((0, 0, 1)),
                    "padding": rng.choice((0, 24, 64))}
            registered = [group("Mine", *(icon["name"] for icon in icons
                                          if rng.random() < 0.3))]
            made = areas_from_positions(icons, [SCREEN], rule=rule,
                                        registered=registered)
            boxes = {icon["name"]: icon["rect"] for icon in icons}
            self.assertEqual(sorted(name for one in made for name in one["items"]),
                             sorted(boxes))
            for one in made:
                x0, y0, x1, y1 = one["rect"]
                for name, box in boxes.items():
                    apart = (box[2] <= x0 or box[0] >= x1
                             or box[3] <= y0 or box[1] >= y1)
                    with self.subTest(number=number, spots=spots, rule=rule):
                        if name in one["items"]:
                            self.assertTrue(x0 <= box[0] and y0 <= box[1]
                                            and box[2] <= x1 and box[3] <= y1)
                        else:
                            self.assertTrue(apart, (one, name, box))
            for one, other in itertools.combinations(made, 2):
                a, b = one["rect"], other["rect"]
                self.assertTrue(a[2] <= b[0] or b[2] <= a[0]
                                or a[3] <= b[1] or b[3] <= a[1],
                                (number, a, b))

    def test_bent_rows_are_kept_whole_when_asked(self):
        bent = desk((0, 0), (0, 1), (1, 1), (2, 1), (2, 0), (1, 0),
                    kinds=["app"] * 5 + ["image"])
        self.assertEqual(together(bent, unit="kind", clear=False), ["abcde", "f"])
        self.assertGreater(len(together(bent, unit="kind")), 2)


class RegisteredTest(unittest.TestCase):
    def test_members_join_each_other_whatever_the_kind(self):
        icons = desk((0, 0), (1, 0), (2, 0), kinds=("app", "image", "app"))
        made = areas_from_positions(icons, [SCREEN], registered=[
            group("Work", "A", "b", color="#102030")])
        self.assertEqual([(one["name"], one["items"]) for one in made],
                         [("Work", ["a", "b"]), ("アプリ", ["c"])])
        self.assertEqual(made[0]["color"], "#102030")
        self.assertTrue(made[0]["registered"])

    def test_apart_members_share_a_frame_only_when_asked(self):
        icons, mine = desk((0, 0), (5, 4)), [group("Work", "a", "b")]
        self.assertEqual(together(icons, mine), ["a", "b"])
        self.assertEqual(together(icons, mine, together=True), ["ab"])

    def test_only_registered(self):
        icons = desk((0, 0), (1, 0), (4, 0))
        self.assertEqual(
            together(icons, [group("Work", "a", "b")], unit="groups"), ["ab"])
        self.assertEqual(together(icons, unit="groups"), [])

    def test_hidden_group_is_not_drawn_nor_given_to_others(self):
        icons = desk((0, 0), (1, 0))
        self.assertEqual(
            together(icons, [group("Work", "a", enabled=False)]), ["b"])

    def test_bad_values_become_the_defaults(self):
        for raw in (None, [], "near", {"unit": "x", "gap": -1, "padding": "9",
                                       "horizontal": 1, "singles": None}):
            self.assertEqual(normalize_grouping(raw), DEFAULT_GROUPING)
        self.assertEqual(normalize_groups({"name": "x"}), [])
        self.assertEqual(normalize_groups([
            None, {"name": " "}, group("A", "x", "X", "", color="red"),
            group("A", "y"), group("B", "x", "z", enabled=False)]), [
                {"name": "A", "color": "#FF7A1A", "enabled": True,
                 "items": ["x"]},
                {"name": "B", "color": "#FF7A1A", "enabled": False,
                 "items": ["z"]}])

    def test_kept_through_the_settings_file(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "areamarker.json"
            values = settings.form_values(settings.load_settings(path))
            self.assertEqual(values["grouping"], DEFAULT_GROUPING)
            values["grouping"] = {**DEFAULT_GROUPING, "diagonal": True, "gap": 2}
            values["groups"] = normalize_groups([group("Work", "a")])
            settings.save_form(values, path)
            for loaded in (config.load_config(path),
                           settings.form_values(settings.load_settings(path))):
                self.assertEqual(loaded["grouping"], values["grouping"])
                self.assertEqual(loaded["groups"], values["groups"])

    def test_used_with_and_without_positions(self):
        items = [Item("a.lnk", "app", "/d/a.lnk"), Item("b.txt", "document", "/d/b.txt"),
                 Item("c", "folder", "/d/c")]
        cfg = {**config.default_config(),
               "groups": normalize_groups([group("Work", "a", "B.TXT")]),
               "colors": {"Work": "#000000"}}
        icons = desk((0, 0), (1, 0), (2, 0))
        icons[1]["name"] = "b.txt"
        for positions in (icons, None):
            with patch("areamarker.scan.scan_desktop", lambda: items), \
                    patch("areamarker.positions.read_icon_positions",
                          lambda: positions), \
                    patch("areamarker.monitors.list_monitors", lambda: [SCREEN]):
                made = cli._current_groups(cfg)
                work = made[0]
                self.assertEqual((work["name"], len(work["items"])), ("Work", 2))
                self.assertEqual(work["color"], "#FF7A1A")
                rest = [one["name"] for one in made[1:] if one["items"]]
                self.assertEqual(rest, ["フォルダ"])
                only = cli._current_groups(
                    {**cfg, "grouping": {"unit": "groups"}})
                self.assertEqual([one["name"] for one in only], ["Work"])


if __name__ == "__main__":
    unittest.main()
