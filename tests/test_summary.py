"""Tests for the experiment summary generator."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from analysis.summary import build_summary


@pytest.fixture()
def populated_processed_dir(tmp_path: Path):
    """Write minimal processed CSV artefacts to a temp dir and monkeypatch PROCESSED_DIR."""
    import analysis.summary as summary_mod

    orig = summary_mod.PROCESSED_DIR
    summary_mod.PROCESSED_DIR = tmp_path

    # Enriched logs
    enriched = pd.DataFrame({
        "ts": [1_700_000_000.0 + i for i in range(100)],
        "client_id": [f"client-{i % 5:04d}" for i in range(100)],
        "latency_ms": [100.0 + i * 0.5 for i in range(100)],
        "request_bytes": [200] * 100,
        "response_bytes": [300] * 100,
        "status_code": [200] * 90 + [422] * 10,
        "is_error": [0] * 90 + [1] * 10,
    })
    enriched.to_csv(tmp_path / "enriched_logs_testrun.csv", index=False)

    # Window stats
    windows = pd.DataFrame({
        "window_start": [1_700_000_000.0 + i * 5 for i in range(20)],
        "request_count": [5] * 20,
        "throughput_rps": [1.0] * 20,
        "avg_latency_ms": [110.0] * 20,
        "p95_latency_ms": [180.0] * 20,
        "error_count": [0] * 20,
        "error_rate": [0.0] * 20,
        "rps_zscore": [0.0] * 20,
    })
    windows.to_csv(tmp_path / "window_stats_testrun.csv", index=False)

    # Client stats
    clients = pd.DataFrame({
        "client_id": [f"client-{i:04d}" for i in range(5)],
        "total_requests": [20, 18, 22, 19, 21],
        "avg_latency_ms": [110.0] * 5,
        "p95_latency_ms": [180.0] * 5,
        "max_latency_ms": [250.0] * 5,
        "error_count": [1, 0, 2, 0, 1],
        "error_rate": [0.05, 0.0, 0.09, 0.0, 0.05],
    })
    clients.to_csv(tmp_path / "client_stats_testrun.csv", index=False)

    # Anomalies
    anomalies = pd.DataFrame({
        "timestamp": [1_700_000_005.0, 1_700_000_010.0],
        "anomaly_type": ["high_latency", "request_burst"],
        "severity": ["high", "critical"],
        "client_id": ["client-0002", ""],
        "window_id": ["", 2],
        "explanation": ["latency spike", "burst"],
        "next_step": ["check logs", "add rate limit"],
    })
    anomalies.to_csv(tmp_path / "anomalies_testrun.csv", index=False)

    yield tmp_path
    summary_mod.PROCESSED_DIR = orig


class TestBuildSummary:
    def test_returns_dict(self, populated_processed_dir):
        s = build_summary("testrun")
        assert isinstance(s, dict)

    def test_run_id_preserved(self, populated_processed_dir):
        s = build_summary("testrun")
        assert s["run_id"] == "testrun"

    def test_request_counts_match(self, populated_processed_dir):
        s = build_summary("testrun")
        assert s["requests"]["total"] == 100
        assert s["requests"]["errors"] == 10

    def test_success_rate_correct(self, populated_processed_dir):
        s = build_summary("testrun")
        assert abs(s["requests"]["success_rate"] - 0.9) < 0.01

    def test_latency_fields_present(self, populated_processed_dir):
        s = build_summary("testrun")
        for key in ("avg", "p95", "p99", "max", "min"):
            assert key in s["latency_ms"]
            assert isinstance(s["latency_ms"][key], float)

    def test_anomaly_counts(self, populated_processed_dir):
        s = build_summary("testrun")
        assert s["anomalies"]["total"] == 2
        assert s["anomalies"]["critical"] == 1
        assert s["anomalies"]["high"] == 1

    def test_top_clients_list(self, populated_processed_dir):
        s = build_summary("testrun")
        assert isinstance(s["top_clients"], list)
        assert len(s["top_clients"]) <= 5
        for c in s["top_clients"]:
            assert "client_id" in c
            assert "total_requests" in c

    def test_traffic_mode_inferred_from_run_id(self, populated_processed_dir):
        import analysis.summary as sm
        s = sm.build_summary("testrun")
        # "testrun" has no known mode prefix
        assert s["traffic_mode"] == "unknown"

    def test_generated_at_present(self, populated_processed_dir):
        s = build_summary("testrun")
        assert "generated_at" in s
        assert "T" in s["generated_at"]

    def test_empty_files_dont_crash(self, tmp_path):
        import analysis.summary as sm
        orig = sm.PROCESSED_DIR
        sm.PROCESSED_DIR = tmp_path
        s = sm.build_summary("nonexistent_run")
        assert s["requests"]["total"] == 0
        sm.PROCESSED_DIR = orig
