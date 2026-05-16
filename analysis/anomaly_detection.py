"""
Anomaly detection pipeline.

Detects:
  - Request bursts        (throughput z-score)
  - High latency          (threshold + z-score)
  - High error rate       (per window)
  - Suspicious clients    (high volume + high error or repeated patterns)
  - Timing gap anomalies  (unusually long pauses then sudden spikes)
  - Optional Isolation Forest on window-level features

Usage:
    python -m analysis.anomaly_detection --run-id latest
    python -m analysis.anomaly_detection --run-id burst_demo --latency-threshold 300
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
    next_step: str         # concrete investigation action
    metric_values: dict
    client_id: str | None = None
    window_id: int | None = None


SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ts_str(ts: float) -> str:
    if not ts:
        return "unknown time"
    return pd.to_datetime(ts, unit="s", utc=True).strftime("%H:%M:%S UTC")


def _ratio_str(value: float, baseline: float) -> str:
    if baseline == 0:
        return "N/A"
    r = value / baseline
    return f"{r:.1f}x"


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

    median_rps = window_df["throughput_rps"].median()

    for idx, row in window_df.iterrows():
        z = float(row.get("rps_zscore", 0))
        rps = float(row.get("throughput_rps", 0))
        count = int(row.get("request_count", 0))
        ts = float(row.get("window_start", 0))

        if z > zscore_threshold or rps > absolute_rps_threshold:
            severity = "critical" if (z > 5 or rps > absolute_rps_threshold * 2) else "high"
            multiplier = _ratio_str(rps, median_rps)
            anomalies.append(Anomaly(
                timestamp=ts,
                anomaly_type="request_burst",
                severity=severity,
                explanation=(
                    f"At {_ts_str(ts)}, the server received {rps:.1f} req/s — "
                    f"{multiplier} above the run median ({median_rps:.1f} req/s). "
                    f"Z-score={z:.2f}, {count} requests in this {5}s window. "
                    f"Burst patterns like this can saturate the inference queue, "
                    f"cause cascading timeouts, and trigger OOM on GPU workers."
                ),
                next_step=(
                    "Add rate limiting (e.g. slowapi) on /infer. "
                    "Inspect client IDs in this window using /logs?limit=200. "
                    "If this is a legitimate load spike, consider horizontal scaling."
                ),
                metric_values={
                    "rps": round(rps, 3),
                    "median_rps": round(median_rps, 3),
                    "zscore": round(z, 3),
                    "request_count": count,
                },
                window_id=int(idx),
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

    overall_p50 = enriched_df["latency_ms"].median()
    overall_avg = enriched_df["latency_ms"].mean()

    flagged = enriched_df[
        (enriched_df["latency_ms"] > threshold_ms) |
        (enriched_df.get("latency_zscore", pd.Series(dtype=float)).abs() > zscore_threshold)
    ]

    for _, row in flagged.iterrows():
        lat = float(row["latency_ms"])
        z = float(row.get("latency_zscore", 0))
        client = str(row.get("client_id", "unknown"))
        ts = float(row.get("ts", 0))
        route = str(row.get("route", "/infer"))
        multiplier = _ratio_str(lat, overall_avg)

        if lat > threshold_ms * 4:
            severity = "critical"
        elif lat > threshold_ms * 2:
            severity = "high"
        else:
            severity = "medium"

        anomalies.append(Anomaly(
            timestamp=ts,
            anomaly_type="high_latency",
            severity=severity,
            explanation=(
                f"Client '{client}' received a {lat:.1f} ms response on {route} "
                f"at {_ts_str(ts)} — {multiplier} the run average ({overall_avg:.1f} ms, "
                f"p50={overall_p50:.1f} ms). Latency z-score={z:.2f}. "
                f"Possible causes: cold-start padding, concurrent request saturation, "
                f"large max_tokens in the request payload, or GIL contention."
            ),
            next_step=(
                f"Check if request max_tokens is unusually large. "
                f"Look for other high-latency requests from '{client}' in /logs. "
                f"Profile uvicorn worker utilisation during this window."
            ),
            metric_values={
                "latency_ms": round(lat, 3),
                "threshold_ms": threshold_ms,
                "overall_avg_ms": round(overall_avg, 3),
                "overall_p50_ms": round(overall_p50, 3),
                "zscore": round(z, 3),
            },
            client_id=client,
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
    for idx, row in flagged.iterrows():
        er = float(row["error_rate"])
        ec = int(row.get("error_count", 0))
        total = int(row.get("request_count", 0))
        ts = float(row.get("window_start", 0))

        if er > 0.5:
            severity = "critical"
        elif er > 0.25:
            severity = "high"
        else:
            severity = "medium"

        anomalies.append(Anomaly(
            timestamp=ts,
            anomaly_type="high_error_rate",
            severity=severity,
            explanation=(
                f"At {_ts_str(ts)}, {ec} of {total} requests failed "
                f"({er * 100:.1f}% error rate, threshold={threshold * 100:.1f}%). "
                f"High error rates during a window indicate either malformed client "
                f"payloads (HTTP 422), server crashes (HTTP 500), or deliberate fuzzing."
            ),
            next_step=(
                "Check /logs for status codes 4xx/5xx in this time window. "
                "If errors are 422, clients are sending malformed payloads — "
                "review request schema and add client-side validation. "
                "If errors are 500, review server logs for tracebacks."
            ),
            metric_values={
                "error_rate": round(er, 4),
                "error_count": ec,
                "request_count": total,
                "threshold": threshold,
            },
            window_id=int(idx),
        ))
    return anomalies


def detect_suspicious_clients(
    client_df: pd.DataFrame,
    high_volume_pct: float = 0.9,
    high_error_threshold: float = 0.15,
) -> list[Anomaly]:
    anomalies = []
    if client_df.empty or "total_requests" not in client_df.columns:
        return anomalies

    vol_threshold = client_df["total_requests"].quantile(high_volume_pct)
    overall_avg_lat = client_df["avg_latency_ms"].mean()

    suspicious = client_df[
        (client_df["total_requests"] >= vol_threshold) &
        (client_df["error_rate"] >= high_error_threshold)
    ]

    for _, row in suspicious.iterrows():
        client = str(row["client_id"])
        total = int(row["total_requests"])
        er = float(row["error_rate"])
        avg_lat = float(row.get("avg_latency_ms", 0))
        p95_lat = float(row.get("p95_latency_ms", 0))
        lat_ratio = _ratio_str(p95_lat, overall_avg_lat)

        anomalies.append(Anomaly(
            timestamp=0.0,
            anomaly_type="suspicious_client",
            severity="high",
            explanation=(
                f"Client '{client}' sent {total} requests (top {int((1 - high_volume_pct)*100)}% "
                f"by volume) with a {er * 100:.1f}% error rate. "
                f"Avg latency: {avg_lat:.1f} ms, P95: {p95_lat:.1f} ms "
                f"({lat_ratio} vs run average). "
                f"High volume + high error rate is a common fingerprint of "
                f"automated scanning, credential stuffing, or misconfigured retry logic."
            ),
            next_step=(
                f"Block or throttle '{client}' at the API gateway level. "
                f"Inspect the request payloads sent by this client via /logs. "
                f"If retries are the cause, implement exponential back-off on the client side."
            ),
            metric_values={
                "total_requests": total,
                "error_rate": round(er, 4),
                "avg_latency_ms": round(avg_lat, 3),
                "p95_latency_ms": round(p95_lat, 3),
            },
            client_id=client,
        ))
    return anomalies


def detect_timing_gaps(
    window_df: pd.DataFrame,
    gap_zscore_threshold: float = 2.5,
) -> list[Anomaly]:
    """Detect unusually long idle gaps between active windows."""
    anomalies = []
    if window_df.empty or "window_start" not in window_df.columns or len(window_df) < 3:
        return anomalies

    gaps = window_df["window_start"].diff().dropna()
    mu = gaps.mean()
    sigma = gaps.std()
    if sigma == 0:
        return anomalies

    z_gaps = (gaps - mu) / sigma
    flagged = z_gaps[z_gaps.abs() > gap_zscore_threshold]

    for idx, z in flagged.items():
        gap_s = float(gaps[idx])
        ts = float(window_df.loc[idx, "window_start"])
        rps_after = float(window_df.loc[idx, "throughput_rps"]) if "throughput_rps" in window_df.columns else 0

        anomalies.append(Anomaly(
            timestamp=ts,
            anomaly_type="timing_gap",
            severity="low" if abs(z) < 3.5 else "medium",
            explanation=(
                f"A {gap_s:.1f}s idle gap was detected before {_ts_str(ts)} "
                f"(z-score={z:.2f} vs normal gap of {mu:.1f}s). "
                f"After the gap, throughput was {rps_after:.1f} req/s. "
                f"Large idle gaps followed by spikes suggest connection interruptions, "
                f"retry storms after back-pressure, or coordinated attack ramp-up."
            ),
            next_step=(
                "Compare the request rate before and after this gap. "
                "Check client connection logs for TCP resets or timeouts. "
                "If bursts follow every gap, clients may be using aggressive retry logic."
            ),
            metric_values={
                "gap_seconds": round(gap_s, 3),
                "zscore": round(float(z), 3),
                "avg_gap_s": round(mu, 3),
                "rps_after": round(rps_after, 3),
            },
        ))
    return anomalies


def detect_isolation_forest(
    window_df: pd.DataFrame,
    contamination: float = 0.05,
) -> list[Anomaly]:
    """Optional Isolation Forest anomaly detection on window features."""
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
    clf = IsolationForest(contamination=contamination, random_state=42, n_estimators=100)
    preds = clf.fit_predict(X)
    scores = clf.decision_function(X)

    for i, (pred, score) in enumerate(zip(preds, scores)):
        if pred == -1:
            row = window_df.iloc[i]
            ts = float(row.get("window_start", 0))
            feat_str = ", ".join(f"{f}={row.get(f, 0):.2f}" for f in available)
            anomalies.append(Anomaly(
                timestamp=ts,
                anomaly_type="multivariate_anomaly",
                severity="medium",
                explanation=(
                    f"Isolation Forest flagged window at {_ts_str(ts)} as anomalous "
                    f"(IF score={score:.4f}; lower = more anomalous). "
                    f"Feature vector: [{feat_str}]. "
                    f"This detector identifies multivariate patterns that no single "
                    f"threshold would catch — e.g. moderate latency + moderate errors "
                    f"+ unusual timing all together."
                ),
                next_step=(
                    "Cross-reference with high-latency and error-rate detectors for "
                    "this window. If isolated, this may be a transient hardware hiccup. "
                    "If it correlates with other anomalies, escalate severity."
                ),
                metric_values={
                    "if_score": round(float(score), 4),
                    **{f: round(float(row.get(f, 0)), 3) for f in available},
                },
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
            "next_step": a.next_step,
            **{f"metric_{k}": v for k, v in a.metric_values.items()},
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    run_id: str = typer.Option("latest", "--run-id"),
    window_csv: Path | None = typer.Option(None, "--window-csv"),
    client_csv: Path | None = typer.Option(None, "--client-csv"),
    enriched_csv: Path | None = typer.Option(None, "--enriched-csv"),
    latency_threshold: float = typer.Option(500.0, "--latency-threshold"),
    zscore: float = typer.Option(3.0, "--zscore"),
    error_threshold: float = typer.Option(0.1, "--error-threshold"),
    no_if: bool = typer.Option(False, "--no-isolation-forest"),
) -> None:
    """Run all anomaly detectors and write results CSV."""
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
            print(f"  {sev.upper():<8}: {count}")

    out_df = anomalies_to_df(anomalies)
    out_path = OUTPUT_DIR / f"anomalies_{run_id}.csv"
    out_df.to_csv(out_path, index=False)
    print(f"[anomaly] Results saved -> {out_path}")


if __name__ == "__main__":
    app()
