"""組み込みウィジェット: clock / calendar / sysinfo / memo。

エンジン（:mod:`areamarker.widgets`）が壁紙のパネル描画の最後に
呼ぶ、標準搭載のウィジェット 4 種。依存は Pillow のみで、
外部 API キーが要る物は入れない。

エンジンとの契約
----------------
このモジュールは :data:`BUILTIN_WIDGETS` を公開する。
種別名 -> ウィジェット実装（``draw(ctx)`` メソッドを持つ
インスタンス）の dict で、各インスタンスは次の属性も持つ:

- ``DEFAULT_INTERVAL``: 既定の更新間隔（秒）。``None`` は静的
  （定期更新しない）。
- ``DEFAULT_OPTIONS``: 既定の ``options``（dict）。

あわせて、種別ごとの既定値をまとめた :data:`WIDGET_INTERVALS` と
:data:`WIDGET_DEFAULT_OPTIONS` も公開する。

``ctx``（WidgetContext）の形はエンジン側の定義に従う:
``image`` / ``draw`` / ``rect`` / ``width`` / ``height`` / ``now`` /
``options`` / ``widget_id`` / ``widget_type`` / ``font(size, bold)`` /
``text(xy, s, size=, color=, bold=)`` / ``log(message)``。

見た目は render.py の DEFAULT_CONFIG の色味に合わせ、背景は
半透明の暗いパネル、文字は白系にする。領域に収まるよう文字
サイズを調整し、はみ出す場合は切り詰める。
"""

from __future__ import annotations

import calendar as _calendar_module
import os
import shutil
from datetime import datetime

from PIL import Image, ImageDraw

__all__ = [
    "BUILTIN_WIDGETS",
    "WIDGET_INTERVALS",
    "WIDGET_DEFAULT_OPTIONS",
    "ClockWidget",
    "CalendarWidget",
    "SysinfoWidget",
    "MemoWidget",
    "clock_lines",
    "calendar_weeks",
    "get_sysinfo",
    "sysinfo_metrics",
    "memo_text",
]

# render.py の DEFAULT_CONFIG の色味に合わせた共通の見た目。
PANEL_FILL = (24, 26, 32, 190)        # 半透明の暗いパネル
PANEL_OUTLINE = (255, 255, 255, 60)
TEXT_COLOR = (255, 255, 255)
SUBTEXT_COLOR = (225, 228, 235)
MUTED_COLOR = (160, 165, 178)
ACCENT_COLOR = (66, 135, 245)         # render.py の PALETTE 先頭の青
SUNDAY_COLOR = (239, 83, 80)          # 日曜の赤
SATURDAY_COLOR = (120, 170, 255)      # 土曜の青（白系に寄せた青）
BAR_BACK = (255, 255, 255, 45)
BAR_FILL = (66, 135, 245, 220)

_WEEKDAY_JP = "月火水木金土日"          # datetime.weekday() の順（月曜=0）
_WEEKDAY_HEADER = ["月", "火", "水", "木", "金", "土", "日"]


# ---------------------------------------------------------------------------
# 共通の描画ヘルパ
# ---------------------------------------------------------------------------

def _draw_panel(ctx):
    """自分の矩形に半透明の暗いパネルを描き、矩形を返す。"""
    x0, y0, x1, y1 = (int(v) for v in ctx.rect)
    width, height = x1 - x0, y1 - y0
    if width <= 0 or height <= 0:
        return None
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    radius = max(4, min(24, min(width, height) // 8))
    odraw.rounded_rectangle(
        [0, 0, width - 1, height - 1],
        radius=radius, fill=PANEL_FILL, outline=PANEL_OUTLINE, width=1,
    )
    base = ctx.image.crop((x0, y0, x1, y1)).convert("RGBA")
    merged = Image.alpha_composite(base, overlay)
    if ctx.image.mode != merged.mode:
        merged = merged.convert(ctx.image.mode)
    ctx.image.paste(merged, (x0, y0))
    return (x0, y0, x1, y1)


def _padding(ctx):
    return max(6, min(ctx.width, ctx.height) // 10)


def _text_width(ctx, s, size, bold=False):
    """ctx のフォントで文字列の描画幅を測る。測れなければ概算する。"""
    if not s:
        return 0.0
    try:
        font = ctx.font(size, bold)
        return float(ctx.draw.textlength(s, font=font))
    except Exception:
        return len(s) * float(size) * 0.6


def _fit_size(ctx, s, max_width, start, minimum=8, bold=False):
    """max_width に収まる最大の文字サイズ（start 以下）を返す。"""
    size = max(minimum, int(start))
    while size > minimum and _text_width(ctx, s, size, bold) > max_width:
        size -= 2
    return size


def _truncate(ctx, s, max_width, size, bold=False):
    """幅に収まらない文字列を末尾を「…」にして切り詰める。"""
    if _text_width(ctx, s, size, bold) <= max_width:
        return s
    ellipsis = "…"
    if _text_width(ctx, ellipsis, size, bold) > max_width:
        return ""
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_width(ctx, s[:mid] + ellipsis, size, bold) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo] + ellipsis


def _wrap_text(ctx, s, max_width, size, bold=False):
    """幅に収まるよう文字単位で折り返した行のリストを返す。"""
    lines = []
    for raw in str(s).split("\n"):
        if not raw:
            lines.append("")
            continue
        current = ""
        for ch in raw:
            if current and _text_width(ctx, current + ch, size, bold) > max_width:
                lines.append(current)
                current = ch
            else:
                current += ch
        lines.append(current)
    return lines


# ---------------------------------------------------------------------------
# clock
# ---------------------------------------------------------------------------

def clock_lines(now, options=None):
    """時計の表示行を返す純粋関数（試験用に描画と分けている）。

    options に ``format``（strftime 書式）があればその 1 行だけを
    返し、無ければ「時刻」の行と「日付」の行の 2 行を返す。
    ``show_seconds`` が真でなければ時刻に秒を含めない。
    """
    options = options or {}
    fmt = options.get("format")
    if fmt:
        return [now.strftime(str(fmt))]
    if options.get("show_seconds", True):
        time_line = now.strftime("%H:%M:%S")
    else:
        time_line = now.strftime("%H:%M")
    date_line = "%d年%d月%d日（%s）" % (
        now.year, now.month, now.day, _WEEKDAY_JP[now.weekday()],
    )
    return [time_line, date_line]


class ClockWidget:
    """現在の日時を表示するウィジェット。"""

    DEFAULT_INTERVAL = 1
    DEFAULT_OPTIONS = {"format": None, "show_seconds": True}

    def draw(self, ctx):
        if _draw_panel(ctx) is None:
            return
        x0, y0, x1, y1 = (int(v) for v in ctx.rect)
        pad = _padding(ctx)
        avail_w = max(1, ctx.width - 2 * pad)
        lines = clock_lines(ctx.now, ctx.options)
        if len(lines) >= 2:
            main_size = _fit_size(ctx, lines[0], avail_w, ctx.height * 0.40, bold=True)
            sub_size = _fit_size(ctx, lines[1], avail_w, ctx.height * 0.17, minimum=8)
            gap = max(2, main_size // 6)
            total = main_size + gap + sub_size
            y = y0 + max(pad, (ctx.height - total) // 2)
            ctx.text((x0 + pad, y), lines[0], size=main_size,
                     color=TEXT_COLOR, bold=True)
            ctx.text((x0 + pad, y + main_size + gap), lines[1],
                     size=sub_size, color=SUBTEXT_COLOR)
        else:
            size = _fit_size(ctx, lines[0], avail_w, ctx.height * 0.4, bold=True)
            y = y0 + max(pad, (ctx.height - size) // 2)
            ctx.text((x0 + pad, y), lines[0], size=size,
                     color=TEXT_COLOR, bold=True)


# ---------------------------------------------------------------------------
# calendar
# ---------------------------------------------------------------------------

def calendar_weeks(year, month):
    """月曜始まりの週リスト（calendar.monthcalendar と同じ形）。"""
    return _calendar_module.monthcalendar(year, month)


class CalendarWidget:
    """当月のカレンダー表を描くウィジェット。"""

    DEFAULT_INTERVAL = 3600
    DEFAULT_OPTIONS = {}

    def draw(self, ctx):
        if _draw_panel(ctx) is None:
            return
        x0, y0, x1, y1 = (int(v) for v in ctx.rect)
        now = ctx.now
        pad = _padding(ctx)
        avail_w = max(1, ctx.width - 2 * pad)
        avail_h = max(1, ctx.height - 2 * pad)

        title = "%d年%d月" % (now.year, now.month)
        title_size = _fit_size(ctx, title, avail_w, avail_h * 0.11, minimum=9, bold=True)
        header_size = max(8, int(title_size * 0.85))

        weeks = calendar_weeks(now.year, now.month)
        rows = len(weeks)
        grid_top = pad + title_size + header_size + max(4, title_size // 3)
        grid_h = max(1, ctx.height - grid_top - pad)
        cell_w = avail_w / 7.0
        cell_h = grid_h / float(rows)
        day_size = _fit_size(ctx, "88", cell_w * 0.92,
                             min(cell_w, cell_h) * 0.52, minimum=8, bold=True)

        ctx.text((x0 + pad, y0 + pad), title, size=title_size,
                 color=TEXT_COLOR, bold=True)

        header_y = y0 + pad + title_size + max(2, title_size // 6)
        for col, label in enumerate(_WEEKDAY_HEADER):
            if col == 6:
                color = SUNDAY_COLOR
            elif col == 5:
                color = SATURDAY_COLOR
            else:
                color = MUTED_COLOR
            tw = _text_width(ctx, label, header_size)
            cx = x0 + pad + col * cell_w + (cell_w - tw) / 2.0
            ctx.text((cx, header_y), label, size=header_size, color=color)

        grid_y0 = y0 + grid_top
        for row, week in enumerate(weeks):
            for col, day in enumerate(week):
                if not day:
                    continue
                cell_x = x0 + pad + col * cell_w
                cell_y = grid_y0 + row * cell_h
                label = str(day)
                tw = _text_width(ctx, label, day_size, bold=True)
                tx = cell_x + (cell_w - tw) / 2.0
                ty = cell_y + (cell_h - day_size) / 2.0
                if day == now.day:
                    r = min(cell_w, cell_h) * 0.42
                    cx, cy = cell_x + cell_w / 2.0, cell_y + cell_h / 2.0
                    ctx.draw.ellipse(
                        [cx - r, cy - r, cx + r, cy + r], fill=ACCENT_COLOR,
                    )
                    color = TEXT_COLOR
                elif col == 6:
                    color = SUNDAY_COLOR
                elif col == 5:
                    color = SATURDAY_COLOR
                else:
                    color = TEXT_COLOR
                ctx.text((tx, ty), label, size=day_size, color=color, bold=True)


# ---------------------------------------------------------------------------
# sysinfo
# ---------------------------------------------------------------------------

def _memory_info():
    """(使用バイト数, 合計バイト数) を返す。取れなければ None。

    Linux では /proc/meminfo、Windows では ctypes の
    GlobalMemoryStatusEx を使う。
    """
    try:
        total = available = None
        with open("/proc/meminfo", "r", encoding="ascii", errors="ignore") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) * 1024
                if total is not None and available is not None:
                    break
        if total:
            used = total - available if available is not None else None
            return (used, total)
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total = int(stat.ullTotalPhys)
                if total:
                    return (total - int(stat.ullAvailPhys), total)
        except Exception:
            pass
    return None


_LAST_CPU_TIMES = None


def _windows_cpu_percent():
    """GetSystemTimes の前回サンプルとの差分から CPU 使用率を返す。

    初回（前回サンプルが無い）や Windows 以外では None。
    """
    global _LAST_CPU_TIMES
    if os.name != "nt":
        return None
    try:
        import ctypes

        class _FileTime(ctypes.Structure):
            _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]

            def value(self):
                return (self.hi << 32) | self.lo

        idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
        ok = ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        if not ok:
            return None
        current = (idle.value(), kernel.value(), user.value())
        previous, _LAST_CPU_TIMES = _LAST_CPU_TIMES, current
        if previous is None:
            return None
        idle_diff = current[0] - previous[0]
        total_diff = (current[1] - previous[1]) + (current[2] - previous[2])
        if total_diff <= 0:
            return None
        return max(0.0, min(100.0, 100.0 * (1.0 - idle_diff / total_diff)))
    except Exception:
        return None


def get_sysinfo(disk_path=None):
    """CPU・メモリ・ディスクの使用状況を dict で返す（描画と分離）。

    キーは常に揃い、取れない値は None になる:

    - ``cpu_load``: (1分, 5分, 15分) の負荷平均タプル、または None
    - ``cpu_percent``: CPU 使用率（%）、または None
    - ``mem_percent`` / ``mem_used_bytes`` / ``mem_total_bytes``
    - ``disk_percent`` / ``disk_used_bytes`` / ``disk_total_bytes``
    - ``disk_path``: ディスク使用量の対象パス
    """
    info = {
        "cpu_load": None,
        "cpu_percent": None,
        "mem_percent": None,
        "mem_used_bytes": None,
        "mem_total_bytes": None,
        "disk_percent": None,
        "disk_used_bytes": None,
        "disk_total_bytes": None,
        "disk_path": None,
    }
    try:
        load = os.getloadavg()
        info["cpu_load"] = tuple(float(v) for v in load[:3])
    except (AttributeError, OSError):
        info["cpu_percent"] = _windows_cpu_percent()

    mem = _memory_info()
    if mem is not None:
        used, total = mem
        info["mem_total_bytes"] = total
        info["mem_used_bytes"] = used
        if used is not None and total:
            info["mem_percent"] = 100.0 * used / total

    path = disk_path or os.getcwd()
    usage = None
    for candidate in (path, os.path.abspath(os.sep)):
        try:
            usage = shutil.disk_usage(candidate)
            path = candidate
            break
        except OSError:
            continue
    info["disk_path"] = path
    if usage is not None and usage.total:
        info["disk_used_bytes"] = int(usage.used)
        info["disk_total_bytes"] = int(usage.total)
        info["disk_percent"] = 100.0 * usage.used / usage.total
    return info


def _format_bytes(num):
    if num is None:
        return "—"
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(value) < 1024.0 or unit == "TiB":
            return "%.1f %s" % (value, unit) if unit != "B" else "%d B" % value
        value /= 1024.0
    return "%.1f TiB" % value


def sysinfo_metrics(info):
    """get_sysinfo() の結果を表示用の指標リストに整形する。

    各要素は ``{"label", "text", "percent"}`` の dict で、
    ``percent`` はバーの描画に使う使用率（無ければ None）。
    """
    if info.get("cpu_load"):
        l1, l5, l15 = info["cpu_load"]
        cpu_text = "CPU 負荷平均: %.2f / %.2f / %.2f" % (l1, l5, l15)
        cpu_percent = None
    elif info.get("cpu_percent") is not None:
        cpu_text = "CPU 使用率: %.0f%%" % info["cpu_percent"]
        cpu_percent = info["cpu_percent"]
    else:
        cpu_text = "CPU: —"
        cpu_percent = None

    if info.get("mem_percent") is not None:
        mem_text = "メモリ: %.0f%%（%s / %s）" % (
            info["mem_percent"],
            _format_bytes(info.get("mem_used_bytes")),
            _format_bytes(info.get("mem_total_bytes")),
        )
    else:
        mem_text = "メモリ: —"

    if info.get("disk_percent") is not None:
        disk_text = "ディスク: %.0f%%（%s / %s）" % (
            info["disk_percent"],
            _format_bytes(info.get("disk_used_bytes")),
            _format_bytes(info.get("disk_total_bytes")),
        )
    else:
        disk_text = "ディスク: —"

    return [
        {"label": "CPU", "text": cpu_text, "percent": cpu_percent},
        {"label": "メモリ", "text": mem_text, "percent": info.get("mem_percent")},
        {"label": "ディスク", "text": disk_text, "percent": info.get("disk_percent")},
    ]


class SysinfoWidget:
    """CPU・メモリ・ディスクの使用状況を表示するウィジェット。"""

    DEFAULT_INTERVAL = 5
    DEFAULT_OPTIONS = {"disk_path": None}

    def draw(self, ctx):
        if _draw_panel(ctx) is None:
            return
        x0, y0, x1, y1 = (int(v) for v in ctx.rect)
        pad = _padding(ctx)
        avail_w = max(1, ctx.width - 2 * pad)
        avail_h = max(1, ctx.height - 2 * pad)

        info = get_sysinfo((ctx.options or {}).get("disk_path"))
        metrics = sysinfo_metrics(info)

        title = "システム情報"
        title_size = _fit_size(ctx, title, avail_w, avail_h * 0.13, minimum=9, bold=True)
        ctx.text((x0 + pad, y0 + pad), title, size=title_size,
                 color=TEXT_COLOR, bold=True)

        body_top = pad + title_size + max(4, title_size // 2)
        body_h = max(1, ctx.height - body_top - pad)
        block_h = body_h / float(len(metrics))
        text_size = _fit_size(
            ctx, max((m["text"] for m in metrics), key=len, default=""),
            avail_w, block_h * 0.42, minimum=8)
        bar_h = max(3, int(block_h * 0.16))
        for index, metric in enumerate(metrics):
            by = y0 + body_top + index * block_h
            line = _truncate(ctx, metric["text"], avail_w, text_size)
            ctx.text((x0 + pad, by), line, size=text_size, color=SUBTEXT_COLOR)
            if metric["percent"] is not None:
                bar_y = int(by + text_size + max(2, int(block_h * 0.08)))
                # 極小の矩形ではバーが自分の領域をはみ出すので、
                # 収まる場合だけ描く（PIL ははみ出した角丸矩形で落ちる）。
                if bar_y + bar_h > y1:
                    continue
                ctx.draw.rounded_rectangle(
                    [x0 + pad, bar_y, x1 - pad, bar_y + bar_h],
                    radius=bar_h // 2, fill=BAR_BACK)
                fill_w = avail_w * max(0.0, min(100.0, metric["percent"])) / 100.0
                if fill_w >= bar_h:
                    ctx.draw.rounded_rectangle(
                        [x0 + pad, bar_y, x0 + pad + int(fill_w), bar_y + bar_h],
                        radius=bar_h // 2, fill=BAR_FILL)


# ---------------------------------------------------------------------------
# memo
# ---------------------------------------------------------------------------

MEMO_DEFAULT_TEXT = "メモが設定されていません。\n設定の options.text に、表示したい文章を書いてください。"


def memo_text(options=None):
    """表示するメモ文字列を返す。text が無ければ既定の案内文。"""
    options = options or {}
    text = options.get("text")
    if text is None or str(text) == "":
        return MEMO_DEFAULT_TEXT
    return str(text)


class MemoWidget:
    """options.text の文字列をそのまま表示する静的ウィジェット。"""

    DEFAULT_INTERVAL = None
    DEFAULT_OPTIONS = {"text": ""}

    def draw(self, ctx):
        if _draw_panel(ctx) is None:
            return
        x0, y0, x1, y1 = (int(v) for v in ctx.rect)
        pad = _padding(ctx)
        avail_w = max(1, ctx.width - 2 * pad)
        avail_h = max(1, ctx.height - 2 * pad)
        text = memo_text(ctx.options)

        start = max(10, min(28, avail_h // 3))
        size = start
        lines = _wrap_text(ctx, text, avail_w, size)
        while size > 8 and len(lines) * size * 1.35 > avail_h:
            size -= 2
            lines = _wrap_text(ctx, text, avail_w, size)
        max_lines = max(1, int(avail_h // (size * 1.35)))
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = _truncate(ctx, lines[-1] + "…", avail_w, size)
        y = y0 + pad
        for line in lines:
            if line:
                ctx.text((x0 + pad, y),
                         _truncate(ctx, line, avail_w, size),
                         size=size, color=TEXT_COLOR)
            y += size * 1.35


# ---------------------------------------------------------------------------
# レジストリ
# ---------------------------------------------------------------------------

BUILTIN_WIDGETS = {
    "clock": ClockWidget(),
    "calendar": CalendarWidget(),
    "sysinfo": SysinfoWidget(),
    "memo": MemoWidget(),
}

#: 種別名 -> 既定の更新間隔（秒）。None は静的。
WIDGET_INTERVALS = {
    name: widget.DEFAULT_INTERVAL for name, widget in BUILTIN_WIDGETS.items()
}

#: 種別名 -> 既定の options。
WIDGET_DEFAULT_OPTIONS = {
    name: dict(widget.DEFAULT_OPTIONS) for name, widget in BUILTIN_WIDGETS.items()
}
