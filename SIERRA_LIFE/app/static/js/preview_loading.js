/* 0158: read-only selected-record transport. No private payload cache, no writes,
 * no history-navigation override, and no interception of full-detail actions. */
(() => {
  'use strict';
  if (window.ApexPreview?.load) return;
  const states = new WeakMap(), active = new Set();
  const workspace = () => document.body.dataset.workspace || 'healthcare';
  const identity = () => `${workspace()}:${document.body.dataset.workspaceUserId || ''}`;
  const skeletonHTML = () => '<div class="apex-preview-skeleton" role="status" aria-live="polite"><span class="apex-preview-label">Loading selected record…</span><span class="apex-preview-bar title" aria-hidden="true"></span><span class="apex-preview-bar" aria-hidden="true"></span><span class="apex-preview-bar" aria-hidden="true"></span><span class="apex-preview-grid" aria-hidden="true"><i></i><i></i><i></i></span><span class="apex-preview-bar" aria-hidden="true"></span><span class="apex-preview-bar" aria-hidden="true"></span></div>';
  const ownURL = value => {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin || url.pathname.replace(/\/$/, '') !== location.pathname.replace(/\/$/, '') || !/^https?:$/.test(url.protocol)) throw Error('The selected preview URL does not match this module/workspace. Check the deployed source and proxy configuration.');
    // Avoid a trailing-slash redirect without accepting a different module or workspace.
    url.pathname = location.pathname;
    return url;
  };
  function cancelAll(clear = false) {
    for (const root of active) {
      const state = states.get(root);
      if (!state) continue;
      state.serial++; state.controller?.abort(); state.controller = null;
      const panel = root.querySelector(':scope > .aw-detail');
      if (panel) { panel.setAttribute('aria-busy', 'false'); if (clear) panel.replaceChildren(); }
    }
    active.clear();
  }
  function message(status) {
    if (status === 401) return 'Your session needs attention. Sign in again before reopening this record.';
    if (status === 403 || status === 404) return 'This record is no longer available within your current access or filters.';
    return 'The selected record could not be loaded. Check your connection and retry.';
  }
  async function load(root, value) {
    const panel = root.querySelector(':scope > .aw-detail');
    if (!panel) return;
    let url;
    try { url = ownURL(value); } catch (error) {
      const state = states.get(root); if (state) { state.serial++; state.controller?.abort(); }
      delete panel.dataset.previewRecord; panel.setAttribute('aria-busy','false');
      const box = document.createElement('p'); box.className='apex-preview-error';box.setAttribute('role','alert');box.textContent=error.message;panel.replaceChildren(box);return;
    }
    const key = root.dataset.recordPreview, id = url.searchParams.get(key);
    if (!id || !/^[1-9]\d{0,18}$/.test(id)) {
      const state = states.get(root); if (state) { state.serial++; state.controller?.abort(); }
      delete panel.dataset.previewRecord;panel.setAttribute('aria-busy','false');panel.textContent='The selected record identifier is invalid. Reopen the module from its hub.';return;
    }
    let state = states.get(root);
    if (!state) { state = {serial: 0, controller: null}; states.set(root, state); }
    state.controller?.abort();
    const controller = new AbortController(), ticket = ++state.serial, actor = identity();
    state.controller = controller; active.add(root);
    const current = () => ticket === state.serial && panel.isConnected && root.isConnected && actor === identity();
    const list = root.querySelector(':scope > .aw-index .aw-card-list');
    const leftTop = list?.scrollTop || 0;
    list?.querySelectorAll('a.aw-record').forEach(card => {
      const selected = new URL(card.href, location.href).searchParams.get(key) === id;
      card.classList.toggle('is-selected', selected);
      if (selected) card.setAttribute('aria-current', 'true'); else card.removeAttribute('aria-current');
    });
    panel.setAttribute('aria-busy', 'true'); panel.scrollTop = 0;
    delete panel.dataset.previewRecord;
    panel.innerHTML = skeletonHTML();
    // Updating the right-hand contents must not change the left-hand scroll.
    if (list) list.scrollTop = leftTop;
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 30000);
    try {
      const response = await fetch(url.href, {method: 'GET', credentials: 'same-origin', cache: 'no-store',
        erpSkipLoading: true, signal: controller.signal, redirect: 'error',
        headers: {'X-APEX-Preview': 'record', 'X-Requested-With': 'XMLHttpRequest', Accept: 'text/html'}});
      if (!response.ok) throw Error(message(response.status));
      if (response.redirected || response.headers.get('X-APEX-Preview') !== 'record') throw Error('The session or workspace changed. Reopen the module before continuing.');
      const html = await response.text();
      if (!current()) return;
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const next = doc.querySelector('.aw-detail[data-preview-record]');
      if (!next || next.dataset.previewRecord !== id || next.dataset.previewWorkspace !== workspace()) throw Error('The preview did not match the selected record and workspace.');
      // Server fragments are generated by the existing autoescaped templates.
      // Scripts are never evaluated by this read-only replacement path.
      next.querySelectorAll('script').forEach(node => node.remove());
      panel.replaceChildren(...Array.from(next.childNodes));
      panel.dataset.previewRecord = id; panel.dataset.previewWorkspace = workspace();
      panel.scrollTop = 0;
      history.replaceState(history.state, '', url.pathname + url.search + url.hash);
      document.dispatchEvent(new CustomEvent('apex:preview-updated', {detail: {root: panel, key, id}}));
    } catch (error) {
      if (!current() || (error.name === 'AbortError' && !timedOut)) return;
      const box = document.createElement('div'); box.className = 'apex-preview-error'; box.setAttribute('role', 'alert');
      const copy = document.createElement('p'); copy.textContent = timedOut ? 'This record took too long to load. Retry when the connection is available.' : (error.message || message(0));
      const retry = document.createElement('button'); retry.type = 'button'; retry.className = 'btn btn-secondary'; retry.textContent = 'Retry';
      retry.addEventListener('click', () => load(root, url.href)); box.append(copy, retry); panel.replaceChildren(box);
    } finally {
      clearTimeout(timeout);
      if (current()) { panel.setAttribute('aria-busy', 'false'); state.controller = null; }
    }
  }
  // Capture before navigation/loaders, but only for main-page selection and
  // pagination INSIDE the right preview. Normal list pagination stays intact.
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest?.('a[href]');
    const root = link?.closest('[data-record-preview]');
    if (!root || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    const selection = link.matches('.aw-card-list > a.aw-record') && link.closest('.aw-index');
    const paging = link.closest('.aw-detail .aw-pager');
    if (!selection && !paging) return;
    event.preventDefault();
    load(root, link.href);
  }, true);
  document.addEventListener('submit', () => cancelAll(), true);
  window.addEventListener('popstate', () => cancelAll());
  window.addEventListener('pagehide', () => cancelAll(true));
  window.addEventListener('pageshow', event => {
    if (event.persisted) document.querySelectorAll('[data-record-preview]').forEach(root => {
      const card=root.querySelector('.aw-card-list .aw-record[aria-current="true"]');
      if (card) load(root, card.href);
    });
  });
  for (const name of ['apex:workspace-transition-start', 'apex:workspace-access-revoked']) window.addEventListener(name, () => cancelAll(true));
  for (const name of ['apex:workspace-transition-return', 'apex:workspace-transition-complete']) window.addEventListener(name, () => {
    document.querySelectorAll('[data-record-preview]').forEach(root => {
      const card = root.querySelector('.aw-card-list .aw-record[aria-current="true"]');
      if (card) load(root, card.href);
    });
  });
  document.addEventListener('apex:invoice-results-updated', () => {
    for (const root of active) if (!root.isConnected) { const state=states.get(root); state.serial++;state.controller?.abort();active.delete(root); }
  });
  window.ApexPreview = Object.freeze({skeletonHTML, load, cancel: cancelAll});
})();
