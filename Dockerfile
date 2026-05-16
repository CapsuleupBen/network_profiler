# ── Build stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Install build tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.11-slim

WORKDIR /app

# tshark for packet capture (optional — kept small with --no-install-recommends)
RUN apt-get update && apt-get install -y --no-install-recommends \
    tshark \
    libpcap-dev \
    && rm -rf /var/lib/apt/lists/*

# Allow tshark to run without root inside container
RUN setcap cap_net_raw,cap_net_admin+eip /usr/bin/dumpcap 2>/dev/null || true

COPY --from=builder /install /usr/local

# Copy source
COPY app/       ./app/
COPY simulator/ ./simulator/
COPY capture/   ./capture/
COPY analysis/  ./analysis/
COPY dashboard/ ./dashboard/

# Pre-create data directories
RUN mkdir -p data/raw data/processed data/reports

# Default env values (override with .env or docker-compose)
ENV SERVER_HOST=0.0.0.0
ENV SERVER_PORT=8000
ENV LOG_LEVEL=INFO
ENV USE_OPENAI=false

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]
