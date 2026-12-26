"""フォトフレームの核: どの画像を・どの演出で・何秒出すかを決める。

壁紙の背景を、フォトフレーム／スクリーンセーバーのように写真が
移り変わる形にするための決定部分だけを担当する。実際の描画と
切り替わり演出そのものは描画側（render / transitions）の仕事で、
ここでは「次に表示する画像と、その画像に効く設定（間隔・演出・
fit）」を順に返す再生状態の機械までを用意する。

設定は areamarker.json の photoframe 節で与える。

- enabled: オンオフ
- source_folder: 対象フォルダ（サブフォルダの中を含む全画像を使う）
- images: 特定の画像の並び（フォルダと併用可）
- order: "sequential"（名前順）/ "random"（一周ごとに混ぜ直す）/
  "omakase"（おまかせ。順番も間隔も演出も自動で決める）
- interval: 切り替え間隔の秒（既定 30）
- transition: 既定の切り替わり演出の名前
- transition_seconds: 演出の長さ（既定 1.0）
- fit: "cover" / "contain" / "stretch"
- per_image: 画像パス -> {interval, transition, fit, enabled} の
  画像ごとの上書き。全体設定（まとめて設定）より優先する。
  enabled が false の画像は再生から除く。
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from pathlib import Path

from .scan import IMAGE_EXTENSIONS

ORDER_SEQUENTIAL = "sequential"
ORDER_RANDOM = "random"
ORDER_OMAKASE = "omakase"
ORDERS = (ORDER_SEQUENTIAL, ORDER_RANDOM, ORDER_OMAKASE)

FIT_COVER = "cover"
FIT_CONTAIN = "contain"
FIT_STRETCH = "stretch"
FITS = (FIT_COVER, FIT_CONTAIN, FIT_STRETCH)

# 切り替わり演出の名前の語彙。動画制作で使われる一般的な物を用意する。
# 描画側（transitions）の実装名とは一部がずれるため、実際の演出へは
# transition_map がこの名前を描画側の名前に解決してから渡す。
# 設定画面（settings）が使う別名 "none"（演出なし）は TRANSITION_CUT
# の別名として受け付ける。また、全体設定と画像ごとの設定では
# "random" / "omakase" も使え、その場合は画像ごとに TRANSITION_NAMES
# から抽選して Slide.transition は必ず TRANSITION_NAMES の名前になる。
TRANSITION_CUT = "cut"
TRANSITION_FADE = "fade"
TRANSITION_FADEOUT = "fadeout"
TRANSITION_SLIDE_LEFT = "slide_left"
TRANSITION_SLIDE_RIGHT = "slide_right"
TRANSITION_SLIDE_UP = "slide_up"
TRANSITION_SLIDE_DOWN = "slide_down"
TRANSITION_WIPE_LEFT = "wipe_left"
TRANSITION_WIPE_RIGHT = "wipe_right"
TRANSITION_ZOOM = "zoom"
TRANSITION_BLUR = "blur"
TRANSITION_NAMES = (
    TRANSITION_CUT,
    TRANSITION_FADE,
    TRANSITION_FADEOUT,
    TRANSITION_SLIDE_LEFT,
    TRANSITION_SLIDE_RIGHT,
    TRANSITION_SLIDE_UP,
    TRANSITION_SLIDE_DOWN,
    TRANSITION_WIPE_LEFT,
    TRANSITION_WIPE_RIGHT,
    TRANSITION_ZOOM,
    TRANSITION_BLUR,
)

# 設定画面が使う演出の別名 -> この語彙の名前。
TRANSITION_ALIASES = {"none": TRANSITION_CUT}
# 演出を画像ごとに抽選する目印（全体設定・画像ごとの設定で使える）。
TRANSITION_DRAW = ("random", "omakase")

DEFAULT_ENABLED = False
DEFAULT_ORDER = ORDER_SEQUENTIAL
DEFAULT_INTERVAL = 30.0
DEFAULT_TRANSITION = TRANSITION_FADE
DEFAULT_TRANSITION_SECONDS = 1.0
DEFAULT_FIT = FIT_COVER

# おまかせが画像ごとに自動で選ぶ間隔の候補（秒）。
OMAKASE_INTERVALS = (15.0, 20.0, 30.0, 45.0, 60.0)


@dataclass(frozen=True)
class Slide:
    """表示する画像 1 枚と、その画像に効く設定。"""

    path: str
    interval: float
    transition: str
    transition_seconds: float
    fit: str


def _positive_number(value):
    """正の数なら float にした値、それ以外は None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def _normalize_per_image(raw) -> dict:
    """per_image の上書きを正規化する。

    キーはパス文字列。値からは interval / transition / fit /
    enabled の正しい物だけを残す（不正な項目は落とし、全体設定に
    倒れるようにする）。
    """
    result: dict = {}
    if not isinstance(raw, dict):
        return result
    for key, value in raw.items():
        if not isinstance(value, dict):
            continue
        entry: dict = {}
        interval = _positive_number(value.get("interval"))
        if interval is not None:
            entry["interval"] = interval
        transition = value.get("transition")
        transition = TRANSITION_ALIASES.get(transition, transition)
        if transition in TRANSITION_NAMES or transition in TRANSITION_DRAW:
            entry["transition"] = transition
        fit = value.get("fit")
        if fit in FITS:
            entry["fit"] = fit
        enabled = value.get("enabled")
        if isinstance(enabled, bool):
            entry["enabled"] = enabled
        result[str(key)] = entry
    return result


def default_photoframe() -> dict:
    """フォトフレーム設定の既定値を新しい dict で返す。"""
    return {
        "enabled": DEFAULT_ENABLED,
        "source_folder": None,
        "images": [],
        "order": DEFAULT_ORDER,
        "interval": DEFAULT_INTERVAL,
        "transition": DEFAULT_TRANSITION,
        "transition_seconds": DEFAULT_TRANSITION_SECONDS,
        "fit": DEFAULT_FIT,
        "per_image": {},
    }


def normalize_photoframe(raw) -> dict:
    """photoframe 節の生データを正規化する。

    dict で無い入力や不正な値は黙って既定値に倒す（設定画面や
    手書きの設定ファイルの多少の崩れで再生全体が止まらないため）。
    """
    section = default_photoframe()
    if not isinstance(raw, dict):
        return section
    enabled = raw.get("enabled")
    if isinstance(enabled, bool):
        section["enabled"] = enabled
    folder = raw.get("source_folder")
    if isinstance(folder, str) and folder:
        section["source_folder"] = folder
    images = raw.get("images")
    if isinstance(images, list):
        section["images"] = [str(p) for p in images if isinstance(p, str) and p]
    order = raw.get("order")
    if order in ORDERS:
        section["order"] = order
    interval = _positive_number(raw.get("interval"))
    if interval is not None:
        section["interval"] = interval
    transition = raw.get("transition")
    transition = TRANSITION_ALIASES.get(transition, transition)
    if transition in TRANSITION_NAMES or transition in TRANSITION_DRAW:
        section["transition"] = transition
    seconds = _positive_number(raw.get("transition_seconds"))
    if seconds is not None:
        section["transition_seconds"] = seconds
    fit = raw.get("fit")
    if fit in FITS:
        section["fit"] = fit
    section["per_image"] = _normalize_per_image(raw.get("per_image"))
    return section


def _is_image_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS


def _path_key(path_str: str) -> str:
    """Identity of an image path: absolute, '..' folded, OS case rules."""
    expanded = os.path.expanduser(str(path_str))
    return os.path.normcase(os.path.normpath(os.path.abspath(expanded)))


def _per_image_for(section: dict, path_str: str) -> dict:
    """画像パスに対応する per_image の上書きを返す。

    キーの表記の揺れ（"./" の有無など）は Path の正規形で吸収する。
    """
    per_image = section.get("per_image") or {}
    if path_str in per_image:
        return per_image[path_str]
    normalized = _path_key(path_str)
    for key, value in per_image.items():
        if _path_key(key) == normalized:
            return value
    return {}


def _folder_images(root: Path, stopped=lambda: False) -> list[Path]:
    """root 以下（サブフォルダを含む）の画像を相対パス順に返す。

    並びは root からの相対パスを小文字化した順で、直下だけの場合は
    従来の名前順と一致する。隠しファイルと隠しフォルダの中身は
    従来どおり除く。シンボリックリンクのフォルダはたどらない
    （循環で終わらなくなるのを防ぐため。os.walk の既定の挙動）。
    stopped() が真になったら、そこまでに見つけた分で終える。
    """
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        if stopped():
            break
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if stopped():
                break
            if name.startswith("."):
                continue
            entry = Path(dirpath) / name
            if _is_image_file(entry):
                found.append(entry)
    found.sort(key=lambda p: p.relative_to(root).as_posix().lower())
    return found


def collect_images(section: dict, stopped=lambda: False) -> list[str]:
    """対象画像を集める。

    source_folder 以下を再帰的に集めた画像（相対パス順。直下だけの
    場合は従来の名前順と一致）と、images に列挙された画像
    （列挙順）を合わせ、重複を取り除く。存在しない物と画像でない
    物は除く。per_image で enabled=false の画像も除く。
    stopped() が真になったら、フォルダを調べるのをやめる。
    """
    section = normalize_photoframe(section)
    collected: list[str] = []
    seen: set[str] = set()

    def add(path_str: str) -> None:
        key = _path_key(path_str)
        if key in seen:
            return
        seen.add(key)
        collected.append(path_str)

    folder = section.get("source_folder")
    if folder:
        root = Path(folder).expanduser()
        if root.is_dir():
            for entry in _folder_images(root, stopped):
                add(str(entry))
    for listed in section.get("images") or []:
        path = Path(listed).expanduser()
        if _is_image_file(path):
            add(str(path))
    return [
        path_str
        for path_str in collected
        if _per_image_for(section, path_str).get("enabled", True)
    ]


def _make_slide(section: dict, path_str: str, rng) -> Slide:
    """画像 1 枚分の効く設定を決める。

    優先順位は per_image の明示の上書き > おまかせの自動選択 >
    全体設定（まとめて設定）。
    """
    override = _per_image_for(section, path_str)
    interval = override.get("interval")
    transition = override.get("transition")
    fit = override.get("fit")
    if section["order"] == ORDER_OMAKASE and rng is not None:
        if interval is None:
            interval = float(rng.choice(OMAKASE_INTERVALS))
        if transition is None:
            transition = rng.choice(TRANSITION_NAMES)
    chosen = transition or section["transition"]
    if chosen in TRANSITION_DRAW:
        # "random" / "omakase" の演出は画像ごとに抽選して確定させる
        chosen = (
            rng.choice(TRANSITION_NAMES)
            if rng is not None
            else DEFAULT_TRANSITION
        )
    return Slide(
        path=path_str,
        interval=(
            float(interval) if interval is not None else section["interval"]
        ),
        transition=chosen,
        transition_seconds=section["transition_seconds"],
        fit=fit or section["fit"],
    )


def build_playlist(section: dict, rng=None,
                   stopped=lambda: False) -> list[Slide]:
    """1 周分の再生並びを作る。

    sequential は収集順、random と omakase は rng で混ぜる。
    rng は shuffle と choice を持つ物（random.Random など）。
    省略時は新しい random.Random を使う。stopped は collect_images を参照。
    """
    section = normalize_photoframe(section)
    if rng is None:
        rng = random.Random()
    paths = collect_images(section, stopped)
    if section["order"] in (ORDER_RANDOM, ORDER_OMAKASE):
        rng.shuffle(paths)
    return [_make_slide(section, path_str, rng) for path_str in paths]


class PhotoFrame:
    """フォトフレームの再生状態の機械。

    現在の Slide を current_slide() で、次へ進めてその Slide を
    next_slide() で返す。一周したら、random と omakase は
    混ぜ直して（omakase は間隔と演出も選び直して）次の周に入る。
    画像が無い場合はどちらも None を返す。
    """

    def __init__(self, section: dict, rng=None):
        self._section = normalize_photoframe(section)
        self._rng = rng if rng is not None else random.Random()
        self._cycle: list[Slide] = build_playlist(self._section, self._rng)
        self._index = 0

    def __len__(self) -> int:
        return len(self._cycle)

    @property
    def enabled(self) -> bool:
        return bool(self._section["enabled"])

    def slides(self) -> list[Slide]:
        """現在の周の並びを返す（確認用）。"""
        return list(self._cycle)

    def current_slide(self) -> Slide | None:
        """現在の画像と、その画像に効く設定を返す。"""
        if not self._cycle:
            return None
        return self._cycle[self._index]

    def next_slide(self) -> Slide | None:
        """次へ進め、その画像と効く設定を返す。一周したら次の周を作る。"""
        if not self._cycle:
            return None
        self._index += 1
        if self._index >= len(self._cycle):
            self._cycle = build_playlist(self._section, self._rng)
            self._index = 0
        return self.current_slide()
