"""Shared pytest fixtures."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

# Import app after setting up env so settings load correctly
from app.main import app


@pytest.fixture(scope="session")
def client():
    """Synchronous TestClient for FastAPI."""
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def sample_infer_payload() -> dict:
    return {
        "client_id": "test-client-001",
        "prompt": "Explain KV-cache in LLM inference.",
        "max_tokens": 64,
        "temperature": 0.7,
    }


@pytest.fixture()
def burst_window_df() -> pd.DataFrame:
    """Synthetic time-window data simulating a burst event."""
    import numpy as np

    rng = np.random.default_rng(42)
    n = 20
    base_rps = 2.0
    data = {
        "window_start": [1_700_000_000.0 + i * 5 for i in range(n)],
        "request_count": [10] * n,
        "avg_latency_ms": rng.normal(120, 15, n).tolist(),
        "p95_latency_ms": rng.normal(200, 25, n).tolist(),
        "error_count": [0] * n,
        "error_rate": [0.0] * n,
        "throughput_rps": [base_rps] * n,
        "rps_zscore": [0.0] * n,
    }
    # Inject a burst at index 10
    data["request_count"][10] = 100
    data["throughput_rps"][10] = 50.0
    data["rps_zscore"][10] = 6.5
    return pd.DataFrame(data)


@pytest.fixture()
def burst_enriched_df() -> pd.DataFrame:
    """Synthetic enriched log data with a latency spike."""
    import numpy as np

    rng = np.random.default_rng(7)
    n = 200
    latencies = rng.normal(120, 20, n).tolist()
    latencies[99] = 2100.0  # inject spike (> threshold_ms * 4 = 2000 for critical)
    data = {
        "ts": [1_700_000_000.0 + i * 0.5 for i in range(n)],
        "client_id": [f"client-{i % 10:04d}" for i in range(n)],
        "route": ["/infer"] * n,
        "status_code": [200] * n,
        "latency_ms": latencies,
        "request_bytes": [200] * n,
        "response_bytes": [300] * n,
        "is_error": [0] * n,
        "latency_zscore": [(lat - 120) / 20 for lat in latencies],
    }
    return pd.DataFrame(data)


@pytest.fixture()
def burst_client_df() -> pd.DataFrame:
    """Synthetic per-client stats with one suspicious client."""
    return pd.DataFrame([
        {"client_id": "client-0000", "total_requests": 80, "avg_latency_ms": 125.0,
         "p95_latency_ms": 200.0, "max_latency_ms": 300.0, "error_count": 20, "error_rate": 0.25},
        {"client_id": "client-0001", "total_requests": 40, "avg_latency_ms": 115.0,
         "p95_latency_ms": 180.0, "max_latency_ms": 250.0, "error_count": 2,  "error_rate": 0.05},
        {"client_id": "client-0002", "total_requests": 35, "avg_latency_ms": 118.0,
         "p95_latency_ms": 185.0, "max_latency_ms": 260.0, "error_count": 1,  "error_rate": 0.03},
    ])
