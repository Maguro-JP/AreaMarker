"""公開したインストーラーで入れたアプリで、泡・ゼリーが動くかを確かめる。

利用者と同じ道を通す。インストーラーで入れ、設定を置き、ショートカットと
同じ引数で起動し、画面を撮って判定し、トレイのメニューの「終了」で閉じる。
ソースから動かす検査では、実行ファイルに入れ忘れた部品を見つけられないため。
入れても動かしても、利用者の壁紙の設定が変わらないことと、入れただけでは
サインイン時の起動が登録されないことも確かめる。

使い方（Windows の CI だけ）::

    python -m tools.installed_effect_check AreaMarker-Setup-1.2.3.exe

インストールし、設定とデスクトップにファイルを置くので、CI の外では動かない。
"""
import argparse
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

from PIL import Image

from tools import native_workerw_smoke as smoke

TRAY_CLASS = "AreaMarkerTrayWindow"
#: トレイのアイコンを右クリックしたときに、アプリへ届く通知。
TRAY_CALLBACK, WM_RBUTTONUP = 0x8001, 0x0205
MENU_CLASS = "#32768"
#: ログの 1 行。例: 2026-01-02 03:04:05,678 INFO areamarker.cli: 本文
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) \w+ \S+ (.*)$")
FRAMES = re.compile(r"再生を終えました \(理由: (.*), コマ数: (\d+)\)")


def read_play(log):
    """ログから (形式, 平均のコマ数/秒, 止まった理由) を読む。無い物は None。

    平均は始めてから終えるまでの全体で、画面を撮る間の遅れも含む。
    """
    form = fps = reason = began = None
    for line in log.splitlines():
        match = LOG_LINE.match(line)
        if not match:
            continue
        when = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S,%f")
        started = re.search(r"再生を始めました \(形式: (.*)\)", match[2])
        ended = FRAMES.search(match[2])
        if started:
            form, began = started[1], when
        elif ended and began:
            reason = None if ended[1] == "None" else ended[1]
            fps = int(ended[2]) / max((when - began).total_seconds(), 0.001)
    return form, fps, reason


def wait_until(check, timeout, step=0.2):
    """check が真になるまで待ち、その値を返す。間に合わなければ None。"""
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(step)


class Windows:
    """アプリの窓を探し、トレイのメニューを押す。"""

    def __init__(self):
        from ctypes import wintypes as w

        self._w = w
        user = self._user = ctypes.WinDLL("user32", use_last_error=True)
        user.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
        user.FindWindowW.restype = w.HWND
        user.FindWindowExW.argtypes = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR]
        user.FindWindowExW.restype = w.HWND
        user.GetWindowThreadProcessId.argtypes = [
            w.HWND, ctypes.POINTER(w.DWORD)]
        user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        user.IsWindowVisible.argtypes = [w.HWND]

    def tray(self):
        return self._user.FindWindowW(TRAY_CLASS, None)

    def _process(self, hwnd):
        number = self._w.DWORD()
        self._user.GetWindowThreadProcessId(hwnd, ctypes.byref(number))
        return number.value

    def _menu(self):
        """アプリが開いたメニュー。ほかのアプリの隠れたメニューは除く。"""
        owner = self._process(self.tray())
        hwnd = None
        while hwnd := self._user.FindWindowExW(None, hwnd, MENU_CLASS, None):
            if (self._user.IsWindowVisible(hwnd)
                    and self._process(hwnd) == owner):
                return hwnd
        return None

    def choose_quit(self, save_menu):
        """メニューを開き、一番下の「終了」をマウスで押す。

        押す前に save_menu を呼ぶ。項目がずれたときに画像で分かるように。
        """
        self._user.SetCursorPos(400, 400)
        self._user.PostMessageW(self.tray(), TRAY_CALLBACK, 0, WM_RBUTTONUP)
        menu = wait_until(self._menu, 5)
        if not menu:
            return False
        time.sleep(0.5)
        rect = self._w.RECT()
        self._user.GetWindowRect(menu, ctypes.byref(rect))
        self._user.SetCursorPos((rect.left + rect.right) // 2, rect.bottom - 12)
        time.sleep(0.5)
        print(f"menu: {rect.left, rect.top, rect.right, rect.bottom}",
              flush=True)
        save_menu()
        self._user.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.1)
        self._user.mouse_event(0x0004, 0, 0, 0, 0)
        return True


def run_values():
    """サインイン時に起動する物の一覧。{(場所, 名前): コマンド}。"""
    import winreg

    found = {}
    for root in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"):
        try:
            key = winreg.OpenKey(
                getattr(winreg, root),
                r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            continue
        with key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                name, command, _kind = winreg.EnumValue(key, index)
                found[root, name] = command
    return found


def new_run_values(before, after):
    """インストールのあとに増えた、AreaMarker を起動する登録。

    ほかのアプリも同じ場所に登録するので、AreaMarker の物だけを見る。
    """
    return {place: command for place, command in after.items()
            if before.get(place) != command
            and "areamarker" in f"{place[1]} {command}".casefold()}


def install(setup, log):
    """入れた AreaMarker.exe のパスを返す。"""
    subprocess.run(
        [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
         f"/LOG={log}"], check=True, timeout=120)
    exe = Path(os.environ["ProgramFiles"]) / "AreaMarker" / "AreaMarker.exe"
    if not exe.is_file():
        raise RuntimeError(f"入れた後に {exe} がありません")
    return exe


def check_mode(mode, exe, desktop, windows, before, out, original):
    """1 種類を起動から終了まで通し、見つけた問題をすべて返す。"""
    data = out.resolve() / f"{mode}-profile"
    profile = data / "Maguro-JP" / "AreaMarker"
    profile.mkdir(parents=True)
    background = profile / "background.png"
    Image.new("RGB", (64, 64), smoke.pick_background(before)).save(background)
    (profile / "areamarker.json").write_text(json.dumps({
        "animated_effect": mode,
        "background": str(background),
        "border_color": "#%02x%02x%02x" % smoke.BORDER_COLOR,
        "border_width": smoke.BORDER_WIDTH,
        "border_opacity": 100,
    }), encoding="utf-8")

    def text():
        logs = list(profile.glob("*.log"))
        return logs[0].read_text(encoding="utf-8") if logs else ""

    problems = []
    app = subprocess.Popen([str(exe), "--installed"], cwd=exe.parent,
                           env={**os.environ, "LOCALAPPDATA": str(data)})
    try:
        if not wait_until(lambda: "再生を始めました" in text(), 40):
            desktop.grab().save(out / f"{mode}-0-not-started.png")
            problems.append("40 秒たっても再生が始まりません")
        else:
            problems += _observe(mode, desktop, before, out)
            problems += smoke.setting_problems(original, "動いている間")
        if app.poll() is not None:
            problems.append(f"アプリが途中で終わりました（{app.returncode}）")
        elif not windows.choose_quit(
                lambda: desktop.grab().save(out / f"{mode}-3-menu.png")):
            problems.append("トレイのメニューが開きません")
        else:
            try:
                code = app.wait(15)
                if code:
                    problems.append(f"終了コードが {code} です")
            except subprocess.TimeoutExpired:
                desktop.grab().save(out / f"{mode}-9-not-closed.png")
                problems.append("「終了」を選んでも 15 秒以内に終わりません")
    except Exception:
        problems.append(f"確認の途中で失敗しました\n{traceback.format_exc()}")
    finally:
        if app.poll() is None:
            app.kill()
            app.wait(10)
    print(f"{mode}: log\n{text()}", flush=True)
    form, fps, reason = read_play(text())
    print(f"{mode}: form={form} average={fps and round(fps, 1)} fps",
          flush=True)
    if fps is None:
        problems.append("ログに再生の終わりがありません")
    elif fps < smoke.MIN_FPS:
        problems.append(f"平均が {fps:.1f} fps しかありません")
    if reason:
        problems.append(f"再生が自分から止まりました: {reason}")
    problems += smoke._check_restored(mode, desktop, before, out)
    problems += smoke.setting_problems(original, "終わったあと")
    return [f"{mode}: {problem}" for problem in problems]


def _observe(mode, desktop, before, out):
    """動いている間の画面を撮り、動きと覆う範囲とエリアを判定する。"""
    time.sleep(3)
    frames = [desktop.grab()]
    for _ in range(7):
        time.sleep(0.25)
        frames.append(desktop.grab())
    frames[0].save(out / f"{mode}-1-first.png")
    frames[-1].save(out / f"{mode}-2-last.png")
    visible = desktop.visible()
    problems = []
    scale = smoke.fineness(desktop.primary)
    moved = [smoke.outline_motion(a, b, visible, scale)
             for a, b in zip(frames, frames[1:])]
    print(f"{mode}: motion " + " ".join(f"{m:.2%}" for m in moved), flush=True)
    if sum(m >= smoke.MOTION_MIN for m in moved) < len(moved) * 0.8:
        problems.append("エリアの縁が動いていません")
    mask = smoke.changed_mask(before, frames[-1], smoke.CHANGED)
    for index, monitor in enumerate(desktop.monitors, 1):
        covered = smoke.share(mask.crop(monitor), visible.crop(monitor)) or 0.0
        print(f"{mode}: monitor {index} covered {covered:.1%}", flush=True)
        problems += [f"画面 {index} {problem}" for problem in
                     smoke.coverage_problems(mask, visible, monitor)]
    box = smoke.border_box(frames[-1])
    print(f"{mode}: areas {box}", flush=True)
    if box is None:
        problems.append("エリアの枠がどこにもありません")
    return problems


def main(argv=None):
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise RuntimeError("Only run this check on an isolated Windows CI runner")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("setup", type=Path, help="調べるインストーラー")
    parser.add_argument("--out", type=Path, default=Path("installed-captures"),
                        help="撮った画像と記録を置くフォルダ")
    args = parser.parse_args(argv)
    desktop, windows = smoke.Desktop(), Windows()
    args.out.mkdir(parents=True, exist_ok=True)
    smoke._print_environment(desktop)
    original, startup = smoke.wallpaper_setting(), run_values()
    exe = install(args.setup.resolve(), args.out.resolve() / "setup.log")
    print(f"installed: {exe}", flush=True)
    problems = smoke.setting_problems(original, "入れたあと")
    added = new_run_values(startup, run_values())
    if added:
        problems.append(f"入れただけで、サインイン時の起動が登録されました: {added}")
    # エリアは、デスクトップにある物から作られる。
    for name in ("見積もり.txt", "メモ.txt"):
        (Path.home() / "Desktop" / name).write_text("", encoding="utf-8")
    desktop.clear()
    time.sleep(1)
    before = desktop.grab()
    before.save(args.out / "0-before.png")
    for mode in smoke.MODES:
        problems += check_mode(
            mode, exe, desktop, windows, before, args.out, original)
    for text in problems:
        print(f"NG {text}", flush=True)
    if not problems:
        print("OK: 入れたアプリの起動・動き・覆う範囲・エリア・終了と、"
              "壁紙の設定が変わらないことを確認しました")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
