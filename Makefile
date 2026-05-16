# ─── AI Inference Network Profiler — Makefile ────────────────────────────────
# Works on Linux/macOS and Windows (WSL or Git Bash recommended).
# All commands assume you have Python ≥3.11 and Docker installed.

.PHONY: help setup install server simulate-normal simulate-burst simulate-slow \
        simulate-suspicious simulate-mixed analyze report full-experiment \
        docker-build docker-server docker-simulate docker-analyze \
        capture clean

PYTHON      := python
PIP         := pip
RUN_ID      ?= latest
MODE        ?= normal
CLIENTS     ?= 20
RPC         ?= 10
URL         ?= http://localhost:8000
DURATION    ?= 60
INTERFACE   ?= lo

# ─── Help ────────────────────────────────────────────────────────────────────
help:
	@echo ""
	@echo "AI Inference Network Profiler — available targets"
	@echo "────────────────────────────────────────────────────────────────"
	@echo "  Local (venv):"
	@echo "    make setup              Install Python venv + dependencies"
	@echo "    make server             Start FastAPI server (localhost:8000)"
	@echo "    make simulate-normal    Run normal traffic simulation"
	@echo "    make simulate-burst     Run burst traffic simulation"
	@echo "    make simulate-slow      Run slow traffic simulation"
	@echo "    make simulate-suspicious Run suspicious/scanning traffic"
	@echo "    make simulate-mixed     Run mixed traffic simulation"
	@echo "    make analyze            Run analysis pipeline"
	@echo "    make report             Generate HTML report"
	@echo "    make full-experiment    server + simulate-mixed + analyze + report"
	@echo "    make capture            Start tshark packet capture"
	@echo ""
	@echo "  Docker:"
	@echo "    make docker-build       Build Docker images"
	@echo "    make docker-server      Start server in Docker"
	@echo "    make docker-simulate    Run simulator in Docker"
	@echo "    make docker-analyze     Run analysis in Docker"
	@echo ""
	@echo "  Housekeeping:"
	@echo "    make clean              Remove generated data files"
	@echo ""

# ─── Local setup ─────────────────────────────────────────────────────────────
setup:
	$(PYTHON) -m venv venv
	. venv/bin/activate && $(PIP) install --upgrade pip && $(PIP) install -r requirements.txt
	cp -n .env.example .env || true
	mkdir -p data/raw data/processed data/reports
	@echo "Setup complete. Activate venv: source venv/bin/activate (Linux/Mac) or .\\venv\\Scripts\\activate (Windows)"

install:
	$(PIP) install -r requirements.txt

# ─── Server ──────────────────────────────────────────────────────────────────
server:
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# ─── Simulator ───────────────────────────────────────────────────────────────
simulate-normal:
	$(PYTHON) -m simulator.traffic_simulator --mode normal --clients $(CLIENTS) --rpc $(RPC) --url $(URL) --run-id normal_$(shell date +%s)

simulate-burst:
	$(PYTHON) -m simulator.traffic_simulator --mode burst --clients $(CLIENTS) --rpc $(RPC) --url $(URL) --run-id burst_$(shell date +%s)

simulate-slow:
	$(PYTHON) -m simulator.traffic_simulator --mode slow --clients 5 --rpc 3 --url $(URL) --run-id slow_$(shell date +%s)

simulate-suspicious:
	$(PYTHON) -m simulator.traffic_simulator --mode suspicious --clients 10 --rpc 30 --url $(URL) --run-id suspicious_$(shell date +%s)

simulate-mixed:
	$(PYTHON) -m simulator.traffic_simulator --mode mixed --clients $(CLIENTS) --rpc $(RPC) --url $(URL) --run-id $(RUN_ID)

# ─── Capture ─────────────────────────────────────────────────────────────────
capture:
	$(PYTHON) -m capture.capture_tshark --interface $(INTERFACE) --duration $(DURATION) --run-id cap_$(shell date +%s)

# ─── Analysis ────────────────────────────────────────────────────────────────
analyze:
	$(PYTHON) -m analysis.analyze_logs --run-id $(RUN_ID)
	$(PYTHON) -m analysis.anomaly_detection --run-id $(RUN_ID)

report:
	$(PYTHON) -m analysis.report_generator --run-id $(RUN_ID)

# ─── Full experiment ─────────────────────────────────────────────────────────
full-experiment:
	@echo "=== Step 1: Starting server in background ==="
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 &
	sleep 3
	@echo "=== Step 2: Running mixed simulation ==="
	$(PYTHON) -m simulator.traffic_simulator --mode mixed --clients 30 --rpc 15 --url $(URL) --run-id $(RUN_ID)
	@echo "=== Step 3: Analysis ==="
	$(PYTHON) -m analysis.analyze_logs --run-id $(RUN_ID)
	$(PYTHON) -m analysis.anomaly_detection --run-id $(RUN_ID)
	@echo "=== Step 4: Report ==="
	$(PYTHON) -m analysis.report_generator --run-id $(RUN_ID)
	@echo "=== Done! Report: data/reports/report_$(RUN_ID).html ==="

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
