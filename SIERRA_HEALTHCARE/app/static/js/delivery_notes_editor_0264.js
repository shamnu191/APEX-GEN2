(() => {
  'use strict';
  const {config,$,esc,quantity,amount,date,error,url,api,key,facts,table,pager}=window.DN;
  if ($('dnEditor').dataset.editorBound) return;
  $('dnEditor').dataset.editorBound = 'true';
  for (const name of ['dnPoQuery', 'dnItemQuery', 'dnPoItemQuery']) {
    const field=$(name);
    if(field)field.placeholder='Press Enter to search · '+field.placeholder;
  }
  let appliedPo = '', appliedItem = '', appliedPoLine = '';
  const amending=config.mode==='amend';
  const note=config.note||{};
  let selectedPo=note.operations_order_id?String(note.operations_order_id):null;
  let poText=note.po_number||'',bookingId=note.source_booking_header_id?String(note.source_booking_header_id):null;
  let selectedMode=amending?note.po_mode:null,poMetadata=null;
  let lines=new Map(),sources=new Map(),editing=new Set(),review=null,reviewPayload=null;
  let draftEpoch=0,requestKey=key(),dirty=false,saving=false,poSequence=0,lineSequence=0,itemSequence=0;
  let sourcePage=1,sourceSize=10,poPage=1,poSize=10;
  const identity=row=>String(row.operations_line_id||row.item_id);
  const mode=()=>selectedMode;

  function changed(){draftEpoch++;dirty=true;review=null;reviewPayload=null;$('dnConfirm').disabled=true;}
  function setStep(number){
    document.querySelectorAll('[data-dn-step]').forEach(node=>node.hidden=Number(node.dataset.dnStep)!==number);
    for(let i=1;i<=3;i++){
      const indicator=$('dnStep'+i);indicator.classList.toggle('is-current',i===number);
      if(i===number)indicator.setAttribute('aria-current','step');else indicator.removeAttribute('aria-current');
    }
    error('dnEditorError',null);
    document.querySelector(`[data-dn-step="${number}"] h2`)?.scrollIntoView({block:'nearest'});
  }
  function details(){
    return {note_date:$('dnDate').value,customer_name:$('dnCustomer').value.trim(),
      facility_name:$('dnFacility').value.trim(),city:$('dnCity').value.trim(),
      area:$('dnArea').value.trim(),customer_reference:$('dnReference').value.trim(),
      destination:$('dnDestination').value.trim(),remarks:$('dnRemarks').value,
      po_mode:mode(),operations_order_id:selectedPo,source_booking_header_id:bookingId};
  }
  function buildPayload(){
    if(!mode())throw Error('Choose With PO or Without PO.');
    if(!$('dnDate').value)throw Error('Enter the Delivery Note Date.');
    if(mode()==='WITH_PO'&&!selectedPo)throw Error('Select a Sales PO.');
    if(mode()==='WITHOUT_PO'&&!$('dnCustomer').value.trim())throw Error('Enter the customer name for this delivery.');
    if(editing.size)throw Error('Save or cancel each open item edit before continuing.');
    const rows=[...lines.values()].map(row=>({item_id:String(row.item_id),
      operations_line_id:row.operations_line_id?String(row.operations_line_id):null,
      delivery_note_line_id:row.delivery_note_line_id?String(row.delivery_note_line_id):null,
      quantity:quantity(row.quantity,amending),...(row.source_fingerprint?{source_fingerprint:row.source_fingerprint}:{})}));
    if(!rows.some(row=>BigInt(row.quantity)>0n))throw Error('Add at least one item with a positive quantity.');
    const value={...details(),lines:rows};
    if(amending){value.expected_version=note.version;value.reason=$('dnAmendReason').value.trim();if(!value.reason)throw Error('Enter an amendment reason.');}
    return value;
  }
  function renderAdded(){
    const rows=[...lines.entries()];$('dnAddedSection').hidden=!rows.length;
    $('dnItemsContinue').disabled=saving||!rows.some(([,row])=>BigInt(row.quantity)>0n);
    $('dnAddedCount').textContent=`${rows.filter(([,row])=>BigInt(row.quantity)>0n).length} items · ${amount(rows.reduce((sum,[,row])=>sum+BigInt(row.quantity),0n))} units`;
    $('dnAddedItems').innerHTML=table('dnAddedTable','selected',['source','item',...(amending?['previous','minimum']:[]),'quantity','actions'],rows.map(([id,row])=>
      `<tr id="dnAdded-${esc(id)}" data-source-id="${esc(id)}"><td>${esc(row.line_number||row.item_code)}${row.line_number?`<small>${esc(row.item_code)}</small>`:''}</td><td>${esc(row.item_name)}</td>${amending?`<td class="dn-number">${amount(row.previous_qty||0)}</td><td class="dn-number">${amount(row.delivered_qty||0)}</td>`:''}<td class="dn-number">${editing.has(id)?`<input id="dnEditQty-${esc(id)}" type="text" inputmode="numeric" value="${esc(row.quantity)}" aria-label="Revised quantity for ${esc(row.item_name)}">`:amount(row.quantity)}</td><td><div class="dn-line-actions">${editing.has(id)?`<button id="dnSaveEdit-${esc(id)}" type="button" class="btn btn-secondary" data-edit-save="${esc(id)}">Save</button><button id="dnCancelEdit-${esc(id)}" type="button" class="btn btn-secondary" data-edit-cancel="${esc(id)}">Cancel</button>`:`<button id="dnEdit-${esc(id)}" type="button" class="btn btn-secondary" data-edit="${esc(id)}">Edit</button><button id="dnRemove-${esc(id)}" type="button" class="btn btn-secondary" data-remove="${esc(id)}" ${BigInt(row.delivered_qty||0)>0n?'disabled title="This item supports a recorded delivery"':''}>Remove</button>`}</div></td></tr>`));
  }
  function renderSources(rows){
    sources=new Map(rows.map(row=>[identity(row),row]));
    const withPo=mode()==='WITH_PO';
    $('dnSourceItems').innerHTML=table('dnSourceTable',withPo?'po_items':'master_items',[withPo?'line':'code','item',...(withPo?['remaining']:[]),'quantity','actions'],rows.map(row=>{
      const id=identity(row),available=row.available_qty??row.remaining_qty;
      return `<tr id="dnSource-${esc(id)}" data-source-id="${esc(id)}"><td>${esc(withPo?row.line_number:row.item_code)}</td><td>${esc(row.item_name)}<small>${withPo?esc(row.item_code):''} · NUPCO ${esc(row.nupco_shared_code||'—')} · Trade ${esc(row.nupco_code||'—')}</small></td>${withPo?`<td class="dn-number" title="Available for this Delivery Note: ${esc(amount(available))}">${amount(row.remaining_qty)}</td>`:''}<td><input id="dnAddQty-${esc(id)}" type="text" inputmode="numeric" autocomplete="off" aria-label="Delivery Note quantity for ${esc(row.item_name)}"></td><td><button id="dnAdd-${esc(id)}" type="button" class="btn btn-secondary" data-add="${esc(id)}" ${withPo&&BigInt(available||0)<=0n?'disabled':''}>＋ Add</button></td></tr>`;
    }));
  }
  function applyMetadata(data){
    const source=data.order||{};poMetadata=source;
    poText=source.po_number||source.external_po_number||poText;
    $('dnChosenPo').textContent=poText?'PO '+poText:'';
    $('dnPoFacts').innerHTML=facts([['PO Number',poText],['Customer Name',source.customer_name],['Facility Name',source.facility_name],
      ['Facility Type',source.facility_type],['Area',source.area],['City',source.city],['Delivery Mode',source.delivery_mode],
      ['Delivery Destination',source.destination],['Sales Representative',source.sales_representative],['PO Type',source.po_type]]);
    $('dnPoMetadata').hidden=false;$('dnDeliveryDetails').hidden=false;
    if(!amending){
      for(const [id,value] of [['dnCustomer',source.customer_name],['dnFacility',source.facility_name],['dnArea',source.area],['dnCity',source.city],['dnDestination',source.destination]])$(id).value=value||'';
    }
  }
  async function searchPo(page=1,query=appliedPo){
    poPage=page;const sequence=++poSequence;$('dnSearchPo').disabled=true;
    try{
      const data=await api(config.urls.orders+'?'+new URLSearchParams({q:query,page:String(page),per_page:String(poSize)}));
      if(sequence!==poSequence)return;
      appliedPo=query;

      $('dnPoResults').innerHTML=(data.results||[]).map(row=>`<button id="dnChoosePo-${esc(row.id)}" type="button" data-po-id="${esc(row.id)}" data-po-text="${esc(row.po_number||row.text)}">${esc(row.po_number||row.text)}${row.facility_name?`<small>${esc(row.facility_name)}</small>`:''}</button>`).join('')||'<p class="dn-help">No eligible Sales PO was found.</p>';
      $('dnPoPagination').innerHTML=pager('dnPoPager',data,poSize);
    }catch(exc){if(sequence===poSequence)error('dnEditorError',exc);}finally{$('dnSearchPo').disabled=amending;}
  }
  async function loadPo(page=1,query=appliedPoLine){
    if(!selectedPo)return;sourcePage=page;const sequence=++lineSequence;
    $('dnSourceItems').innerHTML=window.ApexModuleLoading?.localCard('PO Items',true).outerHTML || '<p class="dn-empty">Loading PO items…</p>';
    try{
      const params=new URLSearchParams({q:query,page:String(page),per_page:String(sourceSize)});
      if(bookingId)params.set('booking_header_id',bookingId);
      const data=await api(url('order_lines',selectedPo)+'?'+params);
      if(sequence!==lineSequence)return;
      appliedPoLine=query;

      renderSources(data.results||[]);applyMetadata(data);
      $('dnSourcePagination').innerHTML=pager('dnItemsPager',data,sourceSize);
      const bookings=data.bookings||[];$('dnBookingLabel').hidden=!bookings.length;
      $('dnBooking').innerHTML='<option value="">No existing booking</option>'+bookings.map(row=>`<option value="${esc(row.id)}" ${String(row.id)===bookingId?'selected':''}>${esc(row.reference)}</option>`).join('');
      $('dnBooking').disabled=amending;
    }catch(exc){if(sequence===lineSequence)error('dnEditorError',exc);}
  }
  async function searchItems(page=1,query=appliedItem){
    sourcePage=page;const sequence=++itemSequence;$('dnSearchItems').disabled=true;
    $('dnSourceItems').innerHTML=window.ApexModuleLoading?.localCard('Item Master',true).outerHTML || '<p class="dn-empty">Loading Item Master…</p>';
    try{
      const data=await api(config.urls.items+'?'+new URLSearchParams({q:query,page:String(page),per_page:String(sourceSize)}));
      if(sequence!==itemSequence)return;
      appliedItem=query;
      renderSources(data.results||[]);$('dnSourcePagination').innerHTML=pager('dnItemsPager',data,sourceSize);
    }catch(exc){if(sequence===itemSequence)error('dnEditorError',exc);}finally{$('dnSearchItems').disabled=false;}
  }
  function setupItems(){
    const withPo=mode()==='WITH_PO';
    $('dnPoSearchSection').hidden=!withPo;$('dnItemSearchSection').hidden=withPo;
    $('dnDeliveryDetails').hidden=withPo&&!selectedPo;
    document.querySelectorAll('[data-dn-manual]').forEach(node=>node.hidden=withPo);
    $('dnCustomer').required=!withPo;
    $('dnPoItemQuery').disabled=!selectedPo;$('dnSearchPoItems').disabled=!selectedPo;
    $('dnPoMetadata').hidden=!withPo||!selectedPo;
    $('dnItemsInstruction').textContent=withPo?'Choose a Sales PO, then add the required quantities.':'Enter the delivery details and add products from Item Master.';
    if(amending){$('dnPoQuery').disabled=true;$('dnSearchPo').disabled=true;}
    if(withPo&&selectedPo&&amending)void loadPo(sourcePage);
    if(!withPo&&!sources.size)$('dnSourceItems').innerHTML='<p class="dn-empty">Press Enter to search</p>';
    renderAdded();
  }
  async function chooseMode(value){
    if(amending)return;
    if(selectedMode&&selectedMode!==value){
      if(lines.size&&!(await window.erpDiscard('Changing the creation method clears the items added to this unsaved Delivery Note. Continue?'))){
        $(selectedMode==='WITH_PO'?'dnWithPo':'dnWithoutPo').checked=true;return;
      }
      ++poSequence;++itemSequence;++lineSequence;
      appliedPo=appliedItem=appliedPoLine='';
      lines.clear();editing.clear();sources.clear();selectedPo=null;poMetadata=null;poText='';bookingId=null;
      $('dnChosenPo').textContent='';$('dnPoResults').innerHTML='';$('dnPoPagination').innerHTML='';$('dnSourceItems').innerHTML='<p class="dn-empty">Select a Sales PO to view its eligible items.</p>';$('dnSourcePagination').innerHTML='';
      if(value==='WITHOUT_PO')for(const id of ['dnCustomer','dnFacility','dnCity','dnArea','dnDestination'])$(id).value='';
    }
    selectedMode=value;$(value==='WITH_PO'?'dnWithPo':'dnWithoutPo').checked=true;sourcePage=1;changed();setupItems();setStep(2);
    $(value==='WITH_PO'?'dnPoQuery':'dnCustomer').focus();
  }
  function renderReview(data){
    review=data;const record=data.review;
    $('dnReviewFacts').innerHTML=facts([['Delivery Note Number',record.note_ref],['Date',date(record.note_date)],
      ['Customer Name',record.customer_name],['Facility Name',record.facility_name],['City',record.city],['Area',record.area],
      ['Delivery Destination',record.destination],['Customer Reference',record.customer_reference],
      ['Sales PO',record.po_number||poText||'Without PO'],['Total Quantity',amount(record.total_qty)],['Remarks',record.remarks]]);
    $('dnReviewItems').innerHTML=table('dnReviewTable','review',['source','item',...(amending?['previous']:[]),'quantity',...(amending?['difference']:[])],record.lines.map(row=>
      `<tr id="dnReviewLine-${esc(row.delivery_note_line_id||row.operations_line_id||row.item_id)}"><td>${esc(row.line_number||row.item_code)}</td><td>${esc(row.item_name)}<small>${esc(row.item_code)}</small></td>${amending?`<td class="dn-number">${amount(row.previous_qty)}</td>`:''}<td class="dn-number">${amount(row.quantity)}</td>${amending?`<td class="dn-number">${amount(row.difference)}</td>`:''}</tr>`));
    $('dnReviewReason').textContent=record.reason?'Amendment reason: '+record.reason:'';$('dnConfirm').disabled=false;setStep(3);
  }
  function bindPager(id,load,sizeName){
    $(id).addEventListener('click',event=>{const button=event.target.closest('[data-dn-page]');if(button&&!button.disabled)void load(Number(button.dataset.dnPage));});
    $(id).addEventListener('keydown',event=>{if(event.key!=='Enter'||!event.target.matches('[data-dn-page-size]'))return;event.preventDefault();if(event.repeat||event.isComposing)return;const value=Number(event.target.value);if(!Number.isInteger(value)||value<1||value>100){error('dnEditorError','Enter a page size from 1 to 100.');return;}if(sizeName==='po')poSize=value;else sourceSize=value;void load(1);});
  }
  for(const [id,value]of [['dnWithPo','WITH_PO'],['dnWithoutPo','WITHOUT_PO']])$(id).addEventListener('click',()=>chooseMode(value));
  $('dnItemsBack').addEventListener('click',()=>setStep(1));
  $('dnReviewBack').addEventListener('click',()=>{review=null;$('dnConfirm').disabled=true;setStep(2);});
  for (const [id, load] of [['dnPoQuery',searchPo], ['dnItemQuery',searchItems], ['dnPoItemQuery',loadPo]]) {
    ApexEnter.bind($(id), () => load(1, $(id).value.trim()));
  }
  bindPager('dnPoPagination',searchPo,'po');bindPager('dnSourcePagination',page=>mode()==='WITH_PO'?loadPo(page):searchItems(page),'source');
  $('dnPoResults').addEventListener('click',async event=>{
    const choice=event.target.closest('[data-po-id]');if(!choice)return;
    if(selectedPo&&selectedPo!==choice.dataset.poId&&lines.size&&!(await window.erpDiscard('Changing the Sales PO clears the items added to this unsaved Delivery Note. Continue?')))return;
    if(selectedPo!==choice.dataset.poId){lines.clear();editing.clear();bookingId=null;}
    ++poSequence;appliedPoLine='';
    selectedPo=choice.dataset.poId;poText=choice.dataset.poText;$('dnPoResults').innerHTML='';$('dnPoPagination').innerHTML='';$('dnPoQuery').value=poText;$('dnPoItemQuery').value='';
    $('dnPoItemQuery').disabled=false;$('dnSearchPoItems').disabled=false;changed();renderAdded();void loadPo();
  });
  $('dnBooking').addEventListener('change',async ()=>{
    if(lines.size&&!(await window.erpConfirm({title:"Change Selection",message:'Changing the source booking clears the added items. Continue?',confirmText:"Change Selection"}))){$('dnBooking').value=bookingId||'';return;}
    bookingId=$('dnBooking').value||null;lines.clear();editing.clear();changed();renderAdded();
    ++lineSequence;sources.clear();appliedPoLine='';
    $('dnSourcePagination').replaceChildren();
    $('dnSourceItems').innerHTML='<p class="dn-empty">Press Enter to search for items in this booking.</p>';
    $('dnPoItemQuery').focus();
  });
  $('dnSourceItems').addEventListener('click',event=>{
    const button=event.target.closest('[data-add]');if(!button)return;
    try{
      const id=button.dataset.add,row=sources.get(id);if(!row)throw Error('Search for this item again.');
      const qty=quantity($('dnAddQty-'+id).value),previous=lines.get(id),combined=BigInt(previous?.quantity||0)+BigInt(qty);
      if(lines.size>=500&&!lines.has(id))throw Error('A Delivery Note can contain up to 500 items.');
      if(mode()==='WITH_PO'&&row.available_qty!=null&&combined>BigInt(row.available_qty)&&!amending)throw Error('The quantity exceeds the amount available for this Delivery Note.');
      lines.set(id,{...row,...previous,quantity:combined.toString(),source_fingerprint:row.source_fingerprint});
      $('dnAddQty-'+id).value='';editing.delete(id);changed();renderAdded();error('dnEditorError',null);
    }catch(exc){error('dnEditorError',exc);}
  });
  $('dnAddedItems').addEventListener('click',event=>{
    const button=event.target.closest('button');if(!button)return;
    try{
      if(button.dataset.edit){editing.add(button.dataset.edit);renderAdded();$('dnEditQty-'+button.dataset.edit).focus();}
      else if(button.dataset.editCancel){editing.delete(button.dataset.editCancel);renderAdded();}
      else if(button.dataset.editSave){const id=button.dataset.editSave,row=lines.get(id),qty=quantity($('dnEditQty-'+id).value,amending);if(BigInt(qty)<BigInt(row.delivered_qty||0))throw Error('The revised quantity cannot be below recorded delivery coverage.');row.quantity=qty;editing.delete(id);changed();renderAdded();}
      else if(button.dataset.remove){const id=button.dataset.remove,row=lines.get(id);if(BigInt(row.delivered_qty||0)>0n)throw Error('This item supports a recorded delivery.');if(amending&&row.delivery_note_line_id)row.quantity='0';else lines.delete(id);editing.delete(id);changed();renderAdded();}
      error('dnEditorError',null);
    }catch(exc){error('dnEditorError',exc);}
  });
  $('dnItemsContinue').addEventListener('click',async()=>{
    if(saving)return;saving=true;$('dnItemsContinue').disabled=true;
    try{const value=buildPayload(),epoch=draftEpoch,data=await api(amending?url('amend_preview',note.id):config.urls.preview,value);if(epoch!==draftEpoch)return;reviewPayload=value;requestKey=key();renderReview(data);}
    catch(exc){error('dnEditorError',exc);}finally{saving=false;renderAdded();}
  });
  $('dnConfirm').addEventListener('click',async()=>{
    if(saving||!review||!reviewPayload)return;saving=true;$('dnConfirm').disabled=true;$('dnReviewBack').disabled=true;
    try{const data=await api(amending?url('amend_confirm',note.id):config.urls.create,{...reviewPayload,request_key:requestKey,review_token:review.review_token});dirty=false;window.ApexWorkspaceSwitch?.markClean(document.getElementById('apexMainContent'));location.assign(data.url);}
    catch(exc){error('dnEditorError',exc);$('dnConfirm').disabled=false;$('dnReviewBack').disabled=false;saving=false;}
  });
  $('dnEditor').addEventListener('input',event=>{if(!event.target.closest('#dnSourceItems,#dnPoSearchSection,#dnItemSearchSection,#dnSourcePagination'))changed();});
  $('dnEditor').addEventListener('submit',event=>event.preventDefault());
  document.addEventListener('apex:workspace-before-leave',event=>{if(dirty)event.preventDefault();});
  window.addEventListener('beforeunload',event=>{if(!window.ApexTabs&&dirty){event.preventDefault();event.returnValue='';}});
  if(amending){
    for(const [id,value]of [['dnCustomer',note.customer_name],['dnFacility',note.facility_name],['dnCity',note.city],['dnArea',note.area],['dnDestination',note.destination],['dnReference',note.customer_reference],['dnRemarks',note.remarks]])$(id).value=value||'';
    $(note.po_mode==='WITH_PO'?'dnWithPo':'dnWithoutPo').checked=true;
    for(const row of note.lines)lines.set(identity(row),{...row,delivery_note_line_id:String(row.id),quantity:row.effective_qty,previous_qty:row.effective_qty});
    setupItems();setStep(2);
  }
})();
