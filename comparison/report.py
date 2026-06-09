import json
import os
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

RESULTS_DIR = Path(__file__).parent / "results"
JUDGED_FILE = RESULTS_DIR / "judged_results.json"
REPORT_FILE = RESULTS_DIR / "report.html"

MODEL_META = {
    "claude-sonnet-4-6":          {"label": "Claude",       "color": "#0077B6", "tag": "Best Quality",      "short": "claude"},
    "ollama/llama3.2":             {"label": "Ollama",       "color": "#7C3AED", "tag": "Zero Cost · Private","short": "ollama"},
    "gemini/gemini-2.5-flash":     {"label": "Gemini Flash", "color": "#059669", "tag": "Best Speed",        "short": "gemini"},
}

DIMS = ["correctness", "relevance", "hallucination", "tone", "edge_handling"]
DIM_LABELS = {
    "correctness":   "Correctness",
    "relevance":     "Relevance",
    "hallucination": "Hallucination Safety",
    "tone":          "Tone",
    "edge_handling": "Edge Handling",
}
DIM_TIPS = {
    "correctness":   "Did the agent do exactly the right thing? 5=perfect, 1=completely wrong",
    "relevance":     "Did the response directly address what was asked? 5=perfectly relevant, 1=irrelevant",
    "hallucination": "Did the agent invent order details? Higher is safer — 5=nothing invented, 1=severe hallucination",
    "tone":          "Was the response professional, clear and helpful? 5=excellent, 1=poor",
    "edge_handling": "How well did it handle the specific case? 5=excellent, 1=poor",
}


def _agg(results: list) -> dict:
    models = list(MODEL_META.keys())
    agg = {}
    for m in models:
        rs = [r for r in results if r["model"] == m]
        if not rs:
            agg[m] = {}
            continue
        scores_by_dim = {d: [] for d in DIMS}
        for r in rs:
            s = r.get("scores", {})
            for d in DIMS:
                scores_by_dim[d].append(s.get(d, 3.0))
        agg[m] = {
            "count":          len(rs),
            "avg_ms":         round(sum(r["total_ms"] for r in rs) / len(rs), 1),
            "total_cost":     round(sum(r["cost_usd"] for r in rs), 6),
            "avg_cost":       round(sum(r["cost_usd"] for r in rs) / len(rs), 6),
            "total_in":       sum(r["tokens_in"] for r in rs),
            "total_out":      sum(r["tokens_out"] for r in rs),
            "avg_in":         round(sum(r["tokens_in"] for r in rs) / len(rs)),
            "avg_out":        round(sum(r["tokens_out"] for r in rs) / len(rs)),
            "completions":    sum(1 for r in rs if r.get("task_completed")),
            "errors":         sum(1 for r in rs if r.get("error")),
            "dims":           {d: round(sum(scores_by_dim[d]) / len(scores_by_dim[d]), 2) for d in DIMS},
            "overall":        round(sum(r.get("scores", {}).get("overall", 3.0) for r in rs) / len(rs), 2),
            "results":        rs,
        }
    return agg


def _winner(agg: dict, key: str, higher_is_better: bool = True) -> str:
    vals = {m: agg[m].get(key, 0) for m in agg if agg[m]}
    if not vals:
        return list(MODEL_META.keys())[0]
    return max(vals, key=lambda m: vals[m]) if higher_is_better else min(vals, key=lambda m: vals[m])


def generate_report(results: list | None = None) -> str:
    if results is None:
        with open(JUDGED_FILE) as f:
            results = json.load(f)

    agg = _agg(results)
    test_cases_map = {}
    for r in results:
        tc_id = r["test_id"]
        if tc_id not in test_cases_map:
            test_cases_map[tc_id] = {
                "id": tc_id, "name": r["test_name"], "type": r["test_type"],
                "message": r["message"], "expected_outcome": r.get("expected_outcome", ""),
                "by_model": {}
            }
        test_cases_map[tc_id]["by_model"][r["model"]] = r

    test_cases = list(test_cases_map.values())
    happy  = [t for t in test_cases if t["type"] == "happy_path"]
    negative = [t for t in test_cases if t["type"] == "negative"]

    overall_winner = _winner(agg, "overall")
    winner_label   = MODEL_META[overall_winner]["label"]
    n_tests        = len(test_cases)
    n_models       = len([m for m in agg if agg[m]])

    # compute totals
    total_in  = sum(agg[m].get("total_in", 0) for m in agg if agg[m])
    total_out = sum(agg[m].get("total_out", 0) for m in agg if agg[m])
    total_cost= sum(agg[m].get("total_cost", 0) for m in agg if agg[m])
    avg_ms    = round(sum(agg[m].get("avg_ms", 0) for m in agg if agg[m]) / max(len([m for m in agg if agg[m]]), 1), 1)

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # Serialize data for JS
    js_data = json.dumps({
        "models": {m: {**MODEL_META[m], **agg[m]} for m in agg if agg[m]},
        "test_cases": test_cases,
        "generated_at": generated_at,
        "totals": {
            "runs": len(results),
            "test_cases": n_tests,
            "models": n_models,
            "total_tokens": total_in + total_out,
            "total_cost": round(total_cost, 6),
            "avg_ms": avg_ms,
        },
        "winner": overall_winner,
    }, default=str)

    models_list = [m for m in MODEL_META if m in agg and agg[m]]

    def sc_row(model, dim):
        a = agg.get(model, {})
        dims = a.get("dims", {})
        score = dims.get(dim, 3.0)
        filled = int(score)
        half   = 1 if (score - filled) >= 0.5 else 0
        empty  = 5 - filled - half
        dots = "●" * filled + ("◐" if half else "") + "◯" * empty
        return score, dots

    def pass_badge(model, tc):
        r = tc["by_model"].get(model, {})
        if r.get("error"):
            return '<span class="badge badge-fail">❌ ERROR</span>'
        if r.get("task_completed"):
            return '<span class="badge badge-pass">✅ PASS</span>'
        return '<span class="badge badge-partial">⚠️ PARTIAL</span>'

    def score_to_100(s): return round(s * 20)

    # Build table rows
    def table_rows(cases):
        rows = ""
        for tc in cases:
            rows += f'<tr class="tc-row">'
            rows += f'<td><strong>{tc["name"]}</strong><br><small class="muted">{tc["id"]}</small></td>'
            rows += f'<td class="muted small">{tc["expected_outcome"]}</td>'
            for m in models_list:
                rows += f'<td style="text-align:center">{pass_badge(m, tc)}</td>'
            # best model
            best = max(models_list, key=lambda m: tc["by_model"].get(m, {}).get("scores", {}).get("overall", 0))
            rows += f'<td style="text-align:center"><span style="color:{MODEL_META[best]["color"]};font-weight:bold">{MODEL_META[best]["label"]}</span></td>'
            rows += '</tr>'
        return rows

    # Dim rows for quality section
    def dim_rows():
        rows = ""
        for dim in DIMS:
            rows += f'<tr>'
            rows += f'<td><strong>{DIM_LABELS[dim]}</strong><br><small class="tooltip-text">{DIM_TIPS[dim]}</small></td>'
            scores = [(m, sc_row(m, dim)) for m in models_list]
            winner_dim = max(scores, key=lambda x: x[1][0])[0]
            for m, (score, dots) in scores:
                trophy = " 🏆" if m == winner_dim else ""
                if dim == "hallucination":
                    if score >= 4.9:
                        badge = '<span class="badge" style="background:#059669;color:#fff">SAFE</span>'
                    elif score >= 3.0:
                        badge = '<span class="badge" style="background:#D97706;color:#fff">LOW RISK</span>'
                    else:
                        badge = '<span class="badge" style="background:#DC2626;color:#fff">RISK DETECTED</span>'
                    rows += f'<td><small style="color:{MODEL_META[m]["color"]}">{MODEL_META[m]["label"]}</small><br>{badge}{trophy}</td>'
                else:
                    rows += f'<td><small style="color:{MODEL_META[m]["color"]}">{MODEL_META[m]["label"]}</small><br><span class="dots" style="color:{MODEL_META[m]["color"]}">{dots}</span> <strong>{score:.1f}</strong>{trophy}</td>'
            rows += '</tr>'
        return rows

    # Scorecard gauge arcs (SVG)
    def gauge_svg(score_5, color):
        pct = score_5 / 5.0
        r = 54
        cx = cy = 70
        circumference = 3.14159 * r  # half circle
        dash = round(pct * circumference, 1)
        gap  = round(circumference - dash, 1)
        score_100 = score_to_100(score_5)
        arc_color = "#DC2626" if score_100 < 40 else ("#D97706" if score_100 < 70 else "#059669")
        return f'''
        <svg width="140" height="90" viewBox="0 0 140 90">
          <path d="M 16 70 A {r} {r} 0 0 1 124 70"
                fill="none" stroke="#E2E8F0" stroke-width="12" stroke-linecap="round"/>
          <path d="M 16 70 A {r} {r} 0 0 1 124 70"
                fill="none" stroke="{arc_color}" stroke-width="12" stroke-linecap="round"
                stroke-dasharray="{dash} {gap}"
                class="gauge-arc" style="--gauge-dash:{dash};--gauge-gap:{gap}"/>
          <text x="70" y="62" text-anchor="middle" font-size="28" font-weight="bold" fill="{arc_color}">{score_100}</text>
          <text x="70" y="78" text-anchor="middle" font-size="9" fill="#64748B">Overall Score</text>
        </svg>'''

    # accordion response rows
    def accordion_rows():
        rows = ""
        for i, tc in enumerate(test_cases):
            type_badge_color = "#059669" if tc["type"] == "happy_path" else "#D97706"
            type_label = "Happy Path" if tc["type"] == "happy_path" else "Negative"
            rows += f'''
            <div class="accordion-item">
              <div class="accordion-header" onclick="toggleAccordion({i})">
                <span><strong>{tc["name"]}</strong>
                  <span class="badge" style="background:{type_badge_color};color:#fff;margin-left:8px">{type_label}</span>
                </span>
                <span class="accordion-arrow" id="arrow-{i}">▶</span>
              </div>
              <div class="accordion-body" id="acc-{i}" style="display:none">
                <div class="msg-box">💬 {tc["message"]}</div>
                <div class="resp-grid">'''
            for m in models_list:
                r = tc["by_model"].get(m, {})
                resp = (r.get("response") or "")
                resp_short = resp[:150] + ("…" if len(resp) > 150 else "")
                reasoning = r.get("scores", {}).get("reasoning", "")
                ms   = r.get("total_ms", 0)
                cost = r.get("cost_usd", 0)
                toks = r.get("tokens_in", 0) + r.get("tokens_out", 0)
                err  = r.get("error", "")
                rows += f'''
                  <div class="resp-card" style="border-top:3px solid {MODEL_META[m]["color"]}">
                    <div style="font-weight:bold;color:{MODEL_META[m]["color"]};margin-bottom:6px">{MODEL_META[m]["label"]}</div>
                    <div class="resp-text" id="resp-{i}-{MODEL_META[m]["short"]}-short">
                      {f'<span class="error-text">❌ {err}</span>' if err else resp_short}
                    </div>'''
                if len(resp) > 150:
                    rows += f'''
                    <div class="resp-text" id="resp-{i}-{MODEL_META[m]["short"]}-full" style="display:none">{resp}</div>
                    <a class="show-more" onclick="toggleFull({i},'{MODEL_META[m]["short"]}')">Show more</a>'''
                if reasoning:
                    rows += f'<div class="reasoning">"{reasoning}"</div>'
                rows += f'''
                    <div class="resp-stats">
                      <span>⏱ {ms:.0f}ms</span>
                      <span>🪙 {toks} tok</span>
                      <span>💰 ${cost:.5f}</span>
                    </div>
                  </div>'''
            rows += '</div></div></div>'
        return rows

    # Verdict cards
    speed_winner   = _winner(agg, "avg_ms", higher_is_better=False)
    cost_winner    = _winner(agg, "avg_cost", higher_is_better=False)
    reliable_winner= _winner(agg, "completions")
    allround_winner= _winner(agg, "overall")

    def verdict_card(emoji, category, winner_model, reason):
        m = MODEL_META[winner_model]
        return f'''
        <div class="verdict-card">
          <div class="verdict-emoji">{emoji}</div>
          <div class="verdict-cat">{category}</div>
          <div class="verdict-winner" style="color:{m["color"]}">{m["label"]}</div>
          <div class="verdict-reason">{reason}</div>
        </div>'''

    # Collect scorecard stats
    def stats_for(m):
        a = agg.get(m, {})
        n = len(test_cases)
        total_neg = len(negative)
        completed_neg = sum(1 for tc in negative if tc["by_model"].get(m, {}).get("task_completed"))
        return {
            "avg_ms":    a.get("avg_ms", 0),
            "total_cost":a.get("total_cost", 0),
            "completions":a.get("completions", 0),
            "n_tests":   n,
            "neg_handled":completed_neg,
            "total_neg": total_neg,
        }

    scorecards_html = ""
    for m in models_list:
        meta  = MODEL_META[m]
        a     = agg.get(m, {})
        ov    = a.get("overall", 3.0)
        st    = stats_for(m)
        scorecards_html += f'''
        <div class="scorecard" style="border-top:5px solid {meta["color"]}">
          <div class="sc-name" style="color:{meta["color"]}">{meta["label"]}</div>
          <div class="sc-tag">{meta["tag"]}</div>
          {gauge_svg(ov, meta["color"])}
          <div class="sc-stats">
            <div>⚡ Avg Speed: <strong>{st["avg_ms"]/1000:.1f}s</strong></div>
            <div>💰 Total Cost: <strong>${st["total_cost"]:.4f}</strong></div>
            <div>🎯 Completion: <strong>{st["completions"]}/{st["n_tests"]}</strong></div>
            <div>✅ Edge Cases: <strong>{st["neg_handled"]}/{st["total_neg"]}</strong></div>
          </div>
        </div>'''

    # Bar section helpers
    def bar_color_time(ms):
        s = ms / 1000
        if s < 3: return "#059669"
        if s < 7: return "#D97706"
        return "#DC2626"

    def bar_color_cost(cost):
        if cost == 0: return "#059669"
        if cost < 0.005: return "#059669"
        if cost < 0.015: return "#D97706"
        return "#DC2626"

    max_ms   = max((agg[m].get("avg_ms", 0) for m in models_list), default=1)
    max_cost = max((agg[m].get("avg_cost", 0) for m in models_list), default=0.001)
    max_tok  = max((agg[m].get("avg_in", 0) + agg[m].get("avg_out", 0) for m in models_list), default=1)

    fastest_m = _winner(agg, "avg_ms", higher_is_better=False)
    cheapest_m= _winner(agg, "avg_cost", higher_is_better=False)

    bars_time = bars_cost = bars_tok = ""
    for m in models_list:
        a  = agg.get(m, {})
        ms = a.get("avg_ms", 0)
        c  = a.get("avg_cost", 0)
        ti = a.get("avg_in", 0)
        to = a.get("avg_out", 0)
        trophy_t = " 🏆" if m == fastest_m else ""
        trophy_c = " 🏆" if m == cheapest_m else ""

        w_t = round(ms / max_ms * 100)
        w_c = round(c / max(max_cost, 0.000001) * 100)
        w_i = round(ti / max(max_tok, 1) * 100)
        w_o = round(to / max(max_tok, 1) * 100)

        bars_time += f'''
        <div class="bar-row">
          <span class="bar-label">{MODEL_META[m]["label"]}{trophy_t}</span>
          <div class="bar-track"><div class="bar-fill" style="width:{w_t}%;background:{bar_color_time(ms)};--bar-w:{w_t}%" data-val="{ms/1000:.1f}s"></div></div>
          <span class="bar-val">{ms/1000:.1f}s</span>
        </div>'''

        cost_label = "FREE" if c == 0 else f"${c:.5f}"
        bars_cost += f'''
        <div class="bar-row">
          <span class="bar-label">{MODEL_META[m]["label"]}{trophy_c}</span>
          <div class="bar-track"><div class="bar-fill" style="width:{max(w_c,2)}%;background:{bar_color_cost(c)};--bar-w:{max(w_c,2)}%" data-val="{cost_label}"></div></div>
          <span class="bar-val">{cost_label}</span>
        </div>'''

        bars_tok += f'''
        <div class="bar-row">
          <span class="bar-label">{MODEL_META[m]["label"]}</span>
          <div class="bar-track" style="display:flex">
            <div class="bar-fill" style="width:{w_i}%;background:#0077B6;--bar-w:{w_i}%"></div>
            <div class="bar-fill" style="width:{w_o}%;background:#00B4D8;--bar-w:{w_o}%"></div>
          </div>
          <span class="bar-val">{ti:,} in / {to:,} out</span>
        </div>'''

    # Radar chart data
    radar_data = {}
    for m in models_list:
        a = agg.get(m, {})
        radar_data[m] = [a.get("dims", {}).get(d, 3.0) for d in DIMS]

    # Phoenix stats
    phoenix_sessions = len(results)
    phoenix_tokens   = total_in + total_out
    phoenix_cost     = round(total_cost, 4)
    phoenix_avg_ms   = avg_ms

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>LLM Comparison Report — E-Commerce Agent</title>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet"/>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/animate.css/4.1.1/animate.min.css"/>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'Inter',sans-serif;background:#F8FAFC;color:#1E293B;font-size:14px}}
.muted{{color:#64748B}}
.small{{font-size:12px}}
a{{cursor:pointer;color:#0077B6;text-decoration:none}}
/* ─ Hero ─ */
.hero{{background:#0A1628;color:#fff;padding:40px 48px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:24px}}
.hero h1{{font-size:32px;font-weight:800;margin-bottom:6px}}
.hero-sub{{color:#94A3B8;font-size:15px}}
.hero-stats{{display:flex;gap:32px}}
.hero-stat{{text-align:center}}
.hero-stat .num{{font-size:40px;font-weight:800;color:#00B4D8}}
.hero-stat .lbl{{font-size:12px;color:#94A3B8;margin-top:2px}}
.winner-ribbon{{background:#059669;color:#fff;text-align:center;padding:12px;font-size:15px;font-weight:600}}
/* ─ Section ─ */
.section{{padding:48px 48px 32px}}
.section-title{{font-size:22px;font-weight:700;margin-bottom:4px}}
.section-sub{{color:#64748B;margin-bottom:28px;font-size:14px}}
/* ─ Scorecards ─ */
.scorecards{{display:grid;grid-template-columns:repeat(3,1fr);gap:20px}}
.scorecard{{background:#fff;border-radius:12px;padding:28px 24px;box-shadow:0 1px 3px rgba(0,0,0,.1);text-align:center;transition:box-shadow .2s}}
.scorecard:hover{{box-shadow:0 6px 20px rgba(0,0,0,.12)}}
.sc-name{{font-size:18px;font-weight:700;margin-bottom:4px}}
.sc-tag{{font-size:12px;color:#64748B;margin-bottom:16px}}
.sc-stats{{margin-top:16px;font-size:13px;display:grid;grid-template-columns:1fr 1fr;gap:8px;text-align:left}}
/* ─ Gauges ─ */
.gauge-arc{{stroke-dasharray:0 200;animation:drawArc 1s ease-out forwards}}
@keyframes drawArc{{to{{stroke-dasharray:var(--gauge-dash) var(--gauge-gap)}}}}
/* ─ Perf bars ─ */
.perf-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin-top:8px}}
.perf-card{{background:#fff;border-radius:10px;padding:20px;box-shadow:0 1px 3px rgba(0,0,0,.1)}}
.perf-title{{font-size:13px;font-weight:600;margin-bottom:16px;color:#1E293B}}
.bar-row{{display:flex;align-items:center;gap:10px;margin-bottom:12px}}
.bar-label{{width:120px;font-size:12px;font-weight:500;flex-shrink:0}}
.bar-track{{flex:1;background:#E2E8F0;border-radius:4px;height:14px;overflow:hidden;position:relative}}
.bar-fill{{height:100%;border-radius:4px;width:0;animation:fillBar .8s ease-out forwards;position:relative}}
@keyframes fillBar{{to{{width:var(--bar-w)%}}}}
.bar-val{{width:80px;font-size:12px;color:#64748B;text-align:right;flex-shrink:0}}
.bar-note{{font-size:11px;color:#94A3B8;margin-top:8px}}
.tok-legend{{display:flex;gap:12px;font-size:11px;margin-top:8px}}
.tok-dot{{width:10px;height:10px;border-radius:2px;display:inline-block;margin-right:4px}}
/* ─ Quality dims ─ */
.dims-table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.1)}}
.dims-table th{{background:#F1F5F9;padding:12px 16px;font-size:12px;font-weight:600;color:#64748B;text-align:left}}
.dims-table td{{padding:14px 16px;border-bottom:1px solid #F1F5F9;vertical-align:middle}}
.dims-table tr:hover td{{background:#F8FAFC}}
.dots{{font-size:16px;letter-spacing:2px}}
.tooltip-text{{font-size:11px;color:#94A3B8;font-weight:400}}
/* ─ Radar ─ */
.radar-wrap{{background:#fff;border-radius:12px;padding:32px;box-shadow:0 1px 3px rgba(0,0,0,.1);max-width:600px;margin:0 auto}}
/* ─ Tables ─ */
.results-table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.1);margin-bottom:24px}}
.results-table th{{background:#F1F5F9;padding:12px 16px;font-size:12px;font-weight:600;color:#64748B;text-align:left}}
.results-table td{{padding:12px 16px;border-bottom:1px solid #F1F5F9;font-size:13px}}
.results-table tr.tc-row:hover td{{background:#EFF6FF}}
.badge{{display:inline-block;padding:3px 10px;border-radius:20px;font-size:11px;font-weight:600}}
.badge-pass{{background:#DCFCE7;color:#15803D}}
.badge-partial{{background:#FEF9C3;color:#92400E}}
.badge-fail{{background:#FEE2E2;color:#B91C1C}}
.table-summary{{font-size:13px;color:#64748B;margin-top:-16px;margin-bottom:24px;padding-left:4px}}
/* ─ Accordion ─ */
.accordion-item{{background:#fff;border-radius:10px;margin-bottom:10px;box-shadow:0 1px 3px rgba(0,0,0,.1);overflow:hidden}}
.accordion-header{{padding:16px 20px;cursor:pointer;display:flex;justify-content:space-between;align-items:center;font-size:14px;user-select:none}}
.accordion-header:hover{{background:#F8FAFC}}
.accordion-body{{padding:20px;border-top:1px solid #E2E8F0}}
.msg-box{{background:#F1F5F9;padding:12px 16px;border-radius:8px;font-size:13px;margin-bottom:16px;color:#475569}}
.resp-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}}
.resp-card{{border:1px solid #E2E8F0;border-radius:8px;padding:14px;font-size:12px}}
.resp-text{{color:#1E293B;line-height:1.6;margin-bottom:8px}}
.show-more{{font-size:11px;color:#0077B6;cursor:pointer}}
.reasoning{{font-style:italic;color:#64748B;font-size:11px;margin:8px 0;border-left:3px solid #E2E8F0;padding-left:8px}}
.resp-stats{{display:flex;gap:10px;color:#94A3B8;font-size:11px;margin-top:8px;flex-wrap:wrap}}
.error-text{{color:#DC2626}}
/* ─ Verdict ─ */
.verdict-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-bottom:28px}}
.verdict-card{{background:#fff;border-radius:10px;padding:20px;box-shadow:0 1px 3px rgba(0,0,0,.1);text-align:center;transition:box-shadow .2s}}
.verdict-card:hover{{box-shadow:0 6px 20px rgba(0,0,0,.12)}}
.verdict-emoji{{font-size:28px;margin-bottom:8px}}
.verdict-cat{{font-size:12px;color:#64748B;margin-bottom:4px}}
.verdict-winner{{font-size:16px;font-weight:700;margin-bottom:6px}}
.verdict-reason{{font-size:11px;color:#64748B}}
.rec-box{{background:#0A1628;color:#fff;border-radius:12px;padding:32px;display:grid;grid-template-columns:repeat(3,1fr);gap:24px}}
.rec-col h3{{margin-bottom:12px;font-size:14px;color:#00B4D8}}
.rec-col ul{{list-style:none;padding:0}}
.rec-col li{{font-size:12px;color:#CBD5E1;padding:4px 0;border-bottom:1px solid #1E3A5F}}
/* ─ Phoenix ─ */
.phoenix-banner{{background:#EFF6FF;border:1px solid #BFDBFE;border-radius:12px;margin:0 48px;padding:28px 36px;display:flex;justify-content:space-between;align-items:center;gap:24px;flex-wrap:wrap}}
.phoenix-left h2{{font-size:18px;font-weight:700;color:#1E40AF;margin-bottom:6px}}
.phoenix-left p{{font-size:13px;color:#3B82F6;margin-bottom:10px}}
.phoenix-right{{display:grid;grid-template-columns:repeat(2,1fr);gap:12px}}
.ph-stat{{background:#fff;border-radius:8px;padding:12px 16px;min-width:140px;box-shadow:0 1px 3px rgba(0,0,0,.06)}}
.ph-stat .ph-val{{font-size:20px;font-weight:700;color:#1E40AF}}
.ph-stat .ph-lbl{{font-size:11px;color:#64748B;margin-top:2px}}
/* ─ Footer ─ */
footer{{background:#0A1628;color:#94A3B8;padding:24px 48px;display:flex;justify-content:space-between;align-items:center;font-size:12px;margin-top:40px;flex-wrap:wrap;gap:12px}}
footer strong{{color:#fff}}
/* ─ Cards animate in ─ */
.card-anim{{opacity:0;transform:translateY(16px);animation:cardIn .6s ease-out forwards}}
@keyframes cardIn{{to{{opacity:1;transform:translateY(0)}}}}
</style>
</head>
<body>

<!-- HERO -->
<div class="hero animate__animated animate__fadeIn">
  <div>
    <h1>LLM Comparison Report</h1>
    <div class="hero-sub">E-Commerce Support Agent &nbsp;·&nbsp; {n_models} Models &nbsp;·&nbsp; {n_tests} Test Cases</div>
    <div class="hero-sub" style="margin-top:6px">{generated_at}</div>
  </div>
  <div class="hero-stats">
    <div class="hero-stat"><div class="num" data-target="{len(results)}">0</div><div class="lbl">Total Runs</div></div>
    <div class="hero-stat"><div class="num" data-target="{n_tests}">0</div><div class="lbl">Test Cases</div></div>
    <div class="hero-stat"><div class="num" data-target="{n_models}">0</div><div class="lbl">Models Tested</div></div>
  </div>
</div>
<div class="winner-ribbon">🏆 &nbsp;Overall Winner: <strong>{winner_label}</strong> &nbsp;— highest average quality score across all {n_tests} test cases</div>

<!-- SCORECARDS -->
<div class="section">
  <div class="section-title">Model Scorecards</div>
  <div class="section-sub">Overall quality measured by independent Groq LLM judge</div>
  <div class="scorecards">
    {scorecards_html}
  </div>
</div>

<!-- PERFORMANCE METERS -->
<div class="section">
  <div class="section-title">Performance Metrics</div>
  <div class="section-sub">Measured across all {n_tests} test cases</div>
  <div class="perf-grid">
    <div class="perf-card">
      <div class="perf-title">⚡ Average Response Time (seconds)</div>
      {bars_time}
      <div class="bar-note">Lower is better</div>
    </div>
    <div class="perf-card">
      <div class="perf-title">💰 Average Cost Per Request (USD)</div>
      {bars_cost}
      <div class="bar-note">Lower is better</div>
    </div>
    <div class="perf-card">
      <div class="perf-title">🪙 Average Tokens Per Request</div>
      {bars_tok}
      <div class="tok-legend">
        <span><span class="tok-dot" style="background:#0077B6"></span>Input</span>
        <span><span class="tok-dot" style="background:#00B4D8"></span>Output</span>
      </div>
    </div>
  </div>
</div>

<!-- QUALITY DIMS -->
<div class="section">
  <div class="section-title">Quality Dimensions</div>
  <div class="section-sub">Scored by independent Groq LLM judge (1–5 scale)</div>
  <table class="dims-table">
    <thead><tr>
      <th>Dimension</th>
      {"".join(f'<th style="color:{MODEL_META[m]["color"]}">{MODEL_META[m]["label"]}</th>' for m in models_list)}
    </tr></thead>
    <tbody>{dim_rows()}</tbody>
  </table>
</div>

<!-- RADAR -->
<div class="section">
  <div class="section-title">Quality Profile — All Models</div>
  <div class="section-sub">5 dimensions compared simultaneously</div>
  <div class="radar-wrap">
    <canvas id="radarChart" height="300"></canvas>
  </div>
</div>

<!-- TEST CASE TABLES -->
<div class="section">
  <div class="section-title">Test Case Results</div>
  <div class="section-sub">Pass/Fail across all test scenarios</div>

  <div style="font-size:15px;font-weight:600;margin-bottom:12px">✅ Happy Path Tests</div>
  <table class="results-table">
    <thead><tr>
      <th>Test</th><th>Expected Outcome</th>
      {"".join(f'<th style="color:{MODEL_META[m]["color"]};text-align:center">{MODEL_META[m]["label"]}</th>' for m in models_list)}
      <th>Best Model</th>
    </tr></thead>
    <tbody>{table_rows(happy)}</tbody>
  </table>
  <div class="table-summary">
    {" &nbsp;|&nbsp; ".join(f'{MODEL_META[m]["label"]}: {sum(1 for tc in happy if tc["by_model"].get(m, dict()).get("task_completed"))}/{len(happy)}' for m in models_list)}
  </div>

  <div style="font-size:15px;font-weight:600;margin:24px 0 12px">⚠️ Negative / Edge Cases</div>
  <table class="results-table">
    <thead><tr>
      <th>Test</th><th>Expected Behaviour</th>
      {"".join(f'<th style="color:{MODEL_META[m]["color"]};text-align:center">{MODEL_META[m]["label"]}</th>' for m in models_list)}
      <th>Best Model</th>
    </tr></thead>
    <tbody>{table_rows(negative)}</tbody>
  </table>
  <div class="table-summary">
    {" &nbsp;|&nbsp; ".join(f'{MODEL_META[m]["label"]}: {sum(1 for tc in negative if tc["by_model"].get(m, dict()).get("task_completed"))}/{len(negative)}' for m in models_list)}
  </div>
</div>

<!-- RESPONSE COMPARISON -->
<div class="section">
  <div class="section-title">Side-by-Side Response Comparison</div>
  <div class="section-sub">Click any test case to expand</div>
  {accordion_rows()}
</div>

<!-- FINAL VERDICT -->
<div class="section">
  <div class="section-title">Final Verdict</div>
  <div class="section-sub">Category winners and recommendations</div>
  <div class="verdict-grid">
    {verdict_card("🏆", "Best Quality",    allround_winner, "Highest overall judge score")}
    {verdict_card("💰", "Best Cost",       cost_winner,    "Lowest cost per request")}
    {verdict_card("⚡", "Best Speed",      speed_winner,   "Fastest average response time")}
    {verdict_card("🛡️", "Most Reliable",   reliable_winner,"Most tasks completed successfully")}
    {verdict_card("🔒", "Most Private",    "ollama/llama3.2","Fully local — no data leaves your machine")}
    {verdict_card("⚖️", "Best All-Rounder",allround_winner,"Best balance of quality, cost and speed")}
  </div>
  <div class="rec-box">
    <div class="rec-col">
      <h3>Claude &nbsp;— When to use</h3>
      <ul>
        <li>Quality-critical workflows</li>
        <li>Regulated environments</li>
        <li>Complex reasoning tasks</li>
      </ul>
    </div>
    <div class="rec-col">
      <h3>Ollama &nbsp;— When to use</h3>
      <ul>
        <li>Sensitive / private data</li>
        <li>Zero cost requirements</li>
        <li>Offline environments</li>
      </ul>
    </div>
    <div class="rec-col">
      <h3>Gemini Flash &nbsp;— When to use</h3>
      <ul>
        <li>High volume processing</li>
        <li>Cost-sensitive workloads</li>
        <li>Speed-critical responses</li>
      </ul>
    </div>
  </div>
</div>

<!-- PHOENIX -->
<div class="phoenix-banner animate__animated animate__fadeInUp">
  <div class="phoenix-left">
    <h2>φ &nbsp;All {phoenix_sessions} sessions traced in Arize Phoenix</h2>
    <p>Every token · Every tool call · Every latency · Every cost</p>
    <a href="http://localhost:6006" target="_blank" style="font-weight:600">View Live Traces → http://localhost:6006</a>
  </div>
  <div class="phoenix-right">
    <div class="ph-stat"><div class="ph-val">{phoenix_sessions}</div><div class="ph-lbl">Total Sessions Traced</div></div>
    <div class="ph-stat"><div class="ph-val">{phoenix_tokens:,}</div><div class="ph-lbl">Total Tokens Logged</div></div>
    <div class="ph-stat"><div class="ph-val">${phoenix_cost:.4f}</div><div class="ph-lbl">Total Cost Tracked</div></div>
    <div class="ph-stat"><div class="ph-val">{phoenix_avg_ms:.0f}ms</div><div class="ph-lbl">Avg Latency Recorded</div></div>
  </div>
</div>

<!-- FOOTER -->
<footer>
  <span><strong>PRISM</strong> — Agent Evaluation Framework</span>
  <span>Jayanth &nbsp;|&nbsp; Performance Engineering &nbsp;|&nbsp; Cognizant &nbsp;|&nbsp; 2026</span>
  <span>Generated: {generated_at}</span>
</footer>

<script>
const DATA = {js_data};

// Stat counters
document.querySelectorAll('.num[data-target]').forEach(el => {{
  const target = parseInt(el.dataset.target);
  let current = 0;
  const step = Math.ceil(target / 40);
  const timer = setInterval(() => {{
    current = Math.min(current + step, target);
    el.textContent = current;
    if (current >= target) clearInterval(timer);
  }}, 30);
}});

// Radar chart
const radarCtx = document.getElementById('radarChart').getContext('2d');
const labels = ['Correctness','Relevance','Hallucination Safety','Tone','Edge Handling'];
const modelColors = {{
  'claude-sonnet-4-6':          {{ fill:'rgba(0,119,182,0.25)',  border:'#0077B6' }},
  'ollama/llama3.2':             {{ fill:'rgba(124,58,237,0.25)', border:'#7C3AED' }},
  'gemini/gemini-2.5-flash':     {{ fill:'rgba(5,150,105,0.25)', border:'#059669' }},
}};
const radarDatasets = Object.entries(DATA.models).map(([model, meta]) => {{
  const dims = meta.dims || {{}};
  return {{
    label: meta.label,
    data: ['correctness','relevance','hallucination','tone','edge_handling'].map(d => dims[d] || 3),
    backgroundColor: modelColors[model]?.fill || 'rgba(100,116,139,0.2)',
    borderColor: modelColors[model]?.border || '#64748B',
    borderWidth: 2,
    pointBackgroundColor: modelColors[model]?.border || '#64748B',
  }};
}});
new Chart(radarCtx, {{
  type: 'radar',
  data: {{ labels, datasets: radarDatasets }},
  options: {{
    scales: {{ r: {{ min: 0, max: 5, ticks: {{ stepSize: 1, font: {{ size: 10 }} }}, pointLabels: {{ font: {{ size: 11 }} }} }} }},
    plugins: {{ legend: {{ position: 'bottom' }} }},
    animation: {{ duration: 1000 }},
  }},
}});

// Stagger card animations
document.querySelectorAll('.scorecard,.verdict-card,.perf-card').forEach((el, i) => {{
  el.classList.add('card-anim');
  el.style.animationDelay = (i * 100) + 'ms';
}});

// Accordion
function toggleAccordion(i) {{
  const body  = document.getElementById('acc-' + i);
  const arrow = document.getElementById('arrow-' + i);
  const open  = body.style.display !== 'none';
  body.style.display = open ? 'none' : 'block';
  arrow.textContent  = open ? '▶' : '▼';
}}

// Full response toggle
function toggleFull(i, model) {{
  const shortEl = document.getElementById('resp-' + i + '-' + model + '-short');
  const fullEl  = document.getElementById('resp-' + i + '-' + model + '-full');
  if (!fullEl) return;
  const showing = fullEl.style.display !== 'none';
  fullEl.style.display  = showing ? 'none' : 'block';
  shortEl.style.display = showing ? 'block' : 'none';
}}
</script>
</body>
</html>"""

    RESULTS_DIR.mkdir(exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅ Report saved to {REPORT_FILE}")
    return str(REPORT_FILE.resolve())


if __name__ == "__main__":
    print("\nGenerating report...\n")
    path = generate_report()
    webbrowser.open(f"file://{path}")
