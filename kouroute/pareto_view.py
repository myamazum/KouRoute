"""Offline, static-first HTML. Each panel shows a separate two-objective front."""

from html import escape as esc

CSS = """
*{box-sizing:border-box}body{background:#f3f6f8;color:#192e41;font:15px/1.7 "Noto Sans JP","Yu Gothic",sans-serif;margin:0;font-variant-numeric:tabular-nums}
main{max-width:1080px;margin:auto;padding:32px 22px}header{color:#245e81;font-size:13px;letter-spacing:.1em;font-weight:700}
h1{font-size:clamp(24px,4vw,34px);margin:6px 0;letter-spacing:.02em}p{margin:5px 0 12px}h2{font-size:21px;margin:0}
section{background:white;border:1px solid #d2dfe6;padding:22px;border-radius:12px;margin:24px 0}
small,.sub{color:#50667a;font-size:13px}b{color:#094d79}code{overflow-wrap:anywhere}
.row{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px}
.grid{display:grid;grid-template-columns:1.65fr 1fr;gap:22px;align-items:center;margin:14px 0}
svg{width:100%;display:block;font-size:13px;fill:#345167}g.point{cursor:pointer}
.preview{border:1px solid #c9d9e5;border-radius:8px;padding:13px 16px;background:#f6fafc;min-width:0}
.preview svg{height:136px}.preview b{font-size:21px}.preview div{overflow-wrap:anywhere}
.bar{background:#e9f2f8;padding:10px 14px;display:flex;flex-wrap:wrap;align-items:center;gap:10px;border-radius:6px;margin-bottom:14px}
.bar input{flex:1;min-width:110px;accent-color:#155778}.bar span{font-size:14px}output{font-weight:bold;color:#124c6c}
.scroller{overflow-x:auto}table{width:100%;font-size:14px;border-collapse:collapse;white-space:nowrap}
th,td{text-align:right;padding:7px 10px;border-bottom:1px solid #e3eaef}th{color:#415b71;background:#f3f6f8;font-size:13px}
th:first-child,td:first-child,th:last-child,td:last-child{text-align:left}
tr.active{background:#e1eff9}tr.active td:first-child{box-shadow:inset 4px 0 #145b89}
button{background:none;border:0;color:#164f79;padding:0;font:inherit;cursor:pointer;text-decoration:underline;text-underline-offset:3px}
button:focus-visible,input:focus-visible,g:focus-visible{outline:2px solid #a64400}
.note{margin:12px 0 0;color:#50667a;font-size:13px;overflow-wrap:anywhere}
details{margin-top:10px;overflow-wrap:anywhere}summary{cursor:pointer}ul{padding-left:1.4em}footer{font-size:14px;color:#43596d}
@media(max-width:740px){main{padding:18px 10px}.grid>svg{font-size:17px}section{padding:14px 10px}.grid{grid-template-columns:1fr;gap:6px}td,th{padding:6px 8px}.preview svg{height:103px}.bar{gap:5px}.bar span{width:100%}h2{font-size:18px}.preview b{font-size:18px}}
@media print{main,section{padding:6px}body{background:white}section{break-inside:avoid}.bar{display:none}.scroller{overflow:visible}}
"""
JS = """
document.querySelectorAll('section[data-panel]').forEach(s=>{
 const rows=[...s.querySelectorAll('tr[data-i]')],slider=s.querySelector('input');
 if(!rows.length)return;
 const options=rows.filter(r=>r.dataset.front==="1");
 const lengths=[...new Set(options.map(r=>+r.dataset.x))];
 const caption=s.querySelector('output');
 function pick(i){
   s.querySelectorAll('[data-i]').forEach(e=>{
     const on=e.dataset.i===i;
     if(e.tagName==='FIGURE')e.hidden=!on;
     if(e.tagName==='TR')e.classList.toggle('active',on);
     if(e.tagName==='g')e.querySelector('.ring').setAttribute('opacity',on?'1':'0');
   });
 }
 function limit(){
   const x=lengths[+slider.value];
   const feasible=options.filter(r=>+r.dataset.x<=x);
   const best=feasible[feasible.length-1];
   caption.textContent=x.toFixed(6)+' mm';
   s.querySelector('.best').textContent='上限内の最小面積　'+best.dataset.y+' mm²';
   s.querySelectorAll('g.point').forEach(g=>g.setAttribute('opacity',+rows[+g.dataset.i].dataset.x>x?'0.32':'1'));
   pick(best.dataset.i);
 }
 s.querySelectorAll('button, g.point').forEach(el=>{
    const choose=()=>pick(el.dataset.i);
    el.addEventListener('click',choose);
    if(el.tagName==='g')el.addEventListener('keydown',e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();choose();}});
 });
 slider.addEventListener('input',limit);limit();
});
"""


def fmt(x):
    return str(int(x)) if x == int(x) else str(x)


def plot(rows, loop, front, active):
    def xy(r):
        return round(r["outside_mm"], 6), r["areas_mm2"][loop]

    xx, yy = zip(*(xy(r) for r in rows))
    x0, x1 = min(xx), max(xx)
    y0, y1 = min(yy), max(yy)
    if x0 == x1:
        x0, x1 = x0 - 0.5, x1 + 0.5
    if y0 == y1:
        y0, y1 = y0 - 0.5, y1 + 0.5

    def pos(r):
        x, y = xy(r)
        return 80 + 440 * (x - x0) / (x1 - x0), 235 - 186 * (y - y0) / (y1 - y0)

    p = [
        '<svg viewBox="0 0 575 306" role="group" aria-label="配線長とループ面積の散布図"><text x="14" y="18">面積 (mm²)</text>'
    ]
    for j in range(5):
        y = 235 - j * 46.5
        x = 80 + j * 110
        p.append(
            f'<path d="M65 {y}H540 M{x} 37V247" fill="none" stroke="#dce4eb"/><text x="58" y="{y + 4}" text-anchor="end">{y0 + (y1 - y0) * j / 4:.5g}</text><text x="{x}" y="265" text-anchor="middle">{x0 + (x1 - x0) * j / 4:.6g}</text>'
        )
    p.append('<text x="300" y="297" text-anchor="middle">パッド外配線長 (mm)</text>')
    coords = " ".join(f"{x},{y}" for x, y in (pos(r) for r in rows if r["id"] in front))
    p.append(
        f'<polyline points="{coords}" fill="none" stroke="#1a6492" stroke-width="2" stroke-dasharray="4 4"/>'
    )
    for i, r in enumerate(rows):
        x, y = pos(r)
        glyph = (
            '<circle r="6" fill="#155880"/>'
            if r["id"] in front
            else '<path d="M-6 -6L6 6M6 -6L-6 6" stroke="#ae4b06" stroke-width="3"/>'
        )
        label = esc(r["id"] + "  " + str(xy(r)[0]) + " mm / " + fmt(xy(r)[1]) + " mm²")
        p.append(
            f'<g class="point" tabindex="0" role="button" aria-label="{label}" transform="translate({x} {y})" data-i="{i}"><title>{label}</title><circle r="13" fill="transparent"/><circle class="ring" r="11" fill="none" stroke="#263f53" stroke-width="2" opacity="{int(i == active)}"/>{glyph}</g>'
        )
    return "".join(p) + "</svg>"


def panel(data, loop, title):
    by = data["by_loop"][loop]
    front = by["front"]
    rows = sorted(
        (r for r in data["rows"] if not r["exclusions"]),
        key=lambda r: (round(r["outside_mm"], 6), r["areas_mm2"][loop], r["id"]),
    )
    excluded = [r for r in data["rows"] if r["exclusions"]]
    s = [
        f'<section data-panel><div class="row"><h2>{esc(title)}</h2><b>パレート最適 {len(front)} 案 ／ 比較対象 {len(rows)} 案</b></div>'
    ]
    if rows:
        active = next(i for i, r in enumerate(rows) if r["id"] == front[-1])
        s.append(
            '<div class="sub">● パレート最適　 × 他の案が優位　　点または候補名を選ぶと閉路を表示します。</div>'
        )
        s.append(
            '<div class="grid">'
            + plot(rows, loop, front, active)
            + '<div class="preview">'
        )
        loops = [next(g for g in r["loops"] if g["id"] == loop) for r in rows]
        xx, yy = zip(*(p for g in loops for p in g["closed_xy_mm"]))
        w, h = max(xx) - min(xx), max(yy) - min(yy)
        pad = max(w, h) * 0.055
        view = f"{min(xx) - pad} {min(yy) - pad} {w + 2 * pad} {h + 2 * pad}"

        def path(coords):
            return " ".join(f"{x},{y}" for x, y in coords)

        s.append("<small>選択した候補　｜　閉路の平面図</small>")
        for i, (r, g) in enumerate(zip(rows, loops)):
            s.append(
                f'<figure style="margin:0" data-i="{i}" {"" if i == active else "hidden"}><div>{esc(r["id"])}</div><b>{round(r["outside_mm"], 6):.3f} mm　{fmt(g["area_mm2"])} mm²</b><svg viewBox="{view}" aria-label="端子中心間の閉路"><polygon points="{path(g["closed_xy_mm"])}" fill="#cee6f4" stroke="#293746" stroke-width="{pad * 0.16}" stroke-dasharray="{pad * 0.35} {pad * 0.22}"/>'
            )
            for leg in g["legs"]:
                s.append(
                    f'<polyline points="{path(leg["xy_mm"])}" fill="none" stroke="#14587e" stroke-linejoin="round" stroke-width="{pad * 0.34}"/>'
                )
                for x, y in (leg["xy_mm"][0], leg["xy_mm"][-1]):
                    s.append(
                        f'<circle cx="{x}" cy="{y}" r="{pad * 0.28}" fill="#ac4702"/>'
                    )
            s.append("</svg></figure>")
        s.append(
            "<small>実線は配線、破線は部品の端子間を結ぶ仮想線です。</small></div></div>"
        )
        s.append(
            f'<div class="bar"><label>配線長の上限　<output></output></label><input aria-label="配線長の上限" type="range" min="0" max="{len(set(round(r["outside_mm"], 6) for r in rows if r["id"] in front)) - 1}" value="{len(front) - 1}"><span class="best"></span></div>'
        )
        s.append(
            '<div class="scroller"><table><thead><tr><th>候補</th><th>配線長 (mm)</th><th>面積 (mm²)</th><th>最短案との差 (mm)</th><th>判定</th></tr></thead><tbody>'
        )
        for i, r in enumerate(rows):
            x = round(r["outside_mm"], 6)
            y = r["areas_mm2"][loop]
            yes = r["id"] in front
            state = (
                "<b>パレート最適</b>"
                if yes
                else f"他の {len(by['dominated_by'][r['id']])} 案が優位"
            )
            s.append(
                f'<tr data-i="{i}" data-front="{int(yes)}" data-x="{x}" data-y="{fmt(y)}"><td><button data-i="{i}">{esc(r["id"])}</button></td><td>{x:.6f}</td><td>{fmt(y)}</td><td>{x - round(rows[0]["outside_mm"], 6):+.6f}</td><td>{state}</td></tr>'
            )
        s.append("</tbody></table></div>")
        if len(rows) > len(front):
            s.append("<details><summary>各候補より優位な案</summary>")
            for name, others in by["dominated_by"].items():
                if others:
                    s.append(f"<p>{esc(name)} より優位　{esc('、'.join(others))}</p>")
            s.append("</details>")
    else:
        s.append("<p>比較できる候補がありません。</p>")
    reasons = {
        "rejected": "既存検査で棄却",
        "drc": "DRC 記録の不整合",
        "area_limit": "面積上限を超過",
        "unresolved": "面積を確定できない",
        "comparison_only": "PFR 参考候補",
    }
    for r in excluded:
        why = "、".join(reasons[k] for k in r["exclusions"])
        detail = " / ".join(
            [*r["violations"], *(g["reason"] for g in r["loops"] if "reason" in g)]
        )
        s.append(
            f'<p class="note">比較対象外　{esc(r["id"])}　{why}　{esc(detail)}</p>'
        )
    if len(data["loops"]) > 1:
        s.append(
            '<p class="note">配線長と全ループ面積を同時に比較したときのパレート最適案　'
            + esc("、".join(data["joint"]["front"]) or "なし")
            + "</p>"
        )
    return "".join(s) + "</section>"


def joint_table(data):
    rows = {r["id"]: r for r in data["rows"]}
    parts = [
        "<section><h2>全ループを同時に比較した非支配点</h2>",
        "<p>下の散布図ではループごとに判定するため、この表の候補が個別の図では支配されることがあります。</p>",
        '<div class="scroller"><table><thead><tr><th>候補</th><th>パッド外配線長 (mm)</th>',
    ]
    parts.extend(f"<th>{esc(k)} (mm²)</th>" for k in data["loops"])
    parts.append("</tr></thead><tbody>")
    for name in data["joint"]["front"]:
        row = rows[name]
        parts.append(
            f"<tr><td>{esc(name)}</td><td>{round(row['outside_mm'], 6):.6f}</td>"
        )
        parts.extend(f"<td>{fmt(row['areas_mm2'][k])}</td>" for k in data["loops"])
        parts.append("</tr>")
    return "".join(parts) + "</tbody></table></div></section>"


def render(groups, example=False):
    parts = [
        '<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>KouRoute | 配線長と転流ループ面積</title><style>',
        CSS,
        "</style><main><header>KouRoute　/　配線候補の比較</header><h1>配線長と転流ループ面積</h1><p>配線長と面積をともに小さくすることを目標に、候補を比較します。両方の値がその候補以下で、少なくとも一方が小さい別の案がなければ、その候補はパレート最適です。</p>",
    ]
    if example:
        parts.append(
            "<p>直線の帰路を基準に、内側への迂回量を 1 mm ずつ増やしました。外側への迂回案も含め、回路ごとに比較しています。<br><small>straight は直線、in_数字 は内側への迂回量（mm）、inward は最大の内側迂回、outward は外側迂回です。</small></p>"
        )
    for g in groups:
        if len(g["loops"]) > 1 and g["joint"]["front"]:
            parts.append(joint_table(g))
        for k in g["loops"]:
            title = (
                {"buck": "同期降圧 DC-DC コンバータ", "esc": "ESC の U 相"}.get(k, k)
                if example
                else k
            )
            parts.append(panel(g, k, title))
    parts.append(
        "<footer><p>上限スライダーは、最小面積が変わる配線長を順に示します。点または表からは上限を超えた案も表示できます。表と散布図には比較対象をすべて残しています。破線で結んだ点と点の間に実現可能な配線があるとは限りません。</p><p>配線長は全ネットの同一ネットパッド外の中心線長で、比較時に小数点以下6桁に丸めます。判定は入力した候補集合に限ります。同じ評価値の候補はすべて残します。面積は単層の幾何学的な指標で、電磁界、寄生インダクタンス、放射ノイズの予測値を含みません。</p></footer></main><script>"
        + JS
        + "</script></html>"
    )
    return "".join(parts)
