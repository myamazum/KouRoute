# KouRoute — KiCad基板の自動配線と設計の見直し

このブランチは上流の未マージPR #5（差動ペア・等長配線）を統合した検証版です。

[English](README.en.md) · [コマンド一覧](docs/commands.ja.md) · [開発と検証](docs/development.ja.md) · [ライセンスと外部ツール](THIRD_PARTY.md)

このリポジトリの `dev/all` は、[こうへい氏のKouRoute 0.7.0](https://github.com/kouhei1970/KouRoute/tree/fe06d8e1f7b2ee1f320a697cab5be3c50c1c5902) をもとに Mitsuhiro Yamazumi が機能を追加した開発版です。KiCadで部品を配置した基板を **KiCadRoutingTools（KRT）で配線** し、候補ごとにKiCadの設計規則と、設計者が指定した条件を確認します。配線済みの基板では、残す配線を決めて一部だけを引き直せます。

たとえばモータと受光回路を同じ基板に載せる場合、モータの配線を固定し、センサ信号とモータ配線の最小間隔を指定できます。KiCadの設計ルールチェック（DRC）を通過したあとも、信号線の幅全体が隣接層のGND銅箔に収まるかを調べられます。ここで評価するのは配線の形状です。ノイズ、インピーダンス、許容電流は別途評価してください。

## 最初に試す

リポジトリのルートから実行します。KRTを使う検証環境はLinux x86_64、Python 3.12、KiCad CLI 10.xです。次の準備でPythonの依存パッケージを入れます。KiCadは別途用意してください。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-pipeline.txt
python -m kouroute doctor --profile audit
```

### 4層センサ基板をKRTで配線する

[KRT 0.25.1のリリース](https://github.com/drandyhaas/KiCadRoutingTools/releases/tag/v0.25.1)から、KiCadのプラグイン・コンテンツマネージャー（PCM）用ZIPを入手し、下のパスを変更します。KouRouteは指定されたZIPのSHA-256を照合してから使います。

```sh
export KRT_PCM=/path/to/KiCadRoutingTools-0.25.1.zip
python -m kouroute doctor
B=examples/pipeline/drone_sensor
python -m kouroute pipeline "$B.kicad_pcb" -c "$B.json" --out-dir out/sensor
```

まず `out/sensor/report.html` で、候補の採否と理由を確認します。採用した基板は `out/sensor/selected/drone_sensor.kicad_pcb` にあります。[この例の設定](examples/pipeline/drone_sensor.json)では、既設のMOTORを保護し、SENS1とSENS2の基準面や配線間隔を検査します。設定値は試験用です。[設定の意味と結果の読み方](docs/pipeline.ja.md)を参照してください。

### KRTを使わず、基準面に切れ目がある区間を引き直す

```sh
D=examples/pipeline/partial
python -m kouroute revise "$D/gap.kicad_pcb" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --out-dir out/repair
```

元のOUT1は全長14 mmのうち1 mmがGND銅箔の上から外れています。[この例](docs/partial.ja.md)では、配線を4本固定し、切れ目を横切る線分だけを引き直します。`out/repair/report.html` で変更前後の経路を比較してください。

**出力は毎回新しい場所に保存します。** 元の基板とプロジェクトはそのまま残します。再実行時は `--out-dir` に未使用のディレクトリ名を指定してください。終了コード0でも、検査のみ、現状維持、候補の提示で終了する場合があります。製造前には必ずKiCadで採用案を確認してください。

## 目的別の手順

| 作業 | コマンド | 確認する内容 |
|---|---|---|
| [自分の基板用に設定を作る](docs/pipeline.ja.md) | `init-plan` | ネット名を列挙。初期値ではすべてのネットに配線を追加できるため、電源や保護対象を指定する |
| [自動配線・比較・回路図との照合](docs/pipeline.ja.md) | `pipeline` | KRTで配線。内蔵ルータとの比較は `--compare`、回路図の検査は `--with-schematic` |
| [配線済みの基板を調べる](docs/pipeline.ja.md) | `pipeline --audit-only` | 既存のゾーン、配線幅、間隔、基準面 |
| [配線長と転流ループ面積を比較する](docs/pareto.ja.md) | `pareto-route`, `pareto` | 未配線区間のパレート最適な経路を生成し、検査済み候補を比較 |
| [部品の配置を測る](docs/revision.ja.md) | `placement` | 部品間、基板端、指定したパッド間の距離 |
| [1部品ずつ移動・回転を検討する](docs/relocate.ja.md) | `relocate` | 指定した部品の候補別プレビュー。候補同士の同時適用は未検査 |
| [小型部品やICを配置する](docs/builtin.ja.md#小さな部品の配置もまかせる) | `place` | 配線前の基板で、配置案を試行配線により比較 |
| [再配線するネットを選ぶ](docs/revision.ja.md) | `revise` | `--plan-only` で変更範囲を確認し、通常実行ではKRTで候補を比較 |
| [固定した両端の間を引き直す](docs/partial.ja.md) | `revise --partial` | 同一層・同一線幅での経路と保持した配線 |
| [内蔵ルータで配線する](docs/builtin.ja.md) | `route` | `--keep-tracks` で既設配線を保持。`--reroute-net` で指定したネットを引き直す |
| [基準面だけを検査する](docs/commands.ja.md) | `python -m kouroute.reference` | KiCadで再充填して保存した銅箔と配線幅の関係 |

内蔵ルータ（PFR）と配置プログラム（KPL）のみを使う場合は、[内蔵機能の導入手順](docs/builtin.ja.md#入れ方)に進んでください。`route` と `place` は[内蔵機能用の設定](docs/settings.md)を共有します。KRT用の設定とは形式が異なります。

## 開発と配布

[検証手順と実装の構成](docs/development.ja.md)に、ローカル試験、入力データの扱い、公開前の確認方法をまとめています。ソースコードのライセンスは[MIT](LICENSE)です。上流の原著作物に対するこうへい（Kouhei）氏の著作権表示を保持し、このフォーク独自の追加・改修部分については Mitsuhiro Yamazumi を併記しています。[著作権表示の範囲、外部ソフトウェアと基板例の出典](THIRD_PARTY.md)も確認してください。KiCadとKRTの実行ファイルは同梱していません。
