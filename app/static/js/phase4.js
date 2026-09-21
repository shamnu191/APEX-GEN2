(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const money = (value) => Number(value || 0).toLocaleString('en-US');
  const fetchJson = async (url, options = {}) => {
    const headers = { Accept: 'application/json', ...(options.headers || {}) };
    if ((options.method || 'GET').toUpperCase() !== 'GET') headers['X-CSRFToken'] = csrfToken;
    const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store', ...options, headers });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data?.ok === false) throw new Error(data?.message || `Request failed (HTTP ${response.status}).`);
    return data;
  };
  const debounce = (fn, delay = 220) => { let timer; return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), delay); }; };
  const setModal = (modal, open) => {
    if (!modal) return;
    modal.classList.toggle('open', open);
    modal.setAttribute('aria-hidden', open ? 'false' : 'true');
    document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open')));
  };
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const toast = (message) => {
    if (!message) return;
    let box = document.getElementById('phase4Toast');
    if (!box) { box = document.createElement('div'); box.id = 'phase4Toast'; box.className = 'phase4-toast'; document.body.append(box); }
    box.textContent = message; box.classList.add('show'); setTimeout(() => box.classList.remove('show'), 3500);
  };
  const successReload = (message) => { sessionStorage.setItem('phase4Toast', message || 'Saved successfully.'); window.location.reload(); };
  const timelineHtml = (steps = []) => {
    const lastDone = steps.reduce((last, step, index) => step.done ? index : last, -1);
    return `<div class="shipment-horizontal-timeline">${steps.map((step, index) => `<div class="shipment-step ${step.done ? 'done' : 'future'} ${index === lastDone ? 'current' : ''} ${steps[index + 1]?.done ? 'link-done' : ''}"><span class="shipment-step-dot" aria-hidden="true"></span><div class="shipment-step-copy"><strong>${escapeHtml(step.label)}</strong>${step.date ? `<small>${escapeHtml(step.date)}</small>` : '<small>&nbsp;</small>'}</div></div>`).join('')}</div>`;
  };
  const setText = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value ?? '—'; };
  const dateOnly = (value) => { const raw=String(value ?? '').trim(); if(!raw) return '—'; if(raw.includes(',')) return raw.split(',')[0].trim(); const m=raw.match(/^(\d{4})-(\d{2})-(\d{2})$/); if(m){const d=new Date(Date.UTC(Number(m[1]),Number(m[2])-1,Number(m[3])));return new Intl.DateTimeFormat('en-GB',{day:'2-digit',month:'short',year:'numeric',timeZone:'UTC'}).format(d);} return raw; };
  const setClampedText = (id, value) => { const el=document.getElementById(id); if(!el)return; const text=String(value ?? '—'); el.textContent=text; el.title=text; el.classList.add('status-clamped-value'); };
  const statusLabel = (v) => ({DISPATCHED:'Dispatched',IN_TRANSIT:'In Transit',ARRIVED_AT_PORT:'Arrived at Port',CLEARED_FROM_PORT:'Cleared from Port',ARRIVED_AT_WAREHOUSE:'Arrived in Warehouse',RECEIVED_IN_WAREHOUSE:'Received in Warehouse'}[v] || String(v || '').replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase()));
  const cancellationSummaryHtml = (summary = {}) => {
    if (!summary?.has_history) return '';
    return `<div class="cancellation-total-label">Total Cancelled Qty</div><strong class="cancellation-total-value">${money(summary.total_cancelled_qty)}</strong>`;
  };
  const cancellationProductHtml = (row = {}) => (row.item_code || row.item_name) ? `<div><span>Product</span><strong title="${escapeHtml([row.item_code,row.item_name].filter(Boolean).join(' — '))}">${escapeHtml([row.item_code,row.item_name].filter(Boolean).join(' — '))}</strong></div>` : '';
  const cancellationHistoryCardHtml = (row = {}) => {
    if (row.kind === 'REQUEST') {
      return `<div class="cancellation-event-head"><div><strong class="mono">${escapeHtml(row.request_ref)}</strong><span title="${escapeHtml(row.request_type_label || 'Cancellation Request')}">${escapeHtml(row.request_type_label || 'Cancellation Request')}</span></div><span class="status-badge" title="${escapeHtml(row.status_label || '—')}">${escapeHtml(row.status_label || '—')}</span></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Requested Qty</span><strong>${money(row.requested_qty)}</strong></div><div><span>Requested By</span><strong title="${escapeHtml(row.requested_by)}">${escapeHtml(row.requested_by)}</strong></div><div><span>Requested Date</span><strong>${dateOnly(row.created_at || row.request_created_at)}</strong></div><div><span>Request Status</span><strong title="${escapeHtml(row.status_label || '—')}">${escapeHtml(row.status_label || '—')}</strong></div></div><div class="cancellation-event-remarks"><span>Requester Reason</span><p title="${escapeHtml(row.requester_reason)}">${escapeHtml(row.requester_reason)}</p></div>`;
    }
    const related = row.related_request_ref ? `<div><span>Related Request</span><strong class="mono">${escapeHtml(row.related_request_ref)}</strong></div>` : '';
    return `<div class="cancellation-event-head"><div><strong class="mono">${escapeHtml(row.action_ref || row.reference)}</strong><span title="${escapeHtml(row.source || 'Procurement Action')}">${escapeHtml(row.source || 'Procurement Action')}</span></div></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Action</span><strong title="${escapeHtml(row.action_label || 'Cancellation Decision')}">${escapeHtml(row.action_label || 'Cancellation Decision')}</strong></div><div><span>Cancelled Qty</span><strong>${money(row.approved_qty)}</strong></div><div><span>Processed By</span><strong title="${escapeHtml(row.performed_by)}">${escapeHtml(row.performed_by)}</strong></div><div><span>Processed Date</span><strong>${dateOnly(row.created_at)}</strong></div>${related}</div><div class="cancellation-event-remarks"><span>Procurement Remarks</span><p title="${escapeHtml(row.procurement_remarks)}">${escapeHtml(row.procurement_remarks)}</p></div>`;
  };
  const renderCancellationHistory = (container, rows = []) => {
    container.innerHTML = '';
    const requests = rows.filter(r => r.kind === 'REQUEST');
    const actions = rows.filter(r => r.kind === 'ACTION');
    const addGroup = (title, groupRows) => {
      if (!groupRows.length) return;
      const group = document.createElement('div'); group.className = 'cancellation-history-group';
      const heading = document.createElement('h4'); heading.textContent = title; group.append(heading);
      const list = document.createElement('div'); list.className = 'cancellation-event-list';
      groupRows.forEach(row => { const card = document.createElement('article'); card.className = 'cancellation-event-card'; card.innerHTML = cancellationHistoryCardHtml(row); list.append(card); });
      group.append(list); container.append(group);
    };
    addGroup('Requests', requests);
    addGroup('Procurement Actions', actions);
  };
  const requesterCancellationDecisionHtml = (row = {}) => {
    const rejected = row.action_type === 'CANNOT_CANCEL';
    const decisionByLabel = rejected ? 'Rejected By' : 'Approved By';
    const decisionReasonLabel = rejected ? 'Rejection Reason' : 'Procurement Remarks';
    const approvedQty = rejected ? '' : `<div><span>Approved Qty</span><strong>${money(row.approved_qty)}</strong></div>`;
    return `<div class="requester-cancellation-decision"><div class="requester-cancellation-decision-head"><strong>Procurement Decision</strong>${row.action_ref ? `<span>Decision Ref: <b class="mono">${escapeHtml(row.action_ref)}</b></span>` : ''}</div><div class="cancellation-event-grid">${approvedQty}<div><span>${decisionByLabel}</span><strong title="${escapeHtml(row.performed_by || '—')}">${escapeHtml(row.performed_by || '—')}</strong></div><div><span>Decision Date</span><strong>${dateOnly(row.created_at)}</strong></div></div><div class="cancellation-event-remarks requester-decision-remarks"><span>${decisionReasonLabel}</span><p title="${escapeHtml(row.procurement_remarks || '—')}">${escapeHtml(row.procurement_remarks || '—')}</p></div></div>`;
  };
  const requesterCancellationCardHtml = (row = {}, linkedActions = []) => {
    const statusLabel = row.status === 'REQUESTED' ? 'Pending Procurement Review' : (row.status_label || '—');
    const decisions = linkedActions.map(requesterCancellationDecisionHtml).join('');
    return `<div class="cancellation-event-head requester-cancellation-head"><div><strong class="mono">${escapeHtml(row.request_ref)}</strong><span title="${escapeHtml(row.request_type_label || 'Cancellation Request')}">${escapeHtml(row.request_type_label || 'Cancellation Request')}</span></div><span class="status-badge" title="${escapeHtml(statusLabel)}">${escapeHtml(statusLabel)}</span></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Requested Qty</span><strong>${money(row.requested_qty)}</strong></div><div><span>Requested By</span><strong title="${escapeHtml(row.requested_by)}">${escapeHtml(row.requested_by)}</strong></div><div><span>Request Date</span><strong>${dateOnly(row.created_at || row.request_created_at)}</strong></div></div><div class="cancellation-event-remarks"><span>Requester Reason</span><p title="${escapeHtml(row.requester_reason)}">${escapeHtml(row.requester_reason)}</p></div>${decisions}`;
  };
  const renderRequesterCancellationHistory = (container, rows = []) => {
    container.innerHTML = '';
    const requests = rows.filter(row => row.kind === 'REQUEST');
    const actions = rows.filter(row => row.kind === 'ACTION');
    const actionsByRequest = new Map();
    actions.filter(row => row.related_request_id).forEach(row => {
      const key = String(row.related_request_id);
      if (!actionsByRequest.has(key)) actionsByRequest.set(key, []);
      actionsByRequest.get(key).push(row);
    });
    const unlinkedActions = actions.filter(row => !row.related_request_id);
    if (requests.length) {
      const group = document.createElement('div'); group.className = 'cancellation-history-group requester-cancellation-group';
      const heading = document.createElement('h4'); heading.textContent = 'Cancellation Requests'; group.append(heading);
      const list = document.createElement('div'); list.className = 'cancellation-event-list';
      requests.forEach(row => {
        const card = document.createElement('article'); card.className = 'cancellation-event-card requester-cancellation-card';
        card.innerHTML = requesterCancellationCardHtml(row, actionsByRequest.get(String(row.request_id)) || []);
        list.append(card);
      });
      group.append(list); container.append(group);
    }
    if (unlinkedActions.length) {
      const group = document.createElement('div'); group.className = 'cancellation-history-group requester-cancellation-group';
      const heading = document.createElement('h4'); heading.textContent = 'Procurement Initiated Cancellations'; group.append(heading);
      const list = document.createElement('div'); list.className = 'cancellation-event-list';
      unlinkedActions.forEach(row => { const card = document.createElement('article'); card.className = 'cancellation-event-card'; card.innerHTML = cancellationHistoryCardHtml(row); list.append(card); });
      group.append(list); container.append(group);
    }
  };
  const openShipmentStatusConfirm = ({ title='Update Shipment Status', poRef='', dispatchRef='', shipmentRef='', currentLabel='', newLabel='', dateLabel='', dateMin='', showSfda=false, submit }) => {
    let modal=document.getElementById('phase4ShipmentStatusConfirmModal');
    if(!modal){
      modal=document.createElement('div');modal.id='phase4ShipmentStatusConfirmModal';modal.className='erp-modal phase4-status-confirm-modal';modal.setAttribute('aria-hidden','true');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
      modal.innerHTML=`<div class="erp-modal-backdrop" data-status-confirm-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Shipment Status</p><div class="modal-title-line"><h2 id="statusConfirmTitle">Update Shipment Status</h2></div></div><button class="modal-close-button" type="button" data-status-confirm-close>×</button></header><div class="erp-modal-body"><div class="status-confirm-inner"><div class="modal-error" id="statusConfirmError" hidden></div><div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>PO Number</span><strong class="mono" id="statusConfirmPo">—</strong></div><div class="system-detail"><span>Dispatch</span><strong class="mono" id="statusConfirmDispatch">—</strong></div><div class="system-detail"><span>Shipment</span><strong class="mono" id="statusConfirmShipment">—</strong></div><div class="system-detail"><span>Current Status</span><strong id="statusConfirmCurrent">—</strong></div><div class="system-detail"><span>New Status</span><strong id="statusConfirmNew">—</strong></div></div><p id="statusConfirmQuestion" class="workflow-confirm-text"></p><label class="form-field status-confirm-date" id="statusConfirmDateWrap" hidden><span id="statusConfirmDateLabel"></span><input id="statusConfirmDate" type="date"></label><div class="detail-section" id="statusConfirmSfdaWrap" hidden><div class="detail-section-heading"><span>SFDA</span><div><strong>SFDA Status <small>(Optional)</small></strong><small>If left blank, Warehouse must choose before final receipt.</small></div></div><div class="segmented-choice-row"><label class="segmented-choice"><input type="radio" name="statusConfirmSfda" value="CLEARED"><span>SFDA Cleared</span></label><label class="segmented-choice"><input type="radio" name="statusConfirmSfda" value="PENDING"><span>SFDA Pending</span></label></div></div></div></div><footer class="erp-modal-footer status-confirm-footer"><div class="modal-footer-actions"><button class="btn btn-secondary" type="button" data-status-confirm-close>Cancel</button><button class="btn btn-primary" id="statusConfirmSubmit" type="button">Confirm</button></div></footer></div>`;
      document.body.append(modal);
    }
    const err=modal.querySelector('#statusConfirmError'),dateWrap=modal.querySelector('#statusConfirmDateWrap'),dateInput=modal.querySelector('#statusConfirmDate'),sfdaWrap=modal.querySelector('#statusConfirmSfdaWrap'),confirmBtn=modal.querySelector('#statusConfirmSubmit');
    modal.querySelector('#statusConfirmTitle').textContent=title;modal.querySelector('#statusConfirmPo').textContent=poRef||'—';modal.querySelector('#statusConfirmDispatch').textContent=dispatchRef||'—';modal.querySelector('#statusConfirmShipment').textContent=shipmentRef||'—';modal.querySelector('#statusConfirmCurrent').textContent=currentLabel||'—';modal.querySelector('#statusConfirmNew').textContent=newLabel||'—';modal.querySelector('#statusConfirmQuestion').textContent=`Are you sure you want to update this shipment to ${newLabel}?`;
    err.hidden=true;err.textContent='';dateWrap.hidden=!dateLabel;modal.querySelector('#statusConfirmDateLabel').textContent=dateLabel||'';dateInput.value='';dateInput.min=dateMin||'';dateInput.removeAttribute('max');sfdaWrap.hidden=!showSfda;modal.querySelectorAll('input[name="statusConfirmSfda"]').forEach(r=>{r.checked=false;});confirmBtn.disabled=false;
    const close=()=>setModal(modal,false);modal.querySelectorAll('[data-status-confirm-close]').forEach(b=>b.onclick=close);
    confirmBtn.onclick=async()=>{err.hidden=true;err.textContent='';if(dateLabel&&!dateInput.value){err.textContent=`${dateLabel.replace(' *','')} is required.`;err.hidden=false;return;}const sfdaValue=showSfda?(modal.querySelector('input[name="statusConfirmSfda"]:checked')?.value||''):'';confirmBtn.disabled=true;try{await submit(dateInput.value,sfdaValue);close();}catch(e){err.textContent=e.message;err.hidden=false;}finally{confirmBtn.disabled=false;}};
    setModal(modal,true);
  };
  const cancellationConversationCardHtml = (c = {}) => {
    const products=(c.lines||[]).map(line=>`<span class="cancel-product-pair"><strong>${escapeHtml(line.item_name||line.item_code||'Product')}</strong> <b>${money(line.requested_qty)} pcs</b></span>`).join('<span class="cancel-product-sep">|</span>') || `<span class="cancel-product-pair"><strong>Cancellation</strong> <b>${money(c.requested_qty)} pcs</b></span>`;
    const requestRow=`<div class="cancellation-compact-row cancellation-request-row"><span class="mono">${escapeHtml(c.request_ref||'—')}</span><span>Requested by <b>${escapeHtml(c.requested_by||'—')}</b></span><span>${escapeHtml(dateOnly(c.request_date)||'—')}</span><span class="cancel-reason">Reason: ${escapeHtml((c.lines||[]).map(line=>line.requester_reason).filter(Boolean).join(' | ')||'—')}</span></div>`;
    let decisionRow='';
    if(c.pending){decisionRow='<div class="cancellation-compact-row cancellation-decision-row"><strong>Awaiting Procurement Decision</strong></div>';}
    else if(c.automatic){decisionRow=`<div class="cancellation-compact-row cancellation-decision-row"><strong>Automatically Approved</strong><span>${money(c.approved_qty)} pcs</span><span>${escapeHtml(c.decision_date||'—')}</span></div>`;}
    else{decisionRow=`<div class="cancellation-compact-row cancellation-decision-row"><strong>${escapeHtml(c.status_label||c.status||'Decision Recorded')}</strong>${Number(c.approved_qty||0)>0?`<span>${money(c.approved_qty)} pcs</span>`:''}${c.decision_by?`<span>${escapeHtml(c.decision_by)}</span>`:''}${c.decision_date?`<span>${escapeHtml(c.decision_date)}</span>`:''}${c.procurement_remarks?`<span class="cancel-reason">Remarks: ${escapeHtml(c.procurement_remarks)}</span>`:''}</div>`;}
    return `<div class="cancellation-event-head compact-cancellation-head"><div><strong>${products}</strong></div><span class="status-badge">${escapeHtml(c.status_label||c.status||'—')}</span></div>${requestRow}${decisionRow}`;
  };
  const renderCancellationConversations=(container, conversations=[], unlinkedActions=[])=>{
    container.innerHTML='';
    if(conversations.length){const group=document.createElement('div');group.className='cancellation-history-group';const list=document.createElement('div');list.className='cancellation-event-list';conversations.forEach(c=>{const card=document.createElement('article');card.className='cancellation-event-card cancellation-consolidated-card';card.innerHTML=cancellationConversationCardHtml(c);list.append(card);});group.append(list);container.append(group);}
    if(unlinkedActions.length){const group=document.createElement('div');group.className='cancellation-history-group';const heading=document.createElement('h4');heading.textContent='Procurement Initiated Cancellations';group.append(heading);const list=document.createElement('div');list.className='cancellation-event-list';unlinkedActions.forEach(row=>{const card=document.createElement('article');card.className='cancellation-event-card';card.innerHTML=cancellationHistoryCardHtml(row);list.append(card);});group.append(list);container.append(group);}
  };
  window.erpPhase4 = { csrfToken, money, fetchJson, debounce, setModal, escapeHtml, toast, successReload, timelineHtml, setText, dateOnly, setClampedText, statusLabel, cancellationSummaryHtml, cancellationHistoryCardHtml, renderCancellationHistory, renderRequesterCancellationHistory, cancellationConversationCardHtml, renderCancellationConversations, openShipmentStatusConfirm };
  const stored = sessionStorage.getItem('phase4Toast'); if (stored) { sessionStorage.removeItem('phase4Toast'); setTimeout(() => toast(stored), 100); }
})();

// Phase 2 Create PO: creation-only wizard. Only the current step is visible.
(() => {
  const panel=document.getElementById('purchaseOrderCreatePanel'); if(!panel)return;
  const {fetchJson,debounce,escapeHtml,money}=window.erpPhase4;
  const form=document.getElementById('purchaseOrderCreateForm'), error=document.getElementById('purchaseOrderCreateError');
  const supplierSearch=document.getElementById('purchaseOrderSupplierSearch'), supplierResults=document.getElementById('purchaseOrderSupplierResults');
  const selectedSupplier=document.getElementById('purchaseOrderSelectedSupplier');
  const productSearch=document.getElementById('purchaseOrderProductSearch'), productResults=document.getElementById('purchaseOrderProductResults');
  const selectedItems=document.getElementById('purchaseOrderSelectedItems'), selectionCount=document.getElementById('purchaseOrderSelectionCount');
  const continueSupplier=document.getElementById('continuePoSupplier'), continueReview=document.getElementById('continuePoReview');
  const reviewBox=document.getElementById('purchaseOrderReview'), createButton=document.getElementById('createPurchaseOrderButton');
  const stepEls=[1,2,3,4].map(i=>document.getElementById(`poCreateStep${i}`));
  const indicators=[...document.querySelectorAll('#poCreateStepIndicator span')];
  const selected=new Map(); let supplier=null, step=1, availableRows=[], productRequest=0;
  const validQty=v=>/^\d+$/.test(String(v||''))&&Number(v)>0;
  const totalUnits=()=>[...selected.values()].reduce((n,row)=>n+(Number(row.ordered_qty)||0),0);
  const showError=m=>{error.textContent=m;error.hidden=!m;};
  const clearError=()=>showError('');

  function setStep(next){
    step=Math.max(1,Math.min(4,next));
    stepEls.forEach((el,i)=>{el.hidden=(i+1)!==step;});
    indicators.forEach((el,i)=>{const n=i+1;el.classList.toggle('active',n===Math.min(step,3));el.classList.toggle('complete',n<Math.min(step,4));});
    clearError();
    if(step===2){renderSelected();loadProducts();}
    if(step===3)renderReview();
    stepEls[step-1]?.scrollIntoView({behavior:'smooth',block:'nearest'});
  }

  function renderSelectedSupplier(){
    if(!supplier){selectedSupplier.hidden=true;selectedSupplier.innerHTML='';continueSupplier.disabled=true;return;}
    selectedSupplier.innerHTML=`<span>Selected</span><strong>${escapeHtml(supplier.name)}</strong><small>${escapeHtml(supplier.email)}</small>`;
    selectedSupplier.hidden=false;continueSupplier.disabled=false;
  }

  async function chooseSupplier(row){
    const next={id:Number(row.supplier_id),name:row.supplier_name,email:row.supplier_email,product_count:Number(row.product_count||0)};
    const changed=supplier&&supplier.id!==next.id;
    if(changed&&selected.size&&!(await window.erpConfirm({title:'Change Supplier?',message:'Changing Supplier will clear the Products already selected for this PO.',confirmText:'Change Supplier',cancelText:'Keep Current Supplier'})))return;
    if(changed)selected.clear();
    supplier=next;supplierSearch.value=next.name;supplierResults.hidden=true;renderSelectedSupplier();clearError();
  }

  function renderSuppliers(rows){
    supplierResults.innerHTML='';
    if(!rows.length){supplierResults.innerHTML='<div class="lookup-empty">No Supplier with active Products found.</div>';supplierResults.hidden=false;return;}
    rows.forEach(row=>{const b=document.createElement('button');b.type='button';b.className='lookup-option supplier-option-card';b.innerHTML=`<span><strong>${escapeHtml(row.supplier_name)}</strong><small>${money(row.product_count)} Product${Number(row.product_count)===1?'':'s'} · ${escapeHtml(row.supplier_email)}</small></span><span>Select</span>`;b.onclick=()=>chooseSupplier(row);supplierResults.append(b);});
    supplierResults.hidden=false;
  }
  const searchSuppliers=debounce(async()=>{const term=supplierSearch.value.trim();if(!term){supplierResults.innerHTML='';supplierResults.hidden=true;return;}try{const data=await fetchJson(`${panel.dataset.supplierLookupUrl}?q=${encodeURIComponent(term)}`);renderSuppliers(data.results||[]);}catch(e){supplierResults.innerHTML=`<div class="lookup-empty">${escapeHtml(e.message)}</div>`;supplierResults.hidden=false;}});
  supplierSearch.addEventListener('focus',()=>{if(!supplierSearch.value.trim()){supplierResults.innerHTML='';supplierResults.hidden=true;}});
  supplierSearch.addEventListener('input',()=>{if(!supplierSearch.value.trim()){supplierResults.innerHTML='';supplierResults.hidden=true;return;}searchSuppliers();});
  document.addEventListener('click',e=>{if(!panel.contains(e.target))supplierResults.hidden=true;});
  continueSupplier.addEventListener('click',()=>{if(!supplier){showError('Select a Supplier from the results first.');return;}setStep(2);});

  function syncReviewButton(){
    selectionCount.textContent=`${selected.size} Product${selected.size===1?'':'s'}`;
    continueReview.disabled=!(selected.size>0&&[...selected.values()].every(row=>validQty(row.ordered_qty)));
  }
  function renderSelected(){
    selectedItems.innerHTML='';
    if(!selected.size){selectedItems.innerHTML='<div class="lookup-empty">Use + from Available Products to add an item.</div>';syncReviewButton();renderAvailable();return;}
    [...selected.entries()].forEach(([id,row])=>{
      const card=document.createElement('div');card.className='selected-order-item';
      card.innerHTML=`<button class="product-move-button minus" type="button" data-remove-id="${escapeHtml(id)}" aria-label="Remove ${escapeHtml(row.item_name)}">−</button><div class="selected-order-copy"><strong>${escapeHtml(row.item_name)}</strong><small>${escapeHtml(row.item_code)}${row.nupco_code?` · NUPCO ${escapeHtml(row.nupco_code)}`:''}</small></div><label class="compact-qty-field"><span>Qty *</span><input type="text" inputmode="numeric" pattern="[0-9]+" value="${escapeHtml(row.ordered_qty||'')}" data-selected-qty="${escapeHtml(id)}" autocomplete="off"></label>`;
      selectedItems.append(card);
    });
    selectedItems.querySelectorAll('[data-remove-id]').forEach(btn=>btn.onclick=()=>{selected.delete(btn.dataset.removeId);renderSelected();});
    selectedItems.querySelectorAll('[data-selected-qty]').forEach(input=>{
      input.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});
      input.addEventListener('input',()=>{const row=selected.get(input.dataset.selectedQty);row.ordered_qty=input.value.replace(/[^0-9]/g,'');input.value=row.ordered_qty;syncReviewButton();});
    });
    syncReviewButton();renderAvailable();
  }
  function renderAvailable(){
    if(!productResults)return;
    const rows=availableRows.filter(row=>!selected.has(String(row.id)));
    productResults.innerHTML='';
    if(!rows.length){productResults.innerHTML='<div class="lookup-empty">No additional Products match this search.</div>';return;}
    rows.forEach(row=>{const b=document.createElement('button');b.type='button';b.className='available-product-row';b.innerHTML=`<span class="product-move-button plus">+</span><span class="available-product-copy"><strong>${escapeHtml(row.item_name)}</strong><small>${escapeHtml(row.item_code)}${row.nupco_code?` · NUPCO ${escapeHtml(row.nupco_code)}`:''}</small></span>`;b.onclick=()=>{selected.set(String(row.id),{id:row.id,item_code:row.item_code,item_name:row.item_name,nupco_code:row.nupco_code||'',ordered_qty:''});renderSelected();selectedItems.querySelector(`[data-selected-qty="${CSS.escape(String(row.id))}"]`)?.focus();};productResults.append(b);});
  }
  async function loadProducts(){
    if(!supplier)return;
    const token=++productRequest;
    try{
      const params=new URLSearchParams({supplier_id:String(supplier.id),q:productSearch.value.trim()});
      const data=await fetchJson(`${panel.dataset.productLookupUrl}?${params}`);if(token!==productRequest)return;
      availableRows=data.results||[];renderAvailable();
    }catch(e){productResults.innerHTML=`<div class="lookup-empty">${escapeHtml(e.message)}</div>`;}
  }
  productSearch.addEventListener('input',debounce(loadProducts));
  document.getElementById('backPoSupplier')?.addEventListener('click',()=>setStep(1));
  continueReview.addEventListener('click',()=>{if(!selected.size){showError('Select at least one Product.');return;}if([...selected.values()].some(row=>!validQty(row.ordered_qty))){showError('Enter a whole-number Qty greater than zero for every selected Product.');return;}setStep(3);});

  function renderReview(){
    const rows=[...selected.values()];
    reviewBox.innerHTML=`
      <div class="po-review-supplier">
        <span>Supplier</span>
        <strong>${escapeHtml(supplier?.name||'—')}</strong>
        <small>${escapeHtml(supplier?.email||'—')}</small>
      </div>
      <div class="po-review-table" role="table" aria-label="Purchase Order Product Review">
        <div class="po-review-table-head" role="row">
          <span role="columnheader">#</span><span role="columnheader">Product</span><span role="columnheader">Item Details</span><span role="columnheader">Qty</span>
        </div>
        <div class="po-review-table-body">${rows.map((row,i)=>`
          <div class="po-review-table-row" role="row">
            <span class="po-review-index" role="cell">${i+1}</span>
            <span class="po-review-product" role="cell"><strong>${escapeHtml(row.item_name)}</strong></span>
            <span class="po-review-details" role="cell"><strong class="mono">${escapeHtml(row.item_code)}</strong>${row.nupco_code?`<small>NUPCO ${escapeHtml(row.nupco_code)}</small>`:'<small>No NUPCO</small>'}</span>
            <strong class="po-review-qty" role="cell">${money(row.ordered_qty)}</strong>
          </div>`).join('')}</div>
      </div>
      <div class="po-review-summary-band">
        <div><span>Products</span><strong>${rows.length.toLocaleString()}</strong></div>
        <div><span>Total Qty</span><strong>${money(totalUnits())}</strong></div>
      </div>`;
  }
  document.getElementById('backPoProducts')?.addEventListener('click',()=>setStep(2));

  function reset(){
    supplier=null;selected.clear();availableRows=[];supplierSearch.value='';productSearch.value='';supplierResults.innerHTML='';supplierResults.hidden=true;selectedSupplier.hidden=true;selectedSupplier.innerHTML='';productResults.innerHTML='';selectedItems.innerHTML='';continueSupplier.disabled=true;continueReview.disabled=true;reviewBox.innerHTML='';setStep(1);setTimeout(()=>supplierSearch.focus(),0);
  }
  document.getElementById('createAnotherPo')?.addEventListener('click',reset);

  form.addEventListener('submit',async e=>{
    e.preventDefault();clearError();
    if(!supplier||!selected.size||[...selected.values()].some(row=>!validQty(row.ordered_qty))){showError('Complete Supplier, Products and Quantities before creating the Purchase Order.');return;}
    createButton.disabled=true;
    try{
      const data=await fetchJson(panel.dataset.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({supplier_id:supplier.id,lines:[...selected.values()].map(row=>({item_id:row.id,ordered_qty:row.ordered_qty}))})});
      document.getElementById('createdPoRef').textContent=data.po_ref||'Purchase Order Created';
      document.getElementById('createdPoSupplier').textContent=data.supplier_name||supplier.name;
      document.getElementById('createdPoProducts').textContent=money(data.product_count||selected.size);
      document.getElementById('createdPoSummary').textContent=data.message||'The Purchase Order was created successfully.';
      const view=document.getElementById('viewCreatedPo');const u=new URL(panel.dataset.purchaseOrdersUrl,location.origin);u.searchParams.set('q',data.po_ref||'');view.href=u.pathname+u.search;
      setStep(4);
    }catch(err){showError(err.message);}
    finally{createButton.disabled=false;}
  });

  reset();
})();


// Requester Status + Supplier Review + downstream read-only progress.
(() => {
  const modal = document.getElementById('poStatusModal'); if (!modal) return;
  const { fetchJson, setModal, money, escapeHtml, timelineHtml, successReload, setText, dateOnly, setClampedText, cancellationSummaryHtml, renderCancellationConversations } = window.erpPhase4;
  const quantityCounter = window.erpQuantityCounter;
  const loading=document.getElementById('poStatusLoading'), content=document.getElementById('poStatusContent'), error=document.getElementById('poStatusError');
  const supplierSection=document.getElementById('statusSupplierReviewSection'), supplierWaiting=document.getElementById('statusSupplierReviewWaiting'), supplierSummary=document.getElementById('statusSupplierReviewSummary');
  const downstreamSummary=document.getElementById('statusDownstreamSummary'), shipmentSection=document.getElementById('statusShipmentSection');
  const cancelSection=document.getElementById('statusCancellationSection'), cancelSummary=document.getElementById('statusCancellationSummary'), cancelHistory=document.getElementById('statusCancellationHistory');
  const requestSection=document.getElementById('statusRequestCancellationSection'), requestBox=document.getElementById('requestCancellationBox'), unavailable=document.getElementById('requestCancellationUnavailable');
  const lineSelect=document.getElementById('requestCancelLine'),type=document.getElementById('requestCancelType'), qtyWrap=document.getElementById('requestCancelQtyWrap'), qty=document.getElementById('requestCancelQty'), remarks=document.getElementById('requestCancelRemarks'), submitCancellation=document.getElementById('submitCancellationRequest');
  let current=null;
  const showError=m=>{error.textContent=m;error.hidden=false;};
  const close=()=>{setModal(modal,false);content.hidden=true;loading.hidden=true;error.hidden=true;current=null;};
  const refreshCancelCounter=()=>{const line=selectedCancelLine();if(!line||!qty)return;const partial=type.value==='PARTIAL';qtyWrap.hidden=!partial;if(!partial){qty.value='';if(submitCancellation)submitCancellation.disabled=false;return;}qty.value=qty.value.replace(/[^0-9]/g,'');const entered=Number(qty.value||0),remaining=Number(line.cancellable_qty||0)-entered;quantityCounter?.paint({remaining,counter:document.getElementById('requestCancelRemainingAfter'),container:document.getElementById('requestCancelRemainingCounter'),inputs:[qty],message:document.getElementById('requestCancelOverage'),overageLabel:'Cancellation quantity exceeds available quantity by'});if(!quantityCounter)setText('requestCancelRemainingAfter',money(remaining));if(submitCancellation)submitCancellation.disabled=!(entered>0&&remaining>=0);};
  const syncType=()=>{qtyWrap.hidden=type.value!=='PARTIAL';refreshCancelCounter();}; type?.addEventListener('change',syncType); qty?.addEventListener('input',refreshCancelCounter);
  const renderCancellations=(rows=[],summary={})=>{
    const visible=Boolean(summary?.has_history);
    cancelSection.hidden=!visible;
    cancelSummary.innerHTML=visible?cancellationSummaryHtml(summary):'';
    if(visible)renderCancellationConversations(cancelHistory,rows,[]);else cancelHistory.innerHTML='';
  };
  const receivingHtml=r=>{
    if(!r)return '';
    const receipts=r.receipts||[], usable=Number(r.good_received_qty||0), damaged=Number(r.damage_qty||0), missing=Number(r.missing_qty||0), received=Number(r.received_qty||0), remaining=Number(r.remaining_qty||0);
    const allocationPending=receipts.some(x=>Number(x.good_qty||0)>0&&!x.inventory_ref);
    let nextProcess='Physical Receipt Pending';
    if(received>0&&remaining>0)nextProcess='Complete Physical Receipt';
    else if(remaining<=0&&allocationPending)nextProcess='Warehouse Allocation Pending';
    else if(remaining<=0&&usable>0)nextProcess='Warehouse Allocation Completed';
    else if(remaining<=0&&received>0)nextProcess='No Usable Stock for Allocation';
    return `<div class="warehouse-readonly-progress warehouse-receiving-summary"><div class="warehouse-receiving-summary-head"><span>Warehouse Receiving</span></div><div class="warehouse-receiving-summary-grid"><div class="warehouse-receiving-metric"><span>Received Qty</span><strong>${money(received)} pcs</strong></div><div class="warehouse-receiving-metric damage-metric"><span>Damaged Qty</span><strong>${money(damaged)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Missing Qty</span><strong>${money(missing)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Usable Qty</span><strong>${money(usable)} pcs</strong></div><div class="warehouse-receiving-metric status-metric"><span>Status</span><strong>${escapeHtml(r.status_label)}</strong></div></div><div class="warehouse-receiving-next"><span>Next Process</span><strong>${escapeHtml(nextProcess)}</strong></div></div>`;
  };
  const renderShipments=(rows=[])=>{
    const box=document.getElementById('statusShipmentList');box.innerHTML='';
    if(!current?.show_downstream){shipmentSection.hidden=true;return;}
    shipmentSection.hidden=false;
    if(!rows.length){box.innerHTML='<div class="stock-empty-note">No Dispatch/Shipment has been created yet.</div>';return;}
    rows.forEach((row,i)=>{const card=document.createElement('div');card.className='dispatch-shipment-card';const lineHtml=(row.lines||[]).map(line=>`<div><span>${escapeHtml(line.item_name)}</span><strong>${money(line.quantity)}</strong></div>`).join('');card.innerHTML=`<div class="dispatch-card-head"><div><small>DISPATCH ${i+1}</small><strong class="mono" title="${escapeHtml(row.dispatch_ref)}">${escapeHtml(row.dispatch_ref)}</strong><span class="mono" title="${escapeHtml(row.shipment_ref)}">${escapeHtml(row.shipment_ref)}</span></div><span class="status-badge phase4-status" title="${escapeHtml(row.status)}">${escapeHtml(row.status)}</span></div><div class="phase4-mini-grid"><span>Products <b>${money(row.product_count||1)}</b></span><span>Total Qty <b>${money(row.quantity)}</b></span><span>Mode <b title="${escapeHtml(row.mode)}">${escapeHtml(row.mode)}</b></span><span>BL No <b class="mono">${escapeHtml(row.bl_number||'Not Recorded')}</b></span><span>Container <b class="mono">${escapeHtml(row.container_number||'—')}</b></span><span>Dispatch Date <b>${dateOnly(row.dispatch_date)}</b></span><span>ETA <b>${dateOnly(row.eta)}</b></span>${row.actual_port_arrival_date?`<span>Actual Port <b>${dateOnly(row.actual_port_arrival_date)}</b></span>`:''}${row.actual_warehouse_arrival_date?`<span>Actual Warehouse <b>${dateOnly(row.actual_warehouse_arrival_date)}</b></span>`:''}</div><div class="dispatch-card-products">${lineHtml}</div>${timelineHtml((row.steps||[]).map(step=>({...step,date:step.date?dateOnly(step.date):''})))}${receivingHtml(row.warehouse_receiving)}${row.next_process&&!row.warehouse_receiving?`<div class="stock-empty-note">Next Process: <strong title="${escapeHtml(row.next_process)}">${escapeHtml(row.next_process)}</strong></div>`:''}`;box.append(card);});
  };
  const renderOrderLines=(lines=[])=>{const box=document.getElementById('statusOrderItems');box.innerHTML='';lines.forEach((line,i)=>{const el=document.createElement('div');el.className='po-line-row';el.innerHTML=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><div><span>Ordered Qty</span><strong>${money(line.ordered_qty)}</strong></div>`;box.append(el);});};
  const renderSupplierReview=review=>{
    supplierSection.hidden=!review?.visible;
    const lineBox=document.getElementById('statusSupplierLineReview');lineBox.innerHTML='';
    if(!review?.visible)return;
    const has=Boolean(review.has_response);
    supplierWaiting.hidden=has; supplierSummary.hidden=!has;
    setText('statusSupplierReviewStatus',review.status_label||'—');
    setText('statusSupplierOrderedQty',money(review.current_qty||0));
    setText('statusSupplierApprovedQty',has?money(review.approved_qty||0):'—');
    setText('statusSupplierShortfallQty',has?money(review.shortfall_qty||0):'—');
    setClampedText('statusSupplierReference',has?(review.supplier_reference||'—'):'—');
    setText('statusSupplierEtd',has?dateOnly(review.etd):'—');
    setClampedText('statusSupplierRecordedBy',has?(review.recorded_by||'—'):'—');
    setText('statusSupplierRecordedAt',has?dateOnly(review.recorded_at):'—');
    (review.lines||[]).forEach((line,i)=>{const el=document.createElement('div');el.className='po-line-row supplier-review-line';el.innerHTML=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}</small></div><div><span>Current Qty</span><strong>${money(line.current_qty||0)}</strong></div><div><span>Confirmed Qty</span><strong>${has?money(line.approved_qty||0):'—'}</strong></div><div><span>Shortfall</span><strong>${has?money(line.shortfall_qty||0):'—'}</strong></div>`;lineBox.append(el);});
  };
  const selectedCancelLine=()=>{const id=Number(lineSelect?.value||0);return (current?.lines||[]).find(row=>Number(row.id)===id)||null;};
  const syncCancelLine=()=>{const line=selectedCancelLine();if(!line)return;setText('requestCancelEffective',money(line.effective_qty));setText('requestCancelDispatched',money(line.dispatched_qty));setText('requestCancelAvailable',money(line.cancellable_qty));if(type.value==='FULL')qty.value='';refreshCancelCounter();};
  lineSelect?.addEventListener('change',syncCancelLine);
  async function open(button){
    setModal(modal,true);loading.hidden=false;content.hidden=true;error.hidden=true;
    try{const data=await fetchJson(button.dataset.statusUrl), s=data.status;current=s;
      setClampedText('statusPoRef',s.po_ref);setClampedText('statusRequester',s.requester);setText('statusOriginal',money(s.original_ordered_qty));setClampedText('statusManufacturer',s.manufacturer);setClampedText('statusEmail',s.email_status);setClampedText('statusOverall',s.status);setText('statusRequestDate',dateOnly(s.request_date));
      renderOrderLines(s.lines||[]);renderSupplierReview(s.supplier_review);
      downstreamSummary.hidden=!s.show_downstream;
      if(s.show_downstream){setText('statusEffective',money(s.supplier_approved_qty));setText('statusCancelled',money(s.cancelled_qty));setText('statusConfirmedEffective',money(s.effective_qty));setText('statusDispatched',money(s.dispatched_qty));setText('statusRemainingDispatch',money(s.remaining_dispatch));}
      renderCancellations(s.cancellation_conversations||[],s.cancellation_summary);renderShipments(s.shipments);
      requestSection.hidden=!s.cancellation_entry_visible;
      {const eligible=(s.lines||[]).filter(row=>Number(row.cancellable_qty)>0);lineSelect.innerHTML='';eligible.forEach(row=>lineSelect.add(new Option(`${row.item_code} — ${row.item_name} · ${money(row.cancellable_qty)} available`,row.id)));requestBox.hidden=!s.can_request_cancellation;unavailable.hidden=s.can_request_cancellation;if(s.can_request_cancellation&&eligible.length){type.value='FULL';qty.value='';remarks.value='';syncType();syncCancelLine();}}
      content.hidden=false;
    }catch(e){showError(e.message);}finally{loading.hidden=true;}
  }
  document.querySelectorAll('.po-status-trigger').forEach(b=>b.addEventListener('click',()=>open(b)));
  modal.querySelectorAll('[data-po-status-close]').forEach(b=>b.addEventListener('click',close));
  document.getElementById('submitCancellationRequest')?.addEventListener('click',async()=>{error.hidden=true;try{const data=await fetchJson(current.cancellation_request_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({purchase_order_line_id:lineSelect?.value,cancellation_type:type.value,requested_qty:qty.value,remarks:remarks.value})});close();successReload(data.message);}catch(e){showError(e.message);}});
})();

// Purchase Order modal + nested Dispatch modal. Multi-product PO actions remain line-specific.
(() => {
  const poModal=document.getElementById('poDetailsModal'); if(!poModal)return;
  const openOrdersMode=poModal.dataset.openOrdersMode==='1';
  const pageMode=poModal.dataset.pageMode||'';
  const pendingOrdersMode=pageMode==='pending';
  const {fetchJson,setModal,money,escapeHtml,timelineHtml,toast,successReload,setText,cancellationSummaryHtml,renderCancellationConversations}=window.erpPhase4;
  const quantityCounter = window.erpQuantityCounter;
  const loading=document.getElementById('poModalLoading'),content=document.getElementById('poModalContent'),error=document.getElementById('poModalError');
  const enablePo=document.getElementById('enablePoEdit'),poEditBadge=document.getElementById('poEditBadge'),poEditReasonSection=document.getElementById('poEditReasonSection'),savePo=document.getElementById('savePoChanges'),cancelPo=document.getElementById('cancelPoEdit');
  const ordered=document.getElementById('modalPoOrderedQty'),supplier=document.getElementById('modalPoSupplierEmail'),multiEditNote=document.getElementById('multiPoEditNote');
  const sendSection=document.getElementById('poSendSection'),sendBtn=document.getElementById('sendPoButton'),downloadPdfBtn=document.getElementById('downloadPoPdfButton');
  const dispatchSection=document.getElementById('poDispatchSection'),toggleDispatch=document.getElementById('toggleAddDispatch'),dispatchBox=document.getElementById('poDispatchCreateBox'),createDispatch=document.getElementById('createDispatchButton'),dispatchMsg=document.getElementById('dispatchCounterMessage');
  const dispatchProductOptions=document.getElementById('dispatchProductOptions'),dispatchQuantityCards=document.getElementById('dispatchQuantityCards'),dispatchReview=document.getElementById('dispatchReview');
  const dispatchSteps=[1,2,3,4].map(n=>document.getElementById(`dispatchStep${n}`)),dispatchSummaries=[1,2,3].map(n=>document.getElementById(`dispatchStep${n}Summary`));
  const supplierReviewSection=document.getElementById('poSupplierReviewSection'),openSupplierResponse=document.getElementById('openSupplierResponse'),poProgressGrid=document.getElementById('poProgressGrid'),openDispatchSection=document.getElementById('poOpenDispatchSection');
  const cancelSection=document.getElementById('poCancellationSection'),pendingReview=document.getElementById('pendingCancellationReview');
  const pendingCancellationQuantityGrid=document.getElementById('pendingCancellationQuantityGrid');
  const directSection=document.getElementById('procurementCancellationAction'),directPageLink=document.getElementById('openProcurementDirectCancellation'),directLine=document.getElementById('directCancelLine'),directLineCounter=document.getElementById('directCancelLineCounter'),directType=document.getElementById('directCancelType'),directQtyWrap=document.getElementById('directCancelQtyWrap');
  const srModal=document.getElementById('supplierResponseModal'),srError=document.getElementById('supplierResponseError'),srEnable=document.getElementById('enableSupplierResponseEdit'),srEditMode=document.getElementById('supplierResponseEditMode'),srEditBadge=document.getElementById('supplierResponseEditBadge'),srEditReasonSection=document.getElementById('supplierResponseEditReasonSection'),srSave=document.getElementById('saveSupplierResponse');
  const srLineBox=document.getElementById('supplierResponseLineApprovals'),srReference=document.getElementById('supplierResponseReference'),srEtd=document.getElementById('supplierResponseEtd'),srRemarks=document.getElementById('supplierResponseRemarks'),srReason=document.getElementById('supplierResponseEditReason');
  const renderOrderItems=lines=>{
    const box=document.getElementById('poOrderItems');if(!box)return;
    box.innerHTML='';
    const source=lines||[];
    const rows=openOrdersMode?source.filter(line=>Number(line.supplier_approved_qty||0)>0):source;
    const pendingHasEffectiveCancellation=pendingOrdersMode&&source.some(line=>Number(line.cancelled_qty||0)>0);
    rows.forEach((line,i)=>{
      const el=document.createElement('div');
      el.className=`po-line-row${openOrdersMode?' is-open-order':''}${pageMode==='all'?' is-purchase-history':''}${pendingHasEffectiveCancellation?' is-pending-cancellation':''}`;
      const identity=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div>`;
      if(openOrdersMode){
        el.innerHTML=identity+`<div class="po-line-metric"><span>Qty</span><strong>${money(line.effective_qty)}</strong></div><div class="po-line-metric"><span>Dispatched</span><strong>${money(line.dispatched_qty)}</strong></div><div class="po-line-metric"><span>Remaining</span><strong>${money(line.remaining_dispatch)}</strong></div>`;
      }else if(pageMode==='all'){
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div><div class="po-line-metric"><span>Dispatched</span><strong>${money(line.dispatched_qty)}</strong></div><div class="po-line-metric"><span>Cancelled</span><strong>${money(line.cancelled_qty)}</strong></div><div class="po-line-metric"><span>Remaining</span><strong>${money(line.cancellable_qty)}</strong></div>`;
      }else if(pendingHasEffectiveCancellation){
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div><div class="po-line-metric pending-line-cancelled"><span>Cancelled</span><strong>${money(line.cancelled_qty)}</strong></div><div class="po-line-metric pending-line-remaining"><span>Remaining</span><strong>${money(line.remaining_ordered_qty)}</strong></div>`;
      }else{
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div>`;
      }
      box.append(el);
    });
  };
  const populateSupplierResponseForm=review=>{if(!srLineBox)return;const existing=Boolean(review?.has_response);srLineBox.innerHTML='';(review?.lines||[]).forEach((line,i)=>{const currentQty=Number(line.current_qty||0),confirmed=existing?Number(line.approved_qty||0):currentQty,fullyCancelled=currentQty<=0;const el=document.createElement('div');el.className='supplier-response-line';el.innerHTML=`<div><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}</small></div></div><div class="readonly-value supplier-response-ordered"><span>Current Qty</span><strong>${money(currentQty)}</strong></div><label class="form-field"><span>Confirmed Qty *</span><input type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" data-no-wheel="1" class="quantity-manual" data-sr-approved data-line-id="${line.purchase_order_line_id}" data-current="${currentQty}" value="${escapeHtml(confirmed)}"${fullyCancelled?' disabled':''}></label><div class="supplier-line-shortfall"><span data-sr-shortfall-label>Shortfall</span><strong data-sr-shortfall>${money(Math.max(currentQty-confirmed,0))}</strong><small class="quantity-overage-message" data-sr-overage hidden></small></div>`;srLineBox.append(el);});srInputs().forEach(input=>{input.addEventListener('input',srRecalc);input.addEventListener('wheel',()=>input.blur(),{passive:true});});if(srReference)srReference.value=existing?(review?.supplier_reference||''):'';if(srEtd)srEtd.value=existing?(review?.etd||''):'';if(srRemarks)srRemarks.value=existing?(review?.remarks||''):'';if(srReason)srReason.value='';srSetEditable(!existing||pendingOrdersMode);srClear();srRecalc();};
  let current=null,currentDetailsUrl='',currentUpdateUrl='',currentDispatchUrl='',historyReadOnly=false;
  const showError=m=>{error.textContent=m;error.hidden=false;}; const clearError=()=>{error.hidden=true;error.textContent='';};
  const closePo=()=>{setModal(poModal,false);poModal.classList.remove('cancellation-review-active');content.hidden=true;loading.hidden=true;clearError();current=null;};
  const setPoEdit=on=>{const editing=Boolean(on&&current?.can_edit);if(enablePo)enablePo.checked=editing;if(ordered)ordered.readOnly=!editing||Number(current?.line_count||0)>1;if(supplier)supplier.readOnly=true;if(poEditBadge)poEditBadge.hidden=!editing;if(poEditReasonSection)poEditReasonSection.hidden=!editing;if(savePo)savePo.hidden=!editing;if(cancelPo)cancelPo.hidden=!editing;if(multiEditNote)multiEditNote.hidden=Number(current?.line_count||0)<=1;};
  enablePo?.addEventListener('change',()=>setPoEdit(enablePo.checked));cancelPo?.addEventListener('click',closePo);poModal.querySelectorAll('[data-po-modal-close]').forEach(b=>b.addEventListener('click',closePo));
  const renderActivities=rows=>{const box=document.getElementById('dispatchActivityList');box.innerHTML='';(rows||[]).forEach(a=>{const e=document.createElement('div');e.className='timeline-entry';e.innerHTML=`<div class="timeline-dot"></div><div><div class="timeline-head"><strong>${escapeHtml(a.type)}</strong><span class="mono">${escapeHtml(a.activity_ref)}</span></div>${a.reason?`<p>${escapeHtml(a.reason)}</p>`:''}<small>${escapeHtml(a.created_at)} · ${escapeHtml(a.performed_by)}</small></div>`;box.append(e);});if(!rows?.length)box.innerHTML='<div class="stock-empty-note">No Shipment activity yet.</div>';};
  const receivingHtml=r=>{if(!r)return '';const receipts=r.receipts||[],usable=Number(r.good_received_qty||0),damaged=Number(r.damage_qty||0),missing=Number(r.missing_qty||0),received=Number(r.received_qty||0),remaining=Number(r.remaining_qty||0);const allocationPending=receipts.some(x=>Number(x.good_qty||0)>0&&!x.inventory_ref);let nextProcess='Physical Receipt Pending';if(received>0&&remaining>0)nextProcess='Complete Physical Receipt';else if(remaining<=0&&allocationPending)nextProcess='Warehouse Allocation Pending';else if(remaining<=0&&usable>0)nextProcess='Warehouse Allocation Completed';else if(remaining<=0&&received>0)nextProcess='No Usable Stock for Allocation';return `<div class="warehouse-readonly-progress warehouse-receiving-summary"><div class="warehouse-receiving-summary-head"><span>Warehouse Receiving</span></div><div class="warehouse-receiving-summary-grid"><div class="warehouse-receiving-metric"><span>Received Qty</span><strong>${money(received)} pcs</strong></div><div class="warehouse-receiving-metric damage-metric"><span>Damaged Qty</span><strong>${money(damaged)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Missing Qty</span><strong>${money(missing)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Usable Qty</span><strong>${money(usable)} pcs</strong></div><div class="warehouse-receiving-metric status-metric"><span>Status</span><strong>${escapeHtml(r.status_label)}</strong></div></div><div class="warehouse-receiving-next"><span>Next Process</span><strong>${escapeHtml(nextProcess)}</strong></div></div>`;};
  function openDeleteDispatch(row){
    if(!openOrdersMode||!row?.can_delete_dispatch||!row?.delete_dispatch_url)return;
    let modal=document.getElementById('deleteDispatchModal');
    if(!modal){
      modal=document.createElement('div');modal.id='deleteDispatchModal';modal.className='erp-modal';modal.setAttribute('aria-hidden','true');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
      modal.innerHTML=`<div class="erp-modal-backdrop" data-delete-dispatch-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Open Orders · Protected Action</p><div class="modal-title-line"><h2>Delete Dispatch</h2><span class="reference-chip mono" id="deleteDispatchRef">—</span></div></div><button class="modal-close-button" type="button" data-delete-dispatch-close>×</button></header><div class="erp-modal-body"><div class="modal-error" id="deleteDispatchError" hidden></div><div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>Dispatch ID</span><strong class="mono" id="deleteDispatchDispatch">—</strong></div><div class="system-detail"><span>Shipment ID</span><strong class="mono" id="deleteDispatchShipment">—</strong></div><div class="system-detail"><span>PO Number(s)</span><strong id="deleteDispatchPos">—</strong></div><div class="system-detail"><span>Supplier</span><strong id="deleteDispatchSupplier">—</strong></div><div class="system-detail"><span>Total Dispatch Qty</span><strong id="deleteDispatchQty">0</strong></div><div class="system-detail"><span>Current Status</span><strong id="deleteDispatchStatus">—</strong></div></div><div class="stock-empty-note danger-soft" id="deleteDispatchWarning">This will remove the Dispatch from active operations and remove its Shipment from Upcoming Shipments. The dispatched quantity will become available again on the Open Order.</div><div class="stock-empty-note danger-soft" id="deleteDispatchMultiWarning" hidden><strong>This Dispatch contains multiple Purchase Orders.</strong> Deleting it will void the entire Dispatch and Shipment.</div><div class="dispatch-detail-items" id="deleteDispatchLines"></div><label class="form-field"><span>Reason *</span><textarea id="deleteDispatchReason" maxlength="1000" placeholder="Why is this Dispatch being deleted?"></textarea></label><label class="form-field"><span>Current Password *</span><input id="deleteDispatchPassword" type="password" autocomplete="current-password"></label></div><footer class="erp-modal-footer"><div class="modal-footer-actions"><button class="btn btn-ghost" type="button" data-delete-dispatch-close>Cancel</button><button class="btn btn-danger" id="confirmDeleteDispatch" type="button">Delete Dispatch</button></div></footer></div>`;
      document.body.append(modal);
    }
    const errorBox=modal.querySelector('#deleteDispatchError'),reason=modal.querySelector('#deleteDispatchReason'),password=modal.querySelector('#deleteDispatchPassword'),submit=modal.querySelector('#confirmDeleteDispatch');
    const close=()=>{reason.value='';password.value='';errorBox.hidden=true;errorBox.textContent='';setModal(modal,false);};
    modal.querySelectorAll('[data-delete-dispatch-close]').forEach(button=>button.onclick=close);
    setText('deleteDispatchRef',row.dispatch_ref);setText('deleteDispatchDispatch',row.dispatch_ref);setText('deleteDispatchShipment',row.shipment_ref||'—');setText('deleteDispatchPos',(row.po_refs||[]).join(' · ')||row.po_ref||current?.po_ref||'—');setText('deleteDispatchSupplier',current?.supplier_name||'—');setText('deleteDispatchQty',money(row.shared_quantity??row.quantity));setText('deleteDispatchStatus',row.shipment_status_label||'—');
    const multi=modal.querySelector('#deleteDispatchMultiWarning');if(multi)multi.hidden=Number(row.po_count||0)<=1;
    const lines=modal.querySelector('#deleteDispatchLines');if(lines)lines.innerHTML=(row.lines||[]).map((line,i)=>`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span></small></div><span>Dispatch Qty <b>${money(line.quantity)}</b></span></div>`).join('');
    reason.value='';password.value='';errorBox.hidden=true;errorBox.textContent='';submit.disabled=false;
    submit.onclick=async()=>{
      errorBox.hidden=true;errorBox.textContent='';
      if(!reason.value.trim()){errorBox.textContent='Reason is required.';errorBox.hidden=false;return;}
      if(!password.value){errorBox.textContent='Current Password is required.';errorBox.hidden=false;return;}
      submit.disabled=true;
      try{const data=await fetchJson(row.delete_dispatch_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reason:reason.value,password:password.value})});close();successReload(data.message);}catch(e){errorBox.textContent=e.message;errorBox.hidden=false;}finally{submit.disabled=false;}
    };
    setModal(modal,true);
  }
  function dispatchCard(row){const card=document.createElement('div');card.className='dispatch-shipment-card';const finalNote=['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(row.shipment_status)?`${receivingHtml(row.warehouse_receiving)}<div class="stock-empty-note">Shipment movement complete · <strong>Warehouse Receipt is read-only here</strong></div>`:'';const voidNote=row.voided?`<div class="stock-empty-note danger-soft"><strong>Dispatch Voided</strong>${row.void_reason?` · ${escapeHtml(row.void_reason)}`:''}</div>`:'';const productLines=(row.lines||[]).map(line=>`<div><span>${escapeHtml(line.item_name)}</span><strong>${money(line.quantity)}</strong></div>`).join('');const deleteAction=(openOrdersMode&&row.can_delete_dispatch)?`<button type="button" class="btn btn-danger dispatch-delete-open">Delete Dispatch</button>`:'';card.innerHTML=`<div class="dispatch-card-head"><div><strong class="mono">${escapeHtml(row.dispatch_ref)}</strong><span>Shipment: <span class="mono">${escapeHtml(row.shipment_ref||'—')}</span></span></div><span class="status-badge phase4-status">${escapeHtml(row.shipment_status_label||'—')}</span></div><div class="phase4-mini-grid"><span>Products <b>${money(row.product_count||1)}</b></span><span>Total Qty <b>${money(row.quantity)}</b></span><span>Mode <b>${escapeHtml(row.transport_label)}</b></span><span>BL No <b class="mono">${escapeHtml(row.bl_number||'Not Recorded')}</b></span><span>Container <b class="mono">${escapeHtml(row.container_number||'—')}</b></span><span>Dispatch Date <b>${escapeHtml(row.dispatch_date)}</b></span><span>ETA <b>${escapeHtml(row.expected_arrival_date)}</b></span>${row.actual_port_arrival_date?`<span>Actual Port <b>${escapeHtml(row.actual_port_arrival_date)}</b></span>`:''}${row.cleared_from_port_date?`<span>Cleared Port <b>${escapeHtml(row.cleared_from_port_date)}</b></span>`:''}${row.actual_warehouse_arrival_date?`<span>Actual Warehouse <b>${escapeHtml(row.actual_warehouse_arrival_date)}</b></span>`:''}</div><div class="dispatch-card-products">${productLines}</div>${timelineHtml(row.steps||[])}${finalNote}${voidNote}<div class="form-actions"><button type="button" class="btn btn-row-action dispatch-details-open">View</button>${deleteAction}</div>`;card.querySelector('.dispatch-details-open').addEventListener('click',()=>openDispatch(row.details_url));card.querySelector('.dispatch-delete-open')?.addEventListener('click',()=>openDeleteDispatch(row));return card;}
  const renderDispatches=rows=>{const open=document.getElementById('poOpenDispatchList'),done=document.getElementById('poCompletedDispatchList'),doneSection=document.getElementById('completedDispatchSection');open.innerHTML='';done.innerHTML='';if(!current?.show_downstream){openDispatchSection.hidden=true;doneSection.hidden=true;return;}openDispatchSection.hidden=false;const openRows=rows.filter(r=>!r.completed),doneRows=rows.filter(r=>r.completed);openRows.forEach(r=>open.append(dispatchCard(r)));doneRows.forEach(r=>done.append(dispatchCard(r)));if(!openRows.length)open.innerHTML='<div class="stock-empty-note">No open Dispatches.</div>';doneSection.hidden=!doneRows.length;};
  const renderCancellations=(conversations,pending,summary)=>{
    const list=document.getElementById('poCancellationList'),summaryBox=document.getElementById('poCancellationSummary');
    if(!cancelSection||!list||!summaryBox)return;
    const visible=Boolean(summary?.has_history||pending);
    cancelSection.hidden=!visible; summaryBox.innerHTML=visible?cancellationSummaryHtml(summary):'';
    if(!visible){list.innerHTML='';if(pendingReview)pendingReview.hidden=true;return;}
    const unlinked=(current?.cancellations||[]).filter(row=>row.kind==='ACTION'&&!row.related_request_id);
    renderCancellationConversations(list,conversations||[],unlinked);
    if(pendingReview) pendingReview.hidden=!(pending&&current?.can_edit&&(openOrdersMode||pendingOrdersMode));
    if(pending&&pendingReview&&!pendingReview.hidden){
      setText('pendingCancellationRef',pending.request_ref||'—');
      setText('pendingCancellationRequester',pending.requested_by||'—');
      setText('pendingCancellationDate',pending.request_date||'—');
      setText('pendingCancellationStatus',pending.status_label||pending.status||'—');
      const link=document.getElementById('openPendingCancellationReview');
      if(link)link.href=pending.review_page_url||'#';
    }
  };
  const renderSupplierReview=review=>{if(!supplierReviewSection||openOrdersMode)return;supplierReviewSection.hidden=!review?.visible;if(!review?.visible)return;if(pendingOrdersMode){populateSupplierResponseForm(review);return;}const lineBox=document.getElementById('poSupplierReviewLines');if(!lineBox)return;lineBox.innerHTML='';setText('poSupplierReviewStatus',review.status_label||'—');setText('poSupplierReviewOrdered',money(review.current_qty||0));setText('poSupplierReviewApproved',review.has_response?money(review.approved_qty||0):'—');setText('poSupplierReviewShortfall',review.has_response?money(review.shortfall_qty||0):'—');setText('poSupplierReviewReference',review.has_response?(review.supplier_reference||'—'):'—');setText('poSupplierReviewEtd',review.has_response?(review.etd||'—'):'—');setText('poSupplierReviewRecordedBy',review.has_response?(review.recorded_by||'—'):'—');setText('poSupplierReviewRecordedAt',review.has_response?(review.recorded_at||'—'):'—');(review.lines||[]).forEach((line,i)=>{const el=document.createElement('div');el.className='po-line-row supplier-review-line';el.innerHTML=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}</small></div><div><span>Current Qty</span><strong>${money(line.current_qty||0)}</strong></div><div><span>Confirmed Qty</span><strong>${review.has_response?money(line.approved_qty||0):'—'}</strong></div><div><span>Shortfall</span><strong>${review.has_response?money(line.shortfall_qty||0):'—'}</strong></div>`;lineBox.append(el);});const waiting=document.getElementById('poSupplierReviewWaiting');if(waiting)waiting.hidden=review.has_response;if(openSupplierResponse){openSupplierResponse.hidden=!review.can_record;openSupplierResponse.textContent=review.has_response?'View Supplier Response':'Record Supplier Response';}};
  const srShowError=m=>{if(srError){srError.textContent=m;srError.hidden=false;}};const srClear=()=>{if(srError){srError.textContent='';srError.hidden=true;}};
  const srInputs=()=>[...srLineBox.querySelectorAll('[data-sr-approved]')];
  const srSetEditable=on=>{const existing=Boolean(current?.supplier_review?.has_response),editing=Boolean(!existing||on);srInputs().forEach(el=>el.readOnly=!editing);[srReference,srEtd,srRemarks].forEach(el=>{if(el)el.readOnly=!editing;});if(srEnable)srEnable.checked=Boolean(existing&&editing);if(srEditBadge)srEditBadge.hidden=!(existing&&editing);if(srEditReasonSection)srEditReasonSection.hidden=!(existing&&editing);if(srSave){srSave.hidden=!editing;srSave.textContent=pendingOrdersMode?'Save Supplier Response':(existing?'Save Supplier Response':'Record Supplier Response');}};
  const srRecalc=()=>{const box=document.getElementById('supplierResponseLive');if(!box)return;let currentTotal=0,approvedTotal=0,shortfallTotal=0,invalid=false;srInputs().forEach(input=>{input.value=input.value.replace(/[^0-9]/g,'');const currentQty=Number(input.dataset.current||0),approvedQty=Number(input.value||0),shortfall=Math.max(currentQty-approvedQty,0),over=Math.max(approvedQty-currentQty,0);currentTotal+=currentQty;approvedTotal+=approvedQty;shortfallTotal+=shortfall;invalid=invalid||over>0;const row=input.closest('.supplier-response-line');row?.classList.toggle('invalid',over>0);const value=row?.querySelector('[data-sr-shortfall]'),label=row?.querySelector('[data-sr-shortfall-label]'),message=row?.querySelector('[data-sr-overage]');if(label)label.textContent='Shortfall';if(value)value.textContent=money(shortfall);if(message){message.hidden=over<=0;message.textContent=over>0?`Confirmed Qty cannot exceed Current Qty by ${money(over)}.`:'';}});box.innerHTML=`<span>Total Current <strong>${money(currentTotal)}</strong></span><span>Total Confirmed <strong>${money(approvedTotal)}</strong></span><span>Total Shortfall <strong>${money(shortfallTotal)}</strong></span>`;if(srSave)srSave.disabled=invalid||currentTotal<=0;};
  const srClose=()=>{if(srModal)setModal(srModal,false);srClear();};srModal?.querySelectorAll('[data-supplier-response-close]').forEach(b=>b.addEventListener('click',srClose));srEnable?.addEventListener('change',()=>srSetEditable(srEnable.checked));
  const srOpen=()=>{if(!current?.supplier_review||!srModal)return;const review=current.supplier_review,existing=Boolean(review.has_response);setText('supplierResponsePo',current.po_ref);setText('supplierResponseOrdered',money(review.current_qty||0));const refBadge=document.getElementById('supplierResponseRef');if(refBadge){refBadge.hidden=!existing;refBadge.textContent=review.response?.response_ref||'—';}setText('supplierResponseTitle',existing?'Supplier Response':'Record Supplier Response');populateSupplierResponseForm(review);if(srEditMode)srEditMode.hidden=!existing;srSetEditable(!existing);setModal(srModal,true);};openSupplierResponse?.addEventListener('click',srOpen);
  const removePendingPoRow=(poId)=>{const row=document.querySelector(`[data-po-row="${poId}"]`);if(row)row.remove();const summary=document.getElementById('poListPaginationSummary');if(summary){const total=Math.max(0,Number(summary.dataset.total||0)-1),page=Math.max(1,Number(summary.dataset.page||1)),pages=Math.max(1,Math.ceil(total/10));summary.dataset.total=String(total);summary.dataset.pages=String(pages);summary.textContent=`Page ${Math.min(page,pages)} of ${pages} · ${total} PO${total===1?'':'s'}`;}const body=document.querySelector('.po-table tbody');if(body&&!body.querySelector('[data-po-row]'))body.innerHTML='<tr><td colspan="7"><div class="empty-state"><strong>No Pending Orders found</strong><span>Supplier-reviewed orders have moved to their next workflow automatically.</span></div></td></tr>';};
  srSave?.addEventListener('click',async()=>{srClear();try{const existing=Boolean(current?.supplier_review?.has_response),approvals=srInputs().map(input=>({purchase_order_line_id:input.dataset.lineId,approved_qty:input.value}));const data=await fetchJson(current.supplier_review.response_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approvals,supplier_reference:srReference?.value||'',etd:srEtd?.value||'',remarks:srRemarks?.value||'',edit_reason:existing?(srReason?.value||''):''})});if(pendingOrdersMode&&data.po&&data.canonical_state?.supplier_response_complete&&!data.canonical_state?.pending_eligible){const poId=data.po.id;closePo();removePendingPoRow(poId);toast(data.message);return;}srClose();if(data.po){fillPo(data.po);updatePoListRow(data.po);}toast(data.message);}catch(e){srShowError(e.message);}});
  const updatePoListRow=po=>{const row=document.querySelector(`[data-po-row="${po.id}"]`);if(!row)return;const status=row.querySelector('.po-list-status .status-badge');if(status){status.textContent=openOrdersMode?(po.open_order_status_label||'Order Placed'):po.status_label;[...status.classList].filter(c=>c.startsWith('status-')).forEach(c=>status.classList.remove(c));if(po.status)status.classList.add(`status-${String(po.status).toLowerCase().replaceAll('_','-')}`);}const qty=row.querySelector('[data-open-order-qty]');if(openOrdersMode&&qty)qty.textContent=money(po.progress?.effective||0);};
  const selectedDirectLine=()=>{const id=Number(directLine?.value||0);return (current?.lines||[]).find(row=>Number(row.id)===id)||null;};
  const populateLineSelect=(select,rows,labelQty)=>{if(!select)return;select.innerHTML='';rows.forEach(row=>select.add(new Option(`${row.item_code} — ${row.item_name} · ${money(row[labelQty])} available`,row.id)));};
  const refreshDirectCancelCounter=()=>{const line=selectedDirectLine(),input=document.getElementById('directCancelQty'),button=document.getElementById('applyDirectCancellation');if(!line||!input)return;const partial=directType.value==='PARTIAL';directQtyWrap.hidden=!partial;if(!partial){input.value='';if(button)button.disabled=false;return;}input.value=input.value.replace(/[^0-9]/g,'');const entered=Number(input.value||0),remaining=Number(line.cancellable_qty||0)-entered;quantityCounter?.paint({remaining,counter:document.getElementById('directCancelRemainingAfter'),container:document.getElementById('directCancelRemainingCounter'),inputs:[input],message:document.getElementById('directCancelOverage'),overageLabel:'Cancellation quantity exceeds available quantity by'});if(!quantityCounter)setText('directCancelRemainingAfter',money(remaining));if(button)button.disabled=!(entered>0&&remaining>=0);};
  function syncDirectLine(){const line=selectedDirectLine();if(!line)return;if(directLineCounter)directLineCounter.innerHTML=openOrdersMode?`<span>Qty <strong>${money(line.effective_qty)}</strong></span><span>Dispatched <strong>${money(line.dispatched_qty)}</strong></span><span>Available to Cancel <strong>${money(line.cancellable_qty)}</strong></span>`:`<span>Approved <strong>${money(line.supplier_approved_qty)}</strong></span><span>Dispatched <strong>${money(line.dispatched_qty)}</strong></span><span>Available to Cancel <strong>${money(line.cancellable_qty)}</strong></span>`;document.getElementById('directCancelQty').value='';refreshDirectCancelCounter();}
  directLine?.addEventListener('change',syncDirectLine);directType?.addEventListener('change',refreshDirectCancelCounter);document.getElementById('directCancelQty')?.addEventListener('input',refreshDirectCancelCounter);

  // Multi-product Dispatch wizard. Product identity is selected first; quantity belongs to Step 02.
  let dispatchStep=1,dispatchSelected=new Map();
  const dispatchEligible=()=> (current?.lines||[]).filter(row=>Number(row.supplier_approved_qty||0)>0&&Number(row.remaining_dispatch||0)>0);
  const dispatchLineById=id=>(current?.lines||[]).find(row=>Number(row.id)===Number(id))||null;
  const dispatchMessage=(message='',invalid=false)=>{if(!dispatchMsg)return;dispatchMsg.textContent=message;dispatchMsg.hidden=!message;dispatchMsg.className=`allocation-message${message?(invalid?' is-invalid':' is-valid'):''}`;};
  const dispatchSelectionRows=()=>[...dispatchSelected.keys()].map(dispatchLineById).filter(Boolean);
  function setDispatchStep(step){dispatchStep=Math.max(1,Math.min(4,Number(step)||1));dispatchSteps.forEach((el,i)=>{if(el)el.hidden=(i+1)!==dispatchStep;});dispatchSummaries.forEach((el,i)=>{if(el)el.hidden=dispatchStep<=i+1;});document.querySelectorAll('[data-dispatch-step-dot]').forEach(el=>{const n=Number(el.dataset.dispatchStepDot);el.classList.toggle('active',n===dispatchStep);el.classList.toggle('complete',n<dispatchStep);});dispatchMessage();if(dispatchStep===2)renderDispatchQuantities();if(dispatchStep===4)renderDispatchReview();}
  function renderDispatchProducts(){if(!dispatchProductOptions)return;dispatchProductOptions.innerHTML='';const term=String(document.getElementById('dispatchProductSearch')?.value||'').trim().toLowerCase();const rows=dispatchEligible().filter(line=>!term||[line.item_code,line.item_name,line.nupco_code].some(v=>String(v||'').toLowerCase().includes(term)));if(!rows.length){dispatchProductOptions.innerHTML=`<div class="stock-empty-note">${term?'No eligible Product matches this search.':'No confirmed Product has quantity remaining to Dispatch.'}</div>`;setText('dispatchSelectedCount',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} Selected`);return;}rows.forEach(line=>{const selected=dispatchSelected.has(Number(line.id));const el=document.createElement('label');el.className=`dispatch-product-option${selected?' selected':''}`;el.innerHTML=`<input type="checkbox" data-dispatch-product="${line.id}" ${selected?'checked':''}><span class="dispatch-product-check">✓</span><span class="dispatch-product-identity"><strong>${escapeHtml(line.item_name)}</strong><small><span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></span>`;const input=el.querySelector('input');input.addEventListener('change',()=>{const id=Number(line.id);if(input.checked){if(!dispatchSelected.has(id))dispatchSelected.set(id,'');}else dispatchSelected.delete(id);renderDispatchProducts();});dispatchProductOptions.append(el);});const count=dispatchSelected.size;setText('dispatchSelectedCount',`${count} Product${count===1?'':'s'} Selected`);}
  function resetDispatchWizard(){dispatchSelected=new Map();dispatchStep=1;const search=document.getElementById('dispatchProductSearch');if(search)search.value='';document.getElementById('newDispatchMode').value='AIR';document.getElementById('newDispatchDate').value='';document.getElementById('newDispatchEta').value='';document.getElementById('newDispatchBl').value='';document.getElementById('newDispatchContainer').value='';const eligible=dispatchEligible(),single=eligible.length===1;if(single)dispatchSelected.set(Number(eligible[0].id),'');renderDispatchProducts();dispatchSummaries.forEach(el=>el&&(el.hidden=true));const back=document.getElementById('dispatchStep2Back');if(back)back.hidden=single;const editProducts=document.querySelector('[data-dispatch-edit-step="1"]');if(editProducts)editProducts.hidden=single;if(single){setText('dispatchStep1SummaryText',`1 Product Auto-Selected · ${eligible[0].item_name}`);setDispatchStep(2);}else setDispatchStep(1);}
  function quantityValue(id){const raw=String(dispatchSelected.get(Number(id))??'').trim();return /^\d+$/.test(raw)?Number(raw):0;}
  function renderDispatchQuantities(){if(!dispatchQuantityCards)return;dispatchQuantityCards.innerHTML='';const rows=dispatchSelectionRows();let total=0;rows.forEach(line=>{const id=Number(line.id),qty=quantityValue(id),remaining=Number(line.remaining_dispatch||0),after=remaining-qty;total+=qty;const card=document.createElement('div');card.className='dispatch-quantity-card';const metrics=openOrdersMode?`<span>Qty <b>${money(line.effective_qty)}</b></span><span>Already Dispatched <b>${money(line.dispatched_qty)}</b></span><span>Remaining <b>${money(remaining)}</b></span>`:`<span>Ordered <b>${money(line.ordered_qty)}</b></span><span>Approved <b>${money(line.supplier_approved_qty)}</b></span><span>Cancelled <b>${money(line.cancelled_qty)}</b></span><span>Effective <b>${money(line.effective_qty)}</b></span><span>Already Dispatched <b>${money(line.dispatched_qty)}</b></span><span>Remaining <b>${money(remaining)}</b></span>`;card.innerHTML=`<div class="dispatch-quantity-head"><div><strong>${escapeHtml(line.item_name)}</strong><small>Item Code: <span class="mono">${escapeHtml(line.item_code)}</span></small></div></div><div class="dispatch-quantity-metrics">${metrics}</div><div class="dispatch-qty-entry"><label class="form-field"><span>Dispatch Now *</span><input type="text" inputmode="numeric" pattern="[0-9]+" data-no-wheel="1" data-dispatch-qty="${id}" class="quantity-manual" value="${escapeHtml(dispatchSelected.get(id)||'')}"></label><div class="dispatch-after"><span>Remaining After Dispatch</span><strong data-dispatch-after>${money(after)}</strong></div></div><small class="quantity-overage-message" data-dispatch-overage hidden></small>`;const input=card.querySelector('[data-dispatch-qty]');const paint=()=>{const q=quantityValue(id),remainingAfter=remaining-q;quantityCounter?.paint({remaining:remainingAfter,counter:card.querySelector('[data-dispatch-after]'),container:card.querySelector('.dispatch-after'),inputs:[input],message:card.querySelector('[data-dispatch-overage]'),overageLabel:`Dispatch quantity for ${line.item_name} exceeds remaining quantity by`});if(!quantityCounter)card.querySelector('[data-dispatch-after]').textContent=money(remainingAfter);};input.addEventListener('wheel',()=>input.blur(),{passive:true});input.addEventListener('input',()=>{dispatchSelected.set(id,input.value.replace(/[^0-9]/g,''));if(input.value!==dispatchSelected.get(id))input.value=dispatchSelected.get(id);paint();renderDispatchQuantityTotals();});paint();dispatchQuantityCards.append(card);});setText('dispatchQtyProductCount',rows.length);setText('dispatchQtyTotal',money(total));renderDispatchQuantityTotals();}
  function renderDispatchQuantityTotals(){const rows=dispatchSelectionRows();const total=rows.reduce((sum,line)=>sum+quantityValue(line.id),0);setText('dispatchQtyProductCount',rows.length);setText('dispatchQtyTotal',money(total));const continueButton=document.getElementById('dispatchStep2Continue');if(continueButton)continueButton.disabled=Boolean(validateDispatchQuantities());}
  function validateDispatchQuantities(){for(const line of dispatchSelectionRows()){const qty=quantityValue(line.id),remaining=Number(line.remaining_dispatch||0);if(!qty)return `Enter Dispatch Now quantity for ${line.item_name}.`;if(qty>remaining)return `Dispatch quantity for ${line.item_name} exceeds its remaining quantity of ${money(remaining)}.`;}return '';}
  function renderDispatchReview(){if(!dispatchReview)return;const rows=dispatchSelectionRows(),total=rows.reduce((sum,line)=>sum+quantityValue(line.id),0),mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();dispatchReview.innerHTML=`<div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>PO</span><strong class="mono">${escapeHtml(current?.po_ref||'—')}</strong></div><div class="system-detail"><span>Transport</span><strong>${escapeHtml(mode==='SEA'?'Sea':'Air')}</strong></div><div class="system-detail"><span>Dispatch Date</span><strong>${escapeHtml(date||'—')}</strong></div><div class="system-detail"><span>ETA</span><strong>${escapeHtml(eta||'—')}</strong></div><div class="system-detail"><span>BL No</span><strong class="mono">${escapeHtml(bl||'—')}</strong></div><div class="system-detail"><span>Container</span><strong class="mono">${escapeHtml(container||'—')}</strong></div><div class="system-detail"><span>Products</span><strong>${rows.length}</strong></div><div class="system-detail"><span>Total Qty</span><strong>${money(total)}</strong></div></div><div class="dispatch-review-lines">${rows.map(line=>`<div><span><strong>${escapeHtml(line.item_name)}</strong><small class="mono">${escapeHtml(line.item_code)}</small></span><b>${money(quantityValue(line.id))}</b></div>`).join('')}</div>`;}
  document.getElementById('dispatchProductSearch')?.addEventListener('input',renderDispatchProducts);
  document.getElementById('dispatchStep1Continue')?.addEventListener('click',()=>{if(!dispatchSelected.size){dispatchMessage('Select at least one Product for this Dispatch.',true);return;}setText('dispatchStep1SummaryText',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} Selected · ${dispatchSelectionRows().map(x=>x.item_name).join(', ')}`);setDispatchStep(2);});
  document.getElementById('dispatchStep2Back')?.addEventListener('click',()=>{if(dispatchEligible().length!==1)setDispatchStep(1);});
  document.getElementById('dispatchStep2Continue')?.addEventListener('click',()=>{const msg=validateDispatchQuantities();if(msg){dispatchMessage(msg,true);return;}const total=dispatchSelectionRows().reduce((sum,line)=>sum+quantityValue(line.id),0);setText('dispatchStep2SummaryText',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} · ${money(total)} Units`);setDispatchStep(3);});
  document.getElementById('dispatchStep3Back')?.addEventListener('click',()=>setDispatchStep(2));
  document.getElementById('dispatchStep3Continue')?.addEventListener('click',()=>{const mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();if(!mode||!date||!eta){dispatchMessage('Transport Mode, Dispatch Date and ETA are required.',true);return;}if(!bl){dispatchMessage('BL No is required.',true);return;}if(eta<date){dispatchMessage('ETA cannot be earlier than Dispatch Date.',true);return;}setText('dispatchStep3SummaryText',`${mode==='SEA'?'Sea':'Air'} · BL ${bl}${container?` · Container ${container}`:''} · ${date} · ETA ${eta}`);setDispatchStep(4);});
  document.getElementById('dispatchStep4Back')?.addEventListener('click',()=>setDispatchStep(3));
  document.querySelectorAll('[data-dispatch-edit-step]').forEach(btn=>btn.addEventListener('click',()=>{const step=Number(btn.dataset.dispatchEditStep);setDispatchStep(step===1&&dispatchEligible().length===1?2:step);}));
  function fillPo(po){
    current=po;
    const activeLines=openOrdersMode?(po.lines||[]).filter(row=>Number(row.supplier_approved_qty||0)>0):(po.lines||[]);
    setText('modalPoRef',po.po_ref);setText('modalPoRequester',po.requester);setText('modalPoCreated',po.created_at);setText('modalPoManufacturer',po.supplier_name||po.line.manufacturer);setText('modalPoEmailText',po.supplier_email);setText('modalPoProductCount',activeLines.length);setText('modalPoTotalOrdered',money(po.progress.original_ordered));setText('modalPoOperationalTotal',money(po.progress.effective));
    renderOrderItems(po.lines||[]);
    if(pendingCancellationQuantityGrid){
      const effectiveCancelled=Number(po.progress.cancelled||0);
      pendingCancellationQuantityGrid.hidden=!(effectiveCancelled>0);
      setText('pendingQtyOrdered',money(po.progress.original_ordered));
      setText('pendingQtyCancelled',money(effectiveCancelled));
      setText('pendingQtyRemaining',money(po.progress.remaining_ordered));
    }
    if(ordered)ordered.value=po.line_count===1?po.line.ordered_qty:po.progress.original_ordered;if(supplier)supplier.value=po.supplier_email;setText('poProgressOriginal',money(po.progress.original_ordered));setText('poProgressCancelled',money(po.progress.cancelled));setText('poProgressEffective',money(po.progress.effective));setText('poProgressDispatched',money(po.progress.dispatched));setText('poProgressRemaining',money(po.progress.remaining_dispatch));setText('poProgressStatus',openOrdersMode?(po.open_order_status_label||'Order Placed'):po.status_label);setText('poEmailStatus',po.email_status_label);if(poProgressGrid)poProgressGrid.hidden=!po.show_downstream;setPoEdit(false);document.getElementById('modalPoEditReason')&&(document.getElementById('modalPoEditReason').value='');if(sendSection)sendSection.hidden=openOrdersMode;if(sendBtn)sendBtn.hidden=!po.can_send;if(downloadPdfBtn){downloadPdfBtn.href=po.pdf_url||'#';downloadPdfBtn.hidden=!po.pdf_url;}renderSupplierReview(po.supplier_review);renderCancellations(po.cancellation_conversations||[],po.pending_cancellation,po.cancellation_summary);
    if(!pendingOrdersMode){if(dispatchSection)dispatchSection.hidden=!po.show_downstream;toggleDispatch&&(toggleDispatch.hidden=!po.can_dispatch);dispatchBox&&(dispatchBox.hidden=true);dispatchSelected=new Map();dispatchMessage();renderDispatches(po.dispatches||[]);directSection&&(directSection.hidden=!po.can_cancel);if(directSection&&!directSection.hidden){if(openOrdersMode&&directPageLink){directPageLink.href=po.direct_cancel_page_url||'#';}else{populateLineSelect(directLine,(po.lines||[]).filter(row=>Number(row.cancellable_qty)>0),'cancellable_qty');if(directType)directType.value='FULL';if(directQtyWrap)directQtyWrap.hidden=true;const directQty=document.getElementById('directCancelQty'),directRemarks=document.getElementById('directCancelRemarks');if(directQty)directQty.value='';if(directRemarks)directRemarks.value='';syncDirectLine();}}}
  }
  async function loadPo(url,{open=true}={}){if(open)setModal(poModal,true);loading.hidden=false;content.hidden=true;clearError();try{const data=await fetchJson(url);if(historyReadOnly&&data.po){data.po.can_edit=false;data.po.can_send=false;data.po.can_dispatch=false;data.po.can_cancel=false;if(data.po.supplier_review)data.po.supplier_review.can_record=false;}fillPo(data.po);const editControls=document.getElementById('poEditControls');if(editControls)editControls.hidden=historyReadOnly;content.hidden=false;currentDetailsUrl=url;}catch(e){showError(e.message);}finally{loading.hidden=true;}}
  document.querySelectorAll('.po-details-trigger').forEach(b=>b.addEventListener('click',()=>{historyReadOnly=b.dataset.historyReadOnly==='1';currentUpdateUrl=b.dataset.updateUrl;currentDispatchUrl=b.dataset.dispatchUrl;loadPo(b.dataset.detailsUrl);}));const autoOpenPoId=new URLSearchParams(window.location.search).get('open');if(autoOpenPoId){const row=document.querySelector(`[data-po-row="${CSS.escape(autoOpenPoId)}"] .po-details-trigger`);if(row)setTimeout(()=>row.click(),80);}
  sendBtn?.addEventListener('click',()=>{clearError();if(!current?.email_url){showError('PO Email page is unavailable.');return;}window.location.href=current.email_url;});
  savePo?.addEventListener('click',async()=>{clearError();try{const data=await fetchJson(currentUpdateUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ordered_qty:current.line_count===1?ordered.value:current.progress.original_ordered,supplier_email:supplier.value,edit_reason:document.getElementById('modalPoEditReason').value})});closePo();successReload(data.message);}catch(e){showError(e.message);}});
  toggleDispatch?.addEventListener('click',()=>{dispatchBox.hidden=!dispatchBox.hidden;if(!dispatchBox.hidden)resetDispatchWizard();});document.getElementById('cancelAddDispatch')?.addEventListener('click',()=>{dispatchBox.hidden=true;dispatchSelected=new Map();dispatchMessage();});
  createDispatch?.addEventListener('click',async()=>{clearError();const qtyError=validateDispatchQuantities();if(qtyError){dispatchMessage(qtyError,true);setDispatchStep(2);return;}const mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();if(!mode||!date||!eta){dispatchMessage('Transport Mode, Dispatch Date and ETA are required.',true);setDispatchStep(3);return;}if(!bl){dispatchMessage('BL No is required.',true);setDispatchStep(3);return;}if(eta<date){dispatchMessage('ETA cannot be earlier than Dispatch Date.',true);setDispatchStep(3);return;}const payload={lines:dispatchSelectionRows().map(line=>({purchase_order_line_id:line.id,dispatched_qty:quantityValue(line.id)})),transport_mode:mode,dispatch_date:date,expected_arrival_date:eta,bl_number:bl,container_number:container};createDispatch.disabled=true;const original=createDispatch.textContent;createDispatch.textContent='Confirming…';try{const data=await fetchJson(currentDispatchUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});dispatchBox.hidden=true;dispatchSelected=new Map();await loadPo(currentDetailsUrl,{open:false});toast(data.message);}catch(e){dispatchMessage(e.message||'Unable to create Dispatch.',true);}finally{createDispatch.disabled=false;createDispatch.textContent=original;}});
  document.getElementById('applyDirectCancellation')?.addEventListener('click',async()=>{clearError();const line=selectedDirectLine();if(!line){showError('Select a Product line to cancel.');return;}try{const data=await fetchJson(current.direct_cancel_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({purchase_order_line_id:line.id,cancellation_type:directType.value,cancellation_qty:document.getElementById('directCancelQty').value,remarks:document.getElementById('directCancelRemarks').value})});if(data.po){fillPo(data.po);updatePoListRow(data.po);}toast(data.message);}catch(e){showError(e.message);}});

  // Dedicated nested Dispatch / Shipment modal.
  const dModal=document.getElementById('dispatchDetailsModal'),dLoading=document.getElementById('dispatchModalLoading'),dContent=document.getElementById('dispatchModalContent'),dError=document.getElementById('dispatchModalError'),dEnable=document.getElementById('enableDispatchEdit'),dBadge=document.getElementById('dispatchEditBadge'),dSave=document.getElementById('saveDispatchChanges'),dCancel=document.getElementById('cancelDispatchEdit'),dReasonSection=document.getElementById('dispatchEditReasonSection');
  let dCurrent=null,currentDispatchDetailsUrl='';
  const dShowError=m=>{dError.textContent=m;dError.hidden=false;}; const dClear=()=>{dError.hidden=true;dError.textContent='';};
  const closeDispatch=()=>{setModal(dModal,false);dContent.hidden=true;dLoading.hidden=true;dClear();dCurrent=null;}; dModal?.querySelectorAll('[data-dispatch-modal-close]').forEach(b=>b.addEventListener('click',closeDispatch));
  const setDispatchEdit=on=>{const editing=Boolean(on&&dCurrent?.can_edit);if(dEnable)dEnable.checked=editing;const qty=document.getElementById('dispatchEditQty');if(qty)qty.readOnly=!(editing&&dCurrent?.quantity_editable);const bl=document.getElementById('dispatchBlNumber'),container=document.getElementById('dispatchContainerNumber');if(bl)bl.readOnly=!editing;if(container)container.readOnly=!editing;document.getElementById('dispatchEditMode').disabled=true;document.getElementById('dispatchEditDate').readOnly=true;document.getElementById('dispatchEditEta').readOnly=true;if(dBadge)dBadge.hidden=!editing;if(dSave)dSave.hidden=!editing;if(dCancel)dCancel.hidden=!editing;if(dReasonSection)dReasonSection.hidden=!editing;}; dEnable?.addEventListener('change',()=>setDispatchEdit(dEnable.checked));dCancel?.addEventListener('click',closeDispatch);
  function fillDispatch(d){dCurrent=d;setText('dispatchModalRef',d.dispatch_ref);setText('dispatchPoRef',(d.po_refs||[]).join(' · ')||d.po_ref||'—');setText('dispatchShipmentRef',d.shipment_ref);setText('dispatchProductCount',d.product_count||1);setText('dispatchTotalQty',money(d.quantity));setText('dispatchShipmentStatus',d.status_label);const list=document.getElementById('dispatchItemsList');if(list)list.innerHTML=(d.lines||[]).map((line,i)=>openOrdersMode?`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><span>Qty <b>${money(line.effective_qty)}</b></span><span>This Dispatch <b>${money(line.quantity)}</b></span></div>`:`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><span>Ordered <b>${money(line.ordered_qty)}</b></span><span>Approved <b>${money(line.supplier_approved_qty)}</b></span><span>Dispatched <b>${money(line.quantity)}</b></span></div>`).join('');const qty=document.getElementById('dispatchEditQty');if(qty)qty.value=d.quantity;const bl=document.getElementById('dispatchBlNumber'),container=document.getElementById('dispatchContainerNumber');if(bl)bl.value=d.bl_number||'';if(container)container.value=d.container_number||'';const qtyWrap=document.getElementById('dispatchEditQtyWrap'),multiNote=document.getElementById('dispatchMultiEditNote');if(qtyWrap)qtyWrap.hidden=!d.quantity_editable;if(multiNote)multiNote.hidden=Boolean(d.quantity_editable);document.getElementById('dispatchEditMode').value=d.transport_mode;document.getElementById('dispatchEditDate').value=d.dispatch_date;document.getElementById('dispatchEditEta').value=d.eta;document.getElementById('dispatchEditReason').value='';setText('dispatchActualDispatchDate',d.dispatch_date);setText('dispatchEtaText',d.eta);setText('dispatchPortArrival',d.actual_port_arrival_date||'—');setText('dispatchClearedPort',d.cleared_from_port_date||'—');setText('dispatchWarehouseArrival',d.actual_warehouse_arrival_date||'—');document.getElementById('dispatchTimeline').innerHTML=timelineHtml(d.steps||[]);renderActivities(d.activities);setDispatchEdit(false);}
  async function openDispatch(url){currentDispatchDetailsUrl=url;setModal(dModal,true);dLoading.hidden=false;dContent.hidden=true;dClear();try{const data=await fetchJson(url);if(historyReadOnly&&data.dispatch)data.dispatch.can_edit=false;fillDispatch(data.dispatch);const editBar=dEnable?.closest('.modal-mode-bar');if(editBar)editBar.hidden=historyReadOnly||!data.dispatch?.quantity_editable;dContent.hidden=false;}catch(e){dShowError(e.message);}finally{dLoading.hidden=true;}}
  dSave?.addEventListener('click',async()=>{dClear();try{const data=await fetchJson(dCurrent.update_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({dispatched_qty:dCurrent.quantity_editable?document.getElementById('dispatchEditQty').value:'',transport_mode:document.getElementById('dispatchEditMode').value,dispatch_date:document.getElementById('dispatchEditDate').value,expected_arrival_date:document.getElementById('dispatchEditEta').value,bl_number:document.getElementById('dispatchBlNumber').value.trim(),container_number:document.getElementById('dispatchContainerNumber').value.trim(),edit_reason:document.getElementById('dispatchEditReason').value})});closeDispatch();await loadPo(currentDetailsUrl,{open:false});toast(data.message);}catch(e){dShowError(e.message);}});
})();


// Upcoming Shipments: edit data requires a reason; normal status progression uses confirmation only.
(() => {
  const modal=document.getElementById('shipmentDetailsModal');if(!modal)return;
  const {fetchJson,setModal,escapeHtml,timelineHtml,successReload,setText,toast,openShipmentStatusConfirm,statusLabel,money:formatQty}=window.erpPhase4;
  const loading=document.getElementById('shipmentModalLoading'),content=document.getElementById('shipmentModalContent'),error=document.getElementById('shipmentModalError'),enable=document.getElementById('enableShipmentEdit'),badge=document.getElementById('shipmentEditBadge'),save=document.getElementById('saveShipmentChanges'),cancel=document.getElementById('cancelShipmentEdit'),reasonSection=document.getElementById('shipmentEditReasonSection');
  const mode=document.getElementById('shipmentMode'),dispatchDate=document.getElementById('shipmentDispatchDate'),eta=document.getElementById('shipmentEta'),blNumber=document.getElementById('shipmentBlNumber'),containerNumber=document.getElementById('shipmentContainerNumber'),status=document.getElementById('shipmentStatus'),portWrap=document.getElementById('shipmentPortArrivalWrap'),port=document.getElementById('shipmentPortArrivalDate'),clearedWrap=document.getElementById('shipmentClearedPortWrap'),cleared=document.getElementById('shipmentClearedPortDate'),warehouseWrap=document.getElementById('shipmentWarehouseArrivalWrap'),warehouse=document.getElementById('shipmentWarehouseArrivalDate'),statusAction=document.getElementById('shipmentStatusAction');
  let current=null,updateUrl='',detailsUrl='';
  const showError=m=>{error.textContent=m;error.hidden=false;};const close=()=>{setModal(modal,false);content.hidden=true;loading.hidden=true;error.hidden=true;current=null;};
  modal.querySelectorAll('[data-shipment-modal-close]').forEach(b=>b.addEventListener('click',close));
  const setEdit=on=>{const editing=Boolean(on&&current?.can_edit);if(enable)enable.checked=editing;mode.disabled=!editing;dispatchDate.readOnly=!editing;eta.readOnly=!editing;if(blNumber)blNumber.readOnly=!editing;if(containerNumber)containerNumber.readOnly=!editing;status.disabled=true;port.readOnly=true;if(cleared)cleared.readOnly=true;warehouse.readOnly=true;if(badge)badge.hidden=!editing;if(save)save.hidden=!editing;if(cancel)cancel.hidden=!editing;if(reasonSection)reasonSection.hidden=!editing;};enable?.addEventListener('change',()=>setEdit(enable.checked));cancel?.addEventListener('click',close);
  function renderActivities(rows){const box=document.getElementById('shipmentActivityList');box.innerHTML='';(rows||[]).forEach(a=>{const el=document.createElement('div');el.className='timeline-entry';el.innerHTML=`<div class="timeline-dot"></div><div><div class="timeline-head"><strong>${escapeHtml(a.type)}</strong><span class="mono">${escapeHtml(a.activity_ref)}</span></div>${a.reason?`<p>${escapeHtml(a.reason)}</p>`:''}<small>${escapeHtml(a.created_at)} · ${escapeHtml(a.performed_by)}</small></div>`;box.append(el);});if(!rows?.length)box.innerHTML='<div class="stock-empty-note">No Shipment activity yet.</div>';}
  function localSteps(s){
    const activityBy={};(s.activities||[]).forEach(a=>{if(a.new_status)activityBy[a.new_status]=a.created_at;});
    const reachedPort=['ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status);
    const cleared=['CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status);
    const reachedWarehouse=['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status);
    const portLabel=cleared?'Cleared from Port':(s.status==='ARRIVED_AT_PORT'?'Arrived at Port':'Port');
    const warehouseLabel=s.status==='RECEIVED_IN_WAREHOUSE'?'Received in Warehouse':(s.status==='ARRIVED_AT_WAREHOUSE'?'Arrived in Warehouse':'Warehouse');
    return [
      {key:'DISPATCHED',label:'Dispatched',done:true,date:s.dispatch_date||''},
      {key:'IN_TRANSIT',label:'In Transit',done:['IN_TRANSIT','ARRIVED_AT_PORT','CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status),date:activityBy.IN_TRANSIT||''},
      {key:'PORT',label:portLabel,done:reachedPort,date:s.cleared_from_port_date||s.actual_port_arrival_date||''},
      {key:'WAREHOUSE',label:warehouseLabel,done:reachedWarehouse,date:s.status==='RECEIVED_IN_WAREHOUSE'?(activityBy.RECEIVED_IN_WAREHOUSE||s.actual_warehouse_arrival_date||''):(s.actual_warehouse_arrival_date||'')},
    ];
  }
  function renderStatusAction(s){statusAction.hidden=true;statusAction.innerHTML='';if(!s.can_edit||['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status))return;let next,label,dateLabel='',dateKey='',dateMin='';if(s.status==='DISPATCHED'){next='IN_TRANSIT';label='Mark as In Transit';}else if(s.status==='IN_TRANSIT'){next='ARRIVED_AT_PORT';label='Mark as Arrived at Port';dateLabel='Port Arrival Date *';dateKey='actual_port_arrival_date';dateMin=s.dispatch_date;}else if(s.status==='ARRIVED_AT_PORT'){next='CLEARED_FROM_PORT';label='Clear from Port';dateLabel='Cleared from Port Date *';dateKey='cleared_from_port_date';dateMin=s.actual_port_arrival_date||s.dispatch_date;}else return;statusAction.hidden=false;statusAction.innerHTML=`<h3>${escapeHtml(label)}</h3><p class="muted-text">Normal Shipment progression requires confirmation only. No reason is required.</p><button class="btn btn-row-action" type="button" id="shipmentApplyNextStatus">${escapeHtml(label)}</button>`;statusAction.querySelector('#shipmentApplyNextStatus').addEventListener('click',()=>openShipmentStatusConfirm({title:label,poRef:(s.po_refs||[]).join(' · ')||s.po_ref,dispatchRef:s.dispatch_ref,shipmentRef:s.shipment_ref,currentLabel:s.status_label,newLabel:statusLabel(next),dateLabel,dateMin,showSfda:next==='CLEARED_FROM_PORT',submit:async(dateValue,sfdaValue)=>{const payload={status:next};if(dateKey)payload[dateKey]=dateValue;if(next==='CLEARED_FROM_PORT'&&sfdaValue)payload.sfda_status=sfdaValue;const data=await fetchJson(s.status_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});if(data.persisted_status!==next)throw new Error(`Shipment save verification failed. Expected ${statusLabel(next)} but server confirmed ${statusLabel(data.persisted_status||'')}.`);if(data.shipment)fill(data.shipment);else fill({...s,status:data.persisted_status,status_label:statusLabel(data.persisted_status)});toast(data.activity_ref?`${data.message} Activity ${data.activity_ref}.`:data.message);}}));}
  function fill(s){current=s;setText('modalShipmentRef',s.shipment_ref);setText('shipmentPoRef',(s.po_refs||[]).join(' · ')||s.po_ref||'—');setText('shipmentDispatchRef',s.dispatch_ref);setText('shipmentSupplier',s.supplier||'—');setText('shipmentBlSummary',s.bl_number||'Not Recorded');setText('shipmentContainerSummary',s.container_number||'—');setText('shipmentProductCount',s.product_count||1);setText('shipmentTotalQty',formatQty(s.shipped_qty));const items=document.getElementById('shipmentItemsList');if(items)items.innerHTML=(s.lines||[]).map((line,i)=>`<div class="shipment-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small><span class="mono">${escapeHtml(line.po_ref||'')}</span>${line.po_ref?' · ':''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><b>${formatQty(line.shipped_qty)}</b></div>`).join('');document.getElementById('shipmentQty').value=formatQty(s.shipped_qty);mode.value=s.transport_mode;dispatchDate.value=s.dispatch_date;eta.value=s.expected_arrival_date;if(blNumber)blNumber.value=s.bl_number||'';if(containerNumber)containerNumber.value=s.container_number||'';status.innerHTML='';status.add(new Option(s.status_label,s.status));status.value=s.status;port.value=s.actual_port_arrival_date||'';if(cleared)cleared.value=s.cleared_from_port_date||'';warehouse.value=s.actual_warehouse_arrival_date||'';portWrap.hidden=!s.actual_port_arrival_date;if(clearedWrap)clearedWrap.hidden=!s.cleared_from_port_date;warehouseWrap.hidden=!s.actual_warehouse_arrival_date;document.getElementById('shipmentEditReason').value='';document.getElementById('shipmentHorizontalTimeline').innerHTML=timelineHtml(s.steps||localSteps(s));const next=document.getElementById('shipmentNextProcess');next.hidden=!['CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE'].includes(s.status);renderActivities(s.activities);renderStatusAction(s);setEdit(false);}
  async function loadDetails(){loading.hidden=false;content.hidden=true;error.hidden=true;try{const data=await fetchJson(detailsUrl);try{fill(data.shipment);content.hidden=false;}catch(renderError){console.error('Shipment Details render failed',renderError);showError('Shipment details could not be displayed. Please refresh and try again.');}}catch(e){showError(e?.message||'Unable to load Shipment details. Please try again.');}finally{loading.hidden=true;}}
  async function open(button){updateUrl=button.dataset.updateUrl;detailsUrl=button.dataset.detailsUrl;setModal(modal,true);await loadDetails();}
  document.querySelectorAll('.shipment-details-trigger').forEach(b=>b.addEventListener('click',()=>open(b)));
  save?.addEventListener('click',async()=>{error.hidden=true;try{const data=await fetchJson(updateUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({transport_mode:mode.value,dispatch_date:dispatchDate.value,expected_arrival_date:eta.value,bl_number:blNumber?blNumber.value.trim():'',container_number:containerNumber?containerNumber.value.trim():'',edit_reason:document.getElementById('shipmentEditReason').value})});close();successReload(data.message);}catch(e){showError(e.message);}});
  const openId=new URLSearchParams(window.location.search).get('open');if(openId){const row=document.querySelector(`[data-shipment-row="${CSS.escape(openId)}"] .shipment-details-trigger`);if(row)setTimeout(()=>open(row),100);}
})();


// Shortfall reorder: one supplier per new multi-product PO.
(() => {
  const button=document.getElementById('reorderSelectedShortfalls');
  const openShortfall=new URLSearchParams(window.location.search).get('open_shortfall');
  if(openShortfall){const row=document.querySelector(`[data-shortfall-row="${CSS.escape(openShortfall)}"]`);if(row){row.classList.add('notification-target-row');setTimeout(()=>row.scrollIntoView({block:'center',behavior:'smooth'}),80);}}
  if(!button||!window.erpPhase4)return;
  button.addEventListener('click',async()=>{
    const rows=[...document.querySelectorAll('.shortfall-select:checked')];
    if(!rows.length){window.erpPhase4.toast('Select at least one Open Shortfall.');return;}
    const suppliers=new Set(rows.map(row=>row.dataset.supplier));
    if(suppliers.size!==1){window.erpPhase4.toast('Selected Shortfalls must belong to the same Supplier.');return;}
    try{const data=await window.erpPhase4.fetchJson('/procurement/shortfalls/reorder',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({shortfall_ids:rows.map(row=>Number(row.value))})});window.erpPhase4.successReload(data.message);}
    catch(e){window.erpPhase4.toast(e.message);}
  });
})();
