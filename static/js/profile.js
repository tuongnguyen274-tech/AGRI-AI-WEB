// Profile: page text is in profile.html.
Agri.ready.then(user => {
  if (!user) return location.replace('/login');
  document.getElementById('profile-name').textContent = user.name;
  document.getElementById('profile-email').textContent = user.email;
});
