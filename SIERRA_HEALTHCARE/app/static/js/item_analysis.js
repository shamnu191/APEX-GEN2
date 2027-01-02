(() => {
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
  const qty = (value) => Number(value || 0).toLocaleString();
  const detailTable = (rows) => {
    if (!rows.length) {
      return '<div class="item-analysis-detail-empty"><strong>No current non-expired stock.</strong><span>The Item remains visible because Item Analysis is driven by Item Master.</span></div>';
    }
    const body = rows.map(row => `<tr>
      <td><strong class="mono">${escapeHtml([row.batch || '—', row.source_code, row.stock_uom].filter(Boolean).join(' · '))}</strong>${(row.inventory_lots||[]).map(lot=>`<small class="cell-secondary">${escapeHtml(lot.reference)} · Record #${escapeHtml(lot.id)}</small>`).join('')}</td>
      <td>${escapeHtml(row.mfg_date || '—')}</td>
      <td>${escapeHtml(row.exp_date || '—')}</td>
      <td>${escapeHtml(row.warehouse || '—')}</td>
      <td>${escapeHtml(row.location || '—')}</td>
      <td class="quantity-cell">${qty(row.on_hand_qty)}</td>
      <td class="quantity-cell">${qty(row.booked_qty)}</td>
      <td class="quantity-cell">${qty(row.held_stock)}</td><td class="quantity-cell">${qty(row.available_qty)}</td>
      <td>${escapeHtml(row.sfda_status || '—')}</td>
      <td>${escapeHtml(row.flag_status || '—')}</td>
    </tr>`).join('');
    return `<div class="item-analysis-detail-card">
      <div class="item-analysis-detail-title"><div><strong>Batch / Location Detail</strong><small>Current canonical stock positions only</small></div></div>
      <div class="table-wrap"><table data-layout-key="inventory.item_analysis_positions" data-layout-context="{&quot;kind&quot;:&quot;nested&quot;,&quot;label&quot;:&quot;Expanded item positions&quot;,&quot;template&quot;:&quot;inventory/item_analysis.html&quot;,&quot;blueprint&quot;:&quot;inventory&quot;,&quot;endpoint&quot;:&quot;inventory.item_analysis&quot;,&quot;mount&quot;:&quot;[data-detail-host]&quot;}" class="erp-table item-analysis-detail-table" data-layout-module="Inventory" data-layout-label="Item Analysis Positions" data-layout-permissions="inventory" data-layout-workspaces="healthcare">
        <thead><tr><th data-layout-column="batch" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Batch</th><th data-layout-column="mfg" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">MFG</th><th data-layout-column="exp" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">EXP</th><th data-layout-column="warehouse" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Warehouse</th><th data-layout-column="location" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Location</th><th class="quantity-cell" data-layout-column="on_hand_qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">On Hand Quantity</th><th class="quantity-cell" data-layout-column="booked_qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false" data-layout-permissions="operations_order_tracking">Booked Quantity</th><th class="quantity-cell" data-layout-column="held_stock">Held Stock</th><th class="quantity-cell" data-layout-column="available_qty" data-layout-min-width="72" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Available Quantity</th><th data-layout-column="sfda_status" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">SFDA Status</th><th data-layout-column="flag_status" data-layout-min-width="56" data-layout-width="145" data-layout-required="false" data-layout-fixed="false" data-layout-visible="true" data-layout-wrap="false">Flag Status</th></tr></thead>
        <tbody>${body}</tbody>
      </table></div>
    </div>`;
  };

  const cyclePicker = document.querySelector('[data-cycle-picker]');
  if (cyclePicker) {
    const checks = Array.from(cyclePicker.querySelectorAll('[data-cycle-check]'));
    const hidden = cyclePicker.querySelector('[data-cycle-value]');
    const count = cyclePicker.querySelector('[data-cycle-count]');
    const details = cyclePicker.querySelector('.item-cycle-options');
    const panel = cyclePicker.querySelector('[data-cycle-panel]');
    const refresh = () => {
      const values = checks.filter(input => input.checked).map(input => input.value);
      if (hidden) hidden.value = values.join(',');
      if (count) count.textContent = values.length === 0 ? 'No columns selected' :
        values.length === checks.length ? 'All selected' : `${values.length} selected`;
    };
    const place = () => {
      if (window.ApexWorkspaceOverlays) { window.ApexWorkspaceOverlays.refresh(); return; }
      if (!details?.open || !panel) return;
      const anchor = details.querySelector('summary').getBoundingClientRect();
      const width = Math.min(350, window.innerWidth - 16);
      const left = Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8));
      panel.style.width = `${width}px`;
      panel.style.left = `${left}px`;
      const roomBelow = window.innerHeight - anchor.bottom - 8;
      const roomAbove = anchor.top - 8;
      const required = Math.min(340, 50 + checks.length * 34);
      const upward = roomBelow < Math.min(240, required) && roomAbove > roomBelow;
      panel.style.maxHeight = `${Math.max(115, Math.min(340, upward ? roomAbove : roomBelow))}px`;
      panel.style.top = upward ? 'auto' : `${Math.min(anchor.bottom + 4, window.innerHeight - 8)}px`;
      panel.style.bottom = upward ? `${window.innerHeight - anchor.top + 4}px` : 'auto';
    };
    checks.forEach(input => input.addEventListener('change', refresh));
    cyclePicker.querySelector('[data-cycle-all]')?.addEventListener('click', () => {
      checks.forEach(input => { input.checked = true; }); refresh();
    });
    cyclePicker.querySelector('[data-cycle-none]')?.addEventListener('click', () => {
      checks.forEach(input => { input.checked = false; }); refresh();
    });
    details?.addEventListener('toggle', place);
    window.addEventListener('resize', place);
    document.addEventListener('scroll', place, true);
    document.addEventListener('pointerdown', event => {
      if (details?.open && !cyclePicker.contains(event.target)) details.open = false;
    });
    document.addEventListener('keydown', event => {
      if (!window.ApexWorkspaceOverlays && event.key === 'Escape' && details?.open) {
        details.open = false;
        details.querySelector('summary')?.focus();
      }
    });
    refresh();
  }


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
    const button = event.target.closest('.item-analysis-expand');
    if (!button) return;
    const id = button.dataset.itemId;
    const table = button.closest('table[data-layout-key="inventory.item_analysis"]');
    const row = table?.querySelector(`:scope > tbody > [data-detail-row="${CSS.escape(id)}"]`);
    const host = row?.querySelector(`[data-detail-host="${CSS.escape(id)}"]`);
    if (!row || !host) return;
    if (!row.hidden) {
      row.dataset.requestId = String(Number(row.dataset.requestId || 0) + 1);
      row.hidden = true;
      button.textContent = '+';
      button.setAttribute('aria-expanded', 'false');
      return;
    }
    row.hidden = false;
    button.textContent = '−';
    button.setAttribute('aria-expanded', 'true');
    const requestId = String(Number(row.dataset.requestId || 0) + 1);
    row.dataset.requestId = requestId;
    host.replaceChildren(window.ApexModuleLoading?.localCard('Batch / Location') || 'Loading current Batch / Location detail…');
    try {
      const url = new URL(button.dataset.detailsUrl, window.location.origin);
      const active = new URLSearchParams(window.location.search);
      active.delete('page');
      for (const [key, value] of active.entries()) if (value) url.searchParams.set(key, value);
      const response = await fetch(url, {headers: {'Accept':'application/json'}});
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.message || 'Unable to load Item detail.');
      if (row.hidden || row.dataset.requestId !== requestId) return;
      host.innerHTML = detailTable(payload.rows || []);
      appendStockPages(host,payload,data=>detailTable(data.rows||[]),()=>row.dataset.requestId===requestId&&!row.hidden,id);
      const heading=host.querySelector('.item-analysis-detail-title strong');
      if (heading) heading.textContent = `${table.querySelector(`[data-analysis-item="${CSS.escape(id)}"] .table-clamp`)?.textContent || 'Item'} — Batch / Location Detail`;
    } catch (error) {
      if (row.hidden || row.dataset.requestId !== requestId) return;
      host.innerHTML = `<div class="item-analysis-detail-error">${escapeHtml(error.message || 'Unable to load Item detail.')}</div>`;
    }
  });
})();
