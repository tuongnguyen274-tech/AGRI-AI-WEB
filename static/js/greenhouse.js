// AGRI-AI v0.7.4 — one source of truth for sensor overview readings.
// Greenhouse monitoring: choose demo or authenticated real hardware for this browser.
Agri.ready.then(async user => {
  if (!user) return location.replace('/login');
  const id = location.pathname.split('/').filter(Boolean).at(-1);
  const nav=document.getElementById('greenhouse-analytics-nav');
  if(nav){nav.innerHTML=`<a href="/greenhouses/${id}">Overview</a><a href="/greenhouses/${id}/plant-health">Plant health</a><a href="/greenhouses/${id}/sensor-analytics">Sensor analytics</a><a href="/greenhouses/${id}/alerts">Alerts</a>`;}
  const modeSelect = document.getElementById('sensor-mode');
  const key = `agri-gh-mode-${user.id}-${id}`;
  modeSelect.value = sessionStorage.getItem(key) === 'real' ? 'real' : 'dummy';
  const status = document.getElementById('demo-status');
  const zoneLayout = document.getElementById('zone-layout');
  const sensorCards = [...document.querySelectorAll('.overview-sensor-card')];
  const sensorMap = new Map(sensorCards.map(card => [card.dataset.metric, card]));
  let latestReal = [];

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
      const found = latestReal.filter(r => r.zone_id === zone.id && r.plot_id === plot.id);
      if (!found.length) { const p=document.createElement('p');p.textContent='No measurements received for this plot.';readings.append(p); }
      for (const r of found) {
        const item=document.createElement('div');item.className='analytics-metric';
        const name=document.createElement('small');name.textContent=r.metric.replaceAll('_',' ');
        const value=document.createElement('strong');value.textContent=`${r.value} ${r.unit} · ${r.provenance} · ${r.status.toUpperCase()} · ${r.timestamp}`;
        item.append(name,value);readings.append(item);
      }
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
    sensorCards.forEach(card => { card.querySelector('.metric').textContent='—'; card.querySelector('.sensor-source').textContent='No data available'; });
    latestReal=[];
    zoneLayout.textContent = 'Loading zones…';
    try {
      const data = await Agri.api(`/greenhouses/${id}/layout?mode=${mode}`);
      document.getElementById('device-status').textContent = mode === 'real'
        ? (data.devices.length ? `Paired devices: ${data.devices.map(d => d.hardware_id).join(', ')}` : 'No devices paired yet')
        : 'Demo preview — no IoT hardware required';
      if (mode === 'real') {
        const live = await Agri.api(`/greenhouses/${id}/telemetry/latest`);
        latestReal=live.measurements;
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
      // Use exactly the same owner-scoped 30-day API as Plant Health and Sensor Analytics.
      // Never mix fallback HTML values with API data or pretend unavailable sensors have data.
      const history = mode === 'dummy' ? await Agri.api(`/greenhouses/${id}/analytics/history?mode=dummy&scope=greenhouse&days=30`) : null;
      for (const card of sensorCards) {
        const reading = history?.current?.[card.dataset.metric];
        const valueEl = card.querySelector('.metric');
        const sourceEl = card.querySelector('.sensor-source');
        if (mode === 'real') {
          const fresh=latestReal.filter(r=>r.metric===card.dataset.metric && r.status==='fresh' && r.quality==='OK');
          if (fresh.length) {
            const value=fresh.reduce((sum,r)=>sum+r.value,0)/fresh.length;
            valueEl.textContent=`${value.toLocaleString(undefined,{maximumFractionDigits:2})} ${fresh[0].unit}`;
            sourceEl.textContent=`${fresh.some(r=>r.provenance==='SIMULATED')?'SIMULATED':'REAL'} · Fresh · ${fresh.length} plot(s)`;
          } else { valueEl.textContent='—'; sourceEl.textContent=latestReal.some(r=>r.metric===card.dataset.metric)?'STALE / no fresh valid reading':'No valid reading'; }
          continue;
        }
        if (reading && reading.value !== null && reading.value !== undefined && Number.isFinite(Number(reading.value))) {
          const displayed = Number(reading.value).toLocaleString(undefined, {maximumFractionDigits:2});
          valueEl.textContent = `${displayed}${reading.unit ? ' ' + reading.unit : ''}`;
          sourceEl.textContent = `${mode === 'dummy' ? 'Simulated' : 'Measured'} · ${reading.recorded_day || 'Latest available day'} · ${history.plot_count} plot(s)`;
        } else {
          valueEl.textContent = '—';
          sourceEl.textContent = 'No measurements available';
        }
      }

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

// v0.8.0 supplemental pages linked without modifying floor-plan rendering.
Agri.ready.then(user=>{if(!user)return;const id=location.pathname.split('/')[2],nav=document.getElementById('greenhouse-analytics-nav');if(!nav)return;[['Growth simulation','growth-simulation'],['AI assistant','ai-assistant'],['Device control','device-control'],['Settings','settings']].forEach(([label,path])=>{const a=document.createElement('a');a.href=`/greenhouses/${id}/${path}`;a.textContent=label;nav.append(a);});});
