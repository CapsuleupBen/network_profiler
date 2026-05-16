"""
Cross-platform demo runner — equivalent to `make demo` but works on Windows.

Usage:
    python scripts/demo.py
    python scripts/demo.py --url http://localhost:8000
    python scripts/demo.py --skip-slow   # skip the slow scenario (saves ~2 min)
"""
from __future__ import annotations

import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import typer

app = typer.Typer(add_completion=False)

SCENARIOS = [
    ("normal",     20, 10),
    ("burst",      40, 20),
    ("slow",        5,  4),
    ("suspicious",  5, 30),
    ("mixed",      25, 12),
]


def _run(cmd: list[str]) -> int:
    """Run a subprocess, stream output, and return exit code."""
    proc = subprocess.run(cmd, env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    return proc.returncode


def _server_alive(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health", timeout=3):
            return True
    except Exception:
        return False


@app.command()
def main(
    url: str = typer.Option("http://localhost:8000", "--url", "-u"),
    skip_slow: bool = typer.Option(False, "--skip-slow", help="Skip slow scenario (~2 min)"),
) -> None:
    """Run all demo traffic scenarios and generate reports."""
    print()
    print("=" * 62)
    print("  AI Inference Network Profiler — Full Demo")
    print(f"  Target: {url}")
    print("=" * 62)
    print()

    if not _server_alive(url):
        print(f"ERROR: Server not reachable at {url}")
        print("Start it first: python -m uvicorn app.main:app --port 8000")
        raise typer.Exit(1)

    print("Server is up. Starting scenarios ...\n")

    reports = []
    t_start = time.time()

    for i, (mode, clients, rpc) in enumerate(SCENARIOS, 1):
        if skip_slow and mode == "slow":
            print(f"--- {i}/{len(SCENARIOS)}: {mode} SKIPPED (--skip-slow) ---")
            continue

        run_id = f"demo_{mode}"
        print(f"--- {i}/{len(SCENARIOS)}: {mode}  ({clients} clients x {rpc} req) ---")

        cmds = [
            [sys.executable, "-m", "simulator.traffic_simulator",
             "--mode", mode, "--clients", str(clients), "--rpc", str(rpc),
             "--url", url, "--run-id", run_id],
            [sys.executable, "-m", "analysis.analyze_logs",      "--run-id", run_id],
            [sys.executable, "-m", "analysis.anomaly_detection",  "--run-id", run_id],
            [sys.executable, "-m", "analysis.summary",            "--run-id", run_id],
            [sys.executable, "-m", "analysis.report_generator",  "--run-id", run_id],
        ]

        for cmd in cmds:
            rc = _run(cmd)
            if rc != 0:
                print(f"  WARNING: command exited with code {rc}")

        report_path = Path(f"data/reports/report_{run_id}.html")
        if report_path.exists():
            reports.append(str(report_path.resolve()))
        print()

    elapsed = time.time() - t_start
    print("=" * 62)
    print(f"  Demo complete in {elapsed:.0f}s")
    print("  Reports:")
    for r in reports:
        print(f"    {r}")
    print()
    print("  Open any report in your browser to explore the results.")
    print("=" * 62)
    print()


if __name__ == "__main__":
    app()
