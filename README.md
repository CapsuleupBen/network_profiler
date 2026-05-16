# AI Inference Network Profiler & Anomaly Detector

> A local Dockerized lab that simulates AI-inference-style workloads, captures
> network behaviour, detects anomalies, and generates interactive HTML reports.
> Built for backend / systems / AI infrastructure roles.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Local / Docker Lab                        │
│                                                                  │
│  ┌──────────────────────┐        ┌───────────────────────────┐  │
│  │  Traffic Simulator   │──HTTP──▶   FastAPI Inference Server │  │
│  │  (async aiohttp)     │        │   /infer  /health         │  │
│  │  • normal            │        │   /metrics /logs          │  │
│  │  • burst             │        │   / (live dashboard)      │  │
│  │  • slow              │        └──────────┬────────────────┘  │
│  │  • suspicious        │                   │ JSONL logs         │
│  │  • mixed             │                   ▼                    │
│  └──────────┬───────────┘        ┌───────────────────────────┐  │
│             │                    │   data/raw/               │  │
│             │ CSV metadata       │   server_logs.jsonl       │  │
│             ▼                    │   simulator_*.csv         │  │
│  ┌──────────────────────┐        └──────────┬────────────────┘  │
│  │  tshark (optional)   │──pcap──▶          │                   │
│  │  Packet Capture      │        ┌──────────▼────────────────┐  │
│  └──────────────────────┘        │   Analysis Pipeline       │  │
│                                  │   analyze_logs.py         │  │
│                                  │   anomaly_detection.py    │  │
│                                  │   report_generator.py     │  │
│                                  └──────────┬────────────────┘  │
│                                             │                   │
│                                  ┌──────────▼────────────────┐  │
│                                  │   data/reports/           │  │
│                                  │   report_*.html  ◀── open │  │
│                                  └───────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## Features

| Component | What it does |
|-----------|-------------|
| **FastAPI server** | Accepts `/infer` JSON requests, logs every request (latency, bytes, status) to JSONL; exposes `/health`, `/metrics`, `/logs`, and a live dashboard |
| **Fake inference engine** | Realistic latency model (base + token-proportional delay) with no external dependencies |
| **OpenAI integration** | Opt-in via `USE_OPENAI=true` + `OPENAI_API_KEY`; falls back to fake model otherwise |
| **Traffic simulator** | Async multi-client simulator with 5 traffic modes: normal, burst, slow, suspicious, mixed |
| **Packet capture** | tshark-based PCAP capture + field extraction to CSV (optional) |
| **Analysis pipeline** | Enriches logs with rolling averages, z-scores, per-client stats, and time-window aggregates |
| **Anomaly detection** | Threshold, z-score, moving-average, suspicious-client, timing-gap, and Isolation Forest detectors |
| **HTML report** | Self-contained report with Plotly charts, anomaly table, KPIs, and rule-based or OpenAI summary |
| **Live dashboard** | Real-time view at `http://localhost:8000/` while the server is running |
| **Docker Compose** | Full containerised setup; data directory mounted for persistence |

---

## Quick Start (local, no Docker)

### Prerequisites

- Python ≥ 3.11
- pip
- (Optional) tshark for packet capture

```bash
# 1. Clone / enter the project
git clone <your-repo-url>
cd ai-inference-network-profiler

# 2. Create virtual environment & install deps
python -m venv venv
source venv/bin/activate          # Windows: .\\venv\\Scripts\\activate
pip install -r requirements.txt

# 3. Configure (copy and edit .env)
cp .env.example .env

# 4. Start the inference server
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Open **http://localhost:8000** for the live dashboard.
Open **http://localhost:8000/docs** for Swagger.

---

## Running an Experiment

### Manual step-by-step

```bash
# Terminal 1 — server (leave running)
python -m uvicorn app.main:app --port 8000

# Terminal 2 — simulate traffic
python -m simulator.traffic_simulator --mode mixed --clients 30 --rpc 15

# Terminal 2 — run analysis
python -m analysis.analyze_logs --run-id latest
python -m analysis.anomaly_detection --run-id latest
python -m analysis.report_generator --run-id latest

# Open the report
open data/reports/report_latest.html   # or start data\reports\report_latest.html on Windows
```

### One-shot script (Linux / macOS / WSL)

```bash
chmod +x scripts/run_experiment.sh
./scripts/run_experiment.sh mixed 30 15
```

### Via Makefile

```bash
make server                    # start server
make simulate-burst            # run burst traffic
make simulate-suspicious       # run suspicious traffic
make analyze                   # run analysis
make report                    # generate HTML report
make full-experiment           # everything in one shot
```

---

## Traffic Modes

| Mode | Description | Use case |
|------|-------------|----------|
| `normal` | 0.2–1.5s delays, 2% errors | Baseline / healthy traffic |
| `burst` | 0–50ms delays, 5% errors | DDoS / thundering-herd simulation |
| `slow` | 2–8s delays, 1% errors | Slow clients / connection exhaustion |
| `suspicious` | 10–100ms, always max tokens, repeated prompts | Resource exhaustion / scanning |
| `mixed` | Variable, 8% errors | Realistic production mix |

---

## Docker Usage

```bash
# Build images
make docker-build
# or: docker compose build

# Start inference server
make docker-server

# Run simulator (in separate terminal)
make docker-simulate

# Run analysis + report
make docker-analyze
```

Reports are written to `./data/reports/` on the host.

---

## Experiment Ideas

### 1. Baseline vs burst comparison

```bash
# Run baseline
python -m simulator.traffic_simulator --mode normal --clients 20 --rpc 20 --run-id baseline
python -m analysis.analyze_logs --run-id baseline
python -m analysis.anomaly_detection --run-id baseline
python -m analysis.report_generator --run-id baseline

# Run burst — observe anomaly spike
python -m simulator.traffic_simulator --mode burst  --clients 50 --rpc 30 --run-id burst
python -m analysis.analyze_logs --run-id burst
python -m analysis.anomaly_detection --run-id burst
python -m analysis.report_generator --run-id burst
```

Compare `data/reports/report_baseline.html` vs `data/reports/report_burst.html`.

### 2. Suspicious client detection

```bash
python -m simulator.traffic_simulator --mode suspicious --clients 5 --rpc 50 --run-id susp
python -m analysis.analyze_logs --run-id susp
python -m analysis.anomaly_detection --run-id susp --error-threshold 0.05
python -m analysis.report_generator --run-id susp
```

### 3. With OpenAI summary

```bash
export OPENAI_API_KEY=sk-...
export USE_OPENAI=true
python -m analysis.report_generator --run-id latest
```

---

## API Reference

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/infer` | POST | Submit AI inference request |
| `/health` | GET | Server health + uptime |
| `/metrics` | GET | Aggregate stats (JSON) |
| `/logs?limit=N` | GET | Recent request logs (JSON) |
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

Sample response:
```json
{
  "client_id": "my-client-01",
  "model": "fake-llm-v1",
  "output": "KV-cache reuse significantly reduces autoregressive decoding latency …",
  "prompt_tokens": 8,
  "completion_tokens": 12,
  "latency_ms": 94.3,
  "request_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6"
}
```

---

## Project Structure

```
ai-inference-network-profiler/
├── app/
│   ├── main.py              # FastAPI app — routes, middleware
│   ├── config.py            # Pydantic settings
│   ├── schemas.py           # Request/response models
│   ├── logging_utils.py     # Structured JSONL logger + metrics buffer
│   ├── fake_model.py        # Simulated inference engine
│   └── openai_model.py      # Optional OpenAI backend
├── simulator/
│   ├── traffic_simulator.py # Async multi-client simulator (CLI)
│   └── scenarios.py         # Traffic scenario definitions
├── capture/
│   ├── capture_tshark.py    # tshark wrapper (CLI)
│   └── parse_capture.py     # Packet CSV → flow features (CLI)
├── analysis/
│   ├── analyze_logs.py      # Log enrichment + aggregation (CLI)
│   ├── anomaly_detection.py # Multi-method anomaly detectors (CLI)
│   └── report_generator.py  # HTML report builder (CLI)
├── dashboard/
│   ├── templates/index.html # Live dashboard template (Jinja2)
│   └── static/style.css     # Catppuccin dark theme
├── data/
│   ├── raw/                 # server_logs.jsonl, simulator CSVs, pcaps
│   ├── processed/           # enriched_logs, window_stats, client_stats, anomalies
│   └── reports/             # report_*.html
├── scripts/
│   └── run_experiment.sh    # End-to-end bash experiment runner
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── requirements.txt
├── .env.example
└── README.md
```

---

## Configuration (`.env`)

| Variable | Default | Description |
|----------|---------|-------------|
| `SERVER_HOST` | `0.0.0.0` | FastAPI bind host |
| `SERVER_PORT` | `8000` | FastAPI bind port |
| `LOG_LEVEL` | `INFO` | Uvicorn log level |
| `USE_OPENAI` | `false` | Enable real OpenAI backend |
| `OPENAI_API_KEY` | *(empty)* | Your OpenAI key |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model for real inference + summaries |
| `LATENCY_THRESHOLD_MS` | `500` | Anomaly threshold for latency |
| `ERROR_RATE_THRESHOLD` | `0.1` | Anomaly threshold for error rate |
| `ZSCORE_THRESHOLD` | `3.0` | Z-score cutoff for all detectors |
| `BURST_WINDOW_SECONDS` | `5` | Window size for burst detection |

---

## Resume Bullet Suggestions

> Copy-paste and tailor to your target role.

- **Designed and built an end-to-end AI inference profiling system** in Python/FastAPI; simulated 50+ concurrent clients generating burst, slow, and adversarial traffic patterns; logged 100% of requests with structured JSONL for downstream analysis.

- **Implemented a multi-method anomaly detection pipeline** (z-score, threshold, moving-average deviation, Isolation Forest) detecting request bursts, latency spikes, high error rates, and suspicious client behaviour with severity classification.

- **Built a tshark-based packet capture module** to extract per-flow network features (packets/s, bytes/s, timing gaps, TCP stream IDs) and correlate them with application-layer metrics.

- **Containerised the full lab with Docker Compose**; server, simulator, and analysis stages run as independent services sharing a mounted data volume, enabling reproducible experiments without cloud infrastructure.

- **Generated self-contained interactive HTML reports** with Plotly charts (latency timeseries, throughput histogram, error rate, anomaly table) and optional OpenAI-powered investigation summaries.

---

## Future Improvements

- [ ] Prometheus + Grafana integration for real-time metrics
- [ ] gRPC inference endpoint alongside HTTP
- [ ] Kubernetes deployment manifests (HPA scaling experiment)
- [ ] eBPF-based capture for kernel-level latency attribution
- [ ] NVIDIA Triton Inference Server as the backend (replace fake model)
- [ ] Automated alerting via Slack/PagerDuty webhook on anomaly severity
- [ ] ML-based baseline learning (rolling window auto-threshold)
- [ ] Load test comparison: compare FastAPI vs Triton vs vLLM under same traffic
- [ ] Export anomaly data to PostgreSQL for historical analysis

---

## License

MIT — free to use and adapt.
