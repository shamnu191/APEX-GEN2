(() => {
  'use strict';
  const root = document.querySelector('[data-entry-list]');
  if (!root) return;
  const preview = document.getElementById('entryListPreview');
  const resize = () => {
    if (window.innerWidth <= 900) root.style.removeProperty('height');
    else root.style.height = `${Math.max(540, window.innerHeight - root.getBoundingClientRect().top - 16)}px`;
  };
  resize();
  window.addEventListener('resize', resize, {passive: true});
  let controller = null;
  let selected = null;
  root.addEventListener('click', async (event) => {
    const card = event.target.closest('[data-entry-key][data-preview-url]');
    if (!card || !root.contains(card)) return;
    controller?.abort();
    controller = new AbortController();
    const current = controller;
    selected = card.dataset.entryKey;
    root.querySelectorAll('[data-preview-url]').forEach((other) => {
      other.setAttribute('aria-pressed', String(other === card));
      other.classList.toggle('is-active', other === card);
    });
    preview.setAttribute('aria-busy', 'true');
    preview.replaceChildren();
    const loading = document.createElement('p');
    loading.className = 'entry-list-feedback';
    loading.textContent = 'Loading entry…';
    preview.append(loading);
    try {
      const response = await fetch(card.dataset.previewUrl, {
        credentials: 'same-origin', signal: current.signal, headers: {'X-Requested-With': 'XMLHttpRequest'}
      });
      if (!response.ok || response.redirected) throw new Error('The entry could not be loaded. Refresh the page and try again.');
      const html = await response.text();
      if (controller !== current || selected !== card.dataset.entryKey) return;
      const content = document.createElement('template');
      content.innerHTML = html;
      const record = content.content.querySelector('[data-entry-key]');
      if (!record || record.dataset.entryKey !== selected) throw new Error('The entry could not be loaded. Refresh the page and try again.');
      preview.replaceChildren(content.content);
      preview.scrollTop = 0;
      document.dispatchEvent(new CustomEvent('apex:content-updated', {detail: {root: preview}}));
    } catch (error) {
      if (error.name !== 'AbortError' && controller === current) {
        loading.textContent = error.message || 'Unable to load this entry.';
        loading.setAttribute('role', 'alert');
      }
    } finally {
      if (controller === current) preview.removeAttribute('aria-busy');
    }
  });
})();
