(()=>{
  const cfg=window.DELIVERY_REQUEST_PO_FIRST_CONFIG||{};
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
  const remarks=document.getElementById('deliveryRequestRemarks');
  const backToPoButtons=[document.getElementById('deliveryRequestBackToPos'),document.getElementById('deliveryRequestBackToPosBottom')].filter(Boolean);
  const exitLinks=[...document.querySelectorAll('[data-delivery-exit]')];

  let poState={q:'',page:1,pages:1,total:0};
  let visiblePoRows=[];
  let candidatePo=null;
  let activePo=null;
  let activePoSummary=null;
  let submitting=false;
  let poLoadSequence=0;

  document.body.classList.add('operations-entry-page');

  const esc=(value)=>String(value??'').replace(/[&<>"']/g,(ch)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const fmt=(value)=>Number(value||0).toLocaleString('en-US');
  const showError=(message='')=>{if(!errorBox)return;errorBox.textContent=message;errorBox.hidden=!message;if(message)errorBox.scrollIntoView({block:'nearest'});};
  const api=async(url)=>{const response=await fetch(url,{headers:{Accept:'application/json'},credentials:'same-origin'});const data=await response.json().catch(()=>({}));if(!response.ok||data.ok===false)throw new Error(data.error||data.message||`Request failed (HTTP ${response.status}).`);return data;};
  const rows=()=>[...lineBody.querySelectorAll('[data-delivery-request-row]')];
  const boxes=()=>[...lineBody.querySelectorAll('.delivery-request-line-checkbox:not(:disabled)')];
  const selectedBoxes=()=>boxes().filter((box)=>box.checked);
  const hasLineDraft=()=>selectedBoxes().length>0||rows().some(row=>String(row.querySelector('.delivery-required-qty')?.value||'').trim())||String(remarks?.value||'').trim().length>0||(modeHidden?.value||'ORIGINAL_ONLY')!=='ORIGINAL_ONLY';

  const setPoLoading=(loading)=>{if(poLoading)poLoading.hidden=!loading;if(poSearchButton)poSearchButton.disabled=loading;if(poClearButton)poClearButton.disabled=loading;};
  const setPoEmpty=(show)=>{if(poEmpty)poEmpty.hidden=!show;};
  const rowError=(row,message='')=>{const node=row.querySelector('.delivery-required-error');const input=row.querySelector('.delivery-required-qty');if(node){node.textContent=message;node.hidden=!message;}input?.classList.toggle('is-invalid',!!message);};
  const validateRow=(row,{show=true}={})=>{
    const box=row.querySelector('.delivery-request-line-checkbox');
    const input=row.querySelector('.delivery-required-qty');
    if(!box?.checked)return true;
    const raw=String(input?.value||'').trim();
    const qty=Number(raw),max=Number(row.dataset.requestable||0);
    let message='';
    if(!raw)message='Required Qty is required for the selected Line.';
    else if(!/^\d+$/.test(raw)||!Number.isInteger(qty)||qty<=0)message='Required Qty must be a positive whole number.';
    else if(qty>max)message=`Maximum available to request: ${fmt(max)}`;
    if(show)rowError(row,message);
    return !message;
  };
  const refreshSelection=()=>{
    rows().forEach((row)=>{
      const box=row.querySelector('.delivery-request-line-checkbox');
      const input=row.querySelector('.delivery-required-qty');
      if(!box||!input)return;
      input.disabled=!box.checked;
      if(!box.checked){input.value='';rowError(row,'');}
    });
    const available=boxes(),selected=selectedBoxes();
    if(selectionSummary)selectionSummary.textContent=`${selected.length} selected`;
    if(selectAll){selectAll.checked=available.length>0&&selected.length===available.length;selectAll.indeterminate=selected.length>0&&selected.length<available.length;selectAll.disabled=available.length===0;}
    if(submit)submit.disabled=selected.length===0;
  };

  const findSummary=(poNumber)=>visiblePoRows.find(row=>String(row.po_number)===String(poNumber))||((activePoSummary&&String(activePoSummary.po_number)===String(poNumber))?activePoSummary:null);
  const updatePoSelectionUi=()=>{
    [...poBody.querySelectorAll('input[name="available_po"]')].forEach(radio=>{radio.checked=Boolean(candidatePo&&radio.value===candidatePo);});
    if(poContinue)poContinue.disabled=!candidatePo;
    if(poSelectionText)poSelectionText.textContent=candidatePo?`Selected PO ${candidatePo}. Continue to load available Lines.`:'Select one PO to continue.';
    [...poBody.querySelectorAll('[data-po-row]')].forEach(row=>row.classList.toggle('is-selected',Boolean(candidatePo&&row.dataset.poNumber===candidatePo)));
  };

  const renderPagination=(pageInfo)=>{
    if(!poPagination)return;
    poPagination.replaceChildren();
    const pages=Math.max(1,Number(pageInfo?.pages||1)),page=Math.max(1,Number(pageInfo?.page||1));
    if(pages<=1){poPagination.hidden=true;return;}
    const add=(label,target,disabled=false,active=false)=>{const button=document.createElement('button');button.type='button';button.className=`btn btn-small ${active?'btn-primary':'btn-ghost'}`;button.textContent=label;button.disabled=disabled;if(!disabled&&!active)button.addEventListener('click',()=>loadPos(target));poPagination.append(button);};
    add('← Prev',Math.max(1,page-1),page<=1);
    const start=Math.max(1,Math.min(page-4,pages-9));const end=Math.min(pages,start+9);
    for(let n=start;n<=end;n++)add(String(n),n,false,n===page);
    add('Next →',Math.min(pages,page+1),page>=pages);
    poPagination.hidden=false;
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
      tr.innerHTML=`<td class="delivery-po-select-column"><input type="radio" name="available_po" value="${esc(row.po_number)}" aria-label="Select PO ${esc(row.po_number)}"></td><td><span class="cell-primary mono">${esc(row.po_number||'—')}</span></td><td><span class="table-clamp" title="${esc(row.area||'—')}">${esc(row.area||'—')}</span></td><td><span class="table-clamp" title="${esc(row.hospital||'—')}">${esc(row.hospital||'—')}</span></td><td><span class="table-clamp" title="${esc(row.type||'—')}">${esc(row.type||'—')}</span></td><td class="quantity-cell"><strong>${fmt(row.total_qty)}</strong></td><td class="quantity-cell"><strong>${fmt(row.remaining_qty)}</strong></td>`;
      const radio=tr.querySelector('input[type="radio"]');radio.addEventListener('change',()=>chooseCandidate(row.po_number));
      tr.addEventListener('click',(event)=>{if(event.target.closest('input,button,a'))return;chooseCandidate(row.po_number);});
      tr.addEventListener('keydown',(event)=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();chooseCandidate(row.po_number);}});
      poBody.append(tr);
    });
    if(poResultCount)poResultCount.textContent=poState.total?`${fmt(poState.total)} available PO${poState.total===1?'':'s'} · Page ${poState.page} of ${poState.pages}`:'No available POs';
    renderPagination(pagination);updatePoSelectionUi();
  };

  async function loadPos(page=1){
    const sequence=++poLoadSequence;
    let completedSuccessfully=false;
    showError('');
    setPoEmpty(false);
    setPoLoading(true);
    try{
      const url=new URL(cfg.poLookupUrl,location.origin);
      const q=String(poSearch?.value||'').trim();
      if(q)url.searchParams.set('q',q);
      url.searchParams.set('page',String(page));
      const data=await api(url);
      if(sequence!==poLoadSequence)return;
      renderPos(data);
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
        setPoLoading(false);
        setPoEmpty(completedSuccessfully&&visiblePoRows.length===0);
      }
    }
  }

  const fillSelectedSummary=(summary)=>{
    activePoSummary=summary||{po_number:activePo,area:'—',hospital:'—',type:'—',total_qty:0,remaining_qty:0};
    const values={selectedPoNumber:activePoSummary.po_number,selectedPoArea:activePoSummary.area,selectedPoHospital:activePoSummary.hospital,selectedPoType:activePoSummary.type,selectedPoTotal:fmt(activePoSummary.total_qty),selectedPoRemaining:fmt(activePoSummary.remaining_qty)};
    Object.entries(values).forEach(([id,value])=>{const node=document.getElementById(id);if(node)node.textContent=value??'—';});
  };

  const renderLines=(lines)=>{
    lineBody.replaceChildren();
    lines.forEach((line)=>{
      const tr=document.createElement('tr');
      tr.dataset.deliveryRequestRow='1';tr.dataset.lineNumber=String(line.line_number||'');tr.dataset.productName=String(line.item_name||'Product');tr.dataset.requestable=String(line.requestable_qty||0);
      tr.innerHTML=`<td class="delivery-select-column"><input class="delivery-request-line-checkbox" type="checkbox" name="line_ids" value="${Number(line.operations_entry_id)}"></td><td><span class="cell-primary mono">${esc(line.line_number||'—')}</span></td><td><span class="cell-primary table-clamp" title="${esc(line.item_name||'—')}">${esc(line.item_name||'—')}</span></td><td class="quantity-cell"><strong>${fmt(line.remaining_qty)}</strong>${Number(line.active_requested_qty||0)>0?`<small class="cell-secondary">Requestable ${fmt(line.requestable_qty)}</small>`:''}</td><td class="quantity-cell required-qty-cell"><input class="delivery-required-qty" type="number" name="required_qty_${Number(line.operations_entry_id)}" min="1" max="${Number(line.requestable_qty||0)}" step="1" inputmode="numeric" disabled placeholder="Qty"><small class="delivery-required-error" hidden></small></td>`;
      lineBody.append(tr);
    });
    if(emptyLines)emptyLines.hidden=lines.length>0;
    refreshSelection();
  };

  const showLinesWorkspace=()=>{selectedPoCard.hidden=false;linesSection.hidden=false;infoSection.hidden=false;submitActions.hidden=false;selectedPoCard.scrollIntoView({block:'start',behavior:'smooth'});};
  const clearLineDraft=({hide=false}={})=>{
    lineBody.replaceChildren();if(selectAll){selectAll.checked=false;selectAll.indeterminate=false;}if(remarks)remarks.value='';if(modeHidden)modeHidden.value='ORIGINAL_ONLY';modeButtons.forEach(button=>button.classList.toggle('is-active',button.dataset.deliveryRequestMode==='ORIGINAL_ONLY'));refreshSelection();
    if(hide){selectedPoCard.hidden=true;linesSection.hidden=true;infoSection.hidden=true;submitActions.hidden=true;}
  };

  const loadPoLines=async(poNumber)=>{
    showError('');poContinue.disabled=true;
    try{const summary=findSummary(poNumber);const url=new URL(cfg.lineLookupUrl,location.origin);url.searchParams.set('po_number',poNumber);const data=await api(url);activePo=String(data.po_number||poNumber).trim();candidatePo=activePo;poHidden.value=activePo;fillSelectedSummary(summary);clearLineDraft({hide:false});renderLines(data.results||[]);showLinesWorkspace();updatePoSelectionUi();}catch(error){showError(error.message);}finally{poContinue.disabled=!candidatePo;}
  };

  const returnToPos=()=>{selectedPoCard.hidden=true;linesSection.hidden=true;infoSection.hidden=true;submitActions.hidden=true;poSection.scrollIntoView({block:'start',behavior:'smooth'});updatePoSelectionUi();};

  poSearchButton?.addEventListener('click',()=>loadPos(1));
  poSearch?.addEventListener('keydown',(event)=>{if(event.key==='Enter'){event.preventDefault();loadPos(1);}});
  // Deliberately no input handler that calls the backend: search is commit-only.
  poClearButton?.addEventListener('click',()=>{if(poSearch)poSearch.value='';loadPos(1);});
  poContinue?.addEventListener('click',()=>{if(!candidatePo)return showError('Select one Available Purchase Order first.');if(activePo===candidatePo&&lineBody.children.length){showLinesWorkspace();return;}loadPoLines(candidatePo);});
  backToPoButtons.forEach(button=>button.addEventListener('click',returnToPos));

  modeButtons.forEach((button)=>button.addEventListener('click',()=>{const mode=button.dataset.deliveryRequestMode||'ORIGINAL_ONLY';if(modeHidden)modeHidden.value=mode;modeButtons.forEach((row)=>row.classList.toggle('is-active',row===button));}));
  selectAll?.addEventListener('change',()=>{boxes().forEach((box)=>{box.checked=selectAll.checked;});refreshSelection();});
  form.addEventListener('change',(event)=>{if(event.target.classList?.contains('delivery-request-line-checkbox'))refreshSelection();});
  form.addEventListener('input',(event)=>{if(event.target.classList?.contains('delivery-required-qty')){const row=event.target.closest('[data-delivery-request-row]');if(row)validateRow(row);}});
  form.addEventListener('submit',(event)=>{
    showError('');
    if(!activePo||poHidden.value!==activePo){event.preventDefault();showError('Select one Available Purchase Order and load its Lines first.');return;}
    const chosen=rows().filter((row)=>row.querySelector('.delivery-request-line-checkbox')?.checked);
    if(!chosen.length){event.preventDefault();showError('Select at least one item for delivery.');return;}
    let firstInvalid=null;chosen.forEach((row)=>{if(!validateRow(row)&&!firstInvalid)firstInvalid=row.querySelector('.delivery-required-qty');});
    if(firstInvalid){event.preventDefault();firstInvalid.focus();return;}
    submitting=true;submit.disabled=true;submit.textContent='Submitting…';
  });
  exitLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(submitting||!hasLineDraft())return;event.preventDefault();if(await window.erpConfirm({title:'Unsaved Delivery Request',message:'Leaving this page will discard the current Delivery Request draft.',confirmText:'Discard & Continue',cancelText:'Stay Here',danger:true}))location.assign(link.href);}));

  // No native beforeunload warning is installed. Internal PO navigation stays on
  // this page and only the explicit Change-PO action prompts when it would clear a draft.
  refreshSelection();
  loadPos(1);
})();
