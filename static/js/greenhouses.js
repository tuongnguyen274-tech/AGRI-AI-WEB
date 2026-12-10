// Greenhouse list + create/delete. Edit page layout in greenhouses.html.
const list = document.getElementById('greenhouse-list');
const form = document.getElementById('greenhouse-form');
const area = document.getElementById('create-area');
const openCreate = () => { area.hidden = false; area.scrollIntoView({behavior:'smooth'}); };
document.getElementById('new-greenhouse').addEventListener('click', openCreate);
async function refreshGreenhouses() {
  const result = await Agri.api('/greenhouses');
  list.replaceChildren();
  for (const greenhouse of result.greenhouses) {
    const card = document.createElement('article');
    card.className = 'card ghcard';
    const info = document.createElement('div');
    info.innerHTML = `<div class="ghicon">🏡</div><h3>${Agri.escape(greenhouse.name)}</h3><p class="muted">${Agri.escape(greenhouse.location || 'Location not set')} · ${Agri.escape(greenhouse.crop || 'Crop not set')}</p><span class="badge">${greenhouse.is_simulator ? 'SIMULATOR · Permanent' : 'REAL · Hardware greenhouse'}</span>`;
    // Current issues only: active + acknowledged, resolved excluded.
    const count = greenhouse.current_alert_count;
    const hasCount = Number.isSafeInteger(count) && count >= 0;
    const alertLine = document.createElement('p');
    alertLine.className = 'muted greenhouse-alert-count';
    if (!hasCount) {
      alertLine.textContent = 'Current alerts: unavailable';
    } else if (count > 0) {
      const alertLink = document.createElement('a');
      alertLink.href = `/greenhouses/${greenhouse.id}/operations?tab=alerts`;
      alertLink.textContent = `Current alerts: ${count}`;
      alertLine.append(alertLink);
    } else {
      alertLine.textContent = 'Current alerts: 0';
    }
    info.append(alertLine);
    const actions = document.createElement('div');
    actions.className = 'cardbottom';
    const remove = document.createElement('button');
    remove.className = 'secondary'; remove.textContent = 'Delete';
    remove.hidden = greenhouse.is_simulator;
    remove.disabled = greenhouse.is_simulator;
    remove.addEventListener('click', async () => {
      if (!confirm('Delete this greenhouse?')) return;
      try { await Agri.api('/greenhouses/' + greenhouse.id, {method:'DELETE'}); await refreshGreenhouses(); }
      catch (error) { alert(error.message); }
    });
    const open = document.createElement('a');
    open.className = 'primary action-link'; open.textContent = 'Open overview →';
    open.href = '/greenhouses/' + greenhouse.id;
    actions.append(remove,open);card.append(info,actions);list.append(card);
  }
  const add = document.createElement('article');add.className = 'card soft ghcard';
  add.innerHTML = '<div><div class="ghicon">＋</div><h3>New greenhouse</h3><p class="muted">Create another growing space and keep its data separate.</p></div>';
  const button = document.createElement('button');button.className = 'secondary';button.textContent = 'Create greenhouse';button.addEventListener('click', openCreate);
  add.append(button);list.append(add);
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  document.getElementById('greenhouse-error').textContent = '';
  try {
    await Agri.api('/greenhouses', {method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    form.reset();area.hidden=true;await refreshGreenhouses();
  } catch (error) { document.getElementById('greenhouse-error').textContent = error.message; }
});
Agri.ready.then(async user => {
  if (!user) return location.replace('/login');
  try { await refreshGreenhouses(); } catch (error) { list.textContent = error.message; }
});
