---
name: zaiko-video-inventory
description: 収納を撮影した動画・写真から zaiko-home-batch 用の階層付き棚卸し CSV と写真 ZIP を作る。箱の中身、数量、JAN を映像と照合し、依頼に応じてローカルの zaiko-home で実登録を検証する際に使う。
---

# 収納動画からの棚卸し

リポジトリ直下の README.md と batch.py を確認する。以下のコマンドはリポジトリのルートで、requirements.txt を導入した Python を使う。

## 映像を区切る

- 依頼の最上位、対象区画、除外範囲を先に記録する。全景写真と、手が扉を開ける前後を照合して正面からの左右・段を決める。引き戸の移動、鏡やガラスへの映り込みに注意する。
- 作業用ディレクトリで時刻入りの一覧を作る。例として ffmpeg の fps=2 で開始番号を0にすれば、番号÷2が概算秒数。箱を開ける瞬間、裏ラベル、置き直しは前後を原寸・高密度で見直す。
- 区画ごとに「取り出した時刻、親、箱の特徴、内容、戻した時刻、判読根拠」を仮記録する。床に並べた品は取り出し元に紐付ける。再登場、外箱と中身を同じ在庫として二重に数えない。所属や名前が曖昧なら概要に明記し、識別不能なものを断定しない。

## CSV と写真

UTF-8 の inventory.csv と photos/ を同じ階層に置く。列は次のとおり。

```csv
key,type,name,parent,image,notes,amount,unit
house,Location,家,,,,,
room,Space,居間,house,,,,
cab,Space,棚,room,photos/cab.jpg,,,
left,Space,上段左,cab,photos/left.jpg,,,
case,Storage,青い箱,left,photos/case.jpg,仕切りあり。 【動画：shelf.mp4 00:23】,,
cup,Item,白いカップ,case,photos/cup.jpg,左右の区画で確認。 【動画：shelf.mp4 00:28】,2,客
```

- 新規なら Location → 部屋・家具・各引き出しの Space → 移動可能な容器の Storage → Item が基本。箱の内側の小箱も Storage にできる。単品の包装や開けていない商品は外装表示を根拠に1箱として記録できる。Item を親にしない。
- 既存の親へ追加する場合は親行を作り直さず確認済みの uuid: または barcode: を使う。この場合は dry-run も接続が必要。ローカル試験用の ID は納品に混ぜない。
- 数量・単位は Item だけ。箱の入数と残数を区別する。実数不明は1袋、1組などにまとめ、根拠と未確認部分を notes に書く。
- 動画の再生時刻は、元ファイル名（拡張子を含む、パスなし）と必ず組にして概要の末尾に「【動画：shelf.mp4 00:28】」の形式で残す。1時間以上は時:分:秒を使う。JAN がある場合は動画情報の後に半角スペースを挟んで JAN を置く。写真だけの行には動画情報を付けない。
- 商品 JAN は原寸の EAN-13 / EAN-8 を読み、印字や別フレームと突き合わせる。チェック桁が合う誤読もある。確認できた番号だけを該当する商品またはセット箱の notes 末尾に半角で JAN:数字 と記載する。アプリ用のコードは batch.py が発行する。JAN を親指定やコード欄に流用しない。
- 写真は実写から切り出す。全景・区画・箱・個別の品で画角を変え、向き、ピント、私物や宛名の映り込みを確認する。位置情報を含む元のメタデータを引き継がない。縮小一覧で CSV と全件対照する。

## 梱包と検証

```bash
python .agents/skills/zaiko-video-inventory/scripts/pack.py /path/to/inventory.csv /path/to/result.zip
unzip /path/to/result.zip -d /path/to/new-check-dir
python batch.py /path/to/new-check-dir/inventory.csv --dry-run
```

pack.py は batch.load と JAN 検査を通し、CSV と参照写真だけを新しい ZIP に格納する。親ツリーと件数を見直す。接続先に対する実登録は依頼された環境に限る。

ローカル実登録を求められたら、zaiko-home の独立した checkout で Compose の固定 container_name を外し、公開ポートをループバックに限定する。ポートの競合を確認し、専用プロジェクト名と新規ボリュームを使う。Keycloak と MinIO の初期化完了を確認し、テストユーザーでログインする。README のローカル設定でセッションをメモリ内だけに渡し、専用の空ディレクトリで展開済み CSV に batch.py を実行する。

- 通常実行の繰り返しは新規登録になる。中断時は出力 CSV と同名の SQLite を保持し README の --resume 手順を使う。
- 出力 *-barcodes.csv の key で入力と結合し、各 resourceId の GET /v1/resources/{id} で description、position.parentId、数量・単位を照合する。バーコード逆引きと description.image.imageContent の画像取得も確認する。再圧縮があるため寸法と見た目を比較する。verify.py は example.csv 専用。
- 成否、件数、推定箇所を報告する。検証用と確認した専用プロジェクトだけを停止・削除する。元動画と納品 ZIP を保護し、不要なフレームや認証情報を残さない。個人の写真、CSV、検証データは Git に含めない。
