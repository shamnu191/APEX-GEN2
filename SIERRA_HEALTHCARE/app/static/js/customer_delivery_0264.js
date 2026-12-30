/* Source selection only. Allocation, history, review and final actions are owned
   by stock_response_0260.js, the common temporary preparation engine. */
(() => {
  'use strict';
  const root=document.getElementById('stockResponsePage'),config=document.getElementById('stockResponseConfig');
  const panel=document.getElementById('cdSourcePanel'),dialog=document.getElementById('cdSourceDialog');
  if(!root||!config||!panel||!dialog)return;
  const bootstrap=JSON.parse(config.textContent),csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const idFor=value=>String(value).replace(/[^A-Za-z0-9_-]/g,'_');
  const qty=value=>/^\d+$/.test(String(value??''))?BigInt(String(value)):0n;
  const fmt=value=>qty(value).toLocaleString('en-US');
  const tableDefinitions = /* apex-table-definitions */ [{"key":"customer_delivery.source_candidates","module":"Warehouse","module_id":"warehouse","submodule_id":"customer_delivery","label":"Customer Delivery \u00b7 Connect Invoice","permissions":["customer_delivery"],"access_rules":[["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"number","label":"Invoice Number","required":true,"fixed":true,"wrap_allowed":true},{"key":"gr_status","label":"GR Status","required":true,"fixed":true,"wrap_allowed":true},{"key":"action","label":"Action","required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Customer Delivery \u00b7 Connect Source Documents","template":"customer_delivery/prepare.html","mount":"#cdCandidateResults","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js"]}},{"key":"customer_delivery.source_candidates_note","module":"Warehouse","module_id":"warehouse","submodule_id":"customer_delivery","label":"Customer Delivery \u00b7 Connect Delivery Note","permissions":["customer_delivery"],"access_rules":[["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"number","label":"Delivery Note Number","required":true,"fixed":true,"wrap_allowed":true},{"key":"gr_status","label":"GR Status","required":true,"fixed":true,"wrap_allowed":true},{"key":"action","label":"Action","required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Customer Delivery \u00b7 Connect Delivery Note","template":"customer_delivery/prepare.html","mount":"#cdCandidateResults","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js"]}},{"key":"customer_delivery.source_items","module":"Warehouse","module_id":"warehouse","submodule_id":"customer_delivery","label":"Customer Delivery \u00b7 Source Items","permissions":["customer_delivery"],"access_rules":[["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","required":true,"fixed":true,"wrap_allowed":true},{"key":"item","label":"Source / Item","required":true,"fixed":true,"wrap_allowed":true},{"key":"document_qty","label":"Document Qty","required":true,"fixed":true,"wrap_allowed":true},{"key":"outstanding_qty","label":"Outstanding Qty","required":true,"fixed":true,"wrap_allowed":true},{"key":"qty_to_cover","label":"Qty to Cover","required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Customer Delivery \u00b7 Source Items","template":"customer_delivery/prepare.html","mount":"#cdSourcePanel","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js"]}},{"key":"customer_delivery.original_source_items","module":"Warehouse","module_id":"warehouse","submodule_id":"customer_delivery","label":"Customer Delivery \u00b7 Original Source Items","permissions":["customer_delivery"],"access_rules":[["customer_delivery","view"]],"workspaces":["healthcare"],"default_sizing":"source","columns":[{"key":"select","label":"Select","required":true,"fixed":true,"wrap_allowed":true},{"key":"item","label":"Source / Item","required":true,"fixed":true,"wrap_allowed":true},{"key":"document_qty","label":"Document Qty","required":true,"fixed":true,"wrap_allowed":true},{"key":"outstanding_qty","label":"Outstanding Qty","required":true,"fixed":true,"wrap_allowed":true}],"render_context":{"kind":"full-page","label":"Customer Delivery \u00b7 Source Items","template":"customer_delivery/prepare.html","mount":"#cdSourcePanel","blueprint":"customer_delivery","endpoint":"customer_delivery.prepare","scripts":["js/customer_delivery_0264.js"]}}];
  const reference=row=>row.number||row.invoice_number||row.note_ref||row.reference||row.label||String(row.id);
  const params=new URLSearchParams(location.search);
  const booking=String(bootstrap.booking_header_id||''),requestId=String(bootstrap.request_id||''),holdingId=String(bootstrap.holding_id||params.get('holding_id')||''),holdingScope=String(bootstrap.holding_scope||params.get('holding_scope')||'warehouse');
  let kind='INVOICE',chosen=new Map(),candidates=[],context=null,documentContext=null,selected=new Set(),covers=new Map(),planning='',query='',loading=false,lookupPending=false,error='',abort=null,sequence=0,resuming=false,additional=false,arrangement='',reason='',deliveryMethod='',deliveryArrangement=null,sourceStep='source';
  const methodSelections=new Map();
  const key=row=>`${row.kind||kind}:${String(row.id)}`;
  const sources=()=>[...chosen.values()].map(row=>({kind:row.kind,id:String(row.id)}));
  function url(name,params={}){const result=new URL(bootstrap.urls[name],location.origin);for(const [key,value]of Object.entries({booking_header_id:deliveryArrangement?.booking_header_id||context?.booking_header_id||booking,request_id:deliveryArrangement?.request_id||context?.request_id||requestId,holding_id:holdingId,holding_scope:holdingId?holdingScope:'',...params}))if(value!==''&&value!==null&&value!==undefined)result.searchParams.set(key,String(value));return result.href;}
  const btn=(action,label,style='secondary',extra='')=>`<button type="button" class="sr-button sr-button-${style}" data-cd-action="${action}" ${/\bid=/.test(extra)?'':`id="cdAction-${idFor(action)}"`} ${extra}>${label}</button>`;
  function hideEngine(){for(const id of ['srSummary','srSteps','srStage'])document.getElementById(id).hidden=true;panel.hidden=false;}
  function links(){
    const bookingId=deliveryArrangement?.booking_header_id||context?.booking_header_id||booking,relatedRequestId=deliveryArrangement?.request_id||context?.request_id||requestId;
    const href=(value,fallback)=>{const target=new URL(value||fallback,location.origin);if(bookingId)target.searchParams.set('booking_header_id',bookingId);if(relatedRequestId)target.searchParams.set('request_id',relatedRequestId);return target.pathname+target.search;};
    return `<div id="cdCreationLinks" class="cd-creation-links">${bootstrap.create_invoice_url!==false?`<a id="cdCreateInvoice" href="${esc(href(bootstrap.create_invoice_url,'/invoices/add'))}">Create Invoice</a>`:''}${bootstrap.create_delivery_note_url!==false?`<a id="cdCreateDeliveryNote" href="${esc(href(bootstrap.create_delivery_note_url,'/delivery-notes/add'))}">Create Delivery Note</a>`:''}</div>`;
  }
  function chips(){return `<div id="cdSelectedDocuments" class="cd-selected-documents">${[...chosen.values()].map(row=>`<span id="cdSourceChip-${idFor(key(row))}" class="cd-source-chip"><strong>${esc(reference(row))}</strong>${row.connected?'<small>Connected to booking</small>':`<button id="cdRemoveSource-${idFor(key(row))}" type="button" data-cd-action="remove-source" data-source-key="${esc(key(row))}" aria-label="Remove ${esc(reference(row))}">×</button>`}</span>`).join('')}</div>`;}
  function home(){sourceStep='source';hideEngine();panel.innerHTML=`<div class="sr-panel-body"><div class="sr-panel-head"><div><h2>${booking||requestId?'Connect a Delivery Document':'Select Source Document'}</h2><p class="sr-help">${booking||requestId?'Select invoices or delivery notes for the booked delivery. Existing batches load after connection.':'Select invoices or delivery notes to check its items, outstanding quantities and destination.'}</p></div></div><div id="cdSourceKinds" class="cd-source-kinds"><label class="cd-source-kind"><input id="cdSourceKindInvoice" type="radio" name="cdSourceKind" value="INVOICE"${kind==='INVOICE'?' checked':''}>Invoice</label><label class="cd-source-kind"><input id="cdSourceKindNote" type="radio" name="cdSourceKind" value="DELIVERY_NOTE"${kind==='DELIVERY_NOTE'?' checked':''}>Delivery Note</label></div>${chips()}${btn('open-picker',kind==='INVOICE'?'Connect Invoice':'Connect Delivery Note','primary')}${links()}${error?`<p class="sr-coverage-error" role="alert">${esc(error)}</p>`:''}</div>`;}
  function gr(row){const raw=String(row.gr_status??row.gr_received??'No').toUpperCase();return raw==='POD'?'POD':['GR','YES','RECEIVED','TRUE'].includes(raw)?'Yes':'No';}
  let draft=null,page=1,pages=1,total=0;
  const typeName=value=>value==='INVOICE'?'Invoice':'Delivery Note';
  const pending=()=>draft||chosen;
  function selection(){
    document.getElementById('cdDraft').innerHTML=[...pending().values()].map(row=>
      `<span class="cd-source-chip" id="cdPending-${idFor(key(row))}">${typeName(row.kind)} <strong>${esc(reference(row))}</strong>${row.connected?'':`<button type="button" id="cdUncheck-${idFor(key(row))}" data-cd-action="uncheck" data-source-key="${esc(key(row))}" aria-label="Remove ${esc(reference(row))}">×</button>`}</span>`).join('');
  }
  function results(){
    selection();
    const host=document.getElementById('cdCandidateResults');
    host.replaceChildren();
    if(loading){host.innerHTML=window.ApexModuleLoading?.localCard('Delivery',true).outerHTML || '<p role="status">Checking documents…</p>';return;}
    if(error)host.innerHTML=`<p class="cd-error" role="alert">${esc(error)}</p>`;
    if(!query)return;
    if(!candidates.length){if(!error)host.innerHTML=`<p>No matching ${typeName(kind)} records.</p>`;return;}
    host.insertAdjacentHTML('beforeend',`<table id="cdCandidateTable" class="erp-table sr-table cd-candidate-table" data-layout-key="${kind==='INVOICE'?'customer_delivery.source_candidates':'customer_delivery.source_candidates_note'}" data-layout-defaults="source" data-no-auto-pagination="true">
    <thead id="cdCandidateHead"><tr><th id="cdCandidateNumberHeader" scope="col" data-layout-column="number">${typeName(kind)} Number</th><th id="cdCandidateGrHeader" scope="col" data-layout-column="gr_status">GR Status</th><th id="cdCandidateActionHeader" scope="col" data-layout-column="action">Select</th></tr></thead>
    <tbody id="cdCandidateRows">${candidates.map(row=>{
      const k=key(row),uid=idFor(k);
      return `<tr id="cdCandidate-${uid}"><td data-layout-column="number"><label for="cdConnectSource-${uid}">${esc(reference(row))}</label></td><td data-layout-column="gr_status">${kind==='INVOICE'?gr(row):'—'}</td><td data-layout-column="action"><input id="cdConnectSource-${uid}" type="checkbox" data-cd-check="${esc(k)}"${pending().has(k)?' checked':''}${row.connectable===false||pending().get(k)?.connected?' disabled':''}></td></tr>`;
    }).join('')}</tbody></table><div class="cd-paging">${btn('previous','Previous','quiet',page===1?'disabled':'')}<span>${total} results · ${page} / ${pages}</span>${btn('next','Next','quiet',page>=pages?'disabled':'')}</div>`);
  }
  function count(){
    const field=document.getElementById('cdSourceQuery'),n=pending().size;
    document.getElementById('cdSourceCount').textContent=`${n} document${n===1?'':'s'} selected`;
    document.getElementById('cdConnectSources').disabled=!n||loading;
    document.getElementById('cdSearchSources').disabled=loading||!field.value.trim();
    field.disabled=loading;
    dialog.querySelectorAll('input[name="cdKind"],#cdDraft button').forEach(el=>el.disabled=loading);
    panel.querySelectorAll('[data-cd-action="prepare-stock"]').forEach(button=>button.disabled=loading);if(!loading&&context&&document.getElementById('cdReviewError'))recalc();
  }
  async function search(wanted=1){
    if(loading)return;
    query=document.getElementById('cdSourceQuery').value.trim();candidates=[];error='';
    if(!query){results();count();return;}
    loading=true;lookupPending=true;const seq=++sequence;abort?.abort();abort=new AbortController();results();count();
    try{
      const data=await window.ApexDocumentLookup.request(url('sources',{kind,q:query,picker:'multi',page:wanted}),{signal:abort.signal});
      if(seq!==sequence)return;
      candidates=(data.rows||[]).map(row=>({...row,id:String(row.id),kind:row.kind||kind}));
      page=data.page;pages=data.pages;total=data.total;
    }catch(err){if(seq===sequence&&err.name!=='AbortError')error=err.message;}
    finally{if(seq===sequence){loading=false;lookupPending=false;results();count();}}
  }
  function closePicker(){
    if(loading){sequence++;abort?.abort();loading=false;lookupPending=false;root.setAttribute('aria-busy','false');}
    draft=null;dialog.close();count();
  }
  function openPicker(){
    if(loading)return;
    if(!draft)draft=new Map(chosen);
    sequence++;abort?.abort();query='';candidates=[];error='';
    const label=typeName(kind),field=document.getElementById('cdSourceQuery');
    dialog.querySelectorAll('input[name="cdKind"]').forEach(el=>el.checked=el.value===kind);
    document.getElementById('cdSourceTitle').textContent='Select delivery documents';
    document.getElementById('cdSourceQueryLabel').textContent=label+' Number';
    document.getElementById('cdSearchSources').textContent='Search';
    field.value='';field.placeholder='Search by reference';field.maxLength=kind==='INVOICE'?160:40;field.setAttribute('aria-label',label+' Number');
    results();count();if(!dialog.open)dialog.showModal();field.focus();
  }
  dialog.addEventListener('change',event=>{
    const el=event.target;
    if(el.name==='cdKind'){kind=el.value;openPicker();return;}
    if(!el.dataset.cdCheck||!draft||loading)return;
    const row=candidates.find(r=>key(r)===el.dataset.cdCheck);
    if(!row||draft.get(key(row))?.connected)return;
    if(el.checked)draft.set(key(row),row);else draft.delete(key(row));
    error='';dialog.querySelector('.cd-error')?.remove();selection();count();
  });
  function normalized(data){const body=data.context||data.preparation||data;return {...body,mode:body.mode||bootstrap.mode||'DIRECT',urls:{...bootstrap.urls,...(body.urls||{})},sources:(body.sources||[...chosen.values()]).map(row=>({...row,kind:row.kind||kind,id:String(row.id),number:reference(row)})),booking_header_id:body.booking_header_id||booking||null,request_id:body.request_id||requestId||null,holding_id:body.holding_id||holdingId||null,holding_scope:body.holding_scope||holdingScope,allowed:body.allowed!==false,group_allowed:body.group_allowed!==false,lines:(body.lines||[]).map(line=>({...line,key:String(line.key||`${line.source_kind||line.kind}:${line.document_id||line.source_id}:${line.line_id||line.id}`),source_kind:line.source_kind||line.kind,document_id:String(line.document_id||line.source_id),line_id:String(line.line_id||line.id),requested_qty:String(line.requested_qty??line.quantity??line.effective_qty??0),outstanding_qty:String(line.outstanding_qty??line.pending_qty??line.remaining_eligible_qty??line.quantity??0)}))};}
  // One fetch hydrates the authorized sources, live balances and any protected plan.
  async function connect(){
    if(loading||!pending().size)return;
    const next=new Map(pending()),seq=++sequence;
    abort?.abort();abort=new AbortController();
    loading=true;lookupPending=false;error='';results();count();root.setAttribute('aria-busy','true');
    try{
      const payload={sources:[...next.values()].map(r=>({kind:r.kind,id:String(r.id)})),
        booking_header_id:booking||null, request_id:requestId||null, holding_id:holdingId||null,
        holding_scope:holdingId?holdingScope:null};
      const data=await window.ApexDocumentLookup.request(url('source_data'),{signal:abort.signal,timeoutMs:25000,
        method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(payload)});
      if(seq!==sequence)return;
      const prior=new Set(context?.lines?.map(l=>l.key)||[]);
      context=normalized(data);documentContext=context;
      chosen=new Map(context.sources.map(row=>[key(row),{...next.get(key(row)),...row}]));
      deliveryArrangement=null;deliveryMethod=String(context.delivery_method||'').toUpperCase();methodSelections.clear();
      planning='';additional=false;arrangement='';reason='';resuming=false;
      const old=covers,previous=selected;
      selected=new Set();covers=new Map();
      for(const line of context.lines){
        const seen=prior.has(line.key)&&old.has(line.key);
        covers.set(line.key,seen?old.get(line.key):line.outstanding_qty);
        if(maxLine(line)>0n&&(!seen||previous.has(line.key)))selected.add(line.key);
      }
      draft=null;dialog.close();connectedDocuments();
    }catch(err){if(seq===sequence&&err.name!=='AbortError'){error=err.message;if(!dialog.open){if(documentContext)connectedDocuments();else home();}}}
    finally{if(seq===sequence){loading=false;root.setAttribute('aria-busy','false');if(dialog.open)results();count();}}
  }
  const ordinary=()=>context&&!context.booking_header_id&&!context.request_id&&!context.holding_id&&!context.delivery_arrangement_selection_required&&!establishedPlans().length;
  function itemGroups(){
    const grouped=new Map();
    for(const line of context.lines){
      const k=line.item_id+'-'+line.uom_key;
      if(!grouped.has(k))grouped.set(k,[]);
      grouped.get(k).push(line);
    }
    return grouped;
  }
  function recalc(){
    let ok=false,invalid=false;
    const errors=[];
    for(const [id,lines] of itemGroups()){
      let sum=0n;
      for(const l of lines){
        if(!selected.has(l.key))continue;
        const value=String(covers.get(l.key)??'');
        const bad=!/^[0-9]+$/.test(value)||qty(value)<1n||qty(value)>maxLine(l);
        document.getElementById('cdCoverLine-'+idFor(l.key))?.setAttribute('aria-invalid',String(bad));
        if(bad){invalid=true;errors.push(l.document_number+' · '+l.line_ref+' — enter 1 to '+fmt(l.outstanding_qty)+' '+l.uom);}
        else{sum+=qty(value);ok=true;}
      }
      const n=document.getElementById('cdTotal-'+idFor(id));
      if(n)n.textContent=fmt(sum);
    }
    const errorBox=document.getElementById('cdReviewError');
    if(errorBox){errorBox.hidden=!invalid;errorBox.textContent=errors.join(' ');}
    const next=document.getElementById('cdContinue');
    if(next)next.disabled=!ok||invalid;
    const go=document.getElementById('cdPrepareStock');
    if(go)go.disabled=invalid;
  }
  function itemsTable(editable){
    return `<div id="cdConnectedDocumentItems" class="cd-items"><div class="cd-item-head"><span>Item Code</span><span>Item Name</span><span>UOM</span><span>Total Qty to Transfer</span></div>${[...itemGroups()].map(([id,lines])=>{
      const line=lines[0];
      return `<details id="cdItem-${idFor(id)}" class="cd-item"><summary><strong>${esc(line.item_code)}</strong><span>${esc(line.item_name)}</span><span>${esc(line.uom)}</span><b id="cdTotal-${idFor(id)}"></b></summary>
        <div class="cd-splits">${lines.map(l=>{
          const k=idFor(l.key),on=selected.has(l.key),enabled=editable&&maxLine(l)>0n;
          return `<div class="cd-split" id="cdConnectedLine-${k}">
            <label><input id="cdInclude-${k}" type="checkbox" data-cd-line="${esc(l.key)}"${on?' checked':''}${enabled?'':' disabled'}><span>${typeName(l.source_kind)} <strong>${esc(l.document_number)}</strong><small>${esc(l.line_ref)}${l.po_line?' · PO line '+esc(l.po_line):''}</small></span></label>
            <span>Outstanding <strong>${fmt(l.outstanding_qty)}</strong></span>
            <label>Included <input id="cdCoverLine-${k}" class="sr-qty-input" inputmode="numeric" type="text" data-cd-cover="${esc(l.key)}" value="${on?esc(covers.get(l.key)):'0'}"${enabled&&on?'':' disabled'}></label>
          </div>`;
        }).join('')}</div></details>`;
    }).join('')}</div><p id="cdReviewError" class="sr-coverage-error" role="alert" hidden></p>`;
  }
  function connectedDocuments(original=false){
    sourceStep=original?'items':'connected';hideEngine();
    panel.innerHTML=`<div class="sr-panel-body"><div class="sr-panel-head"><div><h2 id="cdConnectedDocumentsTitle">${original?'Original Delivery':'Selected documents'}</h2><p class="sr-help">${ordinary()?'Expand an item to review or change the quantities included from each line.':'Review document balances. The linked delivery plan controls the stock to pick.'}</p></div>${btn('open-picker','Add more','secondary')}</div>${chips()}${sourceFacts(context.request||{})}${itemsTable(ordinary())}${error?`<p class="sr-coverage-error" role="alert">${esc(error)}</p>`:''}</div>
      <footer class="sr-footer">${btn(original?'source-back':'document-back','← Back','quiet')}<div class="sr-footer-right">${original?btn('continue','Continue to Delivery Date →','primary','id="cdContinue"'):btn('prepare-stock','Continue to Stock Preparation →','primary','id="cdPrepareStock"')}</div></footer>`;
    recalc();
  }
  function useConnected(){
    if(!context)return;
    if(context.delivery_arrangement_selection_required){arrangementSelection();return;}
    if(qty(context.missing_source_qty)>0n){error=fmt(context.missing_source_qty)+' booked units still need a document connection.';connectedDocuments();return;}
    if((context.allocation_complete||establishedPlans().length)&&(context.booking_header_id||context.request_id)){window.ApexStockPreparation.begin(context);return;}
    if(context.delivery_method_required!==false&&!deliveryMethod)methodSelection();else requirements();
  }
  function removeSource(k){
    if(loading||chosen.get(k)?.connected)return;
    chosen.delete(k);deliveryArrangement=null;methodSelections.clear();resuming=false;
    if(!chosen.size||!context){context=null;documentContext=null;deliveryMethod='';home();return;}
    // Rebuild the direct pick locally. Re-resolve any booking dependencies on the server.
    if(!ordinary()){context=null;documentContext=null;home();connect();return;}
    context.lines=context.lines.filter(l=>chosen.has(l.source_kind+':'+l.document_id));
    context.sources=[...chosen.values()];
    context.request.document_numbers=context.sources.map(reference).join(', ');
    context.request.document_dates=[...new Set(context.lines.map(l=>l.document_date))].join(', ');
    for(const key of selected)if(!context.lines.some(l=>l.key===key))selected.delete(key);
    connectedDocuments(deliveryMethod==='ORIGINAL');
    // Refresh authority and the destination when a fallback source was removed.
    connect();
  }
  async function prepare(autoOnly=false){
    if(!chosen.size||loading)return;
    loading=true;count();error='';root.setAttribute('aria-busy','true');
    const seq=++sequence;abort?.abort();abort=new AbortController();
    try{
      const data=await window.ApexDocumentLookup.request(url('source_data'),{signal:abort.signal,timeoutMs:25000,method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify({sources:sources(),booking_header_id:deliveryArrangement?.booking_header_id||context?.booking_header_id||booking||null,request_id:deliveryArrangement?.request_id||context?.request_id||requestId||null,holding_id:holdingId||null,holding_scope:holdingId?holdingScope:null,auto_connections_only:autoOnly})});
      if(seq!==sequence)return;
      context=normalized(data);chosen=new Map(context.sources.map(row=>[key(row),row]));
      selected=new Set();covers=new Map();planning='';resuming=false;additional=false;arrangement='';reason='';deliveryMethod=String(context.delivery_method||'').toUpperCase();methodSelections.clear();dialog.close();
      if(context.delivery_arrangement_selection_required){arrangementSelection();return;}
      if(qty(context.missing_source_qty)>0n){error=`${fmt(context.missing_source_qty)} booked units still need an Invoice or Delivery Note connection. Existing valid invoice connections are preserved.`;home();return;}
      if((context.allocation_complete||context.plans?.length)&&(context.booking_header_id||context.request_id)){window.ApexStockPreparation.begin(context);return;}
      if(context.delivery_method_required!==false&&!deliveryMethod)methodSelection();else requirements();
    }catch(err){if(seq===sequence&&err.name!=='AbortError')error=err.message;}
    finally{if(seq===sequence){loading=false;root.setAttribute('aria-busy','false');if(error){if(dialog.open)results();else if(documentContext)connectedDocuments();else home();}count();}}
  }
  function maxLine(line){return qty(line.outstanding_qty);}
  function eligibleLine(line){if(!additional)return maxLine(line)>0n;const allowed=(context.arrangements||context.replacement_arrangements||[]).find(row=>String(row.id)===arrangement);return !!allowed&&(allowed.line_keys||[]).map(String).includes(line.key);}
  function keepEligibleSelections(){for(const line of context.lines)if(selected.has(line.key)&&!eligibleLine(line))selected.delete(line.key);if(selected.size<2)planning='';}
  function sourceFacts(r){
    const fields=[['po','PO Number',r.po_number||context.po_number||'Not applicable'],['internal-po','Internal PO Number',r.internal_po],['celiac-note','Delivery Note Number',r.celiac_note_reference],['customer','Customer / Facility',r.hospital||r.customer_name||context.customer_name||'—'],['destination','Destination',context.destination_name||r.destination||'—'],['documents','Document Number',r.document_numbers],['dates','Document Date',r.document_dates],['facility','Facility Name',r.facility_name],['facility-type','Facility Type',r.facility_type],['city','City',r.city],['area','Area',r.area],['reference','Customer Reference',r.celiac_note_reference?'':r.customer_reference]];
    return `<div id="cdSourceFacts" class="cd-source-facts">${fields.filter(([, ,value])=>value).map(([id,label,value])=>`<span id="cdSourceFact-${id}"><small>${esc(label)}</small><strong>${esc(value)}</strong></span>`).join('')}</div>`;
  }
  function arrangementSelection(){
    sourceStep='arrangement';hideEngine();
    const rows=context.related_delivery_arrangements||[];
    panel.innerHTML=`<div class="sr-panel-body">${chips()}<div class="sr-panel-head"><div><h2 id="cdArrangementTitle">Select Related Delivery Arrangement</h2><p class="sr-help">Choose the actual booking or approved Delivery Request for this delivery.</p></div></div><div id="cdRelatedArrangements" class="cd-related-arrangements">${rows.map(row=>btn('select-delivery-arrangement',`${esc(row.reference)}<small>${(row.methods||[]).map(method=>method==='ORIGINAL'?'Original Delivery':'Replacement Delivery').join(' · ')}</small>`,'secondary',`id="cdRelatedArrangement-${idFor(row.key)}" data-arrangement-key="${esc(row.key)}"`)).join('')}</div></div><footer class="sr-footer">${btn('document-back','← Back','quiet')}</footer>`;
  }
  function methodSelection(){
    sourceStep='method';hideEngine();
    const options=[['ORIGINAL','cdMethodOriginal','Original Delivery','Deliver the selected original items within their outstanding quantities.'],['REPLACEMENT','cdMethodReplacement','Replacement Delivery','Select original or alternative stock and manage Qty to Cover separately.']];
    panel.innerHTML=`<div class="sr-panel-body"><div class="sr-panel-head"><div><h2 id="cdDeliveryMethodTitle">Choose Delivery Method</h2><p class="sr-help">Select the delivery method for the connected document.</p></div></div>${chips()}${btn('open-picker','Add more','quiet')}${sourceFacts(context.request||{})}<div id="cdDeliveryMethods" class="sr-methods" role="group" aria-labelledby="cdDeliveryMethodTitle">${options.map(([method,id,label,hint])=>`<button type="button" id="${id}" class="sr-method${deliveryMethod===method?' is-selected':''}" data-cd-action="delivery-method" data-delivery-method="${method}" aria-pressed="${deliveryMethod===method}"${method==='REPLACEMENT'&&context.allowed===false?' disabled':''}><strong>${label}</strong><small>${hint}</small></button>`).join('')}</div></div><footer class="sr-footer">${btn('document-back','← Back','quiet')}</footer>`;
  }
  function chooseDeliveryMethod(method){
    if(!['ORIGINAL','REPLACEMENT'].includes(method)||(method==='REPLACEMENT'&&context.allowed===false))return;
    if(deliveryMethod&&deliveryMethod!==method)methodSelections.set(deliveryMethod,{selected:new Set(selected),covers:new Map(covers),planning,additional,arrangement,reason});
    if(deliveryMethod!==method){
      const saved=methodSelections.get(method);
      if(saved){selected=new Set(saved.selected);covers=new Map(saved.covers);planning=saved.planning;additional=saved.additional;arrangement=saved.arrangement;reason=saved.reason;}
      else if(!ordinary()||method!=='ORIGINAL'){planning='';additional=false;arrangement='';reason='';covers=new Map(context.lines.filter(line=>selected.has(line.key)).map(line=>[line.key,line.outstanding_qty]));}
    }
    deliveryMethod=method;if(method==='ORIGINAL'){additional=false;planning='';if(!ordinary())for(const line of context.lines)if(selected.has(line.key))covers.set(line.key,line.outstanding_qty);}
    keepEligibleSelections();requirements();
  }
  function establishedPlans(){return context.preparation_groups||context.plans||[];}
  function plannedRequirements(){
    sourceStep='items';hideEngine();
    panel.innerHTML=`<div class="sr-panel-body"><div class="sr-panel-head"><div><h2 id="cdApprovedItemsTitle">Approved Delivery Arrangement</h2><p class="sr-help">The approved delivery methods and source lines are preserved.</p></div></div>${chips()}${sourceFacts(context.request||{})}<div id="cdApprovedPlans">${establishedPlans().map(plan=>`<article id="cdApprovedPlan-${idFor(plan.key)}" class="sr-info"><strong>${String(plan.method).toUpperCase()==='ORIGINAL'?'Original Delivery':'Replacement Delivery'}</strong>${(plan.originals||[]).map(original=>{const line=context.lines.find(row=>row.key===String(original.key));return `<p id="cdApprovedPlanLine-${idFor(plan.key)}-${idFor(original.key)}">${esc(line?.item_name||original.key)} · ${fmt(original.qty_to_cover??original.covered_qty)} units</p>`;}).join('')}</article>`).join('')}</div></div><footer class="sr-footer">${btn('document-back','← Back','quiet')}<div class="sr-footer-right">${btn('continue','Continue to Delivery Date →','primary','id="cdContinue"')}</div></footer>`;
  }
  function requirements(){
    if(establishedPlans().length){plannedRequirements();return;}
    if(!deliveryMethod){methodSelection();return;}
    if(deliveryMethod==='ORIGINAL'&&ordinary()){connectedDocuments(true);return;}
    sourceStep='items';hideEngine();const r=context.request||{},replacement=deliveryMethod==='REPLACEMENT';
    const arranged=replacement?(context.arrangements||context.replacement_arrangements||[]):[];
    const eligible=context.lines.filter(eligibleLine),allSelected=eligible.length&&eligible.every(line=>selected.has(line.key));
    panel.innerHTML=`<div class="sr-panel-body"><div class="sr-panel-head"><div><h2 id="cdSourceItemsTitle">Select Source Document Items</h2><p class="sr-help">${replacement?'Choose the applicable items and Qty to Cover. Physical replacement stock is selected after the Delivery Date.':'Choose the original items to deliver. Select their actual quantities from available stock after the Delivery Date.'}</p></div><span id="cdSelectedDeliveryMethod" class="sr-method-label">${replacement?'Replacement Delivery':'Original Delivery'}</span></div>${chips()}${btn('open-picker','Add more','quiet')}${links()}${sourceFacts(r)}${arranged.length?`<div id="cdAdditionalSection" class="cd-additional"><label><input id="cdAdditional" type="checkbox"${additional?' checked':''}> Additional physical replacement shipment against an existing arrangement</label><p class="sr-help">Use an authorized arrangement to send further physical stock with zero additional coverage.</p><div id="cdAdditionalFields" class="cd-additional-fields"${additional?'':' hidden'}><label class="sr-field"><span>Replacement Arrangement</span><select id="cdArrangement"><option value="">Select arrangement</option>${arranged.map(row=>`<option value="${esc(row.id)}"${String(row.id)===arrangement?' selected':''}>${esc(row.reference||row.arrangement_ref||row.id)}</option>`).join('')}</select></label><label class="sr-field"><span>Reason for Additional Shipment</span><textarea id="cdAdditionalReason" rows="2" maxlength="2000">${esc(reason)}</textarea></label></div></div>`:''}<div class="sr-table-wrap"><table id="cdSourceItemsTable" class="erp-table sr-table" data-layout-key="${replacement?'customer_delivery.source_items':'customer_delivery.original_source_items'}" data-layout-defaults="source" data-no-auto-pagination="true"><thead id="cdSourceItemsHead"><tr><th id="cdSourceItemsSelectHeader" data-layout-column="select" class="sr-select"><input id="cdSelectAll" type="checkbox" aria-label="Select all applicable source items"${allSelected?' checked':''}></th><th id="cdSourceItemsItemHeader" data-layout-column="item">Source / Item</th><th id="cdSourceItemsDocumentHeader" data-layout-column="document_qty" class="sr-number">Document Qty</th><th id="cdSourceItemsOutstandingHeader" data-layout-column="outstanding_qty" class="sr-number">Outstanding Qty</th>${replacement?'<th id="cdSourceItemsCoverageHeader" data-layout-column="qty_to_cover" class="sr-number">Qty to Cover</th>':''}</tr></thead><tbody id="cdSourceItemsRows">${context.lines.map(line=>{const checked=selected.has(line.key),eligible=eligibleLine(line);return `<tr id="cdSourceItem-${idFor(line.key)}"><td data-layout-column="select" class="sr-select"><input id="cdSelectLine-${idFor(line.key)}" type="checkbox" data-cd-line="${esc(line.key)}" aria-label="Select ${esc(line.item_name)}"${checked?' checked':''}${eligible?'':' disabled'}></td><td data-layout-column="item"><strong>${esc(line.item_name||line.item_code)}</strong><small>${esc([line.document_number||line.source_reference,line.item_code,line.po_line?`PO Line ${line.po_line}`:''].filter(Boolean).join(' · '))}</small></td><td data-layout-column="document_qty" class="sr-number">${fmt(line.requested_qty)}</td><td data-layout-column="outstanding_qty" class="sr-number">${fmt(line.outstanding_qty)}</td>${replacement?`<td data-layout-column="qty_to_cover" class="sr-number"><input id="cdCoverLine-${idFor(line.key)}" type="text" inputmode="numeric" pattern="[0-9]*" class="sr-qty-input" data-cd-cover="${esc(line.key)}" aria-label="Qty to Cover for ${esc(line.item_name)}" value="${checked?esc(covers.get(line.key)||'0'):''}"${checked&&!additional?'':' disabled'}></td>`:''}</tr>`;}).join('')}</tbody></table></div>${replacement&&selected.size>1?`<div id="cdReplacementPlanning" class="sr-planning" role="group" aria-labelledby="cdPlanningTitle"><strong id="cdPlanningTitle">Replacement planning</strong><label class="sr-radio-choice"><input id="cdPlanningGroup" type="radio" name="cdPlanning" value="group"${planning==='group'?' checked':''}${context.group_allowed?'':' disabled'}>Group by Group</label><label class="sr-radio-choice"><input id="cdPlanningItem" type="radio" name="cdPlanning" value="item"${planning==='item'?' checked':''}>Item by Item</label></div>`:''}<p id="cdRequirementsError" class="sr-coverage-error" role="status" hidden></p></div><footer class="sr-footer">${btn('source-back','← Back','quiet')}<div class="sr-footer-right">${btn('continue','Continue to Delivery Date →','primary','id="cdContinue"')}</div></footer>`;validate();
  }
  function selectedPlanning(){return deliveryMethod==='ORIGINAL'||selected.size===1?'item':planning;}
  function validate(){
    if(establishedPlans().length)return true;
    const errors=[];if(!deliveryMethod)errors.push('Choose Original Delivery or Replacement Delivery.');if(!selected.size)errors.push('Select at least one source document item.');
    for(const line of context.lines.filter(line=>selected.has(line.key))){const value=String(covers.get(line.key)??'');if(!/^\d+$/.test(value)||qty(value)>(additional?0n:maxLine(line))||(!additional&&qty(value)<1n))errors.push(`${line.item_name}: ${deliveryMethod==='ORIGINAL'?'no eligible original quantity remains.':'enter a permitted Qty to Cover.'}`);}
    if(deliveryMethod==='REPLACEMENT'&&selected.size>1&&!['group','item'].includes(planning))errors.push('Choose Group by Group or Item by Item.');
    if(planning==='group'&&(!context.group_allowed||selected.size<2))errors.push('Group by Group requires at least two applicable items.');
    if(additional&&(!arrangement||!reason.trim()))errors.push('Choose the existing arrangement and enter the additional shipment reason.');
    if(additional&&context.lines.some(line=>selected.has(line.key)&&!eligibleLine(line)))errors.push('Select only source lines belonging to the chosen replacement arrangement.');
    const node=document.getElementById('cdRequirementsError');if(node){node.hidden=!errors.length;node.textContent=errors.join(' ');}const next=document.getElementById('cdContinue');if(next)next.disabled=!!errors.length;return !errors.length;
  }
  function proceed(){
    if(!validate())return;
    const choices={selected:[...selected],covers:Object.fromEntries(covers),planning:establishedPlans().length?'item':selectedPlanning(),delivery_method:deliveryMethod||null,additional_shipment:additional,arrangement_id:arrangement||null,additional_reason:reason.trim()};
    context={...context,...choices};if(resuming)window.ApexStockPreparation.resume(choices);else window.ApexStockPreparation.begin(context,choices);
  }
  function reset(){sequence++;abort?.abort();dialog.close();draft=null;loading=false;lookupPending=false;query='';candidates=[];kind='INVOICE';chosen=new Map();context=null;documentContext=null;selected=new Set();covers=new Map();planning='';error='';resuming=false;additional=false;arrangement='';reason='';deliveryMethod='';deliveryArrangement=null;methodSelections.clear();for(const row of bootstrap.connected_sources||[])chosen.set(key(row),{...row,id:String(row.id),connected:true});home();const params=new URLSearchParams(location.search),initial=bootstrap.initial_source||{kind:params.get('source_kind'),id:params.get('source_id')};if(initial.kind&&initial.id){kind=initial.kind;chosen.set(key(initial),{...initial,...chosen.get(key(initial)),id:String(initial.id)});if(booking||requestId||holdingId)prepare();else connect();}else if(chosen.size)prepare(true);else if(booking||requestId)openPicker();}
  root.addEventListener('apex:delivery-source-reset',reset);
  root.addEventListener('apex:delivery-requirements',event=>{context=event.detail.context;selected=new Set(event.detail.selected);covers=new Map(Object.entries(event.detail.covers));planning=event.detail.planning;deliveryMethod=String(context.delivery_method||deliveryMethod||'').toUpperCase();additional=context.additional_shipment===true;arrangement=String(context.arrangement_id||'');reason=context.additional_reason||'';resuming=true;requirements();});
  function click(event){
    const control=event.target.closest('[data-cd-action]');if(!control||control.disabled)return;const action=control.dataset.cdAction;event.preventDefault();
    if(action==='open-picker')openPicker();else if(action==='close-picker')closePicker();else if(action==='search')search();else if(action==='connect')connect();else if(action==='previous')search(page-1);
    else if(action==='next')search(page+1);
    else if(action==='uncheck'){if(!loading&&draft&&!draft.get(control.dataset.sourceKey)?.connected){draft.delete(control.dataset.sourceKey);error='';results();count();}}
    else if(action==='prepare-stock'){if(!loading)useConnected();}
    else if(action==='continue')proceed();else if(action==='delivery-method')chooseDeliveryMethod(control.dataset.deliveryMethod);
    else if(action==='select-delivery-arrangement'){const actual=(context.related_delivery_arrangements||[]).find(row=>row.key===control.dataset.arrangementKey);if(actual){deliveryArrangement=actual;prepare();}}
    else if(action==='source-back'){if(context.delivery_method_required!==false)methodSelection();else home();}
    else if(action==='document-back')home();
    else if(action==='remove-source')removeSource(control.dataset.sourceKey);
  }
  root.addEventListener('click',click);dialog.addEventListener('click',click);
  dialog.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.id==='cdSourceQuery'){event.preventDefault();search();}});
  dialog.addEventListener('input',event=>{if(event.target.id==='cdSourceQuery'&&!loading){query='';candidates=[];error='';results();count();}});
  dialog.addEventListener('cancel',event=>{event.preventDefault();closePicker();});
  root.addEventListener('change',event=>{
    const input=event.target;
    if(input.name==='cdSourceKind'){kind=input.value;home();openPicker();}
    else if(input.matches('.cd-split [data-cd-line]')){
      const key=input.dataset.cdLine,q=document.getElementById('cdCoverLine-'+idFor(key));
      if(input.checked){selected.add(key);q.value=covers.get(key);}else{selected.delete(key);q.value='0';}
      q.disabled=!input.checked;recalc();
    }
    else if(input.matches('[data-cd-line]')){const line=context.lines.find(row=>row.key===input.dataset.cdLine);if(input.checked){selected.add(line.key);if(!covers.has(line.key))covers.set(line.key,additional?'0':line.outstanding_qty);}else selected.delete(line.key);if(selected.size<2)planning='';requirements();}
    else if(input.id==='cdSelectAll'){for(const line of context.lines){if(input.checked&&eligibleLine(line)){selected.add(line.key);covers.set(line.key,additional?'0':line.outstanding_qty);}else selected.delete(line.key);}if(selected.size<2)planning='';requirements();}
    else if(input.name==='cdPlanning'){planning=input.value;validate();}
    else if(input.id==='cdAdditional'){additional=input.checked;for(const line of context.lines)if(selected.has(line.key))covers.set(line.key,additional?'0':line.outstanding_qty);keepEligibleSelections();requirements();}
    else if(input.id==='cdArrangement'){arrangement=input.value;keepEligibleSelections();requirements();}
  });
  root.addEventListener('input',event=>{const input=event.target;if(input.matches('[data-cd-cover]')){covers.set(input.dataset.cdCover,input.value);if(input.closest('.cd-split'))recalc();else validate();}else if(input.id==='cdAdditionalReason'){reason=input.value;validate();}});
  window.addEventListener('pagehide',()=>{sequence++;abort?.abort();dialog.close();chosen.clear();context=null;selected.clear();covers.clear();methodSelections.clear();deliveryArrangement=null;deliveryMethod='';reason='';panel.replaceChildren();});
})();
