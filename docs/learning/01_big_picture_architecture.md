# 01 — Big Picture Architecture

> **What this project is, why it matters, and how all the pieces fit together.**

---

## What Does This Project Do?

This project simulates a **production AI inference service** and then analyzes what happened. Think of it like running a fake OpenAI API server, hammering it with realistic traffic, recording everything, and then using data science to find problems.

At a high level, there are four stages:

```
[Traffic Simulator] --> [Inference Server] --> [Log Files] --> [Analysis + Report]
                                |
                         [Packet Capture]
                         (optional, tshark)
```

Each stage is a real software concern that appears in production ML systems. The project makes each stage concrete and inspectable.

---

## Why This Exists (The Real-World Problem)

When you deploy an LLM in production, you quickly discover that the network layer is a source of major problems:

- **Burst traffic** from a single client can starve other clients.
- **Tail latency** (P95, P99) often diverges wildly from mean latency.
- **Suspicious clients** — same prompt repeated at max tokens — waste GPU budget.
- **Cascading errors** look similar to legitimate load spikes.

Cloud providers like AWS, GCP, and Azure have monitoring products (CloudWatch, Cloud Monitoring, Azure Monitor) that surface these. This project builds the same detection logic from scratch so you understand *how* it works, not just that it exists.

---

## Full System Architecture

```mermaid
flowchart TD
    subgraph Simulator ["simulator/ — Traffic Generator"]
        S1[scenarios.py\nDefines 5 traffic modes]
        S2[traffic_simulator.py\nasyncio + aiohttp\nMulti-client coroutines]
    end

    subgraph Server ["app/ — FastAPI Server"]
        A1[main.py\n5 HTTP routes]
        A2[fake_model.py\nSimulated LLM latency]
        A3[openai_model.py\nReal OpenAI optional]
        A4[logging_utils.py\nJSONL + ring buffer]
        A5[config.py\npydantic-settings]
    end

    subgraph Capture ["capture/ — Packet Analysis"]
        C1[capture_tshark.py\nRuns tshark subprocess]
        C2[parse_capture.py\nFlow feature extraction]
    end

    subgraph Analysis ["analysis/ — Data Pipeline"]
        AN1[analyze_logs.py\npandas: enrich + window]
        AN2[anomaly_detection.py\n6 detectors + IsolationForest]
        AN3[summary.py\nExperiment JSON]
        AN4[report_generator.py\nPlotly HTML report]
    end

    subgraph Output ["data/ — Artefacts"]
        O1[raw/*.jsonl\nServer request logs]
        O2[processed/*.csv\nEnriched data]
        O3[reports/*.html\nStandalone HTML]
        O4[reports/*_summary.json]
    end

    S2 -->|POST /infer| A1
    A1 --> A2
    A1 --> A3
    A1 --> A4
    A4 --> O1
    S2 --> C1
    C1 --> C2
    C2 --> O2
    O1 --> AN1
    AN1 --> AN2
    AN2 --> AN3
    AN3 --> O4
    AN4 --> O3
    AN1 --> AN4
    AN2 --> AN4
    A5 --> A1
```

---

## What Each Layer Does (One Sentence Each)

| Layer | Directory | One-sentence job |
|-------|-----------|-----------------|
| Configuration | `app/config.py` | Reads environment variables and exposes them as typed Python attributes |
| Schemas | `app/schemas.py` | Defines the JSON shape of every request and response (Pydantic v2) |
| Server | `app/main.py` | Handles HTTP routes, measures latency, logs every request |
| Fake model | `app/fake_model.py` | Pretends to be an LLM by sleeping for a realistic random duration |
| Real model | `app/openai_model.py` | Optionally delegates inference to the actual OpenAI API |
| Logger | `app/logging_utils.py` | Writes one JSON line per request and maintains an in-memory ring buffer |
| Simulator | `simulator/traffic_simulator.py` | Fires hundreds of concurrent async HTTP requests at the server |
| Scenarios | `simulator/scenarios.py` | Defines the five traffic patterns (normal, burst, slow, suspicious, mixed) |
| Capture | `capture/capture_tshark.py` | Runs tshark to record raw TCP packets during simulation |
| Parser | `capture/parse_capture.py` | Converts the raw PCAP to per-flow features |
| Analyzer | `analysis/analyze_logs.py` | Loads the JSONL logs into pandas and computes enriched metrics |
| Detector | `analysis/anomaly_detection.py` | Applies 6 detection algorithms to find bursts, spikes, and anomalies |
| Summary | `analysis/summary.py` | Aggregates all outputs into a single experiment JSON |
| Reporter | `analysis/report_generator.py` | Generates a self-contained Plotly HTML report |

---

## Local vs Production Equivalent

This is the most important table to internalize for interviews:

| This project | Production equivalent |
|-------------|----------------------|
| `fake_model.py` sleeping `N(80,20)ms` | Triton Inference Server, vLLM, TensorRT-LLM |
| `app/main.py` FastAPI server | NVIDIA Triton HTTP/gRPC endpoint, or a custom FastAPI wrapper around vLLM |
| `logging_utils.py` JSONL file | Structured logs shipped to Datadog / OpenTelemetry Collector |
| Ring buffer in `logging_utils.py` | Prometheus in-memory metrics (counters, histograms) |
| `/metrics` endpoint | Prometheus `/metrics` scrape endpoint |
| `simulator/traffic_simulator.py` | Locust, k6, or a dedicated load testing service |
| `scenarios.py` traffic modes | Chaos engineering scenarios (Chaos Monkey, AWS Fault Injection) |
| `analysis/anomaly_detection.py` | Datadog anomaly monitors, AWS CloudWatch Anomaly Detection |
| `analysis/report_generator.py` HTML | Grafana dashboards |
| `tshark` subprocess capture | VPC Flow Logs, eBPF-based observability (Cilium, Pixie) |
| Docker Compose | Kubernetes manifests (Deployments + Services) |
| GitHub Actions CI | Jenkins / GitHub Actions / ArgoCD pipelines |

---

## What Is Real vs Simulated

**Real (identical to production):**
- HTTP protocol over TCP (FastAPI uses uvicorn/httptools, same stack as production)
- JSON request/response schema design (Pydantic v2 validation)
- Structured logging (JSON lines format, same as what Datadog ingests)
- Anomaly detection algorithms (z-score, IsolationForest are real ML methods)
- Docker multi-stage build and health checks
- GitHub Actions CI running lint + tests + smoke test

**Simulated/simplified:**
- The LLM model itself (`fake_infer` uses `asyncio.sleep` instead of GPU compute)
- Traffic volume (hundreds of requests in seconds instead of millions per day)
- Network topology (loopback `localhost` instead of load balancer → pod cluster)
- Packet capture only works on real network interfaces, not loopback on macOS (use Docker for capture testing)

---

## Data Flow: A Single Request End-to-End

```mermaid
sequenceDiagram
    participant Sim as Simulator (async)
    participant FastAPI as FastAPI /infer
    participant Model as fake_infer()
    participant Logger as log_request()
    participant Disk as data/raw/*.jsonl

    Sim->>FastAPI: POST /infer {client_id, prompt, max_tokens, temperature}
    FastAPI->>FastAPI: middleware captures body size
    FastAPI->>FastAPI: t0 = time.perf_counter()
    FastAPI->>Model: await fake_infer(prompt, max_tokens, temperature)
    Model->>Model: await asyncio.sleep(latency_ms / 1000)
    Model-->>FastAPI: {model, output, prompt_tokens, completion_tokens, ...}
    FastAPI->>FastAPI: latency_ms = (perf_counter() - t0) * 1000
    FastAPI->>Logger: log_request(req_id, client_id, route, latency_ms, ...)
    Logger->>Disk: append JSON line to .jsonl file
    Logger->>Logger: update ring buffer (deque maxlen=10_000)
    FastAPI-->>Sim: 200 {client_id, model, output, latency_ms, request_id}
```

---

## Why This Architecture Is Interesting

**Separation of concerns** — each directory has one job. You can swap `fake_model.py` for a real GPU-backed model without touching any other file.

**No global mutable state** — the ring buffer and log file are both managed in `logging_utils.py`; no other module writes to them directly.

**Graceful degradation** — if tshark isn't installed, capture exits with code 1 and a helpful message; everything else still runs. If `USE_OPENAI=false`, the fake model runs silently.

**Async throughout** — the server, simulator, and OpenAI client are all async. The fake model uses `asyncio.sleep` (not `time.sleep`) so it yields to the event loop and other requests proceed concurrently.

---

## Common Misconceptions

**"The fake model doesn't test anything real."**
Wrong. The fake model's *behavior* (returning a structured dict with the same keys as a real LLM response) is 100% production-accurate. The analysis pipeline, anomaly detectors, and report generator all work with the same data structures whether the model is fake or real. Swap `USE_OPENAI=true` and nothing in the analysis pipeline changes.

**"This only works on Linux."**
Wrong. The entire project runs on Windows (tested via PowerShell), Linux, and macOS. tshark capture is optional; all analysis runs from logs alone. The Docker path gives Linux semantics on any host.

**"This is just a tutorial app, not a real project."**
The anomaly detection algorithms (z-score burst detection, IsolationForest, P95 latency thresholds) are the same approaches used in production ML infrastructure monitoring. The difference is scale, not method.

---

## Checklist: Things to Understand

- [ ] Can you trace a single request from `simulate_client()` through `fake_infer()` to the JSONL file?
- [ ] Can you name what each top-level directory does without opening any files?
- [ ] Can you explain why `asyncio.sleep` in `fake_model.py` is correct and `time.sleep` would break the server?
- [ ] Can you name the production equivalent of every component in the table above?
- [ ] Can you explain what the ring buffer in `logging_utils.py` is and why it has `maxlen=10_000`?
- [ ] Can you explain the difference between JSONL logs (for analysis) and the ring buffer (for live `/metrics`)?

---

## What to Say in an Interview

**30 seconds:**
> "I built a full observability stack for a simulated AI inference server — traffic generation, structured logging, anomaly detection, and automated reporting. It mirrors what you'd use Datadog or Grafana for in production."

**2 minutes:**
> "The project has four layers: a FastAPI server that simulates LLM latency with structured JSONL logging, an async simulator that generates five types of traffic patterns (normal, burst, suspicious, etc.), a pandas analysis pipeline that computes P95 latency, rolling throughput, and per-client error rates, and six anomaly detectors including a z-score burst detector and IsolationForest. Everything produces a self-contained HTML report. The architecture mirrors production ML observability — same separation of concerns as Prometheus + Grafana + alerting rules, but built from scratch so you understand each layer."

---

## NotebookLM Slide Plan (Max 20 Slides)

**Slide 1 — Title**
- AI Inference Network Profiler: Full-Stack Observability from Scratch
- *Visual: system architecture diagram (Mermaid above)*
- *Speaker notes: This is a project that simulates, captures, and analyzes AI inference traffic. We'll walk through every layer.*

**Slide 2 — The Problem**
- Production LLM APIs have invisible network problems
- Burst traffic, tail latency, suspicious clients, cascading errors
- Cloud providers hide these behind expensive monitoring products
- *Visual: screenshot of a Datadog anomaly alert*
- *Speaker notes: This project makes those detection methods transparent and understandable.*

**Slide 3 — Four-Layer Architecture**
- Traffic Generator -> Server -> Logs -> Analysis
- Each layer maps to a real production component
- Clean separation: swap any layer independently
- *Visual: simplified flowchart (4 boxes with arrows)*
- *Speaker notes: Emphasize that the interfaces between layers are real—JSON over HTTP, JSONL files, CSV DataFrames.*

**Slide 4 — Local vs Production Mapping**
- fake_infer() -> vLLM / Triton Inference Server
- JSONL logging -> Datadog structured logs
- Ring buffer -> Prometheus counters
- *Visual: two-column comparison table*
- *Speaker notes: This mapping is what makes the project credible in an interview.*

**Slide 5 — What Is Real, What Is Simulated**
- Real: HTTP protocol, JSON schemas, anomaly algorithms, Docker, CI
- Simulated: GPU compute (replaced by asyncio.sleep), traffic volume
- *Visual: checkmark vs hourglass icon list*
- *Speaker notes: The point is that swapping the fake model for a real one requires zero changes elsewhere.*

**Slide 6 — Data Flow: One Request**
- Mermaid sequence diagram above
- Middleware captures body size before route handler runs
- perf_counter() for sub-millisecond precision
- *Visual: sequence diagram*
- *Speaker notes: Walk through each arrow and what data is passed.*

**Slide 7 — Why Async Matters**
- asyncio.sleep yields to event loop; time.sleep blocks the whole process
- 50 concurrent clients can run on one thread
- IsolationForest is CPU-bound — runs in thread pool via run_in_executor
- *Visual: async event loop diagram*
- *Speaker notes: This is a common interview question on async Python.*

**Slide 8 — Verified Results**
- 48 tests: all pass
- ruff lint: 0 issues
- GitHub Actions CI: 3 jobs green
- Docker health check: 30s interval
- *Visual: CI badge + test output screenshot*
- *Speaker notes: Proof that the project is production-grade, not demo-grade.*
