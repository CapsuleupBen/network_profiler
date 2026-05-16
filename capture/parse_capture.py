"""
Parse tshark CSV output into flow-level features suitable for anomaly detection.

Usage:
    python -m capture.parse_capture --input data/raw/cap_123_packets.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import typer

app = typer.Typer(add_completion=False)

OUTPUT_DIR = Path("data/processed")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def parse_packet_csv(csv_path: Path) -> pd.DataFrame:
    """Load raw tshark CSV and clean types."""
    df = pd.read_csv(csv_path, dtype=str)
    df.columns = [c.strip().replace(".", "_") for c in df.columns]

    # Rename for convenience
    rename = {
        "frame_time_epoch": "ts",
        "ip_src": "src_ip",
        "ip_dst": "dst_ip",
        "tcp_srcport": "src_port",
        "tcp_dstport": "dst_port",
        "frame_len": "pkt_len",
        "ip_proto": "proto",
        "tcp_flags": "tcp_flags",
        "tcp_stream": "stream_id",
    }
    df.rename(columns={k: v for k, v in rename.items() if k in df.columns}, inplace=True)

    df["ts"] = pd.to_numeric(df["ts"], errors="coerce")
    df["pkt_len"] = pd.to_numeric(df.get("pkt_len", 0), errors="coerce").fillna(0).astype(int)
    df["stream_id"] = pd.to_numeric(df.get("stream_id", -1), errors="coerce").fillna(-1).astype(int)
    df.dropna(subset=["ts"], inplace=True)
    df.sort_values("ts", inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


def compute_flow_features(df: pd.DataFrame, window_seconds: float = 1.0) -> pd.DataFrame:
    """
    Aggregate packets into time-window flow features.

    Returns a DataFrame with one row per time-window containing:
      window_start, packet_count, total_bytes, pkt_per_sec, bytes_per_sec,
      avg_pkt_size, unique_src_ips, unique_streams, timing_gap_max_ms
    """
    if df.empty:
        return pd.DataFrame()

    t_min = df["ts"].min()
    df["window"] = ((df["ts"] - t_min) / window_seconds).astype(int)

    agg = df.groupby("window").agg(
        packet_count=("pkt_len", "count"),
        total_bytes=("pkt_len", "sum"),
        avg_pkt_size=("pkt_len", "mean"),
        window_start=("ts", "min"),
        window_end=("ts", "max"),
        unique_src_ips=("src_ip", "nunique"),
        unique_streams=("stream_id", "nunique"),
    ).reset_index(drop=True)

    agg["duration_s"] = (agg["window_end"] - agg["window_start"]).clip(lower=1e-6)
    agg["pkt_per_sec"] = (agg["packet_count"] / agg["duration_s"]).round(3)
    agg["bytes_per_sec"] = (agg["total_bytes"] / agg["duration_s"]).round(3)
    agg["avg_pkt_size"] = agg["avg_pkt_size"].round(1)

    # Timing gap between consecutive windows
    agg["timing_gap_ms"] = (agg["window_start"].diff() * 1000).fillna(0).round(3)

    return agg


@app.command()
def main(
    input_csv: Path = typer.Option(..., "--input", "-i", help="Path to raw tshark CSV"),
    window: float = typer.Option(1.0, "--window", "-w", help="Aggregation window in seconds"),
    output: str = typer.Option("", "--output", "-o", help="Output CSV path (auto if empty)"),
) -> None:
    """Parse a tshark packet CSV into time-window flow features."""
    if not input_csv.exists():
        print(f"[parse] ERROR: file not found: {input_csv}")
        raise typer.Exit(1)

    print(f"[parse] Loading {input_csv} …")
    df = parse_packet_csv(input_csv)
    print(f"[parse] {len(df)} packets loaded.")

    flows = compute_flow_features(df, window_seconds=window)
    print(f"[parse] {len(flows)} time-window rows computed.")

    out_path = Path(output) if output else OUTPUT_DIR / (input_csv.stem + "_flows.csv")
    flows.to_csv(out_path, index=False)
    print(f"[parse] Flow features saved -> {out_path}")


if __name__ == "__main__":
    app()
