"""Windows へのサインイン時に AreaMarker を始める設定（スタートアップ）。

利用者ごとの Run キーに、値「AreaMarker」を 1 つだけ書く。設定ファイルには
控えを持たず、いつもレジストリの中身を正とする。タスク マネージャーでの
有効／無効は Windows が StartupApproved キーで管理しているので、読むだけに
して上書きしない。

Windows 以外では登録できないため、状態は UNSUPPORTED になる。
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = (r"Software\Microsoft\Windows\CurrentVersion\Explorer"
                r"\StartupApproved\Run")
VALUE_NAME = "AreaMarker"

#: この起動だと cli に伝える引数。後ろに作業ディレクトリを付けられる。
STARTUP_FLAG = "--startup"

#: Run キーに書けるコマンドの長さの上限（Microsoft の資料による）。
MAX_COMMAND = 260

# query が返す状態
OFF = "off"  # 登録していない
ON = "on"  # 登録してあり、次のサインインで始まる
BLOCKED = "blocked"  # 登録してあるが、Windows の側で無効にされている
ELSEWHERE = "elsewhere"  # この AreaMarker が、別の設定で始まる登録になっている
OTHER = "other"  # 別の場所の AreaMarker が登録されている
UNSUPPORTED = "unsupported"  # Windows ではない

#: 設定画面で、チェックの横に添える説明。無い状態には説明が要らない。
NOTES = {
    BLOCKED: "タスク マネージャーの「スタートアップ アプリ」で無効になっています。"
             "始めるには、そちらで AreaMarker を有効にしてください。",
    ELSEWHERE: "別のディレクトリか設定ファイルの設定で始まるように登録されて"
               "います。今の設定で始めるには、オフにして保存してから、"
               "もう一度オンにして保存してください。",
    OTHER: "別の場所の AreaMarker が登録されています。"
           "オンにして保存すると、この AreaMarker に置き換わります。",
    UNSUPPORTED: "この機能は Windows でだけ使えます。",
}


class _CurrentUserRegistry:
    """HKEY_CURRENT_USER の値を読み書きする。試験では同じ形の物に替える。"""

    def read(self, key: str, name: str):
        """値の中身を返す。キーか値が無ければ None。"""
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                return winreg.QueryValueEx(handle, name)[0]
        except FileNotFoundError:
            return None

    def write(self, key: str, name: str, text: str) -> None:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0,
                                winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, text)

    def delete(self, key: str, name: str) -> None:
        """値を消す。もともと無ければ何もしない。"""
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                                winreg.KEY_SET_VALUE) as handle:
                winreg.DeleteValue(handle, name)
        except FileNotFoundError:
            pass


def _registry(registry):
    if registry is not None:
        return registry
    return _CurrentUserRegistry() if sys.platform == "win32" else None


def _quote(path) -> str:
    """空白を含むパスが途中で切れないよう、引用符で囲む。

    末尾の \\ は引用符を打ち消すので重ねる（ドライブの直下など）。
    """
    text = str(path)
    tail = len(text) - len(text.rstrip("\\"))
    return f'"{text}{chr(92) * tail}"'


def startup_command(*, installed: bool = False, config_path=None) -> str:
    """いま動いている AreaMarker を、同じ設定で始め直すコマンドを作る。

    インストール版は --installed が利用者のディレクトリを選ぶ。それ以外の
    設定と画像のパスは作業ディレクトリが基準で、サインイン時の作業
    ディレクトリは決まっていないため、今のものを --startup に付けて渡す。
    """
    if getattr(sys, "frozen", False):
        parts = [_quote(sys.executable)]
    else:
        # ソースからの起動。コンソールの窓を出さない pythonw があれば使う。
        python = Path(sys.executable)
        windowed = python.with_name("pythonw.exe")
        parts = [_quote(windowed if windowed.is_file() else python),
                 _quote(Path(__file__).resolve().with_name("__main__.py"))]
    if installed:
        parts.append("--installed")
    if config_path is not None:
        parts += ["--config", _quote(os.path.abspath(config_path))]
    parts.append(STARTUP_FLAG)
    if not installed or config_path is not None:
        parts.append(_quote(os.getcwd()))
    return " ".join(parts)


def _approved(data) -> bool:
    """StartupApproved の値が「有効」を表すか。

    形式は公開されていない。先頭のバイトが奇数なら無効、偶数なら有効で、
    値が無ければ一度も切り替えられていない（有効）とみなす。
    """
    return not (isinstance(data, bytes) and data and data[0] & 1)


def _program(command: str) -> str:
    """コマンドのうち、何を動かすかの部分（先頭の、引用符で囲んだ並び）。"""
    found = re.match(r'(?:"[^"]*"\s*)+', command)
    return (found[0] if found else command).strip().casefold()


def query(command: str, registry=None) -> str:
    """レジストリの今の状態を返す。command は startup_command の結果。

    読むことを拒否されたときは OSError になる。
    """
    registry = _registry(registry)
    if registry is None:
        return UNSUPPORTED
    saved = registry.read(RUN_KEY, VALUE_NAME)
    if saved is None:
        return OFF
    saved = str(saved)
    if _program(saved) != _program(command):
        return OTHER
    if not _approved(registry.read(APPROVED_KEY, VALUE_NAME)):
        return BLOCKED
    return ON if saved.casefold() == command.casefold() else ELSEWHERE


def enable(command: str, registry=None) -> str:
    """サインイン時に始めるよう登録し、そのあとの状態を返す。

    タスク マネージャーで無効にされていれば、登録しても BLOCKED のまま。
    """
    registry = _registry(registry)
    if registry is None:
        return UNSUPPORTED
    if len(command) > MAX_COMMAND:
        raise ValueError(
            "AreaMarker か設定ファイルの場所のパスが長すぎるため、"
            "スタートアップに登録できません。短いパスの場所へ移してください。"
        )
    registry.write(RUN_KEY, VALUE_NAME, command)
    return query(command, registry)


def disable(command: str, registry=None) -> str:
    """登録を消し、そのあとの状態を返す。登録が無ければ何も変わらない。"""
    registry = _registry(registry)
    if registry is None:
        return UNSUPPORTED
    registry.delete(RUN_KEY, VALUE_NAME)
    return query(command, registry)


def wait_for_desktop(read_icons, *, timeout: float = 120.0,
                     interval: float = 1.0, clock=time.monotonic,
                     sleep=time.sleep) -> bool:
    """Explorer のデスクトップにアイコンが並び終わるまで待つ。

    read_icons は、アイコンの一覧を返し、読めない間は None を返す関数。
    サインインの直後は、まだ無い、空、並べている途中、の順に変わる。
    同じ一覧が 3 回続いたら並び終わったとみなす。空のときは途中かもしれない
    ので 10 回続くのを待つ。timeout 秒で並び終わらなければ False を返す。
    """
    deadline = clock() + timeout
    last, same = None, 0
    while True:
        try:
            icons = read_icons()
        except OSError:
            icons = None  # Explorer が準備の途中で応じなかった
        same = same + 1 if icons == last else 1
        last = icons
        if icons is not None and same >= (3 if icons else 10):
            return True
        if clock() >= deadline:
            return False
        sleep(interval)
