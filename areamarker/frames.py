"""エリアの枠の形を決める。

アイコンのまとまりを覆う矩形の集まりから、外側の輪郭（横の辺と縦の辺が交互に
並ぶ多角形）を作り、辺ごとに外へ広げて余白を付ける。広げるのは、隣の枠・枠に
入らないアイコン・画面の端に当たらない所まで。隣の枠との間は、アイコンどうしが
触れていても必ず空ける。名前を書く場所と、泡・ゼリーの輪郭が外へ動いてよい幅も、
ここで決める。

描くことにも Windows にも関わらない、座標の計算だけを置く。座標は実画素で、
y は下へ増える。輪郭は右回りで、最初の辺はいちばん上の横の辺とする。
"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

# 辺の向き。この順に曲がる角は外へ張り出し、逆に曲がる角は内へへこむ。
TOP, RIGHT, BOTTOM, LEFT = range(4)

# ここからの幅と高さは、拡大率 100% のときの画素。
_SPACE = 4              # 隣の枠との間
_CLEAR = 2              # 枠に入らないアイコンとの間
_TOUCH = 8              # 矩形の重なりを、触れているだけとみなす幅
_LEAST_NAME = 14        # これより低い余白には、名前を書かない
_USUAL_NAME = 24        # 名前を書く余白の、ふつうの高さ
_THIN = 20              # 段の間がこれより狭ければ、名前のために線を寄せる
_BESIDE_NAME = 2        # 名前を書く辺と向かい合う枠に、残しておく余白

#: 名前を下に書くときの選ばれにくさ。上に書けるなら上にする。
_BELOW = 0.6


@dataclass(frozen=True)
class Frame:
    """エリア 1 つの枠。

    edges は右回りの辺の並びで、1 辺は (始まりの x, y, アイコンまでの余白,
    揺れて外へ出てよい幅)。name_place は名前を書ける範囲 (左, 上, 右, 下) で、
    書ける余白が無ければ None。
    """

    edges: tuple
    name_place: tuple | None = None

    @property
    def rect(self) -> tuple:
        """枠を囲む矩形 (左, 上, 右, 下)。"""
        return bounds_of([(x, y, x, y) for x, y, *_rest in self.edges])


def bounds_of(rects) -> tuple:
    """矩形の集まりを囲む矩形。"""
    return (min(rect[0] for rect in rects), min(rect[1] for rect in rects),
            max(rect[2] for rect in rects), max(rect[3] for rect in rects))


def box_corners(rect) -> list:
    """矩形の角を、左上から右回りに並べる。"""
    x0, y0, x1, y1 = rect
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def corners_of(rects, solid=()):
    """矩形を合わせた形の外側の角を、右回りに並べる。

    中に空いた穴は埋める。穴の中に solid の点があるときは、埋められないので
    None を返す。rects は、重なるか辺で触れて、ひとつながりになっていること。
    """
    xs = sorted({x for rect in rects for x in (rect[0], rect[2])})
    ys = sorted({y for rect in rects for y in (rect[1], rect[3])})
    column = {x: index for index, x in enumerate(xs, 1)}
    row = {y: index for index, y in enumerate(ys, 1)}
    # 線で区切った升目。周りに 1 マスずつ、外側の空きを付けてある。
    wide, tall = len(xs) + 1, len(ys) + 1
    outside = [[True] * tall for _ in range(wide)]
    filled = [[False] * tall for _ in range(wide)]
    for x0, y0, x1, y1 in rects:
        for at in range(column[x0], column[x1]):
            for down in range(row[y0], row[y1]):
                filled[at][down] = True
                outside[at][down] = False
    # 外の空きをたどり、たどり着けない空きは穴とする。
    reached, todo = {(0, 0)}, [(0, 0)]
    while todo:
        at, down = todo.pop()
        for near in ((at + 1, down), (at - 1, down), (at, down + 1), (at, down - 1)):
            if (0 <= near[0] < wide and 0 <= near[1] < tall
                    and near not in reached and outside[near[0]][near[1]]):
                reached.add(near)
                todo.append(near)
    for x, y in solid:
        place = bisect_right(xs, x), bisect_right(ys, y)
        if place not in reached and not filled[place[0]][place[1]]:
            return None

    following = {}
    for at in range(1, wide - 1):
        for down in range(1, tall - 1):
            if (at, down) in reached:
                continue
            for near, start, end in (
                    ((at, down - 1), (at, down), (at + 1, down)),
                    ((at + 1, down), (at + 1, down), (at + 1, down + 1)),
                    ((at, down + 1), (at + 1, down + 1), (at, down + 1)),
                    ((at - 1, down), (at, down + 1), (at, down))):
                if near in reached:
                    following.setdefault(start, []).append(end)
    first = here = min(following, key=lambda point: (point[1], point[0]))
    heading, made = (0, 0), []
    while not made or here != first:
        # 角だけで触れる所では、同じマスの縁に沿って右へ曲がる。
        turn = here[0] - heading[1], here[1] + heading[0]
        nexts = following[here]
        there = turn if turn in nexts else nexts[0]
        nexts.remove(there)
        going = there[0] - here[0], there[1] - here[1]
        if going != heading:
            made.append((xs[here[0] - 1], ys[here[1] - 1]))
        heading, here = going, there
    return made


@dataclass(slots=True)
class _Edge:
    """枠の辺 1 本。at は横の辺なら y、縦の辺なら x。low と high は辺の範囲。

    frame は枠の番号で、枠に入らないアイコンの辺は None（動かせない）。
    grow は外へ広げる幅、room はそこからさらに動いてよい幅。
    """

    frame: int | None
    side: int
    at: int
    low: int
    high: int
    grow: int = 0
    room: int = 0
    named: bool = False

    @property
    def outward(self) -> int:
        """外へ出る向き。"""
        return 1 if self.side in (RIGHT, BOTTOM) else -1

    @property
    def grown(self) -> int:
        """広げたあとの at。"""
        return self.at + self.outward * self.grow


def _edges(corners, frame) -> list:
    made = []
    for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1]):
        if y0 == y1:
            made.append(_Edge(frame, TOP if x1 > x0 else BOTTOM, y0,
                              min(x0, x1), max(x0, x1)))
        else:
            made.append(_Edge(frame, RIGHT if y1 > y0 else LEFT, x0,
                              min(y0, y1), max(y0, y1)))
    return made


def _facing(edges, reach, touch) -> list:
    """向かい合う辺の組 (間の広さ, 手前の辺, 奥の辺) を、狭い順に返す。"""
    found = []
    for near, far in ((BOTTOM, TOP), (RIGHT, LEFT)):
        others = sorted((edge for edge in edges if edge.side == far),
                        key=lambda edge: edge.at)
        places = [edge.at for edge in others]
        for one in edges:
            if one.side != near:
                continue
            for other in others[bisect_left(places, one.at - touch):
                                bisect_right(places, one.at + reach)]:
                if (min(one.high, other.high) - max(one.low, other.low) > touch
                        and not one.frame is other.frame is None):
                    found.append((other.at - one.at, one, other))
    return sorted(found, key=lambda pair: pair[0])


def notches(corners, across, down) -> list:
    """輪郭の縁どうしが向かい合う、細い切れ込みの矩形。

    横の間は across、縦の間は down より狭い物だけを返す。
    """
    found = []
    for gap, one, other in _facing(_edges(corners, 0), max(across, down), 0):
        low, high = max(one.low, other.low), min(one.high, other.high)
        if gap < (down if one.side == BOTTOM else across):
            found.append((low, one.at, high, other.at) if one.side == BOTTOM
                         else (one.at, low, other.at, high))
    return found


def _slanted(loops, reach, touch) -> list:
    """斜めに向き合う角の組。(横の間, 縦の間, 横の 2 辺, 縦の 2 辺)。

    横の辺どうし・縦の辺どうしでは向かい合わないが、両方へ広げると、角で
    重なる相手を探す。2 辺は、手前（左か上）の枠の物を先にする。
    """
    above, below = [], []
    for loop in loops:
        for before, edge in zip(loop[-1:] + loop, loop):
            if edge.side != (before.side + 1) % 4:
                continue                # 内へへこむ角
            level, upright = (edge, before) if edge.side in (TOP, BOTTOM) \
                else (before, edge)
            (above if level.side == BOTTOM else below).append((level, upright))
    below.sort(key=lambda corner: corner[0].at)
    places = [level.at for level, _upright in below]
    found = []
    for level, upright in above:
        for lower, other in below[bisect_left(places, level.at - touch):
                                  bisect_right(places, level.at + reach)]:
            if upright.side == other.side or level.frame is lower.frame is None:
                continue
            across = (upright, other) if upright.side == RIGHT \
                else (other, upright)
            gap = across[1].at - across[0].at
            if -touch <= gap <= reach:
                found.append((gap, lower.at - level.at, across, (level, lower)))
    return sorted(found, key=lambda pair: max(pair[:2]))


def _settle(one, other, total, name, least=0) -> None:
    """向かい合う 2 辺の name（grow か room）の合計を、total までに減らす。

    余っている方から先に減らす。名前を書く辺があれば、相手に least を残して、
    そちらを広くする。
    """
    first, second = getattr(one, name), getattr(other, name)
    if first + second <= total:
        return
    half = total // 2
    if other.frame is None:
        first = total - second
    elif one.frame is None:
        second = total - first
    elif name == "grow" and one.named != other.named:
        most = max(total - least, half)
        if one.named:
            first = min(first, most)
            second = min(second, total - first)
        else:
            second = min(second, most)
            first = min(first, total - second)
    elif second <= total - half:
        first = total - second
    elif first <= half:
        second = total - first
    else:
        first, second = half, total - half
    setattr(one, name, first)
    setattr(other, name, second)


def _name_gap(gap, unit) -> tuple:
    """段の間 gap のうち、(枠どうしの間, 名前の無い側に残す余白)。"""
    if gap < _THIN * unit:
        return round(_SPACE * unit / 2), 0
    return round(_SPACE * unit), round(_BESIDE_NAME * unit)


def _crossed(edge, uprights, touch) -> bool:
    """横の辺が、別の枠やアイコンの途中を通っているか。

    uprights は、画面の上の縦の辺の全部。
    """
    return any(
        other.low + touch < edge.at < other.high - touch
        and (edge.low - touch <= other.at < edge.high - touch
             if other.side == LEFT else
             edge.low + touch < other.at <= edge.high + touch)
        for other in uprights if other.frame != edge.frame)


def _place_names(loops, facing, widths, uprights, pad, unit) -> None:
    """枠ごとに、名前を書く辺を 1 本選ぶ。書ける余白が無ければ選ばない。

    widths は、文字の高さを 1 としたときの名前の幅。0 なら名前を出さない。
    """
    against = {}
    for gap, one, other in facing:
        against.setdefault(id(one), []).append((gap, other))
        against.setdefault(id(other), []).append((gap, one))
    usual, clear = round(_USUAL_NAME * unit), round(_CLEAR * unit)
    touch = round(_TOUCH * unit)
    for loop, width in sorted(zip(loops, widths), key=lambda pair: (
            min(edge.at for edge in pair[0] if edge.side == TOP),
            min(edge.at for edge in pair[0] if edge.side == LEFT))):
        choices = []
        for edge in loop if width else ():
            if edge.side not in (TOP, BOTTOM):
                continue
            height = min(max(pad, usual), edge.room)
            for gap, other in against.get(id(edge), ()):
                between, least = _name_gap(gap, unit)
                height = min(height, gap - (
                    clear if other.frame is None else
                    between + (min(usual, other.grow) if other.named else least)))
            if height < _LEAST_NAME * unit or _crossed(edge, uprights, touch):
                continue
            size = min(height, usual)
            at = loop.index(edge)
            room = abs(loop[(at + 1) % len(loop)].grown - loop[at - 1].grown)
            fits = min(1.0, max(0.1, room - 12 * unit) / (0.8 * size * width))
            choices.append((size * fits * (1 if edge.side == TOP else _BELOW),
                            edge, height))
        if choices:
            # 見劣りしない中で、いちばん上の辺にする。
            best = max(score for score, *_rest in choices)
            _score, edge, height = min(
                (choice for choice in choices if choice[0] >= 0.9 * best),
                key=lambda choice: (choice[1].at, choice[1].low))
            edge.named, edge.grow = True, height


def _corner(before, edge) -> tuple:
    """2 辺を広げたあとの角 (x, y)。"""
    return (before.grown, edge.grown) if edge.side in (TOP, BOTTOM) \
        else (edge.grown, before.grown)


def _grown_corners(loop) -> list:
    return [_corner(before, edge) for before, edge in zip(loop[-1:] + loop, loop)]


def _untwist(loop) -> None:
    """段差より大きく広げて裏返る所は、段差が無くなる幅まで、広い方を狭める。"""
    at = 0
    while at < len(loop):
        before, edge, after = loop[at - 1], loop[at], loop[(at + 1) % len(loop)]
        over = (before.grown - after.grown) * (
            1 if edge.side in (TOP, RIGHT) else -1)
        at += 1
        if over > 0 and before.side == after.side:
            max(before, after, key=lambda one: one.grow).grow -= over
            at = 0              # 狭めた辺の、反対の端も見直す


def _joined(loop, corners) -> tuple:
    """Frame の edges。段差が無くなって 1 直線になった辺は、1 本にする。"""
    made = []
    for edge, start, end in zip(loop, corners, corners[1:] + corners[:1]):
        if start == end:
            continue
        if made and made[-1][0] == edge.side:
            side, start, *around = made.pop()
            made.append((side, start, *map(min, around, (edge.grow, edge.room))))
        else:
            made.append((edge.side, start, edge.grow, edge.room))
    if made[0][0] == made[-1][0]:       # 最初の辺が、最後の辺の続き
        side, start, *around = made.pop()
        made[0] = (side, start, *map(min, around, made[0][2:]))
    return tuple((*start, *around) for _side, start, *around in made)


def _nested(boxes, shapes) -> list:
    """別の四角い枠の中にある枠を、(番号, 外の枠の番号) で、外の物から返す。"""
    sizes = [((x1 - x0) * (y1 - y0), index)
             for index, (x0, y0, x1, y1) in enumerate(boxes)]
    found = []
    for mine in sorted(sizes, reverse=True):
        box = boxes[mine[1]]
        around = [size for size, other, corners in zip(sizes, boxes, shapes)
                  if size > mine and len(corners) == 4
                  and other[0] <= box[0] and other[1] <= box[1]
                  and box[2] <= other[2] and box[3] <= other[3]]
        if around:
            found.append((mine[1], min(around)[1]))
    return found


def lay_frames(shapes, loose, screen, pad, unit=1.0, widths=None, bulge=0) -> list:
    """1 つのモニターの上の枠を、互いに重ならないように決める。

    :param shapes: 枠ごとの、アイコンを覆う形（corners_of の返す角の並び）。
    :param loose: 枠を広げてはいけないアイコンの矩形。枠に入らない物と、
        ほかの枠を囲むことのある枠の物。
    :param screen: 枠を出してよい範囲 (左, 上, 右, 下)。
    :param pad: アイコンと枠の間に空けたい余白（実画素）。
    :param unit: モニターの拡大率。
    :param widths: 枠ごとの名前の幅（文字の高さを 1 とする）。0 は名前なし。
    :param bulge: 泡・ゼリーの輪郭が、外へ動くことのある最大の幅（実画素）。
    :returns: shapes と同じ順の Frame のリスト。
    """
    loops = [_edges(corners, index) for index, corners in enumerate(shapes)]
    walls = [_edges(box_corners(rect), None) for rect in loose]
    edges = [edge for loop in (*loops, *walls) for edge in loop]
    clear, space = round(_CLEAR * unit), round(_SPACE * unit)
    touch = round(_TOUCH * unit)
    # 中にある枠は、外の枠のアイコンの範囲から出さない。外の枠の名前に
    # 重ならないようにするため。
    boxes = [bounds_of([corner * 2 for corner in corners]) for corners in shapes]
    nested = _nested(boxes, shapes)
    fields = [screen] * len(loops)
    for index, holder in nested:
        fields[index] = boxes[holder]
    for loop, field in zip(loops, fields):
        for edge in loop:
            # 画面の端まで。端より外のアイコンは、広げずにそのまま囲む。
            edge.room = max(0, edge.outward * (
                field[(edge.side + 1) % 4] - edge.at))
            edge.grow = min(pad, edge.room)
    reach = 2 * (max(pad, round(_USUAL_NAME * unit)) + bulge) + space
    facing = _facing(edges, reach, touch)
    slanted = _slanted((*loops, *walls), reach, touch)

    def between(one, other) -> int:
        return clear if one.frame is None or other.frame is None else space

    # 横を先に決める。名前を書く辺は、決まった長さを見て選ぶ。
    for gap, one, other in facing:
        if one.side == RIGHT:
            _settle(one, other, gap - between(one, other), "grow")
    _place_names(loops, facing, widths or [0] * len(loops),
                 [edge for edge in edges if edge.side in (LEFT, RIGHT)], pad, unit)
    for gap, one, other in facing:
        if one.side != BOTTOM:
            continue
        if one.named != other.named and not (
                one.frame is None or other.frame is None):
            apart, least = _name_gap(gap, unit)
            _settle(one, other, gap - apart, "grow", least)
        else:
            _settle(one, other, gap - between(one, other), "grow")
    for across_gap, down_gap, across, down in slanted:
        apart = between(*across)
        wide = sum(edge.grow for edge in across) - (across_gap - apart)
        tall = sum(edge.grow for edge in down) - (down_gap - apart)
        if wide > 0 and tall > 0:
            # 名前は段の間に書くので、そこを削らずに横で離す。
            if any(edge.named for edge in down) or wide <= tall:
                _settle(*across, across_gap - apart, "grow")
            else:
                _settle(*down, down_gap - apart, "grow")

    # 隣や画面の端のために外の枠が寄った所では、中の枠も内側へ離す。
    for index, holder in nested:
        around = {edge.side: edge.grown for edge in loops[holder]}
        for edge in loops[index]:
            edge.room = min(edge.room, edge.outward * (
                around[edge.side] - edge.at) - space)
            edge.grow = min(edge.grow, edge.room)

    for loop in loops:
        _untwist(loop)
        for edge in loop:
            edge.room = min(bulge, max(0, edge.room - edge.grow))
    for gap, one, other in facing:
        _settle(one, other, max(0, gap - one.grow - other.grow), "room")
    for across_gap, down_gap, across, down in slanted:
        wide = across_gap - sum(edge.grow for edge in across)
        tall = down_gap - sum(edge.grow for edge in down)
        if (sum(edge.room for edge in across) > wide
                and sum(edge.room for edge in down) > tall):
            _settle(*(across if wide >= tall else down),
                    max(0, wide, tall), "room")

    made = []
    for loop in loops:
        corners, place = _grown_corners(loop), None
        for edge, start, end in zip(loop, corners, corners[1:] + corners[:1]):
            # 隣の枠を離したために低くなった余白には、名前を書かない。
            if edge.named and edge.grow >= _LEAST_NAME * unit:
                place = (min(start[0], end[0]), min(edge.at, edge.grown),
                         max(start[0], end[0]), max(edge.at, edge.grown))
        made.append(Frame(_joined(loop, corners), place))
    return made


# ---------------------------------------------------------------------------
# 角の丸い輪郭
# ---------------------------------------------------------------------------

#: 右回りにたどるときの、辺の進む向き。
_AHEAD = {TOP: (1, 0), RIGHT: (0, 1), BOTTOM: (-1, 0), LEFT: (0, -1)}


def edge_side(start, end) -> int:
    """start から end へ進む辺の向き。"""
    if abs(end[0] - start[0]) >= abs(end[1] - start[1]):
        return TOP if end[0] >= start[0] else BOTTOM
    return RIGHT if end[1] >= start[1] else LEFT


def outward_of(side) -> tuple:
    """辺の外へ出る向き (x, y)。"""
    x, y = _AHEAD[side]
    return y, -x


def arc(corner, before, after, radius, steps, power=2.0) -> list:
    """角 1 つを、手前の辺から次の辺まで丸くたどる点。

    1 点は (x, y, 外向きの nx, ny, 内側へ寄せるときに戻る向きの ux, uy)。
    before と after は辺の向き。power は丸め方で、2 なら円、大きいほど四角に
    近い。内へへこむ角では、丸みの中心が外側になる。
    """
    (ax, ay), (bx, by) = outward_of(before), outward_of(after)
    sign = 1 if after == (before + 1) % 4 else -1
    x = corner[0] - sign * radius * (ax + bx)
    y = corner[1] - sign * radius * (ay + by)
    bend = 2 / power
    made = []
    for step in range(steps + 1):
        angle = math.pi / 2 * step / steps
        sin, cos = math.sin(angle), max(0.0, math.cos(angle))
        near, far = cos ** (2 - bend), sin ** (2 - bend)
        size = math.hypot(near, far)
        near, far = near / size, far / size
        ux = cos ** bend * ax + sin ** bend * bx
        uy = cos ** bend * ay + sin ** bend * by
        made.append((x + sign * radius * ux, y + sign * radius * uy,
                     near * ax + far * bx, near * ay + far * by, ux, uy))
    return made


def spaced(length, fine, coarse=math.inf, times=3) -> list:
    """長さ length の辺に置く点の、端からの距離を返す。両端は含めない。

    端では fine、中ほどでは coarse までの間隔にする。間隔が急に変わると、点を
    つないだ曲線が端で行き過ぎるので、隣の times 倍までずつ広げる。
    """
    ends, at, step = [], 0.0, fine
    while step < coarse and 2 * at + times * step <= length:
        at += step
        ends.append(at)
        step *= times
    step = min(step, coarse)
    count = max(1, math.ceil((length - 2 * at) / step))
    return [*ends, *(at + (length - 2 * at) * index / count
                     for index in range(1, count)),
            *(length - far for far in reversed(ends))]


def name_below(edges, place) -> bool:
    """名前を書く範囲 place が、枠の下の辺に沿っているか（でなければ上の辺）。"""
    if not place:
        return False
    left, _top, right, bottom = place
    return any(y == bottom == end_y and end_x <= left and right <= x
               for (x, y, *_), (end_x, end_y, *_)
               in zip(edges, (*edges[1:], *edges[:1])))


def rounded(edges, radius, inset=0.0) -> list:
    """角を radius で丸めた輪郭を、inset だけ内側へ寄せた点の並びで返す。

    点をなめらかな曲線でつないでも、折れ線でつないでも、同じ形に見える
    細かさにする。radius が 0 なら角の
    点だけを返すので、折れ線でつなぐ。
    """
    corners = [edge[:2] for edge in edges]
    sides = [edge_side(*pair) for pair in zip(corners, corners[1:] + corners[:1])]
    if radius <= 0:
        made = []
        for index, (x, y) in enumerate(corners):
            (ax, ay), (bx, by) = map(outward_of, (sides[index - 1], sides[index]))
            made.append((x - inset * (ax + bx), y - inset * (ay + by)))
        return made
    lengths = [math.dist(*pair) for pair in zip(corners, corners[1:] + corners[:1])]
    radii = [min(radius, 0.5 * min(lengths[index - 1], length))
             for index, length in enumerate(lengths)]
    made = []
    for index, corner in enumerate(corners):
        size = radii[index]
        steps = max(4, math.ceil(size / 3))
        turn = arc(corner, sides[index - 1], sides[index], size, steps)
        made += [(x - inset * ux, y - inset * uy)
                 for x, y, _nx, _ny, ux, uy in turn]
        straight = lengths[index] - size - radii[(index + 1) % len(radii)]
        (dx, dy), (ox, oy) = _AHEAD[sides[index]], outward_of(sides[index])
        x, y = corner[0] - inset * ox, corner[1] - inset * oy
        made += [(x + dx * (size + far), y + dy * (size + far))
                 for far in spaced(straight, max(1.0, 1.6 * size / steps))]
    return made
