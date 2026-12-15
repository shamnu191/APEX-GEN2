/* Read-only navigation through the existing bounded FactoryFlow window. */
(() => {
  'use strict';
  const root = document.querySelector('#ff[data-screen="flow-finished"]');
  if (!root || root.dataset.finishedBound) return;
  root.dataset.finishedBound = '1';
  function syncFilters(url) {
    const form = document.getElementById('ff-finished-filter');
    if (!form) return;
    for (const name of ['q', 'line_id', 'state', 'sort', 'size']) {
      const field = form.elements.namedItem(name);
      if (field) field.value = url.searchParams.get(name) || (name === 'sort' ? 'newest' : name === 'size' ? '10' : '');
    }
    const count = ['q', 'line_id', 'state'].filter(name => form.elements.namedItem(name)?.value).length;
    const counter = document.getElementById('ff-filters-count');
    if (counter) counter.textContent = count ? '(' + count + ')' : '';
  }
  async function navigate(target) {
    const url = new URL(target, location.href);
    if (url.origin !== location.origin || url.pathname !== location.pathname) return false;
    if (window.ApexLifeFlow && await window.ApexLifeFlow.navigate(url.href)) {
      syncFilters(url);
      return true;
    }
    location.assign(url.href);
    return true;
  }
  root.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const anchor = event.target.closest('a[href]');
    if (!anchor || anchor.target || anchor.hasAttribute('download')) return;
    const target = new URL(anchor.href, location.href);
    if (target.origin !== location.origin || target.pathname !== location.pathname) return;
    event.preventDefault();
    navigate(target.href);
  });
  root.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== 'get') return;
    const target = new URL(form.action || location.href, location.href);
    if (target.pathname !== location.pathname || target.origin !== location.origin) return;
    event.preventDefault();
    target.search = new URLSearchParams(new FormData(form)).toString();
    navigate(target.href);
  });
})();
