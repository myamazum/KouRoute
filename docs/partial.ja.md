# 基準面が途切れる箇所だけを引き直す

`revise --partial` は、既存の配線で条件を満たさない線分を探し、その両端を元の配線につないだまま迂回する経路を計算します。通常の `revise` は従来どおりネット単位でKRTを使います。ここで扱うのは、同じ層・同じ線幅のまま修正できる配線です。[部品の移動と回転](relocate.ja.md)は独立したコマンドです。

## 基準面に切り抜きがある例

[環境を準備](pipeline.ja.md)し、リポジトリのルートで実行してください。KiCad CLI 10.x と `requirements-pipeline.txt` の環境が必要です。次の4つのコマンドにはKRTは不要です。

```sh
D=examples/pipeline/partial
B="$D/gap.kicad_pcb"
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --plan-only --out-dir out/window
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --out-dir out/repair
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --check-board out/repair/selected/gap.kicad_pcb --out-dir out/check
python -m kouroute pipeline out/repair/selected/gap.kicad_pcb -c "$D/plan.json" \
  --audit-only --out-dir out/audit
```

元の OUT1 は14 mmのうち1 mmが裏面のGNDゾーンから外れています。`out/window/edit/` には元の配線が残り、問題のある線分1本だけを編集できます。残り4本は同じネットの線分も含めて固定します。`out/repair/report.html` で変更前後の経路と検査結果を確認できます。採用案は `selected/` に入ります。元の配線幅は0.20 mmなので、中心線から内側・外側の境界まで0.10 mm以上必要です。

KRTのPCM ZIPを `KRT_PCM` に設定して `make pfr` を実行すると、次のコマンドで同じ区間の配線を比較できます。

```sh
python -m kouroute revise "$B" -c "$D/plan.json" --policy "$D/policy.json" \
  --partial --compare --out-dir out/compare
```

部分配線とKRTの合格案から、変更対象ネットが少なく、同数なら指定した評価値がよい案を採用します。PFRは比較に限ります。候補ごとに入力と同じ規則を適用し、KiCadでゾーンを再充填します。`--with-schematic` を追加するとERCと回路図との接続照合を要求します。

## 適用条件

1. [対象ネットと保護する信号](revision.ja.md)を指定します。基準面を考慮するときは `plan.json` の `audit.reference` で、信号ごとに信号層と隣接する基準層を1組指定し、`cover_width` を真、`min_percent` を100にしてください。`margin_mm` を追加した場合は半線幅との大きい方が必要距離です。`policy.json` の `guards.reference` は変更前後の比較用です。単独では経路探索時の基準面を指定しません。
2. 入力のゾーンを再充填し、基準面の銅箔からドリル穴を除きます。配線の線分全体と境界との距離、外形、配線禁止領域、異なるネットとの銅箔間隔を探索中に調べます。端点だけが銅箔の上にあっても、途中で境界を横切る経路は使いません。基準面の指定がない場合は、ほかの条件の下で配線長の短縮を試せます。
3. ロック、グループ、分岐、パッド接続、ビア、線幅変更、円弧の位置を越えないように、連続した直線配線を抽出します。途中で分岐に接する線分など、安全に切り離せない箇所は対象にしません。各区間内では最初の違反線分から最後の違反線分までを対象にします。解が見つからなければ前後を合わせて最大6本まで追加します。違反のないネットの短縮では連続する2～8本を試します。
4. 直線の途中で基準面が途切れるときは、まず元の経路を部分的に残す迂回を調べます。次に直結や45度の折れ線を試し、必要に応じて位置と進行方向を状態にしたA*探索を行います。移動距離に、曲がるたびに格子間隔の半分を加算します。格子間隔は `grid_mm` です。8 mm以上の区間で0.1 mm以下の格子を指定した場合は4倍の間隔を先に試します。1回の探索につき展開する状態数の上限は30,000です。最短経路や解の発見は保証しません。
5. 変更を許可した区間以外の識別子、形状、ロック、区間両端の組、線幅、層を照合します。基準面が再充填後もネットごとに一つの連結成分を形成するか、幅全体を覆うか、既存の比較条件を満たすかを改めて検査します。`--check-board` でも元基板から同じ許可範囲を再計算するため、入力・設定を保持してください。

経路の追加と削除はKiCadの線分単位です。線分の一部を元の位置に残しても、その線分は交換数に含みます。各ネットの暫定経路は元の基板を基準に独立に探索します。組み合わせた結果が干渉する場合は棄却し、ほかのネットや異なる層への変更には自動拡大しません。配置の変更や電源の再配線には別途設計判断が必要です。電磁界、インピーダンス、実機の雑音は計算していません。
