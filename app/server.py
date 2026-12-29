from __future__ import annotations

import math
import os
import random
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from flask import Flask, jsonify, render_template, request

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_PATH = BASE_DIR / "models" / "random_forest_pipeline.joblib"
APP_DIR = Path(__file__).resolve().parent

# Hardware readings older than this threshold are treated as unavailable/stale
SENSOR_STALE_SECONDS = int(os.environ.get("SENSOR_STALE_SECONDS", 120))

app = Flask(
    __name__,
    template_folder=str(APP_DIR / "templates"),
    static_folder=str(APP_DIR / "static"),
)

# Load trained Random Forest pipeline once at startup
model = joblib.load(MODEL_PATH)
# Use single-threaded prediction for low-latency single-row web requests
model.named_steps["classifier"].n_jobs = 1

_encoder = model.named_steps["preprocessor"].named_transformers_["categorical"]
CROP_OPTIONS: list[str] = [str(c) for c in _encoder.categories_[0]]
SOIL_OPTIONS: list[str] = [str(s) for s in _encoder.categories_[1]]
POSITIVE_INDEX: int = list(model.classes_).index(1)

SENSOR_CHANNELS = ("temperature", "humidity", "moisture", "rainfall")

# Dataset-calibrated sensor operating ranges (aligned with ESP8266 NodeMCU telemetry)
SENSOR_SPECS: dict[str, dict[str, Any]] = {
    "temperature": {"label": "Temperature", "unit": "°C", "min": 9.0, "max": 42.0, "optimal": [18.0, 34.0]},
    "humidity": {"label": "Humidity", "unit": "%", "min": 14.0, "max": 100.0, "optimal": [45.0, 85.0]},
    "moisture": {"label": "Soil Moisture", "unit": "%", "min": 0.0, "max": 100.0, "optimal": [42.0, 65.0]},
    "rainfall": {"label": "Rainfall", "unit": "mm", "min": 0.0, "max": 300.0, "optimal": [50.0, 180.0]},
}

# Digital rain sensor mapping (smart_irrigation.ino sends boolean "rain")
RAIN_DETECTED_MM = float(os.environ.get("RAIN_DETECTED_MM", 250.0))
RAIN_DRY_MM = float(os.environ.get("RAIN_DRY_MM", 0.0))
PUMP_DURATION_SECONDS = int(os.environ.get("PUMP_DURATION_SECONDS", 10))
PUMP_COMMAND_TTL_SECONDS = int(os.environ.get("PUMP_COMMAND_TTL_SECONDS", 20))


class SensorUnavailableError(RuntimeError):
    """Raised when real-time sensors are missing or stale during recommendation."""

    def __init__(self, message: str, missing: list[str], stale: list[str]) -> None:
        super().__init__(message)
        self.missing = missing
        self.stale = stale


def compute_feature_importances() -> list[dict[str, Any]]:
    """Aggregate Random Forest feature importances into human-readable groups."""
    names = model.named_steps["preprocessor"].get_feature_names_out()
    importances = model.named_steps["classifier"].feature_importances_

    grouped: dict[str, float] = {
        "Soil Moisture": 0.0,
        "Rainfall": 0.0,
        "Temperature": 0.0,
        "Humidity": 0.0,
        "Crop Type": 0.0,
        "Soil Type": 0.0,
    }
    for name, val in zip(names, importances):
        if name == "remainder__moisture":
            grouped["Soil Moisture"] += float(val)
        elif name == "remainder__rainfall":
            grouped["Rainfall"] += float(val)
        elif name == "remainder__temperature":
            grouped["Temperature"] += float(val)
        elif name == "remainder__humidity":
            grouped["Humidity"] += float(val)
        elif name.startswith("categorical__crop_type_"):
            grouped["Crop Type"] += float(val)
        elif name.startswith("categorical__soil_type_"):
            grouped["Soil Type"] += float(val)

    return [
        {"feature": k, "importance": round(v, 4)}
        for k, v in sorted(grouped.items(), key=lambda item: item[1], reverse=True)
    ]


FEATURE_IMPORTANCES = compute_feature_importances()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


def _parse_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not math.isnan(value):
        return bool(int(value))
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("1", "true", "yes", "on"):
            return True
        if norm in ("0", "false", "no", "off"):
            return False
    raise ValueError(f"Invalid boolean value for '{field_name}'")


def _parse_finite_float(value: Any, field_name: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric sensor value for '{field_name}'") from exc
    if math.isnan(num) or math.isinf(num):
        raise ValueError(f"Non-finite sensor value for '{field_name}'")
    return round(num, 2)


class SensorCollector:
    """Thread-safe store for sensor-collected telemetry, ML inference, and pump commands.

    Temperature, humidity, moisture, and rainfall arrive from physical sensors
    (e.g. ESP8266 NodeMCU running smart_irrigation.ino via POST /api/sensors or
    serial bridge) or from the optional demo stream. Irrigation recommendations
    are computed on demand, and pump commands are served to NodeMCU via GET /api/command.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._mode = "hardware"  # Default to real-time hardware sensors
        self._source_label = "Real-Time Hardware Sensors (NodeMCU / API)"
        self._step = 0
        self._selected_crop = "Wheat" if "Wheat" in CROP_OPTIONS else CROP_OPTIONS[0]
        self._selected_soil = "Loamy" if "Loamy" in SOIL_OPTIONS else SOIL_OPTIONS[0]

        self._hardware_readings: dict[str, float | None] = {k: None for k in SENSOR_CHANNELS}
        self._hardware_updated_dt: dict[str, datetime | None] = {k: None for k in SENSOR_CHANNELS}
        self._hardware_seen: dict[str, bool] = {k: False for k in SENSOR_CHANNELS}
        self._hardware_last_packet_dt: datetime | None = None

        # Extra telemetry fields sent by smart_irrigation.ino
        self._hardware_soil_raw: int | None = None
        self._hardware_rain_detected: bool | None = None
        self._hardware_pump_status: bool | None = None
        self._hardware_pump_updated_dt: datetime | None = None

        # Pump command state polled by smart_irrigation.ino via GET /api/command
        self._command_pump: int = 0
        self._command_id: int = 0
        self._command_issued_dt: datetime | None = None
        self._command_source: str = "Initial State"
        self._command_ack_on: bool = False

        self._sim_readings: dict[str, float] = self._compute_simulated_readings(self._step)
        self._sim_updated_dt: datetime = _utc_now()

        self._sensor_history_by_mode: dict[str, deque[dict[str, Any]]] = {
            "hardware": deque(maxlen=40),
            "simulator": deque(maxlen=40),
        }
        self._record_sensor_snapshot_locked("simulator")

        self._last_recommendation_by_mode: dict[str, dict[str, Any] | None] = {
            "hardware": None,
            "simulator": None,
        }
        self._rec_history_by_mode: dict[str, deque[dict[str, Any]]] = {
            "hardware": deque(maxlen=30),
            "simulator": deque(maxlen=30),
        }

    @staticmethod
    def _compute_simulated_readings(step: int) -> dict[str, float]:
        t = step * 0.28
        temp = 28.0 + 5.2 * math.sin(t * 0.55) + random.uniform(-0.35, 0.35)
        hum = 64.0 - 11.5 * math.sin(t * 0.55) + 4.5 * math.cos(t * 0.35) + random.uniform(-0.6, 0.6)
        moisture = 42.5 + 14.5 * math.cos(t * 0.42) + random.uniform(-0.7, 0.7)
        rainfall = 85.0 + 48.0 * math.sin(t * 0.25 + 1.1) + random.uniform(-1.5, 1.5)
        return {
            "temperature": round(max(9.5, min(41.5, temp)), 2),
            "humidity": round(max(15.0, min(99.0, hum)), 2),
            "moisture": round(max(20.0, min(70.0, moisture)), 2),
            "rainfall": round(max(20.0, min(295.0, rainfall)), 2),
        }

    def _active_readings_locked(self) -> tuple[dict[str, float | None], dict[str, datetime | None]]:
        if self._mode == "simulator":
            return dict(self._sim_readings), {k: self._sim_updated_dt for k in SENSOR_CHANNELS}
        return dict(self._hardware_readings), dict(self._hardware_updated_dt)

    def _check_availability_locked(self) -> tuple[bool, str | None, list[str], list[str]]:
        if self._mode == "simulator":
            return True, None, [], []

        now = _utc_now()
        missing: list[str] = []
        stale: list[str] = []
        oldest_age = 0

        for key in SENSOR_CHANNELS:
            val = self._hardware_readings[key]
            updated = self._hardware_updated_dt[key]
            if val is None or updated is None:
                missing.append(key)
            else:
                age = int((now - updated).total_seconds())
                if age > SENSOR_STALE_SECONDS:
                    stale.append(key)
                    oldest_age = max(oldest_age, age)

        if missing:
            msg = (
                "Real-time sensors unavailable: no readings received for "
                + ", ".join(missing)
                + ". Connect your sensors or switch to Demo Sensor Stream for testing."
            )
            return False, msg, missing, stale

        if stale:
            msg = (
                "Real-time sensors unavailable: sensor data is stale for "
                + ", ".join(stale)
                + f" (last packet {oldest_age}s ago; limit {SENSOR_STALE_SECONDS}s)."
            )
            return False, msg, missing, stale

        return True, None, [], []

    def _record_sensor_snapshot_locked(self, mode: str) -> None:
        if mode == "simulator":
            readings = self._sim_readings
            ts = _utc_iso(self._sim_updated_dt)
        else:
            if any(self._hardware_readings[k] is None for k in SENSOR_CHANNELS):
                return
            readings = {k: float(self._hardware_readings[k]) for k in SENSOR_CHANNELS}  # type: ignore[arg-type]
            ts = _utc_iso(self._hardware_last_packet_dt)

        self._sensor_history_by_mode[mode].append({
            "timestamp": ts,
            "temperature": round(float(readings["temperature"]), 2),
            "humidity": round(float(readings["humidity"]), 2),
            "moisture": round(float(readings["moisture"]), 2),
            "rainfall": round(float(readings["rainfall"]), 2),
        })

    def _predict_locked(self, readings: dict[str, float]) -> dict[str, Any]:
        input_df = pd.DataFrame([{
            "temperature": float(readings["temperature"]),
            "humidity": float(readings["humidity"]),
            "moisture": float(readings["moisture"]),
            "soil_type": self._selected_soil,
            "crop_type": self._selected_crop,
            "rainfall": float(readings["rainfall"]),
        }])
        prediction = int(model.predict(input_df)[0])
        probabilities = model.predict_proba(input_df)[0]
        probability = float(probabilities[POSITIVE_INDEX])
        evaluated_at = _utc_iso()

        return {
            "irrigation_required": prediction == 1,
            "prediction": prediction,
            "label": "Irrigation Required" if prediction == 1 else "No Irrigation Required",
            "probability": round(probability, 4),
            "crop_type": self._selected_crop,
            "soil_type": self._selected_soil,
            "evaluated_at": evaluated_at,
            "sensor_snapshot": {
                "temperature": round(float(readings["temperature"]), 2),
                "humidity": round(float(readings["humidity"]), 2),
                "moisture": round(float(readings["moisture"]), 2),
                "rainfall": round(float(readings["rainfall"]), 2),
            },
            "source": self._source_label,
        }

    def step_simulation(self) -> None:
        """Advance demo sensor stream in the background (without changing recommendation)."""
        with self._lock:
            if self._mode != "simulator":
                return

            self._step += 1
            self._sim_readings = self._compute_simulated_readings(self._step)
            self._sim_updated_dt = _utc_now()
            self._record_sensor_snapshot_locked("simulator")

    def _expire_pump_command_if_done_locked(self, now: datetime) -> None:
        """Clear an active pump=1 command after NodeMCU's 10s cycle expires."""
        if self._command_pump != 1 or self._command_issued_dt is None:
            return
        elapsed = (now - self._command_issued_dt).total_seconds()
        if elapsed >= PUMP_COMMAND_TTL_SECONDS:
            self._command_pump = 0

    def _issue_pump_command_locked(self, pump: int, source: str, now: datetime | None = None) -> None:
        if pump not in (0, 1):
            raise ValueError("pump must be 0 or 1")
        self._command_id += 1
        self._command_pump = pump
        self._command_issued_dt = now or _utc_now()
        self._command_source = source
        self._command_ack_on = False

    def ingest_hardware_reading(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Store incoming physical sensor packet from NodeMCU / ESP8266 / serial bridge."""
        updates: dict[str, float] = {}

        if payload.get("temperature") is not None:
            updates["temperature"] = _parse_finite_float(payload["temperature"], "temperature")

        if payload.get("humidity") is not None:
            updates["humidity"] = _parse_finite_float(payload["humidity"], "humidity")

        # Accept both canonical "moisture" and smart_irrigation.ino's "soil_moisture"
        moisture_raw_key = (
            "moisture" if payload.get("moisture") is not None
            else ("soil_moisture" if payload.get("soil_moisture") is not None else None)
        )
        if moisture_raw_key is not None:
            updates["moisture"] = _parse_finite_float(payload[moisture_raw_key], moisture_raw_key)

        soil_raw_adc: int | None = None
        if payload.get("soil_moisture_raw") is not None:
            soil_raw_adc = int(_parse_finite_float(payload["soil_moisture_raw"], "soil_moisture_raw"))

        rain_detected: bool | None = None
        if payload.get("rain") is not None:
            rain_detected = _parse_bool(payload["rain"], "rain")

        # Accept numeric "rainfall" or map smart_irrigation.ino's boolean "rain"
        if payload.get("rainfall") is not None:
            updates["rainfall"] = _parse_finite_float(payload["rainfall"], "rainfall")
        elif rain_detected is not None:
            updates["rainfall"] = RAIN_DETECTED_MM if rain_detected else RAIN_DRY_MM

        pump_status: bool | None = None
        if payload.get("pump_status") is not None:
            pump_status = _parse_bool(payload["pump_status"], "pump_status")

        if not updates and pump_status is None:
            raise ValueError(
                "Sensor payload must include at least one of: "
                "temperature, humidity, moisture/soil_moisture, rainfall/rain, pump_status"
            )

        is_nodemcu = any(
            k in payload for k in ("soil_moisture", "soil_moisture_raw", "rain", "pump_status")
        )
        default_source = "NodeMCU ESP8266 (Wi-Fi)" if is_nodemcu else "Hardware Sensor Node"
        source = str(payload.get("source") or default_source).strip()[:64]

        with self._lock:
            self._mode = "hardware"
            self._source_label = source
            now = _utc_now()

            for key, val in updates.items():
                self._hardware_readings[key] = val
                self._hardware_updated_dt[key] = now
                self._hardware_seen[key] = True

            if soil_raw_adc is not None:
                self._hardware_soil_raw = soil_raw_adc
            if rain_detected is not None:
                self._hardware_rain_detected = rain_detected
            if pump_status is not None:
                self._hardware_pump_status = pump_status
                self._hardware_pump_updated_dt = now
                if self._command_pump == 1:
                    if pump_status:
                        self._command_ack_on = True
                    elif self._command_ack_on:
                        # NodeMCU completed its 10s pulse and turned OFF
                        self._command_pump = 0

            self._expire_pump_command_if_done_locked(now)
            self._hardware_last_packet_dt = now
            if updates:
                self._record_sensor_snapshot_locked("hardware")
            return self.get_state_locked()

    def get_pump_command(self) -> dict[str, int]:
        """Return exact JSON contract expected by smart_irrigation.ino GET /api/command."""
        with self._lock:
            self._expire_pump_command_if_done_locked(_utc_now())
            return {
                "pump": int(self._command_pump),
                "command_id": int(self._command_id),
            }

    def recommend(
        self,
        crop_type: str | None = None,
        soil_type: str | None = None,
    ) -> dict[str, Any]:
        """Collect latest sensor readings on demand, compute prediction, and trigger pump command."""
        with self._lock:
            if crop_type is not None:
                crop_clean = crop_type.strip().title()
                if crop_clean not in CROP_OPTIONS:
                    raise ValueError(f"Invalid crop_type: {crop_type}")
                self._selected_crop = crop_clean

            if soil_type is not None:
                soil_clean = soil_type.strip().title()
                if soil_clean not in SOIL_OPTIONS:
                    raise ValueError(f"Invalid soil_type: {soil_type}")
                self._selected_soil = soil_clean

            available, error_msg, missing, stale = self._check_availability_locked()
            if not available:
                raise SensorUnavailableError(
                    error_msg or "Real-time sensors unavailable.",
                    missing=missing,
                    stale=stale,
                )

            readings_raw, _ = self._active_readings_locked()
            readings = {k: float(readings_raw[k]) for k in SENSOR_CHANNELS}  # type: ignore[arg-type]
            rec = self._predict_locked(readings)

            # Drive physical pump strictly from ML recommendation in hardware mode
            if self._mode == "hardware":
                now = _utc_now()
                if rec["irrigation_required"]:
                    self._issue_pump_command_locked(
                        1, source="ML Model (Irrigation Required)", now=now
                    )
                    rec["pump_command_sent"] = 1
                else:
                    self._issue_pump_command_locked(
                        0, source="ML Model (No Irrigation Required)", now=now
                    )
                    rec["pump_command_sent"] = 0

            self._last_recommendation_by_mode[self._mode] = rec
            self._rec_history_by_mode[self._mode].append({
                "timestamp": rec["evaluated_at"],
                "crop_type": rec["crop_type"],
                "soil_type": rec["soil_type"],
                "temperature": rec["sensor_snapshot"]["temperature"],
                "humidity": rec["sensor_snapshot"]["humidity"],
                "moisture": rec["sensor_snapshot"]["moisture"],
                "rainfall": rec["sensor_snapshot"]["rainfall"],
                "probability": rec["probability"],
                "irrigation_required": rec["irrigation_required"],
                "source": rec["source"],
            })
            return self.get_state_locked()

    def set_context(self, crop_type: str | None = None, soil_type: str | None = None) -> dict[str, Any]:
        """Update field context (crop & soil) — never alters sensor values or auto-predicts."""
        with self._lock:
            if crop_type is not None:
                crop_clean = crop_type.strip().title()
                if crop_clean not in CROP_OPTIONS:
                    raise ValueError(f"Invalid crop_type: {crop_type}")
                self._selected_crop = crop_clean

            if soil_type is not None:
                soil_clean = soil_type.strip().title()
                if soil_clean not in SOIL_OPTIONS:
                    raise ValueError(f"Invalid soil_type: {soil_type}")
                self._selected_soil = soil_clean

            return self.get_state_locked()

    def set_mode(self, mode: str) -> dict[str, Any]:
        if mode not in ("simulator", "hardware"):
            raise ValueError("mode must be 'simulator' or 'hardware'")

        with self._lock:
            self._mode = mode
            if mode == "simulator":
                self._source_label = "Demo Sensor Stream (Testing)"
                self._step += 1
                self._sim_readings = self._compute_simulated_readings(self._step)
                self._sim_updated_dt = _utc_now()
                self._record_sensor_snapshot_locked("simulator")
            else:
                self._source_label = "Real-Time Hardware Sensors (NodeMCU / API)"
            return self.get_state_locked()

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return self.get_state_locked()

    def get_state_locked(self) -> dict[str, Any]:
        now = _utc_now()
        self._expire_pump_command_if_done_locked(now)
        readings, updated_dts = self._active_readings_locked()
        available, error_msg, missing, stale = self._check_availability_locked()

        last_packet_dt = (
            self._sim_updated_dt if self._mode == "simulator" else self._hardware_last_packet_dt
        )

        sensors_payload: dict[str, dict[str, Any]] = {}
        for key in SENSOR_CHANNELS:
            entry: dict[str, Any] = {
                "value": readings[key],
                "updated_at": _utc_iso(updated_dts[key]) if updated_dts[key] else None,
                "hardware_connected": self._hardware_seen[key] if self._mode == "hardware" else True,
                "stale": key in stale,
                "spec": SENSOR_SPECS[key],
            }
            if key == "moisture" and self._mode == "hardware":
                entry["raw"] = self._hardware_soil_raw
            if key == "rainfall" and self._mode == "hardware":
                entry["rain_detected"] = self._hardware_rain_detected
            sensors_payload[key] = entry

        return {
            "mode": self._mode,
            "source": self._source_label,
            "last_packet_at": _utc_iso(last_packet_dt) if last_packet_dt else None,
            "sensor_available": available,
            "sensor_error": error_msg,
            "missing_sensors": missing,
            "stale_sensors": stale,
            "stale_limit_seconds": SENSOR_STALE_SECONDS,
            "sensors": sensors_payload,
            "pump": {
                "hardware_status": self._hardware_pump_status,
                "hardware_updated_at": (
                    _utc_iso(self._hardware_pump_updated_dt)
                    if self._hardware_pump_updated_dt
                    else None
                ),
                "command_pump": self._command_pump,
                "command_id": self._command_id,
                "command_issued_at": (
                    _utc_iso(self._command_issued_dt) if self._command_issued_dt else None
                ),
                "command_source": self._command_source,
                "duration_seconds": PUMP_DURATION_SECONDS,
            },
            "context": {
                "crop_type": self._selected_crop,
                "soil_type": self._selected_soil,
            },
            "recommendation": self._last_recommendation_by_mode[self._mode],
            "sensor_history": list(self._sensor_history_by_mode[self._mode]),
            "history": list(self._rec_history_by_mode[self._mode]),
        }


collector = SensorCollector()


def _background_sensor_loop() -> None:
    while True:
        time.sleep(3.0)
        collector.step_simulation()


_sim_thread = threading.Thread(target=_background_sensor_loop, daemon=True)
_sim_thread.start()


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/metadata")
def get_metadata():
    return jsonify({
        "crops": CROP_OPTIONS,
        "soils": SOIL_OPTIONS,
        "sensor_specs": SENSOR_SPECS,
        "feature_importances": FEATURE_IMPORTANCES,
        "model_name": "RandomForestClassifier (100 trees)",
        "stale_limit_seconds": SENSOR_STALE_SECONDS,
        "pump_duration_seconds": PUMP_DURATION_SECONDS,
    })


@app.get("/api/state")
def get_state():
    return jsonify(collector.get_state())


@app.post("/api/recommend")
def get_recommendation():
    """On-demand ML inference from latest sensor values; raises 503 if sensors unavailable."""
    data = request.get_json(silent=True) or {}
    try:
        state = collector.recommend(
            crop_type=data.get("crop_type"),
            soil_type=data.get("soil_type"),
        )
        return jsonify(state), 200
    except SensorUnavailableError as exc:
        return jsonify({
            "error": str(exc),
            "missing_sensors": exc.missing,
            "stale_sensors": exc.stale,
        }), 503
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/api/context")
def update_context():
    data = request.get_json(silent=True) or {}
    try:
        state = collector.set_context(
            crop_type=data.get("crop_type"),
            soil_type=data.get("soil_type"),
        )
        return jsonify(state)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/api/sensor-mode")
def update_sensor_mode():
    data = request.get_json(silent=True) or {}
    mode = str(data.get("mode", "")).strip().lower()
    try:
        state = collector.set_mode(mode)
        return jsonify(state)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/api/sensors")
def ingest_sensors():
    """Endpoint for physical sensors (smart_irrigation.ino NodeMCU / serial bridge)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected JSON object payload"}), 400

    try:
        state = collector.ingest_hardware_reading(data)
        return jsonify(state), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.get("/api/command")
def get_pump_command():
    """Polled by smart_irrigation.ino every 2 seconds: returns {pump, command_id}."""
    return jsonify(collector.get_pump_command()), 200


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", 5000))
    app.run(host=host, port=port, debug=False, threaded=True)
