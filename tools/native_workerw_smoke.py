"""本物の Windows デスクトップで、泡・ゼリーが見えているかを確かめる。

窓の中身ではなく画面そのものを撮って判定する。窓が正しく描けていても、
デスクトップの後ろに隠れたり、一部しか覆わなかったりすることがあるため。
撮った画像は判定の前に保存し、失敗したときも原因を目で追えるようにする。

使い方（Windows の CI だけ）::

    python -m tools.native_workerw_smoke --out smoke-captures

窓を最小化してデスクトップの絵を差し替えるので、CI の外では動かない。
"""
import argparse
import ctypes
import faulthandler
import os
from pathlib import Path
import sys
import threading
import time
import traceback

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageGrab

MODES = ("bubble", "jelly")

#: 元の壁紙と見分けやすい背景色の候補。元の壁紙から一番遠い色を使う。
BACKGROUNDS = ((150, 90, 20), (20, 110, 90), (120, 30, 110))
#: 試験用エリアの枠。演出の色と紛れない純色にし、不透明で太く描く。
BORDER_COLOR = (0, 255, 0)
BORDER_WIDTH = 6

#: 「別の絵になった」とみなす差と、「動いた」とみなす差（0-255）。
#: 動きは半透明の縁に出るので、小さい差まで拾う。
CHANGED = 24
MOVED = 8

#: デスクトップが見えているかを調べる升目の大きさ（画素）。
TILE = 32
#: 画面のうち、これだけデスクトップが見えていなければ判定できない。
MIN_VISIBLE = 0.5
#: 画面を縦横 4 つに区切った各部分の下限。アイコンの分だけ緩くする。
ZONE_MIN = 0.6
#: 画面の端の 1 列は、ほぼ全部が覆われていること。
EDGE_MIN = 0.9
#: エリアの縁の周りで動きを見る幅と、続けて撮った 2 枚の間に、そこで動く
#: 面積の下限。動くのは体だけなので、画面全体の割合では薄まってしまう。
MOTION_REACH = 12
MOTION_MIN = 0.01
#: 枠が rect の辺から離れてよい幅（外側、内側の画素）。泡・ゼリーの縁は、
#: ふだんから少し外へ張り出し、その上で揺れるため。
BORDER_OUT, BORDER_IN = 40, 8
#: 上の幅はどれも、短い辺がこの画素数までの画面での値。揺れ幅は画面の
#: 細かさに合わせて広がるので、それより細かい画面では同じ割合で広げる。
USUAL_HEIGHT = 1080
#: ウィンドウの周りで判定から外す幅（画素）
SHADOW = 4
#: 止めたあと、元の壁紙と違ってよい面積の上限。
LEFTOVER_MAX = 0.02
#: アイコンを包むエリアで、アイコンの画素が元のまま残る割合と、アイコンの
#: 無い画素が塗り変わる割合の下限。アイコンの文字の影は半透明で色が変わる
#: ので、残る割合は 1 にならない。泡は膜が薄く、中ほどは背景とほぼ同じ色
#: なので、塗り変わる割合は低い（実機で泡が約 41%、ゼリーが約 99%）。
ICON_KEPT_MIN = 0.6
ICON_BEHIND_MIN = 0.25
#: アイコン 1 つが占める大きさ（画素）の目安。エリアの広さを決めるのに使う。
ICON_CELL = (100, 110)
#: CI には GPU が無く CPU で描くので、目標の 60 より低い所に置く。
MIN_FPS = 20.0


# ---------------------------------------------------------------------------
# 絵の判定（Windows 以外でも試験できる部分）
# ---------------------------------------------------------------------------

def changed_mask(before, after, threshold):
    """2 枚の差が threshold を超える画素を 255 にした L 画像を返す。"""
    red, green, blue = ImageChops.difference(
        before.convert("RGB"), after.convert("RGB")).split()
    largest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    return largest.point([255 if v > threshold else 0 for v in range(256)])


def share(mask, visible):
    """visible の中で mask が立っている割合。見える所が無ければ None。"""
    total = visible.histogram()[255]
    if not total:
        return None
    return ImageChops.darker(mask, visible).histogram()[255] / total


def coverage_problems(mask, visible, monitor):
    """1 画面を演出が覆っているかを調べ、足りない所を文で返す。

    全体の割合だけでは、端の隙間や片隅だけの表示を見落とす。
    区切りごとと、見えている範囲の四辺を別々に見る。
    """
    mask, visible = mask.crop(monitor), visible.crop(monitor)
    width, height = mask.size
    seen = visible.histogram()[255] / (width * height)
    if seen < MIN_VISIBLE:
        return [f"デスクトップが {seen:.0%} しか見えず、判定できません"]
    parts = {}
    for row in range(4):
        for col in range(4):
            parts[f"区画 {col + 1},{row + 1}"] = (ZONE_MIN, (
                width * col // 4, height * row // 4,
                width * (col + 1) // 4, height * (row + 1) // 4))
    x0, y0, x1, y1 = visible.getbbox()
    parts["左端"] = (EDGE_MIN, (x0, y0, x0 + 1, y1))
    parts["右端"] = (EDGE_MIN, (x1 - 1, y0, x1, y1))
    parts["上端"] = (EDGE_MIN, (x0, y0, x1, y0 + 1))
    parts["下端"] = (EDGE_MIN, (x0, y1 - 1, x1, y1))
    lacking = []
    for name, (minimum, box) in parts.items():
        covered = share(mask.crop(box), visible.crop(box))
        if covered is not None and covered < minimum:
            lacking.append(f"{name} {covered:.0%}")
    if lacking:
        return ["演出が覆い切っていません（" + "、".join(lacking) + "）"]
    return []


def border_mask(image):
    """枠の色の画素を 255 にした L 画像を返す。"""
    plain = Image.new("RGB", image.size, BORDER_COLOR)
    return ImageChops.invert(changed_mask(plain, image, 40))


def fineness(monitor):
    """monitor（左, 上, 右, 下）で、縁を探す幅に掛ける倍率。"""
    left, top, right, bottom = monitor
    return max(1.0, min(right - left, bottom - top) / USUAL_HEIGHT)


def outline_motion(before, after, visible, scale=1.0):
    """体の縁の周りで、2 枚の間に動いた割合。縁が見えなければ 0。

    エリアの場所を知らなくても測れるよう、縁は枠の色から見つける。
    """
    near = border_mask(before)
    # 1 画素ずつ広げる。一度に広げるのと同じ結果で、細かい画面でも速い。
    for _ in range(round(MOTION_REACH * scale)):
        near = near.filter(ImageFilter.MaxFilter(3))
    return share(changed_mask(before, after, MOVED),
                 ImageChops.darker(near, visible)) or 0.0


def border_shares(image, rect, visible, scale=1.0):
    """rect の四辺に沿って枠が見つかる割合を (上, 下, 左, 右) で返す。

    角は丸いので各辺の中央 6 割を見る。縁は揺れるため、辺に沿った 1 画素
    ごとに、BORDER_OUT と BORDER_IN の幅の帯の中に枠の色があるかを数える。
    帯がほかのウィンドウに掛かる所は数えず、全部隠れた辺は None にする。
    """
    x0, y0, x1, y1 = rect
    outer, inner = round(BORDER_OUT * scale), round(BORDER_IN * scale)
    dx, dy = (x1 - x0) // 5, (y1 - y0) // 5
    # (帯, つぶす向き)。横の辺は縦に、縦の辺は横につぶして 1 列にする。
    bands = (
        ((x0 + dx, y0 - outer, x1 - dx, y0 + inner), True),
        ((x0 + dx, y1 - inner, x1 - dx, y1 + outer), True),
        ((x0 - outer, y0 + dy, x0 + inner, y1 - dy), False),
        ((x1 - inner, y0 + dy, x1 + outer, y1 - dy), False),
    )
    mask = border_mask(image)
    result = []
    for (left, top, right, bottom), flat in bands:
        box = (max(0, left), max(0, top),
               min(image.width, right), min(image.height, bottom))
        size = (box[2] - box[0], 1) if flat else (1, box[3] - box[1])
        # 平均が 0 でなければ帯の中に枠があり、255 なら帯の全部が見えている。
        found = mask.crop(box).resize(size, Image.Resampling.BOX) \
            .point([0] + [255] * 255)
        seen = visible.crop(box).resize(size, Image.Resampling.BOX) \
            .point([0] * 255 + [255])
        result.append(share(found, seen))
    return tuple(result)


def border_fits(shares):
    """見えている辺が全部 rect に合っているか。

    縦と横の位置をどちらも確かめるため、縦横それぞれ 1 辺は見えていること。
    """
    top, bottom, left, right = shares
    seen = [value for value in shares if value is not None]
    return ((top is not None or bottom is not None)
            and (left is not None or right is not None)
            and min(seen) >= EDGE_MIN)


def icon_layers(before, after, rect):
    """rect の中で、アイコンが手前に残った割合と、その後ろが塗られた割合。

    before は、演出が単色の背景を描き、エリアがまだ別の場所にある間の画面。
    いちばん多い色を背景とみなし、それと違う画素をアイコンとする。演出の前の
    画面は壁紙が写真のことがあり、アイコンを見分けられないので使わない。
    アイコンの画素が after でも同じなら、エリアはアイコンの後ろに描かれている。
    アイコンが 1 画素も無ければ None を返す。
    """
    old, new = before.crop(rect).convert("RGB"), after.crop(rect).convert("RGB")
    wall = max(old.getcolors(old.width * old.height))[1]
    icons = changed_mask(Image.new("RGB", old.size, wall), old, CHANGED)
    changed = changed_mask(old, new, CHANGED)
    kept = share(ImageChops.invert(changed), icons)
    if kept is None:
        return None
    return kept, share(changed, ImageChops.invert(icons)) or 0.0


def icon_rect(points, monitor):
    """アイコンの座標の並びを包む矩形を、monitor の中に収めて返す。"""
    x0, y0, x1, y1 = monitor
    return (max(x0, min(x for x, _ in points) - 24),
            max(y0, min(y for _, y in points) - 24),
            min(x1, max(x for x, _ in points) + ICON_CELL[0]),
            min(y1, max(y for _, y in points) + ICON_CELL[1]))


def border_box(image):
    """枠の色の画素を囲む範囲。ずれたときに、どこに出たかを示す。"""
    return border_mask(image).getbbox()


def pick_background(before):
    """元の壁紙と違う画素が一番多くなる背景色を選ぶ。"""
    def distance(color):
        plain = Image.new("RGB", before.size, color)
        return changed_mask(before, plain, CHANGED).histogram()[255]

    return max(BACKGROUNDS, key=distance)


def area_group(rect):
    """アイコンの位置から作られるエリアと同じ形の、試験用の 1 件。"""
    return [{"name": "試験エリア", "color": "#00ff00",
             "items": ["見積もり.xlsx", "メモ帳"], "rect": rect}]


def sample_rects(monitor):
    """離れた 2 か所を返す。アイコンの並ぶ左側は避ける。

    縁の揺れる幅まで離し、片方の縁をもう片方の縁と読み違えないようにする。
    """
    x0, y0, x1, y1 = monitor
    width, height = x1 - x0, y1 - y0

    def rect(left, top, right, bottom):
        return (x0 + int(width * left), y0 + int(height * top),
                x0 + int(width * right), y0 + int(height * bottom))

    return rect(.45, .15, .75, .42), rect(.55, .58, .90, .86)


# ---------------------------------------------------------------------------
# デスクトップの読み取り（Windows 専用）
# ---------------------------------------------------------------------------

class Desktop:
    """画面を撮り、そのうちデスクトップが見えている所を調べる。"""

    def __init__(self):
        from ctypes import wintypes as w

        self._w = w
        # livewall の argtypes の宣言と混ざらないよう、別の入れ物で開く。
        user = self._user = ctypes.WinDLL("user32", use_last_error=True)
        user.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
        user.FindWindowW.restype = w.HWND
        user.WindowFromPoint.argtypes = [w.POINT]
        user.WindowFromPoint.restype = w.HWND
        user.GetAncestor.argtypes = [w.HWND, w.UINT]
        user.GetAncestor.restype = w.HWND
        user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        user.SendMessageTimeoutW.argtypes = [
            w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
            ctypes.c_void_p]
        user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        if not user.FindWindowW("Progman", None):
            raise RuntimeError("BLOCKED: no interactive Explorer Progman")
        # 撮った画素と座標を合わせるため、このスレッドを実画素で動かす。
        # 演出は別のスレッドで動かすので、演出の側の扱いは変えない。
        user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        metric = user.GetSystemMetrics
        self.origin = (metric(76), metric(77))
        self.size = (metric(78), metric(79))
        #: 撮った画像の中での主モニターの範囲。
        self.primary = (-self.origin[0], -self.origin[1],
                        metric(0) - self.origin[0],
                        metric(1) - self.origin[1])
        self.monitors = self._monitors()

    def _monitors(self):
        from areamarker.livewall import enumerate_monitors

        left, top = self.origin
        return [(m.x - left, m.y - top, m.right - left, m.bottom - top)
                for m in enumerate_monitors()] or [self.primary]

    def scale(self):
        return self._user.GetDpiForSystem() / 96

    def notification_state(self):
        """ロック中(1)と全画面(3)では演出が休むので、記録に残す。"""
        state = ctypes.c_int(0)
        ctypes.windll.shell32.SHQueryUserNotificationState(
            ctypes.byref(state))
        return state.value

    def clear(self):
        """開いている窓を最小化して、デスクトップを見えるようにする。"""
        tray = self._user.FindWindowW("Shell_TrayWnd", None)
        if tray:
            # WM_COMMAND 419: タスクバーの「すべて最小化」と同じ指示。
            self._user.SendMessageTimeoutW(
                tray, 0x0111, 419, 0, 0x0002, 2000, None)
            time.sleep(1.5)

    def grab(self):
        image = ImageGrab.grab(all_screens=True,
                               include_layered_windows=True).convert("RGB")
        if image.size != self.size:
            raise RuntimeError(
                f"撮った大きさ {image.size} が画面 {self.size} と違います")
        return image

    def _is_desktop(self, x, y, known):
        hwnd = self._user.WindowFromPoint(
            self._w.POINT(x + self.origin[0], y + self.origin[1]))
        root = self._user.GetAncestor(hwnd, 2) if hwnd else None
        if root not in known:
            name = ctypes.create_unicode_buffer(64)
            if root:
                self._user.GetClassNameW(root, name, 64)
            known[root] = name.value in ("Progman", "WorkerW")
        return known[root]

    def visible(self):
        """デスクトップが見えている所を 255 にした L 画像を返す。

        タスクバーや残った窓を判定から外すため。升目の四隅と中央が
        すべてデスクトップのときだけ、見えている升目とする。
        """
        width, height = self.size
        mask = Image.new("L", self.size, 0)
        draw = ImageDraw.Draw(mask)
        known = {}
        for y0 in range(0, height, TILE):
            y1 = min(y0 + TILE, height) - 1
            for x0 in range(0, width, TILE):
                x1 = min(x0 + TILE, width) - 1
                points = ((x0, y0), (x1, y0), (x0, y1), (x1, y1),
                          ((x0 + x1) // 2, (y0 + y1) // 2))
                if all(self._is_desktop(x, y, known) for x, y in points):
                    draw.rectangle([x0, y0, x1, y1], fill=255)
        # ウィンドウの縁と影は、当たり判定の外側にも数画素はみ出す。
        return mask.filter(ImageFilter.MinFilter(SHADOW * 2 + 1))


class Session(threading.Thread):
    """トレイと同じく、作る・回す・片付けるを 1 本のスレッドで行う。"""

    def __init__(self, factory, groups, config):
        super().__init__(daemon=True)
        self._factory = factory
        self._groups = groups
        self._config = config
        self.stopping = threading.Event()
        self.started = threading.Event()
        self.wallpaper = None
        self.result = None
        self.error = None

    def run(self):
        try:
            self.wallpaper = self._factory(
                None, groups=self._groups, config=self._config,
                stop_event=self.stopping)
            self.result = self.wallpaper.start()
            self.started.set()
            if self.result.ok:
                self.wallpaper.pump_messages()
        except Exception:
            self.error = traceback.format_exc()
        finally:
            try:
                if self.wallpaper is not None:
                    self.wallpaper.stop()
            except Exception:
                self.error = (self.error or "") + traceback.format_exc()
            self.started.set()


# ---------------------------------------------------------------------------
# 1 種類ぶんの確認
# ---------------------------------------------------------------------------

def _wait_for_border(desktop, rect, visible, timeout):
    """枠が rect に出るまで撮り直す。最後の 1 枚と四辺の割合を返す。"""
    deadline = time.monotonic() + timeout
    scale = fineness(desktop.primary)
    while True:
        image = desktop.grab()
        found = border_shares(image, rect, visible, scale)
        if border_fits(found) or time.monotonic() >= deadline:
            return image, found
        time.sleep(0.1)


def _observe(mode, desktop, session, before, out, rects):
    """動いている間の判定。見つけた問題を文のリストで返す。"""
    wallpaper = session.wallpaper
    problems = []
    print(f"{mode}: form={wallpaper.form}", flush=True)

    # 画面を撮る間は描画が遅れるので、コマ数は撮らない時間に数える。
    time.sleep(0.5)
    count, since = wallpaper.frame_count, time.monotonic()
    time.sleep(2)
    fps = (wallpaper.frame_count - count) / (time.monotonic() - since)
    print(f"{mode}: {fps:.1f} fps", flush=True)
    if fps < MIN_FPS:
        problems.append(f"コマ数が {fps:.1f} fps しかありません")

    frames = [desktop.grab()]
    frames[0].save(out / f"{mode}-1-first.png")
    for _ in range(7):
        time.sleep(0.25)
        frames.append(desktop.grab())
    frames[-1].save(out / f"{mode}-2-last.png")
    visible = desktop.visible()

    scale = fineness(desktop.primary)
    moved = [outline_motion(a, b, visible, scale)
             for a, b in zip(frames, frames[1:])]
    print(f"{mode}: motion " + " ".join(f"{m:.2%}" for m in moved),
          flush=True)
    if sum(m >= MOTION_MIN for m in moved) < len(moved) * 0.8:
        problems.append("エリアの縁が動いていません")

    mask = changed_mask(before, frames[-1], CHANGED)
    for index, monitor in enumerate(desktop.monitors, 1):
        covered = share(mask.crop(monitor), visible.crop(monitor)) or 0.0
        print(f"{mode}: monitor {index} covered {covered:.1%}", flush=True)
        problems += [f"画面 {index} {text}" for text in
                     coverage_problems(mask, visible, monitor)]

    first, second = rects
    found = border_shares(frames[-1], first, visible, scale)
    print(f"{mode}: area {first} drawn {border_box(frames[-1])}", flush=True)
    if not border_fits(found):
        problems.append(f"エリアが {first} に描かれていません（四辺 {found}）")

    # デスクトップの変化を反映するときと同じ差し替え。動きは止まらない。
    count = wallpaper.frame_count
    wallpaper.update_groups(area_group(_to_screen(desktop, second)))
    image, found = _wait_for_border(desktop, second, visible, 3)
    image.save(out / f"{mode}-3-updated.png")
    print(f"{mode}: updated area {second} drawn {border_box(image)}",
          flush=True)
    if not border_fits(found):
        problems.append(f"差し替えたエリアが {second} に出ません（四辺 {found}）")
    if any((value or 0.0) > 1 - EDGE_MIN
           for value in border_shares(image, first, visible, scale)):
        problems.append("差し替える前のエリアが残っています")
    time.sleep(0.5)
    if wallpaper.frame_count <= count:
        problems.append("エリアを差し替えたあと、動きが止まりました")
    problems += _check_icons(mode, desktop, wallpaper, image, out)
    if not session.is_alive():
        problems.append("止めていないのに演出が終わりました")
    return problems


def _check_icons(mode, desktop, wallpaper, before, out):
    """本物のアイコンを包むエリアを出し、アイコンが手前に残るかを見る。"""
    from areamarker import positions

    found = positions.read_icon_positions()
    left, top = desktop.origin
    x0, y0, x1, y1 = desktop.primary
    points = [(icon["x"] - left, icon["y"] - top) for icon in found or ()]
    points = [(x, y) for x, y in points if x0 <= x < x1 and y0 <= y < y1]
    if not points:
        return ["デスクトップのアイコンを読めず、前後を確かめられません"]
    rect = icon_rect(points, desktop.primary)
    wallpaper.update_groups(area_group(_to_screen(desktop, rect)))
    time.sleep(1.5)
    image = desktop.grab()
    image.save(out / f"{mode}-5-icons.png")
    layers = icon_layers(before, image, rect)
    if layers is None:
        return [f"{rect} にアイコンが写っていません"]
    kept, behind = layers
    print(f"{mode}: icons {len(points)} in {rect} kept {kept:.1%} "
          f"behind {behind:.1%}", flush=True)
    problems = []
    if behind < ICON_BEHIND_MIN:
        problems.append(f"アイコンの後ろにエリアが出ていません（{behind:.1%}）")
    if kept < ICON_KEPT_MIN:
        problems.append(f"エリアがアイコンの上に重なっています（{kept:.1%}）")
    return problems


def _to_screen(desktop, rect):
    """画像の中の座標を画面の座標に直す（主モニターの左上が 0,0）。"""
    left, top = desktop.origin
    x0, y0, x1, y1 = rect
    return (x0 + left, y0 + top, x1 + left, y1 + top)


def _check_restored(mode, desktop, before, out):
    """最後の 1 コマが残っていないかを、元の壁紙と比べて確かめる。"""
    deadline = time.monotonic() + 3
    while True:
        after = desktop.grab()
        # 判定できる所が無いときは、戻ったとはみなさない。
        left = share(changed_mask(before, after, CHANGED), desktop.visible())
        if ((left is not None and left <= LEFTOVER_MAX)
                or time.monotonic() >= deadline):
            break
        time.sleep(0.2)
    after.save(out / f"{mode}-4-stopped.png")
    if left is None:
        return ["止めたあとにデスクトップが見えず、判定できません"]
    print(f"{mode}: after stop {left:.2%} differs", flush=True)
    if left > LEFTOVER_MAX:
        return [f"止めたあとも画面の {left:.0%} が元の壁紙に戻りません"]
    return []


def check_mode(mode, factory, desktop, before, out):
    """1 種類を動かして止め、見つけた問題をすべて返す。

    CI の実行回数を減らすため、最初の問題で止めずに全部を集める。
    """
    rects = sample_rects(desktop.primary)
    config = {
        "animated_effect": mode,
        "background": pick_background(before),
        "border_color": BORDER_COLOR,
        "border_width": BORDER_WIDTH,
        "border_opacity": 100,
    }
    session = Session(factory, area_group(_to_screen(desktop, rects[0])),
                      config)
    problems = []
    session.start()
    try:
        if not session.started.wait(20):
            problems.append("20 秒たっても始まりません")
        elif session.result is not None and not session.result.ok:
            problems.append(f"始められません: {session.result.message}")
        elif session.error is None:
            problems += _observe(mode, desktop, session, before, out, rects)
    except Exception:
        problems.append(f"確認の途中で失敗しました\n{traceback.format_exc()}")
    finally:
        session.stopping.set()
        session.join(10)
    if session.is_alive():
        problems.append("合図から 10 秒たっても止まりません")
    if session.error:
        problems.append(f"演出のスレッドで失敗しました\n{session.error}")
    failure = getattr(session.wallpaper, "failure", None)
    if failure:
        problems.append(f"演出が自分から止まりました: {failure}")
    try:
        problems += _check_restored(mode, desktop, before, out)
    except Exception:
        problems.append(f"止めたあとを確認できません\n{traceback.format_exc()}")
    return [f"{mode}: {text}" for text in problems]


def _print_environment(desktop):
    """実機でしか分からないことを、失敗したときの手がかりに残す。"""
    import winreg

    from areamarker import render

    version = sys.getwindowsversion()
    names = {}
    with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        for name in ("ProductName", "DisplayVersion", "UBR"):
            try:
                names[name] = winreg.QueryValueEx(key, name)[0]
            except OSError:
                names[name] = "?"
    print(f"OS: {names['ProductName']} {names['DisplayVersion']} "
          f"build {version.major}.{version.minor}.{version.build}"
          f".{names['UBR']}")
    print(f"screen: origin={desktop.origin} size={desktop.size} "
          f"monitors={desktop.monitors} scale={desktop.scale():.2f} "
          f"state={desktop.notification_state()}")
    for path in dict.fromkeys(render._CJK_FONT_CANDIDATES
                              + render._CJK_FONT_BOLD_CANDIDATES):
        if os.path.isabs(path):
            print(f"font: {'found' if os.path.exists(path) else 'none '} "
                  f"{path}")
    sys.stdout.flush()


def main(argv=None):
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise RuntimeError("Only run this smoke on an isolated Windows CI runner")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="smoke-captures",
                        help="撮った画像を置くフォルダ")
    out = Path(parser.parse_args(argv).out)
    # 描画の部品は ctypes で呼ぶので、落ちたときも場所が分かるようにする。
    faulthandler.enable()
    desktop = Desktop()
    out.mkdir(parents=True, exist_ok=True)
    _print_environment(desktop)
    desktop.clear()
    before = desktop.grab()
    before.save(out / "0-before.png")

    from areamarker.livewall import LiveWallpaper

    problems = []
    for mode in MODES:
        problems += check_mode(mode, LiveWallpaper, desktop, before, out)
    for text in problems:
        print(f"NG {text}", flush=True)
    if not problems:
        print("OK: 動き・覆う範囲・エリアの位置・アイコンの前後・"
              "止めたあとの戻りを確認しました")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
