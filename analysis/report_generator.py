"""
Static HTML report generator.

Combines processed CSVs + anomaly data into a single self-contained HTML
report with Plotly charts embedded as JSON.

Optional: if OPENAI_API_KEY is set, appends an AI-generated investigation
summary. Otherwise generates a rule-based summary.

Usage:
    python -m analysis.report_generator --run-id latest
    python -m analysis.report_generator --run-id burst_1234567890
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import typer

app = typer.Typer(add_completion=False)

PROCESSED_DIR = Path("data/processed")
REPORTS_DIR = Path("data/reports")
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Chart builders
# ---------------------------------------------------------------------------

def _latency_over_time(df: pd.DataFrame) -> str:
    if df.empty or "ts" not in df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pd.to_datetime(df["ts"], unit="s", utc=True),
        y=df["latency_ms"],
        mode="lines",
        name="Latency (ms)",
        line=dict(color="#89b4fa", width=1),
    ))
    if "rolling_avg_latency" in df.columns:
        fig.add_trace(go.Scatter(
            x=pd.to_datetime(df["ts"], unit="s", utc=True),
            y=df["rolling_avg_latency"],
            mode="lines",
            name="Rolling Avg",
            line=dict(color="#f9e2af", width=2, dash="dash"),
        ))
    fig.update_layout(
        title="Request Latency Over Time",
        xaxis_title="Time",
        yaxis_title="Latency (ms)",
        template="plotly_dark",
        height=350,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _throughput_chart(window_df: pd.DataFrame) -> str:
    if window_df.empty or "window_start" not in window_df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=pd.to_datetime(window_df["window_start"], unit="s", utc=True),
        y=window_df["throughput_rps"],
        name="Req/s",
        marker_color="#a6e3a1",
    ))
    fig.update_layout(
        title="Throughput (requests/second) per Time Window",
        xaxis_title="Time",
        yaxis_title="Req/s",
        template="plotly_dark",
        height=300,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _error_rate_chart(window_df: pd.DataFrame) -> str:
    if window_df.empty or "error_rate" not in window_df.columns:
        return ""
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pd.to_datetime(window_df["window_start"], unit="s", utc=True),
        y=window_df["error_rate"] * 100,
        mode="lines+markers",
        name="Error Rate %",
        line=dict(color="#f38ba8", width=2),
        fill="tozeroy",
        fillcolor="rgba(243,139,168,0.15)",
    ))
    fig.update_layout(
        title="Error Rate Over Time",
        xaxis_title="Time",
        yaxis_title="Error Rate (%)",
        template="plotly_dark",
        height=300,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _latency_histogram(df: pd.DataFrame) -> str:
    if df.empty or "latency_ms" not in df.columns:
        return ""
    fig = px.histogram(
        df, x="latency_ms", nbins=50,
        title="Latency Distribution",
        template="plotly_dark",
        color_discrete_sequence=["#cba6f7"],
        labels={"latency_ms": "Latency (ms)"},
    )
    fig.update_layout(height=300)
    return fig.to_html(full_html=False, include_plotlyjs=False)


def _client_bar(client_df: pd.DataFrame) -> str:
    if client_df.empty:
        return ""
    top = client_df.head(20)
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=top["client_id"], y=top["total_requests"],
        name="Requests",
        marker_color="#89b4fa",
    ))
    fig.add_trace(go.Bar(
        x=top["client_id"], y=top["error_count"],
        name="Errors",
        marker_color="#f38ba8",
    ))
    fig.update_layout(
        title="Top Clients: Requests vs Errors",
        xaxis_title="Client ID",
        yaxis_title="Count",
        barmode="overlay",
        template="plotly_dark",
        height=350,
        xaxis_tickangle=-45,
    )
    return fig.to_html(full_html=False, include_plotlyjs=False)


# ---------------------------------------------------------------------------
# Summary generators
# ---------------------------------------------------------------------------

def _rule_based_summary(
    enriched_df: pd.DataFrame,
    window_df: pd.DataFrame,
    anomaly_df: pd.DataFrame,
) -> str:
    lines = ["## Investigation Summary (Rule-Based)\n"]

    if not enriched_df.empty:
        avg_lat = enriched_df["latency_ms"].mean()
        p95_lat = enriched_df["latency_ms"].quantile(0.95)
        total = len(enriched_df)
        err_rate = enriched_df.get("is_error", pd.Series([0])).mean() * 100
        lines.append(
            f"- **{total}** requests processed. Average latency: **{avg_lat:.1f} ms**, "
            f"P95: **{p95_lat:.1f} ms**. Overall error rate: **{err_rate:.1f}%**."
        )

    if not anomaly_df.empty:
        n_crit = (anomaly_df["severity"] == "critical").sum()
        n_high = (anomaly_df["severity"] == "high").sum()
        n_med = (anomaly_df["severity"] == "medium").sum()
        lines.append(
            f"- **{len(anomaly_df)}** anomalies detected: "
            f"{n_crit} critical, {n_high} high, {n_med} medium."
        )
        types = anomaly_df["anomaly_type"].value_counts().head(3)
        lines.append("- Most frequent anomaly types: " + ", ".join(
            f"`{t}` ({c})" for t, c in types.items()
        ) + ".")

    if not window_df.empty and "rps_zscore" in window_df.columns:
        max_rps = window_df["throughput_rps"].max()
        lines.append(f"- Peak throughput: **{max_rps:.1f} req/s**.")

    lines.append(
        "\n**Recommendation:** Review flagged clients and burst windows. "
        "Consider adding rate limiting, circuit-breaker, or exponential back-off "
        "on the inference endpoint to protect server stability."
    )
    return "\n".join(lines)


async def _openai_summary(
    api_key: str,
    model: str,
    context: str,
) -> str:
    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=api_key)
        resp = await client.chat.completions.create(
            model=model,
            messages=[{
                "role": "user",
                "content": (
                    "You are a network performance analyst. Given the following "
                    "profiling data summary, write a concise investigation report "
                    "(3-5 bullet points) identifying the key issues and recommending "
                    "concrete mitigations.\n\n" + context
                ),
            }],
            max_tokens=512,
            temperature=0.3,
        )
        return "## Investigation Summary (AI-Generated)\n\n" + resp.choices[0].message.content
    except Exception as exc:
        return f"## Investigation Summary\n\n*(OpenAI call failed: {exc})*"


# ---------------------------------------------------------------------------
# Report assembler
# ---------------------------------------------------------------------------

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <title>Network Profiler Report — {run_id}</title>
  <script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{background:#1e1e2e;color:#cdd6f4;font-family:'Segoe UI',system-ui,sans-serif;padding:2rem}}
    h1{{color:#89b4fa;font-size:1.6rem;margin-bottom:0.5rem}}
    h2{{color:#cba6f7;font-size:1.1rem;margin:1.5rem 0 0.5rem}}
    .meta{{color:#a6adc8;font-size:0.85rem;margin-bottom:2rem}}
    .kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:1rem;margin-bottom:2rem}}
    .kpi{{background:#181825;border:1px solid #313244;border-radius:10px;padding:1rem}}
    .kpi-label{{font-size:0.72rem;color:#6c7086;text-transform:uppercase;letter-spacing:.05em}}
    .kpi-value{{font-size:1.5rem;font-weight:700;color:#89b4fa}}
    .kpi-value.alert{{color:#f38ba8}}
    .chart-section{{background:#181825;border:1px solid #313244;border-radius:10px;padding:1rem;margin-bottom:1.5rem}}
    .two-col{{display:grid;grid-template-columns:1fr 1fr;gap:1rem;margin-bottom:1.5rem}}
    table{{width:100%;border-collapse:collapse;background:#181825;border-radius:10px;overflow:hidden}}
    th,td{{padding:.5rem .8rem;text-align:left;font-size:.82rem}}
    th{{background:#11111b;color:#6c7086;text-transform:uppercase;font-size:.7rem;letter-spacing:.05em}}
    td{{border-top:1px solid #313244}}
    tr:hover td{{background:#313244}}
    .sev-critical{{color:#f38ba8;font-weight:700}}
    .sev-high{{color:#fab387;font-weight:600}}
    .sev-medium{{color:#f9e2af}}
    .sev-low{{color:#a6e3a1}}
    .summary-box{{background:#181825;border:1px solid #313244;border-radius:10px;padding:1.5rem;margin-bottom:1.5rem;line-height:1.7}}
    .summary-box p,.summary-box li{{color:#cdd6f4;margin-bottom:.4rem}}
    .summary-box strong{{color:#cba6f7}}
    pre{{background:#11111b;padding:1rem;border-radius:8px;overflow-x:auto;font-size:.8rem;color:#a6e3a1}}
  </style>
</head>
<body>
  <h1>AI Inference Network Profiler — Analysis Report</h1>
  <div class="meta">Run ID: <strong>{run_id}</strong> &nbsp;|&nbsp; Generated: {generated_at}</div>

  <div class="kpi-grid">
    {kpis}
  </div>

  <div class="chart-section">{latency_chart}</div>
  <div class="two-col">
    <div class="chart-section">{histogram_chart}</div>
    <div class="chart-section">{error_chart}</div>
  </div>
  <div class="chart-section">{throughput_chart}</div>
  <div class="chart-section">{client_chart}</div>

  <h2>Investigation Summary</h2>
  <div class="summary-box">{summary_html}</div>

  <h2>Anomaly Table ({anomaly_count} anomalies)</h2>
  <div style="overflow-x:auto">
    <table>
      <thead>
        <tr>
          <th>Severity</th><th>Type</th><th>Timestamp</th>
          <th>Client</th><th>Explanation</th>
        </tr>
      </thead>
      <tbody>
        {anomaly_rows}
      </tbody>
    </table>
  </div>

  <h2>Top Clients</h2>
  <div style="overflow-x:auto">
    <table>
      <thead>
        <tr>
          <th>Client ID</th><th>Requests</th><th>Avg Lat (ms)</th>
          <th>P95 (ms)</th><th>Errors</th><th>Error Rate</th>
        </tr>
      </thead>
      <tbody>
        {client_rows}
      </tbody>
    </table>
  </div>
</body>
</html>"""


def _kpi_html(label: str, value: str, alert: bool = False) -> str:
    cls = "kpi-value alert" if alert else "kpi-value"
    return f'<div class="kpi"><div class="kpi-label">{label}</div><div class="{cls}">{value}</div></div>'


def _anomaly_rows_html(anomaly_df: pd.DataFrame) -> str:
    if anomaly_df.empty:
        return '<tr><td colspan="5" style="text-align:center;color:#6c7086">No anomalies detected</td></tr>'
    rows = []
    for _, row in anomaly_df.head(100).iterrows():
        sev = row.get("severity", "low")
        ts = row.get("timestamp", 0)
        ts_str = pd.to_datetime(ts, unit="s", utc=True).strftime("%H:%M:%S") if ts else "—"
        rows.append(
            f'<tr>'
            f'<td class="sev-{sev}">{sev.upper()}</td>'
            f'<td>{row.get("anomaly_type","")}</td>'
            f'<td>{ts_str}</td>'
            f'<td>{row.get("client_id","")}</td>'
            f'<td style="max-width:500px;white-space:normal">{row.get("explanation","")}</td>'
            f'</tr>'
        )
    return "\n".join(rows)


def _client_rows_html(client_df: pd.DataFrame) -> str:
    if client_df.empty:
        return '<tr><td colspan="6" style="text-align:center;color:#6c7086">No data</td></tr>'
    rows = []
    for _, row in client_df.head(30).iterrows():
        er = row.get("error_rate", 0)
        rows.append(
            f'<tr>'
            f'<td>{row["client_id"]}</td>'
            f'<td>{int(row.get("total_requests",0))}</td>'
            f'<td>{row.get("avg_latency_ms",0):.1f}</td>'
            f'<td>{row.get("p95_latency_ms",0):.1f}</td>'
            f'<td>{int(row.get("error_count",0))}</td>'
            f'<td class="{"sev-high" if er>0.1 else ""}">{er*100:.1f}%</td>'
            f'</tr>'
        )
    return "\n".join(rows)


def _markdown_to_html(text: str) -> str:
    """Minimal markdown -> HTML for the summary box."""
    import re
    lines = text.split("\n")
    out = []
    in_list = False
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
            out.append(f"<h3 style='color:#cba6f7;margin:.5rem 0'>{line[3:]}</h3>")
        elif line.startswith("- "):
            if not in_list:
                out.append("<ul style='padding-left:1.2rem'>")
                in_list = True
            content = line[2:]
            content = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", content)
            content = re.sub(r"`(.+?)`", r"<code style='background:#313244;padding:.1rem .3rem;border-radius:4px'>\1</code>", content)
            out.append(f"<li>{content}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line)
            out.append(f"<p>{line}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


async def generate_report_async(run_id: str) -> Path:
    enriched_path = PROCESSED_DIR / f"enriched_logs_{run_id}.csv"
    window_path = PROCESSED_DIR / f"window_stats_{run_id}.csv"
    client_path = PROCESSED_DIR / f"client_stats_{run_id}.csv"
    anomaly_path = PROCESSED_DIR / f"anomalies_{run_id}.csv"

    enriched_df = pd.read_csv(enriched_path) if enriched_path.exists() else pd.DataFrame()
    window_df = pd.read_csv(window_path) if window_path.exists() else pd.DataFrame()
    client_df = pd.read_csv(client_path) if client_path.exists() else pd.DataFrame()
    anomaly_df = pd.read_csv(anomaly_path) if anomaly_path.exists() else pd.DataFrame()

    print(f"[report] Building report for run_id='{run_id}' …")

    # KPIs
    total = len(enriched_df)
    avg_lat = enriched_df["latency_ms"].mean() if not enriched_df.empty else 0
    p95_lat = enriched_df["latency_ms"].quantile(0.95) if not enriched_df.empty else 0
    err_rate = enriched_df.get("is_error", pd.Series([0])).mean() if not enriched_df.empty else 0
    max_rps = window_df["throughput_rps"].max() if not window_df.empty and "throughput_rps" in window_df.columns else 0

    kpis_html = (
        _kpi_html("Total Requests", str(total)) +
        _kpi_html("Avg Latency", f"{avg_lat:.1f} ms") +
        _kpi_html("P95 Latency", f"{p95_lat:.1f} ms") +
        _kpi_html("Error Rate", f"{err_rate*100:.1f}%", alert=err_rate > 0.05) +
        _kpi_html("Peak RPS", f"{max_rps:.1f}") +
        _kpi_html("Anomalies", str(len(anomaly_df)), alert=len(anomaly_df) > 0)
    )

    # Summary
    api_key = os.getenv("OPENAI_API_KEY", "")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    use_openai = os.getenv("USE_OPENAI", "false").lower() == "true" and bool(api_key)

    context_str = (
        f"Total requests: {total}, Avg latency: {avg_lat:.1f}ms, P95: {p95_lat:.1f}ms, "
        f"Error rate: {err_rate*100:.1f}%, Peak RPS: {max_rps:.1f}, "
        f"Anomalies detected: {len(anomaly_df)}"
    )
    if not anomaly_df.empty:
        top_types = anomaly_df["anomaly_type"].value_counts().head(3)
        context_str += ". Top anomaly types: " + ", ".join(f"{t}({c})" for t, c in top_types.items())

    if use_openai:
        print("[report] Generating OpenAI summary …")
        summary_md = await _openai_summary(api_key, model, context_str)
    else:
        summary_md = _rule_based_summary(enriched_df, window_df, anomaly_df)

    # Assemble
    html = HTML_TEMPLATE.format(
        run_id=run_id,
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        kpis=kpis_html,
        latency_chart=_latency_over_time(enriched_df),
        histogram_chart=_latency_histogram(enriched_df),
        error_chart=_error_rate_chart(window_df),
        throughput_chart=_throughput_chart(window_df),
        client_chart=_client_bar(client_df),
        summary_html=_markdown_to_html(summary_md),
        anomaly_count=len(anomaly_df),
        anomaly_rows=_anomaly_rows_html(anomaly_df),
        client_rows=_client_rows_html(client_df),
    )

    out_path = REPORTS_DIR / f"report_{run_id}.html"
    out_path.write_text(html, encoding="utf-8")
    print(f"[report] Report saved -> {out_path}")
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    run_id: str = typer.Option("latest", "--run-id", "-r"),
) -> None:
    """Generate the static HTML report for a given run."""
    import asyncio
    asyncio.run(generate_report_async(run_id))


if __name__ == "__main__":
    app()
