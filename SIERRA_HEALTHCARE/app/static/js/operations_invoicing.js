/* Canonical invoice workspace; authorized display snapshots use the central cache. */
(() => {
  'use strict';
  const root = document.getElementById('invoiceWorkspace');
  const bootstrap = document.getElementById('invoiceOperationsConfig');
  if (!root || !bootstrap || root.dataset.operationsInvoicingBound) return;
  root.dataset.operationsInvoicingBound = '1';
  const config = JSON.parse(bootstrap.textContent), $ = id => document.getElementById(id);
  // A saved desktop table preference must not override a compact session.
  // A deliberate Full View selection still works in the current mobile tab.
  const smallScreen=()=>['phone','tablet'].includes(document.documentElement.dataset.apexLayout);
  let mobileWide=false,previouslySmall=smallScreen();
  const wideRegister=()=>smallScreen()?mobileWide:state.full;
  const setWide=value=>{if(smallScreen())mobileWide=value;else state.full=value};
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
  const canonicalDate = value => {const text=String(value||'');if(!/^\d{4}-\d{2}-\d{2}$/.test(text))return '';const parsed=new Date(text+'T00:00:00Z');return Number.isFinite(parsed.getTime())&&parsed.toISOString().slice(0,10)===text?text:'';};
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const initial = new URLSearchParams(location.search), filters = $('invoiceQueryForm');
  for(const [key,value] of Object.entries(config.filters||{}))if(value!=null&&!initial.has(key)){
    for(const entry of [].concat(value))if(entry!=='')initial.append(key,entry);
  }
  const state = {sublist: config.sublist || initial.get('sublist') || 'all', full: config.full_view === true, detailPage:config.detail_page===true,
    actionRequired: initial.get('action_required') || '',
    selected: config.selected_id == null ? (initial.get('selected') || initial.get('selected_invoice')) : String(config.selected_id),
    page: Number(initial.get('page') || 1), perPage: Number(initial.get('per_page') || 10), queue: initial.get('queue') || 'all',
    items:[], summaries:[], workflowEditing:false, pagination:{page:1,per_page:10,total:0,pages:1}, preferences:null, cardDraft:null, invoice:null,
    dirty:false, remarkDirty:false, reviewDirty:false, busy:false, cardsSaving:false, viewLoading:false, outsideView:false,
    listRequest:0, detailRequest:0, viewRequest:0, offset:0, cardSequence:0,
    listLoading:false, registerLoaded:false, registerNeedsRefresh:false, summaryKey:null, summaryLoaded:false, summaryRequest:0,
    secondaryRunning:false, secondaryAgain:false};
  let listController, detailController, summaryController, toastTimer, viewSaveTimer, resizeQueued = false, savingViews=false;
  const detailSections=new Map();
  const menus=window.ApexRegisterChoices;
  menus.invoiceSource(()=>{
    const url=new URL(config.urls.filter_options,location.origin);
    url.search=new URLSearchParams(new FormData(filters));
    url.searchParams.set('sublist',state.sublist);
    url.searchParams.set('queue',state.queue);
    if(state.actionRequired)url.searchParams.set('action_required',state.actionRequired);
    return url;
  });
  function readFilters(params){
    const data=Object.fromEntries(params);
    for(const key of ['facility_name','area'])data[key]=params.getAll(key);
    return data;
  }
  function readInitial(target){
    const values=readFilters(initial);
    for(const field of filters.elements){
      if(field.name&&initial.has(field.name))target[field.name]=values[field.name];
    }
    for(const key of ['facility_name','area'])if(initial.has(key))target[key]=values[key];
  }
  let exportedFilters=null;
  let committedFilters=null,remarkWatchController=null;
  const viewCache=new Map(),viewVersions=new Map(),viewSaved=new Map(),pendingViewSaves=new Map();
  const workflowBaseline=new Map(),reviewBaseline=new Map();
  const manualStatusDraft=new Map();
  const detailReturnKey='apex.invoice.detailReturn.v1.user.'+String(config.user_id||'');
  let detailReturn=null,detailPushedHere=false;
  const registerPath=new URL(config.urls.all||location.pathname,location.origin).pathname;
  if(state.detailPage){
    try{
      const saved=JSON.parse(window.ApexWorkspaceStorage.session.getItem(detailReturnKey)||'null');
      const target=saved&&new URL(saved.url,location.origin);
      if(saved&&target.origin===location.origin&&target.pathname===registerPath&&String(saved.selected)===state.selected&&Number.isFinite(saved.at)&&Date.now()-saved.at>=0&&Date.now()-saved.at<1800000)detailReturn=saved;
    }catch(_){/* The canonical URL still carries the applied register state. */}
  }
  const permissions = () => ({...(config.permissions || {}), ...(state.invoice?.permissions || {})});
  const operations = config.operations || [];
  const actualOperations = operations.filter(operation=>operation.key!=='cancelled');
  const cancelledView = () => state.sublist==='cancelled';
  const currentOperation = () => operations.find(o => o.key === state.sublist);
  const label = () => currentOperation()?.label || 'All Invoices';
  const allowed = key => permissions()[key] === true;
  const directInvoice = invoice => invoice?.operation_type === 'direct_customers';
  const canEditStatus = () => Boolean(state.invoice && !state.invoice.fully_cancelled && state.invoice.workflow?.editable !== false && (allowed('workflow') || allowed('payment') || (directInvoice(state.invoice) && allowed('gr'))));
  const isEditable = () => state.workflowEditing && canEditStatus();
  const apiUrl = (name, id, extra={}) => {
    let path=String(config.urls[name]||'');
    for(const [key,value] of Object.entries({id,...extra}))path=path.replace('{'+key+'}',encodeURIComponent(String(value)));
    const url=new URL(path,location.origin);
    url.searchParams.set('sublist',state.sublist);return url.pathname+url.search;
  };
  const idKey = () => crypto.randomUUID ? crypto.randomUUID() : 'invoice-'+Array.from(crypto.getRandomValues(new Uint32Array(4))).map(x=>x.toString(16)).join('-');
  const errorAt = (id, message) => { const node=$(id); node.textContent=message||''; node.hidden=!message; compactFeedback(id,message); };
  const statusTone = value => /cancel|delete|reject|review|^no$/i.test(String(value)) ? 'danger' : /paid$|ready|^gr$|approved|confirmed/i.test(String(value)) ? 'good' : 'warning';
  const badge = (value, tone, extra='') => '<span class="iv-badge '+esc(tone||statusTone(value))+' '+extra+'">'+esc(value||'—')+'</span>';
  const nextActionLabel = row => row.next_action_label||row.next_action||row.workflow_label||'Review Required';
  const nextActionTone = row => ({red:'danger',amber:'warning',blue:'info',green:'good',success:'good'})[row.next_action_tone]||row.next_action_tone||'warning';
  function toast(message) { $('invoiceToast').textContent=message; $('invoiceToast').hidden=false; clearTimeout(toastTimer); toastTimer=setTimeout(()=>{$('invoiceToast').hidden=true;},4200); }
  const hasDraft = () => state.dirty||state.remarkDirty||state.reviewDirty;
  function markDirty() { root.dataset.unsavedChanges=String(state.busy||hasDraft()); }
  async function clearForNavigation() {
    if (state.busy||state.cardsSaving) return false;
    if (hasDraft() && !(await window.erpDiscard('Leave the unsaved invoice changes?'))) return false;
    state.dirty=state.remarkDirty=state.reviewDirty=false; state.workflowEditing=false; markDirty(); window.ApexWorkspaceSwitch?.markClean(root); return true;
  }
  function snapshotDraft() {
    return {workflowEditing:state.workflowEditing,workflow: Object.fromEntries([...$('invoiceDetail').querySelectorAll('[data-workflow-field]')].filter(el=>state.dirty&&el.value!==workflowBaseline.get(el.dataset.workflowField)).map(el=>[el.dataset.workflowField,el.value])),
      manualStatuses:[...manualStatusDraft],reason:$('invoiceWorkflowReason')?.value||'', remarks:$('invoiceNewRemark')?.value||'', dirty:state.dirty, remarkDirty:state.remarkDirty,
      review:Object.fromEntries([...$('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]')].filter(el=>state.reviewDirty&&el.value!==reviewBaseline.get(el.name)).map(el=>[el.name,el.value])), reviewOpen:$('invoiceReviewDisclosure')?.open||false, reviewDirty:state.reviewDirty,
      stage:$('invoiceLifecycle')?.querySelector('[data-stage][aria-expanded="true"]')?.dataset.stage||null,
      focus:document.activeElement?.id,selectionStart:document.activeElement?.selectionStart,selectionEnd:document.activeElement?.selectionEnd};
  }
  function restoreDraft(draft) {
    if (!draft) return;
    setWorkflowEditing(Boolean(draft.workflowEditing));
    for (const el of $('invoiceDetail').querySelectorAll('[data-workflow-field]')) if (Object.hasOwn(draft.workflow,el.dataset.workflowField)) el.value=draft.workflow[el.dataset.workflowField];
    manualStatusDraft.clear();for(const [key,value] of draft.manualStatuses||[])manualStatusDraft.set(key,value);
    if ($('invoiceWorkflowReason')) $('invoiceWorkflowReason').value=draft.reason;
    if ($('invoiceNewRemark')) $('invoiceNewRemark').value=draft.remarks;
    for (const el of $('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]')) if(Object.hasOwn(draft.review||{},el.name))el.value=draft.review[el.name];
    if ($('invoiceReviewDisclosure')) $('invoiceReviewDisclosure').open=draft.reviewOpen;
    state.dirty=draft.dirty; state.remarkDirty=draft.remarkDirty; state.reviewDirty=Boolean(draft.reviewDirty&&$('invoiceReviewForm')); markDirty();syncReferenceDraft();correctionVisibility();
    if(draft.stage){const stage=$('invoiceLifecycle')?.querySelector('[data-stage="'+draft.stage+'"]');if(stage?.getAttribute('aria-expanded')!=='true')stage?.click();}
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
    if (window.ApexModuleLoading) return window.ApexModuleLoading.localCard('Invoicing').outerHTML;
    const markup=window.ApexPreview?.skeletonHTML?.()||'<div class="apex-preview-skeleton" role="status"><span class="apex-preview-label"></span><span class="apex-preview-bar title"></span><span class="apex-preview-bar"></span><span class="apex-preview-bar"></span></div>';
    const shell=document.createElement('div');shell.innerHTML=markup;shell.querySelector('.apex-preview-label').textContent='Preparing Invoicing Data…';return shell.innerHTML;
  }
  function query() {
    const q=new URLSearchParams(committedFilters||new FormData(filters));
    for(const [k,v] of [...q]) if(!String(v).trim()) q.delete(k);
    q.set('sublist',state.sublist);q.set('queue',state.queue);q.set('page',String(state.page));q.set('per_page',String(state.perPage));q.set('view',wideRegister()?'full':'split');
    if(state.actionRequired)q.set('action_required',state.actionRequired);else q.delete('action_required');
    return q;
  }
  function viewSettings() {
    return {filters:readFilters(new URLSearchParams(committedFilters||new FormData(filters))),
      page:state.page,per_page:state.perPage,queue:state.queue,full:state.full,
      open_panels:[...root.querySelectorAll('[data-iv-toggle][aria-expanded="true"]')].map(el=>el.dataset.ivToggle)};
  }
  // The in-memory view cache owns the active register, search and panels.
  // Only durable presentation choices cross a fresh workspace entry.
  function displayPreferences(settings={}) {
    return {per_page:Number(settings.per_page)||10,full:settings.full===true};
  }
  function viewPreferenceSignature(settings) {
    return JSON.stringify(displayPreferences(settings));
  }
  function rememberView(persist=true) {
    if(state.detailPage)return;
    const settings=viewSettings();
    viewCache.set(state.sublist,{settings,selected:state.selected,left:$('invoiceRecords').scrollTop,right:$('invoiceDetail').scrollTop,offset:state.offset});
    if(persist&&config.urls.view_preferences&&viewVersions.has(state.sublist)&&viewPreferenceSignature(settings)!==viewSaved.get(state.sublist)){
      pendingViewSaves.set(state.sublist,displayPreferences(settings));clearTimeout(viewSaveTimer);void flushViewPreferences();
    }
  }
  async function flushViewPreferences() {
    if(savingViews)return;savingViews=true;
    try{
      while(pendingViewSaves.size){
        const [key,settings]=pendingViewSaves.entries().next().value;pendingViewSaves.delete(key);
        try{
          const data=await request(config.urls.view_preferences+'?sublist='+encodeURIComponent(key),{method:'POST',keepalive:true,body:JSON.stringify({...settings,version:viewVersions.get(key)||0})});
          viewVersions.set(key,data.preferences.version);viewSaved.set(key,viewPreferenceSignature(settings));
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
      viewVersions.set(key,version);viewSaved.set(key,viewPreferenceSignature(settings));return {...defaults,...displayPreferences(settings)};
    }catch(error){toast('Saved view settings could not be loaded. '+error.message);return defaults;}
  }
  function applyViewSettings(settings={}) {
    filters.reset();
    for(const field of filters.elements){
      if(!field.name)continue;
      if(field.name==='action_required'){field.value=state.actionRequired;continue;}
      let value=settings.filters?.[field.name]??(field.name==='sort'?'newest':'');
      let display=value;
      if(field.name==='workflow_status'){
        value=config.main_stage_for_detail?.[String(value).toLowerCase()]||value;
        const stage=(config.main_stage_options||[]).find(stage=>stage.key===value);
        if(stage)display=stage.label;else if(value)value='';
      }
      if(field.tagName==='SELECT'&&value&&![...field.options].some(o=>o.value===value))field.append(new Option(display,value));
      field.value=value;
    }
    menus.restore(settings.filters);
    commitFilters();
    state.page=Number(settings.page)||1;state.perPage=Number(settings.per_page)||10;
    state.queue=settings.queue||'all';state.full=settings.full===true;
    for(const button of root.querySelectorAll('[data-iv-toggle]')){
      const open=(settings.open_panels||[]).includes(button.dataset.ivToggle);
      button.setAttribute('aria-expanded',String(open));$(button.dataset.ivToggle).hidden=!open;
    }
  }
  function commitFilters(){committedFilters=new URLSearchParams(new FormData(filters));}
  async function switchView(key,{selected=null}={}) {
    if(state.viewLoading)return;
    if(key!=='all'&&!operations.some(op=>op.key===key))return;
    if(key===state.sublist){if(selected)await selectInvoice(selected);return;}
    if(!(await clearForNavigation()))return;
    rememberView();const serial=++state.viewRequest;
    state.viewLoading=true;root.inert=true;root.setAttribute('aria-busy','true');
    try{
    ++state.detailRequest;detailController?.abort();clearDetailSections();++state.listRequest;listController?.abort();
    invalidateSummary({refresh:false});state.summaryKey=null;menus.close();
    state.sublist=key;state.invoice=null;state.preferences=null;state.cardDraft=null;state.outsideView=false;
    state.items=[];state.selected=null;$('invoiceRecords').innerHTML=skeleton();
    $('invoiceDetail').innerHTML='<p class="aw-empty">Select an invoice to view its documents and workflow.</p>';
    $('invoiceDetail').dataset.previewRecord='';window.ApexEmptyPreviews?.scan();renderNavigation();
    const settings=await readViewPreferences(key);if(serial!==state.viewRequest)return;
    applyViewSettings(settings);const remembered=viewCache.get(key);
    state.selected=selected==null?null:String(selected);state.offset=remembered?.offset||0;
    const result=await loadList({initialLoad:true,reconcileSelected:!selected});if(serial!==state.viewRequest)return;
    if(result?.moved)toast('The previously selected invoice has moved out of this view’s filters.');
    $('invoiceRecords').scrollTop=remembered?.left||0;
    if(!selected&&state.selected)$('invoiceDetail').scrollTop=remembered?.right||0;
    rememberView();
    }finally{if(serial===state.viewRequest){state.viewLoading=false;root.inert=false;root.setAttribute('aria-busy','false');}}
  }
  function syncLocation() {
    const q=query();if(state.selected)q.set('selected',state.selected);q.set('view',wideRegister()?'full':'split');
    const canonical=new URL(state.detailPage&&state.selected?String(config.urls.full_detail_template).replace('{id}',encodeURIComponent(state.selected)):config.urls.all||location.pathname,location.origin);
    if(window.ApexFolio?.visible&&mobileDocument()){
      const loc=new URLSearchParams(location.search);
      for(const k of ['_p','_line','_find','_which','_all','_panel'])if(loc.has(k))q.set(k,loc.get(k));
      if(window.ApexFolio.selected)q.set('selected',window.ApexFolio.selected);
    }
    history.replaceState(history.state,'',canonical.pathname+'?'+q.toString());
    updateDetailNavigation();
  }
  function registerURL() {
    const q=query();if(state.selected&&!state.outsideView)q.set('selected',state.selected);
    return registerPath+'?'+q.toString();
  }
  function fullDetailURL(id) {
    const target=new URL(String(config.urls.full_detail_template).replace('{id}',encodeURIComponent(String(id))),location.origin);
    const q=query();q.set('selected',String(id));target.search=q.toString();return target.pathname+target.search;
  }
  function updateDetailNavigation() {
    const full=$('invoiceOpenFullDetail');if(full){full.hidden=state.detailPage;if(state.invoice)full.href=fullDetailURL(state.invoice.id);}
    const back=$('invoiceReturnToRegister');if(back){back.hidden=!state.detailPage;back.href=registerURL();}
  }
  function rememberDetailReturn() {
    detailReturn={at:Date.now(),url:registerURL(),selected:state.selected,left:$('invoiceRecords').scrollTop,
      right:$('invoiceDetail').scrollTop,offset:state.offset,windowX:window.scrollX,windowY:window.scrollY};
    // Same-tab presentation state only. Never persist Invoice payloads,
    // quantities, authorization decisions or session credentials here.
    try{window.ApexWorkspaceStorage.session.setItem(detailReturnKey,JSON.stringify(detailReturn));}catch(_){}
  }
  function openFullDetail() {
    if(state.detailPage||state.busy||state.cardsSaving||!state.invoice)return;
    rememberDetailReturn();rememberView(false);
    ++state.summaryRequest;summaryController?.abort();menus.close();
    history.replaceState({...history.state,apexInvoiceView:'register'},'',registerURL());
    history.pushState({...history.state,apexInvoiceView:'detail'},'',fullDetailURL(state.invoice.id));
    detailPushedHere=true;state.detailPage=true;setView();fitPanels();
    $('invoiceDetail').scrollTop=detailReturn.right;
  }
  async function returnToRegister({fromHistory=false}={}) {
    if(!state.detailPage||state.busy||state.cardsSaving)return;
    if(!fromHistory&&detailPushedHere){history.back();return;}
    state.detailPage=false;detailPushedHere=false;setView();
    const removed=state.outsideView&&!hasDraft();
    if(removed)emptyDetail();
    if(!state.registerLoaded){
      await readViewPreferences(state.sublist);
      await loadList({keepDetail:true,reconcileSelected:true});
    }else if(state.registerNeedsRefresh){await loadList({keepDetail:true,reconcileSelected:true});}
    else syncLocation();
    state.registerNeedsRefresh=false;fitPanels();
    $('invoiceRecords').scrollTop=Number(detailReturn?.left)||0;
    if(state.selected)$('invoiceDetail').scrollTop=Number(detailReturn?.right)||0;
    state.offset=Number(detailReturn?.offset)||0;syncCardScroll();
    window.scrollTo(Number(detailReturn?.windowX)||0,Number(detailReturn?.windowY)||0);
    try{window.ApexWorkspaceStorage.session.removeItem(detailReturnKey);}catch(_){}
    rememberView(false);void loadOpenPanels();
  }
  function renderNavigation(counts=state.operationCounts||{}) {
    if(counts.all==null&&Object.keys(counts).length)counts={...counts,all:Object.entries(counts).filter(([key])=>key!=='cancelled').reduce((sum,[,n])=>sum+Number(n),0)};
    state.operationCounts={...counts};
    const groups=[['Master Register',[{key:'all',label:'All Invoices',url:config.urls.all||'/invoices'},...operations.filter(operation=>operation.key==='cancelled')]],
      ['ASN Invoicing',operations.filter(o=>o.workflow==='asn')],['RGR Invoicing',operations.filter(o=>o.workflow==='rgr')],
      ['Direct Workflows',actualOperations.filter(o=>!['asn','rgr'].includes(o.workflow))]];
    $('invoiceNavigation').innerHTML=groups.filter(g=>g[1].length).map(([title,entries])=>'<div class="iv-nav-group"><div class="iv-nav-label">'+esc(title)+'</div><div class="iv-nav-links">'+entries.map(o=>'<a id="invoiceView_'+esc(o.key)+'" data-iv-sublist="'+esc(o.key)+'" href="'+esc(o.url||'/invoices?sublist='+o.key)+'"'+(state.sublist===o.key?' aria-current="page"':'')+'>'+esc(o.label)+(counts[o.key]!=null?'<span class="iv-nav-count">'+number(counts[o.key])+'</span>':'')+'</a>').join('')+'</div></div>').join('');
    $('invoicePageType').textContent='/ '+label();
    const opFilter=$('invoiceOperationFilter'),saved=opFilter.value;
    opFilter.innerHTML='<option value="">All operations</option>'+actualOperations.map(o=>'<option value="'+esc(o.key)+'">'+esc(o.label)+'</option>').join('');
    opFilter.value=saved;opFilter.disabled=!['all','cancelled'].includes(state.sublist);
    for(const group of root.querySelectorAll('[data-cancelled-filter]')){group.hidden=!cancelledView();group.querySelectorAll('input,select').forEach(node=>node.disabled=!cancelledView());}
    $('invoiceActiveCancellationFilter').hidden=cancelledView();filters.elements.cancellation_status.disabled=cancelledView();
    const isDirect=state.sublist==='direct_customers',gr=filters.elements.gr_status,pay=filters.elements.payment_status;
    const receiptValue=gr.value,paymentValue=pay.value;
    gr.innerHTML=(isDirect?[['','All document statuses'],['NO','No'],['POD','POD']]:[['','All GR statuses'],['NO','No GR / POD'],['POD','POD'],['GR','GR']]).map(([value,title])=>'<option value="'+value+'">'+title+'</option>').join('');
    pay.innerHTML=(isDirect?[['','All payments'],['PENDING','No'],['PAID','Yes']]:[['','All payments'],['PENDING','Pending'],['UNPAID','Not Fully Paid'],['PARTIAL','Partially Paid'],['PAID','Paid']]).map(([value,title])=>'<option value="'+value+'">'+title+'</option>').join('');
    gr.value=[...gr.options].some(option=>option.value===receiptValue)?receiptValue:'';pay.value=[...pay.options].some(option=>option.value===paymentValue)?paymentValue:'';
    $('invoiceDocumentFilterLabel').textContent=isDirect?'Document Status':'GR Status';$('invoicePaymentFilterLabel').textContent=isDirect?'Paid':'Payment Status';
    if($('invoiceAddInvoice')){const path=new URL($('invoiceAddInvoice').href,location.origin);if(isDirect)path.searchParams.set('operation_type','direct_customers');else path.searchParams.delete('operation_type');$('invoiceAddInvoice').href=path.pathname+path.search;}

  }
  function fillFilter(node, entries, prompt) {
    const previous=node.value;
    const target=node.tagName==='INPUT'?$(node.getAttribute('list')):node;
    target.innerHTML=(node.tagName==='INPUT'?'':'<option value="">'+esc(prompt)+'</option>')+(entries||[]).map(entry=>{
      const value=typeof entry==='object'?(entry.value??entry.key??entry.id??entry.name):entry;
      const title=typeof entry==='object'?(entry.label??entry.name??value):entry;
      return '<option value="'+esc(value)+'">'+esc(title)+'</option>';
    }).join('');
    if(previous && ![...target.options].some(o=>o.value===previous)) target.append(new Option(previous,previous));
    node.value=previous;
  }
  function secondaryQuery() {
    const params=query();
    for(const key of ['page','per_page','selected','view','sort'])params.delete(key);
    params.sort();return params;
  }
  function secondaryStatus(host,message,{retry=null,busy=false}={}) {
    host.replaceChildren();host.setAttribute('aria-busy',String(busy));
    const line=document.createElement('div');line.className='iv-secondary-status'+(retry?' iv-secondary-error':'');
    line.setAttribute('role',retry?'alert':'status');
    if(busy && window.ApexModuleLoading){host.append(window.ApexModuleLoading.localCard('Invoicing'));scheduleFit();return;}
    if(busy){const spinner=document.createElement('span');spinner.className='iv-secondary-spinner';spinner.setAttribute('aria-hidden','true');line.append(spinner);}
    const text=document.createElement('span');text.textContent=message;line.append(text);
    if(retry){const button=document.createElement('button');button.type='button';button.id='invoiceRetry_'+retry;button.className='btn btn-secondary btn-small';button.dataset.ivSecondaryRetry=retry;button.textContent='Retry';line.append(button);}
    host.append(line);scheduleFit();
  }
  function invalidateSummary({refresh=true}={}) {
    ++state.summaryRequest;summaryController?.abort();state.summaryLoaded=false;state.summaries=[];
    $('invoiceSummary').replaceChildren();$('invoiceSummary').setAttribute('aria-busy','false');
    if(refresh)void loadOpenPanels();
  }
  function prepareSecondaryPanels() {
    const key=secondaryQuery().toString();
    if(state.summaryKey!==key){state.summaryKey=key;invalidateSummary({refresh:false});}
  }
  async function loadSummary({force=false}={}) {
    if(state.detailPage||!config.urls.summary||state.listLoading||$('invoiceSummaryPanel').hidden||state.summaryLoaded&&!force)return;
    const serial=++state.summaryRequest,key=state.summaryKey,params=secondaryQuery();
    summaryController?.abort();summaryController=new AbortController();
    secondaryStatus($('invoiceSummary'),'Loading invoice summary…',{busy:true});
    try{
      const result=await request(config.urls.summary+'?'+params.toString(),{signal:summaryController.signal});
      if(serial!==state.summaryRequest||key!==state.summaryKey||key!==secondaryQuery().toString())return;
      if(!Array.isArray(result.summaries))throw new Error('The invoice summary response was incomplete. Please retry.');
      renderSummary(result.summaries);state.summaryLoaded=true;
      if(result.counts_by_operation)renderNavigation(result.counts_by_operation);
    }catch(error){
      if(error.name!=='AbortError'&&serial===state.summaryRequest)secondaryStatus($('invoiceSummary'),error.message,{retry:'summary'});
    }finally{if(serial===state.summaryRequest){$('invoiceSummary').setAttribute('aria-busy','false');scheduleFit();}}
  }
  async function loadOpenPanels() {
    if(state.detailPage||state.listLoading)return;
    if(state.secondaryRunning){state.secondaryAgain=true;return;}
    state.secondaryRunning=true;
    try{
      do{state.secondaryAgain=false;await loadSummary();}
      while(state.secondaryAgain&&!state.listLoading);
    }finally{state.secondaryRunning=false;}
  }
  function renderSummary(summaries) {
    state.summaries=summaries||[];
    $('invoiceSummary').innerHTML=(summaries||[]).map(item=>{
      const amounts=item.values_by_currency?Object.entries(item.values_by_currency).map(([currency,value])=>esc(currency||'Currency not recorded')+' '+money(value)).join(' · '):item.value!=null?esc(item.currency||'Currency not recorded')+' '+money(item.value):'';
      return '<button type="button" id="invoiceSummary_'+esc(item.key)+'" data-iv-queue="'+esc(item.key)+'" class="'+(state.queue===item.key?'active':'')+'" aria-pressed="'+(state.queue===item.key)+'"><span class="iv-summary-label">'+esc(item.label)+'</span><span class="iv-summary-values"><strong>'+number(item.count)+'</strong>'+(!allowed('money_hidden')&&amounts?'<small>'+amounts+'</small>':'')+'</span></button>';
    }).join('');
    $('invoiceListTitle').textContent=(summaries||[]).find(s=>s.key===state.queue)?.label||label();
  }
  const fallbackFields=[['invoice_number','Invoice Number'],['e_inv_number','E-Inv Number'],['operation_type','Operation Type'],['invoice_date','Invoice Date'],['gr_status','GR Status'],['po_number','PO Number'],['facility_name','Facility'],['customer_name','Customer Name'],['city','City'],['customer_reference','Reference'],['area','Area'],['item_count','Item Count'],['total_quantity','Total Quantity'],['invoice_value','Invoice Value'],['asn_proforma_number','ASN / Proforma Number'],['asn_delivery_date','ASN Delivery Date'],['rgr_number','RGR Number'],['marketplace_reference','Marketplace Reference'],['gr_number','GR Number'],['nupco_invoice_number','NUPCO Invoice Number'],['payment_status','Payment Status'],['next_action','Next Action'],['pending_days','Pending Days']];
  const paymentLabel = row => row.payment_status==='PARTIAL'?'Partially Paid':directInvoice(row)?(row.payment_status==='PAID'?'Yes':'No'):({PAID:'Paid',PENDING:'Unpaid',UNPAID:'Unpaid'})[row.payment_status]||row.payment_status||'Unpaid';
  function metadata(row,key) {
    const fields={operation_type:row.operation_label,invoice_date:row.invoice_date_display||date(row.invoice_date),
      record_status:row.record_status_label||(row.is_deleted?'Deleted':row.cancellation_status==='FULL'?'Cancelled':'Active'),deleted_at:row.deleted_at_display||date(row.deleted_at),
      cancelled_at:row.cancelled_at_display||date(row.cancelled_at),pre_cancellation_qty:number(row.pre_cancellation_qty_exact),pre_cancellation_value:money(row.pre_cancellation_value),facility_name:row.facility,total_quantity:number(cancelledView()?row.pre_cancellation_qty_exact:row.total_qty_exact??row.total_qty),invoice_value:(row.currency||'Currency not recorded')+' '+money(cancelledView()?row.pre_cancellation_value:row.invoice_value),
      pending_days:row.pending_days==null?'—':row.pending_days+' days',gr_status:row.gr_status_label||row.gr_status,
      asn_delivery_date:row.asn_schedule||date(row.asn_delivery_date),payment_status:paymentLabel(row),next_action:nextActionLabel(row)};
    return fields[key]??row[key]??'—';
  }
  function normalizePrefs(prefs) {
    const fields=(prefs?.fields_available||fallbackFields.map(([id,label])=>({id,label}))).filter(f=>f.id!=='invoice_value'||!allowed('money_hidden'));
    return {...prefs,fields_available:fields,fields:prefs?.fields||['operation_type','invoice_date','next_action'],column_widths:prefs?.column_widths||[140,100,100],show_reference:prefs?.show_reference!==false,version:prefs?.version||0};
  }
  // Same authorized page and filter form in all layouts. Compact cards need
  // no additional detail requests, even after a display-mode change.
  function compactBill(row,p){
    const direct=directInvoice(row);
    const cancelled=row.record_status==='CANCELLED'||row.cancellation_status==='FULL';
    const partial=row.cancellation_status==='PARTIAL';
    const stateLabel=row.is_deleted?'Deleted':cancelled?'Cancelled':partial?'Partially cancelled':
      direct?(row.gr_status==='POD'?'POD received':row.gr_status==='NO'?'No POD':'Review'):
      ({NO:'No GR',GR:'GR received',POD:'POD only'})[row.gr_status]||row.gr_status_label||'Review';
    const tone=row.is_deleted||cancelled||partial?'removed':row.gr_status==='GR'?'ok':row.gr_status==='POD'?'pod':'pending';
    const amount=cancelledView()?row.pre_cancellation_value:row.invoice_value;
    const showValue=!allowed('money_hidden')&&amount!=null;
    const ref=esc(row.invoice_number),current=state.selected===String(row.id);
    const lineCount=number(row.item_count)+(String(row.item_count)==='1'?' line':' lines');
    const fields=new Set(['invoice_date','facility_name','invoice_value','total_quantity','gr_status']);
    const details=p.fields.filter(k=>!fields.has(k)&&!(allowed('money_hidden')&&k.includes('value')));
    const extra=p.version>0?details.map(k=>metadata(row,k)).filter(x=>x&&x!=='—').map(esc).join(' · '):'';
    const facility=row.facility||row.customer_name||row.operation_label||'—';
    return '<button type="button" class="iv-record compactBill'+(current?' active':'')+'" id="invoiceCard_'+esc(row.id)+
      '" data-invoice-id="'+esc(row.id)+'"'+(current?' aria-current="true"':'')+'>'+
      '<span class="billTop">'+(p.show_reference?'<b>'+ref+'</b>':'')+'<span>'+esc(metadata(row,'invoice_date'))+'</span>'+
      '<span class="billBadge '+tone+'">'+esc(stateLabel)+'</span></span>'+
      '<span class="billFacility">'+esc(facility)+'</span>'+
      (extra?'<span class="billFields">'+extra+'</span>':'')+
      '<span class="billAmount"><span>'+lineCount+' · Qty '+esc(metadata(row,'total_quantity'))+'</span>'+
      (showValue?'<span class="billPrice"><b>'+esc(row.currency||'')+' '+money(amount)+'</b><span>Including VAT</span></span>':'')+
      '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg></span></button>';
  }
  function compactRegister(){
    if(!smallScreen()||$('compactInvoiceSearch'))return;
    const header=$('invoiceListTitle').parentElement;
    const title=document.createElement('button');
    title.id='invoiceChooseView';title.type='button';title.setAttribute('aria-controls','invoiceNavigation');
    title.setAttribute('aria-expanded','false');title.setAttribute('aria-label','Choose invoice register');
    title.innerHTML='Invoices <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
    $('invoiceFiltersToggle').before(title);
    const toggle=open=>{
      title.setAttribute('aria-expanded',String(open));root.classList.toggle('iv-types-open',open);scheduleFit();
    };
    title.addEventListener('click',()=>toggle(title.getAttribute('aria-expanded')!=='true'));
    $('invoiceNavigation').addEventListener('click',event=>{if(event.target.closest('a'))toggle(false)});
    const bar=document.createElement('label');
    bar.className='ivMobileSearch';
    bar.innerHTML='<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>'+
      '<input id="compactInvoiceSearch" type="search" enterkeyhint="search" autocomplete="off" aria-label="Search invoices" placeholder="Invoice, PO, facility or GR">';
    header.prepend(bar);
    const field=$('invoiceSearch'),search=$('compactInvoiceSearch');
    search.value=field.value;
    search.addEventListener('input',()=>{field.value=search.value});
    field.addEventListener('input',()=>{search.value=field.value});
    window.ApexEnter.bind(search,()=>{field.value=search.value;filters.requestSubmit()});
    root.classList.add('iv-compact-ready');
  }
  window.addEventListener('apex:layout',()=>{
    if(previouslySmall===smallScreen())return;
    previouslySmall=smallScreen();
    compactRegister();
    setView();
    if(state.registerLoaded&&!state.listLoading){renderRecords();renderFull()}
    scheduleFit();
  });
  function cardHTML(row) {
    const p=state.preferences||normalizePrefs(),supplementAction=!p.fields.includes('next_action');
    if(smallScreen())return compactBill(row,p);
    // Saved metadata choices stay untouched. The operational action remains
    // visible when an older or explicitly chosen layout shows GR independently.
    const action=supplementAction?'<span id="invoiceCardNextAction_'+esc(row.id)+'" class="iv-badge iv-next-action-badge iv-card-next-action '+esc(nextActionTone(row))+'" data-next-action-key="'+esc(row.next_action_key||row.workflow_status)+'" title="'+esc('Next Action: '+nextActionLabel(row))+'">'+esc(nextActionLabel(row))+'</span>':'';
    return '<button type="button" id="invoiceCard_'+esc(row.id)+'" class="iv-record'+(state.selected===String(row.id)?' active':'')+'" data-invoice-id="'+esc(row.id)+'" aria-label="'+esc(row.invoice_number)+'"'+(state.selected===String(row.id)?' aria-current="true"':'')+'><span class="iv-record-row'+(supplementAction?' iv-record-status-row':'')+'">'+(p.show_reference?'<span class="iv-record-reference" title="'+esc(row.invoice_number)+'">'+esc(row.invoice_number)+'</span>':'')+action+(!allowed('money_hidden')?'<span class="iv-record-value">'+esc(row.currency||'Currency not recorded')+' '+money(cancelledView()?row.pre_cancellation_value:row.invoice_value)+'</span>':'')+'</span><span class="iv-card-viewport"><span class="iv-card-track">'+p.fields.map(key=>'<span class="iv-card-value" data-card-field="'+esc(key)+'" title="'+esc((directInvoice(row)&&key==='gr_status'?'POD Status':p.fields_available.find(f=>f.id===key)?.label||key)+': '+metadata(row,key))+'">'+(key==='gr_status'?badge(metadata(row,key),statusTone(row.gr_status)):key==='next_action'?badge(nextActionLabel(row),nextActionTone(row),'iv-next-action-badge'):esc(metadata(row,key)))+'</span>').join('')+'</span></span>'+(row.is_deleted?'<span class="iv-record-row">'+badge('Deleted','danger','iv-deleted-badge')+'</span>':row.cancellation_status==='PARTIAL'?'<span class="iv-record-row">'+badge('Partially Cancelled','danger')+'</span>':'')+'</button>';
  }
  function updateCounts() {
    $('invoiceCount').textContent=number(state.pagination.total)+' invoice'+(state.pagination.total===1?'':'s');
    $('invoiceFullCount').textContent=$('invoiceCount').textContent;
  }
  function renderRecords() {
    compactRegister();
    const search=$('compactInvoiceSearch');
    if(search&&document.activeElement!==search)search.value=$('invoiceSearch').value;
    const p=state.preferences||normalizePrefs();$('invoiceRecords').style.setProperty('--iv-card-columns',p.column_widths.map(n=>n+'px').join(' '));
    $('invoiceRecords').innerHTML=state.items.map(cardHTML).join('')||'<div class="iv-empty">No invoices match these filters.</div>';
    updateCounts();requestAnimationFrame(syncCardScroll);
  }
  function syncCardScroll() {
    const viewport=$('invoiceRecords').querySelector('.iv-card-viewport'),bar=$('invoiceCardScroll');
    if(!viewport||wideRegister()||!viewport.clientWidth){bar.hidden=true;return;}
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
    root.querySelectorAll('[data-iv-pagination]').forEach((node,index)=>{node.innerHTML='<div class="iv-pages">'+links+'</div><label class="iv-page-size" for="invoicePageSize'+index+'">Rows <input id="invoicePageSize'+index+'" data-iv-page-size type="number" min="1" max="500" step="1" value="'+p.per_page+'" aria-label="Invoices per page; press Enter"></label><span class="iv-page-info">'+(p.total&&state.items.length?'Showing '+number((p.page-1)*p.per_page+1)+'–'+number(Math.min(p.total,(p.page-1)*p.per_page+state.items.length))+' of '+number(p.total):'No matching invoices on this page')+'</span>';});
    root.querySelectorAll('[data-iv-pagination]').forEach((node,index)=>{
      node.id=index?'invoiceFullPagination':'invoiceSplitPagination';
      for(const button of node.querySelectorAll('[data-iv-page]'))button.id=node.id+'_'+button.getAttribute('aria-label').replace(/[^a-z0-9]+/gi,'_');
    });
  }
  function renderCardEditor() {
    const p=state.cardDraft;if(!p)return;
    $('invoiceShowReference').checked=p.show_reference;
    $('invoiceCardFields').innerHTML=p.fields.map((key,index)=>{
      const identity=state.sublist+'_'+key;
      return '<div class="iv-card-field" data-card-position="'+index+'"><div class="iv-card-field-head"><label for="invoiceMetadata'+identity+'">Field '+(index+1)+'</label><button type="button" class="iv-card-remove" data-remove-card-field="'+index+'" aria-label="Remove Field '+(index+1)+'"'+(p.fields.length===1?' disabled':'')+'>×</button></div><select id="invoiceMetadata'+identity+'" data-card-choice="'+index+'">'+p.fields_available.map(f=>'<option value="'+esc(f.id)+'"'+(f.id===key?' selected':'')+(f.id!==key&&p.fields.includes(f.id)?' disabled':'')+'>'+esc(f.label)+'</option>').join('')+'</select><label for="invoiceMetadataWidth'+identity+'">Width (pixels)</label><input id="invoiceMetadataWidth'+identity+'" data-card-width="'+index+'" type="number" min="30" max="360" step="1" required value="'+p.column_widths[index]+'"></div>';
    }).join('');
    const maximum=Math.min(10,Number(p.max_fields)||10);
    $('invoiceFieldCount').textContent=p.fields.length+' / '+maximum+' fields';$('invoiceAddField').disabled=p.fields.length>=maximum;
  }
  // Keep large invoice details lazy on compact screens. The full editor
  // fetches on demand and still owns draft prompts and status validation.
  const mobileDocument=()=>['phone','tablet'].includes(document.documentElement.dataset.apexLayout)
    && !initial.has('_native');
  document.addEventListener('apex:invoice-standard',()=>{
    if(state.selected&&!state.invoice&&!state.busy&&!state.viewLoading)
      void selectInvoice(state.selected,{ask:false});
  });
  async function loadList({initialLoad=false,keepDetail=true,reconcileSelected=false}={}) {
    if(state.detailPage){state.registerNeedsRefresh=true;return;}
    const serial=++state.listRequest;listController?.abort();listController=new AbortController();
    state.listLoading=true;prepareSecondaryPanels();let loaded=false;
    $('invoiceRecords').setAttribute('aria-busy','true');errorAt('invoicePageError','');
    const indicator = initialLoad ? null : window.ApexModuleLoading?.begin({
      key:'invoice-list', host:wideRegister() ? $('invoiceFullTable') : $('invoiceRecords'), label:'Invoicing'
    });
    if(initialLoad)$('invoiceRecords').innerHTML=skeleton();
    try {
      const params=query();if(state.selected)params.set('selected',state.selected);
      const leftScroll=$('invoiceRecords').scrollTop;
      const url=config.urls.list+'?'+params.toString();let viewScope=query().toString();
      const paint=data=>{
        if(serial!==state.listRequest||viewScope!==query().toString()||!Array.isArray(data.items)||!data.pagination)return;
        state.items=data.items;state.pagination=data.pagination;state.page=state.pagination.page;state.perPage=state.pagination.per_page;state.registerLoaded=true;
        if(!state.preferences){state.preferences=normalizePrefs(data.preferences);state.cardDraft=structuredClone(state.preferences);renderCardEditor();}
        renderNavigation(data.counts_by_operation);renderRecords();renderPagination();renderFull();loaded=true;exportedFilters=new URLSearchParams(params);
        $('invoiceListTitle').textContent=state.summaries.find(summary=>summary.key===state.queue)?.label||label();
        syncLocation();setView();fitPanels();$('invoiceRecords').scrollTop=leftScroll;viewScope=query().toString();
      };
      // The shared engine verifies live authorization before exposing IndexedDB data.
      // Only this exact committed query may paint; draft filter edits never load the register.
      const data=window.ApexBrowserCache?.read
        ?await window.ApexBrowserCache.read(url,{credentials:'same-origin',signal:listController.signal,onCached:paint,headers:{Accept:'application/json'}})
        :await request(url,{signal:listController.signal});
      if(serial!==state.listRequest)return;
      if(data.ok===false)throw new Error(data.error||data.message||'Invoice data could not be loaded.');
      paint(data);
      if(reconcileSelected&&state.selected&&data.selected_in_view===false){
        if(hasDraft()){state.outsideView=true;showOutsideViewNote();}
        else emptyDetail();
        rememberView();return {moved:true,draft:hasDraft()};
      }
      if(initialLoad&&state.selected&&!mobileDocument())await selectInvoice(state.selected,{ask:false});
      else if(!keepDetail)emptyDetail();
      rememberView();return {moved:false};
    } catch(error) {
      if(error.name==='AbortError'||serial!==state.listRequest)return;
      if (initialLoad && initialView?.active() && [401,403].includes(error.status)) {
        initialView.fail(error);
        return;
      }
      errorAt('invoicePageError',error.message);
      if(initialLoad)$('invoiceRecords').innerHTML='<div class="iv-empty">Invoice data could not be loaded. <button class="btn btn-secondary" type="button" data-iv-retry>Retry</button></div>';
      if(wideRegister()&&!$('invoiceFullTable').querySelector('table'))$('invoiceFullTable').innerHTML='<div class="iv-empty">Invoice data could not be loaded. <button id="invoiceFullRetry" class="btn btn-secondary" type="button" data-iv-retry>Retry</button></div>';
    } finally {indicator?.done();if(serial===state.listRequest){state.listLoading=false;$('invoiceRecords').setAttribute('aria-busy','false');if(loaded)void loadOpenPanels();}}
  }
  function tableFrom(template,rows,mapper) {
    const table=$(template).content.querySelector('table').cloneNode(true),keys=[...table.tHead.rows[0].cells].map(cell=>cell.dataset.layoutColumn),body=table.tBodies[0];
    table.dataset.invoiceView=state.sublist;
    table.id=template.replace(/Template$/,'Table');
    [...table.tHead.rows[0].cells].forEach(head=>head.id=table.id+'-head-'+head.dataset.layoutColumn);
    const prototype=body.querySelector('[data-invoice-row-template]');body.replaceChildren();
    for(const row of rows){const tr=prototype?prototype.cloneNode(true):document.createElement('tr');tr.removeAttribute('data-invoice-row-template');const identity=row.id??row.physical_id;if(identity!=null){tr.dataset.recordId=String(identity);tr.id=table.id+'-row-'+String(identity);}
      for(const key of keys){const td=[...tr.cells].find(cell=>cell.dataset.layoutColumn===key)||document.createElement('td');td.dataset.layoutColumn=key;
        if(['effective_qty','original_qty','available_qty','cancel_qty','remaining_qty','unit_price','vat_rate','effective_value','cancelled_value','pending_days'].includes(key))td.className='quantity-cell';
        const value=mapper(row,key,td);if(value instanceof Node)td.replaceChildren(value);else td.textContent=value==null||value===''?'—':String(value);td.title=td.textContent.trim();tr.append(td);}
      body.append(tr);}
    return table;
  }
  function transferReferences(row,prefix='invoiceRegister',emptyLabel='No Reference') {
    const refs=row.transfer_out_references||[], host=document.createElement(refs.length>1?'details':'span');
    host.id=prefix+'TransferRefs-'+row.id;host.className='iv-transfer-references';
    if(!refs.length){host.textContent=emptyLabel;return host;}
    if(refs.length>1){const summary=document.createElement('summary');summary.textContent=row.transfer_out_reference;host.append(summary);}
    refs.forEach(ref=>{const node=document.createElement(ref.url?'a':'span');if(ref.url)node.href=ref.url;node.textContent=ref.reference;node.id=prefix+'TransferRef-'+row.id+'-'+ref.id;host.append(node);});
    return host;
  }
  function renderTransferNavigation(invoice) {
    const host=$('invoiceHeaderTransferReferences');if(!host)return;
    const navigation=invoice.transfer_navigation||{},targets=new Map((navigation.references||[]).map(ref=>[String(ref.id),ref]));
    const references=(invoice.transfer_out_references||[]).map(ref=>({...ref,url:targets.get(String(ref.id))?.url||null}));
    const row={...invoice,transfer_out_references:references};
    host.replaceChildren(transferReferences(row,'invoiceHeader','Pending'));
    if(navigation.count&&navigation.url){const link=document.createElement('a');link.id='invoiceShowTransferOut-'+invoice.id;link.className='btn btn-secondary btn-small';link.href=navigation.url;link.textContent='Show Transfer Out';link.dataset.transferOutNavigation='true';host.append(link);}
  }
  function physicalDeliveryHTML(invoice) {
    const text=invoice.physical_delivery_label||'Delivery Classification Review';
    return '<section class="iv-physical-delivery"><details id="invoicePhysicalDelivery"><summary aria-controls="invoiceDeliveryBody"><span>Physical Delivery Details</span>'+badge(text)+'</summary></details>'+
      '<div id="invoiceDocuments" class="iv-documents" data-invoice="'+esc(String(invoice.id))+'" aria-label="Delivery references">'+
      '<div id="invoiceTransferOutReferenceField" class="iv-transfer-cell"><strong>Transfer Out Reference</strong><div id="invoiceHeaderTransferReferences"></div></div></div>'+
      '<div id="invoiceDocumentPending"></div><div id="invoiceDocumentMessage" role="status" hidden></div>'+
      '<div id="invoiceDeliveryBody" hidden>'+
      '<div class="iv-delivery-summary"><span>New delivery coverage: <strong>'+number(invoice.delivery_covered_qty)+' / '+number(invoice.delivery_required_qty)+'</strong></span>'+
      (String(invoice.delivery_exempt_qty||'0')!=='0'?'<span>Historical exempt quantity: <strong>'+number(invoice.delivery_exempt_qty)+'</strong></span>':'')+
      (String(invoice.delivery_review_lines||'0')!=='0'?'<span>Existing classification requires review on '+number(invoice.delivery_review_lines)+' line(s).</span>':'')+'</div>'+
      '<h3 id="invoiceDeliveryCoverageTitle">Original Invoice Coverage</h3><div id="invoiceDeliveryCoverage" class="iv-table-scroll"></div>'+
      '<h3 id="invoicePhysicalStockTitle">Actual Stock Deliveries</h3><div id="invoicePhysicalStock" class="iv-table-scroll"></div></div></section>';
  }
  function renderPhysicalDelivery(invoice) {
    const toggle=$('invoicePhysicalDelivery'),body=$('invoiceDeliveryBody');
    toggle.addEventListener('toggle',()=>{body.hidden=!toggle.open;});
    const cov=tableFrom('invoiceDeliveryCoverageTemplate',invoice.lines,(line,key)=>({item:line.name+' · '+line.line_ref,
      effective_qty:number(quantity(line,'effective_qty')),covered_qty:number(line.delivery_covered_qty),
      classification:({NEW:'New',HISTORICAL:'Historical',REVIEW:'Requires Review'})[line.delivery_classification]||'Requires Review'})[key]);
    cov.id='invoiceDeliveryCoverageTable';$('invoiceDeliveryCoverage').replaceChildren(cov);
    const rows=invoice.physical_delivery?.rows||[];
    if(!rows.length){$('invoicePhysicalStock').textContent=invoice.transfer_out_count?'Legacy Transfer Out references are retained. Exact source-line coverage requires authorized review.':'No physical Transfer Out has been connected.';return;}
    const table=tableFrom('invoicePhysicalDeliveryTemplate',rows,(row,key)=>{
      if(key==='transfer_date')return date(row.transfer_date);
      if(key==='invoice_item')return (row.method==='REPLACEMENT'?'Shared replacement pool · ':'')+(row.original_item_name||row.invoice_item_name||row.invoice_item||row.invoice_line_ref||'See original coverage above');
      if(key==='physical_item')return [row.item_name,row.item_code].filter(Boolean).join(' · ');
      if(key==='physical_qty')return row.physical_qty==null?'—':number(row.physical_qty)+(String(row.returned_qty||'0')!=='0'?' · returned '+number(row.returned_qty)+' · net '+number(row.net_physical_qty):'');
      if(key==='covered_qty')return row.covered_qty==null?'Shared pool':number(row.covered_qty);
      if(key==='batch')return [row.batch,row.mfg_date?'MFG '+date(row.mfg_date):'',row.exp_date?'EXP '+date(row.exp_date):'',row.location_name||row.location].filter(Boolean).join(' · ');
      if(key==='returns')return (row.return_references||row.returns||[]).map(r=>typeof r==='string'?r:r.reference||r.return_ref).filter(Boolean).join(', ')||'—';
      return row[key];
    });table.id='invoicePhysicalDeliveryTable';$('invoicePhysicalStock').replaceChildren(table);
  }
  const registerReferenceOwners={
    asn_proforma_number:['asn_proforma_number'],asn_delivery_date:['asn_number'],asn_added_at:['asn_number'],
    proforma_number:['proforma_number'],proforma_added_at:['proforma_number'],rgr_number:['rgr_number'],rgr_added_at:['rgr_number'],
    marketplace_status:['marketplace_reference'],marketplace_reference:['marketplace_reference'],marketplace_added_at:['marketplace_reference'],marketplace_approved_at:['marketplace_reference'],
    gr_number:['gr_number','nupco_gr_number'],gr_added_at:['gr_number','nupco_gr_number'],nupco_gr_added_at:['gr_number','nupco_gr_number'],
    nupco_invoice_number:['nupco_invoice_number'],nupco_invoice_added_at:['nupco_invoice_number'],
    hospital_portal_status:['hospital_portal_reference'],hospital_portal_reference:['hospital_portal_reference'],hospital_portal_added_at:['hospital_portal_reference'],
    hospital_approval_status:['hospital_portal_reference'],hospital_approval_reference:['hospital_portal_reference'],hospital_approval_added_at:['hospital_portal_reference']
  };
  function registerCell(row,key,cell) {
    if(directInvoice(row)&&['gr_number','gr_added_at','nupco_gr_number','nupco_gr_added_at','rgr_number','rgr_added_at'].includes(key))return document.createTextNode('');
    const owners=registerReferenceOwners[key];
    if(owners&&(!owners.some(owner=>String(row[owner]??'').trim())||/_added_at$|_approved_at$/.test(key)&&!row[key]))return document.createTextNode('');
    if(key==='invoice_number'){const button=cell.querySelector('[data-invoice-slot="invoice_number"]')||document.createElement('button');button.type='button';button.id='invoiceOpen-'+row.id;button.dataset.invoiceFullId=row.id;button.textContent=row.invoice_number;return button;}
    if(key==='gr_status'){
      if(!allowed('gr')||row.cancellation_status==='FULL')return directInvoice(row)?(row.gr_status==='POD'?'POD':'No'):(row.gr_status_label||row.gr_status);
      const select=cell.querySelector('[data-invoice-slot="gr_status"]')||document.createElement('select');select.replaceChildren();select.id='invoiceGrStatus-'+row.id;select.dataset.invoiceGrId=row.id;select.setAttribute('aria-label',(directInvoice(row)?'Document Status':'GR Status')+' for '+row.invoice_number);
      for(const [key,title] of (directInvoice(row)?[['NO','No'],['POD','POD']]:[['NO','No'],['POD','POD'],['GR','GR']]))select.append(new Option(title,key));select.value=row.gr_status;select.dataset.previous=row.gr_status;return select;
    }
    if(key==='payment_status')return paymentLabel(row);
    if(key==='hospital_approval_status')return ({SUBMITTED:'Submitted',APPROVED:'Approved',REJECTED:'Rejected'})[row.hospital_status]||document.createTextNode('');
    if(key==='po_number')return row.po_number||(directInvoice(row)?'No PO':'—');
    if(key==='total_quantity')return number(row.total_qty_exact??row.total_qty);
    if(key==='transfer_out_reference')return transferReferences(row);
    if(key==='physical_delivery_status')return row.physical_delivery_label;
    if(key==='effective_value')return money(row.invoice_value);
    if(key==='cancelled_at')return row.cancelled_at_display||date(row.cancelled_at);
    if(key==='deleted_at')return row.deleted_at_display||date(row.deleted_at);
    if(key==='record_status'){const node=document.createElement('span');node.id='invoiceRegisterStatus_'+row.id;node.className='iv-badge danger'+(row.is_deleted?' iv-deleted-badge':'');node.textContent=row.record_status_label||(row.is_deleted?'Deleted':'Cancelled');return node;}
    if(key==='pre_cancellation_qty')return number(row.pre_cancellation_qty_exact);
    if(key==='pre_cancellation_value')return money(row.pre_cancellation_value);
    if(key==='operation_type')return row.operation_label;
    if(key==='facility_name')return row.facility;
    if(key==='next_action'){const node=document.createElement('span');node.id='invoiceRegisterNextAction_'+row.id;node.className='iv-badge iv-next-action-badge '+nextActionTone(row);node.textContent=nextActionLabel(row);return node;}
    if(key==='workflow_status')return row.workflow_label;
    if(key==='cancellation_status')return row.is_deleted?'Deleted':({NONE:'Active',PARTIAL:'Partially Cancelled',FULL:'Cancelled'})[row.cancellation_status]||row.cancellation_status;
    if(key==='gr_number')return row.gr_number||row.nupco_gr_number;
    if(key==='gr_added_at')return row.gr_added_at||row.nupco_gr_added_at;
    if(/_date$|_added_at$/.test(key))return row[key+'_display']||date(row[key]);
    return row[key]??row.workflow?.values?.[key]??row.workflow?.dates?.[key];
  }
  function renderFull() {
    if(state.detailPage||!wideRegister()){$('invoiceFullTable').replaceChildren();return;}
    const table=tableFrom(cancelledView()?'invoiceCancelledRegisterTemplate':state.sublist==='direct_customers'?'invoiceDirectRegisterTemplate':'invoiceRegisterTemplate',state.items,registerCell);
    $('invoiceFullTable').replaceChildren(table);document.dispatchEvent(new Event('apex:results-updated'));
  }
  function clearDetailSections({keepDocuments=false}={}) {
    if(!keepDocuments){
      window.ApexInvoiceDocuments?.clear();
      remarkWatchController?.abort();remarkWatchController=null;
    }
    for(const entry of detailSections.values())entry.controller.abort();
    detailSections.clear();
  }
  function emptyDetail() {
    ++state.detailRequest;detailController?.abort();clearDetailSections();state.invoice=null;state.selected=null;state.outsideView=false;state.workflowEditing=false;const host=$('invoiceDetail');host.dataset.previewRecord='';host.removeAttribute('aria-busy');host.innerHTML='<p class="aw-empty">Select an invoice to view its documents and workflow.</p>';window.ApexEmptyPreviews?.scan();syncLocation();renderRecords();
  }
  // The full status pane remains the only editor, including draft protection.
  // The compact invoice uses the same mounted controls, document slots and
  // transaction handlers. A shadow slot changes presentation only. The form
  // remains connected when the user switches invoice tabs or opens an item.
  let projection=null;
  function invoiceEvent(type,listener){
    root.addEventListener(type,listener);
    $('invoiceDetail').addEventListener(type,e=>{
      if(projection&&!root.contains(e.currentTarget))return listener(e);
    });
  }
  // A reference textarea can resize on blur in WebKit. Keep the tapped
  // button under the pointer until the native click. Submit still validates
  // the original form once and keyboard navigation keeps its normal focus.
  $('invoiceDetail').addEventListener('mousedown',event=>{
    if(projection&&event.button===0&&event.target.closest('#invoiceStatusActions button')&&
       document.activeElement?.matches('textarea[data-workflow-field],input[data-workflow-field]:not([data-apex-iso]),#invoiceWorkflowReason'))
      event.preventDefault();
  });
  function arrangeCompact(){
    if(!projection)return;
    const detail=$('invoiceDetail'),files=detail.querySelector('.iv-physical-delivery');
    const receipt=$('invoiceReceipt'),status=$('invoiceStatusSection');
    if(!files||!receipt||!status)return;
    const heading=(id,label,before)=>{
      if($(id))return;
      const h=document.createElement('h3');h.id=id;h.className='folioSection';h.textContent=label;
      before.before(h);
    };
    heading('folioFilesLabel','Attachments',files);
    heading('folioUpdateLabel','Status Update',receipt);
    const upload=receipt.querySelector('#invoiceReceiptUpload');
    if(upload){
      files.querySelector('#invoiceReceiptUpload')?.remove();
      files.querySelector('#invoiceDocuments').before(upload);
    }
    const other=detail.querySelector('[data-doc-scope="other"]');
    if(other)files.append(other);
    const edit=$('invoiceEditStatus');
    if(edit)edit.textContent='Edit status';
    const save=$('invoiceSaveWorkflow');
    if(save)save.textContent='Save';
    const label=status.querySelector('.iv-section-head>span');
    if(label)label.textContent='References & payment';

  }
  function undock(){
    if(!projection)return;
    const detail=$('invoiceDetail'),other=detail.querySelector('[data-doc-scope="other"]');
    if(other)detail.querySelector('.iv-invoice-document-actions')?.prepend(other);
    if($('invoiceReceiptUpload'))$('invoiceReceipt')?.append($('invoiceReceiptUpload'));
    for(const name of ['folioFilesLabel','folioUpdateLabel'])$(name)?.remove();
    const label=$('invoiceStatusSection')?.querySelector('.iv-section-head>span');
    if(label)label.textContent=(state.invoice?.operation_label||'Invoice')+' · Status Updates';
    if($('invoiceSaveWorkflow'))$('invoiceSaveWorkflow').textContent='Save Status Update';
    if($('invoiceEditStatus'))$('invoiceEditStatus').textContent='Edit Status Update';
    for(const [anchor,node] of projection.anchors)anchor.replaceWith(node);
    projection=null;
    if(!mobileDocument()&&state.invoice&&!$('invoiceItems')?.firstChild){
      const draft=snapshotDraft();renderDetail();restoreDraft(draft);
    }
  }
  function compactFeedback(id,message){
    if(!projection||!['invoiceWorkflowError','invoicePageError'].includes(id))return;
    const detail=$('invoiceDetail'),status=$('invoiceStatusSection'),error=$(id);
    detail.querySelectorAll('[data-folio-invalid]').forEach(node=>{
      node.removeAttribute('data-folio-invalid');node.removeAttribute('aria-invalid');
    });
    if(!message||!status)return;
    const named=[
      [/reason/i,'invoiceWorkflowReason'],[/payment date|paid date/i,'invoiceField_payment_date'],
      [/payment|paid/i,'invoiceField_payment_status'],[/marketplace/i,'invoiceField_marketplace_reference'],
      [/proforma/i,'invoiceField_proforma_number'],[/proforma/i,'invoiceField_asn_proforma_number'],
      [/rgr/i,'invoiceField_rgr_number'],
      [/delivery date|asn date/i,'invoiceField_asn_delivery_date'],[/asn/i,'invoiceField_asn_number'],
      [/nupco gr/i,'invoiceField_nupco_gr_number'],[/sus|nupco invoice/i,'invoiceField_nupco_invoice_number'],
      [/\bgr\b|pod/i,'invoiceReceipt']
    ].find(([pattern,key])=>pattern.test(message)&&$(key));
    if(id==='invoiceWorkflowError'){
      const changed=[...status.querySelectorAll('[data-workflow-field]')].find(n=>
        n.dataset.statusPermitted==='true'&&String(n.value)!==String(workflowBaseline.get(n.dataset.workflowField)??''));
      const node=named?$(named[1]):changed;
      if(node&&status.contains(node)){
        node.dataset.folioInvalid='true';node.setAttribute('aria-invalid','true');
        (node.closest('.apex-date-control,.iv-payment-field,.iv-payment-grid>div,td,.iv-mp-link')||node.parentElement).append(error);
      }else $('invoiceWorkflowForm').append(error);
    }
    requestAnimationFrame(()=>{if(error.isConnected&&!error.hidden)error.scrollIntoView({block:'center'})});
  }
  function compactSaved(all=false){
    if(!projection||!state.invoice)return;
    arrangeCompact();
    window.ApexFolio?.saved?.(String(state.invoice.id),all);
  }
  window.ApexInvoicePanel=Object.freeze({
    async mount(id,slot,valid){
      if(!mobileDocument()||!valid())return;
      if(String(state.invoice?.id)!==id){
        await selectInvoice(id);
      }
      if(!valid())return;
      if(String(state.invoice?.id)!==id||!$('invoiceStatusSection'))
        throw Error($('invoiceDetail').querySelector('.iv-error')?.textContent||'Could not open this invoice. Retry.');
      if(projection?.slot===slot){arrangeCompact();return}
      undock();
      const anchors=[$('invoiceDetail'),$('invoicePageError'),$('invoiceToast')].map(node=>{
        const anchor=document.createComment('Invoice register position');
        node.before(anchor);slot.append(node);return [anchor,node];
      });
      projection={slot,anchors};
      arrangeCompact();
      slot.setAttribute('aria-busy','false');
    },
    async leave(){
      if(state.busy||state.cardsSaving)return false;
      if(hasDraft()&&!await clearForNavigation())return false;
      if(state.workflowEditing||$('invoiceStatusSection')?.dataset.editing==='true')cancelStatusEdit();
      return true;
    },
    unmount(discard=false){
      undock();
      if(discard){
        if(!state.invoice){++state.detailRequest;detailController?.abort()}
        else if(!hasDraft()&&!state.busy){clearDetailSections();state.invoice=null;state.workflowEditing=false}
      }
    }
  });

  async function selectInvoice(id,{ask=true}={}) {
    id=String(id);if(state.busy||ask&&!(await clearForNavigation()))return;
    const serial=++state.detailRequest;detailController?.abort();clearDetailSections();detailController=new AbortController();state.selected=id;state.invoice=null;state.outsideView=false;state.workflowEditing=false;
    $('invoiceDetail').dataset.previewRecord=id;$('invoiceDetail').setAttribute('aria-busy','true');$('invoiceDetail').innerHTML=skeleton();renderRecords();syncLocation();
    try {
      let painted=false;
      const paint=(data,cached=false)=>{
        if(serial!==state.detailRequest||state.selected!==id||!data.invoice||String(data.invoice.id)!==id)return;
        const draft=painted&&hasDraft()?snapshotDraft():null,scroll=painted?$('invoiceDetail').scrollTop:0;
        state.invoice=data.invoice;renderDetail({watch:!cached});restoreDraft(draft);$('invoiceDetail').scrollTop=scroll;if(draft)restoreFocus(draft);painted=true;
      };
      const url=apiUrl('detail_template',id),data=window.ApexBrowserCache?.read
        ?await window.ApexBrowserCache.read(url,{credentials:'same-origin',signal:detailController.signal,headers:{Accept:'application/json'},onCached:data=>paint(data,true)})
        :await request(url,{signal:detailController.signal});
      if(serial!==state.detailRequest)return;
      if(data.ok===false)throw new Error(data.error||data.message||'Invoice details could not be loaded.');
      paint(data);
    }
    catch(error){if(error.name!=='AbortError'&&serial===state.detailRequest)$('invoiceDetail').innerHTML='<div class="iv-error" role="alert">'+esc(error.message)+'</div><button type="button" class="btn btn-secondary" data-iv-detail-retry>Retry</button>';}
    finally{if(serial===state.detailRequest)$('invoiceDetail').setAttribute('aria-busy','false');}
  }
  function fieldHTML(field, values) {
    const value=field.value??values[field.key]??'',permitted=canEditStatus()&&field.readonly!==true&&(field.key==='gr_status'?allowed('gr'):/^payment/.test(field.key)?allowed('payment'):allowed('workflow'));
    if(field.type==='indicator'||field.derived===true)return '<span class="iv-derived-indicator">'+badge(field.value_label||field.display_value||value||'Pending')+'<small>'+esc(field.help||field.description||'Calculated from saved references and completed stages')+'</small></span>';
    const choice=field.options?.find(o=>String(typeof o==='object'?(o.value??o.key):o)===String(value)),shown=typeof choice==='object'?choice.label:choice;
    let html;
    const attributes=' data-workflow-field="'+esc(field.key)+'" data-status-permitted="'+String(permitted)+'" aria-label="'+esc(field.label)+'"'+(field.reference_status?' data-reference-status="true"':'')+(!isEditable()||!permitted?' disabled':'');
    if(field.type==='select'||field.options?.length)html='<select id="invoiceField_'+esc(field.key)+'"'+attributes+'>'+(field.reference_status?'<option value="" disabled hidden'+(value===''?' selected':'')+'></option>':'')+(field.options||[]).map(option=>{const key=typeof option==='object'?(option.value??option.key):option,title=typeof option==='object'?(option.label??key):String(option).replaceAll('_',' ');return '<option value="'+esc(key)+'"'+(String(value)===String(key)?' selected':'')+'>'+esc(title)+'</option>';}).join('')+'</select>';
    else if(field.type==='date')html='<input id="invoiceField_'+esc(field.key)+'"'+attributes+' type="text" value="'+esc(value?date(value):'')+'" placeholder="DD-MM-YYYY" data-business-date class="apex-business-date">';
    else html='<textarea id="invoiceField_'+esc(field.key)+'"'+attributes+' rows="'+(String(value).length>100?'3':'1')+'" placeholder="'+esc(field.label)+'" spellcheck="false">'+esc(value)+'</textarea>';
    const display=field.blank_when_empty&&!String(value??'').trim()?'':field.key==='payment_status'&&!directInvoice(state.invoice)?paymentLabel({payment_status:value}):shown||(field.type==='date'?date(value):String(value||'—'));
    return '<span class="iv-readonly" data-status-display'+(isEditable()?' hidden':'')+'>'+esc(display)+'</span><span data-status-editor'+(!isEditable()?' hidden':'')+'>'+html+(field.lock_reason?'<span class="iv-lock-reason">'+esc(field.lock_reason)+'</span>':'')+'</span>';
  }
  function relatedChoices(invoice) {
    const w=invoice.workflow||{};if(!canEditStatus()||!allowed('workflow')||directInvoice(invoice))return '';
    let html='';
    if((w.families||[w.family]).some(family=>family==='marketplace'||family==='mp')){
      const entries=w.marketplace_submissions||[];
      html+='<label class="iv-mp-link">Marketplace Submission<select id="invoiceMarketplaceLink" data-workflow-field="marketplace_submission_id" data-status-permitted="true" disabled><option value="">Create a new submission ('+esc(w.marketplace_capacity??0)+' slots available)</option>'+entries.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.marketplace_submission_id)?' selected':'')+(entry.eligible===false&&String(entry.id)!==String(w.marketplace_submission_id)?' disabled':'')+'>'+esc(entry.reference||entry.ref||entry.id)+' · '+esc(entry.external_reference||entry.status||'')+'</option>').join('')+'</select><small>Invoices linked to one submission share its status and references and use one of the PO’s four submission slots.</small></label>';
      if((w.final_submissions||[]).length)html+='<label class="iv-mp-link">Final NUPCO Invoice Submission<select id="invoiceFinalSubmissionLink" data-workflow-field="final_submission_id" data-status-permitted="true" disabled><option value="">Record a new final submission</option>'+w.final_submissions.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.final_submission_id)?' selected':'')+'>'+esc(entry.reference||entry.id)+(entry.external_reference?' · '+esc(entry.external_reference):'')+'</option>').join('')+'</select><small>Select an existing shared submission when it covers this invoice.</small></label>';
    }
    if((w.asn_options||[]).length)html+='<label class="iv-mp-link">Linked ASN Booking<select id="invoiceASNLink" data-workflow-field="asn_booking_id" data-status-permitted="true" disabled><option value="">Use recorded ASN reference</option>'+w.asn_options.map(entry=>'<option value="'+esc(entry.id)+'"'+(String(entry.id)===String(w.asn_booking_id??w.values?.asn_booking_id)?' selected':'')+'>'+esc(entry.reference||entry.number||entry.asn_number)+' · '+esc(date(entry.delivery_date))+'</option>').join('')+'</select><small>Booking details come from the existing Operations ASN record.</small></label>';
    return html;
  }
  function reviewHTML(invoice) {
    if(!invoice.review_required)return '';
    let controls='';
    if(allowed('review')&&!invoice.fully_cancelled){
      const currentDate=canonicalDate(String(invoice.info?.invoice_date||'').slice(0,10)),today=window.ApexBusinessDates?.today()||'';
      const retainedOperation=invoice.operation_type&&!actualOperations.some(o=>o.key===invoice.operation_type)?'<option value="'+esc(invoice.operation_type)+'" selected disabled>'+esc(invoice.operation_label||invoice.operation_type)+'</option>':'';
      controls='<details id="invoiceReviewDisclosure"><summary>Review legacy invoice information</summary><form id="invoiceReviewForm"><div class="iv-review-controls"><label for="invoiceReviewOperation">Operation Type<select id="invoiceReviewOperation" name="operation_type"><option value="">Choose canonical operation</option>'+retainedOperation+actualOperations.map(o=>'<option value="'+esc(o.key)+'"'+(o.key===invoice.operation_type?' selected':'')+'>'+esc(o.label)+'</option>').join('')+'</select></label><label for="invoiceReviewDate">Invoice Date<input id="invoiceReviewDate" type="date" lang="en-GB" class="apex-business-date" name="invoice_date" data-business-date="invoice" value="'+esc(currentDate)+'"'+(today?' max="'+esc(today)+'"':'')+'></label><label for="invoiceReviewCurrency">Currency<input id="invoiceReviewCurrency" name="currency" maxlength="3" value="'+esc(invoice.currency||'')+'" placeholder="SAR"></label></div>'+
        invoice.lines.filter(l=>l.financial_review).map(l=>'<label for="invoiceReviewVat_'+esc(l.id)+'" class="iv-review-controls">'+esc(l.line_number+' · '+l.code)+' VAT (%)<input id="invoiceReviewVat_'+esc(l.id)+'" type="number" name="vat_'+esc(l.id)+'" min="0" max="100" step="0.001" value="" placeholder="Enter verified VAT rate"></label>').join('')+
        '<label for="invoiceReviewReason" class="iv-review-controls">Review Reason<input id="invoiceReviewReason" name="reason" required maxlength="4000" placeholder="Explain the verified source and correction"></label><button id="invoiceSaveReview" type="submit" class="btn btn-primary">Save Reviewed Information</button></form></details>';
    }
    return '<div class="iv-warning"><strong>Invoice information requires review</strong><p>'+esc((invoice.review_reasons||[]).join(' · '))+'</p>'+controls+'</div>';
  }
  function cancelledSummaryHTML(invoice) {
    if(!invoice.fully_cancelled)return '';const summary=invoice.cancellation_summary||{};
    const facts=[['Cancelled By',summary.cancelled_by],['Cancellation Date',summary.cancelled_at_display||date(summary.cancelled_at)],...(invoice.is_deleted?[['Deleted By',invoice.deleted_by],['Deletion Date',invoice.deleted_at_display||date(invoice.deleted_at)]]:[]),['Original PO Number',summary.original_po_number||(summary.original_po_numbers||[]).join(' / ')||'No PO'],['Original Invoice Quantity',number(summary.original_qty)],['Invoice Quantity Including Cancellations',number(summary.pre_cancellation_qty??summary.original_qty)],...(!allowed('money_hidden')?[['Original Invoice Value Including VAT',(invoice.currency||'SAR')+' '+money(summary.original_value??invoice.issued_value)]]:[])];
    return '<section id="invoiceCancelledSummary" class="iv-cancellation-history"><div class="iv-section-head"><span>'+(invoice.is_deleted?'Deletion & Cancellation Record':'Cancellation Record')+'</span>'+badge(invoice.is_deleted?'Deleted':'Cancelled','danger',invoice.is_deleted?'iv-deleted-badge':'')+'</div><div class="iv-information">'+facts.map(([title,value],index)=>'<div id="invoiceCancellationFact_'+index+'" class="iv-fact"><span>'+esc(title)+'</span><strong>'+esc(value||'—')+'</strong></div>').join('')+'</div><p id="invoiceCancellationReason"><strong>Cancellation Reason: </strong>'+esc(summary.reason||'See the recorded cancellation history below.')+'</p>'+(invoice.is_deleted?'<p id="invoiceDeletionReason"><strong>Deletion Reason: </strong>'+esc(invoice.deletion_reason||'—')+'</p>':'')+'<details id="invoiceAuditIdentity" class="iv-audit-identity"><summary>Technical &amp; Audit Reference</summary><dl><dt>Original Invoice ID</dt><dd id="invoiceOriginalId">'+esc(invoice.id)+'</dd>'+(invoice.is_deleted?'<dt>Deletion Reference</dt><dd id="invoiceDeletionReference">'+esc(invoice.deletion_reference||'—')+'</dd><dt>Deleted By User ID</dt><dd id="invoiceDeletedById">'+esc(invoice.deleted_by_user_id||'—')+'</dd>':'')+'</dl></details></section>';
  }
  function cancellationHistory(invoice) {
    if(!invoice.cancellations?.length)return '';
    return '<section class="iv-cancellation-history"><div class="iv-section-head"><span>Cancellation History</span><small>'+invoice.cancellations.length+' records</small></div>'+invoice.cancellations.map(c=>'<article class="iv-cancellation-entry" data-cancellation-id="'+esc(c.id)+'"><div><strong>'+esc(c.reference)+' · '+esc(c.mode==='DELETE'?'Cancel & Delete Invoice':c.mode==='FULL'?'Full Cancellation':'Partial Cancellation')+'</strong> '+(!allowed('money_hidden')?badge((invoice.currency||'Currency not recorded')+' '+money(c.amount),'danger'):'')+'</div><small>'+esc(c.actor_name)+' · '+esc(c.created_display)+'</small><p>'+esc(c.reason)+'</p><ul>'+c.lines.map(l=>'<li>'+esc(l.name)+' ('+esc(l.code)+'): '+number(quantity(l,'cancelled_qty'))+' cancelled · '+number(quantity(l,'remaining_qty'))+' remaining'+(!allowed('money_hidden')?' · '+esc(invoice.currency)+' '+money(l.amount):'')+'</li>').join('')+'</ul>'+(c.external_reconciliation_required?'<small>External / financial reconciliation required.</small>':'')+'</article>').join('')+'</section>';
  }
  function historicalConnectionsHTML(invoice){
    if(!invoice.fully_cancelled)return '';const history=invoice.historical_connections||{},transfers=history.transfers||[],notes=history.delivery_notes||[],connections=history.connections||[],corrections=history.corrections||[];
    if(invoice.connections_deferred&&config.urls.connections_template)return '<details id="invoiceHistoricalConnections" class="iv-history" data-invoice-secondary="connections"><summary>Historical Delivery Connections</summary><div id="invoiceConnectionsContent" class="iv-secondary-status">Open to load this invoice’s connection history.</div></details>';
    if(!transfers.length&&!notes.length&&!connections.length&&!corrections.length)return invoice.connections_loaded?'<details id="invoiceHistoricalConnections" class="iv-history"><summary>Historical Delivery Connections</summary><p>No historical delivery connections are recorded.</p></details>':'';
    const correctedAt=value=>{const instant=new Date(value);return Number.isNaN(instant.getTime())?date(value):new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Riyadh',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(instant);};
    const references=(rows,kind)=>rows.map(row=>'<span id="invoiceHistorical'+kind+'-'+esc(row.id)+'">'+esc(row.reference)+' · '+esc(date(row.date))+'</span>').join('<br>')||'—';
    return '<details id="invoiceHistoricalConnections" class="iv-history"><summary>Historical Delivery Connections</summary><div class="iv-information"><div class="iv-fact"><span>Transfer Outs</span><strong>'+references(transfers,'Transfer')+'</strong></div><div class="iv-fact"><span>Delivery Notes</span><strong>'+references(notes,'Note')+'</strong></div></div>'+connections.map(row=>'<p id="invoiceHistoricalConnection-'+esc(row.kind)+'-'+esc(row.id)+'"><strong>'+esc(row.reference||row.reconciliation_ref||'Delivery Connection')+'</strong> · '+esc(row.method==='ORIGINAL'?'Original Item':'Replacement')+' · '+number(row.covered_qty)+' covered · '+esc(row.active?'Active relationship':'Historical relationship')+'</p>').join('')+corrections.map(row=>'<article id="invoiceConnectionCorrection-'+esc(row.id)+'"><strong>'+esc(row.reference)+'</strong><small> · '+esc(row.actor)+' · '+esc(correctedAt(row.created_at))+'</small><p>'+esc(row.reason)+'</p><details id="invoiceConnectionCorrectionDetails-'+esc(row.id)+'"><summary>Recorded correction</summary><p>Previous: '+esc(JSON.stringify(row.before??{}))+'</p><p>Revised: '+esc(JSON.stringify(row.after??{}))+'</p></details></article>').join('')+'</details>';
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
    widget.querySelector('#invoiceLifecycleCancellation')?.remove();
    const cancellation=lifecycle.cancellation;
    if(cancellation){
      const outcome=document.createElement('div');outcome.id='invoiceLifecycleCancellation';outcome.className='iv-lifecycle-outcome';
      outcome.dataset.cancellationStatus=cancellation.status;
      outcome.innerHTML=badge(invoice.is_deleted?'Deleted':cancellation.status==='FULL'?'Cancelled':'Partially Cancelled','danger',invoice.is_deleted?'iv-deleted-badge':'')+
        '<span>'+esc([cancellation.reference,cancellation.date_display||date(cancellation.date)].filter(v=>v&&v!=='—').join(' · '))+'</span>'+
        (cancellation.reason?'<span class="iv-lifecycle-reason">'+esc(cancellation.reason)+'</span>':'');
      widget.append(outcome);
    }
    if(state.outsideView)showOutsideViewNote();
  }
  function showOutsideViewNote() {
    if($('invoiceOutsideViewNote'))return;
    const note=document.createElement('p');note.id='invoiceOutsideViewNote';note.className='iv-view-notice';
    note.textContent='This invoice no longer matches the current filters. It remains selected here so you can review the saved changes.';
    const before=$('invoiceLifecycle')||$('invoiceDetail').firstElementChild;before?.after(note);
  }
  function remarksHTML(invoice) {
    const entries=invoice.remarks||[];
    const add=permissions().remarks&&!invoice.is_deleted?'<button type="button" class="btn btn-secondary" id="invoiceAddRemark">+ Add Remarks</button>':'';
    return '<section class="iv-remarks" id="invoiceRemarks" data-remark-invoice-id="'+esc(invoice.id)+'"><div class="iv-section-head"><span>Remarks</span><button type="button" class="btn btn-ghost btn-small" id="invoiceRefreshRemarks">Refresh Remarks</button></div><div class="iv-saved-remarks">'+(entries.length?entries.map(entry=>
      '<article class="iv-remark" id="invoiceRemark_'+esc(entry.id)+'" data-remark-id="'+esc(entry.id)+'"><div class="iv-remark-head"><strong>'+esc(entry.actor_name)+'</strong><time datetime="'+esc(entry.created_at)+'">'+esc(entry.created_display)+'</time>'+
      (entry.can_edit&&!invoice.is_deleted?'<button type="button" class="btn btn-ghost btn-small" id="invoiceEditRemark_'+esc(entry.id)+'" data-edit-remark-id="'+esc(entry.id)+'">Edit</button>':'')+
      (entry.can_remove&&!invoice.is_deleted?'<button type="button" class="btn btn-ghost btn-small iv-remove-remark" id="invoiceRemoveRemark_'+esc(entry.id)+'" data-remove-remark-id="'+esc(entry.id)+'">Delete</button>':'')+
      '</div><p>'+esc(entry.text)+'</p>'+(entry.edited_at?'<small class="cell-secondary">Edited '+esc(entry.edited_display)+' by '+esc(entry.edited_by_name)+'</small>':'')+'</article>').join(''):'<p class="cell-secondary">No remarks recorded.</p>')+'</div>'+(add?'<div class="iv-remark-actions" id="invoiceRemarkActions">'+add+'</div>':'')+'</section>';
  }

  function invoiceActions(invoice) {
    const p=permissions(),cancelled=invoice.fully_cancelled;
    const amendPath=config.urls.amend_template?apiUrl('amend_template',invoice.id):invoice.amend_url;
    const pdfPath=config.urls.pdf_template?apiUrl('pdf_template',invoice.id):invoice.pdf_url;
    const blocked=cancelled||invoice.amendment_allowed===false;
    let amend='';
    if(p.amend&&amendPath)amend=blocked?'<button type="button" id="invoiceOpenAmendment" class="btn btn-secondary" disabled title="'+esc(invoice.amendment_blocked_reason||'This invoice cannot be amended.')+'">Amend Invoice</button>':'<a id="invoiceOpenAmendment" class="btn btn-secondary" href="'+esc(amendPath)+'">Amend Invoice</a>';
    const other='<button type="button" class="btn btn-secondary" id="doc-invoices-'+esc(invoice.id)+'" data-enter-managed="true" data-doc-group="invoices" data-doc-id="'+esc(invoice.id)+'" data-doc-scope="other" hidden>Other attachments</button>';
    const pdf=p.pdf&&pdfPath?'<button type="button" id="invoiceDownloadPdf" class="btn btn-secondary" data-invoice-pdf="'+esc(pdfPath)+'">Download Invoice</button>':'';
    const transfer=invoice.transfer_out_allowed&&invoice.transfer_out_url&&!cancelled?'<a id="invoiceTransferOut" class="btn btn-secondary" href="'+esc(invoice.transfer_out_url)+'" data-invoice-id="'+esc(invoice.id)+'">Transfer Out</a>':'';
    const cancel=invoice.is_deleted?'<span id="invoiceDeletedReadOnly" class="iv-readonly-record">Deleted · Read-only record</span>':cancelled?(p.delete?'<button type="button" class="btn iv-danger" id="invoiceOpenDeletion"'+(invoice.deletion_allowed===false?' disabled title="'+esc(invoice.deletion_blocked_reason||'Deletion is not available for this invoice.')+'"':'')+'>Delete Invoice</button>':''):(p.cancel_full||p.cancel_partial)?'<button type="button" class="btn iv-danger" id="invoiceOpenCancellation">Cancel Invoice</button>':'';
    const note=invoice.is_deleted?'The original invoice and its audit history are retained. This deleted record no longer reserves its Invoice Number.':cancelled?(invoice.deletion_blocked_reason||'All invoice quantities cancelled. The Invoice Number remains reserved until this record is marked Deleted.'):invoice.amendment_blocked_reason||(invoice.cancellation_status==='PARTIAL'?'Partially cancelled · Original quantities retained.':'');
    return '<div class="iv-invoice-actions"><div class="iv-invoice-amend-action">'+amend+'</div><div class="iv-invoice-document-actions">'+pdf+other+transfer+cancel+'</div></div>'+(note?'<p class="iv-invoice-action-note">'+esc(note)+'</p>':'');
  }
  function updateAmendmentAction(invoice) {
    const current=$('invoiceOpenAmendment');if(!current)return;
    const blocked=invoice.fully_cancelled||invoice.amendment_allowed===false;
    const path=config.urls.amend_template?apiUrl('amend_template',invoice.id):invoice.amend_url;
    const tag=blocked?'BUTTON':'A';let control=current;
    if(current.tagName!==tag){control=document.createElement(tag.toLowerCase());control.id=current.id;control.className=current.className;control.textContent=current.textContent;current.replaceWith(control);}
    if(blocked){control.type='button';control.disabled=true;control.removeAttribute('href');control.title=invoice.amendment_blocked_reason||'This invoice cannot be amended.';}
    else {control.href=path;control.removeAttribute('disabled');control.removeAttribute('title');}
  }
  let invoicePdfLoading=false;
  async function downloadInvoicePdf(control) {
    if(invoicePdfLoading||state.busy)return;
    invoicePdfLoading=true;control.disabled=true;control.textContent='Preparing PDF…';errorAt('invoicePageError','');
    try{
      const response=await fetch(control.dataset.invoicePdf,{credentials:'same-origin',cache:'no-store',erpSkipLoading:true,headers:{Accept:'application/pdf'}});
      const type=response.headers.get('content-type')||'';
      if(!response.ok||!type.includes('application/pdf')){
        const result=type.includes('application/json')?await response.json():{};
        throw new Error(result.error||'The invoice PDF could not be downloaded. Please try again.');
      }
      const disposition=response.headers.get('content-disposition')||'';
      const encoded=/filename\*=UTF-8''([^;]+)/i.exec(disposition),quoted=/filename="([^"]+)"/i.exec(disposition),plain=/filename=([^;]+)/i.exec(disposition);
      let filename='Invoice.pdf';
      if(encoded)try{filename=decodeURIComponent(encoded[1]);}catch(_){/* Use safe fallback filename. */}
      else if(quoted)filename=quoted[1];else if(plain)filename=plain[1].trim();
      filename=filename.replace(/[\\/\x00-\x1f]/g,'_');
      const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');
      link.href=url;link.download=filename;link.hidden=true;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
    }catch(error){errorAt('invoicePageError',error.message);}
    finally{invoicePdfLoading=false;if(control.isConnected){control.disabled=false;control.textContent='Download Invoice';}}
  }
  // Mirror one draft. The canonical workflow field still owns validation, history,
  // downstream locks and the single version-checked update.
  function receiptHTML(invoice) {
    const p=permissions(),cancelled=invoice.fully_cancelled,direct=directInvoice(invoice),choices=direct?['NO','POD']:['NO','POD','GR'];
    return '<div id="invoiceReceipt" class="iv-receipt"><span class="iv-receipt-label">'+(direct?'Document Status':'GR Status')+'</span>'+choices.map(s=>'<button type="button" id="invoiceGrStatus_'+s+'" class="iv-tick '+s+(s===invoice.gr_status?' selected':'')+'" data-iv-gr="'+s+'" aria-pressed="'+(s===invoice.gr_status)+'"'+(!p.gr||cancelled?' disabled':'')+'><span class="iv-check">'+(s===invoice.gr_status?'<span>✓</span>':'')+'</span>'+(s==='NO'?'No':s)+'</button>').join('')+'<span class="iv-receipt-meta">'+esc(invoice.gr_status==='NO'?'No document received':invoice.gr_received_display||(direct?'POD received':'Receipt date requires review'))+(cancelled?' · Read-only':'')+'</span>'+'<span id="invoiceReceiptUpload"></span></div>';
  }
  function nextActionHTML(invoice) {
    return '<div id="invoiceNextAction" class="iv-next '+esc(nextActionTone(invoice))+'" data-next-action="'+esc(invoice.next_action_key||invoice.workflow_status)+'"><div><small>NEXT ACTION</small><strong>'+esc(nextActionLabel(invoice))+'</strong></div><span class="iv-sub">'+(invoice.pending_days==null?'':number(invoice.pending_days)+' days pending')+'</span></div>';
  }
  const referenceStages = invoice => directInvoice(invoice)?[]:invoice?.workflow?.reference_stages||invoice?.reference_stages||[];
  function referenceField(invoice,key,label,extra={}) {
    const stored=(invoice.workflow?.fields||[]).find(field=>field.key===key)||{};
    return {...stored,key,label:label||stored.label||key,type:stored.type||'text',readonly:false,lock_reason:'',...extra};
  }
  function referenceStageHTML(invoice,stage) {
    const w=invoice.workflow||{},values=w.values||{},present=workflowEvidence(values,stage.reference_key),reference=referenceField(invoice,stage.reference_key,stage.label,{blank_when_empty:true}),status=referenceField(invoice,stage.status_key,stage.label+' status',{
      type:'select',value:present?stage.status||'SUBMITTED':'',reference_status:true,blank_when_empty:true,options:[{value:'SUBMITTED',label:'Submitted'},{value:'APPROVED',label:'Approved'},{value:'REJECTED',label:'Rejected'}]});
    let input=fieldHTML(reference,values);
    if(stage.key==='asn')input='<div class="iv-asn-reference"><div><label class="iv-reference-sublabel" for="invoiceField_'+esc(stage.reference_key)+'">ASN Number</label>'+input+'</div><div><label class="iv-reference-sublabel" for="invoiceField_asn_delivery_date">Delivery Date</label>'+fieldHTML(referenceField(invoice,'asn_delivery_date','ASN Delivery Date',{type:'date',blank_when_empty:true}),values)+'</div></div>';
    if(stage.key==='asn' && invoice.asn_bookings?.length>1 && !invoice.asn_link_review){
      input='<span data-status-display>See linked ASN dates above</span><div data-status-editor hidden>'+input+'</div>';
    }
    if(stage.key==='hospital'&&values.hospital_approval_reference)input+='<div id="invoiceHospitalApprovalReference" class="iv-retained-reference"><span>Approval Reference</span><strong>'+esc(values.hospital_approval_reference)+'</strong></div>';
    return '<tr id="invoiceStatusRow_'+esc(stage.key)+'" data-reference-stage="'+esc(stage.key)+'"><th scope="row"><label for="invoiceField_'+esc(stage.reference_key)+'">'+esc(stage.label)+'</label></th><td class="iv-reference-value">'+input+'<small id="invoiceReferenceLock_'+esc(stage.key)+'" class="iv-lock-reason" data-reference-lock hidden></small></td><td class="iv-reference-status">'+fieldHTML(status,values)+'<small id="invoiceApprovalSource_'+esc(stage.key)+'" class="iv-approval-source" data-approval-source></small><button id="invoiceConfirmApproval_'+esc(stage.key)+'" type="button" class="iv-record-approval" data-confirm-reference-approval="'+esc(stage.key)+'" title="Record your independent approval of '+esc(stage.label)+'. This approval will remain if subsequent evidence is removed." hidden>Record approval</button></td><td class="iv-reference-date"><span id="invoiceReferenceDate_'+esc(stage.key)+'" class="iv-auto-date">'+esc(present&&stage.added_at?date(stage.added_at):'')+'</span></td><td class="iv-reference-action"><span data-remove-reference-wrap><button id="invoiceRemoveReference_'+esc(stage.key)+'" type="button" class="iv-remove-reference" data-remove-reference="'+esc(stage.key)+'" aria-label="Remove '+esc(stage.label)+'" aria-describedby="invoiceReferenceLock_'+esc(stage.key)+'" disabled>Remove</button></span></td></tr>';
  }
  function paymentFieldsHTML(invoice) {
    const w=invoice.workflow||{},fields=(w.fields||[]).filter(field=>field.key.startsWith('payment')).map(field=>Array.isArray(w.payment_required_fields)?{...field,readonly:Boolean(field.immutable_reason),lock_reason:''}:field);
    if(!fields.length)return '';
    return '<section id="invoicePaymentControls" class="iv-payment-controls" aria-label="Invoice payment"><div class="iv-payment-heading">Payment</div><div class="iv-payment-grid">'+fields.map(field=>'<div id="invoicePaymentField_'+esc(field.key)+'"><label for="invoiceField_'+esc(field.key)+'">'+esc(field.label)+'</label>'+fieldHTML(field,w.values||{})+'<small id="invoicePaymentLock_'+esc(field.key)+'" class="iv-lock-reason" hidden></small></div>').join('')+'</div></section>';
  }
  function bookingSchedule(invoice,stages){
    const links=invoice.asn_bookings||[];
    if(!links.length || (links.length===1 && !invoice.asn_link_review && stages.some(s=>s.key==='asn')))return '';
    const warning=invoice.asn_link_review?'<div class="iv-retained-reference" role="status">Review required · Saved details differ from the linked ASN.</div>':'';
    return warning+'<div class="iv-table-scroll"><table class="iv-workflow" id="invoiceBookingDates" aria-label="Linked ASN bookings"><thead><tr><th>ASN Number</th><th>Delivery Date</th></tr></thead><tbody>'+
      links.map(entry=>'<tr id="invoiceBookingDate-'+esc(entry.id)+'"><td>'+esc(entry.number)+'</td><td>'+esc(entry.date?date(entry.date):'Not scheduled')+'</td></tr>').join('')+'</tbody></table></div>';
  }
  function statusHTML(invoice) {
    const w=invoice.workflow||{},editable=isEditable(),canSave=canEditStatus(),stages=referenceStages(invoice);
    const referenceTable=stages.length?'<div class="iv-table-scroll iv-reference-scroll"><table id="invoiceStatusTable" class="iv-workflow iv-reference-workflow" data-layout-eligible="false"><colgroup><col class="iv-reference-label-col"><col class="iv-reference-value-col"><col class="iv-reference-status-col"><col class="iv-reference-date-col"><col class="iv-reference-action-col"></colgroup><thead><tr><th id="invoiceStatusFieldHead">Field</th><th id="invoiceStatusValueHead">Reference</th><th id="invoiceStatusStatusHead">Status</th><th id="invoiceStatusDateHead">Added Date</th><th id="invoiceStatusActionHead">Action</th></tr></thead><tbody>'+stages.map(stage=>referenceStageHTML(invoice,stage)).join('')+'</tbody></table></div>':'';
    return '<section id="invoiceStatusSection" aria-label="Invoice status updates"><div class="iv-section-head"><span>'+esc(invoice.operation_label||'Invoice')+' · Status Updates</span>'+(canSave?'<button id="invoiceEditStatus" type="button" class="btn btn-primary" data-iv-edit-status'+(editable?' hidden':'')+'>Edit Status Update</button>':'<small>'+(invoice.fully_cancelled?'Read-only · Cancelled':'Read-only')+'</small>')+'</div>'+
      bookingSchedule(invoice,stages)+'<form id="invoiceWorkflowForm"><div data-status-editor'+(!editable?' hidden':'')+'>'+relatedChoices(invoice)+'</div>'+referenceTable+paymentFieldsHTML(invoice)+'<div id="invoiceCorrectionRow" class="iv-mp-link" hidden><label for="invoiceWorkflowReason">Correction Reason</label><input id="invoiceWorkflowReason" maxlength="4000" placeholder="Explain the correction to an existing reference or completed stage"'+(!editable?' disabled':'')+'></div><div id="invoiceStatusActions" class="iv-workflow-actions"'+(!editable?' hidden':'')+'><span>'+esc(stages.length?'Reference additions and corrections retain their audit history.':'Payment tracking is independent of the document status above.')+'</span>'+(canSave?'<button type="button" class="btn btn-secondary" id="invoiceCancelStatus">Cancel</button><button type="submit" class="btn btn-primary" id="invoiceSaveWorkflow">Save Status Update</button>':'')+'</div><div id="invoiceWorkflowError" class="iv-error" role="alert" hidden></div></form></section>';
  }
  function historyHTML(invoice) {
    const deferred=invoice.history_deferred&&config.urls.history_template;
    return '<details id="invoiceActivityHistory" class="iv-history" data-invoice-secondary="history"'+(!deferred&&!invoice.history_loaded&&!(invoice.history||[]).length?' hidden':'')+'><summary>'+(directInvoice(invoice)?'Activity &amp; Document History':'Activity &amp; GR History')+'</summary><div id="invoiceHistoryContent">'+(deferred?'<p class="iv-secondary-status">Open to load this invoice’s activity history.</p>':(invoice.history||[]).map(e=>'<p id="invoiceHistory_'+esc(e.id||e.reference||e.created_at)+'"><strong>'+esc(e.reference||e.action)+'</strong> · '+esc(e.actor_name)+' · '+esc(e.created_display)+'<br>'+esc(e.summary||e.action||'')+(e.reason?' · '+esc(e.reason):'')+(e.previous!=null?'<br>Previous: '+esc(typeof e.previous==='object'?JSON.stringify(e.previous):e.previous):'')+(e.new!=null?'<br>New: '+esc(typeof e.new==='object'?JSON.stringify(e.new):e.new):'')+'</p>').join('')||'<p>No activity history is recorded.</p>')+'</div><div id="invoiceHistoryStatus"></div>'+(invoice.history_next_cursor?'<button id="invoiceHistoryMore" type="button" class="btn btn-secondary btn-small" data-invoice-history-more>Load More</button>':'')+'</details>';
  }
  async function loadDetailSection(section,{more=false}={}) {
    const invoice=state.invoice,id=String(invoice?.id||''),url=config.urls[section+'_template'];
    if(!invoice||!id||!url||detailSections.has(section))return;
    if(section==='history'&&!invoice.history_deferred&&!(more&&invoice.history_next_cursor))return;
    if(section==='connections'&&!invoice.connections_deferred)return;
    const host=$(section==='history'?(more?'invoiceHistoryStatus':'invoiceHistoryContent'):'invoiceConnectionsContent');
    if(!host)return;
    const controller=new AbortController(),entry={controller,invoice};detailSections.set(section,entry);
    const params=new URL(apiUrl(section+'_template',id),location.origin);
    if(more)params.searchParams.set('cursor',String(invoice.history_next_cursor));
    secondaryStatus(host,section==='history'?'Loading activity history…':'Loading connection history…',{busy:true});
    if($('invoiceHistoryMore'))$('invoiceHistoryMore').disabled=true;
    try{
      const result=await request(params.pathname+params.search,{signal:controller.signal});
      if(state.invoice!==invoice||String(state.selected)!==id||detailSections.get(section)!==entry)return;
      if(section==='history'){
        if(!Array.isArray(result.history))throw new Error('Activity history could not be loaded completely. Please retry.');
        const entries=more?[...(invoice.history||[]),...result.history]:result.history,seen=new Set();
        invoice.history=entries.filter(row=>{const key=String(row.id??row.reference??row.created_at);if(seen.has(key))return false;seen.add(key);return true;});
        invoice.history_deferred=false;invoice.history_loaded=true;invoice.history_next_cursor=result.next_cursor||null;
        const open=$('invoiceActivityHistory')?.open;replaceStatusPart('invoiceActivityHistory',historyHTML(invoice));if($('invoiceActivityHistory'))$('invoiceActivityHistory').open=open;
      }else{
        if(!result.historical_connections||typeof result.historical_connections!=='object')throw new Error('Connection history could not be loaded completely. Please retry.');
        invoice.historical_connections=result.historical_connections;invoice.connections_deferred=false;invoice.connections_loaded=true;
        const open=$('invoiceHistoricalConnections')?.open;replaceStatusPart('invoiceHistoricalConnections',historicalConnectionsHTML(invoice));if($('invoiceHistoricalConnections'))$('invoiceHistoricalConnections').open=open;
      }
    }catch(error){
      if(error.name!=='AbortError'&&state.invoice===invoice&&detailSections.get(section)===entry)secondaryStatus(host,error.message,{retry:section+(more?'_more':'')});
    }finally{
      if(detailSections.get(section)===entry){detailSections.delete(section);host.setAttribute('aria-busy','false');if($('invoiceHistoryMore'))$('invoiceHistoryMore').disabled=false;}
    }
  }
  function captureWorkflowBaseline() {
    workflowBaseline.clear();manualStatusDraft.clear();
    $('invoiceStatusSection')?.querySelectorAll('[data-workflow-field]').forEach(el=>workflowBaseline.set(el.dataset.workflowField,el.value));
  }
  function workflowDraftValues() {
    const values={...(state.invoice?.workflow?.values||{})};
    $('invoiceStatusSection')?.querySelectorAll('[data-workflow-field]').forEach(node=>values[node.dataset.workflowField]=node.value.trim());
    return values;
  }
  function workflowFieldLabel(key) {
    const stage=referenceStages(state.invoice).find(item=>item.reference_key===key||item.status_key===key);
    return stage?.label||(state.invoice?.workflow?.fields||[]).find(item=>item.key===key)?.label||({gr_status:'GR Received',payment_status:'received payment',asn_delivery_date:'ASN Delivery Date'})[key]||'dependent record';
  }
  function workflowEvidence(values,key) {
    const value=values[key];
    if(key==='payment_status')return ['PARTIAL','PAID'].includes(String(value));
    if(typeof value==='boolean')return value;
    return value!=null&&String(value).trim()!=='';
  }
  function syncReferenceDraft() {
    const invoice=state.invoice,section=$('invoiceStatusSection');if(!invoice||!section)return;
    const w=invoice.workflow||{},stages=referenceStages(invoice),values=workflowDraftValues(),editable=isEditable()&&!state.busy&&allowed('workflow');
    // The server supplies the dependency graph and independent approval facts.
    // This only previews field eligibility; Next Action is always server-owned.
    for(const stage of stages){
      const referencePresent=workflowEvidence(values,stage.reference_key);
      const changed=String(values[stage.reference_key]??'').trim()!==String((w.values||{})[stage.reference_key]??'').trim();
      const manual=manualStatusDraft.get(stage.status_key)||(changed?'SUBMITTED':stage.manual_status||stage.status||'SUBMITTED');
      const automatic=Boolean(!changed&&stage.external_approval_evidence)||(stage.automatic_from||[]).some(key=>workflowEvidence(values,key));
      const status=!referencePresent?'':manual==='REJECTED'?'REJECTED':manual==='APPROVED'||automatic?'APPROVED':'SUBMITTED';
      values[stage.status_key]=status;
      const node=$('invoiceField_'+stage.status_key);if(node)node.value=status;
      const added=$('invoiceReferenceDate_'+stage.key);if(added)added.textContent=referencePresent&&!changed&&stage.added_at?date(stage.added_at):'';
      const note=$('invoiceApprovalSource_'+stage.key);
      if(note){note.textContent=status!=='APPROVED'?'':manual==='APPROVED'?'Independent approval':'Approved by subsequent evidence';note.hidden=!note.textContent;}
      const approve=$('invoiceConfirmApproval_'+stage.key);if(approve)approve.hidden=!editable||status!=='APPROVED'||manual==='APPROVED';
    }
    for(const stage of stages){
      const row=$('invoiceStatusRow_'+stage.key);if(!row)continue;
      row.dataset.referenceState=values[stage.status_key];
      const hasReference=workflowEvidence(values,stage.reference_key),savedReference=workflowEvidence(w.values||{},stage.reference_key);
      const missing=(stage.required_fields||[]).filter(key=>!workflowEvidence(values,key));
      const rejected=(stage.previous_status_keys||[]).filter(key=>values[key]==='REJECTED');
      const downstream=(stage.dependent_fields||[]).filter(key=>workflowEvidence(values,key));
      const immutable=stage.immutable_reason||'';
      const paymentProtected=stage.payment_protected===true;
      const prerequisite=stage.requires_gr&&invoice.gr_status!=='GR'?'GR must be received in the top invoice area first.':rejected.length?'Correct and resubmit '+rejected.map(workflowFieldLabel).join(', ')+' first.':missing.length?'Required first: '+missing.map(workflowFieldLabel).join(', ')+'.':'';
      const dependent=paymentProtected?'Recorded payment must be corrected through the authorized financial process first.':downstream.length?'Remove dependent data first: '+downstream.map(workflowFieldLabel).join(', ')+'.':'';
      const graphAvailable=Array.isArray(stage.required_fields)&&Array.isArray(stage.dependent_fields);
      // A retained downstream reference protects an existing earlier reference,
      // but does not prevent backfilling an absent one through its normal rules.
      const referenceReason=immutable||(savedReference?dependent:'')||prerequisite||(!graphAvailable&&stage.editable===false?stage.blocked_reason||'This reference cannot be edited.':'');
      const statusReason=immutable||!hasReference&&'Enter the reference before changing its status.'||prerequisite||(!graphAvailable&&stage.status_editable===false?stage.status_reason||'This status cannot be changed.':'');
      const removalReason=immutable||(savedReference?dependent:'')||!hasReference&&'No reference to remove.'||(!graphAvailable&&stage.removable===false?stage.remove_reason||'This reference cannot be removed.':'');
      const reference=$('invoiceField_'+stage.reference_key),status=$('invoiceField_'+stage.status_key),remove=$('invoiceRemoveReference_'+stage.key);
      if(reference){reference.disabled=!editable||Boolean(referenceReason);reference.title=referenceReason;reference.setAttribute('aria-describedby','invoiceReferenceLock_'+stage.key);}
      if(status){status.disabled=!editable||Boolean(statusReason);status.title=statusReason||dependent;for(const option of status.options)option.disabled=option.value!=='APPROVED'&&Boolean(dependent||stage.external_approval_evidence);}
      const approve=$('invoiceConfirmApproval_'+stage.key);if(approve){approve.disabled=Boolean(status?.disabled);approve.hidden=approve.hidden||approve.disabled;}
      if(remove){remove.disabled=!editable||Boolean(removalReason);remove.title=removalReason||'Remove '+stage.label;remove.parentElement.title=!isEditable()?'Use Edit Status Update to change references.':remove.title;}
      const lock=row.querySelector('[data-reference-lock]');if(lock){lock.textContent=referenceReason||(hasReference?statusReason:'');lock.hidden=!isEditable()||!lock.textContent;}
      if(stage.key==='asn'){
        const delivery=$('invoiceField_asn_delivery_date');
        if(delivery){delivery.disabled=!editable||Boolean(referenceReason)||!hasReference;delivery.title=referenceReason||(!hasReference?'Enter the ASN Number first.':'');}
      }
    }
    for(const [control,key] of [['invoiceMarketplaceLink','marketplace_reference'],['invoiceFinalSubmissionLink','nupco_invoice_number'],['invoiceASNLink','asn_number']]){
      const node=$(control),reference=$('invoiceField_'+key);if(node)node.disabled=!editable||Boolean(reference?.disabled);
    }
    if(Array.isArray(w.payment_required_fields)){
      const missing=w.payment_required_fields.some(key=>!workflowEvidence(values,key));
      const rejected=(w.payment_previous_status_keys||[]).some(key=>values[key]==='REJECTED');
      const approval=w.payment_requires_hospital_approval&&values.hospital_approval_status!=='APPROVED';
      const reason=missing?'Complete the required invoice references first.':rejected?'Correct the rejected reference first.':approval?'Hospital Upload approval is required first.':'';
      const retainedPayment=['PARTIAL','PAID'].includes(w.values?.payment_status)&&values.payment_status===w.values.payment_status;
      section.querySelectorAll('[data-workflow-field^="payment"]').forEach(node=>{const field=(w.fields||[]).find(item=>item.key===node.dataset.workflowField),progressionReason=retainedPayment&&node.dataset.workflowField!=='payment_status'?'':reason;node.disabled=!isEditable()||state.busy||!allowed('payment')||Boolean(progressionReason)||Boolean(field?.immutable_reason);node.title=progressionReason||field?.immutable_reason||'';});
      const payment=$('invoiceField_payment_status');if(payment)for(const option of payment.options)option.disabled=Boolean(w.payment_protected)&&(option.value==='PENDING'||(w.values?.payment_status==='PAID'&&option.value==='PARTIAL'));
      const paymentDate=$('invoiceField_payment_date');if(paymentDate){paymentDate.required=Boolean(w.payment_protected&&w.values?.payment_date);if(!workflowEvidence(values,'payment_status')){paymentDate.disabled=true;paymentDate.title=reason||'Select received payment before recording its date.';}else if(w.values?.payment_date&&!allowed('reconcile')){paymentDate.disabled=true;paymentDate.title='Reconciliation permission is required to correct a recorded payment date.';}}
      section.querySelectorAll('[data-workflow-field^="payment"]').forEach(node=>{const note=$('invoicePaymentLock_'+node.dataset.workflowField);if(note){note.textContent=node.title;note.hidden=!isEditable()||!note.textContent;}});
    }
  }
  function clearReference(stage) {
    const input=$('invoiceField_'+stage.reference_key);if(!input)return;
    input.value='';manualStatusDraft.delete(stage.status_key);
    const linked=stage.clear_with||(stage.key==='asn'?['asn_delivery_date','asn_booking_id']:stage.key==='marketplace'?['marketplace_submission_id']:stage.key==='nupco_invoice'?['final_submission_id']:[]);
    const selectors={asn_booking_id:'invoiceASNLink',marketplace_submission_id:'invoiceMarketplaceLink',final_submission_id:'invoiceFinalSubmissionLink'};
    for(const key of linked){const node=$('invoiceField_'+key)||$(selectors[key]);if(node)node.value='';}
    state.dirty=true;syncReferenceDraft();markDirty();correctionVisibility();
  }
  function collectWorkflowChanges() {
    const values={},stages=referenceStages(state.invoice),statusKeys=new Set(stages.map(stage=>stage.status_key));
    for(const node of $('invoiceStatusSection').querySelectorAll('[data-workflow-field]')){
      const key=node.dataset.workflowField,value=node.value.trim();
      if(node.dataset.statusPermitted!=='true'||statusKeys.has(key))continue;
      // A later draft reference can lock an earlier changed field. It must
      // still be submitted together with the dependent reference, including ''.
      if(value!==String(workflowBaseline.get(key)??'').trim())values[key]=value;
    }
    for(const [key,value] of manualStatusDraft){const stage=stages.find(item=>item.status_key===key);if(stage&&workflowEvidence(workflowDraftValues(),stage.reference_key))values[key]=value;}
    return values;
  }
  function setWorkflowEditing(editing) {
    state.workflowEditing=Boolean(editing&&canEditStatus());const section=$('invoiceStatusSection');if(!section)return;
    section.dataset.editing=String(state.workflowEditing);
    section.querySelectorAll('[data-status-display]').forEach(node=>node.hidden=state.workflowEditing);
    section.querySelectorAll('[data-status-editor]').forEach(node=>node.hidden=!state.workflowEditing);
    section.querySelectorAll('[data-workflow-field]').forEach(node=>node.disabled=!state.workflowEditing||node.dataset.statusPermitted!=='true'||state.busy);
    if($('invoiceEditStatus'))$('invoiceEditStatus').hidden=state.workflowEditing;
    $('invoiceStatusActions').hidden=!state.workflowEditing;$('invoiceWorkflowReason').disabled=!state.workflowEditing||state.busy;syncReferenceDraft();correctionVisibility();
  }
  function beginStatusEdit() {
    if(state.busy||!canEditStatus())return;
    const scroll=$('invoiceDetail').scrollTop,left=$('invoiceRecords').scrollTop,x=window.scrollX,y=window.scrollY;
    setWorkflowEditing(true);errorAt('invoiceWorkflowError','');
    $('invoiceStatusSection').querySelector('[data-workflow-field]:not(:disabled)')?.focus({preventScroll:true});
    $('invoiceDetail').scrollTop=scroll;$('invoiceRecords').scrollTop=left;window.scrollTo(x,y);
  }
  function cancelStatusEdit() {
    if(state.busy)return;
    $('invoiceStatusSection').querySelectorAll('[data-workflow-field]').forEach(node=>{node.value=workflowBaseline.get(node.dataset.workflowField)??'';});
    $('invoiceWorkflowReason').value='';manualStatusDraft.clear();state.dirty=false;setWorkflowEditing(false);errorAt('invoiceWorkflowError','');markDirty();$('invoiceEditStatus')?.focus({preventScroll:true});
  }
  function fullDetailControl(invoice) {
    return '<a id="invoiceReturnToRegister" class="btn btn-secondary iv-detail-full-view" data-invoice-return-register href="'+esc(registerURL())+'"'+(!state.detailPage?' hidden':'')+'>← Back to Invoices</a><a id="invoiceOpenFullDetail" class="btn btn-secondary iv-detail-full-view" data-invoice-full-detail="'+esc(invoice.id)+'" href="'+esc(fullDetailURL(invoice.id))+'" aria-label="Open full view of invoice '+esc(invoice.invoice_number)+'"'+(state.detailPage?' hidden':'')+'><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5M3 3l6 6m12-6-6 6M3 21l6-6m12 6-6-6"/></svg><span>Full View</span></a>';
  }
  // Read-only, permission-filtered view for touch devices, also used on layout
  // changes with an already open record. No requests or second invoice store.
  const detailHost=$('invoiceDetail');
  detailHost.apexInvoiceSummary=()=>{
    const r=state.invoice;
    if(!r||String(r.id)!==detailHost.querySelector('#invoiceDocuments')?.dataset.invoice)return null;
    const orders=new Map();
    if(r.sales_register)for(const line of r.lines){
      if(!line.operations_order_id||!line.po_number||!BigInt(r.fully_cancelled?line.pre_cancellation_qty:quantity(line,'effective_qty')))continue;
      const url=new URL(r.sales_register,location.origin);
      url.searchParams.set('po_id',line.operations_order_id);
      url.searchParams.set('via_invoice',r.id);
      url.searchParams.set('via_po',line.operations_order_id);
      orders.set(line.operations_order_id,{href:url.href,number:line.po_number});
    }
    const visible=!permissions().money_hidden;
    return {payment:paymentLabel(r),paymentKey:r.payment_status,
      financial:visible,currency:r.currency,date:r.info?.invoice_date_display||date(r.info?.invoice_date||r.invoice_date),
      status:r.fully_cancelled?'Cancelled':r.gr_status==='GR'?'GR received':r.gr_status==='POD'?'POD received':directInvoice(r)?'No POD':'No GR / POD',
      line(id){
        if(state.invoice!==r)return null;
        const l=r.lines.find(v=>String(v.id)===String(id));
        if(!l)return null;
        const order=orders.get(l.operations_order_id);
        const url=order&&new URL(order.href);
        if(url&&l.line_number){
          url.searchParams.set('line_for',l.operations_order_id);
          url.searchParams.set('line_find',l.line_number);
        }
        return {ref:l.line_ref,po:l.po_number,number:l.line_number,poType:l.po_type,trade:l.nupco_code,
          delivery:l.delivery_classification,covered:l.delivery_covered_qty,href:url?.href};
      },
      net:visible&&r.net_subtotal!=null?money(r.net_subtotal):null,
      vat:visible&&r.vat_total!=null?money(r.vat_total):null,orders:[...orders.values()]};
  };
  function renderDetail({watch=true}={}) {
    const r=state.invoice;if(!r)return;const p=permissions(),info=r.info||{},isDirect=directInvoice(r);
    const originalRows=r.lines.filter(line=>!line.created_amendment_id),revisedRows=r.lines.filter(line=>BigInt(quantity(line,'pre_cancellation_qty'))>0n),currentRows=r.lines.filter(line=>BigInt(quantity(line,'effective_qty'))>0n);
    const itemRows=r.fully_cancelled?originalRows:currentRows,showRevised=r.fully_cancelled&&(revisedRows.some(line=>line.created_amendment_id)||originalRows.some(line=>quantity(line,'pre_cancellation_qty')!==quantity(line,'original_qty')));
    const facts=isDirect?[['Customer Name',r.customer_name||info.customer_name||info.facility],['City',r.city||info.city],['Reference',r.customer_reference||info.customer_reference],['Invoice Date',info.invoice_date_display||date(info.invoice_date)],['Invoice Type',r.operation_label],['PO Number',info.po_number||'No PO']]:[['Facility Name',info.facility],['Invoice Date',info.invoice_date_display||date(info.invoice_date)],['PO Type',info.operation_type||r.operation_label],['PO Number',info.po_number],['Area',info.area]];
    if(r.fully_cancelled){const poFact=facts.find(fact=>fact[0]==='PO Number');if(poFact){poFact[0]='POs in Amended Financial History';poFact[1]=r.cancellation_summary?.revised_po_number||(r.cancellation_summary?.revised_po_numbers||[]).join(' / ')||'No PO';}}
    $('invoiceDetail').innerHTML='<div class="iv-detail-title"><div><h2>'+esc(r.invoice_number)+'</h2><div class="iv-sub">'+esc(r.operation_label||'Requires Review')+' · '+esc(info.po_number?'PO '+info.po_number:isDirect?'No PO':'PO —')+' · '+esc(isDirect?(r.city||info.city||'—'):(info.area||'—'))+'</div></div><div class="iv-detail-title-actions">'+fullDetailControl(r)+(!p.money_hidden?'<div class="iv-total"><small>'+esc(r.fully_cancelled?'Invoice Value Including Cancelled Quantities':r.cancellation_status==='PARTIAL'?'Remaining Invoice Value':'Invoice Value')+' incl. VAT · '+esc(r.currency||'—')+'</small><strong>'+money(r.fully_cancelled?(r.cancellation_summary?.pre_cancellation_value??r.issued_value):r.effective_value)+'</strong></div>':'')+'</div></div>'+receiptHTML(r)+
      '<div class="iv-information iv-invoice-facts">'+facts.map(([k,v],index)=>'<div id="invoiceFact_'+index+'" class="iv-fact"><span>'+esc(k)+'</span><strong>'+esc(v||'—')+'</strong></div>').join('')+'</div>'+cancelledSummaryHTML(r)+reviewHTML(r)+
      '<div class="iv-section-head"><span>'+(r.fully_cancelled?'Original Invoice Items':'Invoice Items')+'</span><small>'+itemRows.length+' lines'+(!p.money_hidden?' · '+esc(r.currency):'')+'</small></div><div id="invoiceItems" class="iv-table-scroll"></div>'+
      (showRevised?'<section id="invoiceRevisedCancelledSection"><div class="iv-section-head"><span>Amended Invoice Items and Cancellations</span><small>'+revisedRows.length+' lines</small></div><p class="iv-sub">Includes earlier partial cancellations. Each cancellation event and its quantities remain recorded below.</p><div id="invoiceRevisedCancelledItems" class="iv-table-scroll"></div></section>':'')+
      (r.cancellation_status!=='NONE'&&!p.money_hidden?'<div class="iv-financial-strip"><span>Issued value: '+esc(r.currency)+' '+money(r.issued_value)+'</span><span><strong>Cancelled: '+esc(r.currency)+' '+cancelledValue(r)+'</strong></span><span>Current value: '+esc(r.currency)+' '+money(r.effective_value)+'</span></div>':'')+
      physicalDeliveryHTML(r)+nextActionHTML(r)+
      statusHTML(r)+remarksHTML(r)+historyHTML(r)+cancellationHistory(r)+historicalConnectionsHTML(r)+invoiceActions(r);
    if(watch)window.ApexInvoiceDocuments?.mount($('invoiceDocuments'),r);
    const lineValue=(line,key)=>({line_number:line.line_number,item_code:line.code,nupco_trade_code:line.nupco_code||'—',item_name:line.name,original_qty:number(quantity(line,'original_qty')),pre_cancellation_qty:number(quantity(line,'pre_cancellation_qty')),cancelled_qty:number(quantity(line,'cancelled_qty')),issued_value:money(line.issued_value),pre_cancellation_value:money(line.pre_cancellation_value),effective_qty:number(quantity(line,'effective_qty')),unit_price:line.financial_review||line.unit_price==null?'Requires Review':number(line.unit_price),vat_rate:line.financial_review||line.vat_rate==null?'Requires Review':number(line.vat_rate)+'%',effective_value:money(line.effective_value)})[key];
    if(!mobileDocument()||!window.ApexFolio?.visible){
    const table=tableFrom(r.fully_cancelled?'invoiceCancelledItemsTemplate':'invoiceItemsTemplate',itemRows,lineValue);
    const foot=table.createTFoot(),tr=foot.insertRow();
    [...table.tHead.rows[0].cells].forEach(head=>{const td=tr.insertCell();td.dataset.layoutColumn=head.dataset.layoutColumn;td.textContent=head.dataset.layoutColumn==='item_name'?'Total':head.dataset.layoutColumn==='effective_qty'?number(r.total_qty_exact??r.total_qty):head.dataset.layoutColumn==='original_qty'?number(r.original_qty_exact??r.original_qty):head.dataset.layoutColumn==='cancelled_qty'?number(itemRows.reduce((sum,line)=>sum+BigInt(quantity(line,'cancelled_qty')),0n)):head.dataset.layoutColumn==='issued_value'?money(r.issued_value):head.dataset.layoutColumn==='effective_value'?money(r.effective_value):'';if(['effective_qty','effective_value','original_qty','cancelled_qty','issued_value'].includes(head.dataset.layoutColumn))td.className='quantity-cell';});
    $('invoiceItems').replaceChildren(table);
    }
    if(showRevised){const revised=tableFrom('invoiceCancelledRevisedItemsTemplate',revisedRows,lineValue),footer=revised.createTFoot().insertRow();for(const head of revised.tHead.rows[0].cells){const td=footer.insertCell(),key=head.dataset.layoutColumn;td.dataset.layoutColumn=key;td.textContent=key==='item_name'?'Total':key==='pre_cancellation_qty'?number(r.cancellation_summary?.pre_cancellation_qty):key==='cancelled_qty'?number(revisedRows.reduce((sum,line)=>sum+BigInt(quantity(line,'cancelled_qty')),0n)):key==='pre_cancellation_value'?money(r.cancellation_summary?.pre_cancellation_value):'';if(['pre_cancellation_qty','cancelled_qty','pre_cancellation_value'].includes(key))td.className='quantity-cell';}$('invoiceRevisedCancelledItems').replaceChildren(revised);}
    renderTransferNavigation(r);
    renderPhysicalDelivery(r);
    captureWorkflowBaseline();
    if(watch)watchRemarks();
    reviewBaseline.clear();$('invoiceDetail').querySelectorAll('#invoiceReviewForm [name]').forEach(el=>reviewBaseline.set(el.name,el.value));
    setWorkflowEditing(state.workflowEditing);mountLifecycle(r);window.ApexBusinessDates?.mount($('invoiceDetail'));document.dispatchEvent(new Event('apex:results-updated'));markDirty();correctionVisibility();arrangeCompact();fitPanels();
  }
  function correctionVisibility() {
    const el=$('invoiceCorrectionRow');if(!el)return;if(!state.workflowEditing||directInvoice(state.invoice)){el.hidden=true;return;}
    const old=state.invoice?.workflow?.values||{};
    el.hidden=!state.invoice?.workflow?.reconciliation_required&&(!state.dirty||![...$('invoiceDetail').querySelectorAll('[data-workflow-field]')].some(n=>{
      const key=n.dataset.workflowField;if(n.dataset.referenceStatus==='true'&&!manualStatusDraft.has(key))return false;const previous=old[key];return previous!=null&&String(previous)!==''&&!['PENDING','NO','0'].includes(String(previous))&&String(n.value)!==String(previous)&&date(previous)!==n.value;
    }));
  }
  async function mutate(name,payload,{keepWorkflow=true,keepRemarks=true,keepReview=true,closeCancel=false,closeRemarks=false,closeRemoval=false,pathValues={}}={}) {
    if(state.busy)return false;state.busy=true;root.setAttribute('aria-busy','true');markDirty();
    const id=state.invoice.id,draft=snapshotDraft(),scroll=$('invoiceDetail').scrollTop,leftScroll=$('invoiceRecords').scrollTop;
    const frozen=new Map(),freezeEditors=()=>document.querySelectorAll('#invoiceDetail input,#invoiceDetail textarea,#invoiceDetail select,#invoiceDetail button,#invoiceCancelForm input,#invoiceCancelForm textarea,#invoiceCancelForm select,#invoiceCancelForm button,#invoiceRemarkForm input,#invoiceRemarkForm textarea,#invoiceRemarkForm button,#invoiceRemoveRemarkForm button').forEach(n=>{if(!frozen.has(n))frozen.set(n,n.disabled);n.disabled=true;});
    freezeEditors();
    try {
      const result=await request(apiUrl(name,id,pathValues),{method:'POST',body:JSON.stringify({...payload,sublist:state.sublist,view_filters:readFilters(query()),visible_ids:state.items.map(row=>String(row.id))})});
      if(state.selected!==String(id))return true;
      clearDetailSections();state.invoice=result.invoice;if(state.invoice.fully_cancelled)keepWorkflow=false;
      state.dirty=keepWorkflow?draft.dirty:false;state.remarkDirty=keepRemarks?draft.remarkDirty:false;state.reviewDirty=keepReview?draft.reviewDirty:false;
      if(closeCancel)$('invoiceCancelDialog').close();
      if(closeRemarks)$('invoiceRemarkDialog').close();
      if(closeRemoval)$('invoiceRemoveRemarkDialog').close();
      renderDetail();restoreDraft({...draft,workflow:keepWorkflow?draft.workflow:{},manualStatuses:keepWorkflow?draft.manualStatuses:[],reason:keepWorkflow?draft.reason:'',remarks:keepRemarks?draft.remarks:'',review:keepReview?draft.review:{},dirty:state.dirty,remarkDirty:state.remarkDirty,reviewDirty:state.reviewDirty});freezeEditors();
      $('invoiceDetail').scrollTop=scroll;
      let refreshed;
      if(result.listing){applyListingResults(result);state.outsideView=result.listing.matches===false;if(state.outsideView)showOutsideViewNote();refreshed={moved:state.outsideView};syncLocation();}
      else{invalidateSummary({refresh:false});refreshed=await loadList({reconcileSelected:true});}$('invoiceRecords').scrollTop=leftScroll;
      if(state.selected)$('invoiceDetail').scrollTop=scroll;
      compactSaved(true);toast(refreshed?.moved?(state.invoice?.is_deleted?'Invoice marked Deleted. The original record remains in Cancelled Invoices.':state.invoice?.fully_cancelled?'Invoice cancelled. It is available in Cancelled Invoices.':'Invoice saved and moved out of the current filters.')+(refreshed.draft?' Your unsaved changes remain open.':''):(result.message||'Invoice saved.'));return true;
    } finally {state.busy=false;root.setAttribute('aria-busy','false');markDirty();for(const [node,disabled] of frozen)if(node.isConnected)node.disabled=disabled;restoreFocus(draft);if($('invoiceCancelDialog').open)calculateCancellation();}
  }
  function replaceStatusPart(id,html) { const old=$(id);if(!old)return;const shell=document.createElement('div');shell.innerHTML=html;old.replaceWith(shell.firstElementChild); }
  function updateListing(listing,{skipAggregates=false}={}) {
    if(!listing?.card)return;const id=String(listing.card.id),index=state.items.findIndex(row=>String(row.id)===id),old=index>=0?state.items[index]:listing.previous_card;
    const row={...old,...listing.card,remarks:listing.card.remarks??old?.remarks};
    const card=$('invoiceCard_'+id),tableRow=$('invoiceFullTable').querySelector('tr[data-record-id="'+id+'"]');
    if(listing.matches===false){if(index>=0)state.items.splice(index,1);card?.remove();tableRow?.remove();}
    else if(index>=0){
      state.items[index]=row;if(card){const shell=document.createElement('div');shell.innerHTML=cardHTML(row);card.replaceWith(shell.firstElementChild);}
      if(tableRow)for(const cell of tableRow.cells){const value=registerCell(row,cell.dataset.layoutColumn,cell);if(value instanceof Node)cell.replaceChildren(value);else cell.textContent=value==null||value===''?'—':String(value);cell.title=cell.textContent.trim();}
    }
    if(!skipAggregates&&listing.matched_before!==listing.matches){state.pagination.total=Math.max(0,state.pagination.total+(listing.matches?1:-1));state.pagination.pages=Math.max(state.page,Math.ceil(state.pagination.total/state.perPage),1);updateCounts();renderPagination();}
    if(!state.items.length&&!$('invoiceRecords').querySelector('.iv-empty')){const empty=document.createElement('div');empty.className='iv-empty';empty.textContent='No invoices match these filters on this page.';$('invoiceRecords').append(empty);}
    syncCardScroll();
  }
  function applyAggregateUpdates(update) {
    const delta=Number(update.after.total)-Number(update.before.total);
    if(delta){state.pagination.total=Math.max(0,state.pagination.total+delta);state.pagination.pages=Math.max(state.page,Math.ceil(state.pagination.total/state.perPage),1);updateCounts();renderPagination();}
  }
  function applyListingResults(result) {
    if(state.detailPage&&(result.listing?.matched_before!==result.listing?.matches||(result.related_listings||[]).some(row=>row.matched_before!==row.matches)))state.registerNeedsRefresh=true;
    const old=result.listing?.previous_card,current=result.listing?.card;
    if(!result.replayed&&old&&current&&Boolean(old.cancellation_status==='FULL')!==Boolean(current.cancellation_status==='FULL')){
      const delta=current.cancellation_status==='FULL'?-1:1,counts=state.operationCounts||{};
      const active=delta<0?old:current,members=new Set(['all',active.operation_type,...(active.operation_types||[])]);
      members.delete('cancelled');members.delete(undefined);members.delete(null);members.delete('');
      for(const [key,change]of [...[...members].map(key=>[key,delta]),['cancelled',-delta]])if(counts[key]!=null){counts[key]=Math.max(0,Number(counts[key])+change);const link=$('invoiceView_'+key);if(link){let node=link.querySelector('.iv-nav-count');if(!node){node=document.createElement('span');node.className='iv-nav-count';link.append(node);}node.textContent=number(counts[key]);}}
    }
    const aggregate=result.aggregate_updates?.before&&result.aggregate_updates?.after?result.aggregate_updates:null;
    const options={skipAggregates:Boolean(aggregate)||Boolean(result.replayed)};updateListing(result.listing,options);
    for(const listing of result.related_listings||[])updateListing(listing,options);
    if(aggregate&&!result.replayed)applyAggregateUpdates(aggregate);
    if(result.listing_absolute){const absolute=result.listing_absolute;state.pagination.total=Number(absolute.total)||0;state.pagination.pages=Math.max(state.page,Math.ceil(state.pagination.total/state.perPage),1);updateCounts();renderPagination();if(absolute.counts_by_operation){state.operationCounts={...absolute.counts_by_operation};for(const [key,count]of Object.entries(state.operationCounts)){const link=$('invoiceView_'+key);if(!link)continue;let node=link.querySelector('.iv-nav-count');if(!node){node=document.createElement('span');node.className='iv-nav-count';link.append(node);}node.textContent=number(count);}}}
    menus.close();invalidateSummary();
  }
  function applyStatusResult(result,{keepWorkflow,draft}) {
    const historyOpen=$('invoiceActivityHistory')?.open;
    clearDetailSections({keepDocuments:true});state.invoice=result.invoice;state.workflowEditing=Boolean(keepWorkflow&&draft.workflowEditing);state.dirty=Boolean(keepWorkflow&&draft.dirty);
    replaceStatusPart('invoiceStatusSection',statusHTML(state.invoice));captureWorkflowBaseline();
    if(keepWorkflow){for(const node of $('invoiceStatusSection').querySelectorAll('[data-workflow-field]'))if(Object.hasOwn(draft.workflow,node.dataset.workflowField))node.value=draft.workflow[node.dataset.workflowField];for(const [key,value] of draft.manualStatuses||[])manualStatusDraft.set(key,value);$('invoiceWorkflowReason').value=draft.reason;}
    setWorkflowEditing(state.workflowEditing);updateAmendmentAction(state.invoice);window.ApexBusinessDates?.mount($('invoiceStatusSection'));
    replaceStatusPart('invoiceReceipt',receiptHTML(state.invoice));replaceStatusPart('invoiceNextAction',nextActionHTML(state.invoice));replaceStatusPart('invoiceActivityHistory',historyHTML(state.invoice));if($('invoiceActivityHistory'))$('invoiceActivityHistory').open=historyOpen;
    arrangeCompact();window.ApexInvoiceDocuments?.confirmed(state.invoice);
    detailHost.dispatchEvent(new Event('apex:invoice-summary'));
    mountLifecycle(state.invoice);if(draft.stage){const stage=$('invoiceLifecycle')?.querySelector('[data-stage="'+draft.stage+'"]');if(stage?.getAttribute('aria-expanded')!=='true')stage?.click();}
    applyListingResults(result);state.outsideView=result.listing?.matches===false;
    if(state.outsideView)showOutsideViewNote();else $('invoiceOutsideViewNote')?.remove();
    updateDetailNavigation();markDirty();
  }
  // After a confirmed POST, failures in the view are read failures. Never replay
  // filter deltas or issue a second mutation to recover the screen.
  const pendingStatusReads=new Map();
  async function recoverStatusView(id){
    const pending=pendingStatusReads.get(id);
    if(!pending||pending.reading)return false;
    pending.reading=true;
    try{
      const data=await request(apiUrl('detail_template',id));
      if(String(data.invoice?.id)!==id)throw new Error('The invoice response could not be verified.');
      if(state.selected===id){
        const draft=pending.draft||snapshotDraft(),expanded=$('invoicePhysicalDelivery')?.open;
        clearDetailSections();state.invoice=data.invoice;
        renderDetail();restoreDraft(draft);
        if(expanded)$('invoicePhysicalDelivery').open=true;
        state.outsideView=pending.outside;
        if(state.outsideView)showOutsideViewNote();
      }
      menus.close();invalidateSummary({refresh:false});
      await loadList({keepDetail:true});
      pendingStatusReads.delete(id);if(state.selected===id)compactSaved();
      return true;
    }catch(error){
      console.error('Reading the saved invoice failed',error);
      errorAt('invoicePageError','Status saved. Refresh the invoice to see the committed change. ');
      const retry=document.createElement('button');
      retry.id='invoiceRefreshSavedStatus';retry.type='button';retry.className='btn btn-secondary btn-small';
      retry.textContent='Refresh invoice';retry.dataset.enterManaged='true';
      retry.onclick=async()=>{
        if(state.busy||state.selected!==id&&!state.items.some(r=>String(r.id)===id))return;
        if(await recoverStatusView(id)){errorAt('invoicePageError','');toast('Saved invoice refreshed.');}
      };
      $('invoicePageError').append(retry);
      return false;
    }finally{pending.reading=false;}
  }
  async function displaySavedStatus(id,result,keepWorkflow){
    const selected=state.selected===id && state.invoice;
    const draft=selected?snapshotDraft():null;
    const reentered=result.listing?.matches===true && result.listing.matched_before===false;
    try{
      if(String(result.invoice?.id)!==id)throw new Error('Unexpected invoice in save response.');
      if(selected)applyStatusResult(result,{keepWorkflow,draft});
      else applyListingResults(result);
      // A correction can put a card back on a filtered page. Let the register
      // decide its position, including any server-side sorting or pagination.
      if(reentered)await loadList({keepDetail:true});
      if(selected)compactSaved();
      return true;
    }catch(error){
      console.error('Rendering the saved invoice failed. Reading the committed state.',error);
      pendingStatusReads.set(id,{outside:result.listing?.matches===false,
        draft:!draft||keepWorkflow?draft:{...draft,workflowEditing:false,workflow:{},manualStatuses:[],dirty:false,reason:''}});
      return recoverStatusView(id);
    }
  }
  async function saveStatus(values) {
    if(state.busy||!isEditable())return;
    errorAt('invoiceWorkflowError','');if(!Object.keys(values).length){cancelStatusEdit();toast('No status changes to save.');return;}
    const id=String(state.invoice.id),scroll=$('invoiceDetail').scrollTop,left=$('invoiceRecords').scrollTop,windowX=window.scrollX,windowY=window.scrollY;
    if(pendingStatusReads.has(id)){await recoverStatusView(id);return;}
    state.busy=true;markDirty();window.ApexInvoiceDocuments?.saving(id,true);$('invoiceStatusSection').setAttribute('aria-busy','true');$('invoiceStatusSection').querySelectorAll('input,textarea,select,button').forEach(node=>node.disabled=true);$('invoiceSaveWorkflow').textContent='Saving…';
    try{
      const result=await request(apiUrl('workflow_template',id),{method:'POST',body:JSON.stringify({sublist:state.sublist,expected_version:state.invoice.version,values,reason:$('invoiceWorkflowReason')?.value.trim()||'',view_filters:readFilters(query()),visible_ids:state.items.map(row=>String(row.id))})});
      if(String(state.selected)!==id||!await displaySavedStatus(id,result,false))return;toast(result.listing?.matches===false?'Status saved. This invoice no longer matches the current filters.':result.message||'Status updates saved.');
    }catch(error){errorAt('invoiceWorkflowError',error.message);if(/reason/i.test(error.message)&&!directInvoice(state.invoice))$('invoiceCorrectionRow').hidden=false;}
    finally{state.busy=false;markDirty();window.ApexInvoiceDocuments?.saving(id,pendingStatusReads.has(id));$('invoiceStatusSection')?.removeAttribute('aria-busy');setWorkflowEditing(state.workflowEditing);if($('invoiceEditStatus'))$('invoiceEditStatus').disabled=false;if($('invoiceCancelStatus'))$('invoiceCancelStatus').disabled=false;if($('invoiceSaveWorkflow')){$('invoiceSaveWorkflow').disabled=false;$('invoiceSaveWorkflow').textContent=projection?'Save':'Save Status Update';}$('invoiceDetail').scrollTop=scroll;$('invoiceRecords').scrollTop=left;window.scrollTo(windowX,windowY);}
  }
  function receiptCorrectionReason(invoice,value) {
    const dialog=$('invoiceReceiptCorrectionDialog'),form=$('invoiceReceiptCorrectionForm'),input=$('invoiceReceiptCorrectionReason');
    const direct=directInvoice(invoice);
    $('invoiceReceiptCorrectionTitle').textContent=direct?'Correct POD Status':'Correct GR Status';
    const names=direct?{NO:'No POD',POD:'POD Received',GR:'Check POD',REVIEW:'Check POD'}:{NO:'No GR / POD',POD:'POD Received',GR:'GR Received'};
    $('invoiceReceiptCorrectionSummary').textContent='Invoice '+invoice.invoice_number+' · '+names[invoice.gr_status]+' → '+names[value];
    input.value='';errorAt('invoiceReceiptCorrectionError','');
    return new Promise(resolve=>{
      const buttons=[...dialog.querySelectorAll('[data-iv-receipt-correction-close]')];let settled=false;
      const finish=reason=>{if(settled)return;settled=true;form.removeEventListener('submit',submit);dialog.removeEventListener('cancel',cancel);dialog.removeEventListener('close',closed);buttons.forEach(button=>button.removeEventListener('click',closed));if(dialog.open)dialog.close();resolve(reason);};
      const submit=event=>{event.preventDefault();const reason=input.value.trim();if(!reason){errorAt('invoiceReceiptCorrectionError','Enter the reason for correcting the recorded receipt status.');input.focus();return;}finish(reason);};
      const cancel=event=>{event.preventDefault();finish(null);},closed=()=>finish(null);
      form.addEventListener('submit',submit);dialog.addEventListener('cancel',cancel);dialog.addEventListener('close',closed);buttons.forEach(button=>button.addEventListener('click',closed));dialog.showModal();input.focus();
    });
  }
  async function saveGR(value,id=state.selected,control=null) {
    id=String(id);
    const revert=()=>{if(control)control.value=control.dataset.previous;};
    if(!allowed('gr')||state.busy){revert();return;}
    if(pendingStatusReads.has(id)){revert();await recoverStatusView(id);return;}
    const selected=id===state.selected&&state.invoice,scroll=$('invoiceDetail').scrollTop,left=$('invoiceRecords').scrollTop,windowX=window.scrollX,windowY=window.scrollY;
    errorAt('invoicePageError','');
    state.busy=true;markDirty();if(control)control.disabled=true;
    window.ApexInvoiceDocuments?.saving(id,true);
    const table=$('invoiceFullTable'),top=table.scrollTop,x=table.scrollLeft;
    const group=$('invoiceReceipt');if(selected&&group)group.inert=true;
    try{
      const invoice=selected?state.invoice:(await request(apiUrl('detail_template',id))).invoice;
      if(String(invoice.id)!==id)throw new Error('Check the selected invoice and try again.');
      if(invoice.gr_status===value)return;
      const lowering=({NO:0,POD:1,GR:2}[value]<{NO:0,POD:1,GR:2}[invoice.gr_status]);let reason='';
      if(lowering){
        if(({...(config.permissions||{}),...(invoice.permissions||{})}).reconcile!==true)throw new Error('Your access does not allow correcting a recorded receipt status.');
        reason=await receiptCorrectionReason(invoice,value);
        if(reason===null){if(control?.tagName==='SELECT')control.value=invoice.gr_status;return;}
      }
      const result=await request(apiUrl('gr_template',id),{method:'POST',body:JSON.stringify({sublist:state.sublist,gr_status:value,expected_version:invoice.version,...(reason?{reason}:{}),view_filters:readFilters(query()),visible_ids:state.items.map(row=>String(row.id))})});
      if(await displaySavedStatus(id,result,true))toast(directInvoice(result.invoice)?'Document status saved.':'GR status saved.');
    }
    catch(error){revert();errorAt('invoicePageError',error.message);}
    finally{
      state.busy=false;markDirty();
      if(group)group.inert=false;
      if(control?.isConnected)control.disabled=false;
      window.ApexInvoiceDocuments?.saving(id,pendingStatusReads.has(id));
      setWorkflowEditing(state.workflowEditing);
      $('invoiceDetail').scrollTop=scroll;$('invoiceRecords').scrollTop=left;
      table.scrollTop=top;table.scrollLeft=x;window.scrollTo(windowX,windowY);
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
  function cancelledValue(invoice) {
    // Amendments can raise or reduce the current value independently of prior
    // cancellations. Sum their persisted amounts instead of subtracting the
    // current invoice from its immutable issued line values.
    if(!invoice.cancellations?.length)return '—';
    let total=0n;
    for(const record of invoice.cancellations){const amount=decimal(record.amount,3);if(amount===null)return '—';total+=amount;}
    return scaledMoney(total);
  }
  let cancellationKey=null,cancelOpener=null,deletionOnly=false;
  const deleteWarning='This invoice will be fully cancelled and marked as Deleted. Its original Invoice Number will become available for reuse. The original invoice and its audit history will remain in Cancelled Invoices.';
  function cancellationExternal() {const r=state.invoice,w=r?.workflow?.values||{};return Boolean(r?.external_reconciliation_required||r?.external_processing||w.nupco_invoice_number||w.rgr_number||w.nupco_gr_number||w.hospital_portal_status==='UPLOADED'||(w.marketplace_reference&&['SUBMITTED','APPROVED'].includes(w.marketplace_status))||['PAID','PARTIAL'].includes(w.payment_status));}
  function cancellationMode(){return deletionOnly?'delete':$('invoiceCancelForm').querySelector('input[name="cancel_mode"]:checked')?.value||'full';}
  function updateCancellationCopy(){
    const r=state.invoice,mode=cancellationMode(),deleting=mode==='delete';
    $('invoiceCancelTitle').textContent=deletionOnly?'Delete Invoice':'Cancel Invoice';
    $('invoiceCancelWarning').textContent=deletionOnly?'This cancelled invoice will be marked as Deleted. Its original Invoice Number will become available for reuse. The original invoice and its audit history will remain in Cancelled Invoices.':deleting?deleteWarning:(cancellationExternal()?'This invoice has external processing or payment records. Internal cancellation changes effective invoice quantities only. A credit note, portal correction or payment reconciliation must be completed separately; original payments, issued values and physical warehouse movements are retained.':'Cancellation adjusts effective invoice quantities. Original quantities, prices, documents, remarks and warehouse movements are preserved.')+(r.lines.some(l=>l.financial_review)?' Some historical VAT rates require review. Their cancellation values use the preserved issued VAT-inclusive unit price; no VAT rate is assumed.':'');
    $('invoiceCancelConfirm').textContent=deletionOnly?'Delete Invoice':deleting?'Cancel & Delete Invoice':'Confirm Cancellation';
    $('invoiceCancelReasonLabel').innerHTML=(deletionOnly?'Deletion Reason':deleting?'Cancellation / Deletion Reason':'Cancellation Reason')+' <span aria-hidden="true">*</span>';
    $('invoiceCancelReason').placeholder=deletionOnly?'Explain why this cancelled invoice should be marked Deleted…':deleting?'Explain why this invoice must be cancelled and its number released…':'Enter the reason for cancelling this invoice or selected quantities…';
    $('invoiceReconcileLabel').hidden=deletionOnly||!cancellationExternal();
    const blocked=r.deletion_allowed===false?r.deletion_blocked_reason||'Deletion is not available for this invoice.':'';
    $('invoiceDeleteBlocked').textContent=blocked;$('invoiceDeleteBlocked').hidden=!blocked;
    $('invoiceCancelModes').hidden=deletionOnly;$('invoiceCancelTable').hidden=deletionOnly;
    $('invoiceCancelTotals').hidden=deletionOnly||allowed('money_hidden');
  }
  function openCancellation({deleteOnly=false}={}) {
    if(state.busy||!state.invoice||state.invoice.is_deleted||Boolean(state.invoice.fully_cancelled)!==deleteOnly)return;
    const permission=permissions();if(deleteOnly&&(!permission.delete||state.invoice.deletion_allowed===false))return;
    if(!deleteOnly&&!permission.cancel_full&&!permission.cancel_partial)return;
    deletionOnly=deleteOnly;cancelOpener=document.activeElement;cancellationKey=idKey();$('invoiceCancelForm').reset();errorAt('invoiceCancelError','');
    const r=state.invoice,p=permissions();$('invoiceCancelSubtitle').textContent=r.invoice_number+' · '+(r.operation_label||'Requires Review')+' · '+(r.info.facility||'');
    const modes=$('invoiceCancelForm').querySelectorAll('input[name="cancel_mode"]');modes.forEach(n=>{n.disabled=n.value==='delete'?!p.delete||r.deletion_allowed===false:n.value==='full'?!p.cancel_full:!p.cancel_partial;n.checked=n.value===(deleteOnly?'delete':p.cancel_full?'full':'partial');n.closest('label').title=n.value==='delete'&&r.deletion_allowed===false?r.deletion_blocked_reason||'Deletion is not available for this invoice.':'';});
    renderCancellationRows();$('invoiceCancelDialog').showModal();
  }
  function renderCancellationRows() {
    const mode=cancellationMode();updateCancellationCopy();
    if(deletionOnly){$('invoiceCancelTable').replaceChildren();calculateCancellation();return;}
    const table=tableFrom('invoiceCancellationTemplate',state.invoice.lines,(line,key,cell)=>{
      if(key==='item'){const holder=cell.firstElementChild||document.createElement('span'),title=holder.querySelector('[data-invoice-slot="item_name"]')||document.createElement('strong'),sub=holder.querySelector('[data-invoice-slot="item_meta"]')||document.createElement('small');title.textContent=line.name;sub.textContent=line.code+' · Line '+line.line_number;sub.className='iv-item-code';holder.replaceChildren(title,sub);return holder;}
      if(key==='cancel_qty'){const input=cell.querySelector('[data-invoice-slot="cancel_qty"]')||document.createElement('input');input.id='invoiceCancelQty_'+line.id;input.type='text';input.inputMode='numeric';input.pattern='[0-9]+';input.required=true;input.value=mode!=='partial'?quantity(line,'effective_qty'):'0';input.readOnly=mode!=='partial'||BigInt(quantity(line,'effective_qty'))===0n;input.dataset.cancelLine=line.id;input.setAttribute('aria-label','Cancel quantity for '+line.code+' '+line.name);return input;}
      return key==='original_qty'?number(quantity(line,'original_qty')):key==='available_qty'?number(quantity(line,'effective_qty')):key==='remaining_qty'?number(quantity(line,'effective_qty')):'0.00';
    });
    $('invoiceCancelTable').replaceChildren(table);calculateCancellation();document.dispatchEvent(new Event('apex:results-updated'));
  }
  function calculateCancellation() {
    const r=state.invoice;if(!r)return null;const mode=cancellationMode(),reason=$('invoiceCancelReason').value.trim();
    if(deletionOnly){const error=!allowed('delete')?'You do not have permission to delete invoices.':r.deletion_allowed===false?r.deletion_blocked_reason||'Deletion is not available for this invoice.':'';$('invoiceCancelConfirm').disabled=Boolean(error)||!reason||state.busy;errorAt('invoiceCancelError',error);return {mode,lines:[],reason,error,ack:true};}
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
    const error=mode==='delete'&&(!allowed('delete')||r.deletion_allowed===false)?r.deletion_blocked_reason||'Deletion is not available for this invoice.':financialReview?'The historical price information requires review before cancellation.':!valid?'Enter whole quantities from zero to the available quantity.':!lines.length?'Enter a quantity to cancel.':mode==='partial'&&remaining===0n?'Select Full Cancellation to cancel all remaining quantities.':'';
    $('invoiceCancelCurrent').textContent=(r.currency||'')+' '+money(r.effective_value);$('invoiceCancelAmount').textContent=financialReview?'Requires Review':scaledMoney(amount);$('invoiceCancelRemaining').textContent=financialReview?'Requires Review':scaledMoney(current-amount);
    $('invoiceCancelCurrent').closest('.iv-cancel-totals').hidden=moneyHidden;
    const ack=!cancellationExternal()||$('invoiceReconcileConfirm').checked;
    $('invoiceCancelConfirm').disabled=Boolean(error)||!reason||!ack||state.busy;errorAt('invoiceCancelError',error);
    return {mode,lines,reason,error,ack};
  }
  function setView() {
    const changed=root.dataset.invoiceDetailPage!==String(state.detailPage);
    root.classList.toggle('iv-detail-page',state.detailPage);root.dataset.invoiceDetailPage=String(state.detailPage);
    $('invoiceSplit').hidden=!state.detailPage&&wideRegister();$('invoiceFullView').hidden=state.detailPage||!wideRegister();$('invoiceViewSwitch').textContent=wideRegister()?'Split View':'Full View';$('invoiceViewSwitch').setAttribute('aria-pressed',String(wideRegister()));syncCardScroll();updateDetailNavigation();
    if(changed)document.dispatchEvent(new CustomEvent('apex:invoice-detail-mode',{detail:{full:state.detailPage}}));
  }
  function fitPanels() {
    resizeQueued=false;const target=!state.detailPage&&wideRegister()?$('invoiceFullView'):$('invoiceSplit'),top=target.getBoundingClientRect().top;
    root.style.setProperty('--iv-split-height',Math.max(440,Math.floor(window.innerHeight-top-20))+'px');syncCardScroll();
  }
  function scheduleFit() {if(!resizeQueued){resizeQueued=true;requestAnimationFrame(fitPanels);}}
  let amendmentDirty=false;
  function amendmentContext(){return {type:'apex:invoice-amendment-context',invoice_id:String(state.invoice?.id||''),sublist:state.sublist,view_filters:readFilters(query()),visible_ids:state.items.map(row=>String(row.id))};}
  async function openAmendment(control){
    if(state.busy||control.disabled||!state.invoice||!(await clearForNavigation()))return;
    const path=new URL(control.href,location.origin);path.searchParams.set('embedded','1');amendmentDirty=false;
    $('invoiceAmendDialogTitle').textContent='Amend Invoice · '+state.invoice.invoice_number;$('invoiceAmendFrame').src=path.pathname+path.search;$('invoiceAmendDialog').showModal();
  }
  async function closeAmendment(){if(amendmentDirty&&!(await window.erpDiscard('Close without confirming this invoice amendment?')))return;$('invoiceAmendDialog').close();$('invoiceAmendFrame').src='about:blank';amendmentDirty=false;$('invoiceOpenAmendment')?.focus({preventScroll:true});}
  $('invoiceAmendDialogClose').addEventListener('click',closeAmendment);$('invoiceAmendDialog').addEventListener('cancel',event=>{event.preventDefault();closeAmendment();});
  $('invoiceAmendFrame').addEventListener('load',()=>{if($('invoiceAmendDialog').open)$('invoiceAmendFrame').contentWindow.postMessage(amendmentContext(),location.origin);});
  window.addEventListener('message',event=>{
    if(event.origin!==location.origin||event.source!==$('invoiceAmendFrame').contentWindow||!$('invoiceAmendDialog').open||String(event.data?.invoice_id)!==String(state.invoice?.id))return;
    if(event.data.type==='apex:invoice-amendment-ready'){$('invoiceAmendFrame').contentWindow.postMessage(amendmentContext(),location.origin);return;}
    if(event.data.type==='apex:invoice-amendment-dirty'){amendmentDirty=event.data.dirty===true;return;}
    if(event.data.type!=='apex:invoice-amended')return;const result=event.data.result;
    if(!result?.invoice||String(result.invoice.id)!==String(state.invoice.id)||!result.listing){errorAt('invoicePageError','The amendment was saved, but its updated preview could not be loaded. Select the invoice again.');return;}
    const left=$('invoiceRecords').scrollTop,right=$('invoiceDetail').scrollTop,x=window.scrollX,y=window.scrollY;
    clearDetailSections();state.invoice=result.invoice;state.dirty=state.remarkDirty=state.reviewDirty=state.workflowEditing=false;renderDetail();applyListingResults(result);state.outsideView=result.listing.matches===false;if(state.outsideView)showOutsideViewNote();
    $('invoiceRecords').scrollTop=left;$('invoiceDetail').scrollTop=right;window.scrollTo(x,y);amendmentDirty=false;$('invoiceAmendDialog').close();$('invoiceAmendFrame').src='about:blank';syncLocation();compactSaved(true);toast('Invoice amendment saved.');
  });
  if(initial.has('facility')&&!initial.has('facility_name'))initial.set('facility_name',initial.get('facility'));
  for(const field of filters.elements){if(field.name&&!field.hasAttribute("data-label")&&initial.has(field.name))field.value=initial.get(field.name);}
  fillFilter($('invoiceWorkflowFilter'), config.main_stage_options || [], 'All');
  filters.elements.sort.querySelector('option[value="pending"]').value='oldest_pending';
  if(initial.get('sort')==='pending')initial.set('sort','oldest_pending');
  $('invoiceExport').hidden=!allowed('export');
  $('invoiceExport').addEventListener('click',event=>{
    if(!allowed('export'))return;
    const filtered=new URL(config.urls.export,location.origin),full=new URL(config.urls.export,location.origin);
    if(!exportedFilters||state.listLoading||state.viewLoading||exportedFilters.get('sublist')!==state.sublist||exportedFilters.get('queue')!==String(state.queue)){
      errorAt('invoicePageError','Wait for the invoice list or apply Search again before exporting.');return;
    }
    const selected=new URLSearchParams(exportedFilters);
    for(const key of ['page','per_page','view','selected'])selected.delete(key);
    selected.set('scope','filtered');
    filtered.search=selected.toString();
    full.search=new URLSearchParams({scope:'full',sublist:state.sublist,sort:selected.get('sort')||'newest'}).toString();
    window.erpCsvDownload.choose({filtered:filtered.href,full:full.href,trigger:event.currentTarget,
      datasets:{register:'Invoice register',lines:'Invoice lines',cancellations:'Cancellation history',
                remarks:'Remarks',history:'Status history',payments:'Payments'},
      filteredDescription:'All matching invoices across every page of this list.',
      fullDescription:state.sublist==='cancelled'?'All cancelled and deleted invoices you can access.':
        state.sublist==='all'?'All active invoices you can access.':'All active invoices you can access in this operation.'});
  });
  renderNavigation();
  for(const field of filters.elements){if(field.name&&!field.hasAttribute("data-label")&&initial.has(field.name))field.value=initial.get(field.name);}
  filters.addEventListener('submit',async event=>{event.preventDefault();if(!(await clearForNavigation()))return;commitFilters();state.page=1;emptyDetail();loadList();});
  compactRegister();
  window.ApexEnter.bind($('invoiceSearch'),()=>filters.requestSubmit());
  $('invoiceDetail').addEventListener('toggle',event=>{
    const section=event.target.dataset.invoiceSecondary;
    if(section&&event.target.open)void loadDetailSection(section);
  },true);
  invoiceEvent('click',async event=>{
    const registerReturn=event.target.closest('[data-invoice-return-register]');
    if(registerReturn&&event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){event.preventDefault();event.stopPropagation();void returnToRegister();return;}
    const fullDetail=event.target.closest('[data-invoice-full-detail]');
    if(fullDetail&&event.button===0){
      if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey){rememberDetailReturn();return;}
      event.preventDefault();event.stopPropagation();openFullDetail();return;
    }
    const amend=event.target.closest('#invoiceOpenAmendment');if(amend&&amend.tagName==='A'&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey){event.preventDefault();event.stopPropagation();openAmendment(amend);return;}
    if(event.target.closest('#invoiceEditStatus')){event.preventDefault();event.stopPropagation();beginStatusEdit();return;}
    if(event.target.closest('#invoiceCancelStatus')){event.preventDefault();cancelStatusEdit();return;}
    const confirmApproval=event.target.closest('[data-confirm-reference-approval]');
    if(confirmApproval){event.preventDefault();if(!confirmApproval.disabled&&isEditable()){const stage=referenceStages(state.invoice).find(item=>item.key===confirmApproval.dataset.confirmReferenceApproval);if(stage){manualStatusDraft.set(stage.status_key,'APPROVED');state.dirty=true;syncReferenceDraft();markDirty();correctionVisibility();}}return;}
    const removeReference=event.target.closest('[data-remove-reference]');
    if(removeReference){event.preventDefault();if(!removeReference.disabled&&isEditable()){const stage=referenceStages(state.invoice).find(item=>item.key===removeReference.dataset.removeReference);if(stage)clearReference(stage);}return;}
    const internal=event.target.closest('[data-iv-sublist]');
    if(internal&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey&&event.button===0){
      event.preventDefault();event.stopPropagation();
      const key=internal.dataset.ivSublist,id=null;
      if(key)void switchView(key,{selected:id});return;
    }
    const toggle=event.target.closest('[data-iv-toggle]');if(toggle){const open=toggle.getAttribute('aria-expanded')!=='true';toggle.setAttribute('aria-expanded',String(open));$(toggle.dataset.ivToggle).hidden=!open;scheduleFit();rememberView(false);if(open){if(toggle.dataset.ivToggle==='invoiceSummaryPanel')void loadOpenPanels();}else if(toggle.dataset.ivToggle==='invoiceSummaryPanel'){++state.summaryRequest;summaryController?.abort();}else if(toggle.dataset.ivToggle==='invoiceFiltersPanel'){menus.close();}return;}
    const secondaryRetry=event.target.closest('[data-iv-secondary-retry]');if(secondaryRetry){const kind=secondaryRetry.dataset.ivSecondaryRetry;if(kind==='summary')void loadSummary({force:true});else void loadDetailSection(kind.replace('_more',''),{more:kind.endsWith('_more')});return;}
    if(event.target.closest('[data-invoice-history-more]')){void loadDetailSection('history',{more:true});return;}
    const record=event.target.closest('[data-invoice-id]');if(record){selectInvoice(record.dataset.invoiceId);return;}
    const fullRecord=event.target.closest('[data-invoice-full-id]');if(fullRecord){if(!(await clearForNavigation()))return;setWide(false);setView();selectInvoice(fullRecord.dataset.invoiceFullId,{ask:false});return;}
    const page=event.target.closest('[data-iv-page]');if(page&&!page.disabled){if(!(await clearForNavigation()))return;state.page=Number(page.dataset.ivPage);emptyDetail();loadList();return;}
    const queue=event.target.closest('[data-iv-queue]');if(queue){if(!(await clearForNavigation()))return;state.queue=queue.dataset.ivQueue;state.page=1;emptyDetail();loadList();return;}
    const receipt=event.target.closest('[data-iv-gr]');if(receipt){saveGR(receipt.dataset.ivGr);return;}
    const remove=event.target.closest('[data-remove-card-field]');if(remove){const i=Number(remove.dataset.removeCardField);state.cardDraft.fields.splice(i,1);state.cardDraft.column_widths.splice(i,1);renderCardEditor();return;}
    if(event.target.closest('[data-iv-retry]')){loadList({initialLoad:true});return;}
    if(event.target.closest('[data-iv-detail-retry]')){selectInvoice(state.selected,{ask:false});return;}
    const pdf=event.target.closest('[data-invoice-pdf]');if(pdf){event.preventDefault();void downloadInvoicePdf(pdf);return;}
    if(event.target.closest('#invoiceOpenCancellation')){openCancellation();return;}
    if(event.target.closest('#invoiceOpenDeletion')){openCancellation({deleteOnly:true});return;}
    if(event.target.closest('#invoiceAddRemark')){openRemarkDialog();return;}
    const remarkEdit=event.target.closest('[data-edit-remark-id]');if(remarkEdit){openRemarkDialog(remarkEdit.dataset.editRemarkId);return;}
    if(event.target.id==='invoiceRefreshRemarks'){void refreshRemarks();return;}
    const remarkRemoval=event.target.closest('[data-remove-remark-id]');if(remarkRemoval){openRemarkRemoval(remarkRemoval.dataset.removeRemarkId);return;}
    const link=event.target.closest('a');if(link&&(state.busy||hasDraft())){event.preventDefault();if(await clearForNavigation())location.assign(link.href);}
  });
  invoiceEvent('input',event=>{
    if(event.target.matches('[data-workflow-field],#invoiceWorkflowReason')){
      const node=event.target,key=node.dataset.workflowField;
      if(node.dataset.referenceStatus==='true')manualStatusDraft.set(key,node.value);
      const stage=referenceStages(state.invoice).find(item=>item.reference_key===key);
      if(stage)manualStatusDraft.delete(stage.status_key);
      if(key==='payment_status'&&node.value==='PENDING'&&!state.invoice?.workflow?.payment_protected){const paymentDate=$('invoiceField_payment_date');if(paymentDate)paymentDate.value=workflowBaseline.get('payment_date')||'';}
      if(stage&&!node.value.trim())clearReference(stage);
      else if(key==='asn_number'&&$('invoiceASNLink')&&node.value!==String(state.invoice?.workflow?.values?.asn_number||''))$('invoiceASNLink').value='';
      state.dirty=true;syncReferenceDraft();markDirty();correctionVisibility();
    }
    if(event.target.id==='invoiceNewRemark'){state.remarkDirty=Boolean(event.target.value);markDirty();}
    if(event.target.closest('#invoiceReviewForm')){state.reviewDirty=true;markDirty();}
    if(event.target.matches('[data-card-width]'))state.cardDraft.column_widths[Number(event.target.dataset.cardWidth)]=Number(event.target.value);
  });
  invoiceEvent('change',event=>{
    const el=event.target;
    if(el.matches('[data-workflow-field]')){if(el.dataset.referenceStatus==='true')manualStatusDraft.set(el.dataset.workflowField,el.value);state.dirty=true;markDirty();}
    if(el.closest('#invoiceReviewForm')){state.reviewDirty=true;markDirty();}
    if(el.matches('[data-invoice-gr-id]'))saveGR(el.value,el.dataset.invoiceGrId,el);
    if(el.matches('[data-card-choice]')){state.cardDraft.fields[Number(el.dataset.cardChoice)]=el.value;renderCardEditor();}
    if(el.id==='invoiceShowReference')state.cardDraft.show_reference=el.checked;
    if(el.id==='invoiceMarketplaceLink'){
      const linked=(state.invoice.workflow.marketplace_submissions||[]).find(s=>String(s.id)===el.value);
      if(linked){const target=$('invoiceField_marketplace_reference');if(target)target.value=linked.external_reference||linked.marketplace_reference||'';manualStatusDraft.delete('marketplace_status');}
    }
    if(el.dataset.workflowField==='final_submission_id'){
      const linked=(state.invoice.workflow.final_submissions||[]).find(s=>String(s.id)===el.value);
      if(linked&&$('invoiceField_nupco_invoice_number')){$('invoiceField_nupco_invoice_number').value=linked.external_reference||linked.nupco_invoice_number||'';manualStatusDraft.delete('nupco_invoice_status');}
    }
    if(el.id==='invoiceASNLink'){
      const asn=(state.invoice.workflow.asn_options||[]).find(s=>String(s.id)===el.value);
      if(asn){if($('invoiceField_asn_number'))$('invoiceField_asn_number').value=asn.asn_number||asn.number||asn.reference;if($('invoiceField_asn_delivery_date'))$('invoiceField_asn_delivery_date').value=date(asn.delivery_date);manualStatusDraft.delete('asn_status');}
    }
    if(el.matches('[data-workflow-field]')){syncReferenceDraft();correctionVisibility();}
  });
  invoiceEvent('keydown',async event=>{
    if(event.key==='Enter'&&event.target.matches('[data-iv-page-size]')){
      event.preventDefault();const n=Number(event.target.value);if(!event.target.reportValidity()||!Number.isInteger(n)||n<1||n>500)return;if(!(await clearForNavigation()))return;state.perPage=n;state.page=1;emptyDetail();loadList();
    }
  });
  $('invoiceViewSwitch').addEventListener('click',()=>{if(state.busy||state.viewLoading)return;setWide(!wideRegister());setView();syncLocation();scheduleFit();rememberView();if(wideRegister()){$('invoiceFullTable').innerHTML=skeleton();void loadList();}else renderFull();});
  $('invoiceClearFilters').addEventListener('click',async ()=>{
    if(!(await clearForNavigation()))return;
    filters.reset();state.actionRequired='';
    const actionField=filters.elements.namedItem('action_required');if(actionField)actionField.value='';commitFilters();
    state.queue='all';state.page=1;emptyDetail();
    document.dispatchEvent(new Event('apex:action-filter-changed'));loadList();
  });
  $('invoiceAddField').addEventListener('click',()=>{const p=state.cardDraft;if(!p||p.fields.length>=Math.min(10,Number(p.max_fields)||10))return;const next=p.fields_available.find(f=>!p.fields.includes(f.id));if(next){p.fields.push(next.id);p.column_widths.push(100);renderCardEditor();}});
  $('invoiceCardPreferences').addEventListener('submit',async event=>{
    event.preventDefault();const p=state.cardDraft,message=$('invoiceCardMessage');if(!p||!event.target.reportValidity())return;
    if(p.fields.length<1||p.fields.length>Math.min(10,Number(p.max_fields)||10)||new Set(p.fields).size!==p.fields.length||p.column_widths.some(n=>!Number.isInteger(n)||n<30||n>360)){message.textContent='Choose up to 10 unique fields and whole-number widths from 30 to 360 pixels.';message.className='is-error';return;}
    state.cardsSaving=true;$('invoiceSaveCards').disabled=true;message.textContent='Saving…';
    try{const result=await request(config.urls.preferences+'?sublist='+encodeURIComponent(state.sublist),{method:'POST',body:JSON.stringify({fields:p.fields,column_widths:p.column_widths,show_reference:p.show_reference,version:state.preferences.version})});state.preferences=normalizePrefs(result.configuration||result.preferences||result.result||result);state.cardDraft=structuredClone(state.preferences);state.offset=0;renderCardEditor();message.textContent='Your card preferences have been saved.';message.className='';await loadList();}
    catch(error){message.textContent=error.message;message.className='is-error';}finally{state.cardsSaving=false;$('invoiceSaveCards').disabled=false;}
  });
  $('invoiceDetail').addEventListener('submit',async event=>{
    const form=event.target;event.preventDefault();event.stopPropagation();if(state.busy||!state.invoice)return;
    if(form.id==='invoiceWorkflowForm'){
      if(!form.reportValidity())return;
      const values=collectWorkflowChanges();
      await saveStatus(values);
    }else if(form.id==='invoiceReviewForm'){
      if(!form.reportValidity())return;const data=Object.fromEntries(new FormData(form));
      const reason=String(data.reason||'').trim(),payload={expected_version:state.invoice.version,reason};
      if(!reason){errorAt('invoicePageError','Enter the review reason before saving.');$('invoiceReviewReason').focus();return;}
      for(const key of ['operation_type','invoice_date','currency']){
        const normalize=value=>key==='currency'?String(value||'').trim().toUpperCase():String(value||'').trim();
        const value=normalize(data[key]);if(!value||value===normalize(reviewBaseline.get(key)))continue;
        if(key==='invoice_date'&&!canonicalDate(value)){errorAt('invoicePageError','Choose a valid Invoice Date.');$('invoiceReviewDate').focus();return;}
        payload[key]=value;
      }
      const lines=state.invoice.lines.filter(line=>line.financial_review&&String(data['vat_'+line.id]||'').trim()!==''&&data['vat_'+line.id]!==reviewBaseline.get('vat_'+line.id)).map(line=>({invoice_line_id:String(line.id),vat_rate:String(data['vat_'+line.id]).trim()}));
      if(lines.length)payload.lines=lines;
      if(Object.keys(payload).length===2){errorAt('invoicePageError','Change the invoice information you have verified before saving.');return;}
      try{await mutate('review_template',payload,{keepWorkflow:false,keepReview:false});}
      catch(error){errorAt('invoicePageError',error.message);}
    }
  });
  let remarkOpener=null,removalOpener=null,removeRemarkId=null,editRemarkId=null,editRemarkVersion=null;
  function openRemarkDialog(id=null) {
    if(state.busy||!state.invoice||state.invoice.is_deleted||!allowed('remarks'))return;
    const row=id?state.invoice.remarks.find(entry=>String(entry.id)===String(id)):null;
    if(id&&!row?.can_edit)return;
    editRemarkId=row?String(row.id):null;editRemarkVersion=row?.edit_version||null;
    remarkOpener=document.activeElement;$('invoiceRemarkReference').textContent=state.invoice.invoice_number;
    $('invoiceRemarkForm').reset();$('invoiceRemarkTitle').textContent=row?'Edit Invoice Remark':'Add Invoice Remarks';
    $('invoiceSaveRemark').textContent=row?'Save Changes':'Save Remarks';$('invoiceNewRemark').value=row?.text||'';
    errorAt('invoiceRemarkError','');state.remarkDirty=false;markDirty();
    $('invoiceRemarkDialog').showModal();$('invoiceNewRemark').focus();
  }
  function applyRemarks(result) {
    if(!state.invoice||String(result.invoice_id)!==String(state.invoice.id))return;
    const right=$('invoiceDetail').scrollTop,left=$('invoiceRecords').scrollTop;
    state.invoice.remarks=result.remarks||[];replaceStatusPart('invoiceRemarks',remarksHTML(state.invoice));
    const row=state.items.find(item=>String(item.id)===String(result.invoice_id));
    if(row)row.remarks=result.remarks_text||'';
    const card=$('invoiceCard_'+result.invoice_id)?.querySelector('[data-card-field="remarks"]');
    if(card){card.textContent=result.remarks_text||'—';card.title=result.remarks_text||'';}
    const cell=$('invoiceFullTable').querySelector('tr[data-record-id="'+result.invoice_id+'"] [data-layout-column="remarks"]');
    if(cell){cell.textContent=result.remarks_text||'—';cell.title=result.remarks_text||'';}
    detailSections.delete('history');state.invoice.history_deferred=true;
    $('invoiceDetail').scrollTop=right;$('invoiceRecords').scrollTop=left;
  }
  function watchRemarks(){
    remarkWatchController?.abort();
    if(!state.invoice||!window.ApexBrowserCache?.read)return;
    const id=String(state.invoice.id),controller=new AbortController();remarkWatchController=controller;
    window.ApexBrowserCache.read(apiUrl('remarks_read_template',id),{credentials:'same-origin',signal:controller.signal,watch:true,
      onUpdated:result=>{if(!controller.signal.aborted&&String(state.selected)===id&&!state.busy)applyRemarks(result);}}).catch(()=>{});
  }
  async function refreshRemarks() {
    if(!state.invoice||state.busy)return;
    const id=String(state.invoice.id),button=$('invoiceRefreshRemarks');if(button)button.disabled=true;
    try{const result=await request(apiUrl('remarks_read_template',id));if(String(state.selected)===id)applyRemarks(result);}
    catch(error){toast(error.message);}finally{if(button?.isConnected)button.disabled=false;}
  }
  async function mutateRemark(name,payload,{id=null,closeRemoval=false}={}) {
    if(state.busy||!state.invoice)return;state.busy=true;markDirty();
    const invoiceId=String(state.invoice.id),buttons=[...document.querySelectorAll('#invoiceRemarkForm button,#invoiceRemoveRemarkForm button')];
    const previous=buttons.map(button=>button.disabled);buttons.forEach(button=>button.disabled=true);
    try{
      const result=await request(apiUrl(name,invoiceId,id?{remark_id:id}:{}),{method:'POST',body:JSON.stringify(payload)});
      if(String(state.selected)===invoiceId)applyRemarks(result);
      if(closeRemoval)$('invoiceRemoveRemarkDialog').close();else $('invoiceRemarkDialog').close();
      state.remarkDirty=false;toast(result.message||'Remarks saved.');
      window.ApexBrowserCache?.invalidate?.('invoices.remarks');
      document.dispatchEvent(new CustomEvent('apex:business-record-updated',{detail:{dataset:'invoices.remarks',invoice_id:invoiceId,record:result}}));
    }finally{state.busy=false;markDirty();buttons.forEach((button,index)=>{if(button.isConnected)button.disabled=previous[index];});}
  }
  function openRemarkRemoval(id) {
    if(state.busy||!state.invoice||state.invoice.is_deleted)return;
    const remark=state.invoice.remarks.find(entry=>String(entry.id)===String(id));if(!remark?.can_remove)return;
    removeRemarkId=String(remark.id);removalOpener=document.activeElement;
    $('invoiceRemoveRemarkReference').textContent=state.invoice.invoice_number;
    errorAt('invoiceRemoveRemarkError','');$('invoiceRemoveRemarkDialog').showModal();
  }
  $('invoiceNewRemark').addEventListener('input',()=>{state.remarkDirty=true;markDirty();});
  $('invoiceRemarkForm').addEventListener('submit',async event=>{
    event.preventDefault();event.stopPropagation();if(state.busy||!state.invoice)return;
    const text=$('invoiceNewRemark').value.trim();errorAt('invoiceRemarkError','');
    if(!text){errorAt('invoiceRemarkError','Enter a meaningful remark before saving.');$('invoiceNewRemark').focus();return;}
    try{await mutateRemark(editRemarkId?'remark_edit_template':'remarks_template',
      editRemarkId?{text,expected_version:editRemarkVersion}:{text},{id:editRemarkId});}
    catch(error){errorAt('invoiceRemarkError',error.message);}
  });
  $('invoiceRemoveRemarkForm').addEventListener('submit',async event=>{
    event.preventDefault();event.stopPropagation();if(state.busy||!removeRemarkId||!state.invoice)return;
    errorAt('invoiceRemoveRemarkError','');
    try{await mutateRemark('remark_remove_template',{}, {id:removeRemarkId,closeRemoval:true});}
    catch(error){errorAt('invoiceRemoveRemarkError',error.message);}
  });
  for(const [id,attribute] of [['invoiceRemarkDialog','data-iv-remark-close'],['invoiceRemoveRemarkDialog','data-iv-remark-remove-close']]){
    const dialog=$(id);dialog.querySelectorAll('['+attribute+']').forEach(button=>button.addEventListener('click',()=>{if(!state.busy)dialog.close();}));
    dialog.addEventListener('cancel',event=>{if(state.busy)event.preventDefault();});
  }
  $('invoiceRemarkDialog').addEventListener('close',()=>{
    $('invoiceRemarkForm').reset();editRemarkId=editRemarkVersion=null;state.remarkDirty=false;markDirty();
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
    const payload={reason:draft.reason,idempotency_key:cancellationKey,expected_version:state.invoice.version};
    if(!deletionOnly)Object.assign(payload,{mode:draft.mode.toUpperCase(),lines:draft.lines,acknowledge_reconciliation:!cancellationExternal()||$('invoiceReconcileConfirm').checked,reconciliation_reason:cancellationExternal()?draft.reason:''});
    try{await mutate(deletionOnly?'delete_template':'cancellations_template',payload,{closeCancel:true,keepWorkflow:false,keepReview:false});}
    catch(error){errorAt('invoiceCancelError',error.message);$('invoiceCancelConfirm').disabled=false;}
  });
  window.addEventListener('beforeunload',event=>{if(!window.ApexTabs&&(state.busy||hasDraft())){event.preventDefault();event.returnValue='';}});
  window.addEventListener('popstate',()=>{
    const [start,end]=String(config.urls.full_detail_template).split('{id}'),path=location.pathname;
    const id=path.startsWith(start)&&path.endsWith(end)?path.slice(start.length,path.length-end.length):'';
    if(/^\d+$/.test(id)){
      if(state.busy){syncLocation();return;}
      state.detailPage=true;detailPushedHere=true;setView();fitPanels();
      if(String(state.invoice?.id)!==id)void selectInvoice(id);
      return;
    }
    if(state.detailPage){if(state.busy){syncLocation();return;}void returnToRegister({fromHistory:true});}
  });
  window.addEventListener('resize',scheduleFit);
  document.addEventListener('apex:layout-sections-changed',scheduleFit);
  document.addEventListener('apex:invoice-imported',async event=>{
    const result=event.detail||{};
    try{
      invalidateSummary({refresh:false});menus.close();
      if(state.detailPage){state.registerNeedsRefresh=true;if(!hasDraft()&&state.selected)await selectInvoice(state.selected,{ask:false});toast(result.message||'Invoice import completed.');return;}
      await loadList({reconcileSelected:true});
      if(!hasDraft()&&state.selected)await selectInvoice(state.selected,{ask:false});
      toast(result.message||'Invoice import completed.');
    }catch(error){errorAt('invoicePageError','Import completed, but the register could not refresh: '+error.message);}
  });
  new ResizeObserver(scheduleFit).observe($('invoiceRecords'));
  document.addEventListener('apex:authorization-changed',()=>{menus.close();invalidateSummary();});
  document.fonts?.ready.then(scheduleFit);
  window.addEventListener('pagehide',()=>{++state.listRequest;++state.detailRequest;++state.summaryRequest;listController?.abort();detailController?.abort();summaryController?.abort();menus.close();clearDetailSections();clearTimeout(viewSaveTimer);void flushViewPreferences();});
  async function initialize() {
    const serial=++state.viewRequest,key=state.sublist;state.viewLoading=true;root.inert=true;root.setAttribute('aria-busy','true');
    try{
    if(state.detailPage){
      const effective={filters:{},page:Number(initial.get('page'))||1,per_page:Number(initial.get('per_page'))||10,
        queue:initial.get('queue')||'all',full:state.full,open_panels:[]};
      readInitial(effective.filters);
      applyViewSettings(effective);renderNavigation();setView();if(!mobileDocument())await selectInvoice(state.selected,{ask:false});return;
    }
    const settings=await readViewPreferences(key);if(serial!==state.viewRequest||key!==state.sublist)return;
    const effective={...settings,filters:{...(settings.filters||{})}};
    // Explicit invoice links must remain useful even when a saved search would
    // otherwise hide that record; they never select another invoice.
    if(state.selected){effective.filters={};effective.page=1;effective.queue='all';}
    readInitial(effective.filters);
    if(initial.has('page'))effective.page=Number(initial.get('page'));
    if(initial.has('per_page'))effective.per_page=Number(initial.get('per_page'));
    if(initial.has('queue'))effective.queue=initial.get('queue');
    if(!smallScreen()&&initial.has('view'))effective.full=initial.get('view')==='full';else if(!smallScreen()&&config.full_view)effective.full=true;
    applyViewSettings(effective);renderNavigation();setView();await loadList({initialLoad:true});
    }finally{if(serial===state.viewRequest){state.viewLoading=false;root.inert=false;root.setAttribute('aria-busy','false');}}
  }
  const initialView=window.ApexModuleLoading?.begin({key:'invoicing-initial',essential:true,label:'Invoicing',
    retry:window.APEX_MODULE_LOADING_CONFIG?.method==='GET' ? ()=>location.reload() : null});
  setView();
  void initialize().then(()=>initialView?.done(),error=>initialView?.fail(error));
})();
