Agri.ready.then(async function loadGreenhouseSettings(user) {
  if (!user) {
    window.location.replace('/login');
    return;
  }

  const greenhouseId = window.location.pathname.split('/')[2];
  document.getElementById('overview-link').href = `/greenhouses/${greenhouseId}`;

  try {
    const result = await Agri.api(`/greenhouses/${greenhouseId}`);
    const greenhouse = result.greenhouse;
    document.getElementById('greenhouse-context').textContent = greenhouse.name;
    document.getElementById('source-indicator').textContent =
      greenhouse.is_simulator ? 'SIMULATOR' : 'REAL';
    const freshnessPanel = document.getElementById('real-freshness-panel');
    if (freshnessPanel && !greenhouse.is_simulator) {
      freshnessPanel.hidden = false;
      const input = document.getElementById('real-freshness-seconds');
      const msg = document.getElementById('real-freshness-status');
      const btn = document.getElementById('real-freshness-save');
      try {
        const settings = await Agri.api(`/greenhouses/${greenhouseId}/telemetry/freshness`);
        input.value = settings.freshness_seconds;
        msg.textContent = `Currently ${settings.freshness_seconds} seconds (30–6300 allowed).`;
      } catch (error) { msg.textContent = error.message; }
      btn.addEventListener('click', async () => {
        const seconds = Number(input.value);
        if (!Number.isInteger(seconds) || seconds < 30 || seconds > 6300) {
          msg.textContent = 'Enter a whole number from 30 to 6300 seconds.';
          return;
        }
        btn.disabled = true;
        msg.textContent = 'Saving...';
        try {
          const saved = await Agri.api(`/greenhouses/${greenhouseId}/telemetry/freshness`, {
            method: 'PUT', body: JSON.stringify({freshness_seconds: seconds})
          });
          msg.textContent = `Saved: ${saved.freshness_seconds} seconds. Overview will use this on its next refresh.`;
        } catch (error) { msg.textContent = error.message; }
        finally { btn.disabled = false; }
      });
    }
  } catch (error) {
    document.getElementById('page-error').textContent = error.message;
  }
});
