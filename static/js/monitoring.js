// The two related monitoring features share one page.
// Switching tabs never reloads the browser or changes sensor data.

function showMonitoringTab(tab) {
  const activeTab = tab === 'charts' ? 'charts' : 'health';
  for (const panel of document.querySelectorAll('[data-monitor-panel]')) {
    panel.hidden = panel.dataset.monitorPanel !== activeTab;
  }
  for (const button of document.querySelectorAll('[data-monitor-tab]')) {
    const selected = button.dataset.monitorTab === activeTab;
    button.classList.toggle('active', selected);
    button.setAttribute('aria-selected', String(selected));
  }
  const url = new URL(window.location.href);
  url.searchParams.set('view', activeTab);
  history.replaceState(null, '', url);
}

for (const button of document.querySelectorAll('[data-monitor-tab]')) {
  button.addEventListener('click', () => showMonitoringTab(button.dataset.monitorTab));
}
const initialTab = new URLSearchParams(window.location.search).get('view');
showMonitoringTab(initialTab);
