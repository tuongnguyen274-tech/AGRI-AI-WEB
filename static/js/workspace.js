// AGRI-AI v0.8.0 — New greenhouse workspace pages. No actuator commands are sent.
Agri.ready.then(async user=>{
 if(!user){location.replace('/login');return;}
 const id=location.pathname.split('/')[2],page=document.body.dataset.workspace,$=x=>document.getElementById(x);
 const routes={overview:'',health:'/plant-health',sensors:'/sensor-analytics',growth:'/growth-simulation',assistant:'/ai-assistant',devices:'/device-control',alerts:'/alerts',settings:'/settings'};
 Object.entries(routes).forEach(([key,path])=>{const a=document.querySelector(`[data-link="${key}"]`);if(a){a.href=`/greenhouses/${id}${path}`;if(location.pathname===a.pathname)a.classList.add('active');}});
 $('overview-link').href=`/greenhouses/${id}`;
 const mode=$('source-mode'),scope=$('scope-type'),zone=$('zone-picker'),plot=$('plot-picker');
 const modeKey=`agri-gh-mode-${user.id}-${id}`,settingKey=`agri-preferences-${user.id}-${id}`;
 const settings=JSON.parse(localStorage.getItem(settingKey)||'{}');mode.value=sessionStorage.getItem(modeKey)||settings.mode||'dummy';
 let greenhouse,scopes,history;
 function optionize(el,items){el.replaceChildren(...items.map(v=>{const o=document.createElement('option');o.value=v.id;o.textContent=v.name;return o;}));}
 function updatePlots(){optionize(plot,scopes.plots.filter(p=>p.zone_id===zone.value));$('zone-control').hidden=scope.value==='greenhouse';$('plot-control').hidden=scope.value!=='plot';}
 const params=()=>new URLSearchParams({mode:mode.value,scope:scope.value,zone_id:zone.value||'',plot_id:plot.value||'',days:'30'});
 function value(v){return v?.value==null?'No data':`${v.value} ${v.unit||''}`.trim();}
 const escape=Agri.escape;
 function draw(svg,points){const a=points.map((x,i)=>({...x,i})).filter(x=>x.value!=null);if(!a.length){svg.textContent='No historical data for this sensor.';return;}
 const values=a.map(x=>x.value),min=Math.min(...values),max=Math.max(...values),lo=min===max?min-1:min,hi=min===max?max+1:max;
 let paths=[],segment=[];points.forEach((x,i)=>{if(x.value==null){if(segment.length)paths.push(segment.join(' '));segment=[];}else segment.push(`${32+i*17},${175-140*(x.value-lo)/(hi-lo)}`);});if(segment.length)paths.push(segment.join(' '));
 svg.innerHTML=`<svg role="img" aria-label="30-day sensor trend" viewBox="0 0 555 210"><line x1="32" y1="175" x2="530" y2="175" stroke="#b9d0a9"/>${paths.map(p=>`<polyline points="${p}" stroke="#73a638" stroke-width="3" fill="none"/>`).join('')}<text x="2" y="20" font-size="12">${hi.toFixed(1)}</text><text x="2" y="180" font-size="12">${lo.toFixed(1)}</text><text x="32" y="202" font-size="11">${points[0].date.slice(5)}</text><text x="476" y="202" font-size="11">${points.at(-1).date.slice(5)}</text></svg>`;
 }
 const available=()=>Object.entries(history.current).filter(([,v])=>v.value!=null);
 function refreshPage(){if(page==='growth-simulation'){
  const keys=available();$('growth-kpis').innerHTML=[['Available metrics',keys.length],['Reported plots',history.plot_count],['History window','30 days']].map(([k,v])=>`<article class="analytics-tile"><small>${escape(k)}</small><strong>${escape(v)}</strong></article>`).join('');
  const select=$('growth-metric'),prior=select.value;optionize(select,scopes.metrics);if(scopes.metrics.some(m=>m.id===prior))select.value=prior;
  const render=()=>draw($('growth-chart'),history.historical[select.value]||[]);select.onchange=render;render();
  $('scenario-run').onclick=()=>{const t=Number($('scenario-temp').value),l=Number($('scenario-light').value);if(!Number.isFinite(t)||!Number.isFinite(l)||Math.abs(t)>5||Math.abs(l)>50){$('scenario-result').textContent='Enter adjustments within the displayed ranges.';return;}
   const current=history.current.air_temperature?.value;const lux=history.current.light_lux?.value;
   $('scenario-result').textContent=`Illustrative scenario: temperature ${current==null?'unavailable':(current+t).toFixed(1)+' °C'}, light ${lux==null?'unavailable':Math.round(lux*(1+l/100))+' lux'}. This is arithmetic only, not a plant growth forecast.`;};
 }else if(page==='ai-assistant'){
  $('assistant-context').innerHTML=available().map(([k,v])=>`<div class="health-row"><span>${escape(scopes.metrics.find(m=>m.id===k)?.label||k)}</span><strong>${escape(value(v))}</strong></div>`).join('')||'<p>No measurements yet.</p>';
 }else if(page==='device-control'){
   $('device-kpis').innerHTML=[['Source',mode.value==='dummy'?'Simulated':'Real'],['Plots in selection',history.plot_count],['Available sensors',available().length]].map(([k,v])=>`<article class="analytics-tile"><small>${escape(k)}</small><strong>${escape(v)}</strong></article>`).join('');
   $('device-readings').innerHTML=available().map(([k,v])=>`<div><span>${escape(scopes.metrics.find(m=>m.id===k)?.label||k)}</span><strong>${escape(value(v))}</strong></div>`).join('')||'<p>Waiting for sensor data.</p>';
 }else if(page==='settings'){$('setting-gh').textContent=`${greenhouse.name} · ${greenhouse.crop||'Crop not specified'}`;}
 }
 async function refresh(){try{$('page-error').textContent='';history=await Agri.api(`/greenhouses/${id}/analytics/history?${params()}`);$('source-indicator').textContent=mode.value==='dummy'?'DEMO · SIMULATED':'REAL DATA';refreshPage();}catch(e){$('page-error').textContent=e.message;}}
 async function loadScopes(){scopes=await Agri.api(`/greenhouses/${id}/analytics/scopes?mode=${mode.value}`);optionize(zone,scopes.zones);updatePlots();}
 mode.onchange=async()=>{sessionStorage.setItem(modeKey,mode.value);try{await loadScopes();await refresh();}catch(e){$('page-error').textContent=e.message;}};
 scope.onchange=()=>{updatePlots();refresh();};zone.onchange=()=>{updatePlots();refresh();};plot.onchange=refresh;
 try{const result=await Agri.api(`/greenhouses/${id}`);greenhouse=result.greenhouse;$('greenhouse-context').textContent=`${greenhouse.name} · ${greenhouse.crop||'Crop not specified'}`;await loadScopes();await refresh();}
 catch(e){$('page-error').textContent=e.message;return;}
 if(page==='ai-assistant'){
   const historyEl=$('chat-history');function add(role,msg){const item=document.createElement('p');item.className='workspace-message '+(role==='You'?'from-user':'from-assistant');item.textContent=`${role}: ${msg}`;historyEl.append(item);historyEl.scrollTop=historyEl.scrollHeight;}
   add('Assistant','I can summarize current sensor readings and missing data. I cannot diagnose disease or control equipment.');
   $('chat-form').onsubmit=e=>{e.preventDefault();const q=$('chat-question').value.trim();if(!q)return;add('You',q);const vals=available();let answer;if(!vals.length)answer='No measurements for the selected source and scope. Check that your device is paired or generate dummy data.';else{const summary=vals.map(([key,v])=>`${scopes.metrics.find(m=>m.id===key)?.label||key}: ${value(v)}`).join('; ');answer=`Available measurements: ${summary}. `+ (vals.some(([,v])=>v.status==='critical')?'Some measurements are outside demonstration reference ranges; check the detailed Plant Health page.':'No measured parameter is currently flagged outside the demonstration reference ranges.');answer+=' MQ135 remains unclassified without calibration.';}add('Assistant',answer);$('chat-question').value='';};
   $('chat-clear').onclick=()=>{historyEl.replaceChildren();add('Assistant','Conversation cleared in this browser.');};
 }
 if(page==='settings'){$('setting-temp').value=settings.temp||'C';$('setting-source').value=settings.mode||'dummy';$('settings-save').onclick=()=>{localStorage.setItem(settingKey,JSON.stringify({temp:$('setting-temp').value,mode:$('setting-source').value}));$('settings-message').textContent='Saved in this browser. Temperature-unit display conversion is not yet enabled on the analytics pages.';};}
});
