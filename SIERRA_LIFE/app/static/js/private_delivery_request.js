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
  const serializeDraft=()=>[...draft.values()].map(row=>({item_id:String(row.item.item_id),quantity:String(row.quantity)}));

  function selectItem(item){
    if(draft.has(String(item.item_id))){showError('This item is already added to the request. Use Edit Qty in Request Items.');return;}
    showError('');selected=item;selectedSection.hidden=false;qty.value='';
    selectedHost.innerHTML=`<div><span>ITEM CODE</span><strong class="mono">${esc(item.item_code)}</strong></div><div><span>NUPCO</span><strong class="mono">${esc(item.nupco_code)}</strong></div><div class="private-selected-name"><span>ITEM NAME</span><strong>${esc(item.item_name)}</strong></div><div><span>SUPPLIER</span><strong>${esc(item.supplier_name)}</strong></div>`;
    selectedSection.scrollIntoView({behavior:'smooth',block:'start'});qty.focus();
  }

  function clearSelected(){selected=null;selectedSection.hidden=true;selectedHost.replaceChildren();qty.value='';}

  function editQty(itemId){
    const entry=draft.get(itemId);if(!entry)return;
    const tr=draftBody.querySelector(`tr[data-draft-item-id="${CSS.escape(String(itemId))}"]`);if(!tr)return;
    const qtyCell=tr.querySelector('[data-draft-qty-cell]'),edit=tr.querySelector('[data-draft-edit]');
    if(qtyCell.querySelector('input'))return;
    const old=entry.quantity;
    qtyCell.innerHTML=`<div class="private-draft-qty-editor"><input type="text" inputmode="numeric" pattern="[0-9]*" value="${old}" data-draft-qty-input><button type="button" class="btn btn-primary btn-small" data-draft-save>Save</button><button type="button" class="btn btn-ghost btn-small" data-draft-cancel>Cancel</button></div>`;
    edit.disabled=true;
    const input=qtyCell.querySelector('[data-draft-qty-input]');input.focus();input.select();
    const restore=()=>{qtyCell.innerHTML=`<strong>${BigInt(entry.quantity).toLocaleString()}</strong>`;edit.disabled=false;};
    qtyCell.querySelector('[data-draft-cancel]').addEventListener('click',restore);
    qtyCell.querySelector('[data-draft-save]').addEventListener('click',()=>{const raw=input.value.trim();if(!positiveWhole(raw)){showError('Qty must be a positive whole number.');input.focus();return;}entry.quantity=String(raw);draft.set(itemId,entry);showError('');renderDraft();});
    input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();qtyCell.querySelector('[data-draft-save]').click();}else if(e.key==='Escape'){e.preventDefault();restore();}});
  }

  function renderDraft(){
    draftBody.replaceChildren();
    let total=0n;
    [...draft.values()].forEach(entry=>{
      total+=BigInt(entry.quantity||0);const item=entry.item;const id=String(item.item_id);
      const tr=document.createElement('tr');tr.dataset.draftItemId=String(id);
      tr.innerHTML=`<td><strong class="mono">${esc(item.item_code)}</strong></td><td class="mono">${esc(item.nupco_code)}</td><td><strong>${esc(item.item_name)}</strong></td><td>${esc(item.supplier_name)}</td><td class="quantity-cell" data-draft-qty-cell><strong>${BigInt(entry.quantity).toLocaleString()}</strong></td><td class="action-cell"><div class="private-draft-actions"><button class="btn btn-row-action" type="button" data-draft-edit>Edit Qty</button><button class="btn btn-ghost btn-small" type="button" data-draft-remove>Remove</button></div></td>`;
      tr.querySelector('[data-draft-edit]').addEventListener('click',()=>editQty(id));
      tr.querySelector('[data-draft-remove]').addEventListener('click',()=>{draft.delete(id);renderDraft();showError('');});
      draftBody.append(tr);
    });
    const has=draft.size>0;draftWrap.hidden=!has;draftEmpty.hidden=has;draftSummary.hidden=!has;submit.disabled=!has||submitting;
    draftCount.textContent=String(draft.size);draftQty.textContent=total.toLocaleString();jsonInput.value=JSON.stringify(serializeDraft());
  }

  const renderPager=data=>{
    pager.replaceChildren();const pages=Number(data.pages||1),pageNo=Number(data.page||1);if(pages<=1){pager.hidden=true;return;}
    const add=(label,target,disabled=false,active=false)=>{const b=document.createElement('button');b.type='button';b.className=`btn btn-ghost btn-small${active?' is-active':''}`;b.textContent=label;b.disabled=disabled;b.addEventListener('click',()=>load(target));pager.append(b);};
    add('← Prev',Math.max(1,pageNo-1),pageNo<=1);
    const start=Math.max(1,Math.min(pageNo-5,pages-10)),end=Math.min(pages,start+10);for(let n=start;n<=end;n++)add(String(n),n,false,n===pageNo);
    add('Next →',Math.min(pages,pageNo+1),pageNo>=pages);pager.hidden=false;
  };

  async function load(pageNo=1){
    showError('');const c=criteria();if(!c.q&&!c.supplier_id&&!c.item_type_id){body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Search.';return;}
    status.textContent='Loading Items…';searchButton.disabled=true;
    try{
      const url=new URL(cfg.itemLookupUrl,document.baseURI);if(c.q)url.searchParams.set('q',c.q);if(c.supplier_id)url.searchParams.set('supplier_id',c.supplier_id);if(c.item_type_id)url.searchParams.set('item_type_id',c.item_type_id);url.searchParams.set('page',String(pageNo));
      const data=await api(url);currentPage=Number(data.page||1);body.replaceChildren();
      (data.results||[]).forEach(item=>{const tr=document.createElement('tr');const already=draft.has(String(item.item_id));tr.innerHTML=`<td><strong class="mono">${esc(item.item_code)}</strong></td><td class="mono">${esc(item.nupco_code)}</td><td><strong>${esc(item.item_name)}</strong></td><td>${esc(item.supplier_name)}</td><td>${esc(item.item_type)}</td><td class="action-cell"><button class="btn btn-row-action" type="button" ${already?'disabled':''}>${already?'Added':'Select'}</button></td>`;tr.querySelector('button').addEventListener('click',()=>selectItem(item));body.append(tr);});
      wrap.hidden=false;status.textContent=data.total?`${Number(data.total).toLocaleString()} matching Item${Number(data.total)===1?'':'s'} · Page ${currentPage} of ${data.pages}`:'No matching Items.';renderPager(data);
    }catch(e){showError(e.message);status.textContent='Unable to load Items.';}finally{searchButton.disabled=false;}
  }

  addButton?.addEventListener('click',()=>{showError('');if(!selected){showError('Select an Item first.');return;}const raw=String(qty?.value||'').trim();if(!positiveWhole(raw)){showError('Qty must be a positive whole number.');qty.focus();return;}const id=String(selected.item_id);if(draft.has(id)){showError('This item is already added to the request. Use Edit Qty in Request Items.');return;}draft.set(id,{item:selected,quantity:String(raw)});renderDraft();clearSelected();status.textContent='Item added. Search for another Item or submit the request.';});
  searchButton?.addEventListener('click',()=>load(1));search?.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();load(1);}});
  clearButton?.addEventListener('click',()=>{if(search)search.value='';if(supplier)supplier.value='';if(type)type.value='';body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Search.';clearSelected();showError('');});
  qty?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});
  form?.addEventListener('submit',e=>{showError('');if(!form.querySelector('[name="replacement_allowed"]:checked')){e.preventDefault();form.querySelector('[data-replacement-error]').hidden=false;showError('Replacement Allowed is required. Choose Yes or No.');form.querySelector('[name="replacement_allowed"]').focus();return;}if(!draft.size){e.preventDefault();showError('Add at least one Item before submitting.');return;}jsonInput.value=JSON.stringify(serializeDraft());submitting=true;submit.disabled=true;submit.textContent='Submitting…';});
  form.querySelectorAll('[name="replacement_allowed"]').forEach(input=>{input.checked=false;input.addEventListener('change',()=>{form.querySelector('[data-replacement-error]').hidden=true;});});
  renderDraft();
})();
