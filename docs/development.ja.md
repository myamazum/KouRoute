# 開発と公開前の検証

[English](development.en.md) · [README](../README.md) · [コマンド早見表](commands.ja.md) · [配線計画](pipeline.ja.md) · [出典](../THIRD_PARTY.md)

## どの変更がどの判定に影響するか

`dev/all` は[上流の0.5.0](https://github.com/kouhei1970/KouRoute/tree/0f6d66d97a04c49f566d581065cfb7c800f243ad)に配線計画と設計の見直し機能を追加した版です。`--version` と配線・配置の結果JSONには `0.5.0+dev.all` と記録します。同じ版に複数のコミットがあるため、不具合を報告するときはコミットIDも残してください。

```mermaid
flowchart TD
  A[基板、プロジェクト、設定] --> B[入力と保護対象の確認]
  B --> C[KRTによる配線]
  B --> D[固定端点間の部分再配線]
  B --> E[内蔵ルータとの比較]
  C --> F[KiCadによる再充填とDRC]
  D --> F
  E --> F
  F --> G[保持対象、配線幅、間隔、基準面の検査]
  G --> H[採否と理由を記録]
```

| 変更したい処理 | 実装と注意点 | 先に確認する試験 |
|---|---|---|
| プロジェクトと設計規則の読込み | [project.py](../kouroute/project.py)、[plan.py](../kouroute/plan.py)。不足や矛盾を配線前に検出する | [test_project.py](../tests/test_project.py)、[test_plan.py](../tests/test_plan.py) |
| KRTの起動と配線候補の採否 | [krt.py](../kouroute/krt.py)、[pipeline.py](../kouroute/pipeline.py)。外部プロセスの出力も検査する | [test_pipeline.py](../tests/test_pipeline.py)、[run_pipeline.py](../tests/run_pipeline.py) |
| 配線長と転流ループ面積の比較 | [loopcheck.py](../kouroute/loopcheck.py) で閉路を測り、[pareto.py](../kouroute/pareto.py) で候補を比較する | [test_pareto.py](../tests/test_pareto.py)、[KiCadでの再現手順](pareto.ja.md) |
| 転流ループの配線探索 | [loop_search.py](../kouroute/loop_search.py) で経路を探索し、[pareto_route.py](../kouroute/pareto_route.py) で候補を検査する | [全列挙との比較](../tests/test_loop_search.py)、[KiCad統合試験](../tests/run_pareto_route.py) |
| 既存配線の保持と基準面 | [flight_audit.py](../kouroute/flight_audit.py)、[return_path.py](../kouroute/return_path.py)。再充填後の形状で測る | [test_flight_audit.py](../tests/test_flight_audit.py)、[test_return_path.py](../tests/test_return_path.py) |
| ネット単位の修正 | [scope.py](../kouroute/scope.py)、[revision.py](../kouroute/revision.py)、[regression.py](../kouroute/regression.py)。変更を許可したネットと実際の変更を比較する | [run_revision.py](../tests/run_revision.py) |
| ネット内の一部の修正 | [spans.py](../kouroute/spans.py)、[corridor.py](../kouroute/corridor.py)、[partial.py](../kouroute/partial.py)。固定端点と残した配線を検証する | [run_partial.py](../tests/run_partial.py) |
| 部品配置 | [placement.py](../kouroute/placement.py)が距離を測り、[relocate.py](../kouroute/relocate.py)が1部品ずつ候補を出す。複数部品の配置には[place.py](../kouroute/place.py)と[KPL](../src/kpl.c)を使う | [test_placement.py](../tests/test_placement.py)、[test_relocate.py](../tests/test_relocate.py)、[test_place_output.py](../tests/test_place_output.py) |
| 内蔵ルータ | [PFR](../src/pfr.c)、[cli.py](../kouroute/cli.py)、[reroute.py](../kouroute/reroute.py)。入力の保持と出力先の検査を含む | [test_reroute.py](../tests/test_reroute.py)、[test_output.py](../tests/test_output.py) |

外部KRTプロセスの同時実行、強制終了、実行時間制限は [krt_process.py](../kouroute/krt_process.py) にまとめています。[負荷試験の記録](krt-concurrency.ja.md)と[test_krt_process.py](../tests/test_krt_process.py)を参照してください。

### 候補の選択

`pipeline` は検査を通過したKRT候補を、DRC警告数、ビア数、パッド外の総配線長、線分数の順に比較し、最初に差が出た項目が小さい案を選びます。`--compare` のPFR結果は比較用です。平滑化が失敗しても、その前に合格した案は残ります。

`revise` は許可された候補のうち、変更を許したネット数が最も少ない案を優先します。同数なら指定した評価量の改善幅が大きい順、削除した配線要素数、ビア数、パッド外の総配線長が小さい順に比較し、最後は候補IDで決めます。基準面の判定は隣接層の銅箔に対する被覆の幾何計算です。電流分布、放射ノイズ、帰路インダクタンスを測定するには別途解析や実測が必要です。

## ローカルで再現する

[環境の準備](pipeline.ja.md)に加え、Git、make、C99コンパイラ、sh、bashを用意します。仮想環境を有効にし、リポジトリ直下で実行します。公開前の検証はローカルで完結します。

```sh
git rev-parse HEAD
python -m kouroute --version
make all
make test PYTHON=python
make test-pipeline PYTHON=python
```

最初の試験群はPFR、KPL、基板の読込み、設定、入出力を検査します。次の試験群は配線計画、形状の評価、候補の判定、異常入力を検査します。実際のKRTとKiCad CLIで確かめる場合は `KRT_PCM` を指定し、未使用の出力先を用意します。以下の一括試験には上記の試験群も含まれます。

```sh
python -m kouroute doctor --profile verify --json
make verify PYTHON=python OUT=out/verify-01
```

| 出力 | 実行して確認すること |
|---|---|
| [try.sh](../tests/try.sh) が表示する一時ディレクトリ | 内蔵ルータで2層・4層基板と、再配置後の4層基板を配線する |
| `boards/` | KRTとPFRで配線し、採用案を再検査する。過小な配線幅や間隔違反がある場合に採用されないことも調べる |
| `project/` | 階層回路図、ローカルライブラリ、カスタムルールを検査し、回路図と基板の差異や欠落を検出する |
| `revision/` | 配置制約違反で処理を止め、許可したネットの範囲内で再配線し、固定した配線を照合する |
| `partial/` | 部品移動候補を生成し、切れ目をまたぐ信号線の迂回と残りの配線の保持を確認する |
| `pareto-route/` | 降圧回路とESCの非支配点、障害物、解なし、探索中断を `search.json` と照合する |

異常入力の試験では `failed` や `rejected` が表示されます。一括試験は終了コード0と最終行の `PASS verify` の両方を確認します。途中で停止したら、該当ディレクトリの `result.json` にある `error`、`stages`、同じ場所の `report.html` を確認します。原因を直して新しい `OUT` で再実行してください。

## 公開する範囲の確認

1. 公開するファイルだけをステージし、下記の検査を行います。`BASE` は比較するローカルのブランチ名またはコミットIDです。履歴の検査を省く場合は `BASE` を外します。
2. [検査スクリプト](../tests/check_release.py)はGitのインデックスと、指定時は `BASE..HEAD` の各版で、生成物、バイナリ、端末内の絶対パス、秘密鍵や一部のトークンの形式を探します。ステージしたMarkdown内の相対リンク、対象ガイドの日英のコマンド例の一致、シェルとJSONの構文も検査します。外部URLやコマンド例の実行結果は別途確認します。
3. 差分とコミット履歴を人が確認します。上流を更新する場合も、[LICENSE](../LICENSE)の原作者とフォークの追加・改修部分の著作権表示を併記し、MITの許諾文と[外部ソフトウェア・基板例の出典](../THIRD_PARTY.md)を保持します。特に顧客の基板、ネット名、座標、個人情報、配布許諾、コミットの著者情報は機械検査だけで判断できません。レポートと `selected/` には設計データが含まれます。外部に渡す前に内容を確認してください。
4. コミット後に再検査し、クリーンな作業ツリーで一括試験を実行します。KRTを更新する場合は、[配布元と利用条件](../THIRD_PARTY.md)、ZIPのサイズ・SHA-256、コマンド引数、出力形式、動作環境を再確認してから検査値と文書を同時に更新します。

```sh
git status --short
git diff --cached --check
git diff --cached --stat
make check-release PYTHON=python BASE=main
```
