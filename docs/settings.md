# 設定ファイル / Settings

[日本語](#日本語) | [English](#english)

## 日本語

設定はJSONファイル1つです。書かなかった項目は、基板の設計ルール（`.kicad_pro`）か下の既定値になります。設定なしでも動きます。`_` で始まる項目はメモとして無視します。長さの単位はmmです。

```json
{
  "planes": {"GND": "In1.Cu"},
  "net_rules": [
    {"nets": ["VBAT", "+5V"], "width": 0.5, "clearance": 0.2, "via": 0.6, "drill": 0.3},
    {"nets": "+3V3", "width": 0.25, "retry_width": 0.15}
  ],
  "pours": [{"net": "GND", "layers": ["F.Cu", "B.Cu"]}]
}
```

同じキーの重複、有限値でない数、数値欄に指定した文字列や真偽値はエラーになります。KRTの[配線計画](pipeline.ja.md)には別の形式を使います。

**既存の配線を残す場合**は `route --keep-tracks` を使います。通常の `route` は、作業用コピーでロック済みのものを含めて配線とビアを取り除きます。`skip_nets` は新たな配線の対象から外す指定です。特定のネットだけを引き直すには `--reroute-net` に正確なネット名を指定します。[コマンド一覧](commands.ja.md)も参照してください。

### 層とネット

| 項目 | 既定値 | 意味 |
|---|---|---|
| `planes` | なし | 面で受けるネットと層。例 `{"GND": "In1.Cu"}`。このネットは線でつながず、パッドの近くにビアを打って面へ落とす。その層にゾーンがなければ基板全体に作る。最大8ネット |
| `routing_layers` | 面以外の全銅層 | 配線に使う層。例 `["F.Cu", "In2.Cu", "B.Cu"]` |
| `net_rules` | なし | ネットごとの太さなど。上から見て最初に合った行を使う。書かない項目はネットクラスの値 |
| `skip_nets` | なし | 新たに配線しないネット |
| `fixed_zones` | なし | 配線層にあるゾーンのうち、動かさない銅箔として扱うネット。ほかのゾーンは配線のあとでKiCadが塗り直すので、障害物とみなさない |
| `pours` | なし | 配線後に流し込むゾーン。`net`、`layers` のほか `clearance`、`min_width`、`priority`、`pads`（`thermal`／`solid`／`none`） |

`net_rules` の1行に書けるもの:

- `nets`: ネット名。`*` と `?` が使え、`/シート/NET` の最後の部分だけでも合う
- `width`、`clearance`、`via`（外径）、`drill`（穴）
- `retry_width`: 2回目以降のサイクルで残りをつなぐときの太さ。細いピンから太い線が出られないときに使う

### 間隔

| 項目 | 既定値 | 意味 |
|---|---|---|
| `edge_clearance_mm` | 基板の設定 | 基板の縁から銅まで |
| `hole_clearance_mm` | 基板の設定 | 穴から銅まで |
| `hole_to_hole_mm` | 基板の設定 | 穴と穴 |
| `npth_clearance_mm` | 間隔と穴の間隔の大きいほう | めっきなしの穴から銅まで。ねじの頭や防振ゴムの分を空けたいときに大きくする |
| `margin_mm` | 0.02 | 格子の丸め誤差のために足す余裕 |
| `neck_mm` | 1.0 | ピンが細くて線が出られないとき、パッドの縁からこの距離までだけ、基板の配線の中でいちばん細い幅で引く。ふつうの幅で出られるピンには使わない。使ったネットは終わりに画面へ出し、`_result.json` の `necks` にも書く。`0` なら使わない |
| `via_in_pad` | `false` | パッドの中のビアを許す。樹脂埋め・ふためっきの製造が必要 |
| `pad_vias` | なし | 面で受けるネットの大きなパッドの中に、面までのビアを並べる。放熱と大きな電流のため。例 `[{"nets": "GND", "min_size": 2.0, "pitch": 1.2}]` |
| `vias_through_fixed_zones` | `true` | `fixed_zones` の銅箔をほかのネットのビアが貫くことを許す |

`pad_vias` の1行に書けるもの: `nets`（書かなければ面のネット全部）、`min_size`（パッドの短い辺がこれ以上なら打つ。既定2.0mm）、`pitch`（ビアの間隔。既定1.2mm）、`via`、`drill`（書かなければそのネットの値）。ほかの層に部品のパッドや銅がある所には打ちません。ふさがない穴は、はんだを吸い込むことがあります。穴の大きさと、ふさぐかどうかは、基板と実装の業者に確かめてください。熱や電流に足りるかは計算しません。

### 差動ペアと同じ長さ

`pairs` と `match` に書いたネットは、ほかの線より先に引き、そのあとは動かしません。

```json
"pairs": [{"nets": ["USB_D*", "CSI_*"], "skew": 0.1}],
"match": [{"nets": "CSI_*", "within": 0.3}]
```

**`pairs`** の1行に書けるもの:

| キー | 書かないとき | 意味 |
|---|---|---|
| `nets` | 必須 | ネット名の型。合ったネットの中から、名前の終わりが `+`/`-` か `P`/`N`（後ろに数字があってもよい）の2本を組にする。`DP`/`DM` も組にするが、KiCadは組とみなさないので、2本の間隔は設計ルールの最小間隔より狭くできない。ほかの名前なら、2本の名前をそのまま並べて書く |
| `width`, `gap`, `via_gap` | KiCadのネットクラスの差動ペアの値 | 線の幅、2本の間隔、ビアどうしの間隔 |
| `skew` | 0.2 | 2本の長さの差がこれより大きいとき、短いほうに小さな曲がりを足す（mm） |
| `layers` | 配線に使う層すべて | 使ってよい層。例: `["F.Cu"]` |

**`match`** の1行に書けるもの: `nets`（組にしたネットと、1本だけのネットのどちらも書ける）、`within`（長さの差をこれ以内にする。既定は0.5mm）。いちばん長いものに合わせて、短いものに曲がりを足します。

- 特性インピーダンスは計算しません。幅と間隔は、基板メーカーの層の構成から計算した値を使ってください。
- 長さは、パッドの中心からパッドの中心まで、ビアの深さも入れて測ります。層による信号の速さの違いは考えません。
- ピンの並びが片方の端で逆になっているペアは、その端だけ2本を別々に引き、どちらかがビアで反対側をくぐります。画面と `_result.json` の `equal` に、長さ、差、並んで走る割合、ビアの数を書きます。**目標に届かなかったペアもここでわかります。** `route` の終わり方（終了コード）は変わりません。
- 先に引いた線は動かさないので、込み合った基板ほど、ほかの線が通りにくくなります。未接続が残るときは、ペアや長さをそろえるネットを減らすか、部品の間を広げてください。
- すでに線が引いてあるペア（`--keep-tracks`）には手を付けません。

### 探し方

| 項目 | 既定値 | 意味 |
|---|---|---|
| `grid_mm` | 0.05 | 格子の細かさ。粗くすると速いが、細いピンの間を通れなくなる |
| `layer_cost` | 外層1.15、内層1.0 | 層ごとの進みにくさ。1以上にする |
| `cycles` | 8 | 配線・DRC・違反除去・引き直しの最大回数。未接続が0になれば終わる |
| `ripup_mm` | 1.0 | 3回目以降、つながらないパッドからこの距離を通るネットを引きはがす。進まないと0.5ずつ広げる |
| `router.iterations` | 150 | 1サイクルの中の繰り返しの上限 |
| `router.time_limit_s` | 1800 | 1サイクルの配線時間の上限（秒）。繰り返しの切れ目で止まる |
| `router.patience` | 60 | この回数くり返しても、取り合いと未接続が減らなければ、そのサイクルを終える。`0` なら最後まで続ける |
| `router.pf_start`、`pf_mul`、`pf_max` | 0.5、1.5、2000 | 混雑の重みの初期値、毎回の倍率、上限 |
| `router.history` | 1.0 | 取り合いのたびに増える履歴の値 |
| `router.via_cost` | 10 | ビア1個の値段（格子何マス分か） |
| `router.greedy` | `false` | 重なりをまったく許さずに引く |
| `router.reroute_all` | `false` | 毎回すべてのネットを引き直す（遅い） |
| `router.max_expand` | 6000000 | 1回の探索で調べるマスの上限 |

### 部品の配置

`"place": { ... }` の中に書きます。`kouroute place` だけが使い、`route` は読みません。

| 項目 | 既定値 | 意味 |
|---|---|---|
| `parts` | `["*[RCL]_0402*", "*[RCL]_0201*"]` | 動かす部品。フットプリントの名前か部品番号。パッドが2つの表面実装部品だけが対象で、KiCadでロックした部品は動かさない |
| `large` | なし | 動かしてよい大きな部品。ICやFETなど、パッドがいくつあってもよい。フットプリントの名前か部品番号。例 `["U*", "Q*"]`。コネクタ、取り付け穴、線を付けるパッドは入れない |
| `at` | なし | 決めた座標に置く部品。例 `[{"part": "J1", "x": 17, "y": 24.4, "angle": 90}]`。最初にそこへ置き、あとは動かさない。`x` と `y` は部品（コートヤード）の中央で、KiCadと同じ座標（下が正）。`angle` は90の倍数で、KiCadと同じく左回り。面は変わらない |
| `stay` | なし | `parts` や `large` に合っても動かさない部品番号 |
| `marks` | `"corners"` | 位置合わせマーク（フィデューシャル）の置き方。`"corners"` は、ほかの部品より先に基板の隅の近くへ置く（端から4mm、3個なら3つの隅、2個なら対角）。動かすのは、基板の外にあるものと、`parts` か `large` に合うものだけ。固定したもの、`at` や `stay` に書いたものは動かさない。`"stay"` は、今の場所に残す。基板を並べる枠のほうにマークを置く人は、これを使う |
| `near` | 下の説明 | 近くに置く部品の組。書くと既定値と入れ替わる |
| `apart` | なし | 離しておく部品の組。例 `[{"part": "L*", "from": "Y*", "mm": 5}]`。外形どうしの距離で、目標 |
| `short` | なし | とくに短くしたいネット。例 `[{"nets": "MOTOR_*", "weight": 3}]`。重みは、ほかの線の何倍に数えるか |
| `wide` | なし | 大きな電流のネットに、太い銅箔の道を空けて描く。下の説明 |
| `mirror` | `""` | いま鏡写しの位置にある部品の対称を保つ。`"x"`（左右）、`"y"`（上下）、`"xy"`（両方） |
| `center` | 取り付け穴の平均。なければ基板の中央 | 対称の中心 `[x, y]` |
| `gap_mm` | 0.2 | 部品の外形（コートヤード）どうしの最小の隙間 |
| `ic_gap_mm` | 0.6 | ICとコネクタ（パッド5つ以上。動かす大きな部品では、4つ以上のネットにつながるもの）との最小の隙間。ビアが1つ入る広さにする |
| `good_gap_mm` | 0.5 | できればあけたい隙間 |
| `escape_mm` | 1.3 | ICとコネクタのまわりで、できれば部品を置かない幅 |
| `edge_mm` | 0.3 | 基板の縁から部品まで |
| `supplies` | 自動 | 電源のネット。`+` で始まる名前、面のネット、GNDとの間にコンデンサが2つ以上あるネットは、書かなくても電源とみなす |
| `keepouts` | なし | 部品を置かない四角。例 `{"side": "F", "box": [x1, y1, x2, y2]}`。座標はKiCadと同じ。`mirror` があれば鏡写しの場所にも置かない |

`near` の1行に書けるもの:

- `part`、`to`: 部品番号。`part` を `to` のパッドの近くに置く。同じネットでつながっているものだけが対象
- `mm`: パッドの中心どうしの距離の目標
- `nets`: ネットを絞るとき。例 `"GATE*"`
- `weight`: ほかの目標より強くしたいとき。既定値は1
- 既定値は、水晶の負荷容量（`C*` を `X*` と `Y*` から3mm）、水晶（`X*` と `Y*` を `U*` から6mm。`large` に入れたとき）、名前に `FB` を含むネットの抵抗（`R*` を `U*` から3.5mm）

`wide` の1行に書けるもの:

- `nets`: ネット。例 `"MOTOR_*"`
- `parts`: 銅箔でつなぐ部品。例 `["Q*", "J*"]`。1つのネットにつき8個まで
- `width`: 幅の目標（mm）
- `side`: 面。`"F"`（表、既定値）、`"B"`（裏）、`"both"`（両面を使ってよい）。`"both"` では、面をまたぐ所で両面の銅箔を重ね、`route` が重なりに0.75mmおきのビアを打って、本数を画面に出す。部品の下の抵抗までつなぐときに使う。パッドの中のビアは `via_in_pad` が `true` のときだけ
- `clearance`: ほかの銅箔との間隔。既定値は0.2mm

`place` は、この道を空けて部品を置き、できた基板に `wide copper` という名前のゾーンとして描きます。`route` は、このゾーンを動かさない銅箔として扱い、ほかの線もビアも通しません。道がないときは狭くし、それも無理なら描かずに画面に出します。基板にこのゾーンがなければ、`route` が `wide` を読んで描きます。部品を動かさない基板でも使えます。ただし `place` は、`"both"` の道のために部品を空けて置くことはしません。`near` で部品を近づけてください。幅とビアの本数が電流に足りるかは計算しません。

KiCadで描いた「フットプリントを禁止」のルールエリアも守ります。

## English

One JSON file. Anything left out comes from the board's design rules (`.kicad_pro`) or from the defaults below; a board can be routed with no settings file. Keys starting with `_` are ignored. Lengths are in mm.

Duplicate keys, non-finite numbers, and strings or booleans in numeric fields are errors. The [KRT plan](pipeline.en.md) has its own format.

**To retain existing tracks and vias**, use `route --keep-tracks`. The default `route` removes them from the working copy, including locked ones. `skip_nets` only excludes nets from new routing. To reroute specific nets, supply exact names with `--reroute-net`. See the [command reference](commands.en.md).

### Layers and nets

| Key | Default | Meaning |
|---|---|---|
| `planes` | none | Nets carried by a plane, e.g. `{"GND": "In1.Cu"}`. They are not joined by tracks; each pad gets a via next to it. If the layer has no zone for the net, one is made over the whole board. At most 8 nets |
| `routing_layers` | every copper layer that is not a plane | Layers for tracks |
| `net_rules` | none | Per-net sizes; the first matching entry wins, missing values come from the net class |
| `skip_nets` | none | Nets to exclude from new routing |
| `fixed_zones` | none | Nets whose zones on routing layers are treated as solid copper. Other zones are ignored, because KiCad refills them around the new tracks |
| `pours` | none | Zones added after routing: `net`, `layers`, and optionally `clearance`, `min_width`, `priority`, `pads` (`thermal` / `solid` / `none`) |

Keys of a `net_rules` entry: `nets` (names with `*` and `?`; the part after the last `/` also matches), `width`, `clearance`, `via` (diameter), `drill`, and `retry_width` (track width from the 2nd cycle on, for wide nets that cannot leave a narrow pin).

### Spacing

| Key | Default | Meaning |
|---|---|---|
| `edge_clearance_mm`, `hole_clearance_mm`, `hole_to_hole_mm` | from the board | Copper to edge, copper to hole, hole to hole |
| `npth_clearance_mm` | the larger of clearance and hole clearance | Copper to unplated holes; raise it for screw heads or grommets |
| `margin_mm` | 0.02 | Added to every spacing to absorb grid rounding |
| `neck_mm` | 1.0 | Where a pin is too narrow for the track of its net, use the smallest track width among the nets of the board, up to this far from the edge of the pad. Pins that the full width can leave are not affected. The nets concerned are printed at the end and listed under `necks` in `_result.json`. `0` = never |
| `via_in_pad` | `false` | Allow vias in pads; needs filled and capped vias |
| `pad_vias` | none | A pattern of vias inside large pads of plane nets, for heat and current, e.g. `[{"nets": "GND", "min_size": 2.0, "pitch": 1.2}]` |
| `vias_through_fixed_zones` | `true` | Allow other nets' vias through `fixed_zones` copper |

Keys of a `pad_vias` entry: `nets` (default: every plane net), `min_size` (the shorter side a pad must have, default 2.0 mm), `pitch` (default 1.2 mm), `via` and `drill` (default: the net's own). Places with a pad or other copper on another layer are left out. Open holes can draw solder away from the pad: ask the board house and the assembler about the hole size and whether to fill them. Whether the vias are enough for the heat or the current is not calculated.

### Differential pairs and equal lengths

Nets named under `pairs` and `match` are routed before all others and are not touched afterwards.

```json
"pairs": [{"nets": ["USB_D*", "CSI_*"], "skew": 0.1}],
"match": [{"nets": "CSI_*", "within": 0.3}]
```

Keys of a `pairs` entry:

| Key | Default | Meaning |
|---|---|---|
| `nets` | required | Patterns. Among the nets that match, two whose names end in `+`/`-` or `P`/`N` (a number may follow) make a pair. `DP`/`DM` works too, but KiCad does not see such nets as a pair, so their gap cannot be below the clearance of the board. For any other names, list the two nets |
| `width`, `gap`, `via_gap` | the differential pair values of the net class in KiCad | width of the tracks, gap between them, gap between the two vias |
| `skew` | 0.2 | mm; if the two lengths differ by more, the shorter track gets small bends |
| `layers` | every routing layer | layers the pair may use, e.g. `["F.Cu"]` |

Keys of a `match` entry: `nets` (pairs and single nets), `within` (largest difference in length, default 0.5 mm). The shorter ones get bends until they are as long as the longest.

- Impedance is not calculated. Use a width and gap worked out for the layer stack of your board house.
- Lengths run from the middle of one pad to the middle of the other and include the depth of vias. The speed of the signal on different layers is not considered.
- If the pins of a pair are in reverse order at one end, the two tracks are routed one by one there, and one dives under the other. Lengths, difference, how much of the way the tracks run side by side and the number of vias are printed and listed under `equal` in `_result.json`. **This is also where you see pairs that missed the goal**; the exit code does not tell.
- These tracks stay where they are, so on a crowded board the other nets find less room. If connections stay open, name fewer pairs and matched nets, or leave more room between the parts.
- A pair that has tracks already (`--keep-tracks`) is left alone.

### Search

| Key | Default | Meaning |
|---|---|---|
| `grid_mm` | 0.05 | Cell size. Coarser is faster but cannot pass between fine pins |
| `layer_cost` | 1.15 outer, 1.0 inner | Cost of a step per layer; keep it at 1 or more |
| `cycles` | 8 | Maximum number of route, DRC, clean, reroute rounds; stops when nothing is open |
| `ripup_mm` | 1.0 | From the 3rd cycle, rip nets this close to an open pad; grows by 0.5 when stuck |
| `router.iterations`, `router.time_limit_s` | 150, 1800 | Limits for one cycle; the time is checked between iterations |
| `router.patience` | 60 | End the cycle when contested cells and open connections have not gone down for this many iterations. `0` = go on to the end |
| `router.pf_start`, `pf_mul`, `pf_max` | 0.5, 1.5, 2000 | Congestion weight: start, growth per iteration, cap |
| `router.history` | 1.0 | History cost added each time a cell is contested |
| `router.via_cost` | 10 | Price of a via, in cells |
| `router.greedy`, `router.reroute_all` | `false` | Never allow overlaps; reroute every net in every iteration |
| `router.max_expand` | 6000000 | Cells one search may visit |

### Placement

These go inside `"place": { ... }`. Only `kouroute place` uses them; `route` does not.

| Key | Default | Meaning |
|---|---|---|
| `parts` | `["*[RCL]_0402*", "*[RCL]_0201*"]` | Parts to place, by footprint name or reference. Only surface-mount parts with two pads; parts locked in KiCad stay |
| `large` | none | Large parts that may move: ICs, transistors and so on, with any number of pads, by footprint name or reference, e.g. `["U*", "Q*"]`. Leave out connectors, mounting holes and pads for wires |
| `at` | none | Parts with a set place, e.g. `[{"part": "J1", "x": 17, "y": 24.4, "angle": 90}]`. They are put there first and then stay. `x` and `y` are the middle of the part (its courtyard) in KiCad's coordinates, y going down; `angle` is a multiple of 90, counterclockwise as in KiCad. The side does not change |
| `stay` | none | References that stay although they match `parts` or `large` |
| `marks` | `"corners"` | What to do with alignment marks (fiducials). `"corners"` puts them near the corners of the board before anything else (4 mm from the edges; three marks take three corners, two take a diagonal). Only marks beside the board, or named by `parts` or `large`, move; marks that are locked or named in `at` or `stay` do not. `"stay"` leaves them where they are, for people who put the marks on the frame around the boards |
| `near` | see below | Parts that belong close together; replaces the default list |
| `apart` | none | Parts to keep away from each other, e.g. `[{"part": "L*", "from": "Y*", "mm": 5}]`; a goal, from courtyard to courtyard |
| `short` | none | Nets that should be especially short, e.g. `[{"nets": "MOTOR_*", "weight": 3}]`; the weight says how many times their length counts |
| `wide` | none | Keep room for wide copper on nets with a high current, and draw it; see below |
| `mirror` | `""` | Keep parts mirrored that are mirrored now: `"x"` (left and right), `"y"` (top and bottom), `"xy"` (both) |
| `center` | middle of the mounting holes, or of the board | `[x, y]` of the mirror axes |
| `gap_mm` | 0.2 | Smallest gap between two courtyards |
| `ic_gap_mm` | 0.6 | The same next to ICs and connectors (5 pads or more; among large parts that move, those on 4 nets or more); make it wide enough for a via |
| `good_gap_mm` | 0.5 | The gap to aim for |
| `escape_mm` | 1.3 | Room around ICs and connectors that is better left free |
| `edge_mm` | 0.3 | Part to board edge |
| `supplies` | found automatically | Supply nets. Names that start with `+`, plane nets, and nets with two or more capacitors to ground count without being listed |
| `keepouts` | none | Boxes without parts, e.g. `{"side": "F", "box": [x1, y1, x2, y2]}`, in KiCad's coordinates; mirrored if `mirror` is set |

Keys of a `near` entry: `part` and `to` (references; `part` is kept close to a pad of `to` on the same net), `mm` (the goal, from pad centre to pad centre), `nets` to narrow it down, and `weight` (default 1) to make it stronger than others. The default covers crystal load capacitors (`C*` to `X*` and `Y*`, 3 mm), crystals (`X*` and `Y*` to `U*`, 6 mm, if they are in `large`) and resistors on nets with `FB` in their name (`R*` to `U*`, 3.5 mm).

Keys of a `wide` entry: `nets`, `parts` (the parts to join, at most 8 per net, e.g. `["Q*", "J*"]`), `width` (the goal in mm), `side` (`"F"`, the default, `"B"`, or `"both"`) and `clearance` (default 0.2). `place` keeps the way free and draws it as a zone called `wide copper`. `route` treats that zone as fixed copper and takes neither tracks nor vias of other nets through it. Where there is not enough room the copper gets narrower; where there is none, it is left out and you are told. If the board has no such zone, `route` draws them itself from `wide`, so this also works on a board whose parts stay where they are. With `"both"` the copper may change sides, for example to reach a resistor under a FET: both sides overlap there, and `route` puts vias every 0.75 mm into the overlap and prints how many. They go into pads only with `via_in_pad`. `place` does not keep room for `"both"`; use `near` to bring the parts together. Whether the width and the number of vias are enough for the current is not calculated.

Rule areas drawn in KiCad that forbid footprints are respected as well.
