"""サンプルウィジェット: 挨拶と現在時刻を表示する。

使い方: このファイルを、設定ファイル areamarker.json と同じ
フォルダの widgets/ サブフォルダに hello.py として置き、
areamarker.json の widgets 節に次のように書く。

    {"id": "hello1", "type": "plugin:hello", "enabled": true,
     "area": null, "rect": null, "interval": 1.0,
     "options": {"name": "あなた"}}

options:
    name: 挨拶に表示する名前（既定は「ゲスト」）。
"""

WIDGET_NAME = "挨拶と時刻"
DEFAULT_INTERVAL = 1.0
DEFAULT_OPTIONS = {"name": "ゲスト"}


def _greeting(hour):
    if 5 <= hour < 11:
        return "おはようございます"
    if 11 <= hour < 17:
        return "こんにちは"
    if 17 <= hour < 23:
        return "こんばんは"
    return "おつかれさまです"


def draw(ctx):
    x0, y0, _x1, _y1 = ctx.rect
    name = ctx.options.get("name") or "ゲスト"
    greeting = _greeting(ctx.now.hour)
    # 背景パネル
    ctx.draw.rounded_rectangle(ctx.rect, radius=12,
                               fill=(30, 34, 44),
                               outline=(120, 130, 150), width=2)
    ctx.text((x0 + 16, y0 + 12), f"{greeting}、{name}さん",
             size=22, bold=True)
    ctx.text((x0 + 16, y0 + 48),
             ctx.now.strftime("%Y-%m-%d %H:%M:%S"),
             size=28, color=(180, 220, 255))
