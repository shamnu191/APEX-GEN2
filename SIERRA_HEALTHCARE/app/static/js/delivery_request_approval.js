/* Original DRQ approval and same-record editing. Stock response approval is separate. */
(()=>{
  'use strict';
  const review=document.getElementById('deliveryApprovalReview');
  const editor=document.getElementById('deliveryApprovalEditor');
  if(!review&&!editor)return;
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const api=async(url,payload,signal)=>{
    const response=await fetch(url,{method:payload===undefined?'GET':'POST',credentials:'same-origin',
      headers:{Accept:'application/json',...(payload===undefined?{}:{'Content-Type':'application/json','X-CSRFToken':csrf})},
      ...(payload===undefined?{}:{body:JSON.stringify(payload)}),...(signal?{signal}:{} )});
    const data=await response.json().catch(()=>null);
    if(!data||!response.ok||data.ok===false){const error=new Error(data?.error||data?.message||'The request could not be completed. Reload to check your access and the latest request status.');error.status=response.status;throw error;}
    return data;
  };
  const message=(node,text='')=>{if(!node)return;node.textContent=text;node.hidden=!text;if(text&&node.getAttribute('role')==='alert')node.scrollIntoView({block:'center',behavior:'smooth'});};
  const el=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=String(text);return node;};
  const quantity=value=>String(value??'').replace(/\B(?=(\d{3})+(?!\d))/g,',');
  const positiveInteger=value=>/^\d+$/.test(String(value||''))&&!/^0+$/.test(String(value));
  const nonnegativeInteger=value=>/^\d+$/.test(String(value??''))&&BigInt(String(value))<=9223372036854775807n;
  const confirmDiscard=async text=>window.erpConfirm?
    Boolean(await window.erpConfirm({title:'Unsaved Delivery Request',message:text,confirmText:'Discard Changes',cancelText:'Keep Editing',danger:true})):
    false;
  const openHistory=()=>{const details=document.querySelector('#original-request-history .drq-approval-events');if(details)details.open=true;};
  document.querySelectorAll('a[href="#original-request-history"]').forEach(link=>link.addEventListener('click',openHistory));
  if(location.hash==='#original-request-history')openHistory();
  function mountReview(review){
    if(review.dataset.approvalMounted)return;review.dataset.approvalMounted='true';
    let busy=false,stale=false;
    const error=review.querySelector('#deliveryApprovalError'),remarks=review.querySelector('#deliveryApprovalRemarks');
    const controls=[...review.querySelectorAll('[data-drq-approval-action]')];
    const lock=value=>{busy=value;controls.forEach(control=>control.disabled=value||stale);if(remarks)remarks.disabled=value||stale;};
    const refresh=async()=>{
      if(busy||!review.isConnected)return;lock(true);
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
      try{
        const response=await fetch(location.href,{credentials:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal,erpSkipLoading:true,headers:{'X-APEX-Preview':'approval-review'}});
        if(!response.ok)throw Error('The approval review could not be refreshed. Retry this review.');
        const doc=new DOMParser().parseFromString(await response.text(),'text/html'),next=doc.querySelector('#deliveryApprovalReview');
        if(!next||next.dataset.requestId!==review.dataset.requestId)throw Error('The refreshed approval did not match this request. Retry this review.');
        const incoming=document.importNode(next,true);review.replaceWith(incoming);
        const oldContext=document.querySelector('.ar-detail-page .drq-po-context'),newContext=doc.querySelector('.drq-po-context');
        if(oldContext&&newContext)oldContext.replaceWith(document.importNode(newContext,true));
        const source=doc.querySelector('[data-apex-workflow]');
        if(source){try{window.ApexWorkflow?.mount(incoming.closest('.ar-detail-page'),JSON.parse(source.dataset.apexWorkflow));}catch(_){}}
        mountReview(incoming);incoming.querySelectorAll('a[href="#original-request-history"]').forEach(link=>link.addEventListener('click',openHistory));
      }catch(exc){message(error,exc.name==='AbortError'?'The approval review took too long to load. Retry this review.':exc.message);stale=true;showReload();}
      finally{clearTimeout(timer);lock(false);}
    };
    const showReload=()=>{
      let reload=review.querySelector('[data-drq-reload-review]');
      if(!reload){reload=el('button','btn btn-ghost btn-small','Reload Review');reload.id='deliveryApprovalReload-'+review.dataset.requestId;reload.type='button';reload.dataset.drqReloadReview='';reload.addEventListener('click',()=>refresh());error?.insertAdjacentElement('afterend',reload);}
    };
    controls.forEach(button=>button.addEventListener('click',async()=>{
      if(busy||stale||!review.isConnected)return;
      const action=button.dataset.drqApprovalAction,value=String(remarks?.value||'').trim();message(error);
      if(['REJECT','RETURN'].includes(action)&&!value){message(error,'Remarks are required for '+(action==='REJECT'?'Reject.':'Send Back for Edit.'));remarks?.focus();return;}
      if(remarks&&!remarks.checkValidity()){remarks.reportValidity();return;}
      lock(true);
      try{
        const result=await api(review.dataset.actionUrl,{version:review.dataset.version,action,remarks:value});
        stale=true;lock(false);window.erpPhase4?.toast?.(result.message||'Original request decision saved.');await refresh();
      }catch(exc){message(error,exc.message);if(exc.status===409){stale=true;showReload();}}
      finally{lock(false);}
    }));
  }
  if(review)mountReview(review);
  if(!editor)return;
  const configNode=document.getElementById('deliveryApprovalEditorConfig');
  let config;
  try{config=JSON.parse(configNode.textContent);}catch(_){message(document.getElementById('deliveryEditorError'),'Unable to load the request editor. Reload this page.');return;}
  const $=id=>document.getElementById(id);
  const form=$('deliveryApprovalEditorForm'),error=$('deliveryEditorError'),notice=$('deliveryEditorNotice');
  const initial=config.initial||{},requestType=config.requestType,poLines=requestType==='PO_DELIVERY'||config.boundPo;
  let version=String(config.version),poNumber=String(initial.po_number||''),areaId=String(initial.area_id||'');
  let lines=(initial.lines||[]).map(row=>({...row,id:String(row.id||''),operations_entry_id:String(row.operations_entry_id||''),item_id:String(row.item_id||''),requested_qty:String(row.requested_qty??'')}));
  let kind=poLines?'lines':requestType==='CELIAC'?'areas':'items';
  let searchPage=1,searchPages=1,committedSearch='',searchController=null,searchSerial=0,busy=false,baseline='';
  const keyOf=row=>String(poLines?row.operations_entry_id:row.item_id);
  const value=id=>String($(id)?.value||'');
  const current=()=>({po_number:poNumber,area_id:areaId,hospital_name:value('drqEditorHospital'),delivery_location:value('drqEditorDeliveryLocation'),number_of_breads:value('drqEditorBreads'),number_of_meals:value('drqEditorMeals'),
    replacement_allowed:value('drqEditorReplacement'),box_size:value('drqEditorBox'),remarks:value('drqEditorRemarks'),edit_reason:value('drqEditorReason'),requested_delivery:window.ApexDeliveryTiming?.raw(form),
    lines:lines.map(row=>({key:keyOf(row),requested_qty:String(row.requested_qty)}))});
  const dirty=()=>JSON.stringify(current())!==baseline;
  const mark=()=>{
    const changed=dirty();editor.dataset.workspaceDirty=String(changed||busy);
  };
  const fieldValue=(id,text)=>{if($(id))$(id).value=String(text??'');};
  window.ApexDeliveryTiming?.set(form,initial.requested_delivery||{});
  fieldValue('drqEditorRemarks',initial.remarks);fieldValue('drqEditorAreaName',initial.area_name);
  fieldValue('drqEditorHospital',initial.hospital_name);fieldValue('drqEditorBreads',initial.number_of_breads);fieldValue('drqEditorMeals',initial.number_of_meals);
  fieldValue('drqEditorDeliveryLocation',initial.delivery_location);
  fieldValue('drqEditorBox',initial.box_size);
  form.querySelectorAll('[name="box_size"]').forEach(input=>{input.checked=input.value===value('drqEditorBox');input.addEventListener('change',()=>{fieldValue('drqEditorBox',input.value);form.querySelector('[data-box-error]').hidden=true;mark();});});
  fieldValue('drqEditorReplacement',requestType==='PO_DELIVERY'?(initial.request_mode==='REPLACEMENT_ALLOWED'?'yes':'no'):initial.replacement_allowed);
  form.querySelectorAll('[name="replacement_allowed"]').forEach(input=>{input.checked=input.value===value('drqEditorReplacement');input.addEventListener('change',()=>{fieldValue('drqEditorReplacement',input.value);form.querySelector('[data-replacement-error]').hidden=true;mark();});});
  if($('drqEditorPoNumber'))$('drqEditorPoNumber').textContent=poNumber||'Select PO';
  const renderLines=()=>{
    const body=$('drqEditorLines');if(!body)return;body.replaceChildren();
    for(const row of lines){
      const tr=el('tr');tr.dataset.requestItem=keyOf(row);
      if(poLines)tr.append(el('td','mono',row.line_number||'—'));
      const code=el('td');code.append(el('strong','mono',row.item_code||'—'),el('span','cell-secondary mono',row.nupco_code||'—'));tr.append(code);
      tr.append(el('td','',row.item_name||'—'));
      const qty=el('td','quantity-cell'),input=el('input','drq-requested-qty');
      input.type='text';input.inputMode='numeric';input.pattern='[0-9]+';input.required=true;input.autocomplete='off';
      input.value=String(row.requested_qty);input.dataset.drqQuantity=keyOf(row);input.setAttribute('aria-label','Requested Quantity for '+String(row.item_name||row.item_code||'item'));
      input.addEventListener('input',()=>{row.requested_qty=input.value;mark();});qty.append(input);tr.append(qty);
      const action=el('td','action-cell'),remove=el('button','btn btn-ghost btn-small','Remove');
      remove.type='button';remove.setAttribute('aria-label','Remove '+String(row.item_name||row.item_code||'item'));
      remove.addEventListener('click',()=>{lines=lines.filter(item=>item!==row);renderLines();mark();refreshCandidateButtons();});
      if(!config.noteBased)action.append(remove);tr.append(action);body.append(tr);
    }
    if(!lines.length){const tr=el('tr'),td=el('td','cell-secondary','No items selected. Search above and add the required items.');td.colSpan=poLines?5:4;tr.append(td);body.append(tr);}
    $('drqEditorLineCount').textContent=lines.length+' requested item'+(lines.length===1?'':'s');
    window.ApexTableViewport?.refresh?.();
  };
  const candidateKey=row=>String(kind==='lines'?row.operations_entry_id:row.item_id);
  const refreshCandidateButtons=()=>{
    for(const button of document.querySelectorAll('[data-drq-candidate-item]')){
      const exists=lines.some(row=>keyOf(row)===button.dataset.drqCandidateItem);
      button.disabled=exists||busy;button.textContent=exists?'Added':'Add Item';
    }
  };
  const addItem=row=>{
    const key=candidateKey(row);if(!positiveInteger(key)){message(error,'This result has no valid item identity. Refresh the search.');return;}
    if(lines.some(existing=>keyOf(existing)===key))return;
    lines.push({...row,item_id:String(row.item_id||''),operations_entry_id:String(row.operations_entry_id||''),requested_qty:''});
    renderLines();refreshCandidateButtons();mark();
    [...document.querySelectorAll('[data-drq-quantity]')].find(input=>input.dataset.drqQuantity===key)?.focus();
  };
  const searchLabels=()=>{
    const labels={pos:['Find PO','PO Search','Search PO number, area or hospital'],lines:['Find PO Lines','Item Search','Search item code, NUPCO or name'],items:['Find Request Items','Item Search','Search item code, NUPCO or name'],areas:['Find Area','Area Search','Search assigned area']};
    const label=labels[kind];$('drqCandidateTitle').textContent=label[0];$('drqCandidateSearchLabel').textContent=label[1];$('drqCandidateSearch').placeholder=label[2];
    if($('drqBackToLines'))$('drqBackToLines').hidden=kind!=='pos'||!poNumber;
  };
  const renderCandidates=items=>{
    // Each current schema owns its real headings and row structure. A fresh
    // table keeps saved settings bound to this schema across search modes.
    const table=$('drqCandidates-'+kind+'-template').content.querySelector('table').cloneNode(true);
    const body=table.tBodies[0],rowTemplate=body.firstElementChild;body.replaceChildren();
    $('drqCandidateResults').replaceChildren(table);
    for(const row of items){
      const tr=rowTemplate.cloneNode(true),button=tr.querySelector('[data-drq-candidate-action]');
      const field=(key,text)=>{const node=tr.querySelector('[data-drq-candidate-field="'+key+'"]');if(node)node.textContent=String(text??'');};
      if(kind==='pos'){
        field('po_number',row.po_number);field('area',row.area||'—');field('hospital',row.hospital||'—');button.textContent='Select PO';
        button.addEventListener('click',async()=>{
          const chosen=String(row.po_number||'');if(!chosen)return;
          if(chosen!==poNumber&&lines.length&&!await confirmDiscard('Changing the PO removes the unsaved item selection. The existing DRQ is not changed until you save.'))return;
          if(chosen!==poNumber){poNumber=chosen;lines=[];renderLines();mark();}
          $('drqEditorPoNumber').textContent=poNumber;kind='lines';$('drqCandidateSearch').value='';committedSearch='';searchLabels();resetCandidates();
        });
      }else if(kind==='areas'){
        field('area',row.area_name||'—');button.textContent=String(row.area_id)===areaId?'Selected':'Select Area';button.disabled=String(row.area_id)===areaId;
        button.addEventListener('click',()=>{areaId=String(row.area_id);fieldValue('drqEditorAreaName',row.area_name);mark();renderCandidates(items);});
      }else{
        if(kind==='lines')field('po_line',row.line_number||'—');
        field('item_code',row.item_code||'—');field('nupco_code',row.nupco_code||'—');field('item',row.item_name||'—');
        if(kind==='lines')field('requestable_qty',quantity(row.requestable_qty??'—'));
        button.dataset.drqCandidateItem=candidateKey(row);button.addEventListener('click',()=>addItem(row));
      }
      body.append(tr);
    }
    refreshCandidateButtons();$('drqCandidateResults').hidden=!items.length;
    window.ApexTableViewport?.refresh?.();
  };
  const resetCandidates=()=>{
    ++searchSerial;searchController?.abort();searchPage=searchPages=1;
    $('drqCandidateRows')?.replaceChildren();$('drqCandidatePagination')?.replaceChildren();
    $('drqCandidateSearchButton').disabled=busy;
    message($('drqCandidateStatus'),'Press Enter to search');
  };
  const loadCandidates=async page=>{
    searchController?.abort();searchController=new AbortController();const serial=++searchSerial;
    if(kind==='lines'&&!poNumber){message($('drqCandidateStatus'),'Select a PO first.');return;}
    $('drqCandidateSearchButton').disabled=true;message($('drqCandidateStatus'),'Loading authorized results…');if(window.ApexModuleLoading)$('drqCandidateStatus')?.replaceChildren(window.ApexModuleLoading.localCard('Delivery Request',true));message(error);
    try{
      const url=new URL(config.candidatesUrl,location.origin);url.searchParams.set('kind',kind);url.searchParams.set('q',committedSearch);url.searchParams.set('page',String(page));
      if(kind==='lines')url.searchParams.set('po_number',poNumber);
      const data=await api(url,undefined,searchController.signal);if(serial!==searchSerial)return;
      searchPage=Math.max(1,Number(data.page)||1);searchPages=Math.max(1,Number(data.pages)||1);
      const items=Array.isArray(data.items)?data.items:[];renderCandidates(items);
      message($('drqCandidateStatus'),items.length?'Showing '+items.length+' of '+String(data.total??items.length)+' authorized results.':'No matching authorized records.');
      $('drqCandidatePage').textContent='Page '+searchPage+' of '+searchPages;$('drqCandidatePrevious').disabled=searchPage<=1;$('drqCandidateNext').disabled=searchPage>=searchPages||data.has_more===false;
      $('drqCandidatePagination').hidden=searchPages<=1;
      window.ApexPagination.enhance($('drqCandidatePagination'),{page:searchPage,pages:searchPages,total:data.total,recordLabel:'authorized results',disabled:busy,onPageChange:loadCandidates});
    }catch(exc){
      if(exc.name!=='AbortError'&&serial===searchSerial){message(error,exc.message);message($('drqCandidateStatus'),'Search could not be completed.');$('drqCandidateResults').hidden=true;$('drqCandidatePagination').hidden=true;}
    }finally{if(serial===searchSerial)$('drqCandidateSearchButton').disabled=busy;}
  };
  const startSearch=()=>{committedSearch=value('drqCandidateSearch').trim();loadCandidates(1);};
  $('drqCandidateSearchButton').addEventListener('click',startSearch);
  $('drqCandidateSearch').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();startSearch();}});
  $('drqCandidateClear').addEventListener('click',()=>{fieldValue('drqCandidateSearch','');committedSearch='';resetCandidates();});
  $('drqCandidatePrevious').addEventListener('click',()=>loadCandidates(searchPage-1));
  $('drqCandidateNext').addEventListener('click',()=>loadCandidates(searchPage+1));
  $('drqChangePo')?.addEventListener('click',()=>{kind='pos';fieldValue('drqCandidateSearch','');committedSearch='';searchLabels();resetCandidates();$('drqCandidateSearch').focus();});
  $('drqBackToLines')?.addEventListener('click',()=>{kind='lines';fieldValue('drqCandidateSearch','');committedSearch='';searchLabels();resetCandidates();});
  const collect=()=>{
    message(error);if(requestType==='CELIAC'&&!config.noteBased&&!form.querySelector('[name="box_size"]:checked')){form.querySelector('[data-box-error]').hidden=false;message(error,'Please select Big Box or Small Box.');return null;}if(!form.querySelector('[name="replacement_allowed"]:checked')){form.querySelector('[data-replacement-error]').hidden=false;message(error,'Replacement Allowed is required. Choose Yes or No.');return null;}if(!form.checkValidity()){form.reportValidity();return null;}
    const state=current(),reason=state.edit_reason.trim();
    if(config.mode==='approver'&&!reason){message(error,'A reason for the edit is required.');$('drqEditorReason').focus();return null;}
    let requestedDelivery;try{requestedDelivery=window.ApexDeliveryTiming.collect(form);}catch(exc){message(error,exc.message);return null;}
    const payload={version,edit_reason:reason,remarks:state.remarks,delivery_location:state.delivery_location,requested_delivery:requestedDelivery};
    if(config.noteBased){payload.replacement_allowed=state.replacement_allowed;}else if(requestType==='CELIAC'){
      if(!positiveInteger(areaId)){message(error,'Select an authorized Celiac area.');$('drqCandidateSearch').focus();return null;}
      const legacyBreadUnrecorded=initial.number_of_breads===null&&state.number_of_breads==='';
      if(!state.hospital_name.trim()){
        message(error,'Hospital Name is required.');return null;
      }
      if((!legacyBreadUnrecorded&&!nonnegativeInteger(state.number_of_breads))||!nonnegativeInteger(state.number_of_meals)){
        message(error,'Bread and meal counts must be whole numbers from 0 to 9,223,372,036,854,775,807.');return null;
      }
      if((legacyBreadUnrecorded||BigInt(state.number_of_breads)===0n)&&BigInt(state.number_of_meals)===0n){
        message(error,'Enter a positive Number of Breads or Number of Meals.');return null;
      }
      Object.assign(payload,{area_id:areaId,hospital_name:state.hospital_name,number_of_breads:legacyBreadUnrecorded?null:state.number_of_breads,number_of_meals:state.number_of_meals,box_size:state.box_size,replacement_allowed:state.replacement_allowed});
    }
    if(requestType!=='CELIAC'||config.boundPo){
      if(!lines.length&&requestType!=='CELIAC'){message(error,'Add at least one requested item.');$('drqCandidateSearch').focus();return null;}
      for(const row of lines){
        if(!positiveInteger(keyOf(row))||!positiveInteger(row.requested_qty)){
          message(error,'Enter a positive whole Requested Quantity for each item.');return null;
        }
      }
      if(poLines){
        if(!poNumber&&!config.noteBased){message(error,'Select an authorized PO.');return null;}
        if(requestType==='PO_DELIVERY'){payload.po_number=poNumber;payload.request_mode=state.replacement_allowed==='yes'?'REPLACEMENT_ALLOWED':'ORIGINAL_ONLY';}
        payload.lines=Object.fromEntries(lines.map(row=>[String(row.operations_entry_id),String(row.requested_qty)]));
      }else payload.items=lines.map(row=>({item_id:String(row.item_id),requested_qty:String(row.requested_qty)}));
    }
    if(requestType==='PRIVATE')payload.replacement_allowed=state.replacement_allowed;
    return payload;
  };
  const setBusy=active=>{
    busy=active;editor.setAttribute('aria-busy',String(active));
    for(const control of form.querySelectorAll('button,input,select,textarea')){
      if(active){control.dataset.drqWasDisabled=String(control.disabled);control.disabled=true;}
      else{control.disabled=control.dataset.drqWasDisabled==='true';delete control.dataset.drqWasDisabled;}
    }
    mark();
  };
  const reviewCeliacCalculation=async payload=>{
    if(config.noteBased||requestType!=='CELIAC'||!config.celiacPreviewUrl)return payload;
    const data=await api(config.celiacPreviewUrl,payload);
    if(!data.required)return payload;
    if(!data.token||!Array.isArray(data.rows))throw new Error('The quantity review is incomplete. Reload this request before saving.');
    const dialog=$('drqCeliacCalculationReview'),body=$('drqCeliacCalculationRows');
    if(!dialog||!body)throw new Error('Reload this request to review its calculated quantities.');
    message($('drqCeliacCalculationMessage'),data.message||'These quantities use the denomination values saved with this request. Confirm the calculation before saving.');
    $('drqCeliacCalculationCounts').textContent=[data.number_of_breads==null?'':quantity(data.number_of_breads)+' breads',quantity(data.number_of_meals)+' meals',data.box_size==='BIG_BOX'?'Big Box':'Small Box'].filter(Boolean).join(' · ');
    body.replaceChildren();
    for(const row of data.rows){
      const tr=el('tr');tr.id='drq-celiac-calculation-item-'+String(row.item_id);tr.dataset.itemId=String(row.item_id);
      const code=el('td','mono',row.item_code||'—');if(row.nupco_code)code.append(el('span','cell-secondary',row.nupco_code));
      tr.append(code,el('td','',row.item_name||'—'),el('td','',row.item_category==='BREAD'?'Bread':row.item_category==='MEALS'?'Meals':'Historical'),el('td','quantity-cell',quantity(row.denomination??row.applied_denomination??'—')),el('td','quantity-cell',quantity(row.requested_qty)));
      body.append(tr);
    }
    const accepted=await new Promise(resolve=>{
      dialog.returnValue='';
      dialog.addEventListener('close',()=>resolve(dialog.returnValue==='confirm'),{once:true});
      $('drqCeliacCalculationBack').onclick=()=>dialog.close('cancel');
      $('drqCeliacCalculationConfirm').onclick=()=>dialog.close('confirm');
      dialog.showModal();
    });
    return accepted?{...payload,celiac_calculation_confirmation:data.token}:null;
  };
  const saveChanges=async payload=>{
    const reviewed=await reviewCeliacCalculation(payload);
    if(!reviewed)return false;
    const result=await api(config.saveUrl,reviewed);
    if(result.version===undefined&&result.editor_config?.version===undefined){
      message(notice,'Changes were saved. Reload this request to review the latest version before another action.');
      baseline=JSON.stringify(current());return false;
    }
    version=String(result.version??result.editor_config.version);config.version=version;
    fieldValue('drqEditorReason','');baseline=JSON.stringify(current());message(notice,result.message||'Changes saved to the same Delivery Request.');
    return true;
  };
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy)return;const payload=collect();if(!payload)return;
    message(notice);setBusy(true);
    try{await saveChanges(payload);}catch(exc){message(error,exc.message);}finally{setBusy(false);}
  });
  $('drqEditorResubmit')?.addEventListener('click',async()=>{
    if(busy||!config.resubmitUrl)return;const payload=collect();if(!payload)return;
    const hasChanges=dirty(),remarks=value('drqEditorReason').trim();message(notice);setBusy(true);
    try{
      if(hasChanges&&!await saveChanges(payload))return;
      const result=await api(config.resubmitUrl,{version,remarks});
      baseline=JSON.stringify(current());busy=false;mark();
      window.erpPhase4?.toast?.(result.message||'The same Delivery Request was resubmitted for approval.');
      location.assign(result.redirect_url||config.backUrl);
    }catch(exc){message(error,exc.message);}finally{setBusy(false);}
  });
  form.addEventListener('input',mark);form.addEventListener('change',mark);
  for(const link of editor.querySelectorAll('[data-drq-editor-exit]'))link.addEventListener('click',async event=>{
    if(busy){event.preventDefault();return;}
    if(!dirty())return;
    event.preventDefault();if(await confirmDiscard('Leave without saving your Delivery Request changes?')){baseline=JSON.stringify(current());mark();location.assign(link.href);}
  });
  window.addEventListener('beforeunload',event=>{
    if(window.ApexTabs) return; // The tab guard includes the editor's workspaceDirty state.
    const confirmedWorkspaceLeave=window.ApexWorkspaceSwitch?.getState?.().phase==='navigating';
    if((dirty()||busy)&&!confirmedWorkspaceLeave){event.preventDefault();event.returnValue='';}
  });
  renderLines();searchLabels();baseline=JSON.stringify(current());mark();
})();
