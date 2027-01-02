"""アイコンのまとめ方と、登録したグループの試験。"""

import itertools
import random
import time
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

    def test_kinds_stay_apart_unless_asked(self):
        icons = desk((0, 0), (1, 0), (2, 0), kinds=("app", "app", "image"))
        self.assertEqual(together(icons), ["ab", "c"])
        self.assertEqual(together(icons, unit="kind"), ["ab", "c"])
        self.assertEqual(together(icons, unit="near"), ["abc"])

    def test_single_icons_can_be_left_out(self):
        icons = desk((0, 0), (1, 0), (5, 5))
        self.assertEqual(together(icons), ["ab", "c"])
        self.assertEqual(together(icons, singles=False), ["ab"])

    def test_padding(self):
        for pad in (0, 40):
            made, = areas_from_positions(
                desk((0, 0)), [SCREEN], rule={"padding": pad}, names=False)
            self.assertEqual(made["rect"],
                             (186 - pad, 148 - pad, 260 + pad, 238 + pad))
            self.assertEqual([edge[2] for edge in made["edges"]], [pad] * 4)
        # 余白が狭くても、名前を出すなら、読める高さを上に空ける。
        made, = areas_from_positions(desk((0, 0)), [SCREEN], rule={"padding": 0})
        self.assertEqual(made["rect"], (186, 148 - 24, 260, 238))


class BoxTest(unittest.TestCase):
    """いつも四角にしても、ほかのアイコンにも、ほかの枠にも重ならないこと。"""

    def test_no_frame_covers_the_icon_of_another(self):
        rng = random.Random(4)
        cells = list(itertools.product(range(7), range(5)))
        for number in range(600):
            spots = rng.sample(cells, rng.randint(2, 22))
            icons = desk(*spots, kinds=[
                rng.choice(("app", "image", "folder")) for _ in spots])
            rule = {"unit": rng.choice(("near", "kind")), "shape": "box",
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
        self.assertEqual(together(bent, unit="kind"), ["abcde", "f"])
        self.assertGreater(len(together(bent, unit="kind", shape="box")), 2)
        self.assertEqual(together(bent, unit="kind", shape="box", clear=False),
                         ["abcde", "f"])

    def test_others_do_not_reach_across_the_edge_of_one_big_frame(self):
        # a と b の枠の中にある c は、外にある d とはつながらない。
        icons = desk((0, 0), (2, 2), (2, 1), (3, 1))
        mine = [group("Work", "a", "b")]
        self.assertEqual(together(icons, mine), ["a", "b", "cd"])
        self.assertEqual(together(icons, mine, together=True), ["ab", "c", "d"])
        # 見せないグループの枠は、ほかのまとまりも分けない。
        mine[0]["enabled"] = False
        self.assertEqual(together(icons, mine, together=True), ["cd"])

    def test_one_big_frame_holds_the_whole_of_the_icons_inside(self):
        """中のアイコンの文字が長くても、枠の縁が途中を通らないこと。"""
        icons = desk((0, 0), (3, 1), (1, 1))
        left, top, right, bottom = icons[2]["rect"]
        icons[2]["rect"] = (left, top, right, bottom + 5)
        made = areas_from_positions(
            icons, [SCREEN], rule={"together": True},
            registered=[group("Work", "a", "b")])
        rects = {one["name"]: one["rect"] for one in made}
        self.assertEqual(rects["Work"][3], bottom + 5 + 24)
        self.assertLess(rects["アプリ"][3], rects["Work"][3])

    def test_many_icons_on_one_spot_make_one_frame(self):
        """並べ終える前の Windows は、全部を同じ所に置くことがある。"""
        icons = desk(*[(0, 0)] * 300)
        for index, icon in enumerate(icons):
            icon["name"] = str(index)
        for rule in ({}, {"gap": 2, "shape": "box"}):
            since = time.perf_counter()
            made, = areas_from_positions(icons, [SCREEN], rule=rule)
            self.assertEqual(len(made["items"]), 300)
            # ふつうは 0.2 秒ほど。組ごとに全部を調べ直すと、10 秒を超える。
            self.assertLess(time.perf_counter() - since, 5)

    def test_narrow_slits_in_one_frame_are_filled(self):
        """空いた升目を渡る帯と、その下のアイコンの間に、細い隙間を残さない。"""
        for shape in (((0, 0), (2, 0), (1, 1), (2, 1)),
                      ((0, 0), (2, 0), (1, 1), (2, 1), (0, 2), (1, 2))):
            made, = areas_from_positions(
                desk(*shape), [SCREEN], rule={"gap": 1}, names=False)
            xs, ys = zip(*(edge[:2] for edge in made["edges"]))
            with self.subTest(count=len(shape)):
                self.assertEqual(len(made["edges"]), 6)
                self.assertGreater(min(
                    abs(one - other) for line in (xs, ys) for one in line
                    for other in line if one != other), 30)

    def test_a_ring_around_another_icon_is_opened(self):
        ring = desk(*((x, y) for y in range(3) for x in range(3)),
                    kinds=["app"] * 4 + ["image"] + ["app"] * 4)
        made = together(ring, unit="kind")
        self.assertIn("e", made)
        self.assertEqual(sorted("".join(made)), list("abcdefghi"))
        self.assertGreater(len(made), 2)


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

    def test_hidden_area_leaves_its_room_to_the_others(self):
        icons = desk((0, 1), (0, 2), kinds=("app", "image"))
        rule = {"unit": "kind"}
        apps, images = areas_from_positions(icons, [SCREEN], rule=rule)
        only, = areas_from_positions(icons, [SCREEN], rule=rule,
                                     hidden={apps["name"]})
        self.assertEqual(only["name"], images["name"])
        # 見えない枠の分だけ、上へ広く取れる。
        self.assertLess(only["rect"][1], images["rect"][1])

    def test_bad_values_become_the_defaults(self):
        for raw in (None, [], "near", {"unit": "x", "gap": -1, "padding": "9",
                                       "horizontal": 1, "singles": None}):
            self.assertEqual(normalize_grouping(raw), DEFAULT_GROUPING)
        self.assertEqual(normalize_groups({"name": "x"}), [])
        self.assertEqual(normalize_groups([
            None, {"name": " \n"}, group("A", "x", "X", "", color="red"),
            group("A", "y"), group("\tB \r\n 2", "x", "z", enabled=False)]), [
                {"name": "A", "color": "#FF7A1A", "enabled": True,
                 "items": ["x"]},
                {"name": "B 2", "color": "#FF7A1A", "enabled": False,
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
                off = cli._current_groups(
                    {**cfg, "areas": {"フォルダ": {"enabled": False}}})
                self.assertEqual([one["name"] for one in off if one["items"]
                                  and one.get("enabled", True)], ["Work"])


if __name__ == "__main__":
    unittest.main()
