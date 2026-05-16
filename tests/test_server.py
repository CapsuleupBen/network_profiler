"""Tests for the FastAPI inference server endpoints."""
from __future__ import annotations

from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

def test_health_returns_200(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200


def test_health_schema(client: TestClient):
    data = client.get("/health").json()
    assert data["status"] == "ok"
    assert "version" in data
    assert "uptime_seconds" in data
    assert isinstance(data["uptime_seconds"], float)


# ---------------------------------------------------------------------------
# /metrics
# ---------------------------------------------------------------------------

def test_metrics_returns_200(client: TestClient):
    resp = client.get("/metrics")
    assert resp.status_code == 200


def test_metrics_schema(client: TestClient):
    data = client.get("/metrics").json()
    required = {
        "total_requests", "successful_requests", "failed_requests",
        "avg_latency_ms", "p95_latency_ms", "requests_per_second", "error_rate",
    }
    assert required.issubset(data.keys())


# ---------------------------------------------------------------------------
# /infer — valid request
# ---------------------------------------------------------------------------

def test_infer_valid_request(client: TestClient, sample_infer_payload):
    resp = client.post("/infer", json=sample_infer_payload)
    assert resp.status_code == 200


def test_infer_response_schema(client: TestClient, sample_infer_payload):
    data = client.post("/infer", json=sample_infer_payload).json()
    assert data["client_id"] == sample_infer_payload["client_id"]
    assert "output" in data and len(data["output"]) > 0
    assert "latency_ms" in data and data["latency_ms"] > 0
    assert "request_id" in data
    assert "model" in data
    assert data["prompt_tokens"] > 0
    assert data["completion_tokens"] > 0


def test_infer_uses_fake_model_by_default(client: TestClient, sample_infer_payload):
    data = client.post("/infer", json=sample_infer_payload).json()
    assert data["model"] == "fake-llm-v1"


def test_infer_respects_max_tokens(client: TestClient):
    payload = {
        "client_id": "test-tokens",
        "prompt": "Hello",
        "max_tokens": 16,
        "temperature": 0.0,
    }
    resp = client.post("/infer", json=payload)
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# /infer — invalid requests (should return 422)
# ---------------------------------------------------------------------------

def test_infer_missing_client_id(client: TestClient):
    resp = client.post("/infer", json={"prompt": "Hello"})
    assert resp.status_code == 422


def test_infer_missing_prompt(client: TestClient):
    resp = client.post("/infer", json={"client_id": "c1"})
    assert resp.status_code == 422


def test_infer_empty_body(client: TestClient):
    resp = client.post("/infer", json={})
    assert resp.status_code == 422


def test_infer_invalid_temperature(client: TestClient):
    resp = client.post("/infer", json={
        "client_id": "c1",
        "prompt": "hi",
        "temperature": 99.9,  # > 2.0
    })
    assert resp.status_code == 422


def test_infer_invalid_max_tokens(client: TestClient):
    resp = client.post("/infer", json={
        "client_id": "c1",
        "prompt": "hi",
        "max_tokens": 0,  # must be >= 1
    })
    assert resp.status_code == 422


def test_infer_non_json_body(client: TestClient):
    resp = client.post(
        "/infer",
        content=b"not-json",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# /logs
# ---------------------------------------------------------------------------

def test_logs_returns_list(client: TestClient, sample_infer_payload):
    client.post("/infer", json=sample_infer_payload)
    data = client.get("/logs?limit=10").json()
    assert isinstance(data, list)
    if data:
        assert "latency_ms" in data[0]
        assert "status_code" in data[0]
