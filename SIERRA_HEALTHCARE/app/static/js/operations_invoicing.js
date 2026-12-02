/* Canonical, invoice-by-invoice Operations workspace. No business data in browser storage. */
(() => {
  'use strict';
  const root = document.getElementById('invoiceWorkspace');
  const bootstrap = document.getElementById('invoiceOperationsConfig');
  if (!root || !bootstrap) return;
  const config = JSON.parse(bootstrap.textContent), $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const exactFormat = (value, moneyValue=false) => {
    const match=/^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value??''));
    if(!match)return '—';
    const decimals=(match[3]||'').replace(/0+$/,'');
    return match[1]+BigInt(match[2]).toLocaleString('en-US')+(moneyValue?'.'+decimals.padEnd(2,'0'):decimals?'.'+decimals:'');
  };
  const number = value => exactFormat(value);
  const money = value => exactFormat(value,true);
  const quantity = (line,key) => String(line[key+'_exact']??line[key]??'0');
  const date = value => !value ? '—' : /^\d{4}-\d{2}-\d{2}/.test(String(value)) ? String(value).slice(8,10)+'-'+String(value).slice(5,7)+'-'+String(value).slice(0,4) : String(value);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const initial = new URLSearchParams(location.search), filters = $('invoiceQueryForm');
  for(const [key,value] of Object.entries(config.filters||{}))if(value!=null&&value!==''&&!initial.has(key))initial.set(key,String(value));
  const state = {sublist: config.sublist || initial.get('sublist') || 'all', full: config.full_view === true,
    actionRequired: initial.get('action_required') || '',
    selected: config.selected_id == null ? (initial.get('selected') || initial.get('selected_invoice')) : String(config.selected_id),
    page: Number(initial.get('page') || 1), perPage: Number(initial.get('per_page') || 10), queue: initial.get('queue') || 'all',
    items:[], pagination:{page:1,per_page:10,total:0,pages:1}, preferences:null, cardDraft:null, invoice:null,
    dirty:false, remarkDirty:false, reviewDirty:false, busy:false, cardsSaving:false, viewLoading:false, outsideView:false,
    listRequest:0, detailRequest:0, viewRequest:0, offset:0, cardSequence:0};
  let listController, detailController, searchTimer, toastTimer, viewSaveTimer, resizeQueued = false, savingViews=false;
  const viewCache=new Map(),viewVersions=new Map(),viewSaved=new Map(),pendingViewSaves=new Map();
  const workflowBaseline=new Map(),reviewBaseline=new Map();
  const permissions = () => ({...(config.permissions || {}), ...(state.invoice?.permissions || {})});
  const operations = config.operations || [];
  const currentOperation = () => operations.find(o => o.key === state.sublist);
  const label = () => currentOperation()?.label || 'All Invoices';
  const allowed = key => permissions()[key] === true;
  const isEditable = () => state.sublist !== 'all' && !state.invoice?.fully_cancelled;
  const apiUrl = (name, id, extra={}) => {
    let path=String(config.urls[name]||'');
    for(const [key,value] of Object.entries({id,...extra}))path=path.replace('{'+key+'}',encodeURIComponent(String(value)));
    const url=new URL(path,location.origin);
    url.searchParams.set('sublist',state.sublist);return url.pathname+url.search;
  };
  const idKey = () => crypto.randomUUID ? crypto.randomUUID() : 'invoice-'+Array.from(crypto.getRandomValues(new Uint32Array(4))).map(x=>x.toString(16)).join('-');
  const errorAt = (id, message) => { const node=$(id); node.textContent=message||''; node.hidden=!message; };
  const statusTone = value => /cancel|reject|review|^no$/i.test(String(value)) ? 'danger' : /paid$|ready|^gr$|approved|confirmed/i.test(String(value)) ? 'good' : 'warning';
  const badge = (value, tone, extra='') => '<span class="iv-badge '+esc(tone||statusTone(value))+' '+extra+'">'+esc(value||'—')+'</span>';
  function toast(message) { $('invoiceToast').textContent=message; $('invoiceToast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>{$('invoiceToast').hidden=true;},4200); }
  const hasDraft = () => state.dirty||state.remarkDirty||state.reviewDirty;
  function markDirty() { root.dataset.unsavedChanges=String(state.busy||hasDraft()); }
  function clearForNavigation() {
    if (state.busy||state.cardsSaving) return false;
    if (hasDraft() && !window.confirm('Leave the unsaved invoice changes?')) return false;
    state.dirty=state.remarkDirty=state.reviewDirty=false; markDirty(); return true;
  }
  function snapshotDraft() {
    return {workflow: Object.fromEntries([...$('invoiceDetail').querySelectorAll('[data-workflow-field]')].filter(el=>state.dirty&&el.value!==workflowBaseline.get(el.dataset.workflowField)).map(el=>[el.dataset.workflowField,el.value])),
      reason:$('invoiceWorkflowReason')?.value||'', remarks:$('invoiceNewRemark')?.value||'', dirty:state.dirty, remarkDirty:state.remarkDirty,
      review:Object.fromEntries([...$('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]')].filter(el=>state.reviewDirty&&el.value!==reviewBaseline.get(el.name)).map(el=>[el.name,el.value])), reviewOpen:$('invoiceReviewDisclosure')?.open||false, reviewDirty:state.reviewDirty,
      stage:$('invoiceLifecycle')?.querySelector('[data-stage][aria-expanded="true"]')?.dataset.stage||null,
      focus:document.activeElement?.id,selectionStart:document.activeElement?.selectionStart,selectionEnd:document.activeElement?.selectionEnd};
  }
  function restoreDraft(draft) {
    if (!draft) return;
    for (const el of $('invoiceDetail').querySelectorAll('[data-workflow-field]')) if (Object.hasOwn(draft.workflow,el.dataset.workflowField)) el.value=draft.workflow[el.dataset.workflowField];
    if ($('invoiceWorkflowReason')) $('invoiceWorkflowReason').value=draft.reason;
    if ($('invoiceNewRemark')) $('invoiceNewRemark').value=draft.remarks;
    for (const el of $('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]')) if(Object.hasOwn(draft.review||{},el.name))el.value=draft.review[el.name];
    if ($('invoiceReviewDisclosure')) $('invoiceReviewDisclosure').open=draft.reviewOpen;
    state.dirty=draft.dirty; state.remarkDirty=draft.remarkDirty; state.reviewDirty=Boolean(draft.reviewDirty&&$('invoiceReviewForm')); markDirty(); correctionVisibility();
    if(draft.stage)$('invoiceLifecycle')?.querySelector('[data-stage="'+draft.stage+'"]')?.click();
  }
  function restoreFocus(draft) {
    const focused=draft.focus&&$(draft.focus);
    if(focused&&!focused.disabled&&focused.getClientRects().length&&!focused.closest('dialog:not([open])')){
      focused.focus({preventScroll:true});
      if(typeof draft.selectionStart==='number'&&focused.setSelectionRange)try{focused.setSelectionRange(draft.selectionStart,draft.selectionEnd);}catch(_){}
    }
  }
  async function request(url, options={}) {
    const response=await fetch(url,{credentials:'same-origin',erpSkipLoading:true,cache:'no-store',...options,
      headers:{Accept:'application/json',...(options.body ? {'Content-Type':'application/json','X-CSRFToken':csrf} : {}),...(options.headers||{})}});
    const contentType=response.headers.get('content-type')||'';
    if (!contentType.includes('application/json')) throw new Error(response.status===401||response.redirected ? 'Your session has expired. Sign in again to continue.' : 'The invoice service could not be reached. Try again.');
    const result=await response.json();
    if (!response.ok || result.ok===false) throw Object.assign(new Error(result.error||result.message||'The change could not be saved.'),{status:response.status});
    return result;
  }
  function skeleton() {
    const markup=window.ApexPreview?.skeletonHTML?.()||'<div class="apex-preview-skeleton" role="status"><span class="apex-preview-label"></span><span class="apex-preview-bar title"></span><span class="apex-preview-bar"></span><span class="apex-preview-bar"></span></div>';
    const shell=document.createElement('div');shell.innerHTML=markup;shell.querySelector('.apex-preview-label').textContent='Preparing Invoicing Data…';return shell.innerHTML;
  }
  function query() {
    const q=new URLSearchParams(new FormData(filters));
    for(const [k,v] of [...q]) if(!String(v).trim()) q.delete(k);
    q.set('sublist',state.sublist);q.set('queue',state.queue);q.set('page',String(state.page));q.set('per_page',String(state.perPage));
    if(state.actionRequired)q.set('action_required',state.actionRequired);else q.delete('action_required');
    return q;
  }
  function viewSettings() {
    return {filters:Object.fromEntries([...filters.elements].filter(el=>el.name&&el.name!=='action_required'&&el.value&&!el.disabled).map(el=>[el.name,el.value])),
      page:state.page,per_page:state.perPage,queue:state.queue,full:state.full,
      open_panels:[...root.querySelectorAll('[data-iv-toggle][aria-expanded="true"]')].map(el=>el.dataset.ivToggle)};
  }
  function rememberView(persist=true) {
    const settings=viewSettings();
    viewCache.set(state.sublist,{settings,selected:state.selected,left:$('invoiceRecords').scrollTop,right:$('invoiceDetail').scrollTop,offset:state.offset});
    if(persist&&config.urls.view_preferences&&viewVersions.has(state.sublist)&&JSON.stringify(settings)!==viewSaved.get(state.sublist)){
      pendingViewSaves.set(state.sublist,settings);clearTimeout(viewSaveTimer);void flushViewPreferences();
    }
  }
  async function flushViewPreferences() {
    if(savingViews)return;savingViews=true;
    try{
      while(pendingViewSaves.size){
        const [key,settings]=pendingViewSaves.entries().next().value;pendingViewSaves.delete(key);
        try{
          const data=await request(config.urls.view_preferences+'?sublist='+encodeURIComponent(key),{method:'POST',keepalive:true,body:JSON.stringify({...settings,version:viewVersions.get(key)||0})});
          viewVersions.set(key,data.preferences.version);viewSaved.set(key,JSON.stringify(settings));
        }catch(error){
          if(error.status===409){
            try{const data=await request(config.urls.view_preferences+'?sublist='+encodeURIComponent(key));viewVersions.set(key,data.preferences.version);}catch(_){/* Current inputs remain usable. */}
          }
          toast('Your current view is preserved, but its settings could not be saved. '+error.message);
        }
      }
    }finally{savingViews=false;}
  }
  async function readViewPreferences(key) {
    if(viewCache.has(key))return viewCache.get(key).settings;
    const defaults={filters:{},page:1,per_page:10,queue:'all',full:false,open_panels:[]};
    if(!config.urls.view_preferences)return defaults;
    try{
      const data=await request(config.urls.view_preferences+'?sublist='+encodeURIComponent(key)),{version,...settings}=data.preferences;
      viewVersions.set(key,version);viewSaved.set(key,JSON.stringify(settings));return settings;
    }catch(error){toast('Saved view settings could not be loaded. '+error.message);return defaults;}
  }
  function applyViewSettings(settings={}) {
    filters.reset();
    for(const field of filters.elements){
      if(!field.name)continue;
      if(field.name==='action_required'){field.value=state.actionRequired;continue;}
      const value=settings.filters?.[field.name]??(field.name==='sort'?'newest':'');
      if(field.tagName==='SELECT'&&value&&![...field.options].some(o=>o.value===value))field.append(new Option(value,value));
      field.value=value;
    }
    state.page=Number(settings.page)||1;state.perPage=Number(settings.per_page)||10;
    state.queue=settings.queue||'all';state.full=settings.full===true;
    for(const button of root.querySelectorAll('[data-iv-toggle]')){
      const open=(settings.open_panels||[]).includes(button.dataset.ivToggle);
      button.setAttribute('aria-expanded',String(open));$(button.dataset.ivToggle).hidden=!open;
    }
  }
  async function switchView(key,{selected=null}={}) {
    if(state.viewLoading)return;
    if(key!=='all'&&!operations.some(op=>op.key===key))return;
    if(key===state.sublist){if(selected)await selectInvoice(selected);return;}
    if(!clearForNavigation())return;
    clearTimeout(searchTimer);rememberView();const serial=++state.viewRequest;
    state.viewLoading=true;root.inert=true;root.setAttribute('aria-busy','true');
    try{
    ++state.detailRequest;detailController?.abort();++state.listRequest;listController?.abort();
    state.sublist=key;state.invoice=null;state.preferences=null;state.cardDraft=null;state.outsideView=false;
    state.items=[];state.selected=null;$('invoiceRecords').innerHTML=skeleton();
    $('invoiceDetail').innerHTML='<p class="aw-empty">Select an invoice to view its documents and workflow.</p>';
    $('invoiceDetail').dataset.previewRecord='';window.ApexEmptyPreviews?.scan();renderNavigation();
    const settings=await readViewPreferences(key);if(serial!==state.viewRequest)return;
    applyViewSettings(settings);const remembered=viewCache.get(key);
    state.selected=selected==null?(remembered?.selected||null):String(selected);state.offset=remembered?.offset||0;
    const result=await loadList({initialLoad:true,reconcileSelected:!selected});if(serial!==state.viewRequest)return;
    if(result?.moved)toast('The previously selected invoice has moved out of this view’s filters.');
    $('invoiceRecords').scrollTop=remembered?.left||0;
    if(!selected&&state.selected)$('invoiceDetail').scrollTop=remembered?.right||0;
    rememberView();
    }finally{if(serial===state.viewRequest){state.viewLoading=false;root.inert=false;root.setAttribute('aria-busy','false');}}
  }
  function syncLocation() {
    const q=query();if(state.selected)q.set('selected',state.selected);q.set('view',state.full?'full':'split');
    const canonical=new URL(config.urls.all||location.pathname,location.origin);
    history.replaceState(null,'',canonical.pathname+'?'+q.toString());
    $('invoiceExport').href=config.urls.export+'?'+query().toString();
  }
  function renderNavigation(counts={}) {
    if(counts.all==null&&Object.keys(counts).length)counts={...counts,all:Object.values(counts).reduce((sum,n)=>sum+Number(n),0)};
    const groups=[['Master Register',[{key:'all',label:'All Invoices',url:config.urls.all||'/invoices'}]],
      ['ASN Invoicing',operations.filter(o=>o.workflow==='asn')],['RGR Invoicing',operations.filter(o=>o.workflow==='rgr')],
      ['Direct Workflows',operations.filter(o=>!['asn','rgr'].includes(o.workflow))]];
    $('invoiceNavigation').innerHTML=groups.filter(g=>g[1].length).map(([title,entries])=>'<div class="iv-nav-group"><div class="iv-nav-label">'+esc(title)+'</div><div class="iv-nav-links">'+entries.map(o=>'<a id="invoiceView_'+esc(o.key)+'" data-iv-sublist="'+esc(o.key)+'" href="'+esc(o.url||'/invoices?sublist='+o.key)+'"'+(state.sublist===o.key?' aria-current="page"':'')+'>'+esc(o.label)+(counts[o.key]!=null?'<span class="iv-nav-count">'+number(counts[o.key])+'</span>':'')+'</a>').join('')+'</div></div>').join('');
    $('invoicePageType').textContent='/ '+label();
    const opFilter=$('invoiceOperationFilter'),saved=opFilter.value;
    opFilter.innerHTML='<option value="">All operations</option>'+operations.map(o=>'<option value="'+esc(o.key)+'">'+esc(o.label)+'</option>').join('');
    opFilter.value=saved;opFilter.disabled=state.sublist!=='all';
  }
  function fillFilter(node, entries, prompt) {
    const previous=node.value;
    node.innerHTML='<option value="">'+esc(prompt)+'</option>'+(entries||[]).map(entry=>{
      const value=typeof entry==='object'?(entry.value??entry.key??entry.id??entry.name):entry;
      const title=typeof entry==='object'?(entry.label??entry.name??value):entry;
      return '<option value="'+esc(value)+'">'+esc(title)+'</option>';
    }).join('');
    if(previous && ![...node.options].some(o=>o.value===previous)) node.append(new Option(previous,previous));
    node.value=previous;
  }
  function renderSummary(summaries) {
    $('invoiceSummary').innerHTML=(summaries||[]).map(item=>{
      const amounts=item.values_by_currency?Object.entries(item.values_by_currency).map(([currency,value])=>esc(currency||'Currency not recorded')+' '+money(value)).join(' · '):item.value!=null?esc(item.currency||'Currency not recorded')+' '+money(item.value):'';
      return '<button type="button" data-iv-queue="'+esc(item.key)+'" class="'+(state.queue===item.key?'active':'')+'" aria-pressed="'+(state.queue===item.key)+'"><span class="iv-summary-label">'+esc(item.label)+'</span><span class="iv-summary-values"><strong>'+number(item.count)+'</strong>'+(!allowed('money_hidden')&&amounts?'<small>'+amounts+'</small>':'')+'</span></button>';
    }).join('');
    $('invoiceListTitle').textContent=(summaries||[]).find(s=>s.key===state.queue)?.label||label();
  }
  const fallbackFields=[['invoice_number','Invoice Number'],['operation_type','Operation Type'],['invoice_date','Invoice Date'],['gr_status','GR Status'],['po_number','PO Number'],['facility_name','Facility'],['area','Area'],['item_count','Item Count'],['total_quantity','Total Quantity'],['invoice_value','Invoice Value'],['asn_proforma_number','ASN / Proforma Number'],['asn_delivery_date','ASN Delivery Date'],['rgr_number','RGR Number'],['marketplace_reference','Marketplace Reference'],['gr_number','GR Number'],['nupco_invoice_number','NUPCO Invoice Number'],['payment_status','Payment Status'],['next_action','Next Action'],['pending_days','Pending Days']];
  function metadata(row,key) {
    const fields={operation_type:row.operation_label,invoice_date:row.invoice_date_display||date(row.invoice_date),
      facility_name:row.facility,total_quantity:number(row.total_qty_exact??row.total_qty),invoice_value:(row.currency||'Currency not recorded')+' '+money(row.invoice_value),
      pending_days:row.pending_days==null?'—':row.pending_days+' days',gr_status:row.gr_status_label||row.gr_status,
      asn_delivery_date:date(row.asn_delivery_date),payment_status:String(row.payment_status||'').replaceAll('_',' '),next_action:row.next_action||row.workflow_label};
    return fields[key]??row[key]??'—';
  }
  function normalizePrefs(prefs) {
    const fields=(prefs?.fields_available||fallbackFields.map(([id,label])=>({id,label}))).filter(f=>f.id!=='invoice_value'||!allowed('money_hidden'));
    return {...prefs,fields_available:fields,fields:prefs?.fields||['operation_type','invoice_date','gr_status'],column_widths:prefs?.column_widths||[140,100,100],show_reference:prefs?.show_reference!==false,version:prefs?.version||0};
  }
  function renderRecords() {
    const p=state.preferences||normalizePrefs(), cols=p.column_widths.map(n=>n+'px').join(' ');
    $('invoiceRecords').style.setProperty('--iv-card-columns',cols);
    $('invoiceRecords').innerHTML=state.items.map(row=>'<button type="button" id="invoiceCard_'+esc(row.id)+'" class="iv-record'+(state.selected===String(row.id)?' active':'')+'" data-invoice-id="'+esc(row.id)+'" aria-label="'+esc(row.invoice_number)+'"'+(state.selected===String(row.id)?' aria-current="true"':'')+'><span class="iv-record-row">'+(p.show_reference?'<span class="iv-record-reference" title="'+esc(row.invoice_number)+'">'+esc(row.invoice_number)+'</span>':'')+(!allowed('money_hidden')?'<span class="iv-record-value">'+esc(row.currency||'Currency not recorded')+' '+money(row.invoice_value)+'</span>':'')+'</span><span class="iv-card-viewport"><span class="iv-card-track">'+p.fields.map(key=>'<span class="iv-card-value" data-card-field="'+esc(key)+'" title="'+esc((p.fields_available.find(f=>f.id===key)?.label||key)+': '+metadata(row,key))+'">'+(key==='gr_status'?badge(metadata(row,key),statusTone(row.gr_status)):esc(metadata(row,key)))+'</span>').join('')+'</span></span><span class="iv-record-row">'+badge(row.workflow_label,statusTone(row.workflow_status),'iv-stage')+(row.cancellation_status==='PARTIAL'?badge('Partially Cancelled','danger'):'')+'</span></button>').join('')||'<div class="iv-empty">No invoices match these filters.</div>';
    $('invoiceCount').textContent=number(state.pagination.total)+' invoice'+(state.pagination.total===1?'':'s');
    $('invoiceFullCount').textContent=$('invoiceCount').textContent;requestAnimationFrame(syncCardScroll);
  }
  function syncCardScroll() {
    const viewport=$('invoiceRecords').querySelector('.iv-card-viewport'),bar=$('invoiceCardScroll');
    if(!viewport||state.full||!viewport.clientWidth){bar.hidden=true;return;}
    const maximum=Math.max(0,viewport.scrollWidth-viewport.clientWidth);bar.hidden=maximum<1;
    bar.firstElementChild.style.width=(bar.clientWidth+maximum)+'px';
    state.offset=Math.min(state.offset,maximum);bar.scrollLeft=state.offset;
    $('invoiceRecords').querySelectorAll('.iv-card-viewport').forEach(n=>n.scrollLeft=state.offset);
  }
  function renderPagination() {
    const p=state.pagination,totalPages=Math.max(1,p.pages),start=Math.max(1,Math.min(p.page-4,totalPages-9)),end=Math.min(totalPages,start+9);
    const btn=(page,text,title,disabled=false)=>'<button type="button" data-iv-page="'+page+'" aria-label="'+title+'" title="'+title+'"'+(disabled?' disabled':'')+(page===p.page&&/^\d+$/.test(text)?' class="current" aria-current="page"':'')+'>'+text+'</button>';
    let links=btn(1,'«','First Page',p.page===1)+btn(p.page-1,'‹','Previous Page',p.page===1);
    for(let page=start;page<=end;page++)links+=btn(page,String(page),'Page '+page);
    links+=btn(p.page+1,'›','Next Page',p.page>=totalPages)+btn(totalPages,'»','Last Page',p.page>=totalPages);
    root.querySelectorAll('[data-iv-pagination]').forEach((node,index)=>{node.innerHTML='<div class="iv-pages">'+links+'</div><label class="iv-page-size" for="invoicePageSize'+index+'">Rows <input id="invoicePageSize'+index+'" data-iv-page-size type="number" min="1" max="500" step="1" value="'+p.per_page+'" aria-label="Invoices per page; press Enter"></label><span class="iv-page-info">'+(p.total?'Showing '+number((p.page-1)*p.per_page+1)+'–'+number(Math.min(p.total,p.page*p.per_page))+' of '+number(p.total):'No matching invoices')+'</span>';});
  }
  function renderCardEditor() {
    const p=state.cardDraft;if(!p)return;
    $('invoiceShowReference').checked=p.show_reference;
    $('invoiceCardFields').innerHTML=p.fields.map((key,index)=>{
      const identity=state.sublist+'_'+key;
      return '<div class="iv-card-field" data-card-position="'+index+'"><div class="iv-card-field-head"><label for="invoiceMetadata'+identity+'">Field '+(index+1)+'</label><button type="button" class="iv-card-remove" data-remove-card-field="'+index+'" aria-label="Remove Field '+(index+1)+'"'+(p.fields.length===1?' disabled':'')+'>×</button></div><select id="invoiceMetadata'+identity+'" data-card-choice="'+index+'">'+p.fields_available.map(f=>'<option value="'+esc(f.id)+'"'+(f.id===key?' selected':'')+(f.id!==key&&p.fields.includes(f.id)?' disabled':'')+'>'+esc(f.label)+'</option>').join('')+'</select><label for="invoiceMetadataWidth'+identity+'">Width (pixels)</label><input id="invoiceMetadataWidth'+identity+'" data-card-width="'+index+'" type="number" min="30" max="360" step="1" required value="'+p.column_widths[index]+'"></div>';
    }).join('');
    $('invoiceFieldCount').textContent=p.fields.length+' / 7 fields';$('invoiceAddField').disabled=p.fields.length>=7;
  }
  async function loadList({initialLoad=false,keepDetail=true,reconcileSelected=false}={}) {
    const serial=++state.listRequest;listController?.abort();listController=new AbortController();
    $('invoiceRecords').setAttribute('aria-busy','true');errorAt('invoicePageError','');
    if(initialLoad)$('invoiceRecords').innerHTML=skeleton();
    try {
      const params=query();if(state.selected)params.set('selected',state.selected);
      const leftScroll=$('invoiceRecords').scrollTop;
      const data=await request(config.urls.list+'?'+params.toString(),{signal:listController.signal});
      if(serial!==state.listRequest)return;
      state.items=data.items||[];state.pagination=data.pagination;state.page=state.pagination.page;state.perPage=state.pagination.per_page;
      if(!state.preferences){state.preferences=normalizePrefs(data.preferences);state.cardDraft=structuredClone(state.preferences);renderCardEditor();}
      renderNavigation(data.counts_by_operation);renderSummary(data.summaries);renderRecords();renderPagination();renderFull();
      fillFilter($('invoiceAreaFilter'),data.filter_options?.areas,'All areas');fillFilter($('invoiceFacilityFilter'),data.filter_options?.facilities,'All facilities');
      fillFilter($('invoiceWorkflowFilter'),data.filter_options?.workflow_statuses,'All workflow statuses');
      syncLocation();setView();fitPanels();$('invoiceRecords').scrollTop=leftScroll;
      if(reconcileSelected&&state.selected&&data.selected_in_view===false){
        if(hasDraft()){state.outsideView=true;showOutsideViewNote();}
        else emptyDetail();
        rememberView();return {moved:true,draft:hasDraft()};
      }
      if(initialLoad&&state.selected)await selectInvoice(state.selected,{ask:false});
      else if(!keepDetail)emptyDetail();
      rememberView();return {moved:false};
    } catch(error) {
      if(error.name==='AbortError')return;errorAt('invoicePageError',error.message);
      if(initialLoad)$('invoiceRecords').innerHTML='<div class="iv-empty">Invoice data could not be loaded. <button class="btn btn-secondary" type="button" data-iv-retry>Retry</button></div>';
    } finally {if(serial===state.listRequest)$('invoiceRecords').setAttribute('aria-busy','false');}
  }
  function tableFrom(template,rows,mapper) {
    const table=$(template).content.querySelector('table').cloneNode(true),keys=[...table.tHead.rows[0].cells].map(cell=>cell.dataset.layoutColumn),body=table.tBodies[0];
    table.dataset.invoiceView=state.sublist;
    const prototype=body.querySelector('[data-invoice-row-template]');body.replaceChildren();
    for(const row of rows){const tr=prototype?prototype.cloneNode(true):document.createElement('tr');tr.removeAttribute('data-invoice-row-template');if(row.id!=null)tr.dataset.recordId=String(row.id);
      for(const key of keys){const td=[...tr.cells].find(cell=>cell.dataset.layoutColumn===key)||document.createElement('td');td.dataset.layoutColumn=key;
        if(['effective_qty','original_qty','available_qty','cancel_qty','remaining_qty','unit_price','vat_rate','effective_value','cancelled_value','pending_days'].includes(key))td.className='quantity-cell';
        const value=mapper(row,key,td);if(value instanceof Node)td.replaceChildren(value);else td.textContent=value==null||value===''?'—':String(value);td.title=td.textContent.trim();tr.append(td);}
      body.append(tr);}
    return table;
  }
  function renderFull() {
    const table=tableFrom('invoiceRegisterTemplate',state.items,(row,key,cell)=>{
      if(key==='invoice_number'){const button=cell.querySelector('[data-invoice-slot="invoice_number"]')||document.createElement('button');button.type='button';button.dataset.invoiceFullId=row.id;button.textContent=row.invoice_number;return button;}
      if(key==='gr_status'){
        if(!allowed('gr')||row.cancellation_status==='FULL')return row.gr_status_label||row.gr_status;
        const select=cell.querySelector('[data-invoice-slot="gr_status"]')||document.createElement('select');select.replaceChildren();select.dataset.invoiceGrId=row.id;select.setAttribute('aria-label','GR Status for '+row.invoice_number);
        for(const [key,title] of [['NO','No'],['POD','POD'],['GR','GR']])select.append(new Option(title,key));select.value=row.gr_status;select.dataset.previous=row.gr_status;return select;
      }
      if(key==='effective_value')return money(row.invoice_value);
      if(key==='operation_type')return row.operation_label;
      if(key==='facility_name')return row.facility;
      if(key==='workflow_status')return row.workflow_label;
      if(key==='cancellation_status')return ({NONE:'Active',PARTIAL:'Partially Cancelled',FULL:'Cancelled'})[row.cancellation_status]||row.cancellation_status;
      if(key==='gr_number')return row.gr_number||row.nupco_gr_number;
      if(key==='gr_added_at')return row.gr_added_at||row.nupco_gr_added_at;
      if(/_date$|_added_at$/.test(key))return row[key+'_display']||date(row[key]);
      return row[key]??row.workflow?.values?.[key]??row.workflow?.dates?.[key];
    });
    $('invoiceFullTable').replaceChildren(table);document.dispatchEvent(new Event('apex:results-updated'));
  }
  function emptyDetail() {
    ++state.detailRequest;detailController?.abort();state.invoice=null;state.selected=null;state.outsideView=false;const host=$('invoiceDetail');host.dataset.previewRecord='';host.removeAttribute('aria-busy');host.innerHTML='<p class="aw-empty">Select an invoice to view its documents and workflow.</p>';window.ApexEmptyPreviews?.scan();syncLocation();renderRecords();
  }
  async function selectInvoice(id,{ask=true}={}) {
    id=String(id);if(state.busy||ask&&!clearForNavigation())return;
    const serial=++state.detailRequest;detailController?.abort();detailController=new AbortController();state.selected=id;state.invoice=null;state.outsideView=false;
    $('invoiceDetail').dataset.previewRecord=id;$('invoiceDetail').setAttribute('aria-busy','true');$('invoiceDetail').innerHTML=skeleton();renderRecords();syncLocation();
    try {const data=await request(apiUrl('detail_template',id),{signal:detailController.signal});if(serial!==state.detailRequest)return;state.invoice=data.invoice;renderDetail();$('invoiceDetail').scrollTop=0;}
    catch(error){if(error.name!=='AbortError'&&serial===state.detailRequest)$('invoiceDetail').innerHTML='<div class="iv-error" role="alert">'+esc(error.message)+'</div><button type="button" class="btn btn-secondary" data-iv-detail-retry>Retry</button>';}
    finally{if(serial===state.detailRequest)$('invoiceDetail').setAttribute('aria-busy','false');}
  }
  function fieldHTML(field, values) {
    const value=field.value??values[field.key]??'', disabled=!isEditable()||field.readonly===true||(!allowed('payment')&&/^payment/.test(field.key))||(!allowed('workflow')&&!/^payment/.test(field.key));
    if(field.type==='indicator'||field.derived===true){
      return '<span class="iv-derived-indicator">'+badge(field.value_label||field.display_value||value||'Pending')+'<small>'+esc(field.help||field.description||'Calculated from saved references and completed stages')+'</small></span>';
    }
    if(!isEditable()){
      const choice=field.options?.find(o=>String(typeof o==='object'?(o.value??o.key):o)===String(value));
      const shown=typeof choice==='object'?choice.label:choice;
      return '<span class="iv-readonly">'+esc(shown|| (field.type==='date'?date(value):String(value||'—').replaceAll('_',' ')))+'</span>';
    }
    let html;
    if(field.type==='select'||field.options?.length){html='<select id="invoiceField_'+esc(field.key)+'" data-workflow-field="'+esc(field.key)+'"'+(disabled?' disabled':'')+'>'+ (field.options||[]).map(option=>{
      const key=typeof option==='object'?(option.value??option.key):option,title=typeof option==='object'?(option.label??key):String(option).replaceAll('_',' ');
      return '<option value="'+esc(key)+'"'+(String(value)===String(key)?' selected':'')+'>'+esc(title)+'</option>';
    }).join('')+'</select>';}
    else html='<input id="invoiceField_'+esc(field.key)+'" data-workflow-field="'+esc(field.key)+'" type="text" maxlength="200" value="'+esc(field.type==='date'&&value?date(value):value)+'" placeholder="'+esc(field.type==='date'?'DD-MM-YYYY':field.label)+'"'+(field.type==='date'?' data-business-date class="apex-business-date"':'')+(disabled?' disabled':'')+'>';
    return html+(field.lock_reason?'<span class="iv-lock-reason">'+esc(field.lock_reason)+'</span>':'');
  }
  function relatedChoices(invoice) {
    const w=invoice.workflow||{};if(!isEditable()||!allowed('workflow'))return '';
    let html='';
    if(w.family==='marketplace'||w.family==='mp'){
      const entries=w.marketplace_submissions||[];
      html+='<label class="iv-mp-link">Marketplace Submission<select id="invoiceMarketplaceLink" data-workflow-field="marketplace_submission_id"><option value="">Create a new submission ('+esc(w.marketplace_capacity??0)+' slots available)</option>'+entries.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.marketplace_submission_id)?' selected':'')+(entry.eligible===false&&String(entry.id)!==String(w.marketplace_submission_id)?' disabled':'')+'>'+esc(entry.reference||entry.ref||entry.id)+' · '+esc(entry.external_reference||entry.status||'')+'</option>').join('')+'</select><small>Invoices linked to one submission share its status and references and use one of the PO’s four submission slots.</small></label>';
      if((w.final_submissions||[]).length)html+='<label class="iv-mp-link">Final NUPCO Invoice Submission<select data-workflow-field="final_submission_id"><option value="">Record a new final submission</option>'+w.final_submissions.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.final_submission_id)?' selected':'')+'>'+esc(entry.reference||entry.id)+(entry.external_reference?' · '+esc(entry.external_reference):'')+'</option>').join('')+'</select><small>Select an existing shared submission when it covers this invoice.</small></label>';
    }
    if((w.asn_options||[]).length)html+='<label class="iv-mp-link">Linked ASN Booking<select id="invoiceASNLink" data-workflow-field="asn_booking_id"><option value="">Use recorded ASN reference</option>'+w.asn_options.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.asn_booking_id??w.values?.asn_booking_id)?' selected':'')+'>'+esc(entry.reference||entry.number||entry.asn_number)+' · '+esc(date(entry.delivery_date))+'</option>').join('')+'</select><small>Booking details come from the existing Operations ASN record.</small></label>';
    return html;
  }
  function reviewHTML(invoice) {
    if(!invoice.review_required)return '';
    let controls='';
    if(allowed('review')&&!invoice.fully_cancelled){
      controls='<details id="invoiceReviewDisclosure"><summary>Review legacy invoice information</summary><form id="invoiceReviewForm"><div class="iv-review-controls"><label>Operation Type<select name="operation_type"><option value="">Choose canonical operation</option>'+operations.map(o=>'<option value="'+esc(o.key)+'"'+(o.key===invoice.operation_type?' selected':'')+'>'+esc(o.label)+'</option>').join('')+'</select></label><label>Invoice Date<input name="invoice_date" data-business-date value="'+esc(invoice.info?.invoice_date?date(invoice.info.invoice_date):'')+'" placeholder="DD-MM-YYYY"></label><label>Currency<input name="currency" maxlength="3" value="'+esc(invoice.currency||'')+'" placeholder="SAR"></label></div>'+
        invoice.lines.filter(l=>l.financial_review).map(l=>'<label class="iv-review-controls">'+esc(l.line_number+' · '+l.code)+' VAT (%)<input type="number" name="vat_'+esc(l.id)+'" min="0" max="100" step="0.001" required value="'+esc(l.financial_review?'':l.vat_rate??'')+'"></label>').join('')+
        '<label class="iv-review-controls">Review Reason<input name="reason" required maxlength="4000" placeholder="Explain the verified source and correction"></label><button type="submit" class="btn btn-primary">Save Reviewed Information</button></form></details>';
    }
    return '<div class="iv-warning"><strong>Invoice information requires review</strong><p>'+esc((invoice.review_reasons||[]).join(' · '))+'</p>'+controls+'</div>';
  }
  function cancellationHistory(invoice) {
    if(!invoice.cancellations?.length)return '';
    return '<section class="iv-cancellation-history"><div class="iv-section-head"><span>Cancellation History</span><small>'+invoice.cancellations.length+' records</small></div>'+invoice.cancellations.map(c=>'<article class="iv-cancellation-entry" data-cancellation-id="'+esc(c.id)+'"><div><strong>'+esc(c.reference)+' · '+esc(c.mode==='FULL'?'Full Cancellation':'Partial Cancellation')+'</strong> '+(!allowed('money_hidden')?badge((invoice.currency||'Currency not recorded')+' '+money(c.amount),'danger'):'')+'</div><small>'+esc(c.actor_name)+' · '+esc(c.created_display)+'</small><p>'+esc(c.reason)+'</p><ul>'+c.lines.map(l=>'<li>'+esc(l.name)+' ('+esc(l.code)+'): '+number(quantity(l,'cancelled_qty'))+' cancelled · '+number(quantity(l,'remaining_qty'))+' remaining'+(!allowed('money_hidden')?' · '+esc(invoice.currency)+' '+money(l.amount):'')+'</li>').join('')+'</ul>'+(c.external_reconciliation_required?'<small>External / financial reconciliation required.</small>':'')+'</article>').join('')+'</section>';
  }
  function mountLifecycle(invoice) {
    const lifecycle=invoice.lifecycle;if(!lifecycle?.stages?.length||!window.ApexWorkflow)return;
    const stages=lifecycle.stages.map(stage=>{
      const evidence={...(stage.evidence||{})};
      if(stage.reference&&!evidence.reference)evidence.reference=stage.reference;
      if(!evidence.date&&(stage.date_display||stage.date))evidence.date=stage.date_display||date(stage.date);
      return {...stage,quantities:[],show_quantities:false,note:stage.detail||stage.note||'',evidence};
    });
    window.ApexWorkflow.mount($('invoiceDetail'),{kind:'invoice',id:String(invoice.id),reference:invoice.invoice_number,inline_details:true,stages});
    const widget=$('invoiceDetail').querySelector(':scope>.apex-workflow');if(!widget)return;
    widget.id='invoiceLifecycle';widget.classList.add('iv-lifecycle');widget.setAttribute('aria-label','Invoice lifecycle');
    widget.querySelectorAll('[data-stage]').forEach(button=>button.id=stages.find(s=>s.key===button.dataset.stage)?.id||'invoiceLifecycle_'+button.dataset.stage);
    const cancellation=lifecycle.cancellation;
    if(cancellation){
      const outcome=document.createElement('div');outcome.id='invoiceLifecycleCancellation';outcome.className='iv-lifecycle-outcome';
      outcome.dataset.cancellationStatus=cancellation.status;
      outcome.innerHTML=badge(cancellation.status==='FULL'?'Cancelled':'Partially Cancelled','danger')+
        '<span>'+esc([cancellation.reference,cancellation.date_display||date(cancellation.date)].filter(v=>v&&v!=='—').join(' · '))+'</span>'+
        (cancellation.reason?'<span class="iv-lifecycle-reason">'+esc(cancellation.reason)+'</span>':'');
      widget.append(outcome);
    }
    if(state.outsideView)showOutsideViewNote();
  }
  function showOutsideViewNote() {
    if($('invoiceOutsideViewNote'))return;
    const note=document.createElement('p');note.id='invoiceOutsideViewNote';note.className='iv-view-notice';
    note.textContent='This invoice has moved out of the current filters. Your unsaved changes remain open below.';
    const before=$('invoiceLifecycle')||$('invoiceDetail').firstElementChild;before?.after(note);
  }
  function remarksHTML(invoice) {
    const entries=invoice.remarks||[];
    const add=permissions().remarks?'<button type="button" class="btn btn-secondary" id="invoiceAddRemark">+ Add Remarks</button>':'';
    if(!entries.length)return add?'<div class="iv-remark-actions" id="invoiceRemarkActions">'+add+'</div>':'';
    return '<section class="iv-remarks" id="invoiceRemarks"><div class="iv-section-head"><span>Remarks</span></div><div class="iv-saved-remarks">'+entries.map(entry=>
      '<article class="iv-remark" id="invoiceRemark_'+esc(entry.id)+'" data-remark-id="'+esc(entry.id)+'"><div class="iv-remark-head"><strong>'+esc(entry.actor_name)+'</strong><time datetime="'+esc(entry.created_at)+'">'+esc(entry.created_display)+'</time>'+
      (entry.can_remove?'<button type="button" class="iv-remove-remark" id="invoiceRemoveRemark_'+esc(entry.id)+'" data-remove-remark-id="'+esc(entry.id)+'" aria-label="Remove your remark" title="Remove your remark"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M3 6h18M9 6V4h6v2M6 6l1 14h10l1-14M10 10v6M14 10v6"/></svg></button>':'')+
      '</div><p>'+esc(entry.text)+'</p></article>').join('')+'</div>'+(add?'<div class="iv-remark-actions" id="invoiceRemarkActions">'+add+'</div>':'')+'</section>';
  }
  function renderDetail() {
    const r=state.invoice;if(!r)return;const p=permissions(),w=r.workflow||{},info=r.info||{},editable=isEditable(),canSave=editable&&(p.workflow||p.payment),cancelled=r.fully_cancelled;
    const facts=[['Facility Name',info.facility],['Invoice Date',info.invoice_date_display||date(info.invoice_date)],['PO Type',info.operation_type||r.operation_label],['PO Number',info.po_number],['Area',info.area],['Delivery Status',info.delivery_status],['Currency',info.currency||r.currency]];
    const fields=w.fields||[];
    $('invoiceDetail').innerHTML='<div class="iv-detail-title"><div><h2>'+esc(r.invoice_number)+'</h2><div class="iv-sub">'+esc(r.operation_label||'Requires Review')+' · PO '+esc(info.po_number||'—')+' · '+esc(info.area||'—')+'</div></div>'+(!p.money_hidden?'<div class="iv-total"><small>'+esc(r.cancellation_status==='PARTIAL'?'Remaining Invoice Value':'Invoice Value')+' incl. VAT · '+esc(r.currency||'—')+'</small><strong>'+money(r.effective_value)+'</strong></div>':'')+'</div>'+
      '<div class="iv-receipt"><span class="iv-receipt-label">GR Status</span>'+['NO','POD','GR'].map(s=>'<button type="button" id="invoiceGrStatus_'+s+'" class="iv-tick '+s+(s===r.gr_status?' selected':'')+'" data-iv-gr="'+s+'" aria-pressed="'+(s===r.gr_status)+'"'+(!p.gr||cancelled?' disabled':'')+'><span class="iv-check">'+(s===r.gr_status?'<span>✓</span>':'')+'</span>'+(s==='NO'?'No':s)+'</button>').join('')+'<span class="iv-receipt-meta">'+esc(r.gr_status==='NO'?'No document received':(r.gr_received_display||'Receipt date requires review'))+(cancelled?' · Read-only':'')+'</span></div>'+
      '<div class="iv-information">'+facts.map(([k,v])=>'<div class="iv-fact"><span>'+esc(k)+'</span><strong>'+esc(v||'—')+'</strong></div>').join('')+'</div>'+reviewHTML(r)+
      '<div class="iv-section-head"><span>Invoice Items</span><small>'+r.lines.length+' lines'+(!p.money_hidden?' · '+esc(r.currency):'')+'</small></div><div id="invoiceItems" class="iv-table-scroll"></div>'+
        (r.cancellation_status!=='NONE'&&!p.money_hidden?'<div class="iv-financial-strip"><span>Original: '+esc(r.currency)+' '+money(r.issued_value)+'</span><span><strong>Cancelled: '+esc(r.currency)+' '+scaledMoney(decimal(r.issued_value,3)-decimal(r.effective_value,3))+'</strong></span><span>Remaining: '+esc(r.currency)+' '+money(r.effective_value)+'</span></div>':'')+
      '<div class="iv-next"><div><small>NEXT ACTION</small><strong>'+esc(r.workflow_label)+'</strong><p>'+esc(r.next_action||'')+'</p></div><span class="iv-sub">'+(r.pending_days==null?'':number(r.pending_days)+' days pending')+'</span></div>'+
      '<div class="iv-section-head"><span>'+esc(r.operation_label||'Invoice')+' · Status Updates</span>'+(!editable&&!cancelled&&w.edit_url?'<a class="btn btn-primary" data-iv-edit-operation href="'+esc(w.edit_url)+'">Edit Status Updates →</a>':'<small>'+(cancelled?'Read-only · Cancelled':editable?'Editable workflow':'Read-only')+'</small>')+'</div>'+relatedChoices(r)+
      '<form id="invoiceWorkflowForm"><div class="iv-table-scroll"><table class="iv-workflow" data-layout-eligible="false"><thead><tr><th>Field</th><th>Reference / Status</th><th>Added Date</th></tr></thead><tbody>'+fields.map(field=>'<tr><td><label for="invoiceField_'+esc(field.key)+'">'+esc(field.label)+'</label></td><td>'+fieldHTML(field,w.values||{})+'</td><td><span class="iv-auto-date">'+esc(field.added_date||'—')+'</span></td></tr>').join('')+'</tbody></table></div><div id="invoiceCorrectionRow" class="iv-mp-link" hidden><label for="invoiceWorkflowReason">Correction Reason</label><input id="invoiceWorkflowReason" maxlength="4000" placeholder="Explain the correction to an existing reference or completed stage"></div><div class="iv-workflow-actions"><span>Reference dates are recorded on first save. Corrections retain the original added date.</span>'+(canSave?'<button type="submit" class="btn btn-primary" id="invoiceSaveWorkflow">Save Status Updates</button>':'<span>'+(cancelled?'Cancelled invoice · Workflow locked':state.sublist==='all'?'Operation-specific fields are read-only here.':'Workflow changes are not permitted.')+'</span>')+'</div><div id="invoiceWorkflowError" class="iv-error" role="alert" hidden></div></form>'+
      remarksHTML(r)+
      ((r.history||[]).length?'<details class="iv-history"><summary>Activity &amp; GR History</summary>'+r.history.map(e=>'<p><strong>'+esc(e.reference||e.action)+'</strong> · '+esc(e.actor_name)+' · '+esc(e.created_display)+'<br>'+esc(e.summary||e.action||'')+(e.reason?' · '+esc(e.reason):'')+(e.previous!=null?'<br>Previous: '+esc(typeof e.previous==='object'?JSON.stringify(e.previous):e.previous):'')+(e.new!=null?'<br>New: '+esc(typeof e.new==='object'?JSON.stringify(e.new):e.new):'')+'</p>').join('')+'</details>':'')+
      cancellationHistory(r)+'<div class="iv-cancel-footer"><span>'+esc(cancelled?'All invoice quantities cancelled.':r.cancellation_status==='PARTIAL'?'Partially cancelled · Original quantities retained.':'Cancel all or selected invoice quantities.')+'</span>'+((p.cancel_full||p.cancel_partial)?'<button type="button" class="btn iv-danger" id="invoiceOpenCancellation"'+(cancelled?' disabled':'')+'>'+(cancelled?'Invoice Cancelled':'Cancel Invoice')+'</button>':'')+'</div>';
    const table=tableFrom('invoiceItemsTemplate',r.lines,(line,key)=>({line_number:line.line_number,item_code:line.code,item_name:line.name,effective_qty:number(quantity(line,'effective_qty')),unit_price:line.financial_review||line.unit_price==null?'Requires Review':number(line.unit_price),vat_rate:line.financial_review||line.vat_rate==null?'Requires Review':number(line.vat_rate)+'%',effective_value:money(line.effective_value)})[key]);
    const foot=table.createTFoot(),tr=foot.insertRow();
    [...table.tHead.rows[0].cells].forEach(head=>{const td=tr.insertCell();td.dataset.layoutColumn=head.dataset.layoutColumn;td.textContent=head.dataset.layoutColumn==='item_name'?'Total':head.dataset.layoutColumn==='effective_qty'?number(r.total_qty_exact??r.total_qty):head.dataset.layoutColumn==='effective_value'?money(r.effective_value):'';if(['effective_qty','effective_value'].includes(head.dataset.layoutColumn))td.className='quantity-cell';});
    $('invoiceItems').replaceChildren(table);
    workflowBaseline.clear();$('invoiceDetail').querySelectorAll('[data-workflow-field]').forEach(el=>workflowBaseline.set(el.dataset.workflowField,el.value));
    reviewBaseline.clear();$('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]').forEach(el=>reviewBaseline.set(el.name,el.value));
    mountLifecycle(r);document.dispatchEvent(new Event('apex:results-updated'));markDirty();correctionVisibility();fitPanels();
  }
  function correctionVisibility() {
    const el=$('invoiceCorrectionRow');if(!el)return;
    const old=state.invoice?.workflow?.values||{};
    el.hidden=!state.invoice?.workflow?.reconciliation_required&&(!state.dirty||![...$('invoiceDetail').querySelectorAll('[data-workflow-field]')].some(n=>{
      const previous=old[n.dataset.workflowField];return previous!=null&&String(previous)!==''&&!['PENDING','NO','0'].includes(String(previous))&&String(n.value)!==String(previous)&&date(previous)!==n.value;
    }));
  }
  async function mutate(name,payload,{keepWorkflow=true,keepRemarks=true,keepReview=true,closeCancel=false,closeRemarks=false,closeRemoval=false,pathValues={}}={}) {
    if(state.busy)return false;state.busy=true;root.setAttribute('aria-busy','true');markDirty();
    const id=state.invoice.id,draft=snapshotDraft(),scroll=$('invoiceDetail').scrollTop,leftScroll=$('invoiceRecords').scrollTop;
    const frozen=new Map(),freezeEditors=()=>document.querySelectorAll('#invoiceDetail input,#invoiceDetail textarea,#invoiceDetail select,#invoiceDetail button,#invoiceCancelForm input,#invoiceCancelForm textarea,#invoiceCancelForm select,#invoiceCancelForm button,#invoiceRemarkForm input,#invoiceRemarkForm textarea,#invoiceRemarkForm button,#invoiceRemoveRemarkForm button').forEach(n=>{if(!frozen.has(n))frozen.set(n,n.disabled);n.disabled=true;});
    freezeEditors();
    try {
      const result=await request(apiUrl(name,id,pathValues),{method:'POST',body:JSON.stringify(payload)});
      if(state.selected!==String(id))return true;
      state.invoice=result.invoice;if(state.invoice.fully_cancelled)keepWorkflow=false;
      state.dirty=keepWorkflow?draft.dirty:false;state.remarkDirty=keepRemarks?draft.remarkDirty:false;state.reviewDirty=keepReview?draft.reviewDirty:false;
      if(closeCancel)$('invoiceCancelDialog').close();
      if(closeRemarks)$('invoiceRemarkDialog').close();
      if(closeRemoval)$('invoiceRemoveRemarkDialog').close();
      renderDetail();restoreDraft({...draft,workflow:keepWorkflow?draft.workflow:{},reason:keepWorkflow?draft.reason:'',remarks:keepRemarks?draft.remarks:'',review:keepReview?draft.review:{},dirty:state.dirty,remarkDirty:state.remarkDirty,reviewDirty:state.reviewDirty});freezeEditors();
      $('invoiceDetail').scrollTop=scroll;
      const refreshed=await loadList({reconcileSelected:true});$('invoiceRecords').scrollTop=leftScroll;
      if(state.selected)$('invoiceDetail').scrollTop=scroll;
      toast(refreshed?.moved?'Invoice saved and moved out of the current filters.'+(refreshed.draft?' Your unsaved changes remain open.':''):(result.message||'Invoice saved.'));return true;
    } finally {state.busy=false;root.setAttribute('aria-busy','false');markDirty();for(const [node,disabled] of frozen)if(node.isConnected)node.disabled=disabled;restoreFocus(draft);if($('invoiceCancelDialog').open)calculateCancellation();}
  }
  async function saveGR(value,id=state.selected,control=null) {
    if(!allowed('gr')||state.busy)return;
    if(String(id)===state.selected&&state.invoice) {
      try{await mutate('gr_template',{gr_status:value,expected_version:state.invoice.version});}catch(error){errorAt('invoicePageError',error.message);}
    }else{
      if(control)control.disabled=true;
      try{const detail=await request(apiUrl('detail_template',id));await request(apiUrl('gr_template',id),{method:'POST',body:JSON.stringify({gr_status:value,expected_version:detail.invoice.version})});await loadList();toast('GR status saved.');}
      catch(error){if(control)control.value=control.dataset.previous;errorAt('invoicePageError',error.message);}finally{if(control)control.disabled=false;}
    }
  }
  // Integer arithmetic mirrors canonical three-decimal, half-up line net/VAT rounding.
  const decimal=(value,scale=9)=>{const m=/^(\d+)(?:\.(\d*))?$/.exec(String(value??''));if(!m)return null;return BigInt(m[1])*10n**BigInt(scale)+BigInt((m[2]||'').padEnd(scale,'0').slice(0,scale));};
  const rounded=(value,divisor)=>(value+divisor/2n)/divisor;
  function gross(line,qty) {
    const unit=decimal(line.unit_price),rate=decimal(line.vat_rate,3);
    if(line.financial_review||unit===null||rate===null){
      const issuedUnit=decimal(line.inclusive_unit_price);
      return issuedUnit===null?null:rounded(issuedUnit*BigInt(qty),1000000n);
    }
    const net=rounded(unit*BigInt(qty),1000000n),vat=rounded(net*rate,100000n);return net+vat;
  }
  const scaledMoney=value=>value===null?'—':money(String(value/1000n)+'.'+String(value%1000n).padStart(3,'0'));
  let cancellationKey=null,cancelOpener=null;
  function cancellationExternal() {const r=state.invoice,w=r?.workflow?.values||{};return Boolean(r?.external_reconciliation_required||r?.external_processing||w.nupco_invoice_number||w.rgr_number||w.nupco_gr_number||w.hospital_portal_status==='UPLOADED'||['SUBMITTED','APPROVED'].includes(w.marketplace_status)||['PAID','PARTIAL'].includes(w.payment_status));}
  function openCancellation() {
    if(!state.invoice||state.invoice.fully_cancelled)return;cancelOpener=document.activeElement;cancellationKey=idKey();$('invoiceCancelForm').reset();errorAt('invoiceCancelError','');
    const r=state.invoice,p=permissions();$('invoiceCancelSubtitle').textContent=r.invoice_number+' · '+(r.operation_label||'Requires Review')+' · '+(r.info.facility||'');
    $('invoiceCancelWarning').textContent=(cancellationExternal()?'This invoice has external processing or payment records. Internal cancellation changes effective invoice quantities only. A credit note, portal correction or payment reconciliation must be completed separately; original payments, issued values and physical warehouse movements are retained.':'Cancellation adjusts effective invoice quantities. Original quantities, prices, documents, remarks and warehouse movements are preserved.')+
      (r.lines.some(l=>l.financial_review)?' Some historical VAT rates require review. Their cancellation values use the preserved issued VAT-inclusive unit price; no VAT rate is assumed.':'');
    $('invoiceReconcileLabel').hidden=!cancellationExternal();
    const modes=$('invoiceCancelForm').querySelectorAll('input[name="cancel_mode"]');modes.forEach(n=>{n.disabled=n.value==='full'?!p.cancel_full:!p.cancel_partial;n.checked=n.value===(p.cancel_full?'full':'partial');});
    renderCancellationRows();$('invoiceCancelDialog').showModal();
  }
  function renderCancellationRows() {
    const mode=$('invoiceCancelForm').querySelector('input[name="cancel_mode"]:checked')?.value||'full';
    const table=tableFrom('invoiceCancellationTemplate',state.invoice.lines,(line,key,cell)=>{
      if(key==='item'){const holder=cell.firstElementChild||document.createElement('span'),title=holder.querySelector('[data-invoice-slot="item_name"]')||document.createElement('strong'),sub=holder.querySelector('[data-invoice-slot="item_meta"]')||document.createElement('small');title.textContent=line.name;sub.textContent=line.code+' · Line '+line.line_number;sub.className='iv-item-code';holder.replaceChildren(title,sub);return holder;}
      if(key==='cancel_qty'){const input=cell.querySelector('[data-invoice-slot="cancel_qty"]')||document.createElement('input');input.type='text';input.inputMode='numeric';input.pattern='[0-9]+';input.required=true;input.value=mode==='full'?quantity(line,'effective_qty'):'0';input.readOnly=mode==='full'||BigInt(quantity(line,'effective_qty'))===0n;input.dataset.cancelLine=line.id;input.setAttribute('aria-label','Cancel quantity for '+line.code+' '+line.name);return input;}
      return key==='original_qty'?number(quantity(line,'original_qty')):key==='available_qty'?number(quantity(line,'effective_qty')):key==='remaining_qty'?number(quantity(line,'effective_qty')):'0.00';
    });
    $('invoiceCancelTable').replaceChildren(table);calculateCancellation();document.dispatchEvent(new Event('apex:results-updated'));
  }
  function calculateCancellation() {
    const r=state.invoice;if(!r)return null;const mode=$('invoiceCancelForm').querySelector('input[name="cancel_mode"]:checked')?.value||'full';
    const moneyHidden=allowed('money_hidden');
    let valid=true,remaining=0n,amount=0n,current=0n,lines=[],financialReview=false;
    const inputs=new Map([...$('invoiceCancelTable').querySelectorAll('[data-cancel-line]')].map(n=>[n.dataset.cancelLine,n]));
    for(const line of r.lines){
      const input=inputs.get(String(line.id)),available=BigInt(quantity(line,'effective_qty'));
      const digits=/^\d+$/.test(input?.value||''),qty=digits?BigInt(input.value):0n;
      const ok=input&&digits&&input.validity.valid&&qty>=0n&&qty<=available;
      const before=gross(line,available),after=ok?gross(line,available-qty):before;
      financialReview||=!moneyHidden&&(before===null||after===null);valid&&=Boolean(ok);remaining+=ok?available-qty:available;
      if(before!==null)current+=before;
      if(ok&&before!==null&&after!==null)amount+=before-after;
      const row=input?.closest('tr');if(row){row.querySelector('[data-layout-column="remaining_qty"]').textContent=ok?number(available-qty):'—';const value=row.querySelector('[data-layout-column="cancelled_value"]');if(value)value.textContent=ok&&before!==null&&after!==null?scaledMoney(before-after):'Requires Review';}
      if(ok&&qty>0n)lines.push({invoice_line_id:String(line.id),quantity:String(qty)});
    }
    const error=financialReview?'The historical price information requires review before cancellation.':!valid?'Enter whole quantities from zero to the available quantity.':!lines.length?'Enter a quantity to cancel.':mode==='partial'&&remaining===0n?'Select Full Cancellation to cancel all remaining quantities.':'';
    $('invoiceCancelCurrent').textContent=(r.currency||'')+' '+money(r.effective_value);$('invoiceCancelAmount').textContent=financialReview?'Requires Review':scaledMoney(amount);$('invoiceCancelRemaining').textContent=financialReview?'Requires Review':scaledMoney(current-amount);
    $('invoiceCancelCurrent').closest('.iv-cancel-totals').hidden=moneyHidden;
    const reason=$('invoiceCancelReason').value.trim(),ack=!cancellationExternal()||$('invoiceReconcileConfirm').checked;
    $('invoiceCancelConfirm').disabled=Boolean(error)||!reason||!ack||state.busy;errorAt('invoiceCancelError',error);
    return {mode,lines,reason,error,ack};
  }
  function setView() {
    $('invoiceSplit').hidden=state.full;$('invoiceFullView').hidden=!state.full;$('invoiceViewSwitch').textContent=state.full?'Split View':'Full View';$('invoiceViewSwitch').setAttribute('aria-pressed',String(state.full));syncCardScroll();
  }
  function fitPanels() {
    resizeQueued=false;const target=state.full?$('invoiceFullView'):$('invoiceSplit'),top=target.getBoundingClientRect().top;
    root.style.setProperty('--iv-split-height',Math.max(440,Math.floor(window.innerHeight-top-20))+'px');syncCardScroll();
  }
  function scheduleFit() {if(!resizeQueued){resizeQueued=true;requestAnimationFrame(fitPanels);}}
  for(const field of filters.elements){if(field.name&&initial.has(field.name))field.value=initial.get(field.name);}
  filters.elements.sort.querySelector('option[value="pending"]').value='oldest_pending';
  if(initial.get('sort')==='pending')initial.set('sort','oldest_pending');
  $('invoiceExport').hidden=!allowed('export');
  renderNavigation();
  for(const field of filters.elements){if(field.name&&initial.has(field.name))field.value=initial.get(field.name);}
  filters.addEventListener('submit',event=>{event.preventDefault();if(!clearForNavigation())return;state.page=1;emptyDetail();loadList();});
  filters.elements.q.addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{if(state.busy||hasDraft())return;state.page=1;emptyDetail();loadList();},350);});
  filters.addEventListener('change',event=>{if(event.target.matches('select')&&!state.busy&&!hasDraft()){state.page=1;emptyDetail();loadList();}});
  root.addEventListener('click',event=>{
    const internal=event.target.closest('[data-iv-sublist],[data-iv-edit-operation]');
    if(internal&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey&&event.button===0){
      event.preventDefault();event.stopPropagation();
      const key=internal.dataset.ivSublist||state.invoice?.operation_type,id=internal.hasAttribute('data-iv-edit-operation')?state.invoice?.id:null;
      if(key)void switchView(key,{selected:id});return;
    }
    const toggle=event.target.closest('[data-iv-toggle]');if(toggle){const open=toggle.getAttribute('aria-expanded')!=='true';toggle.setAttribute('aria-expanded',String(open));$(toggle.dataset.ivToggle).hidden=!open;scheduleFit();rememberView();return;}
    const record=event.target.closest('[data-invoice-id]');if(record){selectInvoice(record.dataset.invoiceId);return;}
    const fullRecord=event.target.closest('[data-invoice-full-id]');if(fullRecord){if(!clearForNavigation())return;state.full=false;setView();selectInvoice(fullRecord.dataset.invoiceFullId,{ask:false});return;}
    const page=event.target.closest('[data-iv-page]');if(page&&!page.disabled){if(!clearForNavigation())return;state.page=Number(page.dataset.ivPage);emptyDetail();loadList();return;}
    const queue=event.target.closest('[data-iv-queue]');if(queue){if(!clearForNavigation())return;state.queue=queue.dataset.ivQueue;state.page=1;emptyDetail();loadList();return;}
    const receipt=event.target.closest('[data-iv-gr]');if(receipt){saveGR(receipt.dataset.ivGr);return;}
    const remove=event.target.closest('[data-remove-card-field]');if(remove){const i=Number(remove.dataset.removeCardField);state.cardDraft.fields.splice(i,1);state.cardDraft.column_widths.splice(i,1);renderCardEditor();return;}
    if(event.target.closest('[data-iv-retry]')){loadList({initialLoad:true});return;}
    if(event.target.closest('[data-iv-detail-retry]')){selectInvoice(state.selected,{ask:false});return;}
    if(event.target.closest('#invoiceOpenCancellation')){openCancellation();return;}
    if(event.target.closest('#invoiceAddRemark')){openRemarkDialog();return;}
    const remarkRemoval=event.target.closest('[data-remove-remark-id]');if(remarkRemoval){openRemarkRemoval(remarkRemoval.dataset.removeRemarkId);return;}
    const link=event.target.closest('a');if(link&&(state.busy||hasDraft())&&!clearForNavigation())event.preventDefault();
  });
  root.addEventListener('input',event=>{
    if(event.target.matches('[data-workflow-field],#invoiceWorkflowReason')){state.dirty=true;markDirty();correctionVisibility();}
    if(event.target.id==='invoiceNewRemark'){state.remarkDirty=Boolean(event.target.value);markDirty();}
    if(event.target.closest('#invoiceReviewForm')){state.reviewDirty=true;markDirty();}
    if(event.target.matches('[data-card-width]'))state.cardDraft.column_widths[Number(event.target.dataset.cardWidth)]=Number(event.target.value);
  });
  root.addEventListener('change',event=>{
    const el=event.target;
    if(el.matches('[data-workflow-field]')){state.dirty=true;markDirty();correctionVisibility();}
    if(el.closest('#invoiceReviewForm')){state.reviewDirty=true;markDirty();}
    if(el.matches('[data-invoice-gr-id]'))saveGR(el.value,el.dataset.invoiceGrId,el);
    if(el.matches('[data-card-choice]')){state.cardDraft.fields[Number(el.dataset.cardChoice)]=el.value;renderCardEditor();}
    if(el.id==='invoiceShowReference')state.cardDraft.show_reference=el.checked;
    if(el.id==='invoiceMarketplaceLink'){
      const linked=(state.invoice.workflow.marketplace_submissions||[]).find(s=>String(s.id)===el.value);
      if(linked){for(const [key,value] of [['marketplace_reference',linked.external_reference||linked.marketplace_reference||''],['marketplace_status',linked.status]]){const target=$('invoiceField_'+key);if(target)target.value=value;}}
    }
    if(el.dataset.workflowField==='final_submission_id'){
      const linked=(state.invoice.workflow.final_submissions||[]).find(s=>String(s.id)===el.value);
      if(linked&&$('invoiceField_nupco_invoice_number'))$('invoiceField_nupco_invoice_number').value=linked.external_reference||linked.nupco_invoice_number||'';
    }
    if(el.id==='invoiceASNLink'){
      const asn=(state.invoice.workflow.asn_options||[]).find(s=>String(s.id)===el.value);
      if(asn){if($('invoiceField_asn_number'))$('invoiceField_asn_number').value=asn.asn_number||asn.number||asn.reference;if($('invoiceField_asn_delivery_date'))$('invoiceField_asn_delivery_date').value=date(asn.delivery_date);}
    }
  });
  root.addEventListener('keydown',event=>{
    if(event.key==='Enter'&&event.target.matches('[data-iv-page-size]')){
      event.preventDefault();const n=Number(event.target.value);if(!event.target.reportValidity()||!Number.isInteger(n)||n<1||n>500)return;if(!clearForNavigation())return;state.perPage=n;state.page=1;emptyDetail();loadList();
    }
  });
  $('invoiceViewSwitch').addEventListener('click',()=>{if(state.busy)return;state.full=!state.full;setView();syncLocation();scheduleFit();rememberView();document.dispatchEvent(new Event('apex:results-updated'));});
  $('invoiceClearFilters').addEventListener('click',()=>{
    if(!clearForNavigation())return;
    filters.reset();state.actionRequired='';
    const actionField=filters.elements.namedItem('action_required');if(actionField)actionField.value='';
    state.queue='all';state.page=1;emptyDetail();
    document.dispatchEvent(new Event('apex:action-filter-changed'));loadList();
  });
  $('invoiceAddField').addEventListener('click',()=>{const p=state.cardDraft;if(!p||p.fields.length>=7)return;const next=p.fields_available.find(f=>!p.fields.includes(f.id));if(next){p.fields.push(next.id);p.column_widths.push(100);renderCardEditor();}});
  $('invoiceCardPreferences').addEventListener('submit',async event=>{
    event.preventDefault();const p=state.cardDraft,message=$('invoiceCardMessage');if(!p||!event.target.reportValidity())return;
    if(p.fields.length<1||p.fields.length>7||new Set(p.fields).size!==p.fields.length||p.column_widths.some(n=>!Number.isInteger(n)||n<30||n>360)){message.textContent='Choose unique fields and whole-number widths from 30 to 360 pixels.';message.className='is-error';return;}
    state.cardsSaving=true;$('invoiceSaveCards').disabled=true;message.textContent='Saving…';
    try{const result=await request(config.urls.preferences+'?sublist='+encodeURIComponent(state.sublist),{method:'POST',body:JSON.stringify({fields:p.fields,column_widths:p.column_widths,show_reference:p.show_reference,version:state.preferences.version})});state.preferences=normalizePrefs(result.configuration||result.preferences||result.result||result);state.cardDraft=structuredClone(state.preferences);state.offset=0;renderRecords();renderCardEditor();message.textContent='Your card preferences have been saved.';message.className='';}
    catch(error){message.textContent=error.message;message.className='is-error';}finally{state.cardsSaving=false;$('invoiceSaveCards').disabled=false;}
  });
  $('invoiceDetail').addEventListener('submit',async event=>{
    const form=event.target;event.preventDefault();event.stopPropagation();if(state.busy||!state.invoice)return;
    if(form.id==='invoiceWorkflowForm'){
      const values={...Object.fromEntries([...$('invoiceDetail').querySelectorAll('[data-workflow-field]')].filter(n=>!n.disabled).map(n=>[n.dataset.workflowField,n.value.trim()])),...snapshotDraft().workflow};
      errorAt('invoiceWorkflowError','');
      try{await mutate('workflow_template',{sublist:state.sublist,expected_version:state.invoice.version,values,reason:$('invoiceWorkflowReason')?.value.trim()||''},{keepWorkflow:false});}
      catch(error){errorAt('invoiceWorkflowError',error.message);if(/reason/i.test(error.message)){$('invoiceCorrectionRow').hidden=false;$('invoiceWorkflowReason').focus();}}
    }else if(form.id==='invoiceReviewForm'){
      if(!form.reportValidity())return;const data=Object.fromEntries(new FormData(form));
      const lines=state.invoice.lines.filter(l=>l.financial_review).map(l=>({invoice_line_id:String(l.id),vat_rate:data['vat_'+l.id]}));
      try{await mutate('review_template',{expected_version:state.invoice.version,operation_type:data.operation_type,invoice_date:data.invoice_date,currency:data.currency,reason:data.reason,lines},{keepWorkflow:false,keepReview:false});}
      catch(error){errorAt('invoicePageError',error.message);}
    }
  });
  let remarkOpener=null,removalOpener=null,removeRemarkId=null;
  function openRemarkDialog() {
    if(state.busy||!state.invoice||!allowed('remarks'))return;
    remarkOpener=document.activeElement;$('invoiceRemarkReference').textContent=state.invoice.invoice_number;
    $('invoiceRemarkForm').reset();errorAt('invoiceRemarkError','');state.remarkDirty=false;markDirty();
    $('invoiceRemarkDialog').showModal();$('invoiceNewRemark').focus();
  }
  function openRemarkRemoval(id) {
    if(state.busy||!state.invoice)return;
    const remark=state.invoice.remarks.find(entry=>String(entry.id)===String(id));if(!remark?.can_remove)return;
    removeRemarkId=String(remark.id);removalOpener=document.activeElement;
    $('invoiceRemoveRemarkReference').textContent=state.invoice.invoice_number;
    errorAt('invoiceRemoveRemarkError','');$('invoiceRemoveRemarkDialog').showModal();
  }
  $('invoiceNewRemark').addEventListener('input',()=>{state.remarkDirty=Boolean($('invoiceNewRemark').value);markDirty();});
  $('invoiceRemarkForm').addEventListener('submit',async event=>{
    event.preventDefault();event.stopPropagation();if(state.busy||!state.invoice)return;
    const text=$('invoiceNewRemark').value.trim();errorAt('invoiceRemarkError','');
    if(!text){errorAt('invoiceRemarkError','Enter a meaningful remark before saving.');$('invoiceNewRemark').focus();return;}
    try{await mutate('remarks_template',{text},{keepRemarks:false,closeRemarks:true});}catch(error){errorAt('invoiceRemarkError',error.message);}
  });
  $('invoiceRemoveRemarkForm').addEventListener('submit',async event=>{
    event.preventDefault();event.stopPropagation();if(state.busy||!removeRemarkId||!state.invoice)return;
    errorAt('invoiceRemoveRemarkError','');
    try{await mutate('remark_remove_template',{sublist:state.sublist},{pathValues:{remark_id:removeRemarkId},closeRemoval:true});}
    catch(error){errorAt('invoiceRemoveRemarkError',error.message);}
  });
  for(const [id,attribute] of [['invoiceRemarkDialog','data-iv-remark-close'],['invoiceRemoveRemarkDialog','data-iv-remark-remove-close']]){
    const dialog=$(id);dialog.querySelectorAll('['+attribute+']').forEach(button=>button.addEventListener('click',()=>{if(!state.busy)dialog.close();}));
    dialog.addEventListener('cancel',event=>{if(state.busy)event.preventDefault();});
  }
  $('invoiceRemarkDialog').addEventListener('close',()=>{
    $('invoiceRemarkForm').reset();state.remarkDirty=false;markDirty();
    (remarkOpener?.isConnected?remarkOpener:$('invoiceAddRemark'))?.focus({preventScroll:true});
  });
  $('invoiceRemoveRemarkDialog').addEventListener('close',()=>{
    removeRemarkId=null;(removalOpener?.isConnected?removalOpener:$('invoiceAddRemark'))?.focus({preventScroll:true});
  });
  $('invoiceCardScroll').addEventListener('scroll',event=>{state.offset=event.target.scrollLeft;$('invoiceRecords').querySelectorAll('.iv-card-viewport').forEach(n=>n.scrollLeft=state.offset);});
  $('invoiceCancelForm').addEventListener('change',event=>{if(event.target.name==='cancel_mode')renderCancellationRows();else calculateCancellation();});
  $('invoiceCancelForm').addEventListener('input',calculateCancellation);
  document.querySelectorAll('[data-iv-cancel-close]').forEach(button=>button.addEventListener('click',()=>{if(!state.busy)$('invoiceCancelDialog').close();}));
  $('invoiceCancelDialog').addEventListener('cancel',event=>{if(state.busy)event.preventDefault();});
  $('invoiceCancelDialog').addEventListener('close',()=>{cancelOpener?.focus?.();});
  $('invoiceCancelForm').addEventListener('submit',async event=>{
    event.preventDefault();const draft=calculateCancellation();if(!draft||draft.error||!draft.reason||!draft.ack||state.busy)return;$('invoiceCancelConfirm').disabled=true;
    try{await mutate('cancellations_template',{mode:draft.mode,lines:draft.lines,reason:draft.reason,idempotency_key:cancellationKey,expected_version:state.invoice.version,acknowledge_reconciliation:!cancellationExternal()||$('invoiceReconcileConfirm').checked,reconciliation_reason:cancellationExternal()?draft.reason:''},{closeCancel:true});}
    catch(error){errorAt('invoiceCancelError',error.message);$('invoiceCancelConfirm').disabled=false;}
  });
  window.addEventListener('beforeunload',event=>{if(state.busy||hasDraft()){event.preventDefault();event.returnValue='';}});
  window.addEventListener('resize',scheduleFit);
  document.addEventListener('apex:invoice-imported',async event=>{
    const result=event.detail||{};
    try{
      await loadList({reconcileSelected:true});
      if(!hasDraft()){
        const selected=state.selected||(state.sublist==='all'?(result.invoice_ids||[])[0]:null);
        if(selected)await selectInvoice(selected,{ask:false});
      }
      toast(result.message||'Invoice import completed.');
    }catch(error){errorAt('invoicePageError','Import completed, but the register could not refresh: '+error.message);}
  });
  new ResizeObserver(scheduleFit).observe($('invoiceRecords'));
  document.fonts?.ready.then(scheduleFit);
  window.addEventListener('pagehide',()=>{listController?.abort();detailController?.abort();clearTimeout(searchTimer);clearTimeout(viewSaveTimer);void flushViewPreferences();});
  async function initialize() {
    const serial=++state.viewRequest,key=state.sublist;state.viewLoading=true;root.inert=true;root.setAttribute('aria-busy','true');
    try{
    const settings=await readViewPreferences(key);if(serial!==state.viewRequest||key!==state.sublist)return;
    const effective={...settings,filters:{...(settings.filters||{})}};
    // Explicit invoice links must remain useful even when a saved search would
    // otherwise hide that record; they never select another invoice.
    if(state.selected){effective.filters={};effective.page=1;effective.queue='all';}
    for(const field of filters.elements)if(field.name&&initial.has(field.name))effective.filters[field.name]=initial.get(field.name);
    if(initial.has('page'))effective.page=Number(initial.get('page'));
    if(initial.has('per_page'))effective.per_page=Number(initial.get('per_page'));
    if(initial.has('queue'))effective.queue=initial.get('queue');
    if(initial.has('view'))effective.full=initial.get('view')==='full';else if(config.full_view)effective.full=true;
    applyViewSettings(effective);renderNavigation();setView();await loadList({initialLoad:true});
    }finally{if(serial===state.viewRequest){state.viewLoading=false;root.inert=false;root.setAttribute('aria-busy','false');}}
  }
  setView();void initialize();
})();
