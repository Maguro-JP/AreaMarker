"""動画の背景。ffmpeg で少しずつ取り出しながら、終わらずに流す。

取り出したコマはファイルに書かず、パイプで受け取ってすぐ描く。先に
用意しておくのは QUEUED コマまでで、描く側が休むと ffmpeg も待つので、
長い動画でもメモリーは増えない。1 つの動画は 1 つの VideoStream で
取り出し、いくつのモニターに描いてもよい。

ffmpeg が無い環境では probe() が理由を返す。
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "VideoError",
    "ProbeResult",
    "VideoFrame",
    "VideoStream",
    "probe",
]

#: 先に取り出しておくコマの数
QUEUED = 2
#: 1 コマの画素数の上限。4K のコマを毎秒 30 枚受け渡すと 1GB/秒になるので、
#: これより細かく要るモニターへは描くときに拡大する。縦長の動画でも効くよう、
#: 縦横ではなく画素数で決める。
LARGEST = 2560 * 1440
#: ファイルが無いとき（つながる前のネットワークの場所など）に見直す間隔（秒）。
RETRY_INTERVAL = 5.0
#: 動画に枚数の情報が無いときと、多すぎるときの、1 秒あたりの枚数。
USUAL_FPS, HIGHEST_FPS = 30.0, 60.0

#: コンソールを持たない exe から呼んでも、黒い窓を出さない。
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

#: BMP の先頭の「BM」から、縦横までの部分。
_BMP_HEAD = struct.Struct("<2sIHHIIii")


class VideoError(RuntimeError):
    """動画を扱えないときに、理由を持って投げる例外。"""


class ToolError(VideoError):
    """ffmpeg が使えない。どの動画でも同じ理由になる。"""


@dataclass(frozen=True)
class ProbeResult:
    """probe() の結果。ok でなければ reason に理由が入る。"""

    ok: bool
    reason: str = ""
    path: str | None = None
    version: str | None = None


@dataclass(frozen=True, eq=False)
class VideoFrame:
    """動画の 1 コマ。data は上の行から並ぶ BGRA（アルファは使わない）。"""

    width: int
    height: int
    data: bytearray


def probe(ffmpeg_path=None) -> ProbeResult:
    """ffmpeg が使えるかを調べる。

    ffmpeg_path が無ければ PATH から探す。見つからない、実行できない、
    終了コードが 0 でない場合は ok=False で理由を返す（例外は投げない）。
    """
    path = ffmpeg_path or shutil.which("ffmpeg")
    if not path:
        return ProbeResult(
            ok=False,
            reason="ffmpeg が見つかりません（動画の背景には ffmpeg が必要です）",
        )
    try:
        proc = subprocess.run(
            [str(path), "-version"],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=15,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ProbeResult(
            ok=False,
            reason=f"ffmpeg を実行できませんでした: {exc}",
            path=str(path),
        )
    if proc.returncode != 0:
        return ProbeResult(
            ok=False,
            reason=f"ffmpeg の実行に失敗しました（終了コード {proc.returncode}）",
            path=str(path),
        )
    lines = (proc.stdout or "").splitlines()
    version = lines[0].strip() if lines else ""
    return ProbeResult(ok=True, path=str(path), version=version)


def _own_rate(ffmpeg, path) -> float:
    """動画そのものの、1 秒あたりの枚数。"""
    # 出力先を書かないと、ffmpeg は動画の説明だけを出して終わる。
    try:
        done = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VideoError(f"ffmpeg を実行できませんでした: {exc}") from exc
    if not re.search(r"Stream #.*Video:", done.stderr):
        detail = (done.stderr.strip().splitlines() or ["理由は不明です"])[-1]
        raise VideoError(f"動画を開けません: {detail}")
    found = re.search(r"Video:.*?([\d.]+) fps", done.stderr)
    rate = float(found[1]) if found else 0.0
    return rate if rate > 0 else USUAL_FPS


class VideoStream:
    """1 つの動画を、終わりまで来たら最初に戻りながら取り出し続ける。

    box は描く先のうち一番大きい (幅, 高さ)。fps は 1 秒あたりの枚数の
    上限で、None なら動画のまま。取り出しは別のスレッドで行い、frame()
    と due は描くスレッドから使う。始められない・途中で止まったときは、
    そのたびに理由を on_error に 1 度渡す。理由がファイルの無いことなら、
    現れるのを待って始め直す。
    """

    def __init__(self, path, box, fps=None, on_error=None):
        self.path = Path(path)
        self.box = tuple(box)
        self._limit = min(fps or HIGHEST_FPS, HIGHEST_FPS)
        self._on_error = on_error or (lambda reason: None)
        self._frames = queue.Queue(QUEUED)
        self._stopped = threading.Event()
        self._process = None
        self._gap = 1 / USUAL_FPS
        #: 次のコマを描く時刻。最初のコマを描くまでは None。
        self.due = None
        #: 止まっているか。ファイルが現れて始め直すと False に戻る。
        self.failed = False
        self._thread = threading.Thread(
            target=self._run, name="areamarker-動画", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def frame(self, now):
        """描く時刻になったコマを返す。まだなら None。"""
        if self.due is not None and now < self.due:
            return None
        try:
            frame = self._frames.get_nowait()
        except queue.Empty:
            return None
        # 遅れた分は追いかけない。描けなかった間は、動画も止まっていた。
        late = self.due is None or now - self.due > self._gap
        self.due = (now if late else self.due) + self._gap
        return frame

    def stop(self) -> None:
        """取り出しを終える。何度呼んでもよい。"""
        self._stopped.set()
        process = self._process
        if process is not None:
            process.kill()
        # 空きを待っているスレッドを進ませ、コマも手放す。
        while not self._frames.empty():
            try:
                self._frames.get_nowait()
            except queue.Empty:
                break

    def _run(self) -> None:
        while True:
            name = f": {self.path.name}"
            try:
                self._decode()
                reason = "動画の取り出しが途中で終わりました"
            except ToolError as exc:
                # 動画がいくつあっても同じ文にして、1 度だけ伝わるようにする。
                name, reason = "", str(exc)
            except (VideoError, OSError) as exc:
                reason = str(exc)
            if self._stopped.is_set():
                return
            self.failed = True
            self._on_error(f"動画を再生できません{name}\n{reason}")
            if os.path.isfile(self.path):
                return          # 待っても変わらない
            while not os.path.isfile(self.path):
                if self._stopped.wait(RETRY_INTERVAL):
                    return
            self.failed = False

    def _decode(self) -> None:
        if not os.path.isfile(self.path):
            raise VideoError(f"動画ファイルがありません: {self.path}")
        tool = probe()
        if not tool.ok:
            raise ToolError(tool.reason)
        rate = min(_own_rate(tool.path, self.path), self._limit)
        self._gap = 1 / rate
        width, height = self.box
        # 縮めるだけで、足りない分は描くときに拡大する。
        shrink = (f"min(1,min(max({width}/iw,{height}/ih),"
                  f"sqrt({LARGEST}/(iw*ih))))")
        filters = [
            f"fps={rate:g}",
            # 画素が正方形でない動画を、見た目の縦横比に直す。
            "scale=iw*sar:ih", "setsar=1",
            f"scale=w='max(1,round(iw*{shrink}))'"
            f":h='max(1,round(ih*{shrink}))'",
            "vflip",            # BMP は下の行から書くので、上からにする
        ]
        command = [
            tool.path, "-v", "error", "-nostdin", "-stream_loop", "-1",
            "-i", str(self.path), "-an", "-sn", "-vf", ",".join(filters),
            "-pix_fmt", "bgra", "-c:v", "bmp", "-f", "image2pipe", "-",
        ]
        with subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=NO_WINDOW) as process:
            self._process = process
            errors = []
            # 読まずにおくと、書き込みがつかえて ffmpeg が止まる。
            reader = threading.Thread(
                target=lambda: errors.extend(process.stderr.readlines()[-1:]),
                daemon=True)
            reader.start()
            try:
                while not self._stopped.is_set():
                    frame = read_frame(process.stdout)
                    if frame is None:
                        break
                    self._offer(frame)
            finally:
                process.kill()
            reader.join(2)
        if errors and not self._stopped.is_set():
            raise VideoError(errors[-1].decode("utf-8", "replace").strip())

    def _offer(self, frame) -> None:
        while not self._stopped.is_set():
            try:
                return self._frames.put(frame, timeout=0.5)
            except queue.Full:
                continue


def read_frame(pipe):
    """続けて流れてくる BMP から 1 コマを読む。終わりなら None。

    どのコマにも大きさが書いてあるので、前もって調べずに受け取れる。
    """
    head = pipe.read(_BMP_HEAD.size)
    if len(head) < _BMP_HEAD.size:
        return None
    mark, _size, _a, _b, start, _info, width, height = _BMP_HEAD.unpack(head)
    if mark != b"BM" or width <= 0 or height <= 0:
        raise VideoError("ffmpeg の出力を読めません")
    pipe.read(start - len(head))
    data = bytearray(width * height * 4)
    view, done = memoryview(data), 0
    while done < len(data):
        count = pipe.readinto(view[done:])
        if not count:
            return None
        done += count
    return VideoFrame(width, height, data)
