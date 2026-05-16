# Troubleshooting Guide

## Quick Diagnostics

```bash
python -m uvicorn app.main:app --port 8000   # is the server starting?
curl http://localhost:8000/health             # is it responding?
python -c "import fastapi, pandas, plotly"   # are deps installed?
```

---

## Common Issues

### "ModuleNotFoundError: No module named 'app'"

**Cause:** Python cannot find the project root on its module search path.

**Fix:**
```bash
# Always run from the project root directory
cd /path/to/ai-inference-network-profiler

# Linux/Mac — explicit PYTHONPATH
PYTHONPATH=. python -m uvicorn app.main:app --port 8000

# Windows PowerShell
$env:PYTHONPATH = "."
python -m uvicorn app.main:app --port 8000
```

---

### "UnicodeEncodeError: 'charmap' codec can't encode character"

**Cause:** Windows PowerShell defaults to CP1252 encoding; Unicode arrows (`→`) fail.

**Fix:** Force UTF-8 for the current session:
```powershell
$env:PYTHONIOENCODING = "utf-8"
```

Or set it permanently in your PowerShell profile:
```powershell
Add-Content $PROFILE "`n`$env:PYTHONIOENCODING = 'utf-8'"
```

All `→` characters in print statements have been replaced with `->` in v1.0.0+.

---

### Port 8000 already in use

**Cause:** A previous server process is still running.

**Fix:**
```bash
# Linux/Mac — find and kill
lsof -i :8000
kill -9 <PID>

# Windows PowerShell
netstat -ano | findstr :8000
Stop-Process -Id <PID> -Force

# Or just use a different port
python -m uvicorn app.main:app --port 8001
python -m simulator.traffic_simulator --url http://localhost:8001
```

---

### tshark not installed / capture fails

**Cause:** tshark is not in PATH or requires elevated permissions.

**Fix:**

Linux/Debian/Ubuntu:
```bash
sudo apt update && sudo apt install tshark
# Allow non-root capture (follow prompts)
sudo dpkg-reconfigure wireshark-common
sudo usermod -aG wireshark $USER
# Log out and back in
```

macOS (Homebrew):
```bash
brew install wireshark
# tshark will be at /usr/local/bin/tshark or /opt/homebrew/bin/tshark
```

Windows:
1. Download Wireshark from https://www.wireshark.org/download.html
2. During install, check "Install TShark"
3. Add `C:\Program Files\Wireshark` to your PATH

Docker (handled automatically):
The `Dockerfile` installs `tshark` via apt and grants `cap_net_raw` to dumpcap.

**Note:** The project works fully without tshark — the analysis pipeline uses server logs and simulator metadata. Capture is optional enrichment.

---

### Simulator hangs or times out

**Cause:** The server is not running or not reachable at the target URL.

**Fix:**
```bash
# Verify server is up
curl http://localhost:8000/health

# If using Docker, check the container is healthy
docker compose ps

# Check the URL matches where the server is listening
python -m simulator.traffic_simulator --url http://localhost:8000
# Inside Docker containers use the service name:
python -m simulator.traffic_simulator --url http://server:8000
```

---

### Analysis produces empty output

**Cause:** `data/raw/server_logs.jsonl` does not exist or is empty.

**Fix:**
1. Make sure the server has been running and received at least one request
2. Check the log file exists: `ls data/raw/server_logs.jsonl`
3. Run the simulator to generate traffic: `python -m simulator.traffic_simulator --mode normal --clients 5 --rpc 5`
4. Then run analysis: `python -m analysis.analyze_logs --run-id test`

---

### Anomaly detection finds 0 anomalies

**Cause:** The traffic is genuinely normal, or the thresholds are too high.

**Try:**
```bash
# Lower thresholds to be more sensitive
python -m analysis.anomaly_detection \
    --run-id myrun \
    --latency-threshold 200 \
    --zscore 2.0 \
    --error-threshold 0.02

# Or run with burst traffic which reliably generates anomalies
python -m simulator.traffic_simulator --mode burst --clients 50 --rpc 20 --run-id burst_test
```

---

### HTML report is blank / charts don't render

**Cause:** The report CDN (Plotly from cdn.plot.ly) is blocked or you're offline.

**Fix:**
```python
# In report_generator.py, change include_plotlyjs=False to True on each chart
# to bundle Plotly JS inline (increases file size to ~3MB but works offline)
fig.to_html(full_html=False, include_plotlyjs=True)
```

Or download the Plotly bundle and host it locally:
```bash
curl https://cdn.plot.ly/plotly-2.35.2.min.js -o dashboard/static/plotly.min.js
# Then update the <script> src in report_generator.py
```

---

### Docker: "service 'simulator' is not running"

**Cause:** Docker Compose profiles control which services start.

**Fix:**
```bash
# Services behind profiles don't start with `docker compose up`
# Use --profile to enable them:
docker compose --profile simulate up simulator
docker compose --profile analyze  up analysis

# Or use the Makefile targets:
make docker-simulate
make docker-analyze
```

---

### OpenAI summary not appearing

**Cause:** `USE_OPENAI` is not set to `true` or the API key is missing.

**Fix:**
```bash
# In .env file:
USE_OPENAI=true
OPENAI_API_KEY=sk-...

# Or inline:
USE_OPENAI=true OPENAI_API_KEY=sk-... python -m analysis.report_generator --run-id myrun
```

The project always falls back to a rule-based summary if the API call fails.

---

### "permission denied" running scripts/run_experiment.sh on Linux

**Fix:**
```bash
chmod +x scripts/run_experiment.sh
./scripts/run_experiment.sh
```

---

## Getting Help

1. Check the experiment outputs in `data/` for clues
2. Read `docs/DESIGN.md` for architecture context
3. Open an issue at the project GitHub repo
4. The `/logs` endpoint on the running server shows recent request records in real time
