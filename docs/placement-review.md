# 配置評価 / Placement review

## 設定 / Settings

`placement.json` (all distances in mm)

| Key | 日本語 / English |
|---|---|
| `pairs` | `a`, `b` は端子の完全指定（例 `U1.2`）。`max_mm` と任意の `same_side`（boolean）。 Exact pad selectors, maximum XY distance, optional same-side condition. |
| `courtyard_gap_mm` | 同じ面のcourtyard間の最小距離。Minimum gap on the same face. |
| `edge_gap_mm` | courtyardと基板端・切り欠きの最小距離。Minimum distance to board edge or cutout. |

`relocate.json`

| Key | Default | 日本語 / English |
|---|---|---|
| `movable` | required | 対象部品の参照番号。Explicit component references. |
| `pairs` | inferred | `a`, `b` の端子指定。省略時はICと共通ネットを持つ2端子コンデンサ候補から推定し、回路図で要確認。Exact pad selectors; if omitted, infer candidates from shared nets of ICs and two-pad capacitors, subject to schematic verification. |
| `radius_mm` | 2 | 最大移動距離。Search radius. |
| `step_mm` | 0.25 | 位置探索の格子間隔。Grid step. |
| `turns_deg` | [0,90,180,270] | 回転角の候補。Permitted relative rotations. |
| `top` | 3 | 部品ごとに出力する候補数（最大20）。Maximum previews per part (1–20). |
| `courtyard_gap_mm`, `edge_gap_mm` | 0 | courtyardの距離制約。Courtyard gaps. |

候補の順序は最大端子間距離、距離合計、移動距離の昇順です。実際の配線長、電流、基板の3D実装、EMI、インピーダンス、タイミングは評価しません。銅箔のゾーンは候補生成時に充填を解除するので、再充填とDRCが必要です。候補コピーに回路図やフットプリントライブラリ等は含めません。

Candidates are ranked by maximum pad distance, summed pad distances and movement distance, in ascending order. No routed-length, current, 3D mounting, EMI, impedance or timing evaluation is performed. Preview copies clear cached zone fills. Refill and run DRC; schematics and footprint libraries are not included in the previews.

## 再現 / Reproduction

```sh
python3 -m kouroute.placement examples/placement_review/signals.kicad_pcb -c examples/placement_review/placement.json
python3 -m kouroute.relocate examples/placement_review/signals.kicad_pcb -c examples/placement_review/relocate.json --out-dir trial
make -f tests/pr-placement-review.mk test
```

| Case | X (mm) | Y (mm) | Pad distance (mm) |
|---|---:|---:|---:|
| Source | 107 | 96 | 14.00 |
| Preview 1 | 105 | 96 | 12.00 |
| Preview 2 | 105.5 | 96 | 12.50 |
| Preview 3 | 105.5 | 95.5 | 12.51 |

All 3 previews retained the original tracks, including a locked track. The source was unchanged. On the KouESC example, the assessment test also measures the U3.7–R13.1 pad distance (23.088261 mm) and 44 of 48 gate nets requiring a side transition under the stated geometric assumptions. These examples are not production-ready boards.
