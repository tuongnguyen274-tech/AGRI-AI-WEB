// Environmental plant-health monitoring.
// No image diagnosis is claimed when a camera/AI model is not connected.
Agri.ready.then(startPlantHealth);

async function startPlantHealth(user) {
  if (!user) {
    window.location.replace('/login');
    return;
  }

  const greenhouseId = window.location.pathname.split('/')[2];
  const get = id => document.getElementById(id);
  const safe = Agri.escape;

  get('overview-link').href = `/greenhouses/${greenhouseId}`;

  function showError(message) {
    get('health-error').textContent = message;
  }

  function showEmpty(message) {
    return `<p class="muted">${safe(message)}</p>`;
  }

  function displayDate(value) {
    if (!value) return 'Unknown time';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'Unknown time' : date.toLocaleString();
  }

  let latestHealth = null;
  const healthFilters = { severity: '', zone: '', plot: '' };

  function showSelectedReadings(data) {
    const filtered = data.readings.filter(reading => {
      const status = reading.classification || 'unknown';
      if (healthFilters.severity && status !== healthFilters.severity) return false;
      if (healthFilters.zone && String(reading.zone_id) !== healthFilters.zone) return false;
      if (healthFilters.plot && String(reading.plot_id) !== healthFilters.plot) return false;
      return true;
    });
    get('health-details').innerHTML = filtered.length
      ? filtered.map(renderSensor).join('')
      : showEmpty('No sensor conditions match these filters.');
  }

  function syncFilterOptions(elementId, values, label) {
    const picker = get(elementId);
    const previous = picker.value;
    picker.replaceChildren();
    const all = document.createElement('option');
    all.value = '';
    all.textContent = `All ${label}`;
    picker.append(all);
    for (const value of [...new Set(values.filter(Boolean))].sort()) {
      const option = document.createElement('option');
      option.value = String(value);
      option.textContent = String(value);
      picker.append(option);
    }
    if ([...picker.options].some(option => option.value === previous)) picker.value = previous;
  }

  function updateFilterOptions(data) {
    syncFilterOptions('health-zone-filter', data.readings.map(r => r.zone_id), 'zones');
    syncFilterOptions('health-plot-filter', data.readings
      .filter(r => !healthFilters.zone || String(r.zone_id) === healthFilters.zone)
      .map(r => r.plot_id), 'plots');
    healthFilters.zone = get('health-zone-filter').value;
    healthFilters.plot = get('health-plot-filter').value;
  }

  for (const [elementId, filter] of [
    ['health-severity-filter', 'severity'],
    ['health-zone-filter', 'zone'],
    ['health-plot-filter', 'plot']
  ]) {
    get(elementId).addEventListener('change', event => {
      healthFilters[filter] = event.target.value;
      if (latestHealth) {
        updateFilterOptions(latestHealth);
        showSelectedReadings(latestHealth);
      }
    });
  }

  function renderSensor(reading) {
    const value = reading.value == null
      ? '—'
      : `${reading.value} ${reading.unit || ''}`.trim();

    const metric = String(reading.metric || 'sensor').replaceAll('_', ' ');
    const status = String(reading.classification || 'unknown');
    const reason = reading.reason || 'No classification available';

    const suggestion = reading.recommendation
      ? `<span class="condition-advice">${safe(reading.recommendation)}</span>`
      : '';

    return `
      <article class="condition-row severity-${safe(status)}">
        <div class="condition-main">
          <strong>${safe(metric)}</strong>
          <span class="condition-value">${safe(value)}</span>
          <span class="condition-status">${safe(status.toUpperCase())}</span>
        </div>
        <div class="condition-meta">${safe(reading.zone_id || 'Greenhouse')} / ${safe(reading.plot_id || '—')} · ${safe(reading.status || 'unknown')}</div>
        ${(status === 'warning' || status === 'critical' || status === 'unknown') && reason
          ? `<div class="condition-reason">${safe(reason)}</div>` : ''}
        ${status === 'warning' || status === 'critical' ? suggestion : ''}
      </article>
    `;
  }



  function renderPlantVision(data) {
    const panel = get('plant-vision-panel');
    const deviceCount = Array.isArray(data.devices) ? data.devices.length : 0;
    const latestEvent = Array.isArray(data.history) && data.history.length ? data.history[0] : null;

    if (!deviceCount) {
      panel.innerHTML = `<p class="muted">Camera health detection and leaf analysis will appear here when a camera is connected.</p>`;
      return;
    }

    panel.innerHTML = `
      <p><strong>Camera status:</strong> Not connected</p>
      <p class="muted">Vision diagnosis is not available yet. Keep using the floor plan and sensor conditions for monitoring.</p>
      ${latestEvent ? `<p class="muted">Latest health event: ${safe(latestEvent.severity)} · ${safe(latestEvent.metric)} · ${safe(displayDate(latestEvent.timestamp))}</p>` : ''}
    `;
  }

  function renderHealth(data) {
    get('overall-status').textContent = `Environmental status: ${data.overall.toUpperCase()}`;
    latestHealth = data;
    updateFilterOptions(data);
    showSelectedReadings(data);
    renderPlantVision(data);

  }

  let updating = false;
  async function refreshHealth() {
    if (updating || document.hidden) return;
    updating = true;
    try {
      const data = await Agri.api(`/greenhouses/${greenhouseId}/health-v11`);
      renderHealth(data);
      showError('');
    } catch (error) {
      showError(error.message);
    } finally {
      updating = false;
    }
  }

  try {
    const response = await Agri.api(`/greenhouses/${greenhouseId}`);
    const greenhouse = response.greenhouse;
    get('greenhouse-context').textContent =
      `${greenhouse.name} · ${greenhouse.is_simulator ? 'Simulator readings' : 'Real devices'}`;
    await refreshHealth();
  } catch (error) {
    showError(error.message);
    get('overall-status').textContent = 'Greenhouse unavailable';
    return;
  }

  const timer = window.setInterval(refreshHealth, 5000);
  window.addEventListener('pagehide', () => window.clearInterval(timer), { once: true });
}
