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
  } catch (error) {
    document.getElementById('page-error').textContent = error.message;
  }
});
