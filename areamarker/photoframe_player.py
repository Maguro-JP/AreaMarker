"""フォトフレームの再生: スライドを壁紙として順に表示する。

核（photoframe）が決めた再生並び（Slide の列）を受け取り、1枚
ごとに「背景に敷いた画像の上にエリアを描いた壁紙」を作って、
切り替わりの瞬間には演出フレーム（transition_map 経由で
transitions が生成）を挟みながら表示する。

このモジュールは壁紙の設定そのものは行わない。表示用の画像を
作る関数（render_slide）と、画像と演出フレームを実際に表示する
関数（apply_slide）を呼び出し側（cli）から受け取る。待機も
sleep_fn / stop_event を差し替えられるため、試験では実時間も
壁紙設定も使わずに再生の流れを確認できる。
"""

from __future__ import annotations

import logging
import random
import time

from PIL import Image

from . import transition_map
from .photoframe import PhotoFrame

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


def frames_between(old_img, new_img, slide, seed=None):
    """前の壁紙から Slide の壁紙への切り替わりのフレーム列を作る。

    演出の名前は Slide.transition（核の語彙）を transition_map で
    描画側の名前に解決してから使う。cut のときは空のリスト。
    old_img が None（最初の1枚）のときも空のリスト。
    """
    if old_img is None:
        return []
    return transition_map.transition_frames_for(
        old_img, new_img, slide.transition,
        seconds=slide.transition_seconds, seed=seed,
    )


def run_photoframe_cycle(
    section,
    render_slide,
    apply_slide,
    *,
    stop_event=None,
    sleep_fn=None,
    max_slides=None,
    seed=None,
):
    """フォトフレームを再生し続け、表示した枚数を返す。

    section は photoframe 節（核の normalize を通す前でもよい）。
    render_slide(slide) はその Slide の壁紙画像（PIL Image）を返し、
    apply_slide(image, frames) は演出フレーム列を挟んで画像を
    表示する。False を返したときは表示枚数に含めず再生を止める。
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
    previous = None
    failed = set()
    while True:
        if stop_event is not None and stop_event.is_set():
            break
        slide = frame.current_slide()
        if slide is None:
            break
        try:
            image = render_slide(slide)
        except SlideImageError as exc:
            if slide.path not in failed:
                logger.warning("フォトフレーム画像を読み込めません: %s: %s", slide.path, exc)
            failed.add(slide.path)
            if len(failed) >= len(frame):
                # Rescan may have removed failed paths from the previous cycle.
                failed.intersection_update(item.path for item in frame.slides())
                if len(failed) >= len(frame):
                    break
            frame.next_slide()
            continue
        failed.clear()
        if stop_event is not None and stop_event.is_set():
            break
        frames = frames_between(previous, image, slide, seed=seed)
        if stop_event is not None and stop_event.is_set():
            break
        if apply_slide(image, frames) is False:
            break
        shown += 1
        previous = image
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
