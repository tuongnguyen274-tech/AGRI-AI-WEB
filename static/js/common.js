// Shared utilities for all AGRI-AI webpages.
// Page text and layout belong in the corresponding .html file.
window.Agri = {
  async api(path, options = {}) {
    const response = await fetch('/api' + path, {
      credentials: 'same-origin', ...options,
      headers: {'Content-Type':'application/json','X-Agri-Client':'web',...(options.headers || {})}
    });
    let data;
    try { data = await response.json(); }
    catch { data = {detail: 'Server unavailable'}; }
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed');
    return data;
  },
  user: null,
  escape(value) {
    return String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  },
};
Agri.ready = (async () => {
  try { Agri.user = (await Agri.api('/auth/me')).user; } catch { Agri.user = null; }
  const header = document.getElementById('site-header');
  if (header) {
    // Only the user-specific header needs JavaScript; actual page content is HTML.
    const user = Agri.user;
    header.innerHTML = `<header class="nav"><div class="shell navinner">
      <a class="brand" href="/"><span class="logo">🌱</span><span>AGRI-AI<small>GROW INTELLIGENTLY</small></span></a>
      <nav class="links" aria-label="Main navigation">
        <a class="textbtn hide-mobile" href="/">My applications</a>
        <a class="textbtn hide-mobile" href="/help">Help & resources</a>
        ${user ? `<span class="welcome">Hi, ${Agri.escape(user.name)}</span><a class="avatar action-link" href="/profile" aria-label="My profile">${Agri.escape(user.name.slice(0,2).toUpperCase())}</a><button class="textbtn" id="logout">Log out</button>` : `<a class="textbtn" href="/login">Log in</a><a class="primary action-link" href="/register">Sign up</a>`}
      </nav></div></header>`;
    const logout = document.getElementById('logout');
    if (logout) logout.addEventListener('click', async () => {
      try { await Agri.api('/auth/logout', {method: 'POST'}); location.assign('/'); }
      catch (error) { alert(error.message); }
    });
  }
  const start = document.getElementById('get-started');
  if (start && Agri.user) start.href = '/greenhouses';
  return Agri.user;
})();
