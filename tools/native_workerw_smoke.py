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
#: 続けて撮った 2 枚の間に動く面積の下限。
MOTION_MIN = 0.001
#: ウィンドウの周りで判定から外す幅（画素）
SHADOW = 4
#: 止めたあと、元の壁紙と違ってよい面積の上限。
LEFTOVER_MAX = 0.02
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


def border_shares(image, rect, visible):
    """rect の四辺に枠の色がある割合を (上, 下, 左, 右) で返す。

    ほかのウィンドウに隠れた所は数えず、全部隠れた辺は None にする。
    角は丸いので各辺の中央 6 割を、枠の太さの真ん中の 1 列で見る。
    ずれや拡大があれば、その列に枠が来ないので割合が下がる。
    """
    x0, y0, x1, y1 = rect
    inset = BORDER_WIDTH // 2
    dx, dy = (x1 - x0) // 5, (y1 - y0) // 5
    lines = (
        (x0 + dx, y0 + inset, x1 - dx, y0 + inset + 1),
        (x0 + dx, y1 - inset, x1 - dx, y1 - inset + 1),
        (x0 + inset, y0 + dy, x0 + inset + 1, y1 - dy),
        (x1 - inset, y0 + dy, x1 - inset + 1, y1 - dy),
    )
    plain = Image.new("RGB", image.size, BORDER_COLOR)
    match = ImageChops.invert(changed_mask(plain, image, 40))
    result = []
    for box in lines:
        result.append(share(match.crop(box), visible.crop(box)))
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


def border_box(image):
    """枠の色の画素を囲む範囲。ずれたときに、どこに出たかを示す。"""
    plain = Image.new("RGB", image.size, BORDER_COLOR)
    return ImageChops.invert(changed_mask(plain, image, 40)).getbbox()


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
    """重ならない 2 か所を返す。アイコンの並ぶ左側は避ける。"""
    x0, y0, x1, y1 = monitor
    width, height = x1 - x0, y1 - y0

    def rect(left, top, right, bottom):
        return (x0 + int(width * left), y0 + int(height * top),
                x0 + int(width * right), y0 + int(height * bottom))

    return rect(.45, .15, .75, .42), rect(.55, .50, .90, .80)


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
    while True:
        image = desktop.grab()
        found = border_shares(image, rect, visible)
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

    moved = [share(changed_mask(a, b, MOVED), visible) or 0.0
             for a, b in zip(frames, frames[1:])]
    print(f"{mode}: motion " + " ".join(f"{m:.2%}" for m in moved),
          flush=True)
    if sum(m >= MOTION_MIN for m in moved) < len(moved) * 0.8:
        problems.append("画面が動いていません")

    mask = changed_mask(before, frames[-1], CHANGED)
    for index, monitor in enumerate(desktop.monitors, 1):
        covered = share(mask.crop(monitor), visible.crop(monitor)) or 0.0
        print(f"{mode}: monitor {index} covered {covered:.1%}", flush=True)
        problems += [f"画面 {index} {text}" for text in
                     coverage_problems(mask, visible, monitor)]

    first, second = rects
    found = border_shares(frames[-1], first, visible)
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
           for value in border_shares(image, first, visible)):
        problems.append("差し替える前のエリアが残っています")
    time.sleep(0.5)
    if wallpaper.frame_count <= count:
        problems.append("エリアを差し替えたあと、動きが止まりました")
    if not session.is_alive():
        problems.append("止めていないのに演出が終わりました")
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
        print("OK: 動き・覆う範囲・エリアの位置・止めたあとの戻りを確認しました")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
