"""Structured request logging — writes JSONL to data/raw/server_logs.jsonl."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

LOG_PATH = Path("data/raw/server_logs.jsonl")
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()
_start_time = time.time()

# In-memory ring buffer for /metrics endpoint (bounded to last 10 000 entries)
_records: list[dict] = []
_MAX_RECORDS = 10_000


def log_request(
    *,
    request_id: str,
    client_id: str,
    route: str,
    method: str,
    status_code: int,
    latency_ms: float,
    request_bytes: int,
    response_bytes: int,
    error: Optional[str] = None,
    extra: Optional[dict] = None,
) -> None:
    record = {
        "ts": time.time(),
        "request_id": request_id,
        "client_id": client_id,
        "route": route,
        "method": method,
        "status_code": status_code,
        "latency_ms": round(latency_ms, 3),
        "request_bytes": request_bytes,
        "response_bytes": response_bytes,
        "error": error,
        **(extra or {}),
    }
    with _lock:
        _records.append(record)
        if len(_records) > _MAX_RECORDS:
            _records.pop(0)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")


def get_metrics() -> dict:
    """Compute aggregate stats from the in-memory buffer."""
    with _lock:
        records = list(_records)

    if not records:
        return {
            "total_requests": 0,
            "successful_requests": 0,
            "failed_requests": 0,
            "avg_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "requests_per_second": 0.0,
            "error_rate": 0.0,
        }

    latencies = [r["latency_ms"] for r in records]
    successes = sum(1 for r in records if r["status_code"] < 400)
    failures = len(records) - successes
    elapsed = max(time.time() - _start_time, 1.0)

    latencies_sorted = sorted(latencies)
    p95_idx = int(len(latencies_sorted) * 0.95)

    return {
        "total_requests": len(records),
        "successful_requests": successes,
        "failed_requests": failures,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 3),
        "p95_latency_ms": round(latencies_sorted[min(p95_idx, len(latencies_sorted) - 1)], 3),
        "requests_per_second": round(len(records) / elapsed, 4),
        "error_rate": round(failures / len(records), 4),
    }


def get_recent_logs(limit: int = 100) -> list[dict]:
    with _lock:
        return list(_records[-limit:])


def server_uptime() -> float:
    return round(time.time() - _start_time, 2)
