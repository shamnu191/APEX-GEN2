/* Invoice filter-control visibility is presentation state only.
 * All row filtering, sorting, permissions and pagination stay on the Flask query.
 */
(() => {
  'use strict';
  const root = document.getElementById('invoiceWorkspace');
  const form = document.getElementById('invoiceFiltersForm');
  const button = document.getElementById('invoiceFilterColumnsButton');
  const panel = document.getElementById('invoiceFilterColumnsPanel');
  const list = document.getElementById('invoiceFilterColumnList');
  if (!root || !form || !button || !panel || !list) return;
  const controls = [...form.querySelectorAll('[data-invoice-filter]')];
  const byKey = new Map(controls.map(el => [el.dataset.invoiceFilter, el]));
  const keys = [...byKey.keys()];
  const defaultValues = {status: 'ACTIVE', sort: 'created', dir: 'desc'};
  const fields = el => [...el.querySelectorAll('input[name],select[name]')];
  const userId = String(window.INVOICE_LIST_CONFIG?.userId || '');
  // Match existing table-presentation preferences, but isolate users explicitly.
  // Never store filter values, invoice data, tokens or shared account defaults.
  const preferenceKey = userId ? `apex.invoice.filterControls.v1.user.${userId}` : null;
  const read = () => {
    try {
      const value = preferenceKey && JSON.parse(localStorage.getItem(preferenceKey) || 'null');
      if (Array.isArray(value)) return value.filter(k => keys.includes(k));
    } catch (_) { /* browser storage unavailable: presentation still works */ }
    return [];
  };
  const error = document.getElementById('invoiceFilterError');
  const showError = message => { if (error) { error.textContent = message || ''; error.hidden = !message; } };
  const persist = () => {
    if (!preferenceKey) return;
    try { localStorage.setItem(preferenceKey, JSON.stringify([...selected])); }
    catch (_) { showError('Filter controls changed for this page. Browser storage is unavailable, so these display preferences could not be saved.'); }
  };
  let selected = new Set(read());
  let busy = false;
  let requestController = null;
  let requestNumber = 0;
  const params = () => new URL(location.href).searchParams;
  const hasApplied = el => fields(el).some(field => {
    const value = params().get(field.name) || '';
    return value !== '' && value !== (defaultValues[field.name] || '');
  });
  const revealApplied = () => controls.forEach(el => { if (hasApplied(el)) selected.add(el.dataset.invoiceFilter); });
  const scopeText = () => {
    const status = (params().get('status') || 'ACTIVE').toUpperCase();
    const label = document.getElementById('invoiceScopeLabel');
    if (label) label.textContent = status === 'ALL' ? 'All invoice statuses' : status === 'CANCELLED' ? 'Cancelled invoices' : 'Active invoices';
  };
  const sizeTable = () => {
    const wrap = document.getElementById('invoiceTableScroll');
    const pager = root.querySelector('.pagination-row');
    if (wrap) wrap.style.maxHeight = `${Math.max(220, innerHeight - wrap.getBoundingClientRect().top - (pager?.offsetHeight || 50) - 22)}px`;
  };
  const showSelection = () => {
    controls.forEach(el => {
      const shown = selected.has(el.dataset.invoiceFilter);
      el.hidden = !shown;
      fields(el).forEach(field => { field.disabled = !shown; });
    });
    form.hidden = !selected.size;
    button.textContent = `Filter Columns${selected.size ? ` (${selected.size})` : ''}`;
    scopeText();
    requestAnimationFrame(sizeTable);
  };
  const updateFieldsFromURL = () => controls.forEach(el => fields(el).forEach(field => {
    field.value = params().get(field.name) || defaultValues[field.name] || '';
  }));
  const close = (focus = false) => {
    panel.hidden = true;
    button.setAttribute('aria-expanded', 'false');
    if (focus) button.focus();
  };
  const positionPanel = () => {
    if (panel.hidden) return;
    const box = button.getBoundingClientRect();
    const width = Math.min(320, innerWidth - 24);
    panel.style.width = `${width}px`;
    panel.style.left = `${Math.max(12, Math.min(box.left, innerWidth - width - 12))}px`;
    panel.style.top = `${Math.max(12, Math.min(box.bottom + 6, innerHeight - panel.offsetHeight - 12))}px`;
  };
  const populatePicker = () => {
    list.replaceChildren();
    controls.forEach(el => {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox'; input.value = el.dataset.invoiceFilter;
      input.checked = selected.has(input.value);
      const text = document.createElement('span'); text.textContent = el.dataset.filterLabel;
      label.append(input, text); list.append(label);
    });
  };
  const setBusy = value => {
    busy = value;
    root.setAttribute('aria-busy', String(value));
    root.querySelectorAll('#invoiceFiltersApply,#invoiceFiltersSelectAll,#invoiceFiltersSelectNone,#invoiceFiltersForm button').forEach(el => el.disabled = value);
    const results = document.getElementById('invoiceListResults');
    if (results) results.setAttribute('aria-busy', String(value));
  };
  const updateExportURL = () => {
    const exportLink = root.querySelector('[data-excel-export-choice]');
    if (!exportLink) return;
    const url = new URL(exportLink.href, location.origin);
    url.search = location.search;
    url.searchParams.delete('page');
    exportLink.href = url.toString();
  };
  async function refreshResults(url, {historyMode = 'push'} = {}) {
    const ownRequest = ++requestNumber;
    requestController?.abort(); requestController = new AbortController();
    setBusy(true); showError('');
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store',
        headers: {'X-Invoice-Fragment': 'results', 'X-Requested-With': 'XMLHttpRequest', Accept: 'text/html'},
        signal: requestController.signal});
      if (!response.ok) throw new Error(`Invoice filters could not be applied (HTTP ${response.status}).`);
      const documentResult = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = documentResult.getElementById('invoiceListResults');
      const current = document.getElementById('invoiceListResults');
      if (!next || !current) throw new Error('The Invoice session or response changed. Reload the page before continuing.');
      if (ownRequest !== requestNumber) return false;
      current.replaceWith(next);
      if (historyMode === 'push') history.pushState(null, '', url);
      else if (historyMode === 'replace') history.replaceState(null, '', url);
      updateExportURL(); scopeText();
      // Reapply the existing independent column choices; do not alter them.
      document.dispatchEvent(new CustomEvent('apex:invoice-results-updated'));
      requestAnimationFrame(sizeTable);
      return true;
    } catch (exception) {
      if (exception.name !== 'AbortError') showError(exception.message || 'Unable to refresh invoices. Your applied filters were not changed.');
      return false;
    } finally {
      if (ownRequest === requestNumber) { requestController = null; setBusy(false); }
    }
  }
  button.addEventListener('click', event => {
    event.stopPropagation();
    if (!panel.hidden) return close();
    populatePicker(); panel.hidden = false; button.setAttribute('aria-expanded', 'true'); positionPanel();
    list.querySelector('input')?.focus();
    const columnsPanel = document.getElementById('invoiceColumnsPanel'); if (columnsPanel) columnsPanel.hidden = true;
  });
  document.getElementById('invoiceFiltersSelectAll')?.addEventListener('click', () => list.querySelectorAll('input').forEach(el => el.checked = true));
  document.getElementById('invoiceFiltersSelectNone')?.addEventListener('click', () => list.querySelectorAll('input').forEach(el => el.checked = false));
  document.getElementById('invoiceFiltersApply')?.addEventListener('click', async () => {
    if (busy) return;
    const chosen = new Set([...list.querySelectorAll('input:checked')].map(el => el.value));
    const removed = controls.filter(el => !chosen.has(el.dataset.invoiceFilter));
    const target = new URL(location.href);
    let changed = false;
    removed.forEach(el => fields(el).forEach(field => {
      if (target.searchParams.has(field.name)) { target.searchParams.delete(field.name); changed = true; }
    }));
    // Do not hide an applied restriction before the canonical query succeeds.
    if (changed) {
      target.searchParams.delete('page');
      if (!await refreshResults(target)) return;
    }
    removed.forEach(el => fields(el).forEach(field => { field.value = defaultValues[field.name] || ''; }));
    selected = chosen; persist(); showSelection(); close(true);
  });
  form.addEventListener('submit', async event => {
    event.preventDefault(); if (busy) return;
    const url = new URL(form.action || location.pathname, location.origin);
    for (const [key, value] of new FormData(form)) {
      const clean = String(value).trim();
      if (clean && clean !== (defaultValues[key] || '')) url.searchParams.set(key, clean);
    }
    await refreshResults(url);
  });
  document.getElementById('invoiceFiltersClear')?.addEventListener('click', async event => {
    event.preventDefault(); if (busy) return;
    const url = new URL(form.action || location.pathname, location.origin); url.search = '';
    if (await refreshResults(url)) { updateFieldsFromURL(); showSelection(); }
  });
  document.addEventListener('click', event => {
    if (!panel.hidden && !panel.contains(event.target) && !button.contains(event.target)) close();
    const link = event.target.closest('#invoiceListResults .pagination-row a[href]');
    if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) {
      event.preventDefault(); if (!busy) refreshResults(new URL(link.href, location.origin));
    }
  });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !panel.hidden) close(true); });
  window.addEventListener('resize', () => { positionPanel(); requestAnimationFrame(sizeTable); });
  window.addEventListener('scroll', positionPanel, {passive: true});
  window.addEventListener('popstate', async () => {
    if (await refreshResults(new URL(location.href), {historyMode: 'none'})) {
      updateFieldsFromURL(); revealApplied(); showSelection();
    } else {
      // Never leave old table rows behind a new, silently mismatched URL.
      location.reload();
    }
  });
  revealApplied(); showSelection(); updateExportURL();
})();
