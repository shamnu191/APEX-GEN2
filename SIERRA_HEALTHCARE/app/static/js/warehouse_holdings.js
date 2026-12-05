/* Warehouse Holding UI only. No shared receiving/allocation selector handlers. */
(() => {
  'use strict';
  const root = document.getElementById('whhPanel');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const base = root.dataset.baseUrl;
  const maxQty = 9223372036854775807n;
  const state = {draft: new Map(), booking: null, bookingQuery: '', stockQuery: '', warehouse: '', stockRows: [], bookingRequest: 0, stockRequest: 0, createStep: 'booking', holding: null, kind: '', epoch: 0,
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
    const refresh = node('button', 'Update list', 'btn btn-ghost'); refresh.id='whhUpdateList'; refresh.type = 'button'; refresh.onclick = refreshQueue;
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
  async function api(path, body) {
    const res = await fetch(base + path, {method: body ? 'POST' : 'GET', credentials: 'same-origin',
      headers: {'Accept': 'application/json', ...(body ? {'Content-Type': 'application/json', 'X-CSRFToken': csrf} : {})},
      ...(body ? {body: JSON.stringify(body)} : {})});
    let data; try { data = await res.json(); } catch (_) { const e = new Error('The server response could not be verified. Retry the same saved request.'); e.uncertain = true; throw e; }
    if (!res.ok || data.ok !== true) { const e = new Error(data.message || 'The request could not be completed.'); e.status = res.status; e.notApplied = data.not_applied === true; throw e; }
    return data;
  }
  function open(id) { const m = $(id); m._focusReturn = document.activeElement; m.classList.add('open'); m.setAttribute('aria-hidden', 'false');
    if (id === 'whhAction') $('whhView').inert = true;
    m.querySelector('input:not([disabled]),textarea:not([disabled]),button:not([disabled])')?.focus(); }
  function close(id) {
    if ((id === 'whhCreate' && state.busy) || (id === 'whhAction' && state.actionBusy)) return;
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
    $(id).querySelectorAll('button').forEach(button=>{const identity=button.dataset.pageBoundary?'boundary_'+button.dataset.pageBoundary:button.dataset.pageNumber?'page_'+button.dataset.pageNumber:null;if(identity)button.id=id+'_'+identity;});
  }
  const technical = value => String(value || '').replace(/[^A-Za-z0-9_-]/g,'_');
  const displayDate = value => /^\d{4}-\d{2}-\d{2}$/.test(String(value || '')) ? String(value).split('-').reverse().join('-') : value || '—';
  const bookingIdentity = row => ({kind:String(row.source_kind || row.kind || ''),id:String(row.source_id || row.id || '')});
  const bookingReference = row => row.asn_number || row.reference || row.booking_reference || row.request_reference || 'Booking';
  const allocated = row => String(row.allocated_qty ?? row.eligible_qty ?? '0');
  const createUnlocked = () => !state.pendingCreate && !state.busy;
  function lockForm(modalId, locked, confirmId) {
    $(modalId).querySelectorAll('input,select,textarea,button').forEach(n=>{
      if(n.dataset.whhClose || n.id===confirmId) return;
      if(locked){ if(!n.hasAttribute('data-whh-was-disabled'))n.dataset.whhWasDisabled=n.disabled?'1':'0'; n.disabled=true; }
      else if(n.hasAttribute('data-whh-was-disabled')){n.disabled=n.dataset.whhWasDisabled==='1';delete n.dataset.whhWasDisabled;}
    });
  }
  function emptyRow(body, text, colspan) { const tr=node('tr'),cell=node('td',text);cell.colSpan=colspan;tr.append(cell);body.replaceChildren(tr); }
  function step(name) {
    state.createStep=name;
    for(const key of ['booking','stock','review']){
      $('whh'+key[0].toUpperCase()+key.slice(1)+'Step').hidden=key!==name;
      $('whhStepLabel_'+key).toggleAttribute('aria-current',key===name);
      if(key===name)$('whhStepLabel_'+key).setAttribute('aria-current','step');
    }
    $('whhCreateBack').hidden=name==='booking'||!!state.pendingCreate;
    $('whhCreateReview').hidden=name!=='stock'||!!state.pendingCreate;
    $('whhCreateConfirm').hidden=name!=='review';
    $('whhCreateConfirm').textContent=state.pendingCreate?'Retry saved request':'Confirm Move to Holding';
    window.ApexTableViewport?.refresh();
  }
  function bookingMeta(booking) {
    return [meta('Booking',booking.booking_reference||booking.reference||'—'),meta('ASN Number',booking.asn_number||'—'),
      meta('Delivery Request',booking.request_reference||'—'),meta('Invoice Number',booking.invoice_number||'Pending Invoicing'),
      meta('Customer / Facility',booking.customer||booking.held_for||'—'),meta('PO Number',booking.po_number||'—'),
      meta('Delivery Date',displayDate(booking.scheduled_date))];
  }
  async function loadBookings(page=1) {
    if(!createUnlocked())return;
    const requestId=++state.bookingRequest;
    emptyRow($('whhBookingRows'),'Loading active bookings…',7);
    $('whhBookingTable').setAttribute('aria-busy','true');
    try{
      const data=await api('bookings?'+new URLSearchParams({q:state.bookingQuery,page}));
      if(requestId!==state.bookingRequest)return;
      const body=$('whhBookingRows');body.replaceChildren();
      if(!data.rows?.length)emptyRow(body,'No active bookings with eligible allocated stock match this search.',7);
      (data.rows||[]).forEach(row=>{
        const source=bookingIdentity(row),id=technical(source.kind+'_'+source.id),tr=node('tr'),reference=node('td');tr.id='whhBookingRow_'+id;
        reference.append(node('strong',bookingReference(row)));
        const refs=[row.booking_reference,row.request_reference].filter((ref,index,all)=>ref&&ref!==bookingReference(row)&&all.indexOf(ref)===index);
        if(refs.length)reference.append(node('small',refs.join(' · ')));
        const choose=node('button','Select','btn btn-row-action');choose.id='whhSelectBooking_'+id;choose.type='button';choose.setAttribute('aria-label','Select '+bookingReference(row));
        choose.addEventListener('click',()=>selectBooking(row));const action=node('td');action.append(choose);
        tr.append(reference,node('td',row.po_number||'—'),node('td',row.customer||'—'),node('td',displayDate(row.scheduled_date)),node('td',row.invoice_number||'Pending Invoicing'),node('td',qty(row.allocated_qty||'0'),'numeric'),action);body.append(tr);
      });
      pager('whhBookingPager',data,loadBookings);
    }catch(e){if(requestId===state.bookingRequest){emptyRow($('whhBookingRows'),'Active bookings could not be loaded.',7);error('whhCreateError',e.message);}}
    finally{if(requestId===state.bookingRequest)$('whhBookingTable').setAttribute('aria-busy','false');}
  }
  function selectBooking(row) {
    if(!createUnlocked())return;
    if(state.draft.size&&!window.confirm('Selecting another booking clears the current unsaved stock selection. Continue?'))return;
    state.epoch++;state.booking=row;state.draft.clear();state.stockRows=[];state.stockQuery='';state.warehouse='';
    $('whhStockSearch').value='';$('whhWarehouse').replaceChildren(new Option('Select Warehouse',''));$('whhHoldingArea').replaceChildren(new Option('Select Holding Area',''));
    $('whhBookingMeta').replaceChildren(...bookingMeta(row));error('whhCreateError');renderSelected();step('stock');loadStock(1);
  }
  function stockPath(page=1,q=state.stockQuery) {
    const source=bookingIdentity(state.booking),params=new URLSearchParams({page,q});
    if(state.warehouse)params.set('warehouse_id',state.warehouse);
    return `bookings/${encodeURIComponent(source.kind)}/${encodeURIComponent(source.id)}/stock?${params}`;
  }
  function updateStockContext(data) {
    state.booking={...state.booking,...data.booking};
    $('whhBookingMeta').replaceChildren(...bookingMeta(state.booking));
    state.warehouses=data.warehouses||[];state.holdingLocations=data.holding_locations||[];
    const wh=$('whhWarehouse'),old=state.warehouse;
    wh.replaceChildren(new Option('Select Warehouse',''));
    state.warehouses.forEach(row=>wh.append(new Option(row.label||row.warehouse_code||row.name,String(row.id))));
    wh.value=old;
    const area=$('whhHoldingArea'),selected=area.value;
    area.replaceChildren(new Option('Select Holding Area',''));
    state.holdingLocations.filter(row=>String(row.warehouse_id)===String(state.warehouse)).forEach(row=>area.append(new Option(row.label,String(row.id))));
    if([...area.options].some(option=>option.value===selected))area.value=selected;
  }
  async function loadStock(page=1) {
    if(!state.booking||!createUnlocked())return;
    const epoch=state.epoch,requestId=++state.stockRequest;
    emptyRow($('whhStockRows'),'Loading allocated stock…',8);$('whhStockTable').setAttribute('aria-busy','true');
    try{
      const data=await api(stockPath(page));
      if(epoch!==state.epoch||requestId!==state.stockRequest)return;
      updateStockContext(data);
      if(!state.warehouse&&state.warehouses.length===1){state.warehouse=String(state.warehouses[0].id);$('whhWarehouse').value=state.warehouse;await loadStock(1);return;}
      if(!state.warehouse){state.stockRows=[];emptyRow($('whhStockRows'),'Select a Warehouse containing this booking’s allocated stock.',8);$('whhStockPager').replaceChildren();renderSelected();return;}
      state.stockRows=data.rows||[];state.stockPage=data.page;
      state.stockRows.forEach(row=>{const selected=state.draft.get(row.key);if(selected)state.draft.set(row.key,{...row,quantity:selected.quantity});});
      renderStock();renderSelected();pager('whhStockPager',data,loadStock);
    }catch(e){if(epoch===state.epoch&&requestId===state.stockRequest){emptyRow($('whhStockRows'),'Allocated stock could not be loaded.',8);error('whhCreateError',e.message);}}
    finally{if(epoch===state.epoch&&requestId===state.stockRequest)$('whhStockTable').setAttribute('aria-busy','false');}
  }
  function selectable(row){return BigInt(allocated(row))>0n && String(row.location_id)!==$('whhHoldingArea').value;}
  function renderStock() {
    const body=$('whhStockRows');body.replaceChildren();
    if(!state.stockRows.length)emptyRow(body,'No eligible physical stock matches this booking and search.',8);
    state.stockRows.forEach(row=>{
      const id=technical(row.key),tr=node('tr');tr.id='whhStockRow_'+id;
      tr.dataset.allocationLineId=row.allocation_line_id;tr.dataset.allocationId=row.allocation_id;
      const selectCell=node('td'),check=node('input');check.type='checkbox';check.id='whhStockSelect_'+id;check.checked=state.draft.has(row.key);check.disabled=!selectable(row);check.setAttribute('aria-label',`Select ${row.item_name}, batch ${row.batch}, ${row.location}`);selectCell.append(check);
      const item=node('td',row.item_name,'whh-item');item.append(node('small',row.item_code||''));
      const qtyCell=node('td'),input=qtyInput(state.draft.get(row.key)?.quantity||'');input.id='whhStockQty_'+id;input.disabled=!check.checked;input.setAttribute('aria-label',`Move quantity ${row.item_code}, batch ${row.batch}, ${row.location}`);
      check.addEventListener('change',()=>{if(!createUnlocked())return;if(check.checked)state.draft.set(row.key,{...row,quantity:allocated(row)});else state.draft.delete(row.key);input.value=state.draft.get(row.key)?.quantity||'';input.disabled=!check.checked;renderSelected();updateSelectPage();});
      input.addEventListener('input',()=>{const selected=state.draft.get(row.key);if(!selected||!createUnlocked())return;selected.quantity=input.value;let valid=true;try{valid=digits(input.value)<=BigInt(allocated(row));}catch(_){valid=false;}input.setAttribute('aria-invalid',String(!valid));renderSelected();});
      qtyCell.append(input);tr.append(selectCell,item,node('td',row.batch||'—'),node('td',displayDate(row.mfg_date)),node('td',displayDate(row.exp_date)),node('td',row.location||'—'),node('td',qty(allocated(row)),'numeric'),qtyCell);body.append(tr);
    });updateSelectPage();
  }
  function updateSelectPage(){const rows=state.stockRows.filter(selectable),count=rows.filter(row=>state.draft.has(row.key)).length,check=$('whhSelectPage');check.checked=!!rows.length&&count===rows.length;check.indeterminate=count>0&&count<rows.length;check.disabled=!rows.length;}
  function renderSelected() {
    let total=0n,invalid=false;const items=new Set(),body=$('whhSelectedRows');body.replaceChildren();
    state.draft.forEach((row,key)=>{
      items.add(String(row.item_id));try{const value=digits(row.quantity);if(value>BigInt(allocated(row)))throw Error();total+=value;}catch(_){invalid=true;}
      const line=node('div',undefined,'whh-selected-row'),description=node('span',`${row.item_name} · ${row.batch} · ${row.location} · Move ${row.quantity||'—'}`),remove=node('button','Remove','btn btn-ghost');line.id='whhSelected_'+technical(key);remove.id='whhRemoveStock_'+technical(key);remove.type='button';remove.setAttribute('aria-label',`Remove ${row.item_name}, ${row.batch}, ${row.location}`);remove.onclick=()=>{if(!createUnlocked())return;state.draft.delete(key);renderStock();renderSelected();};line.append(description,remove);body.append(line);
    });
    $('whhDraftTotal').textContent=`${state.draft.size} stock positions · ${items.size} items · ${invalid?'Check quantities':qty(total)+' units'}`;
    if(!state.draft.size)body.append(node('p','No stock selected.'));
  }
  function selectedLines() {
    if(!state.booking)throw Error('Select an active booking.');
    if(!$('whhWarehouse').value||!$('whhHoldingArea').value)throw Error('Select the actual Warehouse and Holding Area.');
    if(!$('whhRemarks').value.trim())throw Error('Enter remarks for this movement.');
    if(!state.draft.size)throw Error('Select at least one allocated stock position.');
    if(state.draft.size>500)throw Error('Select at most 500 stock positions for one Holding movement.');
    return [...state.draft.values()].map(row=>{
      const quantity=digits(row.quantity);if(quantity>BigInt(allocated(row)))throw Error(`Move Qty exceeds the booking's allocated quantity for ${row.item_name}, batch ${row.batch}.`);
      if(String(row.warehouse_id)!==state.warehouse)throw Error('All selected stock must belong to the selected Warehouse.');
      if(String(row.location_id)===$('whhHoldingArea').value)throw Error('The selected stock is already at this Holding Area.');
      return {key:row.key,allocation_line_id:String(row.allocation_line_id),allocation_id:String(row.allocation_id),quantity:String(quantity)};
    });
  }
  function renderReview(snapshot=null) {
    const booking=snapshot?.booking||state.booking||{},warehouse=snapshot?.warehouse||$('whhWarehouse').selectedOptions[0]?.textContent||'—',area=snapshot?.area||$('whhHoldingArea').selectedOptions[0]?.textContent||'—';
    const rows=snapshot?.rows||[...state.draft.values()],remarks=snapshot?.remarks??$('whhRemarks').value;
    $('whhReviewMeta').replaceChildren(...bookingMeta(booking),meta('Warehouse',warehouse),meta('Holding Area',area),meta('Remarks',remarks,true));
    const body=$('whhReviewRows');body.replaceChildren();let total=0n;
    rows.forEach(row=>{const tr=node('tr');tr.id='whhReviewStock_'+technical(row.key||row.allocation_id);total+=digits(row.quantity);tr.append(node('td',row.item_name||`Stock position #${row.allocation_id}`),node('td',row.batch||'—'),node('td',displayDate(row.mfg_date)),node('td',displayDate(row.exp_date)),node('td',row.location||'—'),node('td',area),node('td',qty(row.quantity),'numeric'));body.append(tr);});
    $('whhReviewTotal').textContent=`${rows.length} stock positions · Total Move Qty ${qty(total)}`;
  }
  async function refreshQueue(){const scrolls=[...(root.closest('.ar-workspace')||root).querySelectorAll('.ar-list,.ar-queue,.ar-detail')].map(element=>({element,top:element.scrollTop,left:element.scrollLeft}));await window.ApexResults?.refresh?.(location.href,{historyMode:'none'});scrolls.forEach(({element,top,left})=>{if(element.isConnected){element.scrollTop=top;element.scrollLeft=left;}});}
  $('whhNew')?.addEventListener('click',()=>{
    try{
      error('whhCreateError');state.pendingCreate=readPending('create');
      if(state.pendingCreate){renderReview(state.pendingCreate.review||{booking:{reference:'Previously submitted Holding'},rows:state.pendingCreate.body.lines||[],remarks:state.pendingCreate.body.remarks});step('review');error('whhCreateError','An earlier Holding request has no verified response. Retry uses its original saved quantities and request identity.');}
      else{step(state.booking?'stock':'booking');if(!state.booking)loadBookings(1);}
      lockForm('whhCreate',!!state.pendingCreate,'whhCreateConfirm');open('whhCreate');
    }catch(e){notice(e.message);}
  });
  $('whhBookingSearchButton').onclick=()=>{if(!createUnlocked())return;state.bookingQuery=$('whhBookingSearch').value.trim();error('whhCreateError');loadBookings(1);};
  $('whhBookingSearch').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();$('whhBookingSearchButton').click();}});
  $('whhBookingClear').onclick=()=>{$('whhBookingSearch').value='';$('whhBookingSearchButton').click();};
  $('whhStockSearchButton').onclick=()=>{if(!createUnlocked())return;state.stockQuery=$('whhStockSearch').value.trim();error('whhCreateError');loadStock(1);};
  $('whhStockSearch').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();$('whhStockSearchButton').click();}});
  $('whhStockClear').onclick=()=>{$('whhStockSearch').value='';$('whhStockSearchButton').click();};
  $('whhWarehouse').onchange=()=>{
    if(!createUnlocked())return;
    if(state.draft.size&&!window.confirm('Changing Warehouse clears the current unsaved stock selection. Continue?')){$('whhWarehouse').value=state.warehouse;return;}
    state.epoch++;state.warehouse=$('whhWarehouse').value;state.draft.clear();state.stockRows=[];$('whhHoldingArea').value='';renderSelected();loadStock(1);
  };
  $('whhHoldingArea').onchange=()=>{renderStock();renderSelected();};
  $('whhSelectPage').onchange=event=>{if(!createUnlocked())return;state.stockRows.filter(selectable).forEach(row=>{if(event.target.checked){if(!state.draft.has(row.key))state.draft.set(row.key,{...row,quantity:allocated(row)});}else state.draft.delete(row.key);});renderStock();renderSelected();};
  $('whhClearSelected').onclick=()=>{if(!createUnlocked())return;state.draft.clear();renderStock();renderSelected();};
  $('whhSelectAllStock').onclick=async()=>{
    if(!createUnlocked()||!state.warehouse||state.selectingAll)return;
    const epoch=state.epoch,source=bookingIdentity(state.booking),query=state.stockQuery,previous=new Map(state.draft);state.selectingAll=true;$('whhSelectAllStock').disabled=true;
    try{
      let page=1,pages=1;do{
        $('whhCreateProgress').textContent=`Selecting matching allocated stock · page ${page}…`;
        const data=await api(stockPath(page,query));if(epoch!==state.epoch||bookingIdentity(state.booking).id!==source.id)return;
        if(Number(data.total)>500)throw Error('More than 500 stock positions match. Narrow the search or move selected positions in separate Holdings.');
        (data.rows||[]).filter(selectable).forEach(row=>{if(!state.draft.has(row.key))state.draft.set(row.key,{...row,quantity:allocated(row)});});
        if(state.draft.size>500)throw Error('Select at most 500 stock positions for one Holding movement.');
        pages=Number(data.pages)||1;page++;renderSelected();
      }while(page<=pages);
      renderStock();
    }catch(e){if(epoch===state.epoch){state.draft=previous;renderStock();renderSelected();error('whhCreateError',e.message);}}finally{state.selectingAll=false;$('whhSelectAllStock').disabled=false;$('whhCreateProgress').textContent='';}
  };
  $('whhCreateBack').onclick=()=>{if(!createUnlocked())return;error('whhCreateError');step(state.createStep==='review'?'stock':'booking');if(state.createStep==='booking')loadBookings(1);};
  $('whhCreateReview').onclick=()=>{if(!createUnlocked()||state.selectingAll)return;try{error('whhCreateError');if(!$('whhCreateForm').reportValidity())return;selectedLines();renderReview();step('review');}catch(e){error('whhCreateError',e.message);}};
  $('whhCreateForm').addEventListener('submit',event=>event.preventDefault());
  $('whhCreateConfirm').addEventListener('click',async()=>{
    if(state.busy||state.selectingAll||state.createStep!=='review')return;
    try{
      error('whhCreateError');
      if(!state.pendingCreate){
        const source=bookingIdentity(state.booking),lines=selectedLines();
        state.pendingCreate={kind:'create',body:{idempotency_key:token(),source_kind:source.kind,source_id:source.id,warehouse_id:state.warehouse,holding_location_id:$('whhHoldingArea').value,remarks:$('whhRemarks').value.trim(),lines},review:{booking:state.booking,warehouse:$('whhWarehouse').selectedOptions[0].textContent,area:$('whhHoldingArea').selectedOptions[0].textContent,remarks:$('whhRemarks').value.trim(),rows:[...state.draft.values()]}};
        try{savePending('create',state.pendingCreate);}catch(storageError){state.pendingCreate=null;throw storageError;}
      }
      state.busy=true;lockForm('whhCreate',true,'whhCreateConfirm');$('whhCreateConfirm').disabled=true;$('whhCreateProgress').textContent='Confirming movement…';
      const data=await api('create',state.pendingCreate.body);savePending('create',null);state.pendingCreate=null;state.draft.clear();state.booking=null;state.stockRows=[];state.epoch++;$('whhCreateForm').reset();state.busy=false;close('whhCreate');
      notice(data.message);await refreshQueue();await loadHolding(data.result.holding_id);
    }catch(e){
      if(e.notApplied){savePending('create',null);state.pendingCreate=null;}
      error('whhCreateError',e.message+(state.pendingCreate?' Retry preserves the original request.':''));
    }finally{state.busy=false;lockForm('whhCreate',!!state.pendingCreate,'whhCreateConfirm');$('whhCreateConfirm').disabled=false;$('whhCreateConfirm').textContent=state.pendingCreate?'Retry saved request':'Confirm Move to Holding';$('whhCreateProgress').textContent='';if(!state.pendingCreate&&state.createStep==='review')$('whhCreateBack').hidden=false;}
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
    const h=state.holding,booked=h.reservation_mode==='BOOKED';$('whhViewTitle').textContent=h.holding_ref;
    const details=[meta('Warehouse',h.warehouse),meta('Held For',h.held_for),meta('Created By',h.created_by),meta('Created',h.created_at)];
    if(booked)details.push(...bookingMeta(h),meta('Holding Area',h.holding_areas||'—'),meta('Booking Status',h.booking_status||(h.reservation_released?'Cancelled · reservation released':h.booking_active?'Active':'Closed')));
    details.push(meta('Remarks',h.remarks,true));$('whhViewMeta').replaceChildren(...details);
    if(booked&&h.invoices?.length){const connections=node('div',undefined,'whh-meta-wide');connections.id='whhConnectedInvoices';connections.append(node('dt','Connected Invoices'));const values=node('dd');h.invoices.forEach((invoice,index)=>{if(index)values.append(document.createTextNode(' · '));const link=node('a',invoice.number||invoice.invoice_number);link.id='whhInvoice_'+technical(invoice.id);link.href='/invoices/?selected_invoice='+encodeURIComponent(invoice.id);values.append(link);});connections.append(values);$('whhViewMeta').append(connections);}
    const statusBadge=$('whhViewStatus');if(statusBadge){statusBadge.textContent=h.status;statusBadge.dataset.status=h.status;}
    const warning=$('whhBookingWarning');warning.textContent=h.warning||(h.reservation_released&&BigInt(h.remaining)>0n?'Booking cancelled and its outstanding reservation released. Physical stock remains in Holding Area until an authorized return to storage.':'');warning.hidden=!warning.textContent;
    const labels=booked?[['original','Original Moved'],['released','Returned to Storage'],['transferred','Transferred'],['remaining','Remaining Holding']]:[['original','Original Held'],['released','Released'],['transferred','Transferred'],['cancelled','Cancelled'],['remaining','Remaining Held']];
    const totals=$('whhViewTotals');if(totals){totals.replaceChildren();for(const [key,label] of labels){const metric=node('div');metric.id='whhTotal_'+key;metric.append(node('span',label),node('strong',qty(h[key])));totals.append(metric);}}
    if(h.cancel_reason)$('whhViewMeta').append(meta('Cancellation reason',h.cancel_reason,true));
    const body=$('whhViewLines');body.replaceChildren();
    h.lines.forEach(line=>{const tr=node('tr'),item=node('td',line.item_name);tr.id='whhDetailLine_'+technical(line.id);item.append(node('small',`${line.item_code}${line.nupco_code?' · NUPCO '+line.nupco_code:''}`));
      const loc=node('td');
      if(line.positions.length)line.positions.forEach(p=>{const position=node('div',`${p.location} · ${qty(p.quantity)} units`);position.id='whhCurrentPosition_'+technical(p.id);loc.append(position);});else loc.append(node('span',booked?'No stock remaining in Holding Area':line.original_location));
      tr.append(item,node('td',line.batch),node('td',displayDate(line.mfg_date)),node('td',displayDate(line.exp_date)),node('td',line.original_location),loc,...['original','released','transferred','cancelled','remaining'].map(k=>node('td',qty(line[k]),'numeric')));body.append(tr);
    });
    if(h.physical_ready===false)error('whhViewError','Legacy holding: Admin physical reconciliation is required before release, cancellation or transfer. No automatic deduction has been applied.');
    if(!h.balanced)error('whhViewError','Holding quantities require review. Mutations are disabled; no repair or backfill was attempted.');
    $('whhRelease').hidden=!h.rights.release;$('whhRelease').textContent=booked?'Return to Storage':'Release to Inventory';$('whhCancel').hidden=!h.rights.cancel;$('whhTransfer').hidden=!h.rights.transfer;
    let pending=null;try{pending=readPending(`action:${h.id}`);}catch(e){error('whhViewError',e.message);}
    $('whhRetryAction').hidden=!pending;
    const row=root.querySelector(`tr[data-holding-id="${CSS.escape(h.id)}"]`);if(row){
      for(const [selector,value] of [['.whh-remaining',qty(h.remaining)],['.whh-transferred',qty(h.transferred)],['.whh-returned',qty(h.released)],['.whh-areas',h.holding_areas||'—'],['.whh-invoice',h.invoice_number||'—'],['.whh-booking-state',booked?(h.booking_status||(h.reservation_released?'Reservation released':h.booking_active?'Active':'Closed')):'—']]){const cell=row.querySelector(selector);if(cell)cell.textContent=value;}
      const status=row.querySelector('.whh-status');status.textContent=h.status;status.dataset.status=h.status;
    }
  }
  async function loadHistory(page){
    const h=state.holding;if(!h)return;const kind=state.historyKind;const requestId=(state.counters.history||0)+1;state.counters.history=requestId;
    $('whhHistory').replaceChildren(node('p','Loading history…'));
    try{const data=await api(`${h.id}/history?${new URLSearchParams({page,kind})}`);if(state.holding?.id!==h.id || state.historyKind!==kind || state.counters.history!==requestId)return;
      const box=$('whhHistory');box.replaceChildren();if(!data.rows.length)box.append(node('p',kind==='transfers'?'No Transfer Out lineage recorded.':'No normalized action records. Original pre-upgrade history is preserved in the Holding and Transfer lineage.'));
      data.rows.forEach(r=>{
        if(kind==='transfers'){const entry=node('div',undefined,'whh-history-entry'),link=node('a',r.reference);entry.id='whhTransferHistory_'+technical(r.id);link.id='whhTransferLink_'+technical(r.id);link.href='/transfer-out/?open_transfer='+encodeURIComponent(r.transfer_out_id);entry.append(node('span',displayDate(r.date)+' · '),link,node('span',` · ${r.item} / ${r.batch} · ${r.location} · ${qty(r.quantity)}`));box.append(entry);return;}
        const d=node('details',undefined,'whh-history-entry');d.id='whhHistoryAction_'+technical(r.id);d.append(node('summary',`${r.date} · ${r.kind} · ${r.actor}`),node('p',r.reason));
        r.lines.forEach(l=>{const line=node('p',`${l.item} / ${l.batch} · ${l.location}${l.destination_location?' → '+l.destination_location:''} · ${qty(l.quantity)} units · Remaining ${qty(l.before)} → ${qty(l.after)}${l.movement_activity_id?' · Movement #'+l.movement_activity_id:''}`);line.id='whhHistoryLine_'+technical(r.id)+'_'+technical(l.id||l.line_id);d.append(line);});
        box.append(d);
      });pager('whhHistoryPager',data,loadHistory);
    }catch(e){$('whhHistory').replaceChildren(node('p',e.message));}
  }
  $('whhHistoryActions').onclick=()=>{state.historyKind='actions';loadHistory(1);};$('whhHistoryTransfers').onclick=()=>{state.historyKind='transfers';loadHistory(1);};
  function returnDestination(h,line,pos){
    const box=node('div',undefined,'whh-return-destination');
    const label=node('label','Return to');const select=node('select');select.id='whhReturnLocation_'+technical(pos.id);label.htmlFor=select.id;
    select.dataset.returnPosition=pos.id;select.setAttribute('aria-label',`Return destination ${line.item_code} ${pos.id}`);
    const defaultId=pos.return_location_id || line.original_location_id;
    select.append(new Option(pos.return_location || line.original_location,defaultId));
    const saved=state.pendingAction?.body.return_locations?.[pos.id];
    if(saved && saved!==defaultId)select.append(new Option(`Saved destination ${saved}`,saved));
    if(saved)select.value=saved;
    label.append(select);box.append(label);
    const search=node('input');search.id='whhReturnSearch_'+technical(pos.id);search.type='search';search.placeholder='Find approved return location';search.maxLength=120;
    search.setAttribute('aria-label',`Search return location ${pos.id}`);
    const button=node('button','Search','btn btn-ghost');button.id='whhReturnSearchButton_'+technical(pos.id);button.type='button';
    const status=node('small');status.setAttribute('role','status');
    button.addEventListener('click',async()=>{
      if(!search.value.trim())return;
      button.disabled=true;
      try{const data=await api(`${h.id}/return-locations?${new URLSearchParams({q:search.value.trim()})}`);
        const old=select.value,oldText=select.selectedOptions[0]?.textContent||old;
        select.replaceChildren(new Option(oldText,old));
        data.rows.filter(r=>r.id!==old).forEach(r=>select.append(new Option(r.label,r.id)));
        status.textContent=data.rows.length?'Select a destination from the results.':'No approved location found.';
      }catch(e){status.textContent=e.message;}finally{button.disabled=false;}
    });
    search.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();button.click();}});
    box.append(search,button,status);return box;
  }
  function openAction(requested){
    const h=state.holding;if(!h)return;
    try{
      state.pendingAction=readPending(`action:${h.id}`);state.kind=state.pendingAction?.kind || requested;
      const kind=state.kind,isCancel=kind==='cancel',isTransfer=kind==='transfer',isBooked=h.reservation_mode==='BOOKED';
      error('whhActionError');$('whhActionTitle').textContent=isCancel?'Cancel Holding':isTransfer?'Transfer Out':isBooked?'Return to Storage':'Release to Inventory';
      $('whhActionExplanation').textContent=isBooked?(h.reservation_released?'Move the selected physical stock to eligible normal storage. The cancelled booking and its released reservation stay closed.':'Move the selected physical stock to eligible normal storage. The active booking keeps its batch and reservation; its allocation location updates with the move.'):h.reservation_mode==='IN_PLACE'?(isTransfer?'Transfer the selected held quantity from its actual current location.':'Release the reservation only. Physical stock stays in its current location.'):isCancel?'Move all remaining held stock back to the selected physical destinations. Previous releases and Transfers are not reversed.':isTransfer?'Transfer the selected quantity from Holding Area through the canonical Transfer Out service. The original shelf is not deducted again. Blank or zero skips a position.':'Move the selected held stock back to its original shelf or an authorized same-Warehouse destination. Warehouse total is unchanged. Blank or zero skips a position.';
      $('whhActionQtyLabel').textContent=isTransfer?'Transfer Quantity':isBooked?'Return Quantity':'Release Quantity';$('whhActionTableWrap').hidden=false;$('whhSplitNote').hidden=false;
      $('whhTransferDateLabel').hidden=!isTransfer;$('whhTransferDate').required=isTransfer;$('whhTransferDate').value=root.dataset.today;
      $('whhActionReason').value='';const body=$('whhActionLines');body.replaceChildren();
      h.lines.forEach(line=>line.positions.forEach(pos=>{
        const tr=node('tr'),input=qtyInput(),cell=node('td'),after=node('td',qty(pos.quantity));tr.id='whhActionPosition_'+technical(pos.id);input.id='whhActionQty_'+technical(pos.id);input.dataset.whhQty="1";input.dataset.lineId=line.id;input.dataset.positionId=pos.id;input.dataset.remaining=pos.quantity;input.setAttribute('aria-label',`${isTransfer?'Transfer':'Release'} Quantity ${line.item_code} ${pos.location}`);
        const saved=state.pendingAction?.body.lines?.find(l=>l.position_id===pos.id);if(saved)input.value=saved.quantity;
        if(isCancel){input.value=pos.quantity;input.readOnly=true;after.textContent="0";}
        input.addEventListener('input',()=>{try{const n=digits(input.value,true);if(n>BigInt(pos.quantity))throw new Error();after.textContent=qty(BigInt(pos.quantity)-n);input.setAttribute('aria-invalid','false');}catch(_){after.textContent='Invalid Quantity';input.setAttribute('aria-invalid','true');}actionTotal();});
        cell.append(input);const locationCell=node('td',pos.location);
        if(!isTransfer&&h.reservation_mode!=='IN_PLACE')locationCell.append(returnDestination(h,line,pos));
        tr.append(node('td',`${line.item_code} / ${line.batch}`),locationCell,node('td',qty(line.original)),node('td',qty(line.released)),node('td',qty(line.transferred)),node('td',qty(pos.quantity)),cell,after);body.append(tr);
      }));
      if(state.pendingAction){$('whhActionReason').value=state.pendingAction.body.reason;$('whhTransferDate').value=state.pendingAction.body.transfer_date||root.dataset.today;error('whhActionError','A previous action has an unverified response. Retry sends its original saved quantities, even if the current balance already changed.');}
      lockForm('whhAction',!!state.pendingAction,'whhActionConfirm');$('whhActionConfirm').textContent=state.pendingAction?'Retry saved request':isCancel?'Confirm Cancellation':isTransfer?'Confirm Transfer Out':isBooked?'Confirm Return to Storage':'Confirm Release';
      actionTotal();open('whhAction');
    }catch(e){error('whhViewError',e.message);}
  }
  function actionTotal(){
    if(state.kind==='cancel'){$('whhActionTotal').textContent=`Cancel remaining ${qty(state.holding.remaining)} units.`;return;}
    if(state.pendingAction){$('whhActionTotal').textContent='Retry uses the previously submitted payload, not the values displayed after refresh.';return;}
    let total=0n,invalid=false;$('whhActionLines').querySelectorAll('input[data-whh-qty]').forEach(i=>{try{const n=digits(i.value,true);if(n>BigInt(i.dataset.remaining))throw new Error();total+=n;}catch(_){invalid=true;}});
    $('whhActionTotal').textContent=invalid?'Check quantities.':`${state.kind==='transfer'?'Transfer':state.holding.reservation_mode==='BOOKED'?'Return to Storage':'Release'} ${qty(total)} units · ${qty(BigInt(state.holding.remaining)-total)} remaining afterwards.`;
  }
  $('whhRelease').onclick=()=>openAction('release');$('whhCancel').onclick=()=>openAction('cancel');$('whhTransfer').onclick=()=>{if(state.holding&&!state.actionBusy&&!state.pendingAction)location.assign(state.holding.transfer_url||('/customer-deliveries/prepare?holding_id='+encodeURIComponent(state.holding.id)+'&holding_scope=warehouse'));};$('whhRetryAction').onclick=()=>openAction('release');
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
        try{savePending(`action:${hid}`,state.pendingAction);}catch(storageError){state.pendingAction=null;throw storageError;}
      }
      state.actionBusy=true;lockForm('whhAction',true,'whhActionConfirm');$('whhActionConfirm').disabled=true;$('whhActionProgress').textContent='Confirming…';
      const data=await api(`${hid}/${state.pendingAction.kind}`,state.pendingAction.body);savePending(`action:${hid}`,null);state.pendingAction=null;state.actionBusy=false;close('whhAction');notice(data.message);await refreshQueue();await loadHolding(hid);
    }catch(e){
      if(e.notApplied){savePending(`action:${hid}`,null);state.pendingAction=null;}
      error('whhActionError',e.message+(state.pendingAction?' Retry preserves the original request.':''));
    }finally{state.actionBusy=false;lockForm('whhAction',!!state.pendingAction,'whhActionConfirm');$('whhActionConfirm').disabled=false;$('whhActionConfirm').textContent=state.pendingAction?'Retry saved request':state.kind==='cancel'?'Confirm Cancellation':state.kind==='transfer'?'Confirm Transfer Out':state.holding?.reservation_mode==='BOOKED'?'Confirm Return to Storage':'Confirm Release';$('whhActionProgress').textContent='';}
  });
})();
