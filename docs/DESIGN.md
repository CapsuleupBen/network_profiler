# Architecture & Design Decisions

## Overview

The AI Inference Network Profiler is designed around the principle of **local reproducibility** — the entire experiment stack runs on a single machine with no cloud dependencies, no GPU, and no paid APIs. Every component is independently runnable and produces structured outputs that feed the next stage.

---

## Component Design

### 1. FastAPI Inference Server (`app/`)

**Decision: FastAPI over Flask**
FastAPI's async-first design matches AI inference workloads, where I/O-bound latency (model calls, logging) dominates. Pydantic schemas at the boundary enforce contract safety and make the API self-documenting via `/docs`.

**Decision: Fake model with realistic latency model**
The fake model uses `base_ms ~ N(80, 20) + max_tokens * U(0.5, 2.0) * 0.1` to produce realistic latency distributions without any GPU or API call. This lets the profiler study the *system* behaviour (queue saturation, tail latencies, error propagation) independently of model performance.

**Decision: JSONL for server logs**
JSONL (one JSON object per line) is append-friendly, grep-friendly, and trivially loaded by pandas. It survives partial writes (crash-safe) and scales to millions of lines without memory issues.

**Decision: In-memory ring buffer for /metrics**
The 10,000-entry ring buffer provides low-latency access to the live metrics endpoint without hitting disk on every request. The JSONL file is the persistent ground truth; the buffer serves the dashboard.

---

### 2. Traffic Simulator (`simulator/`)

**Decision: aiohttp over requests/httpx**
aiohttp supports connection pool reuse and true async concurrency, which is essential for simulating hundreds of simultaneous clients without spawning hundreds of threads or processes.

**Decision: 5 traffic modes as dataclasses**
`ScenarioConfig` keeps all per-mode parameters in one place (delays, error fraction, max_tokens range). Adding a new scenario is a single dict entry — no code duplication.

**Decision: CSV output for simulator metadata**
The simulator writes per-request records (timestamp, latency, status, bytes) to CSV. This is independent of the server logs and allows cross-referencing: "did the server see the same latency that the client measured?" Discrepancies reveal network overhead or serialization costs.

---

### 3. Packet Capture (`capture/`)

**Decision: tshark over raw Scapy**
tshark is battle-tested, available in Docker, and can filter, decode, and export fields in one command. Scapy is powerful for crafting packets but adds significant complexity for passive capture. tshark is used as a subprocess; the Python code just orchestrates it.

**Decision: Graceful degradation when tshark unavailable**
The capture module prints a friendly message and exits with code 1 rather than crashing the whole pipeline. Analysis can still run from server logs + simulator metadata alone.

---

### 4. Analysis Pipeline (`analysis/`)

**Decision: Pandas over raw SQL**
For the scale of this project (up to ~10,000 requests per run), pandas is faster to develop with and produces intermediate CSVs that are easy to inspect manually. A future improvement would push to PostgreSQL for multi-run historical analysis.

**Decision: Separate enrichment, anomaly detection, and reporting modules**
Each module can be run independently with `python -m analysis.<module>`. This makes debugging easier: if the report is wrong, you can re-run just the report without re-running analysis. It also makes the modules individually testable.

**Decision: Z-score + Isolation Forest hybrid**
Z-score is fast, interpretable, and deterministic — ideal for simple threshold anomalies. Isolation Forest catches multivariate anomalies that no single z-score would flag (e.g. moderate latency + moderate error rate + unusual timing all at once). Combining both gives better recall without sacrificing precision.

---

### 5. Report Generator (`analysis/report_generator.py`)

**Decision: Self-contained HTML (no server required)**
Reports are single `.html` files with Plotly loaded from CDN. They can be opened with any browser, emailed, or attached to a PR comment — no Flask server needed to view them.

**Decision: Optional OpenAI summary fallback**
If `OPENAI_API_KEY` is unset or `USE_OPENAI=false`, the report falls back to a deterministic rule-based summary that is always available. The OpenAI path is opt-in and never blocks the core workflow.

---

## Data Flow

```
Client HTTP requests
        |
        v
FastAPI /infer endpoint
  - validates request schema
  - calls fake_infer() or openai_infer()
  - measures wall-clock latency
  - writes structured record to JSONL via log_request()
  - updates in-memory ring buffer for /metrics
        |
        v
data/raw/server_logs.jsonl
        |
        v
analyze_logs.py
  - loads JSONL into DataFrame
  - adds rolling averages, z-scores, error flags
  - computes per-client and per-time-window aggregates
  - writes: enriched_logs_<run>.csv
             client_stats_<run>.csv
             window_stats_<run>.csv
        |
        v
anomaly_detection.py
  - loads 3 CSVs
  - runs 5+ detectors
  - sorts by severity
  - writes: anomalies_<run>.csv
        |
        v
summary.py
  - aggregates all artefacts into summary_<run>.json
        |
        v
report_generator.py
  - builds interactive HTML with Plotly charts
  - embeds investigation summary
  - writes: reports/report_<run>.html
```

---

## Deliberate Simplifications

| Simplification | Reason | Future fix |
|---|---|---|
| No auth on /infer | Local lab only | Add OAuth2 or API key middleware |
| No persistent DB | pandas is sufficient at this scale | Add PostgreSQL + SQLAlchemy |
| Single-process server | uvicorn single worker | Add gunicorn with multiple workers |
| In-memory metrics buffer | Sufficient for demo | Replace with Prometheus |
| No GPU inference | Avoids hard dependency | Swap fake_model.py for Triton or vLLM client |
