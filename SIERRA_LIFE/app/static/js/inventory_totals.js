/* Inventory totals arrive only through the existing summary disclosure. */
(() => {
  'use strict';
  document.addEventListener('apex:summary-loaded', (event) => {
    const detail=event.detail || {};
    if (!['summary','analysis'].includes(detail.config?.kind)) return;
    const totals=detail.totals || {};
    document.querySelectorAll('[data-inventory-total]').forEach(node => {
      const key=node.dataset.inventoryTotal;
      if (!Object.prototype.hasOwnProperty.call(totals,key)) return;
      const value=totals[key];
      node.textContent=value === null || value === undefined ? '—' : String(value).replace(/^(-?\d+)/, whole => BigInt(whole).toLocaleString());
    });
  });
})();
