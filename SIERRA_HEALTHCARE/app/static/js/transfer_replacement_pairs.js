(()=>{
  'use strict';
  const form=document.getElementById('transferOutForm');
  const panel=document.getElementById('transferReplacementPairStep');
  if(!form||!panel||panel.dataset.pairSearchBound==='true')return;
  panel.dataset.pairSearchBound='true';

  const details=document.getElementById('transferWorkflowStep1');
  const detailsContinue=document.getElementById('transferDetailsContinue');
  const groupList=document.getElementById('transferReplacementPairList');
  const addGroupButton=document.getElementById('transferAddReplacementPair');
  const backButton=document.getElementById('transferReplacementPairBack');
  const confirmButton=document.getElementById('transferReplacementPairConfirm');
  const message=document.getElementById('transferReplacementPairMessage');
  const pairPayload=document.getElementById('transferReplacementPairPayload');
  const legacyOriginalPayload=document.getElementById('transferReplacementOriginalPayload');
  const serialized=document.getElementById('transferSerializedLines');
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const originalUrl=form.dataset.originalPoLookupUrl||'';
  const replacementUrl=form.dataset.replacementItemLookupUrl||form.dataset.itemLookupUrl||'';
  const supplierUrl=form.dataset.replacementSupplierLookupUrl||form.dataset.supplierLookupUrl||'';
  const originalSupplierUrl=(()=>{if(!supplierUrl)return '';const url=new URL(supplierUrl,document.baseURI);url.searchParams.set('scope','reference');return url.toString();})();
  const stockUrl=form.dataset.replacementPairStockUrl||'';
  const groups=[];
  const qtyCore=window.ApexReplacementSelectorCore;
  const itemTypes=(()=>{try{return JSON.parse(document.getElementById('apexItemTypeOptions')?.textContent||'[]');}catch(_error){return [];}})();
  let groupSeq=0,childSeq=0;

  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt=n=>Number(n||0).toLocaleString('en-US');
  const locationDisplay=row=>{const explicit=String(row?.location||row?.location_label||'').trim();if(explicit)return explicit;return [row?.warehouse_code||row?.main_location,row?.rack,row?.level].map(v=>String(v||'').trim()).filter(Boolean).join(' - ')||'—';};
  const int=v=>/^\d+$/.test(String(v??'').trim())?Number(v):0;
  const isReplacement=()=>form.querySelector('[name="replacement_mode"]:checked')?.value==='replacement'&&form.querySelector('[name="destination_type"]')?.value!=='Expired or Damaged';
  const showMessage=(text='',error=true)=>{if(!message)return;message.hidden=!text;message.textContent=text;message.classList.toggle('error',!!error);};
  const fetchJson=async url=>{const r=await fetch(url,{headers:{Accept:'application/json'},credentials:'same-origin'});const d=await r.json().catch(()=>({}));if(!r.ok||d.ok===false)throw new Error(d.message||d.error||`Request failed (HTTP ${r.status}).`);return d;};
  const itemLabel=(item,fallback)=>item?.item_name?`${item.item_name}${item.item_code?` · ${item.item_code}`:''}`:fallback;
  const allOriginalIds=()=>groups.map(g=>Number(g.original_item_id||0)).filter(Boolean);
  const allChildren=()=>groups.flatMap(g=>g.replacements.filter(c=>!c.removed));
  const childNode=(group,child)=>groupList.querySelector(`[data-group-id="${group.uid}"] [data-child-id="${child.uid}"]`);
  const childSelectedTotal=child=>Array.from(child.allocations.values()).reduce((sum,q)=>sum+Number(q||0),0);
  const reservedElsewhere=(allocationId,exceptChild)=>allChildren().reduce((sum,c)=>sum+(c===exceptChild?0:Number(c.allocations.get(String(allocationId))||0)),0);
  const effectiveAvailable=(child,row)=>Math.max(0,Number(row.available_qty||0)-reservedElsewhere(row.allocation_id,child));
  const aggregateBatches=rows=>{const map=new Map();for(const row of rows||[]){const key=String(row.inventory_id);let b=map.get(key);if(!b){b={inventory_id:Number(row.inventory_id),batch:row.batch,flavour:row.flavour,item_code:row.item_code,expiry:row.exp_date,mfg_date:row.mfg_date,rows:[]};map.set(key,b);}b.rows.push(row);}return [...map.values()];};
  const childBatchCount=child=>new Set([...child.allocations.entries()].filter(([,q])=>Number(q)>0).map(([aid])=>String(child.rowByAllocation.get(String(aid))?.inventory_id||''))).size;
  const childAvailable=child=>(child.stockRows||[]).reduce((sum,row)=>sum+effectiveAvailable(child,row),0);
  const childValid=(group,child)=>group.original_item_id>0&&child.replacement_item_id>0&&group.original_item_id!==child.replacement_item_id&&childSelectedTotal(child)>0&&child.completed===true;
  const groupValid=group=>group.original_item_id>0&&int(group.original_business_qty)>0&&group.replacements.length>0&&group.replacements.every(child=>childValid(group,child));
  const refreshConfirm=()=>{if(confirmButton)confirmButton.disabled=!(groups.length&&groups.every(groupValid));};

  function refreshLocationAvailability(group,child){
    const node=childNode(group,child);if(!node)return;
    node.querySelectorAll('[data-replacement-location-row]').forEach(rowEl=>{
      const aid=String(rowEl.dataset.allocationId),source=child.rowByAllocation.get(aid);if(!source)return;
      const max=effectiveAvailable(child,source),qty=Number(child.allocations.get(aid)||0),input=rowEl.querySelector('[data-location-qty]'),err=rowEl.querySelector('[data-location-error]');
      rowEl.querySelector('[data-effective-available]')?.replaceChildren(document.createTextNode(fmt(max)));
      rowEl.querySelector('[data-location-remaining]')?.replaceChildren(document.createTextNode(fmt(max-qty)));
      rowEl.classList.toggle('selected',qty>0);
      const invalid=input&&qtyCore?.parseWholeQuantity(input.value).kind==='invalid';
      const zero=input&&qtyCore?.parseWholeQuantity(input.value).kind==='zero';
      input?.classList.toggle('input-error',Boolean(invalid||zero||qty>max));
      if(err){
        if(invalid){err.hidden=false;err.textContent='Quantity must be a positive whole number.';}
        else if(zero){err.hidden=false;err.textContent='Quantity must be greater than zero.';}
        else if(qty>max){err.hidden=false;err.textContent=`Exceeds draft-available stock by ${fmt(qty-max)}.`;}
        else{err.hidden=true;err.textContent='';}
      }
    });
    node.querySelectorAll('.transfer-threecol-batch-location').forEach(section=>{
      const key=String(section.dataset.inventoryId||'');const rows=(child.stockRows||[]).filter(row=>String(row.inventory_id)===key);
      const available=rows.reduce((sum,row)=>sum+effectiveAvailable(child,row),0),selected=rows.reduce((sum,row)=>sum+Number(child.allocations.get(String(row.allocation_id))||0),0);
      section.querySelector('[data-batch-available]')?.replaceChildren(document.createTextNode(fmt(available)));
      section.querySelector('[data-batch-selected]')?.replaceChildren(document.createTextNode(fmt(selected)));
      section.querySelector('[data-batch-remaining]')?.replaceChildren(document.createTextNode(fmt(available-selected)));
    });
    renderBatches(group,child);syncSummary(group,child);
  }

  function refreshDraftAvailability(){
    for(const group of groups){for(const child of group.replacements){if(child.removed)continue;refreshLocationAvailability(group,child);}}
  }

  function refreshAllAvailability(){
    for(const group of groups){for(const child of group.replacements){if(child.removed)continue;renderBatches(group,child);renderLocations(group,child);syncSummary(group,child);}}
  }

  function syncSummary(group,child){
    const node=childNode(group,child);if(!node)return;
    const vals=[...node.querySelectorAll('[data-replacement-summary-value]')];
    const available=childAvailable(child),selected=childSelectedTotal(child),remaining=Math.max(0,available-selected),batches=childBatchCount(child);
    [available,selected,remaining,batches].forEach((v,i)=>{if(vals[i])vals[i].textContent=fmt(v);});
  }

  function renderBatches(group,child){
    const node=childNode(group,child);const host=node?.querySelector('[data-replacement-batch-results]');if(!host)return;
    host.replaceChildren();const batches=aggregateBatches(child.stockRows);
    if(!batches.length){host.innerHTML='<div class="transfer-selector-empty compact"><strong>No usable Batches.</strong><span>Only operationally Available stock appears here.</span></div>';return;}
    for(const [index,batch] of batches.entries()){
      const key=String(batch.inventory_id);const selected=child.selectedBatches.has(key);
      const available=batch.rows.reduce((s,r)=>s+effectiveAvailable(child,r),0);const selectedQty=batch.rows.reduce((s,r)=>s+Number(child.allocations.get(String(r.allocation_id))||0),0);
      if(available<=0&&selectedQty<=0)continue;
      const b=document.createElement('button');b.type='button';b.className=`transfer-threecol-batch${selected?' selected':''}${index===0?' recommended':''}`;
      b.innerHTML=`<span class="transfer-threecol-batch-top"><strong class="mono">${esc((batch.flavour ? [batch.batch, batch.flavour, batch.item_code].join(" · ") : batch.batch)||'—')}</strong><span class="transfer-plus-action">${selected?'✓':'+'}</span></span><span class="transfer-threecol-batch-metrics"><b>Available ${fmt(available)}</b><small>EXP ${esc(batch.expiry||'—')}</small><small>${batch.mfg_date?`MFG ${esc(batch.mfg_date)}`:'FEFO stock'}</small><em>Selected ${fmt(selectedQty)}</em></span>`;
      b.addEventListener('click',()=>{if(selected){child.selectedBatches.delete(key);batch.rows.forEach(r=>child.allocations.delete(String(r.allocation_id)));}else child.selectedBatches.add(key);child.completed=false;renderBatches(group,child);renderLocations(group,child);refreshAllAvailability();refreshConfirm();});
      host.appendChild(b);
    }
    const count=node.querySelector('[data-replacement-selected-batch-count]');if(count)count.textContent=`${child.selectedBatches.size} selected`;
  }

  function renderLocations(group,child){
    const node=childNode(group,child);const host=node?.querySelector('[data-replacement-location-results]');if(!host)return;
    host.replaceChildren();
    if(!child.selectedBatches.size){host.innerHTML='<div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and quantities will appear here.</span></div>';syncSummary(group,child);return;}
    const batches=aggregateBatches(child.stockRows).filter(b=>child.selectedBatches.has(String(b.inventory_id)));
    for(const batch of batches){
      const section=document.createElement('article');section.className='transfer-threecol-batch-location';section.dataset.inventoryId=String(batch.inventory_id);
      const rowsHtml=batch.rows.map(row=>{const key=String(row.allocation_id),qty=Number(child.allocations.get(key)||0),avail=effectiveAvailable(child,row),remain=avail-qty;return `<div class="transfer-threecol-location-row${qty>0?' selected':''}" data-replacement-location-row data-allocation-id="${row.allocation_id}"><div class="transfer-threecol-location-name"><strong>${esc(locationDisplay(row))}</strong><small>Available <b data-effective-available>${fmt(avail)}</b></small></div><label class="transfer-threecol-location-input"><span>Quantity</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-no-wheel="1" data-location-qty value="${qty||''}" placeholder="Enter qty"></label><div class="transfer-threecol-location-remaining"><span>Remaining</span><strong data-location-remaining>${fmt(remain)}</strong></div><small class="quantity-overage-message" data-location-error hidden></small></div>`;}).join('');
      const batchAvailable=batch.rows.reduce((s,r)=>s+effectiveAvailable(child,r),0);const batchSelected=batch.rows.reduce((s,r)=>s+Number(child.allocations.get(String(r.allocation_id))||0),0);
      section.innerHTML=`<div class="transfer-threecol-batch-location-head"><div><span>BATCH</span><strong class="mono">${esc((batch.flavour ? [batch.batch, batch.flavour, batch.item_code].join(" · ") : batch.batch)||'—')}</strong><small>EXP ${esc(batch.expiry||'—')}</small></div><button type="button" class="btn btn-ghost" data-remove-batch>Remove</button></div><div class="transfer-threecol-batch-live"><div><span>Available</span><strong data-batch-available>${fmt(batchAvailable)}</strong></div><div><span>Selected</span><strong data-batch-selected>${fmt(batchSelected)}</strong></div><div><span>Remaining</span><strong data-batch-remaining>${fmt(batchAvailable-batchSelected)}</strong></div><div><span>Locations</span><strong>${batch.rows.length}</strong></div></div><div class="transfer-threecol-location-list">${rowsHtml}</div>`;
      section.querySelector('[data-remove-batch]')?.addEventListener('click',()=>{const key=String(batch.inventory_id);child.selectedBatches.delete(key);batch.rows.forEach(row=>child.allocations.delete(String(row.allocation_id)));child.completed=false;renderBatches(group,child);renderLocations(group,child);refreshAllAvailability();refreshConfirm();});
      section.querySelectorAll('[data-replacement-location-row]').forEach(rowEl=>{
        const aid=String(rowEl.dataset.allocationId),input=rowEl.querySelector('[data-location-qty]');
        qtyCore?.bindStableQuantityInput(input,{onChange:state=>{
          if(state.kind==='valid')child.allocations.set(aid,state.value);else child.allocations.delete(aid);
          child.completed=false;rowEl.classList.toggle('selected',state.kind==='valid');
          refreshDraftAvailability();refreshConfirm();
        }});
        if(!qtyCore){input.addEventListener('input',()=>{const raw=String(input.value||'');const qty=/^\d+$/.test(raw)&&Number(raw)>0?Number(raw):0;if(qty>0)child.allocations.set(aid,qty);else child.allocations.delete(aid);child.completed=false;refreshDraftAvailability();refreshConfirm();});input.addEventListener('wheel',event=>event.currentTarget.blur(),{passive:true});}
      });
      host.appendChild(section);
    }
    syncSummary(group,child);
  }

  async function loadStock(group,child){
    const node=childNode(group,child);if(!node||!child.replacement_item_id)return;
    const loading=node.querySelector('[data-replacement-stock-loading]');if(loading)loading.hidden=false;
    try{const url=new URL(stockUrl,document.baseURI);url.searchParams.set('item_id',child.replacement_item_id);const data=await fetchJson(url);child.stockRows=(data.results||[]).map(r=>({...r,allocation_id:Number(r.allocation_id),inventory_id:Number(r.inventory_id),available_qty:Number(r.available_qty||0)}));child.rowByAllocation=new Map(child.stockRows.map(r=>[String(r.allocation_id),r]));renderBatches(group,child);renderLocations(group,child);syncSummary(group,child);}catch(error){showMessage(error.message);child.stockRows=[];child.rowByAllocation=new Map();renderBatches(group,child);renderLocations(group,child);}finally{if(loading)loading.hidden=true;}
  }

  function originalSelectedHtml(group){
    const item=group.original_item;
    if(!item?.item_name)return '';
    return qtyCore?.compactItemSummaryHtml(item,{prefix:'SELECTED ORIGINAL ITEM'})||`<div class="apex-item-compact-summary"><strong>${esc(item.item_code||'')} — ${esc(item.item_name||'')}</strong><small>${esc(item.supplier_name||'')}</small></div>`;
  }

  function clearOriginalDependent(group,{notify=false}={}){
    const hadDraft=Boolean(group.original_item_id||int(group.original_business_qty)||group.replacements.length);
    group.original_item_id=0;group.original_item=null;group.original_business_qty='';
    group.replacements.splice(0,group.replacements.length);
    const node=groupList.querySelector(`[data-group-id="${group.uid}"]`);if(node){
      const selected=node.querySelector('[data-original-selected]');if(selected)selected.innerHTML=originalSelectedHtml(group);
      const qty=node.querySelector('[data-original-qty]');if(qty)qty.value='';
      const search=node.querySelector('[data-original-search]');if(search)search.value='';
      const results=node.querySelector('[data-original-results]');if(results){results.replaceChildren();results.hidden=true;}
      const children=node.querySelector('[data-replacement-children]');if(children)children.replaceChildren();
      const add=node.querySelector('[data-add-child]');if(add){add.hidden=false;add.textContent='＋ Add Replacement Item';}
    }
    if(notify&&hadDraft)showMessage('Original Supplier changed. Previous Original Item, quantity and Replacement draft were cleared.');
    refreshConfirm();
  }

  function selectOriginal(group,item){
    const id=Number(item.item_id||item.id||0);if(!id)return;
    if(groups.some(other=>other!==group&&Number(other.original_item_id)===id)){showMessage('The same Original Item cannot be added as two separate groups. Add more Replacement Items under its existing group.');return;}
    if(group.replacements.some(child=>Number(child.replacement_item_id)===id)){showMessage('Original Item cannot also be a Replacement Item in the same group.');return;}
    group.original_item_id=id;group.original_item={...item,item_id:id};
    const node=groupList.querySelector(`[data-group-id="${group.uid}"]`);const selected=node.querySelector('[data-original-selected]');if(selected)selected.innerHTML=originalSelectedHtml(group);const selectedRow=node.querySelector('[data-original-selected-row]');if(selectedRow)selectedRow.hidden=false;node.querySelector('[data-original-results]').hidden=true;showMessage('');refreshConfirm();
  }

  function clearReplacementItem(group,child,{keepSupplier=true}={}){
    if(!child)return;
    child.replacement_item_id=0;child.replacement_item=null;child.replacement_physical_qty=0;
    child.allocations.clear();child.selectedBatches.clear();child.stockRows=[];child.rowByAllocation=new Map();child.completed=false;
    if(!keepSupplier){child.supplier_id=0;child.supplier_name='';}
    const node=childNode(group,child);if(!node)return;
    const itemInput=node.querySelector('[data-replacement-search]');if(itemInput)itemInput.value='';
    const itemResults=node.querySelector('[data-replacement-results]');if(itemResults){itemResults.replaceChildren();itemResults.hidden=true;}
    const selected=node.querySelector('[data-replacement-selected-item]');if(selected){selected.hidden=true;selected.replaceChildren();}
    renderBatches(group,child);renderLocations(group,child);syncSummary(group,child);refreshConfirm();
  }

  async function searchItems(group,kind,child=null,page=null,apply=false){
    const groupNode=groupList.querySelector(`[data-group-id="${group.uid}"]`),scope=kind==='original'?groupNode:childNode(group,child);
    if(!scope)return;
    const state=kind==='original'?group:child;
    const search=scope.querySelector(`[data-${kind}-search]`),results=scope.querySelector(`[data-${kind}-results]`);
    const status=scope.querySelector(`[data-${kind}-search-status]`),prev=scope.querySelector(`[data-${kind}-prev]`),next=scope.querySelector(`[data-${kind}-next]`),pageLabel=scope.querySelector(`[data-${kind}-page-label]`),pager=scope.querySelector(`[data-${kind}-pager]`);
    const requestedPage=Math.max(1,Number(page||state?._pickerPage||1));
    const criteria = apply ? {
      q: String(search?.value || '').trim(),
      itemTypeId: scope.querySelector('[data-' + kind + '-item-type]')?.value || '',
      supplierId: kind === 'original' ? group.original_supplier_id : child?.supplier_id,
    } : state._pickerApplied;
    if (!criteria) return;
    const {q, itemTypeId, supplierId} = criteria;
    const turn = state._pickerTurn = (state._pickerTurn || 0) + 1;
    const hasCriteria=qtyCore?.hasCommittedItemCriteria?qtyCore.hasCommittedItemCriteria({q,supplierId,itemTypeId}):Boolean(q||supplierId>0||itemTypeId>0);
    if(!hasCriteria){state._pickerApplied=null;state._pickerPage=1;if(qtyCore?.setInitialItemSearchState)qtyCore.setInitialItemSearchState({results,status,pager,prev,next,pageLabel});else{results.hidden=false;results.innerHTML='<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>Search transferable inventory</strong><span>Use Supplier, Item Type or Item Search to find eligible stock.</span></div>';if(status)status.textContent='Search by Supplier, Item Type or Item to view eligible stock.';if(pager)pager.hidden=true;}return;}
    showMessage('');
    if(status)status.textContent='Loading Items…';
    if(pager)pager.hidden=true;
    results.hidden=false;
    results.innerHTML=window.ApexModuleLoading?.localCard('Items',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Items…</span></div>';
    if(prev)prev.disabled=true;if(next)next.disabled=true;
    try{
      const url=new URL(kind==='original'?originalUrl:replacementUrl,document.baseURI);
      url.searchParams.set('q',q);
      url.searchParams.set('page',String(requestedPage));
      if(kind==='replacement')url.searchParams.set('replacement','1');
      if(supplierId>0)url.searchParams.set('supplier_id',String(supplierId));
      if(itemTypeId>0)url.searchParams.set('item_type_id',String(itemTypeId));
      if(kind==='original')allOriginalIds().filter(id=>id!==Number(group.original_item_id)).forEach(id=>url.searchParams.append('exclude_item_id',id));
      else{
        if(group.original_item_id)url.searchParams.append('exclude_item_id',group.original_item_id);
        group.replacements.filter(other=>other!==child&&other.replacement_item_id).forEach(other=>url.searchParams.append('exclude_item_id',other.replacement_item_id));
      }
      const data=await fetchJson(url);
      if(turn!==state._pickerTurn||!scope.isConnected)return;
      state._pickerApplied=criteria;
      state._pickerPage=Math.max(1,Number(data.page||requestedPage));
      results.replaceChildren();
      for(const item of data.results||[]){
        const b=document.createElement('button');b.type='button';b.className='transfer-threecol-item apex-item-result';
        b.innerHTML=qtyCore?.itemResultHtml(item,{actionLabel:'+'})||`<span class="transfer-threecol-item-copy"><strong>${esc(item.item_name||'')} · <span class="mono">${esc(item.item_code||'')}</span></strong></span><span class="transfer-plus-action">+</span>`;
        b.addEventListener('click',()=>kind==='original'?selectOriginal(group,item):selectReplacement(group,child,item));results.appendChild(b);
      }
      if(!results.children.length)results.innerHTML='<div class="transfer-selector-empty compact"><strong>No eligible items found.</strong><span>Try changing Supplier, Item Type or search.</span></div>';
      if(pager)pager.hidden=Number(data.total||0)<=Number(data.per_page||10);
      if(qtyCore?.applyPagination)qtyCore.applyPagination(data,{status,prev,next,pageLabel,pager,onPage:target=>searchItems(group,kind,child,target),noun:'Items',emptyText:'No eligible items found.'});
      else{
        if(prev)prev.disabled=!data.has_prev;if(next)next.disabled=!data.has_next;
        if(pageLabel)pageLabel.textContent=`Page ${state._pickerPage}`;
        if(status)status.textContent=Number(data.total||0)?`Showing ${data.start}–${data.end} of ${data.total} Items`:'No eligible items found.';
      }
    }catch(error){
      if(turn!==state._pickerTurn||!scope.isConnected)return;
      results.innerHTML=`<div class="transfer-selector-empty compact"><strong>Item search failed.</strong><span>${esc(error.message)}</span></div>`;
      if(status)status.textContent='Item search failed.';
      if(prev)prev.disabled=true;if(next)next.disabled=true;
      showMessage(error.message);
    }
  }

  function bindSearch(group,scope,kind,child=null){
    const state=kind==='original'?group:child;
    const search=scope.querySelector(`[data-${kind}-search]`),results=scope.querySelector(`[data-${kind}-results]`),status=scope.querySelector(`[data-${kind}-search-status]`);
    const runFirst=()=>searchItems(group,kind,child,1,true);
    const draft=()=>{ if(status)status.textContent='Search'; };
    const type=scope.querySelector('[data-' + kind + '-item-type]');
    ApexEnter.bind(search,runFirst);
    ApexEnter.bind(type,runFirst);
    search?.addEventListener('keydown',event=>{if(event.key==='Escape')results.hidden=true;});
    search?.addEventListener('input',draft);
    type?.addEventListener('change',draft);
    const supplierInput=scope.querySelector(`[data-${kind}-supplier]`),supplierResults=scope.querySelector(`[data-${kind}-supplier-results]`),supplierStatus=scope.querySelector(`[data-${kind}-supplier-status]`);
    if(qtyCore?.bindCommittedSupplierSelector&&supplierInput&&supplierResults){
      const selector=qtyCore.bindCommittedSupplierSelector({
        input:supplierInput,
        results:supplierResults,
        status:supplierStatus,
        url:kind==='original'?(originalSupplierUrl||supplierUrl):supplierUrl,
        onSelect:selected=>{if(kind==='original'){group.original_supplier_id=Number(selected.id);group.original_supplier_name=selected.name;}else{child.supplier_id=Number(selected.id);child.supplier_name=selected.name;}showMessage('');draft();search?.focus();},
        onClear:(_previous,meta)=>{if(kind==='original'){group.original_supplier_id=0;group.original_supplier_name='';}else{child.supplier_id=0;child.supplier_name='';}draft();},
      });
      if(kind==='original'){
        group._originalSupplierSelector=selector;
        if(group.original_supplier_id&&group.original_supplier_name)selector?.select({supplier_id:group.original_supplier_id,supplier_name:group.original_supplier_name,supplier_email:'',item_count:0},{notify:false});
      }else{
        child._supplierSelector=selector;
        if(child.supplier_id&&child.supplier_name)selector?.select({supplier_id:child.supplier_id,supplier_name:child.supplier_name,supplier_email:'',item_count:0},{notify:false});
      }
    }
    scope.querySelector(`[data-${kind}-clear]`)?.addEventListener('click',()=>{
      const t=scope.querySelector(`[data-${kind}-item-type]`);if(t)t.value='';if(search)search.value='';
      if(kind==='replacement')child._supplierSelector?.clear({notify:false});else group._originalSupplierSelector?.clear({notify:false});
      if(kind==='original'){group.original_supplier_id=0;group.original_supplier_name='';}else{child.supplier_id=0;child.supplier_name='';}
      runFirst();
    });
    scope.querySelector(`[data-${kind}-prev]`)?.addEventListener('click',()=>{if(Number(state._pickerPage||1)>1)searchItems(group,kind,child,Number(state._pickerPage)-1);});
    scope.querySelector(`[data-${kind}-next]`)?.addEventListener('click',()=>searchItems(group,kind,child,Number(state._pickerPage||1)+1));
    if(!(kind==='replacement'&&child?.completed)){
      const pager=scope.querySelector(`[data-${kind}-pager]`),prev=scope.querySelector(`[data-${kind}-prev]`),next=scope.querySelector(`[data-${kind}-next]`),pageLabel=scope.querySelector(`[data-${kind}-page-label]`);
      if(qtyCore?.setInitialItemSearchState)qtyCore.setInitialItemSearchState({results,status,pager,prev,next,pageLabel});
    }
  }

  function selectReplacement(group,child,item){
    const id=Number(item.item_id||item.id||0);if(!id)return;if(id===Number(group.original_item_id)){showMessage('Replacement Item must be different from the Original Item.');return;}if(group.replacements.some(other=>other!==child&&Number(other.replacement_item_id)===id)){showMessage('The same Replacement Item cannot be added twice under one Original Item. Combine its stock into one Replacement.');return;}
    child.replacement_item_id=id;child.replacement_item={...item,item_id:id};child.allocations.clear();child.selectedBatches.clear();child.stockRows=[];child.rowByAllocation=new Map();child.completed=false;const node=childNode(group,child);node.querySelector('[data-replacement-results]').hidden=true;const context=node.querySelector('[data-replacement-selected-item]');if(context){context.innerHTML=qtyCore?.compactItemSummaryHtml(child.replacement_item,{prefix:'SELECTED ITEM'})||`<strong>${esc(item.item_name||'')}</strong>`;context.hidden=false;}loadStock(group,child);showMessage('');refreshConfirm();
  }

  function completedSummaryHtml(child){
    const selected=[];for(const [aid,qty] of child.allocations.entries()){if(Number(qty)<=0)continue;const row=child.rowByAllocation.get(String(aid));if(!row)continue;selected.push({batch:row.batch,flavour:row.flavour,item_code:row.item_code,location:locationDisplay(row),qty:Number(qty)});}
    return `<div class="delivery-offer-completed-copy"><span>✓ REPLACEMENT</span><strong>${esc(child.replacement_item?.item_name||'Replacement Item')}</strong><small>Physical Quantity ${fmt(childSelectedTotal(child))} pcs</small></div><div class="delivery-offer-completed-batches">${selected.map(x=>`<span><b class="mono">${esc(x.batch||'—')}</b> · ${esc(x.location)} · ${fmt(x.qty)} pcs</span>`).join('')}</div><div class="button-row"><button type="button" class="btn btn-ghost btn-small" data-edit-completed>Edit</button><button type="button" class="btn btn-ghost btn-small" data-remove-completed>Remove</button></div>`;
  }

  function completeChild(group,child){
    const node=childNode(group,child);if(!child.replacement_item_id){showMessage('Select a Replacement Item first.');return;}
    const quantityMessage=qtyCore?.requiredQuantityMessage(node?.querySelectorAll('[data-location-qty]'))||'';if(quantityMessage){showMessage(quantityMessage);return;}
    const qty=childSelectedTotal(child);if(qty<=0){showMessage('Enter a quantity.');return;}
    for(const [aid,q] of child.allocations.entries()){const row=child.rowByAllocation.get(String(aid));if(!row||Number(q)>effectiveAvailable(child,row)){showMessage('One selected stock source exceeds current draft-available stock.');return;}}
    child.completed=true;child.replacement_physical_qty=qty;node.querySelector('[data-replacement-selector-body]').hidden=true;const sum=node.querySelector('[data-replacement-completed-summary]');sum.hidden=false;sum.innerHTML=completedSummaryHtml(child);sum.querySelector('[data-edit-completed]').addEventListener('click',()=>editChild(group,child));sum.querySelector('[data-remove-completed]').addEventListener('click',()=>removeChild(group,child));const groupNode=groupList.querySelector(`[data-group-id="${group.uid}"]`);const addButton=groupNode.querySelector('[data-add-child]');addButton.hidden=false;addButton.textContent='＋ Add Another Replacement';showMessage('');refreshAllAvailability();refreshConfirm();
  }
  function editChild(group,child){const open=group.replacements.find(c=>c!==child&&!c.completed&&!c.removed);if(open){showMessage('Complete or remove the currently open Replacement before editing another one.');return;}child.completed=false;const node=childNode(group,child);node.querySelector('[data-replacement-selector-body]').hidden=false;node.querySelector('[data-replacement-completed-summary]').hidden=true;groupList.querySelector(`[data-group-id="${group.uid}"] [data-add-child]`).hidden=true;refreshAllAvailability();refreshConfirm();}
  function removeChild(group,child){child.removed=true;group.replacements.splice(group.replacements.indexOf(child),1);childNode(group,child)?.remove();const add=groupList.querySelector(`[data-group-id="${group.uid}"] [data-add-child]`);if(add){add.hidden=false;add.textContent=group.replacements.length?'＋ Add Another Replacement':'＋ Add Replacement Item';}refreshAllAvailability();refreshConfirm();}

  function renderChild(group,child){
    const groupNode=groupList.querySelector(`[data-group-id="${group.uid}"]`),list=groupNode.querySelector('[data-replacement-children]');const el=document.createElement('article');el.className='replacement-pair replacement-child delivery-offer-selector-group transfer-replacement-threecard-child';el.dataset.childId=String(child.uid);
    const picker=qtyCore?.renderItemPicker({attrs:{supplier:'data-replacement-supplier',supplierResults:'data-replacement-supplier-results',itemType:'data-replacement-item-type',search:'data-replacement-search',status:'data-replacement-search-status',results:'data-replacement-results',clear:'data-replacement-clear',prev:'data-replacement-prev',next:'data-replacement-next',pageLabel:'data-replacement-page-label',pager:'data-replacement-pager',selected:'data-replacement-selected-item'},itemTypes})||'';
    el.innerHTML=`<div class="delivery-offer-selector-head"><div><span>REPLACEMENT ${group.replacements.indexOf(child)+1}</span><strong>${esc(itemLabel(child.replacement_item,'Select Replacement Stock'))}</strong></div><button type="button" class="btn btn-ghost btn-small" data-remove-child>Remove</button></div><div class="delivery-offer-completed-summary" data-replacement-completed-summary hidden></div><div class="transfer-three-column-selector delivery-offer-three-card-selector transfer-replacement-three-card-selector" data-replacement-selector-body>
      <section class="transfer-stock-column transfer-stock-column-items"><div class="transfer-column-head"><div><span class="transfer-column-number">1</span><div><p class="eyebrow">Items</p><h3>Transferable Items</h3></div></div></div><div class="delivery-offer-item-column-body">${picker}</div></section>
      <section class="transfer-stock-column transfer-stock-column-batches"><div class="transfer-column-head"><div><span class="transfer-column-number">2</span><div><p class="eyebrow">Available Batches</p><small>FEFO Preferred</small><h3>Select Batch(es)</h3></div></div><span class="transfer-column-count" data-replacement-selected-batch-count>0 selected</span></div><div class="transfer-column-scroll transfer-batch-grid transfer-batch-multiselect-grid" data-replacement-batch-results><div class="transfer-selector-empty compact"><strong>Select an Item first.</strong><span>FEFO usable stock will appear here.</span></div></div></section>
      <section class="transfer-stock-column transfer-stock-column-locations"><div class="transfer-column-head"><div><span class="transfer-column-number">3</span><div><p class="eyebrow">Locations &amp; Quantity</p><h3>Selected Batches / Locations</h3></div></div><span data-replacement-stock-loading hidden>Loading…</span></div><div class="transfer-column-scroll transfer-multi-batch-location-groups" data-replacement-location-results><div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and quantities will appear here.</span></div></div><div class="transfer-item-summary-card delivery-offer-live-summary"><div class="transfer-item-summary-title"><span>LIVE SUMMARY</span><strong>${esc(child.replacement_item?.item_name||'No Item Selected')}</strong></div><div class="transfer-item-summary-metrics"><div><span>AVAILABLE</span><strong data-replacement-summary-value>0</strong></div><div><span>SELECTED</span><strong data-replacement-summary-value>0</strong></div><div><span>REMAINING STOCK</span><strong data-replacement-summary-value>0</strong></div><div><span>BATCHES</span><strong data-replacement-summary-value>0</strong></div></div><div class="transfer-column-actions"><button type="button" class="btn btn-primary delivery-offer-complete-replacement" data-complete-replacement>Complete Replacement</button></div></div></section>
    </div>`;
    list.appendChild(el);bindSearch(group,el,'replacement',child);el.querySelector('[data-remove-child]').addEventListener('click',()=>removeChild(group,child));el.querySelector('[data-complete-replacement]').addEventListener('click',()=>completeChild(group,child));if(child.replacement_item_id){const selected=el.querySelector('[data-replacement-selected-item]');if(selected){selected.innerHTML=qtyCore?.compactItemSummaryHtml(child.replacement_item,{prefix:'SELECTED ITEM'})||'';selected.hidden=false;}loadStock(group,child).then(()=>{if(child.allocations.size){for(const row of child.stockRows){if(Number(child.allocations.get(String(row.allocation_id))||0)>0)child.selectedBatches.add(String(row.inventory_id));}if(child.replacement_physical_qty||childSelectedTotal(child)>0){child.completed=true;child.replacement_physical_qty=childSelectedTotal(child);el.querySelector('[data-replacement-selector-body]').hidden=true;const sum=el.querySelector('[data-replacement-completed-summary]');sum.hidden=false;sum.innerHTML=completedSummaryHtml(child);sum.querySelector('[data-edit-completed]').addEventListener('click',()=>editChild(group,child));sum.querySelector('[data-remove-completed]').addEventListener('click',()=>removeChild(group,child));}}refreshAllAvailability();refreshConfirm();});}
  }

  function addChild(group,seed={}){
    if(group.replacements.some(c=>!c.completed&&!c.removed)){showMessage('Complete or remove the open Replacement before adding another one.');return null;}
    const child={uid:++childSeq,supplier_id:Number(seed.supplier_id||seed.replacement_item?.supplier_id||0),supplier_name:String(seed.supplier_name||seed.replacement_item?.supplier_name||''),replacement_item_id:Number(seed.replacement_item_id||0),replacement_item:seed.replacement_item||null,replacement_physical_qty:Number(seed.replacement_physical_qty||0),allocations:new Map((seed.allocations||[]).map(a=>[String(a.allocation_id),Number(a.quantity)])),selectedBatches:new Set(),stockRows:[],rowByAllocation:new Map(),completed:Boolean((seed.allocations||[]).length),removed:false,_pickerPage:1};group.replacements.push(child);renderChild(group,child);const add=groupList.querySelector(`[data-group-id="${group.uid}"] [data-add-child]`);if(add)add.hidden=!child.completed;refreshConfirm();return child;
  }

  function renderGroup(group){
    const el=document.createElement('section');el.className='replacement-original-group replacement-original-group-simple transfer-replacement-original-group';el.dataset.groupId=String(group.uid);
    const picker=qtyCore?.renderItemPicker({attrs:{supplier:'data-original-supplier',supplierResults:'data-original-supplier-results',itemType:'data-original-item-type',search:'data-original-search',status:'data-original-search-status',results:'data-original-results',clear:'data-original-clear',prev:'data-original-prev',next:'data-original-next',pageLabel:'data-original-page-label',pager:'data-original-pager'},itemTypes})||'';
    el.innerHTML=`<div class="replacement-pair-head replacement-original-group-head"><div><span>ORIGINAL ${groups.indexOf(group)+1}</span><strong>Original / Reference Item</strong></div><button type="button" class="btn btn-ghost btn-small" data-remove-group>Remove Original</button></div><section class="transfer-replacement-original-summary"><div class="apex-original-item-picker-block"><span>ORIGINAL ITEM</span>${picker}</div><div class="apex-original-selected-row" data-original-selected-row ${group.original_item_id?'':'hidden'}><div class="replacement-pair-selected" data-original-selected>${originalSelectedHtml(group)}</div><label class="form-field transfer-original-business-qty"><span>Original Quantity *</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-no-wheel="1" data-original-qty value="${esc(group.original_business_qty||'')}" placeholder="Enter qty"></label></div></section><div class="replacement-child-toolbar simple"><div><strong>Replacement Items</strong><small>Complete one Item → Batch → Location/Quantity selector at a time.</small></div><button type="button" class="btn btn-secondary" data-add-child>＋ Add Replacement Item</button></div><div class="replacement-child-list transfer-replacement-child-list" data-replacement-children></div><div class="replacement-group-bottom-actions"><button type="button" class="btn btn-ghost" data-add-next-group>＋ Add Another Original Item</button></div>`;
    groupList.appendChild(el);bindSearch(group,el,'original');const originalQtyInput=el.querySelector('[data-original-qty]');if(qtyCore)qtyCore.bindStableQuantityInput(originalQtyInput,{onChange:state=>{group.original_business_qty=state.raw;refreshConfirm();}});else originalQtyInput?.addEventListener('input',e=>{group.original_business_qty=e.target.value;refreshConfirm();});el.querySelector('[data-add-child]').addEventListener('click',()=>addChild(group));el.querySelector('[data-add-next-group]').addEventListener('click',()=>{if(!groupValid(group)){showMessage('Complete this Original Item group before adding another Original Item.');return;}addGroup();});el.querySelector('[data-remove-group]').addEventListener('click',()=>{if(groups.length===1){showMessage('At least one Original Item group is required.');return;}groups.splice(groups.indexOf(group),1);el.remove();groupList.querySelectorAll('.replacement-original-group').forEach((node,i)=>node.querySelector('.replacement-original-group-head span').textContent=`ORIGINAL ${i+1}`);refreshAllAvailability();refreshConfirm();});group.replacements.forEach(child=>renderChild(group,child));const add=el.querySelector('[data-add-child]');if(group.replacements.some(c=>!c.completed))add.hidden=true;
  }

  function addGroup(seed={}){const group={uid:++groupSeq,original_supplier_id:Number(seed.original_supplier_id||seed.original_item?.supplier_id||0),original_supplier_name:String(seed.original_supplier_name||seed.original_item?.supplier_name||''),original_item_id:Number(seed.original_item_id||0),original_business_qty:seed.original_business_qty||'',original_item:seed.original_item||null,replacements:[],_pickerPage:1};for(const child of seed.replacements||[])group.replacements.push({uid:++childSeq,supplier_id:Number(child.supplier_id||child.replacement_item?.supplier_id||0),supplier_name:String(child.supplier_name||child.replacement_item?.supplier_name||''),replacement_item_id:Number(child.replacement_item_id||0),replacement_item:child.replacement_item||null,replacement_physical_qty:Number(child.replacement_physical_qty||0),allocations:new Map((child.allocations||[]).map(a=>[String(a.allocation_id),Number(a.quantity)])),selectedBatches:new Set(),stockRows:[],rowByAllocation:new Map(),completed:Boolean((child.allocations||[]).length),removed:false,_pickerPage:1});groups.push(group);renderGroup(group);refreshConfirm();return group;}

  function openGroups(){if(!isReplacement())return false;if(!form.dispatchEvent(new Event('apex:transfer-details-validate',{cancelable:true})))return true;const destType=form.querySelector('[name="destination_type"]'),destName=form.querySelector('[name="destination_name"]'),date=form.querySelector('[name="transfer_date"]');if(!destType?.value||(!destName?.value.trim()&&destType.value!=='Expired or Damaged')||!date?.value){showMessage('Complete Transfer Details before continuing.');return true;}showMessage('');details.hidden=true;['transferReplacementOriginalStep','transferWorkflowStep2','transferWorkflowStep3','transferWorkflowStep4'].forEach(id=>{const node=document.getElementById(id);if(node)node.hidden=true;});panel.hidden=false;if(!groups.length)addGroup();panel.scrollIntoView({block:'start'});return true;}
  detailsContinue?.addEventListener('click',event=>{if(!isReplacement())return;event.preventDefault();event.stopImmediatePropagation();openGroups();},true);addGroupButton?.addEventListener('click',()=>{const last=groups.at(-1);if(last&&!groupValid(last)){showMessage('Complete the current Original Item group before adding another one.');return;}addGroup();});backButton?.addEventListener('click',()=>{panel.hidden=true;details.hidden=false;details.scrollIntoView({block:'start'});});

  const buildPayload=()=>groups.flatMap(group=>group.replacements.map(child=>({original_item_id:Number(group.original_item_id),original_business_qty:int(group.original_business_qty),replacement_item_id:Number(child.replacement_item_id),replacement_physical_qty:childSelectedTotal(child),allocations:Array.from(child.allocations.entries()).filter(([,q])=>Number(q)>0).map(([allocation_id,quantity])=>({allocation_id:Number(allocation_id),quantity:Number(quantity)}))})));
  async function submitGroups(){if(!groups.length||!groups.every(groupValid)){showMessage('Complete every Original Item group and each Replacement Item stock selector before confirming.');return;}const detail=groups.map((group,index)=>`Original ${index+1}: ${itemLabel(group.original_item,'Original')} ${fmt(group.original_business_qty)} → ${group.replacements.map(child=>`${itemLabel(child.replacement_item,'Replacement')} ${fmt(childSelectedTotal(child))}`).join(' + ')}`).join('\n');if(!(await window.erpConfirm({title:'Confirm Multi-Replacement Transfer Out?',message:'Inventory will move only for the actual Replacement Items and physical quantities shown below. Original Item inventory remains unchanged.',detail,confirmText:'Confirm Transfer',cancelText:'Keep Editing'})))return;pairPayload.value=JSON.stringify(buildPayload());if(legacyOriginalPayload)legacyOriginalPayload.value='';if(serialized)serialized.replaceChildren();confirmButton.disabled=true;showMessage('');try{const response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest','X-CSRFToken':csrf},credentials:'same-origin'});const data=await response.json().catch(()=>({}));if(!response.ok||data.ok===false)throw new Error(data.message||`Transfer failed (HTTP ${response.status}).`);location.assign(data.redirect_url);}catch(error){showMessage(error.message);}finally{refreshConfirm();}}
  confirmButton?.addEventListener('click',submitGroups);form.addEventListener('submit',event=>{if(isReplacement()&&!panel.hidden){event.preventDefault();event.stopImmediatePropagation();submitGroups();}},true);

  try{const seeds=JSON.parse(document.getElementById('transferInitialReplacementPairs')?.textContent||'[]');if(Array.isArray(seeds)&&seeds.length){const grouped=[];for(const seed of seeds){let group=grouped.find(row=>Number(row.original_item_id)===Number(seed.original_item_id)&&String(row.original_business_qty)===String(seed.original_business_qty));if(!group){group={original_supplier_id:Number(seed.original_supplier_id||seed.original_item?.supplier_id||0),original_supplier_name:String(seed.original_supplier_name||seed.original_item?.supplier_name||''),original_item_id:seed.original_item_id,original_business_qty:seed.original_business_qty,original_item:seed.original_item||null,replacements:[],_pickerPage:1};grouped.push(group);}group.replacements.push({replacement_item_id:seed.replacement_item_id,replacement_physical_qty:seed.replacement_physical_qty,replacement_item:seed.replacement_item||null,allocations:seed.allocations||[]});}grouped.forEach(addGroup);}}catch(_error){}
})();
