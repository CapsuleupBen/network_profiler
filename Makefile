# ─── AI Inference Network Profiler — Makefile ────────────────────────────────
# Supports Linux/macOS natively. On Windows use WSL or Git Bash for `make`.
# PowerShell equivalents are shown in docs/TROUBLESHOOTING.md.

.PHONY: help setup install server demo \
        simulate-normal simulate-burst simulate-slow simulate-suspicious simulate-mixed \
        analyze report full-experiment capture \
        test lint format \
        docker-build docker-server docker-simulate docker-analyze \
        clean clean-demo

PYTHON  := python
PIP     := pip
RUN_ID  ?= latest
URL     ?= http://localhost:8000
INTERFACE ?= lo
DURATION  ?= 60

# ─── Help ────────────────────────────────────────────────────────────────────
help:
	@echo ""
	@echo " AI Inference Network Profiler"
	@echo " ────────────────────────────────────────────────────────────────────"
	@echo "  SETUP"
	@echo "    make setup              Create venv + install all dependencies"
	@echo "    make install            pip install -r requirements.txt (no venv)"
	@echo ""
	@echo "  DEMO  (server must already be running: make server)"
	@echo "    make demo               Full multi-scenario demo: 5 modes -> reports"
	@echo "    make server             Start FastAPI server on :8000 (foreground)"
	@echo ""
	@echo "  SIMULATE"
	@echo "    make simulate-normal    Normal traffic (baseline)"
	@echo "    make simulate-burst     Burst traffic (DDoS-style)"
	@echo "    make simulate-slow      Slow clients"
	@echo "    make simulate-suspicious Scanning / resource-exhaustion pattern"
	@echo "    make simulate-mixed     Mixed realistic traffic"
	@echo ""
	@echo "  ANALYZE"
	@echo "    make analyze            Enrich logs + detect anomalies (RUN_ID=<id>)"
	@echo "    make report             Generate HTML report            (RUN_ID=<id>)"
	@echo ""
	@echo "  QUALITY"
	@echo "    make test               Run pytest suite"
	@echo "    make lint               Run ruff linter"
	@echo "    make format             Run ruff formatter (auto-fix)"
	@echo ""
	@echo "  DOCKER"
	@echo "    make docker-build       Build Docker image"
	@echo "    make docker-server      Start server in Docker"
	@echo "    make docker-simulate    Run simulator in Docker"
	@echo "    make docker-analyze     Run analysis in Docker"
	@echo ""
	@echo "  HOUSEKEEPING"
	@echo "    make clean              Remove all generated data"
	@echo "    make clean-demo         Remove only demo run data"
	@echo ""

# ─── Setup ───────────────────────────────────────────────────────────────────
setup:
	$(PYTHON) -m venv venv
	. venv/bin/activate && $(PIP) install --upgrade pip && $(PIP) install -r requirements.txt
	cp -n .env.example .env 2>/dev/null || true
	mkdir -p data/raw data/processed data/reports data/sample
	@echo "Setup complete."
	@echo "  Linux/Mac:  source venv/bin/activate"
	@echo "  Windows:    .\\venv\\Scripts\\activate"

install:
	$(PIP) install -r requirements.txt

# ─── Server ──────────────────────────────────────────────────────────────────
server:
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# ─── Demo (all scenarios) ─────────────────────────────────────────────────────
# Requires server to be running in another terminal.
# On Linux/Mac:  make demo
# On Windows PS: $env:PYTHONIOENCODING="utf-8"; python scripts/demo.py
demo: clean-demo
	@echo ""
	@echo "================================================================"
	@echo " AI Inference Network Profiler — Full Demo"
	@echo " Server must be running: make server"
	@echo "================================================================"
	@echo ""
	@echo "--- Scenario 1/5: normal traffic ---"
	$(PYTHON) -m simulator.traffic_simulator --mode normal    --clients 20 --rpc 10  --url $(URL) --run-id demo_normal
	$(PYTHON) -m analysis.analyze_logs       --run-id demo_normal
	$(PYTHON) -m analysis.anomaly_detection  --run-id demo_normal
	$(PYTHON) -m analysis.report_generator  --run-id demo_normal
	@echo ""
	@echo "--- Scenario 2/5: burst traffic ---"
	$(PYTHON) -m simulator.traffic_simulator --mode burst     --clients 40 --rpc 20  --url $(URL) --run-id demo_burst
	$(PYTHON) -m analysis.analyze_logs       --run-id demo_burst
	$(PYTHON) -m analysis.anomaly_detection  --run-id demo_burst
	$(PYTHON) -m analysis.report_generator  --run-id demo_burst
	@echo ""
	@echo "--- Scenario 3/5: slow traffic ---"
	$(PYTHON) -m simulator.traffic_simulator --mode slow      --clients 5  --rpc 4   --url $(URL) --run-id demo_slow
	$(PYTHON) -m analysis.analyze_logs       --run-id demo_slow
	$(PYTHON) -m analysis.anomaly_detection  --run-id demo_slow
	$(PYTHON) -m analysis.report_generator  --run-id demo_slow
	@echo ""
	@echo "--- Scenario 4/5: suspicious (scanning) traffic ---"
	$(PYTHON) -m simulator.traffic_simulator --mode suspicious --clients 5 --rpc 30 --url $(URL) --run-id demo_suspicious
	$(PYTHON) -m analysis.analyze_logs       --run-id demo_suspicious
	$(PYTHON) -m analysis.anomaly_detection  --run-id demo_suspicious
	$(PYTHON) -m analysis.report_generator  --run-id demo_suspicious
	@echo ""
	@echo "--- Scenario 5/5: mixed traffic ---"
	$(PYTHON) -m simulator.traffic_simulator --mode mixed     --clients 25 --rpc 12  --url $(URL) --run-id demo_mixed
	$(PYTHON) -m analysis.analyze_logs       --run-id demo_mixed
	$(PYTHON) -m analysis.anomaly_detection  --run-id demo_mixed
	$(PYTHON) -m analysis.report_generator  --run-id demo_mixed
	@echo ""
	@echo "================================================================"
	@echo " Demo complete! Reports written to data/reports/"
	@ls data/reports/report_demo_*.html 2>/dev/null || dir data\\reports\\report_demo_*.html 2>/dev/null
	@echo "================================================================"
	@echo ""

# ─── Individual simulations ──────────────────────────────────────────────────
simulate-normal:
	$(PYTHON) -m simulator.traffic_simulator --mode normal     --clients 20 --rpc 10 --url $(URL) --run-id $(RUN_ID)

simulate-burst:
	$(PYTHON) -m simulator.traffic_simulator --mode burst      --clients 40 --rpc 20 --url $(URL) --run-id $(RUN_ID)

simulate-slow:
	$(PYTHON) -m simulator.traffic_simulator --mode slow       --clients 5  --rpc 4  --url $(URL) --run-id $(RUN_ID)

simulate-suspicious:
	$(PYTHON) -m simulator.traffic_simulator --mode suspicious --clients 5  --rpc 30 --url $(URL) --run-id $(RUN_ID)

simulate-mixed:
	$(PYTHON) -m simulator.traffic_simulator --mode mixed      --clients 25 --rpc 12 --url $(URL) --run-id $(RUN_ID)

# ─── Packet capture ──────────────────────────────────────────────────────────
capture:
	$(PYTHON) -m capture.capture_tshark --interface $(INTERFACE) --duration $(DURATION) --run-id cap

# ─── Analysis ────────────────────────────────────────────────────────────────
analyze:
	$(PYTHON) -m analysis.analyze_logs      --run-id $(RUN_ID)
	$(PYTHON) -m analysis.anomaly_detection --run-id $(RUN_ID)

report:
	$(PYTHON) -m analysis.report_generator --run-id $(RUN_ID)

# ─── Full single-run experiment ──────────────────────────────────────────────
full-experiment:
	@echo "=== Starting server ==="
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 &
	sleep 3
	@echo "=== Simulating ==="
	$(PYTHON) -m simulator.traffic_simulator --mode mixed --clients 25 --rpc 12 --url $(URL) --run-id $(RUN_ID)
	$(PYTHON) -m analysis.analyze_logs      --run-id $(RUN_ID)
	$(PYTHON) -m analysis.anomaly_detection --run-id $(RUN_ID)
	$(PYTHON) -m analysis.report_generator --run-id $(RUN_ID)
	@echo "=== Done: data/reports/report_$(RUN_ID).html ==="

# ─── Tests ───────────────────────────────────────────────────────────────────
test:
	$(PYTHON) -m pytest tests/ -v --tb=short

test-fast:
	$(PYTHON) -m pytest tests/ -v --tb=short -x

# ─── Lint / Format ───────────────────────────────────────────────────────────
lint:
	$(PYTHON) -m ruff check app/ simulator/ analysis/ capture/ tests/

format:
	$(PYTHON) -m ruff format app/ simulator/ analysis/ capture/ tests/
	$(PYTHON) -m ruff check --fix app/ simulator/ analysis/ capture/ tests/

# ─── Docker ──────────────────────────────────────────────────────────────────
docker-build:
	docker compose build

docker-server:
	docker compose up server

docker-simulate:
	docker compose --profile simulate up simulator

docker-analyze:
	docker compose --profile analyze up analysis

# ─── Clean ───────────────────────────────────────────────────────────────────
clean:
	rm -f data/raw/*.csv data/raw/*.json data/raw/*.jsonl data/raw/*.pcap data/raw/*.pcapng
	rm -f data/processed/*.csv data/processed/*.json
	rm -f data/reports/*.html
	@echo "Data directories cleaned."

clean-demo:
	rm -f data/raw/simulator_demo_*.csv
	rm -f data/processed/*_demo_*.csv data/processed/*_demo_*.json
	rm -f data/reports/report_demo_*.html
