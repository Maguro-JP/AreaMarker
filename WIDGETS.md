# ウィジェットの作り方

AreaMarker の壁紙には、時計やカレンダーのような小さな情報パネル
（ウィジェット）を重ねて表示できます。組み込みのウィジェットを
使うだけでなく、Python で自作のウィジェットを書いて追加できます。
この文書は、その自作ウィジェットの作り方を説明します。

## 仕組みの概要

- ウィジェットの一覧は、設定ファイル `areamarker.json` の
  `widgets` 節（リスト）に書きます。
- 自作ウィジェットは「プラグイン」として、設定ファイルと同じ
  フォルダにある `widgets/` サブフォルダへ `.py` ファイルを
  置くだけで使えるようになります。インストール作業は要りません。
- プラグインの中心は `draw(ctx)` という関数です。壁紙を描くたびに
  呼ばれ、渡された矩形（割り当てられた場所）の中へ自由に描けます。
- プラグインが例外を出しても、壁紙全体は止まりません。その
  ウィジェットの場所にエラー表示が出て、他のウィジェットは
  通常どおり描かれます。

## フォルダの場所とファイルの置き方

設定ファイル `areamarker.json` があるフォルダに `widgets` という
フォルダを作り、その中に `<名前>.py` を置きます。

```
（設定ファイルのあるフォルダ）/
├── areamarker.json
└── widgets/
    ├── hello.py        ← プラグイン名は "hello"
    └── countdown.py    ← プラグイン名は "countdown"
```

- ファイル名（拡張子を除いた部分）がプラグイン名になります。
- 設定では `"type": "plugin:<名前>"` と書いて参照します。
- リポジトリの `examples/widgets/` に、すぐ使えるサンプルが
  2 本入っています（`hello.py` と `countdown.py`）。まずはこれを
  `widgets/` フォルダへコピーして試すのが早道です。

## draw(ctx) の書き方

最小のプラグインは次のとおりです。

```python
"""サンプル: 挨拶を表示するウィジェット。"""


def draw(ctx):
    x0, y0, x1, y1 = ctx.rect
    ctx.draw.rounded_rectangle(ctx.rect, radius=12,
                               fill=(30, 34, 44))
    ctx.text((x0 + 16, y0 + 12), "こんにちは", size=24, bold=True)
```

- `ctx.rect` が、このウィジェットに割り当てられた場所
  `(x0, y0, x1, y1)`（壁紙全体の座標）です。この範囲の中に描くのが
  約束です（はみ出してもエラーにはなりませんが、他の表示と
  重なります）。
- `ctx.draw` は Pillow の `ImageDraw` そのものです。線・矩形・円・
  文字など、Pillow の描画機能をそのまま使えます。
- `ctx.text(...)` は、フォントの選択を AreaMarker に任せて文字を
  描く近道です（日本語も文字化けしません）。

モジュールの先頭には、次の任意項目も書けます。

```python
WIDGET_NAME = "挨拶"                 # 表示名（任意）
DEFAULT_INTERVAL = 1.0               # 既定の更新間隔（秒、任意）
DEFAULT_OPTIONS = {"name": "ゲスト"}  # options の既定値（任意）
```

`DEFAULT_OPTIONS` は、設定の `options` と合成されます（設定側の
値が優先します）。

## ctx の API 一覧

`draw(ctx)` に渡される `ctx`（`WidgetContext`）の道具です。

| 名前 | 内容 |
|---|---|
| `ctx.image` | 描画先の PIL 画像（壁紙全体） |
| `ctx.draw` | `ctx.image` に対する `ImageDraw` |
| `ctx.rect` | 割り当てられた矩形 `(x0, y0, x1, y1)` |
| `ctx.width` / `ctx.height` | `ctx.rect` の幅と高さ |
| `ctx.now` | 描画時刻（`datetime`） |
| `ctx.options` | 設定の `options`（`DEFAULT_OPTIONS` と合成済み） |
| `ctx.widget_id` / `ctx.widget_type` | 設定の `id` と `type` |
| `ctx.font(size, bold=False)` | 指定の大きさのフォントを返す |
| `ctx.text(xy, s, size=20, color=(255, 255, 255), bold=False)` | 文字列を描く |
| `ctx.log(message)` | 標準の logging（`areamarker.widgets`）へ記録する |

`ctx.text` の `xy` は壁紙全体の座標です。通常は
`(ctx.rect[0] + 余白, ctx.rect[1] + 余白)` のように、矩形の左上を
基準に渡します。

## 設定 areamarker.json への書き方

`widgets` 節はリストで、1 件が 1 つのウィジェットです。

```json
{
  "widgets": [
    {"id": "clock1", "type": "clock", "enabled": true,
     "area": null, "rect": null, "interval": 1.0, "options": {}},
    {"id": "hello1", "type": "plugin:hello", "enabled": true,
     "area": "仕事", "rect": null, "interval": null,
     "options": {"name": "あなた"}}
  ]
}
```

各項目の意味は次のとおりです。

| 項目 | 意味 |
|---|---|
| `id` | ウィジェットの識別名。省略すると `type` と連番から自動で付きます |
| `type` | 組み込み種別（`clock` / `calendar` / `sysinfo` / `memo`）または `"plugin:<名前>"` |
| `enabled` | `false` にすると描きません（既定は `true`） |
| `area` | エリア名。そのエリアのパネル矩形の内側に描きます |
| `rect` | `[x0, y0, x1, y1]`（壁紙全体の座標）。直接場所を指定します |
| `interval` | 更新間隔（秒）。`null` なら種別ごとの既定を使います |
| `options` | ウィジェットごとの設定（dict）。`ctx.options` で受け取ります |

配置の優先順位は `rect` → `area` → 既定位置（画面右下に縦積み）
です。`rect` と `area` の両方が無い（または指定したエリアが無い）
ウィジェットは、画面の右下に順に積まれます。

不正な項目（型が違う等）は、設定全体を止めずに安全な既定値へ
倒されます。`type` が無い、または要素がオブジェクトでない物は
その要素だけが落とされます。

## 更新間隔

`interval` は、そのウィジェットを何秒ごとに描き直すかの目安です。
時計のように秒単位で変わる物は `1.0`、日付のようにゆっくり
変わる物は大きめの値（例: `3600.0`）にすると無駄な再描画が
減ります。省略した場合は、プラグインの `DEFAULT_INTERVAL`、
無ければ 60 秒が使われます。

## エラー時の扱い

- プラグインファイルが見つからない、`draw(ctx)` が無い、読み込み
  や描画で例外が出た、といった失敗は、壁紙全体を止めません。
- 失敗したウィジェットの矩形には、ウィジェット名とエラーの要約
  （例外の種類とメッセージ）が小さく表示されます。
- 失敗の詳細は標準の logging（`areamarker.widgets` ロガー）にも
  記録されます。プラグイン側から記録したいときは
  `ctx.log("...")` を使えます。
- 直し方: エラー表示の要約を手がかりにプラグインを直し、壁紙を
  描き直せば、そのまま反映されます。

## サンプル

`examples/widgets/` に 2 本のサンプルがあります。

- `hello.py`: 時間帯に合わせた挨拶と現在時刻を表示します。
  `options.name` で挨拶先の名前を変えられます。
- `countdown.py`: `options.target`（`"YYYY-MM-DD"` 形式の日付）
  までの残り日数を表示します。`options.label` で見出しを
  変えられます。

どちらも、この文書の契約（`draw(ctx)`、`WIDGET_NAME`、
`DEFAULT_INTERVAL`、`DEFAULT_OPTIONS`）どおりに書かれています。
コピーして書き換える出発点にしてください。
