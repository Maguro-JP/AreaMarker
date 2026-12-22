"""デスクトップの変化の監視。

デスクトップフォルダ群の状態（ファイル名・種類・更新時刻）を定期的に
見張り（ポーリング）、変化があったら知らせる。外部ライブラリは使わず、
標準ライブラリだけで実装する。

短時間に連続する変化はまとめて 1 回だけ知らせる（デバウンス）。
最後の変化から debounce 秒静かになってから知らせる。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from .scan import scan_desktop

# 状態 1 件分: (種類, 更新時刻 ns, 大きさ)。パス文字列をキーにする。
Entry = tuple[str, int, int]
Snapshot = dict[str, Entry]

DEFAULT_INTERVAL = 0.5
DEFAULT_DEBOUNCE = 1.0


class RetryLater(Exception):
    """今は反映できないが、少し待てばできる見込みがあることを知らせる。

    on_change がこれを出すと、watch_loop は同じ変化を後でもう一度渡す。
    """


def _path_key(path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def snapshot(paths=None, ignore=None) -> Snapshot:
    """現在のデスクトップの状態を辞書で返す。

    キーは物のパス文字列、値は (種類, 更新時刻 ns, 大きさ)。
    列挙の規則（隠しファイルと desktop.ini の除外など）は
    scan.scan_desktop に従う。読み取りの途中で消えた物は除く。
    ignore に渡したパス（アプリ自身が書き出す壁紙など）は含めない。
    """
    skip = {_path_key(p) for p in (ignore or ())}
    result: Snapshot = {}
    for item in scan_desktop(paths):
        if skip and _path_key(item.path) in skip:
            continue
        try:
            st = os.stat(item.path)
        except OSError:
            continue
        result[item.path] = (item.kind, st.st_mtime_ns, st.st_size)
    return result


def changed(old: Snapshot, new: Snapshot) -> bool:
    """2 つの状態の間に変化があるかを返す（純粋関数）。

    追加・削除・名前変更（削除＋追加として現れる）・更新時刻や
    大きさの変化・種類の変化のいずれかがあれば True。
    """
    if old.keys() != new.keys():
        return True
    return any(old[key] != new[key] for key in old)


def diff(old: Snapshot, new: Snapshot) -> tuple[set[str], set[str], set[str]]:
    """変化の内訳を (追加, 削除, 変更) のパス集合で返す（純粋関数）。"""
    added = set(new) - set(old)
    removed = set(old) - set(new)
    modified = {key for key in old.keys() & new.keys() if old[key] != new[key]}
    return added, removed, modified


def watch_loop(
    paths=None,
    on_change=None,
    interval: float = DEFAULT_INTERVAL,
    debounce: float = DEFAULT_DEBOUNCE,
    stop_event: threading.Event | None = None,
    ignore=None,
    on_error=None,
    baseline: Snapshot | None = None,
    observe=None,
) -> Snapshot:
    """状態を見張り続け、変化が落ち着いたら on_change を呼ぶ。

    paths: 見張るフォルダ群。省略時は scan の既定（デスクトップ）。
    on_change: 変化が確定したときに新しい状態を渡して呼ぶ関数。
    interval: 状態を取り直す間隔（秒）。
    debounce: 最後の変化からこの秒数静かになったら知らせる（秒）。
    stop_event: セットされるとループを終える。省略時は内部で作る
        （その場合は KeyboardInterrupt まで回り続ける）。
    ignore: 状態に含めないパス群（自分で書き出す出力が監視を再発火
        させないようにする）。
    on_error: on_change か状態の読み取りが例外を出したときに呼ぶ関数。
        渡すと監視を止めずに続ける（on_change は次の変化で、読み取りは
        次の間隔でまた試す）。省略時は例外をそのまま外へ出す。
    baseline: 見張りの起点にする状態。エリアの一覧などを作る前に
        取った状態を渡すと、作っている間の変化も見落とさない。
        省略時は始めた時点の状態。
    observe: 状態を返す関数。省略時は snapshot(paths, ignore)。

    on_change が RetryLater を出したときは、debounce 秒おいてから、
    新しい変化が無くてももう一度呼ぶ。on_error には渡さない。

    最後に確定した状態を返す。始めの状態を一度も読めなければ空。
    """
    if on_change is None:
        raise ValueError("on_change が必要です")
    if stop_event is None:
        stop_event = threading.Event()

    if observe is None:
        def observe():
            return snapshot(paths, ignore)

    def observe_or_none():
        try:
            return observe()
        except Exception as exc:
            if on_error is None:
                raise
            on_error(exc)
            return None

    current = observe_or_none() if baseline is None else baseline
    latest = current
    last_change_at: float | None = None

    while not stop_event.is_set():
        if stop_event.wait(interval):
            break
        new = observe_or_none()
        if new is None:
            continue
        if latest is None:
            # 始めの状態を読めなかったときは、初めて読めた状態を起点にする。
            current = latest = new
        if changed(latest, new):
            latest = new
            last_change_at = time.monotonic()
        if last_change_at is not None and (
            time.monotonic() - last_change_at >= debounce
        ):
            current = latest
            last_change_at = None
            try:
                on_change(current)
            except RetryLater:
                last_change_at = time.monotonic()
            except Exception as exc:
                if on_error is None:
                    raise
                on_error(exc)
    return {} if current is None else current
