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
      zone_id: scope.value === 'greenhouse' ? '' : (zone.value || ''),
      plot_id: scope.value === 'plot' ? (plot.value || '') : '',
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

function formatAssistantMarkdown(text) {
    // Escape HTML trước để chống XSS và tuân thủ CSP
    const safe = escape(text);
    const lines = safe.split('\n');
    const html = [];
    let inList = false;

    for (const rawLine of lines) {
      const line = rawLine.trim();
      const formatted = line.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
      if (/^[-*•]\s+/.test(line)) {
        if (!inList) {
          html.push('<ul>');
          inList = true;
        }
        html.push(`<li>${formatted.replace(/^[-*•]\s+/, '')}</li>`);
      } else {
        if (inList) {
          html.push('</ul>');
          inList = false;
        }
        if (formatted) html.push(`<p>${formatted}</p>`);
      }
    }
    if (inList) html.push('</ul>');
    return html.join('');
  }

  function setupAssistantChat() {
    const messages = get('chat-history');
    const form = get('chat-form');
    const input = get('chat-question');

    // Lưu lịch sử riêng theo từng tài khoản và từng nhà kính
    const chatStorageKey = `agri-assistant-chat-${user.id}-${greenhouseId}`;
    // Tự động xóa lịch sử nếu hệ thống/phiên làm việc tắt quá 4 giờ (đổi số 4 nếu muốn)
    const CHAT_IDLE_TTL_MS = 4 * 60 * 60 * 1000;
    let savedMessages = [];

    function saveChatState() {
      try {
        localStorage.setItem(chatStorageKey, JSON.stringify({
          updatedAt: Date.now(),
          messages: savedMessages.slice(-20)
        }));
      } catch (e) {
        console.warn('Không thể lưu lịch sử chat:', e);
      }
    }

    function loadChatState() {
      try {
        const raw = localStorage.getItem(chatStorageKey);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        if (!parsed || !Array.isArray(parsed.messages)) return [];
        if (Date.now() - Number(parsed.updatedAt || 0) > CHAT_IDLE_TTL_MS) {
          localStorage.removeItem(chatStorageKey);
          return [];
        }
        return parsed.messages;
      } catch {
        localStorage.removeItem(chatStorageKey);
        return [];
      }
    }

    function buildApiHistory() {
      return savedMessages.slice(-10).map(m => ({
        role: m.role,
        text: String(m.text || '').slice(0, 2000)
      }));
    }

    function addMessage(role, text, actions = [], thresholdUpdates = [], autoStabilize = false, targetZone = '', targetPlot = '') {
      const box = document.createElement('div');
      box.className = 'workspace-message ' + (role === 'You' ? 'from-user' : 'from-assistant');

      const body = document.createElement('div');
      if (role === 'You') {
        body.textContent = `Bạn: ${text}`;
      } else {
        body.innerHTML = formatAssistantMarkdown(text);
      }
      box.append(body);

      if (role !== 'You' && ((Array.isArray(thresholdUpdates) && thresholdUpdates.length) || autoStabilize)) {
        const thrBox = document.createElement('div');
        thrBox.style.cssText = 'margin-top:10px;padding:10px 12px;border-radius:10px;background:#eaf9d8;border:1px solid #a7db70;font-size:13px;color:#275206';
        const locLabel = (targetZone && targetPlot) ? ` [${escape(targetZone)} / ${escape(targetPlot)}]` : '';
        const lines = [];
        if (Array.isArray(thresholdUpdates) && thresholdUpdates.length) {
          lines.push(`<strong>✨ AI Updated Threshold${locLabel} (Đã qua Hard Safety Bounds):</strong>`);
          for (const t of thresholdUpdates) {
            const tLoc = (t.zone_id && t.plot_id) ? ` (${escape(t.zone_id)}/${escape(t.plot_id)})` : '';
            lines.push(`• <code>${escape(t.metric)}</code>${tLoc}: <strong>${escape(t.min)} – ${escape(t.max)}</strong> (${escape(t.reason || '')})`);
          }
        }
        if (autoStabilize) {
          lines.push(`<div><strong>🤖 Auto-Pilot Hysteresis${locLabel}:</strong> Đã tự động kích hoạt chế độ ổn định môi trường!</div>`);
        }
        if (targetZone && targetPlot) {
          const qp = new URLSearchParams({ zone_id: targetZone, plot_id: targetPlot }).toString();
          lines.push(`<div style="margin-top:6px"><a href="/greenhouses/${greenhouseId}/growth-simulation?${qp}" style="font-weight:700;color:#1f5e05;text-decoration:underline">👉 Mở Trung tâm Mô phỏng tại ${escape(targetZone)} / ${escape(targetPlot)} →</a></div>`);
        }
        thrBox.innerHTML = lines.join('<br>');
        box.append(thrBox);
      }

      if (role !== 'You' && Array.isArray(actions) && actions.length) {
        const actionWrap = document.createElement('div');
        actionWrap.className = 'assistant-actions';

        for (const item of actions) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'assistant-action-btn';
          btn.textContent = `⚡ ${item.label} (${item.action})`;
          if (item.reason) btn.title = item.reason;

          btn.addEventListener('click', async () => {
            const ok = window.confirm(`Xác nhận gửi lệnh "${item.action}" tới "${item.label}"?`);
            if (!ok) return;
            btn.disabled = true;
            btn.textContent = 'Đang gửi lệnh...';
            try {
              if (item.target_type === 'virtual') {
                await Agri.api(`/greenhouses/${greenhouseId}/virtual-devices/${item.virtual_kind}/actions`, {
                  method: 'POST',
                  body: JSON.stringify({ action: item.action })
                });
                btn.textContent = `✓ Đã cập nhật giả lập: ${item.action}`;
              } else {
                const res = await Agri.api(`/greenhouses/${greenhouseId}/actuators/${item.actuator_id}/commands`, {
                  method: 'POST',
                  body: JSON.stringify({ action: item.action })
                });
                btn.textContent = `✓ Đã xếp hàng lệnh (${res.status})`;
              }
            } catch (err) {
              btn.disabled = false;
              btn.textContent = `✗ Lỗi: ${err.message}`;
            }
          });
          actionWrap.append(btn);
        }
        box.append(actionWrap);
      }

      messages.append(box);
      messages.scrollTop = messages.scrollHeight;
      return box;
    }

    async function sendQuestion(question) {
      const clean = question.trim();
      if (!clean) return;
      const submitBtn = form.querySelector('button[type="submit"]');
      const historyBeforeSend = buildApiHistory();

      addMessage('You', clean);
      savedMessages.push({ role: 'user', text: clean });
      saveChatState();

      input.value = '';
      submitBtn.disabled = true;
      const loadingBox = addMessage('Assistant', 'Đang phân tích dữ liệu nhà kính...');

      try {
        const result = await Agri.api(`/greenhouses/${greenhouseId}/assistant/chat`, {
          method: 'POST',
          body: JSON.stringify({
            question: clean,
            scope: scope.value,
            zone_id: scope.value === 'greenhouse' ? '' : (zone.value || ''),
            plot_id: scope.value === 'plot' ? (plot.value || '') : '',
            history: historyBeforeSend
          })
        });
        loadingBox.remove();
        const actions = result.suggested_actions || [];
        const thresholdUpdates = result.threshold_updates || [];
        const autoStabilize = Boolean(result.auto_stabilize);
        const targetZone = result.target_zone_id || '';
        const targetPlot = result.target_plot_id || '';
        if (targetZone && targetPlot && (thresholdUpdates.length || autoStabilize)) {
          sessionStorage.setItem(`agri-sim-zp-${user.id}-${greenhouseId}`, JSON.stringify({
            zone_id: targetZone,
            plot_id: targetPlot
          }));
        }
        addMessage('Assistant', result.answer, actions, thresholdUpdates, autoStabilize, targetZone, targetPlot);
        savedMessages.push({ role: 'model', text: result.answer, actions, thresholdUpdates, autoStabilize, targetZone, targetPlot });
        saveChatState();
      } catch (error) {
        loadingBox.textContent = `Assistant (Lỗi): ${error.message}`;
      } finally {
        submitBtn.disabled = false;
        messages.scrollTop = messages.scrollHeight;
      }
    }

    // Khôi phục lịch sử chat cũ nếu chưa quá thời gian tắt hệ thống
    savedMessages = loadChatState();
    if (savedMessages.length > 0) {
      for (const item of savedMessages) {
        addMessage(
          item.role === 'user' ? 'You' : 'Assistant',
          item.text,
          item.actions || [],
          item.thresholdUpdates || [],
          Boolean(item.autoStabilize),
          item.targetZone || '',
          item.targetPlot || ''
        );
      }
      saveChatState(); // Làm mới mốc thời gian hoạt động
    } else {
      addMessage('Assistant',
        'Xin chào! Tôi là **AGRI-AI Assistant**. Bạn có thể chọn câu hỏi gợi ý bên dưới hoặc hỏi trực tiếp về cảm biến, VPD, cảnh báo và điều khiển thiết bị.');
    }

    // Cập nhật mốc thời gian khi người dùng rời trang/tắt tab để bắt đầu tính thời gian nghỉ
    window.addEventListener('pagehide', () => {
      if (savedMessages.length > 0) saveChatState();
    });

    form.onsubmit = event => {
      event.preventDefault();
      sendQuestion(input.value);
    };

    input.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit();
      }
    });

    for (const btn of document.querySelectorAll('[data-quick-prompt]')) {
      btn.addEventListener('click', () => sendQuestion(btn.dataset.quickPrompt));
    }

    get('chat-clear').onclick = () => {
      savedMessages = [];
      localStorage.removeItem(chatStorageKey);
      messages.replaceChildren();
      addMessage('Assistant', 'Đã xóa lịch sử trò chuyện.');
    };

    // Nhận ngữ cảnh khi bấm "✨ Hỏi AI" từ trang Alerts hoặc Popup Plot
    const params = new URLSearchParams(window.location.search);
    const paramScope = params.get('scope');
    const paramZone = params.get('zone_id');
    const paramPlot = params.get('plot_id');
    const paramPrompt = params.get('prompt');

    if (paramScope && ['greenhouse', 'zone', 'plot'].includes(paramScope)) {
      scope.value = paramScope;
      if (paramZone && [...zone.options].some(o => o.value === paramZone)) {
        zone.value = paramZone;
      }
      updatePlotOptions();
      if (paramPlot && [...plot.options].some(o => o.value === paramPlot)) {
        plot.value = paramPlot;
      }
      refresh();
    }
    if (paramPrompt) {
      const cleanUrl = new URL(window.location.href);
      cleanUrl.searchParams.delete('prompt');
      window.history.replaceState(null, '', cleanUrl);
      sendQuestion(paramPrompt);
    }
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
