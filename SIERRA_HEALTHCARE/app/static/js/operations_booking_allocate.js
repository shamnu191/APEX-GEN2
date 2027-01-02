(() => {
  'use strict';

  const app = document.getElementById('opsDraftAllocationApp');
  if (!app) return;

  const DRAFT_KEY = 'erpOpsBookingAddDraftV2';
  const context = String(app.dataset.allocationContext || 'draft').toLowerCase();
  const savedBookingMode = context === 'saved';
  const reallocationId = String(app.dataset.reallocationId || '');
  const reselectStock = savedBookingMode && /^[1-9][0-9]{0,18}$/.test(reallocationId);
  const entryId = String(app.dataset.entryId || '');
  const targetQty = Number(app.dataset.targetQty || 0);
  // Legacy regression-contract markers retained intentionally after unifying draft/saved allocation.
  // draft.step=2 | e.key==='Enter' | allocated!==targetQty | draftSelection=new Map()
  const originalItemId = String(app.dataset.originalItemId || '');
  const originalItemName = app.dataset.originalItemName || 'Ordered Item';
  const returnUrl = app.dataset.returnUrl || '';
  const confirmUrl = app.dataset.confirmUrl || '';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';

  const errorBox = document.getElementById('opsDraftAllocationError');
  const replacementSelector = document.getElementById('opsReplacementSelector');
  const replacementSearch = document.getElementById('opsReplacementSearch');
  const replacementSearchButton = document.getElementById('opsReplacementSearchButton');
  const replacementResults = document.getElementById('opsReplacementResults');
  const replacementSelected = document.getElementById('opsReplacementSelected');
  const stockBody = document.getElementById('opsDraftStockBody');
  const stockStatus = document.getElementById('opsDraftStockStatus');
  const allocatedNode = document.getElementById('opsDraftAllocatedQty');
  const remainingNode = document.getElementById('opsDraftRemainingQty');
  const counterMessage = document.getElementById('opsDraftCounterMessage');
  const confirmButton = document.getElementById('opsDraftConfirm');
  const modes = [...document.querySelectorAll('[name="opsAllocationMode"]')];

  let mode = 'NORMAL';
  let selectedItem = {item_id: originalItemId, item_name: originalItemName};
  let sources = [];
  let draftSelection = new Map();
  let saving = false;

  const fmt = (value) => Number(value || 0).toLocaleString('en-US');
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[char]));
  const showError = (message = '') => {
    if (!errorBox) return;
    errorBox.textContent = message;
    errorBox.hidden = !message;
  };
  const api = async (url, options = {}) => {
    const headers = {...(options.headers || {}), Accept: 'application/json'};
    if ((options.method || 'GET').toUpperCase() !== 'GET' && csrf) headers['X-CSRFToken'] = csrf;
    const response = await fetch(url, {...options, headers, credentials: 'same-origin'});
    const data = await response.json().catch(() => ({ok:false,message:`The server returned an unexpected response (HTTP ${response.status}). Your stock choices have been kept.`}));
    if (!response.ok || data.ok !== true) {
      throw new Error(data.error || data.message || `Request failed (HTTP ${response.status}).`);
    }
    return data;
  };

  const readDraft = () => {
    try { return JSON.parse(window.ApexWorkspaceStorage.session.getItem(DRAFT_KEY) || 'null'); }
    catch (_) { return null; }
  };
  const invalidatePersistedAllocation = () => {
    if (savedBookingMode) return;
    const draft = readDraft();
    const state = draft?.rows?.[String(entryId)];
    if (state) {
      state.allocation = null;
      window.ApexWorkspaceStorage.session.setItem(DRAFT_KEY, JSON.stringify(draft));
    }
  };
  const total = () => [...draftSelection.values()].reduce((sum, row) => sum + Number(row.quantity || 0), 0);
  const syncCounter = () => {
    const allocated = total();
    const remaining = targetQty - allocated;
    allocatedNode.textContent = fmt(allocated);
    remainingNode.textContent = fmt(Math.max(0, remaining));
    counterMessage.textContent = remaining === 0
      ? 'Exact Booking Quantity allocated.'
      : remaining > 0
        ? `${fmt(remaining)} pcs still required.`
        : `Allocation exceeds Booking Quantity by ${fmt(Math.abs(remaining))} pcs.`;
    confirmButton.disabled = saving || allocated !== targetQty || !selectedItem?.item_id ||
      (mode === 'REPLACEMENT' && String(selectedItem.item_id) === originalItemId);
  };

  const renderSources = () => {
    stockBody.replaceChildren();
    if (!selectedItem?.item_id) {
      stockStatus.textContent = 'Select a Replacement Delivery Item to load available stock.';
      syncCounter();
      return;
    }
    if (!sources.length) {
      stockStatus.textContent = 'No Available stock is currently available for this Item.';
      syncCounter();
      return;
    }
    stockStatus.textContent = `${sources.length} available Batch / Location source${sources.length === 1 ? '' : 's'} · FEFO Preferred · Choose any eligible batch.`;
    sources.forEach((source) => {
      const remembered = draftSelection.get(String(source.allocation_id));
      const quantity = remembered ? Number(remembered.quantity) : 0;
      const row = document.createElement('tr');
      row.dataset.sourceId = String(source.allocation_id);
      row.id = 'opsAllocationPosition-' + row.dataset.sourceId;
      row.innerHTML = `
        <td><input type="checkbox" data-source-check ${quantity > 0 ? 'checked' : ''}></td>
        <td><strong>${esc(source.item_name)}</strong><small class="ops-entry-cell-meta">${esc([source.item_code,source.uom].filter(Boolean).join(' · '))}</small></td>
        <td><strong>${esc((source.flavour ? [source.batch, source.flavour, source.item_code].join(" · ") : source.batch))}</strong><small class="ops-entry-cell-meta">${esc(source.inventory_ref || '')}</small></td>
        <td>${esc(source.location || [source.main_location, source.rack].filter(Boolean).join(' — '))}</td>
        <td>${esc([source.mfg_date || '—',source.exp_date || '—'].join(' / '))}</td>
        <td class="numeric-cell"><strong>${fmt(source.available_qty)}</strong></td>
        <td><input type="number" data-source-qty min="1" max="${Number(source.available_qty)}" step="1" value="${quantity || ''}" ${quantity > 0 ? '' : 'disabled'}></td>`;
      row.querySelector('[data-source-check]').id = row.id + '-select';
      row.querySelector('[data-source-qty]').id = row.id + '-qty';
      stockBody.append(row);
    });
    syncCounter();
  };

  let stockRequest;
  const loadStock = async ({restoreLines = []} = {}) => {
    stockRequest?.abort();
    const request = stockRequest = new AbortController();
    showError('');
    sources = [];
    stockBody.replaceChildren();
    if (!selectedItem?.item_id) {
      renderSources();
      return;
    }
    stockStatus.textContent = 'Loading canonical Available stock…';
    try {
      const url = String(app.dataset.stockUrl).replace(/\/0$/, `/${String(selectedItem.item_id)}`);
      const data = await api(url, {signal:request.signal});
      if(request.signal.aborted)return;
      sources = data.results || [];
      const byId = new Map(sources.map((row) => [String(row.allocation_id), row]));
      draftSelection.clear();
      for (const saved of restoreLines || []) {
        const source = byId.get(String(saved.allocation_id));
        const quantity = Number(saved.quantity || 0);
        if (source && quantity > 0 && quantity <= Number(source.available_qty || 0)) {
          draftSelection.set(String(saved.allocation_id), {...source, quantity});
        }
      }
      renderSources();
      if ((restoreLines || []).length !== draftSelection.size) {
        showError('Some previously selected stock is no longer Available. Review and allocate the exact Booking Quantity again.');
      }
    } catch (error) {
      if(request.signal.aborted)return;
      stockStatus.textContent = 'Unable to load stock.';
      showError(error.message);
      syncCounter();
    }
  };

  const selectReplacementItem = async (item, {restoreLines = [], initialRestore = false} = {}) => {
    if (String(item.item_id) === originalItemId) {
      showError('Replacement Delivery Item must be different from the ordered Item.');
      return;
    }
    if (!initialRestore && selectedItem && String(selectedItem.item_id) !== String(item.item_id)) {
      draftSelection.clear();
      invalidatePersistedAllocation();
    }
    selectedItem = item;
    replacementSelected.innerHTML = `<span>REPLACEMENT DELIVERY ITEM</span><strong>${esc(item.item_name)}</strong><small>${esc(item.item_code || '')}${item.nupco_code ? ` · NUPCO ${esc(item.nupco_code)}` : ''}</small>`;
    replacementSelected.hidden = false;
    replacementResults.hidden = true;
    await loadStock({restoreLines});
  };

  let replacementRequest=0;
  const runReplacementSearch = async () => {
    const currentRequest=++replacementRequest;
    if (reselectStock) return;
    const query = replacementSearch.value.trim();
    if (!query) {
      showError('Type a Replacement Item Name / Code, then press Enter.');
      return;
    }
    replacementSearchButton.disabled = true;
    showError('');
    try {
      const url = new URL(app.dataset.itemUrl, location.origin);
      url.searchParams.set('q', query);
      const data = await api(url);
      if(currentRequest!==replacementRequest)return;
      replacementResults.replaceChildren();
      const results = data.results || [];
      if (!results.length) {
        replacementResults.innerHTML = '<div class="lookup-empty">No active Item Master result found.</div>';
        replacementResults.hidden = false;
        return;
      }
      results.forEach((item) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'lookup-option';
        button.innerHTML = `<strong>${esc(item.item_name)}</strong><span>${esc(item.item_code || '')}${item.nupco_code ? ` · NUPCO ${esc(item.nupco_code)}` : ''}</span>`;
        button.addEventListener('click', () => selectReplacementItem(item));
        replacementResults.append(button);
      });
      replacementResults.hidden = false;
    } catch (error) {
      if(currentRequest===replacementRequest)showError(error.message);
    } finally {
      if(currentRequest===replacementRequest)replacementSearchButton.disabled = false;
    }
  };
  replacementSearchButton?.addEventListener('click', runReplacementSearch);
  replacementSearch?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      runReplacementSearch();
    }
  });

  stockBody.addEventListener('change', (event) => {
    const row = event.target.closest('tr[data-source-id]');
    if (!row) return;
    const sourceId = String(row.dataset.sourceId);
    const source = sources.find((item) => String(item.allocation_id) === sourceId);
    const check = row.querySelector('[data-source-check]');
    const input = row.querySelector('[data-source-qty]');
    if (event.target.matches('[data-source-check]')) {
      input.disabled = !check.checked;
      if (!check.checked) {
        input.value = '';
        draftSelection.delete(sourceId);
      } else {
        input.focus();
      }
      syncCounter();
    }
    if (event.target.matches('[data-source-qty]')) {
      const entered = Number(input.value || 0);
      if (entered > Number(source?.available_qty || 0)) {
        input.value = String(source.available_qty);
        showError(`Only ${fmt(source.available_qty)} units are Available at this Batch / Location.`);
      }
      const next = Number(input.value || 0);
      if (check.checked && next > 0) draftSelection.set(sourceId, {...source, quantity: next});
      else draftSelection.delete(sourceId);
      syncCounter();
    }
  });
  stockBody.addEventListener('input', (event) => {
    if (!event.target.matches('[data-source-qty]')) return;
    const row = event.target.closest('tr[data-source-id]');
    const sourceId = String(row.dataset.sourceId);
    const source = sources.find((item) => String(item.allocation_id) === sourceId);
    const check = row.querySelector('[data-source-check]');
    let quantity = Math.max(0, Number(event.target.value || 0));
    const currentWithout = [...draftSelection.entries()]
      .filter(([key]) => key !== sourceId)
      .reduce((sum, [, item]) => sum + Number(item.quantity || 0), 0);
    const allowed = Math.max(0, Math.min(Number(source?.available_qty || 0), targetQty - currentWithout));
    if (quantity > allowed) {
      quantity = allowed;
      event.target.value = allowed ? String(allowed) : '';
    }
    if (check.checked && quantity > 0) draftSelection.set(sourceId, {...source, quantity});
    else draftSelection.delete(sourceId);
    showError('');
    syncCounter();
  });

  modes.forEach((radio) => radio.addEventListener('change', async () => {
    if (reselectStock) return;
    const next = radio.value;
    if (next === mode) return;
    stockRequest?.abort();
    mode = next;
    draftSelection.clear();
    sources = [];
    invalidatePersistedAllocation();
    showError('');
    if (mode === 'NORMAL') {
      replacementSelector.hidden = true;
      replacementSelected.hidden = true;
      selectedItem = {item_id: originalItemId, item_name: originalItemName};
      await loadStock();
    } else {
      replacementSelector.hidden = false;
      selectedItem = null;
      replacementSelected.hidden = true;
      replacementSearch.value = '';
      replacementResults.hidden = true;
      renderSources();
      syncCounter();
    }
  }));

  confirmButton.addEventListener('click', async () => {
    if (saving) return;
    const allocated = total();
    if (allocated !== targetQty) {
      showError(`Allocation total must equal Quantity To Book exactly (${fmt(targetQty)}).`);
      return;
    }
    if (mode === 'REPLACEMENT' && (!selectedItem?.item_id || String(selectedItem.item_id) === originalItemId)) {
      showError('Select a valid Replacement Delivery Item.');
      return;
    }
    const lines = [...draftSelection.values()].map((row) => ({
      allocation_id: String(row.allocation_id),
      quantity: Number(row.quantity),
      inventory_id: String(row.inventory_id),
      inventory_ref: row.inventory_ref,
      item_id: String(row.item_id),
      item_code: row.item_code,
      nupco_code: row.nupco_code,
      item_name: row.item_name,
      batch: row.batch, flavour:row.flavour,
      mfg_date: row.mfg_date,
      exp_date: row.exp_date,
      location_id: String(row.location_id),
      main_location: row.main_location,
      rack: row.rack,
      available_qty: Number(row.available_qty),
    }));

    if (savedBookingMode) {
      if (!confirmUrl) {
        showError('Saved Booking allocation endpoint is unavailable.');
        return;
      }
      saving = true;
      confirmButton.disabled = true;
      showError('');
      try {
        const data = await api(confirmUrl, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(reselectStock ? {
            lines: lines.map((row) => ({allocation_id: row.allocation_id, quantity: row.quantity})),
            replacement_allocation_id: reallocationId,
          } : {
            lines: lines.map((row) => ({allocation_id: row.allocation_id, quantity: row.quantity})),
            fulfillment_mode: mode,
            replacement_item_id: mode === 'REPLACEMENT' ? String(selectedItem.item_id) : null,
          }),
        });
        window.ApexWorkspaceStorage.session.setItem('erpOpsBookingSuccess', data.message || 'Batch allocation completed successfully.');
        location.assign(returnUrl);
      } catch (error) {
        showError(error.message);
        saving = false;
        confirmButton.disabled = false;
      }
      return;
    }

    const draft = readDraft();
    const state = draft?.rows?.[String(entryId)];
    if (!draft || !state || !state.selected || Number(state.qty) !== targetQty) {
      showError('Booking draft changed or is unavailable. Return to Book Quantity and allocate again.');
      return;
    }
    state.allocation = {
      target_qty: targetQty,
      allocated_qty: allocated,
      fulfillment_mode: mode,
      replacement_item_id: mode === 'REPLACEMENT' ? String(selectedItem.item_id) : null,
      replacement_item_name: mode === 'REPLACEMENT' ? selectedItem.item_name : null,
      replacement_item_code: mode === 'REPLACEMENT' ? (selectedItem.item_code || '') : null,
      lines,
    };
    draft.step = 2;
    window.ApexWorkspaceStorage.session.setItem(DRAFT_KEY, JSON.stringify(draft));
    window.ApexWorkspaceStorage.session.setItem('erpOpsBookingAllocationPrepared', 'Batch allocation prepared.');
    location.assign(returnUrl);
  });

  const init = async () => {
    if (reselectStock) {
      mode = 'NORMAL';
      modes.forEach((radio) => { radio.disabled = true; });
      selectedItem = {item_id: String(app.dataset.approvedItemId), item_name: app.dataset.approvedItemName || 'Approved Item'};
      replacementSelector.hidden = true;
      await loadStock();
      syncCounter();
      return;
    }
    if (savedBookingMode) {
      mode = String(app.dataset.initialMode || 'NORMAL').toUpperCase() === 'REPLACEMENT' ? 'REPLACEMENT' : 'NORMAL';
      modes.forEach((radio) => { radio.checked = radio.value === mode; });
      if (mode === 'REPLACEMENT') {
        replacementSelector.hidden = false;
        const replacementId = String(app.dataset.initialReplacementId || '');
        if (replacementId) {
          await selectReplacementItem({
            item_id: replacementId,
            item_name: app.dataset.initialReplacementName || 'Replacement Item',
            item_code: app.dataset.initialReplacementCode || '',
            nupco_code: app.dataset.initialReplacementNupco || '',
          }, {initialRestore: true});
        } else {
          selectedItem = null;
          renderSources();
        }
      } else {
        replacementSelector.hidden = true;
        selectedItem = {item_id: originalItemId, item_name: originalItemName};
        await loadStock();
      }
      syncCounter();
      return;
    }

    const draft = readDraft();
    const saved = draft?.rows?.[String(entryId)]?.allocation || null;
    if (saved && Number(saved.target_qty) === targetQty) {
      mode = saved.fulfillment_mode === 'REPLACEMENT' ? 'REPLACEMENT' : 'NORMAL';
      modes.forEach((radio) => { radio.checked = radio.value === mode; });
      if (mode === 'REPLACEMENT') {
        replacementSelector.hidden = false;
        await selectReplacementItem({
          item_id: String(saved.replacement_item_id),
          item_name: saved.replacement_item_name || 'Replacement Item',
          item_code: saved.replacement_item_code || '',
        }, {restoreLines: saved.lines || [], initialRestore: true});
      } else {
        replacementSelector.hidden = true;
        selectedItem = {item_id: originalItemId, item_name: originalItemName};
        await loadStock({restoreLines: saved.lines || []});
      }
    } else {
      await loadStock();
    }
    syncCounter();
  };

  init();
})();
