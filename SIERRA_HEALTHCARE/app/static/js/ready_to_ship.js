/* Ready quantities are current form data only. No business values are persisted
 * in browser storage and every review/confirmation is authorized by the server. */
(() => {
  'use strict';
  const MAX = 9223372036854775807n;
  const message = (node, text) => { if (node) { node.textContent = text || ''; node.hidden = !text; } };
  const request = async (url, payload) => {
    const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store',
      ...(payload ? {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''}, body: JSON.stringify(payload)} : {})});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.message || data.error || 'The request could not be completed. Refresh and try again.');
      error.status = response.status; throw error;
    }
    return data;
  };
  const quantity = value => {
    const text = String(value || '').trim();
    if (!/^[0-9]+$/.test(text)) throw Error('Enter a whole-number quantity for every selected line.');
    const number = BigInt(text);
    if (number < 1n || number > MAX) throw Error('Selected quantities must be greater than zero and within the supported range.');
    return number;
  };
  const format = value => { try { return BigInt(String(value ?? '0')).toLocaleString(); } catch (_) { return String(value ?? '—'); } };
  const tableCell = (row, text, key, className = '') => {
    const cell = row.insertCell(); cell.textContent = text ?? '—'; cell.dataset.layoutColumn = key; cell.className = className; return cell;
  };

  const picker = document.getElementById('readySupplierPicker');
  if (picker) {
    const search = document.getElementById('readySupplierSearch');
    const results = document.getElementById('readySupplierResults');
    const error = document.getElementById('readySupplierMessage');
    let serial = 0, controller = null, timer = null, appliedSupplierQuery='';
    const loadSuppliers = async (page = 1, query = appliedSupplierQuery) => {
      const ticket = ++serial; controller?.abort(); controller = new AbortController();
      const url = new URL(picker.dataset.lookupUrl, location.href);
      url.searchParams.set('q', query); url.searchParams.set('page', String(page));
      message(error, ''); results.hidden = false; search.setAttribute('aria-expanded', 'true');
      results.textContent = 'Loading Suppliers…';
      try {
        const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
        const data = await response.json(); if (ticket !== serial) return;
        if (!response.ok || data.ok === false) throw Error(data.message || 'Supplier access could not be checked.');
        appliedSupplierQuery=query;results.replaceChildren();
        for (const supplier of data.items || []) {
          const button = document.createElement('button'); button.type = 'button';
          button.className = 'supplier-option-card'; button.setAttribute('role', 'option');
          button.dataset.supplierId = String(supplier.id);
          const label = document.createElement('strong'); label.textContent = supplier.text;
          button.append(label); button.addEventListener('click', () => {
            const target = new URL(picker.dataset.dispatchUrl, location.href);
            target.searchParams.set('supplier_id', String(supplier.id)); location.assign(target);
          }); results.append(button);
        }
        if (!(data.items || []).length) {
          const empty = document.createElement('p'); empty.className = 'stock-empty-note';
          empty.textContent = 'No authorized Suppliers with active Ready Items match this search.'; results.append(empty);
        }
        if (Number(data.pages||1)>1) {
          const navigation=document.createElement('div');
          window.ApexPagination.mount(navigation,{page:data.page,pages:data.pages,total:data.total,recordLabel:'Suppliers',onPageChange:loadSuppliers});
          results.append(navigation);
        }
      } catch (failure) {
        if (ticket === serial && failure.name !== 'AbortError') { results.replaceChildren(); results.hidden = true; search.setAttribute('aria-expanded', 'false'); message(error, failure.message); }
      }
    };
    document.getElementById('readySupplierForm').addEventListener('submit', event => { event.preventDefault(); clearTimeout(timer); void loadSuppliers(1,search.value.trim()); });
    search.addEventListener('input', () => {clearTimeout(timer);serial++;controller?.abort();results.hidden=true;search.setAttribute('aria-expanded','false');});
    
    search.addEventListener('keydown', event => {
      if (event.key === 'Escape') { results.hidden = true; search.setAttribute('aria-expanded', 'false'); }
      if (event.key === 'ArrowDown') { event.preventDefault(); results.querySelector('[role="option"]')?.focus(); }
    });
    // The controls become usable only after their actual handlers are bound.
    // This also protects native form restoration while deferred scripts load.
    search.disabled = false;
    picker.querySelector('button[type="submit"]').disabled = false;
    picker.dataset.readyInitialized = 'true';
    // Result lookup starts only with the explicit Search form.
  }

  const editor = document.getElementById('readyEditor');
  const reviewButton = document.getElementById('readyReviewButton');
  if (!editor || !reviewButton) return;
  const mode = editor.dataset.readyMode;
  const error = document.getElementById('readyMessage');
  const reviewError = document.getElementById('readyReviewMessage');
  const review = document.getElementById('readyReview');
  const confirm = document.getElementById('readyConfirm');
  const draft = new Map();
  let token = null, busy = false, pageSerial = 0, controller = null;

  const validDay = value => {
    if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value || '')) return false;
    const day = new Date(`${value}T00:00:00Z`);
    return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === value && !value.startsWith('0000');
  };
  const batchValues = row => [...row.querySelectorAll('[data-batch-row]')].map(batch => ({
    batch_number: batch.querySelector('[data-batch-number]').value.trim(),
    mfg_date: batch.querySelector('[data-batch-mfg]').value,
    exp_date: batch.querySelector('[data-batch-exp]').value,
    quantity: batch.querySelector('[data-batch-qty]').value.trim(),
    auto_qty: batch.querySelector('[data-batch-qty]').dataset.autoQty === 'true'
  }));
  const batchTotals = row => {
    const target = row.querySelector('[data-batch-total]'); if (!target) return;
    const batches = batchValues(row), requested = row.querySelector('[data-ready-qty]').value.trim();
    const total = batches.reduce((sum, batch) => sum + (/^[0-9]+$/.test(batch.quantity) ? BigInt(batch.quantity) : 0n), 0n);
    const expected = /^[0-9]+$/.test(requested) ? BigInt(requested) : 0n;
    target.textContent = `Batch Total: ${format(total)} / ${format(expected)}${total === expected ? '' : ` · Difference: ${format(total - expected)}`}`;
    target.classList.toggle('is-error', total !== expected);
  };
  const renderBatches = (row, batches) => {
    const host = row.querySelector('[data-batch-rows]'); if (!host) return;
    host.replaceChildren();
    for (const [index, value] of batches.entries()) {
      const batch = document.createElement('div'); batch.className = 'ready-batch-row'; batch.dataset.batchRow = '';
      for (const [key, label, type, attr] of [
        ['batch_number', 'Batch Number', 'text', 'batchNumber'], ['mfg_date', 'MFG', 'date', 'batchMfg'],
        ['exp_date', 'EXP', 'date', 'batchExp'], ['quantity', 'Batch Quantity', 'text', 'batchQty']]) {
        const input = document.createElement('input'); input.type = type; input.dataset[attr] = '';
        input.setAttribute('aria-label', `${label} ${index + 1}`); input.value = value[key] || '';
        if (key === 'batch_number') input.maxLength = 128;
        if (key === 'quantity') { input.inputMode = 'numeric'; input.pattern = '[0-9]*'; input.maxLength = 19;
          input.className = 'ready-quantity'; input.dataset.autoQty = String(value.auto_qty === true); }
        batch.append(input);
      }
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'btn btn-ghost ready-remove-batch';
      remove.textContent = 'Remove Batch'; remove.dataset.removeBatch = ''; remove.disabled = batches.length === 1;
      remove.setAttribute('aria-label', `Remove Batch ${index + 1}`); batch.append(remove); host.append(batch);
    }
    batchTotals(row);
  };
  const initializeBatches = () => editor.querySelectorAll('[data-ready-row]').forEach(row => {
    if (row.querySelector('[data-ready-batches]') && !row.querySelector('[data-batch-row]')) {
      renderBatches(row, [{batch_number: '', mfg_date: '', exp_date: '', quantity: row.dataset.maxQty, auto_qty: true}]);
    }
  });
  const draftCount = () => {
    const selected = [...draft.values()].filter(row => row.selected), count = selected.length;
    const total = selected.reduce((sum,row)=>sum+(/^[0-9]+$/.test(row.value)?BigInt(row.value):0n),0n);
    document.getElementById('readyDraftCount').textContent = `${count} line${count === 1 ? '' : 's'} selected · ${format(total)} PCS`;
  };
  const capture = () => {
    editor.querySelectorAll('[data-ready-row]').forEach(row => {
      const checkbox = row.querySelector('[data-ready-check]'), input = row.querySelector('[data-ready-qty]');
      if (!checkbox || !input) return;
      draft.set(row.dataset.lineId, {id: row.dataset.lineId, value: input.value.trim(), selected: checkbox.checked, max: row.dataset.maxQty, readyDate: row.querySelector('[data-ready-date]')?.value || '', batches: batchValues(row)});
    });
    draftCount();
  };
  const restore = () => {
    editor.querySelectorAll('[data-ready-row]').forEach(row => {
      const value = draft.get(row.dataset.lineId); if (!value) return;
      const checkbox = row.querySelector('[data-ready-check]'), input = row.querySelector('[data-ready-qty]');
      if (checkbox && input) {
        checkbox.checked = value.selected; input.value = value.value; value.max = row.dataset.maxQty;
        const day = row.querySelector('[data-ready-date]'); if (day) day.value = value.readyDate || '';
        if (mode === 'dispatch') renderBatches(row, value.batches);
      }
    });
    capture();
  };
  const selectedRows = () => {
    capture(); const rows = [];
    for (const row of draft.values()) {
      if (!row.selected) continue;
      const number = quantity(row.value);
      if (number > BigInt(row.max || '0')) throw Error('A selected quantity exceeds its displayed available balance. Refresh the lines or reduce the quantity.');
      const selected = {[mode === 'stage' ? 'purchase_order_line_id' : 'ready_line_id']: row.id, quantity: number.toString()};
      if (mode === 'stage') {
        if (!validDay(row.readyDate)) throw Error('Enter a valid Ready Date in the same row as every selected Quantity to Add.');
        selected.ready_date = row.readyDate;
      }
      if (mode === 'dispatch') {
        if (!row.batches.length) throw Error('Enter at least one batch for every selected Ready entry.');
        let total = 0n;
        selected.batches = row.batches.map(batch => {
          if (!batch.batch_number) throw Error('Enter a Batch Number for every selected batch.');
          if (!validDay(batch.mfg_date) || !validDay(batch.exp_date)) throw Error('Enter valid MFG and EXP dates for every selected batch.');
          if (batch.exp_date <= batch.mfg_date) throw Error('EXP must be after MFG for every batch.');
          const count = quantity(batch.quantity); total += count;
          return {batch_number: batch.batch_number, mfg_date: batch.mfg_date, exp_date: batch.exp_date, quantity: count.toString()};
        });
        if (total !== number) throw Error(`Batch total ${format(total)} must equal Quantity to Dispatch ${format(number)}. Difference: ${format(total - number)}.`);
      }
      rows.push(selected);
    }
    if (!rows.length) throw Error('Select at least one line and enter its quantity.');
    if (rows.length > 200) throw Error('Review no more than 200 lines in one operation.');
    return rows;
  };
  const setBusy = value => {
    busy = value; reviewButton.disabled = value; confirm.disabled = value; editor.setAttribute('aria-busy', String(value));
  };
  editor.addEventListener('input', event => {
    const input = event.target.closest('[data-ready-qty]');
    if (input) {
      const row = input.closest('[data-ready-row]'), checkbox = row.querySelector('[data-ready-check]');
      if (input.value.trim() && checkbox) checkbox.checked = true;
      const batches = row.querySelectorAll('[data-batch-row]');
      if (batches.length === 1) { const batchQty = batches[0].querySelector('[data-batch-qty]');
        if (batchQty.dataset.autoQty === 'true') batchQty.value = input.value; }
      batchTotals(row);
      try { const n = quantity(input.value); input.setAttribute('aria-invalid', String(n > BigInt(row.dataset.maxQty || '0'))); }
      catch (_) { input.setAttribute('aria-invalid', String(Boolean(input.value.trim()))); }
    }
    const batchInput = event.target.closest('[data-batch-row] input');
    if (batchInput) {
      if (batchInput.matches('[data-batch-qty]')) batchInput.dataset.autoQty = 'false';
      const row = batchInput.closest('[data-ready-row]'); row.querySelector('[data-ready-check]').checked = true; batchTotals(row);
    }
    token = null; capture();
  });
  editor.addEventListener('change', () => { token = null; capture(); });

  const loadPage = async url => {
    if (busy) return;
    capture(); token = null; const serial = ++pageSerial;
    controller?.abort(); controller = new AbortController(); setBusy(true); message(error, '');
    const loading = window.ApexModuleLoading?.begin({host: editor.querySelector('.table-wrap'), label: mode === 'stage' ? 'Ready to Ship' : 'Ready Entries', key: 'ready-table', retry: () => loadPage(url)});
    try {
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal, erpSkipLoading: true});
      const html = await response.text(); if (serial !== pageSerial) return;
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const nextBody = doc.getElementById('readyLineBody'), nextPagination = doc.getElementById('readyLinePagination');
      if (!response.ok || !nextBody || !nextPagination) {
        if ([401, 403].includes(response.status)) { draft.clear(); document.getElementById('readyLineBody').replaceChildren(); draftCount(); }
        throw Error(doc.querySelector('.hero-strip p')?.textContent || 'Current line access could not be refreshed. Reload the page.');
      }
      document.getElementById('readyLineBody').replaceChildren(...nextBody.childNodes);
      document.getElementById('readyLinePagination').replaceChildren(...nextPagination.childNodes);
      editor.querySelectorAll('[data-ready-check], [data-ready-qty], [data-ready-date]').forEach(input => { input.disabled = false; });
      history.replaceState(null, '', url); initializeBatches(); restore(); window.ApexTableLayouts?.refresh(); loading?.done();
    } catch (failure) { if (failure.name !== 'AbortError') { message(error, failure.message); loading?.fail(failure); } else loading?.cancel(); }
    finally { if (serial === pageSerial) setBusy(false); else loading?.cancel(); }
  };
  editor.addEventListener('click', event => {
    const add = event.target.closest('[data-add-batch]'), remove = event.target.closest('[data-remove-batch]');
    if (add || remove) {
      event.preventDefault(); if (busy) return;
      const row = (add || remove).closest('[data-ready-row]'); const batches = batchValues(row);
      if (add) {
        if (batches.length >= 100) { message(error, 'Use no more than 100 batches per Ready entry.'); return; }
        batches.push({batch_number: '', mfg_date: '', exp_date: '', quantity: '', auto_qty: false});
      } else if (batches.length > 1) batches.splice([...row.querySelectorAll('[data-batch-row]')].indexOf(remove.closest('[data-batch-row]')), 1);
      renderBatches(row, batches); row.querySelector('[data-ready-check]').checked = true; token = null; capture(); return;
    }
    const link = event.target.closest('#readyLinePagination a[href]'); if (!link) return;
    event.preventDefault(); void loadPage(link.href);
  });
  editor.querySelector('.ready-lines-search')?.addEventListener('submit', event => {
    event.preventDefault(); const url = new URL(location.href); url.searchParams.delete('page');
    for (const [key, value] of new FormData(event.target)) url.searchParams.set(key, value);
    void loadPage(url);
  });

  // Full PO is a read-only snapshot, not a staging transaction. Selection is
  // copied into the same cross-page draft only after the common date is valid.
  const fullButton = document.getElementById('readyFullPo');
  const restoreFull = document.getElementById('readyRestoreFull');
  const clearSelection = document.getElementById('readyClearSelection');
  const dateDialog = document.getElementById('readyDateDialog');
  let fullSnapshot = null;
  const prepareFull = async () => {
    if (busy || !editor.dataset.fullPoUrl) return;
    setBusy(true); message(error, '');
    try {
      const result = await request(editor.dataset.fullPoUrl);
      if (!result.lines?.length) { message(error,result.message || 'This PO has no remaining confirmed quantity eligible for Ready to Ship.'); return; }
      fullSnapshot = result;
      document.getElementById('readyFullSummary').textContent = `${result.line_count} lines · ${format(result.total_quantity)} PCS`;
      message(document.getElementById('readyDateMessage'),''); dateDialog.showModal();
      document.getElementById('readyCommonDate').focus();
    } catch (failure) { message(error,failure.message); }
    finally { setBusy(false); }
  };
  fullButton?.addEventListener('click',prepareFull);
  restoreFull?.addEventListener('click',prepareFull);
  document.getElementById('readyDateCancel')?.addEventListener('click',()=>dateDialog.close());
  document.getElementById('readyCommonDateForm')?.addEventListener('submit', event => {
    event.preventDefault(); const day = document.getElementById('readyCommonDate').value;
    if (!validDay(day) || !fullSnapshot) { message(document.getElementById('readyDateMessage'),'Choose a valid Ready Date.'); return; }
    draft.clear(); token = null;
    for (const line of fullSnapshot.lines) draft.set(String(line.purchase_order_line_id),{
      id:String(line.purchase_order_line_id),value:line.eligible_qty,max:line.eligible_qty,
      selected:true,readyDate:day,batches:[]
    });
    editor.querySelectorAll('[data-ready-check]').forEach(input=>{input.checked=false;});
    restore(); dateDialog.close();
    // Clear a page filter so the prepared quantities can be inspected and edited.
    const search=editor.querySelector('input[name="q"]');if(search)search.value='';
    const url=new URL(location.href);url.searchParams.delete('q');url.searchParams.delete('page');
    void loadPage(url.href);
  });
  clearSelection?.addEventListener('click',()=>{
    if(busy)return;draft.clear();token=null;
    editor.querySelectorAll('[data-ready-check]').forEach(input=>{input.checked=false;});
    editor.querySelectorAll('[data-ready-qty], [data-ready-date]').forEach(input=>{input.value='';});capture();
  });
  [fullButton,restoreFull,clearSelection].forEach(button=>{if(button)button.disabled=false;});

  const renderReview = data => {
    if (!data.state_token || !Array.isArray(data.review?.lines) || !data.review.lines.length) throw Error('The server did not return a complete review. Refresh and review again.');
    token = data.state_token;
    const body = document.getElementById('readyReviewBody'); body.replaceChildren();
    for (const line of data.review.lines) {
      const row = body.insertRow();
      tableCell(row, line.po_ref, 'po', 'mono'); tableCell(row, line.line_number, 'line', 'mono');
      const item = tableCell(row, '', 'item'); const strong = document.createElement('strong'); strong.textContent = line.item_name || 'Item';
      const small = document.createElement('small'); small.className = 'cell-secondary'; small.textContent = [line.item_code, line.nupco_code].filter(Boolean).join(' · '); item.append(strong, small);
      if (mode === 'stage') {
        tableCell(row,format(line.accepted_confirmed_qty),'confirmed','number-cell');
        tableCell(row,format(line.already_ready_qty),'already_ready','number-cell');
        tableCell(row,format(line.committed_qty),'committed','number-cell');
      }
      tableCell(row, format(line.quantity), 'quantity', 'number-cell'); tableCell(row, line.unit || 'PCS', 'unit');
      if (mode === 'stage') tableCell(row, line.ready_date || '—', 'ready_date');
      if (mode === 'dispatch') {
        tableCell(row, line.ready_ref || '—', 'ready_ref', 'mono');
        const cell = tableCell(row, '', 'batches', 'ready-review-batches');
        for (const batch of line.batches || []) {
          const detail = document.createElement('div'); detail.textContent = `${batch.batch_number} · MFG ${batch.mfg_date} · EXP ${batch.exp_date} · Quantity ${format(batch.qty ?? batch.quantity)}`; cell.append(detail);
        }
      }
    }
    document.getElementById('readyReviewTitle').textContent = mode === 'dispatch' ? 'Review Dispatch' : mode === 'delete' ? 'Review Delete Ready Item' : mode === 'release' ? 'Review Undispatched Release' : 'Review Ready to Ship Quantities';
    document.getElementById('readyReviewDescription').textContent = mode === 'dispatch' ? 'Confirm the actual quantities leaving the supplier. Inventory will change only through Warehouse Receiving.' : mode === 'delete' ? 'Confirm voiding this undispatched Ready entry. Its original record and history will be retained.' : mode === 'release' ? 'Only the reviewed undispatched staging is released. Existing Dispatches remain unchanged.' : 'Only these quantities will be staged. Ordered Quantity and Inventory remain unchanged.';
    const metadata = document.getElementById('readyReviewMeta'); metadata.replaceChildren();
    const values = data.review;
    for (const [label, value] of [['Selected Lines', values.line_count], ['Total Quantity', values.total_quantity ? format(values.total_quantity)+' PCS' : null], ['Supplier', values.supplier_name], ['Dispatch Date', values.dispatch_date], ['ETA', values.expected_arrival_date], ['BL No', values.bl_number], ['Container', values.container_number], ['Remarks', values.remarks]]) {
      if (!value) continue;
      const box = document.createElement('div'); box.className = 'system-detail'; const caption = document.createElement('span'); caption.textContent = label; const detail = document.createElement('strong'); detail.textContent = value; box.append(caption, detail); metadata.append(box);
    }
    editor.hidden = true; review.hidden = false; message(reviewError, ''); window.ApexTableLayouts?.refresh(); review.scrollIntoView({block: 'start'});
  };
  reviewButton.addEventListener('click', async () => {
    if (busy) return;
    message(error, '');
    try {
      const payload = {rows: selectedRows(), request_key: editor.dataset.requestKey, remarks: document.getElementById('readyRemarks')?.value || ''};
      if (['release', 'delete'].includes(mode) && !payload.remarks.trim()) throw Error('Enter a reason for voiding or releasing the selected staging.');
      if (mode === 'dispatch') {
        payload.supplier_id = editor.dataset.supplierId;
        if (!payload.supplier_id) throw Error('Select the Supplier before reviewing Dispatch.');
        payload.dispatch_date = document.getElementById('readyDispatchDate')?.value;
        payload.transport_mode = editor.dataset.workflow === 'LOCAL' ? 'LOCAL' : document.getElementById('readyTransportMode')?.value;
        payload.expected_arrival_date = document.getElementById('readyEta')?.value || null;
        payload.bl_number = document.getElementById('readyBlNumber')?.value.trim() || '';
        payload.container_number = document.getElementById('readyContainerNumber')?.value.trim() || '';
        if (!payload.dispatch_date) throw Error('Enter the actual Dispatch Date.');
        if (editor.dataset.workflow !== 'LOCAL' && (!payload.expected_arrival_date || !payload.bl_number)) throw Error('International Dispatch requires ETA and BL No.');
      }
      setBusy(true); renderReview(await request(editor.dataset.reviewUrl, payload));
    } catch (failure) { token = null; message(error, failure.message); }
    finally { setBusy(false); }
  });
  document.getElementById('readyEdit').addEventListener('click', () => {
    if (busy) return; token = null; review.hidden = true; editor.hidden = false; message(error, ''); editor.scrollIntoView({block: 'start'});
  });
  confirm.addEventListener('click', async () => {
    if (busy || !token) return; setBusy(true); message(reviewError, '');
    try {
      const result = await request(editor.dataset.confirmUrl, {state_token: token});
      if (!result.redirect_url) throw Error('The action completed. Reload Ready to Ship to see its current state.');
      location.assign(result.redirect_url);
    } catch (failure) {
      message(reviewError, failure.message);
      if ([400, 401, 403, 404, 409].includes(failure.status)) { token = null; confirm.disabled = true; }
    } finally { busy = false; reviewButton.disabled = false; confirm.disabled = !token; }
  });
  editor.querySelectorAll('[data-ready-check], [data-ready-qty], [data-ready-date]').forEach(input => { input.disabled = false; });
  reviewButton.disabled = false;
  initializeBatches(); capture();
})();
