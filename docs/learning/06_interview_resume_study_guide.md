# 06 — Interview & Resume Study Guide

> **How to pitch this project, what interviewers will challenge, role-specific angles, Q&A bank, and what not to overclaim.**

---

## The Project in One Sentence

> "I built a full observability stack for an AI inference service — async load generation, structured logging, multi-method anomaly detection, and automated reporting — that mirrors production monitoring at companies like Anthropic, OpenAI, and Google DeepMind."

That sentence works because:
1. It's specific ("async load generation" > "traffic simulator")
2. It names the domain ("AI inference service")
3. It references production equivalents (the interviewer knows what observability means)
4. It doesn't overclaim (you say "mirrors", not "equals")

---

## The 30-Second Pitch

> "I built a network profiler for AI inference. It has four layers: a FastAPI server that simulates LLM latency with structured request logging, an async multi-client traffic simulator with five traffic patterns including burst and suspicious-client scenarios, a pandas analysis pipeline that computes P95 latency, rolling throughput, and z-scores, and six anomaly detectors including IsolationForest. The whole stack produces a self-contained HTML report. Zero cloud dependencies — runs entirely on localhost."

**Deliver this when asked:** "Tell me about a recent project" / "What have you been working on?"

---

## The 2-Minute Deep Dive

Use this when the interviewer asks "how does that work?"

> "The server is built with FastAPI and Pydantic v2 — every request is validated at the boundary, logged as a JSON line to disk, and also added to a bounded in-memory ring buffer for the live `/metrics` endpoint.
>
> The traffic simulator uses `asyncio` and `aiohttp` with a semaphore to cap concurrency. All clients run concurrently on a single thread through cooperative multitasking — while one client is awaiting a response, the event loop switches to another. I have five traffic modes: normal, burst, slow, suspicious, and mixed.
>
> The analysis pipeline loads the JSONL logs into pandas, computes rolling 5-second window statistics, per-client aggregates, and z-scores. Then six anomaly detectors run: burst detection using z-score on throughput, high-latency detection with severity tiers, error rate detection, suspicious client detection using volume plus error rate correlation, timing gap detection, and IsolationForest on four multivariate features.
>
> Everything is packaged in Docker with a multi-stage build, a health-checked Compose setup, and a three-job GitHub Actions CI pipeline."

---

## Role-Specific Pitches

### Backend / API Engineering

Focus on: FastAPI, Pydantic v2 validation, middleware, async model, JSONL logging, ring buffer, structured error handling.

> "The FastAPI server demonstrates proper API boundary design — Pydantic validates every field constraint before the route logic runs, middleware captures request size without touching the route, and errors are logged before being re-raised with `raise ... from exc` to preserve exception chains."

### ML / AI Infrastructure

Focus on: fake vs real inference backends, async model dispatch, production equivalents (Triton, vLLM), anomaly detection algorithms, P95/P99 metrics.

> "The inference server is backend-agnostic — it dispatches to a fake model or OpenAI via the same interface. The fake model uses `asyncio.sleep` with a Gaussian latency distribution calibrated to real LLM response times. The anomaly detection layer mirrors what ML platform teams build around model serving infrastructure."

### Data Engineering / Analytics

Focus on: pandas pipeline, JSONL parsing, rolling windows, time-indexed DataFrames, z-scores, groupby aggregations, CSV artefacts.

> "The analysis pipeline reads server JSONL logs line-by-line into pandas, sets a datetime index for time-based rolling windows, computes per-client aggregates via groupby, and exports structured CSVs. Each stage is deterministic and re-runnable — given the same input file, the output is always identical."

### DevOps / Platform Engineering

Focus on: Docker multi-stage build, `setcap`, Compose profiles, health checks, GitHub Actions CI matrix, ruff lint, smoke test.

> "The Docker setup uses a multi-stage build to separate the compiler-heavy build stage from the slim runtime image. tshark gets `cap_net_raw` via setcap rather than running the container as root. The Compose file uses health-check-based `depends_on` — no `sleep` hacks. CI runs lint + test matrix (3.11/3.12) + a real smoke test that curls a live server."

---

## Resume Bullets

Pick 3–4 that match the role:

```
• Built a FastAPI inference server with Pydantic v2 validation, structured JSONL logging,
  and in-memory ring buffer for real-time /metrics; 48 pytest tests, 0 ruff lint issues

• Designed an async multi-client traffic simulator (asyncio + aiohttp) with 5 traffic
  scenarios and configurable concurrency caps via asyncio.Semaphore

• Implemented 6 anomaly detectors including z-score burst detection, tiered severity
  latency alerts, and unsupervised IsolationForest on 4 multivariate network metrics

• Packaged the full stack in Docker (multi-stage build, cap_net_raw for tshark),
  Docker Compose with health-checked service dependencies, and 3-job GitHub Actions CI

• Built a pandas analysis pipeline computing P95/P99 latency, rolling throughput RPS,
  and per-client error rates from JSONL server logs; generates self-contained Plotly HTML reports
```

---

## GitHub Repository Description

```
AI Inference Network Profiler — FastAPI LLM simulator, async traffic generator (5 modes),
pandas anomaly detection (6 methods incl. IsolationForest), Plotly reports.
Docker + CI. Python 3.11+, no cloud required.
```

---

## What Interviewers Will Challenge

These are the questions you should be able to answer without hesitation:

### Challenge 1: "Why asyncio.sleep instead of time.sleep?"

> `time.sleep` blocks the OS thread. The entire uvicorn event loop freezes — no other requests are processed while one request is sleeping. `asyncio.sleep` is a coroutine that yields control to the event loop, allowing other requests to proceed concurrently. With 50 concurrent clients and `asyncio.sleep`, all 50 "run" simultaneously on one thread.

### Challenge 2: "What does IsolationForest actually do?"

> IsolationForest builds random decision trees. To isolate a data point, it randomly selects a feature and a split value. Anomalous points — those in sparse regions of the feature space — are isolated in fewer splits (shorter average path length). Normal points require more splits to isolate because they're surrounded by many similar points. The anomaly score is based on the inverse of the average path length across all trees. A score near -1 means anomalous; near +1 means normal.

### Challenge 3: "Your fake model doesn't test real LLM behavior."

> Correct — the fake model tests everything *around* inference: the server's routing logic, latency measurement, request validation, logging, and error handling. These concerns are independent of what the model computes. Swapping `fake_infer` for a real GPU-backed model requires exactly zero changes to `main.py`, `logging_utils.py`, or the analysis pipeline. The interface contract is the point.

### Challenge 4: "How would you scale this to handle 10,000 RPS?"

> Several changes: replace the JSONL file append with an async queue and a dedicated writer coroutine (avoids lock contention). Ship logs to Kafka instead of disk. Replace the ring buffer `/metrics` endpoint with a Prometheus scrape endpoint. Deploy behind a load balancer with multiple uvicorn replicas. The analysis pipeline would need to run on Spark/Flink for streaming aggregation. The anomaly detection algorithms stay the same — they just run on the aggregated data from the streaming layer.

### Challenge 5: "Why not use a real database?"

> For this project, the JSONL file + pandas approach is appropriate for the scale (hundreds to thousands of requests per run). Adding a database would require connection management, migrations, and schema versioning — complexity that doesn't improve the learning value of the project. In production, you'd use TimescaleDB or ClickHouse for time-series log storage.

### Challenge 6: "How do you know your anomaly detectors are accurate?"

> The project validates them through synthetic fixtures: `burst_window_df` has a known burst at index 10 (z-score=6.5), `burst_enriched_df` has a known latency spike at index 99 (2100ms), `burst_client_df` has one known suspicious client (80 requests, 25% error rate). Each test asserts the correct detector fires and the others don't. For production accuracy, you'd need labeled historical data and precision/recall measurement.

### Challenge 7: "What's wrong with using the mean for latency SLOs?"

> Mean latency hides tail behavior. If 95% of requests take 100ms but 5% take 5 seconds, the mean is ~350ms — "acceptable." But 5% of your users are experiencing 5-second responses. P95 shows that 95% of users get sub-100ms responses, and P99 surfaces the 1% who get 5-second responses. SLOs should be defined in terms of P99, not mean, because you care about the user experience at the tail.

---

## Q&A Bank

**Q: What is a ring buffer and why use it here?**
A: A `collections.deque(maxlen=N)` that automatically drops the oldest entry when full. Used for the in-memory metrics store because: it bounds memory usage, enables O(1) append, and allows `/metrics` to return instantly without disk I/O. Production equivalent: Prometheus's in-memory TSDB.

**Q: What is JSONL format?**
A: JSON Lines — one complete JSON object per line. Benefits: streaming-readable (tail -f), single-line corruption doesn't corrupt other records, pandas-loadable with `pd.read_json(lines=True)`. Used by Datadog log agents, Fluent Bit, OpenTelemetry exporters.

**Q: Why does `detect_burst` use OR but `detect_high_latency` uses AND?**
A: Burst detection is intentionally sensitive — either a relative spike (z-score) OR an absolute threshold is enough. High latency detection requires both conditions (above threshold AND statistically unusual) to reduce false positives on systems where high latency is normal baseline behavior.

**Q: What is `pydantic-settings` and why not use `os.getenv()`?**
A: `pydantic-settings`' `BaseSettings` reads from env vars (or `.env`) and validates types automatically. `os.getenv("MAX_TOKENS")` returns a string; you'd need to cast it manually. With `BaseSettings`, `max_tokens: int = 256` is automatically cast, validated, and documented. Same pattern used in production FastAPI apps.

**Q: What is `time.perf_counter()` and why not `time.time()`?**
A: `perf_counter()` is monotonic (never goes backwards), platform-appropriate high resolution, and includes sleep time. `time.time()` is also fine for latency measurement, but `perf_counter()` has higher resolution on Windows and is explicitly designed for measuring elapsed time.

**Q: What does `setcap cap_net_raw` do in the Dockerfile?**
A: Grants the `cap_net_raw` Linux capability to `dumpcap` (tshark's capture helper). Without it, capturing from network interfaces requires root. `setcap` grants the minimum necessary capability to just that binary, following the principle of least privilege.

**Q: What is a BPF filter?**
A: Berkeley Packet Filter — a kernel-level filter expression applied to network packets before they reach userspace. `-f "tcp port 8000"` means "only pass TCP packets where source or destination port is 8000." Runs in the kernel, so unmatched packets are dropped without any Python code ever seeing them.

**Q: Why use a Semaphore in the async simulator?**
A: `asyncio.Semaphore(N)` limits the number of coroutines that can be inside the `async with semaphore:` block simultaneously. Without it, 50 clients × 100 requests = 5,000 simultaneous connections. With `Semaphore(20)`, at most 20 requests are in-flight at any time, which is realistic and prevents overwhelming the server's accept queue.

---

## What NOT to Overclaim

Be honest about these limitations when they come up:

| Don't say | Say instead |
|-----------|------------|
| "Production-grade anomaly detection" | "The same algorithms used in production, at smaller scale" |
| "Handles 10,000 RPS" | "Designed for development/testing scale; I can describe what would change for high throughput" |
| "Detects all types of anomalies" | "Detects six specific anomaly patterns; unseen patterns could be missed" |
| "Tested against real LLM traffic" | "Validated with synthetic fixtures designed to trigger known conditions" |
| "Replaces Datadog" | "Implements the same detection concepts that Datadog uses" |

---

## Study Order Recommendation

1. **Start with doc 01** (Architecture) — get the mental map of all four layers before diving into any code.
2. **Read doc 02** (FastAPI) — the server is the center of gravity; everything connects to it.
3. **Read doc 03** (Simulator) — async Python is the key skill; spend extra time on the event loop model.
4. **Read doc 04** (Analysis & Detection) — this is the most technically dense; come back to it after 01–03.
5. **Skim doc 05** (Reports/Testing/Docker/CI) — focus on the testing patterns and Docker section.
6. **Use doc 06** (this file) — the day before an interview.

---

## Checklist: Are You Ready?

### Architecture
- [ ] Can you draw the four-layer system from memory?
- [ ] Can you name the production equivalent of every component?
- [ ] Can you explain what is real vs simulated?

### FastAPI / Python
- [ ] Can you explain why asyncio.sleep is used in fake_infer?
- [ ] Can you explain what pydantic-settings does?
- [ ] Can you trace a 422 error from bad input to the HTTP response?
- [ ] Can you explain what the ring buffer is and why it has maxlen=10_000?

### Analysis / ML
- [ ] Can you explain P95 latency vs mean latency?
- [ ] Can you explain z-score and what z > 3 means?
- [ ] Can you explain IsolationForest in plain English?
- [ ] Can you explain two false positive scenarios for your detectors?

### Infra / DevOps
- [ ] Can you explain Docker multi-stage builds?
- [ ] Can you explain what setcap cap_net_raw does?
- [ ] Can you explain why the smoke test catches things pytest doesn't?
- [ ] Can you explain what depends_on: condition: service_healthy does?

### Interview Readiness
- [ ] Can you deliver the 30-second pitch confidently?
- [ ] Can you answer all seven "challenger questions" above?
- [ ] Do you know what NOT to overclaim?

---

## NotebookLM Study Prompts (One Per Document)

Use these when creating a NotebookLM notebook with all 6 docs as sources:

**Doc 01 prompt:**
> "Explain the full system architecture of the AI Inference Network Profiler. What are the four layers, what does each one do, and what is the production equivalent of each component? Create a Q&A set covering what is real vs simulated."

**Doc 02 prompt:**
> "Explain the FastAPI server design: all five routes, how Pydantic v2 validation works, the fake vs OpenAI model dispatch, how latency is measured, the JSONL logging system, and the ring buffer. Create five interview questions focused on async Python and API design."

**Doc 03 prompt:**
> "Explain how the async traffic simulator works: the asyncio event loop, how asyncio.gather runs 50 clients concurrently, the role of asyncio.Semaphore, aiohttp connection pooling, and the five traffic scenarios. Include a comparison of each scenario and which anomaly detector it targets."

**Doc 04 prompt:**
> "Explain all six anomaly detectors: what signal each one targets, whether it uses AND or OR conditions and why, how severity is assigned, and a false positive scenario for each. Also explain the key metrics: P95, z-score, throughput_rps, error_rate."

**Doc 05 prompt:**
> "Explain the testing strategy: what each of the three test files covers, what TestClient does, how monkeypatch is used for PROCESSED_DIR, and what the smoke test catches that pytest doesn't. Also explain the Docker multi-stage build and the GitHub Actions CI pipeline."

**Doc 06 prompt:**
> "Generate 10 interview questions about this project, one per major concept, with ideal 2-3 sentence answers. Include one question specifically about IsolationForest, one about asyncio, one about P95 vs mean latency, and one about the Docker setup."
