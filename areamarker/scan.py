"""デスクトップの走査と種類の分類。

デスクトップ（ユーザーの Desktop と Public Desktop）に置かれた物を列挙し、
拡張子とフォルダかどうかで種類（kind）に分ける。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

KIND_APP = "app"
KIND_FOLDER = "folder"
KIND_IMAGE = "image"
KIND_DOCUMENT = "document"
KIND_ARCHIVE = "archive"
KIND_OTHER = "other"

APP_EXTENSIONS = {".lnk", ".exe", ".url"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv"}
ARCHIVE_EXTENSIONS = {".zip", ".7z", ".rar"}

# デスクトップに常駐するが、整理の対象ではない物。
IGNORED_NAMES = {"desktop.ini"}


@dataclass
class Item:
    """デスクトップに置かれた物 1 件。"""

    name: str
    kind: str
    path: str


def classify(path: Path) -> str:
    """パスから種類を判定する。フォルダは拡張子より優先する。"""
    if path.is_dir():
        return KIND_FOLDER
    ext = path.suffix.lower()
    if ext in APP_EXTENSIONS:
        return KIND_APP
    if ext in IMAGE_EXTENSIONS:
        return KIND_IMAGE
    if ext in DOCUMENT_EXTENSIONS:
        return KIND_DOCUMENT
    if ext in ARCHIVE_EXTENSIONS:
        return KIND_ARCHIVE
    return KIND_OTHER


def default_desktop_paths() -> list[Path]:
    """走査先の既定値: ユーザーの Desktop と Public Desktop。

    存在するフォルダだけを返す。
    """
    candidates: list[Path] = [Path("~/Desktop").expanduser()]
    public = os.environ.get("PUBLIC")
    if public:
        candidates.append(Path(public).expanduser() / "Desktop")
    return [p for p in candidates if p.is_dir()]


def _is_hidden(path: Path) -> bool:
    return path.name.startswith(".")


def scan_desktop(paths=None) -> list[Item]:
    """デスクトップを走査し、物を種類つきで返す。

    paths を省略すると default_desktop_paths() を使う。各フォルダの
    直下だけを見る（再帰しない）。隠しファイルと desktop.ini は除く。
    結果は名前順（大文字小文字を区別しない）。
    """
    if paths is None:
        roots = default_desktop_paths()
    else:
        roots = [Path(p) for p in paths]
    items: list[Item] = []
    for root in roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if _is_hidden(entry):
                continue
            if entry.name.lower() in IGNORED_NAMES:
                continue
            items.append(
                Item(name=entry.name, kind=classify(entry), path=str(entry))
            )
    return items
