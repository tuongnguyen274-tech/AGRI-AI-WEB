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
    if (btn) btn.textContent = '⏹ Tạm dừng xem Live Stream';
  }

  function closeLiveStream() {
    const img = get('edge-ai-live-img');
    if (!img) return;
    streamOpen = false;
    img.hidden = true;
    img.removeAttribute('src');
    const btn = get('edge-ai-btn-toggle');
    if (btn) btn.textContent = '▶ Xem Live Stream Detection';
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
          ? `⚪ EDGE TẠM NGẮT (${st.device_id || 'EDGE'})`
          : '⚪ Đang chờ Laptop Edge / Raspberry Pi kết nối...';
        badge.style.background = '#eef1eb';
        badge.style.color = '#56694a';
        if (snapBtn) snapBtn.disabled = st.frame_seq === 0;
      }

      const counts = st.summary_counts || {};
      const abnormal = Number(counts.abnormal_leaf || 0);
      const healthy = Number(counts.healthy_leaf || counts.normal_leaf || Math.max(0, st.total_detections - abnormal));

      if (kpis) {
        kpis.innerHTML = `
          <div class="ai-kpi-box"><small>Tốc độ Stream</small><strong>${st.fps.toFixed(1)} FPS</strong></div>
          <div class="ai-kpi-box"><small>Độ trễ YOLOv8</small><strong>${st.inference_ms.toFixed(0)} ms</strong></div>
          <div class="ai-kpi-box"><small>Tổng phát hiện</small><strong>${st.total_detections}</strong></div>
          <div class="ai-kpi-box" style="${abnormal > 0 ? 'border-color:#e56b3e;background:#fff5f0' : ''}">
            <small>Lá bất thường</small>
            <strong style="color:${abnormal > 0 ? '#bd2d08' : '#264017'}">${abnormal} ${abnormal > 0 ? '⚠️' : '✓'}</strong>
          </div>
        `;
      }

      if (findingsBox) {
        if (!st.findings || !st.findings.length) {
          findingsBox.innerHTML = st.online
            ? '<span class="muted">Đang stream trực tiếp — hiện chưa phát hiện đối tượng lá trong khung hình.</span>'
            : `<span class="muted">Chạy <code>python edge_node/edge_cam_worker.py --server ws://&lt;IP_WEB&gt;:8000 --greenhouse-id ${greenhouseId}</code> trên Laptop Edge để phát hình.</span>`;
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
    if (msg) msg.textContent = 'Đang lưu khung hình Edge đã detect vào hồ sơ Vision & AI...';
    try {
      const scan = await Agri.api(`/greenhouses/${greenhouseId}/edge-vision/snapshot`, {
        method: 'POST'
      });
      if (msg) {
        msg.textContent = `✓ Đã lưu bản quét #${scan.id} (${scan.total_detections} phát hiện) vào Database! Bạn có thể sang tab Farming Assistant hỏi AI ngay.`;
      }
    } catch (err) {
      if (msg) msg.textContent = `✗ Không thể chụp lưu: ${err.message}`;
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  get('edge-ai-live-img')?.addEventListener('error', () => {
    const msg = get('edge-ai-msg');
    if (msg && streamOpen) {
      msg.textContent = 'Chưa có luồng hình ảnh từ Laptop Edge AI. Khi Laptop Edge bắt đầu chạy, luồng sẽ tự hiển thị.';
    }
  });

  await pollEdgeStatus();
  setInterval(pollEdgeStatus, 1500);
});
