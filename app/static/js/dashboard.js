(() => {
  const POLL_MS = 2000;
  const GAUGE_CIRCUMFERENCE = 2 * Math.PI * 50; // r=50 -> ~314.16

  const els = {
    cropSelect: document.getElementById("crop-select"),
    soilSelect: document.getElementById("soil-select"),
    modeSelect: document.getElementById("mode-select"),
    recommendBtn: document.getElementById("recommend-btn"),
    openGuideBtn: document.getElementById("open-guide-btn"),
    closeGuideBtn: document.getElementById("close-guide-btn"),
    guideModal: document.getElementById("guide-modal"),
    pumpPill: document.getElementById("pump-pill"),
    pumpStatusLabel: document.getElementById("pump-status-label"),
    pumpCommandMeta: document.getElementById("pump-command-meta"),
    hwSubMoisture: document.getElementById("hw-sub-moisture"),
    hwSubRainfall: document.getElementById("hw-sub-rainfall"),
    connectionPill: document.getElementById("connection-pill"),
    connectionLabel: document.getElementById("connection-label"),
    lastSync: document.getElementById("last-sync"),
    decisionCard: document.getElementById("decision-card"),
    decisionContext: document.getElementById("decision-context"),
    decisionTitle: document.getElementById("decision-title"),
    decisionSummary: document.getElementById("decision-summary"),
    decisionSignals: document.getElementById("decision-signals"),
    sensorErrorBanner: document.getElementById("sensor-error-banner"),
    sensorErrorText: document.getElementById("sensor-error-text"),
    gaugeArc: document.getElementById("gauge-arc"),
    probabilityValue: document.getElementById("probability-value"),
    importanceList: document.getElementById("importance-list"),
    modelNameLabel: document.getElementById("model-name-label"),
    sourceChip: document.getElementById("source-chip"),
    historyTbody: document.getElementById("history-tbody"),
    chartCanvas: document.getElementById("telemetry-chart"),
  };

  let latestState = null;
  let explicitErrorMessage = null;

  function formatLocalTime(isoStr) {
    if (!isoStr) return "--";
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return "--";
    return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function clampPct(val, min, max) {
    if (val === null || val === undefined) return 0;
    return Math.max(0, Math.min(100, ((val - min) / (max - min)) * 100));
  }

  function renderFeatureImportances(items, modelName) {
    if (modelName) {
      els.modelNameLabel.textContent = `${modelName} · aggregated feature weights`;
    }
    els.importanceList.innerHTML = "";
    const maxImp = Math.max(...items.map((x) => x.importance), 0.01);

    items.forEach((item) => {
      const row = document.createElement("div");
      row.className = "imp-row";
      const pct = (item.importance * 100).toFixed(1);
      const widthPct = Math.max(4, (item.importance / maxImp) * 100);
      row.innerHTML = `
        <div class="imp-label">
          <span>${item.feature}</span>
          <span>${pct}%</span>
        </div>
        <div class="imp-track">
          <div class="imp-bar" style="width: ${widthPct.toFixed(1)}%"></div>
        </div>
      `;
      els.importanceList.appendChild(row);
    });
  }

  function updateSensorCards(state) {
    const sensors = state.sensors;
    Object.entries(sensors).forEach(([key, info]) => {
      const valEl = document.getElementById(`val-${key}`);
      const barEl = document.getElementById(`bar-${key}`);
      const timeEl = document.getElementById(`time-${key}`);
      const badgeEl = document.getElementById(`badge-${key}`);

      if (info.value === null || info.value === undefined) {
        valEl.textContent = "--";
        barEl.style.width = "0%";
        timeEl.textContent = "Unavailable";
        badgeEl.textContent = "OFFLINE";
        badgeEl.className = "sensor-badge awaiting";
      } else {
        valEl.textContent = Number(info.value).toFixed(1);
        const pct = clampPct(info.value, info.spec.min, info.spec.max);
        barEl.style.width = `${pct.toFixed(1)}%`;
        timeEl.textContent = formatLocalTime(info.updated_at);

        if (state.mode === "hardware" && info.stale) {
          badgeEl.textContent = "STALE";
          badgeEl.className = "sensor-badge stale";
        } else if (state.mode === "hardware" && info.hardware_connected) {
          badgeEl.textContent = "LIVE HW";
          badgeEl.className = "sensor-badge hw-live";
        } else {
          badgeEl.textContent = "DEMO";
          badgeEl.className = "sensor-badge";
        }
      }
    });

    const moistInfo = sensors.moisture;
    if (els.hwSubMoisture) {
      if (state.mode === "hardware" && moistInfo && moistInfo.raw !== null && moistInfo.raw !== undefined) {
        els.hwSubMoisture.textContent = `Analog Soil Sensor (Raw ADC: ${moistInfo.raw})`;
      } else {
        els.hwSubMoisture.textContent = "Analog Soil Sensor (A0)";
      }
    }

    const rainInfo = sensors.rainfall;
    if (els.hwSubRainfall) {
      if (state.mode === "hardware" && rainInfo && rainInfo.rain_detected !== null && rainInfo.rain_detected !== undefined) {
        els.hwSubRainfall.textContent = rainInfo.rain_detected
          ? "Digital Rain Sensor: Rain Detected"
          : "Digital Rain Sensor: No Rain";
      } else {
        els.hwSubRainfall.textContent = "Digital Rain Sensor (D5)";
      }
    }
  }

  function updatePumpPanel(state) {
    const pump = state.pump || {};
    const hwStatus = pump.hardware_status;
    const duration = pump.duration_seconds || 10;

    if (hwStatus === true) {
      els.pumpPill.className = "pump-pill on";
      els.pumpStatusLabel.textContent = "Pump: ON (Running)";
    } else if (hwStatus === false) {
      els.pumpPill.className = "pump-pill off";
      els.pumpStatusLabel.textContent = "Pump: OFF";
    } else {
      els.pumpPill.className = "pump-pill unknown";
      els.pumpStatusLabel.textContent = "Pump: Awaiting NodeMCU";
    }

    const cmdState = pump.command_pump === 1 ? `ON (${duration}s)` : "OFF";
    const cmdTime = pump.command_issued_at ? ` · ${formatLocalTime(pump.command_issued_at)}` : "";
    const cmdSource = pump.command_source ? ` · ${pump.command_source}` : "";
    els.pumpCommandMeta.textContent = `Command #${pump.command_id || 0}: ${cmdState}${cmdSource}${cmdTime}`;
  }

  function showErrorBanner(message) {
    if (!message) {
      els.sensorErrorBanner.classList.add("hidden");
      els.sensorErrorText.textContent = "";
      return;
    }
    els.sensorErrorBanner.classList.remove("hidden");
    els.sensorErrorText.textContent = message;
  }

  function updateDecisionHero(state) {
    const rec = state.recommendation;
    const ctx = state.context;
    els.decisionContext.textContent = `Crop: ${ctx.crop_type} · Soil: ${ctx.soil_type}`;
    els.decisionSignals.innerHTML = "";

    // Show explicit button error or hardware unavailability error if no recommendation yet
    if (explicitErrorMessage) {
      showErrorBanner(explicitErrorMessage);
    } else if (state.mode === "hardware" && !state.sensor_available && state.sensor_error) {
      showErrorBanner(state.sensor_error);
    } else {
      showErrorBanner(null);
    }

    if (!rec) {
      els.decisionCard.className = explicitErrorMessage
        ? "decision-card card state-error"
        : "decision-card card state-neutral";
      els.decisionTitle.textContent = state.sensor_available
        ? "Ready for Recommendation Check"
        : "Waiting for Real-Time Sensors";
      els.decisionSummary.innerHTML = state.sensor_available
        ? `Sensors are ready. Click <strong>Get Irrigation Recommendation</strong> to run the Random Forest model on the latest readings.`
        : `No live sensor packet available yet. Connect hardware sensors (or switch to <strong>Demo Sensor Stream</strong>) and click <strong>Get Irrigation Recommendation</strong>.`;
      els.probabilityValue.textContent = "--%";
      els.gaugeArc.style.strokeDashoffset = GAUGE_CIRCUMFERENCE;
      return;
    }

    const probPct = (rec.probability * 100).toFixed(1);
    els.probabilityValue.textContent = `${probPct}%`;
    const offset = GAUGE_CIRCUMFERENCE * (1 - rec.probability);
    els.gaugeArc.style.strokeDashoffset = offset.toFixed(2);

    const contextChanged =
      rec.crop_type !== ctx.crop_type || rec.soil_type !== ctx.soil_type;

    if (rec.irrigation_required) {
      els.decisionCard.className = "decision-card card state-irrigate";
      els.decisionTitle.textContent = "Irrigation Required";
      els.decisionSummary.textContent = `Evaluated at ${formatLocalTime(rec.evaluated_at)} for ${rec.crop_type} in ${rec.soil_type} soil (${probPct}% confidence). Decision stays locked until you request another check.`;
    } else {
      els.decisionCard.className = "decision-card card state-ok";
      els.decisionTitle.textContent = "No Irrigation Required";
      els.decisionSummary.textContent = `Evaluated at ${formatLocalTime(rec.evaluated_at)} for ${rec.crop_type} in ${rec.soil_type} soil (${probPct}% irrigation probability). Decision stays locked until you request another check.`;
    }

    if (contextChanged) {
      els.decisionSummary.textContent += ` (Selected context changed to ${ctx.crop_type} / ${ctx.soil_type} — click Get Irrigation Recommendation to re-evaluate.)`;
    }

    const snap = rec.sensor_snapshot;
    const chips = [
      `Checked: ${formatLocalTime(rec.evaluated_at)}`,
      `Moisture: ${snap.moisture.toFixed(1)}`,
      `Rainfall: ${snap.rainfall.toFixed(1)} mm`,
      `Temp: ${snap.temperature.toFixed(1)} °C`,
      `Humidity: ${snap.humidity.toFixed(1)} %`,
    ];
    chips.forEach((text) => {
      const span = document.createElement("span");
      span.className = "signal-chip";
      span.textContent = text;
      els.decisionSignals.appendChild(span);
    });
  }

  function updateHistoryTable(history) {
    els.historyTbody.innerHTML = "";
    const recent = [...history].reverse().slice(0, 12);

    if (recent.length === 0) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td colspan="8">No recommendation checks yet. Click "Get Irrigation Recommendation" to evaluate current sensor data.</td>`;
      els.historyTbody.appendChild(tr);
      return;
    }

    recent.forEach((row) => {
      const tr = document.createElement("tr");
      const badge = row.irrigation_required
        ? `<span class="pill-yes">Irrigate</span>`
        : `<span class="pill-no">No Irrigation</span>`;
      tr.innerHTML = `
        <td>${formatLocalTime(row.timestamp)}</td>
        <td>${row.crop_type} / ${row.soil_type}</td>
        <td>${row.temperature.toFixed(1)}</td>
        <td>${row.humidity.toFixed(1)}</td>
        <td>${row.moisture.toFixed(1)}</td>
        <td>${row.rainfall.toFixed(1)}</td>
        <td>${(row.probability * 100).toFixed(1)}%</td>
        <td>${badge}</td>
      `;
      els.historyTbody.appendChild(tr);
    });
  }

  function drawTelemetryChart(sensorHistory) {
    const canvas = els.chartCanvas;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(320, rect.width || 760);
    const height = 250;

    canvas.width = width * dpr;
    canvas.height = height * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const pad = { top: 16, right: 16, bottom: 26, left: 38 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    ctx.strokeStyle = "#e6efe9";
    ctx.fillStyle = "#6c8276";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.lineWidth = 1;

    [0, 25, 50, 75, 100].forEach((tick) => {
      const y = pad.top + plotH - (tick / 100) * plotH;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(width - pad.right, y);
      ctx.stroke();
      ctx.fillText(`${tick}%`, 4, y + 4);
    });

    if (!sensorHistory || sensorHistory.length < 2) {
      ctx.fillStyle = "#5a7265";
      ctx.font = "13px Segoe UI, sans-serif";
      ctx.fillText(
        "Waiting for sensor readings to plot trend...",
        pad.left + 16,
        pad.top + plotH / 2
      );
      return;
    }

    const series = [
      { key: "moisture", color: "#0d9488", min: 0, max: 100 },
      { key: "temperature", color: "#ea580c", min: 9, max: 42 },
      { key: "humidity", color: "#0284c7", min: 14, max: 100 },
      { key: "rainfall", color: "#4f46e5", min: 0, max: 300 },
    ];

    series.forEach((s) => {
      ctx.beginPath();
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.key === "moisture" ? 2.4 : 1.7;

      sensorHistory.forEach((pt, idx) => {
        const x = pad.left + (idx / (sensorHistory.length - 1)) * plotW;
        const norm = Math.max(0, Math.min(1, (pt[s.key] - s.min) / (s.max - s.min)));
        const y = pad.top + plotH - norm * plotH;
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    });

    const firstTime = formatLocalTime(sensorHistory[0].timestamp);
    const lastTime = formatLocalTime(sensorHistory[sensorHistory.length - 1].timestamp);
    ctx.fillStyle = "#6c8276";
    ctx.font = "11px Segoe UI, sans-serif";
    ctx.fillText(firstTime, pad.left, height - 6);
    const lastW = ctx.measureText(lastTime).width;
    ctx.fillText(lastTime, width - pad.right - lastW, height - 6);
  }

  function updateConnectionStatus(state) {
    els.modeSelect.value = state.mode;
    els.sourceChip.textContent = `Source: ${state.source}`;
    els.lastSync.textContent = `Last sensor packet: ${formatLocalTime(state.last_packet_at)}`;

    if (state.mode === "hardware" && !state.sensor_available) {
      els.connectionPill.className = "status-pill waiting";
      els.connectionLabel.textContent = "Real-Time Sensors Unavailable";
    } else if (state.mode === "hardware") {
      els.connectionPill.className = "status-pill online";
      els.connectionLabel.textContent = "Real-Time Sensors Online";
    } else {
      els.connectionPill.className = "status-pill online";
      els.connectionLabel.textContent = "Demo Sensor Stream Ready";
    }
  }

  function renderState(state) {
    latestState = state;
    if (state.sensor_available && explicitErrorMessage && !explicitErrorMessage.includes("Backend")) {
      explicitErrorMessage = null;
    }
    if (els.cropSelect.value !== state.context.crop_type) {
      els.cropSelect.value = state.context.crop_type;
    }
    if (els.soilSelect.value !== state.context.soil_type) {
      els.soilSelect.value = state.context.soil_type;
    }
    updateConnectionStatus(state);
    updateSensorCards(state);
    updatePumpPanel(state);
    updateDecisionHero(state);
    updateHistoryTable(state.history || []);
    drawTelemetryChart(state.sensor_history || []);
  }

  async function fetchState() {
    try {
      const res = await fetch("/api/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const state = await res.json();
      renderState(state);
    } catch (err) {
      els.connectionPill.className = "status-pill waiting";
      els.connectionLabel.textContent = "Backend Offline";
      explicitErrorMessage = "Cannot reach backend server. Ensure python app/server.py is running.";
      showErrorBanner(explicitErrorMessage);
      console.error("Failed to fetch state:", err);
    }
  }

  async function requestRecommendation() {
    els.recommendBtn.disabled = true;
    els.recommendBtn.textContent = "Checking Sensors...";
    try {
      const res = await fetch("/api/recommend", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          crop_type: els.cropSelect.value,
          soil_type: els.soilSelect.value,
        }),
      });
      const payload = await res.json();
      if (!res.ok) {
        explicitErrorMessage = payload.error || "Real-time sensors unavailable.";
        showErrorBanner(explicitErrorMessage);
        if (latestState) {
          els.decisionCard.className = latestState.recommendation
            ? els.decisionCard.className
            : "decision-card card state-error";
        }
        return;
      }
      explicitErrorMessage = null;
      renderState(payload);
    } catch (err) {
      explicitErrorMessage = "Unable to connect to backend server for recommendation.";
      showErrorBanner(explicitErrorMessage);
      console.error("Recommendation request failed:", err);
    } finally {
      els.recommendBtn.disabled = false;
      els.recommendBtn.textContent = "Get Irrigation Recommendation";
    }
  }

  async function postContextChange() {
    try {
      const res = await fetch("/api/context", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          crop_type: els.cropSelect.value,
          soil_type: els.soilSelect.value,
        }),
      });
      if (!res.ok) return;
      const state = await res.json();
      renderState(state);
    } catch (err) {
      console.error("Failed to update context:", err);
    }
  }

  async function postModeChange() {
    explicitErrorMessage = null;
    try {
      const res = await fetch("/api/sensor-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: els.modeSelect.value }),
      });
      if (!res.ok) return;
      const state = await res.json();
      renderState(state);
    } catch (err) {
      console.error("Failed to switch sensor mode:", err);
    }
  }

  async function init() {
    try {
      const metaRes = await fetch("/api/metadata");
      const meta = await metaRes.json();

      meta.crops.forEach((crop) => {
        const opt = document.createElement("option");
        opt.value = crop;
        opt.textContent = crop;
        els.cropSelect.appendChild(opt);
      });

      meta.soils.forEach((soil) => {
        const opt = document.createElement("option");
        opt.value = soil;
        opt.textContent = soil;
        els.soilSelect.appendChild(opt);
      });

      renderFeatureImportances(meta.feature_importances || [], meta.model_name);
    } catch (err) {
      explicitErrorMessage = "Failed to load metadata from backend server.";
      showErrorBanner(explicitErrorMessage);
    }

    els.cropSelect.addEventListener("change", postContextChange);
    els.soilSelect.addEventListener("change", postContextChange);
    els.modeSelect.addEventListener("change", postModeChange);
    els.recommendBtn.addEventListener("click", requestRecommendation);

    els.openGuideBtn.addEventListener("click", () => els.guideModal.classList.remove("hidden"));
    const apiSnippet = document.getElementById("api-endpoint-snippet");
    if (apiSnippet) {
      apiSnippet.textContent = apiSnippet.textContent.replace(
        "http://127.0.0.1:5000/api/sensors",
        `${window.location.origin}/api/sensors`
      );
    }
    const cmdSnippet = document.getElementById("api-command-snippet");
    if (cmdSnippet) {
      cmdSnippet.textContent = cmdSnippet.textContent.replace(
        "http://127.0.0.1:5000/api/command",
        `${window.location.origin}/api/command`
      );
    }
    els.closeGuideBtn.addEventListener("click", () => els.guideModal.classList.add("hidden"));
    els.guideModal.addEventListener("click", (e) => {
      if (e.target === els.guideModal) els.guideModal.classList.add("hidden");
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") els.guideModal.classList.add("hidden");
    });

    window.addEventListener("resize", () => {
      if (latestState) drawTelemetryChart(latestState.sensor_history || []);
    });

    await fetchState();
    setInterval(fetchState, POLL_MS);
  }

  init();
})();
