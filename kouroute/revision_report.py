"""Offline placement and selective rerouting reports. No routing decisions here."""
from .report import LABELS, STYLE, number, table, text

STATUS = {"failed": "処理中止", "assessed": "配置の測定完了", "blocked": "検討を中止",
          "planned": "再配線する範囲の候補を作成", "kept": "元の配線を維持",
          "no_solution": "試した範囲に採用できる案なし", "selected": "採用案あり",
          "checked": "検査合格", "rejected": "検査不合格"}
OBJECTIVES = {"outside_mm": "パッド外の短縮量 mm", "length_mm": "短縮量 mm",
              "coverage": "被覆率の増加幅（ポイント）", "vias": "ビアの削減数"}
SIDE = {"F": "表", "B": "裏"}


def _list(items):
    return "、".join(items) or "なし"


def _messages(messages):
    return "".join(f'<p class="problem">{text(v)}</p>' for v in messages)


def _map(board, placement):
    """Top projection of both faces in the same coordinate frame."""
    loops = board.outlines + board.holes
    xs, ys = zip(*(p for loop in loops for p in loop))
    x0, y0 = min(xs), min(ys)
    width, height = max(xs) - x0, max(ys) - y0
    scale = min(450 / width, 380 / height)
    w, h = width * scale + 34, height * scale + 34

    def project(x, y):
        return 17 + (x - x0) * scale, 17 + (y - y0) * scale

    def path(rings):
        return "".join("M" + " ".join("{:.2f},{:.2f}".format(*project(*p)) for p in ring) + "Z"
                       for ring in rings if ring)

    parts = ['<div class="maps">']
    for side, name in SIDE.items():
        layer = side + ".Cu"
        components = [c for c in placement["components"] if c["side"] == side]
        if not components and not any(layer in p.polys for p in board.pads):
            continue
        parts += [f'<figure><figcaption>{name}面　{layer}</figcaption>',
                  f'<svg viewBox="0 0 {w:.2f} {h:.2f}" role="img" aria-label="{name}面のパッド位置">',
                  f'<path d="{path(loops)}" fill-rule="evenodd" fill="#edf3f5" stroke="#314e63"/>']
        for pad in board.pads:
            if pad.polys.get(layer):
                parts.append(f'<path d="{path(pad.polys[layer])}" fill="#81bfbd" stroke="#14606d" '
                             f'stroke-width=".55"><title>{text(pad.net)}</title></path>')
            if pad.drill:
                x, y = project(pad.x, pad.y)
                parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{pad.drill * scale / 2:.2f}" '
                             'fill="white" stroke="#516978" stroke-width=".5"/>')
        for index, pair in enumerate(placement["pairs"], 1):
            a, b = project(*pair["xy_a_mm"]), project(*pair["xy_b_mm"])
            style = 'stroke="#00488f"' if pair["passed"] else 'stroke="#a43800" stroke-dasharray="5 3"'
            parts.append(f'<path d="M{a[0]:.2f},{a[1]:.2f}L{b[0]:.2f},{b[1]:.2f}" {style} '
                         f'stroke-width="3" stroke-linecap="round"><title>{index}　{text(pair["a"])}'
                         f' / {text(pair["b"])}</title></path>')
        # Omit colliding references on dense boards. The table retains all components.
        used = []
        for c in components:
            x, y = project(*c["xy_mm"])
            dx = len(c["ref"]) * 3.8 + 2
            if (x - dx < 0 or x + dx > w or not 8 < y < h - 8 or
                    any(abs(x - u) < dx + d and abs(y - v) < 15 for u, v, d in used)):
                continue
            used.append((x, y, dx))
            parts.append(f'<text x="{x:.2f}" y="{y+4:.2f}" text-anchor="middle" fill="#162d43" '
                         f'font-size="11" stroke="white" stroke-width="3" paint-order="stroke">{text(c["ref"])}</text>')
        parts.append('</svg></figure>')
    parts.append(f'</div><p>基板外形の幅 {width:.2f} mm、高さ {height:.2f} mm。両面とも表から見た位置です。'
                 'パッドと穴を示し、部品番号は重ならない範囲で表示しています。')
    if placement["pairs"]:
        parts.append('指定端子間の線を各面に投影しています。実線は条件を満たす組、破線は条件を満たさない組です。')
    return "".join(parts) + "</p>"


def _placement(p, board):
    c = p["courtyards"]
    nearest, edge = c.get("nearest") or {}, c.get("nearest_edge") or {}
    parts = ['<section><h2>部品配置</h2>',
             f'<p>部品 {len(p["components"])} 個　実装領域を確認できた箇所 {c["checked_regions"]} 件</p>',
             _messages(p["violations"])]
    if board is not None and board.outlines:
        parts.append(_map(board, p))
    if p["pairs"]:
        rows = [[i, r["a"], r["b"], number(r["distance_mm"]), number(r["max_mm"]),
                 "同じ面" if r["same_side"] else "反対面", "必要" if r["require_same_side"] else "任意",
                 "適合" if r["passed"] else "不適合"] for i, r in enumerate(p["pairs"], 1)]
        parts += ["<h3>指定した端子間の平面距離</h3>",
                  table(["番号", "端子 A", "端子 B", "距離", "上限", "実装面", "同じ面への配置", "判定"], rows)]
    parts += ["<h3>実装領域（Courtyard）の間隔</h3>",
              table(["測定対象", "面", "部品", "相手", "最小間隔"],
                    [["同一面の部品間", SIDE.get(nearest.get("side")), nearest.get("a"), nearest.get("b"),
                      number(c.get("min_gap_mm"))],
                     ["基板の縁まで", SIDE.get(edge.get("side")), edge.get("ref"), "基板外形・切り抜き",
                      number(c.get("min_edge_gap_mm"))]])]
    if c["missing"] or c["unsupported"]:
        parts.append('<p class="problem">実装領域が未定義の部品、または輪郭を解釈できない面は、間隔の集計から除外しています。</p>')
    parts.append(f'<p>実装領域の未定義　{text(_list(c["missing"]))}</p>')
    rows = [["輪郭の解釈不可", SIDE[r["side"]], r["ref"], r["reason"]] for r in c["unsupported"]]
    rows += [["基板領域外", SIDE[r["side"]], r["ref"], None] for r in c["outside"]]
    rows += [["領域の重複", SIDE[r["side"]], r["a"], r["b"]] for r in c["overlaps"]]
    if rows:
        parts.append(table(["要確認箇所", "面", "部品", "相手・理由"], rows))
    parts.append('<p>輪郭線の中心を使い、円弧は折れ線で近似します。明示した制限だけを合否判定に使います。</p>')
    if c["checked_regions"]:
        parts += ['<details><summary>部品ごとの間隔</summary>',
                  table(["部品", "面", "最寄りの部品", "部品間", "基板の縁まで", "基板内"],
                        [[r["ref"], SIDE[face], g["nearest"], number(g["gap_mm"]), number(g["edge_gap_mm"]),
                          "はい" if g["inside"] else "いいえ"] for r in p["components"]
                         for face, g in r.get("courtyards", {}).items()]), '</details>']
    if p["capacitor_candidates"]:
        rows = [[r["ic"], r["capacitor"], r["value"], "同じ面" if r["same_side"] else "反対面",
                 *[" / ".join((a, b, n, number(d))) for a, b, n, d in
                   zip(r["ic_pads"], r["capacitor_pads"], r["nets"], r["distances_mm"])],
                 number(r["max_mm"])] for r in p["capacitor_candidates"]]
        parts += ['<h3>ICとネットを共有するコンデンサ</h3>',
                  ('<p>端子間の距離は、同じネットで最も近いIC端子までの直線距離です。値と接続ネットの組ごとに、2端子のうち長い側の距離が最小となる候補を示します。'
                  '回路図で用途と実際の接続先を確認してください。同じ部品が複数の候補に現れる場合があります。</p>'),
                  table(["IC", "候補", "値", "実装面", "端子 A（IC / C / ネット / 距離）", "端子 B（IC / C / ネット / 距離）", "長い側"], rows)]
    parts += ['</section><details><summary>部品の位置と向き</summary>',
              table(["部品", "値", "面", "X", "Y", "回転角 °", "パッド数", "固定"],
                    [[r["ref"], r["value"], SIDE[r["side"]], *map(number, r["xy_mm"]), number(r["angle_deg"], 1),
                      r["pad_count"], "あり" if r["locked"] else "なし"] for r in p["components"]]),
              '</details><details><summary>ネットごとの端子配置</summary>',
              ('<p>最大距離は端子位置の平面距離です。外接矩形は幅と高さを合計しました。ビア数の下限は通常の貫通ビアを使い、'
              '端面めっきがない場合を想定しています。0でもビアなしで配線できる保証はありません。</p>'),
              table(["ネット", "パッド数", "最大距離", "外接矩形の幅＋高さ", "ビア数の下限"],
                    [[n, r["pin_count"], number(r["span_mm"]), number(r["hpwl_mm"]), r["min_vias"]]
                     for n, r in p["nets"].items()]), '</details>']
    return "".join(parts)


def _comparison(m):
    parts = []
    rows = []
    for name, data in m.get("nets", {}).items():
        a, b = data["before"], data["after"]
        row = [name]
        for key in ("length_mm", "vias", "min_width_mm", "coverage_percent"):
            row.extend(r.get(key) if key == "vias" else number(r.get(key)) for r in (a, b))
        rows.append(row)
    if rows:
        parts.append(table(["ネット", "元の長さ", "変更後", "元のビア", "変更後", "元の最小幅", "変更後",
                            "元の被覆率 %", "変更後 %"], rows))
    if m.get("gaps"):
        parts.append(table(["ネット A", "ネット B", "元の最小間隔", "層", "変更後", "層"],
                           [[r["a"], r["b"], number(r["before_mm"], 6), r["before_layer"],
                             number(r["after_mm"], 6), r["after_layer"]] for r in m["gaps"]]))
    return "".join(parts)


def _intervals(result):
    parts = ['<section><h2>ネット内で変更する区間</h2>',
             ('<p>元の経路を破線、部分配線の探索結果を実線で重ねました。丸印の両端は固定します。'
             '位置と長さはmmです。線幅は表示用に拡大しています。</p>')]
    if result.get("unresolved"):
        parts.append('<p>変更できる区間または改善案なし　' + text(_list(result["unresolved"])) + '</p>')
    if result.get("status") == "planned":
        parts.append('<p>経路を計算した段階です。編集用コピーには元の経路が残っています。'
                     '変更後の基板のDRCと再充填はまだ実施していません。</p>')
    if result.get("reviewed") or (result.get("selected") and not result["selected"].endswith("/partial")):
        parts.append('<p>図は変更範囲を選んだときの提案です。実際の検査対象の配線はKiCadで確認してください。</p>')
    rows, figures = [], []
    for net, edits in result["intervals"].items():
        for p in edits:
            points = p["before"] + p["after"]
            x, y = zip(*points)
            left, top = min(x), min(y)
            k = 240 / max(max(x) - left, max(y) - top, .01)
            w, h = k * (max(x) - left), k * (max(y) - top)
            label = {"offset": "局所迂回", "astar": "A*探索", "bridge": "直結"}[p["method"]]
            a, b = p["before"][0], p["before"][-1]
            rows.append([net, p["layer"], label, len(p["removed"]), f"{a[0]}, {a[1]}", f"{b[0]}, {b[1]}",
                         number(p["old_mm"]), number(p["new_mm"]), number(p["width_mm"]),
                         "あり" if p["reference"] else "なし"])
            svg = [f'<figure><figcaption>{text(net)}　{text(label)}</figcaption>',
                   (f'<svg viewBox="-10 {-10-max(0, 92-h)/2} {w+20} {max(92, h)+20}" '
                   'style="max-height:240px" aria-label="元の経路と提案の比較">')]
            for key, style in [("after", 'stroke="#005f8d" stroke-width="2.8"'),
                               ("before", 'stroke="#ad4a00" stroke-width="1.8" stroke-dasharray="5 3"')]:
                coords = " ".join(f"{k*(i-left):.4f},{k*(j-top):.4f}" for i, j in p[key])
                svg.append(f'<polyline points="{coords}" {style} fill="none" stroke-linejoin="round"/>')
            for i, j in (a, b):
                svg.append(f'<circle cx="{k*(i-left)}" cy="{k*(j-top)}" r="4" fill="#152e40"/>')
            figures.extend([*svg, '</svg></figure>'])
    if rows:
        parts.extend([table(["ネット", "層", "方法", "置換する線分数", "始点", "終点", "元の長さ", "提案の長さ",
                             "線幅", "基準面の指定"], rows), '<div class="maps">', *figures, '</div>'])
    rows = []
    for stage in [result["baseline"], *result["stages"]]:
        for ref in stage.get("metrics", {}).get("reference", []):
            if not ref:
                continue
            for n, values in ref["by_net"].items():
                if n not in result["intervals"]:
                    continue
                plane = values.get("plane") or {}
                limit = plane.get("limiting") or {}
                rows.append([stage.get("id", "元の基板"), n, number(values["percent"]),
                             plane.get("components"), number(limit.get("available_mm"), 6),
                             number(limit.get("required_mm"), 6), number(limit.get("slack_mm"), 6)])
    if rows:
        parts.extend([('<h3>基準面の検査</h3><p>配線中心から基準面の境界までの距離と必要な距離を、'
                      '余裕が最も小さい箇所で比較します。被覆率は中心線の長さに基づきます。</p>'),
                      table(["候補", "ネット", "被覆率 %", "連結成分数", "境界までの距離", "必要な距離", "余裕"], rows)])
    return "".join([*parts, '</section>'])


def _revision(result):
    selected = result.get("selected")
    review = result.get("reviewed")
    base = result.get("baseline") or {}
    stages = result.get("stages", [])
    parts = ['<section><h2>再配線する範囲</h2>']
    if selected:
        parts.append(f'<p>採用案 <b>{text(selected)}</b>　変更したネット {text(_list(result["changed"]))}</p>')
        parts.append(f'<p>採用した基板　<code>selected/{text(result.get("board"))}</code></p>')
    elif review:
        parts.append(f'<p>指定した基板で配線を変更したネット　{text(_list(review))}</p>')
    elif result.get("status") == "planned":
        parts.append('<p>候補の確認段階です。元の配線を残しています。</p>')
    else:
        parts.append('<p>自動配線の採用案はありません。</p>')
    if result.get("editable"):
        parts.append(f'<p>KiCadで編集するためのコピー　<code>edit/{text(result["board"])}</code>。'
                     f'第1候補のうち {text(result["editable_items"])} 個の線分・ビアだけを編集可能にしています。'
                     '元の配線はすべて残しています。</p>')
    if "eligible" in result:
        parts.append(f'<p>再配線の対象にできるネット　{text(_list(result["eligible"]))}</p>')
    if "scope_count" in result and not review:
        parts.append(f'<p>設定したネット数の上限内で {text(result["scope_count"])} 通り。'
                     f'候補一覧には {len(result["scopes"])} 通りを掲載しています。</p>')
    if stages and not review and not result.get("search_complete"):
        parts.append('<p>試行結果は指定した探索範囲に限られます。</p>')
    if result.get("monitored"):
        parts.append(f'<p>再配線後に比較するネット　{text(_list(result["monitored"]))}</p>')
    if result.get("fixed") is not None and (selected or review or result.get("editable")):
        parts.append(f'<p>固定対象の配線・ビア　{text(result["fixed"])} 個</p>')
    if base.get("violations"):
        parts += ["<h3>元の基板で満たしていない条件</h3>", _messages(base["violations"])]
    reasons = {"width": "配線幅", "separation": "銅箔間隔", "coverage": "被覆率",
               "via-pad gap": "ビアと表面実装パッドの間隔",
               "via count": "ビア数", "plane edge": "基準面の連続性・境界からの距離"}
    if result.get("ranking"):
        parts += ["<h3>再配線を検討する順序</h3>",
                  table(["ネット", "未達の項目", "ネット内の変更可能な配線・ビア数", "配線長", "端子の最大距離", "ビア数", "下限"],
                        [[r["net"], _list([reasons.get(k, k) for k in r["reasons"]]), r["removable"],
                          number(r["length_mm"]), number(r["span_mm"]), r["vias"], r.get("via_floor")]
                         for r in result["ranking"]])]
        parts.append('<p>最初に未達項目の数、次にビア数と下限の差、最後に配線長と端子の最大距離の差を比べ、'
                     'それぞれ値が大きいネットから検討します。対象ネット内でも固定した部分は残します。</p>')
    parts.append('</section>')
    if result.get("partial"):
        parts.append(_intervals(result))
    if result.get("scopes") and not review:
        parts += ['<details><summary>候補の一覧</summary>',
                  table(["番号", "再配線の範囲"], [[f"{i:02d}", _list(s)] for i, s in enumerate(result["scopes"], 1)]),
                  '</details>']
    protected = {"unassigned": "ネット未指定", "manual": "手動配線", "group or tuning pattern": "グループ・長さ調整",
                 "outside allowlist": "指定した範囲外", "fewer than two connected pads": "接続パッドが2個未満",
                 "no unlocked trace": "固定されていない配線なし",
                 "power, plane, zone or protected copper": "電源、基準面、ゾーンまたは保護した銅箔"}
    if result.get("protected"):
        parts += ['<details><summary>再配線から除外したネット</summary>',
                  table(["ネット", "理由"], [[n, protected.get(v, v)] for n, v in result["protected"].items()]),
                  '</details>']
    if not base and not stages:
        return "".join(parts)
    rows, details = [], []
    for s in ([base] if base else []) + stages:
        label = s.get("id", "元の基板")
        chosen = selected is not None and label == selected
        status = "採用" if chosen else "適合" if s.get("accepted") else "不適合"
        m, d = s.get("metrics") or {}, s.get("drc") or {}
        rows.append([label, status, _list(s.get("scope", [])), number(s.get("improvement"), 6),
                     d.get("unconnected"), d.get("routing_errors"), d.get("other_errors"), d.get("warnings"),
                     d.get("parity"), m.get("vias"), number(m.get("total_mm")), number(m.get("outside_mm"))])
        if s is not base:
            name = s.get("name")
            opened = " open" if chosen or name == "review" else ""
            details += [f'<details{opened}><summary>{text(label)}　{text('部分配線' if name == 'partial' else LABELS.get(name, name))}　{status}</summary>',
                        _messages(s.get("violations", [])), _comparison(s.get("comparison") or {}), '</details>']
    parts += ['<section><h2>元の基板と各候補の比較</h2>',
              table(["候補", "判定", "範囲", OBJECTIVES.get(result.get("objective"), "改善量"),
                     "未接続", "配線エラー", "他エラー", "警告", "回路図との不一致", "ビア", "全長", "パッド外長"],
                    rows, selected),
              ('<p>改善量は元の基板と比較した値です。PFRはKouRoute内蔵のルーターで、比較用に使います。KRTまたは部分配線で条件を満たした案のうち、再配線の対象ネットが'
              '少ない案を優先し、同数なら改善量を比較します。被覆率は指定した基準面上の中心線長を全長で割った値です。'
              '複数のネットでは配線長で重み付けします。共通する銅箔層がない組では間隔を「—」と表示します。</p></section>'),
              *details]
    return "".join(parts)


def save(root, result, board=None):
    """Render the in-memory record, including a partially completed or failed run."""
    revise = result.get("operation") == "revise"
    title = "既存配線の見直し" if revise else "部品配置の評価"
    name = text(result.get("board"))
    status = result.get("status")
    parts = ['<!doctype html><html lang="ja"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             f'<title>{name} ｜ {title}</title><style>{STYLE}',
             ('.maps{display:flex;flex-wrap:wrap;gap:14px}figure{flex:1 1 315px;margin:0;min-width:0}'
             'svg{display:block;width:100%;max-height:430px}figcaption{font-weight:600;text-align:center}'
             'p,summary{overflow-wrap:anywhere}</style><main><header>'),
             f'<small>KouRoute　/　{title}</small><h1>{name}</h1><b>{text(STATUS.get(status, status))}</b>']
    if result.get("error"):
        parts.append(_messages([result["error"]]))
    if revise:
        if result.get("erc"):
            e = result["erc"]
            parts.append(f'<p>ERC　エラー {text(e.get("errors"))} 件　警告 {text(e.get("warnings"))} 件'
                         f'　除外 {text(e.get("exclusions"))} 件</p>')
        elif not result.get("with_schematic"):
            parts.append('<p>回路図との照合とERCは未実施です。</p>')
        if result.get("before"):
            c = result["before"]
            parts.append(f'<p>入力基板　未接続 {text(c.get("unconnected"))} 件　配線エラー {text(c.get("routing_errors"))} 件'
                         f'　その他のエラー {text(c.get("other_errors"))} 件　警告 {text(c.get("warnings"))} 件'
                         f'　除外 {text(c.get("excluded"))} 件　回路図との不一致 {text(c.get("parity"))}</p>')
    parts.append('<p>長さと座標の単位は mm。「—」は未測定または該当なしです。</p></header>')
    if revise:
        parts.append(_revision(result))
    if result.get("placement"):
        parts.append(_placement(result["placement"], board))
    parts.append('<p>平面上の配置と形状を評価しています。端子間の直線距離は実配線長とは異なります。'
                 '部品の高さ、電流容量、インピーダンス、ノイズは別途確認してください。</p></main></html>')
    (root / "report.html").write_text("\n".join(parts), encoding="utf-8")
