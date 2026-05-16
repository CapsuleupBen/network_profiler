"""
Static HTML report generator — produces a self-contained, recruiter-friendly
report with Plotly charts and structured anomaly data.

Usage:
    python -m analysis.report_generator --run-id demo_burst
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import typer

app = typer.Typer(add_completion=False)

PROCESSED_DIR = Path("data/processed")
REPORTS_DIR = Path("data/reports")
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Chart builders — return Plotly HTML fragment (no full page, no CDN)
# ---------------------------------------------------------------------------

def _latency_over_time(df: pd.DataFrame) -> str:
    if df.empty or "ts" not in df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pd.to_datetime(df["ts"], unit="s", utc=True),
        y=df["latency_ms"],
        mode="lines", name="Latency (ms)",
        line=dict(color="#89b4fa", width=1),
    ))
    if "rolling_avg_latency" in df.columns:
        fig.add_trace(go.Scatter(
            x=pd.to_datetime(df["ts"], unit="s", utc=True),
            y=df["rolling_avg_latency"],
            mode="lines", name="5s Rolling Avg",
            line=dict(color="#f9e2af", width=2, dash="dash"),
        ))
    fig.update_layout(
        title="Request Latency Over Time",
        xaxis_title="Time (UTC)", yaxis_title="Latency (ms)",
        template="plotly_dark", height=320, margin=dict(t=40, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _throughput_chart(window_df: pd.DataFrame) -> str:
    if window_df.empty or "window_start" not in window_df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=pd.to_datetime(window_df["window_start"], unit="s", utc=True),
        y=window_df["throughput_rps"],
        name="Req/s", marker_color="#a6e3a1",
    ))
    fig.update_layout(
        title="Throughput per 5s Window",
        xaxis_title="Time", yaxis_title="Requests / sec",
        template="plotly_dark", height=280, margin=dict(t=40, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _error_rate_chart(window_df: pd.DataFrame) -> str:
    if window_df.empty or "error_rate" not in window_df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pd.to_datetime(window_df["window_start"], unit="s", utc=True),
        y=window_df["error_rate"] * 100,
        mode="lines+markers", name="Error Rate %",
        line=dict(color="#f38ba8", width=2),
        fill="tozeroy", fillcolor="rgba(243,139,168,0.12)",
    ))
    fig.update_layout(
        title="Error Rate Over Time",
        xaxis_title="Time", yaxis_title="Error Rate (%)",
        template="plotly_dark", height=250, margin=dict(t=40, b=30),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _latency_histogram(df: pd.DataFrame) -> str:
    if df.empty or "latency_ms" not in df.columns:
        return ""
    fig = px.histogram(
        df, x="latency_ms", nbins=60,
        title="Latency Distribution",
        template="plotly_dark",
        color_discrete_sequence=["#cba6f7"],
        labels={"latency_ms": "Latency (ms)"},
    )
    fig.update_layout(height=260, margin=dict(t=40, b=30))
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _client_bar(client_df: pd.DataFrame) -> str:
    if client_df.empty:
        return ""
    top = client_df.head(20)
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=top["client_id"], y=top["total_requests"],
        name="Total Requests", marker_color="#89b4fa",
    ))
    fig.add_trace(go.Bar(
        x=top["client_id"], y=top["error_count"],
        name="Errors", marker_color="#f38ba8",
    ))
    fig.update_layout(
        title="Top Clients — Requests vs Errors",
        xaxis_title="Client ID", yaxis_title="Count",
        barmode="overlay", template="plotly_dark",
        height=320, margin=dict(t=40, b=80),
        xaxis_tickangle=-45,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _severity_donut(anomaly_df: pd.DataFrame) -> str:
    if anomaly_df.empty or "severity" not in anomaly_df.columns:
        return ""
    counts = anomaly_df["severity"].value_counts()
    color_map = {"critical": "#f38ba8", "high": "#fab387", "medium": "#f9e2af", "low": "#a6e3a1"}
    fig = go.Figure(go.Pie(
        labels=counts.index.tolist(),
        values=counts.values.tolist(),
        hole=0.5,
        marker=dict(colors=[color_map.get(s, "#cdd6f4") for s in counts.index]),
    ))
    fig.update_layout(
        title="Anomaly Severity Breakdown",
        template="plotly_dark", height=260,
        margin=dict(t=40, b=10),
        showlegend=True,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


# ---------------------------------------------------------------------------
# Text summary generators
# ---------------------------------------------------------------------------

def _rule_based_summary(
    enriched_df: pd.DataFrame,
    window_df: pd.DataFrame,
    anomaly_df: pd.DataFrame,
    run_id: str,
) -> str:
    lines = [f"## Investigation Summary — run `{run_id}`\n"]

    if not enriched_df.empty:
        total  = len(enriched_df)
        avg_l  = enriched_df["latency_ms"].mean()
        p95_l  = enriched_df["latency_ms"].quantile(0.95)
        p99_l  = enriched_df["latency_ms"].quantile(0.99)
        err_r  = enriched_df.get("is_error", pd.Series([0])).mean()
        lines.append(
            f"- **{total}** requests processed with an average latency of "
            f"**{avg_l:.1f} ms** (P95={p95_l:.1f} ms, P99={p99_l:.1f} ms). "
            f"Overall error rate: **{err_r*100:.1f}%**."
        )

    if not window_df.empty and "throughput_rps" in window_df.columns:
        peak = window_df["throughput_rps"].max()
        avg  = window_df["throughput_rps"].mean()
        lines.append(
            f"- Peak throughput was **{peak:.1f} req/s** against a run average of "
            f"**{avg:.1f} req/s**. "
            + ("A significant spike-to-average ratio indicates bursty client behaviour."
               if peak > avg * 2 else "Throughput was relatively stable across the run.")
        )

    if not anomaly_df.empty:
        n_crit = int((anomaly_df["severity"] == "critical").sum())
        n_high = int((anomaly_df["severity"] == "high").sum())
        n_med  = int((anomaly_df["severity"] == "medium").sum())
        n_low  = int((anomaly_df["severity"] == "low").sum())
        types  = anomaly_df["anomaly_type"].value_counts().head(3)

        lines.append(
            f"- **{len(anomaly_df)}** anomalies flagged: "
            f"{n_crit} critical, {n_high} high, {n_med} medium, {n_low} low. "
            f"Dominant types: " + ", ".join(f"`{t}` ({c})" for t, c in types.items()) + "."
        )

        if n_crit > 0:
            lines.append(
                "- **Action required:** Critical anomalies indicate the server experienced "
                "conditions outside normal operating parameters. Review highlighted windows "
                "in the anomaly table below and cross-reference with client traffic patterns."
            )
    else:
        lines.append("- No anomalies were detected. Traffic appears within expected parameters.")

    lines.append(
        "\n**Recommendation:** Review client-level stats for outliers. "
        "Compare this run against a baseline normal-traffic report to quantify drift. "
        "Apply rate limiting and request validation to reduce error rate."
    )
    return "\n".join(lines)


async def _openai_summary(api_key: str, model: str, context: str) -> str:
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=api_key)
        resp = await client.chat.completions.create(
            model=model,
            messages=[{
                "role": "user",
                "content": (
                    "You are a senior network performance engineer analysing AI inference "
                    "traffic. Given the following profiling run summary, write a concise "
                    "investigation report (4-6 bullet points) identifying issues and "
                    "recommending concrete mitigations suitable for an engineering team.\n\n"
                    + context
                ),
            }],
            max_tokens=600,
            temperature=0.2,
        )
        return "## Investigation Summary (AI-Generated)\n\n" + resp.choices[0].message.content
    except Exception as exc:
        return f"## Investigation Summary\n\n*(OpenAI call failed: {exc})*"


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def _kpi(label: str, value: str, alert: bool = False, sub: str = "") -> str:
    cls = "kpi-value alert" if alert else "kpi-value"
    sub_html = f'<div class="kpi-sub">{sub}</div>' if sub else ""
    return (
        f'<div class="kpi">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="{cls}">{value}</div>'
        f'{sub_html}'
        f'</div>'
    )


def _anomaly_rows(anomaly_df: pd.DataFrame) -> str:
    if anomaly_df.empty:
        return '<tr><td colspan="6" class="empty-cell">No anomalies detected</td></tr>'
    rows = []
    for _, row in anomaly_df.head(150).iterrows():
        sev = str(row.get("severity", "low"))
        ts  = float(row.get("timestamp", 0))
        ts_str = pd.to_datetime(ts, unit="s", utc=True).strftime("%H:%M:%S") if ts else "--"
        rows.append(
            f'<tr>'
            f'<td><span class="badge badge-{sev}">{sev.upper()}</span></td>'
            f'<td class="mono">{row.get("anomaly_type", "")}</td>'
            f'<td>{ts_str}</td>'
            f'<td class="mono">{row.get("client_id", "")}</td>'
            f'<td class="explanation">{row.get("explanation", "")}</td>'
            f'<td class="next-step">{row.get("next_step", "")}</td>'
            f'</tr>'
        )
    return "\n".join(rows)


def _client_rows(client_df: pd.DataFrame) -> str:
    if client_df.empty:
        return '<tr><td colspan="6" class="empty-cell">No data</td></tr>'
    rows = []
    for _, row in client_df.head(30).iterrows():
        er = float(row.get("error_rate", 0))
        alert = "sev-high" if er > 0.1 else ""
        rows.append(
            f'<tr>'
            f'<td class="mono">{row["client_id"]}</td>'
            f'<td>{int(row.get("total_requests", 0))}</td>'
            f'<td>{float(row.get("avg_latency_ms", 0)):.1f}</td>'
            f'<td>{float(row.get("p95_latency_ms", 0)):.1f}</td>'
            f'<td>{int(row.get("error_count", 0))}</td>'
            f'<td class="{alert}">{er*100:.1f}%</td>'
            f'</tr>'
        )
    return "\n".join(rows)


def _md_to_html(text: str) -> str:
    import re
    lines, out, in_list = text.split("\n"), [], False

    def _inline(s: str) -> str:
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
        return s

    for line in lines:
        line = line.strip()
        if not line:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        if line.startswith("## "):
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<h3>{_inline(line[3:])}</h3>")
        elif line.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(line[2:])}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<p>{_inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Main report assembler
# ---------------------------------------------------------------------------

REPORT_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<title>Network Profiler Report — {run_id}</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
:root{{
  --bg:#1e1e2e;--mantle:#181825;--crust:#11111b;
  --s0:#313244;--s1:#45475a;--ov:#6c7086;
  --text:#cdd6f4;--sub:#a6adc8;
  --blue:#89b4fa;--green:#a6e3a1;--red:#f38ba8;
  --yellow:#f9e2af;--mauve:#cba6f7;--peach:#fab387;
}}
body{{background:var(--bg);color:var(--text);font-family:'Segoe UI',system-ui,sans-serif;font-size:14px;padding:1.5rem 2rem 5rem;max-width:1600px;margin:0 auto}}
a{{color:var(--blue);text-decoration:none}}
a:hover{{text-decoration:underline}}
code{{background:var(--s0);padding:.15rem .4rem;border-radius:4px;font-family:'Cascadia Code','Fira Code',monospace;font-size:.85em}}
h2{{color:var(--mauve);font-size:1rem;margin:2rem 0 .75rem;text-transform:uppercase;letter-spacing:.08em}}
h3{{color:var(--mauve);font-size:.95rem;margin:.5rem 0}}
p{{line-height:1.7;margin-bottom:.4rem}}
ul{{padding-left:1.4rem;margin-bottom:.4rem}}
li{{line-height:1.7}}
strong{{color:var(--mauve)}}

/* Header */
.hdr{{display:flex;align-items:flex-start;gap:1rem;padding-bottom:1.5rem;border-bottom:1px solid var(--s0);margin-bottom:1.5rem}}
.hdr-title{{flex:1}}
.hdr h1{{color:var(--blue);font-size:1.5rem;margin-bottom:.2rem}}
.hdr-meta{{color:var(--sub);font-size:.82rem;line-height:1.8}}
.badge-run{{background:var(--s0);border:1px solid var(--s1);border-radius:20px;padding:.2rem .9rem;font-size:.8rem;color:var(--text);white-space:nowrap}}

/* KPI grid */
.kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:1rem;margin-bottom:1.5rem}}
.kpi{{background:var(--mantle);border:1px solid var(--s0);border-radius:12px;padding:1rem 1.2rem}}
.kpi-label{{font-size:.7rem;color:var(--ov);text-transform:uppercase;letter-spacing:.06em;margin-bottom:.3rem}}
.kpi-value{{font-size:1.6rem;font-weight:700;color:var(--blue);line-height:1}}
.kpi-value.alert{{color:var(--red)}}
.kpi-sub{{font-size:.72rem;color:var(--sub);margin-top:.25rem}}

/* Severity summary strip */
.sev-strip{{display:flex;gap:.75rem;margin-bottom:1.5rem;flex-wrap:wrap}}
.sev-card{{flex:1;min-width:100px;background:var(--mantle);border:1px solid var(--s0);border-radius:10px;padding:.8rem 1rem;text-align:center}}
.sev-card .num{{font-size:2rem;font-weight:800;line-height:1}}
.sev-card .lbl{{font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;margin-top:.2rem}}
.sev-critical .num,.badge-critical{{color:var(--red)}}
.sev-high .num,.badge-high{{color:var(--peach)}}
.sev-medium .num,.badge-medium{{color:var(--yellow)}}
.sev-low .num,.badge-low{{color:var(--green)}}

/* Charts */
.chart-grid{{display:grid;grid-template-columns:2fr 1fr;gap:1rem;margin-bottom:1.5rem}}
.chart-grid-3{{display:grid;grid-template-columns:repeat(3,1fr);gap:1rem;margin-bottom:1.5rem}}
.chart-box{{background:var(--mantle);border:1px solid var(--s0);border-radius:12px;padding:.75rem;overflow:hidden}}
.chart-full{{background:var(--mantle);border:1px solid var(--s0);border-radius:12px;padding:.75rem;margin-bottom:1.5rem;overflow:hidden}}

/* Tables */
.tbl-wrap{{overflow-x:auto;border:1px solid var(--s0);border-radius:12px;margin-bottom:1.5rem}}
table{{width:100%;border-collapse:collapse;background:var(--mantle)}}
thead{{background:var(--crust)}}
th{{padding:.5rem .8rem;text-align:left;font-size:.7rem;text-transform:uppercase;letter-spacing:.06em;color:var(--ov);white-space:nowrap}}
td{{padding:.5rem .8rem;font-size:.82rem;border-top:1px solid var(--s0);vertical-align:top}}
.mono{{font-family:'Cascadia Code','Fira Code',monospace;font-size:.78rem}}
.explanation{{max-width:480px;white-space:normal;line-height:1.5}}
.next-step{{max-width:280px;white-space:normal;line-height:1.5;color:var(--sub);font-style:italic}}
tr:hover td{{background:rgba(49,50,68,.5)}}
.empty-cell{{text-align:center;color:var(--ov);padding:2rem}}
.sev-high{{color:var(--peach)}}
.sev-critical{{color:var(--red)}}

/* Badges */
.badge{{display:inline-block;padding:.15rem .6rem;border-radius:4px;font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em}}
.badge-critical{{background:rgba(243,139,168,.15)}}
.badge-high{{background:rgba(250,179,135,.15)}}
.badge-medium{{background:rgba(249,226,175,.15)}}
.badge-low{{background:rgba(166,227,161,.15)}}

/* Summary box */
.summary-box{{background:var(--mantle);border:1px solid var(--s0);border-radius:12px;padding:1.5rem;margin-bottom:1.5rem;line-height:1.7}}
.summary-box strong{{color:var(--blue)}}
.summary-box code{{color:var(--green)}}

/* What this shows */
.about-box{{background:var(--crust);border:1px solid var(--s0);border-radius:12px;padding:1.5rem;margin-bottom:1.5rem}}
.about-box h2{{margin-top:0}}
.about-box .pill-grid{{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:.75rem}}
.pill{{background:rgba(137,180,250,.1);border:1px solid rgba(137,180,250,.3);border-radius:20px;padding:.25rem .9rem;font-size:.78rem;color:var(--blue)}}

footer{{margin-top:3rem;padding-top:1rem;border-top:1px solid var(--s0);color:var(--ov);font-size:.78rem;text-align:center}}

@media(max-width:900px){{
  .chart-grid,.chart-grid-3{{grid-template-columns:1fr}}
  body{{padding:1rem}}
}}
</style>
</head>
<body>

<!-- ── Header ───────────────────────────────────────────────────────────── -->
<div class="hdr">
  <div class="hdr-title">
    <h1>AI Inference Network Profiler</h1>
    <div class="hdr-meta">
      Generated: {generated_at}<br/>
      Traffic mode: <strong>{traffic_mode}</strong>
    </div>
  </div>
  <span class="badge-run">Run: {run_id}</span>
</div>

<!-- ── KPI Cards ────────────────────────────────────────────────────────── -->
<div class="kpi-grid">
{kpis}
</div>

<!-- ── Anomaly severity strip ───────────────────────────────────────────── -->
<h2>Anomaly Overview</h2>
<div class="sev-strip">
  <div class="sev-card sev-critical"><div class="num">{n_critical}</div><div class="lbl">Critical</div></div>
  <div class="sev-card sev-high">    <div class="num">{n_high}</div>    <div class="lbl">High</div></div>
  <div class="sev-card sev-medium">  <div class="num">{n_medium}</div>  <div class="lbl">Medium</div></div>
  <div class="sev-card sev-low">     <div class="num">{n_low}</div>     <div class="lbl">Low</div></div>
</div>
<div class="chart-grid">
  <div class="chart-box">{severity_donut}</div>
  <div class="chart-box">{error_chart}</div>
</div>

<!-- ── Latency Charts ───────────────────────────────────────────────────── -->
<h2>Latency Analysis</h2>
<div class="chart-full">{latency_chart}</div>
<div class="chart-grid">
  <div class="chart-box">{histogram_chart}</div>
  <div class="chart-box">{throughput_chart}</div>
</div>

<!-- ── Client Analysis ──────────────────────────────────────────────────── -->
<h2>Client Traffic Analysis</h2>
<div class="chart-full">{client_chart}</div>

<!-- ── Investigation Summary ────────────────────────────────────────────── -->
<h2>Investigation Summary</h2>
<div class="summary-box">{summary_html}</div>

<!-- ── Anomaly Table ────────────────────────────────────────────────────── -->
<h2>Detected Anomalies ({anomaly_count})</h2>
<div class="tbl-wrap">
<table>
  <thead>
    <tr>
      <th>Severity</th><th>Type</th><th>Time</th>
      <th>Client</th><th>Explanation</th><th>Next Step</th>
    </tr>
  </thead>
  <tbody>
{anomaly_rows}
  </tbody>
</table>
</div>

<!-- ── Top Clients ──────────────────────────────────────────────────────── -->
<h2>Top Clients</h2>
<div class="tbl-wrap">
<table>
  <thead>
    <tr>
      <th>Client ID</th><th>Requests</th>
      <th>Avg Lat (ms)</th><th>P95 Lat (ms)</th>
      <th>Errors</th><th>Error Rate</th>
    </tr>
  </thead>
  <tbody>
{client_rows}
  </tbody>
</table>
</div>

<!-- ── About ────────────────────────────────────────────────────────────── -->
<div class="about-box">
  <h2>What This Project Demonstrates</h2>
  <p>
    This report was generated by the <strong>AI Inference Network Profiler</strong> —
    a local lab for simulating, capturing, and analysing AI inference traffic patterns.
    It exercises skills directly relevant to backend, AI infrastructure, and
    networking/observability engineering roles.
  </p>
  <div class="pill-grid">
    <span class="pill">AI Inference Traffic Simulation</span>
    <span class="pill">Async Multi-Client Load Testing</span>
    <span class="pill">Network Packet Capture (tshark)</span>
    <span class="pill">Structured Observability Logging</span>
    <span class="pill">Anomaly Detection (Z-Score + IF)</span>
    <span class="pill">FastAPI Backend Design</span>
    <span class="pill">Docker / Compose Lab Setup</span>
    <span class="pill">Performance Profiling</span>
    <span class="pill">Data Engineering (Pandas)</span>
    <span class="pill">Interactive Report Generation</span>
  </div>
</div>

<footer>
  AI Inference Network Profiler &mdash; run <code>{run_id}</code> &mdash; {generated_at}
</footer>

</body>
</html>
"""


async def generate_report_async(run_id: str) -> Path:
    def _load(path: Path) -> pd.DataFrame:
        return pd.read_csv(path) if path.exists() else pd.DataFrame()

    enriched_df = _load(PROCESSED_DIR / f"enriched_logs_{run_id}.csv")
    window_df   = _load(PROCESSED_DIR / f"window_stats_{run_id}.csv")
    client_df   = _load(PROCESSED_DIR / f"client_stats_{run_id}.csv")
    anomaly_df  = _load(PROCESSED_DIR / f"anomalies_{run_id}.csv")

    # Try loading pre-built summary
    summary_path = PROCESSED_DIR / f"summary_{run_id}.json"
    summary_data: dict = {}
    if summary_path.exists():
        with open(summary_path, encoding="utf-8") as f:
            summary_data = json.load(f)

    print(f"[report] Building report for run_id='{run_id}' ...")

    total  = len(enriched_df)
    avg_l  = enriched_df["latency_ms"].mean() if not enriched_df.empty else 0
    p95_l  = enriched_df["latency_ms"].quantile(0.95) if not enriched_df.empty else 0
    p99_l  = enriched_df["latency_ms"].quantile(0.99) if not enriched_df.empty else 0
    err_r  = enriched_df.get("is_error", pd.Series([0])).mean() if not enriched_df.empty else 0
    max_rps = window_df["throughput_rps"].max() if not window_df.empty and "throughput_rps" in window_df.columns else 0

    n_crit   = int((anomaly_df["severity"] == "critical").sum()) if not anomaly_df.empty else 0
    n_high   = int((anomaly_df["severity"] == "high").sum())     if not anomaly_df.empty else 0
    n_medium = int((anomaly_df["severity"] == "medium").sum())   if not anomaly_df.empty else 0
    n_low    = int((anomaly_df["severity"] == "low").sum())      if not anomaly_df.empty else 0

    # Infer traffic mode
    traffic_mode = summary_data.get("traffic_mode", "unknown")
    if traffic_mode == "unknown":
        for mode in ("normal", "burst", "slow", "suspicious", "mixed"):
            if mode in run_id:
                traffic_mode = mode
                break

    kpis_html = (
        _kpi("Total Requests", str(total)) +
        _kpi("Avg Latency", f"{avg_l:.1f} ms", sub=f"P95={p95_l:.1f} ms  P99={p99_l:.1f} ms") +
        _kpi("Peak Throughput", f"{max_rps:.1f} rps") +
        _kpi("Error Rate", f"{err_r*100:.1f}%", alert=err_r > 0.05) +
        _kpi("Total Anomalies", str(len(anomaly_df)), alert=n_crit > 0) +
        _kpi("Critical", str(n_crit), alert=n_crit > 0)
    )

    # Summary text
    api_key    = os.getenv("OPENAI_API_KEY", "")
    use_openai = os.getenv("USE_OPENAI", "false").lower() == "true" and bool(api_key)

    if use_openai:
        ctx = (
            f"Run '{run_id}' | mode={traffic_mode} | requests={total} | "
            f"avg_lat={avg_l:.1f}ms p95={p95_l:.1f}ms err_rate={err_r*100:.1f}% "
            f"peak_rps={max_rps:.1f} anomalies={len(anomaly_df)} "
            f"(critical={n_crit} high={n_high})"
        )
        summary_md = await _openai_summary(api_key, os.getenv("OPENAI_MODEL", "gpt-4o-mini"), ctx)
    else:
        summary_md = _rule_based_summary(enriched_df, window_df, anomaly_df, run_id)

    html = REPORT_HTML.format(
        run_id=run_id,
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        traffic_mode=traffic_mode,
        kpis=kpis_html,
        n_critical=n_crit,
        n_high=n_high,
        n_medium=n_medium,
        n_low=n_low,
        severity_donut=_severity_donut(anomaly_df),
        latency_chart=_latency_over_time(enriched_df),
        histogram_chart=_latency_histogram(enriched_df),
        error_chart=_error_rate_chart(window_df),
        throughput_chart=_throughput_chart(window_df),
        client_chart=_client_bar(client_df),
        summary_html=_md_to_html(summary_md),
        anomaly_count=len(anomaly_df),
        anomaly_rows=_anomaly_rows(anomaly_df),
        client_rows=_client_rows(client_df),
    )

    out_path = REPORTS_DIR / f"report_{run_id}.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"[report] Saved -> {out_path}  ({len(html)//1024} KB)")
    return out_path


@app.command()
def main(
    run_id: str = typer.Option("latest", "--run-id", "-r"),
) -> None:
    """Generate the static HTML report for a given run."""
    import asyncio
    asyncio.run(generate_report_async(run_id))


if __name__ == "__main__":
    app()
