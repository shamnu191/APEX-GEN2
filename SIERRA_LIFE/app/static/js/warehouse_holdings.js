/* Warehouse Holding UI only. No shared receiving/allocation selector handlers. */
(() => {
  'use strict';
  const root = document.getElementById('whhPanel');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const base = root.dataset.baseUrl;
  const maxQty = 9223372036854775807n;
  const state = {draft: new Map(), filters: {}, item: null, batch: null, holding: null, kind: '', epoch: 0,
    counters: {}, busy: false, actionBusy: false, pendingCreate: null, pendingAction: null, historyKind: 'actions'};
  const digits = (value, zero = false) => {
    const s = String(value ?? '').trim();
    if (zero && !s) return 0n;
    if (!/^\d{1,19}$/.test(s)) throw new Error('Quantity must be a whole number.');
    const n = BigInt(s);
    if (n > maxQty || (zero ? n < 0n : n <= 0n)) throw new Error('Enter a valid positive whole quantity.');
    return n;
  };
  const qty = value => BigInt(String(value || '0')).toLocaleString('en-US');
  const node = (tag, text, className = '') => { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (className) n.className = className; return n; };
  const error = (id, text = '') => { $(id).textContent = text; $(id).hidden = !text; };
  const notice = text => { $('whhNotice').replaceChildren(node('span', text + ' '));
    const refresh = node('button', 'Refresh list', 'btn btn-ghost'); refresh.type = 'button'; refresh.onclick = () => window.location.reload();
    $('whhNotice').append(refresh); $('whhNotice').hidden = false; };
  const token = () => {
    if (window.crypto?.randomUUID) return crypto.randomUUID();
    if (!window.crypto?.getRandomValues) throw new Error('Secure request identity is unavailable. Use HTTPS or localhost.');
    const b = crypto.getRandomValues(new Uint8Array(16)); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
    const h = Array.from(b, x => x.toString(16).padStart(2, '0')).join('');
    return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
  };
  const storageKey = id => `apex-whh-pending:${root.dataset.userId}:${id}`;
  function savePending(key, pending) {
    // Persist BEFORE dispatch. A refresh or uncertain response must not create
    // another mutation identity. Fail closed if browser storage is unavailable.
    if (pending) window.ApexWorkspaceStorage.session.setItem(storageKey(key), JSON.stringify(pending));
    else window.ApexWorkspaceStorage.session.removeItem(storageKey(key));
  }
  function readPending(key) {
    const raw = window.ApexWorkspaceStorage.session.getItem(storageKey(key));
    if (!raw) return null;
    const p = JSON.parse(raw);
    if (!p || typeof p.body !== 'object' || !p.body.idempotency_key || !['create','release','cancel','transfer'].includes(p.kind)) throw new Error('Stored request identity is invalid. Contact an administrator before repeating the action.');
    return p;
  }
  async function api(path, body, options = {}) {
    const res = await fetch(base + path, {...options, method: body ? 'POST' : 'GET', credentials: 'same-origin',
      headers: {'Accept': 'application/json', ...(body ? {'Content-Type': 'application/json', 'X-CSRFToken': csrf} : {})},
      ...(body ? {body: JSON.stringify(body)} : {})});
    let data; try { data = await res.json(); } catch (_) { const e = new Error('The server response could not be verified. Retry the same saved request.'); e.uncertain = true; throw e; }
    if (!res.ok || data.ok !== true) { const e = new Error(data.message || 'The request could not be completed.'); e.status = res.status; e.notApplied = data.not_applied === true; throw e; }
    return data;
  }
  const choiceRequests = new Map();
  let optionsLoaded = false, optionsRequest = null;
  function open(id) { const m = $(id); m._focusReturn = document.activeElement; m.classList.add('open'); m.setAttribute('aria-hidden', 'false');
    if (id === 'whhAction') $('whhView').inert = true;
    m.querySelector('input:not([disabled]),textarea:not([disabled]),button:not([disabled])')?.focus(); }
  function close(id) {
    if ((id === 'whhCreate' && state.busy) || (id === 'whhAction' && state.actionBusy)) return;
    if (id === 'whhCreate') { state.epoch++; choiceRequests.forEach(c => c.abort()); choiceRequests.clear(); optionsRequest?.abort(); optionsRequest = null; }
    const m = $(id); m.classList.remove('open'); m.setAttribute('aria-hidden','true');
    if (id === 'whhAction') $('whhView').inert = false;
    m._focusReturn?.focus?.();
  }
  document.querySelectorAll('[data-whh-close]').forEach(b => b.addEventListener('click', () => close(b.dataset.whhClose)));
  document.addEventListener('keydown', e => {
    const top = ['whhAction','whhCreate','whhView'].map($).find(m => m.classList.contains('open'));
    if (!top) return;
    if (e.key === 'Escape') { e.stopPropagation(); close(top.id); }
    if (e.key === 'Tab') { const visible = [...top.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),a[href]')].filter(n => n.getClientRects().length && !n.closest('[hidden]'));
      const first = visible[0], last = visible[visible.length - 1];
      if (!first) { e.preventDefault(); return; }
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  });
  // Quantities are text inputs; let native wheel events reach their scroll container.
  function qtyInput(value = '') { const i = node('input'); i.type = 'text'; i.inputMode = 'numeric'; i.pattern = '[0-9]*'; i.maxLength = 19; i.autocomplete = 'off'; i.value = value; i.dataset.whhQty = '1'; i.setAttribute('aria-label','Quantity'); return i; }
  function pager(id, data, load) {
    window.ApexPagination.mount($(id),{page:data.page,pages:data.pages,total:data.total,onPageChange:load});
  }
  function placeholders() {
    $('whhBatches').replaceChildren(node('p','Select an Item.')); $('whhLocations').replaceChildren(node('p','Select a Batch.'));
    $('whhBatchesPager').replaceChildren(); $('whhLocationsPager').replaceChildren();
  }
  function commitSearch() {
    if (state.pendingCreate || state.busy) return;
    error('whhCreateError'); state.epoch++; state.item = null; state.batch = null; placeholders();
    state.filters = {warehouse_id: $('whhWarehouse').value, supplier_id: $('whhSupplier').value,
      item_type_id: $('whhType').value, q: $('whhSearch').value.trim()};
    if (!state.filters.warehouse_id) { error('whhCreateError','Select a Warehouse first.'); return; }
    loadChoices('items', 1);
  }
  const boxes = {items:['whhItems','whhItemsPager'], batches:['whhBatches','whhBatchesPager'], locations:['whhLocations','whhLocationsPager']};
  async function loadChoices(kind, page) {
    choiceRequests.get(kind)?.abort(); const controller = new AbortController(); choiceRequests.set(kind, controller);
    const epoch = state.epoch, requestId = (state.counters[kind] || 0) + 1; state.counters[kind] = requestId;
    const params = {...state.filters, page};
    if (state.item) params.item_id = state.item.item_id;
    if (state.batch) params.inventory_id = state.batch.inventory_id;
    const [boxId, pagerId] = boxes[kind]; $(boxId).replaceChildren(node('p','Loading…'));
    try {
      const data = await api(`lookup/${kind}?${new URLSearchParams(params)}`, null, {signal: controller.signal});
      if (epoch !== state.epoch || requestId !== state.counters[kind]) return;
      $(boxId).replaceChildren();
      if (!data.rows.length) $(boxId).append(node('p','No eligible stock found.'));
      data.rows.forEach(row => {
        if (kind === 'locations') { renderLocation(row); return; }
        const b = node('button', undefined, 'whh-choice'); b.type = 'button';
        if (kind === 'items') {
          b.append(node('strong',`${row.item_code} · ${row.item_name}`), node('small',`NUPCO ${row.nupco_code} · ${row.supplier_name}`),node('span',`${qty(row.available_qty)} available`));
          b.onclick = () => { if (state.busy || state.pendingCreate) return; state.epoch++; state.item = row; state.batch = null;
            $(boxId).querySelectorAll('.is-selected').forEach(n=>n.classList.remove('is-selected')); b.classList.add('is-selected'); placeholders(); loadChoices('batches',1); };
        } else {
          b.append(node('strong',row.batch), node('small',`MFG ${row.mfg_date} · EXP ${row.exp_date}`),node('small',row.inventory_ref), node('span',`${qty(row.available_qty)} available`));
          b.onclick = () => { if (state.busy || state.pendingCreate) return; state.epoch++; state.batch = row;
            $(boxId).querySelectorAll('.is-selected').forEach(n=>n.classList.remove('is-selected')); b.classList.add('is-selected'); loadChoices('locations',1); };
        }
        $(boxId).append(b);
      });
      pager(pagerId, data, p => loadChoices(kind,p));
    } catch (e) { if (e.name !== 'AbortError' && epoch === state.epoch) { $(boxId).replaceChildren(node('p','Unable to load stock.')); error('whhCreateError',e.message); } }
  }
  function renderLocation(row) {
    const div = node('div', undefined, 'whh-location-row'), tools = node('div',undefined,'whh-location-actions');
    const input = qtyInput(), b = node('button','Add','btn btn-secondary'); b.type='button';
    const available = node('small');
    const label = () => { const reserved = state.draft.get(row.allocation_id)?.quantity || '0'; available.textContent = `${qty(row.available_qty)} eligible · ${qty(reserved)} in draft`; };
    label(); div.append(node('strong',row.location),available); tools.append(input,b); div.append(tools);
    b.onclick = () => {
      if (state.pendingCreate || state.busy) return;
      try {
        const n = digits(input.value), existing = BigInt(state.draft.get(row.allocation_id)?.quantity || '0');
        if (existing + n > BigInt(row.available_qty)) throw new Error('Draft Quantity exceeds this position’s displayed Available Quantity.');
        state.draft.set(row.allocation_id, {...row, quantity:String(existing+n)}); input.value=''; label(); renderDraft(); error('whhCreateError');
      } catch(e) { error('whhCreateError',e.message); }
    };
    input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();b.click();}});
    $('whhLocations').append(div);
  }
  function draftTotal() {
    let total=0n; const items = new Set(); let invalid=false;
    state.draft.forEach(row=>{ items.add(row.item_id); try {total+=digits(row.quantity);} catch(_){invalid=true;} });
    $('whhDraftTotal').textContent=`${items.size} items · ${invalid ? 'Check quantities' : qty(total)+' units'}`;
  }
  function renderDraft() {
    const body=$('whhDraft'); body.replaceChildren();
    if(!state.draft.size){const tr=node('tr'),td=node('td','Add one or more stock positions above.');td.colSpan=5;tr.append(td);body.append(tr);}
    state.draft.forEach((row,id)=>{
      const tr=node('tr'), item=node('td',`${row.item_code} · ${row.item_name}`); item.append(node('small',`NUPCO ${row.nupco_code}`));
      const batch=node('td',row.batch);batch.append(node('small',`${row.mfg_date} / ${row.exp_date}`));
      const amount=node('td'), input=qtyInput(row.quantity); input.setAttribute('aria-label',`Hold Quantity ${row.item_code} ${row.location}`);
      input.addEventListener('input',()=>{row.quantity=input.value;let invalid=false;try{invalid=digits(input.value)>BigInt(row.available_qty);}catch(_){invalid=true;}input.setAttribute('aria-invalid',String(invalid));draftTotal();});
      amount.append(input);const action=node('td'),remove=node('button','Remove','btn btn-ghost');remove.type='button';remove.onclick=()=>{if(state.pendingCreate||state.busy)return;state.draft.delete(id);renderDraft();};action.append(remove);
      tr.append(item,batch,node('td',row.location),amount,action);body.append(tr);
    }); draftTotal();
  }
  function lockForm(modalId, locked, confirmId) {
    $(modalId).querySelectorAll('input,select,textarea,button').forEach(n=>{
      if(n.dataset.whhClose || n.id===confirmId) return; n.disabled=locked;
    });
  }
  async function loadCreateOptions() {
    if (optionsLoaded || optionsRequest) return;
    const controller = new AbortController(); optionsRequest = controller;
    const retry = $('whhOptionsRetry'); if (retry) retry.hidden = true;
    try {
      const data = await api('options', null, {signal: controller.signal});
      if (optionsRequest !== controller || !$('whhCreate').classList.contains('open')) return;
      for (const [id, key, empty] of [['whhWarehouse','warehouses','Select Warehouse'], ['whhSupplier','suppliers','All Suppliers'], ['whhType','item_types','All Types']]) {
        const select = $(id), selected = id === 'whhWarehouse' && state.pendingCreate ? String(state.pendingCreate.body.warehouse_id) : select.value;
        select.replaceChildren(new Option(empty, ''));
        data[key].forEach(row => select.add(new Option(row.label, row.id)));
        if (selected && ![...select.options].some(option => option.value === selected)) select.add(new Option(selected, selected));
        select.value = selected;
      }
      optionsLoaded = true;
      if (!state.pendingCreate) error('whhCreateError');
    } catch (errorValue) {
      if (errorValue.name === 'AbortError' || optionsRequest !== controller) return;
      error('whhCreateError', errorValue.message);
      let retryButton = $('whhOptionsRetry');
      if (!retryButton) { retryButton = node('button', 'Retry options', 'btn btn-ghost'); retryButton.type = 'button'; retryButton.id = 'whhOptionsRetry'; retryButton.addEventListener('click', loadCreateOptions); $('whhCreateError').after(retryButton); }
      retryButton.hidden = false;
    } finally { if (optionsRequest === controller) optionsRequest = null; }
  }
  $('whhNew')?.addEventListener('click',()=>{
    try {
      error('whhCreateError'); state.pendingCreate=readPending('create');
      if(state.pendingCreate){const b=state.pendingCreate.body;$('whhWarehouse').value=b.warehouse_id;$('whhHeldFor').value=b.held_for;$('whhRemarks').value=b.remarks;
        error('whhCreateError','An earlier Holding request has no verified response. Retry uses its original saved quantities; no new Holding identity will be created.');}
      lockForm('whhCreate',!!state.pendingCreate,'whhCreateConfirm');$('whhCreateConfirm').textContent=state.pendingCreate?'Retry saved request':'Confirm Holding';open('whhCreate');
    }catch(e){notice(e.message);}
  });
  $('whhWarehouse').addEventListener('change',async ()=>{
    if(state.draft.size && !(await window.erpDiscard('Changing Warehouse clears this unsaved Holding draft. Continue?'))){$('whhWarehouse').value=state.filters.warehouse_id || '';return;}
    state.draft.clear();renderDraft();state.epoch++;state.item=null;state.batch=null;placeholders();$('whhItems').replaceChildren(node('p','Press Enter to load Items.'));$('whhItemsPager').replaceChildren();
    state.filters={warehouse_id:$('whhWarehouse').value};
  });
  $('whhSearchButton').hidden=true;
  $('whhSearch').placeholder='Item name or code · Press Enter';
  for (const id of ['whhWarehouse','whhSearch'])window.ApexEnter.bind($(id),commitSearch);
  for (const id of ['whhSupplier','whhType']){
    const field=$(id);
    field.options[0].text+=' · Enter to load';
    window.ApexEnter.bind(field,()=>optionsLoaded?commitSearch():loadCreateOptions());
  }
  $('whhClearSearch').addEventListener('click',()=>{$('whhSupplier').value='';$('whhType').value='';$('whhSearch').value='';commitSearch();});
  $('whhCreateForm').addEventListener('submit',e=>e.preventDefault());
  $('whhCreateConfirm').addEventListener('click',async()=>{
    if(state.busy) return;
    try {
      error('whhCreateError');
      if(!state.pendingCreate){
        if(!$('whhCreateForm').reportValidity())return;
        if(!state.draft.size)throw new Error('Add at least one Item / Batch / Location.');
        const lines=[]; state.draft.forEach(row=>{const n=digits(row.quantity);if(n>BigInt(row.available_qty))throw new Error('A draft quantity exceeds displayed availability.');lines.push({allocation_id:row.allocation_id,quantity:String(n)});});
        state.pendingCreate={kind:'create',body:{idempotency_key:token(),warehouse_id:$('whhWarehouse').value,held_for:$('whhHeldFor').value,remarks:$('whhRemarks').value,lines}};
        savePending('create',state.pendingCreate);
      }
      state.busy=true;lockForm('whhCreate',true,'whhCreateConfirm');$('whhCreateConfirm').disabled=true;$('whhCreateProgress').textContent='Confirming…';
      const data=await api('create',state.pendingCreate.body);
      savePending('create',null);state.pendingCreate=null;state.draft.clear();renderDraft();$('whhCreateForm').reset();state.busy=false;close('whhCreate');
      notice(data.message);await loadHolding(data.result.holding_id);
    }catch(e){
      if(e.notApplied){savePending('create',null);state.pendingCreate=null;}
      error('whhCreateError',e.message+(state.pendingCreate?' Retry preserves the original request.':''));
    }finally{state.busy=false;lockForm('whhCreate',!!state.pendingCreate,'whhCreateConfirm');$('whhCreateConfirm').disabled=false;$('whhCreateConfirm').textContent=state.pendingCreate?'Retry saved request':'Confirm Holding';$('whhCreateProgress').textContent='';}
  });
  function meta(label,value,wide=false){const d=node('div',undefined,wide?'whh-meta-wide':'');d.append(node('dt',label),node('dd',value));return d;}
  async function loadHolding(id){
    error('whhViewError');
    try{
      const data=await api(`${id}/details`);state.holding=data.holding;renderHolding();const workflowHost=$('whhView').querySelector('.erp-modal-body');workflowHost?.querySelectorAll('.apex-workflow').forEach(n=>n.remove());window.ApexWorkflow?.mount(workflowHost,data.workflow);open('whhView');loadHistory(1);
    }catch(e){notice(e.message);}
  }
  root.addEventListener('click',event=>{const b=event.target.closest('[data-whh-view]');if(b&&root.contains(b)){event.preventDefault();loadHolding(b.dataset.whhView);}});
  function renderHolding(){
    const h=state.holding;$('whhViewTitle').textContent=h.holding_ref;
    $('whhViewMeta').replaceChildren(meta('Warehouse',h.warehouse),meta('Held For',h.held_for),meta('Created By',h.created_by),meta('Created',h.created_at),meta('Remarks',h.remarks,true));
    const statusBadge=$('whhViewStatus'); if(statusBadge){statusBadge.textContent=h.status;statusBadge.dataset.status=h.status;}
    const totals=$('whhViewTotals');if(totals){totals.replaceChildren();for(const [key,label] of [['original','Original Held'],['released','Released'],['transferred','Transferred'],['cancelled','Cancelled'],['remaining','Remaining Held']]){const metric=node('div');metric.append(node('span',label),node('strong',qty(h[key])));totals.append(metric);}}
    if(h.cancel_reason)$('whhViewMeta').append(meta('Cancellation reason',h.cancel_reason,true));
    const body=$('whhViewLines');body.replaceChildren();
    h.lines.forEach(line=>{const tr=node('tr'),item=node('td',`${line.item_code} · ${line.item_name}`);item.append(node('small',`NUPCO ${line.nupco_code}`));
      const batch=node('td',line.batch);batch.append(node('small',`${line.mfg_date} / ${line.exp_date}`));const loc=node('td');
      loc.append(node("small",`Original source: ${line.original_location}`));
      if(line.positions.length)line.positions.forEach(p=>loc.append(node('div',`${p.location} · ${qty(p.quantity)} held`)));else loc.textContent=line.original_location;
      tr.append(item,batch,loc,...['original','released','transferred','cancelled','remaining'].map(k=>node('td',qty(line[k]))));body.append(tr);
    });
    if(h.physical_ready === false)error('whhViewError','Legacy holding: Admin physical reconciliation is required before release, cancellation or transfer. No automatic deduction has been applied.');
    if(!h.balanced)error('whhViewError','Holding quantities require review. Mutations are disabled; no repair or backfill was attempted.');
    $('whhRelease').hidden=!h.rights.release;$('whhCancel').hidden=!h.rights.cancel;$('whhTransfer').hidden=!h.rights.transfer;
    let pending=null;try{pending=readPending(`action:${h.id}`);}catch(e){error('whhViewError',e.message);}
    $('whhRetryAction').hidden=!pending;
    const row=root.querySelector(`tr[data-holding-id="${h.id}"]`);if(row){row.querySelector('.whh-remaining').textContent=qty(h.remaining);const status=row.querySelector('.whh-status');status.textContent=h.status;status.dataset.status=h.status;}
  }
  async function loadHistory(page){
    const h=state.holding;if(!h)return;const kind=state.historyKind;const requestId=(state.counters.history||0)+1;state.counters.history=requestId;
    $('whhHistory').replaceChildren(window.ApexModuleLoading?.localCard('History') || node('p','Loading history…'));
    try{const data=await api(`${h.id}/history?${new URLSearchParams({page,kind})}`);if(state.holding?.id!==h.id || state.historyKind!==kind || state.counters.history!==requestId)return;
      const box=$('whhHistory');box.replaceChildren();if(!data.rows.length)box.append(node('p',kind==='transfers'?'No Transfer Out lineage recorded.':'No normalized action records. Original pre-upgrade history is preserved in the Holding and Transfer lineage.'));
      data.rows.forEach(r=>{
        if(kind==='transfers'){box.append(node('div',`${r.date} · ${r.reference} · ${r.item} / ${r.batch} · ${r.location} · ${qty(r.quantity)}`,'whh-history-entry'));return;}
        const d=node('details',undefined,'whh-history-entry');d.append(node('summary',`${r.date} · ${r.kind} · ${r.actor}`),node('p',r.reason));
        r.lines.forEach(l=>d.append(node('p',`${l.item} / ${l.batch} · ${l.location} · ${qty(l.quantity)} · Held ${qty(l.before)} → ${qty(l.after)}`)));
        box.append(d);
      });pager('whhHistoryPager',data,loadHistory);
    }catch(e){$('whhHistory').replaceChildren(node('p',e.message));}
  }
  $('whhHistoryActions').onclick=()=>{state.historyKind='actions';loadHistory(1);};$('whhHistoryTransfers').onclick=()=>{state.historyKind='transfers';loadHistory(1);};
  function returnDestination(h,line,pos){
    const box=node('div',undefined,'whh-return-destination');
    const label=node('label','Return to');const select=node('select');
    select.dataset.returnPosition=pos.id;select.setAttribute('aria-label',`Return destination ${line.item_code} ${pos.id}`);
    const defaultId=pos.return_location_id || line.original_location_id;
    select.append(new Option(pos.return_location || line.original_location,defaultId));
    const saved=state.pendingAction?.body.return_locations?.[pos.id];
    if(saved && saved!==defaultId)select.append(new Option(`Saved destination ${saved}`,saved));
    if(saved)select.value=saved;
    label.append(select);box.append(label);
    const search=node('input');search.type='search';search.placeholder='Find approved return location';search.maxLength=120;
    search.setAttribute('aria-label',`Search return location ${pos.id}`);
    const button=node('button','Search','btn btn-ghost');button.type='button';
    const status=node('small');status.setAttribute('role','status');
    let revision=0;
    button.hidden=true;search.placeholder='Return location · Press Enter';
    search.addEventListener('input',()=>{revision++;status.textContent=''});
    window.ApexEnter.bind(search,async()=>{
      if(!search.value.trim())return;
      const stamp=++revision;
      try{const data=await api(`${h.id}/return-locations?${new URLSearchParams({q:search.value.trim()})}`);
        if(stamp!==revision||!select.isConnected)return;
        const old=select.value,oldText=select.selectedOptions[0]?.textContent||old;
        select.replaceChildren(new Option(oldText,old));
        data.rows.filter(r=>r.id!==old).forEach(r=>select.append(new Option(r.label,r.id)));
        status.textContent=data.rows.length?'Select a destination from the results.':'No approved location found.';
      }catch(e){if(stamp===revision)status.textContent=e.message;}
    });

    box.append(search,button,status);return box;
  }
  function openAction(requested){
    const h=state.holding;if(!h)return;
    try{
      state.pendingAction=readPending(`action:${h.id}`);state.kind=state.pendingAction?.kind || requested;
      const kind=state.kind,isCancel=kind==='cancel',isTransfer=kind==='transfer';
      error('whhActionError');$('whhActionTitle').textContent=isCancel?'Cancel Holding':isTransfer?'Transfer Out':'Release to Inventory';
      $('whhActionExplanation').textContent=isCancel?'Move all remaining held stock back to the selected physical destinations. Previous releases and Transfers are not reversed.':isTransfer?'Transfer the selected quantity from Holding Area through the canonical Transfer Out service. The original shelf is not deducted again. Blank or zero skips a position.':'Move the selected held stock back to its original shelf or an authorized same-Warehouse destination. Warehouse total is unchanged. Blank or zero skips a position.';
      $('whhActionQtyLabel').textContent=isTransfer?'Transfer Quantity':'Release Quantity';$('whhActionTableWrap').hidden=false;$('whhSplitNote').hidden=false;
      $('whhTransferDateLabel').hidden=!isTransfer;$('whhTransferDate').required=isTransfer;$('whhTransferDate').value=root.dataset.today;
      $('whhActionReason').value='';const body=$('whhActionLines');body.replaceChildren();
      h.lines.forEach(line=>line.positions.forEach(pos=>{
        const tr=node('tr'),input=qtyInput(),cell=node('td'),after=node('td',qty(pos.quantity));input.dataset.whhQty="1";input.dataset.lineId=line.id;input.dataset.positionId=pos.id;input.dataset.remaining=pos.quantity;input.setAttribute('aria-label',`${isTransfer?'Transfer':'Release'} Quantity ${line.item_code} ${pos.location}`);
        const saved=state.pendingAction?.body.lines?.find(l=>l.position_id===pos.id);if(saved)input.value=saved.quantity;
        if(isCancel){input.value=pos.quantity;input.readOnly=true;after.textContent="0";}
        input.addEventListener('input',()=>{try{const n=digits(input.value,true);if(n>BigInt(pos.quantity))throw new Error();after.textContent=qty(BigInt(pos.quantity)-n);input.setAttribute('aria-invalid','false');}catch(_){after.textContent='Invalid Quantity';input.setAttribute('aria-invalid','true');}actionTotal();});
        cell.append(input);const locationCell=node('td',pos.location);
        if(!isTransfer)locationCell.append(returnDestination(h,line,pos));
        tr.append(node('td',`${line.item_code} / ${line.batch}`),locationCell,node('td',qty(line.original)),node('td',qty(line.released)),node('td',qty(line.transferred)),node('td',qty(pos.quantity)),cell,after);body.append(tr);
      }));
      if(state.pendingAction){$('whhActionReason').value=state.pendingAction.body.reason;$('whhTransferDate').value=state.pendingAction.body.transfer_date||root.dataset.today;error('whhActionError','A previous action has an unverified response. Retry sends its original saved quantities, even if the current balance already changed.');}
      lockForm('whhAction',!!state.pendingAction,'whhActionConfirm');$('whhActionConfirm').textContent=state.pendingAction?'Retry saved request':isCancel?'Confirm Cancellation':isTransfer?'Confirm Transfer Out':'Confirm Release';
      actionTotal();open('whhAction');
    }catch(e){error('whhViewError',e.message);}
  }
  function actionTotal(){
    if(state.kind==='cancel'){$('whhActionTotal').textContent=`Cancel remaining ${qty(state.holding.remaining)} units.`;return;}
    if(state.pendingAction){$('whhActionTotal').textContent='Retry uses the previously submitted payload, not the values displayed after refresh.';return;}
    let total=0n,invalid=false;$('whhActionLines').querySelectorAll('input[data-whh-qty]').forEach(i=>{try{const n=digits(i.value,true);if(n>BigInt(i.dataset.remaining))throw new Error();total+=n;}catch(_){invalid=true;}});
    $('whhActionTotal').textContent=invalid?'Check quantities.':`${state.kind==='transfer'?'Transfer':'Release'} ${qty(total)} units · ${qty(BigInt(state.holding.remaining)-total)} held afterwards.`;
  }
  $('whhRelease').onclick=()=>openAction('release');$('whhCancel').onclick=()=>openAction('cancel');$('whhTransfer').onclick=()=>openAction('transfer');$('whhRetryAction').onclick=()=>openAction('release');
  $('whhActionForm').addEventListener('submit',e=>e.preventDefault());
  $('whhActionConfirm').addEventListener('click',async()=>{
    if(state.actionBusy||!state.holding)return;
    const hid=state.holding.id;
    try{
      error('whhActionError');
      if(!state.pendingAction){
        if(!$('whhActionForm').reportValidity())return;
        const lines=[];if(state.kind!=='cancel')$('whhActionLines').querySelectorAll('input[data-whh-qty]').forEach(i=>{const n=digits(i.value,true);if(n>BigInt(i.dataset.remaining))throw new Error('Quantity exceeds currently Held at that Location.');if(n)lines.push({holding_line_id:i.dataset.lineId,position_id:i.dataset.positionId,quantity:String(n)});});
        if(state.kind!=='cancel'&&!lines.length)throw new Error('Enter at least one positive quantity.');
        state.pendingAction={kind:state.kind,body:{idempotency_key:token(),reason:$('whhActionReason').value,lines,
          return_locations:Object.fromEntries([...$('whhActionLines').querySelectorAll('select[data-return-position]')]
            .filter(sel=>state.kind==='cancel'||lines.some(l=>l.position_id===sel.dataset.returnPosition))
            .map(sel=>[sel.dataset.returnPosition,sel.value])),...(state.kind==='transfer'?{transfer_date:$('whhTransferDate').value}:{})}};
        savePending(`action:${hid}`,state.pendingAction);
      }
      state.actionBusy=true;lockForm('whhAction',true,'whhActionConfirm');$('whhActionConfirm').disabled=true;$('whhActionProgress').textContent='Confirming…';
      const data=await api(`${hid}/${state.pendingAction.kind}`,state.pendingAction.body);savePending(`action:${hid}`,null);state.pendingAction=null;state.actionBusy=false;close('whhAction');notice(data.message);await loadHolding(hid);
    }catch(e){
      if(e.notApplied){savePending(`action:${hid}`,null);state.pendingAction=null;}
      error('whhActionError',e.message+(state.pendingAction?' Retry preserves the original request.':''));
    }finally{state.actionBusy=false;lockForm('whhAction',!!state.pendingAction,'whhActionConfirm');$('whhActionConfirm').disabled=false;$('whhActionConfirm').textContent=state.pendingAction?'Retry saved request':state.kind==='cancel'?'Confirm Cancellation':state.kind==='transfer'?'Confirm Transfer Out':'Confirm Release';$('whhActionProgress').textContent='';}
  });
})();
