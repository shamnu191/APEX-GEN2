(()=>{
  'use strict';
  const cfg=window.PRIVATE_DELIVERY_CONFIG||{};
  const page=document.getElementById('privateDeliveryPage');if(!page)return;
  const supplier=document.getElementById('privateSupplier'),type=document.getElementById('privateItemType'),search=document.getElementById('privateItemSearch');
  const searchButton=document.getElementById('privateItemSearchButton'),clearButton=document.getElementById('privateItemClearButton');
  const body=document.getElementById('privateItemResults'),wrap=document.getElementById('privateItemResultsWrap'),pager=document.getElementById('privateItemPagination'),status=document.getElementById('privateItemStatus');
  const selectedSection=document.getElementById('privateSelectedSection'),selectedHost=document.getElementById('privateSelectedItem'),qty=document.getElementById('privateRequestedQty'),addButton=document.getElementById('privateAddItem');
  const form=document.getElementById('privateDeliveryForm'),error=document.getElementById('privateDeliveryError'),submit=document.getElementById('privateSubmit'),jsonInput=document.getElementById('privateRequestItemsJson');
  const draftBody=document.getElementById('privateDraftBody'),draftWrap=document.getElementById('privateDraftWrap'),draftEmpty=document.getElementById('privateDraftEmpty'),draftSummary=document.getElementById('privateDraftSummary'),draftCount=document.getElementById('privateDraftItemCount'),draftQty=document.getElementById('privateDraftQtyTotal');
  let currentPage=1,selected=null,submitting=false;
  const draft=new Map();
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const showError=msg=>{error.textContent=msg||'';error.hidden=!msg;if(msg)error.scrollIntoView({behavior:'smooth',block:'center'});};
  const criteria=()=>({q:String(search?.value||'').trim(),supplier_id:String(supplier?.value||''),item_type_id:String(type?.value||'')});
  const api=async url=>{const r=await fetch(url,{headers:{Accept:'application/json'},credentials:'same-origin'});const d=await r.json().catch(()=>({}));if(!r.ok||d.ok===false)throw new Error(d.error||'Unable to load Items.');return d;};
  const positiveWhole=raw=>/^\d+$/.test(String(raw??'').trim())&&BigInt(raw)>0n&&BigInt(raw)<=9223372036854775807n;
  const quantityMarkup=raw=>positiveWhole(raw)?`<strong>${BigInt(raw).toLocaleString()}</strong>`:`<strong>${esc(raw)||'Not entered'}</strong><small class="drq-inline-error">Enter a positive whole quantity.</small>`;
  const serializeDraft=()=>[...draft.values()].map(row=>({item_id:String(row.item.item_id),quantity:String(row.quantity)}));

  function refreshCoverage(editing=null){
    if(cfg.stockVisible!==true||!window.ApexDeliveryCoverage)return;
    const rows=[...draft.values()].map(row=>({id:String(row.item.item_id),item_id:String(row.item.item_id),item_name:row.item.item_name,item_code:row.item.item_code,requested:editing&&editing.id===String(row.item.item_id)?editing.quantity:row.quantity,available:row.item.eligible_available_qty}));
    if(selected&&!draft.has(String(selected.item_id)))rows.push({id:String(selected.item_id),item_id:String(selected.item_id),item_name:selected.item_name,item_code:selected.item_code,requested:qty.value,available:selected.eligible_available_qty});
    const summary=window.ApexDeliveryCoverage.available(rows);
    window.ApexDeliveryCoverage.render(document.getElementById('privateRequestCoverage'),summary,{showLines:true,note:summary.message||'Coverage uses current eligible stock. Warehouse preparation and approvals remain separate.'});
  }

  function selectItem(item){
    if(draft.has(String(item.item_id))){showError('This item is already added to the request. Use Edit Quantity in Request Items.');return;}
    showError('');selected=item;selectedSection.hidden=false;qty.value='';
    selectedHost.innerHTML=`<div><span>ITEM CODE</span><strong class="mono">${esc(item.item_code)}</strong></div><div><span>NUPCO · Trade</span><strong class="mono">${esc(item.nupco_shared_code||'—')} · ${esc(item.nupco_code||'—')}</strong></div><div class="private-selected-name"><span>ITEM NAME</span><strong>${esc(item.item_name)}</strong></div><div><span>SUPPLIER</span><strong>${esc(item.supplier_name)}</strong></div>`;
    selectedSection.scrollIntoView({behavior:'smooth',block:'start'});qty.focus();refreshCoverage();
  }

  function clearSelected(){selected=null;selectedSection.hidden=true;selectedHost.replaceChildren();qty.value='';refreshCoverage();}

  function editQty(itemId){
    const entry=draft.get(itemId);if(!entry)return;
    const tr=draftBody.querySelector(`tr[data-draft-item-id="${CSS.escape(String(itemId))}"]`);if(!tr)return;
    const qtyCell=tr.querySelector('[data-draft-qty-cell]'),edit=tr.querySelector('[data-draft-edit]');
    if(qtyCell.querySelector('input'))return;
    const old=entry.quantity;
    qtyCell.innerHTML=`<div class="private-draft-qty-editor"><input type="text" inputmode="numeric" pattern="[0-9]*" value="${esc(old)}" data-draft-qty-input><button type="button" class="btn btn-primary btn-small" data-draft-save>Save</button><button type="button" class="btn btn-ghost btn-small" data-draft-cancel>Cancel</button></div>`;
    edit.disabled=true;
    const input=qtyCell.querySelector('[data-draft-qty-input]');input.focus();input.select();input.addEventListener('input',()=>refreshCoverage({id:itemId,quantity:input.value}));
    const restore=()=>{qtyCell.innerHTML=quantityMarkup(entry.quantity);edit.disabled=false;refreshCoverage();};
    qtyCell.querySelector('[data-draft-cancel]').addEventListener('click',restore);
    qtyCell.querySelector('[data-draft-save]').addEventListener('click',()=>{const raw=input.value.trim();if(!positiveWhole(raw)){showError('Quantity must be a positive whole number.');input.focus();return;}entry.quantity=String(raw);draft.set(itemId,entry);showError('');renderDraft();});
    input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();qtyCell.querySelector('[data-draft-save]').click();}else if(e.key==='Escape'){e.preventDefault();restore();}});
  }

  function renderDraft(){
    draftBody.replaceChildren();
    let total=0n;
    [...draft.values()].forEach(entry=>{
      if(positiveWhole(entry.quantity))total+=BigInt(entry.quantity);const item=entry.item;const id=String(item.item_id);
      const tr=document.createElement('tr');tr.dataset.draftItemId=String(id);
      tr.innerHTML=`<td><strong class="mono">${esc(item.item_code)}</strong></td><td class="mono">${esc(item.nupco_shared_code||'—')} · ${esc(item.nupco_code||'—')}</td><td><strong>${esc(item.item_name)}</strong></td><td>${esc(item.supplier_name)}</td><td class="quantity-cell" data-draft-qty-cell>${quantityMarkup(entry.quantity)}</td><td class="action-cell"><div class="private-draft-actions"><button class="btn btn-row-action" type="button" data-draft-edit>Edit Quantity</button><button class="btn btn-ghost btn-small" type="button" data-draft-remove>Remove</button></div></td>`;
      tr.querySelector('[data-draft-edit]').addEventListener('click',()=>editQty(id));
      tr.querySelector('[data-draft-remove]').addEventListener('click',()=>{draft.delete(id);renderDraft();showError('');});
      draftBody.append(tr);
    });
    const has=draft.size>0;draftWrap.hidden=!has;draftEmpty.hidden=has;draftSummary.hidden=!has;submit.disabled=!has||submitting;
    draftCount.textContent=String(draft.size);draftQty.textContent=total.toLocaleString();jsonInput.value=JSON.stringify(serializeDraft());refreshCoverage();
  }

  const renderPager=data=>{
    const pages=Number(data.pages||1);pager.hidden=pages<=1;
    window.ApexPagination.mount(pager,{page:data.page,pages,label:false,onPageChange:load});
  };

  let applied=null, generation=0;
  async function load(pageNo=1){
    const ticket=++generation;
    showError('');const c=applied;if(!c)return;if(!c.q&&!c.supplier_id&&!c.item_type_id){body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Enter.';return;}
    status.textContent='Loading Items…';searchButton.disabled=true;
    try{
      const url=new URL(cfg.itemLookupUrl,document.baseURI);if(c.q)url.searchParams.set('q',c.q);if(c.supplier_id)url.searchParams.set('supplier_id',c.supplier_id);if(c.item_type_id)url.searchParams.set('item_type_id',c.item_type_id);url.searchParams.set('page',String(pageNo));
      const data=await api(url);if(ticket!==generation)return;currentPage=Number(data.page||1);body.replaceChildren();
      (data.results||[]).forEach(item=>{const tr=document.createElement('tr');const already=draft.has(String(item.item_id));tr.innerHTML=`<td><strong class="mono">${esc(item.item_code)}</strong></td><td class="mono">${esc(item.nupco_shared_code||'—')} · ${esc(item.nupco_code||'—')}</td><td><strong>${esc(item.item_name)}</strong></td><td>${esc(item.supplier_name)}</td><td>${esc(item.item_type)}</td><td class="action-cell"><button class="btn btn-row-action" type="button" ${already?'disabled':''}>${already?'Added':'Select'}</button></td>`;tr.querySelector('button').addEventListener('click',()=>selectItem(item));body.append(tr);});
      wrap.hidden=false;status.textContent=data.total?`${Number(data.total).toLocaleString()} matching Item${Number(data.total)===1?'':'s'} · Page ${currentPage} of ${data.pages}`:'No matching Items.';renderPager(data);
    }catch(e){if(ticket!==generation)return;showError(e.message);status.textContent='Unable to load Items.';}finally{if(ticket===generation)searchButton.disabled=false;}
  }

  addButton?.addEventListener('click',()=>{showError('');if(!selected){showError('Select an Item first.');return;}const raw=String(qty?.value||'').trim();if(!positiveWhole(raw)){showError('Quantity must be a positive whole number.');qty.focus();return;}const id=String(selected.item_id);if(draft.has(id)){showError('This item is already added to the request. Use Edit Quantity in Request Items.');return;}draft.set(id,{item:selected,quantity:String(raw)});renderDraft();clearSelected();status.textContent='Item added. Search for another Item or submit the request.';});
  for(const control of [search,supplier,type]) ApexEnter.bind(control,()=>{applied=criteria();searchButton.disabled=false;load(1);});
  clearButton?.addEventListener('click',()=>{generation++;applied=null;searchButton.disabled=false;if(search)search.value='';if(supplier)supplier.value='';if(type)type.value='';body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Enter.';clearSelected();showError('');});
  qty?.addEventListener('input',()=>refreshCoverage());
  qty?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});
  form?.addEventListener('submit',e=>{showError('');if(submitting){e.preventDefault();return;}const deliveryLocation=form.elements.namedItem('delivery_location');if((deliveryLocation?.value||'').trim().length>255){e.preventDefault();showError('Delivery Location must be 255 characters or fewer.');deliveryLocation.focus();return;}if(!form.querySelector('[name="replacement_allowed"]:checked')){e.preventDefault();form.querySelector('[data-replacement-error]').hidden=false;showError('Replacement Allowed is required. Choose Yes or No.');form.querySelector('[name="replacement_allowed"]').focus();return;}if(!draft.size){e.preventDefault();showError('Add at least one Item before submitting.');return;}const invalid=[...draft.values()].find(row=>!positiveWhole(row.quantity));if(invalid){e.preventDefault();showError(`Enter a positive whole quantity for ${invalid.item.item_name}.`);editQty(String(invalid.item.item_id));return;}jsonInput.value=JSON.stringify(serializeDraft());submitting=true;submit.disabled=true;submit.textContent='Submitting…';});
  form.querySelectorAll('[name="replacement_allowed"]').forEach(input=>{input.checked=input.value===String(cfg.formValues?.replacement_allowed||'');input.addEventListener('change',()=>{form.querySelector('[data-replacement-error]').hidden=true;});});
  for(const entry of cfg.initialItems||[]){
    const id=String(entry.item_id||entry.id||''),amount=String(entry.requested_qty??entry.quantity??'');
    if(/^\d+$/.test(id)&&BigInt(id)>0n)draft.set(id,{item:{...entry,item_id:id},quantity:amount});
  }
  renderDraft();
})();
