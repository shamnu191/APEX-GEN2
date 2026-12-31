/* Quantity-first Operations workflow. The server owns all stock commitments. */
(() => {
  'use strict';
  const root = document.getElementById('oshApp');
  if (!root) return;
  const batchLabel=row=>(row.flavour ? [row.batch, row.flavour, row.item_code].join(" · ") : row.batch);
  const cfg = JSON.parse(document.getElementById('oshConfig').textContent);
  const $ = id => document.getElementById(id);
  const MAX = 9223372036854775807n;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const button = (label, fn, cls = 'btn btn-ghost') => { const b = node('button', label, cls); b.type = 'button'; b.onclick = fn; return b; };
  const message = (id, text = '') => { $(id).textContent = text; $(id).hidden = !text; };
  const error = e => message('oshError', e?.message || String(e));
  const clearError = () => message('oshError');
  const digits = (raw, zero = false) => {
    const s = String(raw ?? '').trim();
    if (!/^[0-9]{1,19}$/.test(s)) throw new Error('Enter a whole number of stock units.');
    const n = BigInt(s);
    if (n > MAX || n < (zero ? 0n : 1n)) throw new Error('Enter a positive whole quantity within the permitted range.');
    return n;
  };
  const fmt = n => BigInt(String(n || '0')).toLocaleString('en-US');
  const title = item => `${item.item_name} - ${item.item_code}`;
  const quantityInput = (value, label) => { const el = node('input', null, 'osh-qty'); el.type = 'text'; el.inputMode = 'numeric'; el.maxLength = 19; el.autocomplete = 'off'; el.value = value; el.setAttribute('aria-label', label); return el; };
  const cell = (row, value, cls) => { const el = node('td', null, cls); value instanceof Node ? el.append(value) : el.textContent = value ?? '—'; row.append(el); return el; };
  const table = headings => { const wrap = node('div', null, 'osh-table-wrap'), t = node('table', null, 'erp-table osh-table'), head = node('thead'), tr = node('tr'), body = node('tbody'); headings.forEach(h => tr.append(node('th', h))); head.append(tr); t.append(head, body); wrap.append(t); return {wrap, body}; };
  const storage = () => window.ApexWorkspaceStorage?.session || window.sessionStorage;
  const key = name => `apex-operations-holding:${cfg.actor}:${name}`;
  const read = name => JSON.parse(storage().getItem(key(name)) || 'null');
  const store = (name, data) => data == null ? storage().removeItem(key(name)) : storage().setItem(key(name), JSON.stringify(data));
  const uuid = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
  };
  async function api(path, data) {
    const response = await fetch(cfg.base + path, {method: data ? 'POST' : 'GET', credentials: 'same-origin',
      headers: {'Accept':'application/json', ...(data ? {'Content-Type':'application/json','X-CSRFToken':csrf} : {})},
      ...(data ? {body:JSON.stringify(data)} : {})});
    let payload;
    try { payload = await response.json(); } catch (_) { throw new Error('The server response could not be verified. Retry the same saved confirmation.'); }
    if (!response.ok || payload.ok !== true) { const e = new Error(payload.message || 'This request could not be completed.'); e.notApplied = payload.not_applied === true; throw e; }
    return payload;
  }
  function pager(id, data, load) {
    if (window.ApexPagination) { window.ApexPagination.mount($(id), {page:data.page,pages:data.pages,total:data.total,onPageChange:load}); return; }
    const box = $(id); box.replaceChildren(node('span', `Page ${data.page} of ${data.pages} · ${data.total} records`));
    for (const n of data.page_numbers || []) box.append(button(String(n), () => load(n)));
  }
  function renderHolding(holding, target, preview = false) {
    target.replaceChildren();
    const head = node('div', null, 'osh-heading'); head.append(node('h3', holding.holding_ref), node('span', holding.status, 'osh-badge')); target.append(head);
    const meta = node('dl', null, 'osh-meta');
    for (const [label, value] of [['Warehouse',holding.warehouse],['Held For',holding.held_for],['Created',holding.created_at],['Created By',holding.created_by],['Origin','Operations'],['Remarks',holding.remarks]]) {
      const part = node('div'); part.append(node('dt',label),node('dd',value)); meta.append(part);
    }
    target.append(meta);
    const groups = new Map();
    for (const line of holding.lines) { if (!groups.has(line.item_id)) groups.set(line.item_id, []); groups.get(line.item_id).push(line); }
    for (const [iid, lines] of groups) {
      const box = node('section', null, 'osh-review-item'), first = lines[0]; box.append(node('h3', title(first)));
      const sums = {}; for (const kind of ['original','released','transferred','cancelled','remaining']) sums[kind] = lines.reduce((s,l) => s + BigInt(l[kind]),0n);
      box.append(node('p', 'Held Stock · Indefinite until authorized Release, Cancel or Transfer Out', 'osh-review-metrics'));
      box.append(node('p', `Required ${fmt(holding.required_items?.[iid] || sums.original)} · Original held ${fmt(sums.original)} · Released ${fmt(sums.released)} · Transferred ${fmt(sums.transferred)} · Cancelled ${fmt(sums.cancelled)} · Remaining held ${fmt(sums.remaining)} units`, 'osh-review-metrics'));
      const t = table(preview ? ['Batch','MFG','EXP','Source Location','Original Held','Remaining Held'] : ['Batch','MFG','EXP','Original Location','Current Physical Location','Original','Released','Transferred','Cancelled','Remaining']);
      for (const line of lines) {
        const tr = node('tr');
        const positions = line.positions.map(p => `${p.location}: ${fmt(p.quantity)}${holding.reservation_mode==='IN_PLACE'?'':` → ${p.return_location || line.original_location}`}`).join('; ') || 'No remaining held stock';
        for (const v of (preview ? [line.batch,line.mfg_date,line.exp_date,line.original_location] : [line.batch,line.mfg_date,line.exp_date,line.original_location,positions])) cell(tr,v);
        for (const kind of (preview ? ['original','remaining'] : ['original','released','transferred','cancelled','remaining'])) cell(tr,fmt(line[kind]),'osh-number');
        t.body.append(tr);
      }
      box.append(t.wrap); target.append(box);
    }
    if (preview) { const a = node('a','Open Holding','btn btn-primary osh-section-gap'); a.href = `${cfg.base}/${holding.id}`; target.append(a); }
  }
  async function initList() {
    let version = 0;
    document.querySelectorAll('[data-holding-id]').forEach(b => b.addEventListener('click', async () => {
      const epoch = ++version; clearError(); $('oshPreview').replaceChildren(window.ApexModuleLoading?.localCard('Holding') || node('p','Loading Holding…'));
      document.querySelectorAll('[data-holding-id]').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
      try { const data = await api(`/${b.dataset.holdingId}/details`); if (epoch === version) {renderHolding(data.holding,$('oshPreview'),true);window.ApexWorkflow?.mount($('oshPreview'),data.workflow);} }
      catch(e) { if (epoch === version) { error(e); $('oshPreview').replaceChildren(node('p','Unable to load this Holding. Select it to retry.')); } }
    }));
  }
  function initCreate() {
    const state = {items:new Map(),current:null,warehouse:'',step:1,busy:false,pending:null,sourcePage:1,epoch:0,sourceEpoch:0,searchEpoch:0};
    const current = () => state.items.get(state.current);
    const selected = item => [...item.sources.values()].reduce((sum,row) => { try { return sum+digits(row.quantity,true); } catch (_) { return sum; } },0n);
    const target = item => digits(item.required);
    const complete = item => { try { return selected(item) === target(item) && [...item.sources.values()].every(row => digits(row.quantity,true) <= BigInt(row.available_qty)); } catch (_) { return false; } };
    const selectionsExist = () => [...state.items.values()].some(item => item.sources.size);
    function saveDraft() {
      store('draft', {items:[...state.items.values()].map(item => ({...item,sources:[...item.sources.values()]})), current:state.current,
        warehouse:state.warehouse,step:state.step,held_for:$('oshHeldFor').value,remarks:$('oshRemarks').value});
    }
    function disabled(value) {
      state.busy=value; $('oshWizard').disabled=value || !!state.pending;
      $('oshBusy').hidden=!value; $('oshRetry').disabled=value;
      document.querySelectorAll('.osh-chip button').forEach(b => b.disabled=value || !!state.pending);
      $('oshPending').hidden=!state.pending;
    }
    async function run(fn) {
      if (state.busy || state.pending) return;
      clearError(); disabled(true);
      try { await fn(); } catch(e) { error(e); } finally { disabled(false); }
    }
    function step(n) {
      state.step=n; state.epoch++;
      root.querySelectorAll('[data-step]').forEach(el => el.hidden=Number(el.dataset.step)!==n);
      root.querySelectorAll('[data-step-label]').forEach(el => { if(Number(el.dataset.stepLabel)===n) el.setAttribute('aria-current','step'); else el.removeAttribute('aria-current'); });
      saveDraft();
    }
    function prepared() {
      const items=[...state.items.values()], count=items.filter(complete).length;
      $('oshPrepared').hidden=!items.length;
      $('oshItemCount').textContent=`${items.length} Items · ${count} Fully Selected · ${items.length-count} Items Remaining`;
      $('oshItemChips').replaceChildren();
      for (const item of items) {
        const chip=node('span',null,'osh-chip'+(item.item_id===state.current?' is-current':''));
        chip.append(button(`${title(item)} · ${complete(item)?'Ready':'Incomplete'}`,() => run(async()=>{state.current=item.item_id;await showQuantity(true);}),'') );
        chip.append(button('×',() => run(async()=>{state.items.delete(item.item_id);if(state.current===item.item_id){state.current=null;step(1);resetItems();}prepared();saveDraft();}),'osh-remove-item'));
        chip.lastChild.setAttribute('aria-label',`Remove Item ${title(item)}`); $('oshItemChips').append(chip);
      }
    }
    let itemQuery='';
    function resetItems(){
      state.searchEpoch++;itemQuery='';$('oshItemSearch').value='';
      $('oshItems').replaceChildren();$('oshItemsPager').replaceChildren();
      const tr=node('tr');cell(tr,'Search items.').colSpan=4;$('oshItems').append(tr);
    }
    async function loadItems(page=1,term=itemQuery) {
      const epoch=++state.searchEpoch, query=new URLSearchParams({q:term,page});
      if(state.warehouse) query.set('warehouse_id',state.warehouse);
      const data=await api('/items?'+query);
      if(epoch!==state.searchEpoch || state.step!==1) return;
      itemQuery=term;
      $('oshItems').replaceChildren();
      for(const row of data.rows) {
        const tr=node('tr');tr.classList.toggle('is-selected',state.items.has(row.item_id)); const name=node('span',title(row),'osh-item-title');name.title=title(row);cell(tr,name,'osh-item-name'); cell(tr,`${row.nupco_shared_code||'—'} · ${row.nupco_code||'—'}`,'osh-nupco');cell(tr,fmt(row.available_qty),'osh-number');
        cell(tr,button('Select Item',()=>run(async()=>{
          if(!state.items.has(row.item_id)) { if(state.items.size>=100) throw new Error('A Holding supports at most 100 Items.');state.items.set(row.item_id,{...row,required:'',sources:new Map(),source_available:null}); }
          const item=state.items.get(row.item_id);
          Object.assign(item,{available_qty:row.available_qty,uom:row.uom,availableWarehouse:state.warehouse,source_available:null});
          state.current=row.item_id;await showQuantity();
        }),'btn btn-secondary')); $('oshItems').append(tr);
      }
      if(!data.rows.length){const tr=node('tr');const c=cell(tr,'No active Items match your search.');c.colSpan=4;$('oshItems').append(tr);}
      pager('oshItemsPager',data,p=>run(()=>loadItems(p)));
    }
    function available(item){
      const value=item.source_available??(item.availableWarehouse===state.warehouse?item.available_qty:null);
      return value==null?null:BigInt(value);
    }
    function showAvailable(item,id){
      const output=$(id),gross=available(item);
      output.title=state.warehouse?'Selected warehouse after draft selections':'Across eligible warehouses';
      output.textContent=gross===null?'—':fmt(gross>selected(item)?gross-selected(item):0n)+' '+item.uom;
    }
    async function showQuantity(refresh=false) {
      const item=current();$('oshQuantityItem').textContent=title(item);
      if(refresh||available(item)===null){
        const params=new URLSearchParams({item_id:item.item_id,warehouse_id:state.warehouse});
        const data=await api('/items?'+params),row=data.rows.find(row=>row.item_id===item.item_id);
        if(!row)throw Error('Item is no longer eligible for Holding.');
        Object.assign(item,{available_qty:row.available_qty,uom:row.uom,availableWarehouse:state.warehouse,source_available:null});
      }
      showAvailable(item,'oshQuantityAvailable');
      $('oshUnitNote').textContent=(state.warehouse?'Selected warehouse. ':'Across eligible warehouses. ')+
        (selected(item)?'Available Qty excludes draft selections. Enter the total to hold.':'Enter a positive whole quantity.');
      $('oshRequired').value=item.required;step(2);prepared();$('oshRequired').focus();
    }
    function counters() {
      const item=current();if(!item) return;
      const amount=selected(item);let required=0n,valid=true,warning='';
      try{required=target(item);}catch(e){valid=false;warning=e.message;}
      if(valid && amount>required){valid=false;warning=`Selected stock exceeds the new target by ${fmt(amount-required)} ${item.uom}. Reduce the selected quantities.`;}
      if([...item.sources.values()].some(row=>{try{return digits(row.quantity,true)>BigInt(row.available_qty);}catch(_){return true;}})){valid=false;warning='Review invalid or unavailable selected quantities.';}
      showAvailable(item,'oshEditAvailable');
      if(required&&item.source_available!=null&&required>BigInt(item.source_available))valid=false;
      $('oshCounterRequired').textContent=required?`${fmt(required)} ${item.uom}`:'—';
      $('oshCounterSelected').textContent=`${fmt(amount)} ${item.uom}`;
      const remaining=required>amount?required-amount:0n;
      $('oshCounterRemaining').textContent=required?`${fmt(remaining)} ${item.uom}`:'—';
      const percent=valid&&required?Number(amount*10000n/required)/100:0;
      $('oshPercentage').textContent=valid?`${percent}% Selected`:'Selection needs review';$('oshProgress').value=percent;
      message('oshSelectionError',warning);
      const available=item.source_available==null?null:BigInt(item.source_available);
      $('oshAvailable').textContent=available==null?'Choose a Warehouse':`Eligible Available: ${fmt(available)} ${item.uom}`;
      message('oshShortfall',available!=null&&required>available?`Eligible Available: ${fmt(available)} · Required: ${fmt(required)} · Shortfall: ${fmt(required-available)} ${item.uom}`:'');
      root.querySelectorAll('[data-osh-source-quantity]').forEach(input=>{const row=item.sources.get(input.dataset.oshSourceQuantity);if(row)input.value=row.quantity;});
      $('oshWarehouse').disabled=selectionsExist();$('oshAuto').disabled=!state.warehouse||!required||available===null||required>available; $('oshRefresh').disabled=!state.warehouse;
      prepared();saveDraft();
    }
    function showSelected() {
      const item=current();$('oshSelected').replaceChildren();
      for(const row of item.sources.values()) {
        const tr=node('tr');cell(tr,title(item),'osh-item-name');cell(tr,batchLabel(row));cell(tr,row.location);cell(tr,row.mfg_date);cell(tr,row.exp_date);
        const input=quantityInput(row.quantity,`Selected Quantity ${row.batch} ${row.location}`);
        input.oninput=()=>{
          if(state.busy||state.pending)return;
          clearError();
          try {
            const n=digits(input.value||'0',true), old=digits(row.quantity||'0',true),required=target(item);
            if(n>BigInt(row.available_qty))throw new Error(`Maximum eligible quantity from this location/batch is ${fmt(row.available_qty)} ${item.uom}.`);
            const other=selected(item)-old,remaining=required>other?required-other:0n;
            if(n>remaining)throw new Error(`Only ${fmt(remaining)} ${item.uom} remains to fulfill the required Holding Quantity.`);
            row.quantity=n.toString();counters();
          }catch(e){input.value=row.quantity;error(e);}
        };
        cell(tr,input,'osh-number');cell(tr,button('Remove',()=>run(async()=>{item.sources.delete(row.allocation_id);showSelected();counters();if(state.warehouse)await loadSources(state.sourcePage);})));$('oshSelected').append(tr);
      }
      if(!item.sources.size){const tr=node('tr');const c=cell(tr,'No stock selected. Enter a quantity and click Add to Holding, or use Auto Select FEFO.');c.colSpan=7;$('oshSelected').append(tr);}
    }
    function payload(onlyItem=null) {
      const items=onlyItem?[onlyItem]:[...state.items.values()];
      return {warehouse_id:state.warehouse,items:items.map(item=>({item_id:item.item_id,required_qty:target(item).toString()})),
        lines:items.flatMap(item=>[...item.sources.values()].filter(row=>digits(row.quantity,true)>0n).map(row=>({allocation_id:row.allocation_id,inventory_id:row.inventory_id,
          location_id:row.location_id,item_id:item.item_id,quantity:digits(row.quantity).toString()})))};
    }
    async function loadSources(page=1) {
      const item=current();if(!state.warehouse || !item)return;
      const required=target(item).toString(), epoch=++state.sourceEpoch, iid=item.item_id,wid=state.warehouse;
      const data=await api('/sources?'+new URLSearchParams({warehouse_id:wid,item_id:iid,required_qty:required,page}));
      if(epoch!==state.sourceEpoch||state.current!==iid||state.warehouse!==wid||state.step!==3)return;
      state.sourcePage=data.page;item.source_available=data.available_qty;
      $('oshSources').replaceChildren();
      for(const row of data.rows) {
        const existing=item.sources.get(row.allocation_id);if(existing)existing.available_qty=row.available_qty;
        const tr=node('tr',null,existing?'is-selected':'');for(const value of [row.warehouse_code,row.location,batchLabel(row),row.mfg_date,row.exp_date])cell(tr,value);
        cell(tr,fmt(row.available_qty),'osh-number');
        const input=quantityInput(existing?.quantity || '',`Quantity to Hold ${row.batch} ${row.location}`); input.dataset.oshSourceQuantity=row.allocation_id; input.placeholder='0';input.disabled=!!existing;cell(tr,input,'osh-number');
        const add=button(existing?'Selected':'Add to Holding',()=>run(async()=>{
          const qty=digits(input.value),remaining=target(item)-selected(item);
          if(qty>BigInt(row.available_qty))throw new Error(`Maximum eligible quantity from this location/batch is ${fmt(row.available_qty)} ${item.uom}.`);
          if(qty>remaining)throw new Error(`Only ${fmt(remaining>0n?remaining:0n)} ${item.uom} remains to fulfill the required Holding Quantity.`);
          if(item.sources.has(row.allocation_id))throw new Error('This source is already selected. Edit its selected quantity below.');
          const request=payload(item);request.lines.push({allocation_id:row.allocation_id,inventory_id:row.inventory_id,location_id:row.location_id,item_id:item.item_id,quantity:qty.toString()});
          await api('/check',request);
          item.sources.set(row.allocation_id,{...row,quantity:qty.toString()});showSelected();counters();await loadSources(state.sourcePage);
        }),'btn btn-secondary');add.disabled=!!existing;cell(tr,add);$('oshSources').append(tr);
      }
      if(!data.rows.length){const tr=node('tr');const c=cell(tr,'No eligible Inventory available for this Item in the selected Warehouse.');c.colSpan=8;$('oshSources').append(tr);}
      pager('oshSourcesPager',data,p=>run(()=>loadSources(p)));counters();
    }
    async function showStock(review=true) {
      const item=current();$('oshStockItem').textContent=title(item);$('oshStockNupco').textContent=`NUPCO ${item.nupco_shared_code||'—'} · Trade ${item.nupco_code||'—'} · ${item.uom}`;
      $('oshEditRequired').value=item.required;$('oshWarehouse').value=state.warehouse;step(3);showSelected();counters();
      $('oshSources').replaceChildren();$('oshSourcesPager').replaceChildren();
      if(state.warehouse&&review)await loadSources(1);else{const tr=node('tr');cell(tr,'Select a source Warehouse and press Enter to see eligible stock.').colSpan=8;$('oshSources').append(tr);}
    }
    function review() {
      $('oshReviewItems').replaceChildren();$('oshReviewWarehouse').textContent=`Warehouse: ${$('oshWarehouse').selectedOptions[0]?.textContent || ''}`;
      $('oshReviewCount').textContent=`${state.items.size} Items · Fully Selected`;
      for(const item of state.items.values()) {
        const box=node('section',null,'osh-review-item');box.append(node('h3',title(item)),node('p',`Required: ${fmt(item.required)} · Selected: ${fmt(selected(item))} · Remaining: ${fmt(target(item)-selected(item))} ${item.uom}`,'osh-review-metrics'));
        const t=table(['Batch','Location','MFG','EXP','Selected Quantity']);
        for(const row of item.sources.values()){if(!digits(row.quantity,true))continue;const tr=node('tr');for(const v of [batchLabel(row),row.location,row.mfg_date,row.exp_date])cell(tr,v);cell(tr,fmt(row.quantity),'osh-number');t.body.append(tr);}
        box.append(t.wrap);$('oshReviewItems').append(box);
      }
      step(4);
    }
    async function submitPending() {
      if(state.busy||!state.pending)return;
      clearError();disabled(true);
      try {
        const data=await api('/create',state.pending);store('pending-create',null);store('draft',null);state.pending=null;
        window.ApexWorkspaceSwitch?.markClean?.(root);
        message('oshNotice',data.message);window.location.assign(`${cfg.base}/${data.result.holding_id}`);
      }catch(e){if(e.notApplied){store('pending-create',null);state.pending=null;}error(e);}
      finally{disabled(false);}
    }
    $('oshItemSearchForm').onsubmit=e=>{e.preventDefault();run(()=>loadItems(1,$('oshItemSearch').value.trim()));};
    window.ApexEnter.bind($('oshItemSearch'),()=>$('oshItemSearchForm').requestSubmit());
    window.ApexEnter.bind($('oshWarehouse'),()=>run(()=>loadSources(1)));
    $('oshBackItems').onclick=()=>run(async()=>{step(1);resetItems();});
    $('oshQuantityForm').onsubmit=e=>{e.preventDefault();run(async()=>{const item=current(),qty=digits($('oshRequired').value),limit=available(item);
      if(limit===null||qty>limit)throw Error('Qty to Hold exceeds eligible stock. Review the available quantity.');
      item.required=qty.toString();await showStock();});};
    $('oshEditRequired').oninput=()=>{if(state.busy||state.pending)return;current().required=$('oshEditRequired').value.trim();counters();};
    $('oshWarehouse').onchange=()=>run(async()=>{if(selectionsExist()){$('oshWarehouse').value=state.warehouse;throw new Error('Clear selected stock before changing the Holding Warehouse.');}state.warehouse=$('oshWarehouse').value;for(const item of state.items.values())item.source_available=null;await showStock(false);});
    $('oshBackQuantity').onclick=()=>run(async()=>showQuantity());
    $('oshAuto').onclick=()=>run(async()=>{const item=current(),data=await api('/proposal',{warehouse_id:state.warehouse,item_id:item.item_id,required_qty:target(item).toString()});
      item.sources=new Map(data.rows.map(row=>[row.allocation_id,row]));item.source_available=data.available_qty;showSelected();counters();await loadSources(1);if(data.message)message('oshNotice',data.message);});
    $('oshRefresh').onclick=()=>run(async()=>{await loadSources(state.sourcePage);await api('/check',payload(current()));});
    $('oshClear').onclick=()=>run(async()=>{current().sources.clear();showSelected();counters();if(state.warehouse)await loadSources(state.sourcePage);});
    $('oshAddItem').onclick=()=>run(async()=>{await api('/check',{...payload(current()),complete:true});state.current=null;step(1);prepared();resetItems();});
    $('oshReview').onclick=()=>run(async()=>{if(![...state.items.values()].every(complete))throw new Error('Fully select every prepared Item before review. Use the Item buttons above to complete or remove an Item.');await api('/check',{...payload(),complete:true});review();});
    $('oshBackStock').onclick=()=>run(()=>showStock());
    $('oshHeldFor').oninput=saveDraft;$('oshRemarks').oninput=saveDraft;
    $('oshConfirm').onclick=async()=>{
      if(state.busy||state.pending)return;clearError();
      try{if(!$('oshHeldFor').reportValidity()||!$('oshRemarks').reportValidity())return;
        const heldFor=$('oshHeldFor').value.trim(),remarks=$('oshRemarks').value.trim();if(!heldFor||!remarks)throw new Error('Held For and Remarks are required.');
        const request={...payload(),held_for:heldFor,remarks,idempotency_key:uuid()};store('pending-create',request);state.pending=request;await submitPending();
      }catch(e){error(e);}
    };
    $('oshRetry').onclick=submitPending;
    try {
      const saved=read('draft');
      if(saved){state.items=new Map(saved.items.map(item=>[item.item_id,{...item,sources:new Map(item.sources.map(row=>[row.allocation_id,row]))}]));state.current=saved.current;state.warehouse=saved.warehouse||'';$('oshHeldFor').value=saved.held_for||'';$('oshRemarks').value=saved.remarks||'';}
      state.pending=read('pending-create');
      if(state.pending){prepared();disabled(false);message('oshNotice','Retry the saved confirmation to check whether this Holding was already created.');}
      else if(current()){run(async()=>{try{target(current());await showStock(false);}catch(_){await showQuantity(true);}});}
      else {step(1);prepared();resetItems();}
    }catch(e){$('oshWizard').disabled=true;error(new Error('The saved draft could not be read. Keep this page open and check browser storage before confirming a Holding.'));}
  }
  function initDetail() {
    let holding=null,kind='',historyKind='actions',busy=false,pending=null;const actionRows=[];
    const pendingKey=`pending-action:${cfg.holding_id}`;
    function disable(value){busy=value;$('oshActionFields').disabled=value||!!pending;$('oshRetry').disabled=value;$('oshPending').hidden=!pending;document.querySelectorAll('#oshLifecycleActions button').forEach(b=>b.disabled=value||!!pending);}
    async function load(){const data=await api(`/${cfg.holding_id}/details`);holding=data.holding;$('oshDetailTitle').textContent=holding.holding_ref;renderHolding(holding,$('oshDetail'));window.ApexWorkflow?.mount($('oshDetail'),data.workflow);
      $('oshLifecycleActions').replaceChildren();for(const [k,label] of [['release','Release to Inventory'],['cancel','Cancel Holding'],['transfer','Transfer Out']])if(holding.rights[k])$('oshLifecycleActions').append(button(label,()=>openAction(k),'btn '+(k==='release'?'btn-primary':'btn-secondary')));
      if($('oshReviewReconcile'))$('oshReviewReconcile').hidden=!(holding.reservation_mode==='PHYSICAL'&&cfg.rights.reconcile&&BigInt(holding.remaining)>0n);disable(false);}
    async function history(page=1){const data=await api(`/${cfg.holding_id}/history?`+new URLSearchParams({page,kind:historyKind}));$('oshHistory').replaceChildren();
      for(const row of data.rows){const part=node('details',null,'osh-history-row');part.append(node('summary',`${row.kind} · ${row.date} · ${row.actor || row.reference || ''}`));if(row.reason)part.append(node('p',row.reason));
        for(const line of row.lines||[row])part.append(node('p',`${line.item||''} · Batch ${line.batch||'—'} · ${line.location||''} · ${fmt(line.quantity)} units${line.before!=null?` · Before ${fmt(line.before)}, After ${fmt(line.after)}`:''}`));$('oshHistory').append(part);}
      if(!data.rows.length)$('oshHistory').append(node('p','No recorded actions in this view.'));pager('oshHistoryPager',data,p=>history(p).catch(error));}
    function openAction(action){if(busy||pending)return;if(action==='transfer'){location.assign('/customer-deliveries/prepare?holding_id='+encodeURIComponent(holding.id)+'&holding_scope=operations');return;}kind=action;clearError();$('oshAction').hidden=false;const labels={release:'Release to Inventory',cancel:'Cancel Holding',transfer:'Transfer Out'};$('oshActionTitle').textContent=labels[action];$('oshConfirmAction').textContent=`Confirm ${action==='transfer'?'Transfer Out':action==='cancel'?'Cancellation':'Release'}`;
      $('oshActionHelp').textContent=holding.reservation_mode==='IN_PLACE'&&action!=='transfer'?'Release the selected reservation only. The stock stays in its current location; a reason is required.':action==='cancel'?'Cancel the remaining held stock and return it to its original or authorized location. A reason is required.':action==='release'?'Enter the quantities to return to Inventory. Original locations are selected by default.':'Transfer the selected held stock through the existing Transfer Out service.';
      $('oshActionRows').replaceChildren();actionRows.length=0;$('oshActionReason').value='';$('oshTransferDateLabel').hidden=action!=='transfer';
      for(const line of holding.lines)for(const pos of line.positions){const tr=node('tr');cell(tr,`${title(line)} / ${line.batch}`);cell(tr,pos.location);const destination=node('div',null,'osh-destination');
        const chosen=node('select');chosen.setAttribute('aria-label',`Return location ${line.batch} ${pos.id}`);const opt=node('option',pos.return_location||line.original_location);opt.value=pos.return_location_id||line.original_location_id;chosen.append(opt);
        if(action==='transfer'||holding.reservation_mode==='IN_PLACE')cell(tr,holding.reservation_mode==='IN_PLACE'?'Stays in current location':'—');else{
          const search=node('input');search.type='search';search.placeholder='Find another return location';search.setAttribute('aria-label',`Find return location ${pos.id}`);let seq=0,timer;
          search.oninput=()=>{++seq;};ApexEnter.bind(search,async()=>{const requestId=++seq;try{const data=await api(`/${holding.id}/return-locations?q=`+encodeURIComponent(search.value));if(requestId!==seq)return;const selected=chosen.value;for(const row of data.rows){if(![...chosen.options].some(o=>o.value===row.id)){const o=node('option',row.label);o.value=row.id;chosen.append(o);}}chosen.value=selected;}catch(e){if(requestId===seq)error(e);}});destination.append(chosen,search);cell(tr,destination);}
        cell(tr,fmt(pos.quantity),'osh-number');const qty=quantityInput(action==='cancel'?pos.quantity:'',`Action Quantity ${line.batch} ${pos.id}`);qty.disabled=action==='cancel';cell(tr,qty,'osh-number');$('oshActionRows').append(tr);actionRows.push({line,pos,qty,chosen});}
      $('oshAction').scrollIntoView({block:'start',behavior:'smooth'});
    }
    async function submit(){if(busy||!pending)return;clearError();disable(true);try{const data=await api(`/${cfg.holding_id}/${pending.kind}`,pending.body);store(pendingKey,null);pending=null;$('oshAction').hidden=true;message('oshNotice',data.message);await load();await history(1);}catch(e){if(e.notApplied){store(pendingKey,null);pending=null;}error(e);}finally{disable(false);}}
    $('oshConfirmAction').onclick=()=>{if(busy||pending)return;clearError();try{const reason=$('oshActionReason').value.trim();if(!reason)throw new Error('Reason / Remarks is required.');const lines=[],returns={};
      for(const row of actionRows){const qty=digits(row.qty.value||'0',true);if(qty>BigInt(row.pos.quantity))throw new Error('Action Quantity exceeds the current remaining held stock.');if(qty){lines.push({holding_line_id:row.line.id,position_id:row.pos.id,quantity:qty.toString()});if(kind!=='transfer'&&holding.reservation_mode!=='IN_PLACE')returns[row.pos.id]=row.chosen.value;}}
      if(!lines.length)throw new Error('Enter at least one positive action quantity.');if(kind==='transfer'&&!$('oshTransferDate').value)throw new Error('Transfer Date is required.');
      const body={idempotency_key:uuid(),reason,lines,return_locations:returns,...(kind==='transfer'?{transfer_date:$('oshTransferDate').value}:{})};const saved={kind,body};store(pendingKey,saved);pending=saved;submit();
    }catch(e){error(e);}};
    $('oshCloseAction').onclick=()=>{if(!busy&&!pending)$('oshAction').hidden=true;};$('oshRetry').onclick=submit;
    $('oshHistoryActions').onclick=()=>{historyKind='actions';history(1).catch(error);};$('oshHistoryTransfers').onclick=()=>{historyKind='transfers';history(1).catch(error);};
    try{pending=read(pendingKey);disable(false);load().then(()=>history(1)).catch(error);}catch(e){error(e);disable(true);}
  }
  if(cfg.mode==='create')initCreate();else if(cfg.mode==='detail')initDetail();else initList();
})();
