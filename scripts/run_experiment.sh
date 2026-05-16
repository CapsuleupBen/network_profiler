#!/usr/bin/env bash
# ─── run_experiment.sh ────────────────────────────────────────────────────────
# Complete end-to-end experiment script.
# Run from the project root: ./scripts/run_experiment.sh [mode] [clients] [rpc]
#
# Examples:
#   ./scripts/run_experiment.sh normal 20 10
#   ./scripts/run_experiment.sh burst  50 20
#   ./scripts/run_experiment.sh mixed  30 15

set -euo pipefail

MODE="${1:-mixed}"
CLIENTS="${2:-20}"
RPC="${3:-10}"
RUN_ID="${MODE}_$(date +%s)"
URL="${TARGET_URL:-http://localhost:8000}"
SERVER_PID=""

cleanup() {
  if [[ -n "$SERVER_PID" ]]; then
    echo "[run] Stopping server (PID $SERVER_PID) …"
    kill "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# ── 1. Start server ───────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════╗"
echo "║  AI Inference Network Profiler — Experiment  ║"
echo "╚══════════════════════════════════════════════╝"
echo ""
echo "[run] Mode=$MODE  Clients=$CLIENTS  RPC=$RPC  RunID=$RUN_ID"
echo ""
echo "[run] Starting FastAPI server …"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --log-level warning &
SERVER_PID=$!
sleep 3

# Health check
for i in {1..10}; do
  if curl -sf "$URL/health" > /dev/null 2>&1; then
    echo "[run] Server ready."
    break
  fi
  echo "[run] Waiting for server … ($i/10)"
  sleep 2
done

# ── 2. Simulate traffic ───────────────────────────────────────────────────────
echo ""
echo "[run] Running $MODE traffic simulation …"
python -m simulator.traffic_simulator \
  --mode "$MODE" \
  --clients "$CLIENTS" \
  --rpc "$RPC" \
  --url "$URL" \
  --run-id "$RUN_ID"

# ── 3. Analysis ───────────────────────────────────────────────────────────────
echo ""
echo "[run] Running analysis pipeline …"
python -m analysis.analyze_logs --run-id "$RUN_ID"
python -m analysis.anomaly_detection --run-id "$RUN_ID"

# ── 4. Report ─────────────────────────────────────────────────────────────────
echo ""
echo "[run] Generating report …"
python -m analysis.report_generator --run-id "$RUN_ID"

echo ""
echo "════════════════════════════════════════════════"
echo "  Done!  Report: data/reports/report_${RUN_ID}.html"
echo "════════════════════════════════════════════════"
echo ""
