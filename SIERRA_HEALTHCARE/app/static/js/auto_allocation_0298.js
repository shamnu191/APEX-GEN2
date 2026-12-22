/* 0304 Healthcare Auto Allocation. All allocation, persistence and booking authority is server-side. */
(() => {
  'use strict';
  const root = document.getElementById('aa298Workspace');
  const configNode = document.getElementById('aa298Config');
  if (!root || !configNode || root.dataset.initialized) return;
  root.dataset.initialized = 'true';
  if (document.body.dataset.workspace === 'life') return;
  const C = JSON.parse(configNode.textContent);
  const base = String(C.api_base || '').replace(/\/$/, '');
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const sid = v => String(v ?? '');
  const idAttr = v => sid(v).replace(/[^A-Za-z0-9_-]/g, '_');
  const clone = v => JSON.parse(JSON.stringify(v));
  const num = v => { if (v === null || v === undefined || v === '') return '—'; try { return BigInt(v).toLocaleString('en-US'); } catch (_) { const n=Number(v); return Number.isFinite(n)?n.toLocaleString('en-US',{maximumFractionDigits:2}):'—'; } };
  const positive = v => { try { return BigInt(v || 0)>0n; } catch (_) { return Number(v)>0; } };
  const pct = v => Number.isFinite(Number(v)) ? Number(v).toLocaleString('en-US',{maximumFractionDigits:1})+'%' : '—';
  const coverageCell = r => { const value=positive(r.allocated_qty)&&positive(r.open_qty)?Math.max(0,Number(r.coverage_percent)||0):0;return `<span class="aa-coverage" title="Current allocated qty / operational open qty">${value.toLocaleString('en-US',{maximumFractionDigits:2})}%<span class="aa-mini-track" aria-hidden="true"><i style="width:${Math.min(100,value)}%"></i></span></span>`; };
  const date = v => { const m=/^(\d{4})-(\d{2})-(\d{2})/.exec(String(v || '')); return m?`${m[3]} ${['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][Number(m[2])-1]} ${m[1]}`:'—'; };
  const dateTime = v => { if(!v)return '—';const d=new Date(v);return Number.isNaN(d.getTime())?esc(v):d.toLocaleString('en-GB',{timeZone:'Asia/Riyadh',dateStyle:'medium',timeStyle:'short'}); };
  const futureDate = () => { const d=new Date(String(C.business_date)+'T12:00:00Z'); if(Number.isNaN(d.getTime()))return '';d.setUTCDate(d.getUTCDate()+1);return d.toISOString().slice(0,10); };
  const paths={layers:'m3 8 9-5 9 5-9 5-9-5Zm0 5 9 5 9-5M3 18l9 5 9-5',file:'M14 3H5v18h14V8l-5-5Zm0 0v5h5M8 13h8M8 17h6',right:'m9 6 6 6-6 6',left:'m15 6-6 6 6 6',up:'m6 14 6-6 6 6',down:'m6 9 6 6 6-6',check:'m5 12 4 4 10-10',close:'m6 6 12 12M6 18 18 6',download:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7',refresh:'M20 8a8 8 0 0 0-14-3L3 8m0-5v5h5M4 16a8 8 0 0 0 14 3l3-3m0 5v-5h-5',save:'M4 3h13l4 4v14H3V3h1ZM7 3v7h9V3M7 21v-7h10v7',calendar:'M3 5h18v16H3V5ZM7 3v4M17 3v4M3 10h18M7 14h3M14 14h3M7 17h3',spark:'m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3ZM20 2v4M18 4h4',grip:'M9 5h.01M15 5h.01M9 12h.01M15 12h.01M9 19h.01M15 19h.01',info:'M12 11v6M12 7h.01',search:'m16 16 5 5'};
  const icon = (name, size='') => `<svg class="aa-icon ${size?'aa-icon-'+size:''}" viewBox="0 0 24 24" aria-hidden="true">${name==='info'?'<circle cx="12" cy="12" r="9"/>':name==='search'?'<circle cx="10.5" cy="10.5" r="6.5"/>':''}<path d="${paths[name]||paths.file}"/></svg>`;
  const query = object => { const p=new URLSearchParams();Object.entries(object).forEach(([k,v])=>{if(v!==undefined&&v!==null&&v!=='')p.set(k,String(v));});return p.toString(); };
  const initialQuery = new URLSearchParams(location.search);
  const initialPlan = initialQuery.get('plan') || C.initial_plan_id;
  const filters = () => ({date_from:'',date_to:'',include_overdue:true,area_ids:null,facility_ids:null,tender_type_ids:null,item_type_ids:null,item_ids:null,excluded_filters:{},po_search:''});
  const S = {view:initialQuery.get('view')==='saved'||C.initial_view==='saved'||initialPlan?'saved':'new',step:1,method:null,
    options:{areas:[],facilities:[],tender_types:[],item_types:[],items:[]},filters:filters(),filterDraft:filters(),selectedItems:null,selectedItemsDraft:null,selectedPOs:[],
    demand:null,demandCommitted:false,demandCurrent:false,demandUpdated:null,demandPage:1,demandSize:10,poQuery:'',itemSearch:'',itemShown:18,
    rules:{min_shelf_life:40,coverage_percent:60,distribution_percent:40,small_line_threshold:50},itemLimits:{},areaPriority:[],stockScope:null,
    draft:null,saved:null,plans:[],plansPagination:null,plansPage:1,plansSize:10,plansQuery:'',activePlan:initialPlan&&/^\d+$/.test(sid(initialPlan))?sid(initialPlan):null,
    reviewPage:1,reviewSize:10,reviewQuery:'',reviewItem:'',reviewAllocated:false,reviewSort:'schedule:asc',savedPage:1,savedSize:10,savedQuery:'',savedItem:'',savedSort:'schedule:asc',
    dirty:false,excluded:[],selectedRows:new Set(),expanded:new Set(),batchCache:new Map(),poExpanded:new Set(),poCache:new Map(),
    removed:null,removedPage:1,removedSize:10,removedOpen:false,modal:null,origin:null,mutation:false,loading:new Set(),loadingCounts:new Map(),rowErrors:new Map(),confirmKeys:new Map(),
    requestTickets:new Map(),requestControllers:new Map(),optionSearch:{},optionDraft:{},resultDraft:{},plansDraft:'',itemDraft:'',dragArea:null};
  const hasDraftFilters = () => JSON.stringify(S.filterDraft)!==JSON.stringify(S.filters)||JSON.stringify(S.selectedItemsDraft)!==JSON.stringify(S.selectedItems);
  const canUseDemand = () => S.demandCommitted&&S.demandCurrent&&!hasDraftFilters()&&!S.loading.has('demand');
  const edit = () => C.can_edit === true;
  const current = () => S.view==='saved'?S.saved:S.draft;
  const plan = () => current()?.plan || null;
  const rows = () => current()?.rows || [];
  const line = id => rows().find(r=>sid(r.id)===sid(id));
  const canEditRow = r => edit() && r?.can_edit !== false && r?.state === 'PENDING' && (S.view!=='saved'||positive(r.allocated_qty));
  const canSave = () => edit() && !S.dirty && !plan()?.requires_recalculation && positive(plan()?.pending_count);
  const disabled = value => value?' disabled':'';
  const checked = value => value?' checked':'';
  const inlineLoading = text => window.ApexModuleLoading?.localCard().outerHTML || `<div class="aa-inline-loading"><span class="aa-spinner" aria-hidden="true"></span>${esc(text)}</div>`;

  function notify(message, tone='error') { const n=$('aa298Message');n.textContent=message||'';n.dataset.tone=tone;n.hidden=!message; }
  function toast(title,message='',href='') {
    const n=document.createElement('div');n.className='aa-toast';n.innerHTML=`${icon('check')}<div class="aa-grow"><strong>${esc(title)}</strong>${message?`<p>${esc(message)}</p>`:''}${href?`<a class="aa-text-button" href="${esc(href)}">Open booking destination ${icon('right','small')}</a>`:''}</div><button type="button" class="aa-icon-button" id="aa298ToastDismiss" aria-label="Dismiss notification">${icon('close','small')}</button>`;
    $('aa298Toasts').replaceChildren(n);n.querySelector('button').addEventListener('click',()=>n.remove());let timer;const start=()=>{timer=setTimeout(()=>n.remove(),9000);};n.addEventListener('mouseenter',()=>clearTimeout(timer));n.addEventListener('mouseleave',start);n.addEventListener('focusin',()=>clearTimeout(timer));n.addEventListener('focusout',start);start();
  }
  function loading(key, value, label='Loading allocation data…') {const count=Math.max(0,(S.loadingCounts.get(key)||0)+(value?1:-1));if(count){S.loadingCounts.set(key,count);S.loading.add(key);}else{S.loadingCounts.delete(key);S.loading.delete(key);}$('aa298Loading').hidden=!S.loading.size;$('aa298LoadingText').textContent=label;$('aa298View').setAttribute('aria-busy',String(S.loading.size>0));const next=$('aa298ToRules');if(next)next.disabled=!S.selectedPOs.length||!canUseDemand()||S.mutation;const upload=$('aa298UploadFile');if(upload)upload.disabled=!edit()||S.loading.has('upload')||S.mutation; }
  async function api(path,{method='GET',data,file,readKey,blob=false,timeout=60000,cacheRead=false,onCached,onUpdated,watch=false}={}) {
    if(!base)throw new Error('Auto Allocation is unavailable. Refresh the page or contact Healthcare Admin.');
    const controller=new AbortController();let ticket;
    if(readKey){S.requestControllers.get(readKey)?.abort();ticket=(S.requestTickets.get(readKey)||0)+1;S.requestTickets.set(readKey,ticket);S.requestControllers.set(readKey,controller);}
    const headers={'Accept':blob?'application/octet-stream':'application/json','X-Requested-With':'XMLHttpRequest'};
    if(method!=='GET')headers['X-CSRFToken']=document.querySelector('meta[name="csrf-token"]')?.content||'';
    if(data!==undefined)headers['Content-Type']='application/json';
    let timedOut=false;const timer=setTimeout(()=>{timedOut=true;controller.abort();},timeout);
    try{
      if(cacheRead&&window.ApexBrowserCache?.read){
        const result=await window.ApexBrowserCache.read(base+path,{method,headers,body:data!==undefined?JSON.stringify(data):undefined,signal:controller.signal,cacheMode:'cache-first',watch,onUpdated:(data,info)=>{if(!readKey||S.requestTickets.get(readKey)===ticket)onUpdated?.(data,info);},onCached:(cached,info)=>{if(!readKey||S.requestTickets.get(readKey)===ticket)onCached?.(cached,info);}});
        if(readKey&&S.requestTickets.get(readKey)!==ticket)return null;
        if(result?.ok===false)throw new Error(result.message||'The requested data could not be synchronized.');
        return result;
      }
      const response=await fetch(base+path,{method,headers,body:file|| (data!==undefined?JSON.stringify(data):undefined),credentials:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal,erpSkipLoading:true});
      if(readKey&&S.requestTickets.get(readKey)!==ticket)return null;
      if(response.status===401||response.status===403)throw new Error('Your current session or permissions do not allow this action. Refresh your session or contact Healthcare Admin.');
      const type=response.headers.get('Content-Type')||'';
      if(blob&&response.ok&&!type.includes('application/json'))return {blob:await response.blob(),filename:response.headers.get('Content-Disposition')||''};
      if(!type.includes('application/json'))throw new Error(`The server could not complete this request (${response.status}). Your entered values have been retained.`);
      const result=await response.json();
      if(readKey&&S.requestTickets.get(readKey)!==ticket)return null;
      if(!response.ok||result.ok===false){const e=new Error(result.error||result.message||`The request failed (${response.status}).`);e.status=response.status;e.result=result;throw e;}
      return result;
    }catch(e){if(e.name==='AbortError'){if(!timedOut)return null;throw new Error(method==='GET'?'This request took too long. Try the action again.':'The request timed out. Refresh this allocation to verify its status before retrying.');}throw e;}
    finally{clearTimeout(timer);if(readKey&&S.requestTickets.get(readKey)===ticket)S.requestControllers.delete(readKey);}
  }
  async function mutate(label, action) {
    if(S.mutation)return;S.mutation=true;notify('');loading('mutation',true,label);
    const locked=[...root.querySelectorAll('button,input,select'),...$('aa298Dialog').querySelectorAll('button,input,select')].filter(n=>!n.disabled);
    locked.forEach(n=>{n.disabled=true;});
    try{return await action();}catch(e){if(S.modal){const n=$('aa298DialogError');if(n)n.textContent=e.message;}notify(e.message);throw e;}
    finally{S.mutation=false;locked.forEach(n=>{if(n.isConnected)n.disabled=false;});loading('mutation',false);updateNavigation();}
  }
  async function download(path,name,{method='GET',data}={}) {const result=await api(path,{method,data,blob:true,timeout:120000});if(!result)return;const a=document.createElement('a');const match=/filename\*?=(?:UTF-8''|"?)([^";]+)/i.exec(result.filename);let filename=name;if(match){try{filename=decodeURIComponent(match[1]);}catch(_){filename=match[1];}}const url=URL.createObjectURL(result.blob);a.href=url;a.download=filename;a.hidden=true;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);}
  function updateNavigation() { for(const view of ['new','saved']){const n=$('aa298Nav'+(view==='new'?'New':'Saved'));n.toggleAttribute('aria-current',false);if(S.view===view)n.setAttribute('aria-current','page');n.disabled=view==='new'&&!edit();}$('aa298Title').textContent=S.view==='saved'?'Saved Allocations':'Auto Allocation';$('aa298Subtitle').textContent=S.view==='saved'?'Review planned batches and confirm ASN or normal bookings.':S.method==='excel'?'Plan ASN groups and download inventory usage.':'Select your demand. Set the priority. Review every allocation.';const c=$('aa298SavedCount');c.hidden=S.plansPagination?.total==null;if(!c.hidden)c.textContent=num(S.plansPagination.total); }
  function updateURL() { const u=new URL(location.href);u.searchParams.set('view',S.view);if(S.view==='new'&&S.method==='excel')u.searchParams.set('method','excel');else u.searchParams.delete('method');if(S.view==='saved'&&S.activePlan)u.searchParams.set('plan',S.activePlan);else u.searchParams.delete('plan');history.replaceState(null,'',u); }
  function markDirty() { if(S.draft)S.dirty=true;const n=$('aa298Outdated');if(n)n.hidden=!(S.dirty||S.draft?.plan?.requires_recalculation);const b=$('aa298SavePlan');if(b)b.disabled=S.dirty||S.draft?.plan?.requires_recalculation||!edit()||!positive(S.draft?.plan?.allocated_line_count??S.draft?.plan?.pending_count??S.draft?.pagination?.total); }
  function resetNew() {excel=emptyExcel();cancelDemandReads();if(S.initialOptions)S.options=clone(S.initialOptions);S.optionSearch={};S.optionDraft={};S.itemDraft='';S.step=1;S.method=null;S.filters=filters();S.filterDraft=filters();S.selectedItems=null;S.selectedItemsDraft=null;S.selectedPOs=[];S.demand=null;S.demandCommitted=false;S.demandCurrent=false;S.demandUpdated=null;S.poQuery='';S.itemSearch='';S.itemShown=18;S.rules={min_shelf_life:40,coverage_percent:60,distribution_percent:40,small_line_threshold:50,...(S.options.defaults||{})};S.itemLimits={};S.areaPriority=[];S.stockScope=null;S.draft=null;S.dirty=false;S.excluded=[];S.selectedRows.clear();S.expanded.clear();S.batchCache.clear();S.poExpanded.clear();S.poCache.clear();S.reviewPage=1;S.reviewQuery='';delete S.resultDraft.new;S.reviewItem='';S.removed=null;S.removedOpen=false;}
  function cancelDemandReads(){window.ApexBrowserCache?.unwatch?.(base+'/demand');for(const [key,controller] of S.requestControllers){if(key==='demand'||key==='filter-options'||key.startsWith('po-')||key==='stock-scope'){controller.abort();S.requestTickets.set(key,(S.requestTickets.get(key)||0)+1);}}}
  function scopeBody(){return {method:S.method,filters:clone(S.filters),selected_po_ids:[...S.selectedPOs],selected_item_ids:S.selectedItems===null?null:[...S.selectedItems],rules:{...S.rules},item_limits:{...S.itemLimits},area_priority:[...S.areaPriority],excluded_line_ids:[...S.excluded]};}
  function resultParams(){return S.view==='saved'?{page:S.savedPage,per_page:S.savedSize,q:S.savedQuery,item_id:S.savedItem,pending_only:true}:{page:S.reviewPage,per_page:S.reviewSize,q:S.reviewQuery,item_id:S.reviewItem,allocated_only:S.reviewAllocated};}
  function adoptResult(data,view=S.view){if(!data?.plan)return;const before=view==='saved'?S.saved:S.draft,changed=sid(before?.plan?.id)!==sid(data.plan.id)||sid(before?.plan?.version)!==sid(data.plan.version);if(view==='saved'){S.saved=data;S.activePlan=sid(data.plan.id);}else S.draft=data;if(changed){S.batchCache.clear();S.expanded.clear();S.removed=null;S.selectedRows.clear();}if(view==='new'&&data.plan?.configuration?.excluded_line_ids)S.excluded=data.plan.configuration.excluded_line_ids.map(sid);updateNavigation();}

  function pager(p,kind) { if(!p)return '';const page=Number(p.page||1),size=Number(p.per_page||10),total=Number(p.total||0),pages=Math.max(1,Number(p.pages||Math.ceil(total/size)||1));const start=Math.max(1,Math.min(page-2,pages-4));const button=(label,n,off,current=false)=>`<button type="button" class="aa-page-button" id="aa298Page_${kind}_${n}_${idAttr(label)}" data-action="page" data-kind="${kind}" data-page="${n}"${disabled(off)}${current?' aria-current="page"':''} aria-label="${esc(label==='‹'?'Previous page':label==='›'?'Next page':'Page '+label)}">${label}</button>`;return `<div class="aa-pagination" id="aa298Pager_${kind}"><span class="aa-page-range">${total?(page-1)*size+1:0}–${Math.min(page*size,total)} of ${num(total)}</span><nav class="aa-page-buttons" aria-label="${esc(kind)} pages">${button('‹',page-1,page<=1)}${Array.from({length:Math.min(5,pages)},(_,i)=>button(String(start+i),start+i,false,start+i===page)).join('')}${button('›',page+1,page>=pages)}</nav><label class="aa-page-size" for="aa298Size_${kind}"><input id="aa298Size_${kind}" data-size="${kind}" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="4" value="${size}" aria-label="${esc(kind)} records per page" autocomplete="off"><span>/ page</span><small>Enter to apply</small></label></div>`; }
  function empty(title,text,columns=1){return `<tr><td colspan="${columns}"><div class="aa-empty"><h3>${esc(title)}</h3><p>${esc(text)}</p></div></td></tr>`;}
  function steps(){const labels=['Filters & select POs','Rules & priority','Review allocation'];return `<nav class="aa-steps" aria-label="Allocation steps">${labels.map((label,i)=>`<button type="button" class="aa-step ${S.step>i+1?'aa-done':''}" id="aa298Step${i+1}" data-action="step" data-step="${i+1}"${S.step===i+1?' aria-current="step"':''}${disabled(i===1&&(!S.selectedPOs.length)||i===2&&!S.draft)}><span class="aa-step-number">${S.step>i+1?icon('check','small'):i+1}</span>${label}</button>`).join('')}</nav>`;}
  function methodSelector(){return `<section class="aa-card"><div class="aa-card-head"><div><h2>Allocation method</h2><p class="aa-sub">Choose how you want to prepare your allocation.</p></div></div><div class="aa-card-body aa-method-grid">${[['choose','Choose POs','Select POs and items, then apply allocation rules.','layers'],['excel','Excel','Plan ASN batches from PO requirements and available stock.','file']].map(([key,title,sub,image])=>`<button type="button" class="aa-method-choice" id="aa298Method${key==='choose'?'PO':'Excel'}" data-action="method" data-method="${key}" aria-pressed="${S.method===key}"${disabled(!edit())}><span class="aa-method-icon">${icon(image,'large')}</span><span class="aa-grow"><strong>${title}</strong><small>${sub}</small></span>${icon(S.method===key?'check':'right')}</button>`).join('')}</div></section>`;}
  const optionList = field => S.options[{area_ids:'areas',facility_ids:'facilities',tender_type_ids:'tender_types',item_type_ids:'item_types',item_ids:'items'}[field]]||[];
  function pickerValues(field){const values=S.filterDraft[field],excluded=S.filterDraft.excluded_filters?.[field]||[],search=(S.optionSearch[field]||'').toLowerCase();const all=optionList(field),filtered=all.filter(x=>(String(x.label||x.name)+' '+String(x.code||'')).toLowerCase().includes(search));return filtered.slice(0,75).map(x=>`<label class="aa-check-label"><input id="aa298Filter_${field}_${idAttr(x.id)}" type="checkbox" data-filter-option="${field}" value="${esc(x.id)}"${checked(values===null?!excluded.includes(sid(x.id)):values?.includes(sid(x.id)))}><span>${esc(x.label||x.name)}${x.code?`<small class="aa-item-code">${esc(x.code)}</small>`:''}</span></label>`).join('')+(filtered.length>75||S.options.complete?.[field]===false?'<p class="aa-help">Type a more specific name and press Enter to find more choices.</p>':'')||(S.optionSearch[field]===undefined?'':'<p class="aa-help">No matching options.</p>');}
  function pickerLabel(field){const values=S.filterDraft[field],excluded=S.filterDraft.excluded_filters?.[field]||[];if(values===null)return excluded.length?'All except '+excluded.length:'All';if(!values?.length)return 'None selected';if(values.length===1)return optionList(field).find(x=>sid(x.id)===values[0])?.label||optionList(field).find(x=>sid(x.id)===values[0])?.name||'1 selected';return values.length+' selected';}
  function picker(field,label){return `<div class="aa-field"><span class="aa-field-label" id="aa298FilterLabel_${field}">${label}</span><details class="aa-picker" id="aa298Picker_${field}"><summary aria-labelledby="aa298FilterLabel_${field} aa298PickerText_${field}"><span id="aa298PickerText_${field}">${esc(pickerLabel(field))}</span>${icon('down','small')}</summary><div class="aa-picker-options"><input class="aa-picker-search" type="search" data-option-search="${field}" value="${esc(S.optionDraft[field]??S.optionSearch[field]??'')}" placeholder="Find ${esc(label.toLowerCase())}" aria-label="Search ${esc(label.toLowerCase())}"><small data-enter-hint>Press Enter to search</small><div class="aa-picker-actions"><button class="aa-text-button" type="button" data-action="filter-all" data-field="${field}">Select all</button><button class="aa-text-button" type="button" data-action="filter-none" data-field="${field}">Clear</button></div><div class="aa-picker-values" id="aa298PickerValues_${field}">${pickerValues(field)}</div></div></details></div>`;}
  function demandFilters(){return `<section class="aa-card aa-filters-card"><div class="aa-card-head"><div><h2>Filter open demand</h2><p class="aa-sub">Select filters and press Enter in PO Search to load matching demand.</p></div><button type="button" class="aa-text-button" id="aa298ClearFilters" data-action="clear-filters">Clear filters</button></div><form class="aa-card-body" id="aa298DemandForm"><div class="aa-demand-filters"><div class="aa-field"><label for="aa298ScheduleDate">Schedule Date</label><div class="apex-date-range aa-schedule-range" data-date-range="auto_allocation_schedule" data-date-label="Schedule Date" data-date-placeholder="Select date range"><button type="button" id="aa298ScheduleDate" class="apex-range-trigger" aria-haspopup="dialog" aria-expanded="false" aria-label="Schedule Date"><span data-range-display>Select date range</span>${icon('calendar','small')}</button><input id="aa298DateFrom" name="date_from" data-filter="date_from" data-range-bound="from" type="hidden" value="${esc(S.filterDraft.date_from)}"><input id="aa298DateTo" name="date_to" data-filter="date_to" data-range-bound="to" type="hidden" value="${esc(S.filterDraft.date_to)}"></div></div><div class="aa-field aa-overdue-field"><span class="aa-field-label">Include Overdue</span><label class="aa-check-label"><input id="aa298IncludeOverdue" data-filter="include_overdue" type="checkbox"${checked(S.filterDraft.include_overdue)}>Include overdue schedules</label></div>${picker('area_ids','Area')}${picker('facility_ids','Facility Name')}${picker('tender_type_ids','Tender Type')}${picker('item_type_ids','Item Type')}${picker('item_ids','Item')}<div class="aa-field"><label for="aa298POSearch">PO Search</label><input id="aa298POSearch" data-filter="po_search" type="search" maxlength="200" value="${esc(S.filterDraft.po_search)}" placeholder="PO number, facility or area" autocomplete="off"></div></div><div class="aa-filter-bottom"><span class="aa-help">One day or an inclusive date range. Overdue schedules respect the end-date limit.</span><span id="aa298FilterStatus" class="aa-help" role="status">${hasDraftFilters()&&S.demandCommitted?'Filters changed. Press Enter in PO Search to apply them.':''}</span><button class="aa-btn aa-primary aa-small" id="aa298ApplyFilters" type="submit" hidden data-enter-action>${icon('search','small')}Search</button></div></form></section>`;}
  function scopeItems(){const items=S.demand?.items||[],q=S.itemSearch.toLowerCase(),filtered=items.filter(i=>(i.name+' '+(i.code||'')).toLowerCase().includes(q)),shown=filtered.slice(0,S.itemShown);const selected=i=>S.selectedItemsDraft===null||S.selectedItemsDraft.includes(sid(i.id));return `<section class="aa-card" id="aa298ItemsBeforePOs"><div class="aa-card-head"><div><h2>Select items <span class="aa-muted aa-small-text">(${num(items.length)})</span></h2><p class="aa-sub">Matching open quantities. Changes to item selection apply when Search is pressed.</p></div><label class="aa-check-label"><input id="aa298SelectAllItems" type="checkbox" data-change="all-scope-items"${checked(items.length>0&&items.every(selected))}${disabled(!items.length)}>Select all</label></div><form class="aa-result-toolbar" id="aa298ItemSearchForm"><div class="aa-search"><input type="search" id="aa298ScopeItemSearch" value="${esc(S.itemDraft)}" placeholder="Find item name or code" aria-label="Search matching items"><button class="aa-icon-button" type="submit" aria-label="Find matching items" hidden data-enter-action>${icon('search','small')}</button><small data-enter-hint>Press Enter to search</small></div><span class="aa-help">${num(filtered.length)} matching items</span></form><div class="aa-item-grid" id="aa298DemandItems">${shown.map(i=>`<label class="aa-scope-item ${selected(i)?'aa-selected':''}" id="aa298ScopeItem_${idAttr(i.id)}"><input id="aa298SelectItem_${idAttr(i.id)}" type="checkbox" data-change="scope-item" value="${esc(i.id)}"${checked(selected(i))} aria-label="Include ${esc(i.name)}"><span class="aa-grow"><span class="aa-item-title">${esc(i.name)}</span><span class="aa-item-code">${esc(i.code)} · ${num(i.line_count)} open lines</span></span><span class="aa-scope-qty"><strong class="aa-number">${num(i.open_qty)}</strong><span class="aa-item-code">Open qty</span></span></label>`).join('')||'<p class="aa-sub">No matching open items.</p>'}</div>${filtered.length>shown.length?`<div class="aa-card-foot"><button type="button" class="aa-text-button" id="aa298MoreItems" data-action="more-items">Show more items (${num(shown.length)} of ${num(filtered.length)})</button></div>`:''}</section>`;}
  function poDetails(p){const key=sid(p.id),result=S.poCache.get(key);return `<tr class="aa-expanded-row" id="aa298PODetails_${idAttr(key)}"><td colspan="9">${!result?inlineLoading('Loading matching PO lines…'):`<div class="aa-batch-detail"><div class="aa-batch-detail-head"><strong>Matching items · PO ${esc(p.number)}</strong></div><div class="aa-table-wrap"><table class="aa-table"><thead><tr><th>PO line</th><th>Item</th><th>Schedule date</th><th class="aa-col-qty">Operational remaining</th></tr></thead><tbody>${(result.rows||result.lines||[]).map(r=>`<tr id="aa298POLine_${idAttr(r.id||r.operations_line_id)}"><td>${esc(r.line_number)}</td><td><span class="aa-item-title">${esc(r.item_name)}</span><span class="aa-item-code">${esc(r.item_code)}</span></td><td>${date(r.schedule_date)}</td><td class="aa-col-qty aa-number">${num(r.remaining_qty??r.open_qty)}</td></tr>`).join('')||empty('No eligible lines','The PO no longer has matching open lines.',4)}</tbody></table></div></div>`}</td></tr>`;}
  function choosePOs(){const d=S.demand,selected=new Set(S.selectedPOs),all=(d?.all_matching_po_ids||[]).map(sid);return demandFilters()+(!d?`<section class="aa-card"><div class="aa-empty" id="aa298DemandPrompt"><h3>Select your demand</h3><p>Select filters and press Enter in PO Search to load matching demand.</p></div></section>`:scopeItems()+`<section class="aa-card" id="aa298POSelection"><div class="aa-card-head"><div><h2>Open purchase orders</h2><p class="aa-sub">Select matching POs from the committed search. Quantities are revalidated before allocation.</p></div><span class="aa-badge">Cancelled POs excluded</span></div><div class="aa-result-toolbar"><span id="aa298DemandSync" class="aa-help" role="status">${S.demandCurrent?`Updated ${dateTime(S.demandUpdated)}`:'Checking current quantities…'}</span><span class="aa-grow"></span><button type="button" class="aa-text-button" data-action="clear-po-selection"${disabled(!canUseDemand())}>Clear selection</button></div><div class="aa-table-wrap"><table class="aa-table" id="aa298POTable"><thead><tr><th class="aa-col-check"><input id="aa298SelectAllPOs" type="checkbox" data-change="all-pos" aria-label="Select all matching POs across pages"${checked(all.length>0&&all.every(id=>selected.has(id)))}${disabled(!all.length||!canUseDemand())}></th><th>PO number</th><th>Tender type</th><th>Facility</th><th>Area</th><th>Matching items</th><th class="aa-col-qty">Open lines</th><th>Next schedule</th><th>Status</th></tr></thead><tbody>${(d.pos||[]).map(p=>`<tr id="aa298PORow_${idAttr(p.id)}" class="${selected.has(sid(p.id))?'aa-selected-row':''}"><td class="aa-col-check"><input id="aa298SelectPO_${idAttr(p.id)}" type="checkbox" data-change="po" value="${esc(p.id)}"${checked(selected.has(sid(p.id)))} aria-label="Select PO ${esc(p.number)}"${disabled(!canUseDemand())}></td><td><span class="aa-item-title">${esc(p.number)}</span></td><td>${esc(p.tender_type||'Multiple')}</td><td>${esc(p.facility)}</td><td>${esc(p.area)}</td><td><button type="button" class="aa-text-button" id="aa298ExpandPO_${idAttr(p.id)}" data-action="expand-po" data-id="${esc(p.id)}" aria-expanded="${S.poExpanded.has(sid(p.id))}">${icon(S.poExpanded.has(sid(p.id))?'up':'down','small')}View items</button><span class="aa-item-code aa-po-items">${esc(Array.isArray(p.item_names)?p.item_names.slice(0,3).join(', ')+(p.item_names.length>3?' · +'+(p.item_names.length-3)+' more':''):p.item_names||'')}</span></td><td class="aa-col-qty aa-number">${num(p.line_count)}</td><td class="aa-col-date">${date(p.next_schedule)}</td><td><span class="aa-badge">${esc(p.status||'Open')}</span></td></tr>${S.poExpanded.has(sid(p.id))?poDetails(p):''}`).join('')||empty('No matching open POs','Change your demand filters, selected items or search.',9)}</tbody></table></div>${pager(d.pagination,'demand')}<div class="aa-card-foot aa-selection-summary" id="aa298SelectionSummary"><span><b>${num(d.selection?.po_count??S.selectedPOs.length)}</b> POs selected</span><span><b>${num(d.selection?.line_count??0)}</b> eligible lines</span><span><b>${num(d.selection?.item_count??0)}</b> items</span></div></section>`)+`<div class="aa-action-bar"><span class="aa-bar-note">Only matching open lines from your selected POs will be offered.</span><button type="button" class="aa-btn aa-primary" id="aa298ToRules" data-action="to-rules"${disabled(!S.selectedPOs.length||!canUseDemand())}>Set rules & priority ${icon('right','small')}</button></div>`;}

  // Workbook-only planning. File objects live only in the active allocation view.
  const excelFiles = [
    ['po','aa298UploadFile','aa298UploadZone','PO Requirements','PO · Line · Item Name · Qty · Area · Priority'],
    ['stock','aa298StockFile','aa298StockZone','Available Stock','Item Name · Batch · MFG · EXP · Qty']
  ];
  const excelOptions = [
    ['coverage','Minimum PO Coverage','Any positive quantity','Skip a line if its combined allocation falls below this share.'],
    ['distribution','Stock Distribution','100% of requested qty','Between 0% and 100%, enter Area for each PO line. Excess stock is shared by remaining demand.'],
    ['shelf','Minimum Shelf Life','All unexpired batches','Include batches that meet or exceed the selected percentage.'],
    ['minimum_asn_qty','Minimum ASN Qty','','Fill lines at or below this quantity in full or skip them. Only larger lines use percentage distribution.']
  ];
  const emptyExcel = () => ({files:{}, values:{}, mappings:{}, result:null, page:0});
  let excel = emptyExcel();

  function fileCard([key,id,zone,label,columns]) {
    const file=excel.files[key];
    return `<div class="aa-upload-zone" id="${zone}">
      <div class="aa-excel-file-head">${icon('file')}<strong>${label}</strong><button type="button" class="aa-text-button aa-small" id="aa298ExcelTemplate_${key}" data-action="excel-template-new" data-kind="${key}"${disabled(!edit())}>${icon('download','small')}Download Template</button></div>
      <p class="aa-sub">${columns}</p>
      <div class="aa-button-row"><label class="aa-btn aa-small aa-upload-pick" for="${id}">
      ${file?'Replace file':'Choose file'}<input type="file" accept=".xlsx" data-excel-file="${key}" id="${id}" aria-label="${label}"${disabled(!edit())}></label>
      <span class="aa-excel-name aa-grow">${file?esc(file.name):'No file selected'}</span>${file?icon('check','small'):''}</div>
    </div>`;
  }
  function mappingCard([key,,,label]) {
    const m=excel.mappings[key];
    if(!m)return '';
    return `<div class="aa-excel-mapping"><h3>Match columns · ${label}</h3><p class="aa-help">${esc(m.sheet)} · Row ${num(m.row)}</p>
      <div class="aa-excel-fields">${m.fields.map((field,i)=>{
        const id='aa298Map_'+key+'_'+i;
        return `<div class="aa-field"><label for="${id}">${esc(field)}</label><select id="${id}" data-map-file="${key}" data-map-field="${esc(field)}">
          <option value="">Choose column</option>${Object.entries(m.titles).map(([col,title])=>`<option value="${esc(col)}"${m.columns[field]===col?' selected':''}>${esc(title)}</option>`).join('')}</select></div>`;
      }).join('')}</div></div>`;
  }
  function minimumQtyError(value) {
    const text=String(value??'').trim();
    if(!text)return '';
    if(!/^(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)$/.test(text))
      return 'Enter a whole number of PCS. Leave blank or enter 0 to disable this rule.';
    return text.replaceAll(',','').replace(/^0+/,'').length>15
      ? 'Minimum ASN Qty cannot exceed 999,999,999,999,999 PCS.' : '';
  }
  function checkExcelMinimum() {
    const field=$('aa298Excel_minimum_asn_qty'), error=$('aa298ExcelMinimumError');
    const message=minimumQtyError(field.value);
    error.hidden=!message;
    error.textContent=message;
    field.setAttribute('aria-invalid',String(!!message));
    return !message;
  }
  function excelField([key,label,placeholder,hint]) {
    const id='aa298Excel_'+key, value=excel.values[key]??'';
    if(key==='minimum_asn_qty') {
      const problem=minimumQtyError(value);
      return `<div class="aa-field">
        <label for="${id}">${label}</label>
        <div class="aa-excel-pieces">
          <input type="text" inputmode="numeric" autocomplete="off" id="${id}" data-excel-value="${key}"
            value="${esc(value)}" aria-invalid="${!!problem}" aria-describedby="aa298ExcelUnit aa298ExcelMinimumHelp aa298ExcelMinimumError">
          <span id="aa298ExcelUnit">PCS</span>
        </div>
        <span class="aa-help aa-excel-error" id="aa298ExcelMinimumError" role="alert"${problem?'':' hidden'}>${esc(problem)}</span>
        <span class="aa-help" id="aa298ExcelMinimumHelp">${hint}</span>
      </div>`;
    }
    return `<div class="aa-field">
      <label for="${id}">${label} (%)</label>
      <input type="text" inputmode="decimal" autocomplete="off" id="${id}" data-excel-value="${key}" value="${esc(value)}" placeholder="${placeholder}" maxlength="40">
      <span class="aa-help">${hint}</span></div>`;
  }
  function excelResults() {
    const r=excel.result;
    if(!r)return '';
    const errors=!!r.errors, rows=r.errors||r.notes, start=excel.page*25;
    const headings=errors?['File','Sheet','Row','Field','Correction']:['PO / Source','Line / Batch','Item Name','Requested','Unfilled','Reason'];
    return `<section class="aa-card" aria-live="polite"><div class="aa-card-head">
      <div><h2>${errors?'Check workbook entries':'ASN allocation ready'}</h2>
      ${errors?'':`<p class="aa-sub">${date(r.date)} · Riyadh · Your two-sheet download has started.</p>`}</div>
      ${errors?'':`<div class="aa-selection-summary"><span><b>${num(r.groups)}</b> ASN groups</span><span><b>${num(r.allocated)}</b> allocated</span><span><b>${num(r.unfilled)}</b> unfilled</span></div>`}</div>
      ${rows.length?`<div class="aa-table-wrap aa-validation-wrap"><table class="aa-table" id="aa298ValidationTable"><thead><tr>${headings.map(h=>`<th>${h}</th>`).join('')}</tr></thead>
      <tbody>${rows.slice(start,start+25).map((row,i)=>`<tr id="aa298ValidationRow_${start+i+1}">${headings.map((_,column)=>{
        const detail=!errors&&column===5&&row[6]!=null
          ? `<div class="aa-excel-eligible">Eligible Qty at this turn · ${num(row[6])} PCS</div>` : '';
        return `<td>${esc(row[column])}${detail}</td>`;
      }).join('')}</tr>`).join('')}</tbody></table></div>
      <div class="aa-card-foot"><span>${num(start+1)}–${num(Math.min(start+25,rows.length))} of ${num(rows.length)} ${errors?'issues':'allocation notes'}</span>
      ${rows.length>25?`<div class="aa-button-row"><button type="button" class="aa-btn aa-small" id="aa298ExcelPrevious" data-action="excel-prev"${disabled(!start)}>Previous</button>
      <button type="button" class="aa-btn aa-small" id="aa298ExcelNext" data-action="excel-next"${disabled(start+25>=rows.length)}>Next</button></div>`:''}</div>`:
      '<div class="aa-card-body aa-help">No shortfalls or unmatched items.</div>'}</section>`;
  }
  function excelScreen() {
    return `<section class="aa-card aa-excel-panel" id="aa298ExcelPlanner">
      <div class="aa-card-head"><div><h2>ASN allocation planner</h2>
      <p class="aa-sub">Use two .xlsx files, up to 2 MB each. This report leaves stock, orders and bookings unchanged.</p></div>
      <span class="aa-badge aa-success">Planning only</span></div>
      <div class="aa-card-body"><div class="aa-method-grid">${excelFiles.map(fileCard).join('')}</div>
      ${excelFiles.map(mappingCard).join('')}
      <div class="aa-excel-fields aa-excel-settings">${excelOptions.map(excelField).join('')}</div></div>
      <div class="aa-card-foot"><span class="aa-help">Optional settings · Priority 1 first · Earliest expiry first</span>
      <div class="aa-button-row"><button type="button" id="aa298ExcelReset" class="aa-btn" data-action="excel-reset">Reset</button>
      <button type="button" id="aa298ToExcelRules" class="aa-btn aa-primary" data-action="excel-allocate"${disabled(!edit()||!excel.files.po||!excel.files.stock)}>${icon('download','small')}Allocate</button></div></div></section>
      <div id="aa298ExcelResults">${excelResults()}</div>`;
  }
  function clearExcelResults() {
    excel.result=null;
    excel.page=0;
    $('aa298ExcelResults')?.replaceChildren();
    notify('');
  }
  async function allocateExcel() {
    if(!edit()||S.method!=='excel'||S.view!=='new'||S.mutation)return;
    if(!checkExcelMinimum()){$('aa298Excel_minimum_asn_qty').focus();return;}
    clearExcelResults();
    const form=new FormData(), active=excel;
    for(const [key] of excelFiles) {
      const file=excel.files[key];
      if(!file||!file.name.toLowerCase().endsWith('.xlsx')||file.size>2097152)throw new Error('Choose two .xlsx workbooks up to 2 MB each.');
      form.append(key,file);
      const mapping=excel.mappings[key];
      if(mapping)form.append(key+'_mapping', JSON.stringify({sheet:mapping.sheet,row:mapping.row,columns:mapping.columns}));
    }
    for(const [key] of excelOptions)form.append(key,excel.values[key]||'');
    await mutate('Validating workbooks and planning batches…',async()=>{
      try {
        const data=await api('/excel/allocate',{method:'POST',file:form,readKey:'excel-planner',timeout:120000});
        if(!data||excel!==active||!$('aa298ExcelPlanner'))return;
        const {workbook,...summary}=data;
        const bytes=Uint8Array.from(atob(workbook),c=>c.charCodeAt(0));
        const url=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
        const link=document.createElement('a');
        link.href=url;link.download='ASN_Allocation_'+summary.date+'.xlsx';link.hidden=true;
        document.body.append(link);link.click();link.remove();
        setTimeout(()=>URL.revokeObjectURL(url),15000);
        excel.result=summary;
      } catch(e) {
        if(excel!==active)return;
        if(!e.result?.errors)throw e;
        Object.assign(excel.mappings,e.result.mappings||{});
        excel.result=e.result;notify(e.message);
      }
    });
    if(excel===active&&$('aa298ExcelPlanner'))render();
  }

  function ruleField(key,label,description,suffix,max) {
    return `<div class="aa-field"><label for="aa298Rule_${key}">${label}</label><div class="aa-rule-number"><input id="aa298Rule_${key}" data-rule="${key}" type="number" min="0"${max?' max="'+max+'"':''} step="${max?'any':'1'}" inputmode="decimal" value="${esc(S.rules[key])}" aria-describedby="aa298RuleHint_${key}"><span>${suffix}</span></div><p class="aa-help" id="aa298RuleHint_${key}">${description}</p></div>`;
  }
  function areaPanel() {
    const areas=S.stockScope?.areas||[];const ordered=S.areaPriority.map(id=>areas.find(a=>sid(a.id)===id)).filter(Boolean);
    return `<section class="aa-card" id="aa298AreaPriority"><div class="aa-card-head"><div><h2>Area priority</h2><p class="aa-sub">Highest priority first</p></div></div><div class="aa-card-body"><div class="aa-area-list" id="aa298AreaList">${ordered.map((a,i)=>`<div class="aa-area-row" id="aa298Area_${idAttr(a.id)}" data-area="${esc(a.id)}" draggable="true"><span class="aa-grip" aria-hidden="true">${icon('grip','small')}</span><span class="aa-rank">${i+1}</span><strong class="aa-grow">${esc(a.label||a.name)}</strong><span class="aa-area-actions"><button type="button" class="aa-icon-button" id="aa298AreaUp_${idAttr(a.id)}" data-action="area-up" data-id="${esc(a.id)}" aria-label="Move ${esc(a.label||a.name)} up"${disabled(i===0)}>${icon('up','small')}</button><button type="button" class="aa-icon-button" id="aa298AreaDown_${idAttr(a.id)}" data-action="area-down" data-id="${esc(a.id)}" aria-label="Move ${esc(a.label||a.name)} down"${disabled(i===ordered.length-1)}>${icon('down','small')}</button></span></div>`).join('')||'<p class="aa-help">No areas match this selection.</p>'}</div><p class="aa-help aa-top-gap">Drag an area or use its arrows. Earlier schedules are served first within each area.</p></div></section>`;
  }
  function limitTable() {
    const excel=S.method==='excel',items=S.stockScope?.items||[];
    return `<section class="aa-card" id="aa298ItemLimits"><div class="aa-card-head"><div><h2>${excel?'Requested items & eligible stock':'Items & quantity to allocate'}</h2><p class="aa-sub">${excel?'Uploaded quantities cap each line. Eligible stock is assigned by earliest schedule.':'Each item has its own stock and quantity limit. Zero excludes an item.'}</p></div><button type="button" class="aa-text-button" id="aa298RefreshStock" data-action="refresh-stock">${icon('refresh','small')}Refresh stock</button></div>${!S.stockScope?inlineLoading('Checking eligible stock…'):`<div class="aa-table-wrap"><table class="aa-table"><thead><tr>${excel?'':'<th class="aa-col-check">Select</th>'}<th class="aa-col-item">Item name</th><th class="aa-col-qty">${excel?'Requested qty':'Open qty'}</th><th class="aa-col-qty">Eligible stock</th><th class="aa-col-qty">${excel?'Available to allocate':'Qty to allocate'}</th></tr></thead><tbody>${items.map(i=>{const limit=S.itemLimits[sid(i.id)]??i.effective_limit;return `<tr id="aa298LimitRow_${idAttr(i.id)}">${excel?'':`<td class="aa-col-check"><input type="checkbox" id="aa298IncludeLimit_${idAttr(i.id)}" data-change="limit-item" value="${esc(i.id)}"${checked(positive(limit))} aria-label="Allocate ${esc(i.name)}"></td>`}<td><span class="aa-item-title">${esc(i.name)}</span><span class="aa-item-code">${esc(i.code)}</span></td><td class="aa-col-qty aa-number">${num(excel?(i.requested_qty??i.open_qty):i.open_qty)}</td><td class="aa-col-qty"><button type="button" class="aa-text-button aa-number" id="aa298InspectStock_${idAttr(i.id)}" data-action="stock" data-id="${esc(i.id)}" aria-label="Inspect eligible stock for ${esc(i.name)}">${num(i.eligible_stock)}</button></td><td class="aa-col-qty">${excel?`<strong class="aa-number">${num(i.effective_limit)}</strong>`:`<input id="aa298Limit_${idAttr(i.id)}" data-limit="${esc(i.id)}" class="aa-limit-input" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" autocomplete="off" value="${esc(limit??0)}" aria-label="Quantity to allocate for ${esc(i.name)}"><span class="aa-item-code">Max ${num(i.maximum_limit??i.effective_limit)}</span>`}</td></tr>`;}).join('')||empty('No eligible items','Return to demand selection or validate a new workbook.',excel?4:5)}</tbody></table></div>`}</section>`;
  }
  function rulesScreen() {
    const excel=S.method==='excel';
    return `<section class="aa-card" id="aa298Rules"><div class="aa-card-head"><div><h2>Allocation rules</h2><p class="aa-sub">${excel?'Apply the required shelf life to the exact uploaded requests.':'Set the rules before reviewing item limits and area priority.'}</p></div><span class="aa-badge">FEFO batch selection</span></div><div class="aa-card-body aa-rules-grid">${ruleField('min_shelf_life','Minimum shelf life','Remaining shelf life based on the actual MFG and EXP dates.','%',100)}${excel?'':ruleField('coverage_percent','PO coverage target','Coverage includes effective invoiced, booked and on-hold quantities.','%',100)+ruleField('distribution_percent','Initial distribution','First-pass share of the operational remaining quantity.','%',100)+ruleField('small_line_threshold','Complete small lines','Lines at or below this quantity are targeted in full. Set 0 to disable.','units')}<div class="aa-auto-balance">${icon('spark','small')}<div><strong>${excel?'Exact uploaded targets':'Two-pass allocation'}</strong><small>${excel?'Only uploaded PO lines participate. Any shortage remains visible in the review.':'Area priority first, then earliest due date across all selected areas.'}</small></div></div></div>${excel?'':`<details class="aa-rule-explainer"><summary>How the first-pass target is calculated</summary><p>Use the largest of the coverage gap, initial distribution quantity and an eligible small line’s full remaining quantity. The target is capped at the line’s operational remaining quantity and the item’s available limit.</p><div class="aa-example">Example: ordered 1,000, existing coverage 400, open 600. With 60% coverage and 40% distribution, the coverage gap is 200 and distribution is 240. The first-pass target is <strong>240 units</strong>.</div><p>Any usable balance is then offered by earliest schedule across all selected areas. Removed lines stay excluded.</p></details>`}</section><div class="${excel?'':'aa-rule-columns'}">${limitTable()}${excel?'':areaPanel()}</div><div class="aa-action-bar"><button type="button" class="aa-btn" id="aa298BackToDemand" data-action="step" data-step="1">${icon('left','small')}${excel?'Back to upload':'Back to demand'}</button><span class="aa-bar-note">${excel?'Shortages are shown against your original uploaded quantities.':'Stock remains available until a saved line is confirmed.'}</span><button type="button" class="aa-btn aa-primary" id="aa298Calculate" data-action="calculate"${disabled(!edit()||!S.stockScope?.items?.length)}>Allocate & review ${icon('right','small')}</button></div>`;
  }

  function batchDetails(r,colspan) {
    const value=S.batchCache.get(sid(r.id));
    return `<tr class="aa-expanded-row" id="aa298Batches_${idAttr(r.id)}"><td colspan="${colspan}">${!value?inlineLoading('Loading allocated batches…'):value.error?`<p class="aa-row-error">${esc(value.error)}</p>`:`<div class="aa-batch-detail"><div class="aa-batch-detail-head"><strong>Allocated batches · ${esc(r.po_number)} / ${esc(r.line_number)}</strong><button type="button" class="aa-text-button" data-action="gl" data-id="${esc(r.id)}">${icon('download','small')}Download GL</button></div><div class="aa-table-wrap"><table class="aa-table"><thead><tr><th>Batch number</th><th>MFG</th><th>EXP</th><th>Location</th><th class="aa-col-qty">Shelf life</th><th class="aa-col-qty">Allocated qty</th></tr></thead><tbody>${(value.batches||value.rows||[]).map((b,i)=>`<tr id="aa298Batch_${idAttr(r.id)}_${idAttr(b.id||b.allocation_id||b.inventory_allocation_id||i)}"><td>${esc(b.batch_number??b.batch)}</td><td class="aa-col-date">${date(b.mfg_date??b.manufacturing_date)}</td><td class="aa-col-date">${date(b.exp_date??b.expiry_date)}</td><td>${esc(b.location_name??b.location??'—')}${b.warehouse_name||b.warehouse?`<span class="aa-item-code">${esc(b.warehouse_name||b.warehouse)}</span>`:''}</td><td class="aa-col-qty">${pct(b.shelf_life_percent??b.remaining_shelf_life_percent??b.shelf_life)}</td><td class="aa-col-qty aa-number">${num(b.allocated_qty??b.qty??b.quantity)}</td></tr>`).join('')||empty('No allocated batches','Refresh this allocation to view its current batches.',6)}</tbody></table></div></div>`}</td></tr>`;
  }
  function batchButtons(r) {
    if(!positive(r.allocated_qty))return '<span class="aa-muted">—</span>';
    return `<div class="aa-button-row"><button type="button" class="aa-batch-chip" id="aa298ExpandBatch_${idAttr(r.id)}" data-action="expand-batches" data-id="${esc(r.id)}" aria-expanded="${S.expanded.has(sid(r.id))}" aria-controls="aa298Batches_${idAttr(r.id)}">${icon(S.expanded.has(sid(r.id))?'up':'down','small')}${r.batch_count!=null?`${num(r.batch_count)} ${Number(r.batch_count)===1?'batch':'batches'}`:'Batches'}</button><button type="button" class="aa-icon-button" id="aa298GL_${idAttr(r.id)}" data-action="gl" data-id="${esc(r.id)}" aria-label="Download GL for PO ${esc(r.po_number)} line ${esc(r.line_number)}" title="Download GL">${icon('download','small')}</button></div>`;
  }
  function itemOptions(selected) {return (current()?.item_totals||[]).map(i=>`<option value="${esc(i.id??i.item_id)}"${sid(i.id??i.item_id)===sid(selected)?' selected':''}>${esc(i.name??i.item_name)}${i.code||i.item_code?' · '+esc(i.code??i.item_code):''}</option>`).join('');}
  function resultToolbar(saved) {
    const draft=S.resultDraft[saved?'saved':'new']||{};
    return `<form class="aa-result-toolbar" id="aa298ResultSearchForm"><div class="aa-search"><input id="aa298ResultSearch" type="search" maxlength="200" value="${esc(draft.query??(saved?S.savedQuery:S.reviewQuery))}" placeholder="Search PO, item or area" aria-label="Search allocation lines"><button type="submit" class="aa-icon-button" aria-label="Search allocation lines" hidden data-enter-action>${icon('search','small')}</button><small data-enter-hint>Press Enter to search</small></div><select id="aa298ResultItem" aria-label="Filter allocation by item" data-change="result-item"><option value="">All items</option>${itemOptions(draft.item??(saved?S.savedItem:S.reviewItem))}</select><select id="aa298ResultSort" aria-label="Sort allocation lines" data-change="result-sort">${[['schedule:asc','Earliest schedule'],['schedule:desc','Latest schedule'],['po:asc','PO number'],['item:asc','Item name'],['area:asc','Area name'],['allocated:desc','Largest allocation'],['allocated:asc','Smallest allocation']].map(([value,label])=>`<option value="${value}"${value===(saved?S.savedSort:S.reviewSort)?' selected':''}>${label}</option>`).join('')}</select>${saved?'<span class="aa-badge">Pending lines only</span>':`<label class="aa-check-label"><input type="checkbox" id="aa298AllocatedOnly" data-change="allocated-only"${checked(draft.allocated??S.reviewAllocated)}>Allocated only</label>`}<span class="aa-grow"></span><button type="button" class="aa-text-button" id="aa298RefreshPlan" data-action="refresh-plan">${icon('refresh','small')}Refresh</button>${edit()?`<button type="button" class="aa-text-button aa-danger" id="aa298RemoveSelected" data-action="remove-selected"${disabled(!S.selectedRows.size)}>Remove selected${S.selectedRows.size?' ('+num(S.selectedRows.size)+')':''}</button>`:''}</form>`;
  }
  function reviewTable() {
    const data=S.draft,p=data?.plan,excel=p?.method==='excel',colspan=excel?11:9,eligible=(data?.rows||[]).filter(canEditRow);
    return `<section class="aa-card" id="aa298ReviewCard"><div class="aa-card-head"><div><h2>PO Allocation List</h2><p class="aa-sub">${esc(p?.reference||'Allocation review')} · ${excel?'Exact uploaded quantities':'Rules and priority allocation'}</p></div><span class="aa-badge">${num(p?.pending_count??0)} allocated · ${num(p?.unallocated_count??0)} unallocated</span></div>${resultToolbar(false)}<div class="aa-table-wrap"><table class="aa-table aa-review-table" id="aa298ReviewTable"><thead><tr><th class="aa-col-check"><input type="checkbox" id="aa298SelectAllRows" data-change="all-rows" aria-label="Select visible removable lines"${checked(eligible.length>0&&eligible.every(r=>S.selectedRows.has(sid(r.id))))}${disabled(!eligible.length)}></th><th class="aa-col-po">PO number / line</th><th class="aa-col-item">Item</th><th>Area / schedule</th><th class="aa-col-qty">Open qty</th>${excel?'<th class="aa-col-qty">Uploaded qty</th>':''}<th class="aa-col-qty">Allocated qty</th>${excel?'<th class="aa-col-qty">Unfulfilled</th>':''}<th class="aa-col-qty">PO coverage</th><th>Batches / GL</th><th class="aa-col-action">Remove</th></tr></thead><tbody>${(data?.rows||[]).map(r=>`<tr id="aa298ReviewRow_${idAttr(r.id)}" data-line-id="${esc(r.id)}"><td class="aa-col-check"><input type="checkbox" id="aa298SelectRow_${idAttr(r.id)}" data-change="line" value="${esc(r.id)}"${checked(S.selectedRows.has(sid(r.id)))}${disabled(!canEditRow(r))} aria-label="Select PO ${esc(r.po_number)} line ${esc(r.line_number)}"></td><td class="aa-col-po"><span class="aa-item-title">${esc(r.po_number)}</span><span class="aa-item-code">Line ${esc(r.line_number)}</span>${r.state==='CONFIRMED'?'<span class="aa-badge aa-success">Confirmed</span>':''}</td><td class="aa-col-item"><span class="aa-item-title">${esc(r.item_name)}</span><span class="aa-item-code">${esc(r.item_code)}</span></td><td>${esc(r.area)}<span class="aa-item-code">${date(r.schedule_date)}</span>${r.facility?`<span class="aa-item-code">${esc(r.facility)}</span>`:''}</td><td class="aa-col-qty aa-number">${num(r.open_qty)}</td>${excel?`<td class="aa-col-qty aa-number">${num(r.requested_qty)}</td>`:''}<td class="aa-col-qty"><strong class="aa-allocated-qty ${positive(r.allocated_qty)?'':'aa-zero'}">${num(r.allocated_qty)}</strong></td>${excel?`<td class="aa-col-qty aa-number ${positive(r.unfulfilled_qty)?'aa-warning-text':''}">${num(r.unfulfilled_qty)}</td>`:''}<td class="aa-col-qty">${coverageCell(r)}</td><td>${batchButtons(r)}</td><td class="aa-col-action"><button type="button" class="aa-icon-button aa-danger" id="aa298Remove_${idAttr(r.id)}" data-action="remove-line" data-id="${esc(r.id)}" aria-label="Remove PO ${esc(r.po_number)} line ${esc(r.line_number)}"${disabled(!canEditRow(r))}>${icon('trash','small')}</button></td></tr>${S.expanded.has(sid(r.id))?batchDetails(r,colspan):''}`).join('')||empty('No matching allocation lines','Change the item or search filter, or review removed lines below.',colspan)}</tbody></table></div>${pager(data?.pagination,'review')}</section>`;
  }
  function stockBalances() {
    const items=current()?.item_totals||[];
    return `<section class="aa-card aa-stock-card" id="aa298StockBalances"><div class="aa-card-head"><div><h2>Item Stock Balance</h2><p class="aa-sub">Whole-plan totals across all pages. Select an item to filter the allocation list.</p></div></div><div class="aa-table-wrap"><table class="aa-table"><thead><tr><th class="aa-col-item">Item name</th><th class="aa-col-qty">Eligible stock</th><th class="aa-col-qty">Qty to allocate<br>(limit)</th><th class="aa-col-qty">Allocated qty</th><th class="aa-col-qty">Remaining stock</th><th class="aa-col-qty">Allocated lines</th></tr></thead><tbody>${items.map(i=>`<tr id="aa298Balance_${idAttr(i.id??i.item_id)}"><td><button type="button" class="aa-text-button aa-item-title" id="aa298FilterBalance_${idAttr(i.id??i.item_id)}" data-action="filter-balance" data-id="${esc(i.id??i.item_id)}">${esc(i.name??i.item_name)}</button><span class="aa-item-code">${esc(i.code??i.item_code)}</span></td><td class="aa-col-qty aa-number">${num(i.eligible_stock)}${i.current_available!=null?`<span class="aa-remaining-limit">Available now ${num(i.current_available)}</span>`:''}</td><td class="aa-col-qty aa-number">${num(i.effective_limit)}<span class="aa-remaining-limit">Remaining limit ${num(i.remaining_limit)}</span></td><td class="aa-col-qty aa-number"><strong>${num(i.allocated_qty)}</strong></td><td class="aa-col-qty aa-number">${num(i.remaining_stock)}</td><td class="aa-col-qty aa-number">${num(i.allocated_line_count)}</td></tr>`).join('')||empty('No item balances','The current plan has no eligible items.',6)}</tbody></table></div><div class="aa-card-foot">Eligible stock is the allocation snapshot. Remaining stock subtracts planned allocation; remaining limit subtracts it from the item’s allocation limit.${S.view==='saved'?' “Available now” reflects current eligible stock before a new confirmation.':''}</div></section>`;
  }
  function removedHistory() {
    const count=current()?.removed_count??plan()?.removed_count??0;if(!Number(count)&&!S.removedOpen)return '';
    return `<details class="aa-card aa-removed-history" id="aa298RemovedHistory"${S.removedOpen?' open':''}><summary id="aa298RemovedSummary">Removed lines (${num(count)})</summary><div id="aa298RemovedContent">${!S.removed?inlineLoading('Loading removed lines…'):`<div class="aa-table-wrap"><table class="aa-table"><thead><tr><th>PO number / line</th><th class="aa-col-item">Item</th><th class="aa-col-qty">Previous allocation</th><th>Removed</th><th>Reason</th><th>Restore</th></tr></thead><tbody>${(S.removed.rows||[]).map(r=>`<tr id="aa298Removed_${idAttr(r.id)}"><td><strong>${esc(r.po_number)}</strong><span class="aa-item-code">Line ${esc(r.line_number)}</span></td><td><span class="aa-item-title">${esc(r.item_name)}</span><span class="aa-item-code">${esc(r.item_code)}</span></td><td class="aa-col-qty aa-number">${num(r.previous_allocated_qty??r.removed_qty??r.allocated_qty)}</td><td>${dateTime(r.removed_at)}</td><td>${esc(r.removal_reason||'—')}</td><td><button type="button" class="aa-text-button" id="aa298Restore_${idAttr(r.id)}" data-action="restore-line" data-id="${esc(r.id)}"${disabled(!edit()||r.can_restore===false)}>${icon('refresh','small')}Restore</button></td></tr>`).join('')||empty('No removed lines','Removed lines appear here with their history.',6)}</tbody></table></div>${pager(S.removed.pagination,'removed')}`}</div></details>`;
  }
  function reviewScreen() {
    if(!S.draft)return `<section class="aa-card">${inlineLoading('Loading allocation review…')}</section>`;
    return `<div class="aa-notice aa-warning" id="aa298Outdated"${S.dirty||S.draft.plan?.requires_recalculation?'':' hidden'}>${icon('info','small')}The demand or rules have changed. Recalculate this allocation before saving.</div>${reviewTable()}${stockBalances()}${removedHistory()}<div class="aa-action-bar"><button type="button" class="aa-btn" id="aa298EditRules" data-action="step" data-step="2">${icon('left','small')}Edit ${S.method==='excel'?'shelf life':'rules'}</button><div class="aa-button-row"><button type="button" class="aa-btn" id="aa298Reallocate" data-action="reallocate"${disabled(!edit())}>${icon('refresh','small')}Reallocate remaining</button><button type="button" class="aa-btn" id="aa298Export" data-action="export">${icon('download','small')}Full Excel</button><button type="button" class="aa-btn aa-primary" id="aa298SavePlan" data-action="save-dialog"${disabled(!canSave())}>${icon('save','small')}Save allocation</button></div></div>`;
  }
  function savedCards() {
    return `<section class="aa-card"><div class="aa-card-head"><div><h2>Saved allocations</h2><p class="aa-sub">Select a plan to configure and confirm its pending lines.</p></div>${edit()?'<button type="button" class="aa-btn aa-small" id="aa298SavedNew" data-action="new-plan">New allocation</button>':''}</div><form class="aa-result-toolbar" id="aa298PlanSearchForm"><div class="aa-search"><input type="search" id="aa298PlanSearch" maxlength="160" value="${esc(S.plansDraft)}" placeholder="Find plan name or reference" aria-label="Find saved allocation"><button type="submit" class="aa-icon-button" aria-label="Find saved allocation" hidden data-enter-action>${icon('search','small')}</button><small data-enter-hint>Press Enter to search</small></div><span class="aa-help">Search saved plans with Enter.</span><span class="aa-grow"></span>${edit()?`<button type="button" class="aa-text-button aa-danger" id="aa298DeleteAllPending" data-action="delete-pending-dialog">${icon('trash','small')}Delete all pending</button>`:''}</form><div class="aa-card-body"><div class="aa-plan-cards" id="aa298PlanCards">${S.plans.map(p=>{const legacy=p.legacy===true||p.is_legacy===true,legacyURL=p.open_url||p.url;return `<${legacy&&legacyURL?'a':'button'} ${legacy&&legacyURL?`href="${esc(legacyURL)}"`:'type="button"'} class="aa-plan-card" id="aa298PlanCard_${idAttr(p.source||'plan')}_${idAttr(p.id)}"${legacy&&legacyURL?'':` data-action="open-plan" data-id="${esc(p.id)}" aria-pressed="${sid(p.id)===S.activePlan}"`}><span class="aa-plan-ref">${esc(p.reference||'Allocation '+sid(p.id))}</span><strong>${esc(p.name||'Saved allocation')}</strong><span class="aa-sub">${dateTime(p.saved_at??p.created_at)}</span><span class="aa-plan-counts"><span class="aa-badge">${num(p.pending_count??0)} pending</span><span class="aa-badge ${positive(p.confirmed_count)?'aa-success':''}">${num(p.confirmed_count??0)} confirmed</span>${legacy?'<span class="aa-badge">Previous plan</span>':''}</span></${legacy&&legacyURL?'a':'button'}>`;}).join('')||`<div class="aa-empty"><h3>${S.plansQuery?'No matching saved allocations':'No saved allocations yet'}</h3><p>${S.plansQuery?'Try another plan name or reference.':'Prepare an allocation, review the selected batches, then save its pending lines.'}</p></div>`}</div></div>${pager(S.plansPagination,'plans')}</section>`;
  }
  function canConfirm(r){return canEditRow(r)&&r.state==='PENDING'&&positive(r.allocated_qty)&&r.can_confirm!==false&&(r.asn?.enabled?C.can_confirm_asn!==false:C.can_confirm_normal!==false);}
  function savedTable() {
    const data=S.saved,p=data?.plan;if(!data)return '';
    const pending=(data.rows||[]).filter(r=>r.state==='PENDING'&&positive(r.allocated_qty));
    const eligible=pending.filter(canEditRow);
    return `<section class="aa-card" id="aa298SavedPending"><div class="aa-card-head"><div><h2>${esc(p.name||'Saved allocation')}</h2><p class="aa-sub">${esc(p.reference)} · ${num(p.pending_count)} pending · ${num(p.confirmed_count)} confirmed</p></div><div class="aa-button-row"><button type="button" class="aa-text-button" id="aa298PlanHistory" data-action="plan-history">View history</button><button type="button" class="aa-btn aa-small" id="aa298SavedExport" data-action="export">${icon('download','small')}Full Excel</button></div></div>${p.requires_recalculation?'<div class="aa-notice aa-warning aa-card-notice">This plan has restored or changed lines. Reallocate Remaining and review the updated batches before confirming.</div>':''}${p.legacy_warning?`<div class="aa-notice aa-warning aa-card-notice">${esc(p.legacy_warning)}</div>`:''}${resultToolbar(true)}<div class="aa-table-wrap"><table class="aa-table aa-saved-table" id="aa298PendingTable"><thead><tr><th class="aa-col-check"><input type="checkbox" id="aa298SelectAllRows" data-change="all-rows" aria-label="Select visible pending lines"${checked(eligible.length>0&&eligible.every(r=>S.selectedRows.has(sid(r.id))))}${disabled(!eligible.length)}></th><th class="aa-col-action">Remove</th><th class="aa-col-po">PO number / line</th><th class="aa-col-item">Item</th><th class="aa-col-qty">Open qty</th><th class="aa-col-qty">Allocated</th><th class="aa-col-qty">PO coverage</th><th>Batches / GL</th><th>ASN booking</th><th>Delivery date</th><th>Confirm</th></tr></thead><tbody>${pending.map(r=>{const allowed=canEditRow(r),asn=r.asn||{},locked=r.date_locked||asn.date_locked;return `<tr id="aa298PendingRow_${idAttr(r.id)}" data-line-id="${esc(r.id)}"><td class="aa-col-check"><input type="checkbox" id="aa298SelectRow_${idAttr(r.id)}" data-change="line" value="${esc(r.id)}"${checked(S.selectedRows.has(sid(r.id)))}${disabled(!allowed)} aria-label="Select PO ${esc(r.po_number)} line ${esc(r.line_number)}"></td><td class="aa-col-action"><button type="button" class="aa-icon-button aa-danger" id="aa298Remove_${idAttr(r.id)}" data-action="remove-line" data-id="${esc(r.id)}" aria-label="Remove pending PO ${esc(r.po_number)} line ${esc(r.line_number)}"${disabled(!allowed)}>${icon('trash','small')}</button></td><td class="aa-col-po"><span class="aa-item-title">${esc(r.po_number)}</span><span class="aa-item-code">Line ${esc(r.line_number)}</span><span class="aa-item-code">${esc(r.area)} · ${date(r.schedule_date)}</span></td><td class="aa-col-item"><span class="aa-item-title">${esc(r.item_name)}</span><span class="aa-item-code">${esc(r.item_code)}</span>${p.method==='excel'?`<span class="aa-item-code">Uploaded ${num(r.requested_qty)} · Unfulfilled ${num(r.unfulfilled_qty)}</span>`:''}</td><td class="aa-col-qty aa-number">${num(r.open_qty)}</td><td class="aa-col-qty"><strong class="aa-allocated-qty ${positive(r.allocated_qty)?'':'aa-zero'}">${num(r.allocated_qty)}</strong></td><td class="aa-col-qty">${coverageCell(r)}</td><td>${batchButtons(r)}</td><td><div class="aa-booking-control"><input type="checkbox" id="aa298ASN_${idAttr(r.id)}" data-change="asn" value="${esc(r.id)}"${checked(asn.enabled)}${disabled(!allowed||!asn.enabled&&C.can_confirm_asn===false)} aria-label="Use ASN booking for PO ${esc(r.po_number)} line ${esc(r.line_number)}"><div class="aa-asn-inline">${asn.enabled?`<button type="button" class="aa-text-button" id="aa298ASNEdit_${idAttr(r.id)}" data-action="asn-dialog" data-id="${esc(r.id)}"${disabled(!allowed)}>${esc(asn.number||'Set ASN')}</button><span class="aa-item-code">${esc(asn.status||'New')}</span>`:'<span class="aa-muted">Normal</span>'}</div></div></td><td><input type="date" class="aa-booking-date" id="aa298Delivery_${idAttr(r.id)}" data-booking-date="${esc(r.id)}" value="${esc(r.delivery_date||'')}" min="${futureDate()}" aria-label="Delivery date for PO ${esc(r.po_number)} line ${esc(r.line_number)}"${disabled(!allowed||locked)}>${locked?'<span class="aa-item-code">Existing ASN date</span>':''}</td><td><button type="button" class="aa-btn aa-primary aa-book-button" id="aa298Confirm_${idAttr(r.id)}" data-action="confirm" data-id="${esc(r.id)}"${disabled(!canConfirm(r))}>Confirm</button>${!positive(r.allocated_qty)?'<span class="aa-item-code">No allocated stock</span>':r.can_confirm===false?`<span class="aa-item-code">${esc(r.current_validation||r.confirm_reason||(r.requires_stock_reselection?'Reallocate this restored line.':'Confirmation unavailable'))}</span>`:''}</td></tr>${S.rowErrors.has(sid(r.id))?`<tr><td colspan="11"><p class="aa-row-error" id="aa298RowError_${idAttr(r.id)}" role="alert">${esc(S.rowErrors.get(sid(r.id)))}</p></td></tr>`:''}${S.expanded.has(sid(r.id))?batchDetails(r,11):''}`;}).join('')||empty('No matching pending lines',Number(p.pending_count)>0?'Change the item or search filter to view other pending lines.':Number(p.confirmed_count)>0?'This plan’s confirmed lines remain available in its history and full Excel report.':'Removed lines remain available below.',11)}</tbody></table></div>${pager(data.pagination,'saved')}<div class="aa-card-foot">Choose ASN for an ASN booking, or leave it clear for a normal booking. Set a future delivery date and confirm each line when ready.</div></section>`;
  }
  function savedScreen(){return savedCards()+(S.saved?savedTable()+stockBalances()+removedHistory()+`<div class="aa-action-bar"><span class="aa-bar-note">Only confirmed lines reserve stock and create bookings.</span><div class="aa-button-row">${edit()?`<button type="button" class="aa-btn" id="aa298SavedReallocate" data-action="reallocate">${icon('refresh','small')}Reallocate remaining</button>`:''}<a class="aa-btn" href="${esc(C.schedule_url)}">${icon('calendar','small')}Delivery Schedule</a><a class="aa-btn" href="${esc(C.asn_url)}">ASN Booking ${icon('right','small')}</a></div></div>`:S.activePlan?`<section class="aa-card">${inlineLoading('Loading saved allocation…')}</section>`:'');}
  function render() {
    const active=document.activeElement,restoreFocus=active&&$('aa298View').contains(active)?active.id:null;
    updateNavigation();updateURL();
    $('aa298View').innerHTML=S.view==='saved'?savedScreen():methodSelector()+(S.method==='excel'?excelScreen():S.method?steps()+(S.step===1?choosePOs():S.step===2?rulesScreen():reviewScreen()):`<div class="aa-notice">${icon('info','small')}Choose POs to work with live orders, or select Excel for a report based only on your files.</div>`);
    if($('aa298ScheduleDate'))window.apexDateRanges?.mount();
    const allRows=$('aa298SelectAllRows');if(allRows){const visible=rows().filter(canEditRow);const selected=visible.filter(r=>S.selectedRows.has(sid(r.id)));allRows.indeterminate=selected.length>0&&selected.length<visible.length;}
    const allPO=$('aa298SelectAllPOs');if(allPO){const all=(S.demand?.all_matching_po_ids||[]).map(sid),selected=all.filter(id=>S.selectedPOs.includes(id));allPO.indeterminate=selected.length>0&&selected.length<all.length;}
    const allItems=$('aa298SelectAllItems');if(allItems){const all=S.demand?.items||[],selected=all.filter(i=>S.selectedItems===null||S.selectedItems.includes(sid(i.id)));allItems.indeterminate=selected.length>0&&selected.length<all.length;}
    const removed=$('aa298RemovedHistory');if(removed)removed.addEventListener('toggle',()=>{if(!removed.isConnected)return;S.removedOpen=removed.open;if(removed.open&&!S.removed&&!S.loading.has('removed'))run(loadRemoved());});
    if(restoreFocus){const replacement=$(restoreFocus);if(replacement&&!replacement.disabled)replacement.focus({preventScroll:true});}
  }

  function run(promise) {Promise.resolve(promise).catch(e=>{if(e?.message)notify(e.message);});}
  function updateSelection(){
    const selected=new Set(S.selectedPOs),items=new Set();let count=0;
    for(const row of S.demand?.selection_index||[]){if(!selected.has(sid(row.id)))continue;count+=Number(row.line_count||0);for(const id of row.item_ids||[])items.add(sid(id));}
    if(S.demand)S.demand.selection={po_count:selected.size,line_count:count,item_count:items.size};
  }
  function showDraftStatus(){
    const status=$('aa298FilterStatus');if(status)status.textContent=hasDraftFilters()&&S.demandCommitted?'Filters changed. Press Enter in PO Search to apply them.':'';
    const next=$('aa298ToRules');if(next)next.disabled=!S.selectedPOs.length||!canUseDemand();
    const clear=root.querySelector('[data-action="clear-po-selection"]');if(clear)clear.disabled=!canUseDemand();
    for(const input of root.querySelectorAll('[data-change="po"],[data-change="all-pos"]'))input.disabled=!canUseDemand();
  }
  function invalidateOptions(){
    S.requestControllers.get('filter-options')?.abort();S.requestTickets.set('filter-options',(S.requestTickets.get('filter-options')||0)+1);
    showDraftStatus();
  }
  async function loadFilterOptions(field=null){
    const signature=JSON.stringify(S.filterDraft),search=field?S.optionSearch[field]||'':'';
    const data=await api('/filter-options',{method:'POST',readKey:'filter-options',cacheRead:true,data:{filters:clone(S.filterDraft),...(field?{field,search}:{})},timeout:15000});
    if(!data||signature!==JSON.stringify(S.filterDraft))return;
    S.options={...S.options,...data,complete:{...S.options.complete,...data.complete}};
    let pruned=false;
    for(const key of ['area_ids','facility_ids','tender_type_ids','item_type_ids','item_ids']){
      const valid=data.valid_selected?.[key];
      if(!pruned&&Array.isArray(S.filterDraft[key])&&Array.isArray(valid)){const kept=S.filterDraft[key].filter(id=>valid.includes(sid(id)));if(kept.length!==S.filterDraft[key].length){S.filterDraft[key]=kept.length?kept:null;pruned=true;}}
      const excluded=S.filterDraft.excluded_filters?.[key],validExcluded=data.valid_excluded?.[key];
      if(!pruned&&Array.isArray(excluded)&&Array.isArray(validExcluded)){const kept=excluded.filter(id=>validExcluded.includes(sid(id)));if(kept.length!==excluded.length){if(kept.length)S.filterDraft.excluded_filters[key]=kept;else delete S.filterDraft.excluded_filters[key];pruned=true;}}
      const values=$('aa298PickerValues_'+key);if(values)values.innerHTML=pickerValues(key);
      const label=$('aa298PickerText_'+key);if(label)label.textContent=pickerLabel(key);
    }
    showDraftStatus();
  }
  async function loadDemand() {
    if(!S.demandCommitted)return;
    S.demandCurrent=false;loading('demand',true,'Loading matching demand…');showDraftStatus();
    const scope=JSON.stringify([S.filters,S.selectedItems]);
    const synchronized=data=>{if(!data||scope!==JSON.stringify([S.filters,S.selectedItems])||S.view!=='new'||S.method!=='choose'||S.step!==1)return;S.demand=data;S.demandCurrent=true;S.demandUpdated=new Date().toISOString();const valid=new Set((data.selection_index||[]).map(r=>sid(r.id)));S.selectedPOs=S.selectedPOs.filter(id=>valid.has(id));updateSelection();S.poExpanded.clear();S.poCache.clear();render();};
    try {const result=await api('/demand',{method:'POST',readKey:'demand',cacheRead:true,watch:true,onUpdated:synchronized,onCached:(cached)=>{if(scope!==JSON.stringify([S.filters,S.selectedItems])||S.view!=='new'||S.method!=='choose')return;S.demand=cached;S.demandCurrent=false;updateSelection();render();},data:{filters:S.filters,selected_item_ids:S.selectedItems,page:S.demandPage,per_page:S.demandSize}});if(!result||scope!==JSON.stringify([S.filters,S.selectedItems]))return;S.demand=result;S.demandCurrent=true;S.demandUpdated=new Date().toISOString();S.demandPage=Number(result.pagination?.page||S.demandPage);const valid=new Set((result.selection_index||[]).map(r=>sid(r.id)));S.selectedPOs=S.selectedPOs.filter(id=>valid.has(id));updateSelection();S.poExpanded.clear();S.poCache.clear();if(S.view==='new'&&S.method==='choose'&&S.step===1)render();}
    finally {loading('demand',false);showDraftStatus();}
  }
  async function loadStockScope() {
    loading('stock',true,'Checking eligible item stock…');
    try {const result=await api('/stock-summary',{method:'POST',data:scopeBody(),readKey:'stock-scope'});if(!result)return;S.stockScope=result;const available=(result.areas||[]).map(a=>sid(a.id));S.areaPriority=S.areaPriority.filter(id=>available.includes(id));available.forEach(id=>{if(!S.areaPriority.includes(id))S.areaPriority.push(id);});if(S.method==='choose'){const ids=new Set((result.items||[]).map(i=>sid(i.id)));Object.keys(S.itemLimits).forEach(id=>{if(!ids.has(id))delete S.itemLimits[id];});for(const i of result.items||[]){const id=sid(i.id);if(S.itemLimits[id]===undefined)S.itemLimits[id]=sid(i.effective_limit??0);}}if(S.view==='new'&&S.step===2)render();}
    finally {loading('stock',false);}
  }
  async function loadPlans({openDefault=false}={}) {
    loading('plans',true,'Loading saved allocations…');
    try {const result=await api('/plans?'+query({page:S.plansPage,per_page:S.plansSize,q:S.plansQuery}),{readKey:'plans'});if(!result)return;S.plans=result.plans||[];S.plansPagination=result.pagination||{page:S.plansPage,per_page:S.plansSize,total:result.total??S.plans.length};S.plansPage=Number(S.plansPagination.page||1);if(openDefault&&!S.activePlan){const first=S.plans.find(p=>!p.legacy&&!p.is_legacy);if(first)S.activePlan=sid(first.id);}if(S.view==='saved')render();if(openDefault&&S.activePlan)await loadPlan(S.activePlan,'saved');}
    finally{loading('plans',false);}
  }
  async function loadPlan(id=plan()?.id,view=S.view) {
    if(!id)return;const parameters=view==='saved'?{page:S.savedPage,per_page:S.savedSize,q:S.savedQuery,item_id:S.savedItem,pending_only:true}:{page:S.reviewPage,per_page:S.reviewSize,q:S.reviewQuery,item_id:S.reviewItem,allocated_only:S.reviewAllocated};const ordering=(view==='saved'?S.savedSort:S.reviewSort).split(':');parameters.sort=ordering[0];parameters.direction=ordering[1];
    loading('plan',true,'Refreshing allocation lines and balances…');
    try {const data=await api('/plans/'+encodeURIComponent(sid(id))+'?'+query(parameters),{readKey:'plan-'+view});if(!data)return;adoptResult(data,view);if(view==='saved')S.savedPage=Number(data.pagination?.page||1);else S.reviewPage=Number(data.pagination?.page||1);if(S.view===view){render();if(S.removedOpen)await loadRemoved();}}
    finally {loading('plan',false);}
  }
  async function loadRemoved() {
    if(!plan())return;const planId=sid(plan().id);loading('removed',true,'Loading removed-line history…');
    try {const data=await api('/plans/'+encodeURIComponent(planId)+'?'+query({removed_only:true,page:S.removedPage,per_page:S.removedSize}),{readKey:'removed'});if(!data||planId!==sid(plan()?.id))return;S.removed=data;S.removedPage=Number(data.pagination?.page||1);render();}
    finally {loading('removed',false);}
  }
  async function refreshAfterMutation(id,view,{plans=false,label='The allocation was updated.'}={}) {
    const requests=[loadPlan(id,view)];if(plans)requests.push(loadPlans());const results=await Promise.allSettled(requests),failed=results.find(r=>r.status==='rejected');
    if(failed)notify(label+' Some displayed details could not be refreshed. Use Refresh to load the current plan. '+failed.reason.message,'warning');
  }
  async function expandPO(id) {
    if(!canUseDemand())throw new Error('Press Enter in PO Search to check current demand before expanding a PO.');
    id=sid(id);if(S.poExpanded.has(id)){S.poExpanded.delete(id);render();return;}S.poExpanded.add(id);render();if(S.poCache.has(id))return;
    try{const data=await api('/po-lines',{method:'POST',readKey:'po-'+id,data:{po_id:id,filters:S.filters,selected_item_ids:S.selectedItems}});if(data){S.poCache.set(id,data);if(S.step===1&&S.method==='choose')render();}}
    catch(e){S.poExpanded.delete(id);render();throw e;}
  }
  async function expandBatches(id) {
    id=sid(id);if(S.expanded.has(id)){S.expanded.delete(id);render();return;}S.expanded.add(id);render();if(S.batchCache.has(id))return;const planId=sid(plan().id);
    try{const data=await api('/plans/'+encodeURIComponent(planId)+'/lines/'+encodeURIComponent(id)+'/batches',{readKey:'batches-'+id});if(data&&planId===sid(plan()?.id)){S.batchCache.set(id,data);render();}}
    catch(e){S.batchCache.set(id,{error:e.message});render();}
  }
  function validateRules() {
    const keys=S.method==='excel'?['min_shelf_life']:['min_shelf_life','coverage_percent','distribution_percent','small_line_threshold'];
    for(const key of keys){const value=String(S.rules[key]),valid=key==='small_line_threshold'?/^\d+$/.test(value):/^\d+(?:\.\d+)?$/.test(value);if(!valid||Number(value)<0||(key!=='small_line_threshold'&&Number(value)>100)||(key==='small_line_threshold'&&Number(value)>2147483647)){const n=$('aa298Rule_'+key);n?.focus();throw new Error(key==='small_line_threshold'?'Enter a valid whole quantity for Complete Small Lines.':'Enter a percentage from 0 to 100 for each allocation rule.');}}
    if(S.method==='choose')for(const [id,value] of Object.entries(S.itemLimits)){if(!/^\d+$/.test(String(value))){$('aa298Limit_'+idAttr(id))?.focus();throw new Error('Enter a whole quantity of zero or more for each item allocation limit.');}}
  }
  async function calculate() {
    if(!edit())return;if(S.method==='choose'&&!canUseDemand())throw new Error('Press Enter in PO Search to apply the filters and check current demand before continuing.');validateRules();if(S.method==='choose'&&!S.selectedPOs.length)throw new Error('Select at least one eligible PO before allocating.');if(S.method==='excel')return;
    await mutate('Allocating eligible stock…',async()=>{const body=scopeBody();if(S.draft?.plan&&!S.draft.plan.saved){body.plan_id=sid(S.draft.plan.id);body.version=S.draft.plan.version;}const data=await api('/calculate',{method:'POST',data:body,timeout:120000});if(!data)return;adoptResult(data,'new');S.dirty=false;S.step=3;S.reviewPage=1;S.reviewQuery='';delete S.resultDraft.new;S.reviewItem='';S.reviewAllocated=false;S.reviewSort='schedule:asc';S.removedOpen=false;S.rowErrors.clear();render();if(!data.pagination||Number(data.pagination.per_page)!==S.reviewSize)await loadPlan(data.plan.id,'new');toast('Allocation ready','Review the proposed quantities and all selected batches before saving.');});
  }
  async function reallocate() {
    if(!edit()||!plan())return;if(S.view==='new'&&S.dirty){await calculate();return;}
    const id=sid(plan().id),version=plan().version,view=S.view;
    await mutate('Reallocating remaining eligible stock…',async()=>{const data=await api('/plans/'+encodeURIComponent(id)+'/recalculate',{method:'POST',data:{version},timeout:120000});if(data?.plan)adoptResult(data,view);render();toast('Remaining stock reallocated','Removed lines remain excluded. Review the updated quantities and batches.');await refreshAfterMutation(id,view,{plans:view==='saved'});});
  }
  async function removeLines(ids) {
    if(!edit()||!plan()||!ids.length)return;const id=sid(plan().id),view=S.view;
    await mutate('Removing pending allocation lines…',async()=>{const data=await api('/plans/'+encodeURIComponent(id)+'/remove',{method:'POST',data:{line_ids:ids.map(sid),version:plan().version}});if(data?.plan)adoptResult(data,view);S.selectedRows.clear();render();toast(ids.length===1?'Pending line removed':'Pending lines removed','The released plan balance is available to Reallocate Remaining.');await refreshAfterMutation(id,view,{plans:view==='saved'});});
  }
  async function restoreLine(id) {
    if(!edit()||!plan())return;const planId=sid(plan().id),view=S.view;
    await mutate('Restoring the removed line…',async()=>{const data=await api('/plans/'+encodeURIComponent(planId)+'/restore',{method:'POST',data:{line_ids:[sid(id)],version:plan().version}});if(data?.plan)adoptResult(data,view);render();toast('Line restored','Review the current quantity and use Reallocate Remaining to update the plan.');await refreshAfterMutation(planId,view,{plans:view==='saved'});});
  }
  async function toRules() {if(S.method==='choose'&&!canUseDemand())throw new Error('Press Enter in PO Search to apply the filters and check current demand before continuing.');if(S.method==='choose'&&!S.selectedPOs.length)throw new Error('Select at least one eligible PO before setting allocation rules.');if(S.method==='excel')return;window.ApexBrowserCache?.unwatch?.(base+'/demand');S.step=2;render();await loadStockScope();}
  async function setView(view) {
    if(S.mutation)return;if(view==='new'&&!edit())return;closeDialog();if(view==='saved')window.ApexBrowserCache?.unwatch?.(base+'/demand');S.view=view;S.selectedRows.clear();S.expanded.clear();S.removed=null;S.removedOpen=false;notify('');render();if(view==='saved')await loadPlans({openDefault:!S.saved});
  }
  function openDialog(kind,title,body,footer='',wide=false) {
    const d=$('aa298Dialog');if(!d.open)S.origin=document.activeElement;S.modal={kind,...(typeof kind==='object'?kind:{})};d.classList.toggle('aa-wide',wide);
    $('aa298DialogContent').innerHTML=`<div class="aa-dialog-head"><h2 id="aa298DialogTitle">${esc(title)}</h2><button type="button" class="aa-icon-button" id="aa298DialogClose" data-action="close-dialog" aria-label="Close dialog">${icon('close','small')}</button></div><div class="aa-dialog-body">${body}<p class="aa-form-error" id="aa298DialogError" role="alert"></p></div><div class="aa-dialog-foot">${footer||'<button type="button" class="aa-btn" id="aa298DialogDone" data-action="close-dialog">Close</button>'}</div>`;
    if(!d.open)d.showModal();const focus=d.querySelector('[autofocus]');if(focus)focus.focus();
  }
  function closeDialog(){const d=$('aa298Dialog');if(d.open)d.close();S.modal=null;const origin=S.origin;S.origin=null;if(origin?.isConnected)origin.focus();}
  function rulesHelp() {
    openDialog('help','How allocation works',`<p class="aa-sub">Both methods use the earliest-expiring eligible batches first.</p><h3 class="aa-top-gap">Choose POs</h3><p class="aa-help">Filter open demand, select matching items and POs, then set rules, item limits and area priority. The first pass follows area priority and the earliest schedules within each area. The second pass follows earliest due dates across all selected areas.</p><div class="aa-dialog-info">The first-pass target is the largest of the coverage gap, the initial distribution quantity and full remaining quantity for an eligible small line. It is capped at operational remaining demand, available stock and the item limit.</div><h3 class="aa-top-gap">Excel</h3><p class="aa-help">Upload demand and stock with the full item names. Use Excel dates or DD-MM-YYYY. Lower priority numbers come first. Ties follow file order. Each line can draw from multiple batches. Blank settings allow partial fills up to the full request from all unexpired batches.</p><p class="aa-help">Minimum ASN Qty applies to the original quantity on each PO line. At or below the entered quantity, the entire line must be available or it is skipped. Only larger lines use percentage distribution and share excess stock. Leave blank or enter 0 to disable this rule. A GL split may still produce a smaller ASN.</p><p class="aa-help">Stock Distribution sets the first target for eligible lines. Leave blank or use 100% for priority only. Use 0% to allocate nothing. For a percentage between 0 and 100, include Area on every positive PO line. Remaining stock covers the same share of each area’s unmet demand for that item. Each area’s share is split proportionally among its lines. Whole-piece ties follow the order in your file.</p><p class="aa-help">Mixed lines split when the batches with at least 66% shelf life supply both 100 pieces and 30% of the allocation. Otherwise the entire mixed group needs a GL. Allocate downloads a report only. It creates no bookings, stock movements or letters.</p><h3 class="aa-top-gap">Save and confirm · Choose POs</h3><p class="aa-help">Saving keeps a pending plan. Set each line’s ASN choice and future delivery date in Saved Allocations. Confirming a line rechecks current demand and stock, then creates its booking and reservation. Removed and confirmed lines remain in history and the full Excel report.</p>`);
  }
  function saveDialog() {
    if(!canSave())return;openDialog('save','Save allocation',`<p class="aa-sub">Save ${num(plan().pending_count)} positively allocated PO lines and their batches. Zero-quantity lines remain in review history only.</p><div class="aa-field aa-top-gap"><label for="aa298PlanName">Allocation name</label><input id="aa298PlanName" type="text" maxlength="100" value="${esc(plan()?.name||'')}" placeholder="Enter a name for this allocation" required autofocus></div><div class="aa-dialog-info">Saving does not book the lines. Configure ASN and delivery dates in Saved Allocations, then confirm the lines when ready.</div>`,`<button type="button" class="aa-btn" data-action="close-dialog">Cancel</button><button type="button" class="aa-btn aa-primary" id="aa298SaveConfirm" data-action="save-confirm">${icon('save','small')}Save pending plan</button>`);
  }
  async function savePlan() {
    const name=$('aa298PlanName')?.value.trim();if(!name){$('aa298DialogError').textContent='Enter an allocation name.';$('aa298PlanName').focus();return;}if(S.dirty||plan()?.requires_recalculation)throw new Error('Recalculate the changed demand or rules before saving.');if(!canSave())throw new Error('Allocate a positive quantity to at least one PO line before saving.');const id=sid(plan().id);
    await mutate('Saving the pending allocation…',async()=>{const data=await api('/plans/'+encodeURIComponent(id)+'/save',{method:'POST',data:{name,version:plan().version}});closeDialog();S.view='saved';S.activePlan=id;S.savedPage=1;S.savedQuery='';delete S.resultDraft.saved;S.savedItem='';S.saved=null;S.draft=null;S.dirty=false;S.step=1;S.method=null;if(data?.plan)adoptResult(data,'saved');render();toast('Pending allocation saved','Set booking details, then confirm each line when ready.');await refreshAfterMutation(id,'saved',{plans:true,label:'The pending allocation was saved.'});});
  }

  function asnDialog(id) {
    const r=line(id);if(!r||!canEditRow(r))return;const asn=r.asn||{},existing=!!(asn.existing||asn.id);
    openDialog('asn','ASN booking details',`<div class="aa-dialog-context"><strong>${esc(r.po_number)} · Line ${esc(r.line_number)}</strong>${esc(r.item_name)}<br>Allocated quantity: <b>${num(r.allocated_qty)}</b></div><div class="aa-dialog-fields"><div class="aa-field aa-full"><label for="aa298ASNNumber">ASN number</label><input id="aa298ASNNumber" type="text" maxlength="120" value="${esc(asn.number||'')}" placeholder="Enter ASN number" autocomplete="off" autofocus></div><div class="aa-field"><label for="aa298ASNStatus">ASN status</label><select id="aa298ASNStatus"${disabled(existing)}><option value="New"${String(asn.status||'New').toLowerCase()==='new'?' selected':''}>New</option><option value="Approved"${String(asn.status).toLowerCase()==='approved'?' selected':''}>Approved</option></select></div><div class="aa-field"><span class="aa-field-label">Delivery date</span><span class="aa-help">${r.delivery_date?date(r.delivery_date):'Set the date on the pending line.'}</span></div></div><div class="aa-dialog-info">${existing?'This line uses an existing ASN. Its status and applicable delivery date are preserved.':'If this ASN already exists, its status and applicable delivery date will be used.'} Applying details prepares the pending line for confirmation.</div>`,`<button type="button" class="aa-btn" id="aa298ASNCancel" data-action="close-dialog">Cancel</button><button type="button" class="aa-btn aa-primary" id="aa298ASNApply" data-action="asn-apply">Apply ASN details</button>`);
    S.modal.lineId=sid(id);S.modal.originalASN=clone(asn);
  }
  async function saveBooking(id,changes,{close=false}={}) {
    const r=line(id);if(!r||!canEditRow(r))return;const planId=sid(plan().id);const body={version:plan().version,asn:{enabled:!!r.asn?.enabled,number:r.asn?.number||'',status:r.asn?.status||'New'},delivery_date:r.delivery_date||'',...changes};
    await mutate('Saving pending booking details…',async()=>{const data=await api('/plans/'+encodeURIComponent(planId)+'/lines/'+encodeURIComponent(sid(id))+'/booking',{method:'POST',data:body});S.rowErrors.delete(sid(id));if(close)closeDialog();if(data?.plan)adoptResult(data,'saved');render();await refreshAfterMutation(planId,'saved',{label:'The pending booking details were saved.'});});
  }
  async function applyASN() {
    const id=S.modal?.lineId,number=$('aa298ASNNumber')?.value.trim(),status=$('aa298ASNStatus')?.value||'New';if(!id)return;
    if(!number){$('aa298DialogError').textContent='Enter the ASN number.';$('aa298ASNNumber').focus();return;}
    await saveBooking(id,{asn:{enabled:true,number,status}},{close:true});toast('ASN details saved','Review the delivery date before confirming the line.');
  }
  function requestKey() {if(crypto.randomUUID)return crypto.randomUUID();const bytes=new Uint8Array(24);crypto.getRandomValues(bytes);return Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('');}
  async function confirmLine(id) {
    const r=line(id);if(!r||!canConfirm(r))return;const planId=sid(plan().id),rowId=sid(id),dateInput=$('aa298Delivery_'+idAttr(id)),enteredDate=dateInput?.value||r.delivery_date||'';
    if(!enteredDate||enteredDate<=String(C.business_date)){S.rowErrors.set(rowId,'Choose a delivery date after '+date(C.business_date)+'.');render();$('aa298Delivery_'+idAttr(id))?.focus();return;}
    if(r.asn?.enabled&&!r.asn.number){asnDialog(id);return;}
    if(enteredDate!==r.delivery_date){await saveBooking(id,{delivery_date:enteredDate});}
    const live=line(id);if(!live)return;const keyId=planId+':'+rowId+':'+sid(plan().version);if(!S.confirmKeys.has(keyId))S.confirmKeys.set(keyId,requestKey());const key=S.confirmKeys.get(keyId),version=plan().version,asn=!!live.asn?.enabled;
    try {await mutate('Confirming the booking and reserving stock…',async()=>{const data=await api('/plans/'+encodeURIComponent(planId)+'/lines/'+encodeURIComponent(rowId)+'/confirm',{method:'POST',data:{version,request_key:key},timeout:120000});if(!data)return;S.rowErrors.delete(rowId);if(data.plan){const previous=S.saved,partial=previous?{...data,rows:previous.rows.filter(r=>sid(r.id)!==rowId),pagination:{...previous.pagination,total:Math.max(0,Number(previous.pagination?.total||0)-1)}}:data;adoptResult(partial,'saved');}else if(S.saved){S.saved.rows=S.saved.rows.filter(r=>sid(r.id)!==rowId);}render();const href=data.booking?.url||data.booking_url||data.destination_url||(asn?C.asn_url:C.schedule_url);toast('Booking confirmed',`${live.po_number} · Line ${live.line_number} · ${num(live.allocated_qty)} units`,href);await refreshAfterMutation(planId,'saved',{plans:true,label:'The booking was confirmed.'});});}
    catch(e){S.rowErrors.set(rowId,e.message);render();throw e;}
  }
  async function stockDialog(id,page=1,size=10) {
    const item=(S.stockScope?.items||[]).find(i=>sid(i.id)===sid(id))||(current()?.item_totals||[]).find(i=>sid(i.id??i.item_id)===sid(id));
    if(!S.modal||S.modal.kind!=='stock'||S.modal.itemId!==sid(id)){openDialog('stock','Eligible stock · '+(item?.name||item?.item_name||''),inlineLoading('Loading eligible batches…'),'',true);S.modal.itemId=sid(id);}const token=S.modal;
    const value=await api('/stock/'+encodeURIComponent(sid(id))+'?'+query({min_shelf_life:S.rules.min_shelf_life,page,per_page:size}),{readKey:'stock-detail'});if(!value||S.modal!==token)return;
    const stockRows=value.batches||value.rows||[];const body=`<p class="aa-help">Eligible stock at minimum ${pct(S.rules.min_shelf_life)} shelf life. Quantities are checked again when a line is confirmed.</p><div class="aa-table-wrap aa-top-gap"><table class="aa-table" id="aa298StockDetailTable"><thead><tr><th>Batch number</th><th>MFG</th><th>EXP</th><th>Warehouse / location</th><th class="aa-col-qty">Shelf life</th><th class="aa-col-qty">Available qty</th></tr></thead><tbody>${stockRows.map((b,i)=>`<tr id="aa298StockBatch_${idAttr(b.id||b.allocation_id||b.inventory_allocation_id||i)}"><td>${esc(b.batch_number??b.batch)}</td><td class="aa-col-date">${date(b.mfg_date??b.manufacturing_date)}</td><td class="aa-col-date">${date(b.exp_date??b.expiry_date)}</td><td>${esc(b.location_name??b.location??'—')}${b.warehouse_name||b.warehouse?`<span class="aa-item-code">${esc(b.warehouse_name||b.warehouse)}</span>`:''}</td><td class="aa-col-qty">${pct(b.shelf_life_percent??b.remaining_shelf_life_percent??b.shelf_life)}</td><td class="aa-col-qty aa-number">${num(b.available_qty??b.eligible_qty??b.quantity)}</td></tr>`).join('')||empty('No eligible stock','No available batch meets the selected shelf-life and inventory requirements.',6)}</tbody></table></div>${pager(value.pagination,'stock')}`;
    openDialog('stock','Eligible stock · '+(item?.name||item?.item_name||value.item?.name||''),body,'',true);S.modal.itemId=sid(id);S.modal.page=page;S.modal.size=size;
  }
  async function planHistory(page=1,size=10) {
    if(!plan())return;const id=sid(plan().id),name=plan().name||plan().reference;
    openDialog('history','Allocation history',inlineLoading('Loading complete allocation history…'),'',true);S.modal.planId=id;const token=S.modal;
    const data=await api('/plans/'+encodeURIComponent(id)+'?'+query({page,per_page:size,include_removed:true}),{readKey:'history'});if(!data||S.modal!==token)return;
    openDialog('history','Allocation history',`<div class="aa-dialog-context"><strong>${esc(name)}</strong>${num(data.plan?.pending_count)} pending · ${num(data.plan?.confirmed_count)} confirmed · ${num(data.removed_count)} removed · ${num(data.plan?.unallocated_count??0)} unallocated (not saved)</div><div class="aa-table-wrap"><table class="aa-table" id="aa298HistoryTable"><thead><tr><th>PO / line</th><th class="aa-col-item">Item</th><th class="aa-col-qty">Open qty</th><th class="aa-col-qty">Allocated qty</th><th class="aa-col-qty">PO coverage</th><th>State</th><th>Booking</th><th>Delivery date</th></tr></thead><tbody>${(data.rows||[]).map(r=>`<tr id="aa298History_${idAttr(r.id)}"><td><strong>${esc(r.po_number)}</strong><span class="aa-item-code">Line ${esc(r.line_number)}</span></td><td><span class="aa-item-title">${esc(r.item_name)}</span><span class="aa-item-code">${esc(r.item_code)}</span></td><td class="aa-col-qty aa-number">${num(r.open_qty)}</td><td class="aa-col-qty aa-number">${num(r.allocated_qty)}</td><td class="aa-col-qty">${coverageCell(r)}</td><td><span class="aa-badge ${r.state==='CONFIRMED'?'aa-success':r.state==='REMOVED'?'aa-warning':''}">${esc(r.state==='CONFIRMED'?'Confirmed':r.state==='REMOVED'?'Removed':r.state==='UNALLOCATED'?'Unallocated (not saved)':'Pending')}</span></td><td>${r.booking_url?`<a class="aa-text-button" href="${esc(r.booking_url)}">${esc(r.booking_reference||r.asn?.number||'Open booking')}</a>`:esc(r.booking_reference||r.asn?.number||'—')}</td><td>${date(r.delivery_date)}</td></tr>`).join('')||empty('No history lines','There are no lines in this allocation.',8)}</tbody></table></div>${pager(data.pagination,'history')}<p class="aa-help aa-top-gap">The full Excel report includes original quantities, confirmed bookings and removal history across every page.</p>`,`<button type="button" class="aa-btn" data-action="export">${icon('download','small')}Full Excel</button><button type="button" class="aa-btn aa-primary" data-action="close-dialog">Close</button>`,true);S.modal.planId=id;S.modal.page=page;S.modal.size=size;
  }
  async function deletePendingDialog() {
    if(!edit())return;const id=S.activePlan;openDialog('delete','Delete all pending',inlineLoading('Checking actual pending line counts…'));
    const result=await Promise.allSettled([id?api('/pending-count?'+query({scope:'current',plan_id:id}),{readKey:'pending-current'}):Promise.resolve({count:0}),api('/pending-count?scope=all',{readKey:'pending-all'})]);if(S.modal?.kind!=='delete')return;
    for(const r of result)if(r.status==='rejected')throw r.reason;
    const currentCount=Number(result[0].value?.count??result[0].value?.pending_count??0),allCount=Number(result[1].value?.count??result[1].value?.pending_count??0),scope=id?'current':'all';
    openDialog('delete','Delete all pending',`<p class="aa-sub">Choose the saved allocations whose unconfirmed lines should be removed. The counts include every page and item.</p><div class="aa-top-gap"><label class="aa-scope-choice"><input type="radio" id="aa298DeleteCurrent" name="aa298DeleteScope" value="current" data-change="delete-scope"${checked(scope==='current')}${disabled(!id)}><span class="aa-grow"><strong>Current saved allocation</strong><small>${esc(S.saved?.plan?.name||'Select a saved allocation first')}</small></span><strong id="aa298DeleteCurrentCount">${num(currentCount)}</strong></label><label class="aa-scope-choice"><input type="radio" id="aa298DeleteAll" name="aa298DeleteScope" value="all" data-change="delete-scope"${checked(scope==='all')}><span class="aa-grow"><strong>All authorized saved allocations</strong><small>All pending lines in plans you may manage</small></span><strong id="aa298DeleteAllCount">${num(allCount)}</strong></label></div><div class="aa-field aa-top-gap"><label for="aa298DeleteReason">Reason <span class="aa-muted">(optional)</span></label><input type="text" id="aa298DeleteReason" maxlength="300" placeholder="Reason for removal"></div><div class="aa-notice aa-warning aa-top-gap"><span><strong id="aa298DeleteAffected">${num(scope==='current'?currentCount:allCount)}</strong> pending lines will be removed. Confirmed bookings and allocation history are preserved.</span></div>`,`<button type="button" class="aa-btn" data-action="close-dialog">Cancel</button><button type="button" class="aa-btn aa-danger-button" id="aa298DeleteConfirm" data-action="delete-pending-confirm"${disabled(!(scope==='current'?currentCount:allCount))}>Delete pending lines</button>`);
    S.modal.counts={current:currentCount,all:allCount};S.modal.planId=id;S.modal.scope=scope;S.modal.requestKey=requestKey();
  }
  async function deletePending() {
    if(S.modal?.kind!=='delete')return;const scope=S.modal.scope,id=S.modal.planId,count=S.modal.counts[scope],key=S.modal.requestKey,reason=$('aa298DeleteReason').value.trim();if(!count)return;
    try{await mutate('Removing all pending lines in the selected scope…',async()=>{const result=await api('/delete-pending',{method:'POST',data:{scope,plan_id:id,expected_count:count,request_key:key,reason}});closeDialog();S.selectedRows.clear();S.savedPage=1;if(S.saved&&(scope==='all'||sid(S.saved.plan.id)===sid(id))){S.saved.rows=[];S.saved.pagination={...S.saved.pagination,page:1,pages:1,total:0};S.saved.plan.pending_count=0;}render();toast('Pending lines removed',`${num(result.affected_count??result.removed_count??count)} lines removed. Confirmed bookings are preserved.`);if(S.activePlan)await refreshAfterMutation(S.activePlan,'saved',{plans:true,label:'The pending lines were removed.'});else{const results=await Promise.allSettled([loadPlans()]);if(results[0].status==='rejected')notify('The pending lines were removed. Refresh Saved Allocations to load the updated counts.','warning');}});}
    catch(e){if(e.status===409){await deletePendingDialog();const error=$('aa298DialogError');if(error)error.textContent=e.message+' Review the refreshed counts before confirming.';}throw e;}
  }
  function moveArea(id,direction,target=null) {
    const from=S.areaPriority.indexOf(sid(id)),to=target===null?from+direction:S.areaPriority.indexOf(sid(target));if(from<0||to<0||to>=S.areaPriority.length||from===to)return;S.areaPriority.splice(from,1);S.areaPriority.splice(to,0,sid(id));markDirty();render();$('aa298Area'+(direction<0?'Up':'Down')+'_'+idAttr(id))?.focus();
  }
  async function changePage(kind,page,size) {
    page=Math.max(1,Number(page)||1);
    if(kind==='demand'){window.ApexBrowserCache?.unwatch?.(base+'/demand');S.demandPage=page;if(size)S.demandSize=size;await loadDemand();}
    else if(kind==='plans'){S.plansPage=page;if(size)S.plansSize=size;await loadPlans();}
    else if(kind==='review'){S.reviewPage=page;if(size)S.reviewSize=size;await loadPlan(S.draft?.plan?.id,'new');}
    else if(kind==='saved'){S.savedPage=page;if(size)S.savedSize=size;await loadPlan(S.activePlan,'saved');}
    else if(kind==='removed'){S.removedPage=page;if(size)S.removedSize=size;await loadRemoved();}
    else if(kind==='stock'&&S.modal?.kind==='stock')await stockDialog(S.modal.itemId,page,size||S.modal.size);
    else if(kind==='history'&&S.modal?.kind==='history')await planHistory(page,size||S.modal.size);
  }

  async function applyFilters() {
    window.ApexBrowserCache?.unwatch?.(base+'/demand');S.requestControllers.get('filter-options')?.abort();S.requestTickets.set('filter-options',(S.requestTickets.get('filter-options')||0)+1);
    if(hasDraftFilters()){S.filters=clone(S.filterDraft);S.selectedItems=S.selectedItemsDraft===null?null:[...S.selectedItemsDraft];S.stockScope=null;S.demandPage=1;S.itemShown=18;S.selectedPOs=[];markDirty();}
    S.demandCommitted=true;notify('');await loadDemand();
  }
  async function action(button) {
    const a=button.dataset.action,id=button.dataset.id;if(!a||button.disabled)return;if(S.mutation&&a!=='close-dialog')return;
    if(a==='nav'){await setView(button.dataset.view);return;}
    if(a==='help'){rulesHelp();return;}
    if(a==='close-dialog'){if(!S.mutation)closeDialog();return;}
    if(a==='new-plan'){resetNew();S.view='new';render();return;}
    if(a==='method'){if(!edit()||(S.method==='excel'&&button.dataset.method==='excel'))return;if(S.method!==button.dataset.method){resetNew();S.method=button.dataset.method;}S.step=1;render();return;}
    if(a==='step'){const step=Number(button.dataset.step);if(step===2){await toRules();return;}S.step=step;render();return;}
    if(a==='filter-all'||a==='filter-none'){const field=button.dataset.field;S.filterDraft[field]=a==='filter-all'?null:[];if(S.filterDraft.excluded_filters)delete S.filterDraft.excluded_filters[field];$('aa298PickerValues_'+field).innerHTML=pickerValues(field);$('aa298PickerText_'+field).textContent=pickerLabel(field);markDirty();invalidateOptions();return;}
    if(a==='clear-filters'){S.filterDraft=filters();S.optionDraft={};S.optionSearch={};S.options=clone(S.initialOptions);S.selectedItemsDraft=null;markDirty();render();invalidateOptions();return;}
    if(a==='more-items'){S.itemShown+=30;render();return;}
    if(a==='clear-po-selection'){S.selectedPOs=[];S.stockScope=null;markDirty();updateSelection();render();return;}
    if(a==='expand-po'){await expandPO(id);return;}
    if(a==='to-rules'){await toRules();return;}
    if(a==='refresh-stock'){validateRules();await loadStockScope();return;}
    if(a==='area-up'||a==='area-down'){moveArea(id,a==='area-up'?-1:1);return;}
    if(a==='calculate'){await calculate();return;}
    if(a==='reallocate'){await reallocate();return;}
    if(a==='page'){await changePage(button.dataset.kind,button.dataset.page);return;}
    if(a==='expand-batches'){await expandBatches(id);return;}
    if(a==='stock'){await stockDialog(id);return;}
    if(a==='remove-line'){await removeLines([id]);return;}
    if(a==='remove-selected'){await removeLines([...S.selectedRows]);return;}
    if(a==='restore-line'){await restoreLine(id);return;}
    if(a==='filter-balance'){
      $('aa298ResultItem').value=sid(id);rememberResultDraft();
      $('aa298ResultSearch').focus();return;
    }
    if(a==='refresh-plan'){await loadPlan();if(S.view==='saved')await loadPlans();return;}
    if(a==='save-dialog'){saveDialog();return;}
    if(a==='save-confirm'){await savePlan();return;}
    if(a==='open-plan'){S.activePlan=sid(id);S.saved=null;S.savedPage=1;S.savedQuery='';delete S.resultDraft.saved;S.savedItem='';S.selectedRows.clear();S.expanded.clear();S.removed=null;S.removedOpen=false;S.rowErrors.clear();render();await loadPlan(id,'saved');return;}
    if(a==='asn-dialog'){asnDialog(id);return;}
    if(a==='asn-apply'){await applyASN();return;}
    if(a==='confirm'){await confirmLine(id);return;}
    if(a==='plan-history'){await planHistory();return;}
    if(a==='delete-pending-dialog'){await deletePendingDialog();return;}
    if(a==='delete-pending-confirm'){await deletePending();return;}
    if(a==='excel-template-new'){
      const key=button.dataset.kind;
      if(!edit()||S.method!=='excel'||S.view!=='new'||!['po','stock'].includes(key))return;
      await download('/excel/template/'+key,key==='po'?'PO_Requirements.xlsx':'Available_Stock.xlsx');return;
    }
    if(a==='excel-reset'){excel=emptyExcel();notify('');render();return;}
    if(a==='excel-allocate'){await allocateExcel();return;}
    if(a==='excel-prev'||a==='excel-next'){
      excel.page+=a==='excel-next'?1:-1;
      $('aa298ExcelResults').innerHTML=excelResults();return;
    }
    if(a==='export'){if(!plan())return;await download('/plans/'+encodeURIComponent(sid(plan().id))+'/export','APEX_Allocation.xlsx');return;}
    if(a==='gl'){if(!plan())return;await download('/plans/'+encodeURIComponent(sid(plan().id))+'/lines/'+encodeURIComponent(sid(id))+'/gl','APEX_Guarantee_Letter.pdf');return;}
  }
  async function submit(form) {
    if(S.mutation)return;
    if(form.id==='aa298DemandForm')await applyFilters();
    
    else if(form.id==='aa298ItemSearchForm'){S.itemDraft=$('aa298ScopeItemSearch').value;S.itemSearch=S.itemDraft.trim();S.itemShown=18;render();}
    else if(form.id==='aa298ResultSearchForm'){
      const draft=rememberResultDraft();
      if(S.view==='saved'){
        S.savedQuery=draft.query.trim();S.savedItem=draft.item;S.savedPage=1;
      }else{
        S.reviewQuery=draft.query.trim();S.reviewItem=draft.item;S.reviewAllocated=draft.allocated;S.reviewPage=1;
      }
      await loadPlan();
    }
    else if(form.id==='aa298PlanSearchForm'){S.plansDraft=$('aa298PlanSearch').value;S.plansQuery=S.plansDraft.trim();S.plansPage=1;await loadPlans();}
  }
  function rememberResultDraft(){
    const draft={query:$('aa298ResultSearch').value,item:$('aa298ResultItem').value,allocated:!!$('aa298AllocatedOnly')?.checked};
    S.resultDraft[S.view]=draft;
    return draft;
  }
  function inputChanged(target) {
    if(S.mutation)return;
    if(target.dataset.excelValue){
      if(target.dataset.excelValue==='distribution'&&excel.mappings.po){
        const pct=Number(target.value);
        if(excel.mappings.po.fields.includes('Area')!==(pct>0&&pct<100)){
          delete excel.mappings.po;
          $('aa298Map_po_0')?.closest('.aa-excel-mapping')?.remove();
        }
      }
      excel.values[target.dataset.excelValue]=target.value;
      if(target.dataset.excelValue==='minimum_asn_qty')checkExcelMinimum();
      clearExcelResults();return;
    }
    if(target.id==='aa298ResultSearch')rememberResultDraft();
    if(target.id==='aa298ScopeItemSearch')S.itemDraft=target.value;
    if(target.id==='aa298PlanSearch')S.plansDraft=target.value;
    if(target.dataset.filter){S.filterDraft[target.dataset.filter]=target.type==='checkbox'?target.checked:target.value;markDirty();invalidateOptions();}
    if(target.dataset.optionSearch){const field=target.dataset.optionSearch;S.optionDraft[field]=target.value;invalidateOptions();}
    if(target.dataset.rule){S.rules[target.dataset.rule]=target.value;markDirty();}
    if(target.dataset.limit){S.itemLimits[target.dataset.limit]=target.value.trim();const n=$('aa298IncludeLimit_'+idAttr(target.dataset.limit));if(n)n.checked=positive(target.value);markDirty();}
    if(target.id==='aa298ASNNumber'&&S.modal?.kind==='asn'){const original=S.modal.originalASN||{};$('aa298ASNStatus').disabled=!!(original.existing||original.id)&&target.value.trim()===original.number;}
  }
  async function changed(target) {
    if(S.mutation)return;const change=target.dataset.change;
    if(target.dataset.excelFile){
      const key=target.dataset.excelFile, file=target.files?.[0];
      if(!file)return;
      clearExcelResults();delete excel.mappings[key];excel.files[key]=file;render();return;
    }
    if(target.dataset.mapFile){
      excel.mappings[target.dataset.mapFile].columns[target.dataset.mapField]=target.value;
      clearExcelResults();return;
    }
    if(target.dataset.filterOption){const field=target.dataset.filterOption,id=sid(target.value);if(S.filterDraft[field]===null){const excluded=S.filterDraft.excluded_filters||(S.filterDraft.excluded_filters={}),values=excluded[field]||[];const next=target.checked?values.filter(x=>x!==id):[...new Set([...values,id])];if(next.length)excluded[field]=next;else delete excluded[field];}else{const values=S.filterDraft[field]||[];S.filterDraft[field]=target.checked?[...new Set([...values,id])]:values.filter(x=>x!==id);}$('aa298PickerText_'+field).textContent=pickerLabel(field);markDirty();invalidateOptions();return;}
    if(target.dataset.bookingDate){const id=target.dataset.bookingDate,value=target.value;try{await saveBooking(id,{delivery_date:value});}catch(e){S.rowErrors.set(sid(id),e.message);const input=$('aa298Delivery_'+idAttr(id));if(input)input.value=value;throw e;}return;}
    if(target.dataset.rule==='min_shelf_life'){if(/^\d+(?:\.\d+)?$/.test(String(S.rules.min_shelf_life))&&Number(S.rules.min_shelf_life)<=100)await loadStockScope();return;}
    if(change==='scope-item'){let ids=S.selectedItemsDraft===null?(S.demand?.items||[]).map(i=>sid(i.id)):[...S.selectedItemsDraft];ids=target.checked?[...new Set([...ids,sid(target.value)])]:ids.filter(id=>id!==sid(target.value));S.selectedItemsDraft=ids;markDirty();showDraftStatus();return;}
    if(change==='all-scope-items'){S.selectedItemsDraft=target.checked?null:[];markDirty();render();return;}
    if(change==='po'||change==='all-pos'){if(!canUseDemand())return;const currentIds=new Set(S.selectedPOs),ids=change==='po'?[sid(target.value)]:(S.demand?.all_matching_po_ids||[]).map(sid);for(const id of ids)target.checked?currentIds.add(id):currentIds.delete(id);S.selectedPOs=[...currentIds];S.stockScope=null;markDirty();updateSelection();render();return;}
    if(change==='limit-item'){const i=(S.stockScope?.items||[]).find(i=>sid(i.id)===sid(target.value));S.itemLimits[sid(target.value)]=target.checked?sid(i?.maximum_limit??i?.effective_limit??0):'0';markDirty();render();return;}
    if(change==='line'||change==='all-rows'){const ids=change==='line'?[sid(target.value)]:rows().filter(canEditRow).map(r=>sid(r.id));for(const id of ids)target.checked?S.selectedRows.add(id):S.selectedRows.delete(id);render();return;}
    if(change==='result-item'||change==='allocated-only'){rememberResultDraft();return;}
    if(change==='result-sort'){if(S.view==='saved'){S.savedSort=target.value;S.savedPage=1;}else{S.reviewSort=target.value;S.reviewPage=1;}await loadPlan();return;}
    if(change==='asn'){const r=line(target.value);if(!r)return;const enabled=target.checked;target.checked=!!r.asn?.enabled;if(enabled)asnDialog(target.value);else await saveBooking(target.value,{asn:{enabled:false,number:'',status:'New'}});return;}
    if(change==='delete-scope'&&S.modal?.kind==='delete'){S.modal.scope=target.value;const count=S.modal.counts[target.value];$('aa298DeleteAffected').textContent=num(count);$('aa298DeleteConfirm').disabled=!count;}
  }
  function stableControls(container) {
    for(const input of container.querySelectorAll('input[type="search"]')){
      window.ApexEnter.bind(input,()=>{
        if(S.mutation)return;
        const field=input.dataset.optionSearch;
        if(field){
          S.optionDraft[field]=input.value;S.optionSearch[field]=input.value.trim();
          run(loadFilterOptions(field));
          return;
        }
        if(input.id==='aa298POSearch')S.filterDraft.po_search=input.value;
        input.form?.requestSubmit();
      });
    }
    const used=new Map();container.querySelectorAll('button,input,select,summary').forEach(n=>{if(n.id)return;const key=[n.dataset.action||n.dataset.change||n.type||n.tagName.toLowerCase(),n.dataset.id||n.dataset.field||n.dataset.kind||n.name||''].filter(Boolean).map(idAttr).join('_'),count=used.get(key)||0;used.set(key,count+1);n.id='aa298Control_'+idAttr(container.id||'Dialog')+'_'+key+(count?'_'+count:'');});
  }
  for(const host of [root,$('aa298Dialog')]){
    host.addEventListener('click',event=>{const button=event.target.closest('[data-action]');if(!button||!host.contains(button))return;event.preventDefault();run(action(button));});
    host.addEventListener('submit',event=>{event.preventDefault();run(submit(event.target));});
    host.addEventListener('input',event=>inputChanged(event.target));
    host.addEventListener('change',event=>run(changed(event.target)));
    host.addEventListener('keydown',event=>{const target=event.target;if(target.dataset.size&&event.key==='Enter'){event.preventDefault();const value=target.value.trim(),size=Number(value),maximum=Number(C.max_page_size||1000);if(!/^\d+$/.test(value)||size<1||size>maximum){notify('Enter a page size between 1 and '+maximum+'.','warning');target.focus();return;}notify('');run(changePage(target.dataset.size,1,size));}else if(event.key==='Enter'&&target.id==='aa298PlanName'){event.preventDefault();run(savePlan());}else if(event.key==='Enter'&&target.id==='aa298ASNNumber'){event.preventDefault();run(applyASN());}});
  }
  root.addEventListener('dragstart',event=>{const row=event.target.closest('[data-area]');if(!row||S.mutation)return;S.dragArea=row.dataset.area;event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',S.dragArea);});
  root.addEventListener('dragover',event=>{const row=event.target.closest('[data-area]');if(!row||!S.dragArea)return;event.preventDefault();event.dataTransfer.dropEffect='move';row.classList.add('aa-drag-over');});
  root.addEventListener('dragleave',event=>{event.target.closest('[data-area]')?.classList.remove('aa-drag-over');});
  root.addEventListener('drop',event=>{const row=event.target.closest('[data-area]');if(!row||!S.dragArea)return;event.preventDefault();moveArea(S.dragArea,0,row.dataset.area);S.dragArea=null;});
  root.addEventListener('dragend',()=>{S.dragArea=null;root.querySelectorAll('.aa-drag-over').forEach(n=>n.classList.remove('aa-drag-over'));});
  $('aa298Dialog').addEventListener('cancel',event=>{if(S.mutation)event.preventDefault();});
  $('aa298Dialog').addEventListener('close',()=>{if(!$('aa298Dialog').open)S.modal=null;});
  const observer=new MutationObserver(records=>{for(const record of records)if(record.type==='childList'&&record.addedNodes.length){stableControls(root);stableControls($('aa298Dialog'));break;}});observer.observe($('aa298View'),{childList:true,subtree:true});observer.observe($('aa298DialogContent'),{childList:true,subtree:true});
  async function initialize() {
    // The filter endpoint returns authorized choices for the current scope.
    // Request it only from the active picker, even on a fresh workspace.
    S.initialOptions=clone(S.options);
    if(S.view==='new'&&edit()&&initialQuery.get('method')==='excel')S.method='excel';
    render();stableControls(root);
    if(S.view==='saved')await loadPlans({openDefault:true});
  }
  function hideProtectedAllocation(){
    excel=emptyExcel();S.requestControllers.get('excel-planner')?.abort();
    cancelDemandReads();closeDialog();S.demand=null;S.draft=null;S.saved=null;S.plans=[];S.stockScope=null;
    S.selectedPOs=[];S.demandCurrent=false;S.poCache.clear();S.batchCache.clear();
    $('aa298View').innerHTML='<section class="aa-card"><div class="aa-empty"><h3>Access changed</h3><p>Your current authorization must be verified before allocation data can be shown. Open Saved Allocations again or refresh this page.</p></div></section>';
  }
  for(const name of ['apex:lookup-cache-invalidated','apex:business-cache-invalidated'])window.addEventListener(name,event=>{
    if(['authorization','logout','workspace'].includes(event.detail?.reason))hideProtectedAllocation();
    else if(event.detail?.reason==='connection'){cancelDemandReads();S.demandCurrent=false;showDraftStatus();}
  });
  window.addEventListener('apex:workspace-access-revoked',hideProtectedAllocation);
  window.addEventListener('pagehide',cancelDemandReads);
  run(initialize());
})();
