/* Celiac Holding response preparation. Durable claims use server-owned identities.
   Quantity entry and counters are local; explicit actions perform validation. */
(() => {
  'use strict';
  const root=document.getElementById('celiacStockResponsePage');
  const configNode=document.getElementById('celiacStockResponseConfig');
  if(!root||!configNode)return;
  const bootstrap=JSON.parse(configNode.textContent),stage=document.getElementById('srStage');
  const dialog=document.getElementById('csrAllocationDialog');
  const shortageDialog=document.getElementById('csrShortageDialog');
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const MAX=9223372036854775807n;
  const integer=value=>{const raw=String(value??'').trim();if(!/^\d+$/.test(raw))return null;const n=BigInt(raw);return n<=MAX?n:null;};
  const num=value=>integer(value)??0n;
  const sum=values=>values.reduce((a,b)=>a+num(b),0n);
  const min=(a,b)=>a<b?a:b, max=(a,b)=>a>b?a:b;
  const fmt=value=>(typeof value==='bigint'?value:num(value)).toLocaleString('en-US');
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const ident=value=>String(value).replace(/[^a-zA-Z0-9_-]/g,'_');
  const iso=value=>/^\d{4}-\d{2}-\d{2}$/.test(String(value||''));
  const dateText=value=>iso(String(value||'').slice(0,10))?String(value).slice(0,10).split('-').reverse().join('-'):'—';
  const dateLabel=(a,b)=>a&&b&&a!==b?`${dateText(a)} – ${dateText(b)}`:dateText(a||b);
  const validDate=value=>iso(value)&&Number.isFinite(new Date(value+'T12:00:00Z').getTime())&&new Date(value+'T12:00:00Z').toISOString().slice(0,10)===value;
  const itemName=row=>`<strong>${esc(row.item_name||row.item_code||'Item')}</strong>${row.item_code||row.nupco_code?`<small>${esc([row.item_code,row.nupco_code?'NUPCO '+row.nupco_code:''].filter(Boolean).join(' · '))}</small>`:''}`;
  const definitions=/* apex-table-definitions */ [{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.requested_original","label":"Celiac Stock Response \u00b7 Requested Original","columns":[{"key":"select","label":"Select","min_width":34,"wrap_allowed":true,"required":true,"default_width":34,"fixed":true},{"key":"po_line","label":"PO Line","min_width":85,"wrap_allowed":true,"required":true,"default_width":85},{"key":"item","label":"Item Name","min_width":160,"wrap_allowed":true,"required":true},{"key":"requested","label":"Requested Qty","min_width":115,"wrap_allowed":true,"required":true,"default_width":115,"format":"number"},{"key":"remaining","label":"Remaining Qty","min_width":130,"wrap_allowed":true,"required":true,"default_width":130,"format":"number"}]},{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.requested_replacement","label":"Celiac Stock Response \u00b7 Requested Replacement","columns":[{"key":"select","label":"Select","min_width":34,"wrap_allowed":true,"required":true,"default_width":34,"fixed":true},{"key":"replace","label":"Replace","min_width":68,"wrap_allowed":true,"required":true,"default_width":68,"fixed":true},{"key":"po_line","label":"PO Line","min_width":85,"wrap_allowed":true,"required":true,"default_width":85},{"key":"item","label":"Item Name","min_width":160,"wrap_allowed":true,"required":true},{"key":"requested","label":"Requested Qty","min_width":110,"wrap_allowed":true,"required":true,"default_width":110,"format":"number"},{"key":"remaining","label":"Remaining Qty","min_width":130,"wrap_allowed":true,"required":true,"default_width":130,"format":"number"},{"key":"cover","label":"Qty to Cover","min_width":125,"wrap_allowed":true,"required":true,"default_width":125,"format":"number"}]},{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.response","label":"Celiac Stock Response \u00b7 Response","columns":[{"key":"po_line","label":"PO Line","min_width":70,"wrap_allowed":true,"required":true,"default_width":70},{"key":"item","label":"Item Name","min_width":180,"wrap_allowed":true,"required":true},{"key":"required","label":"Qty to Allocate","min_width":96,"wrap_allowed":true,"required":true,"default_width":96,"format":"number"},{"key":"supply","label":"Supply Type","min_width":110,"wrap_allowed":true,"required":true,"default_width":110},{"key":"allocated","label":"Allocated Qty","min_width":102,"wrap_allowed":true,"required":true,"default_width":102,"format":"number"},{"key":"action","label":"Action","min_width":208,"wrap_allowed":true,"required":true,"default_width":208}]},{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.held_items","label":"Celiac Stock Response \u00b7 Held Items","columns":[{"key":"item","label":"Item Name","min_width":160,"wrap_allowed":true,"required":true},{"key":"available","label":"Total Available Held Qty","min_width":135,"wrap_allowed":true,"required":true,"default_width":135,"format":"number"},{"key":"quantity","label":"Qty to Allocate","min_width":145,"wrap_allowed":true,"required":true,"default_width":145,"format":"number"},{"key":"action","label":"Action","min_width":135,"wrap_allowed":true,"required":true,"default_width":135}]},{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.manual_batches","label":"Celiac Stock Response \u00b7 Manual Batches","columns":[{"key":"batch","label":"Batch Number","min_width":110,"wrap_allowed":true,"required":true,"default_width":110},{"key":"mfg","label":"MFG","min_width":95,"wrap_allowed":true,"required":true,"default_width":95},{"key":"exp","label":"EXP","min_width":95,"wrap_allowed":true,"required":true,"default_width":95},{"key":"location","label":"Location","min_width":160,"wrap_allowed":true,"required":true,"default_width":160},{"key":"available","label":"Available Held Qty","min_width":110,"wrap_allowed":true,"required":true,"default_width":110,"format":"number"},{"key":"quantity","label":"Select Qty","min_width":100,"wrap_allowed":true,"required":true,"default_width":100,"format":"number"}]},{"module":"Warehouse","module_id":"warehouse","submodule_id":"warehouse_delivery_requests","permissions":["warehouse_delivery_requests"],"access_rules":[["warehouse_delivery_requests","edit"]],"workspaces":["healthcare"],"default_sizing":"source","key":"delivery_requests.celiac_response.prepared","label":"Celiac Stock Response \u00b7 Prepared","columns":[{"key":"supply","label":"Supply Method","min_width":100,"wrap_allowed":true,"required":true,"default_width":100},{"key":"item","label":"Allocated Item","min_width":160,"wrap_allowed":true,"required":true},{"key":"quantity","label":"Actual Qty","min_width":90,"wrap_allowed":true,"required":true,"default_width":90,"format":"number"},{"key":"covered","label":"Covered Qty","min_width":90,"wrap_allowed":true,"required":true,"default_width":90,"format":"number"},{"key":"details","label":"Stock Details","min_width":120,"wrap_allowed":true,"required":true,"default_width":120},{"key":"action","label":"Action","min_width":135,"wrap_allowed":true,"required":true,"default_width":135}]}];
  function table(name,rows,headers={},suffix=''){
    const def=definitions.find(row=>row.key==='delivery_requests.celiac_response.'+name);
    return `<div id="csrTableWrap-${ident(name)}${suffix?'-'+ident(suffix):''}" class="sr-table-wrap" tabindex="0" aria-label="${esc(def.label)}"><table id="csrTable-${ident(name)}${suffix?'-'+ident(suffix):''}" class="erp-table sr-table csr-table-${name}" data-layout-key="${def.key}" data-layout-defaults="source" data-no-auto-pagination="true"><colgroup>${def.columns.map(c=>`<col data-layout-column="${c.key}"${c.default_width?` style="width:${c.default_width}px"`:''}>`).join('')}</colgroup><thead><tr>${def.columns.map(c=>`<th scope="col" data-layout-column="${c.key}" class="${c.format==='number'?'sr-number':''} ${['select','replace'].includes(c.key)?'csr-check':''}">${headers[c.key]??esc(c.label)}</th>`).join('')}</tr></thead><tbody>${rows||`<tr><td colspan="${def.columns.length}" class="sr-empty">No items to display.</td></tr>`}</tbody></table></div>`;
  }
  const td=(key,value,classes='')=>`<td data-layout-column="${key}" class="${classes}">${value}</td>`;
  const button=(action,label,style='secondary',extra='')=>`<button type="button" class="sr-button sr-button-${style}" data-action="${action}" ${/\bid="/.test(extra)?'':`id="csrAction-${ident(action)}-${ident([...extra.matchAll(/data-[a-z-]+="([^"]*)"/g)].map(v=>v[1]).join('_')||'current')}"`} ${extra}>${label}</button>`;
  const header=(title,help,right='')=>`<div class="sr-panel-head"><div><h2>${title}</h2><p class="sr-help">${help}</p></div>${right}</div>`;
  const footer=(content,back=true)=>`<footer class="sr-footer">${back?button('back','← Back','quiet','id="srBack"'):'<span></span>'}<div class="sr-footer-right">${content}</div></footer>`;
  let cfg=null,popup=null,shortagePopup=null,readSequence=0,poSequence=0,popupSequence=0;
  let busy=false,pdfBusy=false,pendingOperation=null,reads=null,poAbort=null,popupAbort=null;
  const detailsCache=new Map();
  let totalsByLine=new Map();
  const state={step:1,selected:new Set(),covers:new Map(),replaces:new Set(),selectedPo:'',dateChoice:'CONFIRM',from:'',to:'',dateReason:'',remarks:'',poPickerOpen:false,poQuery:'',poRows:[],poPage:1,poPages:1,poLoading:false,poSearched:false,poError:''};
  const prep=()=>cfg?.preparation||{version:0,selection:[],allocations:[]};
  const allocations=()=>prep().allocations||[];
  const selectedLines=()=>cfg.lines.filter(line=>state.selected.has(line.key));
  const byId=id=>cfg.lines.find(line=>String(line.request_line_id)===String(id));
  const cover=line=>num(state.covers.get(line.key));
  const limit=line=>min(num(line.requested_qty),line.remaining_eligible_qty==null?num(line.requested_qty):max(0n,num(line.remaining_eligible_qty)));
  const initialCover=line=>String(cfg.allowed?limit(line):num(line.requested_qty));
  const lineAllocations=(id,exclude='')=>allocations().filter(a=>String(a.request_line_id)===String(id)&&String(a.id)!==String(exclude));
  const lineCovered=(id,exclude='')=>sum(lineAllocations(id,exclude).map(a=>a.covered_qty));
  const lineActual=(id,exclude='')=>sum(lineAllocations(id,exclude).map(a=>a.quantity));
  const selectionRow=id=>(prep().selection||[]).find(row=>String(row.request_line_id)===String(id));
  const replacement=id=>selectionRow(id)?.replacement_allowed===true;
  function lineProgress(line){
    const saved=selectionRow(line.request_line_id)||{},total=totalsByLine.get(String(line.request_line_id))||saved;
    const required=total.required_qty==null?cover(line):num(total.required_qty),covered=total.covered_qty==null?lineCovered(line.request_line_id):num(total.covered_qty);
    const remaining=total.remaining_qty==null?max(0n,required-covered):num(total.remaining_qty),reason=String(total.unable_reason||'').trim();
    const confirmed=total.unable_confirmed===true&&remaining>0n&&num(total.unable_qty)===remaining&&!!reason;
    const preparationState=remaining===0n?'FULLY_ALLOCATED':confirmed?(covered>0n?'PARTIAL_SUPPLY':'UNABLE_TO_SUPPLY'):(covered>0n?'PARTIALLY_ALLOCATED':'AWAITING_ALLOCATION');
    return {required,covered,remaining,reason:confirmed?reason:'',confirmed,preparationState};
  }
  function url(name,query={}){
    const target=new URL(cfg?.urls?.[name]||bootstrap.urls[name],location.origin);
    for(const [key,value]of Object.entries(query))if(value!==''&&value!=null)target.searchParams.set(key,String(value));
    return target.href;
  }
  function additionUrl(id,action){const target=new URL(url('allocation_action'));target.pathname=target.pathname.replace(/\/0(?:\/details)?\/?$/,'/'+encodeURIComponent(String(id))+'/'+action);return target.href;}
  function errorMessage(data,fallback){
    let result=data?.message||data?.error||fallback;
    for(const value of [data?.errors,data?.line_errors])if(value&&typeof value==='object'){
      const parts=(Array.isArray(value)?value:Object.values(value)).flat().map(v=>typeof v==='string'?v:v?.message||v?.error||'').filter(Boolean);
      if(parts.length)result+='\n'+[...new Set(parts)].join('\n');
    }
    return String(result);
  }
  async function requestJson(target,options={}){
    const response=await fetch(target,{credentials:'same-origin',cache:'no-store',...options,headers:{Accept:'application/json',...(options.headers||{})}});
    const data=(response.headers.get('Content-Type')||'').includes('application/json')&&!response.redirected?await response.json():null;
    if(!response.ok||!data||data.ok===false){const error=new Error(errorMessage(data,response.status===401||response.redirected?'Sign in again and reopen this request.':'The request could not be completed. Please retry.'));error.status=response.status;throw error;}
    return data;
  }
  function message(text='',inside=false){const node=document.getElementById(typeof inside==='string'?inside:inside?'csrPopupError':'srMessage');node.textContent=text;node.hidden=!text;if(text)node.focus({preventScroll:true});}
  function adopt(data,{selection=true,timing=false,invalidateDetails=true}={}){
    const request=data.request||{},tim=data.requested_timing||{};
    cfg={...data,request,urls:{...bootstrap.urls,...(data.urls||{})},allowed:data.allowed===true,requested_timing:{...tim,from:tim.from||tim.start||'',to:tim.to||tim.end||tim.from||tim.start||''},lines:(data.lines||[]).map(line=>({...line,key:String(line.key),request_line_id:line.request_line_id==null?null:String(line.request_line_id),item_id:String(line.item_id),po_line:line.po_line??line.line_number??''}))};
    state.selectedPo=String(cfg.selected_po?.id||'');
    totalsByLine=new Map((prep().totals||[]).map(row=>[String(row.request_line_id),row]));
    if(selection){state.selected.clear();state.covers.clear();state.replaces.clear();for(const row of prep().selection||[]){const key=String(row.key||'request:'+row.request_line_id);state.selected.add(key);state.covers.set(key,String(row.qty_to_cover));if(row.replacement_allowed&&cfg.allowed)state.replaces.add(key);}}
    if(timing){const saved=prep().timing||{};state.dateChoice=saved.choice||'CONFIRM';state.from=saved.from||'';state.to=saved.to||saved.from||'';state.dateReason=saved.reason||'';state.remarks=prep().remarks||'';}
    if(invalidateDetails)detailsCache.clear();
  }
  function lockControls(){root.setAttribute('aria-busy',String(busy||pdfBusy));for(const control of root.querySelectorAll('button,input,textarea')){if(busy||pdfBusy){if(control.dataset.csrWasDisabled==null)control.dataset.csrWasDisabled=control.disabled?'1':'0';control.disabled=true;}else if(control.dataset.csrWasDisabled!=null){control.disabled=control.dataset.csrWasDisabled==='1';delete control.dataset.csrWasDisabled;}}}
  async function mutate(target,payload,{inside=false}={}){
    if(busy)return null;
    const version=prep().version||0, fingerprint=JSON.stringify({target,version,payload});
    if(!pendingOperation||pendingOperation.fingerprint!==fingerprint)pendingOperation={fingerprint,key:crypto.randomUUID()};
    busy=true;lockControls();message('',inside);
    try{
      const data=await requestJson(target,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify({...payload,version,operation_key:pendingOperation.key})});
      pendingOperation=null;return data;
    }catch(error){message(error.message+(error.status===409?' Reopen this response to load its latest saved version.':''),inside);return null;}
    finally{busy=false;lockControls();}
  }
  async function load(poId='',initial=false){
    const sequence=++readSequence;reads?.abort();reads=new AbortController();root.setAttribute('aria-busy','true');
    try{const data=await requestJson(url('data',{po_id:poId}),{signal:reads.signal});if(sequence!==readSequence)return;adopt(data,{timing:initial});state.poPickerOpen=false;render();}
    catch(error){if(error.name!=='AbortError'){message(error.message);if(!cfg)stage.innerHTML=`<div class="sr-error-panel">${button('retry','Retry')}</div>`;}}
    finally{if(sequence===readSequence)root.setAttribute('aria-busy','false');}
  }
  function summary(){
    const r=cfg.request,t=cfg.requested_timing;
    const facts=[['PO Number',cfg.selected_po?.po_number||r.po_number||'Select applicable Celiac Tender PO'],['Area',r.area||r.area_name||'—'],...(r.facility_name ? [['Facility Name', r.facility_name], ...(r.delivery_location ? [['Delivery Location', r.delivery_location]] : [])] : [['Hospital / Destination',r.hospital||r.destination||r.hospital_name||'—']]),['Replacement Allowed',cfg.allowed?'Yes · Select per line':'No · Original Only'],['Requested Delivery',t.from?dateLabel(t.from,t.to):t.label||'Not recorded']];
    document.getElementById('srSummary').innerHTML=`<div class="sr-summary-head"><div class="sr-summary-ref"><strong>${esc(r.reference||r.request_number||'')}</strong><span>${esc(r.type_label||'Celiac Delivery Request')}</span></div><span class="sr-badge">${esc(r.status_label||r.status||'Warehouse Review')}</span></div><dl class="sr-facts">${facts.map(([label,value])=>`<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl><div class="sr-extra-facts"><span>Number of Breads<strong>${fmt(r.number_of_breads)}</strong></span><span>Number of Meals<strong>${fmt(r.number_of_meals)}</strong></span><span>Box Size<strong>${esc(r.box_size_label||r.box_size||'—')}</strong></span></div>`;
    document.getElementById('srSteps').innerHTML=['Select Requested Items','Delivery Date','Stock Response'].map((label,i)=>`<div class="sr-step ${state.step===i+1?'is-active':state.step>i+1?'is-complete':''}"${state.step===i+1?' aria-current="step"':''}><span class="sr-step-circle">${state.step>i+1?'✓':i+1}</span><span>${label}</span></div>`).join('');
  }
  function render(){if(!cfg)return;summary();if(state.step===1)renderSelection();else if(state.step===2)renderDate();else renderResponse();window.apexDateRanges?.mount();window.ApexBusinessDates?.mount(root);}
  function poResults(){
    if(state.poLoading)return window.ApexModuleLoading?.localCard().outerHTML || '<p class="sr-help" role="status">Loading eligible POs…</p>';
    if(state.poError)return `<p class="sr-coverage-error">${esc(state.poError)}</p>`;
    if(!state.poSearched)return '<p class="sr-inline-note">Search to view the POs available for this request.</p>';
    if(!state.poRows.length)return '<p class="sr-help">No eligible Celiac Tender POs match this search.</p>';
    return `<div class="sr-po-results">${state.poRows.map(po=>`<button id="csrSelectPo-${ident(po.id)}" type="button" class="sr-po-result" data-action="select-po" data-po-id="${esc(po.id)}"><span><strong>${esc(po.po_number||po.label||po.text)}</strong><small>${esc([po.area_name,po.status].filter(Boolean).join(' · '))}</small></span><span>Select →</span></button>`).join('')}</div>${state.poPages>1?`<div class="sr-pagination"><span>Page ${state.poPage} of ${state.poPages}</span><div>${button('po-prev','Previous','secondary',state.poPage<=1?'disabled':'')}${button('po-next','Next','secondary',state.poPage>=state.poPages?'disabled':'')}</div></div>`:''}`;
  }
  function poPicker(){
    if(cfg.po_locked)return '';
    if(cfg.selected_po&&!cfg.requires_po&&!state.poPickerOpen)return `<div class="sr-po-selector"><div class="sr-po-current"><span>Applicable Celiac Tender PO: <strong>${esc(cfg.selected_po.po_number||cfg.selected_po.label)}</strong></span>${button('change-po','Change PO')}</div></div>`;
    return `<div class="sr-po-selector"><h3>Select the applicable Celiac Tender PO</h3><p class="sr-help">Choose an eligible Sales PO to calculate its requested item quantities from the saved denomination requirements.</p><div class="sr-po-search"><input id="srPoQuery" class="sr-text-input" type="search" placeholder="Search PO number" aria-label="Search eligible Celiac Tender POs" value="${esc(state.poQuery)}" autocomplete="off">${button('search-po','Search')}</div><div id="srPoResults">${poResults()}</div></div>`;
  }
  async function searchPo(page=1,submit=true){
    const sequence=++poSequence;poAbort?.abort();poAbort=new AbortController();if(submit)state.poQuery=document.getElementById('srPoQuery')?.value.trim()??state.poQuery;state.poPage=page;state.poLoading=true;state.poSearched=true;state.poError='';document.getElementById('srPoResults').innerHTML=poResults();
    try{const data=await requestJson(url('po_search',{q:state.poQuery,page}),{signal:poAbort.signal});if(sequence!==poSequence)return;state.poRows=data.results||data.items||[];state.poPages=Math.max(1,Number(data.pages)||1);}
    catch(error){if(error.name!=='AbortError')state.poError=error.message;}
    finally{if(sequence===poSequence){state.poLoading=false;const node=document.getElementById('srPoResults');if(node)node.innerHTML=poResults();}}
  }
  function remainingCell(line){if(line.note_booked!=null)return 'Remaining '+fmt(line.remaining_qty)+'<small>Booked '+fmt(line.note_booked)+'</small><small>Available '+fmt(line.remaining_eligible_qty)+'</small>';const raw=String(line.remaining_qty??'');const value=/^-?\d+$/.test(raw)?BigInt(raw).toLocaleString('en-US'):'—';return value+(line.remaining_eligible_qty!=null&&String(line.remaining_eligible_qty)!==raw?`<small>Eligible to prepare: ${fmt(line.remaining_eligible_qty)}</small>`:'');}
  function renderSelection(){
    const rows=cfg.lines.map(line=>{const checked=state.selected.has(line.key),eligible=limit(line)>0n;return `<tr id="sr-line-${ident(line.key)}" data-line-key="${esc(line.key)}" class="${checked?'is-selected':''}${eligible?'':' sr-not-eligible'}">${td('select',`<input id="srSelectLine-${ident(line.key)}" type="checkbox" data-select-line="${esc(line.key)}" aria-label="Select ${esc(line.item_name)}"${checked?' checked':''}${eligible?'':' disabled'}>`,'csr-check')}${cfg.allowed?td('replace',`<input id="csrReplaceLine-${ident(line.key)}" type="checkbox" data-replace-line="${esc(line.key)}" aria-label="Allow replacement for ${esc(line.item_name)}"${state.replaces.has(line.key)?' checked':''}${checked?'':' disabled'}>`,'csr-check'):''}${td('po_line',esc(line.po_line||'—'),'sr-mono')}${td('item',itemName(line),'sr-item')}${td('requested',fmt(line.requested_qty),'sr-number')}${td('remaining',remainingCell(line),'sr-number')}${cfg.allowed?td('cover',`<input id="csrCover-${ident(line.key)}" class="sr-qty-input" type="text" inputmode="numeric" autocomplete="off" data-cover-line="${esc(line.key)}" aria-label="Qty to Cover for ${esc(line.item_name)}" value="${checked?esc(state.covers.get(line.key)||''):''}"${checked?'':' disabled'}><small class="sr-cell-error" data-cover-error="${esc(line.key)}" hidden></small>`,'sr-number'):''}</tr>`;}).join('');
    stage.innerHTML=`<div class="sr-panel-body">${header('Select Requested Items',cfg.allowed?'Select eligible items and their Qty to Cover. Tick Replace only for selected lines that may use replacement stock.':'Select the requested items to prepare using their original stock, within their eligible PO remaining quantities.','<span id="srSelectionCount" class="sr-count"></span>')}${poPicker()}${cfg.requires_po?'':table(cfg.allowed?'requested_replacement':'requested_original',rows,{select:'<input id="srSelectAll" type="checkbox" aria-label="Select all eligible requested items">',replace:'<label for="csrReplaceAll"><input id="csrReplaceAll" type="checkbox" aria-label="Allow replacement for all selected eligible lines"><span>Replace</span></label>'})}<p id="csrSelectionError" class="sr-coverage-error" role="status" hidden></p></div>${footer(`<span id="srSelectedTotal" class="sr-footer-note"></span>${button('continue-date','Continue to Delivery Date →','primary','id="srContinueDate"')}`,false)}`;updateSelection();
  }
  function updateSelection(){
    const chosen=selectedLines(),eligible=cfg.lines.filter(line=>limit(line)>0n);let valid=chosen.length>0&&!cfg.requires_po;
    for(const line of cfg.lines){const selected=state.selected.has(line.key),row=document.getElementById('sr-line-'+ident(line.key));row?.classList.toggle('is-selected',selected);const select=row?.querySelector('[data-select-line]');if(select)select.checked=selected;const replace=row?.querySelector('[data-replace-line]');if(replace){replace.disabled=!selected;replace.checked=selected&&state.replaces.has(line.key);}
      const input=row?.querySelector('[data-cover-line]'),err=row?.querySelector('[data-cover-error]');const n=integer(state.covers.get(line.key)),problem=selected&&(n===null||n<1n||(cfg.allowed?n>limit(line):n!==num(line.requested_qty)));if(input){input.disabled=!selected;if(document.activeElement!==input)input.value=selected?(state.covers.get(line.key)||''):'';input.setAttribute('aria-invalid',String(problem));}if(err){err.textContent=problem?`Enter 1–${fmt(limit(line))}, within Requested Qty and eligible PO Remaining Qty.`:'';err.hidden=!problem;}if(problem)valid=false;}
    const all=document.getElementById('srSelectAll');if(all){all.checked=eligible.length>0&&eligible.every(line=>state.selected.has(line.key));all.indeterminate=chosen.length>0&&!all.checked;all.disabled=!eligible.length;}
    const replaceAll=document.getElementById('csrReplaceAll');if(replaceAll){replaceAll.checked=chosen.length>0&&chosen.every(line=>state.replaces.has(line.key));replaceAll.indeterminate=chosen.some(line=>state.replaces.has(line.key))&&!replaceAll.checked;replaceAll.disabled=!chosen.length;}
    document.getElementById('srSelectionCount').textContent=chosen.length+' selected';document.getElementById('srSelectedTotal').textContent=fmt(sum(chosen.map(cover)))+' to cover';document.getElementById('srContinueDate').disabled=!valid;
  }
  function selectionPayload(){return {po_id:state.selectedPo||null,selection:selectedLines().map(line=>({key:line.key,qty_to_cover:String(cover(line)),replacement_allowed:cfg.allowed&&state.replaces.has(line.key)}))};}
  async function saveSelection(){const data=await mutate(url('selection'),selectionPayload());if(data)adopt(data);return !!data;}
  function timingPayload(){return state.dateChoice==='CONFIRM'?{choice:'CONFIRM',mode:cfg.requested_timing.mode,from:cfg.requested_timing.from,to:cfg.requested_timing.to,reason:''}:{choice:'CHANGE',mode:state.from===state.to?'SINGLE':'RANGE',from:state.from,to:state.to,reason:state.dateReason.trim()};}
  function dateProblem(){if(state.dateChoice==='CONFIRM')return cfg.requested_timing.from?'':'No requested delivery date was recorded. Choose Change Date and enter the delivery timing.';if(!validDate(state.from)||!validDate(state.to)||state.to<state.from)return 'Select a valid delivery date or date range.';const today=window.ApexBusinessDates?.today();if(today&&state.from<today)return 'The delivery date cannot be in the past.';if(!state.dateReason.trim())return 'Enter a reason for changing the delivery date.';return '';}
  function renderDate(){const t=cfg.requested_timing,confirmed=state.dateChoice==='CONFIRM';stage.innerHTML=`<div class="sr-panel-body">${header('Confirm Delivery Date','Confirm the requested timing or propose a different date before selecting stock.')}<div class="sr-date-requested"><span class="sr-date-icon" aria-hidden="true">▦</span><div><small>Requested Delivery</small><strong>${esc(t.from?dateLabel(t.from,t.to):t.label||'Not recorded')}</strong></div></div><div class="sr-date-options"><label class="sr-date-choice" for="csrDateConfirm"><input id="csrDateConfirm" type="radio" name="srDateChoice" value="CONFIRM"${confirmed?' checked':''}><span><strong>Confirm Requested Date</strong><small>Use the requester’s delivery timing.</small></span></label><label class="sr-date-choice" for="csrDateChange"><input id="csrDateChange" type="radio" name="srDateChoice" value="CHANGE"${confirmed?'':' checked'}><span><strong>Change Date</strong><small>Propose a date or an inclusive date range.</small></span></label></div><div class="sr-date-fields" id="srChangedDate"${confirmed?' hidden':''}><label class="sr-field"><span>Warehouse Delivery Date</span><div class="apex-date-range" data-date-range="warehouse_response_delivery" data-date-label="Warehouse Delivery Date" data-date-rule="planned"><button id="csrDateTrigger" type="button" class="apex-range-trigger" aria-haspopup="dialog" aria-expanded="false"><span data-range-display>Select Date</span><span aria-hidden="true">▾</span></button><input id="csrDateFrom" type="hidden" data-range-bound="from" value="${esc(state.from)}"><input id="csrDateTo" type="hidden" data-range-bound="to" value="${esc(state.to)}"></div><small class="sr-field-hint">DD-MM-YYYY · Asia/Riyadh</small></label><label class="sr-field" for="srDateReason"><span>Reason for changing the delivery date</span><textarea id="srDateReason" maxlength="2000" rows="3" placeholder="Explain the proposed change">${esc(state.dateReason)}</textarea></label></div><p id="csrDateError" class="sr-coverage-error" role="status" hidden></p></div>${footer(button('continue-stock','Continue to Stock Response →','primary','id="srContinueStock"'))}`;updateDate();}
  function updateDate(){const problem=dateProblem();document.getElementById('srContinueStock').disabled=!!problem;const hint=document.getElementById('csrDateError');hint.textContent=problem;hint.hidden=!problem;}
  function detailMarkup(addition,scope='main'){const key=String(addition.id);return `<details id="csrBatchDetails-${scope}-${ident(key)}" class="sr-batch-details" data-addition-detail="${esc(key)}"><summary id="csrBatchToggle-${scope}-${ident(key)}">${addition.position_count||1} stock position${Number(addition.position_count)===1?'':'s'}</summary><div class="sr-batch-list" data-detail-body="${esc(key)}">${detailsCache.has(key)?positionDetails(detailsCache.get(key)):'<span class="sr-help">Expand to load batch and location details.</span>'}</div></details>`;}
  function positionDetails(rows){return rows.map(row=>`<div class="sr-batch-line" data-holding-position="${esc(row.holding_position_id)}"><strong>${esc(row.item_name||'')} · ${esc(row.batch||'—')}</strong><span>MFG ${dateText(row.mfg_date)} · EXP ${dateText(row.exp_date)}</span><span>${esc(row.location||'—')} · Qty ${fmt(row.quantity)}</span><span>${esc(row.holding_reference||'Holding '+row.holding_id)}</span></div>`).join('');}
  const preparationLabels={AWAITING_ALLOCATION:'Awaiting Allocation',PARTIALLY_ALLOCATED:'Partially Allocated',FULLY_ALLOCATED:'Fully Allocated',UNABLE_TO_SUPPLY:'Unable to Supply',PARTIAL_SUPPLY:'Partial Supply'};
  function reasonDetails(line,progress,scope='line'){
    return `<details id="csrReasonDetails-${scope}-${ident(line.request_line_id)}" class="csr-reason-details"><summary id="csrReasonToggle-${scope}-${ident(line.request_line_id)}">Reason</summary><p>${esc(progress.reason)}</p></details>`;
  }
  function lineStateMarkup(line,progress){
    return `<span id="csrState-${ident(line.request_line_id)}" class="csr-preparation-state${progress.confirmed?' is-shortage':progress.remaining===0n?' is-complete':''}" data-preparation-state="${progress.preparationState}">${preparationLabels[progress.preparationState]}${progress.confirmed?' — '+fmt(progress.remaining)+' unavailable':''}</span>${progress.confirmed?reasonDetails(line,progress):''}`;
  }
  function responseRow(line){
    const progress=lineProgress(line),rid=line.request_line_id;
    return `<tr id="csrResponseLine-${ident(rid)}" data-request-line-id="${esc(rid)}">${td('po_line',esc(line.po_line||'—'),'sr-mono')}${td('item',itemName(line)+lineStateMarkup(line,progress),'sr-item')}${td('required',fmt(progress.required),'sr-number')}${td('supply',replacement(rid)?'Replacement Allowed':'Original Only')}${td('allocated',`${fmt(progress.covered)}<small>${fmt(progress.remaining)} remaining${replacement(rid)?` · ${fmt(lineActual(rid))} actual units`:''}</small>`,'sr-number')}${td('action',`<div class="csr-line-actions">${button('allocate','Allocate Qty','secondary',`data-line="${esc(rid)}"`)}${button('shortage',progress.confirmed?'Edit Reason':'Unable to Supply','secondary',`id="csrUnable-${ident(rid)}" data-line="${esc(rid)}"${progress.remaining===0n?' hidden disabled':''}`)}</div>`)}</tr>`;
  }
  function preparedSummary(){
    const preparedLines=selectedLines().filter(line=>lineAllocations(line.request_line_id).length||lineProgress(line).confirmed);
    if(!preparedLines.length)return '<div class="sr-info" id="csrNoPreparedStock">No stock or shortage decision added. Use Allocate Qty to prepare this response.</div>';
    return `<details id="csrPreparedSummary" class="sr-history" open><summary id="csrPreparedSummaryToggle">Prepared Response Summary</summary><div class="sr-history-body">${preparedLines.map(line=>{
      const progress=lineProgress(line),additions=lineAllocations(line.request_line_id);
      const rows=additions.map(a=>`<tr id="csrPrepared-${ident(a.id)}">${td('supply',esc(a.supply_type))}${td('item',itemName(a),'sr-item')}${td('quantity',fmt(a.quantity),'sr-number')}${td('covered',fmt(a.covered_qty),'sr-number')}${td('details',detailMarkup(a))}${td('action',`<div class="sr-product-actions">${button('edit-allocation','Edit','quiet',`data-addition="${esc(a.id)}"`)}${button('remove-allocation','Remove','quiet',`data-addition="${esc(a.id)}"`)}</div>`)}</tr>`).join('');
      const shortage=progress.confirmed?`<div id="csrPreparedShortage-${ident(line.request_line_id)}" class="csr-prepared-shortage"><div><strong>${progress.covered>0n?'Partial Supply':'Unable to Supply'} — ${fmt(progress.remaining)} unavailable</strong>${reasonDetails(line,progress,'summary')}</div>${button('shortage','Edit Reason','quiet',`id="csrSummaryReason-${ident(line.request_line_id)}" data-line="${esc(line.request_line_id)}"`)}</div>`:'';
      return `<section class="csr-summary-line" aria-labelledby="csrSummaryLine-${ident(line.request_line_id)}"><h3 id="csrSummaryLine-${ident(line.request_line_id)}">${esc(line.po_line||'—')} · ${esc(line.item_name)}</h3><p class="sr-help">Requested coverage ${fmt(progress.required)} · Prepared coverage ${fmt(progress.covered)}</p>${additions.length?table('prepared',rows,{},line.request_line_id):''}${shortage}</section>`;
    }).join('')}</div></details>`;
  }
  function renderResponse(){
    message();
    const rows=selectedLines().map(responseRow).join(''),timing=timingPayload();
    stage.innerHTML=`<div class="sr-panel-body">${header('Stock Response','Allocate held stock for each selected requested line. Confirm any unavailable balance using its Unable to Supply action.')}<div class="sr-info sr-info-green"><strong>Confirmed Delivery:</strong> ${dateLabel(timing.from,timing.to)}${timing.choice==='CHANGE'?`<br><span>Change reason: ${esc(timing.reason)}</span>`:''}</div>${table('response',rows)}<div id="csrPreparedResponse">${preparedSummary()}</div><label class="sr-field sr-remarks" for="csrWarehouseRemarks"><span>Warehouse Remarks</span><textarea id="csrWarehouseRemarks" maxlength="4000" rows="3" placeholder="Add any applicable response remarks">${esc(state.remarks)}</textarea></label><div class="csr-summary-actions">${button('summary-pdf','Summary PDF','secondary','id="csrSummaryPdf"')}<span class="sr-help">Download the prepared response before submitting.</span></div><p class="sr-inline-note">Stock remains in its original warehouse locations until the response is accepted.</p></div>${footer(button('submit','Submit','primary','id="csrSubmit"'))}`;
  }
  function refreshShortageLine(lineId){
    const line=byId(lineId),row=document.getElementById('csrResponseLine-'+ident(lineId));
    if(line&&row)row.outerHTML=responseRow(line);
    const summaryHost=document.getElementById('csrPreparedResponse');
    if(summaryHost){const states=new Map([...summaryHost.querySelectorAll('details[id]')].map(node=>[node.id,node.open]));summaryHost.innerHTML=preparedSummary();for(const node of summaryHost.querySelectorAll('details[id]'))if(states.has(node.id))node.open=states.get(node.id);}
  }
  function openShortage(lineId){
    const line=byId(lineId);if(!line||!state.selected.has(line.key)||busy||pdfBusy)return;
    const progress=lineProgress(line);if(progress.remaining===0n)return;
    shortagePopup={lineId:String(lineId)};
    document.getElementById('csrShortageLineId').value=String(lineId);
    document.getElementById('csrShortagePoLine').textContent=line.po_line||'—';
    document.getElementById('csrShortageItem').textContent=line.item_name;
    document.getElementById('csrShortageRequired').textContent=fmt(progress.required);
    document.getElementById('csrShortageCovered').textContent=fmt(progress.covered);
    document.getElementById('csrShortageRemaining').textContent=fmt(progress.remaining);
    const input=document.getElementById('csrShortageReason');input.value=progress.reason;input.removeAttribute('aria-invalid');
    document.getElementById('csrShortageUndo').hidden=!progress.confirmed;
    message('', 'csrShortageError');shortageDialog.showModal();input.focus();
  }
  function closeShortage(){
    if(busy)return;const id=shortagePopup?.lineId;shortagePopup=null;
    if(shortageDialog.open)shortageDialog.close();document.getElementById('csrShortageReason').value='';document.getElementById('csrShortageLineId').value='';
    if(id)document.getElementById('csrUnable-'+ident(id))?.focus({preventScroll:true});
  }
  async function saveShortage(action){
    if(!shortagePopup||busy||pdfBusy)return;
    const input=document.getElementById('csrShortageReason'),reason=input.value.trim();
    if(action==='confirm'&&(!reason||reason.length>2000)){input.setAttribute('aria-invalid','true');message('Enter an Unable to Supply reason of up to 2,000 characters.','csrShortageError');input.focus();return;}
    const lineId=shortagePopup.lineId;
    const data=await mutate(url('shortage'),{request_line_id:lineId,action,...(action==='confirm'?{reason}:{})},{inside:'csrShortageError'});
    if(!data)return;
    adopt(data,{invalidateDetails:false});refreshShortageLine(lineId);closeShortage();message();
    document.getElementById('csrPreparationStatus').textContent=action==='undo'?'Unable to Supply decision removed. Prepared stock is unchanged.':'Unable to Supply decision saved for PO Line '+(byId(lineId)?.po_line||'')+'.';
  }
  function editAddition(){return popup?.editId?allocations().find(a=>String(a.id)===popup.editId):null;}
  function popupLine(){return popup?byId(popup.lineId):null;}
  function popupRemaining(){const line=popupLine();return line?max(0n,cover(line)-lineCovered(popup.lineId,popup.editId)):0n;}
  function entryFor(row){const id=String(row.item_id);if(!popup.entries.has(id))popup.entries.set(id,{item:row,quantity:'',coverage:''});return popup.entries.get(id);}
  function preview(){if(!popup)return {actual:0n,covered:0n};if(popup.mode==='MANUAL'){const qty=sum([...popup.manual.values()].map(row=>row.quantity));return {actual:qty,covered:qty};}let actual=0n,covered=0n;for(const entry of popup.entries.values()){actual+=num(entry.quantity);covered+=String(entry.item.item_id)===String(popupLine().item_id)?num(entry.quantity):num(entry.coverage);}return {actual,covered};}
  function entryProblem(entry){const qty=integer(entry.quantity),original=String(entry.item.item_id)===String(popupLine().item_id);if(qty===null||qty<1n)return 'Enter a positive whole quantity.';if(qty>num(entry.item.available_qty))return 'Quantity exceeds eligible held stock.';const coverage=original?qty:integer(entry.coverage);if(coverage===null||coverage<1n)return 'Enter the original requested quantity covered.';if(coverage>popupRemaining())return 'Coverage exceeds the remaining request quantity.';if(preview().covered>popupRemaining())return 'Current selection exceeds remaining coverage.';return '';}
  function manualProblem(){let total=0n;for(const row of popup.manual.values()){if(!String(row.quantity).trim())continue;const quantity=integer(row.quantity);if(quantity===null||quantity>num(row.item.available_qty))return 'Enter valid quantities within each held stock balance.';total+=quantity;}if(total<1n)return 'Select a positive quantity.';if(total>popupRemaining())return 'Selected quantity exceeds the remaining request quantity.';return '';}
  function updateCounter(){
    if(!popup)return;const line=popupLine(),current=preview(),addedActual=lineActual(popup.lineId,popup.editId),addedCoverage=lineCovered(popup.lineId,popup.editId),remaining=cover(line)-addedCoverage-current.covered;
    const metrics=replacement(popup.lineId)?[['Requested Qty to Cover',cover(line)],['Actual Qty Already Added',addedActual],['Current Actual Selection',current.actual],['Total Actual Qty',addedActual+current.actual],['Coverage Achieved',addedCoverage+current.covered],['Remaining Coverage',max(0n,remaining)]]:[['Required Qty',cover(line)],['Already Added',addedActual],['Current Selection',current.actual],['Total Proposed',addedActual+current.actual],['Remaining Qty',max(0n,remaining)]];
    const host=document.getElementById('csrCounter');if(host.dataset.shape!==String(metrics.length)){host.dataset.shape=String(metrics.length);host.innerHTML=`<dl class="csr-counter-grid">${metrics.map(([label],i)=>`<div><dt id="csrMetricLabel-${i}">${label}</dt><dd id="csrMetric-${i}"></dd></div>`).join('')}</dl>`;}
    metrics.forEach(([label,value],i)=>{document.getElementById('csrMetricLabel-'+i).textContent=label;document.getElementById('csrMetric-'+i).textContent=fmt(value);});
    let warning=remaining<0n?'Selection exceeds requested coverage by '+fmt(-remaining)+'.':remaining>0n?'Remaining coverage: '+fmt(remaining)+'.':'';
    if(popup.mode==='FEFO'){for(const entry of popup.entries.values())if(String(entry.quantity).trim()){const problem=entryProblem(entry);if(problem){warning=problem;break;}}}
    else if(popup.manual.size){const problem=manualProblem();if(problem&&[...popup.manual.values()].some(row=>String(row.quantity).trim()))warning=problem;}
    const node=document.getElementById('csrCounterWarning');node.textContent=warning;node.hidden=!warning;
    for(const btn of dialog.querySelectorAll('[data-action="add-item"]')){const entry=popup.entries.get(btn.dataset.item);btn.disabled=busy||!entry||!!entryProblem(entry);}
    const manual=document.getElementById('csrAddManual');if(manual)manual.disabled=busy||!!manualProblem();
  }
  function popupAdded(){const additions=lineAllocations(popup.lineId,popup.editId);return additions.length?`<div class="csr-popup-added"><h3>Already Added</h3>${additions.map(a=>`<div class="csr-added-row" id="csrPopupAdded-${ident(a.id)}"><span><strong>${esc(a.item_name)}</strong><small>Actual Qty ${fmt(a.quantity)} · Covered Qty ${fmt(a.covered_qty)}</small></span><div>${button('edit-allocation','Edit','quiet',`id="csrPopupEdit-${ident(a.id)}" data-addition="${esc(a.id)}"`)}${button('remove-allocation','Remove','quiet',`id="csrPopupRemove-${ident(a.id)}" data-addition="${esc(a.id)}"`)}</div></div>`).join('')}</div>`:'';}
  function pagination(){return popup.pages>1?`<div class="sr-pagination"><span>Page ${popup.page} of ${popup.pages}</span><div class="sr-pagination-controls">${button('popup-prev','Previous','secondary',popup.page<=1?'disabled':'')}${button('popup-next','Next','secondary',popup.page>=popup.pages?'disabled':'')}</div></div>`:'';}
  function itemsMarkup(){
    if(popup.loading)return window.ApexModuleLoading?.localCard().outerHTML || '<p class="sr-loading" role="status">Loading available held items…</p>';
    if(popup.error)return `<p class="sr-coverage-error">${esc(popup.error)}</p>${button('retry-popup','Retry')}`;
    if(!popup.rows.length)return '<div class="sr-info">No eligible Celiac held stock is available for this selection.</div>';
    const rows=popup.rows.map(row=>{const entry=entryFor(row),original=String(row.item_id)===String(popupLine().item_id);return `<tr id="csrHeldItem-${ident(row.item_id)}">${td('item',itemName(row)+(original?'':'<small>Replacement · declare original coverage</small>'),'sr-item')}${td('available',fmt(row.available_qty),'sr-number')}${td('quantity',`<label class="csr-quantity-label" for="csrItemQty-${ident(row.item_id)}"><span>Actual units</span><input id="csrItemQty-${ident(row.item_id)}" type="text" inputmode="numeric" class="sr-qty-input" autocomplete="off" data-item-qty="${esc(row.item_id)}" value="${esc(entry.quantity)}" aria-label="Qty to allocate for ${esc(row.item_name)}"></label>${original?'':`<label class="csr-quantity-label" for="csrItemCover-${ident(row.item_id)}"><span>Original qty covered</span><input id="csrItemCover-${ident(row.item_id)}" type="text" inputmode="numeric" class="sr-qty-input" autocomplete="off" data-item-cover="${esc(row.item_id)}" value="${esc(entry.coverage)}" aria-label="Original requested coverage supplied by ${esc(row.item_name)}"></label>`}`,'sr-number')}${td('action',button('add-item',popup.editId?'Save Changes':'Add to Response','primary',`data-item="${esc(row.item_id)}"`))}</tr>`;}).join('');
    const available=sum(popup.rows.map(row=>row.available_qty));const shortage=!replacement(popup.lineId)&&available<popupRemaining()?`<p class="sr-coverage-error">Available held stock: ${fmt(available)} · Shortage: ${fmt(popupRemaining()-available)}.</p>`:'';
    return table('held_items',rows)+pagination()+shortage;
  }
  function manualMarkup(){
    if(popup.loading)return window.ApexModuleLoading?.localCard().outerHTML || '<p class="sr-loading" role="status">Loading eligible held batches…</p>';
    if(popup.error)return `<p class="sr-coverage-error">${esc(popup.error)}</p>${button('retry-popup','Retry')}`;
    if(!popup.rows.length)return '<div class="sr-info">No eligible held batch is available for the original item.</div>';
    const rows=popup.rows.map(row=>`<tr id="csrHeldPosition-${ident(row.holding_position_id)}">${td('batch',esc(row.batch||'—')+`<small>${esc(row.holding_reference||'Holding '+row.holding_id)}</small>`)}${td('mfg',dateText(row.mfg_date))}${td('exp',dateText(row.exp_date))}${td('location',esc(row.location||'—'))}${td('available',fmt(row.available_qty),'sr-number')}${td('quantity',`<input id="csrManualQty-${ident(row.holding_position_id)}" type="text" inputmode="numeric" class="sr-qty-input" autocomplete="off" data-manual-qty="${esc(row.holding_position_id)}" value="${esc(popup.manual.get(String(row.holding_position_id))?.quantity||'')}" aria-label="Select quantity from batch ${esc(row.batch)} at ${esc(row.location)}">`,'sr-number')}</tr>`).join('');
    return table('manual_batches',rows)+pagination()+`<div class="csr-manual-action">${button('add-manual',popup.editId?'Save Changes':'Add to Response','primary','id="csrAddManual"')}</div>`;
  }
  function renderPopup(){
    if(!popup)return;const line=popupLine(),allowed=replacement(popup.lineId),edit=editAddition();
    document.getElementById('csrAllocationTitle').textContent=edit?'Edit Prepared Allocation':'Allocate Qty';
    document.getElementById('csrPopupBody').innerHTML=`<div class="csr-popup-target"><strong>${esc(line.po_line||'—')} · ${esc(line.item_name)}</strong><span>${allowed?'Replacement Allowed':'Original Only'}</span><small>Qty to Allocate: ${fmt(cover(line))} · Already Added: ${fmt(lineActual(popup.lineId,popup.editId))} actual units · Remaining Coverage: ${fmt(popupRemaining())}</small></div>${edit?'<div class="sr-info">Changes replace this prepared addition after validation. Its existing claim is retained until Save Changes succeeds.</div>':''}${!allowed?`<label class="csr-manual-toggle" for="csrManualToggle"><input id="csrManualToggle" type="checkbox"${popup.mode==='MANUAL'?' checked':''}>Manual Batch Selection</label><p class="sr-inline-note">${popup.mode==='MANUAL'?'Eligible batches are listed in FEFO order. Confirm selected quantities below.':'Automatic FEFO selects the earliest eligible expiry first.'}</p>`:`<p class="sr-inline-note">Enter actual stock units. For a different item, declare the original quantity covered using the applicable Celiac denomination requirements.</p>${edit?'':`<div class="csr-item-search"><input id="csrHeldSearch" class="sr-text-input" type="search" aria-label="Search Celiac held items" placeholder="Search held items" value="${esc(popup.q)}">${button('search-held','Search')}</div>`}`}${popup.mode==='MANUAL'?manualMarkup():itemsMarkup()}${popupAdded()}`;
    updateCounter();
  }
  async function fetchPopup(page=1,{defaults=false}={}){
    if(!popup)return;const current=popup,sequence=++popupSequence;popupAbort?.abort();popupAbort=new AbortController();popup.page=page;popup.loading=true;popup.error='';renderPopup();
    const manual=popup.mode==='MANUAL',edit=editAddition();
    try{
      const query={request_line_id:popup.lineId,page,editing_allocation_id:popup.editId||null,...(manual?{item_id:popupLine().item_id}:{q:edit?(edit.item_code||edit.item_name):popup.q})};
      const data=await requestJson(url(manual?'batches':'items',query),{signal:popupAbort.signal});if(current!==popup||sequence!==popupSequence)return;
      let rows=(data.rows||[]).map(row=>({...row,item_id:String(row.item_id),holding_position_id:row.holding_position_id==null?null:String(row.holding_position_id),available_qty:String(row.available_qty)}));
      if(edit&&!manual)rows=rows.filter(row=>row.item_id===String(edit.item_id));
      popup.rows=rows;popup.page=Math.max(1,Number(data.page)||page);popup.pages=edit&&!manual?1:Math.max(1,Number(data.pages)||1);
      if(manual){for(const row of rows){const id=String(row.holding_position_id);if(popup.manual.has(id))popup.manual.get(id).item=row;else popup.manual.set(id,{item:row,quantity:defaults&&edit?String(popup.editDetails.find(d=>String(d.holding_position_id)===id)?.quantity||''):''});}}
      else for(const row of rows){const entry=entryFor(row);entry.item=row;if(defaults){if(edit){entry.quantity=String(edit.quantity);entry.coverage=String(edit.covered_qty);}else if(!replacement(popup.lineId)){entry.quantity=String(min(popupRemaining(),num(row.available_qty)));if(entry.quantity==='0')entry.quantity='';}}}
    }catch(error){if(error.name!=='AbortError'&&current===popup&&sequence===popupSequence)popup.error=error.message;}
    finally{if(current===popup&&sequence===popupSequence){popup.loading=false;renderPopup();}}
  }
  async function openPopup(lineId,additionId=''){
    const line=byId(lineId);if(!line)return;message('',true);popupAbort?.abort();popupSequence++;
    popup={lineId:String(lineId),editId:String(additionId||''),editDetails:[],mode:'FEFO',rows:[],entries:new Map(),manual:new Map(),q:'',page:1,pages:1,loading:true,error:''};
    const edit=editAddition(),current=popup;if(edit?.method==='MANUAL')popup.mode='MANUAL';renderPopup();if(!dialog.open)dialog.showModal();
    if(edit){try{const detail=await requestJson(additionUrl(edit.id,'details'));if(current!==popup)return;popup.editDetails=detail.rows||[];}catch(error){message(error.message,true);return;}}
    await fetchPopup(1,{defaults:true});
  }
  function closePopup(){if(busy)return;popupAbort?.abort();popupSequence++;popup=null;if(dialog.open)dialog.close();renderResponse();}
  async function addItem(itemId){
    if(!popup||busy)return;const entry=popup.entries.get(String(itemId));if(!entry)return;const problem=entryProblem(entry);if(problem){message(problem,true);return;}
    const data=await mutate(popup.editId?additionUrl(popup.editId,'update'):url('allocations'),{request_line_id:popup.lineId,item_id:String(itemId),quantity:String(num(entry.quantity)),covered_qty:String(String(itemId)===String(popupLine().item_id)?num(entry.quantity):num(entry.coverage)),method:'FEFO'},{inside:true});
    if(!data)return;adopt(data);entry.quantity='';entry.coverage='';popup.editId='';popup.editDetails=[];summary();renderResponse();await fetchPopup(popup.page);message('',true);
  }
  async function addManual(){
    if(!popup||busy)return;const problem=manualProblem();if(problem){message(problem,true);return;}const positions=[...popup.manual.values()].filter(row=>num(row.quantity)>0n).map(row=>({holding_position_id:String(row.item.holding_position_id),quantity:String(num(row.quantity))}));
    const data=await mutate(popup.editId?additionUrl(popup.editId,'update'):url('allocations'),{request_line_id:popup.lineId,item_id:popupLine().item_id,quantity:String(sum(positions.map(p=>p.quantity))),method:'MANUAL',positions},{inside:true});
    if(!data)return;adopt(data);popup.editId='';popup.editDetails=[];popup.manual.clear();summary();renderResponse();await fetchPopup(popup.page);
  }
  async function removeAddition(id){
    const data=await mutate(additionUrl(id,'remove'),{reason:'Removed from prepared Celiac response.'},{inside:dialog.open});if(!data)return;adopt(data);renderResponse();if(popup){if(popup.editId===String(id)){popup.editId='';popup.editDetails=[];popup.entries.clear();popup.manual.clear();}await fetchPopup(popup.page);}
  }
  async function loadDetails(node){const id=node.dataset.additionDetail;if(!node.open||!id)return;const host=node.querySelector('[data-detail-body]');if(detailsCache.has(id)){host.innerHTML=positionDetails(detailsCache.get(id));return;}host.textContent='Loading exact stock details…';try{const data=await requestJson(additionUrl(id,'details'));detailsCache.set(id,data.rows||[]);if(node.isConnected)host.innerHTML=positionDetails(data.rows||[]);}catch(error){if(node.isConnected)host.textContent=error.message;}}
  async function summaryPdf(){
    if(busy||pdfBusy)return;pdfBusy=true;lockControls();message();
    try{const response=await fetch(url('summary_pdf'),{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':csrf,Accept:'application/pdf'},body:JSON.stringify({version:prep().version,remarks:state.remarks})});if(!response.ok||!(response.headers.get('Content-Type')||'').includes('application/pdf')){const data=await response.json().catch(()=>null);throw new Error(errorMessage(data,'The prepared response PDF could not be generated.'));}const object=URL.createObjectURL(await response.blob()),a=document.createElement('a');a.id='csrSummaryDownload';a.href=object;a.download=(cfg.request.reference||'Celiac-Response')+'-Summary.pdf';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(object),1000);}
    catch(error){message(error.message);}
    finally{pdfBusy=false;lockControls();}
  }
  async function submit(){
    if(busy||pdfBusy)return;
    const unresolved=selectedLines().filter(line=>{const progress=lineProgress(line);return progress.remaining>0n&&!progress.confirmed;});
    if(unresolved.length){message('Complete the following requested lines before submitting:\n'+unresolved.map(line=>`PO Line ${line.po_line||'—'} · ${line.item_name}: ${fmt(lineProgress(line).remaining)} remaining`).join('\n')+'\nUse Allocate Qty to prepare stock, or Unable to Supply to confirm the remaining shortage.');return;}
    const data=await mutate(url('send'),{remarks:state.remarks});if(data?.redirect_url)location.assign(data.redirect_url);
  }
  root.addEventListener('click',async event=>{
    const control=event.target.closest('[data-action]');if(!control||control.disabled||busy)return;const action=control.dataset.action;
    if(action==='retry')return load('',true);
    if(action==='back'){if(state.step>1){state.step--;message();render();}return;}
    if(action==='continue-date'){if(await saveSelection()){state.step=2;render();}return;}
    if(action==='continue-stock'){const problem=dateProblem();if(problem){message(problem);return;}const data=await mutate(url('timing'),{delivery_timing:timingPayload(),remarks:state.remarks});if(data){adopt(data);state.step=3;render();}return;}
    if(action==='change-po'){state.poPickerOpen=true;renderSelection();return;}
    if(action==='search-po')return searchPo();
    if(action==='po-prev'||action==='po-next')return searchPo(state.poPage+(action==='po-next'?1:-1),false);
    if(action==='select-po')return load(control.dataset.poId);
    if(action==='allocate')return openPopup(control.dataset.line);
    if(action==='shortage')return openShortage(control.dataset.line);
    if(action==='cancel-shortage')return closeShortage();
    if(action==='confirm-shortage')return saveShortage('confirm');
    if(action==='undo-shortage')return saveShortage('undo');
    if(action==='done')return closePopup();
    if(action==='search-held'){popup.q=document.getElementById('csrHeldSearch')?.value.trim()||'';return fetchPopup();}
    if(action==='popup-prev'||action==='popup-next')return fetchPopup(popup.page+(action==='popup-next'?1:-1));
    if(action==='retry-popup')return fetchPopup(popup.page);
    if(action==='add-item')return addItem(control.dataset.item);
    if(action==='add-manual')return addManual();
    if(action==='remove-allocation')return removeAddition(control.dataset.addition);
    if(action==='edit-allocation'){const addition=allocations().find(row=>String(row.id)===control.dataset.addition);if(addition)return openPopup(addition.request_line_id,addition.id);return;}
    if(action==='summary-pdf')return summaryPdf();
    if(action==='submit')return submit();
  });
  root.addEventListener('change',event=>{
    const node=event.target;if(busy)return;
    if(node.matches('[data-select-line]')){const line=cfg.lines.find(row=>row.key===node.dataset.selectLine);if(node.checked){state.selected.add(line.key);if(!state.covers.has(line.key))state.covers.set(line.key,initialCover(line));}else{state.selected.delete(line.key);state.replaces.delete(line.key);}updateSelection();}
    else if(node.id==='srSelectAll'){for(const line of cfg.lines.filter(row=>limit(row)>0n))if(node.checked){state.selected.add(line.key);if(!state.covers.has(line.key))state.covers.set(line.key,initialCover(line));}else{state.selected.delete(line.key);state.replaces.delete(line.key);}updateSelection();}
    else if(node.matches('[data-replace-line]')){if(node.checked&&state.selected.has(node.dataset.replaceLine))state.replaces.add(node.dataset.replaceLine);else state.replaces.delete(node.dataset.replaceLine);updateSelection();}
    else if(node.id==='csrReplaceAll'){for(const line of selectedLines())if(node.checked)state.replaces.add(line.key);else state.replaces.delete(line.key);updateSelection();}
    else if(node.name==='srDateChoice'){state.dateChoice=node.value;document.getElementById('srChangedDate').hidden=node.value==='CONFIRM';updateDate();}
    else if(node.id==='csrManualToggle'&&popup){popup.mode=node.checked?'MANUAL':'FEFO';popup.entries.clear();popup.manual.clear();fetchPopup(1);}
  });
  root.addEventListener('input',event=>{
    const node=event.target;
    if(node.matches('[data-cover-line]')){state.covers.set(node.dataset.coverLine,node.value);updateSelection();}
    else if(node.id==='srDateReason'){state.dateReason=node.value;updateDate();}
    else if(node.id==='csrWarehouseRemarks')state.remarks=node.value;
    else if(node.id==='csrShortageReason')node.removeAttribute('aria-invalid');
    else if(node.matches('[data-item-qty]')&&popup){popup.entries.get(node.dataset.itemQty).quantity=node.value;updateCounter();}
    else if(node.matches('[data-item-cover]')&&popup){popup.entries.get(node.dataset.itemCover).coverage=node.value;updateCounter();}
    else if(node.matches('[data-manual-qty]')&&popup){popup.manual.get(node.dataset.manualQty).quantity=node.value;updateCounter();}
  });
  root.addEventListener('keydown',event=>{if(event.key!=='Enter')return;if(event.target.id==='srPoQuery'){event.preventDefault();searchPo();}else if(event.target.id==='csrHeldSearch'){event.preventDefault();popup.q=event.target.value.trim();fetchPopup();}});
  root.addEventListener('apex:date-selected',event=>{if(event.target.closest?.('[data-date-range="warehouse_response_delivery"]')){const range=event.target.closest('[data-date-range]');state.from=range.querySelector('[data-range-bound="from"]').value;state.to=range.querySelector('[data-range-bound="to"]').value;updateDate();}});
  root.addEventListener('toggle',event=>{if(event.target.matches?.('[data-addition-detail]'))loadDetails(event.target);},true);
  dialog.addEventListener('cancel',event=>{event.preventDefault();closePopup();});
  shortageDialog.addEventListener('cancel',event=>{event.preventDefault();closeShortage();});
  window.addEventListener('pagehide',()=>{reads?.abort();poAbort?.abort();popupAbort?.abort();});
  load('',true);
})();
