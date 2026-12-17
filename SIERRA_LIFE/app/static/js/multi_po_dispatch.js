(() => {
  const root = document.getElementById('multiPoDispatchPage');
  if (!root || !window.erpPhase4) return;
  const {fetchJson, escapeHtml, openShipmentBatchEditor} = window.erpPhase4;
  const supplierSearch = document.getElementById('mpdSupplierSearch');
  const supplierResults = document.getElementById('mpdSupplierResults');
  const selectedSupplier = document.getElementById('mpdSelectedSupplier');
  const ordersBox = document.getElementById('mpdOrders');
  const productGroups = document.getElementById('mpdProductGroups');
  const errorBox = document.getElementById('mpdError');
  const successBox = document.getElementById('mpdSuccess');
  const prev = document.getElementById('mpdPrevPage');
  const next = document.getElementById('mpdNextPage');
  const pageLabel = document.getElementById('mpdPageLabel');

  let supplier = null;
  let currentStep = 1;
  let page = 1;
  let pageState = {has_next:false, has_prev:false};
  let currentOrders = [];
  const selectedPoIds = new Set();
  const lineState = new Map();

  const fmt = n => Number(n || 0).toLocaleString();
  const showError = message => { errorBox.textContent = message || ''; errorBox.hidden = !message; };
  const clearError = () => showError('');

  function goStep(step) {
    currentStep = step;
    document.querySelectorAll('[data-mpd-step]').forEach(el => { el.hidden = Number(el.dataset.mpdStep) !== step; });
    document.querySelectorAll('[data-mpd-indicator]').forEach(el => {
      const n = Number(el.dataset.mpdIndicator);
      el.classList.toggle('active', n === step);
      el.classList.toggle('complete', n < step);
    });
    clearError();
    root.scrollIntoView({block:'start'});
  }

  function supplierUrl(q='') {
    const u = new URL(root.dataset.supplierUrl, location.origin);
    if (q) u.searchParams.set('q', q);
    return u;
  }
  let supplierSerial=0;
  async function loadSuppliers() {
    const serial=++supplierSerial;
    const term = supplierSearch.value.trim();
    supplierResults.innerHTML = '';
    if (!term) { supplierResults.hidden = true; return; }
    supplierResults.innerHTML = window.ApexModuleLoading?.localCard('Suppliers',true).outerHTML || '<div class="lookup-empty">Searching Suppliers…</div>';
    supplierResults.hidden = false;
    try {
      const data = await fetchJson(supplierUrl(term));
      if(serial!==supplierSerial||supplierSearch.value.trim()!==term)return;
      supplierResults.replaceChildren();
      (data.results || []).forEach(row => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'lookup-option supplier-option-card';
        button.innerHTML = `<span><strong>${escapeHtml(row.supplier_name)}</strong><small>${escapeHtml(row.supplier_email)}</small></span><span>${fmt(row.po_count)} Open PO${Number(row.po_count)===1?'':'s'}</span>`;
        button.addEventListener('click', () => chooseSupplier(row));
        supplierResults.appendChild(button);
      });
      if (!(data.results || []).length) supplierResults.innerHTML = '<div class="lookup-empty">No eligible Supplier found.</div>';
      supplierResults.hidden = false;
    } catch (e) { showError(e.message || 'Unable to load eligible Suppliers.'); }
  }
  supplierSearch.addEventListener('input',()=>{supplierSerial++;supplierResults.replaceChildren();supplierResults.hidden=true;});
  supplierSearch.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();void loadSuppliers();}});
  window.ApexResults?.lookupButton(supplierSearch,loadSuppliers);
  supplierSearch.addEventListener('focus', () => { if (!supplierSearch.value.trim()) { supplierResults.innerHTML = ''; supplierResults.hidden = true; } });
  document.addEventListener('click', e => { if (!root.contains(e.target)) supplierResults.hidden = true; });

  function resetSelections() {
    selectedPoIds.clear();
    lineState.clear();
    currentOrders = [];
    page = 1;
    document.getElementById('mpdSelectedPoCount').textContent = '0';
  }
  async function chooseSupplier(row) {
    const changed = supplier && Number(supplier.supplier_id) !== Number(row.supplier_id);
    if (changed && (selectedPoIds.size || lineState.size) && !(await window.erpConfirm({title:'Change Supplier?',message:'Changing Supplier will clear the selected Purchase Orders and Product quantities.',confirmText:'Change Supplier',cancelText:'Keep Current Supplier'}))) return;
    if (changed) resetSelections();
    supplier = {supplier_id:Number(row.supplier_id), supplier_name:row.supplier_name, supplier_email:row.supplier_email};
    supplierSearch.value = row.supplier_name;
    selectedSupplier.textContent = `${row.supplier_name} — ${row.supplier_email}`;
    supplierResults.innerHTML = '';
    supplierResults.hidden = true;
    clearError();
  }

  function ordersUrl() {
    const u = new URL(root.dataset.ordersUrl, location.origin);
    u.searchParams.set('supplier_id', String(supplier.supplier_id));
    u.searchParams.set('page', page);
    return u;
  }
  async function loadOrders() {
    if (!supplier) return;
    ordersBox.innerHTML = window.ApexModuleLoading?.localCard('Open Purchase Orders',true).outerHTML || '<div class="modal-loading"><span class="loading-ring"></span><span>Loading Open Purchase Orders…</span></div>';
    try {
      const data = await fetchJson(ordersUrl());
      if (data.supplier) {
        supplier = {...supplier, ...data.supplier, supplier_id:Number(data.supplier.supplier_id)};
        selectedSupplier.textContent = `${supplier.supplier_name} — ${supplier.supplier_email}`;
      }
      currentOrders = data.orders || [];
      pageState = data;
      renderOrders();
      pageLabel.textContent = `Page ${data.page || page}`;
      prev.hidden = !data.has_prev;
      next.hidden = !data.has_next;
    } catch (e) {
      ordersBox.innerHTML = '';
      showError(e.message || 'Unable to load Open Purchase Orders.');
    }
  }
  function renderOrders() {
    ordersBox.innerHTML = '';
    if (!currentOrders.length) {
      ordersBox.innerHTML = '<div class="empty-state"><strong>No eligible Open Orders on this page</strong><span>Try another page or Supplier.</span></div>';
      return;
    }
    currentOrders.forEach(po => {
      const label = document.createElement('label');
      label.className = 'mpd-order-option';
      const checked = selectedPoIds.has(Number(po.po_id));
      label.innerHTML = `<input type="checkbox" ${checked?'checked':''}><span class="mpd-order-check">✓</span><span class="mpd-order-copy"><strong class="mono">${escapeHtml(po.po_ref)}</strong><small>${fmt(po.eligible_line_count)} dispatchable Product line${Number(po.eligible_line_count)===1?'':'s'}</small></span><span class="mpd-order-remaining"><small>Remaining Quantity</small><strong>${fmt(po.remaining_qty)}</strong></span>`;
      label.querySelector('input').addEventListener('change', e => {
        const id = Number(po.po_id);
        if (e.target.checked) selectedPoIds.add(id); else selectedPoIds.delete(id);
        document.getElementById('mpdSelectedPoCount').textContent = fmt(selectedPoIds.size);
        label.classList.toggle('selected', e.target.checked);
      });
      label.classList.toggle('selected', checked);
      ordersBox.appendChild(label);
    });
    document.getElementById('mpdSelectedPoCount').textContent = fmt(selectedPoIds.size);
  }
  prev.addEventListener('click', () => { if (page > 1) { page--; loadOrders(); } });
  next.addEventListener('click', () => { if (pageState.has_next) { page++; loadOrders(); } });

  function linesUrl() {
    const u = new URL(root.dataset.linesUrl, location.origin);
    u.searchParams.set('supplier_id', String(supplier.supplier_id));
    u.searchParams.set('po_ids', [...selectedPoIds].sort((a,b)=>a-b).join(','));
    return u;
  }
  async function loadSelectedLines() {
    productGroups.innerHTML = window.ApexModuleLoading?.localCard('PO Items',true).outerHTML || '<div class="modal-loading"><span class="loading-ring"></span><span>Loading selected PO Products…</span></div>';
    const data = await fetchJson(linesUrl());
    const validLineIds = new Set();
    productGroups.innerHTML = '';
    (data.orders || []).forEach(po => {
      const section = document.createElement('section');
      section.className = 'mpd-product-group';
      section.innerHTML = `<div class="mpd-product-group-head"><strong class="mono">${escapeHtml(po.po_ref)}</strong><span>${fmt(po.remaining_qty)} remaining</span></div><div class="mpd-product-lines"></div>`;
      const box = section.querySelector('.mpd-product-lines');
      (po.lines || []).forEach(line => {
        const id = Number(line.purchase_order_line_id);
        validLineIds.add(id);
        const prior = lineState.get(id) || {};
        const state = {...line, po_id:po.po_id, po_ref:po.po_ref, qty:Number(prior.qty || 0), batches:Array.isArray(prior.batches)?prior.batches.map(b=>({...b})):[]};
        lineState.set(id, state);
        const row = document.createElement('div');
        row.className = 'mpd-product-line';
        row.dataset.lineId = id;
        row.innerHTML = `<div class="mpd-product-identity"><strong>${escapeHtml(line.item_name)}</strong><small><span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><div class="mpd-line-metric"><span>Confirmed</span><strong>${fmt(line.confirmed_qty)}</strong></div><div class="mpd-line-metric"><span>Cancelled</span><strong>${fmt(line.cancelled_qty)}</strong></div><div class="mpd-line-metric"><span>Dispatched</span><strong>${fmt(line.already_dispatched_qty)}</strong></div><div class="mpd-line-metric"><span>Remaining</span><strong>${fmt(line.remaining_dispatch)}</strong></div><div class="mpd-line-entry-stack"><label class="mpd-qty-field"><span>Dispatch Now</span><input type="text" inputmode="numeric" pattern="[0-9]+" value="${state.qty || ''}" placeholder="0"><small>Remaining After <b class="mpd-remaining-after">${fmt(Number(line.remaining_dispatch)-state.qty)}</b></small></label><button class="btn btn-secondary btn-small mpd-batch-button" type="button" data-mpd-batch>＋ Add Batch</button><small class="mpd-batch-summary" data-mpd-batch-summary>Batch entry optional</small></div>`;
        const input = row.querySelector('input');
        const after = row.querySelector('.mpd-remaining-after');
        const batchButton=row.querySelector('[data-mpd-batch]');
        const batchSummary=row.querySelector('[data-mpd-batch-summary]');
        const batchTotal=()=>state.batches.reduce((sum,b)=>sum+( /^\d+$/.test(String(b.qty||'')) ? Number(b.qty) : 0),0);
        const paintBatch=()=>{batchButton.textContent=state.batches.length?`View / Edit Batches (${state.batches.length})`:'＋ Add Batch';batchSummary.textContent=state.batches.length?`${fmt(batchTotal())} / ${fmt(state.qty)} pcs`:'Batch entry optional';batchSummary.classList.toggle('is-invalid',Boolean(state.batches.length&&batchTotal()!==Number(state.qty||0)));};
        const recalc = () => {
          input.value = input.value.replace(/[^0-9]/g, '');
          const qty = Number(input.value || 0);
          const remainingAfter = Number(line.remaining_dispatch) - qty;
          state.qty = qty;
          lineState.set(id, state);
          after.textContent = fmt(remainingAfter);
          row.classList.toggle('quantity-overage', remainingAfter < 0);
          after.classList.toggle('negative-quantity', remainingAfter < 0);
          paintBatch();
        };
        batchButton.addEventListener('click',()=>{const qty=Number(state.qty||0);if(!qty){showError(`Enter Dispatch Now quantity for ${line.item_name} before adding Batch Details.`);input.focus();return;}openShipmentBatchEditor({title:state.batches.length?'Edit Batch Details':'Add Batch Details',itemName:line.item_name,shipmentQty:qty,batches:state.batches,editable:true,onSave:rows=>{state.batches=rows.map(b=>({...b}));lineState.set(id,state);paintBatch();}});});
        input.addEventListener('input', recalc);
        input.addEventListener('wheel', () => input.blur(), {passive:true});
        recalc();
        box.appendChild(row);
      });
      productGroups.appendChild(section);
    });
    [...lineState.keys()].forEach(id => { if (!validLineIds.has(id)) lineState.delete(id); });
  }

  function selectedLines() {
    return [...lineState.values()].filter(line => Number(line.qty || 0) > 0);
  }
  function validateLines() {
    const lines = selectedLines();
    if (!lines.length) throw new Error('Enter a Dispatch Now quantity for at least one Product.');
    for (const line of lines) {
      if (!Number.isInteger(Number(line.qty)) || Number(line.qty) <= 0) throw new Error('Dispatch Quantity must be a whole number greater than zero.');
      if (Number(line.qty) > Number(line.remaining_dispatch)) throw new Error(`${line.po_ref} / ${line.item_name} exceeds Remaining to Dispatch by ${fmt(Number(line.qty)-Number(line.remaining_dispatch))}.`);
      if ((line.batches||[]).length) { const total=(line.batches||[]).reduce((sum,b)=>sum+Number(b.qty||0),0); if(total!==Number(line.qty)) throw new Error(`${line.po_ref} / ${line.item_name} Batch total ${fmt(total)} must match Dispatch Quantity ${fmt(line.qty)}.`); }
    }
    return lines;
  }

  function renderReview() {
    const lines = validateLines();
    const mode = document.getElementById('mpdMode').value;
    const dispatchDate = document.getElementById('mpdDispatchDate').value;
    const eta = document.getElementById('mpdEta').value;
    const blNumber = document.getElementById('mpdBlNumber').value.trim();
    const containerNumber = document.getElementById('mpdContainerNumber').value.trim();
    if (!mode || !dispatchDate || !eta) throw new Error('Mode, Dispatch Date and ETA are required.');
    if (!blNumber) throw new Error('BL No is required.');
    if (eta < dispatchDate) throw new Error('ETA cannot be earlier than Dispatch Date.');
    document.getElementById('mpdReviewSupplier').innerHTML = `<div><span>Supplier</span><strong>${escapeHtml(supplier.supplier_name)}</strong><small>${escapeHtml(supplier.supplier_email)}</small></div><div><span>Mode</span><strong>${escapeHtml(mode === 'AIR' ? 'Air' : 'Sea')}</strong></div><div><span>BL No</span><strong class="mono">${escapeHtml(blNumber)}</strong></div><div><span>Container</span><strong class="mono">${escapeHtml(containerNumber||'—')}</strong></div>`;
    const byPo = new Map();
    lines.forEach(line => { if (!byPo.has(line.po_ref)) byPo.set(line.po_ref, []); byPo.get(line.po_ref).push(line); });
    document.getElementById('mpdReviewBody').innerHTML = lines.map(row => `<tr><td class="mono mpd-review-po">${escapeHtml(row.po_ref)}</td><td><span class="mpd-review-product" title="${escapeHtml(row.item_name)}">${escapeHtml(row.item_name)}</span></td><td class="mono mpd-review-code">${escapeHtml(row.item_code||'—')}</td><td class="number-cell mpd-review-qty">${fmt(row.qty)}</td></tr>`).join('');
    document.getElementById('mpdTotalPos').textContent = fmt(byPo.size);
    document.getElementById('mpdTotalLines').textContent = fmt(lines.length);
    document.getElementById('mpdTotalQty').textContent = fmt(lines.reduce((sum,row)=>sum+Number(row.qty),0));
    return lines;
  }

  document.getElementById('mpdSupplierContinue').addEventListener('click', async () => {
    if (!supplier) return showError('Select an eligible Supplier first.');
    document.getElementById('mpdPoSupplierLabel').textContent = `${supplier.supplier_name} — select one or more eligible Open Purchase Orders.`;
    goStep(2); await loadOrders();
  });
  document.getElementById('mpdOrdersContinue').addEventListener('click', async () => {
    if (!selectedPoIds.size) return showError('Select at least one Open Purchase Order.');
    clearError();
    try { await loadSelectedLines(); goStep(3); } catch (e) { showError(e.message); }
  });
  document.getElementById('mpdProductsContinue').addEventListener('click', () => {
    clearError(); try { validateLines(); goStep(4); } catch (e) { showError(e.message); }
  });
  document.getElementById('mpdDispatchContinue').addEventListener('click', () => {
    clearError(); try { renderReview(); goStep(5); } catch (e) { showError(e.message); }
  });
  document.querySelectorAll('[data-mpd-back]').forEach(button => button.addEventListener('click', () => goStep(Number(button.dataset.mpdBack))));

  document.getElementById('mpdConfirm').addEventListener('click', async () => {
    clearError(); successBox.hidden = true;
    let lines;
    try { lines = renderReview(); } catch (e) { return showError(e.message); }
    const button = document.getElementById('mpdConfirm');
    button.disabled = true;
    button.textContent = 'Creating…';
    try {
      const data = await fetchJson(root.dataset.confirmUrl, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({
          supplier_id:supplier.supplier_id,
          transport_mode:document.getElementById('mpdMode').value,
          dispatch_date:document.getElementById('mpdDispatchDate').value,
          expected_arrival_date:document.getElementById('mpdEta').value,
          bl_number:document.getElementById('mpdBlNumber').value.trim(),
          container_number:document.getElementById('mpdContainerNumber').value.trim(),
          lines:lines.map(line=>({purchase_order_line_id:Number(line.purchase_order_line_id), dispatched_qty:Number(line.qty), batches:(line.batches||[]).map(b=>({...b}))})),
        }),
      });
      successBox.innerHTML = `<strong>${escapeHtml(data.message)}</strong><span class="mpd-success-refs">DSP <b class="mono">${escapeHtml(data.dispatch_ref||'')}</b> · SHP <b class="mono">${escapeHtml(data.shipment_ref||'')}</b></span>`;
      successBox.hidden = false;
      document.querySelectorAll('[data-mpd-step]').forEach(el=>el.hidden=true);
      document.querySelectorAll('[data-mpd-indicator]').forEach(el=>el.classList.add('complete'));
    } catch (e) {
      showError(e.message || 'Multi PO Dispatch could not be created. Nothing was saved.');
    } finally {
      button.disabled = false;
      button.textContent = 'Confirm Multi PO Dispatch';
    }
  });

  goStep(1);
})();
