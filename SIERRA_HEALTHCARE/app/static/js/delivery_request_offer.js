(()=>{
  'use strict';
  const root=document.getElementById('deliveryOfferPage'); if(!root)return;
  const cfg=window.DELIVERY_OFFER_CONFIG||{};
  const qtyCore=window.ApexItemPickerCore||window.ApexReplacementSelectorCore;
  const errorBox=document.getElementById('deliveryOfferError');
  const sendButton=document.getElementById('deliveryOfferSend');
  const progress=document.getElementById('deliveryOfferLineProgress');
  const warehouseReplyRemarks=document.getElementById('warehouseReplyRemarks');
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const lines=[...root.querySelectorAll('[data-offer-line]')];
  const fmt=v=>Number(v||0).toLocaleString();
  const whole=v=>Number.isInteger(Number(v))&&Number(v)>0;
  const esc=v=>String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const jsonHeaders={'Content-Type':'application/json','X-CSRFToken':csrf};
  const showError=m=>{if(!errorBox)return;errorBox.textContent=m||'';errorBox.hidden=!m;if(m)errorBox.scrollIntoView({behavior:'smooth',block:'center'});};
  const getJson=async url=>{const r=await fetch(url,{credentials:'same-origin',headers:{Accept:'application/json'}});const d=await r.json().catch(()=>({}));if(!r.ok||d.ok===false)throw new Error(d.error||d.message||`Unable to load data (HTTP ${r.status}).`);return d;};
  const requestMode=String(cfg.requestMode||'');
  const requestType=String(cfg.requestType||root.dataset.requestType||'');
  const isPrivate=requestType==='PRIVATE';
  const isOriginalOnly=!isPrivate&&requestMode==='ORIGINAL_ONLY';
  const replacementEnabled=isPrivate||requestMode==='REPLACEMENT_ALLOWED';

  const originalItem=card=>{const el=card.querySelector('[data-offer-original-item]');return{id:Number(el?.dataset.itemId||card.dataset.originalItemId||0),item_name:el?.dataset.itemName||'',item_code:el?.dataset.itemCode||'',nupco_code:el?.dataset.itemNupco||''};};
  const requestedQty=card=>Number(card.dataset.requestedQty||0);
  const currentRemaining=card=>Number(card.dataset.currentRemaining||0);
  const maxBusinessQty=card=>Math.max(0,Math.min(requestedQty(card),currentRemaining(card)));
  const businessInput=card=>card.querySelector('[data-offer-original-qty]');
  const groups=card=>[...card.querySelectorAll('[data-offer-fulfillment-group]')];
  const activeGroups=card=>groups(card).filter(g=>g.dataset.removed!=='1');
  const groupQty=g=>Array.from(g._quantities?.values?.()||[]).reduce((a,b)=>a+Number(b||0),0);
  const groupBatchCount=g=>new Set([...((g._quantities||new Map()).entries())].filter(([,q])=>Number(q)>0).map(([aid])=>String((g._rowByAllocation||new Map()).get(String(aid))?.inventory_id||''))).size;
  const allGroups=()=>lines.filter(card=>!card.querySelector('[data-offer-unavailable]')?.checked).flatMap(activeGroups);
  const rowQty=(g,allocationId)=>Number(g._quantities?.get(String(allocationId))||0);
  const reservedElsewhere=(allocationId,exceptGroup)=>allGroups().reduce((sum,g)=>sum+(g===exceptGroup?0:rowQty(g,allocationId)),0);
  const effectiveAvailable=(g,row)=>Math.max(0,Number(row.available_qty||0)-reservedElsewhere(row.allocation_id,g));

  function syncSendState(){
    const done=lines.every(c=>c.dataset.completed==='1');
    if(sendButton)sendButton.disabled=!done;
  }
  function lineState(card,text,kind=''){
    const n=card.querySelector('[data-offer-line-state]'); if(!n)return; n.textContent=text; n.dataset.state=kind;
  }
  function setActiveLine(index){
    const safe=Math.max(0,Math.min(lines.length-1,index));
    lines.forEach((card,i)=>{
      const body=card.querySelector('[data-offer-line-body]');
      if(body)body.hidden=i!==safe;
      card.classList.toggle('is-active-line',i===safe);
      if(i===safe&&card.dataset.completed!=='1')lineState(card,'Active','active');
      else if(card.dataset.completed==='1')lineState(card,'Complete','complete');
      else lineState(card,'Waiting','waiting');
    });
    if(progress)progress.textContent=`LINE ${safe+1} OF ${lines.length}`;
    ensureLineInitialized(lines[safe]);
    lines[safe]?.scrollIntoView({behavior:'smooth',block:'start'});
  }
  function nextIncomplete(afterIndex){
    for(let i=afterIndex+1;i<lines.length;i++)if(lines[i].dataset.completed!=='1')return i;
    for(let i=0;i<afterIndex;i++)if(lines[i].dataset.completed!=='1')return i;
    return -1;
  }

  function aggregateBatches(rows){
    const map=new Map();
    rows.forEach(r=>{
      const key=String(r.inventory_id); let b=map.get(key);
      if(!b){b={inventory_id:r.inventory_id,batch:r.batch,flavour:r.flavour,item_code:r.item_code,expiry:r.expiry,mfg_date:r.mfg_date,rows:[]};map.set(key,b);} b.rows.push(r);
    });
    return [...map.values()].sort((a,b)=>String(a.expiry||'9999').localeCompare(String(b.expiry||'9999'))||String(a.batch||'').localeCompare(String(b.batch||''))||Number(a.inventory_id)-Number(b.inventory_id));
  }

  function groupCounterLabels(g){
    const card=g.closest('[data-offer-line]');
    if(g.dataset.kind==='replacement')return['AVAILABLE','SELECTED','REMAINING STOCK','BATCHES'];
    return[(isPrivate||isOriginalOnly)?'REQUESTED':'PO QUANTITY','SELECTED','REMAINING TO ALLOCATE','BATCHES'];
  }
  function groupTarget(g){
    const card=g.closest('[data-offer-line]');
    if(g.dataset.kind==='replacement')return null;
    if(isPrivate||isOriginalOnly)return requestedQty(card);
    return Number(businessInput(card)?.value||0);
  }
  function groupAvailable(g){
    return (g._stockRows||[]).reduce((sum,row)=>sum+effectiveAvailable(g,row),0);
  }
  function syncOriginalOnlyBusiness(card){
    if(!(isOriginalOnly||isPrivate))return;
    const g=activeGroups(card).find(x=>x.dataset.kind==='original');
    if(businessInput(card)&&g)businessInput(card).value=String(groupQty(g)||0);
  }
  function syncGroupSummary(g){
    const metrics=[...g.querySelectorAll('[data-offer-summary-metric]')];
    const labels=groupCounterLabels(g); metrics.forEach((m,i)=>{const s=m.querySelector('span');if(s)s.textContent=labels[i]||'';});
    const vals=[...g.querySelectorAll('[data-offer-summary-value]')];
    const selected=groupQty(g); const available=groupAvailable(g); const target=groupTarget(g);
    const first=g.dataset.kind==='replacement'?available:(target||0);
    const third=g.dataset.kind==='replacement'?Math.max(0,available-selected):Math.max(0,(target||0)-selected);
    const values=[first,selected,third,groupBatchCount(g)]; vals.forEach((v,i)=>v.textContent=fmt(values[i]||0));
    if(g.dataset.kind==='original'&&target!==null)g.classList.toggle('is-over-requested',selected>Number(target||0));
    syncOriginalOnlyBusiness(g.closest('[data-offer-line]'));
  }
  function updateLinePhysicalSummary(card){
    const summary=card.querySelector('[data-offer-line-physical-total]'); if(summary)summary.textContent=fmt(activeGroups(card).reduce((s,g)=>s+groupQty(g),0));
  }

  function renderBatches(g){
    const host=g.querySelector('[data-offer-batch-results]'); if(!host)return;
    const batches=aggregateBatches(g._stockRows||[]); host.replaceChildren();
    if(!batches.length){host.innerHTML='<div class="transfer-selector-empty compact"><strong>No usable Batches.</strong><span>Only operationally Available stock appears here.</span></div>';return;}
    batches.forEach((batch,idx)=>{
      const key=String(batch.inventory_id); const selected=g._selectedBatches.has(key);
      const available=batch.rows.reduce((s,r)=>s+effectiveAvailable(g,r),0);
      const selectedQty=batch.rows.reduce((s,r)=>s+rowQty(g,r.allocation_id),0);
      if(available<=0&&selectedQty<=0)return;
      const button=document.createElement('button'); button.type='button'; button.className=`transfer-threecol-batch${selected?' selected':''}${idx===0?' recommended':''}`; button.dataset.inventoryId=key;
      button.innerHTML=`<span class="transfer-threecol-batch-top"><strong class="mono">${esc((batch.flavour ? [batch.batch, batch.flavour, batch.item_code].join(" · ") : batch.batch)||'—')}</strong><span class="transfer-plus-action">${selected?'✓':'+'}</span></span><span class="transfer-threecol-batch-metrics"><b>Available ${fmt(available)}</b><small>EXP ${esc(batch.expiry||'—')}</small><small>${batch.mfg_date?`MFG ${esc(batch.mfg_date)}`:'FEFO stock'}</small><em>Selected ${fmt(selectedQty)}</em></span>`;
      button.addEventListener('click',()=>{if(selected){g._selectedBatches.delete(key);batch.rows.forEach(r=>g._quantities.delete(String(r.allocation_id)));}else g._selectedBatches.add(key);renderBatches(g);renderLocations(g);refreshAllAvailability();});
      host.append(button);
    });
    const count=g.querySelector('[data-offer-selected-batch-count]'); if(count)count.textContent=`${g._selectedBatches.size} selected`;
  }

  function renderLocations(g){
    const host=g.querySelector('[data-offer-location-results]'); if(!host)return; host.replaceChildren();
    if(!g._selectedBatches.size){host.innerHTML='<div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and quantities will appear here.</span></div>';syncGroupSummary(g);return;}
    const batches=aggregateBatches(g._stockRows||[]).filter(b=>g._selectedBatches.has(String(b.inventory_id)));
    batches.forEach(batch=>{
      const section=document.createElement('article'); section.className='transfer-threecol-batch-location'; section.dataset.inventoryId=String(batch.inventory_id);
      const rowsHtml=batch.rows.map(row=>{
        const qty=rowQty(g,row.allocation_id); const avail=effectiveAvailable(g,row); const remaining=avail-qty;
        return `<div class="transfer-threecol-location-row${qty>0?' selected':''}" data-offer-location-row data-allocation-id="${row.allocation_id}"><div class="transfer-threecol-location-name"><strong>${esc(row.location||'—')}</strong><small>Available <b data-offer-effective-available>${fmt(avail)}</b></small></div><label class="transfer-threecol-location-input"><span>Quantity</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-no-wheel="1" data-offer-location-qty value="${qty||''}" placeholder="Enter quantity"></label><div class="transfer-threecol-location-remaining"><span>Remaining</span><strong data-offer-location-remaining>${fmt(remaining)}</strong></div><small class="quantity-overage-message" data-offer-location-error hidden></small></div>`;
      }).join('');
      const batchAvail=batch.rows.reduce((s,r)=>s+effectiveAvailable(g,r),0), batchSelected=batch.rows.reduce((s,r)=>s+rowQty(g,r.allocation_id),0);
      section.innerHTML=`<div class="transfer-threecol-batch-location-head"><div><span>BATCH</span><strong class="mono">${esc((batch.flavour ? [batch.batch, batch.flavour, batch.item_code].join(" · ") : batch.batch)||'—')}</strong><small>EXP ${esc(batch.expiry||'—')}</small></div><button type="button" class="btn btn-ghost" data-remove-batch>Remove</button></div><div class="transfer-threecol-batch-live"><div><span>Available</span><strong data-batch-available>${fmt(batchAvail)}</strong></div><div><span>Selected</span><strong data-batch-selected>${fmt(batchSelected)}</strong></div><div><span>Remaining</span><strong data-batch-remaining>${fmt(batchAvail-batchSelected)}</strong></div><div><span>Locations</span><strong>${batch.rows.length}</strong></div></div><div class="transfer-threecol-location-list">${rowsHtml}</div>`;
      section.querySelector('[data-remove-batch]')?.addEventListener('click',()=>{const key=String(batch.inventory_id);g._selectedBatches.delete(key);batch.rows.forEach(r=>g._quantities.delete(String(r.allocation_id)));renderBatches(g);renderLocations(g);refreshAllAvailability();});
      section.querySelectorAll('[data-offer-location-qty]').forEach(input=>{
        const update=state=>{const rowEl=input.closest('[data-offer-location-row]');const id=String(rowEl.dataset.allocationId);if(state.kind==='valid')g._quantities.set(id,state.value);else g._quantities.delete(id);refreshAllAvailability();};
        if(qtyCore)qtyCore.bindStableQuantityInput(input,{onChange:update});
        else{input.addEventListener('input',()=>update({kind:/^\d+$/.test(input.value)&&Number(input.value)>0?'valid':'blank',value:Number(input.value||0)}));input.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});}
      });
      host.append(section);
    });
    syncGroupSummary(g);
  }

  function refreshGroupAvailability(g){
    if(!g._stockRows)return;
    g.querySelectorAll('[data-offer-location-row]').forEach(rowEl=>{
      const id=String(rowEl.dataset.allocationId),row=g._rowByAllocation.get(id);if(!row)return;
      const avail=effectiveAvailable(g,row),qty=rowQty(g,id),remaining=avail-qty;
      const a=rowEl.querySelector('[data-offer-effective-available]'),r=rowEl.querySelector('[data-offer-location-remaining]'),err=rowEl.querySelector('[data-offer-location-error]'),input=rowEl.querySelector('[data-offer-location-qty]');
      const state=input&&qtyCore?qtyCore.parseWholeQuantity(input.value):null;
      if(a)a.textContent=fmt(avail);if(r)r.textContent=fmt(remaining);if(input)input.classList.toggle('input-error',Boolean(state?.kind==='invalid'||state?.kind==='zero'||qty>avail));rowEl.classList.toggle('selected',qty>0);
      if(err){if(state?.kind==='invalid'){err.hidden=false;err.textContent='Quantity must be a positive whole number.';}else if(state?.kind==='zero'){err.hidden=false;err.textContent='Quantity must be greater than zero.';}else{err.hidden=qty<=avail;err.textContent=qty>avail?`Exceeds draft-available stock by ${fmt(qty-avail)}.`:'';}}
    });
    g.querySelectorAll('.transfer-threecol-batch-location').forEach(section=>{
      const key=String(section.dataset.inventoryId);const rows=(g._stockRows||[]).filter(r=>String(r.inventory_id)===key);const avail=rows.reduce((s,r)=>s+effectiveAvailable(g,r),0);const selected=rows.reduce((s,r)=>s+rowQty(g,r.allocation_id),0);
      section.querySelector('[data-batch-available]')?.replaceChildren(document.createTextNode(fmt(avail)));
      section.querySelector('[data-batch-selected]')?.replaceChildren(document.createTextNode(fmt(selected)));
      section.querySelector('[data-batch-remaining]')?.replaceChildren(document.createTextNode(fmt(avail-selected)));
    });
    renderBatches(g); syncGroupSummary(g); updateLinePhysicalSummary(g.closest('[data-offer-line]'));
  }
  function refreshAllAvailability(){allGroups().forEach(refreshGroupAvailability);}

  async function loadStock(g,item){
    g._item=item; g.dataset.itemId=String(item.id); const card=g.closest('[data-offer-line]');
    const batchHost=g.querySelector('[data-offer-batch-results]');const locationHost=g.querySelector('[data-offer-location-results]');
    if(batchHost)batchHost.innerHTML=window.ApexModuleLoading?.localCard('Batches',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Batches…</span></div>';
    if(locationHost)locationHost.innerHTML='<div class="transfer-selector-empty compact"><strong>Select a Batch.</strong><span>Locations will appear after Batch selection.</span></div>';
    try{
      const url=new URL(cfg.stockLookupUrl,location.origin);url.searchParams.set('request_line_id',card.dataset.requestLineId);url.searchParams.set('item_id',item.id);
      const data=await getJson(url); g._stockRows=(data.results||[]).map(r=>({...r,available_qty:Number(r.available_qty||0)}));g._rowByAllocation=new Map(g._stockRows.map(r=>[String(r.allocation_id),r]));g._loaded=true;
      renderBatches(g);renderLocations(g);refreshAllAvailability();
    }catch(e){g._stockRows=[];g._rowByAllocation=new Map();if(batchHost)batchHost.innerHTML=`<div class="transfer-selector-empty compact"><strong>Unable to load Batches.</strong><span>${esc(e.message)}</span></div>`;showError(e.message);}
  }

  function clearReplacementItem(g){
    if(!g||g.dataset.kind!=='replacement')return;
    g._item=null;delete g.dataset.itemId;g._stockRows=[];g._rowByAllocation=new Map();g._selectedBatches.clear();g._quantities.clear();g.dataset.completed='0';
    const search=g.querySelector('[data-offer-item-search]');if(search)search.value='';
    const host=g.querySelector('[data-offer-item-results]');if(host)host.replaceChildren();
    const batch=g.querySelector('[data-offer-batch-results]');if(batch)batch.innerHTML='<div class="transfer-selector-empty compact"><strong>Select an Item first.</strong><span>FEFO usable stock will appear here.</span></div>';
    const locations=g.querySelector('[data-offer-location-results]');if(locations)locations.innerHTML='<div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and quantities will appear here.</span></div>';
    const name=g.querySelector('[data-offer-summary-name]');if(name)name.textContent='No Item Selected';
    const selected=g.querySelector('[data-offer-selected-item]');if(selected){selected.hidden=true;selected.replaceChildren();}
    syncGroupSummary(g);refreshAllAvailability();
  }

  function selectorItemColumn(g,item,locked){
    if(locked){
      const note=isPrivate?'Requested Private / Cash Item.':'Item is locked to the original PO Line.';
      return `<div class="delivery-offer-locked-item"><span>REQUESTED ITEM</span><strong>${esc(item.item_name)}</strong><small>${esc(item.item_code)}${item.nupco_code?` · NUPCO ${esc(item.nupco_code)}`:''}</small><em>${esc(note)}</em></div>${replacementEnabled?'<button type="button" class="btn btn-ghost btn-small" data-offer-switch-to-replacement>Choose Replacement Instead</button>':''}`;
    }
    const quick='<button type="button" class="btn btn-ghost btn-small" data-offer-use-original>Use Original Item</button>';
    if(qtyCore?.renderItemPicker){
      return qtyCore.renderItemPicker({
        itemTypes:cfg.itemTypes||[],
        supplierPlaceholder:'All Suppliers / Search Supplier',
        searchPlaceholder:'Search Item or Code',
        contextActionHtml:quick,
        attrs:{
          supplier:'data-offer-item-supplier', supplierResults:'data-offer-supplier-results',
          itemType:'data-offer-item-type', search:'data-offer-item-search', status:'data-offer-search-status',
          results:'data-offer-item-results', clear:'data-offer-item-clear', prev:'data-offer-item-prev',
          next:'data-offer-item-next', pageLabel:'data-offer-item-page-label', pager:'data-offer-item-pager',
          selected:'data-offer-selected-item',
        },
      });
    }
    return `${quick}<div class="search-field transfer-item-search-field"><input type="search" data-offer-item-search autocomplete="off" placeholder="Search Item or Code"></div><div data-offer-item-results></div>`;
  }

  function buildGroup(card,kind,{item=null,complete=false}={}){
    const original=originalItem(card);const isOriginal=kind==='original';const chosen=item||(isOriginal?original:null);const group=document.createElement('section');group.className='delivery-offer-selector-group';group.dataset.offerFulfillmentGroup='1';group.dataset.kind=kind;group.dataset.completed=complete?'1':'0';
    group._stockRows=[];group._rowByAllocation=new Map();group._selectedBatches=new Set();group._quantities=new Map();group._item=chosen;group._supplierId=String(chosen?.supplier_id||'');group._supplierName=String(chosen?.supplier_name||'');group._pickerPage=1;
    if(chosen)group.dataset.itemId=String(chosen.id);
    const replacementNo=activeGroups(card).filter(g=>g.dataset.kind==='replacement').length+1;
    group.innerHTML=`<div class="delivery-offer-selector-head"><div><span>${isOriginal?'ORIGINAL FULFILLMENT':`REPLACEMENT ${replacementNo}`}</span><strong>${isOriginal?esc(original.item_name):'Select Replacement Stock'}</strong></div>${!isOriginal?'<button type="button" class="btn btn-ghost btn-small" data-offer-remove-group>Remove</button>':''}</div><div class="delivery-offer-completed-summary" data-offer-completed-summary hidden></div><div class="transfer-three-column-selector delivery-offer-three-card-selector" data-offer-selector-body><section class="transfer-stock-column transfer-stock-column-items"><div class="transfer-column-head"><div><span class="transfer-column-number">1</span><div><p class="eyebrow">${isOriginal?'Item':'Items'}</p><h3>${isOriginal?'Requested Item':'Transferable Items'}</h3></div></div></div><div class="delivery-offer-item-column-body">${selectorItemColumn(group,chosen||original,isOriginal)}</div></section><section class="transfer-stock-column transfer-stock-column-batches"><div class="transfer-column-head"><div><span class="transfer-column-number">2</span><div><p class="eyebrow">Available Batches</p><small>FEFO Preferred</small><h3>Select Batch(es)</h3></div></div><span class="transfer-column-count" data-offer-selected-batch-count>0 selected</span></div><div class="transfer-column-scroll transfer-batch-grid transfer-batch-multiselect-grid" data-offer-batch-results><div class="transfer-selector-empty compact"><strong>${isOriginal?'Loading usable Batches…':'Select an Item first.'}</strong><span>FEFO usable stock will appear here.</span></div></div></section><section class="transfer-stock-column transfer-stock-column-locations"><div class="transfer-column-head"><div><span class="transfer-column-number">3</span><div><p class="eyebrow">Locations &amp; Quantity</p><h3>Selected Batches / Locations</h3></div></div></div><div class="transfer-column-scroll transfer-multi-batch-location-groups" data-offer-location-results><div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and quantities will appear here.</span></div></div><div class="transfer-item-summary-card delivery-offer-live-summary"><div class="transfer-item-summary-title"><span>LIVE SUMMARY</span><strong data-offer-summary-name>${esc(chosen?.item_name||'No Item Selected')}</strong></div><div class="transfer-item-summary-metrics">${[0,1,2,3].map(()=>'<div data-offer-summary-metric><span>—</span><strong data-offer-summary-value>0</strong></div>').join('')}</div>${!isOriginal?'<button type="button" class="btn btn-primary delivery-offer-complete-replacement" data-offer-complete-replacement>Complete Replacement</button>':''}</div></section></div>`;
    card.querySelector('[data-offer-fulfillment-list]').append(group);
    wireGroup(group);
    syncGroupSummary(group);
    if(isOriginal&&chosen)loadStock(group,chosen);
    return group;
  }

  async function searchItems(g,requestedPage=1,submit=false){
    const card=g.closest('[data-offer-line]'),input=g.querySelector('[data-offer-item-search]'),host=g.querySelector('[data-offer-item-results]'),status=g.querySelector('[data-offer-search-status]');
    if(!host)return;
    const ticket=g._pickerTicket=(g._pickerTicket||0)+1;
    if(submit)g._appliedCriteria={q:String(input?.value||'').trim(),itemTypeId:String(g.querySelector('[data-offer-item-type]')?.value||''),supplierId:String(g._supplierId||'')};
    const {q,itemTypeId,supplierId}=g._appliedCriteria||{q:'',itemTypeId:0,supplierId:0};
    const prev=g.querySelector('[data-offer-item-prev]'),next=g.querySelector('[data-offer-item-next]'),pageLabel=g.querySelector('[data-offer-item-page-label]'),pager=g.querySelector('[data-offer-item-pager]');
    const page=Math.max(1,Number(requestedPage||g._pickerPage||1));
    
    const hasCriteria=qtyCore?.hasCommittedItemCriteria?qtyCore.hasCommittedItemCriteria({q,supplierId,itemTypeId}):Boolean(q||supplierId>0||itemTypeId>0);
    if(!hasCriteria){g._pickerPage=1;if(qtyCore?.setInitialItemSearchState)qtyCore.setInitialItemSearchState({results:host,status,pager,prev,next,pageLabel});else{host.hidden=false;host.innerHTML='<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>Search transferable inventory</strong><span>Use Supplier, Item Type or Item Search to find eligible stock.</span></div>';if(status)status.textContent='Search by Supplier, Item Type or Item to view eligible stock.';if(pager)pager.hidden=true;}return;}
    if(status)status.textContent='Loading Items…';host.hidden=false;host.innerHTML=window.ApexModuleLoading?.localCard('Items',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Items…</span></div>';if(prev)prev.disabled=true;if(next)next.disabled=true;if(pager)pager.hidden=true;
    try{
      const url=new URL(cfg.itemLookupUrl,document.baseURI);url.searchParams.set('q',q);url.searchParams.set('page',String(page));url.searchParams.set('request_line_id',card.dataset.requestLineId);
      if(supplierId>0)url.searchParams.set('supplier_id',String(supplierId));
      if(itemTypeId>0)url.searchParams.set('item_type_id',String(itemTypeId));
      const data=await getJson(url);if(ticket!==g._pickerTicket)return;g._pickerPage=Math.max(1,Number(data.page||page));host.replaceChildren();host.hidden=false;if(pager)pager.hidden=Number(data.total||0)<=Number(data.per_page||10);
      (data.results||[]).forEach(item=>{const b=document.createElement('button');b.type='button';b.className='transfer-threecol-item apex-item-result';b.innerHTML=qtyCore?.itemResultHtml?qtyCore.itemResultHtml(item,{actionLabel:'+'}):`<span class="transfer-threecol-item-copy"><strong>${esc(item.item_name)} · <span class="mono">${esc(item.item_code||'')}</span></strong></span><span class="transfer-plus-action">+</span>`;b.addEventListener('click',()=>selectItem(g,item));host.append(b);});
      if(!host.children.length)host.innerHTML='<div class="transfer-selector-empty compact"><strong>No eligible items found.</strong><span>Try changing Supplier, Item Type or search.</span></div>';
      if(qtyCore?.applyPagination)qtyCore.applyPagination(data,{status,prev,next,pageLabel,pager,onPage:target=>searchItems(g,target),noun:'Items',emptyText:'No eligible items found.'});
    }catch(e){if(ticket!==g._pickerTicket)return;host.hidden=false;host.innerHTML=`<div class="transfer-selector-empty compact"><strong>Item search failed.</strong><span>${esc(e.message)}</span></div>`;if(status)status.textContent='Item search failed.';if(prev)prev.disabled=true;if(next)next.disabled=true;}
  }

  function selectItem(g,item){
    const card=g.closest('[data-offer-line]'),original=originalItem(card);if(Number(item.id)===original.id){showError('Use Original PO Item for normal fulfillment.');return;}if(activeGroups(card).some(o=>o!==g&&o.dataset.kind==='replacement'&&Number(o.dataset.itemId||0)===Number(item.id))){showError('This Replacement Item is already used on this PO Line.');return;}
    g._item=item;g.dataset.itemId=String(item.id);g._selectedBatches.clear();g._quantities.clear();
    const name=g.querySelector('[data-offer-summary-name]');if(name)name.textContent=item.item_name;
    const selected=g.querySelector('[data-offer-selected-item]');if(selected){selected.innerHTML=qtyCore?.compactItemSummaryHtml?qtyCore.compactItemSummaryHtml(item,{prefix:'Selected Item'}):`<strong>${esc(item.item_code||'')} — ${esc(item.item_name||'')}</strong>`;selected.hidden=false;}
    const host=g.querySelector('[data-offer-item-results]');if(host){host.hidden=true;host.replaceChildren();}
    showError('');loadStock(g,item);
  }

  async function switchToOriginal(card){
    const existing=activeGroups(card);const hasDraft=existing.some(g=>groupQty(g)>0||Number(g.dataset.itemId||0)>0);
    if(hasDraft&&existing.some(g=>g.dataset.kind==='replacement'&&groupQty(g)>0)){
      if(typeof window.erpConfirm!=='function'){showError('Confirmation dialog is unavailable.');return;}
      const ok=await window.erpConfirm({title:'CHANGE FULFILLMENT METHOD?',message:'Current Replacement stock selections will be cleared.',detail:'The Original PO Item will be used instead.',confirmText:'Use Original Item',cancelText:'Keep Replacement'});if(!ok)return;
    }
    card.querySelector('[data-offer-fulfillment-list]').replaceChildren();buildGroup(card,'original');card.querySelector('[data-offer-replacement-toolbar]').hidden=true;markLineDirty(card);
  }
  async function switchToReplacement(card){
    const originalGroup=activeGroups(card).find(g=>g.dataset.kind==='original');if(originalGroup&&groupQty(originalGroup)>0){if(typeof window.erpConfirm!=='function'){showError('Confirmation dialog is unavailable.');return;}const ok=await window.erpConfirm({title:'CHANGE FULFILLMENT METHOD?',message:'Current Original Item stock selection will be cleared.',detail:'Replacement stock will be selected instead.',confirmText:'Use Replacement',cancelText:'Keep Original Item'});if(!ok)return;}
    card.querySelector('[data-offer-fulfillment-list]').replaceChildren();buildGroup(card,'replacement');card.querySelector('[data-offer-replacement-toolbar]').hidden=true;markLineDirty(card);
  }

  function wireGroup(g){
    const card=g.closest('[data-offer-line]');
    const input=g.querySelector('[data-offer-item-search]');
    input?.addEventListener('input',()=>{const status=g.querySelector('[data-offer-search-status]');if(status)status.textContent='Use Search to apply item filters.';});
    input?.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();g._pickerPage=1;searchItems(g,1,true);}else if(e.key==='Escape'){const host=g.querySelector('[data-offer-item-results]');if(host)host.hidden=true;}});
    g.querySelector('.apex-item-picker-search-submit')?.addEventListener('click',()=>{g._pickerPage=1;searchItems(g,1,true);});
    ApexEnter.bind(g.querySelector('[data-offer-item-type]'),()=>{g._pickerPage=1;searchItems(g,1,true);});
    if(g.dataset.kind==='replacement'){
      const supplierInput=g.querySelector('[data-offer-item-supplier]'),supplierResults=g.querySelector('[data-offer-supplier-results]');
      if(qtyCore?.bindCommittedSupplierSelector){
        g._supplierSelector=qtyCore.bindCommittedSupplierSelector({
          input:supplierInput, results:supplierResults, url:cfg.supplierLookupUrl,
          onSelect:selected=>{g._supplierId=String(selected.id);g._supplierName=selected.name;showError('');},
          onClear:(_previous,meta)=>{g._supplierId=0;g._supplierName='';},
        });
      }
      g.querySelector('[data-offer-item-clear]')?.addEventListener('click',()=>{
        g._supplierId=0;g._supplierName='';g._supplierSelector?.clear?.({notify:false});
        const type=g.querySelector('[data-offer-item-type]');if(type)type.value='';
        const search=g.querySelector('[data-offer-item-search]');if(search)search.value='';
        g._pickerPage=1;searchItems(g,1,true);
      });
      g.querySelector('[data-offer-item-prev]')?.addEventListener('click',()=>{if(Number(g._pickerPage||1)>1)searchItems(g,Number(g._pickerPage)-1);});
      g.querySelector('[data-offer-item-next]')?.addEventListener('click',()=>searchItems(g,Number(g._pickerPage||1)+1));
      const host=g.querySelector('[data-offer-item-results]'),status=g.querySelector('[data-offer-search-status]'),pager=g.querySelector('[data-offer-item-pager]'),prev=g.querySelector('[data-offer-item-prev]'),next=g.querySelector('[data-offer-item-next]'),pageLabel=g.querySelector('[data-offer-item-page-label]');
      if(qtyCore?.setInitialItemSearchState)qtyCore.setInitialItemSearchState({results:host,status,pager,prev,next,pageLabel});
    }
    g.querySelector('[data-offer-use-original]')?.addEventListener('click',()=>switchToOriginal(card));
    g.querySelector('[data-offer-switch-to-replacement]')?.addEventListener('click',()=>switchToReplacement(card));
    g.querySelector('[data-offer-remove-group]')?.addEventListener('click',async()=>{if(groupQty(g)>0&&typeof window.erpConfirm==='function'){const ok=await window.erpConfirm({title:'REMOVE REPLACEMENT?',message:'This Replacement stock selection will be removed.',confirmText:'Remove',cancelText:'Keep'});if(!ok)return;}g.remove();refreshAllAvailability();card.querySelector('[data-offer-replacement-toolbar]').hidden=!activeGroups(card).every(x=>x.dataset.completed==='1');markLineDirty(card);});
    g.querySelector('[data-offer-complete-replacement]')?.addEventListener('click',()=>completeReplacement(g));
  }

  function validateGroup(g,{forComplete=false}={}){
    const card=g.closest('[data-offer-line]');const itemId=Number(g.dataset.itemId||0);if(!itemId)throw new Error('Select a Replacement Item first.');
    const quantityMessage=qtyCore?.requiredQuantityMessage(g.querySelectorAll('[data-offer-location-qty]'))||'';if(quantityMessage)throw new Error(quantityMessage);
    const qty=groupQty(g);if(!whole(qty))throw new Error('Quantity must be a positive whole number.');
    for(const [aid,q] of g._quantities.entries()){const row=g._rowByAllocation.get(String(aid));if(!row)throw new Error('One selected stock source is no longer loaded.');const max=effectiveAvailable(g,row);if(Number(q)>max)throw new Error(`Selected Quantity exceeds draft-available stock for ${row.location||'a Location'}.`);}
    if(g.dataset.kind==='original'){
      const max=maxBusinessQty(card);if(qty>max)throw new Error(`Original Item fulfillment cannot exceed ${fmt(max)} pcs for this request Line.`);
      if(!isOriginalOnly&&!isPrivate){const business=Number(businessInput(card)?.value||0);if(!whole(business)||business>max)throw new Error(`PO Quantity to Satisfy must be a whole number from 1 to ${fmt(max)}.`);if(qty!==business)throw new Error(`Original Item stock selection must equal PO Quantity to Satisfy ${fmt(business)}.`);}
    }
    if(forComplete&&g.dataset.kind==='replacement'&&qty<=0)throw new Error('Replacement requires a physical stock quantity.');
    return qty;
  }
  function completedSummaryHtml(g){
    const item=g._item;const qty=groupQty(g);const selectedRows=[...(g._quantities||new Map()).entries()].filter(([,q])=>Number(q)>0).map(([aid,q])=>({row:g._rowByAllocation.get(String(aid)),q:Number(q)}));
    return `<div class="delivery-offer-completed-copy"><span>✓ ${g.dataset.kind==='replacement'?'REPLACEMENT':'ORIGINAL FULFILLMENT'}</span><strong>${esc(item?.item_name||'Item')}</strong><small>Physical Quantity ${fmt(qty)} pcs</small></div><div class="delivery-offer-completed-batches">${selectedRows.map(({row,q})=>`<span><b class="mono">${esc(row?.batch||'—')}</b> · ${esc(row?.location||'—')} · ${fmt(q)} pcs</span>`).join('')}</div><div class="button-row"><button type="button" class="btn btn-ghost btn-small" data-edit-completed>Edit</button>${g.dataset.kind==='replacement'?'<button type="button" class="btn btn-ghost btn-small" data-remove-completed>Remove</button>':''}</div>`;
  }
  function collapseGroup(g){
    g.dataset.completed='1';const body=g.querySelector('[data-offer-selector-body]'),sum=g.querySelector('[data-offer-completed-summary]');if(body)body.hidden=true;if(sum){sum.hidden=false;sum.innerHTML=completedSummaryHtml(g);sum.querySelector('[data-edit-completed]')?.addEventListener('click',()=>editCompletedGroup(g));sum.querySelector('[data-remove-completed]')?.addEventListener('click',()=>g.querySelector('[data-offer-remove-group]')?.click());}
  }
  function editCompletedGroup(g){
    const card=g.closest('[data-offer-line]');if(activeGroups(card).some(x=>x!==g&&x.dataset.completed!=='1')){showError('Complete or remove the currently open Replacement before editing another one.');return;}g.dataset.completed='0';g.querySelector('[data-offer-selector-body]').hidden=false;g.querySelector('[data-offer-completed-summary]').hidden=true;card.querySelector('[data-offer-replacement-toolbar]').hidden=true;markLineDirty(card);refreshAllAvailability();
  }
  function completeReplacement(g){
    try{validateGroup(g,{forComplete:true});showError('');collapseGroup(g);const card=g.closest('[data-offer-line]');card.querySelector('[data-offer-replacement-toolbar]').hidden=false;markLineDirty(card);refreshAllAvailability();}catch(e){showError(e.message);}
  }
  function addAnotherReplacement(card){
    if(activeGroups(card).some(g=>g.dataset.completed!=='1')){showError('Complete the open Replacement before adding another one.');return;}card.querySelector('[data-offer-replacement-toolbar]').hidden=true;buildGroup(card,'replacement');markLineDirty(card);}

  function markLineDirty(card){if(card.dataset.completed==='1'){card.dataset.completed='0';card.querySelector('[data-offer-line-summary]').hidden=true;lineState(card,'Active','active');syncSendState();}}
  function setUnavailable(card,on){card.classList.toggle('is-unavailable',on);card.querySelector('[data-offer-unable-panel]').hidden=!on;card.querySelector('[data-offer-proposal-content]').hidden=on;markLineDirty(card);refreshAllAvailability();}

  function ensureLineInitialized(card){
    if(!card||card.dataset.initialized==='1')return;card.dataset.initialized='1';
    if(isPrivate||isOriginalOnly)buildGroup(card,'original');else buildGroup(card,'replacement');
  }
  function lineSummary(card){
    if(card.querySelector('[data-offer-unavailable]')?.checked)return `<div><span>✓ LINE COMPLETE</span><strong>${esc(originalItem(card).item_name)}</strong><small>Unable to Supply</small></div><button type="button" class="btn btn-ghost btn-small" data-edit-line>Edit</button>`;
    const gs=activeGroups(card),business=isPrivate?gs.reduce((sum,g)=>sum+groupQty(g),0):(isOriginalOnly?groupQty(gs[0]):Number(businessInput(card)?.value||0));const original=originalItem(card);const replacement=gs.some(g=>Number(g.dataset.itemId||0)!==original.id);
    return `<div><span>✓ LINE COMPLETE</span><strong>${esc(original.item_name)}</strong><small>${isPrivate?'Requested Quantity Fulfilled':'PO Quantity Covered'} ${fmt(business)} · ${replacement?'Replacement':'Original Item'}</small>${replacement?`<em>${gs.map(g=>`${esc(g._item?.item_name||'Item')} ${fmt(groupQty(g))}`).join(' · ')}</em>`:''}</div><button type="button" class="btn btn-ghost btn-small" data-edit-line>Edit</button>`;
  }
  function validateLine(card){
    if(card.querySelector('[data-offer-unavailable]')?.checked){const r=card.querySelector('[data-offer-unable-remark]')?.value.trim()||'';if(!r)throw new Error('Unable to Supply Remark is required.');return;}
    const gs=activeGroups(card);if(!gs.length)throw new Error('Select stock for this Line.');
    const open=gs.find(g=>g.dataset.kind==='replacement'&&g.dataset.completed!=='1');if(open){if(groupQty(open)>0){validateGroup(open,{forComplete:true});collapseGroup(open);}else throw new Error('Complete or remove the open Replacement Item.');}
    gs.forEach(g=>validateGroup(g));
    const original=originalItem(card);const hasOriginal=gs.some(g=>Number(g.dataset.itemId||0)===original.id);if(hasOriginal&&gs.length!==1)throw new Error(isPrivate?'Requested Item cannot be mixed with Replacement Items on the same Private / Cash line.':'Original Item cannot be mixed with Replacement Items on the same PO Line.');
    const max=maxBusinessQty(card);
    let business=isPrivate?gs.reduce((sum,g)=>sum+groupQty(g),0):(isOriginalOnly?groupQty(gs[0]):Number(businessInput(card)?.value||0));
    if(!whole(business)||business>max)throw new Error(`${isPrivate?'Requested Quantity Fulfilled':'PO Quantity Covered'} must be from 1 to ${fmt(max)}.`);
    if((isOriginalOnly||isPrivate)&&businessInput(card))businessInput(card).value=String(business);
  }
  function completeLine(card){
    try{validateLine(card);showError('');card.dataset.completed='1';const sum=card.querySelector('[data-offer-line-summary]');sum.innerHTML=lineSummary(card);sum.hidden=false;sum.querySelector('[data-edit-line]')?.addEventListener('click',()=>{card.dataset.completed='0';sum.hidden=true;setActiveLine(Number(card.dataset.lineIndex));syncSendState();});lineState(card,'Complete','complete');syncSendState();const next=nextIncomplete(Number(card.dataset.lineIndex));if(next>=0)setActiveLine(next);else{card.querySelector('[data-offer-line-body]').hidden=true;showError('');}}
    catch(e){showError(e.message);}
  }

  function selectedAllocations(g){
    const allocations=[];for(const [aid,qty] of g._quantities.entries()){if(Number(qty)>0)allocations.push({allocation_id:Number(aid),quantity:Number(qty)});}return allocations;
  }
  function payload(){
    const replyRemark=warehouseReplyRemarks?.value.trim()||'';if(replyRemark.length>4000)throw new Error('Warehouse Reply Remarks must be 4,000 characters or fewer.');const result={lines:[],warehouse_reply_remarks:replyRemark||null};
    for(const card of lines){validateLine(card);const lineId=Number(card.dataset.requestLineId);if(card.querySelector('[data-offer-unavailable]')?.checked){result.lines.push({request_line_id:lineId,disposition:'UNABLE_TO_SUPPLY',unable_remark:card.querySelector('[data-offer-unable-remark]').value.trim()});continue;}const gs=activeGroups(card);const business=isPrivate?gs.reduce((sum,g)=>sum+groupQty(g),0):(isOriginalOnly?groupQty(gs[0]):Number(businessInput(card).value));const fulfillments=gs.map(g=>({item_id:Number(g.dataset.itemId),physical_qty:groupQty(g),allocations:selectedAllocations(g)}));result.lines.push({request_line_id:lineId,disposition:'STOCK_PROPOSED',original_qty_consumed:business,fulfillments});}
    return result;
  }

  lines.forEach((card,i)=>{
    card.querySelector('[data-offer-unavailable]')?.addEventListener('change',e=>setUnavailable(card,e.currentTarget.checked));
    card.querySelector('[data-offer-save-line]')?.addEventListener('click',()=>completeLine(card));
    card.querySelector('[data-offer-prev-line]')?.addEventListener('click',()=>setActiveLine(Math.max(0,i-1)));
    card.querySelector('[data-offer-add-replacement]')?.addEventListener('click',()=>addAnotherReplacement(card));
    businessInput(card)?.addEventListener('input',()=>{markLineDirty(card);activeGroups(card).forEach(syncGroupSummary);});
  });
  setActiveLine(0);syncSendState();

  sendButton?.addEventListener('click',async()=>{
    showError('');let data;try{data=payload();}catch(e){showError(e.message);return;}sendButton.disabled=true;sendButton.textContent='Sending…';
    try{const r=await fetch(cfg.sendUrl,{method:'POST',headers:jsonHeaders,credentials:'same-origin',body:JSON.stringify(data)});const b=await r.json().catch(()=>({}));if(!r.ok||b.ok===false)throw new Error(b.error||'Unable to send Warehouse response.');window.erpPhase4?.toast?.(b.message||'Warehouse response sent.');location.href=cfg.detailsUrl;}catch(e){showError(e.message);sendButton.disabled=false;sendButton.textContent='Send to Requester';}
  });
})();
