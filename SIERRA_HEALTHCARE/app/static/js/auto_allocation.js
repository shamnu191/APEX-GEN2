/* 0179 Healthcare funded-only global Auto Allocation. No client stock authority or offline writes. */
(() => {
  'use strict';
  const root = document.getElementById('aaWorkspace');
  const configNode = document.getElementById('aaConfig');
  if (!root || !configNode || root.dataset.initialized) return;
  root.dataset.initialized = 'true';
  const config = JSON.parse(configNode.textContent);
  if (config.workspace !== 'healthcare' || document.body.dataset.workspace === 'life') return;
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const num = value => {if(value===null||value===undefined||value==='')return 'Unavailable';try{return BigInt(value).toLocaleString();}catch(_){return 'Invalid quantity';}};
  const defaultFilters = () => ({q:'',po_type_id:'',item_type_id:'',date_mode:'all',date_from:null,date_to:null,minimum_coverage:'',distribution_percent:'',area:''});
  const storage = window.ApexWorkspaceStorage?.session;
  const storageKey = `auto-allocation:0159:${config.actor}`;
  let state = {ids:[],entries:{},manual_quantities:{},pendingFilters:null,filters:defaultFilters(),session_token:config.session_token,version:null,draft_id:null,page:1,initialHandled:false};
  let plan = null, reviewToken = null, transactionBusy = false, committed = false, eligibleTotal = null;
  let selectionRevision=0, searchBusy=false, appliedDraftFilters=null;
  let lastResultRows=[], lastPools=[], tablePageToken=null, activeRequestKey=null, planTicket=0, planController=null;
  const pendingQtyEdits=new Map();
  let diagnosticController, diagnosticTicket=0, draftController, draftTicket=0;
  const dialog=$('aaDialog');
  let dialogResolve=null, dialogOrigin=null;
  function closeDialog(value=null){if(!dialogResolve)return;const resolve=dialogResolve;dialogResolve=null;dialog.close();resolve(value);if(dialogOrigin?.isConnected)dialogOrigin.focus();}
  function modal({title,text='',details=[],actions=[{label:'Close',value:'close'}],kind='info'}){
    if(dialogResolve)return Promise.resolve(null);
    dialogOrigin=document.activeElement;dialog.dataset.kind=kind;
    $('aaDialogTitle').textContent=title;$('aaDialogText').textContent=text;$('aaDialogSymbol').textContent=kind==='error'?'!':kind==='success'?'✓':'?';
    const content=$('aaDialogDetails');content.replaceChildren();for(const item of details){const p=document.createElement('div');p.textContent=item;content.append(p);}
    const footer=$('aaDialogActions');footer.replaceChildren();
    for(const action of actions){const node=document.createElement(action.url?'a':'button');node.className='btn '+(action.primary?'btn-primary':'btn-secondary');node.textContent=action.label;
      if(action.url){node.href=action.url;}else{node.type='button';node.addEventListener('click',()=>closeDialog(action.value));}footer.append(node);}
    const result=new Promise(resolve=>{dialogResolve=resolve;});dialog.showModal();footer.querySelector('button,a')?.focus();return result;
  }
  dialog.addEventListener('cancel',event=>{event.preventDefault();closeDialog();});
  $('aaDialogClose').addEventListener('click',()=>closeDialog());
  function errorDialog(message){return modal({title:'Allocation could not be completed',text:message,kind:'error'});}
  const coverage=row=>`<span class="aa-coverage ${!row.eligible&&row.validation?'is-invalid':row.coverage==='100.00'?'is-full':'is-partial'}">${esc(row.coverage)}%</span>`;
  // The server groups by canonical PO line, Item and normalized printed batch.
  // row.batches remains the exact physical source list used for reservations.
  function selectedBatches(row) {
    const batches=row.display_batches||[];
    const total=batches.reduce((sum,b)=>sum+BigInt(b.qty),0n);
    if(total!==BigInt(row.qty||0))throw new Error('Batch and location totals do not reconcile. Recalculate before booking.');
    return batches;
  }
  function lineStatus(row){
    const text=committed?'COMMITTED — BOOKED':row.allocation_status||row.validation;
    const tone=committed?'ready':row.status_tone||'attention';
    /* apex-table-fragment: auto_allocation.line_status */ return `<span class="aa-line-status aa-status-${esc(tone)}">${esc(text)}</span><small class="aa-line-note">${esc(committed?'Original committed allocation':row.status_note||'')}</small>`;
  }
  function batchDetails(row) {
    if(!row.batches?.length)return '<span class="aa-notice">No allocated stock</span>';
    const batches=selectedBatches(row);
    if(batches.length>1)return `<button type="button" class="btn btn-secondary aa-batch-button" data-batches="${esc(row.id)}" aria-haspopup="dialog" aria-controls="aaBatchDialog">Multiple Batches (${batches.length})</button>`;
    const b=batches[0];
    /* apex-table-fragment: auto_allocation.batch_details */ return `<span class="aa-single-batch"><strong>${esc(b.batch)}</strong><small>MFG ${esc(b.mfg_date||'—')} · EXP ${esc(b.exp_date||'—')}</small><small class="aa-single-qty">Quantity ${num(b.qty)}</small></span>`;
  }
  const batchDialog=$('aaBatchDialog');let batchOrigin=null;
  function closeBatches(){if(!batchDialog?.open)return;batchDialog.close();if(batchOrigin?.isConnected)batchOrigin.focus();batchOrigin=null;}
  function openBatches(id,origin){
    if(transactionBusy||!batchDialog||dialog?.open)return;
    const row=lastResultRows.find(r=>String(r.id)===String(id)) || plan?.rows.find(r=>String(r.id)===String(id)) || plan?.skipped_rows?.find(r=>String(r.id)===String(id));if(!row)return;
    try{
      const batches=selectedBatches(row);batchOrigin=origin;
      $('aaBatchContext').textContent=`PO ${row.po_number} · Line ${row.line_number}`;
      $('aaBatchIdentity').replaceChildren(document.createTextNode(row.item_name||'Item unavailable'));
      const identity=document.createElement('small');identity.textContent=`${row.item_code||''}${row.nupco?' · NUPCO '+row.nupco:''}`;$('aaBatchIdentity').append(identity);
      $('aaBatchRows').innerHTML=batches.map(b=>`<tr><td>${esc(b.batch)}</td><td>${esc(b.mfg_date||'—')}</td><td>${esc(b.exp_date||'—')}</td><td class="num">${num(b.qty)}</td></tr>`).join('');
      $('aaBatchTotal').textContent=num(row.qty);
      $('aaBatchNotice').textContent=committed?'Actual committed allocation snapshot. Current stock may have changed.':'Provisional proposal. No stock is reserved until booking succeeds.';
      batchDialog.showModal();$('aaBatchScroll').scrollTop=0;$('aaBatchDone').focus();
    }catch(error){notify(error.message,true);errorDialog(error.message);}
  }
  batchDialog?.addEventListener('cancel',event=>{event.preventDefault();closeBatches();});
  $('aaBatchClose')?.addEventListener('click',closeBatches);$('aaBatchDone')?.addEventListener('click',closeBatches);
  let lineController, lineTicket = 0, proposalController, proposalTicket = 0;
  const readOnly = config.mode === 'view';
  function notify(text, error=false) {
    const node = $('aaMessage'); node.hidden = !text; node.dataset.error = String(error); node.textContent = text || '';
  }
  function persist() {
    if (readOnly || committed) return;
    try { storage?.setItem(storageKey, JSON.stringify(state)); } catch (_) { /* Server drafts remain available. */ }
  }
  function restore() {
    try {
      const saved = JSON.parse(storage?.getItem(storageKey) || 'null');
      if (saved && Array.isArray(saved.ids) && saved.ids.length <= config.max_selection && saved.ids.every(id => /^[1-9][0-9]{0,18}$/.test(id)) && typeof saved.session_token === 'string') {
        const oldEntries=saved.entries||{};
        const oldPercentages=new Set(Object.values(oldEntries).map(e=>e?.distribution_percent??'').filter(value=>value!==''&&value!=null));
        const oldDistribution=Object.values(saved.distributions||{}).filter(value=>value!==''&&value!=null);
        for(const value of oldDistribution)oldPercentages.add(value);
        const restoredFilters={...defaultFilters(),...(saved.filters||{})};
        // Upgrade old tab state only if all old inputs agree. Mixed old
        // percentages require user review; never silently choose one.
        const legacyWarning=(!restoredFilters.distribution_percent&&oldPercentages.size>1);
        if(!restoredFilters.distribution_percent&&oldPercentages.size===1)restoredFilters.distribution_percent=[...oldPercentages][0];
        const entries=Object.fromEntries(Object.entries(oldEntries).map(([id,e])=>[id,{reference:e?.reference||'',delivery_date:e?.delivery_date||null}]));
        state={...state,...saved,filters:restoredFilters,pendingFilters:saved.pendingFilters?{...defaultFilters(),...saved.pendingFilters}:null,entries,legacyDistributionWarning:legacyWarning};
        delete state.distributions;
        state.manual_quantities=state.manual_quantities || restoredFilters.manual_quantities || {};
        state.manual_quantities=Object.fromEntries(Object.entries(state.manual_quantities).filter(([id,qty])=>/^[1-9][0-9]{0,18}$/.test(id)&&/^[0-9]{1,19}$/.test(String(qty))));
      }
    } catch (_) { storage?.removeItem(storageKey); }
  }
  const exactMode = () => state.filters.mode === 'excel_booking';
  function exactUI(){
    root.classList.toggle('aa-excel-targets',exactMode());
    if($('aaFilters'))$('aaFilters').hidden=false;
    if($('aaAutoAllocate')) {
      $('aaAutoAllocate').hidden=!exactMode();
      $('aaAutoAllocate').textContent='Apply Strategy & Recalculate';
    }
    if($('aaExcelNotice'))$('aaExcelNotice').hidden=!exactMode();
    if($('aaResetAuto'))$('aaResetAuto').hidden=exactMode();
    if($('aaContinue'))$('aaContinue').textContent=exactMode()?'Review Eligible Lines':'Continue to Allocation Summary';
    if($('aaEligibleReview'))$('aaEligibleReview').hidden=!exactMode()||committed||readOnly||!plan?.summary.invalid;
    if($('aaThresholdNote'))$('aaThresholdNote').hidden=false;
    if(exactMode()&&$('aaDistributionNote'))$('aaDistributionNote').textContent='Edit Qty to Book and recalculate FEFO. Partial quantities meeting Minimum Coverage can be booked. The original target remains visible.';
    if(exactMode()&&$('aaProvisionalNote')&&!committed)$('aaProvisionalNote').textContent='Uploaded targets are provisional until Confirm & Book. Saving a draft does not reserve stock.';
    if($('aaGroupingNote')&&exactMode())$('aaGroupingNote').textContent='Book the reviewed proposed quantity. One booking per PO line preserves every physical source. Blank references use automatic BK numbering.';
  }
  function payload() {return {manual_quantities:{...state.manual_quantities},ids:[...state.ids],entries:Object.fromEntries(state.ids.map(id=>[id,{reference:state.entries[id]?.reference||'',delivery_date:state.entries[id]?.delivery_date||null}])),filters:state.filters,session_token:state.session_token,version:state.version,draft_id:state.draft_id,review_token:reviewToken};}
  async function api(path, {method='GET',data,signal,blob=false,pdf=false}={}) {
    const headers = {'Accept':pdf?'application/pdf':blob?'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'application/json','X-Requested-With':'XMLHttpRequest'};
    if (method !== 'GET') {headers['Content-Type']='application/json'; headers['X-CSRFToken']=document.querySelector('meta[name="csrf-token"]')?.content || '';}
    const response = await fetch(config.api + path,{method,headers,body:data?JSON.stringify(data):undefined,credentials:'same-origin',redirect:'error',cache:'no-store',signal,erpSkipLoading:true});
    if (response.status === 401 || response.status === 403) throw new Error('Your session or permissions do not allow this request. Sign in again or contact Healthcare Admin.');
    const type = response.headers.get('Content-Type') || '';
    if (pdf && response.ok && type.includes('application/pdf')) return response.blob();
    if (blob && response.ok && type.includes('spreadsheetml')) return response.blob();
    if (!type.includes('application/json')) throw new Error(`Unexpected server response (${response.status}). No automatic navigation was performed.`);
    const result = await response.json();
    if (!response.ok || result.ok === false) throw new Error(result.message || `Request failed (${response.status}).`);
    return result;
  }
  function showPager(pagination, callback) {
    const node = $('aaPager'); if (!node) return;
    node.replaceChildren();
    const range=root.querySelector('[data-list-range]');if(range)range.textContent=`${pagination.total?(pagination.page-1)*pagination.per_page+1:0}–${Math.min(pagination.page*pagination.per_page,pagination.total)} of ${pagination.total}`;
    $('aaRecordCount').textContent = `${num(pagination.total)} records · Page ${pagination.page} of ${pagination.pages}`;
    const count = Math.min(pagination.pages,window.innerWidth < 540 ? 3 : window.innerWidth < 900 ? 6 : 10);
    const start = Math.max(1,Math.min(pagination.page-Math.floor(count/2),pagination.pages-count+1));
    function button(text,page,disabled,current=false) {
      const btn=document.createElement('button'); btn.type='button'; btn.className='btn btn-secondary pagination-page';btn.textContent=root.dataset.mode==='drafts'?({'First':'«','Previous':'‹','Next':'›','Last':'»'}[text]||text):text;btn.setAttribute('aria-label',text);btn.disabled=disabled;
      btn.id='aaPager-'+(/^\d+$/.test(text)?'page-'+text:text.toLowerCase());
      if(current) btn.setAttribute('aria-current','page');
      btn.addEventListener('click',()=>callback(page)); node.append(btn);
    }
    button('First',1,pagination.page===1);
    button('Previous',pagination.page-1,pagination.page===1);
    for(let i=start;i<start+count;i++) button(String(i),i,false,i===pagination.page);
    button('Next',pagination.page+1,pagination.page===pagination.pages);
    button('Last',pagination.pages,pagination.page===pagination.pages);
  }
  function filtersToForm() {
    const form=$('aaFilters'); if(!form) return;
    for(const [key,value] of Object.entries(state.pendingFilters || state.filters)) if(form.elements.namedItem(key)) form.elements.namedItem(key).value=value || (key==='date_mode'?'all':'');
    dateControls();
  }
  function dateControls() {
    const form=$('aaFilters'); if(!form) return;
    const from=form.elements.date_from,to=form.elements.date_to;
    const legacyBoundary=from.value&&!to.value&&['before','after'].includes(form.elements.date_mode.value);
    if(!legacyBoundary){form.elements.date_mode.value=from.value?'between':'all';if(from.value&&!to.value)to.value=from.value;}
    $('aaFromWrap').hidden=false;$('aaToWrap').hidden=!!to.closest('.apex-date-range');$('aaFromLabel').textContent=legacyBoundary?`Schedule Date (${form.elements.date_mode.value})`:'Schedule Date';
    from.required=false;to.required=false;from.disabled=false;to.disabled=false;
    window.apexDateRanges?.mount();
  }

  const percentageOrderWarning='Distribution (%) must be equal to or greater than Minimum PO Coverage (%).';
  function typedPercent(value){
    const raw=String(value??'').trim();
    if(raw==='')return null;
    if(!/^[0-9]{1,3}(?:\.[0-9]{1,2})?$/.test(raw))return NaN;
    const n=Number(raw);return Number.isFinite(n)&&n>0&&n<=100?n:NaN;
  }
  function invalidPercentagePair(){
    const minimum=typedPercent($('aaMinimumCoverage')?.value),distribution=typedPercent($('aaGlobalDistribution')?.value);
    return minimum!==null&&distribution!==null&&!Number.isNaN(minimum)&&!Number.isNaN(distribution)&&distribution<minimum;
  }
  function percentageEditsPending(){
    const minimum=typedPercent($('aaMinimumCoverage')?.value),distribution=typedPercent($('aaGlobalDistribution')?.value);
    const appliedMin=typedPercent(state.filters.minimum_coverage),appliedDist=typedPercent(state.filters.distribution_percent);
    return minimum!==appliedMin||distribution!==appliedDist;
  }
  function validDistribution(input, report=false){
    if(!input)return true;
    const distribution=typedPercent(input.value);
    const validFormat=distribution===null||!Number.isNaN(distribution);
    const mismatch=validFormat&&invalidPercentagePair();
    const message=!validFormat?'Use blank or a percentage greater than 0 and up to 100 (at most two decimals).':mismatch?percentageOrderWarning:'';
    // Do not invoke the browser's native validity bubble; the Aurora inline
    // warning and the explicit submit guard are the user-facing validation.
    input.setCustomValidity('');input.setAttribute('aria-invalid',String(Boolean(message)));
    const hint=input.parentElement.querySelector('[data-distribution-error]');
    if(hint){hint.textContent=message;hint.hidden=!message;}
    // Inline validation only: no native reportValidity tooltip or browser alert.
    return !message;
  }
  function distributionInputsValid(){
    return validDistribution($('aaGlobalDistribution'));
  }
  function invalidateAllocation(){
    selectionRevision++;proposalController?.abort();++proposalTicket;reviewToken=null;
    $('aaSummarySection')?.setAttribute('aria-busy','false');updateButtons();
    if($('aaDistributionNote'))$('aaDistributionNote').textContent='Inputs changed. Press Recalculate Allocation before reviewing or booking the new proposal.';
  }
  function distributionBreakdown(row){
    if(exactMode())/* apex-table-fragment: auto_allocation.distribution_breakdown */ return `<div class="aa-target-breakdown"><small>Requested Qty to Book: ${num(row.requested_qty)}</small><small>Proposed Allocation: ${num(row.qty)} · Unfunded: ${num(row.shortfall||0)}</small><small>Minimum Coverage: ${row.minimum_coverage==null?'Not entered':esc(row.minimum_coverage)+'%'} · Distribution: ${row.distribution_percent==null?'Not entered':esc(row.distribution_percent)+'%'}</small><small>First pass: ${num(row.initial_qty)} · Additional: ${num(row.additional_qty)}</small></div>`;
    const manual=row.manual_qty!=null?`<small class="aa-manual-tag">Manual Quantity: ${num(row.manual_qty)} (protected)</small>`:'';
    if(row.distribution_percent==null)return manual+'<small>Default earliest-due allocation</small>';
    return manual+`<details class="aa-distribution-breakdown"><summary>Distribution ${esc(row.distribution_percent)}%</summary><small>Initial: ${num(row.initial_qty)} · Additional due-priority: ${num(row.additional_qty)}<br>Final: ${num(row.qty)} · Remaining: ${num(row.remaining)}</small></details>`;
  }
  function syncResultProposals(){ /* Results already come from the same global plan. */ }
  function qtyInput(row){
    const id=String(row.id),value=pendingQtyEdits.has(id)?pendingQtyEdits.get(id):(exactMode()?state.manual_quantities[id]:row.qty);
    /* apex-table-fragment: auto_allocation.quantity_input */ const input=`<input class="aa-auto-qty" type="text" inputmode="numeric" autocomplete="off" value="${esc(value)}" data-auto-qty="${esc(id)}" data-remaining="${esc(row.remaining)}" aria-label="${exactMode()?'Requested Target':'Auto Allocation Quantity'} for PO ${esc(row.po_number)} line ${esc(row.line_number)}" aria-describedby="aaQtyError-${esc(id)}"><small class="aa-invalid aa-qty-error" id="aaQtyError-${esc(id)}" data-qty-error="${esc(id)}" role="alert"></small>`;
    if(exactMode())return `<strong class="aa-proposed-booking">${num(row.qty)}</strong><small>Proposed Booking Qty</small><label class="aa-target-input">Requested Target${input}</label>`;
    return input+(row.manual_qty!=null?'<small class="aa-manual-tag">Manual quantity protected</small>':'');
  }
  function renderLines(rows, before=null){
    lastResultRows=rows;
    $('aaLines').innerHTML=rows.length?rows.map(row=>{
      const old=before?.get(String(row.id)),change=before?(old===undefined?'Newly funded':BigInt(row.qty)>BigInt(old)?'Increased':BigInt(row.qty)<BigInt(old)?'Reduced':''):'';
      const selected=state.ids.includes(String(row.id));
      /* apex-table-row: auto_allocation.eligible_lines */ return `<tr data-line-id="${esc(row.id)}" class="${selected?'is-selected':''} ${change?'aa-plan-changed':''}">
        <td class="aa-select-column"><input type="checkbox" data-select-line="${esc(row.id)}" aria-label="Select PO ${esc(row.po_number)} line ${esc(row.line_number)} for Review and Book" ${selected?'checked':''}></td>
        <td><strong>${esc(row.po_number)}</strong><small>Line ${esc(row.line_number)}</small><small>${esc(row.hospital)}${row.area?' · '+esc(row.area):''}</small><small class="aa-selection-state">${selected?'Selected for review':'Not selected'}</small></td>
        <td class="aa-item">${esc(row.item_name)}<small>${esc(row.item_code)} · ${esc(row.nupco)}</small><span class="aa-result-batches">${batchDetails(row)}</span></td>
        <td class="${row.overdue?'aa-overdue':''}">${esc(row.schedule_date||'No Schedule Date')}${row.overdue?'<small>Overdue</small>':''}</td>
        <td class="num">${num(row.remaining)}</td><td class="num">${num(row.available)}<small>Shared stock pool</small></td>
        <td class="num" data-result-qty>${exactMode()?num(row.qty):qtyInput(row)}</td><td class="num" data-result-coverage>${coverage(row)}${change?`<small class="aa-change-label">${esc(change)}</small>`:''}</td></tr>`;
    }).join(''):'<tr><td colspan="8">No funded PO lines meet the applied coverage and stock rules.</td></tr>';
    syncSelections();
  }
  function currentEligibleRows(){
    return lastResultRows.filter(row=>row.eligible&&BigInt(row.qty)>0n);
  }
  function syncSelections(){
    const locked=transactionBusy||searchBusy||committed||readOnly||pendingQtyEdits.size>0;
    root.querySelectorAll('#aaLines tr[data-line-id]').forEach(row=>{
      const selected=state.ids.includes(row.dataset.lineId);
      row.classList.toggle('is-selected',selected);
      const checkbox=row.querySelector('[data-select-line]');
      if(checkbox){checkbox.checked=selected;checkbox.disabled=locked;}
      const label=row.querySelector('.aa-selection-state');if(label)label.textContent=selected?'Selected for review':'Not selected';
    });
    const checkbox=$('aaSelectPage');if(checkbox){
      const rows=currentEligibleRows(), count=rows.filter(row=>state.ids.includes(String(row.id))).length;
      checkbox.checked=rows.length>0&&count===rows.length;
      checkbox.indeterminate=count>0&&count<rows.length;
      checkbox.disabled=locked||!rows.length;
      checkbox.setAttribute('aria-checked',checkbox.indeterminate?'mixed':String(checkbox.checked));
      checkbox.setAttribute('aria-label',checkbox.checked?'Deselect funded eligible lines on this page':'Select all funded eligible lines on this page');
    }
  }
  function chooseLines(ids, select){
    if(transactionBusy||searchBusy||committed||readOnly||pendingQtyEdits.size)return;
    // Local selection only: use already-funded page rows, not another stock query.
    const pageRows=new Map(lastResultRows.filter(row=>row.eligible&&BigInt(row.qty)>0n).map(row=>[String(row.id),row]));
    const next=new Set(state.ids);
    for(const id of ids){if(select&&pageRows.has(id))next.add(id);else if(!select)next.delete(id);}
    if(next.size>config.max_selection){notify(`Select at most ${config.max_selection} lines per allocation.`,true);syncSelections();return;}
    const known=new Map([...(plan?.rows||[]),...lastResultRows].map(row=>[String(row.id),row]));
    invalidateAllocation();state.ids=[...next];
    for(const id of state.ids)state.entries[id]||={reference:'',delivery_date:null};
    for(const id of Object.keys(state.entries))if(!next.has(id))delete state.entries[id];
    const rows=state.ids.map(id=>known.get(id)).filter(Boolean);
    plan={rows,skipped_rows:plan?.skipped_rows||[],summary:{selected:rows.length,eligible:rows.filter(r=>r.eligible).length,skipped:rows.filter(r=>!r.eligible).length+(plan?.skipped_rows?.length||0),full:rows.filter(r=>r.eligible&&r.qty===r.remaining).length,
      partial:rows.filter(r=>r.eligible&&r.qty!==r.remaining).length,invalid:rows.filter(r=>!r.eligible).length}};
    state.initialHandled=true;persist();syncSelections();renderPlan();
    if($('aaDistributionNote'))$('aaDistributionNote').textContent='Selection updated locally. Stock budgets are unchanged; Continue revalidates the selected lines before review.';
  }
  function renderPools(pools=[],count=pools.length){
    lastPools=pools;
    const node=$('aaStockPools');if(!node)return;
    node.innerHTML=pools.length?`<details class="aa-pool-summary" open><summary>Live stock balances · ${count} pool${count===1?'':'s'}${count>pools.length?' (first '+pools.length+' shown)':''}</summary><div class="aa-scroll"><table class="table aa-table" data-layout-key="auto_allocation.stock_totals" data-layout-defaults="source" data-layout-module="Operations" data-layout-label="Auto Allocation · Live Stock Balances" data-layout-permissions="operations_booked_qty" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;auto_allocation/workspace.html&quot;,&quot;blueprint&quot;:&quot;auto_allocation&quot;,&quot;endpoint&quot;:&quot;auto_allocation.create&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#aaStockPools&quot;}"><thead><tr><th data-layout-column="item" data-layout-label="Item" data-layout-required="true" data-layout-fixed="true">Item</th><th class="num" data-layout-column="eligible_stock_pool" data-layout-label="Eligible Stock Pool" data-layout-required="true" data-layout-fixed="true">Eligible Stock Pool</th><th class="num" data-layout-column="proposed_allocation" data-layout-label="Proposed Allocation" data-layout-required="true" data-layout-fixed="true">Proposed Allocation</th><th class="num" data-layout-column="remaining_unallocated_stock" data-layout-label="Remaining Unallocated Stock" data-layout-required="true" data-layout-fixed="true">Remaining Unallocated Stock</th></tr></thead><tbody>${pools.map(pool=>`<tr><td>${esc(pool.item_name||pool.item_id)}<small>${esc(pool.item_code||'')}${pool.warehouse?' · '+esc(pool.warehouse):''}</small></td><td class="num">${num(pool.eligible_stock)}</td><td class="num">${num(pool.proposed_qty)}</td><td class="num">${num(pool.unallocated_qty)}</td></tr>`).join('')}</tbody></table></div><p class="aa-notice">Provisional planning across all competing lines, not just this page or selection. Inventory Available is unchanged. Different items are never summed together.</p></details>`:'';
  }
  async function refreshWorkspace(context=state.filters,{page=state.page,initialize=false,strict=false,highlight=false}={}){
    if(transactionBusy||committed||readOnly)return;
    const perPage=Number(root.querySelector('[data-list-size]')?.dataset.currentSize||10);
    const data={...payload(),filters:context,page,per_page:perPage,initialize};
    const key=JSON.stringify(data);if(searchBusy&&activeRequestKey===key)return;
    planController?.abort();planController=new AbortController();const ticket=++planTicket;
    proposalController?.abort();++proposalTicket;
    const before=highlight?new Map([...lastResultRows,...(plan?.rows||[])].map(row=>[String(row.id),row.qty])):null;
    searchBusy=true;activeRequestKey=key;reviewToken=null;tablePageToken=null;closeBatches();
    diagnosticController?.abort();++diagnosticTicket;if($('aaDiagnostics'))$('aaDiagnostics').hidden=true;
    $('aaResults')?.setAttribute('aria-busy','true');$('aaSummarySection')?.setAttribute('aria-busy','true');updateButtons();
    if($('aaPlanStatus'))$('aaPlanStatus').textContent='Recalculating the shared stock plan…';
    try{
      const result=await api(strict?'/api/replan':'/api/search',{method:'POST',data,signal:planController.signal});
      if(ticket!==planTicket)return;
      if(result.rows.some(row=>!row.eligible||!row.qty||BigInt(row.qty)<=0n))throw new Error('The server returned an unfunded result. Recheck the plan.');
      state.filters=result.filters;state.page=result.pagination.page;state.initialHandled=true;
      state.ids=result.selected_ids;state.entries=result.entries;state.manual_quantities=result.manual_quantities||{};
      eligibleTotal=result.pagination.total;plan=result.proposal;reviewToken=plan.review_token;tablePageToken=result.page_token;
      for(const [id,value] of pendingQtyEdits)if(String(state.manual_quantities[id])===String(value).replaceAll(',',''))pendingQtyEdits.delete(id);
      renderLines(result.rows,before);showPager(result.pagination,p=>loadLines(p));renderPlan();renderPools(result.pools,result.pool_count);persist();
      const invalid=plan.summary.invalid;
      if($('aaPlanStatus'))$('aaPlanStatus').textContent=highlight?'Allocation updated. Extra stock comes from unused balance, then latest-due unprotected lines. Newly unfunded selections remain below for review.':`${result.pagination.total} funded eligible lines · ${result.plan_summary?.funded_items??'—'} funded items · One shared plan across all result pages.`;
      if($('aaDistributionNote'))$('aaDistributionNote').textContent='Applied plan uses one stock budget across the candidate scope and retained selections. Press Enter in Search to apply pending filter edits.';
      if(invalid)notify(exactMode()?'Review Eligible Lines to continue. Skipped lines stay visible and will not be booked.':'Some selected lines need attention. Correct or remove them before booking.',!exactMode());
      else notify('Shared allocation plan updated. No stock has been reserved.');
      return true;
    }catch(error){
      if(error.name!=='AbortError'&&ticket===planTicket){
        reviewToken=null;notify(error.message,true);
        if($('aaPlanStatus'))$('aaPlanStatus').textContent=error.message+' Use Recalculate Allocation or Reset to Auto to retry.';
        for(const input of root.querySelectorAll('[data-auto-qty]')){
          if(pendingQtyEdits.has(input.dataset.autoQty)){
            const hint=$('aaQtyError-'+input.dataset.autoQty);if(hint)hint.textContent=error.message;
            input.setAttribute('aria-invalid','true');
          }
        }
      }
      return false;
    }finally{if(ticket===planTicket){searchBusy=false;activeRequestKey=null;$('aaResults')?.setAttribute('aria-busy','false');$('aaSummarySection')?.setAttribute('aria-busy','false');updateButtons();}}
  }
  async function loadLines(page=1,initial=false){return refreshWorkspace(state.filters,{page,initialize:initial&&!state.initialHandled});}
  function validateQty(input,report=false){
    const raw=input.value.trim();let message='',normalized=null;
    if(!/^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$/.test(raw))message='Enter a whole number of units, zero or greater.';
    else{
      normalized=String(BigInt(raw.replaceAll(',','')));
      if(exactMode()&&BigInt(normalized)<=0n)message='Requested Target must be positive.';
      if(BigInt(normalized)>9223372036854775807n)message='Quantity exceeds the supported range.';
      else if(!exactMode()&&BigInt(normalized)>BigInt(input.dataset.remaining))message='Quantity cannot exceed this line’s Remaining Quantity.';
    }
    input.setCustomValidity(message);input.setAttribute('aria-invalid',String(Boolean(message)));
    const hint=$('aaQtyError-'+input.dataset.autoQty);if(hint)hint.textContent=message;
    if(report&&message)input.reportValidity();return message?null:normalized;
  }
  function commitQty(input){
    if(transactionBusy||committed||readOnly)return;
    const id=input.dataset.autoQty,raw=input.value.trim();
    // Do not clear a server error (and move the clicked button) on the blur
    // immediately following Enter. Retry/Reset are explicit actions.
    if(/^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$/.test(raw)&&state.manual_quantities[id]===String(BigInt(raw.replaceAll(',',''))))return;
    const value=validateQty(input,true);if(value===null)return;
    if(!(id in state.manual_quantities)&&Object.keys(state.manual_quantities).length>=config.max_selection){notify('Manual quantity limit reached. Reset an existing override first.',true);return;}
    state.manual_quantities[id]=value;pendingQtyEdits.set(id,value);state.initialHandled=true;persist();
    if(config.mode==='create')refreshWorkspace(state.filters,{strict:true,highlight:true});
    else recalculate();
  }
  function updateButtons() {
    const pendingInvalid=invalidPercentagePair()||percentageEditsPending();
    const valid=Boolean(plan && plan.summary.invalid===0 && state.ids.length && reviewToken && !transactionBusy && !searchBusy && pendingQtyEdits.size===0 && !pendingInvalid);
    if($('aaContinue')) $('aaContinue').disabled=!(plan&&(exactMode()?plan.rows.some(r=>r.eligible):plan.summary.invalid===0)&&state.ids.length&&!transactionBusy&&!searchBusy&&!pendingQtyEdits.size&&!pendingInvalid);
    if($('aaEligibleReview'))$('aaEligibleReview').disabled=!(plan?.rows.some(r=>r.eligible)&&!transactionBusy&&!searchBusy&&!pendingQtyEdits.size&&!pendingInvalid);
    // Header and row checkbox state is synchronized together below.
    if($('aaExportPage'))$('aaExportPage').disabled=!lastResultRows.length||!tablePageToken||transactionBusy||searchBusy||pendingQtyEdits.size>0||pendingInvalid;
    syncSelections();
    if($('aaConfirm')) $('aaConfirm').disabled=!valid || committed;
    if($('aaExport')) $('aaExport').disabled=committed?transactionBusy:!(plan&&state.ids.length&&reviewToken&&!transactionBusy&&!searchBusy&&!pendingQtyEdits.size&&!pendingInvalid);
    if($('aaSave')) $('aaSave').disabled=!state.ids.length || transactionBusy || searchBusy || committed || pendingQtyEdits.size>0 || pendingInvalid;
    if($('aaRecheck')) $('aaRecheck').disabled=transactionBusy||committed||invalidPercentagePair();
    if($('aaApplyReference')) $('aaApplyReference').disabled=transactionBusy||committed;
    if($('aaRecalculate'))$('aaRecalculate').disabled=transactionBusy||committed||readOnly||invalidPercentagePair();
    if($('aaResetAuto'))$('aaResetAuto').disabled=transactionBusy||committed||readOnly;
    root.querySelectorAll('[data-guarantee]').forEach(button=>{
      const row=plan?.rows.find(row=>String(row.id)===button.dataset.guarantee);
      button.disabled=transactionBusy||(!committed&&(readOnly||!reviewToken||!row?.eligible));
    });
  }
  function metrics(summary) {
    const groups=exactMode()?new Set((plan?.rows||[]).map(row=>row.order_id)).size:new Set(state.ids.map(id=>String(state.entries[id]?.reference||'').trim()).filter(Boolean)).size;
    const values=[...(config.mode==='create'?[['Eligible PO lines',eligibleTotal]]:[]),['Selected lines',summary.selected],...(exactMode()?[['Eligible for Booking',committed?0:(plan?.rows||[]).filter(r=>r.eligible).length],['Skipped',summary.skipped??summary.invalid]]:[['Full coverage',summary.full],['Partial coverage',summary.partial],['Needs attention',summary.invalid]]),...(config.mode!=='create'?[['Booking groups',groups]]:[])];
    $('aaMetrics').innerHTML=values.map(([label,value])=>`<div class="aa-metric"><strong>${value===null?'—':num(value)}</strong>${esc(label)}</div>`).join('');
  }
  function renderPlan() {
    exactUI();
    for(const id of ['aaAppliedCoverage','aaSelectionCoverage'])if($(id))$(id).textContent=state.filters.minimum_coverage?`${state.filters.minimum_coverage}%`:'Not entered';
    if($('aaAppliedDistribution'))$('aaAppliedDistribution').textContent=state.filters.distribution_percent?`${state.filters.distribution_percent}%`:'Default Allocation';
    closeBatches();
    if(!plan) { $('aaReview').innerHTML='<p>Select an eligible PO line to calculate its allocation.</p>';metrics({selected:state.ids.length,full:0,partial:0,invalid:0});updateButtons();return; }
    metrics(plan.summary);
    const compact=config.mode==='create';
    if(compact) {
      $('aaReview').innerHTML='<table class="table aa-table" data-layout-key="auto_allocation.selected_lines" data-layout-defaults="source" data-layout-module="Operations" data-layout-label="Auto Allocation · Selected Lines" data-layout-permissions="operations_booked_qty" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;auto_allocation/workspace.html&quot;,&quot;blueprint&quot;:&quot;auto_allocation&quot;,&quot;endpoint&quot;:&quot;auto_allocation.create&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#aaReview&quot;}"><thead><tr><th data-layout-column="po_line" data-layout-label="PO / Line" data-layout-required="true" data-layout-fixed="true">PO / Line</th><th data-layout-column="item" data-layout-label="Item" data-layout-required="true" data-layout-fixed="true">Item</th><th data-layout-column="schedule_date" data-layout-label="Schedule Date" data-layout-required="true" data-layout-fixed="true">Schedule Date</th><th class="num" data-layout-column="qty_to_book" data-layout-label="Quantity to Book" data-layout-required="true" data-layout-fixed="true">Quantity to Book</th><th data-layout-column="coverage_validation" data-layout-label="Coverage / Validation" data-layout-required="true" data-layout-fixed="true">Coverage / Validation</th><th data-layout-column="fefo_proposal" data-layout-label="FEFO proposal" data-layout-required="true" data-layout-fixed="true">FEFO proposal</th><th data-layout-column="action" data-layout-label="Action" data-layout-required="true" data-layout-fixed="true">Action</th></tr></thead><tbody>'+plan.rows.map(row=>`<tr><td>${esc(row.po_number)} / ${esc(row.line_number)}</td><td class="aa-item">${esc(row.item_name || 'Unavailable')} - ${esc(row.item_code||'')}<small>${esc(row.nupco)}</small></td><td>${esc(row.schedule_date || '—')}</td><td class="num">${exactMode()&&!readOnly&&!committed?qtyInput(row):num(row.qty)}${distributionBreakdown(row)}</td><td>${lineStatus(row)}<small>${esc(row.coverage)}% coverage</small></td><td>${row.batches?.length?batchDetails(row):'No eligible proposal'}</td><td><button class="btn btn-secondary" data-remove="${esc(row.id)}" type="button">Remove</button>${row.manual_qty!=null&&!exactMode()?`<button class="btn btn-secondary aa-reset-line" data-reset-qty="${esc(row.id)}" type="button">Reset to Auto</button>`:''}</td></tr>`).join('')+'</tbody></table>';
    } else {
      const header=`<table class="table aa-table aa-review-table" data-layout-key="auto_allocation.booking_review" data-layout-defaults="source" data-layout-module="Operations" data-layout-label="Auto Allocation · Review and Book" data-layout-permissions="operations_booked_qty" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;auto_allocation/workspace.html&quot;,&quot;blueprint&quot;:&quot;auto_allocation&quot;,&quot;endpoint&quot;:&quot;auto_allocation.review&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#aaReview&quot;,&quot;row_template&quot;:&quot;auto_allocation.booking_review&quot;,&quot;row_fragments&quot;:{&quot;qtyInput&quot;:&quot;auto_allocation.quantity_input&quot;,&quot;batchDetails&quot;:&quot;auto_allocation.batch_details&quot;,&quot;lineStatus&quot;:&quot;auto_allocation.line_status&quot;,&quot;distributionBreakdown&quot;:&quot;auto_allocation.distribution_breakdown&quot;}}"><thead><tr><th data-layout-column="po_number" data-layout-label="PO Number" data-layout-required="true" data-layout-fixed="true">PO Number</th><th data-layout-column="po_line" data-layout-label="PO Line" data-layout-required="true" data-layout-fixed="true">PO Line</th><th data-layout-column="item" data-layout-label="Item / NUPCO" data-layout-required="true" data-layout-fixed="true">Item / NUPCO</th><th data-layout-column="batch_details" data-layout-label="Batch Details" data-layout-required="true" data-layout-fixed="true">Batch Details</th><th class="num" data-layout-column="remaining_qty" data-layout-label="Remaining Quantity" data-layout-required="true" data-layout-fixed="true">Remaining Quantity</th><th class="num" data-layout-column="booking_qty" data-layout-label="Booking Qty" data-layout-required="true" data-layout-fixed="true">${exactMode()?'Proposed Booking / Target':'Quantity to Book'}</th><th data-layout-column="assigned_user" data-layout-label="Assigned User" data-layout-required="true" data-layout-fixed="true">Assigned User</th><th data-layout-column="booking_reference" data-layout-label="Booking Reference" data-layout-required="true" data-layout-fixed="true">Booking Reference${exactMode()?' — Optional':' *'}</th><th data-layout-column="delivery_date" data-layout-label="Delivery Date" data-layout-required="true" data-layout-fixed="true">Delivery Date</th></tr></thead><tbody>`;
      const rows=plan.rows.map(row=>{
        const entry=state.entries[row.id] || {reference:'',delivery_date:null};
        /* apex-table-row: auto_allocation.booking_review */ return `<tr><td>${esc(row.po_number)}<small class="${row.overdue?'aa-overdue':''}">Schedule: ${esc(row.schedule_date || '—')}</small>${!readOnly&&!committed?`<button class="btn btn-secondary aa-row-action" data-remove="${esc(row.id)}" type="button">Remove</button>`:''}</td><td>${esc(row.line_number)}</td><td class="aa-item">${esc(row.item_name || 'Unavailable')} - ${esc(row.item_code||'')}<small>${esc(row.nupco)}</small>${lineStatus(row)}<small>${esc(row.coverage)}% coverage</small><small class="aa-changed">${esc((row.changes || []).join(' · '))}</small><button type="button" class="btn btn-secondary aa-row-action aa-guarantee" data-guarantee="${esc(row.id)}" aria-label="Download Guarantee Letter for PO ${esc(row.po_number)} line ${esc(row.line_number)}" ${(!committed&&(!row.eligible||readOnly))?'disabled':''}>Download Guarantee Letter</button></td><td class="aa-batch-cell">${batchDetails(row)}</td><td class="num">${num(row.remaining)}</td><td class="num">${exactMode()&&!readOnly&&!committed?qtyInput(row):num(row.qty)}${distributionBreakdown(row)}</td><td>${esc(row.assigned_user || '—')}</td><td>${readOnly||committed?esc(entry.reference || '—'):`<input class="aa-ref" data-ref="${esc(row.id)}" maxlength="32" aria-label="Booking Reference for ${esc(row.po_number)} line ${esc(row.line_number)}" value="${esc(entry.reference)}" ${exactMode()?'':'required'}>`}</td><td>${readOnly||committed?esc(entry.delivery_date || '—'):`<input class="aa-date" type="date" data-date="${esc(row.id)}" aria-label="Optional Delivery Date for ${esc(row.po_number)} line ${esc(row.line_number)}" value="${esc(entry.delivery_date || '')}">`}</td></tr>`;
      }).join('');
      $('aaReview').innerHTML=header+(rows || '<tr><td colspan="9">No PO lines selected. Return to selection to choose eligible lines.</td></tr>')+'</tbody></table>';
    }
    const skipped=plan.skipped_rows||[];
    const skippedBox=$('aaSkippedRows');
    if(skippedBox){
      skippedBox.hidden=!skipped.length;
      skippedBox.innerHTML=skipped.length?`<h3>${committed?'Not booked':'Skipped lines'} (${skipped.length})</h3><p class="aa-notice">These lines are not part of this booking. ${committed?'Original reviewed quantities are preserved.':'Use Back to Selection to edit targets or change the strategy.'}</p><div class="aa-scroll"><table class="table aa-table" data-layout-key="auto_allocation.skipped_lines" data-layout-defaults="source" data-layout-module="Operations" data-layout-label="Auto Allocation · Skipped Lines" data-layout-permissions="operations_booked_qty" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;auto_allocation/workspace.html&quot;,&quot;blueprint&quot;:&quot;auto_allocation&quot;,&quot;endpoint&quot;:&quot;auto_allocation.create&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#aaSkippedRows&quot;}"><thead><tr><th data-layout-column="po_line" data-layout-label="PO / Line" data-layout-required="true" data-layout-fixed="true">PO / Line</th><th data-layout-column="item" data-layout-label="Item" data-layout-required="true" data-layout-fixed="true">Item</th><th class="num" data-layout-column="requested" data-layout-label="Requested" data-layout-required="true" data-layout-fixed="true">Requested</th><th class="num" data-layout-column="allocated" data-layout-label="Allocated" data-layout-required="true" data-layout-fixed="true">Allocated</th><th data-layout-column="status" data-layout-label="Status" data-layout-required="true" data-layout-fixed="true">Status</th></tr></thead><tbody>${skipped.map(row=>`<tr><td>${esc(row.po_number)} / ${esc(row.line_number)}</td><td>${esc(row.item_name||'Unavailable')} - ${esc(row.item_code||'')}</td><td class="num">${exactMode()&&!committed&&!readOnly&&compact?qtyInput(row):num(row.requested_qty)}</td><td class="num">${num(row.qty)}</td><td>${committed?'<span class="aa-line-status aa-status-skipped">Not booked</span>':lineStatus(row)}</td></tr>`).join('')}</tbody></table></div>`:'';
    }
    syncResultProposals();syncSelections();updateButtons();
  }
  async function recalculate(){
    if(transactionBusy||committed||readOnly)return;
    if(!distributionInputsValid()||percentageEditsPending())return;
    if(!strategyValid(state.filters))return;
    if(config.mode==='create')return refreshWorkspace(state.filters,{highlight:true});
    proposalController?.abort();proposalController=new AbortController();const ticket=++proposalTicket;
    reviewToken=null;updateButtons();$('aaSummarySection').setAttribute('aria-busy','true');
    try{
      const result=await api('/api/proposal',{method:'POST',data:payload(),signal:proposalController.signal});
      if(ticket!==proposalTicket)return;
      plan=result;reviewToken=result.review_token;pendingQtyEdits.clear();renderPlan();persist();
      notify(result.summary.invalid?(exactMode()?'Review Eligible Lines to continue. Skipped lines will not be booked.':'Some selected lines need attention before booking.'):'Allocation revalidated. No stock reserved.',Boolean(result.summary.invalid)&&!exactMode());
    }catch(error){if(error.name!=='AbortError'&&ticket===proposalTicket){reviewToken=null;notify(error.message,true);}}
    finally{if(ticket===proposalTicket){$('aaSummarySection').setAttribute('aria-busy','false');updateButtons();}}
  }
  function removeLine(id) {
    chooseLines([String(id)],false);
  }
  async function downloadPage(){
    if(transactionBusy||searchBusy||pendingQtyEdits.size||!tablePageToken||!lastResultRows.length||!distributionInputsValid()||percentageEditsPending())return;
    transactionBusy=true;updateButtons();
    try{
      const blob=await api('/api/export-page',{method:'POST',data:{...payload(),page:state.page,page_token:tablePageToken},blob:true});
      const url=URL.createObjectURL(blob),link=document.createElement('a');
      link.href=url;link.download=`Allocation_Plan_Page_${state.page}_PROPOSED.xlsx`;
      document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      notify('Current-page proposed allocations exported. Selection and stock were not changed.');
    }catch(error){notify(error.message,true);}finally{transactionBusy=false;updateButtons();}
  }
  async function write(path, callback) {
    if(!distributionInputsValid()||percentageEditsPending())return;
    if(transactionBusy) return;
    transactionBusy=true;root.setAttribute('aria-busy','true');
    const inputs=[...root.querySelectorAll('input,select,button')];const previous=inputs.map(n=>n.disabled);inputs.forEach(n=>n.disabled=true);
    try {const result=await api(path,{method:'POST',data:payload()});await callback(result);}
    catch(error) {notify(error.message,true);await errorDialog(error.message);}
    finally {transactionBusy=false;root.setAttribute('aria-busy','false');inputs.forEach((node,i)=>node.disabled=previous[i]);updateButtons();}
  }
  async function download() {
    if(transactionBusy) return;
    transactionBusy=true;updateButtons();
    try {
      const blob=await api(committed?`/api/drafts/${state.draft_id}/export`:'/api/export',committed?{blob:true}:{method:'POST',data:payload(),blob:true});
      const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=committed?'Auto_Allocation_Committed.xlsx':'Auto_Allocation_PROVISIONAL.xlsx';document.body.append(link);link.click();link.remove();URL.revokeObjectURL(url);notify('Excel export generated.');
    }catch(error){notify(error.message,true);}finally{transactionBusy=false;updateButtons();}
  }
  async function downloadGuarantee(id) {
    if(transactionBusy || (!committed && (readOnly || !reviewToken))) return;
    const row=plan?.rows.find(row=>String(row.id)===String(id));
    if(!row || (!committed && !row.eligible)) return;
    transactionBusy=true;updateButtons();
    try {
      const path=committed?`/api/drafts/${state.draft_id}/lines/${encodeURIComponent(id)}/guarantee.pdf`:`/api/lines/${encodeURIComponent(id)}/guarantee.pdf`;
      const blob=await api(path,committed?{pdf:true}:{method:'POST',data:payload(),pdf:true});
      const url=URL.createObjectURL(blob),link=document.createElement('a');
      const safe=value=>String(value||'').replace(/[^A-Za-z0-9_.-]+/g,'_');
      link.href=url;link.download=`Guarantee_${safe(row.po_number)}_${safe(row.line_number)}.pdf`;
      document.body.append(link);link.click();link.remove();
      // Allow the browser to begin consuming the blob before releasing it.
      setTimeout(()=>URL.revokeObjectURL(url),1000);
      notify(committed?'Guarantee Letter generated from the canonical committed booking.':'Guarantee Letter generated. This download did not book stock.');
    } catch(error) {notify(error.message,true);await errorDialog(error.message);}
    finally {transactionBusy=false;updateButtons();}
  }
  root.addEventListener('click',event=>{const button=event.target.closest('[data-guarantee]');if(button){event.preventDefault();downloadGuarantee(button.dataset.guarantee);}});
  async function openDraft() {
    const result=await api(`/api/drafts/${config.draft_id}`);const d=result.draft;
    if(!root.querySelector('.apex-workflow'))window.ApexWorkflow?.mount(root,result.workflow);
    state={...state,ids:d.ids,entries:d.entries,manual_quantities:d.manual_quantities||d.filters?.manual_quantities||{},filters:{...defaultFilters(),...(d.filters||{})},pendingFilters:null,session_token:d.session_token,version:d.version,draft_id:d.id,initialHandled:true};
    filtersToForm();validDistribution($('aaGlobalDistribution'));
    if(d.legacy_distribution_warning){notify(d.legacy_distribution_warning,true);state.legacyDistributionWarning=true;}
    if(d.requires_percentage_correction && (!readOnly || config.can_edit)){
      reviewToken=null;
      const fix=document.createElement('a');fix.id='aaCorrectAllocationStrategy';fix.className='btn btn-secondary';
      // A read-only View Draft goes through authorized Continue Draft first,
      // so correction never loses the existing draft's selection context.
      fix.href=d.requires_excel_strategy?`${config.api}/create/upload?draft_id=${encodeURIComponent(d.id)}`:readOnly?`${config.api}/drafts/${config.draft_id}/continue`:config.create_url;
      fix.textContent=d.requires_excel_strategy?'Choose Allocation Strategy':'Correct Percentages';
      // Compact parent navigation reuses the existing heading when the old
      // Back-only row is removed. Keep draft recovery in that live action host.
      (root.querySelector('.aa-topline')||root.querySelector('[data-compact-module-back]')?.parentElement)?.append(fix);
    }
    $('aaDraftRef').textContent=d.draft_ref;
    committed=d.status==='BOOKED';
    if(committed) {
      const rows=d.rows;plan={rows,skipped_rows:d.skipped_rows||[],summary:{skipped:(d.skipped_rows||[]).length,selected:rows.length,full:rows.filter(r=>r.qty===r.remaining).length,partial:rows.filter(r=>r.qty!==r.remaining).length,invalid:0}};
      $('aaTitle').textContent='Auto Allocation — Committed';$('aaSubtitle').textContent='These are the actual allocations recorded when the canonical bookings were committed.';
      $('aaProvisionalNote').textContent='Committed snapshot. Current stock and Remaining Quantity may have changed since booking.';
    }else {plan=d.proposal;reviewToken=d.legacy_distribution_warning?null:plan.review_token;}
    renderPlan();persist();
    if(readOnly && !committed) { $('aaExport').disabled=true;notify('Draft view is read-only and has been rechecked. Use Continue Draft to edit, export, recalculate, or book.');
      if(config.can_edit&&!d.has_booking_links){const a=document.createElement('a');a.className='btn btn-primary';a.href=`${config.api}/drafts/${config.draft_id}/continue`;a.textContent='Continue Draft';$('aaReviewActions').append(a);}}
  }
  async function loadDrafts(page=1, candidate=null) {
    draftController?.abort();draftController=new AbortController();const ticket=++draftTicket;
    const form=$('aaDraftSearch'),context=candidate||appliedDraftFilters||Object.fromEntries(new FormData(form));
    const params=new URLSearchParams(context);params.set('page',String(page));
    const actionRequired=new URL(location.href).searchParams.get('action_required');
    if(actionRequired)params.set('action_required',actionRequired);
    const size=root.querySelector('[data-list-size] input');if(size)params.set('per_page',size.value);
    const result=await api('/api/drafts?'+params,{signal:draftController.signal});if(ticket!==draftTicket)return;
    appliedDraftFilters={...context};
    const m=result.metrics||{},history=result.scope==='history';
    const values=history?[['Completed allocations',result.pagination.total]]:[['Active drafts',m.drafts??result.pagination.total],['Saved checks passed',m.valid??0],['Saved checks need attention',m.attention??0],['Saved stock unavailable',m.unavailable??0]];
    $('aaDraftMetrics').innerHTML=values.map(([label,n])=>`<div class="aa-metric"><strong>${num(n)}</strong>${esc(label)}</div>`).join('');
    $('aaDraftRows').innerHTML=result.rows.length?result.rows.map(d=>`<tr><td><strong>${esc(d.draft_ref)}</strong></td><td>${esc(d.creator)}</td><td>${esc(d.created)}</td><td>${esc(d.modified)}</td><td class="num">${num(d.line_count)}</td><td><span class="aa-tag">${esc(d.validation||d.status)}</span><small>${d.status==='DRAFT'?'Live recheck on open · No stock reserved':'Committed snapshot'}</small></td><td><div class="aa-actions"><a class="btn btn-secondary" href="${esc(d.view_url)}">${history?'View Booking History':'View Draft'}</a>${config.can_edit&&d.status==='DRAFT'&&!d.has_booking_links?`<a class="btn btn-secondary" href="${esc(d.continue_url)}">Continue Draft</a><button class="btn btn-secondary" data-delete="${esc(d.id)}" data-ref-label="${esc(d.draft_ref)}" data-version="${d.version}" type="button">Delete Draft</button>`:''}</div></td></tr>`).join(''):`<tr><td colspan="7">${history?'No completed allocations match these filters.':'No active drafts match these filters.'}</td></tr>`;
    showPager(result.pagination,p=>loadDrafts(p).catch(e=>{if(e.name!=='AbortError')notify(e.message,true);}));
  }
  root.addEventListener('apex:list-size',event=>{
    if(event.detail.identity==='auto_allocation.drafts'){event.preventDefault();loadDrafts(1).catch(e=>notify(e.message,true));}
    else if(event.detail.identity==='auto_allocation.create'){
      event.preventDefault();state.page=1;persist();
      if(state.initialHandled&&hasStrategy(state.filters))loadLines(1);
    }
  });
  let refreshBusy=false,reconcileCursor=null;
  async function refreshDrafts(){
    if(refreshBusy||transactionBusy)return;refreshBusy=true;
    const button=$('aaDraftRefresh');if(button)button.disabled=true;
    try{
      if(config.can_edit){
        try{
          const result=await api('/api/drafts/reconcile',{method:'POST',data:{after_id:reconcileCursor}});
          reconcileCursor=result.next_after_id||null;
          const n=result.completed_ids?.length||0,unresolved=result.unresolved_ids?.length||0;
          if(n||unresolved||reconcileCursor)notify(`${n} linked completion${n===1?'':'s'} verified. `+(unresolved?`${unresolved} draft${unresolved===1?'':'s'} need manual review; no unverified draft was hidden. `:'')+(reconcileCursor?'Refresh again to check the next bounded batch.':''),Boolean(unresolved));
        }catch(error){notify('Older linked completions could not be checked: '+error.message,true);}
      }
      await loadDrafts();
    }finally{refreshBusy=false;if(button)button.disabled=false;}
  }
  async function diagnose(){
    const form=$('aaFilters'),filters=state.filters;
    if(!String(filters.q||'').trim()){notify('Enter a PO number, line, or item and press Enter to search before checking eligibility.',true);form.elements.q.focus();return;}
    diagnosticController?.abort();diagnosticController=new AbortController();const ticket=++diagnosticTicket;
    const panel=$('aaDiagnostics');panel.hidden=false;panel.innerHTML='<p role="status">Checking authorized PO lines and canonical stock sources…</p>';
    try{const result=await api('/api/diagnostics',{method:'POST',data:{...payload(),diagnostic_query:filters.q},signal:diagnosticController.signal});if(ticket!==diagnosticTicket)return;
      panel.innerHTML='<h3>Stock eligibility explanation</h3><p class="aa-notice">Read-only. No stock is reserved. Physical stock and canonical availability can differ from eligible booking stock because of expiry, SFDA, holds, and location restrictions.</p>'+ (result.rows.length?result.rows.map(row=>`<article class="aa-diagnostic-line"><strong>${esc(row.po_number)} / ${esc(row.line_number)} · ${esc(row.item_name)}</strong><p>${esc(row.diagnostic_reason)}</p><span class="aa-tag">Planned Quantity: ${num(row.planned_qty||'0')}</span><span class="aa-tag">Remaining: ${num(row.remaining)}</span><span class="aa-tag">Eligible available: ${num(row.available)}</span>${row.stock_comparison?`<span class="aa-tag">Physical at positions: ${num(row.stock_comparison.physical_qty)}</span><span class="aa-tag">Canonical available before picker exclusions: ${num(row.stock_comparison.canonical_available_qty)}</span>`:''}<p>${(row.stock_notes||[]).map(esc).join(' · ')}</p></article>`).join(''):'<p>No authorized matching PO lines were found within these filters. Check Search, PO Type, Item Type, and Schedule Date.</p>')+(result.pagination.total>result.rows.length?`<p class="aa-notice">Showing ${result.rows.length} of ${result.pagination.total} matches. Narrow your search to inspect a particular PO line.</p>`:'');
    }catch(error){if(error.name!=='AbortError'&&ticket===diagnosticTicket){panel.textContent=error.message;notify(error.message,true);}}
  }
  root.addEventListener('change',event=>{
    const target=event.target;
    if(target.matches('[data-select-line]')){
      chooseLines([target.dataset.selectLine],target.checked);syncSelections();return;
    }
    if(target.id==='aaSelectPage'){
      chooseLines(currentEligibleRows().map(row=>String(row.id)),target.checked);syncSelections();return;
    }
    if(target.matches('[data-auto-qty]')){commitQty(target);return;}
    if(['date_mode','date_from','date_to'].includes(target.name))dateControls();
    if(target.form?.id==='aaFilters'){state.pendingFilters=Object.fromEntries(new FormData(target.form));persist();}
  });
  root.addEventListener('input',event=>{
    const target=event.target;
    if(target.matches('[data-auto-qty]')){
      pendingQtyEdits.set(target.dataset.autoQty,target.value);validateQty(target);reviewToken=null;updateButtons();return;
    }
    if((target.id==='aaGlobalDistribution'||target.id==='aaMinimumCoverage')&&!transactionBusy&&!committed){
      state.pendingFilters=Object.fromEntries(new FormData(target.form));
      if(target.id==='aaMinimumCoverage'){$('aaCoverageError').hidden=true;target.setCustomValidity('');}
      validDistribution($('aaGlobalDistribution'));updateButtons();persist();return;
    }
    if(target.form?.id==='aaFilters'){state.pendingFilters=Object.fromEntries(new FormData(target.form));persist();}
    const id=target.dataset.ref || target.dataset.date;
    if(id && !transactionBusy){state.entries[id] ||= {reference:'',delivery_date:null};state.entries[id][target.dataset.ref?'reference':'delivery_date']=target.value || null;persist();if(plan)metrics(plan.summary);}
  });
  root.addEventListener('keydown',event=>{
    if(event.key==='Enter'&&event.target.matches('[data-auto-qty]')){event.preventDefault();commitQty(event.target);return;}
    if(event.key==='Enter'&&event.target.matches('[data-select-line],#aaSelectPage')){
      event.preventDefault();if(!event.target.disabled){event.target.checked=!event.target.checked;event.target.dispatchEvent(new Event('change',{bubbles:true}));}
    }
  });
  root.addEventListener('click',async event=>{
    const reset=event.target.closest('[data-reset-qty]');
    if(reset&&!transactionBusy&&!committed){delete state.manual_quantities[reset.dataset.resetQty];pendingQtyEdits.delete(reset.dataset.resetQty);persist();recalculate();return;}

    const batches=event.target.closest('[data-batches]');if(batches){openBatches(batches.dataset.batches,batches);return;}
    const remove=event.target.closest('[data-remove]');if(remove){removeLine(remove.dataset.remove);return;}
    const del=event.target.closest('[data-delete]');if(del && !transactionBusy) {
      const decision=await modal({title:'Delete Auto Allocation Draft?',text:'Only this unbooked draft will be deleted. Inventory, bookings, and stock movements will not change.',details:[del.dataset.refLabel],actions:[{label:'Cancel',value:false},{label:'Delete Draft',value:true,primary:true}]});
      if(!decision)return;transactionBusy=true;del.disabled=true;
      try{const result=await api(`/api/drafts/${del.dataset.delete}/delete`,{method:'POST',data:{version:del.dataset.version,confirmed:true}});notify(result.message);await loadDrafts();await modal({title:'Draft Deleted Successfully',text:result.message,kind:'success'});}catch(e){notify(e.message,true);await errorDialog(e.message);}finally{transactionBusy=false;if(del.isConnected)del.disabled=false;}
    }
  });
  function validCoverage(form) {
    const input=form.elements.minimum_coverage, raw=String(input.value).trim(), percent=Number(raw);
    const valid=raw===''||(/^[0-9]{1,3}(?:\.[0-9]{1,2})?$/.test(raw)&&Number.isFinite(percent)&&percent>0&&percent<=100);
    input.setCustomValidity(valid?'':'Enter a percentage greater than 0 and up to 100, with at most two decimal places.');
    input.setAttribute('aria-invalid',String(!valid));
    $('aaCoverageError').textContent=input.validationMessage;$('aaCoverageError').hidden=valid;
    if(!valid)input.reportValidity();return valid;
  }
  $('aaMinimumCoverage')?.addEventListener('input',()=>{const input=$('aaMinimumCoverage');input.setCustomValidity('');input.removeAttribute('aria-invalid');$('aaCoverageError').hidden=true;});
  $('aaMinimumCoverage')?.addEventListener('invalid',()=>{$('aaCoverageError').textContent='Enter a percentage greater than 0 and up to 100, with at most two decimal places.';$('aaCoverageError').hidden=false;});
  function hasStrategy(filters){return String(filters.minimum_coverage??'').trim()!==''||String(filters.distribution_percent??'').trim()!=='';}
  function strategyValid(filters){
    const valid=hasStrategy(filters),hint=$('aaStrategyError');
    if(hint){hint.hidden=valid;hint.textContent=valid?'':'Enter Minimum PO Coverage (%) or Distribution (%), or both.';}
    if(!valid){notify('Enter Minimum PO Coverage (%) or Distribution (%), or both, then press Enter in Search.',true);$('aaMinimumCoverage')?.focus();}
    return valid;
  }
  async function applyFilterContext(context,initialize=false){
    if(!distributionInputsValid()||!strategyValid(context))return;
    if(exactMode())context={...state.filters,...context,mode:'excel_booking',excel_line_ids:[...state.filters.excel_line_ids],manual_quantities:{...state.manual_quantities}};
    return refreshWorkspace(context,{page:1,initialize});
  }
  for (const field of root.querySelectorAll('#aaFilters input[type=search], #aaFilters input[name=area], #aaDraftSearch input[type=search]')) {
    window.ApexEnter.bind(field, () => field.form.requestSubmit());
  }
  $('aaFilters')?.addEventListener('submit',event=>{event.preventDefault();if(validCoverage(event.currentTarget)&&distributionInputsValid()){state.pendingFilters=Object.fromEntries(new FormData(event.currentTarget));
      // Excel strategy changes recalculate the applied scope only.
      if(event.submitter?.id==='aaAutoAllocate'){
        if(exactMode())applyFilterContext({...state.filters,minimum_coverage:state.pendingFilters.minimum_coverage,distribution_percent:state.pendingFilters.distribution_percent});
      }else applyFilterContext(state.pendingFilters);}});
  $('aaClearFilters')?.addEventListener('click',()=>{if(transactionBusy)return;state.pendingFilters=defaultFilters();$('aaMinimumCoverage')?.setCustomValidity('');if($('aaCoverageError'))$('aaCoverageError').hidden=true;$('aaGlobalDistribution')?.setCustomValidity('');if($('aaGlobalDistributionError'))$('aaGlobalDistributionError').hidden=true;filtersToForm();persist();notify('Filters cleared locally: Minimum PO Coverage and Distribution are blank. Press Enter in Search to update results. Selected lines are unchanged.');});
  $('aaRecalculate')?.addEventListener('click',()=>recalculate());
  $('aaResetAuto')?.addEventListener('click',()=>{
    if(transactionBusy||committed)return;
    state.manual_quantities={};state.filters.manual_quantities={};pendingQtyEdits.clear();persist();recalculate();
  });
  $('aaExportPage')?.addEventListener('click',downloadPage);
  $('aaClearSelection')?.addEventListener('click',()=>chooseLines([...state.ids],false));
  $('aaStartNew')?.addEventListener('click',async()=>{if(transactionBusy)return;const yes=await modal({title:'Start a New Allocation?',text:'Unsaved selections and filters will be cleared. Saved drafts and completed bookings remain unchanged.',actions:[{label:'Cancel',value:false},{label:'Start New Allocation',value:true,primary:true}]});if(yes){storage?.removeItem(storageKey);location.assign(config.create_url);}});
  async function reviewEligible(){
    if(!state.ids.length||transactionBusy||searchBusy||pendingQtyEdits.size||!distributionInputsValid()||percentageEditsPending())return;
    if(!await refreshWorkspace(state.filters))return;
    if(exactMode()){
      state.ids=plan.rows.filter(row=>row.eligible).map(row=>String(row.id));
      state.entries=Object.fromEntries(state.ids.map(id=>[id,state.entries[id]||{reference:'',delivery_date:null}]));
      if(!state.ids.length){notify('No selected line meets the current booking requirements. Recalculate or adjust the strategy.');return;}
      if(!await refreshWorkspace(state.filters))return;
    }
    if(plan.summary.invalid){notify('Some selected lines need attention before booking.',true);return;}
    persist();location.assign(config.review_url);
  }
  $('aaContinue')?.addEventListener('click',reviewEligible);
  $('aaEligibleReview')?.addEventListener('click',reviewEligible);
  $('aaApplyReference')?.addEventListener('click',()=>{if(transactionBusy)return;for(const id of state.ids) state.entries[id]={...state.entries[id],reference:$('aaBulkRef').value,delivery_date:$('aaBulkDate').value || null};persist();renderPlan();});
  $('aaRecheck')?.addEventListener('click',()=>recalculate());
  $('aaSave')?.addEventListener('click',()=>write('/api/drafts',async result=>{state.draft_id=result.draft.id;state.version=result.draft.version;persist();$('aaDraftRef').textContent=result.draft.draft_ref;notify(result.message);await modal({title:'Draft Saved Successfully',text:'Your selections are saved. No stock has been reserved or booked.',details:[result.draft.draft_ref],kind:'success',actions:[{label:'View Drafts',url:config.drafts_url,primary:true},{label:'Continue Editing',value:'edit'},{label:'Close',value:'close'}]});}));
  $('aaConfirm')?.addEventListener('click',async()=>{
    if(!reviewToken || transactionBusy || !state.ids.length || !distributionInputsValid() || percentageEditsPending())return;
    if(!exactMode()&&state.ids.some(id=>!String(state.entries[id]?.reference || '').trim())){notify('Booking Reference is mandatory for every selected line.',true);await errorDialog('Booking Reference is mandatory for every selected line. Delivery Date is optional.');return;}
    const refs=[...new Set(state.ids.map(id=>String(state.entries[id].reference).trim()))];
    const yes=await modal({title:'Confirm Auto Allocation Booking',text:'Stock, batches, remaining quantities, and permissions will be revalidated before committing.',details:[`${state.ids.length} selected PO lines · ${refs.length} proposed booking groups`,...refs,plan?.summary.invalid?'Some lines require attention.':'Current proposal checks passed.'],actions:[{label:'Cancel',value:false},{label:'Confirm Booking',value:true,primary:true}]});
    if(!yes)return;
    write('/api/confirm',async result=>{
      committed=true;state.draft_id=result.draft.id;state.version=result.draft.version;storage?.removeItem(storageKey);notify(result.message);
      $('aaConfirmStep')?.classList.add('is-complete');$('aaDraftRef').textContent=result.draft.draft_ref;
      $('aaProvisionalNote').textContent='Committed snapshot. The server confirmed successful canonical booking.';renderPlan();
      const action=await modal({title:'Booking Created Successfully',text:result.message,details:result.draft.references,kind:'success',actions:[{label:'View Bookings',url:result.draft.booking_url,primary:true},{label:'Create Another Allocation',value:'new'},{label:'Close',value:'close'}]});
      if(action==='new')location.assign(config.create_url);
    });
  });
  $('aaExport')?.addEventListener('click',download);
  $('aaDiagnose')?.addEventListener('click',diagnose);
  $('aaDraftRefresh')?.addEventListener('click',()=>refreshDrafts().catch(e=>notify(e.message,true)));
  $('aaDraftClear')?.addEventListener('click',()=>{$('aaDraftSearch').reset();$('aaDraftSearch').elements.validation.disabled=false;notify('Filters cleared locally. Press Enter to search.');});
  $('aaDraftSearch')?.elements.scope?.addEventListener('change',()=>{const form=$('aaDraftSearch');form.elements.validation.disabled=form.elements.scope.value==='history';if(form.elements.validation.disabled)form.elements.validation.value='';});
  window.addEventListener('pageshow',event=>{if(event.persisted&&config.mode==='drafts')loadDrafts().catch(e=>notify(e.message,true));});
  $('aaDraftSearch')?.addEventListener('submit',event=>{event.preventDefault();const candidate=Object.fromEntries(new FormData(event.currentTarget));loadDrafts(1,candidate).catch(e=>{if(e.name!=='AbortError')notify(e.message+' Applied filters were not changed.',true);});});
  (async()=>{
    if(config.mode==='drafts'){await loadDrafts();return;}
    if(config.draft_id){await openDraft();return;}
    restore();filtersToForm();validDistribution($('aaGlobalDistribution'));renderPlan();
    if(state.legacyDistributionWarning)notify('Old saved selection had different per-line percentages. Choose one global Distribution (%) and Recalculate Allocation.',true);
    if(config.mode==='create') {
      if(hasStrategy(state.filters)){if(state.initialHandled)await loadLines(state.page);else await applyFilterContext(state.filters,true);}
      else{notify('Enter Minimum PO Coverage (%) or Distribution (%), then press Enter in Search. No stock is reserved.');updateButtons();}
    }else if(hasStrategy(state.filters))await recalculate();
    else notify('Enter a percentage on Create Auto Allocation before reviewing or booking.',true);
  })().catch(error=>notify(error.message,true));
})();
