/* AGRI-AI Operations: alerts, physical actuator controls, and safe virtual demo controls. */
Agri.ready.then(async user => {
  if (!user) return location.replace('/login');
  const id = location.pathname.split('/')[2];
  const requestedPage = new URLSearchParams(window.location.search).get('tab');
  const page = document.body.dataset.operationPage === 'operations'
    ? (['devices', 'alerts'].includes(requestedPage) ? requestedPage : 'devices')
    : document.body.dataset.operationPage;
  const root = document.getElementById('operation-root');
  const errorBox = document.getElementById('operation-error');
  const esc = Agri.escape;
  const api = (path, options) => Agri.api(`/greenhouses/${id}${path}`, options);
  let active = true;
  let gh;
  try { gh = (await api('')).greenhouse; }
  catch (error) {
    errorBox.textContent = error.message;
    root.innerHTML = '<p>Unable to load this greenhouse. Check your login and network connection.</p>';
    return;
  }
  document.getElementById('greenhouse-context').textContent = `${gh.name} · ${gh.is_simulator ? 'Database simulator' : 'Real greenhouse'}`;
  document.getElementById('overview-link').href = `/greenhouses/${id}`;
  const viewTitle = { devices: 'Device Control', alerts: 'Alerts & Notifications' };
  const title = document.getElementById('operation-title');
  if (title) title.textContent = viewTitle[page] || 'Operations';
  function statusMessage(text){errorBox.textContent=text;}
  function formatAiAdvice(text) {
    return esc(text)
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\n/g, '<br>');
  }
  function date(value){return value ? new Date(value).toLocaleString() : '—';}

  async function loadAlerts(){
    const severity=document.getElementById('severity-filter').value;
    const lifecycle=document.getElementById('lifecycle-filter').value;
    const params=new URLSearchParams();
    if(severity)params.set('severity',severity);
    if(lifecycle)params.set('lifecycle',lifecycle);
    const z=document.getElementById('alert-zone-filter').value.trim();if(z)params.set('zone_id',z);
    const plot=document.getElementById('alert-plot-filter').value.trim();if(plot)params.set('plot_id',plot);
    const data=await api(`/alerts-v11?${params}`);
    document.getElementById('notification-count').textContent = data.unread ? `· ${data.unread} unread` : '· All read';
    document.getElementById('alerts-list').innerHTML = data.alerts.length
      ? data.alerts.map(alert => `
        <article class="operation-entry severity-${esc(alert.severity)}">
          <div class="alert-summary">
            <strong>${esc(alert.severity.toUpperCase())} · ${esc(alert.metric.replaceAll('_', ' '))}</strong>
            <span class="condition-status">${esc(alert.lifecycle)}</span>
          </div>
          <div class="alert-details">${esc(alert.message)}</div>
          <small class="alert-time">${esc(alert.zone_id || 'Greenhouse')}${alert.plot_id ? ' / ' + esc(alert.plot_id) : ''}
            · ${date(alert.last_seen_at)} · ${alert.occurrences} times</small>
          ${alert.ai_advice ? `<div class="alert-ai-body"><strong>AI suggestion:</strong>${formatAiAdvice(alert.ai_advice)}</div>` : ''}
          <div class="alert-ai-link"><a class="secondary action-link" href="/greenhouses/${id}/ai-assistant?${new URLSearchParams({scope: alert.plot_id ? 'plot' : (alert.zone_id ? 'zone' : 'greenhouse'), zone_id: alert.zone_id || '', plot_id: alert.plot_id || '', prompt: `Explain this ${alert.severity} alert (${alert.metric}): ${alert.message}`})}">Ask AI about this alert</a></div>
          <div class="operation-actions alert-actions">
            ${alert.lifecycle === 'active' ? `<button data-ack="${alert.id}">Acknowledge</button>` : ''}
            ${!alert.read ? `<button data-read="${alert.id}">Mark read</button>` : ''}
          </div>
        </article>
      `).join('')
      : '<p class="muted">No alerts match these filters.</p>';
    document.querySelectorAll('[data-ack]').forEach(btn=>btn.onclick=async()=>{
      try{await api(`/alerts-v11/${btn.dataset.ack}/acknowledge`,{method:'POST'});await loadAlerts();}
      catch(e){statusMessage(e.message);}
    });
    document.querySelectorAll('[data-read]').forEach(btn=>btn.onclick=async()=>{
      try{await api(`/alerts-v11/${btn.dataset.read}/read`,{method:'POST'});await loadAlerts();}
      catch(e){statusMessage(e.message);}
    });
  }

  async function loadActuators(){
    const data=await api('/actuators');
    const container=document.getElementById('actuator-list');
    const ruleByActuator=new Map(data.rules.map(r=>[r.actuator_id,r]));
    container.innerHTML=data.actuators.length?data.actuators.map(a=>`
      <article class="operation-entry" data-actuator-id="${a.id}">
        <strong>${esc(a.label)}</strong> · ${esc(a.kind)} · ${a.authorized?'AUTHORIZED':'NOT AUTHORIZED'}
        <div data-actuator-state="${a.id}">Requested: <b>${esc(a.requested_state||'—')}</b> · Device reported: <b>${esc(a.reported_state||'—')}</b> · ${date(a.reported_at)}</div>
        <label>Operating mode <select data-mode="${a.id}"><option value="manual" ${a.mode==='manual'?'selected':''}>Manual</option><option value="auto" ${a.mode==='auto'?'selected':''}>Automatic</option></select></label>
        <label><input type="checkbox" data-authorize="${a.id}" ${a.authorized?'checked':''}/> Explicitly authorize this actuator</label>
        <div class="operation-actions">${(a.kind==='roof'?['OPEN','CLOSE','STOP']:['ON','OFF']).map(action=>`<button data-action="${esc(action)}" data-id="${a.id}" ${!a.authorized||a.mode!=='manual'?'disabled':''}>${esc(action)}</button>`).join('')}</div>
        ${a.mode==='auto'?`<div class="operation-rule" data-rule="${a.id}">
          <strong>Automatic hysteresis rule</strong>
          <label>Sensor <select data-rule-metric="${a.id}">${['air_temperature','air_humidity','soil_moisture','light_lux','soil_temperature','ph','ec'].map(m=>`<option ${ruleByActuator.get(a.id)?.metric===m?'selected':''}>${m}</option>`).join('')}</select></label>
          <label>Turn ON when <select data-rule-direction="${a.id}"><option value="above" ${ruleByActuator.get(a.id)?.on_above!==false?'selected':''}>Above trigger</option><option value="below" ${ruleByActuator.get(a.id)?.on_above===false?'selected':''}>Below trigger</option></select></label>
          <label>Trigger value <input type="number" step="any" data-rule-trigger="${a.id}" value="${ruleByActuator.get(a.id)?.trigger_value??30}"/></label>
          <label>Recovery value <input type="number" step="any" data-rule-recovery="${a.id}" value="${ruleByActuator.get(a.id)?.recovery_value??28}"/></label>
          <label><input type="checkbox" data-rule-enabled="${a.id}" ${ruleByActuator.get(a.id)?.enabled?'checked':''}/> Enable automation rule</label>
          <button data-rule-save="${a.id}">Save rule</button>
        </div>`:''}
      </article>`).join(''):'<p class="muted">No actuators registered. Register one for an already paired device.</p>';
    const chooser=document.getElementById('paired-device');
    const current=chooser.value;
    chooser.innerHTML=data.devices.map(d=>`<option value="${d.id}">${esc(d.hardware_id)}</option>`).join('');
    if(data.devices.some(d=>String(d.id)===current))chooser.value=current;
    document.getElementById('command-history').innerHTML=data.commands.map(c=>`
      <div class="operation-entry"><strong>${esc(c.action)} · ${esc(c.status)}</strong>
      <small>${esc(c.source)} · ${esc(c.id)} · ${date(c.created_at)}</small>${c.error?`<p>${esc(c.error)}</p>`:''}</div>`).join('')||'<p class="muted">No commands yet.</p>';
    document.querySelectorAll('[data-mode]').forEach(el=>el.onchange=async()=>{
      try{await api(`/actuators/${el.dataset.mode}`,{method:'PATCH',body:JSON.stringify({mode:el.value})});await loadActuators();}
      catch(e){statusMessage(e.message);}
    });
    document.querySelectorAll('[data-authorize]').forEach(el=>el.onchange=async()=>{
      try{await api(`/actuators/${el.dataset.authorize}`,{method:'PATCH',body:JSON.stringify({authorized:el.checked})});await loadActuators();}
      catch(e){statusMessage(e.message);}
    });
    document.querySelectorAll('[data-rule-save]').forEach(el=>el.onclick=async()=>{
      const k=el.dataset.ruleSave;
      const body={metric:document.querySelector(`[data-rule-metric="${k}"]`).value,
        on_above:document.querySelector(`[data-rule-direction="${k}"]`).value==='above',
        trigger_value:Number(document.querySelector(`[data-rule-trigger="${k}"]`).value),
        recovery_value:Number(document.querySelector(`[data-rule-recovery="${k}"]`).value),
        enabled:document.querySelector(`[data-rule-enabled="${k}"]`).checked};
      try{await api(`/actuators/${k}/rule`,{method:'PUT',body:JSON.stringify(body)});
          statusMessage('Hysteresis rule saved. Backend worker is the only automation authority.');await loadActuators();}
      catch(e){statusMessage(e.message);}
    });
    document.querySelectorAll('[data-action]').forEach(el=>el.onclick=async()=>{
      try{const result=await api(`/actuators/${el.dataset.id}/commands`,{method:'POST',body:JSON.stringify({action:el.dataset.action})});
        statusMessage(`Command ${result.command_id}: PENDING device confirmation`);await loadActuators();}
      catch(e){statusMessage(e.message);}
    });
  }

  async function refreshDeviceStates(){
    const data=await api('/actuators');
    for(const a of data.actuators){
      const el=document.querySelector(`[data-actuator-state="${a.id}"]`);
      if(el)el.textContent=`Requested: ${a.requested_state||'—'} · Reported: ${a.reported_state||'—'} · ${date(a.reported_at)}`;
    }
    document.getElementById('command-history').innerHTML=data.commands.map(c=>`
      <div class="operation-entry"><strong>${esc(c.action)} · ${esc(c.status)}</strong>
      <small>${esc(c.source)} · ${esc(c.id)} · ${date(c.created_at)}</small>${c.error?`<p>${esc(c.error)}</p>`:''}</div>`).join('')||'<p class="muted">No commands yet.</p>';
  }

  async function loadVirtualDevices() {
    const result = await api('/virtual-devices');
    const actions = {fan: ['ON', 'OFF'], pump: ['ON', 'OFF'],
                     light: ['ON', 'OFF'], roof: ['OPEN', 'CLOSE', 'STOP']};
    const vHost = document.getElementById('virtual-devices-host') || root;
    vHost.innerHTML = `
      <section class="card">
        <h3>Try device controls</h3>
        <p class="muted">These are virtual demo devices. Auto-Pilot above also switches these devices ON/OFF automatically via Hysteresis.</p>
        <div class="virtual-device-grid">
          ${result.devices.map(device => `
            <article class="virtual-device-card">
              <h4>${esc(device.label)}</h4>
              <p>Current state: <strong data-vstate="${esc(device.kind)}">${esc(device.state)}</strong></p>
              <div class="operation-actions">
                ${actions[device.kind].map(action => `
                  <button data-virtual-kind="${esc(device.kind)}" data-virtual-action="${action}">${action}</button>
                `).join('')}
              </div>
            </article>
          `).join('')}
        </div>
      </section>
      <section class="card">
        <h3>Recent simulated actions</h3>
        <div id="virtual-history-list">
        ${result.history.length ? result.history.map(entry => `
          <div class="operation-entry">${esc(entry.kind)} · ${esc(entry.action)} <small>${date(entry.at)}</small></div>
        `).join('') : '<p class="muted">No simulated actions yet.</p>'}
        </div>
      </section>`;
    for (const button of vHost.querySelectorAll('[data-virtual-kind]')) {
      button.addEventListener('click', async () => {
        button.disabled = true;
        try {
          await api(`/virtual-devices/${button.dataset.virtualKind}/actions`, {
            method: 'POST',
            body: JSON.stringify({action: button.dataset.virtualAction})
          });
          statusMessage('Virtual device updated (simulated only).');
          await loadVirtualDevices();
        } catch (error) {
          statusMessage(error.message);
          button.disabled = false;
        }
      });
    }
  }

  async function refreshVirtualStates() {
    const vHost = document.getElementById('virtual-devices-host');
    if (!vHost) return;
    const result = await api('/virtual-devices');
    for (const d of result.devices) {
      const el = vHost.querySelector(`[data-vstate="${d.kind}"]`);
      if (el) el.textContent = d.state;
    }
    const hist = document.getElementById('virtual-history-list');
    if (hist) {
      hist.innerHTML = result.history.length ? result.history.map(entry => `
        <div class="operation-entry">${esc(entry.kind)} · ${esc(entry.action)} <small>${date(entry.at)}</small></div>
      `).join('') : '<p class="muted">No simulated actions yet.</p>';
    }
  }

  let opsZones = [];
  function opsZoneId() { return document.getElementById('ops-autopilot-zone')?.value || ''; }
  function opsPlotId() { return document.getElementById('ops-autopilot-plot')?.value || ''; }

  async function setupOpsAutoPilotBar() {
    const zSel = document.getElementById('ops-autopilot-zone');
    const pSel = document.getElementById('ops-autopilot-plot');
    const toggle = document.getElementById('ops-autopilot-toggle');
    const adaptBtn = document.getElementById('ops-ai-adapt-btn');
    const msgEl = document.getElementById('ops-autopilot-msg');
    if (!zSel || !pSel || !toggle) return;

    const layout = await api('/layout');
    opsZones = Array.isArray(layout.zones) ? layout.zones : [];
    if (!gh.is_simulator && !opsZones.length) {
      opsZones = [{ id: 'zone-1', name: 'Zone 1 (Node mặc định)', plots: [{ id: '01', name: 'Plot 01' }] }];
    }

    function fillPlots() {
      pSel.replaceChildren();
      const zObj = opsZones.find(z => String(z.id) === zSel.value);
      for (const p of (zObj?.plots || [])) {
        const o = document.createElement('option');
        o.value = String(p.id);
        o.textContent = p.name || String(p.id);
        pSel.append(o);
      }
    }

    zSel.replaceChildren();
    for (const z of opsZones) {
      const o = document.createElement('option');
      o.value = String(z.id);
      o.textContent = z.name || String(z.id);
      zSel.append(o);
    }
    fillPlots();

    zSel.addEventListener('change', async () => { fillPlots(); await refreshOpsAutoPilot(); });
    pSel.addEventListener('change', refreshOpsAutoPilot);

    toggle.addEventListener('change', async () => {
      const enabled = toggle.checked;
      try {
        const res = await Agri.api('/sim/autopilot', {
          method: 'POST',
          body: JSON.stringify({
            greenhouse_id: Number(id),
            zone_id: opsZoneId(),
            plot_id: opsPlotId(),
            enabled
          })
        });
        if (msgEl) {
          msgEl.textContent = enabled
            ? `🤖 Đã BẬT Auto-Pilot hệ thống cho ${res.zone_id}/${res.plot_id}! Các Actuator đã ủy quyền tự chuyển sang chế độ Automatic & điều khiển theo Hysteresis.`
            : 'Đã TẮT Auto-Pilot hệ thống (Actuator trở về chế độ Manual).';
        }
        if (!gh.is_simulator) await loadActuators();
        else await loadVirtualDevices();
        await refreshOpsAutoPilot();
      } catch (err) {
        if (msgEl) msgEl.textContent = `Lỗi bật/tắt Auto-Pilot: ${err.message}`;
      }
    });

    adaptBtn?.addEventListener('click', async () => {
      adaptBtn.disabled = true;
      if (msgEl) msgEl.textContent = 'Đang gọi AI phân tích cây trồng & tối ưu bộ ngưỡng + quy tắc Hysteresis toàn hệ thống...';
      try {
        const res = await api('/thresholds/ai-adapt', {
          method: 'POST',
          body: JSON.stringify({ zone_id: opsZoneId(), plot_id: opsPlotId() })
        });
        const changed = (res.applied_thresholds || []).map(t => `${t.metric}: ${t.min}–${t.max}`).join(', ');
        if (msgEl) msgEl.textContent = `✨ ${res.summary} (${changed}) — Đã đồng bộ sang Settings & Quy tắc Actuator!`;
        if (!gh.is_simulator) await loadActuators();
        await refreshOpsAutoPilot();
      } catch (err) {
        if (msgEl) msgEl.textContent = `Lỗi tối ưu ngưỡng AI: ${err.message}`;
      } finally {
        adaptBtn.disabled = false;
      }
    });

    await refreshOpsAutoPilot();
  }

  async function refreshOpsAutoPilot() {
    const toggle = document.getElementById('ops-autopilot-toggle');
    const lbl = document.getElementById('ops-autopilot-text');
    const thrSummary = document.getElementById('ops-threshold-summary');
    const logBox = document.getElementById('ops-autopilot-logs');
    if (!toggle || !opsZoneId() || !opsPlotId()) return;
    try {
      const qp = new URLSearchParams({ zone_id: opsZoneId(), plot_id: opsPlotId() }).toString();
      const live = await Agri.api(`/greenhouses/${id}/sensors/live?${qp}`);
      if (document.activeElement !== toggle) toggle.checked = Boolean(live.auto_pilot_enabled);
      if (lbl) {
        lbl.textContent = live.auto_pilot_enabled
          ? `Auto-Pilot [${live.zone_id}/${live.plot_id}]: ĐANG BẬT`
          : 'Auto-Pilot: TẮT (Manual)';
      }
      if (thrSummary) {
        thrSummary.innerHTML = (live.sensors || [])
          .filter(s => s.min_threshold != null || s.max_threshold != null)
          .map(s => `<span class="ai-chip ${s.ai_updated_threshold ? 'ai-updated' : ''}" style="border:1px solid #cfe0bc;margin:2px 4px 2px 0;padding:3px 8px">${esc(s.display_name)}: <strong>${s.value ?? '—'}</strong> (Ngưỡng ${s.min_threshold ?? '—'}–${s.max_threshold ?? '—'} ${esc(s.unit)})</span>`)
          .join('');
      }
      if (logBox) {
        const logs = (live.control_logs || []).slice(0, 4);
        logBox.innerHTML = logs.length
          ? logs.map(l => `<div class="ai-log-item" style="margin-top:5px">${esc(l.message)}</div>`).join('')
          : '';
      }
    } catch {
      // ignore transient polling error
    }
  }

  try{
    if(page==='alerts'){
      root.innerHTML = `<section class="card">
        <h3>Alerts <span class="muted" id="notification-count"></span></h3>
        <div class="compact-filters">
          <label>Severity <select id="severity-filter"><option value="">All</option><option value="warning">Warning</option><option value="critical">Critical</option></select></label>
          <label>Status <select id="lifecycle-filter"><option value="current">Current problems</option><option value="active">Active</option><option value="acknowledged">Acknowledged</option><option value="resolved">Resolved history</option><option value="all">All history</option></select></label>
          <label>Zone <input id="alert-zone-filter" placeholder="All zones"/></label>
          <label>Plot <input id="alert-plot-filter" placeholder="All plots"/></label>
          <button id="apply-alert-filter">Filter</button>
        </div>
        <div id="alerts-list" class="compact-entries"></div>
      </section>`;
      document.getElementById('severity-filter').onchange=loadAlerts;
      document.getElementById('lifecycle-filter').onchange=loadAlerts;
      document.getElementById('apply-alert-filter').onclick=loadAlerts;
      await loadAlerts();
    } else if(page==='devices'){
      const autoPilotBanner = `
        <section class="card ai-sim-hub" style="margin-bottom:16px">
          <div class="ai-sim-top">
            <div>
              <div class="kicker">SYSTEM CLOSED-LOOP AUTO-PILOT &amp; AI THRESHOLD ADAPTATION</div>
              <h3 style="margin:4px 0">🤖 Điều khiển Tự động Toàn hệ thống (Auto-Pilot &amp; Adapt Threshold)</h3>
              <p class="muted" style="margin:0;font-size:13px">Tự động chuyển Actuator đã ủy quyền sang chế độ <strong>Automatic</strong>, đồng bộ quy tắc Hysteresis và gửi lệnh điều khiển thực tế theo ngưỡng AI.</p>
            </div>
            <label class="autopilot-switch">
              <input type="checkbox" id="ops-autopilot-toggle">
              <span id="ops-autopilot-text">Auto-Pilot: TẮT</span>
            </label>
          </div>
          <div class="custom-sensor-bar" style="margin:10px 0;justify-content:space-between">
            <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
              <strong>📍 Giám sát Zone/Plot:</strong>
              <label>Zone <select id="ops-autopilot-zone"></select></label>
              <label>Plot <select id="ops-autopilot-plot"></select></label>
            </div>
            <button type="button" class="ai-btn primary-sim" id="ops-ai-adapt-btn">✨ AI Tối ưu Ngưỡng &amp; Quy tắc Hysteresis</button>
          </div>
          <p id="ops-autopilot-msg" class="muted" style="margin:6px 0;font-weight:600;color:#2c5910"></p>
          <div id="ops-threshold-summary" style="margin:6px 0"></div>
          <div id="ops-autopilot-logs"></div>
        </section>
      `;
      if(!gh.is_simulator){
        root.innerHTML = autoPilotBanner + `<section class="card"><h3>Registered actuators</h3>
          <p class="muted">Tích chọn <strong>Explicitly authorize this actuator</strong> để cho phép Auto-Pilot (hoặc bạn) gửi lệnh điều khiển thiết bị thật qua MQTT.</p>
          <div id="actuator-list"></div></section><details class="card farmer-advanced"><summary>Register new hardware (advanced)</summary>
          <form id="actuator-form" class="operation-actions"><label>Device <select id="paired-device"></select></label>
          <label>Type <select id="actuator-kind"><option value="fan">Fan</option><option value="pump">Pump</option><option value="light">Light</option><option value="roof">Roof/window</option></select></label>
          <label>Actuator key <input id="actuator-key" required pattern="[A-Za-z0-9_-]+" placeholder="fan01"/></label>
          <label>Label <input id="actuator-label" required placeholder="Ventilation fan"/></label>
          <button type="submit">Register (unauthorized)</button></form></details>
          <section class="card"><h3>Command history</h3><div id="command-history"></div></section>`;
        await loadActuators();
        document.getElementById('actuator-form').onsubmit=async event=>{event.preventDefault();try{
          await api('/actuators',{method:'POST',body:JSON.stringify({device_id:Number(document.getElementById('paired-device').value),
          actuator_key:document.getElementById('actuator-key').value,label:document.getElementById('actuator-label').value,
          kind:document.getElementById('actuator-kind').value})});statusMessage('Registered as unauthorized until explicitly approved.');await loadActuators();
        }catch(e){statusMessage(e.message);}};
      } else {
        root.innerHTML = autoPilotBanner + '<div id="virtual-devices-host"></div>';
        await loadVirtualDevices();
      }
      await setupOpsAutoPilotBar();
    }
  }catch(e){statusMessage(e.message);}

  const ticker=setInterval(async()=>{
    if(document.hidden || !active)return;
    try{
      if(page==='alerts')await loadAlerts();
      if(page==='devices'){
        if(!gh.is_simulator)await refreshDeviceStates();
        else await refreshVirtualStates();
        await refreshOpsAutoPilot();
      }
    }
    catch(e){statusMessage(e.message);}
  },3000);
  addEventListener('pagehide',()=>{active=false;clearInterval(ticker);},{once:true});
});
