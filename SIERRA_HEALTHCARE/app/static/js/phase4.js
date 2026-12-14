(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const money = (value) => Number(value || 0).toLocaleString('en-US');
  const fetchJson = async (url, options = {}) => {
    const headers = { Accept: 'application/json', ...(options.headers || {}) };
    if ((options.method || 'GET').toUpperCase() !== 'GET') headers['X-CSRFToken'] = csrfToken;
    const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store', ...options, headers });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data?.ok === false) { const error=new Error(data?.message || `Request failed (HTTP ${response.status}).`);error.status=response.status;error.data=data;throw error; }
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
  const successReload = (message) => { window.ApexWorkspaceStorage.session.setItem('phase4Toast', message || 'Saved successfully.'); window.location.reload(); };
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
    return `<div class="cancellation-total-label">Total Cancelled Quantity</div><strong class="cancellation-total-value">${money(summary.total_cancelled_qty)}</strong>`;
  };
  const cancellationProductHtml = (row = {}) => (row.item_code || row.item_name) ? `<div><span>Product</span><strong title="${escapeHtml([row.item_code,row.item_name].filter(Boolean).join(' — '))}">${escapeHtml([row.item_code,row.item_name].filter(Boolean).join(' — '))}</strong></div>` : '';
  const cancellationHistoryCardHtml = (row = {}) => {
    if (row.kind === 'REQUEST') {
      return `<div class="cancellation-event-head"><div><strong class="mono">${escapeHtml(row.request_ref)}</strong><span title="${escapeHtml(row.request_type_label || 'Cancellation Request')}">${escapeHtml(row.request_type_label || 'Cancellation Request')}</span></div><span class="status-badge" title="${escapeHtml(row.status_label || '—')}">${escapeHtml(row.status_label || '—')}</span></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Requested Quantity</span><strong>${money(row.requested_qty)}</strong></div><div><span>Requested By</span><strong title="${escapeHtml(row.requested_by)}">${escapeHtml(row.requested_by)}</strong></div><div><span>Requested Date</span><strong>${dateOnly(row.created_at || row.request_created_at)}</strong></div><div><span>Request Status</span><strong title="${escapeHtml(row.status_label || '—')}">${escapeHtml(row.status_label || '—')}</strong></div></div><div class="cancellation-event-remarks"><span>Requester Reason</span><p title="${escapeHtml(row.requester_reason)}">${escapeHtml(row.requester_reason)}</p></div>`;
    }
    const related = row.related_request_ref ? `<div><span>Related Request</span><strong class="mono">${escapeHtml(row.related_request_ref)}</strong></div>` : '';
    return `<div class="cancellation-event-head"><div><strong class="mono">${escapeHtml(row.action_ref || row.reference)}</strong><span title="${escapeHtml(row.source || 'Procurement Action')}">${escapeHtml(row.source || 'Procurement Action')}</span></div></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Action</span><strong title="${escapeHtml(row.action_label || 'Cancellation Decision')}">${escapeHtml(row.action_label || 'Cancellation Decision')}</strong></div><div><span>Cancelled Quantity</span><strong>${money(row.approved_qty)}</strong></div><div><span>Processed By</span><strong title="${escapeHtml(row.performed_by)}">${escapeHtml(row.performed_by)}</strong></div><div><span>Processed Date</span><strong>${dateOnly(row.created_at)}</strong></div>${related}</div><div class="cancellation-event-remarks"><span>Procurement Remarks</span><p title="${escapeHtml(row.procurement_remarks)}">${escapeHtml(row.procurement_remarks)}</p></div>`;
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
    const approvedQty = rejected ? '' : `<div><span>Approved Quantity</span><strong>${money(row.approved_qty)}</strong></div>`;
    return `<div class="requester-cancellation-decision"><div class="requester-cancellation-decision-head"><strong>Procurement Decision</strong>${row.action_ref ? `<span>Decision Ref: <b class="mono">${escapeHtml(row.action_ref)}</b></span>` : ''}</div><div class="cancellation-event-grid">${approvedQty}<div><span>${decisionByLabel}</span><strong title="${escapeHtml(row.performed_by || '—')}">${escapeHtml(row.performed_by || '—')}</strong></div><div><span>Decision Date</span><strong>${dateOnly(row.created_at)}</strong></div></div><div class="cancellation-event-remarks requester-decision-remarks"><span>${decisionReasonLabel}</span><p title="${escapeHtml(row.procurement_remarks || '—')}">${escapeHtml(row.procurement_remarks || '—')}</p></div></div>`;
  };
  const requesterCancellationCardHtml = (row = {}, linkedActions = []) => {
    const statusLabel = row.status === 'REQUESTED' ? 'Pending Procurement Review' : (row.status_label || '—');
    const decisions = linkedActions.map(requesterCancellationDecisionHtml).join('');
    return `<div class="cancellation-event-head requester-cancellation-head"><div><strong class="mono">${escapeHtml(row.request_ref)}</strong><span title="${escapeHtml(row.request_type_label || 'Cancellation Request')}">${escapeHtml(row.request_type_label || 'Cancellation Request')}</span></div><span class="status-badge" title="${escapeHtml(statusLabel)}">${escapeHtml(statusLabel)}</span></div><div class="cancellation-event-grid">${cancellationProductHtml(row)}<div><span>Requested Quantity</span><strong>${money(row.requested_qty)}</strong></div><div><span>Requested By</span><strong title="${escapeHtml(row.requested_by)}">${escapeHtml(row.requested_by)}</strong></div><div><span>Request Date</span><strong>${dateOnly(row.created_at || row.request_created_at)}</strong></div></div><div class="cancellation-event-remarks"><span>Requester Reason</span><p title="${escapeHtml(row.requester_reason)}">${escapeHtml(row.requester_reason)}</p></div>${decisions}`;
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
      modal=document.createElement('div');modal.id='phase4ShipmentStatusConfirmModal';modal.className='erp-modal phase4-status-confirm-modal';modal.setAttribute('aria-hidden','true');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');modal.setAttribute('aria-labelledby','statusConfirmTitle');
      modal.innerHTML=`<div class="erp-modal-backdrop" data-status-confirm-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Shipment Status</p><div class="modal-title-line"><h2 id="statusConfirmTitle">Update Shipment Status</h2></div><p class="status-confirm-subtitle">Update shipment arrival status.</p></div><button class="modal-close-button" type="button" aria-label="Close shipment status confirmation" data-status-confirm-close>×</button></header><div class="erp-modal-body"><div class="status-confirm-inner"><div class="modal-error" id="statusConfirmError" hidden></div><div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>PO Number</span><strong class="mono" id="statusConfirmPo">—</strong></div><div class="system-detail"><span>Dispatch</span><strong class="mono" id="statusConfirmDispatch">—</strong></div><div class="system-detail"><span>Shipment</span><strong class="mono" id="statusConfirmShipment">—</strong></div><div class="system-detail"><span>Current Status</span><strong id="statusConfirmCurrent">—</strong></div><div class="system-detail status-confirm-next"><span>New Status</span><strong id="statusConfirmNew">—</strong></div></div><p id="statusConfirmQuestion" class="workflow-confirm-text"></p><label class="form-field status-confirm-date" id="statusConfirmDateWrap" hidden><span id="statusConfirmDateLabel"></span><input id="statusConfirmDate" type="date"></label><div class="detail-section" id="statusConfirmSfdaWrap" hidden><div class="detail-section-heading"><span>SFDA</span><div><strong>SFDA Status <small>(Optional)</small></strong><small>If left blank, Warehouse must choose before final receipt.</small></div></div><div class="segmented-choice-row"><label class="segmented-choice"><input type="radio" name="statusConfirmSfda" value="CLEARED"><span>SFDA Cleared</span></label><label class="segmented-choice"><input type="radio" name="statusConfirmSfda" value="PENDING"><span>SFDA Pending</span></label></div></div></div></div><footer class="erp-modal-footer status-confirm-footer"><div class="modal-footer-actions"><button class="btn btn-secondary" type="button" data-status-confirm-close>Cancel</button><button class="btn btn-primary" id="statusConfirmSubmit" type="button">Confirm</button></div></footer></div>`;
      document.body.append(modal);
    }
    const err=modal.querySelector('#statusConfirmError'),dateWrap=modal.querySelector('#statusConfirmDateWrap'),dateInput=modal.querySelector('#statusConfirmDate'),sfdaWrap=modal.querySelector('#statusConfirmSfdaWrap'),confirmBtn=modal.querySelector('#statusConfirmSubmit');
    modal.querySelector('#statusConfirmTitle').textContent=title;modal.querySelector('.status-confirm-subtitle').textContent=dateLabel?'Update shipment arrival status.':'Update shipment progress.';modal.querySelector('#statusConfirmPo').textContent=poRef||'—';modal.querySelector('#statusConfirmDispatch').textContent=dispatchRef||'—';modal.querySelector('#statusConfirmShipment').textContent=shipmentRef||'—';modal.querySelector('#statusConfirmCurrent').textContent=currentLabel||'—';modal.querySelector('#statusConfirmNew').textContent=newLabel||'—';modal.querySelector('#statusConfirmQuestion').textContent=`Are you sure you want to update this shipment to ${newLabel}?`;
    err.hidden=true;err.textContent='';dateWrap.hidden=!dateLabel;modal.querySelector('#statusConfirmDateLabel').textContent=dateLabel||'';dateInput.value=window.ApexBusinessDates.today();dateInput.min=dateMin||'';dateInput.required=Boolean(dateLabel);dateInput.max=window.ApexBusinessDates.today();sfdaWrap.hidden=!showSfda;modal.querySelectorAll('input[name="statusConfirmSfda"]').forEach(r=>{r.checked=false;});confirmBtn.disabled=false;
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
  const openShipmentBatchEditor = ({title='Batch Details', itemName='Shipment Item', shipmentQty=0, unit='pcs', batches=[], editable=true, onSave=null}) => {
    let modal=document.getElementById('shipmentBatchEditorModal');
    if(modal?.hasAttribute('data-correction-view')){modal.remove();modal=null;}
    if(!modal){
      modal=document.createElement('div');modal.id='shipmentBatchEditorModal';modal.className='erp-modal shipment-batch-modal';modal.setAttribute('aria-hidden','true');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
      modal.innerHTML=`<div class="erp-modal-backdrop" data-batch-modal-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Shipment Batch</p><h2 data-batch-modal-title>Batch Details</h2></div><button class="modal-close-button" type="button" data-batch-modal-close>×</button></header><div class="erp-modal-body item-modal-scroll"><div class="modal-error" data-batch-modal-error hidden></div><div class="shipment-batch-modal-summary"><div><span>Shipment Item</span><strong data-batch-modal-item></strong></div><div><span>Shipment Quantity</span><strong data-batch-modal-qty></strong></div><div><span>Total Batch Quantity</span><strong data-batch-modal-total></strong></div></div><div class="shipment-batch-modal-columns"><span>Batch Number *</span><span>MFG Date *</span><span>EXP Date *</span><span>Batch Quantity *</span><span></span></div><div data-batch-modal-rows></div><button class="btn btn-secondary shipment-batch-add-another" type="button" data-batch-modal-add>＋ Add Another Batch</button></div><footer class="erp-modal-footer"><div class="modal-save-state" data-batch-modal-state></div><div class="modal-footer-actions"><button class="btn btn-secondary" type="button" data-batch-modal-close>Cancel</button><button class="btn btn-primary" type="button" data-batch-modal-save>Save Batches</button></div></footer></div>`;
      document.body.append(modal);
    }
    const rows=modal.querySelector('[data-batch-modal-rows]'),err=modal.querySelector('[data-batch-modal-error]'),saveBtn=modal.querySelector('[data-batch-modal-save]'),addBtn=modal.querySelector('[data-batch-modal-add]'),state=modal.querySelector('[data-batch-modal-state]');
    const clone=(list)=>list.map(row=>({...(row.id?{id:String(row.id)}:{}),batch_number:String(row.batch_number||row.batch||''),mfg_date:String(row.mfg_date||''),exp_date:String(row.exp_date||''),qty:String(row.qty||'')}));let draft=clone(batches||[]);
    const rowHtml=(row={})=>`<div class="shipment-batch-modal-row" data-batch-modal-row data-batch-id="${escapeHtml(row.id||'')}"><input data-k="batch_number" type="text" maxlength="128" placeholder="Batch" value="${escapeHtml(row.batch_number||'')}" ${editable?'':'readonly'}><input data-k="mfg_date" type="date" value="${escapeHtml(row.mfg_date||'')}" ${editable?'':'readonly'}><input data-k="exp_date" type="date" value="${escapeHtml(row.exp_date||'')}" ${editable?'':'readonly'}><input data-k="qty" type="text" inputmode="numeric" pattern="[0-9]+" placeholder="Quantity" value="${escapeHtml(row.qty||'')}" ${editable?'':'readonly'}>${editable?'<button class="btn btn-row-action shipment-batch-modal-remove" type="button">Remove</button>':'<span></span>'}</div>`;
    const collect=()=>[...rows.querySelectorAll('[data-batch-modal-row]')].map(r=>({...(r.dataset.batchId?{id:r.dataset.batchId}:{}),batch_number:r.querySelector('[data-k="batch_number"]').value.trim(),mfg_date:r.querySelector('[data-k="mfg_date"]').value,exp_date:r.querySelector('[data-k="exp_date"]').value,qty:r.querySelector('[data-k="qty"]').value.trim()}));
    const paintTotal=()=>{const total=collect().reduce((sum,row)=>sum+(/^\d+$/.test(row.qty)?Number(row.qty):0),0);modal.querySelector('[data-batch-modal-total]').textContent=`${money(total)} / ${money(shipmentQty)} ${String(unit)}`;state.textContent=total===0?'Batch entry is optional until Cleared from Port.':(total===Number(shipmentQty)?'Batch total matches Shipment Quantity.':'Batch total must match Shipment Quantity before saving batches.');state.className=`modal-save-state ${total===Number(shipmentQty)?'success':''}`;return total;};
    const wire=()=>{rows.querySelectorAll('.shipment-batch-modal-remove').forEach(b=>b.onclick=()=>{b.closest('[data-batch-modal-row]').remove();paintTotal();});rows.querySelectorAll('input').forEach(input=>input.oninput=()=>{if(input.dataset.k==='qty'){const clean=input.value.replace(/[^0-9]/g,'');if(input.value!==clean)input.value=clean;}paintTotal();});};
    const render=()=>{rows.innerHTML=(draft.length?draft:(editable?[{}]:[])).map(rowHtml).join('');wire();paintTotal();};
    modal.querySelector('[data-batch-modal-title]').textContent=title;modal.querySelector('[data-batch-modal-item]').textContent=itemName||'Shipment Item';modal.querySelector('[data-batch-modal-qty]').textContent=`${money(shipmentQty)} ${String(unit)}`;err.hidden=true;err.textContent='';addBtn.hidden=!editable;saveBtn.hidden=!editable;modal.querySelectorAll('[data-batch-modal-close]').forEach(b=>{b.textContent=b.classList.contains('modal-close-button')?'×':(editable?'Cancel':'Close');b.onclick=()=>setModal(modal,false);});
    addBtn.onclick=()=>{rows.insertAdjacentHTML('beforeend',rowHtml({}));wire();paintTotal();};
    saveBtn.onclick=()=>{err.hidden=true;const data=collect().filter(r=>r.batch_number||r.mfg_date||r.exp_date||r.qty);for(let i=0;i<data.length;i++){const r=data[i];if(!r.batch_number||!r.mfg_date||!r.exp_date||!/^\d+$/.test(r.qty)||Number(r.qty)<=0){err.textContent=`Batch ${i+1}: Batch Number, MFG, EXP and positive Quantity are required.`;err.hidden=false;return;}if(r.exp_date<=r.mfg_date){err.textContent=`Batch ${i+1}: EXP Date must be after MFG Date.`;err.hidden=false;return;}}const total=data.reduce((sum,r)=>sum+Number(r.qty),0);if(data.length&&total!==Number(shipmentQty)){err.textContent=`Batch quantities total ${money(total)} ${String(unit)}. Update Batch quantities to match the Shipment Quantity of ${money(shipmentQty)} ${String(unit)}.`;err.hidden=false;return;}draft=clone(data);if(onSave)onSave(draft);setModal(modal,false);};
    render();setModal(modal,true);
  };
  window.erpPhase4 = { csrfToken, money, fetchJson, debounce, setModal, escapeHtml, toast, successReload, timelineHtml, setText, dateOnly, setClampedText, statusLabel, cancellationSummaryHtml, cancellationHistoryCardHtml, renderCancellationHistory, renderRequesterCancellationHistory, cancellationConversationCardHtml, renderCancellationConversations, openShipmentStatusConfirm, openShipmentBatchEditor };
  const stored = window.ApexWorkspaceStorage.session.getItem('phase4Toast'); if (stored) { window.ApexWorkspaceStorage.session.removeItem('phase4Toast'); setTimeout(() => toast(stored), 100); }
})();

// Phase 2 Create PO: creation-only wizard. Only the current step is visible.
(() => {
  const panel=document.getElementById('purchaseOrderCreatePanel'); if(!panel)return;
  const {fetchJson,debounce,escapeHtml,money,dateOnly}=window.erpPhase4;
  const returnedEditor=panel.dataset.returnedEditor==='1';
  const updateEditor=panel.dataset.updateEditor==='1';
  let returnedState=returnedEditor?JSON.parse(document.getElementById('returnedOrderState').textContent):null;
  let correctionKey=null,correctionPayload=null;
  const originalItems=new Map();
  const newCorrectionKey=()=>window.crypto?.randomUUID?.()||`po-correction-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  const formatQty=value=>{try{return BigInt(String(value||'0')).toLocaleString();}catch(_){return money(value);}};
  const form=document.getElementById('purchaseOrderCreateForm'), error=document.getElementById('purchaseOrderCreateError');
  const supplierSearch=document.getElementById('purchaseOrderSupplierSearch'), supplierResults=document.getElementById('purchaseOrderSupplierResults');
  const selectedSupplier=document.getElementById('purchaseOrderSelectedSupplier');
  const productSearch=document.getElementById('purchaseOrderProductSearch'), productSearchButton=document.getElementById('purchaseOrderProductSearchButton'), productResults=document.getElementById('purchaseOrderProductResults'), productPagination=document.getElementById('purchaseOrderProductPagination'), productPageStatus=document.getElementById('purchaseOrderProductPageStatus');
  const selectedItems=document.getElementById('purchaseOrderSelectedItems'), selectionCount=document.getElementById('purchaseOrderSelectionCount');
  const continueSupplier=document.getElementById('continuePoSupplier'), continueReview=document.getElementById('continuePoReview');
  const reviewBox=document.getElementById('purchaseOrderReview'), createButton=document.getElementById('createPurchaseOrderButton');
  const numberingRadios=[...panel.querySelectorAll('input[name="po_numbering_mode"]')];
  const manualNumber=document.getElementById('purchaseOrderManualNumber'), manualNumberField=document.getElementById('purchaseOrderManualNumberField');
  const numberingError=document.getElementById('purchaseOrderNumberingError');
  let creationKey=null, creating=false, createdSuccessfully=false;
  const newCreationKey=()=>window.crypto?.randomUUID?.()||`po-create-${Date.now()}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
  const numberingMode=()=>numberingRadios.find(r=>r.checked)?.value||null;
  const showNumberingError=message=>{if(numberingError){numberingError.textContent=message;numberingError.hidden=!message;}};
  function updateNumbering(){
    const manual=numberingMode()==='MANUAL';
    if(manualNumberField)manualNumberField.hidden=!manual;
    if(manualNumber){manualNumber.disabled=!manual;manualNumber.required=manual;}
    showNumberingError('');
  }
  numberingRadios.forEach(r=>r.addEventListener('change',()=>{updateNumbering();if(r.value==='MANUAL')manualNumber?.focus();}));
  manualNumber?.addEventListener('input',()=>showNumberingError(''));
  const stepEls=[1,2,3,4].map(i=>document.getElementById(`poCreateStep${i}`));
  const indicators=[...document.querySelectorAll('#poCreateStepIndicator span')];
  const selected=new Map(); let supplier=null, step=1, availableRows=[], productRequest=0, productPage=1, productPageData={page:1,pages:1,total:0,page_numbers:[1]};
  const validQty=v=>{try{return /^\d+$/.test(String(v||''))&&BigInt(v)>0n&&BigInt(v)<=9223372036854775807n;}catch(_){return false;}};
  const totalUnits=()=>[...selected.values()].reduce((n,row)=>n+(validQty(row.ordered_qty)?BigInt(row.ordered_qty):0n),0n).toString();
  const showError=m=>{error.textContent=m;error.hidden=!m;};
  const clearError=()=>showError('');

  function setStep(next){
    step=Math.max(1,Math.min(4,next));
    stepEls.forEach((el,i)=>{el.hidden=updateEditor ? i===3 : (i+1)!==step;});
    indicators.forEach((el,i)=>{const n=i+1;el.classList.toggle('active',n===Math.min(step,3));el.classList.toggle('complete',n<Math.min(step,4));});
    const cancelEditor=document.getElementById('cancelReturnedEditor');if(cancelEditor)cancelEditor.hidden=step>=3;
    clearError();
    if(step===2){renderSelected();loadProducts(productPage);}
    if(step===3 && !updateEditor)renderReview();
    if(!updateEditor)stepEls[step-1]?.scrollIntoView({behavior:'smooth',block:'nearest'});
  }

  const sheetBox=document.getElementById('factoryLineImport');
  const sheetMessage=document.getElementById('factoryLineMessage');
  document.getElementById('factoryLineUpload')?.addEventListener('change',async event=>{
    const input=event.currentTarget,file=input.files[0],owner=supplier;
    if(!file||!owner||step!==2)return;
    input.value='';input.disabled=true;sheetMessage.textContent='Checking order lines…';
    const body=new FormData();
    body.set('action','factory_lines');body.set('file',file);body.set('supplier_id',owner.id);
    try{
      const data=await fetchJson(panel.dataset.createUrl,{method:'POST',body});
      if(supplier!==owner||step!==2){sheetMessage.textContent='Import cancelled. Select the workbook again to review it.';return;}
      const duplicated=data.lines.filter(r=>selected.has(r.id));
      if(duplicated.length)throw new Error('Already selected products · '+duplicated.map(r=>r.item_code).join(', ')+'. Remove duplicates before importing. No changes made.');
      data.lines.forEach(row=>selected.set(row.id,row));
      renderSelected();
      sheetMessage.textContent=data.lines.length+' lines added. Check quantities in Current Order before saving the draft.';
    } catch(err){
      sheetMessage.textContent=[err.message,...(err.data?.errors||[])].join('\n');
    } finally {input.disabled=false;}
  });

  function renderSelectedSupplier(){
    if(!supplier){selectedSupplier.hidden=true;selectedSupplier.innerHTML='';continueSupplier.disabled=true;return;}
    selectedSupplier.innerHTML=`<span>Selected</span><strong>${escapeHtml(supplier.name)}</strong><small>${escapeHtml(supplier.email)}</small>`;
    selectedSupplier.hidden=false;continueSupplier.disabled=false;
  }

  async function chooseSupplier(row){
    if(returnedEditor)return;
    const next={id:String(row.supplier_id_exact||row.supplier_id),name:row.supplier_name,email:row.supplier_email,product_count:Number(row.product_count||0)};
    const changed=supplier&&supplier.id!==next.id;
    if(changed&&selected.size&&!(await window.erpConfirm({title:'Change Supplier?',message:'Changing Supplier will clear the Products already selected for this PO.',confirmText:'Change Supplier',cancelText:'Keep Current Supplier'})))return;
    if(changed)selected.clear();
    if(sheetBox){sheetBox.hidden=!/sierra/i.test(next.name);sheetMessage.textContent='';}
    supplier=next;productPage=1;availableRows=[];productSearch.value='';supplierSearch.value=next.name;supplierResults.hidden=true;renderSelectedSupplier();clearError();
  }

  function renderSuppliers(rows){
    supplierResults.innerHTML='';
    if(!rows.length){supplierResults.innerHTML='<div class="lookup-empty">No Supplier with active Products found.</div>';supplierResults.hidden=false;return;}
    rows.forEach(row=>{const b=document.createElement('button');b.type='button';b.className='lookup-option supplier-option-card';b.innerHTML=`<span><strong>${escapeHtml(row.supplier_name)}</strong><small>${money(row.product_count)} Product${Number(row.product_count)===1?'':'s'} · ${escapeHtml(row.supplier_email)}</small></span><span>Select</span>`;b.onclick=()=>chooseSupplier(row);supplierResults.append(b);});
    supplierResults.hidden=false;
  }
  let supplierSearchSerial=0;const searchSuppliers=async()=>{const turn=++supplierSearchSerial,term=supplierSearch.value.trim();if(!term){supplierResults.innerHTML='';supplierResults.hidden=true;return;}try{const data=await fetchJson(`${panel.dataset.supplierLookupUrl}?q=${encodeURIComponent(term)}`);if(turn===supplierSearchSerial&&supplierSearch.value.trim()===term)renderSuppliers(data.results||[]);}catch(e){if(turn===supplierSearchSerial){supplierResults.innerHTML=`<div class="lookup-empty">${escapeHtml(e.message)}</div>`;supplierResults.hidden=false;}}};
  supplierSearch.addEventListener('focus',()=>{if(!supplierSearch.value.trim()){supplierResults.innerHTML='';supplierResults.hidden=true;}});
  supplierSearch.addEventListener('input',()=>{supplierSearchSerial++;supplierResults.replaceChildren();supplierResults.hidden=true;});supplierSearch.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();void searchSuppliers();}});window.ApexResults?.lookupButton(supplierSearch,searchSuppliers);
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
      card.innerHTML=`<button class="product-move-button minus" type="button" data-remove-id="${escapeHtml(id)}" title="Remove Item" aria-label="Remove ${escapeHtml(row.item_name)}"${row.can_remove===false?' disabled':''}>−</button><div class="selected-order-copy"><strong>${escapeHtml(row.item_name)}</strong><small>${row.line_number?`PO Line ${escapeHtml(row.line_number)} · `:''}${escapeHtml(row.item_code)}${row.nupco_code?` · NUPCO ${escapeHtml(row.nupco_code)}`:''}</small>${row.confirmed_qty!==undefined?`<small>Supplier Confirmed Quantity: ${escapeHtml(row.confirmed_qty)} (read-only)</small>`:''}${row.restriction?`<small>${escapeHtml(row.restriction)}</small>`:''}</div><label class="compact-qty-field"><span>Ordered Quantity *</span><input type="text" inputmode="numeric" pattern="[0-9]+" value="${escapeHtml(row.ordered_qty||'')}" data-selected-qty="${escapeHtml(id)}" autocomplete="off"${row.can_edit_quantity===false?' readonly aria-readonly="true"':''}></label>`;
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
    rows.forEach(row=>{const b=document.createElement('button');b.type='button';b.className='available-product-row';b.innerHTML=`<span class="product-move-button plus">+</span><span class="available-product-copy"><strong>${escapeHtml(row.item_name)}</strong><small>${escapeHtml(row.item_code)}${row.nupco_code?` · NUPCO ${escapeHtml(row.nupco_code)}`:''}</small></span>`;b.onclick=()=>{selected.set(String(row.id),{...(originalItems.get(String(row.id))||{}),id:String(row.id),item_code:row.item_code,item_name:row.item_name,nupco_code:row.nupco_code||'',ordered_qty:originalItems.get(String(row.id))?.ordered_qty||''});renderSelected();selectedItems.querySelector(`[data-selected-qty="${CSS.escape(String(row.id))}"]`)?.focus();};productResults.append(b);});
  }
  function renderProductPagination(){
    if(!productPagination)return;
    productPagination.replaceChildren();
    const p=productPageData||{};const current=Number(p.page||1),pages=Math.max(1,Number(p.pages||1));
    window.ApexPagination.mount(productPagination,{page:current,pages,total:p.total,recordLabel:'Supplier Items',label:false,onPageChange:loadProducts});
    if(productPageStatus){const total=Number(p.total||0);const start=total?((current-1)*10)+1:0;const end=Math.min(current*10,total);productPageStatus.textContent=total?`Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${total.toLocaleString()} Supplier Items · 10 per page`:'No matching Supplier Items.';}
  }
  async function loadProducts(page=1){
    if(!supplier)return;
    const token=++productRequest;
    try{
      const params=new URLSearchParams({supplier_id:String(supplier.id),q:productSearch.value.trim(),page:String(Math.max(1,Number(page)||1))});
      const data=await fetchJson(`${panel.dataset.productLookupUrl}?${params}`);if(token!==productRequest)return;
      availableRows=data.results||[];productPageData=data.pagination||{page:1,pages:1,total:availableRows.length,page_numbers:[1]};productPage=Number(productPageData.page||1);renderAvailable();renderProductPagination();
    }catch(e){productResults.innerHTML=`<div class="lookup-empty">${escapeHtml(e.message)}</div>`;if(productPagination)productPagination.replaceChildren();}
  }
  const commitProductSearch=()=>{productPage=1;loadProducts(1);};
  productSearch.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();commitProductSearch();}});
  productSearchButton?.addEventListener('click',commitProductSearch);
  productSearch.addEventListener('input',()=>{if(productPageStatus)productPageStatus.textContent='Press Enter or Search to apply this Supplier Item search.';});
  document.getElementById('backPoSupplier')?.addEventListener('click',()=>setStep(1));
  continueReview.addEventListener('click',()=>{if(!selected.size){showError('Select at least one Product.');return;}if([...selected.values()].some(row=>!validQty(row.ordered_qty))){showError('Enter a whole-number Quantity greater than zero for every selected Product.');return;}setStep(3);});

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
          <span role="columnheader">#</span><span role="columnheader">Product</span><span role="columnheader">Item Details</span><span role="columnheader">Quantity</span>
        </div>
        <div class="po-review-table-body">${rows.map((row,i)=>`
          <div class="po-review-table-row" role="row">
            <span class="po-review-index" role="cell">${i+1}</span>
            <span class="po-review-product" role="cell"><strong>${escapeHtml(row.item_name)}</strong></span>
            <span class="po-review-details" role="cell"><strong class="mono">${escapeHtml(row.item_code)}</strong>${row.nupco_code?`<small>NUPCO ${escapeHtml(row.nupco_code)}</small>`:'<small>No NUPCO</small>'}</span>
            <strong class="po-review-qty" role="cell">${formatQty(row.ordered_qty)}</strong>
          </div>`).join('')}</div>
      </div>
      <div class="po-review-summary-band">
        <div><span>Products</span><strong>${rows.length.toLocaleString()}</strong></div>
        <div><span>Total Quantity</span><strong>${formatQty(totalUnits())}</strong></div>
        <div><span>Planned ETD</span><strong>${escapeHtml(dateOnly(document.getElementById('purchaseOrderPlannedEtd')?.value))}</strong></div>
      </div>`;
  }
  document.getElementById('backPoProducts')?.addEventListener('click',()=>setStep(2));

  function reset(){
    // A fresh PO must never inherit the previous PO's numbering choice or key.
    numberingRadios.forEach(r=>{r.checked=false;});if(manualNumber)manualNumber.value='';updateNumbering();
    creationKey=newCreationKey();creating=false;createdSuccessfully=false;createButton.disabled=false;
    const plannedEtd = document.getElementById('purchaseOrderPlannedEtd'); if(plannedEtd)plannedEtd.value='';
    supplier=null;selected.clear();availableRows=[];productPage=1;productPageData={page:1,pages:1,total:0,page_numbers:[1]};supplierSearch.value='';productSearch.value='';supplierResults.innerHTML='';supplierResults.hidden=true;selectedSupplier.hidden=true;selectedSupplier.innerHTML='';productResults.innerHTML='';productPagination?.replaceChildren();selectedItems.innerHTML='';continueSupplier.disabled=true;continueReview.disabled=true;reviewBox.innerHTML='';setStep(1);setTimeout(()=>supplierSearch.focus(),0);
  }
  document.getElementById('createAnotherPo')?.addEventListener('click',reset);

  function applyReturnedState(stateValue){
    returnedState=stateValue; supplier={...stateValue.supplier,id:String(stateValue.supplier.id)};
    supplierSearch.value=supplier.name;renderSelectedSupplier();selected.clear();originalItems.clear();
    (stateValue.canonical_lines||stateValue.lines||[]).forEach(row=>{const value={...row,id:String(row.item_id)};originalItems.set(value.id,value);});
    (stateValue.lines||[]).forEach(row=>{const value={...row,id:String(row.item_id)};selected.set(value.id,value);});
    document.getElementById('purchaseOrderPlannedEtd').value=stateValue.planned_etd||'';
    document.getElementById('returnedOrderRemarks').value=stateValue.remarks||'';
    document.getElementById('returnedFactoryRemarks').textContent=stateValue.factory_remarks||'';
    if(stateValue.draft_reason)document.getElementById('returnedOrderReason').value=stateValue.draft_reason;
    renderSelected();
  }

  async function saveCorrection(action){
    clearError();
    if((!updateEditor&&!selected.size)||[...selected.values()].some(row=>!validQty(row.ordered_qty))){showError('Enter a whole-number Quantity greater than zero for every active item.');return;}
    const dateInput=document.getElementById('purchaseOrderPlannedEtd'),reason=document.getElementById('returnedOrderReason');
    if(!dateInput.checkValidity()){showError('Enter a valid Planned ETD or leave it blank.');return;}
    if(!updateEditor&&!reason.value.trim()){showError('Explain the corrections before saving or resubmitting.');reason.focus();return;}
    const payload={action,state_token:returnedState.state_token,planned_etd:dateInput.value||null,
      remarks:document.getElementById('returnedOrderRemarks').value,reason:reason.value,
      lines:[...selected.values()].map(row=>({line_id:row.line_id||null,item_id:String(row.id),ordered_qty:row.ordered_qty}))};
    if(updateEditor && action !== 'DRAFT') {
      const originals = returnedState.canonical_lines || returnedState.lines || [];
      const reduction = originals.some(old => !payload.lines.some(row => String(row.line_id) === String(old.line_id)) || payload.lines.some(row => String(row.line_id) === String(old.line_id) && BigInt(row.ordered_qty) < BigInt(old.ordered_qty)));
      if(reduction) {
        if(!(await window.erpConfirm({title:'Confirm Order Updates',message:'Apply these quantity reductions or submit them for the required cancellation review? Removed lines remain in history.',confirmText:'Confirm Updates',danger:true})))return;
        payload.confirm_reduction=true;
      }
    }
    const serialized=JSON.stringify(payload);if(serialized!==correctionPayload){correctionKey=newCorrectionKey();correctionPayload=serialized;}
    payload.request_key=correctionKey;
    const draftButton=document.getElementById('saveReturnedDraft');createButton.disabled=true;draftButton.disabled=true;
    try{
      const data=await fetchJson(panel.dataset.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if(updateEditor && action!=='DRAFT'){window.erpPhase4.toast(data.message);window.location.assign(data.view_url);return;}
      if(action==='DRAFT'){
        if(data.state){applyReturnedState(data.state);if(!updateEditor)renderReview();}
        else if(data.view_url){window.location.assign(data.view_url);return;}
        window.erpPhase4.toast(data.message);return;
      }
      document.getElementById('createdPoRef').textContent=returnedState.po_ref;
      document.getElementById('createdPoSupplier').textContent=supplier.name;
      document.getElementById('createdPoProducts').textContent=String(selected.size);
      document.getElementById('createdPoPlannedEtd').textContent=dateOnly(dateInput.value);
      document.getElementById('createdPoSummary').textContent=data.message;
      document.getElementById('viewCreatedPo').href=data.view_url||panel.dataset.returnUrl;
      document.getElementById('viewReturnedPoPdf').href=data.pdf_url;
      document.getElementById('cancelReturnedEditor').hidden=true;
      setStep(4);
    }catch(err){showError(err.message);}
    finally{createButton.disabled=false;draftButton.disabled=false;}
  }
  document.getElementById('saveReturnedDraft')?.addEventListener('click',()=>saveCorrection('DRAFT'));

  form.addEventListener('submit',async e=>{
    e.preventDefault();if(creating||createdSuccessfully)return;clearError();
    if(returnedEditor){await saveCorrection(updateEditor?'SAVE':'RESUBMIT');return;}
    if(!supplier||!selected.size||[...selected.values()].some(row=>!validQty(row.ordered_qty))){showError('Complete Supplier, Products and Quantities before creating the Purchase Order.');return;}
    const plannedEtd = document.getElementById('purchaseOrderPlannedEtd');
    if(plannedEtd && !plannedEtd.checkValidity()){showError('Enter a valid Planned ETD or leave it blank.');return;}
    if(step!==3){setStep(3);return;}
    const mode=numberingMode();
    if(!mode){showNumberingError('Please select how the Purchase Order Number should be assigned.');numberingRadios[0]?.focus();return;}
    if(mode==='MANUAL'&&!manualNumber?.value){showNumberingError('Enter the Purchase Order Number.');manualNumber?.focus();return;}
    if(mode==='MANUAL'&&!/^[A-Za-z0-9](?:[A-Za-z0-9 ._\/-]{0,30}[A-Za-z0-9])?$/.test(manualNumber.value)){
      showNumberingError('PO Number must be 1–32 characters, start and end with a letter or number, and use only letters, numbers, spaces, hyphens, slashes, periods or underscores.');manualNumber.focus();return;
    }
    creating=true;createButton.disabled=true;showNumberingError('');
    try{
      // Retain this key after every failed/lost response. A committed retry is
      // resolved by the server to the same canonical PO, lines and audit event.
      const data=await fetchJson(panel.dataset.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({supplier_id:supplier.id,planned_etd:plannedEtd?.value||null,po_numbering_mode:mode,manual_po_number:mode==='MANUAL'?manualNumber.value:null,request_key:creationKey,lines:[...selected.values()].map(row=>({item_id:row.id,ordered_qty:row.ordered_qty}))})});
      if(!data.po_ref||!data.po_id)throw new Error('The server did not confirm the created Purchase Order. Retry this submission to verify its saved status.');
      createdSuccessfully=true;
      document.getElementById('createdPoRef').textContent=data.po_ref||'Purchase Order Created';
      document.getElementById('createdPoSupplier').textContent=data.supplier_name||supplier.name;
      document.getElementById('createdPoProducts').textContent=money(data.product_count||selected.size);
      const savedEtd=document.getElementById('createdPoPlannedEtd');if(savedEtd)savedEtd.textContent=data.planned_etd_display||'—';
      document.getElementById('createdPoSummary').textContent=data.message||'The Purchase Order was created successfully.';
      const view=document.getElementById('viewCreatedPo');const u=new URL(panel.dataset.purchaseOrdersUrl,location.origin);u.searchParams.set('q',data.po_ref||'');view.href=u.pathname+u.search;
      setStep(4);
    }catch(err){showError(err.message);}
    finally{creating=false;createButton.disabled=false;}
  });

  if(returnedEditor){applyReturnedState(returnedState);setStep(2);}else reset();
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
    return `<div class="warehouse-readonly-progress warehouse-receiving-summary"><div class="warehouse-receiving-summary-head"><span>Warehouse Receiving</span></div><div class="warehouse-receiving-summary-grid"><div class="warehouse-receiving-metric"><span>Received Quantity</span><strong>${money(received)} pcs</strong></div><div class="warehouse-receiving-metric damage-metric"><span>Damaged Quantity</span><strong>${money(damaged)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Missing Quantity</span><strong>${money(missing)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Usable Quantity</span><strong>${money(usable)} pcs</strong></div><div class="warehouse-receiving-metric status-metric"><span>Status</span><strong>${escapeHtml(r.status_label)}</strong></div></div><div class="warehouse-receiving-next"><span>Next Process</span><strong>${escapeHtml(nextProcess)}</strong></div></div>`;
  };
  const renderShipments=(rows=[])=>{
    const box=document.getElementById('statusShipmentList');box.innerHTML='';
    if(!current?.show_downstream){shipmentSection.hidden=true;return;}
    shipmentSection.hidden=false;
    if(!rows.length){box.innerHTML='<div class="stock-empty-note">No Dispatch/Shipment has been created yet.</div>';return;}
    rows.forEach((row,i)=>{const card=document.createElement('div');card.className='dispatch-shipment-card';const lineHtml=(row.lines||[]).map(line=>`<div><span>${escapeHtml(line.item_name)}</span><strong>${money(line.quantity)}</strong></div>`).join('');card.innerHTML=`<div class="dispatch-card-head"><div><small>DISPATCH ${i+1}</small><strong class="mono" title="${escapeHtml(row.dispatch_ref)}">${escapeHtml(row.dispatch_ref)}</strong><span class="mono" title="${escapeHtml(row.shipment_ref)}">${escapeHtml(row.shipment_ref)}</span></div><span class="status-badge phase4-status" title="${escapeHtml(row.status)}">${escapeHtml(row.status)}</span></div><div class="phase4-mini-grid"><span>Products <b>${money(row.product_count||1)}</b></span><span>Total Quantity <b>${money(row.quantity)}</b></span><span>Mode <b title="${escapeHtml(row.mode)}">${escapeHtml(row.mode)}</b></span><span>BL No <b class="mono">${escapeHtml(row.bl_number||'Not Recorded')}</b></span><span>Container <b class="mono">${escapeHtml(row.container_number||'—')}</b></span><span>Dispatch Date <b>${dateOnly(row.dispatch_date)}</b></span><span title="Saved Shipment ETD">ETD <b>${escapeHtml(row.etd_display || (row.etd ? dateOnly(row.etd) : '—'))}</b></span><span>ETA <b>${dateOnly(row.eta)}</b></span>${row.actual_port_arrival_date?`<span>Actual Port <b>${dateOnly(row.actual_port_arrival_date)}</b></span>`:''}${row.actual_warehouse_arrival_date?`<span>Actual Warehouse <b>${dateOnly(row.actual_warehouse_arrival_date)}</b></span>`:''}</div><div class="dispatch-card-products">${lineHtml}</div>${timelineHtml((row.steps||[]).map(step=>({...step,date:step.date?dateOnly(step.date):''})))}${receivingHtml(row.warehouse_receiving)}${row.next_process&&!row.warehouse_receiving?`<div class="stock-empty-note">Next Process: <strong title="${escapeHtml(row.next_process)}">${escapeHtml(row.next_process)}</strong></div>`:''}`;box.append(card);});
  };
  const renderOrderLines=(lines=[])=>{const box=document.getElementById('statusOrderItems');box.innerHTML='';lines.forEach((line,i)=>{const el=document.createElement('div');el.className='po-line-row';el.innerHTML=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><div><span>Ordered Quantity</span><strong>${money(line.ordered_qty)}</strong></div><div><span>Confirmed</span><strong>${money(line.supplier_approved_qty||0)}</strong></div><div><span>Dispatched</span><strong>${money(line.dispatched_qty||0)}</strong></div><div><span>Outstanding</span><strong>${money(line.remaining_dispatch||0)}</strong></div>`;box.append(el);});};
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
    (review.lines||[]).forEach((line,i)=>{const el=document.createElement('div');el.className='po-line-row supplier-review-line';el.innerHTML=`<span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${escapeHtml(line.item_code)}</small></div><div><span>Current Quantity</span><strong>${money(line.current_qty||0)}</strong></div><div><span>Confirmed Quantity</span><strong>${has?money(line.approved_qty||0):'—'}</strong></div><div><span>Shortfall</span><strong>${has?money(line.shortfall_qty||0):'—'}</strong></div>`;lineBox.append(el);});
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
  document.addEventListener('click',event=>{const b=event.target.closest('.po-status-trigger');if(b){event.preventDefault();open(b);}});
  modal.querySelectorAll('[data-po-status-close]').forEach(b=>b.addEventListener('click',close));
  document.getElementById('submitCancellationRequest')?.addEventListener('click',async()=>{error.hidden=true;try{const data=await fetchJson(current.cancellation_request_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({purchase_order_line_id:lineSelect?.value,cancellation_type:type.value,requested_qty:qty.value,remarks:remarks.value})});close();successReload(data.message);}catch(e){showError(e.message);}});
})();

// Purchase Order modal + nested Dispatch modal. Multi-product PO actions remain line-specific.
(() => {
  const poModal=document.getElementById('poDetailsModal'); if(!poModal)return;
  const openOrdersMode=poModal.dataset.openOrdersMode==='1';
  const pageMode=poModal.dataset.pageMode||'';
  const pendingOrdersMode=pageMode==='pending';
  const {fetchJson,setModal,money,escapeHtml,timelineHtml,toast,successReload,setText,cancellationSummaryHtml,renderCancellationConversations,openShipmentBatchEditor}=window.erpPhase4;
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
    if(openOrdersMode){box.innerHTML=window.ApexOpenOrderView?.items(current?.operational_view)||'';return;}
    if((pendingOrdersMode||pageMode==='all'||current?.internal_factory) && current?.supplier_review){
      window.ApexSupplierConfirmation.lineTable(box,current.supplier_review,source,{onConfirm:(pendingOrdersMode||pageMode==='all')?selectSupplierLine:null});
      window.ApexSupplierConfirmation.decorateReview(box,source,{pageMode,canQtyAdjust:current?.can_qty_adjust,onAdjust:openLineAction});return;
    }
    const rows=source;
    const pendingHasEffectiveCancellation=pendingOrdersMode&&source.some(line=>Number(line.cancelled_qty||0)>0);
    rows.forEach((line,i)=>{
      const el=document.createElement('div');
      el.className=`po-line-row${openOrdersMode?' is-open-order':''}${pageMode==='all'?' is-purchase-history':''}${pendingHasEffectiveCancellation?' is-pending-cancellation':''}`;
      const identity=`<span class="po-line-number">${escapeHtml(line.po_line||i+1)}</span><div><strong class="supplier-item-inline">${escapeHtml(line.item_name)} - ${escapeHtml(line.item_code)}</strong>${line.confirmation_status_label?`<small>${escapeHtml(line.confirmation_status_label)}</small>`:''}</div>`;
      if(pageMode==='all'){
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div><div class="po-line-metric"><span>Dispatched</span><strong>${money(line.dispatched_qty)}</strong></div><div class="po-line-metric"><span>Cancelled</span><strong>${money(line.cancelled_qty)}</strong></div><div class="po-line-metric"><span>Remaining</span><strong>${money(line.cancellable_qty)}</strong></div>`;
      }else if(pendingHasEffectiveCancellation){
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div><div class="po-line-metric pending-line-cancelled"><span>Cancelled</span><strong>${money(line.cancelled_qty)}</strong></div><div class="po-line-metric pending-line-remaining"><span>Remaining</span><strong>${money(line.remaining_ordered_qty)}</strong></div>`;
      }else{
        el.innerHTML=identity+`<div class="po-line-metric"><span>Ordered</span><strong>${money(line.ordered_qty)}</strong></div>`;
      }
      if(pageMode==='all'&&current?.can_qty_adjust){
        const actions=document.createElement('div');actions.className='apex-po-ready-actions';
        actions.innerHTML='<button class="btn btn-secondary btn-small apex-po-qty-action-btn" type="button" data-apex-po-line-qty aria-label="Update PO and Supplier Confirmed quantities">✎ Update Quantity</button>';
        actions.querySelector('[data-apex-po-line-qty]')?.addEventListener('click',()=>openLineAction(line));
        el.append(actions);
      }
      const productInfo=el.children[1];
      if(pageMode==='all'){
        const commentAction=document.createElement('div');commentAction.className='proc-product-comment-action';
        const action=document.createElement('button');action.type='button';action.className='btn btn-ghost btn-small';action.dataset.procLineComment=String(line.id_exact??line.id);action.textContent='Line Comment';commentAction.append(action);productInfo?.append(commentAction);
      }else if(line.comments_text){
        const note=document.createElement('details');const label=document.createElement('summary');label.textContent='Product comments';const text=document.createElement('p');text.className='proc-po-comment-text';text.textContent=line.comments_text;note.append(label,text);productInfo?.append(note);
      }
      box.append(el);
    });
  };
  // Nested product controls use the same PO line identity, never alter Shipment history.
  // Edit authoritative PO Quantity and cumulative Supplier Confirmed Quantity together.
  const lineActionModal=document.createElement('div');
  lineActionModal.className='erp-modal apex-po-ready-modal';lineActionModal.setAttribute('aria-hidden','true');
  lineActionModal.innerHTML=`<div class="erp-modal-backdrop" data-apex-line-close></div><div class="erp-modal-card" role="dialog" aria-modal="true" aria-label="Update Purchase Order and Supplier Confirmation"><header class="erp-modal-header"><div><p class="eyebrow">Purchase Orders · Product</p><h2>Update PO & Supplier Confirmed Quantity</h2></div><button class="modal-close-button" data-apex-line-close type="button" aria-label="Close">×</button></header><div class="erp-modal-body"><div class="modal-error" data-apex-line-error hidden></div><div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>Item</span><strong data-apex-line-item>—</strong></div><div class="system-detail"><span>Current PO Quantity</span><strong data-apex-line-ordered>0</strong></div><div class="system-detail"><span>Current Supplier Confirmed Quantity</span><strong data-apex-line-approved>0</strong></div><div class="system-detail"><span>Dispatched</span><strong data-apex-line-dispatched>0</strong></div></div><label class="form-field"><span>New Total Supplier Confirmed Quantity *</span><input data-apex-line-confirmed type="text" inputmode="numeric" autocomplete="off" maxlength="19"></label><label class="form-field"><span>Revised PO Quantity *</span><input data-apex-line-new type="text" inputmode="numeric" autocomplete="off" maxlength="19"></label><label class="form-field" data-apex-line-eta-field hidden><span>ETA</span><input type="date" data-apex-line-eta></label><div class="system-detail"><span>New Shortfall</span><strong data-apex-line-shortfall>0</strong></div><small class="supplier-additional-info" data-apex-line-additional hidden></small><p class="cell-secondary" data-apex-line-difference></p><p class="cell-secondary">Both quantities are absolute totals. Supplier confirmation may exceed Ordered Quantity. Ordered Quantity changes only when you edit it; receiving keeps its existing safeguards.</p><label class="form-field"><span>Remarks / Reason *</span><textarea data-apex-line-reason maxlength="1000" placeholder="Describe the supplier confirmation / PO revision"></textarea></label></div><footer class="erp-modal-footer"><button type="button" class="btn btn-secondary" data-apex-line-close>Cancel</button><button type="button" class="btn btn-primary" data-apex-line-save>Save Changes</button></footer></div>`;
  document.body.appendChild(lineActionModal);
  const closeLineAction=()=>setModal(lineActionModal,false);
  lineActionModal.querySelectorAll('[data-apex-line-close]').forEach(b=>b.addEventListener('click',closeLineAction));
  let lineAction=null;
  function openLineAction(line){
    lineAction={line};
    const q=s=>lineActionModal.querySelector(s), newPo=q('[data-apex-line-new]'), newConfirmed=q('[data-apex-line-confirmed]');
    q('[data-apex-line-item]').textContent=line.item_name;
    q('[data-apex-line-ordered]').textContent=money(line.ordered_qty);
    q('[data-apex-line-approved]').textContent=money(line.supplier_approved_qty||0);
    q('[data-apex-line-dispatched]').textContent=money(line.dispatched_qty||0);
    newPo.value=String(line.ordered_qty_exact??line.ordered_qty);newConfirmed.value=String(line.supplier_approved_qty_exact??line.supplier_approved_qty??0);
    q('[data-apex-line-eta-field]').hidden=line.procurement_route!=='LOCAL_FACTORY';q('[data-apex-line-eta]').value=line.eta||'';
    const repaint=()=>{
      const po=/^\d+$/.test(newPo.value)?BigInt(newPo.value):0n,confirmed=/^\d+$/.test(newConfirmed.value)?BigInt(newConfirmed.value):0n;
      const cancelled=BigInt(line.cancelled_qty_exact??line.cancelled_qty??0),gap=po-cancelled-confirmed,extra=gap<0n?-gap:0n;
      q('[data-apex-line-shortfall]').textContent=(gap>0n?gap:0n).toLocaleString();
      q('[data-apex-line-additional]').hidden=extra===0n;q('[data-apex-line-additional]').textContent=extra?`Additional confirmed: ${extra.toLocaleString()} PCS. Ordered Quantity stays as entered.`:'';
      const pd=po-BigInt(line.ordered_qty_exact??line.ordered_qty),cd=confirmed-BigInt(line.supplier_approved_qty_exact??line.supplier_approved_qty??0);
      q('[data-apex-line-difference]').textContent=`PO: ${pd>=0n?'+':''}${pd.toLocaleString()} · Confirmed: ${cd>=0n?'+':''}${cd.toLocaleString()}`;
    };
    newPo.oninput=repaint;newConfirmed.oninput=repaint;repaint();
    q('[data-apex-line-reason]').value='';q('[data-apex-line-error]').hidden=true;
    setModal(lineActionModal,true);newConfirmed.focus();
  }
  lineActionModal.querySelector('[data-apex-line-save]').addEventListener('click',async()=>{
    if(!lineAction||!current)return;
    const q=s=>lineActionModal.querySelector(s),row=lineAction.line;
    const rawPo=q('[data-apex-line-new]').value.trim(),rawConfirmed=q('[data-apex-line-confirmed]').value.trim(),reason=q('[data-apex-line-reason]').value.trim(),feedback=q('[data-apex-line-error]');
    const fail=message=>{feedback.textContent=message;feedback.hidden=false;};
    if(!/^\d+$/.test(rawPo)||Number(rawPo)<=0||!/^\d+$/.test(rawConfirmed)||!reason){fail('Enter valid whole quantities and mandatory remarks.');return;}
    const po=BigInt(rawPo),confirmed=BigInt(rawConfirmed),eta=q('[data-apex-line-eta]').value;
    if(po>9223372036854775807n||confirmed>9223372036854775807n){fail('Quantity is outside the supported range.');return;}
    if(row.procurement_route==='LOCAL_FACTORY'&&confirmed>0n&&!eta){fail('Enter an ETA for this positive local confirmation.');return;}
    if(po===BigInt(row.ordered_qty_exact??row.ordered_qty)&&confirmed===BigInt(row.supplier_approved_qty_exact??row.supplier_approved_qty??0)&&eta===(row.eta||'')){fail('No quantity change to save.');return;}
    const url=String(currentUpdateUrl||'').replace(/\/update(?:\?.*)?$/,`/lines/${row.id}/quantity`);
    const save=q('[data-apex-line-save]');save.disabled=true;
    try{
      const result=await fetchJson(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({new_qty:rawPo,new_confirmed_qty:rawConfirmed,expected_po_qty:row.ordered_qty_exact??String(row.ordered_qty),expected_confirmed_qty:row.supplier_approved_qty_exact??String(row.supplier_approved_qty||0),new_eta:row.procurement_route==='LOCAL_FACTORY'?eta:null,remarks:reason})});
      closeLineAction();await loadPo(currentDetailsUrl,{open:false});toast(result.message);
    }catch(e){fail(e.message||'Unable to save changes.');}finally{save.disabled=false;}
  });
  let srCorrection=false,srBusy=false,srToken='';
  const populateSupplierResponseForm=review=>{
    if(!srLineBox)return;
    srCorrection=false;srToken=review.confirmation_token||'';
    window.ApexSupplierConfirmation.entry(srLineBox,review,{onChange:srRecalc});
    if(srReference)srReference.value=review.supplier_reference||'';
    if(srEtd){srEtd.value=review.etd||'';srEtd.closest('label').hidden=!(review.lines||[]).some(line=>line.procurement_route!=='LOCAL_FACTORY');}if(srRemarks)srRemarks.value=review.remarks||'';
    if(srReason)srReason.value='';srSetEditable(true);srClear();srRecalc();
  };
  let current=null,currentDetailsUrl='',currentUpdateUrl='',currentDispatchUrl='',historyReadOnly=false;
  document.addEventListener('apex:procurement-lifecycle-updated',event=>{
    const change=event.detail;
    if(!openOrdersMode||!current||!change?.operational_view||String(current.id_exact??current.id)!==String(change.id))return;
    current.operational_view=change.operational_view;
    current.open_order_status_label=change.status_label;
    setText('poProgressStatus',change.status_label);
    window.ApexOpenOrderView?.update(content,change.operational_view);
  });
  const showError=m=>{error.textContent=m;error.hidden=false;}; const clearError=()=>{error.hidden=true;error.textContent='';};
  const closePo=()=>{setModal(poModal,false);poModal.classList.remove('cancellation-review-active');content.hidden=true;loading.hidden=true;clearError();current=null;};
  const setPoEdit=on=>{const editing=Boolean(on&&current?.can_edit);if(enablePo)enablePo.checked=editing;if(ordered)ordered.readOnly=true;if(supplier)supplier.readOnly=true;if(poEditBadge)poEditBadge.hidden=!editing;if(poEditReasonSection)poEditReasonSection.hidden=!editing;if(savePo)savePo.hidden=!editing;if(cancelPo)cancelPo.hidden=!editing;if(multiEditNote)multiEditNote.hidden=Number(current?.line_count||0)<=1;};
  enablePo?.addEventListener('change',()=>setPoEdit(enablePo.checked));cancelPo?.addEventListener('click',closePo);poModal.querySelectorAll('[data-po-modal-close]').forEach(b=>b.addEventListener('click',closePo));
  const renderActivities=rows=>{const box=document.getElementById('dispatchActivityList');box.innerHTML='';(rows||[]).forEach(a=>{const e=document.createElement('div');e.className='timeline-entry';e.innerHTML=`<div class="timeline-dot"></div><div><div class="timeline-head"><strong>${escapeHtml(a.type)}</strong><span class="mono">${escapeHtml(a.activity_ref)}</span></div>${a.old_eta&&a.new_eta?`<p><strong>Previous ETA:</strong> ${escapeHtml(a.old_eta)} → <strong>New ETA:</strong> ${escapeHtml(a.new_eta)}</p>`:''}${a.reason?`<p>${escapeHtml(a.reason)}</p>`:''}<small>${escapeHtml(a.created_at)} · ${escapeHtml(a.performed_by)}</small></div>`;box.append(e);});if(!rows?.length)box.innerHTML='<div class="stock-empty-note">No Shipment activity yet.</div>';};
  const receivingHtml=r=>{if(!r)return '';const receipts=r.receipts||[],usable=Number(r.good_received_qty||0),damaged=Number(r.damage_qty||0),missing=Number(r.missing_qty||0),received=Number(r.received_qty||0),remaining=Number(r.remaining_qty||0);const allocationPending=receipts.some(x=>Number(x.good_qty||0)>0&&!x.inventory_ref);let nextProcess='Physical Receipt Pending';if(received>0&&remaining>0)nextProcess='Complete Physical Receipt';else if(remaining<=0&&allocationPending)nextProcess='Warehouse Allocation Pending';else if(remaining<=0&&usable>0)nextProcess='Warehouse Allocation Completed';else if(remaining<=0&&received>0)nextProcess='No Usable Stock for Allocation';return `<div class="warehouse-readonly-progress warehouse-receiving-summary"><div class="warehouse-receiving-summary-head"><span>Warehouse Receiving</span></div><div class="warehouse-receiving-summary-grid"><div class="warehouse-receiving-metric"><span>Received Quantity</span><strong>${money(received)} pcs</strong></div><div class="warehouse-receiving-metric damage-metric"><span>Damaged Quantity</span><strong>${money(damaged)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Missing Quantity</span><strong>${money(missing)} pcs</strong></div><div class="warehouse-receiving-metric"><span>Usable Quantity</span><strong>${money(usable)} pcs</strong></div><div class="warehouse-receiving-metric status-metric"><span>Status</span><strong>${escapeHtml(r.status_label)}</strong></div></div><div class="warehouse-receiving-next"><span>Next Process</span><strong>${escapeHtml(nextProcess)}</strong></div></div>`;};
  function openDeleteDispatch(row){
    if(!openOrdersMode||!row?.can_delete_dispatch||!row?.delete_dispatch_url)return;
    let modal=document.getElementById('deleteDispatchModal');
    if(!modal){
      modal=document.createElement('div');modal.id='deleteDispatchModal';modal.className='erp-modal';modal.setAttribute('aria-hidden','true');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');
      modal.innerHTML=`<div class="erp-modal-backdrop" data-delete-dispatch-close></div><div class="erp-modal-card"><header class="erp-modal-header"><div><p class="eyebrow">Open Orders · Protected Action</p><div class="modal-title-line"><h2>Delete Dispatch</h2><span class="reference-chip mono" id="deleteDispatchRef">—</span></div></div><button class="modal-close-button" type="button" data-delete-dispatch-close>×</button></header><div class="erp-modal-body"><div class="modal-error" id="deleteDispatchError" hidden></div><div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>Dispatch ID</span><strong class="mono" id="deleteDispatchDispatch">—</strong></div><div class="system-detail"><span>Shipment ID</span><strong class="mono" id="deleteDispatchShipment">—</strong></div><div class="system-detail"><span>PO Number(s)</span><strong id="deleteDispatchPos">—</strong></div><div class="system-detail"><span>Supplier</span><strong id="deleteDispatchSupplier">—</strong></div><div class="system-detail"><span>Total Dispatch Quantity</span><strong id="deleteDispatchQty">0</strong></div><div class="system-detail"><span>Current Status</span><strong id="deleteDispatchStatus">—</strong></div></div><div class="stock-empty-note danger-soft" id="deleteDispatchWarning">This will remove the Dispatch from active operations and remove its Shipment from Shipments. The dispatched quantity will become available again on the Open Order.</div><div class="stock-empty-note danger-soft" id="deleteDispatchMultiWarning" hidden><strong>This Dispatch contains multiple Purchase Orders.</strong> Deleting it will void the entire Dispatch and Shipment.</div><div class="dispatch-detail-items" id="deleteDispatchLines"></div><label class="form-field"><span>Reason *</span><textarea id="deleteDispatchReason" maxlength="1000" placeholder="Why is this Dispatch being deleted?"></textarea></label><label class="form-field"><span>Current Password *</span><input id="deleteDispatchPassword" type="password" autocomplete="current-password"></label></div><footer class="erp-modal-footer"><div class="modal-footer-actions"><button class="btn btn-ghost" type="button" data-delete-dispatch-close>Cancel</button><button class="btn btn-danger" id="confirmDeleteDispatch" type="button">Delete Dispatch</button></div></footer></div>`;
      document.body.append(modal);
    }
    const errorBox=modal.querySelector('#deleteDispatchError'),reason=modal.querySelector('#deleteDispatchReason'),password=modal.querySelector('#deleteDispatchPassword'),submit=modal.querySelector('#confirmDeleteDispatch');
    const close=()=>{reason.value='';password.value='';errorBox.hidden=true;errorBox.textContent='';setModal(modal,false);};
    modal.querySelectorAll('[data-delete-dispatch-close]').forEach(button=>button.onclick=close);
    setText('deleteDispatchRef',row.dispatch_ref);setText('deleteDispatchDispatch',row.dispatch_ref);setText('deleteDispatchShipment',row.shipment_ref||'—');setText('deleteDispatchPos',(row.po_refs||[]).join(' · ')||row.po_ref||current?.po_ref||'—');setText('deleteDispatchSupplier',current?.supplier_name||'—');setText('deleteDispatchQty',money(row.shared_quantity??row.quantity));setText('deleteDispatchStatus',row.shipment_status_label||'—');
    const multi=modal.querySelector('#deleteDispatchMultiWarning');if(multi)multi.hidden=Number(row.po_count||0)<=1;
    const lines=modal.querySelector('#deleteDispatchLines');if(lines)lines.innerHTML=(row.lines||[]).map((line,i)=>`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span></small></div><span>Dispatch Quantity <b>${money(line.quantity)}</b></span></div>`).join('');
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
  function dispatchCard(row){const card=document.createElement('div');card.className='dispatch-shipment-card';const finalNote=['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(row.shipment_status)?`${receivingHtml(row.warehouse_receiving)}<div class="stock-empty-note">Shipment movement complete · <strong>Warehouse Receipt is read-only here</strong></div>`:'';const voidNote=row.voided?`<div class="stock-empty-note danger-soft"><strong>Dispatch Voided</strong>${row.void_reason?` · ${escapeHtml(row.void_reason)}`:''}</div>`:'';const productLines=(row.lines||[]).map(line=>`<div><span>${escapeHtml(line.item_name)}</span><strong>${money(line.quantity)}</strong></div>`).join('');const deleteAction=(openOrdersMode&&row.can_delete_dispatch)?`<button type="button" class="btn btn-danger dispatch-delete-open">Delete Dispatch</button>`:'';card.innerHTML=`<div class="dispatch-card-head"><div><strong class="mono">${escapeHtml(row.dispatch_ref)}</strong><span>Shipment: <span class="mono">${escapeHtml(row.shipment_ref||'—')}</span></span></div><span class="status-badge phase4-status">${escapeHtml(row.shipment_status_label||'—')}</span></div><div class="phase4-mini-grid"><span>Products <b>${money(row.product_count||1)}</b></span><span>Total Quantity <b>${money(row.quantity)}</b></span><span>Mode <b>${escapeHtml(row.transport_label)}</b></span><span>BL No <b class="mono">${escapeHtml(row.bl_number||'Not Recorded')}</b></span><span>Container <b class="mono">${escapeHtml(row.container_number||'—')}</b></span><span>Dispatch Date <b>${escapeHtml(row.dispatch_date)}</b></span><span title="Saved Shipment ETD">ETD <b>${escapeHtml(row.etd_display || (row.etd ? dateOnly(row.etd) : '—'))}</b></span><span>ETA <b>${escapeHtml(row.expected_arrival_date)}</b></span>${row.actual_port_arrival_date?`<span>Actual Port <b>${escapeHtml(row.actual_port_arrival_date)}</b></span>`:''}${row.cleared_from_port_date?`<span>Cleared Port <b>${escapeHtml(row.cleared_from_port_date)}</b></span>`:''}${row.actual_warehouse_arrival_date?`<span>Actual Warehouse <b>${escapeHtml(row.actual_warehouse_arrival_date)}</b></span>`:''}</div><div class="dispatch-card-products">${productLines}</div>${timelineHtml(row.steps||[])}${finalNote}${voidNote}<div class="form-actions"><button type="button" class="btn btn-row-action dispatch-details-open">View</button>${deleteAction}</div>`;card.querySelector('.dispatch-details-open').addEventListener('click',()=>openDispatch(row.details_url));card.querySelector('.dispatch-delete-open')?.addEventListener('click',()=>openDeleteDispatch(row));return card;}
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
  const renderSupplierReview=review=>{
    if(openOrdersMode)return;
    if(!supplierReviewSection)return;supplierReviewSection.hidden=!review?.visible;if(!review?.visible)return;
    if(pendingOrdersMode){
      const readOnly=Boolean(review.read_only);
      for(const element of [srReference,srEtd,srRemarks]){const field=element?.closest('.form-field');if(field)field.hidden=readOnly;}
      const live=document.getElementById('supplierResponseLive');if(live)live.hidden=readOnly;
      const help=supplierReviewSection.querySelector('.detail-section-heading small');
      if(help)help.textContent=readOnly?'Factory response is read-only. Quantity differences require the original requester’s decision.':'Select the lines answered by the supplier. Other lines remain unchanged. Zero records Unable to Supply; lower quantities use the existing shortfall workflow.';
      if(readOnly){
        // The full line table and Factory proposal panel already show these
        // read-only answers. Do not repeat every Factory line as a manual form.
        supplierReviewSection.hidden=true;srLineBox.replaceChildren();
        if(srSave)srSave.hidden=true;
      }else{populateSupplierResponseForm(review);}
      return;
    }
    const lineBox=document.getElementById('poSupplierReviewLines');if(lineBox){lineBox.hidden=pageMode==='all';if(!lineBox.hidden)window.ApexSupplierConfirmation.breakdown(lineBox,review);}
    setText('poSupplierReviewStatus',review.confirmation_summary?.status_label||review.status_label||'—');
    const responseStatus=document.getElementById('poSupplierReviewStatus')?.closest('.system-detail');if(responseStatus)responseStatus.hidden=Boolean(review.hide_status_badge);
    setText('poSupplierReviewOrdered',money(review.current_qty||0));setText('poSupplierReviewApproved',money(review.approved_qty||0));
    setText('poSupplierReviewShortfall',money(review.shortfall_qty||0));setText('poSupplierReviewReference',review.supplier_reference||'—');
    setText('poSupplierReviewEtd',review.etd||'—');setText('poSupplierReviewRecordedBy',review.recorded_by||'—');setText('poSupplierReviewRecordedAt',review.recorded_at||'—');
    const waiting=document.getElementById('poSupplierReviewWaiting');if(waiting)waiting.hidden=review.has_response||Boolean(review.hide_status_badge);
    if(openSupplierResponse){openSupplierResponse.hidden=!(review.can_confirm||review.can_correct);openSupplierResponse.textContent=review.can_confirm?'Respond to Unanswered Items':'View Supplier Response';}
  };
  const srShowError=m=>{if(srError){srError.textContent=m;srError.hidden=false;}};
  const srClear=()=>{if(srError){srError.textContent='';srError.hidden=true;}};
  const srInputs=()=>srLineBox?window.ApexSupplierConfirmation.selectedInputs(srLineBox):[];
  function selectSupplierLine(lineId){
    if(!current?.supplier_review?.can_confirm)return;
    if(!pendingOrdersMode)srOpen();
    window.ApexSupplierConfirmation.selectLine(srLineBox,lineId);
  }
  const srSetEditable=on=>{
    const review=current?.supplier_review||{},allowed=srCorrection?review.can_correct:review.can_confirm;
    srLineBox?.querySelectorAll('[data-sr-approved],[data-sr-eta]').forEach(el=>el.readOnly=!allowed||!on);
    [srReference,srEtd,srRemarks].forEach(el=>{if(el)el.readOnly=!allowed||!on;});
    if(srEnable)srEnable.checked=srCorrection;if(srEditBadge)srEditBadge.hidden=!srCorrection;
    if(srEditReasonSection)srEditReasonSection.hidden=!srCorrection;
    if(srSave){srSave.hidden=!allowed;srSave.textContent=srCorrection?'Save Selected Corrections':'Save Selected Responses';}
  };
  const srRecalc=()=>{
    const box=document.getElementById('supplierResponseLive');if(!box||!srLineBox)return;
    const result=window.ApexSupplierConfirmation.recalc(srLineBox,box,{correction:srCorrection});
    if(srSave)srSave.disabled=srBusy||!result.valid;
  };
  const srClose=()=>{if(srBusy)return;if(srModal)setModal(srModal,false);srClear();};
  srModal?.querySelectorAll('[data-supplier-response-close]').forEach(b=>b.addEventListener('click',srClose));
  srEnable?.addEventListener('change',()=>{
    srCorrection=Boolean(srEnable.checked&&current?.supplier_review?.can_correct);
    window.ApexSupplierConfirmation.entry(srLineBox,current.supplier_review,{correction:srCorrection,onChange:srRecalc});
    srSetEditable(true);srRecalc();
  });
  const srOpen=()=>{
    if(!current?.supplier_review||!srModal)return;
    const review=current.supplier_review;setText('supplierResponsePo',current.po_ref);
    setText('supplierResponseOrdered',String(review.confirmation_summary?.active_lines ?? (review.lines||[]).filter(line=>BigInt(line.current_qty_exact||line.current_qty||0)>0n).length));
    const refBadge=document.getElementById('supplierResponseRef');if(refBadge){refBadge.hidden=!review.has_response;refBadge.textContent=review.response?.response_ref||'—';}
    setText('supplierResponseTitle',review.can_confirm?'Record Supplier Responses':'Supplier Response');
    populateSupplierResponseForm(review);if(srEditMode)srEditMode.hidden=!(review.has_response&&review.can_correct);
    setModal(srModal,true);
  };openSupplierResponse?.addEventListener('click',srOpen);
  const removePendingPoRow=(poId)=>{const row=document.querySelector(`[data-po-row="${poId}"]`);if(row)row.remove();const summary=document.getElementById('poListPaginationSummary');if(summary){const total=Math.max(0,Number(summary.dataset.total||0)-1),page=Math.max(1,Number(summary.dataset.page||1)),pages=Math.max(1,Math.ceil(total/10));summary.dataset.total=String(total);summary.dataset.pages=String(pages);summary.textContent=`Page ${Math.min(page,pages)} of ${pages} · ${total} PO${total===1?'':'s'}`;}const body=document.querySelector('.po-table tbody');if(body&&!body.querySelector('[data-po-row]'))body.innerHTML='<tr><td colspan="7"><div class="empty-state"><strong>No Pending Orders found</strong><span>All applicable line confirmations and required decisions are resolved.</span></div></td></tr>';};
  srSave?.addEventListener('click',async()=>{
    if(srBusy||!current)return;srClear();
    const result=window.ApexSupplierConfirmation.recalc(srLineBox,document.getElementById('supplierResponseLive'),{correction:srCorrection});
    if(!result.valid){srShowError('Select at least one line and enter its supplier quantity. Unselected lines remain unchanged.');return;}
    srBusy=true;srSave.disabled=true;
    // Keep the same request key and typed values on timeout/failure. Repeating
    // this POST cannot add the increment a second time at the backend.
    try {
      const review=current.supplier_review;
      const body={supplier_reference:srReference?.value||'',etd:srEtd?.value||'',remarks:srRemarks?.value||'',context:pageMode,request_key:srToken};
      if(srCorrection){body.approvals=srInputs().map(input=>({purchase_order_line_id:input.dataset.lineId,approved_qty:input.value,expected_confirmed_qty:input.dataset.confirmed,expected_ordered_qty:input.dataset.current,expected_response_recorded:input.dataset.responded==='true',remarks:input.closest('tr').querySelector('[data-sr-remarks]')?.value||'',...(input.closest('tr').querySelector('[data-sr-eta]')?{eta:input.closest('tr').querySelector('[data-sr-eta]').value}:{})}));body.edit_reason=srReason?.value||'';}
      else {body.request_key=srToken;body.confirmations=srInputs().map(input=>({purchase_order_line_id:input.dataset.lineId,responded_qty:input.value,remarks:input.closest('tr').querySelector('[data-sr-remarks]')?.value||'',expected_confirmed_qty:input.dataset.confirmed,expected_ordered_qty:input.dataset.current,expected_response_recorded:input.dataset.responded==='true',...(input.closest('tr').querySelector('[data-sr-eta]')?{eta:input.closest('tr').querySelector('[data-sr-eta]').value}:{})}));}
      const data=await fetchJson(srCorrection?review.response_url:review.confirmation_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      if(!data.po||!data.canonical_state)throw Error('The server did not return a confirmed supplier response. Reload this PO to check its saved state before retrying.');
      srBusy=false;
      const leavePending=pendingOrdersMode&&data.canonical_state?.supplier_response_complete===true&&data.canonical_state?.pending_eligible===false;
      if(leavePending&&data.po){const id=data.po.id_exact||data.po.id;closePo();removePendingPoRow(id);}
      else{srClose();if(data.po){const offset=poModal.querySelector('.erp-modal-body')?.scrollTop||0;fillPo(data.po);content.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(content,data.workflow);updatePoListRow(data.po);const scroll=poModal.querySelector('.erp-modal-body');if(scroll)scroll.scrollTop=offset;}}
      if(data.po)document.dispatchEvent(new CustomEvent('apex:procurement-confirmation-saved',{detail:{po:data.po,canonical_state:data.canonical_state||{},removed:leavePending,page_mode:pageMode}}));
      toast([data.message,...(data.warnings||[])].join(' '));
    }catch(e){srShowError(e.message);}finally{srBusy=false;srRecalc();}
  });
  const confirmedQuantityText = value => {
    if (value === null || value === undefined || value === '') return '—';
    try { return BigInt(String(value)).toLocaleString(); } catch (_) { return '—'; }
  };
  const updatePoListRow = po => {
    const row = document.querySelector(`[data-po-row="${CSS.escape(String(po.id_exact??po.id))}"]`); if (!row) return;
    if(openOrdersMode&&po.operational_view){for(const key of ['confirmed','dispatched','remaining']){const cell=row.querySelector('[data-open-'+key+']');if(cell)cell.textContent=window.ApexOpenOrderView.qty(po.operational_view.totals[key]);}}
    const orderedQuantity = row.querySelector('[data-po-ordered-qty]');
    if (orderedQuantity) orderedQuantity.textContent = money(po.progress?.original_ordered || 0);
    const quantity = row.querySelector('[data-po-confirmed-qty]');
    if (quantity) quantity.textContent = confirmedQuantityText(po.display_confirmed_qty_exact);
    const factory = openOrdersMode && row.dataset.factoryProgress==='1' &&
      content.querySelector('#factoryModalProgress [data-customer-stage]');
    if (factory && factory.dataset.customerPo===row.dataset.poRow) {
      // The receiving ledger's 'under production' is a residual purchase
      // balance. Opening history must not overwrite the actual factory stage
      // or cause the preview observer to reload the selected PO.
      document.dispatchEvent(new CustomEvent('apex:procurement-lifecycle-updated',{detail:{
        id:factory.dataset.customerPo,status:factory.dataset.customerStage,status_label:factory.dataset.customerLabel,factory:true
      }}));
      return;
    }
    const status = row.querySelector('.po-list-status .status-badge');
    if (status) {
      status.textContent = openOrdersMode ? (po.open_order_status_label || po.status_label || 'Order Placed') : (po.confirmation_summary?.status_label || po.supplier_review?.confirmation_summary?.status_label || po.status_label);
      [...status.classList].filter(c => (c.startsWith('status-') && c !== 'status-badge') || c.startsWith('supplier-confirmation-')).forEach(c => status.classList.remove(c));
      const code = po.confirmation_summary?.status || po.supplier_review?.confirmation_summary?.status || po.status_code || po.status;
      if (code) status.classList.add(`status-${String(code).toLowerCase().replaceAll('_','-')}`);
    }
  };
  const selectedDirectLine=()=>{const id=Number(directLine?.value||0);return (current?.lines||[]).find(row=>Number(row.id)===id)||null;};
  const populateLineSelect=(select,rows,labelQty)=>{if(!select)return;select.innerHTML='';rows.forEach(row=>select.add(new Option(`${row.item_code} — ${row.item_name} · ${money(row[labelQty])} available`,row.id)));};
  const refreshDirectCancelCounter=()=>{const line=selectedDirectLine(),input=document.getElementById('directCancelQty'),button=document.getElementById('applyDirectCancellation');if(!line||!input)return;const partial=directType.value==='PARTIAL';directQtyWrap.hidden=!partial;if(!partial){input.value='';if(button)button.disabled=false;return;}input.value=input.value.replace(/[^0-9]/g,'');const entered=Number(input.value||0),remaining=Number(line.cancellable_qty||0)-entered;quantityCounter?.paint({remaining,counter:document.getElementById('directCancelRemainingAfter'),container:document.getElementById('directCancelRemainingCounter'),inputs:[input],message:document.getElementById('directCancelOverage'),overageLabel:'Cancellation quantity exceeds available quantity by'});if(!quantityCounter)setText('directCancelRemainingAfter',money(remaining));if(button)button.disabled=!(entered>0&&remaining>=0);};
  function syncDirectLine(){const line=selectedDirectLine();if(!line)return;if(directLineCounter)directLineCounter.innerHTML=openOrdersMode?`<span>Quantity <strong>${money(line.effective_qty)}</strong></span><span>Dispatched <strong>${money(line.dispatched_qty)}</strong></span><span>Available to Cancel <strong>${money(line.cancellable_qty)}</strong></span>`:`<span>Approved <strong>${money(line.supplier_approved_qty)}</strong></span><span>Dispatched <strong>${money(line.dispatched_qty)}</strong></span><span>Available to Cancel <strong>${money(line.cancellable_qty)}</strong></span>`;document.getElementById('directCancelQty').value='';refreshDirectCancelCounter();}
  directLine?.addEventListener('change',syncDirectLine);directType?.addEventListener('change',refreshDirectCancelCounter);document.getElementById('directCancelQty')?.addEventListener('input',refreshDirectCancelCounter);

  // Multi-product Dispatch wizard. Product identity is selected first; quantity belongs to Step 02.
  let dispatchStep=1,dispatchSelected=new Map(),dispatchBatchDrafts=new Map();
  const dispatchCloneBatches=(rows=[])=>rows.map(row=>({batch_number:String(row.batch_number||''),mfg_date:String(row.mfg_date||''),exp_date:String(row.exp_date||''),qty:String(row.qty||'')}));
  const dispatchBatchTotal=rows=>(rows||[]).reduce((sum,row)=>sum+( /^\d+$/.test(String(row.qty||'')) ? Number(row.qty) : 0),0);
  const dispatchEligible=()=> (current?.lines||[]).filter(row=>Number(row.supplier_approved_qty||0)>0&&Number(row.remaining_dispatch||0)>0);
  const dispatchLineById=id=>(current?.lines||[]).find(row=>Number(row.id)===Number(id))||null;
  const dispatchMessage=(message='',invalid=false)=>{if(!dispatchMsg)return;dispatchMsg.textContent=message;dispatchMsg.hidden=!message;dispatchMsg.className=`allocation-message${message?(invalid?' is-invalid':' is-valid'):''}`;};
  const dispatchSelectionRows=()=>[...dispatchSelected.keys()].map(dispatchLineById).filter(Boolean);
  function setDispatchStep(step){dispatchStep=Math.max(1,Math.min(4,Number(step)||1));dispatchSteps.forEach((el,i)=>{if(el)el.hidden=(i+1)!==dispatchStep;});dispatchSummaries.forEach((el,i)=>{if(el)el.hidden=dispatchStep<=i+1;});document.querySelectorAll('[data-dispatch-step-dot]').forEach(el=>{const n=Number(el.dataset.dispatchStepDot);el.classList.toggle('active',n===dispatchStep);el.classList.toggle('complete',n<dispatchStep);});dispatchMessage();if(dispatchStep===2)renderDispatchQuantities();if(dispatchStep===4)renderDispatchReview();}
  function renderDispatchProducts(){if(!dispatchProductOptions)return;dispatchProductOptions.innerHTML='';const term=String(document.getElementById('dispatchProductSearch')?.value||'').trim().toLowerCase();const rows=dispatchEligible().filter(line=>!term||[line.item_code,line.item_name,line.nupco_code].some(v=>String(v||'').toLowerCase().includes(term)));if(!rows.length){dispatchProductOptions.innerHTML=`<div class="stock-empty-note">${term?'No eligible Product matches this search.':'No confirmed Product has quantity remaining to Dispatch.'}</div>`;setText('dispatchSelectedCount',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} Selected`);return;}rows.forEach(line=>{const selected=dispatchSelected.has(Number(line.id));const el=document.createElement('label');el.className=`dispatch-product-option${selected?' selected':''}`;el.innerHTML=`<input type="checkbox" data-dispatch-product="${line.id}" ${selected?'checked':''}><span class="dispatch-product-check">✓</span><span class="dispatch-product-identity"><strong>${escapeHtml(line.item_name)}</strong><small><span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></span>`;const input=el.querySelector('input');input.addEventListener('change',()=>{const id=Number(line.id);if(input.checked){if(!dispatchSelected.has(id))dispatchSelected.set(id,'');}else{dispatchSelected.delete(id);dispatchBatchDrafts.delete(id);}renderDispatchProducts();});dispatchProductOptions.append(el);});const count=dispatchSelected.size;setText('dispatchSelectedCount',`${count} Product${count===1?'':'s'} Selected`);}
  function resetDispatchWizard(){dispatchSelected=new Map();dispatchBatchDrafts=new Map();dispatchStep=1;const search=document.getElementById('dispatchProductSearch');if(search)search.value='';document.getElementById('newDispatchMode').value='AIR';document.getElementById('newDispatchDate').value=window.ApexBusinessDates.today();document.getElementById('newDispatchEta').value='';document.getElementById('newDispatchBl').value='';document.getElementById('newDispatchContainer').value='';const eligible=dispatchEligible(),single=eligible.length===1;if(single)dispatchSelected.set(Number(eligible[0].id),'');renderDispatchProducts();dispatchSummaries.forEach(el=>el&&(el.hidden=true));const back=document.getElementById('dispatchStep2Back');if(back)back.hidden=single;const editProducts=document.querySelector('[data-dispatch-edit-step="1"]');if(editProducts)editProducts.hidden=single;if(single){setText('dispatchStep1SummaryText',`1 Product Auto-Selected · ${eligible[0].item_name}`);setDispatchStep(2);}else setDispatchStep(1);}
  function quantityValue(id){const raw=String(dispatchSelected.get(Number(id))??'').trim();return /^\d+$/.test(raw)?Number(raw):0;}
  function renderDispatchQuantities(){
    if(!dispatchQuantityCards)return;
    dispatchQuantityCards.innerHTML='';
    const rows=dispatchSelectionRows();let total=0;
    rows.forEach(line=>{
      const id=Number(line.id),qty=quantityValue(id),remaining=Number(line.remaining_dispatch||0),after=remaining-qty;total+=qty;
      const card=document.createElement('div');card.className='dispatch-quantity-card';
      const metrics=openOrdersMode?`<span>Quantity <b>${money(line.effective_qty)}</b></span><span>Already Dispatched <b>${money(line.dispatched_qty)}</b></span><span>Remaining to Dispatch <b>${money(remaining)}</b></span>`:`<span>Ordered <b>${money(line.ordered_qty)}</b></span><span>Approved <b>${money(line.supplier_approved_qty)}</b></span><span>Cancelled <b>${money(line.cancelled_qty)}</b></span><span>Effective <b>${money(line.effective_qty)}</b></span><span>Already Dispatched <b>${money(line.dispatched_qty)}</b></span><span>Remaining <b>${money(remaining)}</b></span>`;
      card.innerHTML=`<div class="dispatch-quantity-head"><div><strong>${escapeHtml(line.item_name)}</strong><small>Item Code: <span class="mono">${escapeHtml(line.item_code)}</span></small></div></div><div class="dispatch-quantity-metrics">${metrics}</div><div class="dispatch-qty-entry"><label class="form-field"><span>Dispatch Now *</span><input type="text" inputmode="numeric" pattern="[0-9]+" data-no-wheel="1" data-dispatch-qty="${id}" class="quantity-manual" value="${escapeHtml(dispatchSelected.get(id)||'')}"></label><div class="dispatch-after"><span>Remaining After Dispatch</span><strong data-dispatch-after>${money(after)}</strong></div></div><div class="dispatch-batch-draft-action"><button class="btn btn-secondary btn-small" type="button" data-dispatch-add-batch>＋ Add Batch</button><small data-dispatch-batch-summary>Batch entry is optional until Cleared from Port.</small></div><small class="quantity-overage-message" data-dispatch-overage hidden></small>`;
      const input=card.querySelector('[data-dispatch-qty]');
      const batchButton=card.querySelector('[data-dispatch-add-batch]');
      const batchSummaryEl=card.querySelector('[data-dispatch-batch-summary]');
      const paintBatch=()=>{const batchRows=dispatchBatchDrafts.get(id)||[];const batchTotal=dispatchBatchTotal(batchRows);batchButton.textContent=batchRows.length?`View / Edit Batches (${batchRows.length})`:'＋ Add Batch';batchSummaryEl.textContent=batchRows.length?`${money(batchTotal)} / ${money(quantityValue(id))} pcs in draft Batches`:'Batch entry is optional until Cleared from Port.';batchSummaryEl.classList.toggle('is-invalid',Boolean(batchRows.length&&batchTotal!==quantityValue(id)));};
      const paint=()=>{const q=quantityValue(id),remainingAfter=remaining-q;quantityCounter?.paint({remaining:remainingAfter,counter:card.querySelector('[data-dispatch-after]'),container:card.querySelector('.dispatch-after'),inputs:[input],message:card.querySelector('[data-dispatch-overage]'),overageLabel:`Dispatch quantity for ${line.item_name} exceeds remaining quantity by`});if(!quantityCounter)card.querySelector('[data-dispatch-after]').textContent=money(remainingAfter);paintBatch();};
      input.addEventListener('wheel',()=>input.blur(),{passive:true});
      input.addEventListener('input',()=>{dispatchSelected.set(id,input.value.replace(/[^0-9]/g,''));if(input.value!==dispatchSelected.get(id))input.value=dispatchSelected.get(id);paint();renderDispatchQuantityTotals();});
      batchButton.addEventListener('click',()=>{const dispatchQty=quantityValue(id);if(!dispatchQty){dispatchMessage(`Enter Dispatch Now quantity for ${line.item_name} before adding Batch Details.`,true);input.focus();return;}openShipmentBatchEditor({title:(dispatchBatchDrafts.get(id)||[]).length?'Edit Batch Details':'Add Batch Details',itemName:line.item_name,shipmentQty:dispatchQty,batches:dispatchCloneBatches(dispatchBatchDrafts.get(id)||[]),editable:true,onSave:(next)=>{dispatchBatchDrafts.set(id,dispatchCloneBatches(next));paintBatch();renderDispatchQuantityTotals();}});});
      paint();dispatchQuantityCards.append(card);
    });
    setText('dispatchQtyProductCount',rows.length);setText('dispatchQtyTotal',money(total));renderDispatchQuantityTotals();
  }
  function renderDispatchQuantityTotals(){const rows=dispatchSelectionRows();const total=rows.reduce((sum,line)=>sum+quantityValue(line.id),0);setText('dispatchQtyProductCount',rows.length);setText('dispatchQtyTotal',money(total));const continueButton=document.getElementById('dispatchStep2Continue');if(continueButton)continueButton.disabled=Boolean(validateDispatchQuantities());}
  function validateDispatchQuantities(){for(const line of dispatchSelectionRows()){const id=Number(line.id),qty=quantityValue(id),remaining=Number(line.remaining_dispatch||0);if(!qty)return `Enter Dispatch Now quantity for ${line.item_name}.`;if(qty>remaining)return `Dispatch quantity for ${line.item_name} exceeds its remaining quantity of ${money(remaining)}.`;const batches=dispatchBatchDrafts.get(id)||[];if(batches.length&&dispatchBatchTotal(batches)!==qty)return `Batch quantities for ${line.item_name} total ${money(dispatchBatchTotal(batches))} pcs. Update Batch quantities to match Dispatch Quantity ${money(qty)} pcs.`;}return '';}
  function renderDispatchReview(){if(!dispatchReview)return;const rows=dispatchSelectionRows(),total=rows.reduce((sum,line)=>sum+quantityValue(line.id),0),mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();dispatchReview.innerHTML=`<div class="system-detail-grid compact-system-grid"><div class="system-detail"><span>PO</span><strong class="mono">${escapeHtml(current?.po_ref||'—')}</strong></div><div class="system-detail"><span>Transport</span><strong>${escapeHtml(mode==='SEA'?'Sea':'Air')}</strong></div><div class="system-detail"><span>Dispatch Date</span><strong>${escapeHtml(date||'—')}</strong></div><div class="system-detail"><span>ETA</span><strong>${escapeHtml(eta||'—')}</strong></div><div class="system-detail"><span>BL No</span><strong class="mono">${escapeHtml(bl||'—')}</strong></div><div class="system-detail"><span>Container</span><strong class="mono">${escapeHtml(container||'—')}</strong></div><div class="system-detail"><span>Products</span><strong>${rows.length}</strong></div><div class="system-detail"><span>Total Quantity</span><strong>${money(total)}</strong></div></div><div class="dispatch-review-lines">${rows.map(line=>`<div><span><strong>${escapeHtml(line.item_name)}</strong><small class="mono">${escapeHtml(line.item_code)}</small></span><span><b>${money(quantityValue(line.id))}</b>${(dispatchBatchDrafts.get(Number(line.id))||[]).length?`<small class="cell-secondary">${dispatchBatchDrafts.get(Number(line.id)).length} Batch${dispatchBatchDrafts.get(Number(line.id)).length===1?'':'es'} · ${money(dispatchBatchTotal(dispatchBatchDrafts.get(Number(line.id))))} pcs</small>`:''}</span></div>`).join('')}</div>`;}
  document.getElementById('dispatchProductSearch')?.addEventListener('input',renderDispatchProducts);
  document.getElementById('dispatchStep1Continue')?.addEventListener('click',()=>{if(!dispatchSelected.size){dispatchMessage('Select at least one Product for this Dispatch.',true);return;}setText('dispatchStep1SummaryText',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} Selected · ${dispatchSelectionRows().map(x=>x.item_name).join(', ')}`);setDispatchStep(2);});
  document.getElementById('dispatchStep2Back')?.addEventListener('click',()=>{if(dispatchEligible().length!==1)setDispatchStep(1);});
  document.getElementById('dispatchStep2Continue')?.addEventListener('click',()=>{const msg=validateDispatchQuantities();if(msg){dispatchMessage(msg,true);return;}const total=dispatchSelectionRows().reduce((sum,line)=>sum+quantityValue(line.id),0);setText('dispatchStep2SummaryText',`${dispatchSelected.size} Product${dispatchSelected.size===1?'':'s'} · ${money(total)} Units`);setDispatchStep(3);});
  document.getElementById('dispatchStep3Back')?.addEventListener('click',()=>setDispatchStep(2));
  document.getElementById('dispatchStep3Continue')?.addEventListener('click',()=>{const mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();if(!mode||!date||!eta){dispatchMessage('Transport Mode, Dispatch Date and ETA are required.',true);return;}if(!bl){dispatchMessage('BL No is required.',true);return;}if(eta<date){dispatchMessage('ETA cannot be earlier than Dispatch Date.',true);return;}setText('dispatchStep3SummaryText',`${mode==='SEA'?'Sea':'Air'} · BL ${bl}${container?` · Container ${container}`:''} · ${date} · ETA ${eta}`);setDispatchStep(4);});
  document.getElementById('dispatchStep4Back')?.addEventListener('click',()=>setDispatchStep(3));
  document.querySelectorAll('[data-dispatch-edit-step]').forEach(btn=>btn.addEventListener('click',()=>{const step=Number(btn.dataset.dispatchEditStep);setDispatchStep(step===1&&dispatchEligible().length===1?2:step);}));
  function fillPo(po){
    if(historyReadOnly){
      po.can_edit=false;po.can_send=false;po.can_dispatch=false;po.can_cancel=false;
      // Full PO history preserves its existing read-only operational controls.
      // Line confirmation remains available only when the server authorizes it.
      if(po.supplier_review){po.supplier_review.can_record=false;po.supplier_review.can_correct=false;}
    }
    current=po;
    const progress=document.getElementById('factoryModalProgress');
    if(progress){
      progress.innerHTML=po.factory_html||'';
      progress.querySelectorAll('[id]').forEach(node=>{node.id=node.id.replace(/^factory-preview-/, 'factory-modal-');});
      progress.querySelectorAll('[aria-controls]').forEach(node=>node.setAttribute('aria-controls',node.getAttribute('aria-controls').replace(/^factory-preview-/, 'factory-modal-')));
      if(openOrdersMode){
        const previous=content.querySelector('#factory-modal-archive');
        if(previous){previous.before(previous.querySelector('.open-order-summary'));previous.remove();}
        const standard=content.querySelector('.open-order-summary'),factory=progress.querySelector('[data-factory-refresh]');
        if(factory&&standard){
          const archive=document.createElement('details');archive.id='factory-modal-archive';archive.className='hc-order-archive';
          archive.innerHTML='<summary id="factory-modal-archive-toggle"></summary><div data-hc-order-history></div>';
          archive.firstElementChild.textContent=factory.dataset.historyTitle;
          standard.before(archive);archive.append(standard);
        }
      }
    }
    const pendingLink=document.getElementById('continueLineConfirmation');
    if(pendingLink){pendingLink.hidden=!(po.can_view_pending&&po.confirmation_action_url);pendingLink.href=po.confirmation_action_url||'#';}
    window.ApexProcurementComments?.setPO(po);
    if(openOrdersMode){
      const metrics=document.getElementById('openOrderMetrics');if(metrics)metrics.innerHTML=window.ApexOpenOrderView?.metrics(po.operational_view)||'';
      const full=document.getElementById('openFullPurchaseOrder');if(full){full.hidden=!po.full_po_url;full.href=po.full_po_url||'#';}
    }
    const readyLink = document.getElementById('readyStageFromView');
    if (readyLink) {
      readyLink.hidden = !(po.can_stage_ready && po.ready_stage_url);
      readyLink.href = po.ready_stage_url || '#';
    }
    const activeLines=po.lines||[];
    window.ApexSupplierConfirmation.summary(document.getElementById('poConfirmationSummary'),po.supplier_review||{},fetchJson);
    setText('modalPoRef',po.po_ref);setText('modalPoRequester',po.requester);setText('modalPoCreated',po.created_at);setText('modalPoPlannedEtd',po.order_etd_display || po.planned_etd_display || (po.planned_etd ? dateOnly(po.planned_etd) : '—'));document.getElementById('modalPoPlannedEtd')?.setAttribute('title',po.order_etd_source_label||'Order-level Planned ETD');window.ApexOrderEtd?.bind(po,'modalPoPlannedEtd');setText('modalPoManufacturer',po.supplier_name||po.line.manufacturer);setText('modalPoEmailText',po.supplier_email);setText('modalPoProductCount',activeLines.length);setText('modalPoTotalOrdered',money(po.progress.original_ordered));setText('modalPoOperationalTotal',String((po.supplier_review?.confirmation_summary?.waiting_lines||0)));
    renderOrderItems(po.lines||[]);
    if(pendingCancellationQuantityGrid){
      const effectiveCancelled=Number(po.progress.cancelled||0);
      pendingCancellationQuantityGrid.hidden=!(effectiveCancelled>0);
      setText('pendingQtyOrdered',money(po.progress.original_ordered));
      setText('pendingQtyCancelled',money(effectiveCancelled));
      setText('pendingQtyRemaining',money(po.progress.remaining_ordered));
    }
    if(ordered)ordered.value=po.line_count===1?po.line.ordered_qty:po.progress.original_ordered;if(supplier)supplier.value=po.supplier_email;setText('poProgressOriginal',money(po.progress.original_ordered));setText('poProgressCancelled',money(po.progress.cancelled));setText('poProgressEffective',money(po.progress.effective));setText('poProgressDispatched',money(po.progress.dispatched));setText('poProgressRemaining',money(po.progress.remaining_dispatch));setText('poProgressStatus',openOrdersMode?(po.open_order_status_label||'Order Placed'):po.status_label);setText('poEmailStatus',po.email_status_label);if(poProgressGrid)poProgressGrid.hidden=!po.show_downstream;setPoEdit(false);document.getElementById('modalPoEditReason')&&(document.getElementById('modalPoEditReason').value='');if(sendSection)sendSection.hidden=false;if(sendBtn)sendBtn.hidden=!po.can_prepare_email;const placeButton=document.getElementById('placePoButton');if(placeButton){placeButton.hidden=!(po.can_place&&po.is_sierra_local);placeButton.dataset.url=po.place_url||'';placeButton.dataset.token=po.place_token||'';placeButton.dataset.reference=po.po_ref||'';}const amendButton=document.getElementById('amendPoButton');if(amendButton){amendButton.hidden=!po.can_amend;amendButton.href=po.amend_url||'#';}if(downloadPdfBtn){downloadPdfBtn.href=po.pdf_url||'#';downloadPdfBtn.hidden=!po.pdf_url;}for(const id of ['modalPoEmailText','poEmailStatus']){const emailDetail=document.getElementById(id)?.closest('.system-detail');if(emailDetail)emailDetail.hidden=!!po.internal_factory;}window.apexFactoryPoDocuments?.render(po);window.apexLocalFactoryStatus?.render(po,document.getElementById('poLocalFactoryStatus'),{showReview:false});renderSupplierReview(po.supplier_review);renderCancellations(po.cancellation_conversations||[],po.pending_cancellation,po.cancellation_summary);
    if(!pendingOrdersMode){if(dispatchSection)dispatchSection.hidden=!po.show_downstream;toggleDispatch&&(toggleDispatch.hidden=!po.can_dispatch);dispatchBox&&(dispatchBox.hidden=true);dispatchSelected=new Map();dispatchMessage();renderDispatches(po.dispatches||[]);directSection&&(directSection.hidden=!po.can_cancel);if(directSection&&!directSection.hidden){if(openOrdersMode&&directPageLink){directPageLink.href=po.direct_cancel_page_url||'#';}else{populateLineSelect(directLine,(po.lines||[]).filter(row=>Number(row.cancellable_qty)>0),'cancellable_qty');if(directType)directType.value='FULL';if(directQtyWrap)directQtyWrap.hidden=true;const directQty=document.getElementById('directCancelQty'),directRemarks=document.getElementById('directCancelRemarks');if(directQty)directQty.value='';if(directRemarks)directRemarks.value='';syncDirectLine();}}}
  }
  async function loadPo(url,{open=true}={}){const readyLink=document.getElementById('readyStageFromView');if(readyLink){readyLink.hidden=true;readyLink.href='#';}if(open)setModal(poModal,true);loading.hidden=false;content.hidden=true;clearError();try{const data=await fetchJson(url,{cache:'no-store'});if(historyReadOnly&&data.po){data.po.can_edit=false;data.po.can_send=false;data.po.can_dispatch=false;data.po.can_cancel=false;if(data.po.supplier_review){data.po.supplier_review.can_record=false;data.po.supplier_review.can_correct=false;}}fillPo(data.po);content.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(content,data.workflow);updatePoListRow(data.po);const editControls=document.getElementById('poEditControls');if(editControls)editControls.hidden=true; /* All quantity revisions use the per-line Purchase Orders action. */content.hidden=false;currentDetailsUrl=url;}catch(e){showError(e.message);}finally{loading.hidden=true;}}
  document.addEventListener('click',event=>{const b=event.target.closest('.po-details-trigger');if(!b)return;event.preventDefault();historyReadOnly=b.dataset.historyReadOnly==='1';currentUpdateUrl=b.dataset.updateUrl;currentDispatchUrl=b.dataset.dispatchUrl;loadPo(b.dataset.detailsUrl);});const autoOpenPoId=new URLSearchParams(window.location.search).get('open');if(autoOpenPoId){const row=document.querySelector(`[data-po-row="${CSS.escape(autoOpenPoId)}"] .po-details-trigger`);if(row&&!(openOrdersMode&&row.closest('[data-factory-progress="1"]')))setTimeout(()=>row.click(),80);}
  document.addEventListener('apex:procurement-confirm-line',async event=>{
    const value=event.detail||{};if(!value.url||!value.lineId)return;
    const target=new URL(value.url,location.href);if(target.origin!==location.origin)return;
    historyReadOnly=false;await loadPo(target.href);
    if(String(current?.id_exact??current?.id)===value.poId)selectSupplierLine(value.lineId);
  });
  sendBtn?.addEventListener('click',()=>{clearError();if(!current?.email_url){showError('PO Email page is unavailable.');return;}if(window.ApexPoEmailDialog){window.ApexPoEmailDialog.open(current.email_url);}else{window.location.href=current.email_url;}});
  savePo?.addEventListener('click',async()=>{clearError();try{const data=await fetchJson(currentUpdateUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ordered_qty:current.line_count===1?ordered.value:current.progress.original_ordered,supplier_email:supplier.value,edit_reason:document.getElementById('modalPoEditReason').value})});closePo();successReload(data.message);}catch(e){showError(e.message);}});
  toggleDispatch?.addEventListener('click',()=>{dispatchBox.hidden=!dispatchBox.hidden;if(!dispatchBox.hidden)resetDispatchWizard();});document.getElementById('cancelAddDispatch')?.addEventListener('click',()=>{dispatchBox.hidden=true;dispatchSelected=new Map();dispatchBatchDrafts=new Map();dispatchMessage();});
  createDispatch?.addEventListener('click',async()=>{clearError();const qtyError=validateDispatchQuantities();if(qtyError){dispatchMessage(qtyError,true);setDispatchStep(2);return;}const mode=document.getElementById('newDispatchMode').value,date=document.getElementById('newDispatchDate').value,eta=document.getElementById('newDispatchEta').value,bl=document.getElementById('newDispatchBl').value.trim(),container=document.getElementById('newDispatchContainer').value.trim();if(!mode||!date||!eta){dispatchMessage('Transport Mode, Dispatch Date and ETA are required.',true);setDispatchStep(3);return;}if(!bl){dispatchMessage('BL No is required.',true);setDispatchStep(3);return;}if(eta<date){dispatchMessage('ETA cannot be earlier than Dispatch Date.',true);setDispatchStep(3);return;}const payload={lines:dispatchSelectionRows().map(line=>({purchase_order_line_id:line.id,dispatched_qty:quantityValue(line.id),batches:dispatchCloneBatches(dispatchBatchDrafts.get(Number(line.id))||[])})),transport_mode:mode,dispatch_date:date,expected_arrival_date:eta,bl_number:bl,container_number:container};createDispatch.disabled=true;const original=createDispatch.textContent;createDispatch.textContent='Confirming…';try{const data=await fetchJson(currentDispatchUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});dispatchBox.hidden=true;dispatchSelected=new Map();dispatchBatchDrafts=new Map();await loadPo(currentDetailsUrl,{open:false});toast(data.message);}catch(e){dispatchMessage(e.message||'Unable to create Dispatch.',true);}finally{createDispatch.disabled=false;createDispatch.textContent=original;}});
  document.getElementById('applyDirectCancellation')?.addEventListener('click',async()=>{clearError();const line=selectedDirectLine();if(!line){showError('Select a Product line to cancel.');return;}try{const data=await fetchJson(current.direct_cancel_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({purchase_order_line_id:line.id,cancellation_type:directType.value,cancellation_qty:document.getElementById('directCancelQty').value,remarks:document.getElementById('directCancelRemarks').value})});if(data.po){fillPo(data.po);content.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(content,data.workflow);updatePoListRow(data.po);}toast(data.message);}catch(e){showError(e.message);}});

  // Dedicated nested Dispatch / Shipment modal.
  const dModal=document.getElementById('dispatchDetailsModal'),dLoading=document.getElementById('dispatchModalLoading'),dContent=document.getElementById('dispatchModalContent'),dError=document.getElementById('dispatchModalError'),dEnable=document.getElementById('enableDispatchEdit'),dBadge=document.getElementById('dispatchEditBadge'),dSave=document.getElementById('saveDispatchChanges'),dCancel=document.getElementById('cancelDispatchEdit'),dReasonSection=document.getElementById('dispatchEditReasonSection');
  let dCurrent=null,currentDispatchDetailsUrl='';
  const dShowError=m=>{dError.textContent=m;dError.hidden=false;}; const dClear=()=>{dError.hidden=true;dError.textContent='';};
  const closeDispatch=()=>{setModal(dModal,false);dContent.hidden=true;dLoading.hidden=true;dClear();dCurrent=null;}; dModal?.querySelectorAll('[data-dispatch-modal-close]').forEach(b=>b.addEventListener('click',closeDispatch));
  const setDispatchEdit=on=>{const editing=Boolean(on&&dCurrent?.can_edit);if(dEnable)dEnable.checked=editing;const qty=document.getElementById('dispatchEditQty');if(qty)qty.readOnly=!(editing&&dCurrent?.quantity_editable);const bl=document.getElementById('dispatchBlNumber'),container=document.getElementById('dispatchContainerNumber');if(bl)bl.readOnly=!editing;if(container)container.readOnly=!editing;document.getElementById('dispatchEditMode').disabled=true;document.getElementById('dispatchEditDate').readOnly=true;document.getElementById('dispatchEditEta').readOnly=true;if(dBadge)dBadge.hidden=!editing;if(dSave)dSave.hidden=!editing;if(dCancel)dCancel.hidden=!editing;if(dReasonSection)dReasonSection.hidden=!editing;}; dEnable?.addEventListener('change',()=>setDispatchEdit(dEnable.checked));dCancel?.addEventListener('click',closeDispatch);
  function fillDispatch(d){dCurrent=d;setText('dispatchModalRef',d.dispatch_ref);setText('dispatchPoRef',(d.po_refs||[]).join(' · ')||d.po_ref||'—');setText('dispatchShipmentRef',d.shipment_ref);setText('dispatchProductCount',d.product_count||1);setText('dispatchTotalQty',money(d.quantity));setText('dispatchShipmentStatus',d.status_label);const list=document.getElementById('dispatchItemsList');if(list)list.innerHTML=(d.lines||[]).map((line,i)=>openOrdersMode?`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><span>Quantity <b>${money(line.effective_qty)}</b></span><span>This Dispatch <b>${money(line.quantity)}</b></span></div>`:`<div class="dispatch-detail-line"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small>${line.po_ref?`<span class="mono">${escapeHtml(line.po_ref)}</span> · `:''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div><span>Ordered <b>${money(line.ordered_qty)}</b></span><span>Approved <b>${money(line.supplier_approved_qty)}</b></span><span>Dispatched <b>${money(line.quantity)}</b></span></div>`).join('');const qty=document.getElementById('dispatchEditQty');if(qty)qty.value=d.quantity;const bl=document.getElementById('dispatchBlNumber'),container=document.getElementById('dispatchContainerNumber');if(bl)bl.value=d.bl_number||'';if(container)container.value=d.container_number||'';const qtyWrap=document.getElementById('dispatchEditQtyWrap'),multiNote=document.getElementById('dispatchMultiEditNote');if(qtyWrap)qtyWrap.hidden=!d.quantity_editable;if(multiNote)multiNote.hidden=Boolean(d.quantity_editable);document.getElementById('dispatchEditMode').value=d.transport_mode;document.getElementById('dispatchEditDate').value=d.dispatch_date;document.getElementById('dispatchEditEta').value=d.eta;document.getElementById('dispatchEditReason').value='';setText('dispatchActualDispatchDate',d.dispatch_date);setText('dispatchEtdText',d.etd_display || (d.etd ? dateOnly(d.etd) : '—'));setText('dispatchEtaText',d.eta);setText('dispatchPortArrival',d.actual_port_arrival_date||'—');setText('dispatchClearedPort',d.cleared_from_port_date||'—');setText('dispatchWarehouseArrival',d.actual_warehouse_arrival_date||'—');document.getElementById('dispatchTimeline').innerHTML=timelineHtml(d.steps||[]);renderActivities(d.activities);setDispatchEdit(false);}
  async function openDispatch(url){currentDispatchDetailsUrl=url;setModal(dModal,true);dLoading.hidden=false;dContent.hidden=true;dClear();try{const data=await fetchJson(url);if(historyReadOnly&&data.dispatch)data.dispatch.can_edit=false;fillDispatch(data.dispatch);dContent.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(dContent,data.workflow);const editBar=dEnable?.closest('.modal-mode-bar');if(editBar)editBar.hidden=historyReadOnly||!data.dispatch?.quantity_editable;dContent.hidden=false;}catch(e){dShowError(e.message);}finally{dLoading.hidden=true;}}
  dSave?.addEventListener('click',async()=>{dClear();try{const data=await fetchJson(dCurrent.update_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({dispatched_qty:dCurrent.quantity_editable?document.getElementById('dispatchEditQty').value:'',transport_mode:document.getElementById('dispatchEditMode').value,dispatch_date:document.getElementById('dispatchEditDate').value,expected_arrival_date:document.getElementById('dispatchEditEta').value,bl_number:document.getElementById('dispatchBlNumber').value.trim(),container_number:document.getElementById('dispatchContainerNumber').value.trim(),edit_reason:document.getElementById('dispatchEditReason').value})});closeDispatch();await loadPo(currentDetailsUrl,{open:false});toast(data.message);}catch(e){dShowError(e.message);}});
})();


// Shipment amendments retain their stage protection. Batch correction separately
// versions the outstanding manifest until physical Warehouse Receipt.
(() => {
  const modal=document.getElementById('shipmentDetailsModal');if(!modal)return;
  const {fetchJson,setModal,escapeHtml,timelineHtml,successReload,setText,toast,openShipmentStatusConfirm,statusLabel,openShipmentBatchEditor,money:formatQty}=window.erpPhase4;
  const loading=document.getElementById('shipmentModalLoading'),content=document.getElementById('shipmentModalContent'),error=document.getElementById('shipmentModalError'),enable=document.getElementById('enableShipmentEdit'),badge=document.getElementById('shipmentEditBadge'),save=document.getElementById('saveShipmentChanges'),cancel=document.getElementById('cancelShipmentEdit'),reasonSection=document.getElementById('shipmentEditReasonSection');
  const mode=document.getElementById('shipmentMode'),dispatchDate=document.getElementById('shipmentDispatchDate'),eta=document.getElementById('shipmentEta'),batchActions=document.getElementById('shipmentBatchLineActions'),blNumber=document.getElementById('shipmentBlNumber'),containerNumber=document.getElementById('shipmentContainerNumber'),status=document.getElementById('shipmentStatus'),portWrap=document.getElementById('shipmentPortArrivalWrap'),port=document.getElementById('shipmentPortArrivalDate'),clearedWrap=document.getElementById('shipmentClearedPortWrap'),cleared=document.getElementById('shipmentClearedPortDate'),warehouseWrap=document.getElementById('shipmentWarehouseArrivalWrap'),warehouse=document.getElementById('shipmentWarehouseArrivalDate'),statusAction=document.getElementById('shipmentStatusAction');
  let current=null,updateUrl='',detailsUrl='',shipmentBatchDrafts=new Map();
  const etaModal=document.getElementById('shipmentEtaUpdateModal');
  const etaOpen=document.getElementById('shipmentOpenEtaUpdate');
  const etaOld=document.getElementById('shipmentEtaOld'),etaNew=document.getElementById('shipmentEtaNew'),etaRemarks=document.getElementById('shipmentEtaRemarks');
  const etaError=document.getElementById('shipmentEtaUpdateError'),etaSubmit=document.getElementById('shipmentEtaUpdateSubmit');
  const notifyShipmentSaved=(shipment,message,previousId)=>{
    const id=String(detailsUrl.match(/\/shipments\/(\d+)\/details(?:[?#]|$)/)?.[1]??shipment?.id_exact??shipment?.id??previousId??'');
    if(shipment){
      fill(shipment);
      const row=document.querySelector(`tr[data-shipment-row="${CSS.escape(id)}"]`);
      if(row){
        const table=row.closest('table'),cells=new Map([...table.tHead.rows[0].cells].map(header=>[header.dataset.layoutColumn,row.cells[header.cellIndex]]));
        const put=(key,selector,value)=>{const node=cells.get(key)?.querySelector(selector);if(node){node.textContent=value;node.title=value;}};
        const day=value=>String(value||'').replace(/^(\d{4})-(\d{2})-(\d{2})$/,'$3-$2-$1')||'—';
        put('bl_no','.cell-primary',shipment.bl_number||'Not Recorded');
        put('transport','.category-chip',shipment.transport_mode==='AIR'?'Air':'Sea');
        put('eta','.cell-primary',day(shipment.expected_arrival_date));
        put('eta','.cell-secondary','Dispatched '+day(shipment.dispatch_date));
        put('products','.cell-secondary',formatQty(shipment.shipped_qty)+' qty');
      }
    }
    toast(message||'Shipment details saved.');
    document.dispatchEvent(new CustomEvent('apex:shipment-saved',{detail:{shipment_id:id,po_ids:[...new Set((shipment?.lines||[]).map(line=>String(line.purchase_order_id||line.po_id||'')).filter(Boolean))]}}));
  };
  const closeEta=()=>setModal(etaModal,false);
  etaModal?.querySelectorAll('[data-eta-modal-close]').forEach(button=>button.addEventListener('click',closeEta));
  etaOpen?.addEventListener('click',()=>{
    if(!current?.can_edit_eta)return;
    etaOld.value=current.expected_arrival_date||'';
    etaNew.value=current.expected_arrival_date||'';
    etaNew.min=current.dispatch_date||'';
    etaRemarks.value='';etaError.hidden=true;
    setModal(etaModal,true);etaNew.focus();
  });
  etaSubmit?.addEventListener('click',async()=>{
    etaError.hidden=true;
    if(!etaNew.value){etaError.textContent='New ETA is required.';etaError.hidden=false;return;}
    if(!etaRemarks.value.trim()){etaError.textContent='ETA Update Remarks are required.';etaError.hidden=false;return;}
    if(etaNew.value===etaOld.value){etaError.textContent='Choose a different ETA date.';etaError.hidden=false;return;}
    etaSubmit.disabled=true;
    try{
      const result=await fetchJson(updateUrl.replace(/\/update$/, '/eta'),{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({old_eta:etaOld.value,new_eta:etaNew.value,remarks:etaRemarks.value.trim()})
      });
      const previousId=current?.id_exact??current?.id;
      closeEta();
      if(!result.shipment)await loadDetails();
      notifyShipmentSaved(result.shipment||(content.hidden?null:current),result.message,previousId);
    }catch(e){etaError.textContent=e.message||'Unable to update ETA.';etaError.hidden=false;}
    finally{etaSubmit.disabled=false;}
  });
  const showError=m=>{error.textContent=m;error.hidden=false;};const close=()=>{setModal(modal,false);content.hidden=true;loading.hidden=true;error.hidden=true;current=null;};
  modal.querySelectorAll('[data-shipment-modal-close]').forEach(b=>b.addEventListener('click',close));
  const cloneBatches=(rows=[])=>rows.map(row=>({...(row.id?{id:String(row.id)}:{}),batch_number:String(row.batch_number||''),mfg_date:String(row.mfg_date||''),exp_date:String(row.exp_date||''),qty:String(row.qty||'')}));
  const batchSummary=(rows=[])=>rows.length?`${rows.length} Batch${rows.length===1?'':'es'} · ${formatQty(rows.reduce((sum,row)=>sum+Number(row.qty||0),0))} pcs`:'No Batches';
  function openLineBatches(line, editable){
    const rows=shipmentBatchDrafts.get(Number(line.id))||cloneBatches(line.batches||[]);
    const qtyInput=document.querySelector(`[data-shipment-line-editor][data-line-id="${line.id}"] [data-shipment-line-qty]`);
    const quantityAmendment=editable&&enable?.checked&&Number(qtyInput?.value)!==Number(line.shipped_qty);
    if(!quantityAmendment&&line.batch_correction&&window.ApexShipmentBatches){
      window.ApexShipmentBatches.open(current,line,(fresh,lineId)=>{
        const changed=fresh.lines.find(row=>String(row.id)===String(lineId));
        if(!changed||!current)return;
        current={...current,manifest_version:fresh.manifest_version,activities:fresh.activities,can_correct_batches:fresh.can_correct_batches,
          lines:current.lines.map(row=>String(row.id)===String(lineId)?{...row,batches:changed.batches,batch_correction:changed.batch_correction}:row)};
        shipmentBatchDrafts.set(Number(lineId),cloneBatches(changed.batches));
        renderBatchActions(current);renderActivities(fresh.activities);
        modal.dispatchEvent(new CustomEvent('apex:shipment-details',{bubbles:true,detail:current}));
      });return;
    }
    openShipmentBatchEditor({title:editable?(rows.length?'Edit Batch Details':'Add Batch Details'):'View Batch Details',itemName:line.item_name,shipmentQty:Number(qtyInput?.value||line.shipped_qty||0),batches:rows,editable,onSave:(next)=>{shipmentBatchDrafts.set(Number(line.id),cloneBatches(next));if(current)renderBatchActions(current);}});
  }
  function renderBatchActions(s){
    if(!batchActions)return;
    const lines=s.lines||[];
    if(!lines.length){batchActions.innerHTML='<span class="cell-secondary">No Shipment Products</span>';return;}
    batchActions.innerHTML=lines.map(line=>{const rows=shipmentBatchDrafts.get(Number(line.id))||cloneBatches(line.batches||[]);return `<div class="shipment-batch-line-action" id="shipment-batch-action-${line.id}" data-shipment-batch-line="${line.id}"><div><strong>${escapeHtml(line.item_name||line.item_code||'Shipment Item')}</strong><small>${escapeHtml(batchSummary(rows))}</small></div><button id="shipment-batch-view-${line.id}" class="btn btn-secondary btn-small" type="button" data-shipment-detail-batch-action>View Batch Details</button></div>`;}).join('');
    batchActions.querySelectorAll('[data-shipment-batch-line]').forEach(row=>{const line=lines.find(item=>String(item.id)===row.dataset.shipmentBatchLine);row.querySelector('[data-shipment-detail-batch-action]')?.addEventListener('click',()=>{if(line)openLineBatches(line,Boolean(s.can_edit_qty_batches&&enable?.checked));});});
  }
  function renderShipmentLines(s){
    const items=document.getElementById('shipmentItemsList');if(!items)return;
    (s.lines||[]).forEach(line=>{if(!shipmentBatchDrafts.has(Number(line.id)))shipmentBatchDrafts.set(Number(line.id),cloneBatches(line.batches||[]));});
    items.innerHTML=(s.lines||[]).map((line,i)=>`<article class="shipment-product-editor shipment-product-compact shipment-product-simple" data-shipment-line-editor data-line-id="${line.id}"><div class="shipment-product-editor-head"><span class="po-line-number">${i+1}</span><div><strong>${escapeHtml(line.item_name)}</strong><small><span class="mono">${escapeHtml(line.po_ref||'')}</span>${line.po_ref?' · ':''}<span class="mono">${escapeHtml(line.item_code)}</span>${line.nupco_code?` · NUPCO ${escapeHtml(line.nupco_code)}`:''}</small></div></div><label class="form-field shipment-line-qty-field shipment-line-qty-simple"><span>Shipment Quantity</span><input class="shipment-line-editable" data-shipment-line-qty type="text" inputmode="numeric" pattern="[0-9]+" value="${escapeHtml(line.shipped_qty||'')}" readonly></label></article>`).join('');
    renderBatchActions(s);
  }
  const setEdit=on=>{const editing=Boolean(on&&current?.can_edit);if(enable)enable.checked=editing;mode.disabled=!editing;dispatchDate.readOnly=!editing;eta.readOnly=!editing;if(blNumber)blNumber.readOnly=!editing;if(containerNumber)containerNumber.readOnly=!editing;status.disabled=true;port.readOnly=true;if(cleared)cleared.readOnly=true;warehouse.readOnly=true;modal.querySelectorAll('[data-shipment-line-editor]').forEach(editor=>{const lineEditing=editing&&current?.can_edit_qty_batches;const qtyInput=editor.querySelector('[data-shipment-line-qty]');if(qtyInput)qtyInput.readOnly=!lineEditing;});if(current)renderBatchActions(current);if(badge)badge.hidden=!editing;if(etaOpen)etaOpen.hidden=true;if(save)save.hidden=!editing;if(cancel)cancel.hidden=!editing;if(reasonSection)reasonSection.hidden=!editing;};
  enable?.addEventListener('change',()=>setEdit(enable.checked));cancel?.addEventListener('click',()=>{if(current)fill(current);});
  function renderActivities(rows){const box=document.getElementById('shipmentActivityList');box.innerHTML='';(rows||[]).forEach(a=>{const el=document.createElement('div');el.className='timeline-entry';el.id=`shipment-activity-${a.id||a.activity_ref}`;el.innerHTML=`<div class="timeline-dot"></div><div><div class="timeline-head"><strong>${escapeHtml(a.type)}</strong><span class="mono">${escapeHtml(a.activity_ref)}</span></div>${a.reason?`<p>${escapeHtml(a.reason)}</p>`:''}<small>${escapeHtml(a.created_at)} · ${escapeHtml(a.performed_by)}</small>${window.ApexShipmentBatches?.historyHtml(a.batch_correction)||''}</div>`;box.append(el);});if(!rows?.length)box.innerHTML='<div class="stock-empty-note">No Shipment activity yet.</div>';}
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
  function renderStatusAction(s){statusAction.hidden=true;statusAction.innerHTML='';if(!s.can_edit||['ARRIVED_AT_WAREHOUSE','RECEIVED_IN_WAREHOUSE'].includes(s.status))return;let next,label,dateLabel='',dateKey='',dateMin='';if(s.status==='DISPATCHED'){next='IN_TRANSIT';label='Mark as In Transit';}else if(s.status==='IN_TRANSIT'){next='ARRIVED_AT_PORT';label='Mark as Arrived at Port';dateLabel='Port Arrival Date *';dateKey='actual_port_arrival_date';dateMin=s.dispatch_date;}else if(s.status==='ARRIVED_AT_PORT'){next='CLEARED_FROM_PORT';label='Clear from Port';dateLabel='Cleared from Port Date *';dateKey='cleared_from_port_date';dateMin=s.actual_port_arrival_date||s.dispatch_date;}else return;statusAction.hidden=false;statusAction.innerHTML=`<h3>${escapeHtml(label)}</h3><p class="muted-text">${next==='CLEARED_FROM_PORT'?'If Batch Details are already entered, their total must match each Shipment Product Quantity. Batch capture may otherwise be completed in Warehouse Receiving.':'Normal Shipment progression requires confirmation only. No reason is required.'}</p><button class="btn btn-row-action" type="button" id="shipmentApplyNextStatus">${escapeHtml(label)}</button>`;statusAction.querySelector('#shipmentApplyNextStatus').addEventListener('click',()=>openShipmentStatusConfirm({title:label,poRef:(s.po_refs||[]).join(' · ')||s.po_ref,dispatchRef:s.dispatch_ref,shipmentRef:s.shipment_ref,currentLabel:s.status_label,newLabel:statusLabel(next),dateLabel,dateMin,showSfda:next==='CLEARED_FROM_PORT',submit:async(dateValue,sfdaValue)=>{const payload={status:next};if(dateKey)payload[dateKey]=dateValue;if(next==='CLEARED_FROM_PORT'&&sfdaValue)payload.sfda_status=sfdaValue;const data=await fetchJson(s.status_url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});if(data.persisted_status!==next)throw new Error(`Shipment save verification failed. Expected ${statusLabel(next)} but server confirmed ${statusLabel(data.persisted_status||'')}.`);if(data.shipment)fill(data.shipment);else fill({...s,status:data.persisted_status,status_label:statusLabel(data.persisted_status)});toast(data.activity_ref?`${data.message} Activity ${data.activity_ref}.`:data.message);}}));}
  function fill(s){current=s;modal.dispatchEvent(new CustomEvent('apex:shipment-details',{bubbles:true,detail:s}));shipmentBatchDrafts=new Map();setText('modalShipmentRef',s.shipment_ref);const commentsControl=document.getElementById('shipmentCommentsOpen');if(commentsControl){commentsControl.dataset.commentsUrl=s.comments_url||'';commentsControl.dataset.canEdit=String(Boolean(s.can_comment));}setText('shipmentPoRef',(s.po_refs||[]).join(' · ')||s.po_ref||'—');setText('shipmentDispatchRef',s.dispatch_ref);setText('shipmentSupplier',s.supplier||'—');setText('shipmentBlSummary',s.bl_number||'Not Recorded');setText('shipmentContainerSummary',s.container_number||'—');setText('shipmentProductCount',s.product_count||1);setText('shipmentTotalQty',formatQty(s.shipped_qty));renderShipmentLines(s);document.getElementById('shipmentQty').value=formatQty(s.shipped_qty);mode.value=s.transport_mode;dispatchDate.value=s.dispatch_date;eta.value=s.expected_arrival_date;if(blNumber)blNumber.value=s.bl_number||'';if(containerNumber)containerNumber.value=s.container_number||'';status.innerHTML='';status.add(new Option(s.status_label,s.status));status.value=s.status;port.value=s.actual_port_arrival_date||'';if(cleared)cleared.value=s.cleared_from_port_date||'';warehouse.value=s.actual_warehouse_arrival_date||'';portWrap.hidden=!s.actual_port_arrival_date;if(clearedWrap)clearedWrap.hidden=!s.cleared_from_port_date;warehouseWrap.hidden=!s.actual_warehouse_arrival_date;if(document.getElementById('shipmentEditReason'))document.getElementById('shipmentEditReason').value='';document.getElementById('shipmentHorizontalTimeline').innerHTML=timelineHtml(s.steps||localSteps(s));const next=document.getElementById('shipmentNextProcess');next.hidden=!['CLEARED_FROM_PORT','ARRIVED_AT_WAREHOUSE'].includes(s.status);renderActivities(s.activities);renderStatusAction(s);setEdit(false);}
  async function loadDetails(){const deleteButton=document.getElementById('shipmentDeleteDispatch');if(deleteButton)deleteButton.hidden=true;loading.hidden=false;content.hidden=true;error.hidden=true;try{const data=await fetchJson(detailsUrl);try{fill(data.shipment);content.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(content,data.workflow);content.hidden=false;}catch(renderError){console.error('Shipment Details render failed',renderError);showError('Shipment details could not be displayed. Please refresh and try again.');}}catch(e){showError(e?.message||'Unable to load Shipment details. Please try again.');}finally{loading.hidden=true;}}
  async function open(button){updateUrl=button.dataset.updateUrl;detailsUrl=button.dataset.detailsUrl;setModal(modal,true);await loadDetails();}
  document.addEventListener('click',event=>{const b=event.target.closest('.shipment-details-trigger');if(b){event.preventDefault();open(b);}});
  const collectLines=()=>[...modal.querySelectorAll('[data-shipment-line-editor]')].map(editor=>({shipment_line_id:Number(editor.dataset.lineId),shipped_qty:editor.querySelector('[data-shipment-line-qty]').value.trim(),batches:cloneBatches(shipmentBatchDrafts.get(Number(editor.dataset.lineId))||[])}));
  save?.addEventListener('click',async()=>{error.hidden=true;save.disabled=true;try{const data=await fetchJson(updateUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({transport_mode:mode.value,dispatch_date:dispatchDate.value,expected_arrival_date:eta.value,old_etd:current.dispatch_date,old_eta:current.expected_arrival_date,bl_number:blNumber?blNumber.value.trim():'',container_number:containerNumber?containerNumber.value.trim():'',edit_reason:document.getElementById('shipmentEditReason').value,manifest_version:current.manifest_version,lines:collectLines()})});const previousId=current?.id_exact??current?.id;if(!data.shipment)await loadDetails();notifyShipmentSaved(data.shipment||(content.hidden?null:current),data.message,previousId);}catch(e){showError(e.message);}finally{save.disabled=false;}});
  const openId=new URLSearchParams(window.location.search).get('open');if(openId){const row=document.querySelector(`[data-shipment-row="${CSS.escape(openId)}"] .shipment-details-trigger`);if(row)setTimeout(()=>open(row),100);}
})();



// Shipment Comments: separate compact modal, preserves unsaved Shipment View edits.
(() => {
  const primary=document.getElementById('shipmentDetailsModal'), modal=document.getElementById('shipmentCommentsModal');
  const openButton=document.getElementById('shipmentCommentsOpen');
  if(!primary||!modal||!openButton||!window.erpPhase4)return;
  const {fetchJson,setModal,escapeHtml,toast}=window.erpPhase4;
  const list=document.getElementById('shipmentCommentsList'),loader=document.getElementById('shipmentCommentsLoading');
  const error=document.getElementById('shipmentCommentsError'),form=document.getElementById('shipmentCommentsForm');
  const textarea=document.getElementById('shipmentCommentsText'),reason=document.getElementById('shipmentCommentsReason'),password=document.getElementById('shipmentCommentsPassword');
  const reasonWrap=document.getElementById('shipmentCommentsReasonWrap'),passwordWrap=document.getElementById('shipmentCommentsPasswordWrap');
  const add=document.getElementById('shipmentCommentsNew'),submit=document.getElementById('shipmentCommentsSubmit');
  const prev=document.getElementById('shipmentCommentsPrev'),next=document.getElementById('shipmentCommentsNext');
  const pager=document.getElementById('shipmentCommentsPagination');
  let base='',currentId='',page=1,currentRow=null,mode='new',canEdit=false,lastFocus=null,loading=false;
  const showError=msg=>{error.textContent=msg;error.hidden=false};
  const clearError=()=>{error.textContent='';error.hidden=true};
  const closeEditor=()=>{form.hidden=true;currentRow=null;textarea.value='';reason.value='';password.value=''};
  const close=()=>{setModal(modal,false);closeEditor();clearError();if(lastFocus&&lastFocus.isConnected)lastFocus.focus()};
  modal.querySelectorAll('[data-comments-close]').forEach(x=>x.addEventListener('click',close));
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&modal.classList.contains('open')){event.stopPropagation();close()}});
  function editMode(action,row=null){
    clearError();mode=action;currentRow=row;form.hidden=false;
    reasonWrap.hidden=(action==='new');passwordWrap.hidden=(action!=='remove');
    textarea.value=row?.text||'';textarea.readOnly=(action==='remove');
    document.getElementById('shipmentCommentsFormTitle').textContent=action==='new'?'New Comment':action==='edit'?'Edit Comment':'Remove Comment';
    document.getElementById('shipmentCommentsEditorHint').textContent=action==='new'?'Date is assigned automatically when saved.':action==='edit'?'Original comment date remains unchanged. Enter a correction reason.':'Remove this comment from the active list? History is preserved. Enter a reason and your password to confirm.';
    submit.textContent=action==='remove'?'Remove Comment':action==='new'?'Save Comment':'Save Changes';
    textarea.focus();
  }
  function renderRow(row){
    const node=document.createElement('div');node.className='shipment-comment-row';
    node.innerHTML=`<div class="shipment-comment-date">${escapeHtml(row.date)}</div><div class="shipment-comment-main"><div class="shipment-comment-meta">${escapeHtml(row.author)}${row.edited?' · Edited':''}</div><p>${escapeHtml(row.text)}</p>${row.can_manage?'<div class="shipment-comment-controls"><button type="button" class="btn btn-ghost btn-small" data-comment-edit>Edit</button><button type="button" class="btn btn-ghost btn-small" data-comment-remove>Remove</button></div>':''}</div>`;
    node.querySelector('[data-comment-edit]')?.addEventListener('click',()=>editMode('edit',row));
    node.querySelector('[data-comment-remove]')?.addEventListener('click',()=>editMode('remove',row));
    return node;
  }
  async function refresh(){
    if(loading)return;loading=true;loader.hidden=false;clearError();
    try{
      const data=await fetchJson(`${base}?page=${page}`);list.replaceChildren();
      (data.comments||[]).forEach(c=>list.append(renderRow(c)));
      if(!data.comments?.length){const blank=document.createElement('div');blank.className='stock-empty-note';blank.textContent='No comments for this Shipment.';list.append(blank)}
      document.getElementById('shipmentCommentsCount').textContent=`${data.count} comment${data.count===1?'':'s'}`;
      pager.hidden=!(page>1||data.has_more);prev.disabled=page<=1;next.disabled=!data.has_more;
      page=Number(data.page||1);document.getElementById('shipmentCommentsPage').textContent=`Page ${page}`;
      window.ApexPagination.enhance(pager,{page,pages:data.pages,total:data.count,recordLabel:'comments',onPageChange:target=>{if(!loading){page=target;refresh();}}});
    }catch(e){showError(e.message||'Unable to load comments.')}
    finally{loading=false;loader.hidden=true}
  }
  openButton.addEventListener('click',async()=>{
    const ref=document.getElementById('modalShipmentRef')?.textContent||'—';
    const currentRow=primary.querySelector('[data-comments-endpoint]');
    base=openButton.dataset.commentsUrl||currentRow?.dataset.commentsEndpoint||'';
    if(!base)return;currentId=ref;page=1;canEdit=openButton.dataset.canEdit==='true';
    document.getElementById('shipmentCommentsRef').textContent=ref;
    add.hidden=!canEdit;closeEditor();lastFocus=document.activeElement;setModal(modal,true);
    modal.querySelector('[data-comments-close]')?.focus();await refresh();
  });
  add.addEventListener('click',()=>editMode('new'));
  document.getElementById('shipmentCommentsCancel').addEventListener('click',closeEditor);
  prev.addEventListener('click',()=>{if(page>1){page--;refresh()}});
  next.addEventListener('click',()=>{page++;refresh()});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(!canEdit||submit.disabled)return;clearError();
    if(mode!=='remove'&&!textarea.value.trim()){showError('Comment is required.');return}
    if(mode!=='new'&&!reason.value.trim()){showError('Correction/removal reason is required.');return}
    if(mode==='remove'&&!password.value){showError('Enter your current password to remove a comment.');return}
    const path=mode==='new'?base:`${base}/${currentRow.id}/${mode==='edit'?'edit':'remove'}`;
    const payload=mode==='new'?{comment:textarea.value}:
      {comment:textarea.value,reason:reason.value,password:password.value,version:currentRow.version};
    submit.disabled=true;
    try{const data=await fetchJson(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      closeEditor();page=1;await refresh();toast(data.message||'Saved.');}
    catch(e){showError(e.message||'Unable to save comment.')}
    finally{submit.disabled=false}
  });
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
