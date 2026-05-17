# 05 — Reports, Dashboard, Testing, Docker & CI

> **How the HTML report is built, the live dashboard, what the 48 tests prove, Docker packaging, and CI pipeline.**

---

## The Plotly HTML Report (`analysis/report_generator.py`)

The report is a standalone HTML file (~140KB) that requires no web server — you open it in a browser. All JavaScript (Plotly.js) is embedded inline.

```mermaid
flowchart LR
    enriched_csv[enriched_logs.csv] --> RG
    window_csv[window_stats.csv] --> RG
    client_csv[client_stats.csv] --> RG
    anomaly_csv[anomalies.csv] --> RG
    RG[report_generator.py\ngenerate_report_async] --> HTML[data/reports/*.html]
```

### Six Chart Functions

| Function | Chart type | What it shows |
|---------|-----------|--------------|
| `_chart_latency_timeseries` | Scatter + rolling avg line | Per-request latency over time |
| `_chart_latency_histogram` | Histogram | Latency distribution |
| `_chart_error_rate` | Bar | Error rate per time window |
| `_chart_throughput` | Bar | RPS per time window |
| `_chart_client_bar` | Horizontal bar | Per-client request counts |
| `_chart_severity_donut` | Pie/donut | Anomaly severity breakdown |

Each function returns an HTML string fragment (not a full HTML page):

```python
fig = go.Figure(...)
return fig.to_html(full_html=False, include_plotlyjs=False)
```

`include_plotlyjs=False` means the Plotly.js library is NOT embedded in each chart fragment — it's embedded once at the top of the report template. This reduces file size from ~6 fragments × 3MB = 18MB to one copy at 3MB total.

### The Report Template

The report is built with a Python f-string template rather than Jinja2 (no server required for report generation). The structure:

```python
REPORT_HTML = """
<!DOCTYPE html>
<html>
<head>
  <script src="https://cdn.plot.ly/plotly-latest.min.js"></script>
  ...CSS (Catppuccin dark theme)...
</head>
<body>
  <h1>AI Inference Network Profiler — {run_id}</h1>
  <!-- KPI cards -->
  <div class="kpi-grid">
    <div class="kpi-card">Total Requests: {total_requests}</div>
    ...
  </div>
  <!-- Charts (6 Plotly HTML fragments) -->
  {latency_timeseries_html}
  {throughput_html}
  ...
  <!-- Anomaly table with next_step column -->
  <!-- Top clients table -->
  <!-- "What This Shows" skills section -->
</body>
</html>
"""
```

### Investigation Summary

```python
def _rule_based_summary(anomalies_df, window_df, client_df) -> str:
    lines = []
    critical = anomalies_df[anomalies_df["severity"] == "critical"]
    if not critical.empty:
        lines.append(f"**Critical anomalies detected:** {len(critical)} events require immediate attention.")
    ...
    return "\n".join(lines)
```

The summary generates markdown bullets that describe what happened in plain English: "3 burst events detected between 14:02 and 14:07, peak throughput 47.3 RPS." This is converted to HTML with a simple `_md_to_html()` helper.

**Optional OpenAI summary:** If `USE_OPENAI=true`, the report generator calls `openai_infer` with the summary statistics and asks for a narrative explanation. If OpenAI is unavailable or raises, the rule-based summary is used as fallback — no hard dependency.

---

## The Live Dashboard (`dashboard/`)

```
dashboard/
├── templates/
│   └── index.html    # Jinja2 template
└── static/
    └── style.css     # Catppuccin Mocha dark theme
```

The dashboard is served at `GET /` (the root route). Unlike the HTML report (which is generated offline from completed run data), the dashboard shows the **live state** of the running server from the ring buffer.

```python
@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    metrics_data = get_metrics()           # From ring buffer
    recent = get_recent_logs(200)          # Last 200 requests
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "metrics": metrics_data, "logs": recent, "uptime": server_uptime()},
    )
```

### How Jinja2 Templating Works

```html
<!-- index.html -->
<div class="kpi-card">
  <span class="kpi-label">Avg Latency</span>
  <span class="kpi-value">{{ metrics.avg_latency_ms | round(1) }}ms</span>
</div>

<script>
const logs = {{ logs | tojson }};
// Plotly scatter chart rendered from this data
Plotly.newPlot('latency-chart', [{
    x: logs.map(r => r.ts),
    y: logs.map(r => r.latency_ms),
    mode: 'markers',
    type: 'scatter'
}]);
</script>
```

`{{ logs | tojson }}` is Jinja2 syntax: `logs` is the Python list of dicts, `| tojson` serializes it to a JSON string safe for embedding in a `<script>` block. Plotly then renders the chart client-side in the browser.

**Production equivalent:** This pattern — server renders initial data into the HTML, JavaScript renders charts client-side — is used by Grafana (server-side data, client-side D3/Flot rendering) and many other monitoring UIs.

---

## The Experiment Summary (`analysis/summary.py`)

```python
def build_summary(run_id: str) -> dict:
    # Load all 4 processed CSVs
    enriched = pd.read_csv(PROCESSED_DIR / f"{run_id}_enriched_logs.csv")
    window = pd.read_csv(PROCESSED_DIR / f"{run_id}_window_stats.csv")
    client = pd.read_csv(PROCESSED_DIR / f"{run_id}_client_stats.csv")
    anomalies = pd.read_csv(PROCESSED_DIR / f"{run_id}_anomalies.csv")

    return {
        "run_id": run_id,
        "generated_at": datetime.utcnow().isoformat(),
        "traffic_mode": _infer_mode(run_id),
        "requests": {
            "total": int(len(enriched)),
            "errors": int(enriched["is_error"].sum()),
            "success_rate": float(1 - enriched["is_error"].mean()),
        },
        "latency_ms": {
            "avg": float(enriched["latency_ms"].mean()),
            "p95": float(enriched["latency_ms"].quantile(0.95)),
            "p99": float(enriched["latency_ms"].quantile(0.99)),
            "max": float(enriched["latency_ms"].max()),
            "min": float(enriched["latency_ms"].min()),
        },
        "throughput": {
            "peak_rps": float(window["throughput_rps"].max()),
            "avg_rps": float(window["throughput_rps"].mean()),
        },
        "anomalies": {
            "total": len(anomalies),
            "critical": int((anomalies["severity"] == "critical").sum()),
            ...
        },
        "top_clients": client.nlargest(5, "total_requests")[...].to_dict("records"),
    }
```

The summary JSON is a single structured object that captures the entire experiment in a machine-readable way. This makes it easy to compare runs: `burst` mode vs `normal` mode vs `suspicious` mode.

---

## Testing (`tests/`)

```
tests/
├── conftest.py              # Shared fixtures
├── test_server.py           # 14 API endpoint tests
├── test_anomaly_detection.py # 23 detector tests
└── test_summary.py          # 11 summary pipeline tests
```

**48 tests total, all passing.**

### What the Tests Actually Prove

**`test_server.py`** proves:
- The server starts correctly (lifespan runs without errors)
- All routes return the correct HTTP status codes
- `InferenceRequest` validation rejects bad inputs (temperature > 2, max_tokens = 0, missing fields)
- The response schema matches `InferenceResponse` (client_id, model, output, latency_ms all present)
- `model == "fake-llm-v1"` (correct backend selected)

**`test_anomaly_detection.py`** proves:
- Each detector fires on synthetic data designed to trigger it
- Each detector does NOT fire on baseline data (no false positives on normal fixtures)
- Severity levels are correctly assigned (2100ms spike → critical, not high)
- `run_detection` returns a sorted list (critical before high before medium)
- `anomalies_to_df` includes the `next_step` column

**`test_summary.py`** proves:
- `build_summary` reads the 4 CSVs correctly
- All fields are present in the returned dict
- Numeric fields are within expected ranges
- `top_clients` list is bounded to 5 entries

### What the Tests Do NOT Prove

- That the server handles sustained load (no performance/soak tests)
- That the anomaly detectors work on real production data (only synthetic fixtures)
- That the HTML report renders correctly in a browser (no browser automation)
- That Docker containers start successfully (tested separately via `make docker-server`)

### Key Testing Patterns

**Session-scoped `TestClient`:**
```python
@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c
```
`TestClient` starts the FastAPI app in-process (no real server needed) and provides a `requests`-style interface. `scope="session"` means one client is created for the entire test run, not one per test — faster.

**Synthetic DataFrame fixtures:**
```python
@pytest.fixture()
def burst_window_df() -> pd.DataFrame:
    data = {"rps_zscore": [0.0] * 20, "throughput_rps": [2.0] * 20, ...}
    data["rps_zscore"][10] = 6.5
    data["throughput_rps"][10] = 50.0
    return pd.DataFrame(data)
```
Instead of running the whole pipeline to generate test data, fixtures create minimal DataFrames that target exactly the condition being tested. Fast, deterministic, no I/O.

**Monkeypatching `PROCESSED_DIR`:**
```python
def test_build_summary(tmp_path, monkeypatch):
    monkeypatch.setattr("analysis.summary.PROCESSED_DIR", tmp_path)
    # Write synthetic CSVs to tmp_path
    # Call build_summary() and assert
```
`tmp_path` is a pytest built-in fixture that provides a fresh temporary directory per test. `monkeypatch.setattr` replaces the module-level constant during the test and restores it after. This avoids touching the real data directory.

---

## Docker (`Dockerfile` + `docker-compose.yml`)

### Multi-Stage Build

```dockerfile
# Stage 1: builder
FROM python:3.11-slim AS builder
WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir -e .

# Stage 2: runtime
FROM python:3.11-slim AS runtime
RUN apt-get update && apt-get install -y tshark && rm -rf /var/lib/apt/lists/*
RUN setcap cap_net_raw,cap_net_admin=eip /usr/bin/dumpcap   # tshark capture without root
COPY --from=builder /usr/local/lib/python3.11 /usr/local/lib/python3.11
COPY . /app
WORKDIR /app
CMD ["python", "-m", "app.main"]
```

**Why multi-stage?** The builder stage installs all build tools and compiles C extensions (numpy, scipy, scikit-learn). The runtime stage copies only the compiled artifacts — no compiler, no build tools. The result is a much smaller image.

**`setcap cap_net_raw`:** tshark needs to read from network interfaces. Normally this requires root. `setcap` grants the specific capability (`cap_net_raw`, `cap_net_admin`) to `dumpcap` (the tshark capture helper) without running the whole container as root. This is the Docker-native pattern for capabilities.

### Docker Compose Services

```yaml
services:
  server:
    build: .
    ports: ["8000:8000"]
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3

  simulator:
    build: .
    profiles: ["simulate"]
    depends_on:
      server: {condition: service_healthy}
    command: python -m simulator.traffic_simulator --mode burst --clients 10

  analysis:
    build: .
    profiles: ["analyze"]
    depends_on:
      server: {condition: service_healthy}
    command: python -m analysis.analyze_logs
```

**Profiles** (`--profile simulate`, `--profile analyze`) let you bring up only the services you need:
- `docker compose up` starts only `server`
- `docker compose --profile simulate up` starts `server` + `simulator`
- `docker compose --profile analyze up` starts `server` + `analysis`

**`depends_on: condition: service_healthy`:** The simulator and analysis containers only start after the server's health check passes. This replaces fragile `sleep 5` hacks.

---

## GitHub Actions CI (`.github/workflows/ci.yml`)

```yaml
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: {python-version: "3.11"}
      - run: pip install ruff
      - run: ruff check .
      - run: ruff format --check .

  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: {python-version: "${{ matrix.python-version }}"}
      - run: pip install -e ".[dev]"
      - run: pytest

  smoke:
    runs-on: ubuntu-latest
    needs: [lint, test]
    steps:
      - uses: actions/checkout@v4
      - run: pip install -e .
      - run: python -m app.main &
      - run: sleep 5
      - run: curl -f http://localhost:8000/health
      - run: |
          curl -f -X POST http://localhost:8000/infer \
            -H "Content-Type: application/json" \
            -d '{"client_id":"ci","prompt":"test","max_tokens":10}' \
            | python -c "import sys,json; d=json.load(sys.stdin); assert d['model']=='fake-llm-v1'"
```

**Three jobs:**
1. **lint** — ruff check (style) + ruff format --check (formatting). Fails if any style issues exist.
2. **test** — pytest on 3.11 and 3.12 (matrix). Fails if any test fails.
3. **smoke** — starts the actual server process and hits the real endpoints. Catches issues that unit tests miss (import errors, startup failures, runtime errors).

**Why a smoke test in addition to unit tests?** The pytest tests use `TestClient`, which starts the app in-process. The smoke test starts a real `uvicorn` server as a subprocess and uses real HTTP — it catches uvicorn configuration errors, port binding issues, and startup-lifecycle bugs.

---

## ruff Linting

ruff is a Rust-based Python linter that replaces flake8, isort, and pyupgrade. It runs in milliseconds.

Key rules enabled in this project:
- `E` (pycodestyle errors) — indentation, whitespace, blank lines
- `F` (pyflakes) — undefined names, unused imports
- `I` (isort) — import order (stdlib -> third-party -> first-party)
- `B` (bugbear) — likely bugs (e.g., raise without `from`, mutable default args)
- `UP` (pyupgrade) — modernize syntax (e.g., `Union[X, Y]` -> `X | Y`)

Rules ignored with justification:
- `E501` — line too long (formatter handles this)
- `B008` — function calls in default args (typer requires this pattern)
- `B905` — `zip()` without `strict=` (sizes always match in our code)
- `C408` — `dict()` call (Plotly API convention)

**0 ruff issues** after the polishing phase — verified with `ruff check . && ruff format --check .`.

---

## Makefile

The Makefile provides short commands for common workflows:

```makefile
server:        uvicorn app.main:app --reload
simulate-burst: python -m simulator.traffic_simulator --mode burst
analyze:       python -m analysis.analyze_logs --run-id demo
report:        python -m analysis.report_generator --run-id demo
test:          pytest
test-fast:     pytest -x --tb=short
lint:          ruff check . && ruff format --check .
docker-server: docker compose up server
```

**`test-fast`** uses `-x` (stop on first failure) to speed up the feedback loop during development.

**`simulate-{normal,burst,slow,suspicious,mixed}`** — one target per scenario, so `make simulate-burst` runs the burst scenario with default settings.

---

## Common Misconceptions

**"Docker multi-stage builds just make the image slightly smaller."**
The size difference can be dramatic. A Python image with compilers (gcc, libffi-dev) is 1–2GB. A slim runtime image with only compiled .so files is 100–300MB. For CI/CD, pulling and pushing smaller images can save minutes per deploy.

**"Unit tests that pass mean the server works."**
Not necessarily. `TestClient` bypasses uvicorn entirely. The smoke test catches issues like: `uvicorn` not installed, port conflict, startup lifecycle error in the lifespan context manager. Both test layers are needed.

**"ruff is just a faster version of flake8."**
ruff also includes isort (import sorting) and pyupgrade (syntax modernization). It's a superset that replaces multiple tools.

**"GitHub Actions tests only run on push."**
By default, the `on:` trigger includes `push` and `pull_request`. Both PRs and direct pushes run the full test suite.

---

## Checklist: Things to Understand

- [ ] Can you explain why `include_plotlyjs=False` is used in chart fragments?
- [ ] Can you explain the difference between the live dashboard and the HTML report?
- [ ] Can you explain what `scope="session"` does for the TestClient fixture?
- [ ] Can you explain why monkeypatching `PROCESSED_DIR` is necessary in `test_summary.py`?
- [ ] Can you explain what Docker multi-stage builds optimize and why?
- [ ] Can you explain what `setcap cap_net_raw` does and why root isn't used instead?
- [ ] Can you explain why the smoke test catches things that pytest doesn't?
- [ ] Can you explain what `depends_on: condition: service_healthy` does?

---

## What to Say in an Interview

**On testing strategy:**
> "I have three test layers: 14 API tests that validate request/response schemas, 23 anomaly detector tests with synthetic DataFrame fixtures, and 11 pipeline integration tests with monkeypatched file paths. Plus a GitHub Actions smoke test that starts a real uvicorn server and hits the endpoints over HTTP — that catches issues the pytest TestClient can't."

**On Docker:**
> "I used a multi-stage build to separate the build environment (with gcc and pip dependencies) from the runtime image. The runtime is a slim Python image with only the compiled packages and source code — no build tools. I grant tshark's capture helper `cap_net_raw` via setcap rather than running the container as root."

**On CI:**
> "Three jobs: lint runs ruff check and format, test runs pytest on Python 3.11 and 3.12 in a matrix, smoke starts the real server and curls the endpoints. The smoke job depends on lint and test passing first, so a lint failure doesn't waste time running tests."

---

## NotebookLM Slide Plan

**Slide 1 — Title**
- Reports, Dashboard, Testing, Docker & CI
- *Visual: screenshot of the HTML report*
- *Speaker notes: This document covers everything that wraps the core analysis: presentation, quality assurance, and deployment.*

**Slide 2 — Plotly HTML Report**
- 6 chart functions returning HTML fragments
- include_plotlyjs=False: one copy of Plotly.js per report
- Self-contained: no server needed to view
- f-string template with Catppuccin dark theme
- *Visual: report screenshot with charts and anomaly table*
- *Speaker notes: A self-contained HTML report is easy to share — email it, commit it, serve it from S3.*

**Slide 3 — Live Dashboard**
- GET / serves Jinja2 template with ring buffer data
- {{ logs | tojson }} embeds Python data into JavaScript
- Plotly renders charts client-side
- Refreshes on page reload (not WebSocket/polling)
- *Visual: dashboard screenshot*
- *Speaker notes: The pattern of server-side data + client-side rendering is used in Grafana and most monitoring UIs.*

**Slide 4 — Test Architecture**
- 48 tests: 14 API, 23 detector, 11 pipeline
- TestClient: in-process, no real server
- Synthetic DataFrame fixtures: fast, deterministic
- monkeypatch PROCESSED_DIR: no real files touched
- *Visual: test count breakdown pie chart*
- *Speaker notes: Each test layer targets a different failure mode.*

**Slide 5 — What Tests Prove vs Don't Prove**
- Prove: schema validation, detector logic, pipeline aggregation
- Don't prove: sustained load, browser rendering, Docker startup
- Smoke test fills the gap for server startup
- *Visual: Venn diagram of what each test layer catches*
- *Speaker notes: Knowing what tests DON'T prove is a senior engineering perspective.*

**Slide 6 — Docker Multi-Stage Build**
- builder: install deps, compile C extensions
- runtime: slim image, only compiled artifacts + source
- setcap cap_net_raw: tshark without root
- Result: 100-300MB image vs 1-2GB with build tools
- *Visual: two-stage Dockerfile diagram*
- *Speaker notes: Multi-stage builds are standard practice for production Python images.*

**Slide 7 — Docker Compose Profiles**
- server: always-on, health-checked
- simulator: --profile simulate, depends_on: service_healthy
- analysis: --profile analyze
- No sleep 5 hacks: health check based startup
- *Visual: compose service dependency diagram*
- *Speaker notes: Profiles let you compose services without bringing everything up at once.*

**Slide 8 — GitHub Actions CI**
- 3 jobs: lint, test (matrix 3.11/3.12), smoke
- smoke: real uvicorn server + curl
- Fails fast: smoke only runs if lint+test pass
- 0 ruff issues, 48/48 tests passing
- *Visual: CI pipeline diagram with job dependencies*
- *Speaker notes: A passing CI pipeline is proof of professional code quality.*
