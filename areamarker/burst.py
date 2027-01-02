"""割れた泡。

膜は、触れた所に穴があき、そこから反対側へ、すばやく縮んで消える。縮んだ
膜は細かいしずくになり、外へ飛び散って落ちる。

描画も Windows の呼び出しも持たない。座標は実画素で、y は下へ増える。
"""
from __future__ import annotations

import math

#: 膜が消えるまでの秒数と、しずくが消えるまでの秒数の上限。
OPENING, LASTING = 0.13, 0.85
#: 割れてから、次の泡が膨らみ始めるまでの秒数。
AWAY = 1.1

# ここからの長さは、縦 1080 画素の画面での画素。
_DROPS = (18, 44)       # しずくの数の下限と上限
_SPACING = 16.0         # しずく 1 つが受け持つ、縁の長さ
_SPEED = (110.0, 330.0)  # 飛び出す速さ（毎秒）
_SIZE = (1.6, 5.0)      # しずくの半径
_SLOWING = 3.4          # 空気で遅くなる割合（毎秒）
_FALLING = 620.0        # 落ちる加速度（毎秒毎秒）


class Burst:
    """割れた泡 1 つの、膜の残りとしずく。

    outline は割れたときの縁の点の並び、spot は触れた所（縁の中）。color は
    エリアの色、clip は描いてよい範囲。
    """

    def __init__(self, outline, spot, color, clip, scale, time, rng):
        self.color, self.clip, self.scale = color, clip, scale
        self._outline, self._spot, self._time = tuple(outline), spot, time
        self._reach = max(math.dist(spot, point) for point in outline)
        around = sum(math.dist(*pair) for pair in zip(
            outline, (*outline[1:], outline[0])))
        count = round(min(_DROPS[1], max(
            _DROPS[0], around / (_SPACING * scale))))
        self._drops = tuple(
            self._drop(index, count, rng) for index in range(count))

    def _drop(self, index, count, rng) -> tuple:
        """しずく 1 つの (出る時刻, x, y, 速さの x, y, 半径, 消えるまでの秒数)。"""
        x, y = self._outline[
            int((index + rng.random()) * len(self._outline) / count)
            % len(self._outline)]
        far = math.dist(self._spot, (x, y))
        angle = math.atan2(y - self._spot[1], x - self._spot[0]) \
            + rng.uniform(-0.5, 0.5)
        speed = rng.uniform(*_SPEED) * self.scale
        return (OPENING * far / (self._reach or 1.0), x, y,
                speed * math.cos(angle), speed * math.sin(angle),
                rng.uniform(*_SIZE) * self.scale,
                rng.uniform(0.55, 1.0) * (LASTING - OPENING))

    def over(self, time) -> bool:
        """全て消えたか。"""
        return not 0 <= time - self._time < LASTING

    def film(self, time, width=None):
        """残っている膜の (外の線, 穴の線)。もう無ければ None。

        width を渡すと、縁からその幅の帯だけを返す。
        """
        part = (time - self._time) / OPENING
        if not 0 <= part < 1:
            return None
        (left, top), gone = self._spot, self._reach * part
        hole = []
        for x, y in self._outline:
            far = math.dist((left, top), (x, y)) or 1.0
            near = gone if width is None else max(gone, far - width)
            share = min(1.0, near / far)
            hole.append((left + (x - left) * share, top + (y - top) * share))
        return self._outline, tuple(hole)

    def drops(self, time) -> list:
        """今見えるしずくの (x, y, 半径)。"""
        made = []
        for start, x, y, across, down, size, lasting in self._drops:
            past = time - self._time - start
            if 0 <= past < lasting:
                # 速さに比例して遅くなる物が、past 秒で進む割合。
                gone = (1 - math.exp(-_SLOWING * past)) / _SLOWING
                fall = _FALLING * self.scale * (past - gone) / _SLOWING
                made.append((x + across * gone, y + down * gone + fall,
                             size * (1 - (past / lasting) ** 2)))
        return made
