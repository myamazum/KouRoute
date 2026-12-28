# 出典と外部ソフトウェア / Sources and external software

[日本語の手順](README.md) · [English guide](README.en.md)

## このリポジトリに含まれるもの / Included in this repository

- **KouRoute** — Copyright (c) 2026 こうへい (Kouhei). [MIT License](LICENSE). [Upstream 0.5.0](https://github.com/kouhei1970/KouRoute/tree/0f6d66d97a04c49f566d581065cfb7c800f243ad).
  このフォークでは上流の著作権表示と許諾文を保持しています。配線計画、KRTの呼び出し、配置と配線の検査、再配線の処理を追加しました。
  This fork retains the upstream copyright and permission notice. It adds routing plans, KRT invocation, placement and routing checks, and revision workflows.
- **Board examples** — [KouESCの出典と注意事項](examples/kouesc_hard/README.md) · [KouESC sources and caveats](examples/kouesc_hard/README.en.md).
  上流のKouESC例には、設計者が作成したフットプリントとKiCad公式ライブラリのフットプリントが含まれます。後者には[CC BY-SA 4.0と基板設計に関する例外](https://www.kicad.org/libraries/license/)があります。ライブラリを抽出して配布する際は元の条件を確認してください。配線試験の例を製造用データとして扱わないでください。
  The upstream KouESC exercise includes the designer's own footprints and official KiCad footprints. The latter have [CC BY-SA 4.0 terms with a design exception](https://www.kicad.org/libraries/license/). Check those terms before extracting and redistributing library parts. The examples have no manufacturing qualification.

## 利用者が別途用意するもの / Installed separately

| ソフトウェア / Software | 利用方法 / How it is used |
|---|---|
| [KiCad](https://www.kicad.org/about/licenses/) | KiCad CLI 10.xでDRC、ERC、ゾーンの再充填を実行。旧版向けの内蔵ルータには別プロセスの `pcbnew` 経路もあります。 / KiCad CLI 10.x runs DRC, ERC and zone refill. The built-in workflow also has a separate-process `pcbnew` path for older KiCad versions. |
| [KiCadRoutingTools 0.25.1](https://github.com/drandyhaas/KiCadRoutingTools/releases/tag/v0.25.1) | 検証したPCM版の `plugins/LICENSE` はMIT、Copyright (c) 2026 drandyhaas。指定したZIPを一時ディレクトリに展開し、子プロセスで実行します。 / The verified PCM archive lists MIT in `plugins/LICENSE`, Copyright (c) 2026 drandyhaas. KouRoute extracts it to temporary storage and runs it in a child process. |
| [NumPy](https://numpy.org/doc/stable/license.html), [SciPy](https://scipy.org/), [Shapely](https://shapely.readthedocs.io/), [GEOS](https://libgeos.org/) | 数値計算、近傍探索、銅箔の幾何演算。[検証時のPython依存関係](requirements-pipeline.txt)を参照してください。 / Numerical operations, spatial queries and copper geometry. See [tested Python package versions](requirements-pipeline.txt). |

外部ツールの配布物は同梱していません。KRTの検証対象は次のファイルに限定します。ZIPの照合はファイルの同一性を確認するもので、外部プログラムの実行を隔離する機能はありません。信頼できる配布元と基板データを使用してください。

These distributions are not bundled. The KRT adapter accepts only the following archive. The checksum identifies its contents. External processes run with your permissions, so use trusted software and projects.

| PCM ZIP | Bytes | SHA-256 |
|---|---:|---|
| `KiCadRoutingTools-0.25.1.zip` | 14941205 | `53eece5dacd8d8613de4dcf5a5545d82ec09d3dc59d2790c8ff7a24fce601fbf` |
