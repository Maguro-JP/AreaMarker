"""エリア定義と、物のエリアへの振り分け。

エリアは種類（kind）ごとに 1 つずつ持ち、並び順がそのまま表示順になる。
各エリアは名前と色（RGB）を持つ。
"""

from __future__ import annotations

from dataclasses import dataclass

from .scan import (
    KIND_APP,
    KIND_ARCHIVE,
    KIND_DOCUMENT,
    KIND_FOLDER,
    KIND_IMAGE,
    KIND_OTHER,
    Item,
)


@dataclass(frozen=True)
class Area:
    """エリア 1 つ。kind が振り分けの鍵、color は RGB の 3 つ組。"""

    kind: str
    name: str
    color: tuple[int, int, int]


# 既定のエリア定義（この順序で表示する）。
DEFAULT_AREAS: tuple[Area, ...] = (
    Area(kind=KIND_APP, name="アプリ", color=(64, 128, 255)),
    Area(kind=KIND_FOLDER, name="フォルダ", color=(255, 193, 7)),
    Area(kind=KIND_DOCUMENT, name="文書", color=(76, 175, 80)),
    Area(kind=KIND_IMAGE, name="画像", color=(156, 39, 176)),
    Area(kind=KIND_ARCHIVE, name="圧縮", color=(121, 85, 72)),
    Area(kind=KIND_OTHER, name="その他", color=(158, 158, 158)),
)


def area_for_kind(kind: str, areas=DEFAULT_AREAS) -> Area:
    """種類に対応するエリアを返す。未知の種類は「その他」に落とす。"""
    for area in areas:
        if area.kind == kind:
            return area
    for area in areas:
        if area.kind == KIND_OTHER:
            return area
    return areas[-1]


def group_items(items, areas=DEFAULT_AREAS) -> dict[str, list[Item]]:
    """物をエリアごとに振り分ける。

    戻り値はエリア名 -> 物の一覧で、エリア定義の順序を保つ。
    物が無いエリアも空の一覧で含める。
    """
    grouped: dict[str, list[Item]] = {area.name: [] for area in areas}
    for item in items:
        grouped[area_for_kind(item.kind, areas).name].append(item)
    return grouped
