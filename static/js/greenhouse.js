// Greenhouse monitoring: choose demo or authenticated real hardware for this browser.
Agri.ready.then(async user => {
  if (!user) return location.replace('/login');
  const id = location.pathname.split('/').filter(Boolean).at(-1);
  const modeSelect = document.getElementById('sensor-mode');
  const key = `agri-gh-mode-${user.id}-${id}`;
  modeSelect.value = sessionStorage.getItem(key) === 'real' ? 'real' : 'dummy';
  const status = document.getElementById('demo-status');
  const zoneLayout = document.getElementById('zone-layout');
  const metrics = document.querySelectorAll('.overviewgrid .metric');
  const metricNames = ['air_temperature', 'air_humidity', 'soil_moisture', 'light_lux'];

  function openPlotAnalytics(zone, plot, number, state, mode) {
    const dialog = document.getElementById('plot-analytics');
    const title = document.getElementById('analytics-title');
    const info = document.getElementById('analytics-info');
    const readings = document.getElementById('analytics-readings');
    title.textContent = `${zone.name} · Plot ${number}`;
    info.textContent = `${plot.name} · ${mode === 'dummy' ? 'Simulated readings' : 'Real device'} · ${state === 'unknown' ? 'Status not available' : state}`;
    readings.replaceChildren();
    if (mode === 'dummy' && plot.metrics?.length) {
      for (const metric of plot.metrics) {
        const card = document.createElement('div'); card.className = 'analytics-metric';
        const label = document.createElement('small'); label.textContent = metric.metric.replaceAll('_',' ');
        const value = document.createElement('strong'); value.textContent = `${metric.value} ${metric.unit}`;
        card.append(label,value); readings.append(card);
      }
    } else {
      const notice = document.createElement('p'); notice.textContent = 'Real measurements are stored by the backend. Latest-reading integration is pending; no status is inferred from missing metrics.';
      readings.append(notice);
    }
    if (typeof dialog.showModal === 'function') dialog.showModal(); else dialog.setAttribute('open', '');
  }

  async function refresh() {
    const mode = modeSelect.value;
    sessionStorage.setItem(key, mode);
    document.getElementById('mode-badge').textContent = mode === 'dummy' ? 'DEMO DATA' : 'REAL DEVICE DATA';
    document.getElementById('mode-description').textContent = mode === 'dummy'
      ? 'Simulated values only. These do not come from real devices.'
      : 'Only authenticated device declarations and readings are displayed.';
    document.getElementById('generate-dummy').hidden = mode !== 'dummy';
    document.getElementById('create-pairing').hidden = mode !== 'real';
    metrics.forEach(el => el.textContent = '—');
    zoneLayout.textContent = 'Loading zones…';
    try {
      const data = await Agri.api(`/greenhouses/${id}/layout?mode=${mode}`);
      document.getElementById('device-status').textContent = mode === 'real'
        ? (data.devices.length ? `Paired devices: ${data.devices.map(d => d.hardware_id).join(', ')}` : 'No devices paired yet')
        : 'Demo preview — no IoT hardware required';
      zoneLayout.replaceChildren();
      if (!data.zones.length) {
        zoneLayout.textContent = mode === 'dummy'
          ? 'No sample layout yet. Click Generate / Reset demo zones and plots.'
          : 'No real zones yet. Pair your device and send a layout declaration.';
      }
      // Floor plan only: numbers and statuses. Measurements belong in plot analytics.
      const lastMetrics = {};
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
          const state = !plot ? 'unused' : mode === 'dummy' ? demoStatuses[(i + zoneNumber - 1) % demoStatuses.length] : 'unknown';
          const tile = document.createElement(plot ? 'button' : 'div');
          tile.className = `floor-plot floor-${statusColor[state]}`;
          const num = String(i + 1).padStart(2, '0');
          tile.textContent = plot ? num : '—';
          tile.setAttribute('aria-label', plot ? `${zone.name}, plot ${num}, ${plot.name}, ${state}` : `${zone.name}, position ${num}, unused`);
          tile.title = plot ? `${plot.name} — ${state === 'unknown' ? 'status unavailable' : state}` : `Position ${num} — unused`;
          if (plot) {
            tile.type = 'button';
            tile.addEventListener('click', () => openPlotAnalytics(zone, plot, num, state, mode));
            if (mode === 'dummy' && plot.metrics) for (const reading of plot.metrics) lastMetrics[reading.metric] = `${reading.value} ${reading.unit}`;
          }
          grid.append(tile);
        }
        section.append(grid); zoneLayout.append(section);
      }
      if (mode === 'dummy') metricNames.forEach((name, i) => { metrics[i].textContent = lastMetrics[name] || '—'; });
    } catch (error) { zoneLayout.textContent = error.message; }
  }

  try {
    const result = await Agri.api(`/greenhouses/${id}`);
    document.getElementById('greenhouse-name').textContent = '🏡 ' + result.greenhouse.name;
    document.getElementById('greenhouse-meta').textContent = (result.greenhouse.location || 'No location') + ' · ' + (result.greenhouse.crop || 'No crop selected');
  } catch (error) { document.getElementById('greenhouse-meta').textContent = error.message; }

  modeSelect.addEventListener('change', () => { status.textContent = ''; refresh(); });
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
  await refresh();
});
