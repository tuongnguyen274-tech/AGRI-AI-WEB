/*
 * Live Edge AI Webcam Stream UI (WebSocket Outbound Push -> MJPEG Relay)
 * Renders live YOLOv8 annotated stream + Edge telemetry (FPS, latency, leaf counts)
 * on the Monitoring -> Plant vision page.
 */

Agri.ready.then(async function startEdgeVisionUi(user) {
  if (!user) return;
  const card = document.getElementById('edge-ai-stream-card');
  if (!card) return;

  const greenhouseId = Number(location.pathname.split('/').filter(Boolean)[1]);
  if (!greenhouseId) return;

  const get = id => document.getElementById(id);
  const escape = Agri.escape;

  let streamOpen = false;
  let autoAttachedOnce = false;

  function openLiveStream() {
    const img = get('edge-ai-live-img');
    if (!img) return;
    streamOpen = true;
    img.hidden = false;
    img.src = `/api/greenhouses/${greenhouseId}/edge-vision/stream?t=${Date.now()}`;
    const btn = get('edge-ai-btn-toggle');
    if (btn) btn.textContent = '⏹ Pause Live Stream';
  }

  function closeLiveStream() {
    const img = get('edge-ai-live-img');
    if (!img) return;
    streamOpen = false;
    img.hidden = true;
    img.removeAttribute('src');
    const btn = get('edge-ai-btn-toggle');
    if (btn) btn.textContent = '▶ View Live Stream';
  }

  async function pollEdgeStatus() {
    if (document.hidden) return;
    try {
      const st = await Agri.api(`/greenhouses/${greenhouseId}/edge-vision/status`);
      const badge = get('edge-ai-online-badge');
      const kpis = get('edge-ai-kpis');
      const findingsBox = get('edge-ai-findings');
      const snapBtn = get('edge-ai-btn-snapshot');

      if (st.online) {
        badge.textContent = `🟢 EDGE ONLINE · ${st.device_id || 'EDGE-NODE'}`;
        badge.style.background = '#dff7c8';
        badge.style.color = '#245805';
        if (snapBtn) snapBtn.disabled = false;

        // Auto-open the MJPEG stream the very first time an active Edge Node is detected!
        if (!autoAttachedOnce && !streamOpen) {
          autoAttachedOnce = true;
          openLiveStream();
        }
      } else {
        badge.textContent = st.frame_seq > 0
          ? `⚪ EDGE DISCONNECTED (${st.device_id || 'EDGE'})`
          : '⚪ Edge Offline';
        badge.style.background = '#eef1eb';
        badge.style.color = '#56694a';
        if (snapBtn) snapBtn.disabled = st.frame_seq === 0;
      }

      const counts = st.summary_counts || {};
      const abnormal = Number(counts.abnormal_leaf || 0);
      const healthy = Number(counts.healthy_leaf || counts.normal_leaf || Math.max(0, st.total_detections - abnormal));

      if (kpis) {
        kpis.innerHTML = `
          <div class="ai-kpi-box"><small>Stream Rate</small><strong>${st.fps.toFixed(1)} FPS</strong></div>
          <div class="ai-kpi-box"><small>YOLOv8 Latency</small><strong>${st.inference_ms.toFixed(0)} ms</strong></div>
          <div class="ai-kpi-box"><small>Detections</small><strong>${st.total_detections}</strong></div>
          <div class="ai-kpi-box" style="${abnormal > 0 ? 'border-color:#e56b3e;background:#fff5f0' : ''}">
            <small>Abnormal Leaves</small>
            <strong style="color:${abnormal > 0 ? '#bd2d08' : '#264017'}">${abnormal} ${abnormal > 0 ? '⚠️' : '✓'}</strong>
          </div>
        `;
      }

      if (findingsBox) {
        if (!st.findings || !st.findings.length) {
          findingsBox.innerHTML = st.online
            ? '<span class="muted">Streaming live — no leaves detected in frame.</span>'
            : '';
        } else {
          findingsBox.innerHTML = st.findings.slice(0, 8).map(f => {
            const isAbn = f.label === 'abnormal_leaf';
            const chipClass = isAbn ? 'warn-sim' : 'ai-updated';
            return `<span class="ai-chip ${chipClass}" style="margin-right:6px;margin-bottom:4px;padding:4px 9px;border:1px solid #cddbbd">${isAbn ? '⚠️' : '🌿'} ${escape(f.label)} · ${(Number(f.confidence) * 100).toFixed(0)}%</span>`;
          }).join('');
        }
      }
    } catch {
      // Keep UI quiet on transient network hiccups
    }
  }

  get('edge-ai-btn-toggle')?.addEventListener('click', () => {
    if (streamOpen) closeLiveStream();
    else openLiveStream();
  });

  get('edge-ai-btn-snapshot')?.addEventListener('click', async () => {
    const btn = get('edge-ai-btn-snapshot');
    const msg = get('edge-ai-msg');
    if (btn) btn.disabled = true;
    if (msg) msg.textContent = 'Saving snapshot…';
    try {
      const scan = await Agri.api(`/greenhouses/${greenhouseId}/edge-vision/snapshot`, {
        method: 'POST'
      });
      if (msg) {
        msg.textContent = `✓ Saved scan #${scan.id} (${scan.total_detections} detections).`;
      }
    } catch (err) {
      if (msg) msg.textContent = `✗ Snapshot failed: ${err.message}`;
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  get('edge-ai-live-img')?.addEventListener('error', () => {
    const msg = get('edge-ai-msg');
    if (msg && streamOpen) {
      msg.textContent = 'Waiting for Edge stream…';
    }
  });

  await pollEdgeStatus();
  setInterval(pollEdgeStatus, 1500);
});
