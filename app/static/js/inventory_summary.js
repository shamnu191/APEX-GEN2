(() => {
  const filter = document.querySelector('[data-expiry-filter]');
  if (filter) {
    const operator = filter.querySelector('[data-expiry-operator]');
    const from = filter.querySelector('[data-expiry-from]');
    const to = filter.querySelector('[data-expiry-to]');
    const sync = () => {
      const op = (operator?.value || '').toUpperCase();
      if (from) from.hidden = !op;
      if (to) to.hidden = op !== 'BETWEEN';
    };
    operator?.addEventListener('change', sync);
    sync();
  }

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  const formatQty = (value) => Number(value || 0).toLocaleString();
  const detailTable = (rows) => {
    if (!rows.length) return '<div class="inventory-summary-detail-empty">No qualifying Batch / Location stock remains for this Item.</div>';
    const body = rows.map(row => `<tr><td><strong class="mono">${escapeHtml(row.batch)}</strong></td><td class="quantity-cell">${formatQty(row.qty)}</td><td>${escapeHtml(row.mfg_date || '—')}</td><td>${escapeHtml(row.exp_date || '—')}</td><td>${escapeHtml(row.warehouse || '—')}</td><td>${escapeHtml(row.location || '—')}</td><td class="quantity-cell">${formatQty(row.available_qty)}</td></tr>`).join('');
    return `<div class="inventory-summary-detail-card"><div class="inventory-summary-detail-title"><strong>Batch / Location Detail</strong><small>Current effective stock only</small></div><div class="table-wrap"><table class="erp-table inventory-summary-detail-table"><colgroup><col class="detail-batch"><col class="detail-qty"><col class="detail-date"><col class="detail-date"><col class="detail-warehouse"><col class="detail-location"><col class="detail-qty"></colgroup><thead><tr><th>Batch</th><th class="quantity-cell">Qty</th><th>MFG</th><th>EXP</th><th>Warehouse</th><th>Location</th><th class="quantity-cell">Available Qty</th></tr></thead><tbody>${body}</tbody></table></div></div>`;
  };

  document.addEventListener('click', async (event) => {
    const button = event.target.closest('.inventory-summary-expand');
    if (!button) return;
    const id = button.dataset.itemId;
    const row = document.querySelector(`[data-detail-row="${CSS.escape(id)}"]`);
    const host = document.querySelector(`[data-detail-host="${CSS.escape(id)}"]`);
    if (!row || !host) return;
    if (!row.hidden) {
      row.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      button.textContent = 'Expand';
      return;
    }
    row.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    button.textContent = 'Collapse';
    if (host.dataset.loaded === '1') return;
    host.innerHTML = '<div class="inventory-summary-detail-loading">Loading current Batch / Location detail…</div>';
    try {
      const url = new URL(button.dataset.detailsUrl, window.location.origin);
      const active = new URLSearchParams(window.location.search);
      active.delete('page');
      for (const [key, value] of active.entries()) if (value) url.searchParams.set(key, value);
      const response = await fetch(url, {headers:{'Accept':'application/json'}});
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.message || 'Unable to load Inventory detail.');
      host.innerHTML = detailTable(payload.rows || []);
      host.dataset.loaded = '1';
    } catch (error) {
      host.innerHTML = `<div class="inventory-summary-detail-error">${escapeHtml(error.message || 'Unable to load Inventory detail.')}</div>`;
    }
  });
})();
