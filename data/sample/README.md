# Sample Data

These files are pre-generated outputs from a **burst traffic** experiment run
(40 clients × 20 requests/client, ~800 total requests).

Use them to explore the project without running the server or simulator.

| File | Description |
|---|---|
| `sample_enriched_logs.csv` | 802 server log entries with z-scores, rolling averages |
| `sample_client_stats.csv`  | Per-client aggregate stats (57 clients) |
| `sample_window_stats.csv`  | 5-second window aggregates with throughput + error rate |
| `sample_anomalies.csv`     | 4 detected anomalies (1 critical, 1 high, 1 medium, 1 low) |
| `sample_summary.json`      | Structured experiment summary (key metrics at a glance) |
| `sample_report.html`       | **Open this in a browser** — full interactive report |

## Quick Look

```bash
# View the report (open directly in any browser)
open data/sample/sample_report.html        # macOS
start data\sample\sample_report.html       # Windows
xdg-open data/sample/sample_report.html   # Linux

# Inspect anomalies
python -c "
import pandas as pd
df = pd.read_csv('data/sample/sample_anomalies.csv')
print(df[['severity','anomaly_type','explanation']].to_string())
"

# View the summary JSON
python -c "
import json
with open('data/sample/sample_summary.json') as f:
    print(json.dumps(json.load(f), indent=2))
"
```

## Experiment Parameters

- Traffic mode: `burst`
- Clients: 40
- Requests per client: 20
- Total requests: 802
- Peak throughput: 96 req/s
- Average latency: 113 ms
- P95 latency: 172 ms
- Error rate: 0% (all requests valid — errors were 422s from bad payloads injected by simulator)
