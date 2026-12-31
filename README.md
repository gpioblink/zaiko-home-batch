# zaiko-home-batch

CSV と画像から zaiko-home に登録し、あとからブラウザでラベルを一括印刷します。登録には Python 3.10 以降、印刷には接続方式に対応した Chrome / Edge を使います。

## 1. CSV を準備する

**`key` は `1`、`2`、`3` のような連番で十分です。** 同じ CSV の中で親子関係を指定するための仮 ID です。zaiko-home 本体には保存されず、ラベルにも印刷されません。アプリに残したい名前や管理番号は `name` や `notes` に書いてください。

```csv
key,type,name,parent
1,Location,作業部屋,
2,Storage,工具箱,1
3,Item,ドライバー,2
```

ドライバーの `parent` に `2` と書くと、工具箱の中に登録されます。スクリプトは工具箱の登録時に取得したリソース ID（UUID）を使って親子関係を設定します。出力される `*-barcodes.csv` には、照合用に `key` とリソース ID の両方が残ります。

別の CSV ではまた `1` から始めて構いません。**通常実行では同じ `key` を再利用しても新規登録されます。中断した作業は `--resume` で再開してください。** 登録済みの箱に追加するときは、下記の `barcode:` か `uuid:` を使ってください。

`example.csv` と `tool.jpg` を複製して編集してください。UTF-8（BOM 可）で保存します。

|列|内容|
|---|---|
|key|必須。同じ CSV 内で重複しない仮 ID。連番や `box` など。`barcode:` と `uuid:` で始まる値は予約済み|
|type|必須。Location（場所）、Space（スペース）、Storage（箱などの収納）、Item（物品）|
|name|必須。登録名とラベル名|
|parent|同じ CSV の親の key、既存の親の `barcode:値` または `uuid:値`。ルート直下なら空欄。Location は親を持てず、Item は親にできません|
|image|CSV と同じフォルダ以下の画像ファイル。例 `photos/01.png`。向きを補正し長辺最大 2048 px の JPEG に変換|
|notes|メモ|
|amount|Item の数量。0 以上の整数、省略時は 1|
|unit|Item の単位。省略時は「個」|

子を先に書いても親から順に登録します。サンプルは作業部屋 → 棚の上段 → 工具箱 → 精密ドライバーです。画像、親の指定形式、循環参照を全行チェックしてから通信します。

### 登録済みの箱に追加する

**既存の箱の行は書かず、追加するものだけを CSV に書きます。** 例えば工具箱のラベルが `ZB1234567` なら、次の CSV で工具箱に小箱とペンチを追加し、小箱にドライバーを入れられます。

```csv
key,type,name,parent
1,Item,ドライバー,2
2,Storage,小箱,barcode:ZB1234567
3,Item,ペンチ,barcode:ZB1234567
```

バーコードが手元になければ、前回の出力 CSV の `resourceId` を使い、`uuid:12345678-1234-4321-8123-123456789abc` のように指定できます。両方の形式を同じ CSV で使えます。出力 CSV と印刷対象に入るのは新規登録した行だけです。

既存の親を指定したときは **`--dry-run` でも次節の接続設定とログイン Cookie が必要です**。読み取り専用の API で親の名前・種別・UUID を表示します。登録前に意図した箱か確認してください。既存の親を指定しない場合はオフラインで確認できます。

通常の登録でも、画像のアップロードや新規登録を始める前にすべての既存の親を照合します。親にできるのは自分が所有する Location、Space、Storage です。見つからない親や Item があれば、新規登録は 0 件のまま停止します。

### セットアップと事前確認

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python batch.py example.csv --dry-run
```

### 階層をプレビューする

`--dry-run` は登録や画像送信をせず、今回の登録先と新しい行だけをツリーで表示します。既存の箱を指定した場合は上位の場所までたどります。例えば上の小箱を追加する場合、次のように表示されます（UUID は省略）。

```text
ルート
└── [既存] 作業部屋
    └── [既存] 棚の上段
        └── [既存] 工具箱
            ├── [新規] 小箱 (Storage, key=2)
            │   └── [新規] ドライバー (Item, key=1)
            └── [新規] ペンチ (Item, key=3)
登録順 2 3 1
```

## 2. 登録する

対象の zaiko-home にログインし、ブラウザの開発者ツールの Network で `GET /v1/users/me` のリクエストを確認します。対象 API のセッション Cookie だけを `名前=値` 形式で下の read に入力してください。Cookie はパスワードと同様に扱い、ファイルや履歴に残さないでください。

|環境|ZAIKO_API|ZAIKO_ORIGIN|
|---|---|---|
|dev|https://api-dev.zaiko-home.com|https://app-dev.zaiko-home.com|
|prod|https://api.zaiko-home.com|https://app.zaiko-home.com|
|ローカル例|http://127.0.0.1:8081|http://localhost:8080|

Bash の実行例です。接続先と Cookie は同じ環境のものを使います。

```bash
export ZAIKO_API=https://api-dev.zaiko-home.com
export ZAIKO_ORIGIN=https://app-dev.zaiko-home.com
read -rsp 'Session cookie: ' ZAIKO_COOKIE
echo
export ZAIKO_COOKIE
python batch.py example.csv
unset ZAIKO_COOKIE
```

カレントディレクトリの `YYYYMMDD-HHMMSS-barcodes.csv` に成功ごとに key、サーバーのリソース ID、種別、名前、コード、登録日を追記します。日時は実行端末の現地時間です。数量にかかわらず 1 リソースにつき 1 枚です。本体のコード規則に合わせ、ZP / ZB / ZI と英数字 7 桁を採番し、バーコード検索で未使用を確認してから登録します。API 上の種別は本体と同じ QR、ラベルの表現は Code 128 です。

### 中断した作業を再開する

**元の入力 CSV と画像、出力 CSV と同名の `.sqlite3` を残してください。** 実行を止めるには Ctrl+C を使います。通信エラーや中断の後は同じ環境・アカウントで接続設定をやり直し、最初に表示された出力 CSV 名を指定します。通常の登録コマンドを繰り返すと新規登録になります。

```bash
python batch.py example.csv --resume 20270101-120000-barcodes.csv
```

- 進捗は `20270101-120000-barcodes.sqlite3` に記録されます。Cookie は保存しません。入力内容・画像・接続先・アカウント・既存の親が前回と異なる場合は停止します。ファイルを移動する場合は画像の絶対パスも照合される点に注意してください。
- 登録済みの行は再送せず、保存した UUID を子の登録に使います。出力 CSV は先頭から作り直すので、なくした場合も元のファイル名を指定できます。進捗ファイルがない旧版の実行は再開できません。
- サーバーの応答が途切れた行は送信前に保存したコードで検索し、所有者・名前・種別・親を照合します。見つからなければ自動再送せずに停止します。時間を置いてもう一度再開してください。
- **未登録を確認できた場合のみ**、上のコマンドの末尾に `--retry-missing` を付けると、検索で見つからなかった行を同じコードで再送します。サーバーで元の処理がまだ進行中の場合は重複するおそれがあります。元の処理の完了を待ち、同じ作業を並行して実行しないでください。

## 3. 一括印刷する

ビルド済み ZIP は展開後に次のコマンドだけで起動できます。

```bash
python3 -m http.server 8765 --bind 127.0.0.1 --directory dist
```

[印刷画面](http://127.0.0.1:8765/) で出力 CSV を読み込み、機種・接続方法と対象行を選び、一括印刷を押します。ブラウザの接続ダイアログで機器を選択します。CSV はブラウザ内で処理し、印刷時に zaiko-home へのログインは不要です。静的配信する場合は HTTPS のルートに dist の中身を配置します。

|機種|接続|ラベル|
|---|---|---|
|Brother QL-800|WebUSB|DK-1209 62×29 mm|
|Phomemo M110 / M110S|Web Bluetooth または WebUSB|40×30 mm|
|SUPVAN T50 Pro|WebHID|50×30 mm|

送信済みの行は選択が外れます。送信完了後も紙切れなどは実機で確認してください。通信エラー時は最後の 1 枚が印刷済みかを確認し、必要な行だけ再送します。

### 補助ツールで既存のラベルを再印刷する

以前の出力 CSV があれば印刷画面にそのまま読み込めます。紛失した場合や、現在の箱の中身を印刷したい場合だけ、手順 2 と同じ接続設定で `reprint.py` を使います。読み取り専用で、登録や移動、バーコードの再発行は行いません。

```bash
# 破損したラベルを UUID で 1 枚だけ再印刷
python reprint.py --single uuid:12345678-1234-4321-8123-123456789abc

# 工具箱の直下だけ。工具箱自身は含めない
python reprint.py barcode:ZB1234567

# 小箱の中も含める
python reprint.py --recursive barcode:ZB1234567
```

どの指定でも `barcode:値` と `uuid:値` が使えます。生成された `*-reprint-barcodes.csv` を印刷画面に読み込んでください。登録日はバーコード登録日の現地日付です。コードがない行、半角英数・記号（空白を除く ASCII 1～24 文字）以外、重複コードの 2 件目以降は警告して除外します。長いコードは細くなるため、まず 1 枚で読み取りを確認してください。

### ソースからビルドする場合

Node.js 22 以降、Git、tar を使います。隣に zaiko-home がない場合のみ clone します。別の場所なら環境変数 ZAIKO_SOURCE にそのパスを指定してください。

```bash
git clone https://github.com/gpioblink/zaiko-home.git ../zaiko-home
npm ci
npm run build
```

build.js は zaiko-home の 25d5e70 からラベル描画・BMP 変換・プリンタードライバと SUPVAN 用 LZMA を取り出します。用紙幅に合わせて Code 128 の最小バー幅を整数ピクセルに揃えています。

## 検証

ローカルで PostgreSQL 16、S3 互換の Moto、テスト用セッションを使用しました。zaiko-home の fb01482（infra の prod タグ 2026-04-19-3 と同日のソース）、25d5e70（main）、50b4899（ci/dev-infra-validation）で確認しました。稼働中の prod イメージとの完全一致は未確認です。

使う API は users/me、images/upload-request、署名付き PUT、images/upload-complete、resources/barcode、resources/{id}、resources と再印刷用の resources/graph です。次の検証はさらに resources/search と画像取得を使います。

```bash
python -m unittest
# ローカル検証用 API に example.csv を登録した直後の出力を指定
export TEST_CSV=YYYYMMDD-HHMMSS-barcodes.csv
python verify.py "$TEST_CSV"
# ビルド後に実行。既存 Chromium を使う場合は CHROMIUM に実行パスを設定
npx playwright install chromium
export RASTER_DIR=$(mktemp -d)
npm test
python -m pip install zxing-cpp
python verify_print.py
```

テストは Chromium の機器接続部分をスタブ化し、実ドライバが送ったデータを取得します。最後のスクリプトが 4 接続方式の送信データを画像に復元し、読み取ったコードと CSV の各行を照合します。実機の紙送り、濃度、OS の権限は検証範囲外です。
