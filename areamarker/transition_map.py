"""フォトフレームの演出名を、描画側（transitions）の実装名へ解決する。

核（photoframe）の語彙と描画側（transitions）の語彙は一部がずれて
いて、そのまま渡すと描画側が未知の名前として弾く
（transitions.resolve_transition が ValueError を出す）。名前の
対応はこのモジュールだけが持ち、再生の配線は Slide.transition を
必ずここに通してから描画側を呼ぶ。

- cut は描画側に対応が無い。意味自体が「演出なし」なので、
  特殊値 None に解決し、呼び出し側は演出フレームを挟まずに
  そのまま切り替える。
- blur も描画側に無いため、最も近い柔らかい切り替わりである
  fade（クロスフェード）に落とす。dissolve は粒子状の置き換えで
  遠いため採らない。
- 描画側にだけある名前（fade_white / push_* / zoom_out /
  dissolve）はこの対応表の対象外で、描画側の直接利用に残す。
"""

from __future__ import annotations

from . import transitions
from .photoframe import TRANSITION_NAMES

#: 核の演出名 -> 描画側の演出名。None は「演出フレームなし」。
CORE_TO_RENDER: dict[str, str | None] = {
    "cut": None,
    "fade": "fade",
    "fadeout": "fade_black",
    "slide_left": "slide_left",
    "slide_right": "slide_right",
    "slide_up": "slide_up",
    "slide_down": "slide_down",
    "wipe_left": "wipe_left",
    "wipe_right": "wipe_right",
    "zoom": "zoom_in",
    "blur": "fade",
}


def resolve_render_name(core_name, seed=None) -> str | None:
    """核の演出名を描画側の演出名に解決する。

    cut のときは None（演出フレームなしで即時に切り替える）。
    核の語彙に無い名前には ValueError。seed は将来の抽選用に
    受け取るだけで、現在は使わない。
    """
    if core_name not in CORE_TO_RENDER:
        raise ValueError(
            f"未知の演出です: {core_name!r}"
            f"（使えるのは {', '.join(TRANSITION_NAMES)}）"
        )
    return CORE_TO_RENDER[core_name]


def transition_frames_for(old_img, new_img, core_name, seconds, seed=None):
    """核の演出名で、古い画像から新しい画像へのフレーム列を作る。

    cut のときは空のリスト（演出フレームなし）。それ以外は
    解決した描画側の名前で transitions.transition_frames を呼ぶ。
    """
    render_name = resolve_render_name(core_name, seed=seed)
    if render_name is None:
        return []
    return transitions.transition_frames(
        old_img, new_img, render_name, seconds=seconds, seed=seed
    )
