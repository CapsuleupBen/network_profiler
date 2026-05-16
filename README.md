# AI Inference Network Profiler & Anomaly Detector

> Simulate realistic AI-inference workloads, capture network behaviour, detect
> anomalies with multiple algorithms, and generate interactive HTML reports —
> all locally, with zero cloud dependencies.

[![CI](https://github.com/benyapoint/ai-inference-network-profiler/actions/workflows/ci.yml/badge.svg)](https://github.com/benyapoint/ai-inference-network-profiler/actions)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## What This Project Demonstrates

This project is designed for roles in **backend engineering, AI infrastructure,
systems programming, and network observability** — specifically positions that value
experience with inference serving, performance profiling, and anomaly detection.

| Skill | Implementation |
|---|---|
| AI inference serving | FastAPI `/infer` endpoint, fake + optional OpenAI backend |
| Async load generation | `aiohttp`-based multi-client simulator, 5 traffic modes |
| Network packet capture | tshark PCAP capture + flow feature extraction |
| Structured observability | JSONL request logs, `/metrics` endpoint, live dashboard |
| Time-series analysis | Rolling averages, z-scores, per-window aggregation (pandas) |
| Anomaly detection | Threshold, z-score, Isolation Forest, timing-gap detectors |
| Backend API design | Pydantic schemas, middleware, async handlers |
| Containerisation | Docker / Compose multi-service lab |
| CI/CD | GitHub Actions: lint (ruff) + pytest + smoke test |

---

## Architecture

```mermaid
flowchart TD
    subgraph Simulator["Traffic Simulator (aiohttp)"]
        S1[normal]
        S2[burst]
        S3[slow]
        S4[suspicious]
        S5[mixed]
    end

    subgraph Server["FastAPI Inference Server :8000"]
        E1[/infer]
        E2[/health]
        E3[/metrics]
        E4[/ dashboard]
    end

    subgraph Capture["Packet Capture (tshark) — optional"]
        C1[PCAP file]
        C2[Flow CSV]
    end

    subgraph Analysis["Analysis Pipeline"]
        A1[analyze_logs.py\nenrich + aggregate]
        A2[anomaly_detection.py\n6 detectors]
        A3[summary.py\nJSON summary]
        A4[report_generator.py\nHTML report]
    end

    subgraph Outputs["Outputs"]
        O1[data/raw/server_logs.jsonl]
        O2[data/processed/*.csv]
        O3[data/processed/summary_*.json]
        O4[data/reports/report_*.html]
    end

    Simulator -->|HTTP POST /infer| Server
    Server --> O1
    Simulator --> O1
    Capture -->|passive| Server
    Capture --> C2
    O1 --> A1
    C2 --> A1
    A1 --> O2
    O2 --> A2
    A2 --> O2
    O2 --> A3
    A3 --> O3
    O2 --> A4
    O3 --> A4
    A4 --> O4
```

---

## Verified Results

The following numbers come from actual test runs on this codebase:

| Scenario | Clients | Requests | Duration | Peak RPS | Anomalies |
|---|---|---|---|---|---|
| Mixed (baseline) | 15 | 120 | 19s | — | 2 (1 medium, 1 low) |
| **Burst** | 40 | **600** | **3.4s** | **96 req/s** | **4 (1 CRITICAL)** |
| Suspicious (scanning) | 5 | 200 | 29s | — | **139 (1 CRITICAL)** |

> Sample data and a pre-generated interactive report are in [`data/sample/`](data/sample/).
> Open [`data/sample/sample_report.html`](data/sample/sample_report.html) in a browser
> to explore the visualisations without running anything.

---

## Quick Start

### Prerequisites

- Python ≥ 3.11
- pip
- Docker + Docker Compose (optional)
- tshark (optional, for packet capture)

### 1. Install

```bash
git clone https://github.com/yourname/ai-inference-network-profiler
cd ai-inference-network-profiler
pip install -r requirements.txt
cp .env.example .env
mkdir -p data/raw data/processed data/reports
```

### 2. Start the server

```bash
# Linux/macOS
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# Windows PowerShell
$env:PYTHONIOENCODING = "utf-8"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open **http://localhost:8000** — live dashboard.
Open **http://localhost:8000/docs** — Swagger UI.

### 3. Run the full demo (all 5 scenarios)

In a second terminal:

```bash
# Linux/macOS
make demo

# Windows PowerShell (make demo equivalent)
$env:PYTHONIOENCODING = "utf-8"
python scripts/demo.py        # or run each scenario manually — see below
```

Reports are written to `data/reports/report_demo_<mode>.html`.

### 4. Or run a single scenario

```bash
# Simulate burst traffic
python -m simulator.traffic_simulator --mode burst --clients 40 --rpc 20 --run-id my_burst

# Analyse
python -m analysis.analyze_logs      --run-id my_burst
python -m analysis.anomaly_detection --run-id my_burst
python -m analysis.summary           --run-id my_burst

# Generate report
python -m analysis.report_generator --run-id my_burst

# Open report
open data/reports/report_my_burst.html    # macOS
start data\reports\report_my_burst.html  # Windows
```

---

## Traffic Modes

| Mode | Delay | Error % | Description |
|---|---|---|---|
| `normal` | 0.2–1.5s | 2% | Baseline healthy traffic |
| `burst` | 0–50ms | 5% | Thundering-herd / DDoS simulation |
| `slow` | 2–8s | 1% | Slow clients, connection exhaustion |
| `suspicious` | 10–100ms | 0% | Repeated max-token prompts, scanning pattern |
| `mixed` | 50ms–3s | 8% | Realistic production blend |

See [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md) for detailed experiment guides.

---

## Anomaly Detectors

| Detector | Method | What it catches |
|---|---|---|
| `detect_burst` | Z-score on RPS | Thundering-herd, DDoS spikes |
| `detect_high_latency` | Threshold + z-score | Server overload, cold starts |
| `detect_high_error_rate` | Window threshold | Malformed payloads, server crashes |
| `detect_suspicious_clients` | Volume × error rate | Scanning, fuzzing, API abuse |
| `detect_timing_gaps` | Z-score on inter-window gaps | Retry storms, connection drops |
| `detect_isolation_forest` | sklearn IsolationForest | Multivariate anomalies |

Each detected anomaly includes a **human-readable explanation** and a **"Next Step"**
field suggesting a concrete investigation action.

---

## API Reference

| Endpoint | Method | Description |
|---|---|---|
| `/infer` | POST | Submit inference request |
| `/health` | GET | Server health + uptime |
| `/metrics` | GET | Aggregate request statistics |
| `/logs?limit=N` | GET | Recent request log records |
| `/` | GET | Live HTML dashboard |
| `/docs` | GET | Swagger UI |

### Sample `/infer` request

```bash
curl -X POST http://localhost:8000/infer \
  -H "Content-Type: application/json" \
  -d '{
    "client_id": "my-client-01",
    "prompt": "Explain KV-cache in LLM inference.",
    "max_tokens": 256,
    "temperature": 0.7
  }'
```

Response:
```json
{
  "client_id": "my-client-01",
  "model": "fake-llm-v1",
  "output": "KV-cache reuse significantly reduces autoregressive decoding latency for long contexts.",
  "prompt_tokens": 8,
  "completion_tokens": 12,
  "latency_ms": 94.3,
  "request_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6"
}
```

---

## Docker

```bash
# Build
docker compose build

# Start server
docker compose up server

# Run simulator
docker compose --profile simulate up simulator

# Run analysis
docker compose --profile analyze up analysis
```

Reports are written to `./data/reports/` on the host.

---

## Development

```bash
# Run tests
make test
# or: python -m pytest tests/ -v

# Lint
make lint
# or: ruff check app/ simulator/ analysis/ capture/ tests/

# Format
make format
# or: ruff format app/ simulator/ analysis/ capture/ tests/
```

---

## Configuration (`.env`)

| Variable | Default | Description |
|---|---|---|
| `SERVER_HOST` | `0.0.0.0` | FastAPI bind host |
| `SERVER_PORT` | `8000` | FastAPI bind port |
| `USE_OPENAI` | `false` | Enable real OpenAI backend |
| `OPENAI_API_KEY` | *(empty)* | Your OpenAI API key |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model for inference + summaries |
| `LATENCY_THRESHOLD_MS` | `500` | Anomaly threshold for latency |
| `ERROR_RATE_THRESHOLD` | `0.1` | Anomaly threshold for error rate |
| `ZSCORE_THRESHOLD` | `3.0` | Z-score cutoff for all detectors |

---

## Project Structure

```
.
├── app/                     # FastAPI server
│   ├── main.py              #   routes, middleware, dashboard
│   ├── config.py            #   pydantic-settings
│   ├── schemas.py           #   request/response models
│   ├── logging_utils.py     #   JSONL logger + metrics buffer
│   ├── fake_model.py        #   realistic fake inference engine
│   └── openai_model.py      #   optional OpenAI backend
├── simulator/               # Async traffic simulator
│   ├── traffic_simulator.py #   CLI entry point
│   └── scenarios.py         #   5 traffic mode configs
├── capture/                 # Packet capture
│   ├── capture_tshark.py    #   tshark subprocess wrapper
│   └── parse_capture.py     #   PCAP -> flow features CSV
├── analysis/                # Analysis pipeline
│   ├── analyze_logs.py      #   log enrichment + aggregation
│   ├── anomaly_detection.py #   6 anomaly detectors
│   ├── summary.py           #   experiment summary JSON
│   └── report_generator.py  #   Plotly HTML report
├── dashboard/               # Live dashboard
│   ├── templates/index.html #   Jinja2 template
│   └── static/style.css     #   dark theme
├── tests/                   # Pytest test suite
├── docs/                    # Extended documentation
│   ├── DESIGN.md            #   architecture decisions
│   ├── EXPERIMENTS.md       #   scenario guides
│   └── TROUBLESHOOTING.md   #   common issues + fixes
├── data/
│   ├── sample/              # Pre-generated sample data + report
│   ├── raw/                 # server logs, simulator CSVs, PCAPs
│   ├── processed/           # enriched CSVs, anomalies, summaries
│   └── reports/             # HTML reports
├── scripts/
│   └── run_experiment.sh    # End-to-end bash runner
├── .github/workflows/ci.yml # GitHub Actions: lint + test + smoke
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── pyproject.toml           # ruff + pytest config
└── requirements.txt
```

---

## Resume Bullet Suggestions

> Copy-paste and adapt to your target role.

- **Built an end-to-end AI inference profiling lab** in Python/FastAPI; simulated 600+ concurrent requests using an async multi-client engine (aiohttp), capturing full request lifecycle metrics (latency, throughput, error rate, payload size) to structured JSONL logs.

- **Implemented a multi-method anomaly detection pipeline** combining z-score thresholds, rolling-average deviation, and Isolation Forest to detect request bursts, tail-latency spikes, high error rates, and suspicious client patterns — each anomaly annotated with severity, explanation, and investigation next steps.

- **Designed a tshark-based network capture module** that extracts per-flow features (packets/s, bytes/s, TCP stream IDs, timing gaps) from PCAP files and correlates them with application-layer request metrics.

- **Generated self-contained interactive HTML reports** with Plotly.js charts (latency timeseries, throughput histogram, error rate, anomaly table, severity breakdown) and optional OpenAI-powered investigation summaries.

- **Containerised the full lab with Docker Compose**; server, simulator, and analysis stages run as health-checked services sharing a mounted data volume, enabling reproducible experiments with a single `docker compose up`.

- **Established CI/CD with GitHub Actions**: ruff lint + format check, pytest suite (32 tests across server endpoints, anomaly detectors, and summary generator), and a live smoke test that starts the server and verifies `/health` and `/infer`.

---

## Limitations

- Server uses a single uvicorn worker — not representative of multi-core production serving
- Fake inference latency model does not account for GPU memory bandwidth or batching effects
- Anomaly thresholds are global, not per-client — a busy client with consistent behaviour will not trigger alerts
- tshark capture requires elevated permissions or a Docker environment
- No persistent storage — all data lives in CSV/JSONL files

---

## Future Improvements

- [ ] Prometheus metrics endpoint + Grafana dashboard
- [ ] NVIDIA Triton Inference Server as the real backend (swap `fake_model.py`)
- [ ] gRPC inference endpoint alongside HTTP for throughput comparison
- [ ] eBPF-based kernel-level latency attribution (USDT probes)
- [ ] Kubernetes deployment manifests + HPA scaling experiments
- [ ] PostgreSQL backend for multi-run historical anomaly tracking
- [ ] Automated alerting via Slack/PagerDuty webhook on CRITICAL severity
- [ ] Per-client adaptive threshold learning (rolling baseline per client_id)

---

## License

MIT — see [LICENSE](LICENSE).
