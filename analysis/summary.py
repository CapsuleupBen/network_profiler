"""
Generate a structured JSON summary for every experiment run.

Output: data/processed/summary_<run_id>.json

Usage:
    python -m analysis.summary --run-id demo_burst
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd
import typer

app = typer.Typer(add_completion=False)

PROCESSED_DIR = Path("data/processed")
RAW_DIR = Path("data/raw")


def build_summary(run_id: str) -> dict:
    """Aggregate all processed artefacts for a run into one summary dict."""

    def _load(path: Path) -> pd.DataFrame:
        return pd.read_csv(path) if path.exists() else pd.DataFrame()

    enriched = _load(PROCESSED_DIR / f"enriched_logs_{run_id}.csv")
    windows  = _load(PROCESSED_DIR / f"window_stats_{run_id}.csv")
    clients  = _load(PROCESSED_DIR / f"client_stats_{run_id}.csv")
    anomalies = _load(PROCESSED_DIR / f"anomalies_{run_id}.csv")

    # ── Request metrics ──────────────────────────────────────────────────────
    total_requests = len(enriched)
    if not enriched.empty and "latency_ms" in enriched.columns:
        avg_latency_ms  = round(float(enriched["latency_ms"].mean()), 3)
        p95_latency_ms  = round(float(enriched["latency_ms"].quantile(0.95)), 3)
        p99_latency_ms  = round(float(enriched["latency_ms"].quantile(0.99)), 3)
        max_latency_ms  = round(float(enriched["latency_ms"].max()), 3)
        min_latency_ms  = round(float(enriched["latency_ms"].min()), 3)
    else:
        avg_latency_ms = p95_latency_ms = p99_latency_ms = max_latency_ms = min_latency_ms = 0.0

    errors = int(enriched.get("is_error", pd.Series([0])).sum()) if not enriched.empty else 0
    success_rate = round((total_requests - errors) / max(total_requests, 1), 4)
    error_rate   = round(errors / max(total_requests, 1), 4)

    # ── Throughput ───────────────────────────────────────────────────────────
    if not windows.empty and "throughput_rps" in windows.columns:
        peak_rps   = round(float(windows["throughput_rps"].max()), 3)
        avg_rps    = round(float(windows["throughput_rps"].mean()), 3)
    else:
        peak_rps = avg_rps = 0.0

    # ── Anomaly summary ──────────────────────────────────────────────────────
    total_anomalies    = len(anomalies)
    critical_anomalies = int((anomalies["severity"] == "critical").sum()) if not anomalies.empty else 0
    high_anomalies     = int((anomalies["severity"] == "high").sum())     if not anomalies.empty else 0
    medium_anomalies   = int((anomalies["severity"] == "medium").sum())   if not anomalies.empty else 0
    low_anomalies      = int((anomalies["severity"] == "low").sum())      if not anomalies.empty else 0

    anomaly_types: dict[str, int] = {}
    if not anomalies.empty and "anomaly_type" in anomalies.columns:
        anomaly_types = anomalies["anomaly_type"].value_counts().to_dict()

    # ── Top suspicious clients ───────────────────────────────────────────────
    top_clients: list[dict] = []
    if not clients.empty:
        top = clients.sort_values("total_requests", ascending=False).head(5)
        for _, row in top.iterrows():
            top_clients.append({
                "client_id":       str(row["client_id"]),
                "total_requests":  int(row.get("total_requests", 0)),
                "error_rate":      round(float(row.get("error_rate", 0)), 4),
                "avg_latency_ms":  round(float(row.get("avg_latency_ms", 0)), 3),
                "p95_latency_ms":  round(float(row.get("p95_latency_ms", 0)), 3),
            })

    # ── Traffic mode (inferred from run_id prefix) ───────────────────────────
    traffic_mode = "unknown"
    for mode in ("normal", "burst", "slow", "suspicious", "mixed"):
        if mode in run_id:
            traffic_mode = mode
            break

    summary = {
        "run_id": run_id,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "traffic_mode": traffic_mode,
        "requests": {
            "total": total_requests,
            "errors": errors,
            "success_rate": success_rate,
            "error_rate": error_rate,
        },
        "latency_ms": {
            "avg": avg_latency_ms,
            "p95": p95_latency_ms,
            "p99": p99_latency_ms,
            "max": max_latency_ms,
            "min": min_latency_ms,
        },
        "throughput": {
            "peak_rps": peak_rps,
            "avg_rps":  avg_rps,
        },
        "anomalies": {
            "total":    total_anomalies,
            "critical": critical_anomalies,
            "high":     high_anomalies,
            "medium":   medium_anomalies,
            "low":      low_anomalies,
            "by_type":  anomaly_types,
        },
        "top_clients": top_clients,
    }
    return summary


@app.command()
def main(
    run_id: str = typer.Option("latest", "--run-id", "-r"),
    output: Path | None = typer.Option(None, "--output", "-o"),
) -> None:
    """Build and save the experiment summary JSON."""
    summary = build_summary(run_id)

    out_path = output or PROCESSED_DIR / f"summary_{run_id}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"[summary] Run '{run_id}' summary:")
    print(f"  Requests  : {summary['requests']['total']}  "
          f"(success={summary['requests']['success_rate']*100:.1f}%)")
    print(f"  Latency   : avg={summary['latency_ms']['avg']}ms  "
          f"p95={summary['latency_ms']['p95']}ms  "
          f"max={summary['latency_ms']['max']}ms")
    print(f"  Throughput: peak={summary['throughput']['peak_rps']} rps  "
          f"avg={summary['throughput']['avg_rps']} rps")
    print(f"  Anomalies : {summary['anomalies']['total']} total  "
          f"({summary['anomalies']['critical']} critical, "
          f"{summary['anomalies']['high']} high)")
    print(f"[summary] Saved -> {out_path}")


if __name__ == "__main__":
    app()
