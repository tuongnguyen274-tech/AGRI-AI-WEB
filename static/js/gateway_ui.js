/*
 * AGRI-AI Gateway and Threshold Settings
 * ---------------------------------------
 * This file controls TWO existing forms:
 *   1. Simulator settings on Greenhouse Overview
 *   2. Threshold settings on Greenhouse Settings
 *
 * To change the sensor names shown in these forms, edit SENSORS below.
 * Data is stored by the backend, NOT in this JavaScript file.
 */

Agri.ready.then(async function startGatewayControls(user) {
  if (!user) return;

  const greenhouseId = window.location.pathname.split('/')[2];
  const get = id => document.getElementById(id);
  const escape = Agri.escape;

  // Keys MUST match the metric names in the backend and MQTT payload.
  const SENSORS = [
    { key: 'air_temperature', name: 'Air temperature', unit: '°C' },
    { key: 'air_humidity', name: 'Air humidity', unit: '%' },
    { key: 'soil_moisture', name: 'Soil moisture', unit: '%' },
    { key: 'light_lux', name: 'Light intensity', unit: 'lux' },
    { key: 'soil_temperature', name: 'Soil temperature', unit: '°C' },
    { key: 'ph', name: 'pH', unit: '' },
    { key: 'ec', name: 'EC', unit: 'mS/cm' },
    { key: 'air_quality', name: 'MQ135 air quality', unit: 'raw ADC' }
  ];

  const THRESHOLD_FIELDS = [
    { key: 'warning_min', label: 'Warning min' },
    { key: 'warning_max', label: 'Warning max' },
    { key: 'critical_min', label: 'Critical min' },
    { key: 'critical_max', label: 'Critical max' }
  ];

  const apiPath = suffix => `/greenhouses/${greenhouseId}${suffix}`;

  // --------------------------------------------------------------------
  // 1. SIMULATOR CONTROLS (Greenhouse Overview)
  // --------------------------------------------------------------------
  async function setupSimulator() {
    const panel = get('gateway-panel');
    if (!panel) return; // This page does not have simulator controls.

    const modeSelect = get('sensor-mode');
    const rangeContainer = get('gateway-ranges');
    const message = get('gateway-message');

    function updateVisibility() {
      panel.hidden = modeSelect.value !== 'dummy';
    }

    // Overview sets the fixed source before this component initializes.
    const greenhouse = (await Agri.api(apiPath(''))).greenhouse;
    modeSelect.value = greenhouse.is_simulator ? 'dummy' : 'real';
    updateVisibility();
    if (!greenhouse.is_simulator) return;

    // Build one editable Min/Max row per sensor.
    for (const sensor of SENSORS) {
      const row = document.createElement('div');
      row.className = 'gateway-range-row';
      row.innerHTML = `
        <strong>${escape(sensor.name)} <small>${escape(sensor.unit)}</small></strong>
        <label>Min
          <input type="number" step="any" data-gateway="${sensor.key}" data-bound="minimum">
        </label>
        <label>Max
          <input type="number" step="any" data-gateway="${sensor.key}" data-bound="maximum">
        </label>
      `;
      rangeContainer.append(row);
    }

    function rangeInput(sensorKey, bound) {
      return rangeContainer.querySelector(
        `[data-gateway="${sensorKey}"][data-bound="${bound}"]`
      );
    }

    async function loadSimulatorSettings() {
      try {
        const config = await Agri.api(apiPath('/gateway'));

        for (const sensor of SENSORS) {
          const bounds = config.ranges[sensor.key] || [];
          rangeInput(sensor.key, 'minimum').value = bounds[0] ?? '';
          rangeInput(sensor.key, 'maximum').value = bounds[1] ?? '';
        }

        get('gateway-enabled').checked = config.enabled;
        get('gateway-interval').value = config.interval_seconds;
        showWorkerState(config);
      } catch (error) {
        message.textContent = error.message;
      }
    }

    function showWorkerState(config) {
      if (config.enabled && !config.worker_healthy) {
        message.textContent = 'Simulator enabled, but gateway worker is OFFLINE. Start the gateway Docker service. Last sample: ' + (config.last_generated_at || 'none');
      } else {
        message.textContent = `${config.enabled ? 'Running automatically' : 'Stopped'} · last sample: ${config.last_generated_at || 'none'}`;
      }
    }

    // Poll only status; do not overwrite values while a farmer is editing inputs.
    async function refreshWorkerStatus() {
      try {
        const config = await Agri.api(apiPath('/gateway'));
        showWorkerState(config);
      } catch (error) {
        message.textContent = 'Simulator status unavailable: ' + error.message;
      }
    }

    async function saveSimulatorSettings() {
      try {
        const ranges = {};
        for (const sensor of SENSORS) {
          ranges[sensor.key] = {
            minimum: Number(rangeInput(sensor.key, 'minimum').value),
            maximum: Number(rangeInput(sensor.key, 'maximum').value)
          };
        }

        const saved = await Agri.api(apiPath('/gateway'), {
          method: 'PUT',
          body: JSON.stringify({
            enabled: get('gateway-enabled').checked,
            interval_seconds: Number(get('gateway-interval').value),
            ranges
          })
        });

        showWorkerState(saved);
        window.dispatchEvent(new Event('agri-gateway-updated'));
      } catch (error) {
        message.textContent = error.message;
      }
    }

    async function generateOneSample() {
      try {
        const result = await Agri.api(apiPath('/gateway/sample'), {
          method: 'POST'
        });
        message.textContent = `${result.saved} new readings saved.`;
        window.dispatchEvent(new Event('agri-gateway-updated'));
      } catch (error) {
        message.textContent = error.message;
      }
    }

    get('gateway-save').addEventListener('click', saveSimulatorSettings);
    get('gateway-sample').addEventListener('click', generateOneSample);
    await loadSimulatorSettings();
    const statusTimer = window.setInterval(() => {
      if (!document.hidden) refreshWorkerStatus();
    }, 10000);
    window.addEventListener('pagehide', () => clearInterval(statusTimer), {once: true});
  }

  // --------------------------------------------------------------------
  // 2. THRESHOLD EDITOR (Settings page)
  // --------------------------------------------------------------------
  async function setupThresholdEditor() {
    const container = get('threshold-fields');
    if (!container) return; // This page does not have thresholds.

    const modeSelect = get('threshold-mode');
    const message = get('threshold-message');
    const greenhouse = (await Agri.api(apiPath(''))).greenhouse;
    modeSelect.value = greenhouse.is_simulator ? 'dummy' : 'real';
    const thresholdLabel = get('threshold-source-label');
    if (thresholdLabel) thresholdLabel.textContent = greenhouse.is_simulator ? 'IoT Gateway Simulator' : 'Real hardware';
    if (greenhouse.is_simulator) {
      const allOption = get('threshold-all');
      if (allOption) allOption.closest('label').hidden = true;
    }

    let activeThresholdSensors = [...SENSORS];

    function appendThresholdRow(sensor, isDynamic = false) {
      if (container.querySelector(`[data-tmetric="${CSS.escape(sensor.key)}"]`)) return;
      const row = document.createElement('div');
      row.className = 'threshold-row';
      const inputs = THRESHOLD_FIELDS.map(field => `
        <label>${field.label}
          <input type="number" step="any"
            data-tmetric="${escape(sensor.key)}"
            data-tfield="${field.key}" placeholder="unset">
        </label>
      `).join('');

      const badge = isDynamic ? ' <span class="ai-chip auto-added">🧠 AI Auto-Added</span>' : '';
      row.innerHTML = `
        <strong>${escape(sensor.name)} <small>${escape(sensor.unit || '')}</small>${badge}</strong>
        ${inputs}
      `;
      container.append(row);
    }

    // Build a threshold row for each built-in sensor.
    for (const sensor of SENSORS) {
      appendThresholdRow(sensor, false);
    }

    function thresholdInput(sensorKey, fieldKey) {
      return container.querySelector(
        `[data-tmetric="${CSS.escape(sensorKey)}"][data-tfield="${fieldKey}"]`
      );
    }

    async function loadThresholds() {
      try {
        const config = await Agri.api(
          apiPath(`/thresholds?mode=${modeSelect.value}`)
        );

        const dynList = Array.isArray(config.dynamic_sensors) ? config.dynamic_sensors : [];
        activeThresholdSensors = [...SENSORS];
        for (const dyn of dynList) {
          if (!activeThresholdSensors.some(s => s.key === dyn.key)) {
            activeThresholdSensors.push(dyn);
            appendThresholdRow(dyn, true);
          }
        }

        for (const sensor of activeThresholdSensors) {
          for (const field of THRESHOLD_FIELDS) {
            const inp = thresholdInput(sensor.key, field.key);
            if (inp) {
              inp.value = config.metrics[sensor.key]?.[field.key] ?? '';
            }
          }
        }

        message.textContent = 'Thresholds loaded.';
      } catch (error) {
        message.textContent = error.message;
      }
    }

    async function saveThresholds() {
      try {
        const metrics = {};
        for (const sensor of activeThresholdSensors) {
          const limits = {};
          for (const field of THRESHOLD_FIELDS) {
            const text = thresholdInput(sensor.key, field.key).value.trim();
            limits[field.key] = text === '' ? null : Number(text);
          }
          metrics[sensor.key] = limits;
        }

        const result = await Agri.api(apiPath('/thresholds'), {
          method: 'PUT',
          body: JSON.stringify({
            mode: modeSelect.value,
            metrics,
            apply_to_all: get('threshold-all').checked
          })
        });

        message.textContent = `Saved ${modeSelect.value} threshold profile for ${result.updated_greenhouses.length} owned greenhouse(s).`;
      } catch (error) {
        message.textContent = error.message;
      }
    }

    // Threshold source cannot be changed from this page.
    get('threshold-save').addEventListener('click', saveThresholds);
    const adaptBtn = get('threshold-ai-adapt');
    if (adaptBtn) {
      adaptBtn.addEventListener('click', async () => {
        adaptBtn.disabled = true;
        message.textContent = 'Đang gọi AI tối ưu bộ ngưỡng theo loại cây trồng và giai đoạn hiện tại...';
        try {
          const res = await Agri.api(apiPath('/thresholds/ai-adapt'), {
            method: 'POST',
            body: JSON.stringify({})
          });
          await loadThresholds();
          const summaryList = (res.applied_thresholds || []).map(t => `${t.metric}: ${t.min}–${t.max}`).join(', ');
          message.textContent = `✨ ${res.summary} (${summaryList})`;
        } catch (error) {
          message.textContent = `Lỗi AI tối ưu ngưỡng: ${error.message}`;
        } finally {
          adaptBtn.disabled = false;
        }
      });
    }
    await loadThresholds();
  }

  await setupSimulator();
  await setupThresholdEditor();
});
