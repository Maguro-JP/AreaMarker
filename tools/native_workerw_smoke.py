"""本物の Windows デスクトップで、エリア・泡・ゼリー・動画が見えているかを確かめる。

窓の中身ではなく画面そのものを撮って判定する。窓が正しく描けていても、
デスクトップの後ろに隠れたり、一部しか覆わなかったりすることがあるため。
撮った画像は判定の前に保存し、失敗したときも原因を目で追えるようにする。
利用者の壁紙の設定が、どの段階でも変わっていないことも確かめる。

使い方（Windows の CI だけ）::

    python -m tools.native_workerw_smoke --out smoke-captures

窓を最小化してデスクトップの絵を差し替えるので、CI の外では動かない。
"""
import argparse
import ctypes
import faulthandler
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import traceback

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageGrab

#: 動く演出。
MODES = ("bubble", "jelly")
#: 動かないエリアに、設定のどこを変えて出すか。None の背景は利用者の壁紙。
STILLS = ("areas", "no-names", "own-wallpaper")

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
#: ので、残る割合は 1 にならない。塗り変わる割合は、実機のゼリーで約 99%。
ICON_KEPT_MIN = 0.6
ICON_BEHIND_MIN = 0.25
#: 丸い泡は中が透けるので、塗り変わる割合ではなく、縁の場所で確かめる。縁の点
#: のうち、近く（ROUND_REACH 画素まで）に枠の色がある割合の下限。幅は、揺れで
#: 縁が動く幅の上限と、線の太さから決める。
ROUND_MIN, ROUND_REACH = 0.9, 11
#: アイコンの矩形の中で、アイコンの画素が占める割合の下限。読んだ場所に
#: アイコンがあれば、小さな絵でもこれを超える。
ICON_THERE_MIN = 0.03
#: エリアのすぐ外で、アイコンのはみ出しを探す幅（画素）。
ICON_REACH = 10
#: 名前の文字を探すときに、エリアの内側へ避ける幅（画素）。横は丸い角、
#: 縦は枠の線の分。名前は、線のすぐ内側の余白にある。
TEXT_INSET = 24, BORDER_WIDTH + 2
#: CI には GPU が無く CPU で描くので、目標の 60 より低い所に置く。
MIN_FPS = 20.0
#: 試しに流す動画の 1 秒の枚数と、それに対して描けていてほしい枚数の下限。
VIDEO_FPS, VIDEO_MIN_FPS = 24, 12.0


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


def outline_share(image, outline, visible, scale=1.0):
    """丸い泡の縁の点のうち、近くに枠の色がある割合。見えなければ None。

    outline は bubble_sim.BubbleShape.samples の並び。
    """
    reach = round(ROUND_REACH * scale)
    mask = border_mask(image)
    found = []

    def drawn(x, y):
        return 0 <= x < mask.width and 0 <= y < mask.height \
            and mask.getpixel((x, y))

    for x, y, nx, ny, *_rest in outline:
        if 0 <= x < visible.width and 0 <= y < visible.height \
                and visible.getpixel((int(x), int(y))):
            found.append(any(
                drawn(round(x + nx * step), round(y + ny * step))
                for step in range(-reach, reach + 1)))
    return sum(found) / len(found) if found else None


def icon_problems(image, icons, areas):
    """エリアがアイコンを包んでいるかを、写っている画素で調べる。

    image はアイコンと単色の背景だけの画面。読んだ矩形の数字どうしを比べる
    だけでは、読み方そのもののずれを見落とすため、画面の絵と比べる。
    """
    wall = max(image.getcolors(image.width * image.height))[1]
    drawn = changed_mask(Image.new("RGB", image.size, wall), image, CHANGED)
    problems = []
    for x0, y0, x1, y1 in icons:
        part = drawn.crop((x0, y0, x1, y1))
        if part.histogram()[255] < part.width * part.height * ICON_THERE_MIN:
            problems.append(f"{x0, y0, x1, y1} にアイコンが写っていません")
        if not any(left <= x0 and top <= y0 and x1 <= right and y1 <= bottom
                   for left, top, right, bottom in areas):
            problems.append(f"{x0, y0, x1, y1} のアイコンを包むエリアがありません")
    for left, top, right, bottom in areas:
        around = drawn.copy()
        around.paste(0, (left, top, right, bottom))
        box = around.crop((
            max(0, left - ICON_REACH), max(0, top - ICON_REACH),
            min(image.width, right + ICON_REACH),
            min(image.height, bottom + ICON_REACH))).getbbox()
        if box:
            problems.append(
                f"エリア {left, top, right, bottom} からアイコンがはみ出しています")
    return problems


def has_text(image, rect):
    """動かないエリアの中に、塗りと違う色の物（文字）があるか。"""
    x0, y0, x1, y1 = rect
    across, down = TEXT_INSET
    inside = image.crop((x0 + across, y0 + down,
                         x1 - across, y1 - down)).convert("RGB")
    fill = max(inside.getcolors(inside.width * inside.height))[1]
    drawn = changed_mask(Image.new("RGB", inside.size, fill), inside, CHANGED)
    return drawn.getbbox() is not None


def outside(mask, rects, reach):
    """mask から、rects とその周り reach 画素を除いた物を返す。"""
    rest = mask.copy()
    for x0, y0, x1, y1 in rects:
        rest.paste(0, (x0 - reach, y0 - reach, x1 + reach, y1 + reach))
    return rest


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


def bent_group(rect):
    """area_group の枠を、右上の 4 分の 1 がへこんだ L 字にした物。

    揺れて外へ出る幅は、BORDER_IN の幅の帯に収まる大きさにする。
    """
    x0, y0, x1, y1 = rect
    across, down = (x0 + x1) // 2, (y0 + y1) // 2
    return [{**area_group(rect)[0], "name_place": (x0, y0, across, y0 + 24),
             "edges": tuple((x, y, 24, BORDER_IN - 2) for x, y in (
                 (x0, y0), (across, y0), (across, down), (x1, down),
                 (x1, y1), (x0, y1)))}]


def bent_problems(before, after, rect, visible, scale=1.0):
    """bent_group(rect) の枠が、へこみに沿って描かれているかを調べる。"""
    x0, y0, x1, y1 = rect
    dent = (x0 + x1) // 2, y0, x1, (y0 + y1) // 2
    _top, bottom, left, _right = border_shares(after, dent, visible, scale)
    problems = []
    if any((side or 0.0) < EDGE_MIN for side in (bottom, left)):
        problems.append(
            f"L 字の枠が、へこみに沿っていません（下 {bottom}、左 {left}）")
    reach = round(BORDER_OUT * scale)
    inside = dent[0] + reach, dent[1], dent[2], dent[3] - reach
    drawn = share(changed_mask(before, after, CHANGED).crop(inside),
                  visible.crop(inside))
    if drawn is None or drawn > LEFTOVER_MAX:
        problems.append(f"L 字の枠の、へこんだ所が塗られています（{drawn}）")
    return problems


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
        from areamarker.monitors import list_monitors

        left, top = self.origin
        return [(m.x - left, m.y - top, m.right - left, m.bottom - top)
                for m in list_monitors()] or [self.primary]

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

    def right_click(self, x, y):
        """撮った画像の (x, y) で右クリックする。メニューは close_menu で閉じる。"""
        user = self._user
        user.SetCursorPos(x + self.origin[0], y + self.origin[1])
        time.sleep(0.2)
        user.mouse_event(0x0008, 0, 0, 0, 0)
        time.sleep(0.06)
        user.mouse_event(0x0010, 0, 0, 0, 0)

    def close_menu(self, x, y):
        """(x, y) の右クリックで出るメニューを待ち、閉じる。出たら True。

        最初の 1 回は、出るまでに 1 秒ほど掛かる。早く Esc を押すと、あとから
        出て残る。
        """
        def shown(wanted, seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                # メニューは、押した所の右下へ広がる。
                if self._is_desktop(x + 20, y + 20, {}) != wanted:
                    return True
                time.sleep(0.1)
            return False

        opened = shown(True, 5)
        for _ in range(5):
            self._user.keybd_event(0x1B, 0, 0, 0)
            self._user.keybd_event(0x1B, 0, 0x0002, 0)
            if shown(False, 1):
                break
        time.sleep(0.3)         # 消えるときの動きが終わるまで
        return opened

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


def wallpaper_setting():
    """利用者の壁紙の設定。(SPI_GETDESKWALLPAPER, レジストリの値の辞書)。"""
    import winreg

    text = ctypes.create_unicode_buffer(260)
    ctypes.WinDLL("user32").SystemParametersInfoW(0x0073, 260, text, 0)
    values = {}
    with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
        for name in ("WallPaper", "WallpaperStyle", "TileWallpaper"):
            try:
                values[name] = winreg.QueryValueEx(key, name)[0]
            except OSError:
                values[name] = None
    return text.value, values


def setting_problems(original, when):
    """壁紙の設定が original のままかを調べる。"""
    now = wallpaper_setting()
    if now == original:
        return []
    return [f"{when}に壁紙の設定が変わっています（{original} → {now}）"]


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
                self._groups, self._config, stop_event=self.stopping)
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
# 1 種類ずつの確認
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


def _frame_rate(mode, wallpaper):
    """1 秒に描いたコマの数。画面を撮ると遅れるので、撮らない時間に数える。"""
    count, since = wallpaper.frame_count, time.monotonic()
    time.sleep(2)
    fps = (wallpaper.frame_count - count) / (time.monotonic() - since)
    print(f"{mode}: {fps:.1f} fps", flush=True)
    return fps


def _grab(desktop, out, name):
    image = desktop.grab()
    image.save(out / f"{name}.png")
    return image


def _observe_effect(mode, desktop, session, before, out, rects):
    """泡・ゼリーが動いている間の判定。"""
    wallpaper = session.wallpaper
    problems = []
    time.sleep(0.5)
    fps = _frame_rate(mode, wallpaper)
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
    problems += _check_click(mode, desktop, wallpaper, out, visible, first)

    count = wallpaper.frame_count
    problems += _check_update(mode, desktop, wallpaper, out, visible, rects)
    time.sleep(0.5)
    if wallpaper.frame_count <= count:
        problems.append("エリアを差し替えたあと、動きが止まりました")
    problems += _check_bent(mode, desktop, wallpaper, out, visible, rects)
    return problems + _check_icons(mode, desktop, wallpaper, out)


def _observe_still(mode, desktop, session, before, out, rects):
    """動かないエリアの判定。変わらない間は描き直さないことも見る。"""
    wallpaper = session.wallpaper
    problems = []
    time.sleep(1)               # 出るときのフェードが終わるまで
    if _frame_rate(mode, wallpaper):
        problems.append("変わっていないのに描き直しています")
    image = _grab(desktop, out, f"{mode}-1-first")
    visible = desktop.visible()
    rect = rects[0]
    found = border_shares(image, rect, visible, fineness(desktop.primary))
    print(f"{mode}: area {rect} drawn {border_box(image)}", flush=True)
    if not border_fits(found):
        problems.append(f"エリアが {rect} に描かれていません（四辺 {found}）")

    if mode == "own-wallpaper":
        around = outside(visible, [rect], BORDER_OUT)
        differs = share(changed_mask(before, image, CHANGED), around)
        print(f"{mode}: outside the area differs {differs}", flush=True)
        if differs is None or differs > LEFTOVER_MAX:
            problems.append(f"エリアの外が元のデスクトップと違います（{differs}）")
        return problems
    text = has_text(image, rect)
    print(f"{mode}: text {text}", flush=True)
    if text != (mode == "areas"):
        problems.append("名前が出ています" if text else "名前がありません")
    if mode == "areas":
        problems += _check_update(
            mode, desktop, wallpaper, out, visible, rects)
        problems += _check_bent(mode, desktop, wallpaper, out, visible, rects)
        problems += _check_icons(mode, desktop, wallpaper, out)
    return problems


def _observe_video(mode, desktop, session, before, out, rects):
    """動画が背景の全体で動き、その上にエリアが出ているかの判定。"""
    problems = []
    # 最初のコマが届くまでは、利用者の壁紙が見えている。
    deadline = time.monotonic() + 10
    while (session.wallpaper.frame_count < VIDEO_FPS
           and time.monotonic() < deadline):
        time.sleep(0.2)
    fps = _frame_rate(mode, session.wallpaper)
    if not VIDEO_MIN_FPS <= fps <= VIDEO_FPS * 1.5:
        problems.append(f"動画のコマ数が {fps:.1f} fps です")
    first = _grab(desktop, out, f"{mode}-1-first")
    time.sleep(0.5)
    last = _grab(desktop, out, f"{mode}-2-last")
    visible = desktop.visible()
    for index, monitor in enumerate(desktop.monitors, 1):
        problems += [f"画面 {index} {text}" for text in coverage_problems(
            changed_mask(before, last, CHANGED), visible, monitor)]
    moved = share(changed_mask(first, last, MOVED),
                  outside(visible, [rects[0]], BORDER_OUT)) or 0.0
    print(f"{mode}: moved {moved:.1%}", flush=True)
    if moved < MOTION_MIN:
        problems.append("動画が動いていません")
    found = border_shares(last, rects[0], visible, fineness(desktop.primary))
    if not border_fits(found):
        problems.append(f"動画の上にエリアがありません（四辺 {found}）")
    return problems


def _check_click(mode, desktop, wallpaper, out, visible, rect):
    """エリアを本物の右クリックで押し、泡は割れて戻り、ゼリーは揺れるか。"""
    def swing():
        """ばねの揺れの、いちばん速い所。"""
        return max((abs(speed) for body in wallpaper._scene.sims[mode].bodies
                    for speed in body.speeds), default=0.0)

    calm = swing()
    place = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
    desktop.right_click(*place)
    time.sleep(0.3)
    image, moved = _grab(desktop, out, f"{mode}-8-clicked"), swing()
    problems = [] if desktop.close_menu(*place) \
        else ["右クリックのメニューが出ません"]
    left = border_shares(image, rect, visible, fineness(desktop.primary))
    print(f"{mode}: clicked border {left} swing {calm:.1f} -> {moved:.1f}",
          flush=True)
    if mode == "jelly":
        if moved <= 2 * calm + 1:
            problems.append("右クリックでゼリーが揺れません")
        return problems
    if any((value or 0.0) > 1 - EDGE_MIN for value in left):
        problems.append(f"右クリックで泡が割れません（四辺 {left}）")
    time.sleep(1.5)
    image, found = _wait_for_border(desktop, rect, visible, 3)
    image.save(out / f"{mode}-9-back.png")
    if not border_fits(found):
        problems.append(f"割れた泡が戻りません（四辺 {found}）")
    return problems


def _check_update(mode, desktop, wallpaper, out, visible, rects):
    """デスクトップの変化を反映するときと同じ差し替えを確かめる。"""
    first, second = rects
    problems = []
    wallpaper.update_groups(area_group(_to_screen(desktop, second)))
    image, found = _wait_for_border(desktop, second, visible, 3)
    image.save(out / f"{mode}-3-updated.png")
    print(f"{mode}: updated area {second} drawn {border_box(image)}",
          flush=True)
    if not border_fits(found):
        problems.append(f"差し替えたエリアが {second} に出ません（四辺 {found}）")
    left_over = border_shares(image, first, visible, fineness(desktop.primary))
    if any((value or 0.0) > 1 - EDGE_MIN for value in left_over):
        problems.append("差し替える前のエリアが残っています")
    return problems


def _check_bent(mode, desktop, wallpaper, out, visible, rects):
    """L 字の枠を出す。始めるときのエリアは、もう 1 つの場所にある。"""
    before = desktop.grab()
    wallpaper.update_groups(bent_group(_to_screen(desktop, rects[0])))
    time.sleep(1.5)
    image = _grab(desktop, out, f"{mode}-7-bent")
    problems = bent_problems(
        before, image, rects[0], visible, fineness(desktop.primary))
    print(f"{mode}: bent {problems or 'ok'}", flush=True)
    return problems


def _check_icons(mode, desktop, wallpaper, out):
    """本物のアイコンから作ったエリアを出し、包む範囲と前後を見る。"""
    from areamarker import monitors, positions

    wallpaper.update_groups([])
    time.sleep(1)
    plain = _grab(desktop, out, f"{mode}-5-no-area")
    found = positions.read_icon_positions()
    groups = positions.areas_from_positions(
        [{**icon, "kind": "other"} for icon in found or ()],
        monitors.list_monitors())
    if not groups:
        return ["デスクトップのアイコンを読めず、エリアを作れません"]
    left, top = desktop.origin

    def in_image(rect):
        return (rect[0] - left, rect[1] - top, rect[2] - left, rect[3] - top)

    icons = [in_image(icon["rect"]) for icon in found if icon["rect"]]
    areas = [in_image(group["rect"]) for group in groups]
    print(f"{mode}: icons {icons} cell {found[0]['cell']} areas {areas}",
          flush=True)
    if len(icons) < len(found):
        return ["アイコンの矩形を読めていません"]
    problems = icon_problems(plain, icons, areas)
    wallpaper.update_groups(groups)
    time.sleep(1.5)
    image = _grab(desktop, out, f"{mode}-6-icons")
    for area in areas:
        layers = icon_layers(plain, image, area)
        if layers is None:
            problems.append(f"{area} にアイコンが写っていません")
            continue
        kept, behind = layers
        print(f"{mode}: area {area} kept {kept:.1%} behind {behind:.1%}",
              flush=True)
        if behind < ICON_BEHIND_MIN and mode != "bubble":
            problems.append(
                f"アイコンの後ろにエリアが出ていません（{behind:.1%}）")
        if kept < ICON_KEPT_MIN:
            problems.append(
                f"エリアがアイコンの上に重なっています（{kept:.1%}）")
    if mode == "bubble":
        drawn = outline_share(image, _foam_outline(groups), desktop.visible(),
                              fineness(desktop.primary))
        print(f"{mode}: round outline drawn {drawn}", flush=True)
        if drawn is None or drawn < ROUND_MIN:
            problems.append(f"泡の縁が、丸い形に沿っていません（{drawn}）")
        fps = _frame_rate(mode, wallpaper)
        if fps < MIN_FPS:
            problems.append(f"丸い泡のコマ数が {fps:.1f} fps しかありません")
    return problems


def _foam_outline(groups):
    """丸い泡の縁の点。アプリが描くのと同じ形を、画像の中の座標で返す。"""
    from areamarker import monitors
    from areamarker.animated_effects import ScreenLayout, area_layer
    from areamarker.bubble_sim import Foam

    layout = ScreenLayout.from_monitors(
        monitors.list_monitors(), {"animated_effect": "bubble"})
    return [sample for panel in area_layer(groups, layout).panels["bubble"]
            for shape in Foam(panel).shapes for sample in shape.samples]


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


def scenario(mode, before, out, video=None):
    """mode で使う設定と、動いている間の判定をする関数を返す。"""
    config = {
        "animated_effect": mode if mode in MODES else "off",
        "name_enabled": mode != "no-names",
        "background": None,
        "border_color": BORDER_COLOR,
        "border_width": BORDER_WIDTH,
        "border_opacity": 100,
    }
    if mode == "video":
        return {**config, "background": str(video)}, _observe_video
    if mode != "own-wallpaper":
        plain = out / "plain.png"
        Image.new("RGB", (64, 64), pick_background(before)).save(plain)
        config["background"] = str(plain)
    return config, _observe_effect if mode in MODES else _observe_still


def make_video(before, out):
    """試しに流す短い動画を作る。ffmpeg が無ければ None。

    元の壁紙からも枠の色からも遠い 2 色が、混ざりながら回り続ける。
    """
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return None
    path = out / "sample.mp4"
    one = pick_background(before)
    colors = "0x%02x%02x%02x" % one, "0x%02x%02x%02x" % tuple(
        value // 2 for value in one)
    source = (f"gradients=size=640x360:rate={VIDEO_FPS}:duration=3"
              f":c0={colors[0]}:c1={colors[1]}:nb_colors=2:speed=0.05")
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", source,
         "-pix_fmt", "yuv420p", str(path)],
        check=True, timeout=60)
    return path


def check_mode(mode, factory, desktop, before, out, original, video=None):
    """1 種類を動かして止め、見つけた問題をすべて返す。

    CI の実行回数を減らすため、最初の問題で止めずに全部を集める。
    original は、始める前の壁紙の設定（wallpaper_setting の値）。
    """
    rects = sample_rects(desktop.primary)
    config, observe = scenario(mode, before, out, video)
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
            print(f"{mode}: form={session.wallpaper.form}", flush=True)
            problems += observe(mode, desktop, session, before, out, rects)
            problems += setting_problems(original, "動いている間")
            if not session.is_alive():
                problems.append("止めていないのに表示が終わりました")
    except Exception:
        problems.append(f"確認の途中で失敗しました\n{traceback.format_exc()}")
    finally:
        session.stopping.set()
        session.join(10)
    if session.is_alive():
        problems.append("合図から 10 秒たっても止まりません")
    if session.error:
        problems.append(f"表示のスレッドで失敗しました\n{session.error}")
    failure = getattr(session.wallpaper, "failure", None)
    if failure:
        problems.append(f"表示が自分から止まりました: {failure}")
    try:
        problems += _check_restored(mode, desktop, before, out)
        problems += setting_problems(original, "止めたあと")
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
    original = wallpaper_setting()
    print(f"wallpaper: {original}", flush=True)
    desktop.clear()
    before = _grab(desktop, out, "0-before")

    from areamarker.livewall import LiveWallpaper

    video = make_video(before, out)
    if video is None:
        print("SKIP video: ffmpeg が無いので、動画は確かめていません", flush=True)
    problems = []
    for mode in (*STILLS, *MODES, *(["video"] if video else [])):
        problems += check_mode(
            mode, LiveWallpaper, desktop, before, out, original, video)
    for text in problems:
        print(f"NG {text}", flush=True)
    if not problems:
        print("OK: 動き・覆う範囲・エリアの位置・名前・アイコンの前後・"
              "壁紙の設定・止めたあとの戻りを確認しました")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
