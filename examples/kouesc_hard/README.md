# 難しい例: KouESCの部品配置

> **動作未確認です。製造用のデータではありません。**
> この基板はまだ一度も作られず、動かされていません。大きな電流の通り道も入っていません。このまま発注したり、モータや電池をつないだりしないでください。

[English](README.en.md)

作者が設計中のモータ制御基板KouESC（モータ4個用）から、線と銅箔を外したものです。部品が両面に詰まっていて、KouRouteにとって難しい配線の練習問題として入れました。

![配線した結果](result.svg)

[幅2.0 mmの幹線12本と転流ループの同時パレート探索](pareto/README.md)

## 中身

| ファイル | 中身 |
|---|---|
| `kouesc_hard.kicad_pcb`、`.kicad_pro` | 配線前の基板と設計ルール |
| `kouesc_hard.json` | KouRouteの設定 |
| `kouesc_hard_all.json` | FETやICも `place` で置き直すときの設定 |
| `result.svg` | 下の命令で配線した結果の図 |
| `result.json` | 下の命令で配線した結果の数字 |

- 大きさは45×61.5mm（端子用の突き出しを含む）、6層、部品331個、パッド1099個です。
- GNDは内層1の面で受け、残りの5層で配線します。

## 動かし方

先に、[KouRouteの入れ方](../../docs/builtin.ja.md#入れ方)のとおりに準備します（ビルドとnumpy）。そのあと、KouRouteのフォルダで実行します。

```
venv/bin/python kouroute route examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_hard_routed.kicad_pcb
```

結果は `out` フォルダにできます。

## 結果

2026年12月26日に動かした結果です。どの版でも、499か所の未接続が0、DRCエラーも0になりました。

| KiCad | 計算機 | 線 | ビア | 警告 | 時間 |
|---|---|---|---|---|---|
| 11.0.0の開発版（12月25日のnightly） | Mac Studio（M3 Ultra） | 7493 | 754 | 398 | 268秒 |
| 10.0.9 | Mac Studio（M3 Ultra） | 7493 | 754 | 398 | 269秒 |
| 10.0.8 | Linux、4コア | 7428 | 756 | 398 | 399秒 |
| 9.0.8 | Linux、4コア | 7428 | 756 | 223 | 401秒 |
| 8.0.8 | Linux、4コア | 7428 | 756 | 223 | 404秒 |
| 7.0.11 | Linux、4コア | 7309 | 750 | 223 | 406秒 |

- 図と `result.json` は、7.0.11で動かしたときのものです。
- 警告は「フットプリントのライブラリが見つからない」が199件で、残りは「シルクが銅箔に重なる」です。どちらも部品の配置から来るもので、配線で増えたものではありません。
- 時間で区切って計算を打ち切るので、線の数や形、残る未接続の数は、実行するたび、計算機ごとに変わることがあります。
- パッドの中にビアを打つ設定（`via_in_pad`）です。実際に作るには、樹脂で埋めてめっきでふたをする加工が要ります。
- **ビアのない大きなパッド**: 1.5mm角以上のパッド48個のうち、約半分にはビアが1つも入っていません。DRCではエラーになりませんが、放熱と大きな電流には足りません。

## 小さな部品を置き直す

0402のコンデンサと抵抗211個を `place` で置き直してから、配線することもできます。

```
venv/bin/python kouroute place examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_placed.kicad_pcb
venv/bin/python kouroute route out/kouesc_placed.kicad_pcb -c examples/kouesc_hard/kouesc_hard.json -o out/kouesc_placed_routed.kicad_pcb
```

2026年12月27日に、Linuxの4コアでKiCad 7.0.11を使って動かした結果です。10.0.8でも、未接続0・エラー0、ビア645、388秒でした。

| | 作者の配置 | `place` で置き直した配置 |
|---|---|---|
| 未接続 / DRCエラー | 0 / 0 | 0 / 0 |
| 線の合計 | 3635mm | 2924mm（20%短い） |
| ビア | 765 | 645（16%少ない） |
| 配線の時間 | 460秒 | 400秒（ほかに配置が76秒） |
| ICの電源ピンから近いコンデンサまで（中央値） | 6.4mm | 3.2mm |
| ゲート抵抗からFETまで（中央値、最大） | 2.4mm、9.4mm | 2.0mm、3.9mm |

- 前と後の図は、[KouRouteのREADME](../../docs/builtin.ja.md#小さな部品の配置もまかせる)にあります。
- 設定では、4つのモータ回路の対称を保ち、ゲート抵抗をFETの近くに、ブートストラップ用のコンデンサをドライバの近くに置くよう頼んでいます。目標より遠い部品も少し残ります。
- FETからモータ用パッドへの広い銅箔の場所には、部品を置かないよう `keepouts` に書いてあります。
- 電気的によい配置かどうかは、確かめていません。

## FETやICも置き直す

コネクタ、端子、取り付け穴、書き込み用パッドのほかの309個を、全部置き直すこともできます。

```
venv/bin/python kouroute place examples/kouesc_hard/kouesc_hard.kicad_pcb -c examples/kouesc_hard/kouesc_hard_all.json -o out/kouesc_all.kicad_pcb --seeds 8
venv/bin/python kouroute route out/kouesc_all.kicad_pcb -c examples/kouesc_hard/kouesc_hard_all.json -o out/kouesc_all_routed.kicad_pcb
```

数字と図は、[KouRouteのREADME](../../docs/builtin.ja.md#icやfetも置き直したとき)にあります。`kouesc_hard_all.json` の `near` と `short` は、回路の決まりを書いたものです。

- FETは、つながるモータのパッド、電流検出の抵抗、電源のコンデンサの近く
- 電池の電流が通る抵抗と保護用のダイオードは、電池のパッドの近く
- 電源回路のコイルとコンデンサは、そのICの近く

`wide` は、FETからモータのパッドまでの銅箔（目標の幅2mm）です。電池の電流は、内層4のVBATの面で配ります。

## 入っていないもの

- **大きな電流の通り道**: 電池からFET、FETからモータまでの広い銅箔は外してあります。結果の0.3mmの線は、つながりを確かめるためだけのもので、モータの電流は流せません。
- 回路図、部品表、製造用のファイル、ファームウェア
- シルクの文字とロゴ

## フットプリントの出どころ

- 抵抗、コンデンサ、IC、コネクタなどは、KiCad公式ライブラリのフットプリントです。[ライセンスはCC-BY-SA 4.0に、設計に使うときの例外を付けたもの](https://www.kicad.org/libraries/license/index.html)です。フットプリントを取り出してライブラリとして配り直すときは、CC-BY-SA 4.0に従ってください。
- 名前が `KouESC:` で始まる4種類（FET、コイル、取り付け穴、書き込み用パッド）は、作者がデータシートの寸法などから作ったものです。寸法は実物で確かめていません。
- 3Dモデルは入っていません。KiCadに付いているモデルの場所が書いてあるだけです。
