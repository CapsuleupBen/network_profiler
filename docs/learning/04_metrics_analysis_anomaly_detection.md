# 04 — Metrics, Analysis & Anomaly Detection

> **How pandas processes logs, what every metric means, and how the six anomaly detectors work.**

---

## The Analysis Pipeline

After traffic runs and logs are written, the analysis pipeline reads them from disk and extracts meaning. Everything lives in `analysis/`.

```
analysis/
├── analyze_logs.py        # pandas: load, enrich, aggregate
├── anomaly_detection.py   # 6 detectors, Anomaly dataclass
├── summary.py             # Experiment summary JSON
└── report_generator.py    # Plotly HTML report (covered in doc 05)
```

The pipeline is purely batch — it reads CSV/JSONL files and writes CSV/JSON/HTML files. No database, no streaming. This matches how Spark/Flink offline analytics works, just at smaller scale.

---

## Step 1: Loading and Enriching Logs (`analysis/analyze_logs.py`)

### Loading

```python
def load_server_logs(path: Path) -> pd.DataFrame:
    records = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return pd.DataFrame(records)
```

JSONL is read line-by-line rather than with `pd.read_json(..., lines=True)` for one reason: a single corrupted line won't abort the entire load — `json.loads` on that line would raise, and we could skip it. (The `try/except` is left as an exercise; production code would add it.)

### Enriching

```python
def enrich_server_logs(df: pd.DataFrame, window: str = "5s") -> pd.DataFrame:
    df = df.copy()
    df["datetime"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df = df.set_index("datetime").sort_index()

    # Rolling window statistics
    df["rolling_avg_latency"] = df["latency_ms"].rolling(window).mean()
    df["rolling_p95_latency"] = df["latency_ms"].rolling(window).quantile(0.95)
    df["rolling_count"] = df["latency_ms"].rolling(window).count()

    # Z-score: how many standard deviations from the mean
    mean_lat = df["latency_ms"].mean()
    std_lat = df["latency_ms"].std()
    df["latency_zscore"] = (df["latency_ms"] - mean_lat) / std_lat

    # Error flag
    df["is_error"] = (df["status_code"] >= 400).astype(int)

    return df.reset_index()
```

**Rolling window:** `df["latency_ms"].rolling("5s")` computes a statistic over the preceding 5 seconds for each row. Because the index is a datetime, pandas uses time-based windows rather than row-count windows. This means a window at `14:00:05` contains all rows from `14:00:00` to `14:00:05`, regardless of how many rows that is.

**Why reset_index() at the end?** We set the datetime column as the index (required for time-based rolling), then reset it back to a regular column so downstream code can access it as `df["datetime"]`.

---

## Step 2: Per-Client Statistics

```python
def compute_per_client_stats(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("client_id").agg(
        total_requests=("latency_ms", "count"),
        avg_latency_ms=("latency_ms", "mean"),
        p95_latency_ms=("latency_ms", lambda x: x.quantile(0.95)),
        max_latency_ms=("latency_ms", "max"),
        error_count=("is_error", "sum"),
        error_rate=("is_error", "mean"),
    ).reset_index()
```

This produces one row per client. The key metrics:
- **error_rate = error_count / total_requests** — `is_error.mean()` is mathematically equivalent since `is_error` is 0 or 1.
- **p95_latency_ms** — the 95th percentile: 95% of this client's requests completed in this time or less.

---

## Step 3: Time-Window Statistics

```python
def compute_time_window_stats(df: pd.DataFrame, window_s: float = 5.0) -> pd.DataFrame:
    t_min = df["ts"].min()
    df["window_id"] = ((df["ts"] - t_min) / window_s).astype(int)
    df["window_start"] = t_min + df["window_id"] * window_s

    windowed = df.groupby(["window_id", "window_start"]).agg(
        request_count=("ts", "count"),
        avg_latency_ms=("latency_ms", "mean"),
        p95_latency_ms=("latency_ms", lambda x: x.quantile(0.95)),
        error_count=("is_error", "sum"),
        error_rate=("is_error", "mean"),
    ).reset_index()

    window_duration = windowed["window_start"].diff().median()
    windowed["throughput_rps"] = windowed["request_count"] / window_s

    mean_rps = windowed["throughput_rps"].mean()
    std_rps = windowed["throughput_rps"].std()
    windowed["rps_zscore"] = (windowed["throughput_rps"] - mean_rps) / std_rps

    return windowed
```

**Window ID formula:** `(ts - t_min) / window_s` buckets every timestamp into a 5-second bin. This is the same idea as Prometheus's evaluation interval — "what happened in this 5-second period?"

**throughput_rps = request_count / window_s** — requests in the window divided by window duration. This is the rate (requests per second) during that window.

**rps_zscore** — how many standard deviations above normal this window's throughput is. Z-score > 3 is the classic threshold for "statistically unusual."

---

## Key Metrics Reference

| Metric | Formula | What it tells you |
|--------|---------|------------------|
| avg_latency_ms | mean(latency_ms) | Typical response time |
| p95_latency_ms | 95th percentile | Worst experience for 95% of users |
| p99_latency_ms | 99th percentile | Worst experience for 99% of users |
| max_latency_ms | max(latency_ms) | Absolute worst case |
| error_rate | sum(is_error) / count | Fraction of requests that failed |
| throughput_rps | request_count / window_s | Requests per second |
| rps_zscore | (rps - mean_rps) / std_rps | How abnormal this throughput is |
| latency_zscore | (lat - mean_lat) / std_lat | How abnormal this request's latency is |

**Why P95, not mean?** The mean latency hides tail behavior. If 95% of requests take 100ms but 5% take 5 seconds, the mean might be 350ms — making things look "fine." P95 surfaces the tail. P99 surfaces even more of it.

**Why Z-score?** Z-score is dimensionless — it doesn't matter whether you're measuring RPS or milliseconds. "Z > 3" means "more than 3 standard deviations from the mean," which corresponds to roughly 1-in-370 probability under a normal distribution. It's a universal threshold.

---

## The Anomaly Dataclass

```python
@dataclass
class Anomaly:
    timestamp: float          # Unix timestamp of the anomaly
    anomaly_type: str         # e.g., "burst_traffic", "high_latency"
    severity: str             # "low" | "medium" | "high" | "critical"
    explanation: str          # Human-readable description
    next_step: str            # Actionable recommendation
    metric_values: dict       # Raw numbers that triggered the detection
    client_id: str | None     # Set for client-level anomalies
    window_id: int | None     # Set for window-level anomalies
```

The `explanation` and `next_step` fields are what make this useful in a real system — raw anomaly flags are useless without context. Example:

```
explanation: "Burst detected at 14:03:20 UTC — throughput jumped to 47.3 RPS 
             (6.5x baseline of 7.2 RPS, z-score=6.5). This is 22.3 above the 
             burst threshold."
next_step: "Investigate client-0003 — check if this is legitimate load or a 
            misbehaving client. Consider rate limiting at the gateway."
```

---

## The Six Anomaly Detectors

### 1. Burst Detection (`detect_burst`)

```python
def detect_burst(
    window_df: pd.DataFrame,
    zscore_threshold: float = 3.0,
    absolute_rps_threshold: float = 10.0,
) -> list[Anomaly]:
    anomalies = []
    for _, row in window_df.iterrows():
        if row["rps_zscore"] > zscore_threshold or row["throughput_rps"] > absolute_rps_threshold:
            severity = "critical" if row["rps_zscore"] > 5 else "high"
            anomalies.append(Anomaly(
                timestamp=row["window_start"],
                anomaly_type="burst_traffic",
                severity=severity,
                explanation=f"Burst detected at {_ts_str(row['window_start'])} — "
                            f"throughput jumped to {row['throughput_rps']:.1f} RPS "
                            f"({_ratio_str(row['throughput_rps'], baseline_rps)}x baseline, "
                            f"z-score={row['rps_zscore']:.1f})",
                ...
            ))
    return anomalies
```

**Two conditions (OR):** The z-score condition is relative ("unusual for this system"); the absolute threshold is absolute ("always suspicious above 10 RPS"). Using OR catches both: a z-score spike on a low-traffic system, and a high-traffic burst on a high-traffic system.

**Why not just z-score?** If the system normally runs at 50 RPS and spikes to 52 RPS, the z-score might be 0.4. That's not a problem. If the system normally runs at 1 RPS and spikes to 12 RPS, z-score=11 — but also 12 > 10 absolute threshold. Both conditions working together avoid false positives and false negatives.

### 2. High Latency (`detect_high_latency`)

```python
def detect_high_latency(
    enriched_df: pd.DataFrame,
    threshold_ms: float = 500.0,
    zscore_threshold: float = 2.0,
) -> list[Anomaly]:
    spikes = enriched_df[
        (enriched_df["latency_ms"] > threshold_ms) &
        (enriched_df["latency_zscore"] > zscore_threshold)
    ]
    for _, row in spikes.iterrows():
        ratio = row["latency_ms"] / threshold_ms
        severity = "critical" if ratio > 4 else ("high" if ratio > 2 else "medium")
        ...
```

**AND condition:** Both threshold and z-score must fire. This avoids flagging a system where 500ms is normal (z-score would be low) and avoids flagging a z-score spike on a 501ms request when the threshold is 500ms.

**Severity by ratio:**
- `> 4x threshold (2000ms)` → critical
- `> 2x threshold (1000ms)` → high
- `> 1x threshold (500ms)` → medium

The `burst_enriched_df` fixture in `conftest.py` injects a 2100ms spike — `2100 / 500 = 4.2 > 4` → critical. The test `test_spike_is_critical` verifies this.

### 3. High Error Rate (`detect_high_error_rate`)

```python
def detect_high_error_rate(window_df, threshold=0.15):
    bad = window_df[window_df["error_rate"] > threshold]
    for _, row in bad.iterrows():
        severity = "critical" if row["error_rate"] > 0.5 else (
                   "high" if row["error_rate"] > 0.25 else "medium")
        ...
```

Error rate thresholds:
- `> 50%` → critical (server is mostly failing)
- `> 25%` → high (significant failure)
- `> 15%` → medium (above baseline alert threshold)

### 4. Suspicious Clients (`detect_suspicious_clients`)

```python
def detect_suspicious_clients(client_df, high_volume_pct=0.1, high_error_threshold=0.15):
    volume_threshold = client_df["total_requests"].quantile(1 - high_volume_pct)
    suspicious = client_df[
        (client_df["total_requests"] >= volume_threshold) &
        (client_df["error_rate"] > high_error_threshold)
    ]
```

**Top 10% volume + >15% error rate** — this pattern identifies clients who are both high-volume AND making many bad requests. A legitimate high-volume client has a low error rate. A scraper or misbehaving bot generates many requests with invalid payloads.

This is why the `suspicious` scenario in the simulator always sends valid requests (0% error fraction) but uses `max_tokens=4096` — detecting resource abuse is a different detector (cost-based, not error-rate-based). The `suspicious` detector is designed for the scenario where a client floods bad requests.

### 5. Timing Gaps (`detect_timing_gaps`)

```python
def detect_timing_gaps(window_df, gap_zscore_threshold=1.5):
    if len(window_df) < 3:
        return []
    gaps = window_df["window_start"].diff().dropna()
    gap_mean = gaps.mean()
    gap_std = gaps.std()
    zscores = (gaps - gap_mean) / gap_std
    for i, (zscore, gap) in enumerate(zip(zscores, gaps)):
        if abs(zscore) > gap_zscore_threshold:
            ...
```

A large positive gap (e.g., 90s between windows where normal is 5s) means traffic disappeared for a while — possible server crash, network partition, or scheduled maintenance. A large negative gap (near zero when normally 5s apart) indicates an unusual burst of closely-spaced windows.

**Requires len ≥ 3** because computing a z-score requires at least 2 gap values (i.e., 3 data points), and standard deviation requires at least 2 values.

### 6. IsolationForest (`detect_isolation_forest`)

```python
def detect_isolation_forest(window_df, contamination=0.05):
    if len(window_df) < 10:
        return []

    features = window_df[["throughput_rps", "avg_latency_ms", "error_rate", "p95_latency_ms"]]
    features_scaled = StandardScaler().fit_transform(features)

    clf = IsolationForest(contamination=contamination, random_state=42)
    preds = clf.fit_predict(features_scaled)  # -1 = anomaly, 1 = normal
    scores = clf.decision_function(features_scaled)  # Negative = more anomalous
    ...
```

**What IsolationForest does:** It builds random decision trees that isolate data points. Anomalous points are isolated in fewer splits (shorter paths in the tree) because they're in sparse regions of the feature space.

**Why 4 features?** `throughput_rps`, `avg_latency_ms`, `error_rate`, `p95_latency_ms` together capture the "fingerprint" of a time window. A window with high throughput, high latency, AND high error rate is much more anomalous than a window with just one of those.

**StandardScaler before IsolationForest:** Without scaling, `avg_latency_ms` (range: 80–500ms) would dominate `error_rate` (range: 0–1) just due to scale. StandardScaler centers each feature to mean=0, std=1.

**contamination=0.05:** Tells the model that 5% of the data is expected to be anomalous. This is the `class_weight` equivalent for unsupervised anomaly detection.

**Requires len ≥ 10:** IsolationForest with `n_estimators=100` trees needs enough data points to build meaningful trees. With fewer than 10 points, the model would overfit and flag too many false positives.

---

## Putting It All Together: `run_detection`

```python
def run_detection(
    window_df: pd.DataFrame,
    enriched_df: pd.DataFrame,
    client_df: pd.DataFrame,
    latency_threshold: float = 500.0,
    zscore_threshold: float = 3.0,
    error_threshold: float = 0.15,
    use_isolation_forest: bool = True,
) -> list[Anomaly]:
    anomalies: list[Anomaly] = []
    anomalies.extend(detect_burst(window_df, zscore_threshold))
    anomalies.extend(detect_high_latency(enriched_df, latency_threshold, zscore_threshold))
    anomalies.extend(detect_high_error_rate(window_df, error_threshold))
    anomalies.extend(detect_suspicious_clients(client_df))
    anomalies.extend(detect_timing_gaps(window_df))
    if use_isolation_forest:
        anomalies.extend(detect_isolation_forest(window_df))

    # Sort by severity descending
    anomalies.sort(key=lambda a: SEVERITY_ORDER[a.severity], reverse=True)
    return anomalies
```

`SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}` — a simple mapping that makes sorting by severity work with Python's sort.

---

## False Positives and Limitations

**Burst detector false positives:** If the server starts cold with zero traffic and then receives its first legitimate request, the z-score will be high (dividing by near-zero std). In production, you'd add a warm-up period or a minimum request count before enabling z-score detection.

**IsolationForest false positives:** The model doesn't know which features *caused* the anomaly — it just knows the point is in a sparse region of the 4D feature space. A window could score as anomalous because it has an unusual combination of normal-looking values.

**High latency + burst simultaneously:** The same traffic burst that spikes throughput will likely also spike latency (server is overloaded). Both detectors will fire, which is correct behavior — they're detecting different aspects of the same event.

**No temporal context in IsolationForest:** IsolationForest treats each window independently. It can't detect slow ramp-ups (each window looks slightly abnormal but the trend is the anomaly). For that, you'd need LSTM-based or ARIMA-based detectors.

---

## Common Misconceptions

**"P95 and average tell you the same thing."**
No. A server where 95% of requests take 100ms but 5% take 10 seconds has mean ≈ 590ms and P95 ≈ 100ms. Mean is dominated by the 5% slow requests. P95 shows the 95th percentile user experience.

**"Z-score > 3 is always an anomaly."**
No. Z-score assumes the underlying distribution is approximately normal. For latency distributions (which are right-skewed with a long tail), a better choice might be a log-normal model or a non-parametric threshold. Z-score > 3 is a practical heuristic, not a guaranteed statistical test.

**"IsolationForest requires labeled training data."**
No. IsolationForest is *unsupervised* — it learns what's "normal" from the input data itself. This is its advantage: you don't need labeled anomaly examples. Its limitation: you can't tell it what kinds of anomalies to look for.

**"More detectors means more false positives."**
Not necessarily. Different detectors target different signals. Burst detection uses time-window aggregates; high latency detection operates on individual requests; IsolationForest uses multivariate patterns. They're complementary, not redundant.

---

## Checklist: Things to Understand

- [ ] Can you explain the difference between avg, P95, and P99 latency and when each is the right metric?
- [ ] Can you explain what a z-score is and why z > 3 is a common threshold?
- [ ] Can you explain the "two conditions AND" pattern in detect_high_latency vs the "two conditions OR" in detect_burst?
- [ ] Can you explain why IsolationForest needs StandardScaler first?
- [ ] Can you explain what contamination=0.05 means in IsolationForest?
- [ ] Can you explain why rolling windows use time-based windows (`"5s"`) not row-count windows?
- [ ] Can you name all six detectors and what signal each one targets?
- [ ] Can you explain a false positive scenario for each detector?

---

## What to Say in an Interview

**On metrics:**
> "I compute P95 and P99 latency in addition to mean, because mean latency hides tail behavior. Z-scores on throughput and latency give me a dimensionless signal that's comparable across different metrics."

**On anomaly detection approach:**
> "I used a layered approach: rule-based detectors for known patterns (burst, error rate, suspicious clients) and IsolationForest for unknown multivariate anomalies. Rule-based detectors are interpretable and have low false positive rates; IsolationForest catches unusual combinations that rules wouldn't catch."

**On IsolationForest:**
> "IsolationForest is unsupervised — no labeled anomaly examples needed. It builds random isolation trees and scores points by how quickly they're isolated. Points in sparse regions of the feature space get isolated quickly, which means they're anomalous. I use StandardScaler first to prevent high-magnitude features from dominating."

---

## NotebookLM Slide Plan

**Slide 1 — Title**
- Metrics, Analysis & Anomaly Detection Pipeline
- *Visual: data flow from JSONL -> pandas -> detectors -> anomaly list*
- *Speaker notes: This is the analysis brain of the project. We'll cover every metric and every detector.*

**Slide 2 — Loading and Enriching Logs**
- JSONL -> pd.DataFrame: line-by-line parsing
- Enrich: rolling 5s window, z-score, is_error flag
- Time-based rolling vs row-count rolling
- *Visual: before/after columns in the enriched DataFrame*
- *Speaker notes: The rolling window uses a datetime index — this is a pandas-specific feature worth knowing.*

**Slide 3 — The Metrics Dictionary**
- avg, P95, P99, max latency
- error_rate, throughput_rps, rps_zscore, latency_zscore
- Why P95 > mean for tail latency
- *Visual: table of metrics with formulas and what they mean*
- *Speaker notes: P95 is the SLO metric most production teams care about.*

**Slide 4 — The Anomaly Dataclass**
- Fields: timestamp, anomaly_type, severity, explanation, next_step, metric_values
- explanation: human-readable "what happened"
- next_step: actionable "what to do"
- *Visual: example Anomaly object output*
- *Speaker notes: Raw anomaly flags without explanation are useless — that's why next_step exists.*

**Slide 5 — Rule-Based Detectors**
- detect_burst: z-score OR absolute RPS threshold
- detect_high_latency: AND condition (threshold + z-score)
- detect_high_error_rate: tiered severity by rate
- detect_suspicious_clients: top 10% volume AND error_rate > 15%
- *Visual: 2x2 grid of detector logic diagrams*
- *Speaker notes: Each uses AND or OR logic for a specific reason — know why.*

**Slide 6 — Timing Gap Detection**
- window_start.diff() -> gap sequence
- z-score on gaps: unusual silence or burst of windows
- Requires len >= 3 for stable statistics
- *Visual: timeline showing regular gaps vs anomalous gap*
- *Speaker notes: This catches scenarios the other detectors miss: server downtime, network partitions.*

**Slide 7 — IsolationForest**
- Unsupervised: no labels needed
- 4 features: throughput_rps, avg_latency_ms, error_rate, p95_latency_ms
- StandardScaler first; contamination=0.05
- Anomaly = quickly isolated in few tree splits
- *Visual: 2D scatter plot showing isolated points*
- *Speaker notes: IsolationForest catches anomalous combinations that individual rule-based detectors miss.*

**Slide 8 — False Positives and Limitations**
- Burst: cold start false positives
- IsolationForest: doesn't explain WHY
- No temporal context: can't detect slow ramps
- Multiple detectors: complementary, not redundant
- *Visual: Venn diagram of what each detector catches*
- *Speaker notes: Knowing the limitations is as important as knowing how it works — this will come up in interviews.*
