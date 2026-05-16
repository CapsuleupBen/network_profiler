# Traffic Scenarios & Experiments

## Running an Experiment

Every scenario follows the same four-step pipeline:

```bash
# 1. Start the server (separate terminal)
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# 2. Simulate traffic
python -m simulator.traffic_simulator --mode <mode> --clients N --rpc M --run-id myrun

# 3. Analyse
python -m analysis.analyze_logs      --run-id myrun
python -m analysis.anomaly_detection --run-id myrun

# 4. Report
python -m analysis.report_generator --run-id myrun
# open data/reports/report_myrun.html
```

---

## Traffic Modes

### `normal` — Baseline healthy traffic

```
Delay:   0.2–1.5s between requests
Errors:  2% deliberate bad requests
Tokens:  64–512 max_tokens (uniform random)
```

**What it demonstrates:**
Establishes baseline latency distribution, error floor, and throughput. Use this run as the reference when comparing anomaly scores from other modes. In a real system, this is your traffic during off-peak hours.

**Expected output:**
- Avg latency: ~100–200ms
- Error rate: ~2%
- No burst anomalies
- Possible 1–2 high-latency outliers (natural distribution tail)

```bash
python -m simulator.traffic_simulator --mode normal --clients 20 --rpc 20 --run-id baseline
```

---

### `burst` — DDoS / thundering-herd simulation

```
Delay:   0–50ms between requests (near-zero)
Errors:  5% deliberate bad requests
Tokens:  64–512 max_tokens
```

**What it demonstrates:**
Simulates a thundering herd event — all clients fire simultaneously with minimal delay. This saturates the server's concurrency limit and reveals queue saturation behaviour, tail latency explosion, and error cascade effects. Analogous to a poorly-timed auto-scaling event or a coordinated DDoS.

**Expected anomalies:**
- `request_burst` (CRITICAL/HIGH) — throughput z-score spike
- `high_latency` (MEDIUM/HIGH) — queue saturation causes tail latency
- `high_error_rate` (MEDIUM) — some requests time out

```bash
python -m simulator.traffic_simulator --mode burst --clients 50 --rpc 20 --run-id burst_test
```

**Verified results (50 clients × 20 requests):**
- 600 requests in 3.4 seconds
- Peak throughput ~176 req/s
- 4 anomalies detected (1 CRITICAL)

---

### `slow` — Slow clients / connection exhaustion

```
Delay:   2–8s between requests
Errors:  1% deliberate bad requests
Tokens:  64–512 max_tokens
```

**What it demonstrates:**
Simulates slow clients that hold connections open for extended periods. This is a common pattern in inference systems where clients poll for results or stream large responses. Use this to test connection pool limits and timeout behaviour.

**Expected anomalies:**
- `timing_gap` (LOW/MEDIUM) — large inter-request gaps
- Potentially `high_latency` if server is also under load from other clients

```bash
python -m simulator.traffic_simulator --mode slow --clients 5 --rpc 8 --run-id slow_test
```

---

### `suspicious` — Scanning / resource exhaustion pattern

```
Delay:   10–100ms between requests
Errors:  0% (all requests are valid)
Tokens:  4096 (always max) — resource exhaustion signal
Prompt:  Same prompt repeated — fingerprinting signal
```

**What it demonstrates:**
A client that sends valid but resource-maximising requests. In real systems, this pattern appears in:
- Prompt injection attacks (probing model behaviour)
- Resource exhaustion attacks (max_tokens = 4096 forces longest possible inference)
- API scraping (repeated identical prompts to cache/reverse-engineer responses)
- Competitor intelligence gathering

**Expected anomalies:**
- `suspicious_client` (HIGH) — high-volume clients with repeated prompts
- `multivariate_anomaly` (MEDIUM) — Isolation Forest catches the unusual token distribution
- `request_burst` if multiple suspicious clients overlap

```bash
python -m simulator.traffic_simulator --mode suspicious --clients 5 --rpc 40 --run-id suspicious_test
```

**Verified results (5 clients × 40 requests):**
- 139 anomalies detected (1 CRITICAL, 1 HIGH, 137 MEDIUM)
- All requests succeeded (suspicious ≠ bad requests)

---

### `mixed` — Realistic production traffic

```
Delay:   50ms–3s (variable)
Errors:  8% deliberate bad requests
Tokens:  64–512 (uniform random)
```

**What it demonstrates:**
A blend of all behaviours — some fast clients, some slow, some errors, some spikes. This is the closest approximation to real production inference traffic. Use this as the primary scenario for portfolio demonstrations.

```bash
python -m simulator.traffic_simulator --mode mixed --clients 25 --rpc 15 --run-id mixed_test
```

---

## Compound Experiments

### Baseline vs Burst Comparison

```bash
# Run both
python -m simulator.traffic_simulator --mode normal --clients 20 --rpc 20 --run-id cmp_baseline
python -m simulator.traffic_simulator --mode burst  --clients 50 --rpc 20 --run-id cmp_burst

# Analyse both
for RID in cmp_baseline cmp_burst; do
  python -m analysis.analyze_logs      --run-id $RID
  python -m analysis.anomaly_detection --run-id $RID
  python -m analysis.report_generator --run-id $RID
done

# Compare: data/reports/report_cmp_baseline.html vs report_cmp_burst.html
```

**What to look for:**
- P95 latency increase in burst vs baseline
- Anomaly count difference
- Error rate increase under load
- Throughput ceiling (where does the server saturate?)

---

### Mixed Scenario with Embedded Suspicious Client

```bash
# This runs 25 mixed clients + 3 suspicious clients simultaneously
# Achieves by running two simulators in parallel

# Terminal 1:
python -m simulator.traffic_simulator --mode mixed      --clients 25 --rpc 15 --run-id compound_mixed
# Terminal 2 (at same time):
python -m simulator.traffic_simulator --mode suspicious --clients 3  --rpc 50 --run-id compound_susp

# Note: server logs will contain interleaved requests from both runs
# After both finish, analyse the server logs:
python -m analysis.analyze_logs      --run-id compound_combined
python -m analysis.anomaly_detection --run-id compound_combined
python -m analysis.report_generator  --run-id compound_combined
```

---

## Interpreting the Report

| Section | What to look for |
|---|---|
| KPI Cards | Error rate > 5% or anomalies > 0 warrant investigation |
| Severity Strip | CRITICAL = urgent; HIGH = review this run; MEDIUM = monitor trend |
| Latency Over Time | Spikes often coincide with burst windows |
| Throughput Bars | Tall bars relative to the average indicate burst events |
| Error Rate Chart | Sustained high error rate = server issue; short spikes = client issue |
| Latency Histogram | Bimodal distribution = two client populations; long tail = outliers |
| Top Clients Table | Clients with >10% error rate in red — potential bad actors |
| Anomaly Table | Read "Next Step" column — it gives concrete debug actions |
