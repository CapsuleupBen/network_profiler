# 02 — FastAPI Backend Server

> **Endpoints, schemas, fake vs real models, latency measurement, JSONL logging, ring buffer.**

---

## The Server at a Glance

The server lives in `app/`. It is a standard FastAPI application with five routes, two model backends, and a structured logging system. All inference happens via a single `POST /infer` route; the rest are observability and UI routes.

```
app/
├── config.py          # pydantic-settings: reads .env, typed attributes
├── schemas.py         # Pydantic v2 models for all request/response shapes
├── main.py            # FastAPI app, middleware, 5 routes
├── fake_model.py      # Simulated LLM: asyncio.sleep + random response
├── openai_model.py    # Real OpenAI API: AsyncOpenAI client, optional
└── logging_utils.py   # JSONL file write + in-memory ring buffer
```

---

## Configuration (`app/config.py`)

```python
class Settings(BaseSettings):
    server_host: str = "0.0.0.0"
    server_port: int = 8000
    use_openai: bool = False
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    log_level: str = "INFO"
    latency_threshold_ms: float = 500.0
    burst_zscore_threshold: float = 3.0
    error_rate_threshold: float = 0.15
    ...

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
```

**Key idea:** `pydantic-settings` reads from environment variables (or `.env` file) and validates types automatically. If `LATENCY_THRESHOLD_MS=750` is set in the environment, `settings.latency_threshold_ms` is `750.0` as a float — no manual `os.getenv()` or type casting needed.

**Production equivalent:** AWS Parameter Store / Kubernetes ConfigMaps / Vault secrets — all externalize configuration from code. The pattern is identical.

**Why `extra="ignore"`?** Prevents Pydantic from raising errors when unrelated environment variables exist in the shell.

---

## Schemas (`app/schemas.py`)

Pydantic v2 models define the JSON contract for every endpoint:

```python
class InferenceRequest(BaseModel):
    client_id: str
    prompt: str
    max_tokens: int = Field(default=256, ge=1, le=4096)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    model: str | None = None
    metadata: dict[str, str] = {}
```

```python
class InferenceResponse(BaseModel):
    client_id: str
    model: str
    output: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    request_id: str
```

**What validation does:** If a client sends `temperature: 99.9`, FastAPI returns HTTP 422 with a clear error message — `ensure this value is less than or equal to 2.0`. This is tested in `tests/test_server.py`:

```python
def test_infer_bad_temperature(client, sample_infer_payload):
    payload = {**sample_infer_payload, "temperature": 99.9}
    r = client.post("/infer", json=payload)
    assert r.status_code == 422
```

**Production equivalent:** Pydantic v2 is the same library used by FastAPI in production at scale. The `Field(ge=1, le=4096)` constraints are equivalent to JSON Schema `minimum`/`maximum` validators.

---

## The Five Routes (`app/main.py`)

```mermaid
graph LR
    Client --> GET_health[GET /health]
    Client --> GET_metrics[GET /metrics]
    Client --> GET_logs[GET /logs?limit=100]
    Client --> POST_infer[POST /infer]
    Client --> GET_root[GET /  dashboard]
```

| Route | Purpose | Response model |
|-------|---------|---------------|
| `GET /health` | Liveness check | `HealthResponse` |
| `GET /metrics` | Aggregated stats from ring buffer | `MetricsResponse` |
| `GET /logs` | Last N request records | Raw JSON list |
| `POST /infer` | Run inference, log the request | `InferenceResponse` |
| `GET /` | Serve live HTML dashboard | Jinja2 `HTMLResponse` |

### How `POST /infer` Works (Step by Step)

```python
@app.post("/infer", response_model=InferenceResponse, tags=["inference"])
async def infer(request: Request, payload: InferenceRequest):
    t0 = time.perf_counter()        # 1. Start the clock
    req_id = str(uuid.uuid4())      # 2. Generate a unique request ID

    try:
        result = await _run_inference(payload)   # 3. Dispatch to model
    except Exception as exc:
        # 4. Log errors before re-raising
        log_request(..., status_code=500, error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    latency_ms = (time.perf_counter() - t0) * 1000   # 5. Measure duration
    response_obj = InferenceResponse(...)              # 6. Build response
    response_bytes = len(response_obj.model_dump_json().encode())  # 7. Measure size

    log_request(..., status_code=200, latency_ms=latency_ms, ...)  # 8. Log success
    return response_obj                                             # 9. Return
```

**Why `raise ... from exc`?** ruff rule B904 requires this when re-raising inside an `except` block. It preserves the exception chain so tracebacks show the original cause.

---

## Middleware: Request Body Size

```python
@app.middleware("http")
async def request_size_middleware(request: Request, call_next):
    body = await request.body()
    request.state.body = body
    request.state.request_bytes = len(body)
    response = await call_next(request)
    return response
```

FastAPI middleware wraps every request. This one reads the entire body and stores its byte size on `request.state` so the route handler can log it. The body is buffered — `await request.body()` can be called again in the route handler without re-reading the socket.

**Production equivalent:** NGINX `$request_length` / AWS ALB access logs `request_size` / OpenTelemetry `http.request_content_length`.

---

## Latency Measurement

```python
t0 = time.perf_counter()
# ... inference runs ...
latency_ms = (time.perf_counter() - t0) * 1000
```

`time.perf_counter()` is the right tool:
- Sub-microsecond resolution
- Monotonic (never goes backwards even if system clock adjusts)
- Includes I/O wait (correct — we want end-to-end wall time)

`time.time()` would also give wall time but has lower resolution on some platforms. `time.process_time()` would measure only CPU time, which would exclude the `asyncio.sleep` in `fake_infer` — wrong.

---

## The Fake Model (`app/fake_model.py`)

```python
async def fake_infer(prompt: str, max_tokens: int, temperature: float) -> dict:
    base_ms = random.gauss(80, 20)           # Base latency N(80, 20) ms
    token_ms = max_tokens * random.uniform(0.5, 2.0) * 0.1
    total_ms = max(10.0, base_ms + token_ms)

    await asyncio.sleep(total_ms / 1000)     # Non-blocking delay

    prompt_tokens = len(prompt.split())
    completion_tokens = random.randint(10, min(max_tokens, 200))

    return {
        "model": "fake-llm-v1",
        "output": random.choice(RESPONSES),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "request_id": str(uuid.uuid4()),
        "latency_ms": total_ms,
    }
```

**Why `asyncio.sleep` not `time.sleep`?** `time.sleep` blocks the entire event loop thread. While one request sleeps, no other requests can be processed. `asyncio.sleep` yields control back to the event loop so 50+ concurrent requests can "run" simultaneously on a single thread.

**Why Gaussian for base latency?** Real LLM inference latency is roughly normally distributed around a mean that depends on model size and hardware. Gaussian is the simplest reasonable model.

---

## The Real Model (`app/openai_model.py`)

```python
_client: AsyncOpenAI | None = None

def _get_client(api_key: str) -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=api_key)
    return _client

async def openai_infer(prompt: str, api_key: str, model: str, ...) -> dict:
    client = _get_client(api_key)
    t0 = time.perf_counter()
    response = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=temperature,
    )
    ...
```

**Key design decisions:**
1. **Cached singleton client** — `AsyncOpenAI` manages a connection pool internally; recreating it per request would be wasteful.
2. **Only activated when needed** — `_run_inference()` in `main.py` checks `settings.use_openai and settings.openai_api_key` before importing this module.
3. **Same return dict as `fake_infer`** — the calling code in `main.py` treats both backends identically.

---

## JSONL Logging (`app/logging_utils.py`)

Every request writes one line to a log file in JSON Lines format:

```json
{"ts": 1700000001.234, "request_id": "abc-123", "client_id": "client-0001", "route": "/infer", "method": "POST", "status_code": 200, "latency_ms": 87.4, "request_bytes": 412, "response_bytes": 389, "error": null, "extra": {"prompt_tokens": 8, "completion_tokens": 45, "model": "fake-llm-v1"}}
```

**Why JSON Lines (JSONL)?** One complete JSON object per line. This means:
- You can `tail -f` the file and stream new records in real time.
- You can load it with `pd.read_json(path, lines=True)` without buffering the whole file.
- Failed writes corrupt at most one line; the rest remain valid.

**Thread safety:** `log_request()` uses a `threading.Lock` before writing. FastAPI uses an async event loop (single-threaded) but Python threads can be involved when serving background tasks, so the lock is correct.

```python
_log_lock = threading.Lock()

def log_request(...):
    record = {"ts": time.time(), ...}
    with _log_lock:
        with open(_log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        _ring_buffer.append(record)
```

---

## The Ring Buffer (`app/logging_utils.py`)

```python
from collections import deque
_ring_buffer: deque[dict] = deque(maxlen=10_000)
```

A `deque` with `maxlen` automatically discards the oldest entry when full. This means:
- The `/metrics` and `/logs` endpoints always respond instantly (no disk I/O).
- Memory usage is bounded: 10,000 records × ~500 bytes ≈ 5MB max.
- There is no need to parse the JSONL file on every `/metrics` call.

**Production equivalent:** Prometheus uses in-memory time-series storage with a configurable retention window. The ring buffer is a minimal version of the same concept.

### `get_metrics()` Implementation

```python
def get_metrics() -> dict:
    records = list(_ring_buffer)
    if not records:
        return {...defaults...}
    latencies = [r["latency_ms"] for r in records if r.get("latency_ms") is not None]
    errors = sum(1 for r in records if r.get("status_code", 200) >= 400)
    ...
    p95 = float(np.percentile(latencies, 95)) if latencies else 0.0
    ...
```

P95 is calculated with `np.percentile(latencies, 95)` — this is the same formula used in Prometheus `histogram_quantile`. The difference: Prometheus uses bucketed approximation for efficiency at scale; here we have exact data since the dataset is small.

---

## Lifespan and Startup

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    print(f"[server] Starting ...  (OpenAI={settings.use_openai})")
    yield
    print("[server] Shutting down.")

app = FastAPI(lifespan=lifespan)
```

FastAPI's `lifespan` context manager replaced the older `@app.on_event("startup")` / `@app.on_event("shutdown")` decorators (deprecated in FastAPI 0.95+). Everything before `yield` runs on startup; everything after runs on shutdown. This is where you'd initialize a database connection pool in production.

---

## Common Misconceptions

**"The server can only handle one request at a time."**
False. FastAPI runs on uvicorn's async event loop. While `fake_infer` is `await asyncio.sleep()`-ing, the event loop can process other requests. In tests with 50 concurrent clients, all 50 are "in flight" simultaneously.

**"Pydantic validation is just for documentation."**
False. Pydantic actually raises `ValidationError` (serialized as HTTP 422) when incoming data fails constraints. The `test_infer_bad_temperature` test proves this.

**"`/metrics` reads the log file every time."**
False. It reads from the in-memory ring buffer (`_ring_buffer`). The JSONL file is only read during the offline analysis phase in `analysis/analyze_logs.py`.

**"You need an OpenAI API key to use this project."**
False. `USE_OPENAI=false` (the default) routes all inference to `fake_infer()`. The whole project works with zero external API calls.

---

## Checklist: Things to Understand

- [ ] Can you name all five routes and what each one returns?
- [ ] Can you explain why `asyncio.sleep` is used in `fake_infer` instead of `time.sleep`?
- [ ] Can you explain what the ring buffer is and why `maxlen=10_000`?
- [ ] Can you explain why JSONL format is used for logs?
- [ ] Can you trace a 422 error from bad input data through Pydantic validation?
- [ ] Can you explain what `pydantic-settings` does differently from `os.getenv()`?
- [ ] Can you explain why the OpenAI client is a cached singleton?
- [ ] Can you explain what `time.perf_counter()` measures vs `time.time()`?

---

## What to Say in an Interview

**On FastAPI:**
> "I used FastAPI with Pydantic v2 for automatic request validation and serialization — the same approach used in production ML serving APIs. Every field has typed constraints enforced at the HTTP boundary, so invalid requests are rejected before they touch any application logic."

**On latency measurement:**
> "I used `time.perf_counter()` for sub-millisecond precision. It's monotonic, so it can't go backwards if the system clock adjusts — important for a monitoring system. I measure end-to-end wall time including the `asyncio.sleep`, which is the right definition of latency from the client's perspective."

**On the ring buffer:**
> "I keep a bounded in-memory deque of the last 10,000 requests. The `/metrics` endpoint reads from memory — no disk I/O on the hot path. That's the same idea as Prometheus's in-memory storage. The JSONL file is for offline batch analysis."

---

## NotebookLM Slide Plan

**Slide 1 — Title**
- FastAPI Inference Server: Design and Implementation
- *Visual: directory tree of app/*
- *Speaker notes: We'll cover all five routes, both model backends, validation, logging, and the ring buffer.*

**Slide 2 — Five Routes**
- /health, /metrics, /logs, /infer, /
- Each maps to a production concern: liveness, observability, debugging, inference, monitoring UI
- *Visual: table of routes and response models*
- *Speaker notes: The route design mirrors production ML APIs.*

**Slide 3 — Pydantic Validation**
- InferenceRequest: client_id, prompt, max_tokens (1–4096), temperature (0–2)
- Invalid data -> HTTP 422 before route logic runs
- Proven by test_infer_bad_temperature
- *Visual: code snippet showing Field(ge=1, le=4096)*
- *Speaker notes: Validation at the boundary is a core API design principle.*

**Slide 4 — Fake vs Real Model**
- fake_infer: N(80,20)ms + token overhead, asyncio.sleep, no GPU/API needed
- openai_infer: AsyncOpenAI singleton, same dict return shape
- Swapping models requires zero changes to main.py
- *Visual: two-path diagram through _run_inference()*
- *Speaker notes: The interface contract between components is what makes this extensible.*

**Slide 5 — Async Event Loop**
- asyncio.sleep yields; time.sleep blocks
- 50 concurrent clients on one thread
- IsolationForest runs in thread pool (CPU-bound)
- *Visual: event loop timeline with multiple overlapping requests*
- *Speaker notes: This is a common Python async interview question.*

**Slide 6 — JSONL Logging**
- One JSON object per line: ts, client_id, route, status_code, latency_ms, ...
- Thread-safe with threading.Lock
- tail -f readable; pandas-loadable
- *Visual: sample JSONL line*
- *Speaker notes: JSONL is the format used by Datadog agents and OpenTelemetry log exporters.*

**Slide 7 — Ring Buffer**
- collections.deque(maxlen=10_000)
- /metrics reads from memory, not disk
- ~5MB bounded memory footprint
- P95 = np.percentile(latencies, 95)
- *Visual: diagram of ring buffer with newest entry overwriting oldest*
- *Speaker notes: Prometheus uses the same in-memory approach, just with histogram buckets for approximation at scale.*

**Slide 8 — pydantic-settings**
- BaseSettings reads from .env or environment variables
- Typed attributes, no manual os.getenv()
- extra="ignore" prevents errors from unrelated shell vars
- *Visual: .env file -> Settings class -> settings.latency_threshold_ms*
- *Speaker notes: This pattern is used in every production Python service.*
