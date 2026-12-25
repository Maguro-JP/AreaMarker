"""フォトフレームの再生: スライドを順に表示する。

核（photoframe）が決めた再生並び（Slide の列）を受け取り、1枚ずつ
間隔をあけて進める（run_photoframe_cycle）。PhotoPlayer は、それを別の
スレッドで回し、モニターの大きさに合わせた画像と切り替わりの演出
（transition_map 経由で transitions が作る）を、描くスレッドへ渡す。

run_photoframe_cycle は、表示する関数を呼び出し側から受け取り、待機も
sleep_fn / stop_event を差し替えられるため、試験では実時間も画面も
使わずに再生の流れを確認できる。
"""

from __future__ import annotations

import logging
import random
import threading
import time

from PIL import Image

from . import transition_map
from .photoframe import PhotoFrame, collect_images

#: 収まりが悪いときの地の色（render の背景色に合わせる）
DEFAULT_BACKGROUND = (24, 26, 32)
logger = logging.getLogger(__name__)


class SlideImageError(OSError):
    """The slide source could not be opened or decoded."""


def fit_image(img, size, fit, background=DEFAULT_BACKGROUND):
    """画像を size に合わせて敷く形に整える。

    - cover: 全面を覆うよう拡大縮小し、はみ出しは中央で切り取る
    - contain: 全体が収まるよう拡大縮小し、余白は background 色
    - stretch: 縦横比を無視して size ちょうどに引き伸ばす
    それ以外の fit は cover として扱う。入力の画像は変更しない。
    """
    width, height = size
    source = img.convert("RGB")
    if fit == "stretch":
        return source.resize((width, height))
    scale_w = width / source.width
    scale_h = height / source.height
    if fit == "contain":
        scale = min(scale_w, scale_h)
    else:  # cover（および未知の fit）
        scale = max(scale_w, scale_h)
    resized = source.resize(
        (max(1, round(source.width * scale)),
         max(1, round(source.height * scale)))
    )
    if fit == "contain":
        canvas = Image.new("RGB", (width, height), background)
        canvas.paste(
            resized,
            ((width - resized.width) // 2, (height - resized.height) // 2),
        )
        return canvas
    left = (resized.width - width) // 2
    top = (resized.height - height) // 2
    return resized.crop((left, top, left + width, top + height))


def load_slide_image(slide, size):
    """Slide の画像を読み、fit に合わせて size に整えた画像を返す。"""
    try:
        img = Image.open(slide.path)
    except (OSError, Image.DecompressionBombError) as exc:
        raise SlideImageError(str(exc)) from exc
    with img:
        try:
            img.load()
        except (OSError, Image.DecompressionBombError) as exc:
            raise SlideImageError(str(exc)) from exc
        return fit_image(img, size, slide.fit)


def run_photoframe_cycle(
    section,
    show_slide,
    *,
    stop_event=None,
    sleep_fn=None,
    max_slides=None,
    seed=None,
):
    """フォトフレームを再生し続け、表示した枚数を返す。

    section は photoframe 節（核の normalize を通す前でもよい）。
    show_slide(slide) はその Slide を表示する。画像を開けなければ
    SlideImageError を出し、その 1 枚を飛ばさせる。False を返した
    ときは表示枚数に含めず再生を止める。
    表示の間隔は Slide.interval で、stop_event があれば
    event.wait で、無ければ sleep_fn で待つ（どちらも無ければ
    time.sleep）。stop_event が立ったら、待機の途中でも止まる。
    max_slides を渡すとその枚数で止まる（試験用）。
    対象画像が無ければ何も表示せず 0 を返す。
    """
    frame = PhotoFrame(section, rng=random.Random(seed))
    if len(frame) == 0:
        return 0
    shown = 0
    failed = set()
    while True:
        if stop_event is not None and stop_event.is_set():
            break
        slide = frame.current_slide()
        if slide is None:
            break
        try:
            kept = show_slide(slide)
        except SlideImageError as exc:
            if slide.path not in failed:
                logger.warning("フォトフレーム画像を読み込めません: %s: %s", slide.path, exc)
            failed.add(slide.path)
            if len(failed) >= len(frame):
                break
            frame.next_slide()
            continue
        failed.clear()
        if kept is False:
            break
        shown += 1
        if max_slides is not None and shown >= max_slides:
            break
        if stop_event is not None:
            if stop_event.wait(slide.interval):
                break
        elif sleep_fn is not None:
            sleep_fn(slide.interval)
        else:
            time.sleep(slide.interval)
        frame.next_slide()
    return shown


class PhotoPlayer:
    """写真を別のスレッドで進め、大きさごとの今の絵を渡す。

    sizes は描く先の (幅, 高さ) の集まり。どのモニターも同じ写真を同時に
    映し、絵はそれぞれの大きさで作る。transitions が False なら、演出を
    挟まずに切り替える。新しい絵ができるたびに on_change を呼び、映せる
    写真が無くなったら、そのたびに理由を on_error に 1 度渡す。画像の
    ファイルが見つからないのなら、現れるのを待って始め直す。
    """

    #: 切り替わりの間に、1 秒に作る絵の数の上限。
    FPS = 30
    #: 画像が見つからないとき（つながる前のネットワークの場所など）に
    #: 見直す間隔（秒）。広いフォルダーもあるので、短くしない。
    RETRY_INTERVAL = 10.0

    def __init__(self, section, sizes, transitions=True, on_error=None,
                 on_change=None):
        self._section = section
        self._sizes = tuple(sizes)
        self._transitions = transitions
        self._on_error = on_error or (lambda reason: None)
        self._on_change = on_change or (lambda: None)
        self._stopped = threading.Event()
        self._changed = threading.Lock()
        self._ready = {}
        self._shown = {}
        self._thread = threading.Thread(
            target=self._run, name="areamarker-写真", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()

    def take(self) -> dict:
        """前に渡したあとで替わった絵を {大きさ: RGB 画像} で返す。"""
        with self._changed:
            ready, self._ready = self._ready, {}
            return ready

    def _run(self) -> None:
        while True:
            reason = "写真を 1 枚も開けません"
            try:
                if not self._found():
                    reason = ("フォトフレームの対象画像がありません"
                              "（対象フォルダや画像の設定を確認してください）")
                run_photoframe_cycle(
                    self._section, self._show, stop_event=self._stopped)
            except Exception as exc:
                logger.exception("フォトフレームが止まりました")
                reason = str(exc)
            if self._stopped.is_set():
                return
            self._on_error(f"フォトフレームを再生できません。\n{reason}")
            if self._found():
                return          # 待っても変わらない
            while not self._found():
                if self._stopped.wait(self.RETRY_INTERVAL):
                    return
            self._shown = {}    # 前の写真からの演出は挟まない

    def _found(self) -> bool:
        """映す画像のファイルが 1 つでもあるか。"""
        try:
            return bool(collect_images(self._section))
        except OSError:
            return False

    def _publish(self, images) -> None:
        with self._changed:
            self._ready.update(images)
        self._on_change()

    def _show(self, slide):
        images = {size: load_slide_image(slide, size) for size in self._sizes}
        painters = {}
        if self._transitions:
            seed = random.randrange(2 ** 32)
            painters = {
                size: transition_map.transition_for(
                    self._shown[size], image, slide.transition, seed=seed)
                for size, image in images.items() if size in self._shown}
            painters = {size: painter for size, painter in painters.items()
                        if painter is not None}
        began = time.monotonic()
        while painters and not self._stopped.is_set():
            now = time.monotonic()
            progress = (now - began) / slide.transition_seconds
            if progress >= 1:
                break
            self._publish({size: painter(progress)
                           for size, painter in painters.items()})
            self._stopped.wait(
                max(0.0, 1 / self.FPS - (time.monotonic() - now)))
        self._shown = images
        self._publish(images)
        return None if not self._stopped.is_set() else False
