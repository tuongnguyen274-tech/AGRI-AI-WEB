Agri.ready.then(async function startGrowth(user) {
  if (!user) {
    location.replace('/login');
    return;
  }

  const greenhouseId = location.pathname.split('/').filter(Boolean)[1];
  const greenhouseUrl = `/greenhouses/${greenhouseId}`;
  const api = (path, options) => Agri.api(`${greenhouseUrl}/growth${path}`, options);
  const get = id => document.getElementById(id);
  const message = text => { get('growth-message').textContent = text; };
  const dateToday = () => {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Ho_Chi_Minh',
      year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(new Date());
    const dateParts = Object.fromEntries(parts.map(part => [part.type, part.value]));
    return `${dateParts.year}-${dateParts.month}-${dateParts.day}`;
  };

  let batches = [];
  let plots = [];

  get('overview-link').href = greenhouseUrl;
  for (const [formId, field] of [
    ['batch-form', 'planted_on'],
    ['checkin-form', 'checked_on'],
    ['note-form', 'occurred_on']
  ]) {
    get(formId).elements[field].value = dateToday();
  }

  function addOption(select, value, label) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    select.append(option);
  }

  function selectedBatch() {
    return batches.find(batch => String(batch.id) === get('batch-picker').value);
  }

  function updatePlotOptions() {
    const select = get('batch-plot');
    select.replaceChildren();
    addOption(select, '', 'All plots');
    for (const plot of plots) {
      if (String(plot.zone_id) === get('batch-zone').value) {
        addOption(select, plot.id, plot.name);
      }
    }
  }

  function showRecords(elementId, records, formatRow, emptyText) {
    const target = get(elementId);
    target.replaceChildren();
    if (!records.length) {
      target.textContent = emptyText;
      return;
    }
    for (const record of records) {
      const row = document.createElement('p');
      row.textContent = formatRow(record);
      target.append(row);
    }
  }

  async function loadRecords() {
    const batch = selectedBatch();
    if (!batch) {
      get('checkin-list').textContent = 'Select a crop.';
      get('note-list').textContent = 'Select a crop.';
      return;
    }

    get('batch-stage').value = batch.stage;
    const records = await api(`/batches/${batch.id}/records`);
    showRecords('checkin-list', records.checkins, item => {
      const height = item.height_cm == null ? '—' : `${item.height_cm} cm`;
      const health = item.health_score == null ? '—' : `${item.health_score}/5`;
      return `${item.checked_on} · Height: ${height} · Condition: ${health}`;
    }, 'No weekly checks yet.');
    showRecords('note-list', records.notes, item =>
      `${item.occurred_on} · ${item.category}: ${item.text}`,
      'No notes yet.');
  }

  async function loadBatches(selectId = null) {
    const previous = selectId || get('batch-picker').value;
    batches = (await api('/batches')).batches;
    const select = get('batch-picker');
    select.replaceChildren();
    addOption(select, '', 'Select crop');
    for (const batch of batches) {
      addOption(select, batch.id, `${batch.crop} · ${batch.planted_on}`);
    }
    if (batches.some(batch => String(batch.id) === String(previous))) {
      select.value = String(previous);
    } else if (batches.length) {
      select.value = String(batches[0].id);
    }
    await loadRecords();
  }

  async function save(action, successText) {
    try {
      await action();
      message(successText);
    } catch (error) {
      message(error.message);
    }
  }

  get('batch-zone').addEventListener('change', updatePlotOptions);
  get('batch-picker').addEventListener('change', () =>
    loadRecords().catch(error => message(error.message)));

  get('batch-form').addEventListener('submit', event => {
    event.preventDefault();
    save(async () => {
      const values = Object.fromEntries(new FormData(event.currentTarget));
      const batch = await api('/batches', {
        method: 'POST', body: JSON.stringify(values)
      });
      await loadBatches(batch.id);
    }, 'Crop added.');
  });

  get('stage-save').addEventListener('click', () => {
    const batch = selectedBatch();
    if (!batch) return message('Choose a crop first.');
    save(async () => {
      await api(`/batches/${batch.id}`, {
        method: 'PATCH', body: JSON.stringify({ stage: get('batch-stage').value })
      });
      await loadBatches(batch.id);
    }, 'Growth stage saved.');
  });

  get('batch-delete').addEventListener('click', async () => {
    const batch = selectedBatch();
    if (!batch) return message('Choose a crop first.');

    const confirmation = window.confirm(
      `Delete ${batch.crop}? All weekly checks and notes for this crop will also be deleted. This cannot be undone.`
    );
    if (!confirmation) return;

    const button = get('batch-delete');
    button.disabled = true;
    try {
      await api(`/batches/${batch.id}`, { method: 'DELETE' });
      get('batch-picker').value = '';
      await loadBatches();
      message('Crop deleted.');
    } catch (error) {
      message(error.message);
    } finally {
      button.disabled = false;
    }
  });

  get('checkin-form').addEventListener('submit', event => {
    event.preventDefault();
    const batch = selectedBatch();
    if (!batch) return message('Choose a crop first.');
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    if (!fields.height_cm && !fields.health_score) {
      return message('Enter plant height or condition.');
    }
    const values = {
      checked_on: fields.checked_on,
      sample_count: 3,
      height_cm: fields.height_cm ? Number(fields.height_cm) : null,
      health_score: fields.health_score ? Number(fields.health_score) : null
    };
    save(async () => {
      await api(`/batches/${batch.id}/checkins`, {
        method: 'POST', body: JSON.stringify(values)
      });
      await loadRecords();
    }, 'Plant check saved.');
  });

  get('note-form').addEventListener('submit', event => {
    event.preventDefault();
    const batch = selectedBatch();
    if (!batch) return message('Choose a crop first.');
    const form = event.currentTarget;
    save(async () => {
      await api(`/batches/${batch.id}/notes`, {
        method: 'POST', body: JSON.stringify(Object.fromEntries(new FormData(form)))
      });
      form.elements.text.value = '';
      await loadRecords();
    }, 'Note saved.');
  });

  try {
    const greenhouse = (await Agri.api(greenhouseUrl)).greenhouse;
    get('greenhouse-context').textContent = greenhouse.name;
    const mode = greenhouse.is_simulator ? 'dummy' : 'real';
    const scopes = await Agri.api(`${greenhouseUrl}/analytics/scopes?mode=${mode}`);
    plots = scopes.plots || [];
    for (const zone of scopes.zones || []) {
      addOption(get('batch-zone'), zone.id, zone.name);
    }
    updatePlotOptions();
    await loadBatches();
  } catch (error) {
    message(error.message);
  }
});
