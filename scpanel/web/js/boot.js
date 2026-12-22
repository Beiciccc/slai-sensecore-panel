/* Runs before the first paint, so that the page never shows in the wrong theme: the served one, or the system's. A classic
 * script, because modules wait for the whole document. core/theme.js takes over from here. */
(function () {
  var root = document.documentElement, t = root.getAttribute('data-theme');
  if (t !== 'light' && t !== 'dark') {
    try { t = (JSON.parse(localStorage.getItem('scpanel.ui') || '{}') || {}).theme; } catch (e) { t = null; }
  }
  if (t !== 'light' && t !== 'dark') t = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  else root.setAttribute('data-chosen', t);
  root.setAttribute('data-theme', t);
}());
