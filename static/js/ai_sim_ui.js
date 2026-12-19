/*
 * Người 3 — Frontend Web UI for:
 *  - Tính năng A: Auto-Pilot Closed-Loop Control (Hysteresis) & Dynamic Thresholds
 *  - Tính năng B: Discrete-Step LLM Growth Simulator (SVG dual-line chart & daily narrative)
 *  - Tính năng C: AI Plug-and-Play Sensor Auto-Discovery (Dynamic cards + Toast + AI Auto-Added badge)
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

  let knownSensorKeys = new Set();
  let initialPollDone = false;
  let autoDayTimer = null;
  let simRunsCache = [];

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
    setTimeout(() => {
      toast.remove();
    }, 5200);
  }

  function setStatus(msg) {
    const el = get('ai-sim-status');
    if (el) el.textContent = msg;
  }

  // Reusable dynamic card renderer for ANY sensor (core or AI-discovered)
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

    const badges = [];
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
        ${badges.length ? `<div class="dyn-badges" style="margin-top:6px">${badges.join('')}</div>` : ''}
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
      target.innerHTML = '<p class="muted" style="margin:18px 0">Chưa có ngày mô phỏng nào. Bấm <strong>"⏭ Next Day"</strong> hoặc <strong>"▶ Tự chạy"</strong> để bắt đầu chu kỳ 30 ngày.</p>';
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
          <strong>📅 Ngày ${r.sim_day} (${escape(r.stage)}) · +${r.growth_delta_cm}cm · ${r.health_delta >= 0 ? '+' : ''}${r.health_delta}♥</strong>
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
      : '<p class="muted">Chưa có nhật ký AI hoặc Auto-Control.</p>';
  }

  async function refreshLiveSensors() {
    try {
      const live = await Agri.api(`/greenhouses/${greenhouseId}/sensors/live`);
      const toggle = get('autopilot-toggle');
      if (toggle && document.activeElement !== toggle) {
        toggle.checked = Boolean(live.auto_pilot_enabled);
      }
      const modeLabel = get('autopilot-mode-text');
      if (modeLabel) {
        modeLabel.textContent = live.auto_pilot_enabled
          ? 'Auto-Pilot: ĐANG BẬT (Vòng lặp Hysteresis 3s)'
          : 'Auto-Pilot: TẮT (Chế độ thủ công)';
      }

      for (const s of live.sensors) {
        if (!knownSensorKeys.has(s.metric_key)) {
          knownSensorKeys.add(s.metric_key);
          if (initialPollDone) {
            const unitTxt = s.unit ? ` (${s.unit})` : '';
            showToast(`🔌 Đã phát hiện cảm biến mới: ${s.display_name}${unitTxt}`);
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
      setStatus(`Lỗi tải cảm biến live: ${err.message}`);
    }
  }

  async function refreshSimState() {
    try {
      const data = await Agri.api(`/sim/state/${greenhouseId}`);
      const st = data.state;
      simRunsCache = data.runs || [];

      get('sim-kpi-day').textContent = `Ngày ${st.current_day} / 30`;
      get('sim-kpi-stage').textContent = STAGE_LABELS[st.stage] || st.stage;
      get('sim-kpi-height').textContent = `${Number(st.height_cm).toFixed(1)} cm`;
      get('sim-kpi-health').textContent = `${st.health_score} / 100`;

      renderGrowthChart(simRunsCache);
    } catch (err) {
      setStatus(`Lỗi tải trạng thái mô phỏng: ${err.message}`);
    }
  }

  async function stepOneDay() {
    const btn = get('btn-sim-next-day');
    if (btn) btn.disabled = true;
    setStatus('Đang gửi dữ liệu môi trường trong ngày cho AI đánh giá tăng trưởng...');
    try {
      const res = await Agri.api('/sim/step', {
        method: 'POST',
        body: JSON.stringify({ greenhouse_id: greenhouseId })
      });
      const modeTag = res.used_fallback ? 'Fallback Python' : 'Gemini AI';
      let msg = `✓ Ngày ${res.day} (${modeTag}): Cao ${res.height_cm} cm (+${res.growth_delta_cm}), Sức khỏe ${res.health_score}/100.`;
      if (res.applied_thresholds && res.applied_thresholds.length) {
        msg += ` ✨ AI đã tự động cập nhật ${res.applied_thresholds.length} ngưỡng theo giai đoạn ${res.stage}!`;
        showToast(`✨ AI đã cập nhật ngưỡng mới cho giai đoạn ${res.stage}!`);
      }
      setStatus(msg);
      await refreshSimState();
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi chạy ngày ảo: ${err.message}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // Event bindings
  get('autopilot-toggle')?.addEventListener('change', async e => {
    const enabled = e.target.checked;
    try {
      await Agri.api('/sim/autopilot', {
        method: 'POST',
        body: JSON.stringify({ greenhouse_id: greenhouseId, enabled })
      });
      setStatus(enabled
        ? '🤖 Đã bật Auto-Pilot! Hệ thống sẽ tự kiểm tra cảm biến mỗi 3 giây và bật/tắt thiết bị theo vùng đệm Hysteresis.'
        : 'Đã tắt Auto-Pilot.');
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi đổi Auto-Pilot: ${err.message}`);
    }
  });

  get('btn-sim-next-day')?.addEventListener('click', stepOneDay);

  get('btn-sim-auto-play')?.addEventListener('click', () => {
    const btn = get('btn-sim-auto-play');
    if (autoDayTimer) {
      clearInterval(autoDayTimer);
      autoDayTimer = null;
      btn.textContent = '▶ Tự chạy ngày ảo (6s/ngày)';
      setStatus('Đã tạm dừng tự chạy ngày ảo.');
    } else {
      btn.textContent = '⏸ Dừng tự chạy';
      setStatus('Đang tự động chạy mô phỏng 6 giây / 1 ngày ảo...');
      stepOneDay();
      autoDayTimer = setInterval(stepOneDay, 6000);
    }
  });

  get('btn-fault-heat')?.addEventListener('click', async () => {
    try {
      const res = await Agri.api('/sim/inject-fault', {
        method: 'POST',
        body: JSON.stringify({ greenhouse_id: greenhouseId, fault: 'heatwave' })
      });
      showToast('🔥 Giả lập sự cố: Nhiệt độ vọt lên 35.5°C!');
      setStatus(res.auto_pilot_enabled
        ? '🔥 Đã giả lập nắng nóng 35.5°C → Auto-Control đã tự bật Quạt! Quan sát nhiệt độ hạ dần về ≤ 24.5°C rồi tự tắt.'
        : '🔥 Đã giả lập nắng nóng 35.5°C. Hãy bật nút gạt Auto-Pilot để xem hệ thống tự hạ nhiệt!');
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi giả lập nhiệt: ${err.message}`);
    }
  });

  get('btn-fault-drought')?.addEventListener('click', async () => {
    try {
      const res = await Agri.api('/sim/inject-fault', {
        method: 'POST',
        body: JSON.stringify({ greenhouse_id: greenhouseId, fault: 'drought' })
      });
      showToast('🏜️ Giả lập sự cố: Độ ẩm đất tụt xuống 22%!');
      setStatus(res.auto_pilot_enabled
        ? '🏜️ Đã giả lập đất khô 22% → Auto-Control đã tự bật Máy bơm tưới!'
        : '🏜️ Đã giả lập đất khô 22%. Hãy bật Auto-Pilot để xem Máy bơm tự tưới ẩm!');
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi giả lập khô đất: ${err.message}`);
    }
  });

  get('btn-discover-demo')?.addEventListener('click', async () => {
    setStatus('🔌 Đang gửi gói JSON cảm biến mới {"co2_ppm": 950, "bh1750_lx": 18000}...');
    try {
      await Agri.api('/sensors/discover', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          readings: { co2_ppm: 950, bh1750_lx: 18000 }
        })
      });
      setStatus('✓ Đã cắm gói cảm biến CO₂ & Cường độ sáng BH1750! Thẻ UI mới tự động hiển thị bên dưới.');
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi Auto-Discovery: ${err.message}`);
    }
  });

  get('custom-sensor-form')?.addEventListener('submit', async e => {
    e.preventDefault();
    const keyInput = get('custom-sensor-key');
    const valInput = get('custom-sensor-val');
    const rawKey = (keyInput.value || '').trim();
    const numVal = Number(valInput.value);
    if (!rawKey || Number.isNaN(numVal)) return;

    setStatus(`🔌 Đang gửi cảm biến lạ "${rawKey}": ${numVal} cho Gemini phân tích...`);
    try {
      await Agri.api('/sensors/discover', {
        method: 'POST',
        body: JSON.stringify({
          greenhouse_id: greenhouseId,
          readings: { [rawKey]: numVal }
        })
      });
      keyInput.value = '';
      valInput.value = '';
      setStatus(`✓ Đã xử lý cảm biến "${rawKey}" và cập nhật thẻ giao diện động!`);
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi gửi cảm biến tùy chỉnh: ${err.message}`);
    }
  });

  get('btn-sim-reset')?.addEventListener('click', async () => {
    if (autoDayTimer) {
      clearInterval(autoDayTimer);
      autoDayTimer = null;
      const playBtn = get('btn-sim-auto-play');
      if (playBtn) playBtn.textContent = '▶ Tự chạy ngày ảo (6s/ngày)';
    }
    try {
      await Agri.api(`/sim/reset/${greenhouseId}`, { method: 'POST' });
      setStatus('↺ Đã reset mô phỏng về Ngày 0 (Seedling) và tắt các thiết bị.');
      await refreshSimState();
      await refreshLiveSensors();
    } catch (err) {
      setStatus(`Lỗi reset: ${err.message}`);
    }
  });

  // Initial load + 2.5-second realtime polling
  await refreshSimState();
  await refreshLiveSensors();
  setInterval(refreshLiveSensors, 2500);
});
