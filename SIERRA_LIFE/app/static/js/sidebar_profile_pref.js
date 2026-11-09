(() => {
  const block = document.getElementById('sidebarStructurePreference');
  const radios = document.querySelectorAll('input[name="navigation_mode"]');
  if (!block || !radios.length) return;
  const sync = () => { block.hidden = document.querySelector('input[name="navigation_mode"]:checked')?.value !== 'SIDEBAR'; };
  radios.forEach(radio => radio.addEventListener('change', sync));
  sync();
})();
