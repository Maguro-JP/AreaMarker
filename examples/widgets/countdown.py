"""サンプルウィジェット: 指定日までの残り日数を表示する。

使い方: このファイルを、設定ファイル areamarker.json と同じ
フォルダの widgets/ サブフォルダに countdown.py として置き、
areamarker.json の widgets 節に次のように書く。

    {"id": "countdown1", "type": "plugin:countdown", "enabled": true,
     "area": null, "rect": null, "interval": 3600.0,
     "options": {"target": "2027-01-01", "label": "来年の元日"}}

options:
    target: 目標の日付（"YYYY-MM-DD" 形式。必須）。
    label: 表示する見出し（既定は「目標日」）。
"""

from datetime import datetime

WIDGET_NAME = "カウントダウン"
DEFAULT_INTERVAL = 3600.0
DEFAULT_OPTIONS = {"label": "目標日"}


def draw(ctx):
    x0, y0, _x1, _y1 = ctx.rect
    label = ctx.options.get("label") or "目標日"
    target_text = ctx.options.get("target")
    ctx.draw.rounded_rectangle(ctx.rect, radius=12,
                               fill=(30, 34, 44),
                               outline=(120, 130, 150), width=2)
    ctx.text((x0 + 16, y0 + 12), label, size=20, bold=True)
    if not target_text:
        ctx.text((x0 + 16, y0 + 48),
                 "options.target に日付を設定してください",
                 size=16, color=(255, 180, 180))
        return
    try:
        target = datetime.strptime(str(target_text), "%Y-%m-%d").date()
    except ValueError:
        ctx.text((x0 + 16, y0 + 48),
                 f"日付の形式が不正です: {target_text}",
                 size=16, color=(255, 180, 180))
        return
    days = (target - ctx.now.date()).days
    if days > 0:
        message = f"あと {days} 日"
    elif days == 0:
        message = "今日です"
    else:
        message = f"{-days} 日過ぎました"
    ctx.text((x0 + 16, y0 + 44), message, size=30,
             color=(180, 220, 255))
    ctx.text((x0 + 16, y0 + 88), f"目標日: {target.isoformat()}",
             size=15, color=(200, 205, 215))
