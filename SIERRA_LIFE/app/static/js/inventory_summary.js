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
  const formatQty = (value) => {
    const count = Number(value);
    return value !== null && value !== undefined && Number.isFinite(count)
      ? count.toLocaleString() : '—';
  };
  const displayMetric = (metrics, key) => metrics?.visible === true
    ? formatQty(metrics[key]) : '—';

  const detailTable = (rows, summaryRows, metrics) => {
    const stockRows = rows.map(row => `<tr>
      <td><strong class="mono">${escapeHtml(row.batch)}</strong>${(row.inventory_lots||[]).map(lot=>`<small class="cell-secondary">${escapeHtml(lot.reference)} · Record #${escapeHtml(lot.id)}</small>`).join('')}</td>
      <td class="quantity-cell">${formatQty(row.qty)}</td>
      <td class="quantity-cell">${displayMetric({visible: metrics.visible, booked_qty: row.booked_qty}, 'booked_qty')}</td>
      <td class="quantity-cell">${formatQty(row.held_stock)}</td><td class="quantity-cell">${formatQty(row.available_qty)}</td>
      <td>${escapeHtml(row.mfg_date || '—')}</td>
      <td>${escapeHtml(row.exp_date || '—')}</td>
      <td>${escapeHtml(row.warehouse || '—')}</td>
      <td>${escapeHtml(row.location || '—')}</td>
    </tr>`).join('');
    // Item-level commitments without a real physical allocation or hidden by
    // active stock filters are presented as NON-PHYSICAL informational lines.
    const informationalRows = (metrics.visible ? summaryRows : []).map(row => `<p class="inventory-summary-info-row"><strong>${escapeHtml(row.label)}</strong> · Booked Quantity ${formatQty(row.booked_qty)} · Sales PO On Hold ${formatQty(row.on_hold_qty)} · ${row.kind === 'unassigned' ? 'Not Yet Assigned' : 'Outside Current Filters'}</p>`).join('');
    const empty = !stockRows
      ? '<tr><td colspan="9" class="inventory-summary-detail-empty">No qualifying Batch / Location stock remains for this Item.</td></tr>' : '';
    const warning = metrics.reconciliation_issue
      ? '<p class="inventory-summary-reconcile-warning" role="status">Some physically reserved quantities exceed the effective Operations business totals. Exact stock allocations are shown without changing the main Item totals; review this Item’s booking/replacement lineage.</p>' : '';
    return `<div class="inventory-summary-detail-card">
      <div class="inventory-summary-detail-title"><strong>Batch / Location Detail</strong><small>Current linked reservations by stock position</small></div>
      <div class="table-wrap"><table data-layout-key="inventory.summary_positions" data-layout-context="{&quot;kind&quot;:&quot;nested&quot;,&quot;label&quot;:&quot;Expanded stock positions&quot;,&quot;template&quot;:&quot;inventory/summary.html&quot;,&quot;blueprint&quot;:&quot;inventory&quot;,&quot;endpoint&quot;:&quot;inventory.inventory_summary&quot;,&quot;mount&quot;:&quot;[data-detail-host]&quot;}" class="erp-table inventory-summary-detail-table" data-layout-module="Inventory" data-layout-label="Summary Positions" data-layout-permissions="inventory" data-layout-workspaces="healthcare">
        <colgroup><col class="detail-batch"><col class="detail-qty"><col class="detail-qty"><col class="detail-qty"><col class="detail-qty"><col class="detail-date"><col class="detail-date"><col class="detail-warehouse"><col class="detail-location"></colgroup>
        <thead><tr><th data-layout-column="batch" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Batch</th><th class="quantity-cell" data-layout-column="qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Quantity</th><th class="quantity-cell" data-layout-column="booked_qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false" data-layout-permissions="operations_order_tracking">Booked Quantity</th><th class="quantity-cell" data-layout-column="held_stock">Held Stock</th><th class="quantity-cell" data-layout-column="available_qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Available Quantity</th><th data-layout-column="mfg" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">MFG</th><th data-layout-column="exp" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">EXP</th><th data-layout-column="warehouse" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Warehouse</th><th data-layout-column="location" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Location</th></tr></thead>
        <tbody>${stockRows}${empty}</tbody>
      </table></div>${informationalRows}${warning}</div>`;
  };


  function appendStockPages(host,payload,render,active,itemId) {
    if(!payload.next_url)return;
    const more=document.createElement('button');more.id='inventoryStockMore_'+itemId;more.type='button';more.className='btn btn-secondary';more.textContent='Load More';
    const status=document.createElement('span');status.id='inventoryStockMoreStatus_'+itemId;status.setAttribute('role','status');
    host.append(more,status);let next=payload.next_url;
    more.addEventListener('click',async()=>{
      if(!next||!active())return;more.disabled=true;status.textContent='Loading…';
      try{
        const url=new URL(next,location.origin);if(url.origin!==location.origin)throw new Error('Invalid stock page.');
        const response=await fetch(url,{credentials:'same-origin',cache:'no-store',redirect:'error',headers:{Accept:'application/json'}});
        const data=await response.json();if(!response.ok||!data.ok||String(data.item_id)!==String(itemId))throw new Error(data.message||'Stock positions could not be loaded.');
        if(!active())return;
        const fragment=document.createElement('template');fragment.innerHTML=render(data);
        const target=host.querySelector('tbody'),incoming=fragment.content.querySelector('tbody');if(target&&incoming)target.append(...incoming.children);
        next=data.next_url;more.hidden=!next;more.textContent='Load More';status.textContent='';
      }catch(error){if(active()){status.textContent=error.message;more.textContent='Retry';}}
      finally{more.disabled=false;}
    });
  }

  document.addEventListener('click', async (event) => {
    const button = event.target.closest('.inventory-summary-expand');
    if (!button) return;
    const id = button.dataset.itemId;
    const table = button.closest('table[data-layout-key="inventory.summary"]');
    const row = table?.querySelector(`:scope > tbody > [data-detail-row="${CSS.escape(id)}"]`);
    const host = row?.querySelector(`[data-detail-host="${CSS.escape(id)}"]`);
    if (!row || !host) return;
    // Ignore any old response if the user collapsed or reopened the row.
    const requestId = Number(row.dataset.requestId || 0) + 1;
    row.dataset.requestId = String(requestId);
    if (!row.hidden) {
      row.hidden = true;
      button.setAttribute('aria-expanded', 'false');
      button.textContent = 'Expand';
      return;
    }
    row.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    button.textContent = 'Collapse';
    // Refetch on every Expand: bookings/holds can change after initial page load.
    host.innerHTML = '<div class="inventory-summary-detail-loading">Loading current Batch / Location detail…</div>';
    try {
      const url = new URL(button.dataset.detailsUrl, window.location.origin);
      const active = new URLSearchParams(window.location.search);
      active.delete('page');
      for (const [key, value] of active.entries()) if (value) url.searchParams.set(key, value);
      const response = await fetch(url, {headers:{'Accept':'application/json'}});
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.message || 'Unable to load Inventory detail.');
      if (row.dataset.requestId !== String(requestId) || row.hidden) return;
      if (!payload.metrics || typeof payload.metrics.visible !== 'boolean') {
        throw new Error('Unable to load the current Booked and On Hold quantities.');
      }
      const metrics = payload.metrics;
      host.innerHTML = detailTable(payload.rows || [], payload.summary_rows || [], metrics);
      appendStockPages(host,payload,data=>detailTable(data.rows||[],[],metrics),()=>row.dataset.requestId===String(requestId)&&!row.hidden,id);
      const title=host.querySelector('.inventory-summary-detail-title strong');
      if(title) title.textContent=`${button.closest('.inventory-summary-row')?.querySelector('.inventory-summary-item-name')?.textContent || 'Item'} — Batch / Location Detail`;
      // Keep the main and expanded Item totals identical after the refresh.
      // No stock/Batches/Location rows are changed or split.
      const itemRow = button.closest('.inventory-summary-row');
      if (itemRow) {
        const bookedCell = itemRow.querySelector('[data-summary-booked-cell]');
        const holdCell = itemRow.querySelector('[data-summary-hold-cell]');
        if (bookedCell) bookedCell.textContent = displayMetric(metrics, 'booked_qty');
        if (holdCell) holdCell.textContent = displayMetric(metrics, 'on_hold_qty');
      }
    } catch (error) {
      if (row.dataset.requestId === String(requestId) && !row.hidden) {
        host.innerHTML = `<div class="inventory-summary-detail-error">${escapeHtml(error.message || 'Unable to load Inventory detail.')}</div>`;
      }
    }
  });
})();
