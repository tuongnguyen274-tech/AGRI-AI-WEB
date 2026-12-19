/*
 * Zone & Plot-scoped Frontend Web UI (`static/js/ai_sim_ui.js`):
 *  - Simulator Greenhouse: user selects Zone & Plot from greenhouse layout; all
 *    growth simulation, Hysteresis control, and newly added sensors apply strictly
 *    to that selected (zone_id, plot_id).
 *  - Real Greenhouse: populates Zone & Plot strictly from hardware-node telemetry,
 *    simulates growth from that plot's actual sensor measurements, and attaches
 *    newly discovered sensors to that plot.
 */

Agri.ready.then(async function startAiSimHub(user) {
  if (!user) return;
  const hub = document.getElementById('ai-sim-hub');
  if (!hub) return;

  const greenhouseId = Number(location.pathname.split('/').filter(Boolean)[1]);
  if (!greenhouseId) return;

  const get = id => document.getElementById(id);
  const escape = Agri.escape;

  const ICON_MAP = {
    sun: '☀️',
    droplet: '💧',
    thermometer: '🌡️',
    wind: '🌬️',
    zap: '⚡',
    sprout: '🌱',
    flask: '🧪',
    activity: '📡'
  };

  const STAGE_LABELS = {
    seedling: '🌱 Seedling (Cây con)',
    vegetative: '🌿 Vegetative (Phát triển thân lá)',
    harvest: '🥬 Harvest (Thu hoạch)'
  };

  const ACTUATOR_ICONS = {
    fan: '🌀',
    pump: '💧',
    light: '☀️',
    roof: '🪟'
  };

  let layoutZones = [];
  let isSimulator = true;
  let hasValidPlot = false;
  let knownSensorKeys = new Set();
  let initialPollDone = false;
  let autoDayTimer = null;
  let simRunsCache = [];

  const zoneSelect = get('ai-sim-zone');
  const plotSelect = get('ai-sim-plot');
  const plotBadge = get('ai-sim-plot-badge');
  const zpSessionKey = `agri-sim-zp-${user.id}-${greenhouseId}`;

  function saveSelectedLocation() {
    if (currentZoneId() && currentPlotId()) {
      sessionStorage.setItem(zpSessionKey, JSON.stringify({
        zone_id: currentZoneId(),
        plot_id: currentPlotId()
      }));
    }
  }

  function currentZoneId() {
    return zoneSelect?.value || '';
  }

  function currentPlotId() {
    return plotSelect?.value || '';
  }

  function zpQuery() {
    return new URLSearchParams({
      zone_id: currentZoneId(),
      plot_id: currentPlotId()
    }).toString();
  }

  function showToast(text) {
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

  function setStatus(msg) {
    const el = get('ai-sim-status');
    if (el) el.textContent = msg;
  }

  function setControlsEnabled(enabled) {
    for (const id of [
      'autopilot-toggle',
      'btn-sim-next-day',
      'btn-sim-auto-play',
      'btn-sim-reset'
    ]) {
      const el = get(id);
      if (el) el.disabled = !enabled;
    }
    // Fault injection is only allowed on Simulator greenhouses so real sensor data is never falsified
    for (const id of ['btn-fault-heat', 'btn-fault-drought']) {
      const el = get(id);
      if (el) {
        el.disabled = !enabled || !isSimulator;
        el.hidden = !isSimulator;
      }
    }
    const customBtn = document.querySelector('#custom-sensor-form button[type="submit"]');
    if (customBtn) customBtn.disabled = !enabled;
    const demoBtn = get('btn-discover-demo');
    if (demoBtn) demoBtn.disabled = !enabled;
  }

  function populatePlotsForZone(preferredPlotId = '') {
    plotSelect.replaceChildren();
    const zObj = layoutZones.find(z => String(z.id) === currentZoneId());
    const plots = zObj?.plots || [];
    if (!plots.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Chưa có Plot';
      plotSelect.append(opt);
      hasValidPlot = false;
      setControlsEnabled(false);
      return;
    }
    for (const p of plots) {
      const opt = document.createElement('option');
      opt.value = String(p.id);
      opt.textContent = p.name || String(p.id);
      plotSelect.append(opt);
    }
    if (preferredPlotId && plots.some(p => String(p.id) === String(preferredPlotId))) {
      plotSelect.value = String(preferredPlotId);
    }
    hasValidPlot = Boolean(currentZoneId() && currentPlotId());
    setControlsEnabled(hasValidPlot);
    updateLocationBadge();
  }

  function updateLocationBadge(cropOverride = '') {
    if (!plotBadge) return;
    if (!hasValidPlot) {
      plotBadge.textContent = isSimulator
        ? 'Chưa có Zone/Plot mẫu'
        : '⏳ Đang chờ Node phần cứng gửi Zone/Plot';
      return;
    }
    const zName = zoneSelect.selectedOptions[0]?.textContent || currentZoneId();
    const pName = plotSelect.selectedOptions[0]?.textContent || currentPlotId();
    const src = isSimulator ? 'SIMULATOR' : 'REAL NODE';
    const cropSuffix = cropOverride && !pName.toLowerCase().includes(cropOverride.toLowerCase())
      ? ` · ${cropOverride}`
      : '';
    plotBadge.textContent = `${src} · ${zName} / ${pName}${cropSuffix}`;
  }

  async function loadGreenhouseLayout() {
    const layout = await Agri.api(`/greenhouses/${greenhouseId}/layout`);
    isSimulator = layout.source === 'dummy';
    layoutZones = Array.isArray(layout.zones) ? layout.zones : [];

    // On a Real Greenhouse before ESP32 sends its first packet, unlock UI with default zone-1 / 01
    if (!isSimulator && !layoutZones.length) {
      layoutZones = [
        {
          id: 'zone-1',
          name: 'Zone 1 (Node mặc định)',
          plots: [{ id: '01', name: 'Plot 01' }]
        }
      ];
    }

    zoneSelect.replaceChildren();
    if (!layoutZones.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Hãy tạo sample plots ở Overview';
      zoneSelect.append(opt);
      populatePlotsForZone();
      setStatus('Nhà kính Simulator chưa có sơ đồ mẫu. Hãy về trang Overview bấm "Reset sample plots".');
      return;
    }

    const params = new URLSearchParams(location.search);
    let prefZone = params.get('zone_id') || '';
    let prefPlot = params.get('plot_id') || '';
    if (!prefZone && !prefPlot) {
      try {
        const saved = JSON.parse(sessionStorage.getItem(zpSessionKey) || '{}');
        prefZone = saved.zone_id || '';
        prefPlot = saved.plot_id || '';
      } catch {
        // ignore
      }
    }

    for (const z of layoutZones) {
      const opt = document.createElement('option');
      opt.value = String(z.id);
      opt.textContent = z.name || String(z.id);
      zoneSelect.append(opt);
    }
    if (prefZone && layoutZones.some(z => String(z.id) === String(prefZone))) {
      zoneSelect.value = String(prefZone);
    }
    populatePlotsForZone(prefPlot);
    saveSelectedLocation();
  }

  function renderSensorCard(sensor) {
    const icon = ICON_MAP[sensor.icon] || '📡';
    const val = sensor.value == null ? '—' : Number(sensor.value).toLocaleString('en-US', {
      maximumFractionDigits: 2
    });
    const unit = sensor.unit ? ` ${escape(sensor.unit)}` : '';
    const minT = sensor.min_threshold;
    const maxT = sensor.max_threshold;

    let outOfRange = false;
    let pct = 50;
    if (sensor.value != null && minT != null && maxT != null && maxT > minT) {
      if (sensor.value < minT || sensor.value > maxT) outOfRange = true;
      const paddedMin = minT - (maxT - minT) * 0.25;
      const paddedMax = maxT + (maxT - minT) * 0.25;
      pct = Math.max(4, Math.min(100, ((sensor.value - paddedMin) / (paddedMax - paddedMin)) * 100));
    }

    const badges = [
      `<span class="ai-chip" style="background:#f0f5ea;color:#486333;border:1px solid #d5e3c6">📍 ${escape(sensor.zone_id)}/${escape(sensor.plot_id)}</span>`
    ];
    if (sensor.auto_discovered) {
      badges.push('<span class="ai-chip auto-added">🧠 AI Auto-Added</span>');
    }
    if (sensor.ai_updated_threshold) {
      badges.push('<span class="ai-chip ai-updated">✨ AI Updated Threshold</span>');
    }

    const thrText = (minT != null && maxT != null)
      ? `Ngưỡng an toàn: ${minT} – ${maxT}${unit}`
      : (minT != null ? `Tối thiểu: ${minT}${unit}` : (maxT != null ? `Tối đa: ${maxT}${unit}` : 'Ngưỡng: Tự do / Chưa đặt'));

    const classes = [
      'dyn-sensor-card',
      outOfRange ? 'out-of-range' : '',
      sensor.ai_updated_threshold ? 'ai-threshold-flash' : ''
    ].filter(Boolean).join(' ');

    return `
      <article class="${classes}" data-metric-key="${escape(sensor.metric_key)}">
        <div class="dyn-sensor-head">
          <span>${icon} ${escape(sensor.display_name)}</span>
          <code style="font-size:11px;color:#688055">${escape(sensor.metric_key)}</code>
        </div>
        <div class="dyn-badges" style="margin-top:6px">${badges.join('')}</div>
        <div class="dyn-sensor-val">${val}<small style="font-size:13px;font-weight:600;color:#567042">${unit}</small></div>
        <div class="thr-bar-track">
          <div class="thr-bar-fill ${outOfRange ? 'warn' : ''}" style="width:${pct.toFixed(1)}%"></div>
        </div>
        <div style="font-size:12px;color:${outOfRange ? '#b83b0e' : '#577044'};font-weight:${outOfRange ? '700' : '500'}">
          ${thrText}
        </div>
      </article>
    `;
  }

  function renderActuators(actuators) {
    const strip = get('ai-actuator-strip');
    if (!strip) return;
    strip.innerHTML = actuators.map(act => {
      const active = act.state === 'ON' || act.state === 'OPEN';
      const icon = ACTUATOR_ICONS[act.kind] || '⚙️';
      return `
        <div class="actuator-pill ${active ? 'is-on' : ''}">
          <span>${icon} <strong>${escape(act.label)}</strong></span>
          <span class="actuator-state-tag">${escape(act.state)}</span>
        </div>
      `;
    }).join('');
  }

  function renderGrowthChart(runs) {
    const target = get('ai-growth-chart');
    if (!target) return;
    if (!runs || !runs.length) {
      target.innerHTML = `<p class="muted" style="margin:18px 0">Plot <strong>${escape(currentZoneId())}/${escape(currentPlotId())}</strong> chưa có ngày mô phỏng nào. Bấm <strong>"⏭ Next Day"</strong> hoặc <strong>"▶ Tự chạy"</strong> để mô phỏng tăng trưởng dựa trên dữ liệu của Plot này.</p>`;
      return;
    }

    const w = 540;
    const h = 215;
    const padL = 38;
    const padR = 36;
    const padT = 22;
    const padB = 30;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;

    const maxHeight = Math.max(25, ...runs.map(r => r.height_cm || 0));
    const n = runs.length;
    const xFor = i => padL + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);
    const yHeight = val => padT + plotH - (Math.min(maxHeight, Math.max(0, val)) / maxHeight) * plotH;
    const yHealth = val => padT + plotH - (Math.min(100, Math.max(0, val)) / 100) * plotH;

    const heightPts = runs.map((r, i) => `${xFor(i).toFixed(1)},${yHeight(r.height_cm).toFixed(1)}`).join(' ');
    const healthPts = runs.map((r, i) => `${xFor(i).toFixed(1)},${yHealth(r.health_score).toFixed(1)}`).join(' ');

    const dots = runs.map((r, i) => `
      <circle cx="${xFor(i).toFixed(1)}" cy="${yHeight(r.height_cm).toFixed(1)}" r="3.5" fill="#3f8512"/>
      <circle cx="${xFor(i).toFixed(1)}" cy="${yHealth(r.health_score).toFixed(1)}" r="3" fill="#2171b5"/>
    `).join('');

    target.innerHTML = `
      <svg role="img" aria-label="Biểu đồ tăng trưởng chiều cao và sức khỏe cây" viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;background:#fff;border-radius:10px;border:1px solid #e4edd9">
        <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="#c9d9b8"/>
        <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="#eef4e8" stroke-dasharray="4 4"/>
        <polyline points="${heightPts}" fill="none" stroke="#4c9417" stroke-width="3"/>
        <polyline points="${healthPts}" fill="none" stroke="#2576c4" stroke-width="2.5" stroke-dasharray="5 3"/>
        ${dots}
        <text x="6" y="${padT + 8}" font-size="11" fill="#3f8512">${maxHeight.toFixed(0)}cm</text>
        <text x="6" y="${padT + plotH}" font-size="11" fill="#3f8512">0cm</text>
        <text x="${w - 32}" y="${padT + 8}" font-size="11" fill="#2576c4">100♥</text>
        <text x="${w - 28}" y="${padT + plotH}" font-size="11" fill="#2576c4">0♥</text>
        <text x="${padL}" y="${h - 8}" font-size="11" fill="#4f663c">Ngày ${runs[0].sim_day}</text>
        <text x="${w - padR - 46}" y="${h - 8}" font-size="11" fill="#4f663c">Ngày ${runs[n - 1].sim_day}</text>
      </svg>
      <div style="display:flex;gap:16px;font-size:12px;margin-top:6px;color:#486035">
        <span><strong style="color:#4c9417">━●━</strong> Chiều cao (cm)</span>
        <span><strong style="color:#2576c4">┅●┅</strong> Điểm sức khỏe (/100)</span>
      </div>
    `;
  }

  function renderLogs(runs, controlLogs) {
    const feed = get('ai-log-feed');
    if (!feed) return;
    const items = [];

    for (const r of [...runs].reverse().slice(0, 6)) {
      items.push(`
        <div class="ai-log-item narrative">
          <strong>📅 [${escape(r.zone_id)}/${escape(r.plot_id)}] Ngày ${r.sim_day} (${escape(r.stage)}) · +${r.growth_delta_cm}cm · ${r.health_delta >= 0 ? '+' : ''}${r.health_delta}♥</strong>
          <div>${escape(r.daily_narrative)}</div>
        </div>
      `);
    }

    for (const log of (controlLogs || []).slice(0, 8)) {
      items.push(`
        <div class="ai-log-item">
          <div>${escape(log.message)}</div>
        </div>
      `);
    }

    feed.innerHTML = items.length
      ? items.join('')
      : '<p class="muted">Chưa có nhật ký AI hoặc Auto-Control cho Plot này.</p>';
  }

  async function refreshLiveSensors() {
    if (!hasValidPlot) return;
    try {
      const live = await Agri.api(`/greenhouses/${greenhouseId}/sensors/live?${zpQuery()}`);
      const toggle = get('autopilot-toggle');
      if (toggle && document.activeElement !== toggle) {
        toggle.checked = Boolean(live.auto_pilot_enabled);
      }
      const modeLabel = get('autopilot-mode-text');
      if (modeLabel) {
        modeLabel.textContent = live.auto_pilot_enabled
          ? `Auto-Pilot [${live.zone_id}/${live.plot_id}]: ĐANG BẬT`
          : 'Auto-Pilot: TẮT';
      }

      for (const s of live.sensors) {
        const scopedKey = `${live.zone_id}/${live.plot_id}:${s.metric_key}`;
        if (!knownSensorKeys.has(scopedKey)) {
          knownSensorKeys.add(scopedKey);
          if (initialPollDone) {
            const unitTxt = s.unit ? ` (${s.unit})` : '';
            showToast(`🔌 Đã thêm cảm biến mới vào ${live.zone_id}/${live.plot_id}: ${s.display_name}${unitTxt}`);
          }
        }
      }
      initialPollDone = true;

      const grid = get('dyn-sensor-grid');
      if (grid) {
        grid.innerHTML = live.sensors.map(renderSensorCard).join('');
      }
      renderActuators(live.actuators || []);
      renderLogs(simRunsCache, live.control_logs || []);
    } catch (err) {
      setStatus(`Lỗi tải cảm biến Plot: ${err.message}`);
    }
  }

  async function refreshSimState() {
    if (!hasValidPlot) return;
    try {
      const data = await Agri.api(`/sim/state/${greenhouseId}?${zpQuery()}`);
      const st = data.state;
      simRunsCache = data.runs || [];

      get('sim-kpi-day').textContent = `Ngày ${st.current_day} / 30`;
      get('sim-kpi-stage').textContent = STAGE_LABELS[st.stage] || st.stage;
      get('sim-kpi-height').textContent = `${Number(st.height_cm).toFixed(1)} cm`;
      get('sim-kpi-health').textContent = `${st.health_score} / 100`;
      updateLocationBadge(st.crop || '');

      renderGrowthChart(simRunsCache);
    } catch (err) {
      setStatus(`Lỗi tải trạng thái mô phỏng Plot: ${err.message}`);
    }
  }

  async function onLocationSwitched() {
    if (autoDayTimer) {
      clearInterval(autoDayTimer);
      autoDayTimer = null;
      const playBtn = get('btn-sim-auto-play');
      if (playBtn) playBtn.textContent = '▶ Tự chạy ngày ảo (6s/ngày)';
    }
    saveSelectedLocation();
    initialPollDone = false;
    knownSensorKeys.clear();
    updateLocationBadge();
    setStatus(`📍 Đang xem dữ liệu & mô phỏng riêng cho ${currentZoneId()} / ${currentPlotId()}.`);
    await refreshSimState();
    await refreshLiveSensors();
  }

  zoneSelect?.addEventListener('change', () => {
    populatePlotsForZone();
    void onLocationSwitched();
  });

  plotSelect?.addEventListener('change', () => {
    hasValidPlot = Boolean(currentZoneId() && currentPlotId());
    setControlsEnabled(hasValidPlot);
    void onLocationSwitched();
  });

  async function stepOneDay() {
    if (!hasValidPlot) return;
    const btn = get('btn-sim-next-day');
    if (btn) btn.disabled = true;
    const zId = currentZoneId();
    const pId = currentPlotId();
    setStatus(`Đang tổng hợp dữ liệu của ${zId}/${pId} gửi cho AI mô phỏng tăng trưởng...`);
    try {
      const res = await Agri.api('/sim/step', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: zId,
          plot_id: pId
        })
      });
      const modeTag = res.used_fallback ? 'Fallback Python' : 'Gemini AI';
      let msg = `✓ [${res.zone_id}/${res.plot_id}] Ngày ${res.day} (${modeTag}): Cao ${res.height_cm} cm (+${res.growth_delta_cm}), Sức khỏe ${res.health_score}/100.`;
      if (res.applied_thresholds && res.applied_thresholds.length) {
        msg += ` ✨ AI đã cập nhật ${res.applied_thresholds.length} ngưỡng cho giai đoạn ${res.stage}!`;
        showToast(`✨ [${res.zone_id}/${res.plot_id}] AI cập nhật ngưỡng giai đoạn ${res.stage}!`);
      }
      setStatus(msg);
      await refreshSimState();
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi mô phỏng Plot ${zId}/${pId}: ${err.message}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  get('autopilot-toggle')?.addEventListener('change', async e => {
    if (!hasValidPlot) return;
    const enabled = e.target.checked;
    try {
      await Agri.api('/sim/autopilot', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: currentZoneId(),
          plot_id: currentPlotId(),
          enabled
        })
      });
      setStatus(enabled
        ? `🤖 Đã bật Auto-Pilot giám sát ${currentZoneId()}/${currentPlotId()} mỗi 3 giây!`
        : 'Đã tắt Auto-Pilot.');
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi đổi Auto-Pilot: ${err.message}`);
    }
  });

  get('btn-sim-next-day')?.addEventListener('click', stepOneDay);

  get('btn-sim-auto-play')?.addEventListener('click', () => {
    if (!hasValidPlot) return;
    const btn = get('btn-sim-auto-play');
    if (autoDayTimer) {
      clearInterval(autoDayTimer);
      autoDayTimer = null;
      btn.textContent = '▶ Tự chạy ngày ảo (6s/ngày)';
      setStatus('Đã tạm dừng tự chạy ngày ảo.');
    } else {
      btn.textContent = '⏸ Dừng tự chạy';
      setStatus(`Đang tự chạy mô phỏng cho ${currentZoneId()}/${currentPlotId()} (6s/ngày)...`);
      stepOneDay();
      autoDayTimer = setInterval(stepOneDay, 6000);
    }
  });

  get('btn-fault-heat')?.addEventListener('click', async () => {
    if (!hasValidPlot) return;
    const zId = currentZoneId();
    const pId = currentPlotId();
    try {
      const res = await Agri.api('/sim/inject-fault', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: zId,
          plot_id: pId,
          fault: 'heatwave'
        })
      });
      showToast(`🔥 [${zId}/${pId}] Giả lập nhiệt độ vọt lên 35.5°C!`);
      setStatus(res.auto_pilot_enabled
        ? `🔥 [${zId}/${pId}] Nắng nóng 35.5°C → Auto-Control đã tự bật Quạt hạ nhiệt!`
        : `🔥 [${zId}/${pId}] Đã đặt 35.5°C. Hãy bật Auto-Pilot để xem hệ thống tự hạ nhiệt!`);
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi giả lập nhiệt: ${err.message}`);
    }
  });

  get('btn-fault-drought')?.addEventListener('click', async () => {
    if (!hasValidPlot) return;
    const zId = currentZoneId();
    const pId = currentPlotId();
    try {
      const res = await Agri.api('/sim/inject-fault', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: zId,
          plot_id: pId,
          fault: 'drought'
        })
      });
      showToast(`🏜️ [${zId}/${pId}] Giả lập đất khô 22%!`);
      setStatus(res.auto_pilot_enabled
        ? `🏜️ [${zId}/${pId}] Đất khô 22% → Auto-Control đã tự bật Máy bơm tưới!`
        : `🏜️ [${zId}/${pId}] Đã đặt độ ẩm đất 22%. Hãy bật Auto-Pilot để xem Máy bơm tự tưới!`);
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi giả lập khô đất: ${err.message}`);
    }
  });

  get('btn-discover-demo')?.addEventListener('click', async () => {
    if (!hasValidPlot) return;
    const zId = currentZoneId();
    const pId = currentPlotId();
    setStatus(`🔌 Đang gắn cảm biến CO₂ & BH1750 Lux vào vị trí ${zId}/${pId}...`);
    try {
      await Agri.api('/sensors/discover', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: zId,
          plot_id: pId,
          readings: { co2_ppm: 950, bh1750_lx: 18000 }
        })
      });
      setStatus(`✓ Đã gắn cảm biến CO₂ & BH1750 vào đúng ${zId}/${pId}!`);
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi Auto-Discovery: ${err.message}`);
    }
  });

  get('custom-sensor-form')?.addEventListener('submit', async e => {
    e.preventDefault();
    if (!hasValidPlot) return;
    const keyInput = get('custom-sensor-key');
    const valInput = get('custom-sensor-val');
    const rawKey = (keyInput.value || '').trim();
    const numVal = Number(valInput.value);
    if (!rawKey || Number.isNaN(numVal)) return;

    const zId = currentZoneId();
    const pId = currentPlotId();
    setStatus(`🔌 Đang gắn cảm biến "${rawKey}": ${numVal} vào ${zId}/${pId}...`);
    try {
      await Agri.api('/sensors/discover', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          zone_id: zId,
          plot_id: pId,
          readings: { [rawKey]: numVal }
        })
      });
      keyInput.value = '';
      valInput.value = '';
      setStatus(`✓ Đã gắn cảm biến "${rawKey}" vào đúng vị trí ${zId}/${pId}!`);
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi gắn cảm biến tùy chỉnh: ${err.message}`);
    }
  });

  get('btn-sim-reset')?.addEventListener('click', async () => {
    if (!hasValidPlot) return;
    if (autoDayTimer) {
      clearInterval(autoDayTimer);
      autoDayTimer = null;
      const playBtn = get('btn-sim-auto-play');
      if (playBtn) playBtn.textContent = '▶ Tự chạy ngày ảo (6s/ngày)';
    }
    const zId = currentZoneId();
    const pId = currentPlotId();
    try {
      await Agri.api(`/sim/reset/${greenhouseId}?${zpQuery()}`, { method: 'POST' });
      setStatus(`↺ Đã reset mô phỏng của ${zId}/${pId} về Ngày 0.`);
      await refreshSimState();
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi reset: ${err.message}`);
    }
  });

  await loadGreenhouseLayout();
  if (hasValidPlot) {
    await refreshSimState();
    await refreshLiveSensors();
  }
  setInterval(() => {
    if (!document.hidden && hasValidPlot) {
      void refreshLiveSensors();
    }
  }, 2500);
});
