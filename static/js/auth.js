// Reused by login.html and register.html.
const form = document.getElementById('auth-form');
form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = form.querySelector('[type=submit]');
  const message = document.getElementById('form-message');
  button.disabled = true;
  message.textContent = '';
  try {
    await Agri.api('/auth/' + form.dataset.mode, {
      method: 'POST', body: JSON.stringify(Object.fromEntries(new FormData(form)))
    });
    location.assign('/');
  } catch (error) {
    message.textContent = error.message;
    message.className = 'error';
  } finally { button.disabled = false; }
});
