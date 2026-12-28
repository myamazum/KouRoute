"""Self-contained, script-free review of a run. Never used for scoring."""
import base64
from html import escape

from .board import Board
from .render import render

LABELS = {"krt": "KRT 配線", "krt_rails": "KRT 電源幅補正", "krt_smooth": "KRT 整形",
          "pfr": "PFR 配線", "pfr_smooth": "PFR ＋ KRT 整形", "audit": "既存基板", "review": "編集後の基板"}
STATUS = {"accepted": "採用案あり", "checked": "検査合格", "prepared": "配線準備完了", "failed": "処理中止",
          "no_accepted_krt": "採用可能なKRT案なし", "rejected": "検査不合格"}
STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f3f6f8;color:#162d43;font:15px/1.65 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:32px 18px}header,section,details{background:white;padding:18px 24px;
border:1px solid #d5dfe6;border-radius:8px;margin:0 0 16px}header{border-top:5px solid #156378}
h1{font-size:1.6rem;line-height:1.4;margin:.3em 0;overflow-wrap:anywhere}h2,summary{font-size:1.15rem;
margin:0;font-weight:700}h3{font-size:1rem;margin:1em 0 .4em}summary{cursor:pointer}
p{margin:.5em 0;color:#405468}small{font-size:.87rem;letter-spacing:.05em}b{color:#075b71}
.problem{color:#883b0e;background:#fff3df;padding:7px 12px;overflow-wrap:anywhere}
.scroll{overflow:auto}table{width:100%;font-variant-numeric:tabular-nums;border-collapse:collapse;font-size:14px;
white-space:nowrap;margin:.6em 0}th,td{padding:7px 11px;border-bottom:1px solid #dbe5ea;text-align:right}
th{background:#eff4f7}th:first-child,td:first-child{text-align:left}
.pick{background:#e0f2f6;font-weight:700}img{width:100%;height:auto}code{overflow-wrap:anywhere}
@media(max-width:600px){main{padding:12px 7px}header,section,details{padding:13px}h1{font-size:1.2rem}}
@media print{body{background:white}main{padding:0}.scroll{overflow:visible}th,td{font-size:9px;padding:4px}
section,details{break-inside:avoid}img{max-height:65vh}}
"""


def text(x):
    return "—" if x is None else escape(str(x))


def number(x, digits=4):
    return None if x is None else f"{x:.{digits}f}"


def table(headers, rows, selected=None):
    head = "".join(f'<th scope="col">{text(x)}</th>' for x in headers)
    lines = []
    for row in rows:
        cells = "".join(f"<td>{text(x)}</td>" for x in row)
        mark = ' class="pick"' if selected is not None and row[0] == selected else ""
        lines.append(f"<tr{mark}>{cells}</tr>")
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(lines)}</tbody></table></div>'


def measurements(metrics, policy):
    parts = []
    for rule, ref in zip(policy.get("reference", []), metrics["reference"]):
        if ref is None:
            continue
        parts.append(f'<h3>基準面　{text(rule["layer"])} → {text(rule["plane"])}　{text(rule["net"])}</h3>')
        rows = []
        for name, info in ref["by_net"].items():
            plane = info.get("plane", {})
            limit = plane.get("limiting") or {}
            available = limit.get("available_mm", plane.get("min_margin_mm"))
            required = limit.get("required_mm", rule.get("margin_mm"))
            xy = limit.get("xy_mm", plane.get("closest_xy_mm"))
            slack = available - required if available is not None and required is not None else None
            if plane.get("uncovered_mm", 0) > 1e-9:
                slack = None
            rows.append([name, number(info["percent"], 3), info["vias"], number(available, 5),
                         number(required, 5), number(slack, 5), number(plane.get("margin_violation_mm"), 5),
                         ", ".join(number(q, 5) for q in xy[0]) if xy else None])
        parts.append(table(["ネット", "被覆率 %", "ビア", "境界距離", "必要距離", "余裕", "不足区間長", "中心座標 X, Y"], rows))
        parts.append("<p>被覆率は配線中心線の長さで算出。距離は基準面上で余裕が最小の区間を示します。"
                     "余裕が負の場合、その区間は指定した距離を満たしていません。</p>")
    if metrics["separation_mm"]:
        rows = [[", ".join(r["a"]), ", ".join(r["b"]), v["layer"], number(v["min_mm"]), number(r["min"])]
                for r, v in zip(policy["separation_mm"], metrics["separation_mm"])]
        parts += ["<h3>同一層の銅箔間隔</h3>", table(["ネット群 A", "ネット群 B", "層", "最小間隔", "下限"], rows)]
    if "via_pad_gap_mm" in policy:
        parts.append("<p>ビアと表面実装パッドの最小間隔　"
                     f'{text(number(metrics["via_pad_gap_mm"]))} mm　下限 {text(policy["via_pad_gap_mm"])} mm</p>')
    rows = [[n, v["tracks"], v["vias"], number(v["length_mm"]), number(metrics["outside_by_net_mm"].get(n, 0)),
             number(v["min_width_mm"]), number(policy.get("widths_mm", {}).get(n))]
            for n, v in metrics["net_stats"].items()]
    parts += ["<h3>ネット別配線</h3>", table(["ネット", "配線数", "ビア", "全長", "パッド外長", "最小幅", "幅の下限"], rows)]
    return "".join(parts)


def save(root, result, cfg):
    """Use only this run's in-memory record and the corresponding board copy."""
    chosen = result["selected"]
    board = text(result["board"])
    title = STATUS[result["status"]]
    policy = cfg["audit"] if cfg else {}
    parts = ['<!doctype html><html lang="ja"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             f'<title>{board} ｜ 配線検査</title><style>{STYLE}</style><main><header>',
             f'<small>KouRoute　/　配線検査　　KiCad {text(result.get("kicad"))}</small>',
             f'<h1>{board}</h1><b>{title}</b>']
    if chosen:
        parts.append(f'　{text(LABELS[chosen])}　<code>selected/{board}</code>')
    if "error" in result:
        parts.append(f'<p class="problem">{text(result["error"])}</p>')
    if "erc" in result:
        c = result["erc"]
        parts.append(f'<p>ERC　{c["sheets"]} シート　エラー {c["errors"]} 件　警告 {c["warnings"]} 件　除外 {c["exclusions"]} 件</p>')
    elif not result["with_schematic"]:
        parts.append("<p>回路図との照合とERCは未実施です。</p>")
    else:
        parts.append("<p>回路図の検査は完了していません。</p>")
    if "before" in result:
        c = result["before"]
        parts.append(f'<p>入力基板　未接続 {c["unconnected"]} 件　DRCエラー {c["routing_errors"] + c["other_errors"]} 件'
                     f'　警告 {c["warnings"]} 件　回路図との不一致 {text(c.get("parity"))}　除外 {c["excluded"]} 件</p>')
    parts.append("</header>")
    rows, details = [], []
    for s in result["stages"]:
        name = s["name"]
        focus = name == chosen or name in ("review", "audit")
        label = LABELS[name]
        m, counts = s.get("metrics"), s.get("drc", {})
        fields = [counts.get(key) for key in ("unconnected", "routing_errors", "other_errors", "warnings", "parity")]
        values = [m["vias"], number(m["total_mm"], 2), number(m["outside_mm"], 2)] if m else [None] * 3
        status = "採用" if name == chosen else "合格" if s["accepted"] else "不合格"
        rows.append([label, status, *fields, *values])
        opened = " open" if focus or (not chosen and not s["accepted"]) else ""
        details.append(f'<details{opened}><summary>{label}　{status}</summary>')
        details.extend(f'<p class="problem">{text(v)}</p>' for v in s["violations"])
        if m:
            details.append(measurements(m, policy))
        details.append("</details>")
    if rows:
        parts.append('<section><h2>検査結果</h2>')
        parts.append(table(["対象", "判定", "未接続", "配線エラー", "他エラー", "警告", "不一致", "ビア", "全長", "パッド外長"],
                           rows, LABELS.get(chosen)))
        if len(rows) > 1:
            parts.append("<p>KRTはKiCadRoutingTools、PFRはKouRoute内蔵の配線エンジンです。"
                         "合格したKRT案を警告数、ビア数、パッド外の配線長、配線数の順で比較します。</p>")
        parts.append("<p>長さ・座標の単位は mm。全長には既設配線とパッド内の配線を含め、ビアの垂直長は含めません。"
                     "「—」は未検査または該当なしを示します。</p></section>")
        parts.extend(details)
    if chosen or result["status"] in ("checked", "rejected"):
        folder = "selected" if chosen else "start" if result["operation"] == "audit" else "review"
        pcb = root / folder / result["board"]
        svg = root / "board.svg"
        render(Board(str(pcb)), svg)
        data = base64.b64encode(svg.read_bytes()).decode("ascii")
        parts.append('<details open><summary>銅箔層の配置</summary>'
                     f'<img alt="各銅箔層の配線図" src="data:image/svg+xml;base64,{data}"></details>')
    parts.append("<p>配線形状と指定した規則の検査結果です。ノイズ、インピーダンス、許容電流は別途確認してください。</p>"
                 "</main></html>")
    (root / "report.html").write_text("\n".join(parts), encoding="utf-8")
