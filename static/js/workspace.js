/*
 * AGRI-AI Workspace Pages
 * -----------------------
 * Shared by Growth Simulation, AI Assistant, Device Control, and Settings.
 * The selected page is identified by the <body data-workspace="..."> tag.
 *
 * Actual hardware control is NOT enabled in this script.
 */

Agri.ready.then(async function startWorkspace(user) {
  if (!user) {
    window.location.replace('/login');
    return;
  }

  const greenhouseId = window.location.pathname.split('/')[2];
  const page = document.body.dataset.workspace;
  const get = id => document.getElementById(id);
  const escape = Agri.escape;

  const sourceMode = get('source-mode');
  const scope = get('scope-type');
  const zone = get('zone-picker');
  const plot = get('plot-picker');

  const modeKey = `agri-gh-mode-${user.id}-${greenhouseId}`;
  const preferencesKey = `agri-preferences-${user.id}-${greenhouseId}`;
  const preferences = JSON.parse(localStorage.getItem(preferencesKey) || '{}');

  // Monitoring mode belongs to the greenhouse, not localStorage.
  sourceMode.value = 'real';

  let greenhouse = null;
  let scopes = null;
  let history = null;

  // -------------------------------------------------------------------
  // 1. NAVIGATION AND FILTERS
  // -------------------------------------------------------------------
  get('overview-link').href = `/greenhouses/${greenhouseId}`;

  function setOptions(select, entries) {
    select.replaceChildren();
    for (const entry of entries) {
      const option = document.createElement('option');
      option.value = entry.id;
      option.textContent = entry.name;
      select.append(option);
    }
  }

  function updatePlotOptions() {
    setOptions(plot, scopes.plots.filter(item => item.zone_id === zone.value));
    get('zone-control').hidden = scope.value === 'greenhouse';
    get('plot-control').hidden = scope.value !== 'plot';
  }

  function historyQuery() {
    return new URLSearchParams({
      mode: sourceMode.value,
      scope: scope.value,
      zone_id: zone.value || '',
      plot_id: plot.value || '',
      days: '30'
    });
  }

  async function loadScopes() {
    scopes = await Agri.api(
      `/greenhouses/${greenhouseId}/analytics/scopes?mode=${sourceMode.value}`
    );
    setOptions(zone, scopes.zones);
    updatePlotOptions();
  }

  // -------------------------------------------------------------------
  // 2. SHARED SENSOR DISPLAY HELPERS
  // -------------------------------------------------------------------
  function measurementText(reading) {
    return reading?.value == null
      ? 'No data'
      : `${reading.value} ${reading.unit || ''}`.trim();
  }

  function metricLabel(metricKey) {
    return scopes.metrics.find(metric => metric.id === metricKey)?.label || metricKey;
  }

  function availableReadings() {
    return Object.entries(history.current).filter(([, reading]) => reading.value != null);
  }

  function drawLineChart(target, points) {
    const available = points
      .map((point, index) => ({ ...point, index }))
      .filter(point => point.value != null);

    if (!available.length) {
      target.textContent = 'No historical data for this sensor.';
      return;
    }

    const values = available.map(point => point.value);
    const minimum = Math.min(...values);
    const maximum = Math.max(...values);
    const low = minimum === maximum ? minimum - 1 : minimum;
    const high = minimum === maximum ? maximum + 1 : maximum;

    // A null value breaks the line instead of being drawn as zero.
    const segments = [];
    let current = [];
    points.forEach((point, index) => {
      if (point.value == null) {
        if (current.length) segments.push(current.join(' '));
        current = [];
      } else {
        current.push(`${32 + index * 17},${175 - 140 * (point.value - low) / (high - low)}`);
      }
    });
    if (current.length) segments.push(current.join(' '));

    target.innerHTML = `
      <svg role="img" aria-label="30-day sensor trend" viewBox="0 0 555 210">
        <line x1="32" y1="175" x2="530" y2="175" stroke="#b9d0a9"/>
        ${segments.map(segment => `<polyline points="${segment}" stroke="#73a638" stroke-width="3" fill="none"/>`).join('')}
        <text x="2" y="20" font-size="12">${high.toFixed(1)}</text>
        <text x="2" y="180" font-size="12">${low.toFixed(1)}</text>
        <text x="32" y="202" font-size="11">${escape(points[0].date.slice(5))}</text>
        <text x="476" y="202" font-size="11">${escape(points.at(-1).date.slice(5))}</text>
      </svg>
    `;
  }

  function statisticCard(label, value) {
    return `
      <article class="analytics-tile">
        <small>${escape(label)}</small>
        <strong>${escape(value)}</strong>
      </article>
    `;
  }

  // -------------------------------------------------------------------
  // 3. GROWTH SIMULATION PAGE
  // -------------------------------------------------------------------
  function renderGrowthPage() {
    get('growth-kpis').innerHTML = [
      ['Available metrics', availableReadings().length],
      ['Reported plots', history.plot_count],
      ['History window', '30 days']
    ].map(([label, value]) => statisticCard(label, value)).join('');

    const metricSelect = get('growth-metric');
    const previous = metricSelect.value;
    setOptions(metricSelect, scopes.metrics);
    if (scopes.metrics.some(metric => metric.id === previous)) {
      metricSelect.value = previous;
    }

    function refreshChart() {
      drawLineChart(get('growth-chart'), history.historical[metricSelect.value] || []);
    }
    metricSelect.onchange = refreshChart;
    refreshChart();

    get('scenario-run').onclick = () => {
      const temperatureAdjustment = Number(get('scenario-temp').value);
      const lightAdjustment = Number(get('scenario-light').value);

      if (!Number.isFinite(temperatureAdjustment) ||
          !Number.isFinite(lightAdjustment) ||
          Math.abs(temperatureAdjustment) > 5 ||
          Math.abs(lightAdjustment) > 50) {
        get('scenario-result').textContent = 'Enter adjustments within the displayed ranges.';
        return;
      }

      const temperature = history.current.air_temperature?.value;
      const lux = history.current.light_lux?.value;
      const predictedTemperature = temperature == null
        ? 'unavailable' : `${(temperature + temperatureAdjustment).toFixed(1)} °C`;
      const predictedLight = lux == null
        ? 'unavailable' : `${Math.round(lux * (1 + lightAdjustment / 100))} lux`;

      get('scenario-result').textContent =
        `Illustrative scenario: temperature ${predictedTemperature}, light ${predictedLight}. ` +
        'This is arithmetic only, not a plant growth forecast.';
    };
  }

  // -------------------------------------------------------------------
  // 4. AI ASSISTANT PAGE (RULE-BASED PROTOTYPE ONLY)
  // -------------------------------------------------------------------
  function renderAssistantContext() {
    get('assistant-context').innerHTML = availableReadings().map(([metricId, reading]) => `
      <div class="health-row">
        <span>${escape(metricLabel(metricId))}</span>
        <strong>${escape(measurementText(reading))}</strong>
      </div>
    `).join('') || '<p>No measurements yet.</p>';
  }

  function setupAssistantChat() {
    const messages = get('chat-history');

    function addMessage(role, text) {
      const paragraph = document.createElement('p');
      paragraph.className = 'workspace-message ' +
        (role === 'You' ? 'from-user' : 'from-assistant');
      paragraph.textContent = `${role}: ${text}`;
      messages.append(paragraph);
      messages.scrollTop = messages.scrollHeight;
    }

    addMessage('Assistant',
      'I can summarize current sensor readings and missing data. ' +
      'I cannot diagnose disease or control equipment.');

    get('chat-form').onsubmit = event => {
      event.preventDefault();
      const question = get('chat-question').value.trim();
      if (!question) return;
      addMessage('You', question);

      const readings = availableReadings();
      let answer;
      if (!readings.length) {
        answer = 'No measurements for the selected source and scope. ' +
          'Check that your device is paired or generate dummy data.';
      } else {
        const summary = readings.map(([id, reading]) =>
          `${metricLabel(id)}: ${measurementText(reading)}`
        ).join('; ');
        answer = `Available measurements: ${summary}. `;
        answer += readings.some(([, reading]) => reading.status === 'critical')
          ? 'Some measurements are outside demonstration reference ranges; check the detailed Plant Health page.'
          : 'No measured parameter is currently flagged outside the demonstration reference ranges.';
        answer += ' MQ135 remains unclassified without calibration.';
      }

      addMessage('Assistant', answer);
      get('chat-question').value = '';
    };

    get('chat-clear').onclick = () => {
      messages.replaceChildren();
      addMessage('Assistant', 'Conversation cleared in this browser.');
    };
  }

  // -------------------------------------------------------------------
  // 5. DEVICE CONTROL PAGE (DISPLAY ONLY)
  // -------------------------------------------------------------------
  function renderDevicePage() {
    get('device-kpis').innerHTML = [
      ['Source', sourceMode.value === 'dummy' ? 'Simulated' : 'Real'],
      ['Plots in selection', history.plot_count],
      ['Available sensors', availableReadings().length]
    ].map(([label, value]) => statisticCard(label, value)).join('');

    get('device-readings').innerHTML = availableReadings().map(([metricId, reading]) => `
      <div><span>${escape(metricLabel(metricId))}</span>
      <strong>${escape(measurementText(reading))}</strong></div>
    `).join('') || '<p>Waiting for sensor data.</p>';
  }

  // -------------------------------------------------------------------
  // 6. SETTINGS: BROWSER-LOCAL DISPLAY PREFERENCES
  // -------------------------------------------------------------------
  function setupBrowserSettings() {
    get('setting-temp').value = preferences.temp || 'C';
    // Monitoring source is fixed; only display preferences remain editable.
    get('settings-save').onclick = () => {
      localStorage.setItem(preferencesKey, JSON.stringify({
        temp: get('setting-temp').value
      }));
      get('settings-message').textContent =
        'Saved in this browser. Temperature-unit display conversion is not yet enabled on the analytics pages.';
    };
  }

  // -------------------------------------------------------------------
  // 7. SELECT PAGE, FETCH DATA, AND CONNECT FILTERS
  // -------------------------------------------------------------------
  function renderCurrentPage() {
    if (page === 'growth-simulation') renderGrowthPage();
    else if (page === 'ai-assistant') renderAssistantContext();
    else if (page === 'device-control') renderDevicePage();
    else if (page === 'settings') {
      get('setting-gh').textContent =
        `${greenhouse.name} · ${greenhouse.crop || 'Crop not specified'}`;
    }
  }

  async function refresh() {
    try {
      get('page-error').textContent = '';
      history = await Agri.api(
        `/greenhouses/${greenhouseId}/analytics/history?${historyQuery()}`
      );
      get('source-indicator').textContent = sourceMode.value === 'dummy'
        ? 'DEMO · SIMULATED' : 'REAL DATA';
      renderCurrentPage();
    } catch (error) {
      get('page-error').textContent = error.message;
    }
  }

  sourceMode.addEventListener('change', async () => {
    sessionStorage.setItem(modeKey, sourceMode.value);
    try {
      await loadScopes();
      await refresh();
    } catch (error) {
      get('page-error').textContent = error.message;
    }
  });
  scope.addEventListener('change', () => { updatePlotOptions(); refresh(); });
  zone.addEventListener('change', () => { updatePlotOptions(); refresh(); });
  plot.addEventListener('change', refresh);

  try {
    const result = await Agri.api(`/greenhouses/${greenhouseId}`);
    greenhouse = result.greenhouse;
    sourceMode.value = greenhouse.is_simulator ? 'dummy' : 'real';
    get('greenhouse-context').textContent =
      `${greenhouse.name} · ${greenhouse.crop || 'Crop not specified'}`;
    await loadScopes();
    await refresh();
  } catch (error) {
    get('page-error').textContent = error.message;
    return;
  }

  if (page === 'ai-assistant') setupAssistantChat();
  if (page === 'settings') setupBrowserSettings();
});
