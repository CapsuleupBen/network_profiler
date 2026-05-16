"""
Multi-client async traffic simulator.

Usage:
    python -m simulator.traffic_simulator --mode normal --clients 20 --rpc 10
    python -m simulator.traffic_simulator --mode burst  --clients 50 --rpc 5
    python -m simulator.traffic_simulator --help
"""
from __future__ import annotations

import asyncio
import csv
import json
import os
import random
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import aiohttp
import typer

from simulator.scenarios import ScenarioConfig, build_payload, get_scenario

app = typer.Typer(add_completion=False)

OUTPUT_DIR = Path("data/raw")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Data model for one request record
# ---------------------------------------------------------------------------

@dataclass
class RequestRecord:
    request_id: str
    client_id: str
    scenario: str
    request_index: int
    ts_sent: float
    ts_received: float
    latency_ms: float
    status_code: int
    request_bytes: int
    response_bytes: int
    is_bad_request: bool
    error: Optional[str]
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]


# ---------------------------------------------------------------------------
# Single-client coroutine
# ---------------------------------------------------------------------------

async def simulate_client(
    session: aiohttp.ClientSession,
    client_id: str,
    scenario: ScenarioConfig,
    requests_per_client: int,
    target_url: str,
    records: list[RequestRecord],
    semaphore: asyncio.Semaphore,
) -> None:
    for i in range(requests_per_client):
        payload, is_bad = build_payload(client_id, scenario, i)

        # Determine request body
        if isinstance(payload, str):
            body = payload
            headers = {"Content-Type": "text/plain"}
        else:
            body = json.dumps(payload)
            headers = {"Content-Type": "application/json"}

        body_bytes = body.encode() if isinstance(body, str) else body
        req_bytes = len(body_bytes)

        async with semaphore:
            ts_sent = time.time()
            status_code = -1
            resp_bytes = 0
            error_str: Optional[str] = None
            prompt_tokens: Optional[int] = None
            completion_tokens: Optional[int] = None

            try:
                async with session.post(
                    f"{target_url}/infer",
                    data=body_bytes,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    status_code = resp.status
                    resp_text = await resp.text()
                    resp_bytes = len(resp_text.encode())
                    if status_code == 200:
                        try:
                            data = json.loads(resp_text)
                            prompt_tokens = data.get("prompt_tokens")
                            completion_tokens = data.get("completion_tokens")
                        except json.JSONDecodeError:
                            pass
                    else:
                        error_str = resp_text[:200]
            except asyncio.TimeoutError:
                status_code = -1
                error_str = "timeout"
            except aiohttp.ClientError as exc:
                status_code = -1
                error_str = str(exc)[:200]

            ts_received = time.time()
            latency_ms = (ts_received - ts_sent) * 1000

            records.append(RequestRecord(
                request_id=str(uuid.uuid4()),
                client_id=client_id,
                scenario=scenario.name,
                request_index=i,
                ts_sent=ts_sent,
                ts_received=ts_received,
                latency_ms=round(latency_ms, 3),
                status_code=status_code,
                request_bytes=req_bytes,
                response_bytes=resp_bytes,
                is_bad_request=is_bad,
                error=error_str,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            ))

        # Inter-request delay
        delay = random.uniform(scenario.min_delay_s, scenario.max_delay_s)
        if delay > 0:
            await asyncio.sleep(delay)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

async def run_simulation(
    target_url: str,
    num_clients: int,
    requests_per_client: int,
    mode: str,
    max_concurrency: int,
    run_id: str,
) -> list[RequestRecord]:
    scenario = get_scenario(mode)
    semaphore = asyncio.Semaphore(max_concurrency)
    records: list[RequestRecord] = []

    connector = aiohttp.TCPConnector(limit=max_concurrency)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [
            simulate_client(
                session=session,
                client_id=f"client-{mode}-{i:04d}",
                scenario=scenario,
                requests_per_client=requests_per_client,
                target_url=target_url,
                records=records,
                semaphore=semaphore,
            )
            for i in range(num_clients)
        ]
        print(f"[simulator] Launching {num_clients} clients × {requests_per_client} req "
              f"| mode={mode} | concurrency={max_concurrency}")
        t0 = time.time()
        await asyncio.gather(*tasks)
        elapsed = time.time() - t0

    total = len(records)
    ok = sum(1 for r in records if r.status_code == 200)
    print(f"[simulator] Done in {elapsed:.1f}s — {total} requests, {ok} ok, "
          f"{total - ok} errors  ({ok/max(total,1)*100:.1f}% success)")

    return records


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def save_records(records: list[RequestRecord], run_id: str) -> Path:
    csv_path = OUTPUT_DIR / f"simulator_{run_id}.csv"
    if not records:
        print("[simulator] No records to save.")
        return csv_path

    fieldnames = list(asdict(records[0]).keys())
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(asdict(r) for r in records)

    print(f"[simulator] Records saved -> {csv_path}")
    return csv_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    mode: str = typer.Option("normal", "--mode", "-m", help="Traffic mode: normal|burst|slow|suspicious|mixed"),
    clients: int = typer.Option(20, "--clients", "-c", help="Number of concurrent clients"),
    rpc: int = typer.Option(10, "--rpc", "-r", help="Requests per client"),
    url: str = typer.Option("http://localhost:8000", "--url", "-u", help="Target server URL"),
    concurrency: int = typer.Option(50, "--concurrency", help="Max simultaneous HTTP connections"),
    run_id: str = typer.Option("", "--run-id", help="Run identifier (auto-generated if empty)"),
) -> None:
    """Simulate AI-inference traffic against the FastAPI server."""
    if not run_id:
        run_id = f"{mode}_{int(time.time())}"

    records = asyncio.run(
        run_simulation(
            target_url=url,
            num_clients=clients,
            requests_per_client=rpc,
            mode=mode,
            max_concurrency=concurrency,
            run_id=run_id,
        )
    )
    save_records(records, run_id)


if __name__ == "__main__":
    app()
