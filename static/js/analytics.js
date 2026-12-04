/*
 * AGRI-AI — Plant Health, Sensor Analytics, and Alerts
 *
 * This script is shared by three webpages. Which one is open is set by
 * the `data-analytics-page` attribute in its HTML <body> element.
 *
 * You can safely edit DISPLAY text here. Do not rename metric IDs or API
 * paths without updating the backend too.
 */

Agri.ready.then(async function startAnalytics(user) {
  if (!user) {
    window.location.replace('/login');
    return;
  }

  const greenhouseId = window.location.pathname.split('/')[2];
  const page = document.body.dataset.analyticsPage;
  const get = id => document.getElementById(id);
  const escape = Agri.escape;
  const mode = get('source-mode');
  const scope = get('scope-type');
  const zone = get('zone-picker');
  const plot = get('plot-picker');
  const modeKey = `agri-gh-mode-${user.id}-${greenhouseId}`;

  let availableScopes = null;
  let history = null;

  // -------------------------------------------------------------------
  // 1. NAVIGATION AND FILTERS
  // -------------------------------------------------------------------
  get('overview-link').href = `/greenhouses/${greenhouseId}`;

  // Source is assigned per greenhouse by the backend after loading its detail.
  mode.value = 'real';

  function setOptions(select, entries) {
    select.replaceChildren();
    for (const entry of entries) {
      const option = document.createElement('option');
      option.value = entry.id;
      option.textContent = entry.name;
      select.append(option);
    }
  }

  function updatePlotPicker() {
    const plots = availableScopes.plots.filter(item => item.zone_id === zone.value);
    setOptions(plot, plots);
    get('zone-control').hidden = scope.value === 'greenhouse';
    get('plot-control').hidden = scope.value !== 'plot';
  }

  function updateZonePicker() {
    setOptions(zone, availableScopes.zones);
    updatePlotPicker();
  }

  function queryString() {
    return new URLSearchParams({
      mode: mode.value,
      scope: scope.value,
      zone_id: zone.value || '',
      plot_id: plot.value || ''
    }).toString();
  }

  async function loadScopes() {
    availableScopes = await Agri.api(
      `/greenhouses/${greenhouseId}/analytics/scopes?mode=${mode.value}`
    );
    updateZonePicker();
  }

  function metricName(metricId) {
    return availableScopes.metrics.find(item => item.id === metricId)?.label || metricId;
  }

  // -------------------------------------------------------------------
  // 2. REUSABLE DISPLAY HELPERS
  // -------------------------------------------------------------------
  function summaryCard(label, reading, note = '') {
    return `
      <article class="analytics-tile">
        <div class="muted">${escape(label)}</div>
        <strong>${escape(reading)}</strong>
        <small>${escape(note)}</small>
      </article>
    `;
  }

  // -------------------------------------------------------------------
  // 3. SENSOR ANALYTICS: TILES, 30-DAY CHART, TABLE
  // -------------------------------------------------------------------
  function renderSensorAnalytics() {
    const latest = history.current;
    const metrics = availableScopes.metrics;

    get('metric-cards').innerHTML = metrics.map(metric => {
      const reading = latest[metric.id];
      const value = reading?.value == null ? '—' : `${reading.value} ${metric.unit}`;
      return summaryCard(metric.label, value, reading?.recorded_day || 'No data');
    }).join('');

    const picker = get('metric-picker');
    const previous = picker.value;
    picker.innerHTML = metrics.map(metric => `
      <option value="${escape(metric.id)}">${escape(metric.label)}</option>
    `).join('');
    if (metrics.some(metric => metric.id === previous)) picker.value = previous;

    function drawChart() {
      const points = history.historical[picker.value] || [];
      const valid = points.filter(point => point.value !== null);
      const target = get('sensor-chart');

      if (!valid.length) {
        target.innerHTML = '<p class="muted">No readings in the last 30 days.</p>';
        return;
      }

      const values = valid.map(point => point.value);
      let minimum = Math.min(...values);
      let maximum = Math.max(...values);
      if (minimum === maximum) {
        minimum -= 1;
        maximum += 1;
      }

      function coordinates(index) {
        const value = points[index].value;
        return `${45 + index * 17},${185 - 155 * (value - minimum) / (maximum - minimum)}`;
      }

      // Separate line segments at missing days. A missing day is NOT zero.
      const segments = [];
      let currentSegment = [];
      points.forEach((point, index) => {
        if (point.value === null) {
          if (currentSegment.length) segments.push(currentSegment.join(' '));
          currentSegment = [];
        } else {
          currentSegment.push(coordinates(index));
        }
      });
      if (currentSegment.length) segments.push(currentSegment.join(' '));

      const dots = points.map((point, index) => {
        if (point.value === null) return '';
        return `<circle cx="${45 + index * 17}" cy="${185 - 155 * (point.value - minimum) / (maximum - minimum)}" r="3" fill="#78b833"><title>${escape(point.date)}: ${point.value}</title></circle>`;
      }).join('');

      target.innerHTML = `
        <svg viewBox="0 0 585 220" role="img" aria-label="30-day ${escape(metricName(picker.value))} trend">
          <line x1="45" y1="185" x2="545" y2="185" stroke="#bed4b6"/>
          <line x1="45" y1="30" x2="45" y2="185" stroke="#bed4b6"/>
          ${segments.map(segment => `<polyline points="${segment}" fill="none" stroke="#73ab38" stroke-width="2.7"/>`).join('')}
          ${dots}
          <text x="4" y="35" font-size="11">${maximum.toFixed(1)}</text>
          <text x="4" y="185" font-size="11">${minimum.toFixed(1)}</text>
          <text x="45" y="207" font-size="11">${escape(points[0]?.date.slice(5) || '')}</text>
          <text x="490" y="207" font-size="11">${escape(points.at(-1)?.date.slice(5) || '')}</text>
        </svg>
      `;
    }

    picker.onchange = drawChart;
    drawChart();
    get('chart-note').textContent = history.note;

    get('latest-table').innerHTML = `
      <div class="analytics-table">
        ${metrics.map(metric => {
          const reading = latest[metric.id];
          const value = reading?.value == null ? 'No data' : `${reading.value} ${metric.unit}`;
          return `<div><span>${escape(metric.label)}</span><strong>${escape(value)}</strong><small>${escape(reading?.recorded_day || '—')}</small></div>`;
        }).join('')}
      </div>
    `;
  }

  // -------------------------------------------------------------------
  // 4. PLANT HEALTH: STATUS COUNTS AND LABELS
  // -------------------------------------------------------------------
  // -------------------------------------------------------------------
  // 6. LOAD DATA AND CONNECT FILTER EVENTS
  // -------------------------------------------------------------------
  async function refresh() {
    try {
      get('page-error').textContent = '';
      get('source-indicator').textContent = mode.value === 'dummy'
        ? 'DEMO · SIMULATED' : 'REAL DATA';
      history = await Agri.api(
        `/greenhouses/${greenhouseId}/analytics/history?${queryString()}`
      );

      renderSensorAnalytics();
    } catch (error) {
      get('page-error').textContent = error.message;
    }
  }

  mode.addEventListener('change', async () => {
    sessionStorage.setItem(modeKey, mode.value);
    try {
      await loadScopes();
      await refresh();
    } catch (error) {
      get('page-error').textContent = error.message;
    }
  });
  scope.addEventListener('change', () => { updatePlotPicker(); refresh(); });
  zone.addEventListener('change', () => { updatePlotPicker(); refresh(); });
  plot.addEventListener('change', refresh);

  try {
    const response = await Agri.api(`/greenhouses/${greenhouseId}`);
    mode.value = response.greenhouse.is_simulator ? 'dummy' : 'real';
    get('greenhouse-context').textContent =
      `${response.greenhouse.name} · ${response.greenhouse.crop || 'Crop not specified'}`;
    await loadScopes();
    await refresh();
  } catch (error) {
    get('page-error').textContent = error.message;
  }

  // Recompute today's provisional daily average without reloading the page.
  const poll = window.setInterval(() => {
    if (!document.hidden) refresh();
  }, 10000);
  window.addEventListener('pagehide', () => window.clearInterval(poll), { once: true });
});
