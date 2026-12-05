"""写真が切り替わるときの演出（トランジション）。

フォトフレーム表示で写真と写真の間をつなぐ、動画制作で使われる
ような切り替わりの演出を、2枚の画像の間の中間フレーム列として
作る。transition_frames() と pan_zoom_frames() はどちらも純粋関数で、
画像の読み書きや壁紙の設定は行わない。作ったフレーム列をどう
見せるか（ライブ壁紙の窓に流す、静止画を順に設定する等）は
呼び出し側の仕事。

大きさの違う画像同士では、新しい画像の大きさに合わせて古い画像を
伸縮してから演出する。どの演出でも、先頭のフレームは古い画像と
一致し、末尾のフレームは新しい画像と一致する（端のフレームは
演出の計算結果ではなく入力そのもののコピーで保証する）。
"""

from __future__ import annotations

import random

from PIL import Image

# 切り替わりの演出の名前の一覧（"random" は含まない。おまかせの
# ときは resolve_transition() がこの中から1つ選ぶ）
AVAILABLE = (
    "fade",
    "fade_black",
    "fade_white",
    "slide_left",
    "slide_right",
    "slide_up",
    "slide_down",
    "push_left",
    "push_right",
    "push_up",
    "push_down",
    "wipe_left",
    "wipe_right",
    "zoom_in",
    "zoom_out",
    "dissolve",
)

# 切り替わりの既定の長さ（秒）とフレームレート
DEFAULT_SECONDS = 1.0
DEFAULT_FPS = 30

# zoom_out で最初にどれだけ拡大しておくか（倍率）
_ZOOM_OUT_START = 2.0


def _smooth(t: float) -> float:
    """0.0〜1.0 を滑らかに加速・減速する値へ写す（スムーズステップ）。"""
    return t * t * (3.0 - 2.0 * t)


def _frame_count(seconds: float, fps: int) -> int:
    """秒数とフレームレートからフレーム数を決める（最低2枚）。"""
    return max(2, int(round(seconds * fps)))


def _prepare(old_img, new_img):
    """2枚を RGB にそろえ、古い画像を新しい画像の大きさに合わせる。"""
    new = new_img.convert("RGB")
    old = old_img.convert("RGB")
    if old.size != new.size:
        old = old.resize(new.size)
    return old, new


def resolve_transition(name, seed=None):
    """演出の名前を確定させる。

    "random"（おまかせ）のときは AVAILABLE から1つ選ぶ。seed を
    渡すと同じ seed ではいつも同じ演出になる。それ以外の名前は
    AVAILABLE にあればそのまま返し、無ければ ValueError。
    """
    if name == "random":
        rng = random.Random(seed) if seed is not None else random
        return rng.choice(AVAILABLE)
    if name not in AVAILABLE:
        raise ValueError(
            f"未知の演出です: {name!r}（使えるのは {', '.join(AVAILABLE)} と random）"
        )
    return name


# --- 演出ごとの1フレーム分の計算（t は 0.0〜1.0 の進み具合） ---


def _fade(old, new, t, ctx):
    return Image.blend(old, new, _smooth(t))


def _fade_via(old, new, t, color):
    """一度 color（黒や白）の単色へ落としてから次の画像へ移る。"""
    veil = Image.new("RGB", new.size, color)
    if t < 0.5:
        return Image.blend(old, veil, _smooth(t * 2.0))
    return Image.blend(veil, new, _smooth((t - 0.5) * 2.0))


def _fade_black(old, new, t, ctx):
    return _fade_via(old, new, t, (0, 0, 0))


def _fade_white(old, new, t, ctx):
    return _fade_via(old, new, t, (255, 255, 255))


def _slide_left(old, new, t, ctx):
    """新しい画像が右から滑り込む（左へ動く）。"""
    w, h = new.size
    vis = int(round(t * w))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((0, 0, vis, h)), (w - vis, 0))
    return frame


def _slide_right(old, new, t, ctx):
    """新しい画像が左から滑り込む（右へ動く）。"""
    w, h = new.size
    vis = int(round(t * w))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((w - vis, 0, w, h)), (0, 0))
    return frame


def _slide_up(old, new, t, ctx):
    """新しい画像が下から滑り込む（上へ動く）。"""
    w, h = new.size
    vis = int(round(t * h))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((0, 0, w, vis)), (0, h - vis))
    return frame


def _slide_down(old, new, t, ctx):
    """新しい画像が上から滑り込む（下へ動く）。"""
    w, h = new.size
    vis = int(round(t * h))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((0, h - vis, w, h)), (0, 0))
    return frame


def _push_left(old, new, t, ctx):
    """古い画像が左へ押し出され、新しい画像が右から続く。"""
    w, h = new.size
    shift = int(round(t * w))
    frame = Image.new("RGB", new.size)
    if shift < w:
        frame.paste(old.crop((shift, 0, w, h)), (0, 0))
    if shift > 0:
        frame.paste(new.crop((0, 0, shift, h)), (w - shift, 0))
    return frame


def _push_right(old, new, t, ctx):
    """古い画像が右へ押し出され、新しい画像が左から続く。"""
    w, h = new.size
    shift = int(round(t * w))
    frame = Image.new("RGB", new.size)
    if shift > 0:
        frame.paste(new.crop((w - shift, 0, w, h)), (0, 0))
    if shift < w:
        frame.paste(old.crop((0, 0, w - shift, h)), (shift, 0))
    return frame


def _push_up(old, new, t, ctx):
    """古い画像が上へ押し出され、新しい画像が下から続く。"""
    w, h = new.size
    shift = int(round(t * h))
    frame = Image.new("RGB", new.size)
    if shift < h:
        frame.paste(old.crop((0, shift, w, h)), (0, 0))
    if shift > 0:
        frame.paste(new.crop((0, 0, w, shift)), (0, h - shift))
    return frame


def _push_down(old, new, t, ctx):
    """古い画像が下へ押し出され、新しい画像が上から続く。"""
    w, h = new.size
    shift = int(round(t * h))
    frame = Image.new("RGB", new.size)
    if shift > 0:
        frame.paste(new.crop((0, h - shift, w, h)), (0, 0))
    if shift < h:
        frame.paste(old.crop((0, 0, w, h - shift)), (0, shift))
    return frame


def _wipe_left(old, new, t, ctx):
    """境目が右から左へ移動し、新しい画像がその場に現れる。"""
    w, h = new.size
    vis = int(round(t * w))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((w - vis, 0, w, h)), (w - vis, 0))
    return frame


def _wipe_right(old, new, t, ctx):
    """境目が左から右へ移動し、新しい画像がその場に現れる。"""
    w, h = new.size
    vis = int(round(t * w))
    frame = old.copy()
    if vis > 0:
        frame.paste(new.crop((0, 0, vis, h)), (0, 0))
    return frame


def _zoom_in(old, new, t, ctx):
    """新しい画像が中央で小さい所から大きくなって現れる。"""
    w, h = new.size
    if t <= 0.0:
        return old.copy()
    scaled = new.resize(
        (max(1, int(round(w * t))), max(1, int(round(h * t)))),
        Image.LANCZOS,
    )
    frame = old.copy()
    frame.paste(scaled, ((w - scaled.width) // 2, (h - scaled.height) // 2))
    return frame


def _zoom_out(old, new, t, ctx):
    """新しい画像が拡大された状態から引いて全体に落ち着く。"""
    w, h = new.size
    scale = 1.0 + (1.0 - t) * (_ZOOM_OUT_START - 1.0)
    return _zoomed(new, scale)


def _zoomed(img, scale, center=(0.5, 0.5)):
    """img の center 付近を scale 倍に拡大した、同寸の画像を返す。

    scale >= 1 では中央付近の切り抜きを全体へ広げる。scale < 1 では
    縮小した画像を黒い地の中央に置く（写真の額縁のような見え方）。
    scale == 1 では入力のコピーそのもの。
    """
    w, h = img.size
    if scale == 1.0:
        return img.copy()
    if scale > 1.0:
        crop_w = max(1, int(round(w / scale)))
        crop_h = max(1, int(round(h / scale)))
        cx, cy = center
        left = min(max(0, int(round(cx * w - crop_w / 2))), w - crop_w)
        top = min(max(0, int(round(cy * h - crop_h / 2))), h - crop_h)
        return img.crop((left, top, left + crop_w, top + crop_h)).resize(
            (w, h), Image.LANCZOS
        )
    scaled = img.resize(
        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
        Image.LANCZOS,
    )
    frame = Image.new("RGB", (w, h), (0, 0, 0))
    frame.paste(scaled, ((w - scaled.width) // 2, (h - scaled.height) // 2))
    return frame


def _make_noise(size, seed):
    """dissolve 用の、画素ごとの敷居値（グレースケール画像）を作る。

    敷居値は切り替わり全体で1回だけ決める（フレームごとに決め直すと
    散らばり方がちらついてしまう）。seed が同じなら同じ敷居値になる。
    """
    w, h = size
    rng = random.Random(seed)
    return Image.frombytes("L", (w, h), rng.randbytes(w * h))


def _dissolve(old, new, t, noise):
    """画素がばらばらに散らばるように切り替わる（ディゾルブ）。

    画素ごとの敷居値（noise）を進み具合が超えた画素から、新しい
    画像に置き換える。敷居値の作り方は _make_noise を参照。
    """
    threshold = int(round(t * 255))
    mask = noise.point(lambda v: 255 if v <= threshold else 0)
    return Image.composite(new, old, mask)


_EFFECTS = {
    "fade": _fade,
    "fade_black": _fade_black,
    "fade_white": _fade_white,
    "slide_left": _slide_left,
    "slide_right": _slide_right,
    "slide_up": _slide_up,
    "slide_down": _slide_down,
    "push_left": _push_left,
    "push_right": _push_right,
    "push_up": _push_up,
    "push_down": _push_down,
    "wipe_left": _wipe_left,
    "wipe_right": _wipe_right,
    "zoom_in": _zoom_in,
    "zoom_out": _zoom_out,
    "dissolve": _dissolve,
}


def transition_frames(
    old_img,
    new_img,
    name,
    seconds: float = DEFAULT_SECONDS,
    fps: int = DEFAULT_FPS,
    seed=None,
):
    """古い画像から新しい画像への切り替わりのフレーム列を作る。

    name は演出の名前（AVAILABLE のいずれか、または "random" で
    おまかせ）。seconds は切り替わりの長さ、fps は1秒あたりの
    フレーム数で、フレーム数は round(seconds * fps)（最低2枚）。
    seed は "random" の選択と dissolve の散らばり方を決める乱数の種
    （同じ seed では同じ結果になる）。大きさが違う画像は新しい画像の
    大きさに合わせる。返り値の先頭は古い画像、末尾は新しい画像と
    一致する。入力の画像は変更しない。
    """
    resolved = resolve_transition(name, seed=seed)
    old, new = _prepare(old_img, new_img)
    effect = _EFFECTS[resolved]
    # dissolve だけ、切り替わり全体で使う敷居値を先に1回決める
    ctx = _make_noise(new.size, seed) if resolved == "dissolve" else None
    count = _frame_count(seconds, fps)
    result = []
    for i in range(count):
        t = i / (count - 1)
        result.append(effect(old, new, t, ctx))
    # 端のフレームは入力そのものに差し替えて一致を保証する
    result[0] = old.copy()
    result[-1] = new.copy()
    return result


def pan_zoom_frames(
    img,
    seconds: float = 4.0,
    fps: int = DEFAULT_FPS,
    zoom_to: float = 1.15,
    center=(0.5, 0.5),
):
    """1枚の画像をゆっくり拡大（縮小）しながら出すフレーム列。

    写真を表示している間の演出（ケン・バーンズ効果）。倍率は
    1.0 から zoom_to へ直線に変わる。zoom_to > 1 で拡大、
    zoom_to < 1 で縮小（黒い地に額縁のように収まる）、
    zoom_to == 1 では全フレームが入力と一致する。center は拡大の
    中心（横・縦それぞれ 0.0〜1.0 の割合、既定は中央）。
    フレーム数は round(seconds * fps)（最低2枚）。入力は変更しない。
    """
    base = img.convert("RGB")
    count = _frame_count(seconds, fps)
    result = []
    for i in range(count):
        u = i / (count - 1)
        scale = 1.0 + (zoom_to - 1.0) * u
        result.append(_zoomed(base, scale, center))
    return result
