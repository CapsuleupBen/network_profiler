"""Tests for the anomaly detection pipeline."""
from __future__ import annotations

import pandas as pd

from analysis.anomaly_detection import (
    Anomaly,
    anomalies_to_df,
    detect_burst,
    detect_high_error_rate,
    detect_high_latency,
    detect_suspicious_clients,
    detect_timing_gaps,
    run_detection,
)

# ---------------------------------------------------------------------------
# detect_burst
# ---------------------------------------------------------------------------

class TestDetectBurst:
    def test_flags_high_zscore_window(self, burst_window_df):
        anomalies = detect_burst(burst_window_df, zscore_threshold=3.0)
        assert len(anomalies) >= 1
        types = {a.anomaly_type for a in anomalies}
        assert "request_burst" in types

    def test_burst_severity_critical_on_extreme_zscore(self, burst_window_df):
        anomalies = detect_burst(burst_window_df, zscore_threshold=3.0)
        burst = [a for a in anomalies if a.anomaly_type == "request_burst"]
        assert any(a.severity in ("critical", "high") for a in burst)

    def test_no_false_positive_on_uniform_traffic(self):
        uniform = pd.DataFrame({
            "window_start": [float(i * 5) for i in range(20)],
            "request_count": [10] * 20,
            "throughput_rps": [2.0] * 20,
            "rps_zscore": [0.0] * 20,
        })
        anomalies = detect_burst(uniform, zscore_threshold=3.0)
        assert len(anomalies) == 0

    def test_empty_df_returns_empty(self):
        assert detect_burst(pd.DataFrame()) == []

    def test_explanation_contains_rps(self, burst_window_df):
        anomalies = detect_burst(burst_window_df, zscore_threshold=3.0)
        for a in anomalies:
            assert "req/s" in a.explanation

    def test_next_step_present(self, burst_window_df):
        anomalies = detect_burst(burst_window_df, zscore_threshold=3.0)
        for a in anomalies:
            assert len(a.next_step) > 10


# ---------------------------------------------------------------------------
# detect_high_latency
# ---------------------------------------------------------------------------

class TestDetectHighLatency:
    def test_flags_spike(self, burst_enriched_df):
        anomalies = detect_high_latency(burst_enriched_df, threshold_ms=500.0)
        assert any(a.anomaly_type == "high_latency" for a in anomalies)

    def test_spike_is_critical(self, burst_enriched_df):
        anomalies = detect_high_latency(burst_enriched_df, threshold_ms=500.0)
        critical = [a for a in anomalies if a.severity == "critical"]
        assert len(critical) >= 1

    def test_no_false_positive_on_low_latency(self):
        df = pd.DataFrame({
            "ts": [float(i) for i in range(50)],
            "client_id": ["c"] * 50,
            "route": ["/infer"] * 50,
            "status_code": [200] * 50,
            "latency_ms": [100.0] * 50,
            "request_bytes": [200] * 50,
            "response_bytes": [300] * 50,
            "is_error": [0] * 50,
            "latency_zscore": [0.0] * 50,
        })
        anomalies = detect_high_latency(df, threshold_ms=500.0, zscore_threshold=3.0)
        assert len(anomalies) == 0

    def test_empty_df_returns_empty(self):
        assert detect_high_latency(pd.DataFrame()) == []


# ---------------------------------------------------------------------------
# detect_high_error_rate
# ---------------------------------------------------------------------------

class TestDetectHighErrorRate:
    def test_flags_high_error_window(self):
        df = pd.DataFrame({
            "window_start": [1_700_000_000.0],
            "request_count": [50],
            "error_count": [30],
            "error_rate": [0.6],
        })
        anomalies = detect_high_error_rate(df, threshold=0.1)
        assert len(anomalies) == 1
        assert anomalies[0].severity == "critical"
        assert anomalies[0].anomaly_type == "high_error_rate"

    def test_no_flag_below_threshold(self):
        df = pd.DataFrame({
            "window_start": [1_700_000_000.0],
            "request_count": [100],
            "error_count": [5],
            "error_rate": [0.05],
        })
        anomalies = detect_high_error_rate(df, threshold=0.1)
        assert len(anomalies) == 0

    def test_explanation_mentions_percentage(self):
        df = pd.DataFrame({
            "window_start": [1_700_000_000.0],
            "request_count": [100],
            "error_count": [20],
            "error_rate": [0.2],
        })
        anomalies = detect_high_error_rate(df, threshold=0.1)
        assert "%" in anomalies[0].explanation


# ---------------------------------------------------------------------------
# detect_suspicious_clients
# ---------------------------------------------------------------------------

class TestDetectSuspiciousClients:
    def test_flags_high_volume_high_error(self, burst_client_df):
        anomalies = detect_suspicious_clients(
            burst_client_df, high_volume_pct=0.5, high_error_threshold=0.2
        )
        assert any(a.anomaly_type == "suspicious_client" for a in anomalies)

    def test_client_id_in_anomaly(self, burst_client_df):
        anomalies = detect_suspicious_clients(
            burst_client_df, high_volume_pct=0.5, high_error_threshold=0.2
        )
        susp = [a for a in anomalies if a.anomaly_type == "suspicious_client"]
        assert all(a.client_id is not None for a in susp)

    def test_empty_df_returns_empty(self):
        assert detect_suspicious_clients(pd.DataFrame()) == []


# ---------------------------------------------------------------------------
# detect_timing_gaps
# ---------------------------------------------------------------------------

class TestDetectTimingGaps:
    def test_flags_large_gap(self):
        df = pd.DataFrame({
            "window_start": [0.0, 5.0, 10.0, 100.0, 105.0],  # 90s gap at idx 3
            "throughput_rps": [2.0, 2.0, 2.0, 2.0, 2.0],
        })
        anomalies = detect_timing_gaps(df, gap_zscore_threshold=1.0)
        assert any(a.anomaly_type == "timing_gap" for a in anomalies)

    def test_uniform_gaps_no_anomaly(self):
        df = pd.DataFrame({
            "window_start": [float(i * 5) for i in range(20)],
            "throughput_rps": [2.0] * 20,
        })
        anomalies = detect_timing_gaps(df, gap_zscore_threshold=2.5)
        assert len(anomalies) == 0

    def test_too_few_rows_returns_empty(self):
        df = pd.DataFrame({"window_start": [0.0, 5.0], "throughput_rps": [1.0, 2.0]})
        assert detect_timing_gaps(df) == []


# ---------------------------------------------------------------------------
# run_detection (integration)
# ---------------------------------------------------------------------------

class TestRunDetection:
    def test_returns_list_of_anomalies(self, burst_enriched_df, burst_window_df, burst_client_df):
        result = run_detection(
            enriched_df=burst_enriched_df,
            window_df=burst_window_df,
            client_df=burst_client_df,
            use_isolation_forest=False,
        )
        assert isinstance(result, list)
        assert all(isinstance(a, Anomaly) for a in result)

    def test_sorted_by_severity(self, burst_enriched_df, burst_window_df, burst_client_df):
        result = run_detection(
            burst_enriched_df, burst_window_df, burst_client_df,
            use_isolation_forest=False,
        )
        from analysis.anomaly_detection import SEVERITY_ORDER
        sevs = [SEVERITY_ORDER.get(a.severity, 0) for a in result]
        assert sevs == sorted(sevs, reverse=True)

    def test_anomalies_to_df_has_next_step_column(self, burst_enriched_df, burst_window_df, burst_client_df):
        anomalies = run_detection(
            burst_enriched_df, burst_window_df, burst_client_df,
            use_isolation_forest=False,
        )
        df = anomalies_to_df(anomalies)
        assert "next_step" in df.columns

    def test_all_empty_returns_empty_list(self):
        result = run_detection(
            pd.DataFrame(), pd.DataFrame(), pd.DataFrame(),
            use_isolation_forest=False,
        )
        assert result == []
