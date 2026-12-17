(() => {
  'use strict';
  const cfg=window.OPS_MULTI_BOOKING_CONFIG||{};
  const DRAFT_KEY='erpOpsBookingAddDraftV2';
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const errorBox=document.getElementById('opsBookingMultiError');
  const step1=document.getElementById('opsBookingStep1');
  const poSearch=document.getElementById('opsBookingMultiPoSearch');
  const poSearchButton=document.getElementById('opsBookingMultiPoSearchButton');
  const changePoButton=document.getElementById('opsBookingMultiChangePo');
  const poResults=document.getElementById('opsBookingMultiPoResults');
  const poLoaded=document.getElementById('opsBookingPoLoaded');
  const poChangeConfirm=document.getElementById('opsBookingPoChangeConfirm');
  const poChangeCancel=document.getElementById('opsBookingPoChangeCancel');
  const poChangeConfirmButton=document.getElementById('opsBookingPoChangeConfirmButton');
  const linesSection=document.getElementById('opsBookingMultiLinesSection');
  const infoSection=document.getElementById('opsBookingMultiInfoSection');
  const lineBody=document.getElementById('opsBookingMultiLineBody');
  const emptyState=document.getElementById('opsBookingMultiLinesEmpty');
  const selectAll=document.getElementById('opsBookingSelectAll');
  const selectionSummary=document.getElementById('opsBookingSelectionSummary');
  const remarks=document.getElementById('opsBookingMultiRemarks');
  const saveButtons=[...document.querySelectorAll('[data-booking-multi-save]')];
  const backLinks=[...document.querySelectorAll('[data-booking-back]')];
  const allocations=new Map();
  let selectedPo='';
  let dirty=false;
  let saving=false;
  let restoring=false;
  let internalAllocationNavigation=false;
  let currentStep=1;

  document.body.classList.add('operations-entry-page');
  const esc=(value)=>String(value??'').replace(/[&<>"']/g,(ch)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const fmt=(value)=>Number(value||0).toLocaleString('en-US');
  const markDirty=()=>{if(!saving&&!restoring)dirty=true;};
  const showError=(message='')=>{if(!errorBox)return;errorBox.textContent=message;errorBox.hidden=!message;if(message)errorBox.scrollIntoView({block:'nearest'});};
  const hide=(node)=>{if(node){node.hidden=true;node.replaceChildren();}};
  const api=async(url,options={})=>{const headers={...(options.headers||{}),Accept:'application/json'};if((options.method||'GET').toUpperCase()!=='GET'&&csrf)headers['X-CSRFToken']=csrf;const response=await fetch(url,{...options,headers,credentials:'same-origin'});const text=await response.text();let data={};try{data=text?JSON.parse(text):{};}catch(_){data={};}if(!response.ok||data.ok===false)throw new Error(data.error||data.message||`Request failed (HTTP ${response.status}).`);return data;};
  const rows=()=>[...lineBody.querySelectorAll('[data-booking-line-row]')];
  const selectedRows=()=>rows().filter((row)=>row.querySelector('[data-book-select]')?.checked);
  const rowId=(row)=>Number(row.dataset.operationsEntryId||0);
  const validQty=(row)=>{const raw=String(row.querySelector('[data-book-qty]')?.value||'').trim();const n=/^\d+$/.test(raw)?Number(raw):0;return n>0&&n<=Number(row.dataset.remaining||0)?n:0;};

  const allocationSummary=(row)=>{
    const box=row.querySelector('[data-book-allocate]');
    const note=row.querySelector('[data-book-allocate-note]');
    if(!box)return;
    const qty=validQty(row);const enabled=Boolean(row.querySelector('[data-book-select]')?.checked&&qty);
    box.disabled=!enabled;
    const allocation=allocations.get(rowId(row));
    if(allocation&&Number(allocation.target_qty)===qty){
      box.textContent='Allocated ✓';box.classList.add('btn-success-soft');
      const replacement=allocation.fulfillment_mode==='REPLACEMENT';
      note.textContent=replacement?`Replacement · ${allocation.replacement_item_name||'Item'} · ${fmt(allocation.allocated_qty)}/${fmt(qty)}`:`Normal · ${fmt(allocation.allocated_qty)}/${fmt(qty)} · View / Edit`;
      note.hidden=false;
    }else{
      box.textContent='Allocate Batch';box.classList.remove('btn-success-soft');
      note.textContent='';note.hidden=true;
    }
  };

  const invalidateAllocation=(row,message='Booking Quantity changed. Please allocate Batch again.')=>{
    const id=rowId(row);if(!allocations.has(id))return;
    allocations.delete(id);allocationSummary(row);showError(message);markDirty();
  };

  const refreshSelection=()=>{
    rows().forEach((row)=>{
      const box=row.querySelector('[data-book-select]');
      const qty=row.querySelector('[data-book-qty]');const lineRemarks=row.querySelector('[data-book-remarks]');const date=row.querySelector('[data-book-delivery]');
      const enabled=Boolean(box?.checked);
      if(qty)qty.disabled=!enabled;if(lineRemarks)lineRemarks.disabled=!enabled;if(date)date.disabled=!enabled;
      if(!enabled){if(qty)qty.value='';if(lineRemarks)lineRemarks.value='';if(date)date.value='';allocations.delete(rowId(row));}
      allocationSummary(row);
    });
    const all=rows().filter((row)=>!row.querySelector('[data-book-select]')?.disabled);const selected=selectedRows();
    if(selectionSummary)selectionSummary.textContent=`${selected.length} selected`;
    if(selectAll){selectAll.checked=all.length>0&&selected.length===all.length;selectAll.indeterminate=selected.length>0&&selected.length<all.length;selectAll.disabled=all.length===0;}
    saveButtons.forEach((button)=>{button.disabled=!selectedPo||selected.length===0;});
  };

  const setStep=(step,{scroll=true}={})=>{currentStep=Math.max(1,Math.min(3,Number(step)||1));const target=currentStep===1?step1:currentStep===2?linesSection:infoSection;[step1,linesSection,infoSection].forEach((section)=>{if(section)section.hidden=section!==target;});if(target&&scroll)target.scrollIntoView({block:'start',behavior:'smooth'});};

  const draftPayload=()=>({version:2,selectedPo,remarks:String(remarks?.value||''),step:currentStep,rows:Object.fromEntries(rows().map((row)=>{const id=rowId(row);return[String(id),{selected:Boolean(row.querySelector('[data-book-select]')?.checked),qty:row.querySelector('[data-book-qty]')?.value||'',remarks:row.querySelector('[data-book-remarks]')?.value||'',delivery_date:row.querySelector('[data-book-delivery]')?.value||'',allocation:allocations.get(id)||null}];}))});

  // Track the booking itself, not PO lookup, page position or step number.
  const draftScope=lineBody.closest('.internal-detail-page') || lineBody.closest('main') || lineBody;
  window.ApexWorkspaceSwitch?.trackDraft(draftScope,()=>{
    const {rows, remarks}=draftPayload();
    return {remarks, selected:Object.entries(rows).filter(([,row])=>row.selected)};
  });
  const cleanBooking=()=>window.ApexWorkspaceSwitch?.markClean(draftScope);
  const bookingChanged=()=>window.ApexWorkspaceSwitch?.hasUnsavedChanges() ?? dirty;
  const persistDraft=()=>window.ApexWorkspaceStorage.session.setItem(DRAFT_KEY,JSON.stringify(draftPayload()));
  const readDraft=()=>{try{return JSON.parse(window.ApexWorkspaceStorage.session.getItem(DRAFT_KEY)||'null');}catch(_){return null;}};
  const clearDraft=()=>window.ApexWorkspaceStorage.session.removeItem(DRAFT_KEY);

  const clearSelectedPo=()=>{selectedPo='';allocations.clear();clearDraft();poSearch.value='';poSearch.readOnly=false;poSearchButton.hidden=false;changePoButton.hidden=true;hide(poResults);lineBody.replaceChildren();if(linesSection)linesSection.hidden=true;if(infoSection)infoSection.hidden=true;if(emptyState)emptyState.hidden=true;if(poLoaded){poLoaded.hidden=true;poLoaded.textContent='';}if(poChangeConfirm)poChangeConfirm.hidden=true;refreshSelection();showError('');markDirty();setStep(1);poSearch.focus();};

  const openAllocation=(row)=>{
    const qty=validQty(row);if(!qty)return;
    persistDraft();
    const id=rowId(row);let url=String(cfg.allocateUrl||'').replace(/\/0$/,`/${id}`);const target=new URL(url,location.origin);target.searchParams.set('qty',String(qty));
    // Controlled Book Quantity -> Allocation navigation. The draft is already persisted,
    // so do not show the browser's generic 'Leave site?' warning for this workflow.
    internalAllocationNavigation=true;cleanBooking();
    location.assign(target.toString());
  };

  const renderLines=(lines)=>{
    lineBody.replaceChildren();
    lines.forEach((line)=>{const remaining=Number(line.remaining||0);const tr=document.createElement('tr');tr.dataset.bookingLineRow='1';tr.dataset.operationsEntryId=String(line.operations_id);tr.dataset.lineNumber=String(line.line_number||'');tr.dataset.remaining=String(remaining);tr.dataset.itemId=String(line.item_id||'');tr.innerHTML=`
      <td class="ops-book-select-cell"><input type="checkbox" data-book-select ${remaining>0?'':'disabled'}></td>
      <td><strong class="mono">${esc(line.line_number||'—')}</strong></td>
      <td><strong>${esc(line.product_name||'—')}</strong><small class="ops-entry-cell-meta">${esc([line.nupco_code,line.item_code].filter(Boolean).join(' · '))}</small></td>
      <td class="numeric-cell"><strong>${fmt(remaining)}</strong></td>
      <td><input type="number" data-book-qty min="1" max="${remaining}" step="1" inputmode="numeric" disabled></td>
      <td><input type="text" data-book-remarks maxlength="2000" placeholder="ASN number or line remark" disabled></td>
      <td><button type="button" class="btn btn-secondary btn-small" data-book-allocate disabled>Allocate Batch</button><small class="ops-entry-cell-meta" data-book-allocate-note hidden></small></td>
      <td><input type="date" data-book-delivery disabled></td>`;lineBody.append(tr);});
    if(emptyState)emptyState.hidden=lines.length>0;if(linesSection)linesSection.hidden=false;if(infoSection)infoSection.hidden=true;refreshSelection();
  };

  const loadPoLines=async(poNumber)=>{const url=new URL(cfg.poLinesUrl,location.origin);url.searchParams.set('po_number',poNumber);const data=await api(url);selectedPo=String(data.po_number||poNumber).trim();poSearch.value=selectedPo;poSearch.readOnly=true;poSearchButton.hidden=true;changePoButton.hidden=false;hide(poResults);const lines=data.results||[];renderLines(lines);if(poLoaded){poLoaded.innerHTML=`<strong>PO ${esc(selectedPo)}</strong><span>${lines.length.toLocaleString()} bookable Line${lines.length===1?'':'s'} loaded.</span>`;poLoaded.hidden=false;}showError('');markDirty();};

  const renderPoResults=(results)=>{poResults.replaceChildren();if(!results.length){poResults.innerHTML='<div class="lookup-empty">PO Number not found or not available to your account.</div>';poResults.hidden=false;return;}results.forEach((row)=>{const button=document.createElement('button');button.type='button';button.className='lookup-option';button.innerHTML=`<strong>PO ${esc(row.po_number)}</strong><span>${fmt(row.open_line_count)} bookable Line${Number(row.open_line_count)===1?'':'s'}</span>`;button.addEventListener('click',async()=>{try{await loadPoLines(row.po_number);setStep(2);}catch(error){showError(error.message);}});poResults.append(button);});poResults.hidden=false;};
  const runPoSearch=async()=>{showError('');const q=poSearch.value.trim();if(!q)return showError('Enter a PO Number, then press Enter or Search.');poSearchButton.disabled=true;try{const url=new URL(cfg.poLookupUrl,location.origin);url.searchParams.set('q',q);const data=await api(url);renderPoResults(data.results||[]);}catch(error){showError(error.message);}finally{poSearchButton.disabled=false;}};

  poSearchButton?.addEventListener('click',runPoSearch);poSearch?.addEventListener('keydown',(event)=>{if(event.key==='Enter'&&!selectedPo){event.preventDefault();runPoSearch();}});poSearch?.addEventListener('input',()=>{if(!selectedPo)hide(poResults);});
  changePoButton?.addEventListener('click',()=>{showError('');if(selectedRows().length){if(poChangeConfirm)poChangeConfirm.hidden=false;return;}clearSelectedPo();});poChangeCancel?.addEventListener('click',()=>{if(poChangeConfirm)poChangeConfirm.hidden=true;});poChangeConfirmButton?.addEventListener('click',clearSelectedPo);
  selectAll?.addEventListener('change',()=>{rows().forEach((row)=>{const box=row.querySelector('[data-book-select]');if(box&&!box.disabled)box.checked=selectAll.checked;});markDirty();refreshSelection();});
  lineBody?.addEventListener('change',(event)=>{if(event.target.matches('[data-book-select]')){markDirty();refreshSelection();}});
  lineBody?.addEventListener('input',(event)=>{const row=event.target.closest('[data-booking-line-row]');if(!row)return;if(event.target.matches('[data-book-qty]')){const allocation=allocations.get(rowId(row));if(allocation&&Number(allocation.target_qty)!==validQty(row))invalidateAllocation(row);allocationSummary(row);}if(event.target.matches('[data-book-qty],[data-book-remarks],[data-book-delivery]'))markDirty();});
  lineBody?.addEventListener('click',(event)=>{const button=event.target.closest('[data-book-allocate]');if(button&&!button.disabled)openAllocation(button.closest('[data-booking-line-row]'));});
  remarks?.addEventListener('input',markDirty);

  const collectSelected=(row)=>{const lineNumber=String(row.dataset.lineNumber||'Line');const remaining=Number(row.dataset.remaining||0);const raw=String(row.querySelector('[data-book-qty]')?.value||'').trim();if(!/^\d+$/.test(raw)||Number(raw)<=0)throw new Error(`Line ${lineNumber}: Quantity To Book must be a positive whole number.`);const qty=Number(raw);if(qty>remaining)throw new Error(`Line ${lineNumber}: Quantity To Book cannot exceed current Available to Book Quantity of ${fmt(remaining)}.`);const lineRemarks=String(row.querySelector('[data-book-remarks]')?.value||'').trim();if(!lineRemarks)throw new Error(`Line ${lineNumber}: ASN / Remarks is required.`);const allocation=allocations.get(rowId(row));if(allocation&&Number(allocation.target_qty)!==qty){allocations.delete(rowId(row));throw new Error(`Line ${lineNumber}: Booking Quantity changed. Please allocate Batch again.`);}return{operations_entry_id:rowId(row),booked_qty:qty,remarks:lineRemarks,delivery_date:row.querySelector('[data-book-delivery]')?.value||null,fulfillment_mode:allocation?.fulfillment_mode||'NORMAL',replacement_item_id:allocation?.replacement_item_id||null,allocation_lines:(allocation?.lines||[]).map((line)=>({allocation_id:Number(line.allocation_id),quantity:Number(line.quantity)}))};};
  const validateSelectedLines=()=>{const selected=selectedRows();if(!selected.length){showError('Select at least one Booking Line.');return false;}try{selected.forEach(collectSelected);}catch(error){showError(error.message);return false;}showError('');return true;};

  document.querySelector('[data-booking-section-next="2"]')?.addEventListener('click',()=>{if(!selectedPo){showError('Select and validate an Operations PO first.');return;}showError('');setStep(2);});document.querySelector('[data-booking-section-back="1"]')?.addEventListener('click',()=>setStep(1));document.querySelector('[data-booking-section-next="3"]')?.addEventListener('click',()=>{if(validateSelectedLines()){if(infoSection)infoSection.hidden=false;setStep(3);}});document.querySelector('[data-booking-section-back="2"]')?.addEventListener('click',()=>setStep(2));

  // A network retry keeps its key. Editing the submission or opening a new
  // booking creates an independent action against the same PO.
  let bookingAttempt;
  const bookingBody = payload => {
    const values = JSON.stringify(payload);
    if (bookingAttempt?.values !== values) {
      const key = crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('');
      bookingAttempt = {values, key};
    }
    return JSON.stringify({...payload, request_key:bookingAttempt.key});
  };
  const save=async()=>{if(saving)return;showError('');if(!selectedPo)return showError('Select and validate an Operations PO first.');const remarksText=String(remarks?.value||'').trim();const selected=selectedRows();if(!selected.length)return showError('Select at least one Booking Line.');let lines;try{lines=selected.map(collectSelected);}catch(error){return showError(error.message);}saving=true;saveButtons.forEach((button)=>{button.disabled=true;button.dataset.originalText=button.textContent;button.textContent='Saving…';});try{const data=await api(cfg.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:bookingBody({po_number:selectedPo,remarks:remarksText,lines})});dirty=false;cleanBooking();clearDraft();window.ApexWorkspaceStorage.session.setItem('erpOpsBookingSuccess',data.message||`${data.booking_ref||'Booking'} created successfully.`);location.assign(cfg.backUrl);}catch(error){saving=false;showError(error.message);saveButtons.forEach((button)=>{button.textContent=button.dataset.originalText||'Save Booking';});refreshSelection();}};
  saveButtons.forEach((button)=>button.addEventListener('click',save));backLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(saving||internalAllocationNavigation)return;if(!bookingChanged()){clearDraft();return;}event.preventDefault();if(await window.erpConfirm({title:'Unsaved Booking Changes',message:'Leaving this page will discard the current Booking draft.',confirmText:'Discard & Continue',cancelText:'Stay Here',danger:true})){clearDraft();cleanBooking();location.assign(link.href);}}));/* No native beforeunload: allocation navigation intentionally preserves and restores the Booking draft. */

  const restoreDraft=async()=>{const params=new URLSearchParams(location.search);if(params.get('restore')!=='1')return false;const draft=readDraft();if(!draft?.selectedPo)return false;restoring=true;try{await loadPoLines(draft.selectedPo);remarks.value=draft.remarks||'';for(const row of rows()){const state=draft.rows?.[String(rowId(row))];if(!state)continue;const box=row.querySelector('[data-book-select]');box.checked=Boolean(state.selected);refreshSelection();if(state.selected){row.querySelector('[data-book-qty]').value=state.qty||'';row.querySelector('[data-book-remarks]').value=state.remarks||'';row.querySelector('[data-book-delivery]').value=state.delivery_date||'';if(state.allocation)allocations.set(rowId(row),state.allocation);allocationSummary(row);}}refreshSelection();setStep(Number(draft.step)||2,{scroll:false});dirty=true;const target=params.get('line');if(target){const row=lineBody.querySelector(`[data-operations-entry-id="${CSS.escape(target)}"]`);row?.scrollIntoView({block:'center'});}const prepared=window.ApexWorkspaceStorage.session.getItem('erpOpsBookingAllocationPrepared');if(prepared){window.ApexWorkspaceStorage.session.removeItem('erpOpsBookingAllocationPrepared');showError(prepared);setTimeout(()=>showError(''),3200);}history.replaceState({},'',cfg.allocateUrl?location.pathname:location.pathname);return true;}catch(error){showError(error.message);return false;}finally{restoring=false;}};

  refreshSelection();
  restoreDraft().then((restored)=>{if(!restored)setStep(1,{scroll:false});});
})();
