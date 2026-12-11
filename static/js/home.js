// Homepage: edit wording/layout in static/index.html.
Agri.ready.then(user => {
  if (!user) return;
  const heading = document.getElementById('welcome-heading');
  heading.replaceChildren(document.createTextNode('Welcome back, ' + user.name.split(' ')[0] + '.'));
  heading.appendChild(document.createElement('br'));
  heading.appendChild(document.createTextNode("Let's grow something great."));
  document.getElementById('open-app').href = '/greenhouses';
});
