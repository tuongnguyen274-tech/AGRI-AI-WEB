/*
 * AGRI-AI Shared Website Helpers
 * -------------------------------
 * Loaded on every page BEFORE that page's own JavaScript.
 * - Agri.api(...) makes requests to the FastAPI backend.
 * - Agri.escape(...) makes text safe to insert into HTML.
 * - Agri.ready waits until login status and the header are ready.
 *
 * To change the main navigation labels, edit the HTML in buildHeader().
 */

window.Agri = {
  user: null,

  async api(path, options = {}) {
    const response = await fetch('/api' + path, {
      credentials: 'same-origin',
      ...options,
      headers: {
        'Content-Type': 'application/json',
        'X-Agri-Client': 'web',
        ...(options.headers || {})
      }
    });

    let data;
    try {
      data = await response.json();
    } catch {
      data = { detail: 'Server unavailable' };
    }

    if (!response.ok) {
      const message = typeof data.detail === 'string'
        ? data.detail : 'Request failed';
      throw new Error(message);
    }

    return data;
  },

  // Always escape user-controlled text before including it in innerHTML.
  escape(value) {
    const replacements = {
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;'
    };
    return String(value ?? '').replace(/[&<>"']/g, character => replacements[character]);
  }
};

function buildHeader(user) {
  const header = document.getElementById('site-header');
  if (!header) return;

  // The top navigation is shared by all webpages.
  const accountLinks = user
    ? `
      <span class="welcome">Hi, ${Agri.escape(user.name)}</span>
      <a id="notification-bell" class="textbtn" href="/greenhouses" title="Unread notifications">🔔 <span id="global-unread-count">0</span></a>
      <a class="avatar action-link" href="/profile" aria-label="My profile">
        ${Agri.escape(user.name.slice(0, 2).toUpperCase())}
      </a>
      <button class="textbtn" id="logout">Log out</button>
    `
    : `
      <a class="textbtn" href="/login">Log in</a>
      <a class="primary action-link" href="/register">Sign up</a>
    `;

  header.innerHTML = `
    <header class="nav">
      <div class="shell navinner">
        <a class="brand" href="/">
          <span class="logo">🌱</span>
          <span>AGRI-AI<small>GROW INTELLIGENTLY</small></span>
        </a>
        <nav class="links" aria-label="Main navigation">
          <a class="textbtn hide-mobile" href="/">My applications</a>
          <a class="textbtn hide-mobile" href="/help">Help & resources</a>
          ${accountLinks}
        </nav>
      </div>
    </header>
  `;

  const logoutButton = document.getElementById('logout');
  if (logoutButton) {
    logoutButton.addEventListener('click', async () => {
      try {
        await Agri.api('/auth/logout', { method: 'POST' });
        window.location.assign('/');
      } catch (error) {
        alert(error.message);
      }
    });
  }
}

Agri.ready = (async function initializeWebsite() {
  try {
    Agri.user = (await Agri.api('/auth/me')).user;
  } catch {
    Agri.user = null;
  }

  buildHeader(Agri.user);

  const startButton = document.getElementById('get-started');
  if (startButton && Agri.user) startButton.href = '/greenhouses';

  return Agri.user;
})();

// Notification count uses an authenticated, cross-greenhouse owner-scoped API.
Agri.ready.then(user => {
  if (!user) return;
  const counter=document.getElementById('global-unread-count');
  if (!counter) return;
  const greenhouse=location.pathname.match(/^\/greenhouses\/(\d+)/);
  if (greenhouse)document.getElementById('notification-bell').href=`/greenhouses/${greenhouse[1]}/operations?tab=alerts`;
  async function update(){
    try{const data=await Agri.api('/notifications/summary');counter.textContent=data.unread;}
    catch(e){console.warn('Notification count unavailable:',e.message);}
  }
  update();
  const timer=setInterval(()=>{if(!document.hidden)update();},15000);
  addEventListener('pagehide',()=>clearInterval(timer),{once:true});
});


// One navigation definition for the whole greenhouse workspace.
// Edit these labels to rename a section across every page.
const GREENHOUSE_SECTIONS = [
  ['Overview', ''],
  ['Monitoring', '/monitoring'],
  ['Growth', '/growth-simulation'],
  ['Operations', '/operations'],
  ['Settings', '/settings']
];

const GREENHOUSE_SUBSECTIONS = {
  growth: [
    ['Growth tracker', '/growth-simulation'],
    ['Farming assistant', '/ai-assistant']
  ],
  operations: [
    ['Device control', '/operations?tab=devices'],
    ['Alerts', '/operations?tab=alerts']
  ]
};

function sectionForPath(path) {
  if (['/plant-health', '/sensor-analytics', '/monitoring'].includes(path)) return 'monitoring';
  if (['/growth-simulation', '/ai-assistant'].includes(path)) return 'growth';
  if (['/operations', '/device-control', '/alerts', '/mqtt-debug'].includes(path)) return 'operations';
  if (path === '/settings') return 'settings';
  return 'overview';
}

function makeNavigationLink(label, href, selected) {
  const link = document.createElement('a');
  link.href = href;
  link.textContent = label;
  if (selected) {
    link.classList.add('active');
    link.setAttribute('aria-current', 'page');
  }
  return link;
}

Agri.renderGreenhouseNavigation = function renderGreenhouseNavigation() {
  const match = window.location.pathname.match(/^\/greenhouses\/(\d+)(\/[^/]*)?$/);
  if (!match) return;

  const greenhouseId = match[1];
  const suffix = match[2] || '';
  const base = `/greenhouses/${greenhouseId}`;
  const section = sectionForPath(suffix);
  const nav = document.querySelector('.analytics-nav');
  if (!nav) return;

  nav.replaceChildren();
  for (const [label, path] of GREENHOUSE_SECTIONS) {
    const active = sectionForPath(path) === section;
    nav.append(makeNavigationLink(label, base + path, active));
  }

  // Subtabs appear only where the features are closely related.
  const existing = document.getElementById('greenhouse-subnav');
  if (existing) existing.remove();
  const subpages = GREENHOUSE_SUBSECTIONS[section];
  if (!subpages) return;

  const subnav = document.createElement('nav');
  subnav.id = 'greenhouse-subnav';
  subnav.className = 'greenhouse-subnav';
  subnav.setAttribute('aria-label', `${section} tools`);
  for (const [label, path] of subpages) {
    const selectedTab = new URLSearchParams(window.location.search).get('tab') || 'devices';
    const legacyTabs = {
      '/device-control': 'devices',
      '/alerts': 'alerts',
      '/mqtt-debug': 'alerts'
    };
    const currentTab = legacyTabs[suffix] || selectedTab;
    const isActive = section === 'operations'
      ? path.endsWith(`tab=${currentTab}`)
      : path === suffix;
    subnav.append(makeNavigationLink(label, base + path, isActive));
  }
  nav.after(subnav);
};

Agri.ready.then(user => {
  if (user) Agri.renderGreenhouseNavigation();
});
