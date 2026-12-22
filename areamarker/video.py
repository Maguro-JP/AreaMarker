"""動画の背景壁紙。

割り切り: デスクトップの壁紙は静止画しか設定できないため、本物の
動画壁紙にはしない。方式は次の通り。

1. 背景に指定された動画から、ffmpeg でフレーム画像列を取り出す
   （extract_frames）。
2. 各フレームの上にエリア分けの描画を重ねる（composite_frames）。
3. 重ねたフレーム列を、常駐側（watch など）が切り替え間隔
   （plan_frames が決める interval）で順に壁紙へ設定し続けることで、
   動画らしく見せる。設定を止めれば、その時点のフレームが通常の
   静止画の壁紙として残る。

ffmpeg が無い環境では probe() が理由を返し、フレームの取り出しは
VideoError で失敗する（黙って静止画に化けたりはしない）。

エリアの重ね描きについて: render 側に「背景画像の上にエリアを描く」
入口が用意されればそれを使う想定だが、現時点では無いため、エリア
だけを透明な画像に描く render_overlay() をここで持ち、フレームへ
alpha 合成する。描画のレイアウト・フォント・文字の切り詰めは
render の内部関数を再利用し、静止画の壁紙と見た目を揃える。
"""

from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from . import render as _render

__all__ = [
    "DEFAULT_VIDEO_FPS",
    "VIDEO_EXTENSIONS",
    "VideoError",
    "ProbeResult",
    "FramePlan",
    "probe",
    "is_video_file",
    "extract_frames",
    "plan_frames",
    "render_overlay",
    "composite_frames",
    "render_video_frames",
]

#: 動画からフレームを取り出す既定のフレームレート（1 秒あたりの枚数）
DEFAULT_VIDEO_FPS = 10.0

#: 背景として動画とみなす拡張子
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")

#: 取り出したフレームのファイル名のパターン
FRAME_PATTERN = "frame_%04d.png"


class VideoError(RuntimeError):
    """動画を扱えないときに、理由を持って投げる例外。"""


@dataclass(frozen=True)
class ProbeResult:
    """probe() の結果。ok でなければ reason に理由が入る。"""

    ok: bool
    reason: str = ""
    path: str | None = None
    version: str | None = None


@dataclass(frozen=True)
class FramePlan:
    """フレーム列の再生計画（純粋な値）。

    paths を先頭から順に、interval 秒ずつあけて壁紙へ設定する。
    """

    paths: tuple = ()
    interval: float = 1.0 / DEFAULT_VIDEO_FPS
    fps: float = DEFAULT_VIDEO_FPS

    def __len__(self):
        return len(self.paths)

    def __iter__(self):
        return iter(self.paths)


def _validate_fps(fps) -> float:
    """fps が正の数なら float で返し、それ以外は ValueError。"""
    if isinstance(fps, bool) or not isinstance(fps, (int, float)):
        raise ValueError(f"fps は正の数が必要です: {fps!r}")
    if fps <= 0:
        raise ValueError(f"fps は正の数が必要です: {fps!r}")
    return float(fps)


def is_video_file(path) -> bool:
    """パス（文字列でも Path でも）の拡張子が動画の物なら True。"""
    if path is None:
        return False
    return str(path).lower().endswith(VIDEO_EXTENSIONS)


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
            text=True,
            timeout=15,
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


def extract_frames(video_path, out_dir, fps=DEFAULT_VIDEO_FPS,
                   width=None, height=None, timeout=600):
    """動画からフレーム画像列を取り出し、パスのリストを返す。

    fps は 1 秒あたりの取り出し枚数。width / height を渡すとその
    大きさに縮小・拡大する（片方だけなら縦横比を保つ）。
    フレームは out_dir に frame_0000.png, frame_0001.png, ... と
    書き出す。out_dir に残っていた同じパターンの古いフレームは
    先に消す（前の動画のフレームが混ざらないように）。

    動画が無い、ffmpeg が使えない、取り出しに失敗した場合は
    VideoError を投げる。
    """
    fps = _validate_fps(fps)
    video = Path(video_path)
    if not video.is_file():
        raise VideoError(f"動画ファイルがありません: {video}")
    result = probe()
    if not result.ok:
        raise VideoError(result.reason)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for stale in out.glob("frame_*.png"):
        stale.unlink()

    filters = [f"fps={fps:g}"]
    if width is not None and height is not None:
        filters.append(f"scale={int(width)}:{int(height)}")
    elif width is not None:
        filters.append(f"scale={int(width)}:-2")
    elif height is not None:
        filters.append(f"scale=-2:{int(height)}")
    cmd = [
        result.path, "-y", "-v", "error",
        "-i", str(video),
        "-vf", ",".join(filters),
        str(out / FRAME_PATTERN),
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise VideoError(
            f"ffmpeg が時間切れになりました（{timeout} 秒）: {video}"
        ) from exc
    except OSError as exc:
        raise VideoError(f"ffmpeg を実行できませんでした: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else f"終了コード {proc.returncode}"
        raise VideoError(f"フレームを取り出せませんでした: {tail}")
    frames = sorted(out.glob("frame_*.png"))
    if not frames:
        raise VideoError(f"フレームを取り出せませんでした: {video}")
    return frames


def plan_frames(frame_paths, fps=DEFAULT_VIDEO_FPS) -> FramePlan:
    """フレーム列の並びと切り替え間隔を決める（純粋関数）。

    並びは渡された順をそのまま使い、間隔は 1/fps 秒。
    fps が正の数でなければ ValueError。
    """
    fps = _validate_fps(fps)
    return FramePlan(
        paths=tuple(frame_paths),
        interval=1.0 / fps,
        fps=fps,
    )


def _layout_panels(groups, width, height, config=None):
    """エリアのパネル配置を決め、(cfg, panels) を返す（純粋関数）。

    panels は (x0, y0, x1, y1, 名前, 色, 物の並び) の並び。
    render_overlay の描画と area_rects の両方がこの配置を使うため、
    動画の上に描くエリアと、ウィジェットの area 配置は必ず一致する。
    """
    cfg = dict(_render.DEFAULT_CONFIG)
    if config:
        cfg.update(config)
    width = int(width)
    height = int(height)

    normalised = []
    for index, group in enumerate(groups or ()):
        name, color, items, rect, enabled = _render._normalise_group(
            group, index
        )
        if items and enabled:
            normalised.append((name, color, items, rect))

    margin = int(cfg["margin"])
    gap = int(cfg["gap"])
    # render_wallpaper と同じく、rect を持つグループはその位置に、
    # 残りは格子に描く。
    grid_total = sum(1 for entry in normalised if entry[3] is None)
    cols = rows = 0
    cell_w = cell_h = 0.0
    if grid_total:
        cols = max(1, math.ceil(
            math.sqrt(grid_total * width / max(1, height))))
        rows = math.ceil(grid_total / cols)
        cell_w = (width - 2 * margin - (cols - 1) * gap) / cols
        cell_h = (height - 2 * margin - (rows - 1) * gap) / rows

    panels = []
    grid_i = 0
    for name, color, items, rect in normalised:
        if rect is not None:
            x0, y0, x1, y1 = _render._clamp_rect(rect, width, height)
        else:
            col, row = grid_i % cols, grid_i // cols
            grid_i += 1
            x0 = margin + col * (cell_w + gap)
            y0 = margin + row * (cell_h + gap)
            x1, y1 = x0 + cell_w, y0 + cell_h
        panels.append((x0, y0, x1, y1, name, color, items))
    return cfg, panels


def area_rects(groups, width, height, config=None):
    """エリア名 -> パネル矩形 (x0, y0, x1, y1) の対応を返す（純粋関数）。

    配置は render_overlay と同じ規則（_layout_panels を共用）。
    ウィジェットの area 配置が使う。
    """
    _cfg, panels = _layout_panels(groups, width, height, config)
    return {
        name: (int(round(x0)), int(round(y0)),
               int(round(x1)), int(round(y1)))
        for x0, y0, x1, y1, name, _color, _items in panels
    }


def draw_panel_text(draw, place, name, items, cfg, title_size, item_size):
    """エリア 1 つの見出しと物の一覧を描く。place は (左, 上, 右)。

    返すのは見出しの範囲 (左, 上, 右, 下)。
    render_overlay と泡・ゼリーが、同じ文字の並べ方を使うための部品。
    """
    x0, y0, x1 = place
    title_fill = _render._parse_color(cfg["title_color"], (255, 255, 255)) \
        + (255,)
    item_fill = _render._parse_color(cfg["item_color"], (225, 228, 235)) \
        + (255,)
    muted_fill = _render._parse_color(cfg["muted_color"], (160, 165, 178)) \
        + (255,)
    padding = int(cfg["padding"])
    max_items = int(cfg["max_items"])
    tx = x0 + padding
    inner_w = (x1 - x0) - 2 * padding
    y = y0 + padding
    title_font = _render._font_for(name, title_size, bold=True)
    heading = _render._fit_text(draw, name, title_font, inner_w)
    draw.text((tx, y), heading, font=title_font, fill=title_fill)
    title_box = draw.textbbox((tx, y), heading, font=title_font)
    y += title_size + max(8, title_size // 3)
    shown = items[:max_items]
    line_h = item_size + max(6, item_size // 3)
    for item_name in shown:
        raw = "• " + item_name
        item_font = _render._font_for(raw, item_size)
        line = _render._fit_text(draw, raw, item_font, inner_w)
        draw.text((tx, y), line, font=item_font, fill=item_fill)
        y += line_h
    rest = len(items) - len(shown)
    if rest > 0:
        more = f"+{rest}件"
        draw.text((tx, y), more,
                  font=_render._font_for(more, item_size),
                  fill=muted_fill)
    return title_box


def render_overlay(groups, width, height, config=None):
    """エリアだけを透明な RGBA 画像に描く。

    レイアウト（格子の組み方、パネルの形、見出しと物の一覧、
    フォントと文字の切り詰め）は render.render_wallpaper と同じ
    規則で、背景の代わりに透明な下地へ描く。エリアが無ければ
    全て透明な画像を返す（静止画側の「エリアがありません」の
    案内文は、動画の上では出さない）。
    """
    cfg, panels = _layout_panels(groups, width, height, config)
    width = int(width)
    height = int(height)

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if not panels:
        return overlay
    draw = ImageDraw.Draw(overlay)

    title_size = cfg["title_size"] or max(20, height // 34)
    item_size = cfg["item_size"] or max(15, height // 52)

    # 塗りと枠の見た目は render_wallpaper と同じ解決規則にする。
    fill_alpha = int(cfg["fill_alpha"])
    if cfg.get("area_opacity") is not None:
        fill_alpha = _render._percent_alpha(cfg["area_opacity"], fill_alpha)
    outline_alpha = int(cfg["outline_alpha"])
    if cfg.get("border_opacity") is not None:
        outline_alpha = _render._percent_alpha(cfg["border_opacity"],
                                               outline_alpha)
    if cfg.get("border_width") is not None:
        outline_width = int(cfg["border_width"])
    else:
        outline_width = int(cfg["outline_width"])
    border_rgb = None
    if cfg.get("border_color") is not None:
        border_rgb = _render._parse_color(cfg["border_color"], None)

    for x0, y0, x1, y1, _name, color, items in panels:
        fill = color + (fill_alpha,) if cfg["fill_enabled"] else None
        outline = None
        if cfg["border_enabled"]:
            outline_rgb = border_rgb if border_rgb is not None else color
            outline = outline_rgb + (outline_alpha,)
        if fill is not None or outline is not None:
            draw.rounded_rectangle(
                [x0, y0, x1, y1], radius=int(cfg["radius"]),
                fill=fill,
                outline=outline,
                width=outline_width if outline is not None else 1,
            )

    for x0, y0, x1, _y1, name, _color, items in panels:
        draw_panel_text(draw, (x0, y0, x1), name, items, cfg,
                        title_size, item_size)
    return overlay


def _load_frame(frame):
    """Image そのものか、パスなら開いて読み込んだ Image を返す。"""
    if isinstance(frame, Image.Image):
        return frame
    with Image.open(frame) as opened:
        return opened.convert("RGB")


def composite_frames(frames, groups, config=None):
    """各フレームの上にエリアの描画を重ねた画像列を返す。

    frames は PIL の Image か画像ファイルのパスの並び。
    大きさは先頭のフレームに揃える。入力の画像は変更しない。
    返り値は RGB の Image のリスト（frames が空なら空リスト）。
    """
    loaded = [_load_frame(frame) for frame in (frames or ())]
    if not loaded:
        return []
    width, height = loaded[0].size
    overlay = render_overlay(groups, width, height, config)
    result = []
    for image in loaded:
        base = image.convert("RGB")
        if base.size != (width, height):
            base = base.resize((width, height))
        result.append(
            Image.alpha_composite(base.convert("RGBA"), overlay)
            .convert("RGB")
        )
    return result


def render_video_frames(video_path, groups, out_dir,
                        fps=DEFAULT_VIDEO_FPS, width=None, height=None,
                        config=None) -> FramePlan:
    """動画からエリアを重ねたフレーム列を作り、再生計画を返す。

    取り出した生のフレームは out_dir/raw に置き、エリアを重ねた
    フレームを out_dir に frame_0000.png, ... として書き出す。
    返り値の FramePlan は、重ねたフレームのパス列と切り替え間隔を
    持つ。常駐側はこの計画の順に壁紙を設定し続ける想定。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw_frames = extract_frames(
        video_path, out / "raw", fps=fps, width=width, height=height,
    )
    composited = composite_frames(raw_frames, groups, config)
    saved = []
    for i, image in enumerate(composited):
        path = out / (FRAME_PATTERN % i)
        image.save(path)
        saved.append(path)
    return plan_frames(saved, fps=fps)
