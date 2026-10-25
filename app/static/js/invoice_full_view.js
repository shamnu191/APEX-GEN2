/* Full View uses the same server-route navigation and CSS shell as Order Tracking.
 * Preserve applied query/page plus unsaved presentation drafts across that route.
 * No native Fullscreen API and no duplicate Invoice query/filtering engine.
 */
(() => {
  'use strict';
  const root = document.getElementById('invoiceWorkspace');
  const link = document.querySelector('[data-invoice-view-switch]');
  const form = document.getElementById('invoiceFiltersForm');
  if (!root || !link || !form) return;
  const user = String(window.INVOICE_LIST_CONFIG?.userId || '');
  const transitionKey = user ? `apex.invoice.viewTransition.v1.user.${user}` : null;
  const destination = new URL(link.href, location.origin);
  const updateLink = () => {
    destination.search = location.search;
    link.href = destination.href;
  };
  updateLink();
  document.addEventListener('apex:invoice-results-updated', updateLink);
  window.addEventListener('popstate', updateLink);

  const columnPanel = document.getElementById('invoiceColumnsPanel');
  const columnButton = document.getElementById('invoiceColumnsButton');
  const positionColumns = () => {
    if (!document.body.classList.contains('invoice-fullscreen-mode') || !columnPanel || columnPanel.hidden || !columnButton) return;
    const box = columnButton.getBoundingClientRect();
    const width = Math.min(320, innerWidth - 24);
    columnPanel.style.width = `${width}px`;
    columnPanel.style.right = 'auto';
    columnPanel.style.bottom = 'auto';
    columnPanel.style.left = `${Math.max(12, Math.min(box.left, innerWidth - width - 12))}px`;
    columnPanel.style.top = `${Math.max(12, Math.min(box.bottom + 6, innerHeight - columnPanel.offsetHeight - 12))}px`;
  };
  columnButton?.addEventListener('click', () => {
    // Same pair of independent pickers; never leave two overlays on top of one another.
    const filters = document.getElementById('invoiceFilterColumnsPanel');
    if (filters) filters.hidden = true;
    document.getElementById('invoiceFilterColumnsButton')?.setAttribute('aria-expanded', 'false');
    positionColumns();
  });
  window.addEventListener('resize', positionColumns);
  document.addEventListener('scroll', positionColumns, {capture: true, passive: true});

  const fields = () => [...form.querySelectorAll('[data-invoice-filter] input[name],[data-invoice-filter] select[name]')];
  const choices = id => [...document.querySelectorAll(`#${id} input[type="checkbox"]`)]
    .map(input => [input.value, input.checked]);
  link.addEventListener('click', event => {
    updateLink();
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || !transitionKey) return;
    const scroll = document.getElementById('invoiceTableScroll');
    const draft = {
      at: Date.now(), to: destination.pathname + destination.search,
      fields: fields().map(field => [field.name, field.value]),
      columns: choices('invoiceColumnList'),
      filters: choices('invoiceFilterColumnList'),
      columnsOpen: columnPanel ? !columnPanel.hidden : false,
      filtersOpen: !document.getElementById('invoiceFilterColumnsPanel')?.hidden,
      left: scroll?.scrollLeft || 0, top: scroll?.scrollTop || 0,
    };
    // One-shot same-tab transition state, not persistent filter preferences.
    // Consumed on arrival, user-scoped and expires in two minutes. No Invoice
    // rows, authorization/session tokens, uploads or business records are stored.
    try { sessionStorage.setItem(transitionKey, JSON.stringify(draft)); } catch (_) { /* Applied state still travels in the canonical URL. */ }
  });
  let draft;
  try {
    if (transitionKey) {
      draft = JSON.parse(sessionStorage.getItem(transitionKey) || 'null');
      sessionStorage.removeItem(transitionKey);
    }
  } catch (_) { draft = null; }
  if (!draft || draft.to !== location.pathname + location.search || !Number.isFinite(draft.at) || Date.now() - draft.at > 120000 || draft.at > Date.now() + 1000) return;
  const entries = new Map(Array.isArray(draft.fields) ? draft.fields : []);
  fields().forEach(field => {
    const value = entries.get(field.name);
    if (typeof value === 'string') field.value = value;
  });
  const restoreChoices = (id, values) => {
    const states = new Map(Array.isArray(values) ? values : []);
    document.querySelectorAll(`#${id} input[type="checkbox"]`).forEach(input => {
      if (!input.disabled && typeof states.get(input.value) === 'boolean') input.checked = states.get(input.value);
    });
  };
  restoreChoices('invoiceColumnList', draft.columns);
  if (draft.columnsOpen) columnButton?.click();
  if (draft.filtersOpen) {
    document.getElementById('invoiceFilterColumnsButton')?.click();
    restoreChoices('invoiceFilterColumnList', draft.filters);
  }
  requestAnimationFrame(() => {
    const scroll = document.getElementById('invoiceTableScroll');
    if (scroll) {
      scroll.scrollLeft = Number(draft.left) || 0;
      scroll.scrollTop = Number(draft.top) || 0;
    }
    positionColumns();
  });
})();
