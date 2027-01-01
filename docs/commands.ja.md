# KouRoute コマンド早見表

[English](commands.en.md) · [README](../README.md) · [内蔵ルータと配置](builtin.ja.md) · [設定項目](settings.md) · [配線の仕組み](how-it-works.md)

リポジトリのルートで `python -m kouroute コマンド名 --help` を実行すると、各引数を確認できます。基準面だけを調べる場合は `python -m kouroute.reference --help` を使います。以下の例は[実行環境の準備](pipeline.ja.md)を済ませ、`make` で内蔵の配置・配線プログラムをビルドした状態を想定します。

```sh
python -m kouroute --version
python -m kouroute doctor --profile audit --json
```

`doctor` は基板を開かずに実行環境を確認します。`--profile` は `pipeline`（既定）、`audit`（KRTを使わない検査）、`place`、`route`、`reference`、`verify`（全試験用）から選びます。KRTのPCM版ZIPは `--krt` または環境変数 `KRT_PCM` で指定します。`--json` を付けると項目別の結果を出力します。合格は終了コード0、不足は2です。

## 位置を測るか、配置を変えるか

|コマンド|目的と設定|結果と終了コード|
|---|---|---|
|[`placement`](revision.ja.md)|配置の測定のみ。任意の `-c` で部品間隔や端子間距離の条件を指定|基板は出力しません。`assessed` は0、条件違反の `blocked` は1。未測定項目も確認します。|
|[`relocate`](relocate.ja.md)|必須の `-c` で許可した表面実装部品を1案につき1個移動・回転|`proposed`（候補あり）、`kept`（候補なし）はともに0。`preview/` は配線を元の位置に残した確認用です。DRC違反がある場合も候補に含まれます。|
|[`place`](builtin.ja.md)|小型部品やICをまとめて配置し、試験配線で比較。`-c` は `route` と共通で省略可|新しい基板と `_result.json` に配置を出力。重なりなしは0、重なりが残れば1。配線は別途実行します。|

```sh
D=examples/pipeline/revision
python -m kouroute placement "$D/signals.kicad_pcb" -c "$D/placement.json" --out-dir out/measure
python -m kouroute relocate "$D/signals.kicad_pcb" -c "$D/relocate.json" --out-dir out/moves
B=examples/demo_4layer
python -m kouroute place "$B.kicad_pcb" -c "$B.json" -o out/placed.kicad_pcb --seeds 2 --jobs 1
```

`place` は原則として未配線基板に使います。`--drop-tracks` は出力から配線とビアを取り除きます。ロック・グループ化された配線や長さ調整パターンは削除できません。`--seeds` は案数（既定6）、`--seed` は最初の乱数シード（1）、`--moves` は各案の探索回数（0で自動）、`--jobs` は並列数です。

## 内蔵ルータによる配線、DRC、描画

```sh
python -m kouroute demo out/demo
A=examples/demo_2layer
python -m kouroute route "$A.kicad_pcb" -c "$A.json" -o out/routed.kicad_pcb
python -m kouroute drc out/routed.kicad_pcb -o out/check.json
python -m kouroute render out/routed.kicad_pcb out/layers.svg --title "Demo"
```

- `demo` は新しいディレクトリに見本をコピーして配線します。2層基板には `--layers 2` を指定します。
- 0.7.0の内蔵ルータは細いピンの近くで配線幅を狭める場合があります。`_result.json` の `necks` と `net_stats` を確認してください。幅を狭めたくない場合は `neck_mm` を0にし、`retry_width` も確認します。
- `--reroute-net` は指定ネットのみに配線を限定し、太い銅箔のゾーンやパッド内ビアの追加、ゾーン間をつなぐビアの追加、サーマルスポークの修復を行いません。
- `--keep-tracks` で配線済みの基板を再処理するときは、既設ゾーンと重なる `pours` の指定を外してください。ゾーンを重ねると `zones_intersect` が `other_errors` に計上されます。

- `route` は既定で作業コピーの既設配線とビアをすべて取り除きます。全部残すには `--keep-tracks`、指定ネットの未ロック部分だけを引き直すには `--reroute-net NAME`（完全一致、複数指定可）を使います。両者は併用できません。`--work` は作業先、`-v` は詳細表示です。`place` と `route` は `--no-render` でSVGを省略できます。
- `route` の終了コードは未接続と配線エラーがともに0件なら0、残っていれば1です。`_result.json` の `other_errors`、`warnings`、ネット別集計 `net_stats` も確認します。
- `drc` はコピーで検査し、集計を標準出力、詳細をJSONに出します。**終了コード0は検査処理の完了を示し、違反があっても0です。** `render` は各銅箔層を並べたSVGを書き出します。成功は0です。


`parts BOARD.kicad_pcb --pads` は部品とパッドの位置、ネットを標準出力に表示します。新しい `place` の `large`、`at`、`apart`、`short`、`wide` は[内蔵機能の設定](settings.md)で指定できます。

## KRTで配線する、既設配線を部分修正する

```sh
S=examples/pipeline/drone_sensor
python -m kouroute init-plan "$S.kicad_pcb" -o out/template.json
python -m kouroute pipeline "$S.kicad_pcb" -c "$S.json" --prepare-only --out-dir out/prepared
P=examples/pipeline/partial
python -m kouroute revise "$P/gap.kicad_pcb" -c "$P/plan.json" --policy "$P/policy.json" --partial --out-dir out/repair
```

- [`init-plan`](pipeline.ja.md) は `-o` で新規のJSONを指定します。初期状態では全ネットへの追加配線を許可します。例ではひな形を保存し、検査には記入済みの設定を使います。
- [`pipeline`](pipeline.ja.md) は `-c` に配線計画を指定します。通常はKRTで配線します。切替は `--prepare-only`（準備）、`--audit-only`（単独検査）、`--check-board FILE`（元設計と照合）、`--compare`（PFRと比較）から1つです。成功は0、不合格またはKRTの合格案なしは1。`accepted` のときだけ採用案が `selected/` に入ります。
- [`pareto-route`](pareto.ja.md) は転流ループの未配線区間を自動配線します。`BOARD -c PLAN --loops FILE --net NET --out-dir NEW` を指定します。複数ネットを同時に探索するにはネットごとに `--net` を指定します。終了コード3は探索上限による中断です。
- [`pareto`](pareto.ja.md) は検査済みの配線候補を比較します。`--loops FILE --out-dir NEW LABEL=DIR ...` を指定し、`pareto.html` で散布図を確認します。JSONとCSVも出力します。パレート最適解があれば0、比較できる候補がなければ1、入力・実行エラーは2です。
- [`revise`](revision.ja.md) は配線済み基板の変更範囲を `-c` と `--policy` で制限します。`--plan-only`、`--check-board FILE`、`--compare` は相互に排他です。[`--partial`](partial.ja.md) はネット内の区間を探索し、比較時以外はKRTを使いません。`planned`、`checked`、`kept`（元基板を維持）、`selected` は0。`blocked`、`rejected`、`no_solution` は1です。
- `pipeline` と `revise` は `--with-schematic` でERCと回路図照合を追加できます。`--krt` はZIP、`--timeout` はKRTの1工程あたりの秒数（既定300）です。

### 保存済み基板の基準面だけを検査する

```sh
python -m kouroute.reference out/repair/selected/gap.kicad_pcb --layer F.Cu --plane B.Cu --reference GND --net OUT1 --margin-mm 0.1
```

KiCadでゾーンを再充填して保存した基板を使います。信号層、隣接層、基準ネット、信号ネット（繰り返し指定可）を指定します。信号ビアは許可しません。必要な距離は配線幅の半分と `--margin-mm`（既定0）の大きい方です。標準出力のJSONで `violations` と `by_net` を確認します。合格は0、違反は1、検査不能は2です。

## 出力先とエラー

`--out-dir` は `placement`、`relocate`、`pipeline`、`revise` で必須です。毎回新しいディレクトリ名を指定し、`result.json` の `status` と `report.html` を確認します。これらの処理や `init-plan` で入力不備や前提条件の不足があれば通常は2です。

`-o`（`--output`）を省略すると、入力名から `place` は `_placed.kicad_pcb`、`route` は `_routed.kicad_pcb`、`drc` は `_drc.json` を作ります。新しい名前を使い、`place` と `route` では同名の関連ファイル、作業ディレクトリ（既定 `出力名_kouroute`）も重複させません。`route` の出力に続いて `drc` を使う場合、上の例のように別の報告名を指定します。引数の誤りは通常2、内蔵コマンドの実行失敗は通常1です。終了コードだけで判断せず、標準エラー出力も確認してください。
