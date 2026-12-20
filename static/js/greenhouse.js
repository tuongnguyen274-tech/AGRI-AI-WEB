// AGRI-AI v0.7.4 — one source of truth for sensor overview readings.
// Greenhouse monitoring: choose demo or authenticated real hardware for this browser.
Agri.ready.then(async user => {
  if (!user) return location.replace('/login');
  const id = location.pathname.split('/').filter(Boolean).at(-1);
  const simHubLink = document.getElementById('open-ai-sim-hub');
  if (simHubLink) simHubLink.href = `/greenhouses/${id}/growth-simulation`;
  const modeSelect = document.getElementById('sensor-mode');
  const key = `agri-gh-mode-${user.id}-${id}`;
  // Greenhouse data source is fixed by its backend type, not browser preferences.
  const greenhouseInfo = await Agri.api(`/greenhouses/${id}`);
  modeSelect.value = greenhouseInfo.greenhouse.is_simulator ? 'dummy' : 'real';
  const status = document.getElementById('demo-status');
  const zoneLayout = document.getElementById('zone-layout');
  const sensorCards = [...document.querySelectorAll('.overview-sensor-card')];
  const sensorMap = new Map(sensorCards.map(card => [card.dataset.metric, card]));
  const overviewGrid = document.getElementById('overview-sensor-grid') || document.querySelector('.overviewgrid');
  const knownDynamicKeys = new Set();
  let initialDynamicSyncDone = false;

  const DYN_ICON_MAP = {
    sun: '☀️', droplet: '💧', thermometer: '🌡️', wind: '🌬️',
    zap: '⚡', sprout: '🌱', flask: '🧪', activity: '📡'
  };

  function showOverviewToast(text) {
    let stack = document.getElementById('ai-toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'ai-toast-stack';
      stack.className = 'ai-toast-stack';
      document.body.append(stack);
    }
    const toast = document.createElement('div');
    toast.className = 'ai-toast';
    toast.textContent = text;
    stack.append(toast);
    setTimeout(() => toast.remove(), 5200);
  }

  async function syncDynamicOverviewSensors() {
    if (!overviewGrid) return;
    try {
      const live = await Agri.api(`/greenhouses/${id}/sensors/live`);
      const masterToggle = document.getElementById('overview-autopilot-toggle');
      const masterText = document.getElementById('overview-autopilot-text');
      const actStrip = document.getElementById('overview-actuator-strip');
      if (masterToggle && document.activeElement !== masterToggle) {
        masterToggle.checked = Boolean(live.auto_pilot_enabled);
      }
      if (masterText) {
        masterText.textContent = live.auto_pilot_enabled
          ? 'Auto-Pilot Toàn hệ thống: ĐANG BẬT'
          : 'Auto-Pilot Toàn hệ thống: TẮT';
      }
      if (actStrip && Array.isArray(live.actuators)) {
        const icons = { fan: '🌀', pump: '💧', light: '☀️', roof: '🪟' };
        actStrip.innerHTML = live.actuators.map(a => {
          const on = a.state === 'ON' || a.state === 'OPEN';
          return `<div class="actuator-pill ${on ? 'is-on' : ''}"><span>${icons[a.kind] || '⚙️'} <strong>${Agri.escape(a.label)}</strong></span><span class="actuator-state-tag">${Agri.escape(a.state)}</span></div>`;
        }).join('');
      }
      for (const s of (live.sensors || [])) {
        // Also keep core simulator readings fresh on Overview when Auto-Pilot / Sim runs!
        if (!s.auto_discovered) continue;
        if (sensorMap.has(s.metric_key)) continue;

        if (!knownDynamicKeys.has(s.metric_key)) {
          knownDynamicKeys.add(s.metric_key);
          if (initialDynamicSyncDone) {
            const u = s.unit ? ` (${s.unit})` : '';
            showOverviewToast(`🔌 Đã phát hiện cảm biến mới trên nhà kính: ${s.display_name}${u}`);
          }
        }

        let dynCard = overviewGrid.querySelector(`.overview-sensor-card[data-dyn-metric="${CSS.escape(s.metric_key)}"]`);
        if (!dynCard) {
          dynCard = document.createElement('div');
          dynCard.className = 'card overview-sensor-card';
          dynCard.dataset.dynMetric = s.metric_key;
          dynCard.style.borderColor = '#9fd461';
          const icon = DYN_ICON_MAP[s.icon] || '📡';
          dynCard.innerHTML = `
            <div class="tiny" style="display:flex;justify-content:space-between;align-items:center;gap:6px">
              <span class="dyn-ov-title">${icon} ${Agri.escape(s.display_name)}</span>
              <span class="ai-chip auto-added">🧠 AI Auto-Added</span>
            </div>
            <div class="metric">—</div>
            <div class="tiny sensor-source">AI Plug-and-Play</div>
          `;
          overviewGrid.append(dynCard);
        }

        const valEl = dynCard.querySelector('.metric');
        const srcEl = dynCard.querySelector('.sensor-source');
        const locTxt = Array.isArray(s.locations) && s.locations.length
          ? `📍 ${s.locations.join(', ')}`
          : `📍 ${s.zone_id}/${s.plot_id}`;
        if (s.value == null) {
          valEl.textContent = '—';
          srcEl.textContent = `No reading yet · ${locTxt}`;
        } else {
          const formatted = Number(s.value).toLocaleString(undefined, { maximumFractionDigits: 2 });
          valEl.textContent = `${formatted}${s.unit ? ' ' + s.unit : ''}`;
          const thrInfo = (s.min_threshold != null && s.max_threshold != null)
            ? `Ngưỡng: ${s.min_threshold}–${s.max_threshold}${s.unit ? ' ' + s.unit : ''} · ${locTxt}`
            : `AI Plug-and-Play · ${locTxt}`;
          srcEl.textContent = thrInfo;
        }
      }
      initialDynamicSyncDone = true;
    } catch {
      // Quietly ignore transient polling issues
    }
  }
  let latestReal = [];
  let latestDummy = [];
  let dummyPlotStatuses = new Map();
  let realPlotStatuses = new Map();
  let dummyColorMode = "demo_range";

  function updateFloorPlanExplanation() {
    const note = document.getElementById('floor-color-explanation');
    if (note) note.textContent = '';
  }

  // Change only the displayed numbers. Never clear/rebuild the page on a timer.
  function renderSensorCards(mode) {
    const sourceReadings = mode === 'dummy' ? latestDummy : latestReal;
    for (const card of sensorCards) {
      const metricId = card.dataset.metric;
      const readings = sourceReadings.filter(reading =>
        reading.metric === metricId &&
        reading.status === 'fresh' &&
        reading.value !== null &&
        reading.value !== undefined &&
        Number.isFinite(Number(reading.value)) &&
        (mode === 'dummy' || reading.quality === 'OK')
      );
      const valueEl = card.querySelector('.metric');
      const sourceEl = card.querySelector('.sensor-source');

      if (readings.length === 0) {
        valueEl.textContent = '—';
        const hasPrevious = sourceReadings.some(r => r.metric === metricId);
        sourceEl.textContent = hasPrevious ? 'No fresh valid reading' : 'No reading yet';
        continue;
      }

      // One latest reading per connected plot; never mix greenhouses.
      const average = readings.reduce((sum, r) => sum + Number(r.value), 0) / readings.length;
      const formatted = average.toLocaleString(undefined, { maximumFractionDigits: 2 });
      valueEl.textContent = `${formatted}${readings[0].unit ? ' ' + readings[0].unit : ''}`;
      const label = mode === 'dummy' ? 'SIMULATED' :
        (readings.some(r => r.provenance === 'SIMULATED') ? 'SIMULATED' : 'REAL');
      sourceEl.textContent = `${label} · Live · ${readings.length} plot(s)`;
    }
  }

  // Update existing plot buttons without rebuilding the 24-position grid.
  function renderPlotColors(mode) {
    const states = mode === 'dummy' ? dummyPlotStatuses : realPlotStatuses;
    const colors = { healthy: 'green', warning: 'yellow', critical: 'red', unknown: 'gray', unused: 'gray' };
    for (const tile of zoneLayout.querySelectorAll('[data-zone-id][data-plot-id]')) {
      const result = states.get(`${tile.dataset.zoneId}/${tile.dataset.plotId}`);
      const state = result?.status || 'unknown';
      for (const color of ['green', 'yellow', 'red', 'gray']) {
        tile.classList.remove(`floor-${color}`);
      }
      tile.classList.add(`floor-${colors[state] || 'gray'}`);
      tile.dataset.plotState = state;
      tile.title = `${tile.dataset.plotName} — ${state}${result?.reason ? ' (' + result.reason + ')' : ''}`;
    }
  }

  // This is data-only polling. It never calls location.reload(), clears cards,
  // replaces navigation, or reconstructs the floor-plan HTML.
  let updatingLiveData = false;
  async function updateLiveNumbers() {
    if (refreshing || updatingLiveData || document.hidden) return;
    updatingLiveData = true;
    const requestedMode = modeSelect.value;
    try {
      const path = requestedMode === 'dummy' ? 'gateway/latest' : 'telemetry/latest';
      const live = await Agri.api(`/greenhouses/${id}/${path}`);
      if (modeSelect.value !== requestedMode) return;

      if (requestedMode === 'dummy') {
        latestDummy = live.measurements || [];
        dummyColorMode = live.color_mode || "configured_thresholds";
        updateFloorPlanExplanation();
        dummyPlotStatuses = new Map((live.plot_statuses || []).map(
          plot => [`${plot.zone_id}/${plot.plot_id}`, plot]
        ));
      } else {
        latestReal = live.measurements || [];
        realPlotStatuses = new Map((live.plot_statuses || []).map(
          plot => [`${plot.zone_id}/${plot.plot_id}`, plot]
        ));
      }
      renderSensorCards(requestedMode);
      renderPlotColors(requestedMode);
      await syncDynamicOverviewSensors();
    } catch (error) {
      console.warn('Live readings could not be updated:', error);
    } finally {
      updatingLiveData = false;
    }
  }

  function metricLabel(metricId) {
    const names = {
      air_temperature: 'Air temperature',
      air_humidity: 'Air humidity',
      soil_moisture: 'Soil moisture',
      light_intensity: 'Light',
      light_lux: 'Light',
      soil_temperature: 'Soil temperature',
      ph: 'pH',
      ec: 'EC',
      air_quality: 'Air quality'
    };
    return names[metricId] || metricId.replaceAll('_', ' ');
  }

  function metricAppearance(entry) {
    if (entry.status !== 'fresh') {
      return { status: entry.status, style: 'muted', reason: entry.reason || '' };
    }
    const status = entry.classification || 'unknown';
    if (['healthy', 'warning', 'critical'].includes(status)) {
      return { status, style: status, reason: entry.reason || '' };
    }
    return { status: 'Not configured', style: 'muted', reason: '' };
  }

  function buildMetricCard(entry) {
    const appearance = metricAppearance(entry);
    const card = document.createElement('div');
    card.className = `analytics-metric metric-${appearance.style}`;

    const label = document.createElement('small');
    label.textContent = entry.label || metricLabel(entry.metric);

    const value = document.createElement('strong');
    value.textContent = entry.value == null
      ? '—'
      : `${entry.value}${entry.unit ? ' ' + entry.unit : ''}`;

    const meta = document.createElement('div');
    meta.className = 'metric-meta';

    const badge = document.createElement('span');
    badge.className = `metric-badge metric-${appearance.style}`;
    badge.textContent = appearance.status;

    meta.append(badge);

    card.append(label, value, meta);
    if (appearance.reason && (appearance.style === 'warning' || appearance.style === 'critical')) {
      const reason = document.createElement('p');
      reason.className = 'metric-reason';
      reason.textContent = appearance.reason;
      card.append(reason);
    }
    return card;
  }

  // Each pair forms one row in the two-column popup.
  const POPUP_METRIC_ORDER = [
    'air_temperature', 'soil_temperature',
    'air_humidity', 'ph',
    'soil_moisture', 'ec',
    'light_lux', 'air_quality'
  ];

  function orderedPlotReadings(readings) {
    const position = metric => {
      // Older payloads may call the light metric light_intensity.
      const name = metric === 'light_intensity' ? 'light_lux' : metric;
      const index = POPUP_METRIC_ORDER.indexOf(name);
      return index === -1 ? POPUP_METRIC_ORDER.length : index;
    };
    return [...readings].sort((a, b) => position(a.metric) - position(b.metric));
  }

  function openPlotAnalytics(zone, plot, number, state, mode) {
    const dialog = document.getElementById('plot-analytics');
    const title = document.getElementById('analytics-title');
    const info = document.getElementById('analytics-info');
    const readings = document.getElementById('analytics-readings');
    title.textContent = `${zone.name} · Plot ${number}`;
    info.textContent = `${plot.name} · ${mode === 'dummy' ? 'Simulator readings' : 'Real device'} · ${state === 'unknown' ? 'Status not available' : state}`;
    readings.replaceChildren();
    if (mode === 'dummy') {
      const current = latestDummy.filter(r => r.zone_id === zone.id && r.plot_id === plot.id);
      if (!current.length) {
        const p = document.createElement('p');
        p.textContent = 'No gateway simulator readings for this plot yet. Enable the simulator and generate a sample.';
        readings.append(p);
      }
      for (const metric of orderedPlotReadings(current)) {
        readings.append(buildMetricCard(metric));
      }
    } else {
      const found = latestReal.filter(r => r.zone_id === zone.id && r.plot_id === plot.id);
      if (!found.length) {
        const p = document.createElement('p');
        p.textContent = 'No measurements received for this plot.';
        readings.append(p);
      }
      for (const reading of orderedPlotReadings(found)) {
        readings.append(buildMetricCard(reading));
      }
    }
      const existingAiLink = document.getElementById('plot-ask-ai');
      if (existingAiLink) existingAiLink.remove();
      const askAi = document.createElement('a');
      askAi.id = 'plot-ask-ai';
      askAi.className = 'primary action-link';
      askAi.style.marginTop = '14px';
      askAi.textContent = '✨ Hỏi AI về Plot này';
      askAi.href = `/greenhouses/${id}/ai-assistant?` + new URLSearchParams({
        scope: 'plot',
        zone_id: zone.id,
        plot_id: plot.id,
        prompt: `Phân tích tình trạng hiện tại của ${zone.name} - ${plot.name} (trạng thái: ${state}) và đề xuất cách xử lý.`
      }).toString();
      readings.after(askAi);

    if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
  }

  // A native dialog covers the page with a dark backdrop. Click outside its
  // visible rectangle to close it; clicking cards or scrolling inside does not.
  const plotDialog = document.getElementById('plot-analytics');
  plotDialog.addEventListener('click', event => {
    if (event.target !== plotDialog) return;
    const bounds = plotDialog.getBoundingClientRect();
    const outside = event.clientX < bounds.left || event.clientX > bounds.right ||
      event.clientY < bounds.top || event.clientY > bounds.bottom;
    if (outside) plotDialog.close();
  });

  let refreshing = false;

  async function refresh() {
    // Avoid two requests replacing each other's results.
    if (refreshing) return;
    refreshing = true;

    const mode = modeSelect.value;
    updateFloorPlanExplanation();
    sessionStorage.setItem(key, mode);
    document.getElementById('mode-badge').textContent = mode === 'dummy' ? 'DEMO DATA' : 'REAL DEVICE DATA';
    document.getElementById('mode-description').textContent = mode === 'dummy'
      ? 'Virtual sensor data'
      : 'Live device data';
    document.getElementById('generate-dummy').hidden = mode !== 'dummy';
    document.getElementById('create-pairing').hidden = mode !== 'real';
    sensorCards.forEach(card => { card.querySelector('.metric').textContent='—'; card.querySelector('.sensor-source').textContent='No data available'; });
    latestReal=[];realPlotStatuses.clear();latestDummy=[];dummyPlotStatuses.clear();
    zoneLayout.textContent = 'Loading zones…';
    try {
      const data = await Agri.api(`/greenhouses/${id}/layout?mode=${mode}`);
      document.getElementById('device-status').textContent = mode === 'real'
        ? (data.devices.length ? `Paired devices: ${data.devices.map(d => d.hardware_id).join(', ')}` : 'No devices paired yet')
        : 'Simulator greenhouse';
      if (mode === 'dummy') {
        const live=await Agri.api(`/greenhouses/${id}/gateway/latest`);
        latestDummy=live.measurements;dummyColorMode=live.color_mode || "configured_thresholds";updateFloorPlanExplanation();dummyPlotStatuses=new Map((live.plot_statuses||[]).map(p=>[`${p.zone_id}/${p.plot_id}`,p]));
      }
      if (mode === 'real') {
        const live = await Agri.api(`/greenhouses/${id}/telemetry/latest`);
        latestReal=live.measurements;realPlotStatuses=new Map((live.plot_statuses||[]).map(p=>[`${p.zone_id}/${p.plot_id}`,p]));
        document.getElementById('device-status').textContent=live.devices.length
          ? live.devices.map(d=>`${d.hardware_id}: ${d.status.toUpperCase()}${d.last_seen_at ? ' (last seen '+d.last_seen_at+')' : ''}`).join(' · ')
          : 'No devices paired yet';
      }
      zoneLayout.replaceChildren();
      if (!data.zones.length) {
        zoneLayout.textContent = mode === 'dummy'
          ? 'No sample layout yet. Click Generate / Reset demo zones and plots.'
          : 'No real zones yet. Pair your device and send a layout declaration.';
      }
      // Floor plan only: numbers and statuses. Measurements belong in plot analytics.
      const metricTotals = new Map();
      const statusColor = {healthy:'green',warning:'yellow',critical:'red',unused:'gray',unknown:'gray'};
      const demoStatuses = ['healthy','healthy','healthy','warning','healthy','critical'];
      let zoneNumber = 0;
      for (const zone of data.zones) {
        zoneNumber++;
        const section = document.createElement('section'); section.className = 'floor-zone';
        const heading = document.createElement('div'); heading.className = 'floor-zone-heading';
        const h = document.createElement('h4'); h.textContent = zone.name; heading.append(h);
        const summary = document.createElement('small'); summary.textContent = `${zone.plots.length} connected plots`; heading.append(summary);
        section.append(heading);
        const grid = document.createElement('div'); grid.className = 'floor-plot-grid';
        // Sample layout has 24 positions (4 columns x 6 rows) per zone.
        // Real mode also shows 24 placeholders until hardware reports physical layout metadata.
        const slots = Math.max(24, zone.plots.length);
        for (let i = 0; i < slots; i++) {
          const plot = zone.plots[i];
          const state = !plot ? 'unused' : mode === 'dummy' ? (dummyPlotStatuses.get(`${zone.id}/${plot.id}`)?.status||'unknown') : (realPlotStatuses.get(`${zone.id}/${plot.id}`)?.status||'unknown');
          const tile = document.createElement(plot ? 'button' : 'div');
          tile.className = `floor-plot floor-${statusColor[state]}`;
          const num = String(i + 1).padStart(2, '0');
          tile.textContent = plot ? num : '—';
          tile.setAttribute('aria-label', plot ? `${zone.name}, plot ${num}, ${plot.name}, ${state}` : `${zone.name}, position ${num}, unused`);
          const result = plot ? (mode === 'dummy' ? dummyPlotStatuses : realPlotStatuses).get(`${zone.id}/${plot.id}`) : null;
          tile.title = plot ? `${plot.name} — ${state === 'unknown' ? 'status unavailable' : state}${result?.reason ? ' (' + result.reason + ')' : ''}` : `Position ${num} — unused`;
          if (plot) {
            tile.dataset.zoneId = zone.id;
            tile.dataset.plotId = plot.id;
            tile.dataset.plotName = plot.name;
            tile.dataset.plotState = state;
            tile.type = 'button';
            tile.addEventListener('click', () => openPlotAnalytics(zone, plot, num, tile.dataset.plotState, modeSelect.value));
            if (mode === 'dummy' && plot.metrics) for (const reading of plot.metrics) {
              const value = Number(reading.value);
              if (!Number.isFinite(value)) continue;
              const previous = metricTotals.get(reading.metric) || {sum:0,count:0,unit:reading.unit || ''};
              previous.sum += value; previous.count++; metricTotals.set(reading.metric,previous);
            }
          }
          grid.append(tile);
        }
        section.append(grid); zoneLayout.append(section);
      }
      // Overview displays LIVE readings. The Analytics chart separately
      // displays the 30-day DAILY averages from /analytics/history.
      renderSensorCards(mode);
      await syncDynamicOverviewSensors();

    } catch (error) { zoneLayout.textContent = error.message; }
    finally { refreshing = false; }
  }

  try {
    const result = await Agri.api(`/greenhouses/${id}`);
    document.getElementById('greenhouse-name').textContent = '🏡 ' + result.greenhouse.name;
    document.getElementById('greenhouse-meta').textContent = (result.greenhouse.location || 'No location') + ' · ' + (result.greenhouse.crop || 'No crop selected');
  } catch (error) { document.getElementById('greenhouse-meta').textContent = error.message; }

  // No source selector: each greenhouse has a permanent monitoring source.
  document.getElementById('generate-dummy').addEventListener('click', async () => {
    if (modeSelect.value !== 'dummy') return;
    status.textContent = 'Generating…';
    try { await Agri.api(`/greenhouses/${id}/dummy/generate`, {method:'POST'});
      status.textContent = 'Demo layout generated successfully.'; await refresh();
    } catch (error) { status.textContent = error.message; }
  });
  document.getElementById('create-pairing').addEventListener('click', async () => {
    if (modeSelect.value !== 'real') return;
    const el = document.getElementById('pairing-result');
    try { const data = await Agri.api(`/greenhouses/${id}/pairing-code`, {method:'POST'});
      el.textContent = `One-time code (expires in 10 minutes): ${data.pairing_code} — Keep it private.`;
    } catch (error) { el.textContent = error.message; }
  });
  document.getElementById('overview-autopilot-toggle')?.addEventListener('change', async e => {
    const enabled = e.target.checked;
    const msg = document.getElementById('overview-autopilot-msg');
    try {
      await Agri.api('/sim/autopilot', {
        method: 'POST',
        body: JSON.stringify({ greenhouse_id: Number(id), enabled })
      });
      if (msg) {
        msg.textContent = enabled
          ? '✓ Đã BẬT Auto-Pilot cho toàn bộ nhà kính & chuyển Actuator sang chế độ tự động!'
          : 'Đã TẮT Auto-Pilot toàn nhà kính (chế độ Manual).';
      }
      await syncDynamicOverviewSensors();
    } catch (err) {
      if (msg) msg.textContent = `Lỗi: ${err.message}`;
    }
  });

  document.getElementById('overview-ai-adapt-btn')?.addEventListener('click', async () => {
    const btn = document.getElementById('overview-ai-adapt-btn');
    const msg = document.getElementById('overview-autopilot-msg');
    if (btn) btn.disabled = true;
    if (msg) msg.textContent = 'Đang gọi AI tối ưu bộ ngưỡng & đồng bộ thẳng vào trang Settings...';
    try {
      const res = await Agri.api(`/greenhouses/${id}/thresholds/ai-adapt`, {
        method: 'POST',
        body: JSON.stringify({})
      });
      const detail = (res.applied_thresholds || []).map(t => `${t.metric}: ${t.min}–${t.max}`).join(', ');
      if (msg) msg.textContent = `✨ Đã đồng bộ ngưỡng mới vào Settings & Actuators (${detail})`;
      showOverviewToast('✨ Đã cập nhật ngưỡng AI đồng bộ vào trang Settings!');
      await updateLiveNumbers();
    } catch (err) {
      if (msg) msg.textContent = `Lỗi AI Adapt: ${err.message}`;
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  window.addEventListener('agri-gateway-updated', updateLiveNumbers);
  await refresh();

  // Check for data every 2 seconds, without refreshing the page.
  // The backend worker generates new values according to Send interval.
  const DATA_CHECK_INTERVAL_MS = 2000;
  const poll = window.setInterval(updateLiveNumbers, DATA_CHECK_INTERVAL_MS);
  window.addEventListener('pagehide', () => window.clearInterval(poll), { once: true });
});

