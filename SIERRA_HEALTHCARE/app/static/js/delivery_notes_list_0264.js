(() => {
  'use strict';
  const {config,$,esc,amount,date,error,url,api,key,facts,table,statuses}=window.DN;
  let state={filters:{...config.filters},selected:config.selected_id,detail:null,rows:[],preferences:null,page:1,pages:1,per_page:10,total:0};
  let generation=0,detailGeneration=0,summaryGeneration=0,full=false,cancelRequest=null;
  let listAbort=null,detailAbort=null,historyAbort=null,summaryAbort=null,summaryKey=null;
  const fieldValue=(row,name)=>name==='note_date'?date(row[name]):name.endsWith('_qty')?amount(row[name]):({delivery_status:row.delivery_label,po_status:row.po_label,invoice_status:row.invoice_label}[name]??row[name]??'—');
  function query(){return new URLSearchParams(Object.entries(state.filters).filter(([,value])=>value!==''&&value!=null));}
  function syncUrl(){const params=query();if(state.selected)params.set('selected',state.selected);history.replaceState(null,'',`${config.urls.home}?${params}`);}
  function cardHTML(row){const pref=state.preferences,labels=Object.fromEntries(pref.fields_available.map(field=>[field.id,field.label]));return `<button id="dnCard-${esc(row.id)}" type="button" class="dn-card ${state.selected===row.id?'is-selected':''}" data-note-id="${esc(row.id)}" aria-pressed="${state.selected===row.id}"><strong>${esc(row.note_ref)}</strong><div class="dn-card-metadata">${pref.fields.map((field,index)=>`<div class="dn-card-field" style="--dn-field-width:${pref.column_widths[index]}px"><small>${esc(labels[field]||field)}</small><span>${esc(fieldValue(row,field))}</span></div>`).join('')}</div>${statuses(row)}</button>`;}
  function registerRowHTML(row){return `<tr id="dnRegisterRow-${esc(row.id)}"><td><button id="dnRegisterSelect-${esc(row.id)}" type="button" class="btn btn-secondary" data-note-id="${esc(row.id)}">${esc(row.note_ref)}</button></td><td>${esc(date(row.note_date))}</td><td>${esc(row.customer_name)}</td><td>${esc(row.area)}</td><td class="dn-number">${amount(row.total_qty)}</td><td class="dn-number">${amount(row.delivered_qty)}</td><td class="dn-number">${amount(row.pending_qty)}</td><td>${statuses(row)}</td></tr>`;}
  function renderSummary(){const summary=state.summary||{};$('dnSummary').innerHTML=[['notes','Delivery Notes'],['document_qty','Current Qty'],['pending_qty','Pending Delivery'],['awaiting_po','Awaiting PO'],['uninvoiced_physical_qty','Uninvoiced Physical Qty'],['fully_reconciled','Fully Reconciled']].map(([key,label])=>`<div id="dnSummary-${key}"><small>${esc(label)}</small><strong>${esc(key.endsWith('_qty')?amount(summary[key]):summary[key]??0)}</strong></div>`).join('');}
  function summaryQuery(){const params=query();for(const key of ['page','per_page','selected'])params.delete(key);params.sort();return params.toString();}
  function invalidateSummary(){summaryKey=null;summaryGeneration++;summaryAbort?.abort();summaryAbort=null;}
  async function loadSummary(){
    if($('dnSummaryPanel').hidden)return;
    const requested=summaryQuery();if(summaryKey===requested&&state.summary)return;
    summaryAbort?.abort();const controller=new AbortController();summaryAbort=controller;const current=++summaryGeneration;
    $('dnSummary').replaceChildren(window.ApexModuleLoading?.localCard('Delivery Summary') || 'Loading Delivery Summary…');
    try{const data=await api(`${config.urls.summary}?${requested}`,undefined,{signal:controller.signal});if(current!==summaryGeneration||requested!==summaryQuery()||$('dnSummaryPanel').hidden)return;state.summary=data.summary;summaryKey=requested;renderSummary();}
    catch(exc){if(exc.name!=='AbortError'&&current===summaryGeneration&&!$('dnSummaryPanel').hidden)$('dnSummary').innerHTML=`<p class="dn-error">${esc(exc.message)}</p><button id="dnRetrySummary" class="btn btn-secondary" type="button">Retry summary</button>`;}
    finally{if(summaryAbort===controller)summaryAbort=null;}
  }
  function renderCards(){
    $('dnRecords').innerHTML=state.rows.map(cardHTML).join('')||'<p class="dn-empty">No Delivery Notes match the current filters.</p>';
    $('dnCount').textContent=`${state.total.toLocaleString()} notes`;
    const columns=['note_ref','note_date','customer_name','area','total_qty','delivered_qty','pending_qty','statuses'];
    if(full)$('dnFullTable').innerHTML=table('dnRegisterTable','register',columns,state.rows.map(registerRowHTML));
    renderPagination();
  }
  function renderPagination(){
    const start=Math.max(1,Math.min(state.page-4,state.pages-9)),end=Math.min(state.pages,start+9);
    for(const id of ['dnPagination','dnFullPagination']){
      const button=(label,page,suffix,disabled=false)=>`<button id="${id}-${suffix}" type="button" data-page="${page}" ${disabled?'disabled':''} ${page===state.page&&suffix.startsWith('page-')?'aria-current="page"':''}>${label}</button>`;
      const pageButtons=Array.from({length:end-start+1},(_,n)=>n+start).map(page=>button(page,page,'page-'+page)).join('');
      $(id).innerHTML=`<div class="dn-pagination"><span class="dn-filter-count">${state.total?((state.page-1)*state.per_page+1):0}–${Math.min(state.page*state.per_page,state.total)} of ${state.total.toLocaleString()}</span>${button('First',1,'first',state.page===1)}${button('‹',state.page-1,'previous',state.page===1)}${pageButtons}${button('›',state.page+1,'next',state.page===state.pages)}${button('Last',state.pages,'last',state.page===state.pages)}<label for="${id}Size">Rows<input id="${id}Size" data-per-page type="number" min="1" max="100" value="${state.per_page}" aria-label="Rows per page; press Enter"></label></div>`;
    }
  }
  function renderPreferences(){
    const pref=state.preferences;
    $('dnCardFields').innerHTML=pref.fields.map((field,index)=>`<div class="dn-card-field-edit" data-index="${index}"><label for="dnCardField-${index}" class="sr-only">Card field ${index+1}</label><select id="dnCardField-${index}" data-card-field>${pref.fields_available.map(option=>`<option value="${esc(option.id)}" ${option.id===field?'selected':''}>${esc(option.label)}</option>`).join('')}</select><label for="dnCardWidth-${index}" class="sr-only">Width in pixels</label><input id="dnCardWidth-${index}" type="number" data-card-width min="${pref.min_column_width}" max="${pref.max_column_width}" value="${pref.column_widths[index]}" aria-label="Field width in pixels"><span>px</span><button type="button" data-card-move="-1" ${index===0?'disabled':''} aria-label="Move field up">↑</button><button type="button" data-card-move="1" ${index===pref.fields.length-1?'disabled':''} aria-label="Move field down">↓</button><button type="button" data-card-remove ${pref.fields.length===1?'disabled':''} aria-label="Remove card field">×</button></div>`).join('');
    $('dnAddCardField').disabled=pref.fields.length>=pref.max_fields;
  }
  function collectPreferences(){const rows=[...$('dnCardFields').querySelectorAll('[data-index]')];return {fields:rows.map(row=>row.querySelector('[data-card-field]').value),column_widths:rows.map(row=>Number(row.querySelector('[data-card-width]').value)),version:state.preferences.version};}
  async function load(){
    const current=++generation;listAbort?.abort();const controller=new AbortController();listAbort=controller;
    if(summaryKey!==summaryQuery())invalidateSummary();
    const read=window.ApexModuleLoading?.begin({host:$('dnRecords'),key:'delivery-notes-list',label:'Delivery Notes'});
    const scroll=$('dnRecords').scrollTop;error('dnPageError',null);$('dnRecords').setAttribute('aria-busy','true');
    try{const data=await api(`${config.urls.list}?${query()}`,undefined,{signal:controller.signal});if(current!==generation)return;state={...state,...data,rows:data.results,preferences:data.preferences};state.filters.page=data.page;state.filters.per_page=data.per_page;
      renderCards();renderPreferences();syncUrl();
      const link=$('dnExport');
      if(link){const applied=query();for(const key of ['page','per_page','selected']) applied.delete(key);link.href=config.urls.export+'?'+applied;link.removeAttribute('aria-disabled');}$('dnRecords').scrollTop=scroll;loadSummary();}
    catch(exc){if(exc.name!=='AbortError'&&current===generation)error('dnPageError',exc);}finally{read?.done();if(current===generation)$('dnRecords').setAttribute('aria-busy','false');if(listAbort===controller)listAbort=null;}
  }
  function refList(references,target){return references.map(ref=>target==='invoice'?`<a href="${esc(config.urls.invoice_home)}?selected=${encodeURIComponent(ref.id)}">${esc(ref.reference)}</a>`:esc(ref.reference)).join(', ')||'—';}
  function renderDetail(note){
    let actions='';
    if(note.actions.prepare_transfer){const endpoint=new URL(config.urls.transfer_prepare,location.origin);endpoint.searchParams.set('source_kind','DELIVERY_NOTE');endpoint.searchParams.set('source_id',note.id);actions+=`<a id="dnPrepareTransfer" class="btn btn-primary" href="${esc(endpoint.pathname+endpoint.search)}">Prepare Transfer Out</a>`;}
    for(const [eligible,mode,label]of [['connect_po','PO','Connect PO'],['connect_invoice','INVOICE','Connect Invoice'],['convert_invoice','CONVERT','Convert to Invoice']])if(note.actions[eligible])actions+=`<a id="dnAction-${eligible}" class="btn btn-secondary" href="${esc(url('reconcile',note.id))}?mode=${mode}">${label}</a>`;
    if(note.actions.manage_connections)actions+='<button id="dnManageConnections" class="btn btn-secondary" type="button">Manage Connections</button>';
    if(note.actions.amend)actions+=`<a id="dnAmendItems" class="btn btn-secondary" href="${esc(url('amend',note.id))}">Amend Items</a>`;
    if(note.actions.download_pdf)actions+=`<a id="dnDownloadPdf" class="btn btn-secondary" href="${esc(url('pdf',note.id))}">Download PDF</a>`;
    if(note.actions.cancel)actions+='<button id="dnOpenCancel" class="btn iv-danger" type="button">Cancel Outstanding</button>';
    const itemRows=note.lines.map(line=>`<tr id="dnItem-${esc(line.id)}"><td>${esc(line.item_code)}<small>${esc(line.line_ref)}</small></td><td>${esc(line.item_name)}${line.line_number?`<small>PO Line ${esc(line.line_number)}</small>`:''}</td><td class="dn-number">${amount(line.issued_qty)}</td><td class="dn-number">${amount(line.amendment_qty_delta)}</td><td class="dn-number">${amount(line.cancelled_qty)}</td><td class="dn-number">${amount(line.effective_qty)}</td><td class="dn-number">${amount(line.delivered_qty)}</td><td class="dn-number">${amount(line.pending_qty)}</td></tr>`);
    const physicalRows=note.physical_rows.map(row=>`<tr id="dnPhysical-${esc(row.delivery_physical_id)}"><td>${esc(row.transfer_ref)}<small>${date(row.transfer_date)}</small></td><td>${esc(row.item_name)}<small>${esc(row.item_code)}</small></td><td>${esc(row.batch||'—')}<small>MFG ${date(row.mfg_date)} · EXP ${date(row.exp_date)}</small></td><td>${row.method==='ORIGINAL'?'Original Items':'Replacement Items'}</td><td class="dn-number">${amount(row.physical_qty)}</td><td class="dn-number">${amount(row.returned_qty)}</td><td class="dn-number">${amount(row.net_qty)}</td><td class="dn-number">${amount(row.assigned_qty)}</td><td class="dn-number">${amount(row.available_qty)}</td></tr>`);
    const connections=[...note.po_connections.map(row=>`<details id="dnPoConnection-${esc(row.id)}"><summary>${esc(row.reference)} · PO ${esc(row.po_number)} · ${row.method==='ORIGINAL'?'Original Items':'Replacement Items'}</summary><p>${esc(row.remarks)}</p>${config.permissions.reconcile&&row.status!=='REVOKED'?`<a id="dnUpdatePoConnection-${esc(row.id)}" class="btn btn-secondary" href="${esc(url('reconcile',note.id))}?mode=PO&amp;po_connection_id=${encodeURIComponent(row.id)}">Update PO Connection</a>`:''}${table('dnPoTargets-'+row.id,'po_connections',['item','qty'],row.targets.map(target=>`<tr id="dnPoCoverage-${esc(target.id)}"><td>Line ${esc(target.line_number)} · ${esc(target.item_name)}</td><td>${amount(target.covered_qty)}</td></tr>`))}</details>`),
      ...note.invoice_connections.map(row=>`<details id="dnInvoiceConnection-${esc(row.id)}"><summary>${esc(row.reference)} · ${row.method==='ORIGINAL'?'Original Items':'Replacement Items'} · ${date(row.created_at)}</summary><p>${esc(row.remarks)}</p>${table('dnInvoiceTargets-'+row.id,'invoice_connections',['invoice','qty'],row.targets.map(target=>`<tr id="dnInvoiceCoverage-${esc(target.id)}"><td><a href="${esc(config.urls.invoice_home)}?selected=${encodeURIComponent(target.invoice_id)}">${esc(target.invoice_number)}</a></td><td>${amount(target.covered_qty)}</td></tr>`))}</details>`)].join('');
    $('dnDetail').dataset.previewRecord=note.id;
    $('dnDetail').innerHTML=`<header class="dn-detail-head"><div><h2>${esc(note.note_ref)}</h2><p>${esc(note.customer_name)}</p>${statuses(note)}</div><div class="dn-detail-actions">${actions}</div></header><dl class="dn-facts">${facts([['Delivery Note Date',date(note.note_date)],['Facility Name',note.facility_name],['City',note.city],['Area',note.area],['Customer Reference',note.customer_reference],['Delivery Destination',note.destination],['Original PO',note.po_number||'Without PO'],['Linked Sales POs',(note.po_references||[]).map(row=>row.reference).join(', ')],['Net Physical Qty',amount(note.physical_qty)],['Uninvoiced Physical Qty',amount(note.uninvoiced_physical_qty)],['Uninvoiced Original PO Qty',amount(note.outstanding_commitment_qty)]])}<div><dt>Transfer Outs</dt><dd>${refList(note.transfer_refs)}</dd></div><div><dt>Invoices</dt><dd>${refList(note.invoice_refs,'invoice')}</dd></div></dl>
      <section class="dn-section"><h3>Document Items</h3><div class="table-wrap">${table('dnDetailItems','items',['code','item','issued','amended','cancelled','effective','delivered','pending'],itemRows)}</div></section>
      <section class="dn-section"><h3>Physical Deliveries</h3><div class="table-wrap">${table('dnDetailPhysical','physical',['transfer','item','batch','method','physical','returned','net','assigned','available'],physicalRows)}</div><p class="dn-help">Replacement deliveries retain their actual item quantities separately from the Delivery Note quantities they cover.</p></section>
      <section class="dn-section" hidden id="dnProof" data-proof-note="${esc(note.id)}"></section>
      <section class="dn-section"><h3>PO &amp; Invoice Connections</h3>${connections||'<p class="dn-help">No later connections have been recorded.</p>'}</section><section class="dn-section"><h3>Remarks</h3><p>${esc(note.remarks||'—')}</p></section>
      <section class="dn-section"><details id="dnHistory"><summary id="dnHistoryToggle">History</summary><div id="dnHistoryBody"></div></details></section>`;
    window.ApexDeliveryNoteProof?.mount($('dnProof'),note);
    $('dnHistory').addEventListener('toggle',()=>{if($('dnHistory')?.open)loadHistory();else historyAbort?.abort();});
  }
  function historyHTML(rows){return rows.map(row=>`<li id="dnHistory-${esc(row.id)}"><strong>${esc(row.action.replaceAll('_',' '))}</strong><small>${esc(row.reference)} · ${esc(row.actor)} · ${date(row.created_at)}</small>${row.reason?`<p>${esc(row.reason)}</p>`:''}<details id="dnHistoryChanges-${esc(row.id)}"><summary>Recorded changes</summary><pre>${esc(JSON.stringify({before:row.before,after:row.after},null,2))}</pre></details></li>`).join('');}
  async function loadHistory(before=null){
    const panel=$('dnHistory'),target=$('dnHistoryBody'),selected=String(state.selected),version=detailGeneration;
    if(!panel?.open||(!before&&panel.dataset.loaded==='true'))return;
    historyAbort?.abort();const controller=new AbortController();historyAbort=controller;
    if(!before)target.innerHTML='<p role="status">Loading history…</p>';
    try{const data=await api(url('history',selected)+(before?'?before='+encodeURIComponent(before):''),undefined,{signal:controller.signal});if(version!==detailGeneration||String(state.selected)!==selected||!panel.isConnected||!panel.open)return;
      if(before){target.querySelector('ol')?.insertAdjacentHTML('beforeend',historyHTML(data.rows));target.querySelector('[data-history-more]')?.remove();}
      else target.innerHTML=`<ol class="dn-history">${historyHTML(data.rows)}</ol>`;
      if(data.next_before)target.insertAdjacentHTML('beforeend',`<button id="dnHistoryMore" data-history-more="${esc(data.next_before)}" type="button" class="btn btn-secondary">Load more history</button>`);
      panel.dataset.loaded='true';
    }catch(exc){if(exc.name!=='AbortError'&&version===detailGeneration&&panel.isConnected)target.innerHTML=`<p class="dn-error">${esc(exc.message)}</p><button id="dnRetryHistory" class="btn btn-secondary" type="button">Retry history</button>`;}
    finally{if(historyAbort===controller)historyAbort=null;}
  }
  async function selectNote(identity){
    window.ApexDeliveryNoteProof?.clear();
    const current=++detailGeneration;detailAbort?.abort();historyAbort?.abort();const controller=new AbortController();detailAbort=controller;
    state.selected=identity;syncUrl();renderCards();$('dnDetail').setAttribute('aria-busy','true');
    if(window.ApexModuleLoading)$('dnDetail').replaceChildren(window.ApexModuleLoading.localCard());
    try{const data=await api(url('detail',identity),undefined,{signal:controller.signal});if(current!==detailGeneration)return;state.detail=data.note;renderDetail(data.note);if(full){full=false;$('dnFullView').hidden=true;$('dnSplit').hidden=false;$('dnFullViewButton').textContent='Full View';}}
    catch(exc){if(exc.name!=='AbortError'&&current===detailGeneration){state.detail=null;$('dnDetail').innerHTML=`<p class="dn-error">${esc(exc.message)}</p>`;}}
    finally{if(current===detailGeneration)$('dnDetail').setAttribute('aria-busy','false');if(detailAbort===controller)detailAbort=null;}
  }
  $('dnSummaryToggle').addEventListener('click',()=>{if($('dnSummaryPanel').hidden){summaryGeneration++;summaryAbort?.abort();}else loadSummary();});
  $('dnSummary').addEventListener('click',event=>{if(event.target.closest('#dnRetrySummary'))loadSummary();});
  $('dnDetail').addEventListener('click',event=>{const more=event.target.closest('[data-history-more]');if(more)loadHistory(more.dataset.historyMore);if(event.target.closest('#dnRetryHistory')){if($('dnHistory'))delete $('dnHistory').dataset.loaded;loadHistory();}});
  document.addEventListener('click',event=>{const card=event.target.closest('[data-note-id]');if(card){selectNote(card.dataset.noteId);return;}const page=event.target.closest('[data-page]');if(page&&!page.disabled){state.filters.page=page.dataset.page;load();}if(event.target.closest('#dnOpenCancel')){cancelRequest=key();$('dnCancelReference').textContent=state.detail.note_ref;$('dnCancelSummary').textContent=`Cancel ${amount(state.detail.pending_qty)} outstanding units. Recorded delivered quantities and their history remain on this Delivery Note.`;$('dnCancelReason').value='';error('dnCancelError',null);$('dnCancelDialog').showModal();}});
  document.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.matches('[data-per-page]')){event.preventDefault();const number=Number(event.target.value);if(!Number.isInteger(number)||number<1||number>100){error('dnPageError','Choose between 1 and 100 items per page.');return;}state.filters.per_page=number;state.filters.page=1;load();}});
  $('dnQueryForm').addEventListener('submit',event=>{event.preventDefault();state.filters={...Object.fromEntries(new FormData(event.target)),page:1,per_page:state.per_page};state.selected=null;state.detail=null;detailGeneration++;detailAbort?.abort();historyAbort?.abort();$('dnDetail').innerHTML='<p class="aw-empty">Select a Delivery Note to view its items, deliveries and connections.</p>';load();});
  $('dnClearFilters').addEventListener('click',()=>{$('dnQueryForm').reset();$('dnQueryForm').requestSubmit();});
  $('dnFullViewButton').addEventListener('click',()=>{full=!full;$('dnFullView').hidden=!full;$('dnSplit').hidden=full;$('dnFullViewButton').textContent=full?'Split View':'Full View';if(full)renderCards();});
  $('dnCardFields').addEventListener('click',event=>{const button=event.target.closest('button'),row=button?.closest('[data-index]');if(!row)return;const value=collectPreferences(),index=Number(row.dataset.index);if(button.hasAttribute('data-card-remove')){value.fields.splice(index,1);value.column_widths.splice(index,1);}else if(button.hasAttribute('data-card-move')){const other=index+Number(button.dataset.cardMove);[value.fields[index],value.fields[other]]=[value.fields[other],value.fields[index]];[value.column_widths[index],value.column_widths[other]]=[value.column_widths[other],value.column_widths[index]];}state.preferences={...state.preferences,...value};renderPreferences();});
  $('dnAddCardField').addEventListener('click',()=>{const value=collectPreferences(),next=state.preferences.fields_available.find(field=>!value.fields.includes(field.id));if(!next)return;value.fields.push(next.id);value.column_widths.push(140);state.preferences={...state.preferences,...value};renderPreferences();});
  $('dnCardPreferences').addEventListener('submit',async event=>{event.preventDefault();$('dnSaveCards').disabled=true;try{const data=await api(config.urls.preferences,collectPreferences());state.preferences=data.preferences;renderPreferences();renderCards();$('dnCardMessage').textContent='Your card layout has been saved.';}catch(exc){$('dnCardMessage').textContent=exc.message;}finally{$('dnSaveCards').disabled=false;}});
  for(const id of ['dnCancelClose','dnCancelBack'])$(id).addEventListener('click',()=>$('dnCancelDialog').close());
  $('dnCancelForm').addEventListener('submit',async event=>{event.preventDefault();if(!event.target.reportValidity())return;$('dnCancelConfirm').disabled=true;try{await api(url('cancel',state.detail.id),{request_key:cancelRequest,expected_version:state.detail.version,reason:$('dnCancelReason').value});$('dnCancelDialog').close();invalidateSummary();const y=$('dnDetail').scrollTop;await load();await selectNote(state.selected);$('dnDetail').scrollTop=y;}catch(exc){error('dnCancelError',exc);}finally{$('dnCancelConfirm').disabled=false;}});
  function connectionViewContext(){return {view_filters:{...state.filters},visible_ids:state.rows.map(row=>String(row.id))};}
  function patchNoteCard(row){const id=String(row.id),node=$('dnCard-'+id);if(node){const shell=document.createElement('div');shell.innerHTML=cardHTML(row);node.replaceWith(shell.firstElementChild);}const existing=$('dnRegisterRow-'+id);if(existing){const shell=document.createElement('tbody');shell.innerHTML=registerRowHTML(row);const updated=shell.firstElementChild;const columns=['note_ref','note_date','customer_name','area','total_qty','delivered_qty','pending_qty','statuses'];for(const cell of existing.cells){const mapped=columns.indexOf(cell.dataset.layoutColumn),index=mapped>=0?mapped:cell.cellIndex;if(index>=0&&updated.cells[index])cell.replaceChildren(...updated.cells[index].childNodes);}}}
  function applyConnectionListings(result){
    const changes=(result.note_listings||[]).map(row=>row.after?{id:row.id,card:row.after.card,previous_card:row.before?.card,matches:row.after.matches,matched_before:row.before?.matches}:row),aggregate=result.note_aggregate_updates;
    for(const change of changes){const id=String(change.card?.id||change.id),index=state.rows.findIndex(row=>String(row.id)===id);if(change.matches===false){if(index>=0)state.rows.splice(index,1);$('dnCard-'+id)?.remove();$('dnRegisterRow-'+id)?.remove();}else if(index>=0&&change.card){state.rows[index]={...state.rows[index],...change.card};patchNoteCard(state.rows[index]);}}
    if(aggregate&&!result.replayed){const previous=aggregate.before||{},next=aggregate.after||{},before=previous.summary||previous,after=next.summary||next;state.total=Math.max(0,state.total+Number(next.total??after.notes??0)-Number(previous.total??before.notes??0));invalidateSummary();loadSummary();}
    if(result.note_listing_absolute){state.total=Number(result.note_listing_absolute.total)||0;invalidateSummary();loadSummary();}
    state.pages=Math.max(state.page,Math.ceil(state.total/state.per_page),1);$('dnCount').textContent=`${state.total.toLocaleString()} notes`;renderPagination();
    if(!state.rows.length&&!$('dnRecords').querySelector('.dn-empty'))$('dnRecords').insertAdjacentHTML('beforeend','<p class="dn-empty">No Delivery Notes match these filters on this page.</p>');
    if(changes.some(row=>String(row.card?.id||row.id)===String(state.selected)&&row.matches===false))$('dnDetail').insertAdjacentHTML('afterbegin','<p id="dnOutsideView" class="dn-help" role="status">This Delivery Note has moved out of the current filters. Its updated details remain open.</p>');
    syncUrl();document.dispatchEvent(new Event('apex:results-updated'));
  }
  $('dnDetail').addEventListener('click',event=>{const manage=event.target.closest('#dnManageConnections');if(manage&&state.detail&&window.DNConnections){event.preventDefault();event.stopPropagation();window.DNConnections.open(state.detail,{viewContext:connectionViewContext});}});
  document.addEventListener('apex:connections-corrected',async event=>{const result=event.detail;if(result.scope!=='DELIVERY_NOTE'||String(result.scope_id)!==String(state.selected))return;const selected=String(state.selected),detailScroll=$('dnDetail').scrollTop,left=$('dnRecords').scrollTop;try{const data=result.note?{note:result.note}:await api(url('detail',selected));if(String(state.selected)!==selected)return;state.detail=data.note;renderDetail(data.note);const index=state.rows.findIndex(row=>String(row.id)===selected);if(index>=0){state.rows[index]={...state.rows[index],...data.note};patchNoteCard(state.rows[index]);}applyConnectionListings(result);$('dnDetail').scrollTop=detailScroll;$('dnRecords').scrollTop=left;error('dnPageError',null);}catch(exc){error('dnPageError',exc);}});
  for(const [name,value] of Object.entries(config.filters))if($('dnQueryForm').elements[name])$('dnQueryForm').elements[name].value=value;
  const initialList=window.ApexModuleLoading?.begin({key:'initial-delivery-notes',essential:true});
  load().then(()=>state.selected ? selectNote(state.selected) : null)
    .then(()=>initialList?.done(),error=>initialList?.fail(error));
})();
