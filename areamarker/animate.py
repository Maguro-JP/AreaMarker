"""壁紙が切り替わるときのフェードアニメーション。

割り切り: デスクトップの壁紙は静止画しか設定できないため、動画壁紙には
しない。新しい壁紙を適用する瞬間だけ、古い壁紙から新しい壁紙へ
徐々に混ざる中間の画像（フレーム）を短い間隔で順に設定し、最後に
本物の新しい壁紙を設定することで、切り替わりをフェードに見せる。
アニメーションが終わったあとは通常の静止画の壁紙として残る。

frames() は純粋関数で、画像の読み書きや壁紙の設定は行わない。
apply_animated() がフレームをファイルに書き出し、set_fn（壁紙を
設定する関数、通常は apply.set_wallpaper）を順に呼ぶ。
"""

from __future__ import annotations

import os
import time

from PIL import Image

# 切り替わりアニメーションの既定のフレーム数と間隔（秒）
DEFAULT_FRAME_COUNT = 12
DEFAULT_INTERVAL = 0.05


def _ease_in_out(t: float) -> float:
    """0.0〜1.0 を滑らかに加速・減速する値へ写す（スムーズステップ）。"""
    return t * t * (3.0 - 2.0 * t)


def frames(old_img, new_img, count: int = DEFAULT_FRAME_COUNT):
    """古い壁紙から新しい壁紙へ混ざるフレーム列を作る。

    old_img / new_img は PIL の Image。大きさが違う場合は new_img を
    old_img の大きさに合わせてから混ぜる。返り値は count 枚の Image で、
    先頭は old_img と一致し、末尾は new_img と一致する。混ざり具合は
    イーズインアウト（最初と最後はゆっくり、中ほどは速く）。
    入力の画像は変更しない。count は 2 以上が必要。
    """
    if count < 2:
        raise ValueError(f"count は 2 以上が必要です: {count}")
    old = old_img.convert("RGB")
    new = new_img.convert("RGB")
    if new.size != old.size:
        new = new.resize(old.size)
    result = []
    for i in range(count):
        if i == 0:
            result.append(old.copy())
            continue
        if i == count - 1:
            result.append(new.copy())
            continue
        t = _ease_in_out(i / (count - 1))
        result.append(Image.blend(old, new, t))
    return result


def apply_animated(
    image_path,
    set_fn,
    frames_dir,
    old_image_path=None,
    count: int = DEFAULT_FRAME_COUNT,
    interval: float = DEFAULT_INTERVAL,
    sleep_fn=time.sleep,
):
    """新しい壁紙を、フェードアニメーションつきで設定する。

    image_path が新しい壁紙の画像ファイル。old_image_path に古い壁紙の
    画像ファイルがあればそこから混ぜ、無ければ黒い画像から混ぜる。
    フレームは frames_dir に frame_000.png, frame_001.png, ... として
    書き出し、set_fn(パスの文字列) をフレームの順に呼び、間隔 interval
    秒（sleep_fn で差し替え可能）あけて、最後に set_fn を image_path
    本体で呼ぶ。返り値は set_fn に渡したパスの並び（フレーム＋本体）。
    set_fn の返り値には依存しない（apply.set_wallpaper の ApplyResult
    でも、単なる記録用の関数でもよい）。
    """
    new_img = Image.open(image_path).convert("RGB")
    if old_image_path is not None and os.path.isfile(old_image_path):
        old_img = Image.open(old_image_path).convert("RGB")
    else:
        old_img = Image.new("RGB", new_img.size, (0, 0, 0))
    os.makedirs(frames_dir, exist_ok=True)
    called = []
    for i, frame in enumerate(frames(old_img, new_img, count)):
        frame_path = os.path.join(frames_dir, f"frame_{i:03d}.png")
        frame.save(frame_path)
        set_fn(frame_path)
        called.append(frame_path)
        if interval > 0:
            sleep_fn(interval)
    final_path = os.fspath(image_path)
    set_fn(final_path)
    called.append(final_path)
    return called
