# 03 — Async Traffic Simulator & Networking

> **How the simulator generates realistic traffic patterns, how async Python works, the five scenarios, and how tshark captures packets.**

---

## What the Simulator Does

The simulator fires HTTP requests at the server — many clients simultaneously, each following a configurable traffic pattern. It is the load-testing layer of the project.

```
simulator/
├── scenarios.py          # 5 traffic mode definitions
└── traffic_simulator.py  # async client coroutines + CLI
```

```
capture/
├── capture_tshark.py     # tshark subprocess wrapper
└── parse_capture.py      # PCAP -> flow features
```

In production, the simulator's role is played by real user traffic. In testing, it is played by tools like Locust or k6. Here, it is a custom async Python script — which means you control every parameter and can inspect every request record.

---

## Async Python: The Core Mental Model

Before diving into the simulator code, you need a solid mental model of Python's async event loop.

```mermaid
sequenceDiagram
    participant EL as Event Loop
    participant C1 as Client 1 coroutine
    participant C2 as Client 2 coroutine
    participant Server as FastAPI server

    EL->>C1: resume()
    C1->>Server: POST /infer (send bytes)
    C1->>EL: await response (yield control)
    EL->>C2: resume()
    C2->>Server: POST /infer (send bytes)
    C2->>EL: await response (yield control)
    Server-->>C1: HTTP 200 (response arrives)
    EL->>C1: resume (response ready)
    C1->>EL: await asyncio.sleep(delay) (yield control)
    Server-->>C2: HTTP 200 (response arrives)
    EL->>C2: resume (response ready)
```

**Key insight:** Only one coroutine runs at a time, but many are *suspended* (waiting for I/O) simultaneously. The event loop switches between them whenever one hits an `await`. This is called **cooperative multitasking** — each coroutine must cooperate by awaiting something.

**Why this matters for the simulator:** 50 clients can all be "in flight" (waiting for the server to respond) at the same time, even though only one Python thread exists. No threads, no GIL contention, minimal overhead.

---

## The Five Traffic Scenarios (`simulator/scenarios.py`)

```python
@dataclass
class ScenarioConfig:
    name: str
    min_delay_s: float      # Min delay between requests (seconds)
    max_delay_s: float      # Max delay between requests (seconds)
    error_fraction: float   # Fraction of requests that are malformed
    max_tokens_range: tuple[int, int]
    temperature_range: tuple[float, float]
    extra_meta: dict        # Added to request metadata
```

| Scenario | Delay | Error % | max_tokens | What it simulates |
|----------|-------|---------|------------|------------------|
| `normal` | 0.5–2.0s | 2% | 64–512 | Typical mixed traffic |
| `burst` | 0.0–0.1s | 5% | 256–1024 | DDoS or viral event spike |
| `slow` | 3.0–8.0s | 1% | 256–512 | Low-priority batch clients |
| `suspicious` | 0.1–0.3s | 0% | always 4096 | Scraper / resource abuser |
| `mixed` | varies | varies | varies | Heterogeneous production mix |

### How Scenarios Affect Latency

Because `fake_infer` uses `max_tokens` in its latency formula:

```python
token_ms = max_tokens * random.uniform(0.5, 2.0) * 0.1
```

The `suspicious` scenario (always `max_tokens=4096`) produces significantly longer latencies (4096 × ~1ms ≈ 400ms extra) compared to `normal` (max 512 × ~1ms ≈ 51ms extra). This simulates how long-context requests consume more GPU time in real LLMs.

### Building a Request Payload

```python
def build_payload(client_id: str, scenario: ScenarioConfig, request_index: int
                  ) -> tuple[dict | str, bool]:
    """Returns (payload, is_bad_request)."""
    is_bad = random.random() < scenario.error_fraction
    if is_bad:
        return '{"broken": true', True   # Intentionally malformed JSON

    return {
        "client_id": client_id,
        "prompt": random.choice(PROMPTS),
        "max_tokens": random.randint(*scenario.max_tokens_range),
        "temperature": random.uniform(*scenario.temperature_range),
        "metadata": {"scenario": scenario.name, **scenario.extra_meta},
    }, False
```

The `is_bad` path returns a string of intentionally broken JSON — this triggers a 422 error from FastAPI, which is then logged and contributes to the client's error rate in the analysis phase.

---

## The Simulator Coroutines (`simulator/traffic_simulator.py`)

### Single Client (`simulate_client`)

```python
async def simulate_client(
    client_id: str,
    scenario: ScenarioConfig,
    rpc: int,               # requests per client
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    base_url: str,
) -> list[dict]:
    records = []
    for i in range(rpc):
        payload, is_bad = build_payload(client_id, scenario, i)

        async with semaphore:          # Enforce global concurrency cap
            t0 = time.perf_counter()
            try:
                async with session.post(f"{base_url}/infer", ...) as resp:
                    body = await resp.json()
                    status = resp.status
            except aiohttp.ClientError as e:
                status, body = 0, {"error": str(e)}
            latency_ms = (time.perf_counter() - t0) * 1000

        records.append({
            "client_id": client_id,
            "request_index": i,
            "status_code": status,
            "latency_ms": latency_ms,
            "is_bad_request": is_bad,
            ...
        })

        delay = random.uniform(scenario.min_delay_s, scenario.max_delay_s)
        await asyncio.sleep(delay)    # Cooperative yield between requests

    return records
```

### The Semaphore Pattern

```python
semaphore = asyncio.Semaphore(concurrency)
```

Without a semaphore, 50 clients each sending 100 requests = 5,000 simultaneous connections to the server. The semaphore caps the number of *active* requests at any moment (default: 20). This is realistic — real clients have TCP connection pool limits.

```mermaid
graph LR
    C1[Client 1] -->|acquire semaphore| S{Semaphore\ncap=20}
    C2[Client 2] -->|acquire semaphore| S
    C3[Client 3] -->|waiting...| S
    S -->|POST /infer| Server
    S -->|release| C3
```

**Production equivalent:** `asyncio.Semaphore` mirrors the `max_connections` setting in a connection pool (SQLAlchemy pool, aiohttp connector, httpx limits). In Kubernetes, this maps to `maxConcurrent` in a rate limiter or the connection limits in an Ingress controller.

### Running All Clients (`run_simulation`)

```python
async def run_simulation(
    mode: str,
    clients: int,
    rpc: int,
    url: str,
    concurrency: int,
    run_id: str,
) -> list[dict]:
    scenario = SCENARIOS[mode]
    semaphore = asyncio.Semaphore(concurrency)

    connector = aiohttp.TCPConnector(limit=concurrency * 2)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [
            simulate_client(f"client-{i:04d}", scenario, rpc, session, semaphore, url)
            for i in range(clients)
        ]
        results = await asyncio.gather(*tasks)  # All clients run concurrently

    return [rec for client_records in results for rec in client_records]
```

`asyncio.gather(*tasks)` starts all client coroutines simultaneously and waits for all to complete. The return value is a list of results in the same order as the input tasks.

**One `ClientSession` shared across all clients** — this is critical. `aiohttp.ClientSession` manages the underlying TCP connection pool. Creating one per client would create and tear down 50 connection pools, which is slow and defeats the purpose of connection pooling.

---

## Connection Pooling: Why It Matters

```mermaid
sequenceDiagram
    participant C as aiohttp ClientSession
    participant Pool as TCP Connection Pool
    participant Server as FastAPI

    C->>Pool: request connection
    Pool->>Server: TCP SYN (new connection)
    Server-->>Pool: TCP SYN-ACK
    Pool-->>C: connection ready
    C->>Server: HTTP POST /infer
    Server-->>C: HTTP 200
    C->>Pool: release connection (keep-alive)
    Note over Pool: Connection is reused
    C->>Pool: request connection (same server)
    Pool-->>C: existing connection (no TCP handshake!)
    C->>Server: HTTP POST /infer (next request)
```

Without connection pooling, every request requires a TCP three-way handshake (~1ms on localhost, ~50ms+ in production). With connection pooling (HTTP keep-alive), the handshake only happens once per connection.

**Production equivalent:** `httpx.AsyncClient` (Python), the `http.Agent` in Node.js, `okhttp3.OkHttpClient` in Java — all implement connection pooling.

---

## Packet Capture (`capture/capture_tshark.py`)

tshark is the CLI version of Wireshark. The simulator can optionally trigger a packet capture while traffic runs.

```python
def capture_with_tshark(interface: str, port: int, duration: int, output_pcap: Path) -> Path:
    cmd = [
        "tshark",
        "-i", interface,         # Network interface (lo / eth0 / any)
        "-f", f"tcp port {port}", # BPF filter: only this port
        "-a", f"duration:{duration}",  # Auto-stop after N seconds
        "-w", str(output_pcap),  # Write raw PCAP to file
        "-q",                    # Quiet: no per-packet stdout
    ]
    subprocess.run(cmd, timeout=duration + 10, check=True)
```

**BPF filter (`-f "tcp port 8000"`):** Berkeley Packet Filter — runs in the kernel, so only matching packets reach userspace. This is the same filter syntax used in tcpdump.

**PCAP format:** The raw binary format that stores packet headers + payloads. Can be opened in Wireshark for manual analysis.

### Field Extraction (`capture/capture_tshark.py::extract_fields_tshark`)

```python
fields = [
    "frame.time_epoch",  # Unix timestamp
    "ip.src",            # Source IP
    "ip.dst",            # Destination IP
    "tcp.srcport",       # Source port
    "tcp.dstport",       # Destination port
    "frame.len",         # Packet size in bytes
    "ip.proto",          # IP protocol number (6 = TCP)
    "tcp.flags",         # SYN, ACK, FIN, RST flags as hex
    "tcp.stream",        # Stream ID (groups packets by TCP connection)
]
```

This produces a CSV with one row per packet. The `-T fields` mode extracts named dissector fields — Wireshark has thousands of these for every protocol imaginable.

### Flow Features (`capture/parse_capture.py`)

```python
def compute_flow_features(df: pd.DataFrame, window_s: float = 1.0) -> pd.DataFrame:
    """Group packets into time windows and compute flow statistics."""
    df["window"] = (df["time_epoch"] // window_s).astype(int)
    grouped = df.groupby("window").agg(
        pkt_per_sec=("frame_len", "count"),
        bytes_per_sec=("frame_len", "sum"),
        timing_gap_ms=("time_epoch", lambda x: x.diff().mean() * 1000),
    )
    return grouped
```

**pkt_per_sec** and **bytes_per_sec** are the two core network metrics. A burst event shows as a spike in `pkt_per_sec`. A bandwidth-exhaustion event shows as a spike in `bytes_per_sec`.

**timing_gap_ms** — the average time between consecutive packets in a window. Unusually regular gaps (near-zero variance) can indicate automated/scripted clients; unusually large gaps indicate throttled or struggling clients.

---

## Graceful Degradation

```python
def _tshark_available() -> bool:
    return shutil.which("tshark") is not None

@app.command()
def main(...):
    if not _tshark_available():
        print("[capture] ERROR: tshark not found.\n  Linux/WSL: sudo apt install tshark\n  ...")
        raise typer.Exit(code=1)
```

`shutil.which("tshark")` checks if tshark is on the PATH — same as the shell's `which tshark`. If it's not found, the capture module exits with a helpful error message. The analysis pipeline can still run from simulator-generated JSONL logs alone.

---

## Traffic Modes and Anomaly Detectability

Each traffic mode is designed to trigger different anomaly detectors:

| Mode | Triggers |
|------|---------|
| `burst` | `detect_burst` (z-score spike in RPS), `detect_isolation_forest` |
| `slow` | `detect_timing_gaps` (large inter-request gaps) |
| `suspicious` | `detect_suspicious_clients` (high volume + high error rate from one client) |
| `normal` | No anomalies expected (baseline) |
| `mixed` | All detectors, multiple anomaly types |

This design mirrors how chaos engineering works: each experiment targets a specific failure mode, and the monitoring system must correctly identify it.

---

## Common Misconceptions

**"asyncio means multi-threading."**
No. `asyncio` is single-threaded cooperative multitasking. All coroutines run on one thread. The concurrency comes from yielding at I/O boundaries (`await`), not from parallel execution. True parallelism (for CPU-bound work like IsolationForest) uses `loop.run_in_executor()` which spawns OS threads or processes.

**"More clients = more parallelism."**
Only up to the semaphore limit and the server's capacity. Adding 500 clients with a semaphore of 20 just means 480 clients are always waiting. The effective throughput is bounded by the server's request-processing rate, not the client count.

**"tshark captures must happen on the same machine as the server."**
Yes, for localhost traffic, tshark must run on the same host. In production, you'd use sidecar-based capture (tcpdump in a sidecar container) or VPC Flow Logs at the network fabric level.

**"The simulator log and the server log are the same thing."**
No. The simulator writes `data/raw/*_sim.csv` — one row per request from the *client's* perspective (status code, latency as measured by the client). The server writes `data/raw/*.jsonl` — one line per request from the *server's* perspective (latency as measured by the server, request/response bytes). The server-side log is the one used for analysis because it has more fields.

---

## Checklist: Things to Understand

- [ ] Can you explain cooperative multitasking and why `asyncio.sleep` cooperates but `time.sleep` doesn't?
- [ ] Can you explain what `asyncio.Semaphore` does and why it's needed?
- [ ] Can you explain why one `ClientSession` is shared across all clients?
- [ ] Can you name all five traffic scenarios and what each one triggers in the anomaly detector?
- [ ] Can you explain the BPF filter syntax `-f "tcp port 8000"`?
- [ ] Can you explain what `tcp.stream` captures in the tshark CSV output?
- [ ] Can you explain the difference between `pkt_per_sec` and `bytes_per_sec` as network metrics?
- [ ] Can you explain the difference between the simulator CSV and the server JSONL log?

---

## What to Say in an Interview

**On async Python:**
> "I used asyncio with aiohttp to run 50 concurrent clients on a single thread. Each client coroutine yields to the event loop at every `await` — so while client 1 is waiting for a server response, clients 2 through 50 can be sending their next requests. No threads, no GIL contention."

**On the semaphore:**
> "I used `asyncio.Semaphore` to cap active connections at 20, which mirrors what a real connection pool does. Without it, 50 clients × 100 requests would open 5,000 simultaneous connections, which would hammer the server's accept queue."

**On tshark:**
> "I wrapped tshark in a subprocess call with a BPF filter to capture only port-8000 TCP traffic. The output is a PCAP file, which I then process with a second tshark invocation to extract named fields into CSV — frame timestamps, IP addresses, port numbers, packet sizes, and TCP stream IDs."

---

## NotebookLM Slide Plan

**Slide 1 — Title**
- Async Traffic Simulator & Network Capture
- *Visual: mermaid sequenceDiagram of event loop above*
- *Speaker notes: We'll cover async Python internals, the five traffic scenarios, connection pooling, and tshark capture.*

**Slide 2 — Cooperative Multitasking**
- One thread, many coroutines
- Yield at every await: I/O waiting ≠ CPU blocking
- asyncio.sleep(0) yields without any real delay
- *Visual: event loop timeline with interleaved coroutines*
- *Speaker notes: This is the most important concept to internalize. Draw it out.*

**Slide 3 — The Five Scenarios**
- normal, burst, slow, suspicious, mixed
- Each defined by delay range, error fraction, max_tokens range
- Suspicious: always max_tokens=4096 (resource exhaustion simulation)
- *Visual: table of scenarios with key parameters*
- *Speaker notes: Each scenario is designed to trigger a specific anomaly detector.*

**Slide 4 — asyncio.gather and Semaphore**
- gather(*tasks): start all clients simultaneously
- Semaphore(20): cap active connections
- One ClientSession shared across all clients (connection pool)
- *Visual: diagram of semaphore blocking clients*
- *Speaker notes: The semaphore pattern is used in every production async Python service.*

**Slide 5 — aiohttp Connection Pooling**
- TCPConnector(limit=N): one pool, reused connections
- HTTP keep-alive: no handshake on subsequent requests
- Production equivalent: httpx.AsyncClient, okhttp3
- *Visual: sequence diagram of TCP connection reuse*
- *Speaker notes: Without pooling, each request pays TCP handshake overhead.*

**Slide 6 — tshark Packet Capture**
- subprocess.run(tshark -i lo -f "tcp port 8000" -w out.pcap)
- BPF filter runs in kernel — only matching packets reach Python
- 9 fields extracted: time_epoch, src/dst IP, src/dst port, frame.len, tcp.stream
- *Visual: diagram of packet flowing through BPF filter*
- *Speaker notes: tshark is the CLI of Wireshark. Same dissectors, same filters.*

**Slide 7 — Flow Features**
- pkt_per_sec, bytes_per_sec, timing_gap_ms per 1-second window
- Burst: spike in pkt_per_sec
- Automation: near-zero variance in timing_gap_ms
- *Visual: time-series chart of pkt_per_sec with burst spike*
- *Speaker notes: These are the same metrics cloud VPC flow logs expose.*

**Slide 8 — Production Equivalents**
- asyncio + aiohttp -> Locust / k6 load testing
- Semaphore -> connection pool max_connections
- tshark capture -> VPC Flow Logs / eBPF (Cilium, Pixie)
- traffic scenarios -> Chaos Engineering experiments
- *Visual: two-column mapping table*
- *Speaker notes: Know this table for infrastructure interviews.*
