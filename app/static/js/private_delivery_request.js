(()=>{
  const cfg=window.PRIVATE_DELIVERY_CONFIG||{};
  const page=document.getElementById('privateDeliveryPage'); if(!page)return;
  const supplier=document.getElementById('privateSupplier'), type=document.getElementById('privateItemType'), search=document.getElementById('privateItemSearch');
  const searchButton=document.getElementById('privateItemSearchButton'), clearButton=document.getElementById('privateItemClearButton');
  const body=document.getElementById('privateItemResults'), wrap=document.getElementById('privateItemResultsWrap'), pager=document.getElementById('privateItemPagination'), status=document.getElementById('privateItemStatus');
  const selectedSection=document.getElementById('privateSelectedSection'), selectedHost=document.getElementById('privateSelectedItem'), itemId=document.getElementById('privateItemId'), qty=document.getElementById('privateRequestedQty'), actions=document.getElementById('privateDeliveryActions'), form=document.getElementById('privateDeliveryForm'), error=document.getElementById('privateDeliveryError'), submit=document.getElementById('privateSubmit');
  let currentPage=1, selected=null, submitting=false;
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const showError=msg=>{error.textContent=msg||'';error.hidden=!msg;};
  const criteria=()=>({q:String(search?.value||'').trim(),supplier_id:String(supplier?.value||''),item_type_id:String(type?.value||'')});
  const api=async url=>{const r=await fetch(url,{headers:{Accept:'application/json'}});const d=await r.json().catch(()=>({}));if(!r.ok||d.ok===false)throw new Error(d.error||'Unable to load Items.');return d;};
  const selectItem=item=>{
    selected=item;itemId.value=String(item.item_id);selectedSection.hidden=false;actions.hidden=false;
    selectedHost.innerHTML=`<div><span>ITEM CODE</span><strong class="mono">${esc(item.item_code)}</strong></div><div><span>NUPCO</span><strong class="mono">${esc(item.nupco_code)}</strong></div><div class="private-selected-name"><span>ITEM NAME</span><strong>${esc(item.item_name)}</strong></div><div><span>SUPPLIER</span><strong>${esc(item.supplier_name)}</strong></div>`;
    selectedSection.scrollIntoView({behavior:'smooth',block:'start'});qty?.focus();
  };
  const renderPager=data=>{
    pager.replaceChildren(); const pages=Number(data.pages||1), pageNo=Number(data.page||1); if(pages<=1){pager.hidden=true;return;}
    const add=(label,target,disabled=false,active=false)=>{const b=document.createElement('button');b.type='button';b.className=`btn btn-ghost btn-small${active?' is-active':''}`;b.textContent=label;b.disabled=disabled;b.addEventListener('click',()=>load(target));pager.append(b);};
    add('← Prev',Math.max(1,pageNo-1),pageNo<=1); const start=Math.max(1,Math.min(pageNo-4,pages-9)),end=Math.min(pages,start+9);for(let n=start;n<=end;n++)add(String(n),n,false,n===pageNo);add('Next →',Math.min(pages,pageNo+1),pageNo>=pages);pager.hidden=false;
  };
  async function load(pageNo=1){
    showError('');const c=criteria();if(!c.q&&!c.supplier_id&&!c.item_type_id){body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Search.';return;}
    status.textContent='Loading Items…';searchButton.disabled=true;
    try{const url=new URL(cfg.itemLookupUrl,document.baseURI);if(c.q)url.searchParams.set('q',c.q);if(c.supplier_id)url.searchParams.set('supplier_id',c.supplier_id);if(c.item_type_id)url.searchParams.set('item_type_id',c.item_type_id);url.searchParams.set('page',String(pageNo));const data=await api(url);currentPage=Number(data.page||1);body.replaceChildren();(data.results||[]).forEach(item=>{const tr=document.createElement('tr');tr.innerHTML=`<td><strong class="mono">${esc(item.item_code)}</strong></td><td class="mono">${esc(item.nupco_code)}</td><td><strong>${esc(item.item_name)}</strong></td><td>${esc(item.supplier_name)}</td><td>${esc(item.item_type)}</td><td class="action-cell"><button class="btn btn-row-action" type="button">Select</button></td>`;tr.querySelector('button').addEventListener('click',()=>selectItem(item));body.append(tr);});wrap.hidden=false;status.textContent=data.total?`${Number(data.total).toLocaleString()} matching Item${Number(data.total)===1?'':'s'} · Page ${currentPage} of ${data.pages}`:'No matching Items.';renderPager(data);}catch(e){showError(e.message);status.textContent='Unable to load Items.';}finally{searchButton.disabled=false;}
  }
  searchButton?.addEventListener('click',()=>load(1));search?.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();load(1);}});
  clearButton?.addEventListener('click',()=>{if(search)search.value='';if(supplier)supplier.value='';if(type)type.value='';body.replaceChildren();wrap.hidden=true;pager.hidden=true;status.textContent='Choose a filter or enter Item Search, then press Search.';});
  qty?.addEventListener('wheel',e=>e.currentTarget.blur(),{passive:true});
  form?.addEventListener('submit',e=>{showError('');if(!selected||!itemId.value){e.preventDefault();showError('Select an Item first.');return;}const raw=String(qty?.value||'').trim();if(!/^\d+$/.test(raw)||Number(raw)<=0){e.preventDefault();showError('Qty must be a positive whole number.');qty?.focus();return;}submitting=true;submit.disabled=true;submit.textContent='Submitting…';});
})();
