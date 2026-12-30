(()=>{
  const cfg=window.DELIVERY_REQUEST_PO_FIRST_CONFIG||{};
  const showStock=cfg.stockVisible===true;
  const restored=cfg.restore||{};let restorePending=Boolean(restored.restored_po_number||restored.po_number);
  const form=document.getElementById('deliveryRequestForm');
  if(!form)return;

  const errorBox=document.getElementById('deliveryRequestError');
  const poSection=document.getElementById('deliveryRequestPoSection');
  const poSearch=document.getElementById('deliveryRequestPoSearch');
  const poSearchButton=document.getElementById('deliveryRequestPoSearchButton');
  const poClearButton=document.getElementById('deliveryRequestPoClearButton');
  const poBody=document.getElementById('deliveryRequestPoTableBody');
  const poLoading=document.getElementById('deliveryRequestPoLoading');
  const poEmpty=document.getElementById('deliveryRequestPoEmpty');
  const poPagination=document.getElementById('deliveryRequestPoPagination');
  const poResultCount=document.getElementById('deliveryRequestPoResultCount');
  const poContinue=document.getElementById('deliveryRequestPoContinue');
  const poSelectionText=document.getElementById('deliveryRequestPoSelectionText');
  const poHidden=document.getElementById('deliveryRequestPoNumber');
  const selectedPoCard=document.getElementById('deliveryRequestSelectedPo');
  const linesSection=document.getElementById('deliveryRequestLinesSection');
  const infoSection=document.getElementById('deliveryRequestInfoSection');
  const submitActions=document.getElementById('deliveryRequestSubmitActions');
  const lineBody=document.getElementById('deliveryRequestLineBody');
  const emptyLines=document.getElementById('deliveryRequestLinesEmpty');
  const selectAll=document.getElementById('deliveryRequestSelectAll');
  const selectionSummary=document.getElementById('deliveryRequestSelectionSummary');
  const submit=document.getElementById('submitDeliveryRequest');
  const modeHidden=document.getElementById('deliveryRequestMode');
  const modeButtons=[...document.querySelectorAll('[data-delivery-request-mode]')];
  // This controller is new-request intake only; the saved-request editor owns its saved choice.
  const resetNewChoice=()=>{const mode=restorePending?String(restored.request_mode||''):'';if(modeHidden)modeHidden.value=mode;modeButtons.forEach(b=>{b.checked=b.dataset.deliveryRequestMode===mode;b.classList.toggle('is-active',b.checked);b.setAttribute('aria-pressed',String(b.checked));});};
  resetNewChoice();
  // Fresh intake initializes above; a restored page keeps the explicit choice.
  form.addEventListener('reset',()=>queueMicrotask(resetNewChoice));
  const remarks=document.getElementById('deliveryRequestRemarks');
  const deliveryLocation=document.getElementById('deliveryRequestLocation');
  if(deliveryLocation&&Object.prototype.hasOwnProperty.call(restored,'delivery_location'))deliveryLocation.value=String(restored.delivery_location??'');
  const backToPoButtons=[document.getElementById('deliveryRequestBackToPos'),document.getElementById('deliveryRequestBackToPosBottom')].filter(Boolean);
  const exitLinks=[...document.querySelectorAll('[data-delivery-exit]')];

  let poState={q:'',page:1,pages:1,total:0};
  let visiblePoRows=[];
  let candidatePo=null;
  let activePo=null;
  let activePoSummary=null;
  let submitting=false;
  let poLoadSequence=0,poRead=null,lineRead=null;

  document.body.classList.add('operations-entry-page');

  const esc=(value)=>String(value??'').replace(/[&<>"']/g,(ch)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const fmt=value=>{const raw=String(value??'0');return /^-?\d+$/.test(raw)?BigInt(raw).toLocaleString('en-US'):'0';};
  const showError=(message='')=>{if(!errorBox)return;errorBox.textContent=message;errorBox.hidden=!message;if(message)errorBox.scrollIntoView({block:'nearest'});};
  const api=async(url,signal)=>{const response=await fetch(url,{signal,headers:{Accept:'application/json'},credentials:'same-origin'});const data=await response.json().catch(()=>({}));if(!response.ok||data.ok===false)throw new Error(data.error||data.message||`Request failed (HTTP ${response.status}).`);return data;};
  const rows=()=>[...lineBody.querySelectorAll('[data-delivery-request-row]')];
  const boxes=()=>[...lineBody.querySelectorAll('.delivery-request-line-checkbox:not(:disabled)')];
  const selectedBoxes=()=>boxes().filter((box)=>box.checked);
  const hasLineDraft=()=>selectedBoxes().length>0||rows().some(row=>String(row.querySelector('.delivery-required-qty')?.value||'').trim())||String(remarks?.value||'').trim().length>0||String(deliveryLocation?.value||'').trim().length>0||Boolean(modeHidden?.value)||Boolean(window.ApexDeliveryTiming?.raw(form)?.mode);

  const setPoLoading=(loading)=>{if(poLoading)poLoading.hidden=!loading;if(poSearchButton)poSearchButton.disabled=loading;if(poClearButton)poClearButton.disabled=loading;};
  const setPoEmpty=(show)=>{if(poEmpty)poEmpty.hidden=!show;};
  const rowError=(row,message='')=>{const node=row.querySelector('.delivery-required-error');const input=row.querySelector('.delivery-required-qty');if(node){node.textContent=message;node.hidden=!message;}input?.classList.toggle('is-invalid',!!message);};
  const validateRow=(row,{show=true}={})=>{
    const box=row.querySelector('.delivery-request-line-checkbox');
    const input=row.querySelector('.delivery-required-qty');
    if(!box?.checked)return true;
    const raw=String(input?.value||'').trim();
    const qty=/^\d+$/.test(raw)?BigInt(raw):0n,max=BigInt(row.dataset.requestable||'0');
    let message='';
    if(!raw)message='Required Quantity is required for the selected Line.';
    else if(!/^\d+$/.test(raw)||qty<=0n||qty>9223372036854775807n)message='Required Quantity must be a positive whole number.';
    else if(qty>max)message=`Maximum available to request: ${fmt(max)}`;
    if(!message&&showStock&&modeHidden?.value==='ORIGINAL_ONLY'){
      const required=selectedBoxes().map(box=>box.closest('[data-delivery-request-row]')).filter(other=>other.dataset.itemId===row.dataset.itemId).reduce((sum,other)=>{const text=other.querySelector('.delivery-required-qty')?.value||'0';return sum+(/^\d+$/.test(text)?BigInt(text):0n);},0n);
      const eligible=BigInt(row.dataset.available||'0');
      if(required>eligible)message=`Replacement is not allowed. This item requires ${required.toLocaleString()} across selected lines; eligible stock is ${eligible.toLocaleString()}.`;
    }
    if(show)rowError(row,message);
    return !message;
  };
  const refreshCoverage=()=>{
    if(!showStock||!window.ApexDeliveryCoverage)return;
    const selected=selectedBoxes().map(box=>box.closest('[data-delivery-request-row]'));
    const data=selected.map(row=>({id:row.querySelector('.delivery-request-line-checkbox').value,item_id:row.dataset.itemId,item_name:row.dataset.productName,item_code:row.dataset.itemCode,requested:row.querySelector('.delivery-required-qty').value,available:row.dataset.available,valid:(()=>{const value=row.querySelector('.delivery-required-qty').value;return !/^\d+$/.test(value)||BigInt(value)<=BigInt(row.dataset.requestable||'0');})()}));
    const summary=window.ApexDeliveryCoverage.available(data);
    window.ApexDeliveryCoverage.render(document.getElementById('deliveryRequestCoverage'),summary,{showLines:true,note:summary.message||'Eligible stock is shared across selected lines for the same Item. This is not a Warehouse response or a stock reservation.'});
  };
  const refreshSelection=()=>{
    rows().forEach((row)=>{
      const box=row.querySelector('.delivery-request-line-checkbox');
      const input=row.querySelector('.delivery-required-qty');
      if(!box||!input)return;
      input.disabled=box.disabled||!box.checked;
      if(!box.checked){input.value='';rowError(row,'');}
    });
    const available=boxes(),selected=selectedBoxes();
    if(selectionSummary)selectionSummary.textContent=`${selected.length} selected`;
    if(selectAll){selectAll.checked=available.length>0&&selected.length===available.length;selectAll.indeterminate=selected.length>0&&selected.length<available.length;selectAll.disabled=available.length===0;}
    if(submit)submit.disabled=submitting||!!saved||selected.length===0&&cfg.initial?.request_type!=='CELIAC';
    refreshCoverage();
  };

  const findSummary=(poNumber)=>visiblePoRows.find(row=>String(row.po_number)===String(poNumber))||((activePoSummary&&String(activePoSummary.po_number)===String(poNumber))?activePoSummary:null);
  const updatePoSelectionUi=()=>{
    [...poBody.querySelectorAll('input[name="available_po"]')].forEach(radio=>{radio.checked=Boolean(candidatePo&&radio.value===candidatePo);});
    if(poContinue)poContinue.disabled=!candidatePo;
    if(poSelectionText)poSelectionText.textContent=candidatePo?`Selected PO ${candidatePo}. Continue to load available Lines.`:'Select one PO to continue.';
    [...poBody.querySelectorAll('[data-po-row]')].forEach(row=>row.classList.toggle('is-selected',Boolean(candidatePo&&row.dataset.poNumber===candidatePo)));
  };

  let appliedPoQuery='';
  const renderPagination=(pageInfo)=>{
    if(!poPagination)return;
    const pages=Math.max(1,Number(pageInfo?.pages||1));poPagination.hidden=pages<=1;
    window.ApexPagination.mount(poPagination,{page:pageInfo?.page,pages,label:false,onPageChange:page=>loadPos(page,appliedPoQuery)});
  };

  const chooseCandidate=async(poNumber)=>{
    const next=String(poNumber||'');
    if(!next)return;
    if(activePo&&next!==activePo&&hasLineDraft()){
      const change=await window.erpConfirm({title:'Change PO?',message:'Changing the PO will clear the currently selected request Lines.',confirmText:'Change PO',cancelText:'Keep Current PO'});
      if(!change){candidatePo=activePo;updatePoSelectionUi();return;}
      clearLineDraft({hide:true});
      activePo=null;activePoSummary=null;poHidden.value='';
    }else if(activePo&&next!==activePo){
      clearLineDraft({hide:true});activePo=null;activePoSummary=null;poHidden.value='';
    }
    if(lineRead&&lineRead.number!==next){lineRead.controller.abort();lineRead=null;}
    candidatePo=next;
    updatePoSelectionUi();
  };

  const renderPos=(data)=>{
    visiblePoRows=Array.isArray(data.results)?data.results:[];
    const pagination=data.pagination||{};
    poState={q:String(data.search||''),page:Number(pagination.page||1),pages:Number(pagination.pages||1),total:Number(pagination.total||0)};
    poBody.replaceChildren();
    visiblePoRows.forEach((row)=>{
      const tr=document.createElement('tr');tr.dataset.poRow='1';tr.dataset.poNumber=String(row.po_number||'');tr.tabIndex=0;
      tr.innerHTML=`<td class="delivery-po-select-column"><input type="radio" data-workspace-ignore name="available_po" value="${esc(row.po_number)}" aria-label="Select PO ${esc(row.po_number)}"></td><td><span class="cell-primary mono">${esc(row.po_number||'—')}</span></td><td><span class="table-clamp" title="${esc(row.area||'—')}">${esc(row.area||'—')}</span></td><td><span class="table-clamp" title="${esc(row.hospital||'—')}">${esc(row.hospital||'—')}</span></td><td><span class="table-clamp" title="${esc(row.type||'—')}">${esc(row.type||'—')}</span></td><td class="quantity-cell"><strong>${fmt(row.total_qty)}</strong></td><td class="quantity-cell"><strong>${fmt(row.remaining_qty)}</strong></td>`;
      const radio=tr.querySelector('input[type="radio"]');radio.addEventListener('change',()=>chooseCandidate(row.po_number));
      tr.addEventListener('click',(event)=>{if(event.target.closest('input,button,a'))return;chooseCandidate(row.po_number);});
      tr.addEventListener('keydown',(event)=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();chooseCandidate(row.po_number);}});
      poBody.append(tr);
    });
    if(poResultCount)poResultCount.textContent=poState.total?`${fmt(poState.total)} available PO${poState.total===1?'':'s'} · Page ${poState.page} of ${poState.pages}`:'No available POs';
    renderPagination(pagination);updatePoSelectionUi();
  };

  async function loadPos(page=1,q=String(poSearch?.value||'').trim()){
    if(poRead?.page===page&&poRead.q===q)return;
    poRead?.controller.abort();
    const sequence=++poLoadSequence;
    const controller=new AbortController();
    poRead={page,q,controller};
    let completedSuccessfully=false;
    showError('');
    setPoEmpty(false);
    setPoLoading(true);
    try{
      const url=new URL(cfg.poLookupUrl,location.origin);
      if(q)url.searchParams.set('q',q);
      url.searchParams.set('page',String(page));
      const data=await api(url,controller.signal);
      if(sequence!==poLoadSequence)return;
      appliedPoQuery=q;renderPos(data);
      completedSuccessfully=true;
    }catch(error){
      if(sequence!==poLoadSequence)return;
      visiblePoRows=[];
      showError(error.message);
      poBody.replaceChildren();
      setPoEmpty(false);
      if(poResultCount)poResultCount.textContent='Unable to load POs';
      if(poPagination)poPagination.hidden=true;
    }finally{
      if(sequence===poLoadSequence){
        poRead=null;
        setPoLoading(false);
        setPoEmpty(completedSuccessfully&&visiblePoRows.length===0);
      }
    }
  }

  const fillSelectedSummary=(summary)=>{
    selectedPoCard.toggleAttribute("data-mwf-summary-missing",!summary);
    activePoSummary=summary||{po_number:activePo,area:'—',hospital:'—',type:'—',total_qty:0,remaining_qty:0};
    const values={selectedPoNumber:activePoSummary.po_number,selectedPoArea:activePoSummary.area,selectedPoHospital:activePoSummary.hospital,selectedPoType:activePoSummary.type,selectedPoTotal:fmt(activePoSummary.total_qty),selectedPoRemaining:fmt(activePoSummary.remaining_qty)};
    Object.entries(values).forEach(([id,value])=>{const node=document.getElementById(id);if(node)node.textContent=value??'—';});
  };

  const renderLines=(lines)=>{
    lineBody.replaceChildren();
    lines.forEach((line)=>{
      const tr=document.createElement('tr');
      tr.dataset.areaId=String(line.area_id||'');tr.dataset.itemId=String(line.item_id);if(showStock)tr.dataset.available=line.eligible_available_qty == null ? '' : String(line.eligible_available_qty);tr.dataset.itemCode=String(line.item_code||'');tr.dataset.deliveryRequestRow='1';tr.dataset.lineNumber=String(line.line_number||'');tr.dataset.productName=String(line.item_name||'Product');tr.dataset.requestable=String(line.requestable_qty||0);
      tr.innerHTML=`<td class="delivery-select-column"><input class="delivery-request-line-checkbox" type="checkbox" name="line_ids" value="${esc(line.operations_entry_id)}" ${line.selectable===false?'disabled':''}></td><td><span class="cell-primary mono">${esc(line.line_number||'—')}</span></td><td><span class="cell-primary table-clamp" title="${esc(line.item_name||'—')}">${esc(line.item_name||'—')}</span></td><td class="quantity-cell"><strong>${fmt(line.remaining_qty)}</strong></td><td class="quantity-cell"><strong>${fmt(line.active_requested_qty)}</strong></td><td class="quantity-cell required-qty-cell"><input class="delivery-required-qty" type="number" name="required_qty_${esc(line.operations_entry_id)}" min="1" max="${esc(line.requestable_qty||0)}" step="1" inputmode="numeric" disabled placeholder="Quantity"><small class="delivery-required-error" hidden></small></td>`;
      const identity=document.createElement('small');identity.className='cell-secondary';identity.textContent=[line.item_code,line.nupco_code?`NUPCO ${line.nupco_code}`:''].filter(Boolean).join(' · ');if(identity.textContent)tr.cells[2].append(identity);
      if(showStock){const stock=document.createElement('small');stock.className='cell-secondary';stock.textContent=`Eligible stock: ${fmt(line.eligible_available_qty)}`;tr.cells[2].append(stock);}
      if(line.selectable===false){const status=document.createElement('small');status.className='cell-secondary';status.textContent=line.request_state||'Not requestable';tr.cells[2].append(status);}
      (line.active_requests||[]).forEach(request=>{const link=document.createElement('a');link.className='cell-secondary';link.href=request.url;link.textContent=request.reference;tr.cells[2].append(link);});
      lineBody.append(tr);
    });
    if(restorePending&&activePo===String(restored.restored_po_number||restored.po_number||'')){
      const selected=new Set((restored.line_ids||[]).map(String));
      for(const row of rows()){
        const box=row.querySelector('.delivery-request-line-checkbox');
        if(box&&!box.disabled&&selected.has(box.value)){
          box.checked=true;row.querySelector('.delivery-required-qty').value=String(restored['required_qty_'+box.value]||'');
        }
      }
      if(remarks)remarks.value=String(restored.remarks||'');
      if(modeHidden)modeHidden.value=String(restored.request_mode||'');
      modeButtons.forEach(button=>{button.checked=button.dataset.deliveryRequestMode===modeHidden.value;});
      restorePending=false;
    }
    if(emptyLines)emptyLines.hidden=lines.length>0;
    refreshSelection();
  };

  const showLinesWorkspace=()=>{selectedPoCard.hidden=false;linesSection.hidden=false;infoSection.hidden=false;submitActions.hidden=false;if(!cfg.initial)selectedPoCard.scrollIntoView({block:'start',behavior:'smooth'});};
  const clearLineDraft=({hide=false}={})=>{
    lineBody.replaceChildren();if(selectAll){selectAll.checked=false;selectAll.indeterminate=false;}if(remarks)remarks.value='';if(modeHidden)modeHidden.value='';modeButtons.forEach(button=>{button.checked=false;button.classList.remove('is-active');});refreshSelection();
    if(hide){
      if(deliveryLocation)deliveryLocation.value='';
      window.ApexDeliveryTiming?.set(form,{});
      window.ApexWorkspaceSwitch?.markClean(form);
    }
    if(hide){selectedPoCard.hidden=true;linesSection.hidden=true;infoSection.hidden=true;submitActions.hidden=true;}
  };

  const showPoData=(data,summary=null)=>{
    activePo=String(data.po_number||'').trim();candidatePo=activePo;poHidden.value=activePo;
    fillSelectedSummary(summary);const host=document.getElementById('deliveryRequestCanonicalPoBody');host.replaceChildren();
    (data.po_summary||[]).forEach(context=>{const tr=document.createElement('tr');['po_number','po_type','delivery_type','delivery_location','area','schedule_date'].forEach(key=>{const td=document.createElement('td');td.textContent=context[key]||'—';tr.append(td);});host.append(tr);});
    document.getElementById('deliveryRequestCanonicalPo').hidden=false;clearLineDraft({hide:false});renderLines(data.results||[]);showLinesWorkspace();
    if(cfg.initial)selectedPoCard.hidden=true;
    updatePoSelectionUi();
  };
  const loadPoLines=async(poNumber)=>{
    if(lineRead?.number===poNumber)return lineRead.promise;
    lineRead?.controller.abort();
    showError('');poContinue.disabled=true;
    const controller=new AbortController();
    const url=new URL(cfg.lineLookupUrl,location.origin);
    url.searchParams.set('po_number',poNumber);
    const promise=api(url,controller.signal).then(data=>{
      if(!controller.signal.aborted)showPoData(data,findSummary(poNumber));
    }).catch(error=>{if(!controller.signal.aborted)showError(error.message);})
      .finally(()=>{if(lineRead?.controller===controller){lineRead=null;poContinue.disabled=!candidatePo;}});
    lineRead={number:poNumber,controller,promise};
    return promise;
  };

  const returnToPos=()=>{selectedPoCard.hidden=true;linesSection.hidden=true;infoSection.hidden=true;submitActions.hidden=true;poSection.scrollIntoView({block:'start',behavior:'smooth'});updatePoSelectionUi();};

  poSearchButton?.addEventListener('click',()=>loadPos(1));
  poSearch?.addEventListener('keydown',(event)=>{if(event.key==='Enter'&&!event.isComposing){event.preventDefault();if(!event.repeat)loadPos(1);}});
  // Deliberately no input handler that calls the backend: search is commit-only.
  poClearButton?.addEventListener('click',()=>{
    poLoadSequence++;poRead?.controller.abort();poRead=null;setPoLoading(false);
    if(poSearch)poSearch.value='';
    appliedPoQuery='';visiblePoRows=[];poBody.replaceChildren();setPoEmpty(false);
    if(poPagination)poPagination.hidden=true;
    if(poResultCount)poResultCount.textContent='Press Enter or Search to load POs.';
    if(!activePo){candidatePo=null;updatePoSelectionUi();}
  });
  poContinue?.addEventListener('click',()=>{if(!candidatePo)return showError('Select one Available Purchase Order first.');if(activePo===candidatePo&&lineBody.children.length){showLinesWorkspace();return;}loadPoLines(candidatePo);});
  backToPoButtons.forEach(button=>button.addEventListener('click',returnToPos));

  modeButtons.forEach(button=>button.addEventListener('change',()=>{if(modeHidden)modeHidden.value=button.dataset.deliveryRequestMode;const inline=form.querySelector('[data-replacement-error]');if(inline)inline.hidden=true;}));
  selectAll?.addEventListener('change',()=>{boxes().forEach((box)=>{box.checked=selectAll.checked;});refreshSelection();});
  form.addEventListener('change',(event)=>{if(event.target.classList?.contains('delivery-request-line-checkbox'))refreshSelection();});
  form.addEventListener('input',(event)=>{if(event.target.classList?.contains('delivery-required-qty')){const row=event.target.closest('[data-delivery-request-row]');if(row)validateRow(row);refreshCoverage();}});
  // The picker is a view. Track the business inputs, including hidden date
  // fields and a staged selection when the line section isn't visible.
  const draft=()=>hasLineDraft() ? [
    activePo,selectedBoxes().map(box=>[box.value,box.closest('tr').querySelector('.delivery-required-qty').value]),
    window.ApexDeliveryTiming?.raw(form),modeHidden.value,deliveryLocation?.value,remarks?.value
  ] : null;
  const registerDraft=()=>window.ApexWorkspaceSwitch?.trackDraft(form,draft);
  if(window.ApexWorkspaceSwitch)registerDraft();
  else document.addEventListener('DOMContentLoaded',registerDraft,{once:true});

  const submitLabel=submit.textContent;
  let attempt=null, uncertain=null, saved=null;
  function unlock(){
    submitting=false;
    form.inert=false;
    form.removeAttribute('aria-busy');
    if(poSection)poSection.inert=false;
    submit.textContent=submitLabel;
    refreshSelection();
  }
  function finish(result, snapshot){
    if(!result.reference||!result.redirect_url)throw new Error('Missing receipt');
    saved=result;
    snapshot.acknowledge?.();
    const notice=document.getElementById('deliveryRequestSuccess');
    notice.textContent=result.message;
    notice.hidden=false;
    // A different draft or an edit during an interrupted save must survive.
    if(window.ApexWorkspaceSwitch?.hasUnsavedChanges?.()){
      notice.scrollIntoView({block:'nearest'});
      showError('Your original request was saved. Later edits are still on this page. Check the saved request before starting another.');
      return;
    }
    location.replace(result.redirect_url);
  }
  async function exchange(current, body){
    const controller=new AbortController();
    current.controller=controller;
    const headers={Accept:'application/json'};
    if(!body)headers['X-APEX-PO-Submission']=cfg.submissionKey;
    const timer=setTimeout(()=>controller.abort(),body?45000:12000);
    try{
      const response=await fetch(body?form.action:location.href,{
        signal:controller.signal,method:body?'POST':'GET',body,headers,
        credentials:'same-origin',cache:'no-store',redirect:'error'
      });
      const result=await response.json();
      if(!response.ok||!result.ok){
        if(body&&response.status>=400&&response.status<500&&result.error&&response.status!==408)
          return {status:'invalid',error:result.error};
        throw new Error('Unconfirmed submission');
      }
      return result;
    }finally{clearTimeout(timer);}
  }
  async function recover(current){
    submit.textContent='Checking submission…';
    const result=await exchange(current);
    if(current!==attempt)return false;
    if(result.status==='confirmed'){
      finish(result,uncertain);
      uncertain=null;
    }else if(result.status==='unconfirmed'){
      return true;
    }else showError('Submission is still being checked. Try again shortly to verify it before sending.');
    return false;
  }
  async function send(){
    if(!cfg.submissionKey)return showError('Reopen Request for Delivery to get a submission reference.');
    const guard=window.ApexWorkspaceSwitch;
    if(guard?.changedExcept?.(form))return showError('Save or close your other changes on this page before submitting.');
    const current={};
    attempt=current;
    submitting=true;
    try{
      submit.disabled=true;
      form.inert=true;
      form.setAttribute('aria-busy','true');
      if(poSection)poSection.inert=true;
      if(uncertain&&!(await recover(current)))return;
      if(current!==attempt)return;
      const body=new FormData(form);
      body.set('request_key',cfg.submissionKey);
      const snapshot={acknowledge:guard?.captureSave?.(form)};
      uncertain=snapshot;
      submit.textContent='Submitting…';
      let result;
      try{
        result=await exchange(current,body);
        if(!['invalid','confirmed'].includes(result.status))throw new Error('No confirmation');
      }catch{
        if(current!==attempt)return;
        if(await recover(current))showError('No saved request was found. Your entries are here. Retry to check again and submit safely.');
        return;
      }
      if(current!==attempt)return;
      if(result.status==='invalid')showError(result.error);
      else finish(result,snapshot);
      uncertain=null;
    }catch{
      if(current===attempt)showError(saved?'Your request was saved. Open My Delivery Requests to check it.':
        'Could not verify submission. Check your connection and try again. APEX will check the saved request first.');
    }finally{
      if(current===attempt){attempt=null;unlock();}
    }
  }
  function interrupt(){
    attempt?.controller?.abort();
    attempt=null;
    unlock();
    if(uncertain&&!saved)showError('Submission was interrupted. Retry to check its status before sending.');
  }
  window.addEventListener('pagehide',interrupt);
  window.addEventListener('pageshow',event=>{if(event.persisted)interrupt();});

  let reviewed=false;
  form.addEventListener('submit',(event)=>{
    if(event.defaultPrevented)return;
    event.preventDefault();
    if(submitting||saved)return;
    showError('');
    if((deliveryLocation?.value||'').trim().length>255){event.preventDefault();showError('Delivery Location must be 255 characters or fewer.');deliveryLocation.focus();return;}
    let requestedDelivery;try{requestedDelivery=window.ApexDeliveryTiming.collect(form);}catch(exc){event.preventDefault();showError(exc.message);return;}
    if(!activePo||poHidden.value!==activePo){event.preventDefault();showError('Select one Available Purchase Order and load its Lines first.');return;}
    if(!modeHidden.value){event.preventDefault();const inline=form.querySelector('[data-replacement-error]');if(inline)inline.hidden=false;showError('Replacement Allowed is required. Choose Yes or No.');modeButtons[0]?.focus();return;}
    const chosen=rows().filter((row)=>row.querySelector('.delivery-request-line-checkbox')?.checked);
    if(!chosen.length&&cfg.initial?.request_type!=='CELIAC'){event.preventDefault();showError('Select at least one item for delivery.');return;}
    let firstInvalid=null;chosen.forEach((row)=>{if(!validateRow(row)&&!firstInvalid)firstInvalid=row.querySelector('.delivery-required-qty');});
    if(firstInvalid){event.preventDefault();firstInvalid.focus();return;}
    if(cfg.initial?.request_type==='CELIAC'){
      const area=document.getElementById('directCeliacArea'),hospital=document.getElementById('directCeliacHospital'),breads=document.getElementById('directCeliacBreads'),meals=document.getElementById('directCeliacMeals');
      if(!area.reportValidity()||!hospital.reportValidity()||!breads.reportValidity()||!meals.reportValidity()){event.preventDefault();return;}
      if([breads,meals].some(input=>!/^[0-9]+$/.test(input.value)||BigInt(input.value)>9223372036854775807n)){event.preventDefault();showError('Bread and meal counts must be whole numbers from 0 to 9,223,372,036,854,775,807.');return;}
      if(BigInt(breads.value)===0n&&BigInt(meals.value)===0n){event.preventDefault();showError('Enter a positive Number of Breads or Number of Meals.');return;}
      if(chosen.some(row=>row.dataset.areaId!==area.value)){event.preventDefault();showError('Select item lines belonging to the chosen Area.');return;}
    }
    if(cfg.initial&&!reviewed){
      event.preventDefault();
      document.getElementById('deliveryReviewContext').textContent=`PO ${activePo} · Replacement Allowed: ${modeHidden.value==='REPLACEMENT_ALLOWED'?'Yes':'No'}`;
      document.getElementById('deliveryReviewItems').innerHTML='<table id="deliveryReviewTable" class="erp-table compact-table" data-layout-key="delivery_requests.request_review" data-layout-defaults="source" data-layout-module="Delivery Requests" data-layout-label="Delivery Request · Submission Review" data-layout-permissions="operations_delivery_request,operations_order_tracking" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;modal&quot;,&quot;template&quot;:&quot;delivery_requests/request.html&quot;,&quot;blueprint&quot;:&quot;delivery_requests&quot;,&quot;endpoint&quot;:&quot;delivery_requests.request_from_sales_po&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#deliveryReviewItems&quot;,&quot;values&quot;:{&quot;direct&quot;:true}}" data-layout-access-rules="[[&quot;operations_order_tracking&quot;,&quot;edit&quot;],[&quot;operations_delivery_request&quot;,&quot;edit&quot;]]"><colgroup><col data-layout-column="po_line"><col data-layout-column="item"><col data-layout-column="requested_qty"></colgroup><thead><tr><th id="deliveryReviewPoLineHeader" scope="col" data-layout-column="po_line" data-layout-label="PO Line" data-layout-required="true" data-layout-fixed="true">PO Line</th><th id="deliveryReviewItemHeader" scope="col" data-layout-column="item" data-layout-label="Item" data-layout-required="true" data-layout-fixed="true">Item</th><th id="deliveryReviewQuantityHeader" scope="col" class="quantity-head" data-layout-column="requested_qty" data-layout-label="Requested Quantity" data-layout-required="true" data-layout-fixed="true">Requested Quantity</th></tr></thead><tbody>'+chosen.map(row=>`<tr id="deliveryReviewLine-${esc(row.querySelector('.delivery-request-line-checkbox').value)}"><td data-layout-column="po_line">${esc(row.dataset.lineNumber)}</td><td data-layout-column="item">${esc(row.dataset.productName)}</td><td class="quantity-cell" data-layout-column="requested_qty">${fmt(row.querySelector('.delivery-required-qty').value)}</td></tr>`).join('')+'</tbody></table>';
      document.getElementById('deliveryReviewDetails').textContent=`Delivery Location: ${deliveryLocation?.value.trim()||'Not Recorded'}\nRequested Delivery: ${requestedDelivery.from}${requestedDelivery.mode==='RANGE'?' – '+requestedDelivery.to:''}\n`+(cfg.initial.request_type==='CELIAC'?`Hospital: ${document.getElementById('directCeliacHospital').value} · Breads: ${document.getElementById('directCeliacBreads').value} · Meals: ${document.getElementById('directCeliacMeals').value}\n`:'')+(remarks.value||'');
      document.getElementById('deliveryRequestReview').showModal();return;
    }
    void send();
  });
  document.getElementById('deliveryReviewBack')?.addEventListener('click',()=>document.getElementById('deliveryRequestReview').close());
  document.getElementById('deliveryReviewConfirm')?.addEventListener('click',()=>{reviewed=true;document.getElementById('deliveryRequestReview').close();form.requestSubmit();reviewed=false;});
  exitLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(submitting){event.preventDefault();return;}if(saved||!hasLineDraft())return;event.preventDefault();if(await window.erpConfirm({title:'Unsaved Delivery Request',message:'Leaving this page will discard the current Delivery Request draft.',confirmText:'Discard & Continue',cancelText:'Stay Here',danger:true})){window.ApexWorkspaceSwitch?.markClean(form);location.assign(link.href);}}));

  // No native beforeunload warning is installed. Internal PO navigation stays on
  // this page and only the explicit Change-PO action prompts when it would clear a draft.
  refreshSelection();
  const prefill=new URLSearchParams(location.search);
  if(cfg.initial){showPoData(cfg.initial);}
  else if(restorePending){loadPoLines(restored.restored_po_number||restored.po_number);}
  else if(prefill.get('po_number')){loadPoLines(prefill.get('po_number')).then(()=>{const selected=boxes().find(box=>box.value===prefill.get('line_id'));if(selected){selected.checked=true;refreshSelection();selected.closest('tr')?.querySelector('.delivery-required-qty')?.focus();}});}else if(poResultCount)poResultCount.textContent='Press Enter to search';
})();
