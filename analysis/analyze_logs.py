"""
Combine server logs + simulator metadata -> clean processed CSVs.

Usage:
    python -m analysis.analyze_logs --server-log data/raw/server_logs.jsonl \
                                    --sim-csv data/raw/simulator_normal_*.csv
"""
from __future__ import annotations

import glob
import json
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import typer

app = typer.Typer(add_completion=False)

OUTPUT_DIR = Path("data/processed")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

def load_server_logs(jsonl_path: Path) -> pd.DataFrame:
    records = []
    with open(jsonl_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    df["ts"] = pd.to_numeric(df["ts"], errors="coerce")
    df["latency_ms"] = pd.to_numeric(df["latency_ms"], errors="coerce")
    df.sort_values("ts", inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


def load_simulator_csvs(patterns: list[str]) -> pd.DataFrame:
    frames = []
    for pattern in patterns:
        for path in glob.glob(pattern):
            frames.append(pd.read_csv(path))
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["ts_sent"] = pd.to_numeric(df["ts_sent"], errors="coerce")
    df.sort_values("ts_sent", inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


# ---------------------------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------------------------

def enrich_server_logs(df: pd.DataFrame, window_seconds: float = 5.0) -> pd.DataFrame:
    """Add rolling stats, z-scores, and time-window labels."""
    if df.empty:
        return df

    df = df.copy()
    df["datetime"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df.set_index("datetime", inplace=True)

    # Rolling window on latency
    win = f"{int(window_seconds)}s"
    df["rolling_avg_latency"] = (
        df["latency_ms"].rolling(win, min_periods=1).mean().round(3)
    )
    df["rolling_p95_latency"] = (
        df["latency_ms"].rolling(win, min_periods=1).quantile(0.95).round(3)
    )
    df["rolling_req_count"] = (
        df["latency_ms"].rolling(win, min_periods=1).count()
    )

    # Z-score on latency
    mu = df["latency_ms"].mean()
    sigma = df["latency_ms"].std()
    df["latency_zscore"] = ((df["latency_ms"] - mu) / sigma).round(4) if sigma > 0 else 0.0

    # Moving average deviation (how far is each window from overall mean)
    df["latency_mad"] = (df["rolling_avg_latency"] - mu).round(3)

    # Error flag
    df["is_error"] = (df["status_code"] >= 400).astype(int)

    df.reset_index(inplace=True)
    return df


def compute_per_client_stats(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate per client_id."""
    if df.empty or "client_id" not in df.columns:
        return pd.DataFrame()

    grp = df.groupby("client_id").agg(
        total_requests=("latency_ms", "count"),
        avg_latency_ms=("latency_ms", "mean"),
        p95_latency_ms=("latency_ms", lambda x: x.quantile(0.95)),
        max_latency_ms=("latency_ms", "max"),
        total_request_bytes=("request_bytes", "sum"),
        total_response_bytes=("response_bytes", "sum"),
        error_count=("is_error", "sum"),
    ).reset_index()

    grp["error_rate"] = (grp["error_count"] / grp["total_requests"]).round(4)
    grp["avg_latency_ms"] = grp["avg_latency_ms"].round(3)
    grp["p95_latency_ms"] = grp["p95_latency_ms"].round(3)
    grp.sort_values("total_requests", ascending=False, inplace=True)
    return grp


def compute_time_window_stats(df: pd.DataFrame, window_seconds: float = 5.0) -> pd.DataFrame:
    """Bucket requests into fixed time windows and summarise."""
    if df.empty:
        return pd.DataFrame()

    t_min = df["ts"].min()
    df = df.copy()
    df["window"] = ((df["ts"] - t_min) / window_seconds).astype(int)

    agg = df.groupby("window").agg(
        window_start=("ts", "min"),
        request_count=("latency_ms", "count"),
        avg_latency_ms=("latency_ms", "mean"),
        p95_latency_ms=("latency_ms", lambda x: x.quantile(0.95)),
        error_count=("is_error", "sum"),
        total_bytes_in=("request_bytes", "sum"),
        total_bytes_out=("response_bytes", "sum"),
    ).reset_index(drop=True)

    agg["error_rate"] = (agg["error_count"] / agg["request_count"]).round(4)
    agg["throughput_rps"] = (agg["request_count"] / window_seconds).round(3)
    agg["avg_latency_ms"] = agg["avg_latency_ms"].round(3)
    agg["p95_latency_ms"] = agg["p95_latency_ms"].round(3)

    # Z-scores for burst detection
    mu_rps = agg["throughput_rps"].mean()
    sigma_rps = agg["throughput_rps"].std()
    agg["rps_zscore"] = ((agg["throughput_rps"] - mu_rps) / sigma_rps).round(4) if sigma_rps > 0 else 0.0

    return agg


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    server_log: Path = typer.Option(
        Path("data/raw/server_logs.jsonl"), "--server-log", "-s"
    ),
    sim_csv: Optional[list[str]] = typer.Option(
        None, "--sim-csv", "-c", help="Glob patterns for simulator CSV files"
    ),
    window: float = typer.Option(5.0, "--window", "-w", help="Time-window seconds"),
    run_id: str = typer.Option("", "--run-id", help="Label for output files"),
) -> None:
    """Run the log analysis pipeline and emit processed CSVs."""
    rid = run_id or "latest"
    print(f"[analysis] Loading server logs from {server_log} …")

    if not server_log.exists():
        print(f"[analysis] WARNING: {server_log} not found. Running with empty server logs.")
        srv_df = pd.DataFrame()
    else:
        srv_df = load_server_logs(server_log)
        print(f"[analysis] {len(srv_df)} server log entries loaded.")

    # Enrich
    if not srv_df.empty:
        srv_df = enrich_server_logs(srv_df, window)

        client_stats = compute_per_client_stats(srv_df)
        window_stats = compute_time_window_stats(srv_df, window)

        # Save
        enriched_path = OUTPUT_DIR / f"enriched_logs_{rid}.csv"
        client_path = OUTPUT_DIR / f"client_stats_{rid}.csv"
        window_path = OUTPUT_DIR / f"window_stats_{rid}.csv"

        srv_df.to_csv(enriched_path, index=False)
        client_stats.to_csv(client_path, index=False)
        window_stats.to_csv(window_path, index=False)

        print(f"[analysis] Enriched logs  -> {enriched_path}")
        print(f"[analysis] Client stats   -> {client_path}")
        print(f"[analysis] Window stats   -> {window_path}")
    else:
        print("[analysis] No server log data to process.")


if __name__ == "__main__":
    app()
