(() => {
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  const qty = (value) => Number(value || 0).toLocaleString();
  const detailTable = (rows) => {
    if (!rows.length) {
      return '<div class="item-analysis-detail-empty"><strong>No current inventory batches/locations for this item.</strong><span>The Item remains visible because Item Analysis is driven by Item Master.</span></div>';
    }
    const body = rows.map(row => `<tr>
      <td><strong class="mono">${escapeHtml(row.batch || '—')}</strong></td>
      <td>${escapeHtml(row.mfg_date || '—')}</td>
      <td>${escapeHtml(row.exp_date || '—')}</td>
      <td>${escapeHtml(row.warehouse || '—')}</td>
      <td>${escapeHtml(row.location || '—')}</td>
      <td class="quantity-cell">${qty(row.on_hand_qty)}</td>
      <td class="quantity-cell">${qty(row.available_qty)}</td>
      <td class="quantity-cell">${qty(row.allocated_qty)}</td>
      <td class="quantity-cell">${qty(row.on_hold_qty)}</td>
      <td>${escapeHtml(row.sfda_status || '—')}</td>
      <td>${escapeHtml(row.flag_status || '—')}</td>
    </tr>`).join('');
    return `<div class="item-analysis-detail-card">
      <div class="item-analysis-detail-title"><div><strong>Batch / Location Detail</strong><small>Current canonical stock positions only</small></div></div>
      <div class="table-wrap"><table class="erp-table item-analysis-detail-table">
        <thead><tr><th>Batch</th><th>MFG</th><th>EXP</th><th>Warehouse</th><th>Location</th><th class="quantity-cell">On Hand Qty</th><th class="quantity-cell">Available Qty</th><th class="quantity-cell">Allocated Qty</th><th class="quantity-cell">On Hold Qty</th><th>SFDA Status</th><th>Flag Status</th></tr></thead>
        <tbody>${body}</tbody>
      </table></div>
    </div>`;
  };

  document.addEventListener('click', async (event) => {
    const button = event.target.closest('.item-analysis-expand');
    if (!button) return;
    const id = button.dataset.itemId;
    const row = document.querySelector(`[data-detail-row="${CSS.escape(id)}"]`);
    const host = document.querySelector(`[data-detail-host="${CSS.escape(id)}"]`);
    if (!row || !host) return;
    if (!row.hidden) {
      row.hidden = true;
      button.textContent = '+';
      button.setAttribute('aria-expanded', 'false');
      return;
    }
    row.hidden = false;
    button.textContent = '−';
    button.setAttribute('aria-expanded', 'true');
    if (host.dataset.loaded === '1') return;
    host.innerHTML = '<div class="item-analysis-detail-loading">Loading current Batch / Location detail…</div>';
    try {
      const url = new URL(button.dataset.detailsUrl, window.location.origin);
      const active = new URLSearchParams(window.location.search);
      active.delete('page');
      for (const [key, value] of active.entries()) if (value) url.searchParams.set(key, value);
      const response = await fetch(url, {headers: {'Accept':'application/json'}});
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.message || 'Unable to load Item detail.');
      host.innerHTML = detailTable(payload.rows || []);
      host.dataset.loaded = '1';
    } catch (error) {
      host.innerHTML = `<div class="item-analysis-detail-error">${escapeHtml(error.message || 'Unable to load Item detail.')}</div>`;
    }
  });
})();
