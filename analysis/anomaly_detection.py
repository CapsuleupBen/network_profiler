"""
Anomaly detection pipeline.

Detects:
  - Request bursts        (throughput z-score)
  - High latency          (threshold + z-score)
  - High error rate       (per window)
  - Suspicious clients    (repeated high-volume low-delay access)
  - Timing gap anomalies  (unusually long idle then sudden spike)
  - Optional Isolation Forest on window stats

Usage:
    python -m analysis.anomaly_detection \
        --window-csv data/processed/window_stats_latest.csv \
        --client-csv data/processed/client_stats_latest.csv \
        --enriched-csv data/processed/enriched_logs_latest.csv
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import typer

app = typer.Typer(add_completion=False)

OUTPUT_DIR = Path("data/processed")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Anomaly record
# ---------------------------------------------------------------------------

@dataclass
class Anomaly:
    timestamp: float
    anomaly_type: str
    severity: str          # low | medium | high | critical
    explanation: str
    metric_values: dict    # relevant numeric context
    client_id: Optional[str] = None
    window_id: Optional[int] = None


SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------

def detect_burst(
    window_df: pd.DataFrame,
    zscore_threshold: float = 3.0,
    absolute_rps_threshold: float = 10.0,
) -> list[Anomaly]:
    anomalies = []
    if window_df.empty or "rps_zscore" not in window_df.columns:
        return anomalies

    for _, row in window_df.iterrows():
        z = row.get("rps_zscore", 0)
        rps = row.get("throughput_rps", 0)
        if z > zscore_threshold or rps > absolute_rps_threshold:
            severity = "critical" if z > 5 or rps > absolute_rps_threshold * 2 else "high"
            anomalies.append(Anomaly(
                timestamp=row.get("window_start", 0),
                anomaly_type="request_burst",
                severity=severity,
                explanation=(
                    f"Request rate spike detected: {rps:.1f} req/s "
                    f"(z-score={z:.2f}). This may indicate a DDoS attempt, "
                    f"misconfigured client, or inference overload."
                ),
                metric_values={"rps": rps, "zscore": z, "request_count": row.get("request_count", 0)},
                window_id=int(row.name) if hasattr(row, "name") else None,
            ))
    return anomalies


def detect_high_latency(
    enriched_df: pd.DataFrame,
    threshold_ms: float = 500.0,
    zscore_threshold: float = 3.0,
) -> list[Anomaly]:
    anomalies = []
    if enriched_df.empty or "latency_ms" not in enriched_df.columns:
        return anomalies

    flagged = enriched_df[
        (enriched_df["latency_ms"] > threshold_ms) |
        (enriched_df.get("latency_zscore", pd.Series(dtype=float)).abs() > zscore_threshold)
    ]

    for _, row in flagged.iterrows():
        lat = row["latency_ms"]
        z = row.get("latency_zscore", 0)
        severity = "critical" if lat > threshold_ms * 4 else ("high" if lat > threshold_ms * 2 else "medium")
        anomalies.append(Anomaly(
            timestamp=row.get("ts", 0),
            anomaly_type="high_latency",
            severity=severity,
            explanation=(
                f"Request latency of {lat:.1f} ms exceeds threshold "
                f"({threshold_ms} ms). z-score={z:.2f}. Possible causes: "
                f"server overload, cold-start, or resource contention."
            ),
            metric_values={"latency_ms": lat, "zscore": z},
            client_id=row.get("client_id"),
        ))
    return anomalies


def detect_high_error_rate(
    window_df: pd.DataFrame,
    threshold: float = 0.1,
) -> list[Anomaly]:
    anomalies = []
    if window_df.empty or "error_rate" not in window_df.columns:
        return anomalies

    flagged = window_df[window_df["error_rate"] > threshold]
    for _, row in flagged.iterrows():
        er = row["error_rate"]
        severity = "critical" if er > 0.5 else ("high" if er > 0.25 else "medium")
        anomalies.append(Anomaly(
            timestamp=row.get("window_start", 0),
            anomaly_type="high_error_rate",
            severity=severity,
            explanation=(
                f"Error rate {er*100:.1f}% in this window exceeds threshold "
                f"({threshold*100:.1f}%). Possible causes: malformed requests, "
                f"server errors, or deliberate fuzzing."
            ),
            metric_values={
                "error_rate": er,
                "error_count": row.get("error_count", 0),
                "request_count": row.get("request_count", 0),
            },
            window_id=int(row.name) if hasattr(row, "name") else None,
        ))
    return anomalies


def detect_suspicious_clients(
    client_df: pd.DataFrame,
    high_volume_pct: float = 0.9,   # clients in top 10% by volume
    high_error_threshold: float = 0.15,
) -> list[Anomaly]:
    anomalies = []
    if client_df.empty or "total_requests" not in client_df.columns:
        return anomalies

    vol_threshold = client_df["total_requests"].quantile(high_volume_pct)

    suspicious = client_df[
        (client_df["total_requests"] >= vol_threshold) &
        (client_df["error_rate"] >= high_error_threshold)
    ]

    for _, row in suspicious.iterrows():
        anomalies.append(Anomaly(
            timestamp=0.0,
            anomaly_type="suspicious_client",
            severity="high",
            explanation=(
                f"Client '{row['client_id']}' sent {int(row['total_requests'])} requests "
                f"with {row['error_rate']*100:.1f}% error rate. "
                f"High volume + high error rate is a common indicator of scanning or fuzzing."
            ),
            metric_values={
                "total_requests": int(row["total_requests"]),
                "error_rate": row["error_rate"],
                "avg_latency_ms": row.get("avg_latency_ms", 0),
            },
            client_id=row["client_id"],
        ))
    return anomalies


def detect_timing_gaps(
    window_df: pd.DataFrame,
    gap_zscore_threshold: float = 2.5,
) -> list[Anomaly]:
    """Detect unusually large idle gaps between active periods."""
    anomalies = []
    if window_df.empty or "window_start" not in window_df.columns:
        return anomalies

    gaps = window_df["window_start"].diff().dropna()
    mu = gaps.mean()
    sigma = gaps.std()
    if sigma == 0:
        return anomalies

    z_gaps = (gaps - mu) / sigma
    flagged = z_gaps[z_gaps.abs() > gap_zscore_threshold]

    for idx, z in flagged.items():
        gap_s = gaps[idx]
        anomalies.append(Anomaly(
            timestamp=window_df.loc[idx, "window_start"],
            anomaly_type="timing_gap",
            severity="low" if abs(z) < 3.5 else "medium",
            explanation=(
                f"Unusual inter-window gap of {gap_s:.2f}s detected "
                f"(z-score={z:.2f}). May indicate connection disruption, "
                f"slow client, or intentional retry storm after pause."
            ),
            metric_values={"gap_seconds": gap_s, "zscore": float(z)},
        ))
    return anomalies


def detect_isolation_forest(
    window_df: pd.DataFrame,
    contamination: float = 0.05,
) -> list[Anomaly]:
    """Optional Isolation Forest on window-level features."""
    anomalies = []
    try:
        from sklearn.ensemble import IsolationForest
    except ImportError:
        return anomalies

    features = ["throughput_rps", "avg_latency_ms", "error_rate", "rps_zscore"]
    available = [f for f in features if f in window_df.columns]
    if len(available) < 2 or len(window_df) < 10:
        return anomalies

    X = window_df[available].fillna(0).values
    clf = IsolationForest(contamination=contamination, random_state=42)
    preds = clf.fit_predict(X)
    scores = clf.decision_function(X)

    for i, (pred, score) in enumerate(zip(preds, scores)):
        if pred == -1:
            row = window_df.iloc[i]
            anomalies.append(Anomaly(
                timestamp=row.get("window_start", 0),
                anomaly_type="isolation_forest_anomaly",
                severity="medium",
                explanation=(
                    f"Isolation Forest flagged window #{i} as anomalous "
                    f"(score={score:.4f}). Feature vector: "
                    + ", ".join(f"{f}={row.get(f, 0):.2f}" for f in available)
                ),
                metric_values={"if_score": float(score), **{f: float(row.get(f, 0)) for f in available}},
                window_id=i,
            ))
    return anomalies


# ---------------------------------------------------------------------------
# Combined pipeline
# ---------------------------------------------------------------------------

def run_detection(
    enriched_df: pd.DataFrame,
    window_df: pd.DataFrame,
    client_df: pd.DataFrame,
    latency_threshold_ms: float = 500.0,
    zscore_threshold: float = 3.0,
    error_rate_threshold: float = 0.1,
    use_isolation_forest: bool = True,
) -> list[Anomaly]:
    all_anomalies: list[Anomaly] = []

    all_anomalies += detect_burst(window_df, zscore_threshold)
    all_anomalies += detect_high_latency(enriched_df, latency_threshold_ms, zscore_threshold)
    all_anomalies += detect_high_error_rate(window_df, error_rate_threshold)
    all_anomalies += detect_suspicious_clients(client_df)
    all_anomalies += detect_timing_gaps(window_df)
    if use_isolation_forest:
        all_anomalies += detect_isolation_forest(window_df)

    # Sort by severity desc, then timestamp
    all_anomalies.sort(key=lambda a: (-SEVERITY_ORDER.get(a.severity, 0), a.timestamp))
    return all_anomalies


def anomalies_to_df(anomalies: list[Anomaly]) -> pd.DataFrame:
    rows = []
    for a in anomalies:
        rows.append({
            "timestamp": a.timestamp,
            "anomaly_type": a.anomaly_type,
            "severity": a.severity,
            "client_id": a.client_id or "",
            "window_id": a.window_id if a.window_id is not None else "",
            "explanation": a.explanation,
            **{f"metric_{k}": v for k, v in a.metric_values.items()},
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    run_id: str = typer.Option("latest", "--run-id"),
    window_csv: Optional[Path] = typer.Option(None, "--window-csv"),
    client_csv: Optional[Path] = typer.Option(None, "--client-csv"),
    enriched_csv: Optional[Path] = typer.Option(None, "--enriched-csv"),
    latency_threshold: float = typer.Option(500.0, "--latency-threshold"),
    zscore: float = typer.Option(3.0, "--zscore"),
    error_threshold: float = typer.Option(0.1, "--error-threshold"),
    no_if: bool = typer.Option(False, "--no-isolation-forest", help="Disable Isolation Forest"),
) -> None:
    """Run all anomaly detectors and write results to CSV."""
    # Derive default input paths from run_id when not explicitly provided
    _window_csv = window_csv or Path(f"data/processed/window_stats_{run_id}.csv")
    _client_csv = client_csv or Path(f"data/processed/client_stats_{run_id}.csv")
    _enriched_csv = enriched_csv or Path(f"data/processed/enriched_logs_{run_id}.csv")

    def _load(path: Path) -> pd.DataFrame:
        if path.exists():
            df = pd.read_csv(path)
            print(f"[anomaly] Loaded {len(df)} rows from {path}")
            return df
        print(f"[anomaly] WARNING: {path} not found -- skipping.")
        return pd.DataFrame()

    enriched_df = _load(_enriched_csv)
    window_df = _load(_window_csv)
    client_df = _load(_client_csv)

    anomalies = run_detection(
        enriched_df=enriched_df,
        window_df=window_df,
        client_df=client_df,
        latency_threshold_ms=latency_threshold,
        zscore_threshold=zscore,
        error_rate_threshold=error_threshold,
        use_isolation_forest=not no_if,
    )

    print(f"[anomaly] Detected {len(anomalies)} anomalies.")
    for sev in ["critical", "high", "medium", "low"]:
        count = sum(1 for a in anomalies if a.severity == sev)
        if count:
            print(f"  {sev.upper()}: {count}")

    out_df = anomalies_to_df(anomalies)
    out_path = OUTPUT_DIR / f"anomalies_{run_id}.csv"
    out_df.to_csv(out_path, index=False)
    print(f"[anomaly] Results saved -> {out_path}")


if __name__ == "__main__":
    app()
