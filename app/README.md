

# Smart Irrigation Web Dashboard

A live HTML/CSS/JS + Flask web dashboard for the `Smart_Irrigation` Random Forest pipeline (`models/random_forest_pipeline.joblib`).

- **No manual sensor entry**: `temperature`, `humidity`, `moisture`, and `rainfall` are never typed by the user—they are collected automatically from sensors (or the built-in automated sensor stream when hardware isn't attached).
- **Zero existing files modified**: All dashboard code lives inside `app/`.

## Run the Dashboard

```bash
python app/server.py
```

Then open: `http://127.0.0.1:5000`

## Connect Physical Sensors

### Option A: NodeMCU ESP8266 (`smart_irrigation.ino` over Wi-Fi)
`smart_irrigation.ino` sends telemetry every 5 seconds to `POST http://<host>:5000/api/sensors`:

```json
{
  "temperature": 28.4,
  "humidity": 61.0,
  "soil_moisture": 42,
  "soil_moisture_raw": 593,
  "rain": false,
  "pump_status": false
}
```

And polls `GET http://<host>:5000/api/command` every 2 seconds, receiving:

```json
{
  "pump": 1,
  "command_id": 3
}
```

Pump control is driven automatically by the ML recommendation (`POST /api/recommend`):
- **`Irrigation Required` (`1`)**: 16x2 I2C LCD displays `Irrigation` / `Required` first, turns the pump ON (`Pump Turned ON`) for 10 seconds, then automatically turns the pump OFF (`Pump OFF`).
- **`No Irrigation Required` (`0`)**: 16x2 I2C LCD displays `No Irrigation` / `Required` first, then switches to the `Pump OFF` state.

The server binds to `0.0.0.0:5000` by default (override with `HOST` / `PORT` env vars) so the NodeMCU can reach it on your local Wi-Fi network.

### Option B: Serial Bridge (Optional)
Install `pyserial` (`pip install pyserial`) and run (115200 baud for `smart_irrigation.ino`):

```bash
python app/serial_bridge.py --port COM3 --baud 115200
```
