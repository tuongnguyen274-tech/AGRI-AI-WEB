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



  // Camera scan location is deliberately independent of environmental health filters.
  // The selected greenhouse layout is the sole source for zone/plot options.
  let cameraZones = [];
  const visionZone = get('vision-zone');
  const visionPlot = get('vision-plot');
  const visionLocationStatus = get('vision-location-status');

  function appendOption(select, value, name) {
    const option = document.createElement('option');
    option.value = String(value);
    option.textContent = String(name);
    select.append(option);
  }

  function refreshVisionPlots(preferred = '') {
    const zone = cameraZones.find(z => String(z.id) === visionZone.value);
    visionPlot.replaceChildren();
    appendOption(visionPlot, '', 'Unassigned — no plot');
    if (zone) {
      for (const plot of zone.plots || []) appendOption(visionPlot, plot.id, plot.name || plot.id);
    }
    visionPlot.disabled = !zone;
    if ([...visionPlot.options].some(o => o.value === preferred)) visionPlot.value = preferred;
    updateVisionLocationStatus();
  }

  function cameraLocation() {
    return {zone_id: visionZone.value || '', plot_id: visionPlot.value || ''};
  }

  function updateVisionLocationStatus() {
    const loc = cameraLocation();
    visionLocationStatus.textContent = !loc.zone_id
      ? 'Location: Unassigned (greenhouse-level image).'
      : `Location: ${visionZone.selectedOptions[0]?.textContent || loc.zone_id} / ${loc.plot_id ? visionPlot.selectedOptions[0]?.textContent : 'Unassigned plot'}.`;
  }

  async function setupVisionLocation() {
    // Keep Unassigned selected; no default zone or plot (not even zone-1/plot-1).
    const result = await Agri.api(`/greenhouses/${greenhouseId}/layout`);
    cameraZones = Array.isArray(result.zones) ? result.zones.filter(z => z && z.id) : [];
    visionZone.replaceChildren();
    appendOption(visionZone, '', 'Unassigned — no zone');
    for (const zone of cameraZones) appendOption(visionZone, zone.id, zone.name || zone.id);
    refreshVisionPlots();
    visionZone.addEventListener('change', () => refreshVisionPlots());
    visionPlot.addEventListener('change', updateVisionLocationStatus);
  }

  function selectSavedCameraLocation(zoneId, plotId) {
    // Never invent an assigned position; invalid/removed layout positions revert to unassigned.
    const target = String(zoneId || '');
    if (!target || ![...visionZone.options].some(o => o.value === target)) return;
    visionZone.value = target;
    refreshVisionPlots(String(plotId || ''));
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
        <p class="muted">Location: <strong>${safe(scan.zone_id || "Unassigned")}${scan.plot_id ? " / " + safe(scan.plot_id) : ""}</strong> · Quét lúc: ${safe(displayDate(scan.created_at))} · Tổng phát hiện: <strong>${scan.total_detections}</strong></p>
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

    await setupVisionLocation();
    await setupESP32Camera();
    setupBrowserCamera();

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
      fd.append('zone_id', cameraLocation().zone_id);
      fd.append('plot_id', cameraLocation().plot_id);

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

  function setupBrowserCamera() {
    const start = get('browser-camera-start');
    const flip = get('browser-camera-flip');
    const snap = get('browser-camera-snap');
    const stopButton = get('browser-camera-stop');
    const video = get('browser-camera-video');
    const status = get('browser-camera-status');
    if (!start || !video || !navigator.mediaDevices?.getUserMedia) {
      if (status) status.textContent = 'Live camera is unavailable in this browser or on an insecure page. Use HTTPS or localhost, or select an image below.';
      if (start) start.disabled = true;
      return;
    }

    let stream = null;
    let facingMode = 'environment';
    let busy = false;
    let starting = false;
    let sessionId = 0;
    function controls() {
      start.disabled = busy || starting || Boolean(stream);
      flip.disabled = busy || starting || !stream;
      snap.disabled = busy || starting || !stream;
      stopButton.disabled = !stream && !starting;
    }
    function stopCamera() {
      sessionId++;
      if (stream) stream.getTracks().forEach(track => track.stop());
      stream = null;
      video.pause();
      video.srcObject = null;
      video.hidden = true;
      starting = false;
      controls();
    }
    async function openCamera(mode) {
      stopCamera();
      const thisSession = ++sessionId;
      starting = true;
      controls();
      status.textContent = 'Requesting camera permission...';
      let newStream;
      try {
        newStream = await navigator.mediaDevices.getUserMedia({
          audio: false,
          video: { facingMode: { ideal: mode }, width: { ideal: 1280 }, height: { ideal: 720 } }
        });
        if (sessionId !== thisSession) {
          newStream.getTracks().forEach(track => track.stop());
          return;
        }
        stream = newStream;
        video.srcObject = stream;
        video.hidden = false;
        await video.play();
        status.textContent = 'Camera ready. Position a plant inside the frame, then take a photo.';
      } catch (err) {
        if (newStream) newStream.getTracks().forEach(track => track.stop());
        if (sessionId === thisSession) {
          stream = null;
          video.srcObject = null;
          video.hidden = true;
          status.textContent = `Unable to open camera: ${err.name === 'NotAllowedError' ? 'Permission denied. Allow camera access in browser settings.' : err.message}. You can upload a photo below.`;
        }
      } finally {
        if (sessionId === thisSession) {
          starting = false;
          controls();
        }
      }
    }
    start.addEventListener('click', () => { void openCamera(facingMode); });
    flip.addEventListener('click', () => {
      facingMode = facingMode === 'environment' ? 'user' : 'environment';
      void openCamera(facingMode);
    });
    stopButton.addEventListener('click', () => {
      stopCamera();
      status.textContent = 'Camera stopped.';
    });
    snap.addEventListener('click', async () => {
      if (!stream || busy || !video.videoWidth || !video.videoHeight) {
        status.textContent = 'Camera frame not ready yet.';
        return;
      }
      busy = true;
      controls();
      try {
        // Limit dimensions before sending to reduce mobile bandwidth and inference costs.
        const maxSide = 1280;
        const ratio = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(video.videoWidth * ratio));
        canvas.height = Math.max(1, Math.round(video.videoHeight * ratio));
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        const jpeg = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.84));
        if (!jpeg) throw new Error('Could not encode the captured frame.');
        if (jpeg.size > 10 * 1024 * 1024) throw new Error('Image is larger than 10 MB.');
        const payload = new FormData();
        payload.append('file', jpeg, 'browser-camera.jpg');
        payload.append('zone_id', cameraLocation().zone_id);
        payload.append('plot_id', cameraLocation().plot_id);
        status.textContent = 'Uploading captured photo for YOLO analysis...';
        const response = await fetch(`/api/greenhouses/${greenhouseId}/vision/analyze`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'X-Agri-Client': 'web' },
          body: payload
        });
        const result = await response.json().catch(() => ({ detail: 'Server error' }));
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Analysis failed');
        renderVisionResult(result);
        status.textContent = `Image analyzed and stored: ${result.total_detections} detections. Latest results are available to other logged-in devices for this greenhouse.`;
      } catch (err) {
        status.textContent = `Capture failed: ${err.message}`;
      } finally {
        busy = false;
        controls();
      }
    });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden && stream) {
        stopCamera();
        status.textContent = 'Camera stopped when the page was hidden. Reopen it to continue.';
      }
    });
    window.addEventListener('pagehide', stopCamera);
    controls();
  }

  async function setupESP32Camera() {
    const ip = get('cam-ip');
    if (!ip) return;
    const cap = get('cam-capture-port');
    const stream = get('cam-stream-port');
    const auto = get('cam-auto');
    const interval = get('cam-interval');
    const status = get('cam-status');
    const image = get('cam-image');
    const save = get('cam-save');
    const preview = get('cam-preview');
    const capture = get('cam-analyze');
    const hide = get('cam-hide');
    let previewTimer;
    const path = `/greenhouses/${greenhouseId}/vision/camera`;
    function stop() {
      clearInterval(previewTimer);
      previewTimer = null;
      image.hidden = true;
      image.removeAttribute('src');
    }
    async function load() {
      try {
        const config = await Agri.api(`${path}/config`);
        ip.value = config.ip || '';
        cap.value = config.capture_port;
        stream.value = config.stream_port;
        auto.checked = Boolean(config.auto_enabled);
        interval.value = config.interval_seconds;
        selectSavedCameraLocation(config.zone_id, config.plot_id);
        if (config.last_error) status.textContent = `Last camera error: ${config.last_error}`;
      } catch (e) { status.textContent = `Camera settings unavailable: ${e.message}`; }
    }
    save.addEventListener('click', async () => {
      stop();
      save.disabled = true;
      try {
        const payload = {
          ip: ip.value.trim(), capture_port: Number(cap.value), stream_port: Number(stream.value),
          auto_enabled: auto.checked, interval_seconds: Number(interval.value),
          zone_id: cameraLocation().zone_id, plot_id: cameraLocation().plot_id
        };
        await Agri.api(`${path}/config`, {method:'PUT', body: JSON.stringify(payload)});
        status.textContent = payload.ip ? 'Camera saved. Try preview or Capture & analyze.' : 'Camera IP left blank; camera disabled.';
      } catch (e) { status.textContent = `Save failed: ${e.message}`; }
      finally { save.disabled = false; }
    });
    preview.addEventListener('click', () => {
      stop();
      if (!ip.value.trim()) { status.textContent = 'Save a camera IPv4 address first.'; return; }
      image.hidden = false;
      const refresh = () => {
        if (document.hidden) return;
        image.src = `/api${path}/preview?t=${Date.now()}`;
      };
      image.onerror = () => { status.textContent = 'Preview unavailable. Check camera IP and ports, then save.'; };
      refresh();
      previewTimer = setInterval(refresh, 2500);
      status.textContent = 'Preview: one JPEG approximately every 2.5 seconds (not continuous MJPEG).';
    });
    hide.addEventListener('click', stop);
    capture.addEventListener('click', async () => {
      stop();
      capture.disabled = true;
      status.textContent = 'Capturing one image and running YOLO...';
      try {
        const selected = cameraLocation();
        const params = new URLSearchParams(selected);
        const scan = await Agri.api(`${path}/capture?${params}`, {method:'POST'});
        renderVisionResult(scan);
        status.textContent = `Captured and saved: ${scan.total_detections} detections.`;
      } catch (e) { status.textContent = `Capture failed: ${e.message}`; }
      finally { capture.disabled = false; }
    });
    window.addEventListener('pagehide', stop, {once:true});
    await load();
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
