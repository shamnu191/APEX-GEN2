// A shortcut for the existing request type. Only the applied query owns the export URL.
(() => {
  'use strict';
  const form = document.getElementById('warehouseDeliveryFilters');
  if (!form) return;
  const type = form.elements.namedItem('request_type');
  const status = form.elements.namedItem('status');
  const celiac = document.getElementById('warehouseCeliacFilter');
  const report = document.getElementById('warehousePendingCeliacDownload');
  const placeReport = () => {
    const rail = document.querySelector('#apexMainContent .apex-section-controls');
    if (rail && report.parentElement !== rail) rail.append(report);
  };
  document.addEventListener('DOMContentLoaded', placeReport, {once:true});
  document.addEventListener('apex:queue-ready', placeReport);
  const sync = () => {
    placeReport();
    const active = type.value === 'CELIAC';
    celiac.setAttribute('aria-pressed', String(active));
    celiac.classList.toggle('btn-primary', active);
    celiac.classList.toggle('btn-secondary', !active);
    // Only the committed response can expose an export for a result set.
    report.hidden = !report.hasAttribute('href');
  };
  type.addEventListener('change', () => {
    if (type.value === 'CELIAC' && !status.value) status.value = 'PENDING';
    sync();
  });
  celiac.addEventListener('click', () => {
    type.value = type.value === 'CELIAC' ? '' : 'CELIAC';
    type.dispatchEvent(new Event('change', {bubbles:true}));
    const search=form.querySelector('input[type="search"],input[name="q"]')||type;
    search.focus();
  });
  status.addEventListener('change', sync);
  form.addEventListener('apex:filters-cleared', sync);
  form.addEventListener('apex:filter-reconciled', sync);
  document.addEventListener('apex:results-updated', sync);
  sync();
})();
