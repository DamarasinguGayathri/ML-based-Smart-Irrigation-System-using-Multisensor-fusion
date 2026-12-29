"""Serial-to-HTTP bridge for Smart_Irrigation.ino and compatible sensor nodes.

Reads lines from an Arduino COM port (9600 baud by default) and forwards
parsed temperature, humidity, moisture, and rainfall readings to the web
dashboard's /api/sensors endpoint without modifying Smart_Irrigation.ino.

Usage:
    python app/serial_bridge.py --port COM3 --baud 9600
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request

LINE_PATTERNS = {
    "temperature": re.compile(r"Temperature:\s*([-+]?\d+(?:\.\d+)?)", re.IGNORECASE),
    "humidity": re.compile(r"Humidity:\s*([-+]?\d+(?:\.\d+)?)", re.IGNORECASE),
    "moisture": re.compile(r"Moisture:\s*([-+]?\d+(?:\.\d+)?)", re.IGNORECASE),
    "rainfall": re.compile(r"Rainfall:\s*([-+]?\d+(?:\.\d+)?)", re.IGNORECASE),
}


def post_reading(api_url: str, payload: dict[str, float | str]) -> None:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            resp.read()
    except urllib.error.URLError as exc:
        print(f"[Bridge] Failed to reach {api_url}: {exc}")


def parse_serial_line(line: str) -> dict[str, float | int | bool]:
    """Parse either JSON sensor lines (including smart_irrigation.ino) or key-value lines."""
    stripped = line.strip()
    if not stripped:
        return {}

    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                result: dict[str, float | int | bool] = {}
                for k in ("temperature", "humidity", "moisture", "soil_moisture", "rainfall"):
                    if k in data and data[k] is not None:
                        result[k] = float(data[k])
                if "soil_moisture_raw" in data and data["soil_moisture_raw"] is not None:
                    result["soil_moisture_raw"] = int(data["soil_moisture_raw"])
                for k in ("rain", "pump_status"):
                    if k in data and data[k] is not None:
                        result[k] = bool(data[k])
                return result
        except (json.JSONDecodeError, TypeError, ValueError):
            return {}

    parsed: dict[str, float | int | bool] = {}
    for key, pattern in LINE_PATTERNS.items():
        match = pattern.search(stripped)
        if match:
            parsed[key] = float(match.group(1))
    return parsed


def run_bridge(port: str, baud: int, api_url: str) -> None:
    try:
        import serial  # type: ignore
    except ImportError as exc:
        raise SystemExit(
            "pyserial is required for hardware COM port reading. Install with: pip install pyserial"
        ) from exc

    print(f"[Bridge] Listening on {port} @ {baud} baud -> {api_url}")
    buffer: dict[str, float | str] = {"source": f"Arduino Serial ({port})"}

    with serial.Serial(port, baud, timeout=2) as ser:
        time.sleep(2)  # Allow Arduino auto-reset to settle
        while True:
            raw = ser.readline().decode("utf-8", errors="ignore").strip()
            if not raw:
                continue

            if raw.startswith("---"):
                if len(buffer) > 1:
                    post_reading(api_url, buffer)
                    print("[Bridge] Sent packet:", buffer)
                    buffer = {"source": f"Arduino Serial ({port})"}
                continue

            parsed = parse_serial_line(raw)
            if parsed:
                buffer.update(parsed)
                # Flush immediately if a JSON line or all 4 channels arrived
                if raw.startswith("{") or len(buffer) >= 5:
                    post_reading(api_url, buffer)
                    print("[Bridge] Sent packet:", buffer)
                    buffer = {"source": f"Arduino Serial ({port})"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Forward Arduino sensor readings to Smart Irrigation Dashboard.")
    parser.add_argument("--port", required=True, help="Serial port (e.g. COM3 or /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=9600, help="Baud rate (default: 9600)")
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:5000/api/sensors",
        help="Dashboard sensor ingestion URL",
    )
    args = parser.parse_args()
    run_bridge(args.port, args.baud, args.url)


if __name__ == "__main__":
    main()
