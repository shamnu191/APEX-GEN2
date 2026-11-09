(() => {
  const wrap = document.getElementById('apexQuickShortcuts');
  const button = document.getElementById('apexQuickShortcutButton');
  const menu = document.getElementById('apexQuickShortcutMenu');
  if (!wrap || !button || !menu) return;
  const open = state => { menu.hidden = !state; button.setAttribute('aria-expanded', state ? 'true' : 'false'); };
  button.addEventListener('click', event => { event.stopPropagation(); open(menu.hidden); });
  document.addEventListener('click', event => { if (!wrap.contains(event.target)) open(false); });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !menu.hidden) { open(false); button.focus(); } });
})();
