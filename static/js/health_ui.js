// Environmental plant-health monitoring.
// No image diagnosis is claimed when a camera/AI model is not connected.
Agri.ready.then(startPlantHealth);

async function startPlantHealth(user) {
  if (!user) {
    window.location.replace('/login');
    return;
  }

  const greenhouseId = window.location.pathname.split('/')[2];
  const get = id => document.getElementById(id);
  const safe = Agri.escape;

  get('overview-link').href = `/greenhouses/${greenhouseId}`;

  function showError(message) {
    get('health-error').textContent = message;
  }

  function showEmpty(message) {
    return `<p class="muted">${safe(message)}</p>`;
  }

  function displayDate(value) {
    if (!value) return 'Unknown time';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'Unknown time' : date.toLocaleString();
  }

  let latestHealth = null;
  const healthFilters = { severity: '', zone: '', plot: '' };

  function showSelectedReadings(data) {
    const filtered = data.readings.filter(reading => {
      const status = reading.classification || 'unknown';
      if (healthFilters.severity && status !== healthFilters.severity) return false;
      if (healthFilters.zone && String(reading.zone_id) !== healthFilters.zone) return false;
      if (healthFilters.plot && String(reading.plot_id) !== healthFilters.plot) return false;
      return true;
    });
    get('health-details').innerHTML = filtered.length
      ? filtered.map(renderSensor).join('')
      : showEmpty('No sensor conditions match these filters.');
  }

  function syncFilterOptions(elementId, values, label) {
    const picker = get(elementId);
    const previous = picker.value;
    picker.replaceChildren();
    const all = document.createElement('option');
    all.value = '';
    all.textContent = `All ${label}`;
    picker.append(all);
    for (const value of [...new Set(values.filter(Boolean))].sort()) {
      const option = document.createElement('option');
      option.value = String(value);
      option.textContent = String(value);
      picker.append(option);
    }
    if ([...picker.options].some(option => option.value === previous)) picker.value = previous;
  }

  function updateFilterOptions(data) {
    syncFilterOptions('health-zone-filter', data.readings.map(r => r.zone_id), 'zones');
    syncFilterOptions('health-plot-filter', data.readings
      .filter(r => !healthFilters.zone || String(r.zone_id) === healthFilters.zone)
      .map(r => r.plot_id), 'plots');
    healthFilters.zone = get('health-zone-filter').value;
    healthFilters.plot = get('health-plot-filter').value;
  }

  for (const [elementId, filter] of [
    ['health-severity-filter', 'severity'],
    ['health-zone-filter', 'zone'],
    ['health-plot-filter', 'plot']
  ]) {
    get(elementId).addEventListener('change', event => {
      healthFilters[filter] = event.target.value;
      if (latestHealth) {
        updateFilterOptions(latestHealth);
        showSelectedReadings(latestHealth);
      }
    });
  }

  function renderSensor(reading) {
    const value = reading.value == null
      ? '—'
      : `${reading.value} ${reading.unit || ''}`.trim();

    const metric = String(reading.metric || 'sensor').replaceAll('_', ' ');
    const status = String(reading.classification || 'unknown');
    const reason = reading.reason || 'No classification available';

    const suggestion = reading.recommendation
      ? `<span class="condition-advice">${safe(reading.recommendation)}</span>`
      : '';

    return `
      <article class="condition-row severity-${safe(status)}">
        <div class="condition-main">
          <strong>${safe(metric)}</strong>
          <span class="condition-value">${safe(value)}</span>
          <span class="condition-status">${safe(status.toUpperCase())}</span>
        </div>
        <div class="condition-meta">${safe(reading.zone_id || 'Greenhouse')} / ${safe(reading.plot_id || '—')} · ${safe(reading.status || 'unknown')}</div>
        ${(status === 'warning' || status === 'critical' || status === 'unknown') && reason
          ? `<div class="condition-reason">${safe(reason)}</div>` : ''}
        ${status === 'warning' || status === 'critical' ? suggestion : ''}
      </article>
    `;
  }



  function renderVisionResult(scan) {
    const container = get('vision-result');
    if (!container) return;
    if (!scan) {
      container.innerHTML = '<p class="muted">Chưa có ảnh nào được phân tích cho nhà kính này.</p>';
      return;
    }
    const counts = Object.entries(scan.summary_counts || {})
      .map(([label, qty]) => `<span class="chip">${safe(label)}: ${qty}</span>`)
      .join('') || '<span class="muted">Không phát hiện đối tượng nào</span>';

    const summaryText = Object.entries(scan.summary_counts || {})
      .map(([label, qty]) => `${label} (${qty})`)
      .join(', ') || 'không phát hiện bất thường';

    const askHref = `/greenhouses/${greenhouseId}/ai-assistant?` + new URLSearchParams({
      scope: scan.plot_id ? 'plot' : (scan.zone_id ? 'zone' : 'greenhouse'),
      zone_id: scan.zone_id || '',
      plot_id: scan.plot_id || '',
      prompt: `Phân tích kết quả quét ảnh YOLOv8 mới nhất (${summaryText}) kết hợp với cảm biến hiện tại và đề xuất hướng xử lý.`
    }).toString();

    container.innerHTML = `
      <div style="margin-top:12px">
        <div style="margin-bottom:8px">${counts}</div>
        <p class="muted">Quét lúc: ${safe(displayDate(scan.created_at))} · Tổng phát hiện: <strong>${scan.total_detections}</strong></p>
        ${scan.annotated_image_data_url
          ? `<img src="${scan.annotated_image_data_url}" alt="YOLOv8 detection" style="max-width:100%;max-height:420px;border-radius:12px;border:1px solid #d9e7d0;display:block;margin:10px 0">`
          : ''}
        <a class="primary action-link" href="${askHref}">✨ Hỏi AI phân tích ảnh này</a>
      </div>
    `;
  }

  async function setupPlantVision() {
    const panel = get('plant-vision-panel');
    const form = get('vision-upload-form');
    const fileInput = get('vision-file');
    const submitBtn = get('vision-submit');
    const statusEl = get('vision-status');
    if (!panel || !form) return;

    try {
      const data = await Agri.api(`/greenhouses/${greenhouseId}/vision/latest`);
      if (data.service_status === 'ok') {
        panel.innerHTML = '<p><strong>YOLOv8 Vision:</strong> <span class="badge">Sẵn sàng (best.pt đã nạp)</span></p>';
      } else if (data.service_status === 'missing_model') {
        panel.innerHTML = '<p><strong>YOLOv8 Vision:</strong> Chưa tìm thấy <code>vision_service/models/best.pt</code>.</p>';
      } else {
        panel.innerHTML = '<p class="muted"><strong>YOLOv8 Vision:</strong> Offline (hãy chạy kèm <code>-f compose.vision.yml</code>).</p>';
      }
      renderVisionResult(data.latest);
    } catch (err) {
      panel.innerHTML = `<p class="muted">Không tải được trạng thái Vision: ${safe(err.message)}</p>`;
    }

    const fileNameEl = get('vision-file-name');
    fileInput.addEventListener('change', () => {
      const f = fileInput.files?.[0];
      if (fileNameEl) fileNameEl.textContent = f ? f.name : 'Chưa chọn tệp (JPG, PNG, WEBP)';
    });

    form.addEventListener('submit', async event => {
      event.preventDefault();
      const file = fileInput.files?.[0];
      if (!file) return;

      const fd = new FormData();
      fd.append('file', file);
      fd.append('zone_id', healthFilters.zone || '');
      fd.append('plot_id', healthFilters.plot || '');

      submitBtn.disabled = true;
      statusEl.textContent = 'Đang chạy nhận diện YOLOv8...';
      try {
        const response = await fetch(`/api/greenhouses/${greenhouseId}/vision/analyze`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'X-Agri-Client': 'web' },
          body: fd
        });
        const payload = await response.json().catch(() => ({ detail: 'Server error' }));
        if (!response.ok) throw new Error(payload.detail || 'Phân tích ảnh thất bại');
        renderVisionResult(payload);
        statusEl.textContent = `Hoàn tất: phát hiện ${payload.total_detections} đối tượng.`;
        fileInput.value = '';
      } catch (err) {
        statusEl.textContent = `Lỗi: ${err.message}`;
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  function renderHealth(data) {
    get('overall-status').textContent = `Environmental status: ${data.overall.toUpperCase()}`;
    latestHealth = data;
    updateFilterOptions(data);
    showSelectedReadings(data);

  }

  let updating = false;
  async function refreshHealth() {
    if (updating || document.hidden) return;
    updating = true;
    try {
      const data = await Agri.api(`/greenhouses/${greenhouseId}/health-v11`);
      renderHealth(data);
      showError('');
    } catch (error) {
      showError(error.message);
    } finally {
      updating = false;
    }
  }

  try {
    const response = await Agri.api(`/greenhouses/${greenhouseId}`);
    const greenhouse = response.greenhouse;
    get('greenhouse-context').textContent =
      `${greenhouse.name} · ${greenhouse.is_simulator ? 'Simulator readings' : 'Real devices'}`;
    await refreshHealth();
    await setupPlantVision();
  } catch (error) {
    showError(error.message);
    get('overall-status').textContent = 'Greenhouse unavailable';
    return;
  }

  const timer = window.setInterval(refreshHealth, 5000);
  window.addEventListener('pagehide', () => window.clearInterval(timer), { once: true });
}
