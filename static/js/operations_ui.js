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

  async function refreshOpsAutoPilot() {
    const badge = document.getElementById('ops-autopilot-badge');
    const logBox = document.getElementById('ops-autopilot-logs');
    if (!badge) return;
    try {
      const live = await Agri.api(`/greenhouses/${id}/sensors/live`);
      badge.textContent = live.auto_pilot_enabled
        ? '🤖 Auto-Pilot Hệ thống: ĐANG BẬT (Điều khiển tại trang Overview)'
        : '⚪ Auto-Pilot Hệ thống: TẮT (Bật tại trang Overview)';
      badge.style.background = live.auto_pilot_enabled ? '#dff7c8' : '#eef1eb';
      badge.style.color = live.auto_pilot_enabled ? '#245805' : '#56694a';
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
      const autoPilotStatusBanner = `
        <section class="card" style="margin-bottom:14px;padding:12px 16px">
          <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px">
            <span id="ops-autopilot-badge" class="badge">Đang tải trạng thái Auto-Pilot…</span>
            <a class="textbtn" href="/greenhouses/${id}">← Bật/tắt Auto-Pilot &amp; AI Adapt Threshold tại trang Overview</a>
          </div>
          <div id="ops-autopilot-logs" style="margin-top:6px"></div>
        </section>
      `;
      if(!gh.is_simulator){
        root.innerHTML = autoPilotStatusBanner + `<section class="card"><h3>Registered actuators</h3>
          <p class="muted">Tích chọn <strong>Explicitly authorize this actuator</strong> để cho phép Auto-Pilot gửi lệnh điều khiển thiết bị thật qua MQTT.</p>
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
        root.innerHTML = autoPilotStatusBanner + '<div id="virtual-devices-host"></div>';
        await loadVirtualDevices();
      }
      await refreshOpsAutoPilot();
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
