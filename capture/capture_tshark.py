"""
Packet capture driver — prefers tshark, falls back to a message telling the
user to install Wireshark/tshark.

Usage:
    python -m capture.capture_tshark --duration 60 --port 8000
    python -m capture.capture_tshark --interface lo --duration 30
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import typer

OUTPUT_DIR = Path("data/raw")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = typer.Typer(add_completion=False)


def _tshark_available() -> bool:
    return shutil.which("tshark") is not None


def capture_with_tshark(
    interface: str,
    port: int,
    duration: int,
    output_pcap: Path,
) -> Path:
    """Run tshark for *duration* seconds and save to pcap."""
    cmd = [
        "tshark",
        "-i", interface,
        "-f", f"tcp port {port}",
        "-a", f"duration:{duration}",
        "-w", str(output_pcap),
        "-q",          # quiet — no per-packet stdout
    ]
    print(f"[capture] Running: {' '.join(cmd)}")
    try:
        result = subprocess.run(cmd, timeout=duration + 10, check=True)
    except subprocess.CalledProcessError as exc:
        print(f"[capture] tshark exited with code {exc.returncode}")
        raise
    print(f"[capture] Capture saved -> {output_pcap}")
    return output_pcap


def extract_fields_tshark(pcap_path: Path, output_csv: Path) -> Path:
    """
    Use tshark to extract per-packet fields from a pcap file.

    Fields extracted:
        frame.time_epoch, ip.src, ip.dst, tcp.srcport, tcp.dstport,
        frame.len, ip.proto, tcp.flags, tcp.stream
    """
    fields = [
        "frame.time_epoch",
        "ip.src",
        "ip.dst",
        "tcp.srcport",
        "tcp.dstport",
        "frame.len",
        "ip.proto",
        "tcp.flags",
        "tcp.stream",
    ]

    field_args: list[str] = []
    for f in fields:
        field_args += ["-e", f]

    cmd = [
        "tshark",
        "-r", str(pcap_path),
        "-T", "fields",
        "-E", "header=y",
        "-E", "separator=,",
        "-E", "quote=d",
        "-E", "occurrence=f",
    ] + field_args

    print(f"[capture] Extracting fields from {pcap_path} …")
    with open(output_csv, "w", encoding="utf-8") as fout:
        result = subprocess.run(cmd, stdout=fout, check=True)

    print(f"[capture] Fields saved -> {output_csv}")
    return output_csv


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

@app.command()
def main(
    interface: str = typer.Option("lo", "--interface", "-i", help="Network interface (lo / eth0 / any)"),
    port: int = typer.Option(8000, "--port", "-p", help="TCP port to filter on"),
    duration: int = typer.Option(60, "--duration", "-d", help="Capture duration in seconds"),
    run_id: str = typer.Option("", "--run-id", help="Run identifier"),
) -> None:
    """Capture packets and extract flow features to CSV."""
    if not _tshark_available():
        print(
            "[capture] ERROR: tshark not found.\n"
            "  Linux/WSL:  sudo apt install tshark\n"
            "  Mac:        brew install wireshark   (then add tshark to PATH)\n"
            "  Windows:    install Wireshark -> check 'TShark' during setup\n"
            "\n"
            "  If running inside Docker, the compose file installs tshark automatically.\n"
            "  Skipping capture — analysis can still run from simulator logs alone."
        )
        raise typer.Exit(code=1)

    rid = run_id or f"cap_{int(time.time())}"
    pcap_path = OUTPUT_DIR / f"{rid}.pcapng"
    csv_path = OUTPUT_DIR / f"{rid}_packets.csv"

    print(f"[capture] Capturing on interface '{interface}' port {port} for {duration}s …")
    capture_with_tshark(interface, port, duration, pcap_path)
    extract_fields_tshark(pcap_path, csv_path)
    print(f"[capture] Complete.  PCAP: {pcap_path}  CSV: {csv_path}")


if __name__ == "__main__":
    app()
