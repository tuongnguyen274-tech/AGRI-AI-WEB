// AGRI-AI v0.7.6 — MQ135 load order/visibility update.
// AGRI-AI v0.7.4 — consistent healthy/critical/unknown statuses.
// AGRI-AI v0.7.1 — owner-scoped analytics pages. Browser never queries PostgreSQL directly.
Agri.ready.then(async user=>{
  if(!user){location.replace('/login');return;}
  const id=location.pathname.split('/')[2];
  const $=name=>document.getElementById(name);
  const page=document.body.dataset.analyticsPage;
  const storageKey=`agri-gh-mode-${user.id}-${id}`;
  $('overview-link').href=`/greenhouses/${id}`;
  [['nav-overview',`/greenhouses/${id}`],['nav-health',`/greenhouses/${id}/plant-health`],['nav-sensors',`/greenhouses/${id}/sensor-analytics`],['nav-growth',`/greenhouses/${id}/growth-simulation`],['nav-assistant',`/greenhouses/${id}/ai-assistant`],['nav-devices',`/greenhouses/${id}/device-control`],['nav-alerts',`/greenhouses/${id}/alerts`],['nav-settings',`/greenhouses/${id}/settings`]].forEach(([key,path])=>{$(key).href=path;if(path===location.pathname)$(key).classList.add('active')});
  const mode=$('source-mode'),scope=$('scope-type'),zone=$('zone-picker'),plot=$('plot-picker');
  mode.value=sessionStorage.getItem(storageKey)==='real'?'real':'dummy';
  let scopes=null,history=null;
  const labelMetric=id=>scopes.metrics.find(m=>m.id===id)?.label||id;
  function tile(label,value,note='') {return `<article class="analytics-tile"><div class="muted">${Agri.escape(label)}</div><strong>${Agri.escape(value)}</strong><small>${Agri.escape(note)}</small></article>`;}
  function options(select,items){select.replaceChildren();for(const item of items){const o=document.createElement('option');o.value=item.id;o.textContent=item.name;select.append(o)}}
  function resetScope(){const zones=scopes.zones;options(zone,zones);updatePlots();}
  function updatePlots(){options(plot,scopes.plots.filter(p=>p.zone_id===zone.value));$('zone-control').hidden=scope.value==='greenhouse';$('plot-control').hidden=scope.value!=='plot';}
  function query(){const q=new URLSearchParams({mode:mode.value,scope:scope.value,zone_id:zone.value||'',plot_id:plot.value||''});return q.toString();}
  async function loadScopes(){scopes=await Agri.api(`/greenhouses/${id}/analytics/scopes?mode=${mode.value}`);resetScope();}
  function renderSensor(){const latest=history.current,metrics=scopes.metrics;
    $('metric-cards').innerHTML=metrics.map(m=>tile(m.label,latest[m.id]?.value===null?'—':`${latest[m.id]?.value} ${m.unit}`,latest[m.id]?.recorded_day||'No data')).join('');
    const picker=$('metric-picker');const last=picker.value;picker.innerHTML=metrics.map(m=>`<option value="${m.id}">${Agri.escape(m.label)}</option>`).join('');if(metrics.some(m=>m.id===last))picker.value=last;
    const draw=()=>{const data=history.historical[picker.value],valid=data.filter(d=>d.value!==null),values=valid.map(d=>d.value);const target=$('sensor-chart');
      if(!values.length){target.innerHTML='<p class="muted">No readings in the last 30 days.</p>';return;}
      let min=Math.min(...values),max=Math.max(...values);if(min===max){min-=1;max+=1;}const xy=i=>{const v=data[i].value;return `${45+i*17},${185-155*(v-min)/(max-min)}`};
      let paths=[],segment=[];data.forEach((d,i)=>{if(d.value===null){if(segment.length)paths.push(segment.join(' '));segment=[];}else segment.push(xy(i));});if(segment.length)paths.push(segment.join(' '));
      const circles=data.map((d,i)=>d.value===null?'':`<circle cx="${45+i*17}" cy="${185-155*(d.value-min)/(max-min)}" r="3" fill="#78b833"><title>${d.date}: ${d.value}</title></circle>`).join('');
      target.innerHTML=`<svg viewBox="0 0 585 220" role="img" aria-label="30-day ${Agri.escape(labelMetric(picker.value))} trend"><line x1="45" y1="185" x2="545" y2="185" stroke="#bed4b6"/><line x1="45" y1="30" x2="45" y2="185" stroke="#bed4b6"/>${paths.map(p=>`<polyline points="${p}" fill="none" stroke="#73ab38" stroke-width="2.7"/>`).join('')}${circles}<text x="4" y="35" font-size="11">${max.toFixed(1)}</text><text x="4" y="185" font-size="11">${min.toFixed(1)}</text><text x="45" y="207" font-size="11">${data[0].date.slice(5)}</text><text x="490" y="207" font-size="11">${data.at(-1).date.slice(5)}</text></svg>`;
    };picker.onchange=draw;draw();$('chart-note').textContent=history.note;
    $('latest-table').innerHTML=`<div class="analytics-table">${metrics.map(m=>`<div><span>${Agri.escape(m.label)}</span><strong>${latest[m.id].value===null?'No data':`${latest[m.id].value} ${Agri.escape(m.unit)}`}</strong><small>${latest[m.id].recorded_day||'—'}</small></div>`).join('')}</div>`;
  }
  function renderHealth(){
    const entries=Object.entries(history.current);
    const normal=entries.filter(([,v])=>v.status==='healthy').length;
    const critical=entries.filter(([,v])=>v.status==='critical').length;
    const unknown=entries.filter(([,v])=>v.status==='unknown').length;
    $('health-cards').innerHTML=tile('Within reference range',normal,'Available sensor metrics')+tile('Outside range',critical,'Check environment')+tile('Unclassified / missing',unknown,'Includes uncalibrated MQ135');
    $('plant-health-list').innerHTML=entries.map(([key,v])=>{
      const label=v.status==='healthy'?'Within range':v.status==='critical'?'Out of range':v.value===null?'No data':'Not classified';
      return `<div class="health-row"><span>${Agri.escape(labelMetric(key))}</span><strong>${v.value===null?'—':`${v.value} ${Agri.escape(v.unit)}`}</strong><span class="health-state state-${v.status}">${label}</span></div>`;
    }).join('');
  }
  async function renderAlerts(){const result=await Agri.api(`/greenhouses/${id}/analytics/alerts?${query()}`);$('alert-cards').innerHTML=tile('Outside-range events',result.counts.critical,'Last 30 days')+tile('Source',result.is_demo?'Simulated':'Real readings','Threshold evaluation')+tile('Notifications','In-app only','No email or push configured');
    $('event-history').innerHTML=result.events.length?result.events.map(e=>`<div class="event-row"><span class="health-state state-critical">Out of range</span><span>${Agri.escape(e.message)}<small>${Agri.escape(e.date)} · ${e.value} ${Agri.escape(e.unit)}</small></span></div>`).join(''):'<p class="muted">No outside-range readings for this selection in the last 30 days.</p>';
  }
  async function refresh(){try{$('page-error').textContent='';$('source-indicator').textContent=mode.value==='dummy'?'DEMO · SIMULATED':'REAL DATA';
    history=await Agri.api(`/greenhouses/${id}/analytics/history?${query()}`);
    if(page==='sensor-analytics')renderSensor();else if(page==='plant-health')renderHealth();else await renderAlerts();
  }catch(error){$('page-error').textContent=error.message;}}
  mode.onchange=async()=>{sessionStorage.setItem(storageKey,mode.value);try{await loadScopes();await refresh()}catch(error){$('page-error').textContent=error.message}};
  scope.onchange=()=>{updatePlots();refresh()};zone.onchange=()=>{updatePlots();refresh()};plot.onchange=refresh;
  try{const data=await Agri.api(`/greenhouses/${id}`);$('greenhouse-context').textContent=`${data.greenhouse.name} · ${data.greenhouse.crop||'Crop not specified'}`;await loadScopes();await refresh();}
  catch(error){$('page-error').textContent=error.message;}
});
