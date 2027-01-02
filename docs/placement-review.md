# 部品一覧と端子間距離 / Part listing and pad distances

`parts --json --pads` は既存の部品一覧の情報をJSONで出力します。部品の中心と寸法は既存の `parts` と同じです。
`parts --check FILE` は端子のXY位置から距離を計測します。端子は参照番号とパッド番号を完全指定します（例 `U1.2`）。同一面条件は部品の実装面を比較します。

`parts --json --pads` returns the existing part listing in JSON. Part centres and dimensions use the same geometry as `parts`.
`parts --check FILE` measures XY pad distance using exact reference and pad numbers, with an optional same mounting-side condition.

```sh
python3 -m kouroute parts examples/placement_review/signals.kicad_pcb --json --pads
python3 -m kouroute parts examples/placement_review/signals.kicad_pcb --check examples/placement_review/placement.json
make -f tests/pr-placement-review.mk test
```

```json
{"pairs": [{"a": "TP1.1", "b": "TP2.1", "max_mm": 14.0, "same_side": true}]}
```

終了コードは合格0、距離・面条件の違反1、設定・端子指定の異常2です。基板を変更しません。配線長やリターン経路、部品間の物理的干渉は検査しません。配置探索は既存の `place` を使用してください。

Exit codes are 0 for pass, 1 for a failed pair condition, and 2 for an invalid check file or selector. The board is unchanged. This is not a check of routed length, return paths or physical interference. Use the existing `place` command to search placements.
