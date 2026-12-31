(() => {
'use strict';
const host=document.getElementById('localFactoryReceiving');if(!host)return;
const warehouse=document.getElementById('localWarehouse'),box=document.getElementById('localReceivingMessage'),rows=document.getElementById('localReceivingRows');let busy=false,warehousePage=1,warehouseRequest=0;
const show=(text,error=false)=>{box.hidden=false;box.textContent=text;box.className=`inline-message ${error?'is-error':'is-success'}`;};
const qty=value=>{const raw=String(value??'').trim()||'0';if(!/^\d+$/.test(raw)||BigInt(raw)>9223372036854775807n)throw Error('Quantities must be whole nonnegative numbers.');return BigInt(raw);};
async function findWarehouse(page=1,q=document.getElementById('localWarehouseSearch').value.trim()){
 if(!warehouse)return;
 const url=new URL(host.dataset.warehouseUrl,location.origin);
 const token=++warehouseRequest;
 url.searchParams.set('q',q);url.searchParams.set('page',page);
 const before=warehouse.value;warehouse.disabled=true;
 try{
  const live=async()=>{const response=await fetch(url,{credentials:'same-origin',cache:'no-store'}),value=await response.json();if(!response.ok||!value.ok)throw Error(value.message||'Warehouse search failed.');return value;};
  const data=window.ApexBrowserCache?await window.ApexBrowserCache.lookup('receipt_warehouses',{q,page:String(page)},{fallback:live,onCached:saved=>{
   if(token!==warehouseRequest)return;
   warehouse.replaceChildren(new Option('Refreshing saved lookup…',''));
   for(const row of saved.results)warehouse.add(new Option(row.label,row.id));
   warehouse.disabled=true;
  }}):await live();
  if(token!==warehouseRequest)return;
  warehousePage=data.page;warehouse.replaceChildren(new Option('Select Warehouse',''));
  for(const row of data.results)warehouse.add(new Option(row.label,row.id));
  if([...warehouse.options].some(option=>option.value===before))warehouse.value=before;
  if(warehouse.value!==before)warehouse.dispatchEvent(new Event('change'));
  window.ApexPagination.mount(document.getElementById('localWarehousePages'),{page:data.page,pages:data.pages,total:data.total,recordLabel:'Warehouses',onPageChange:target=>findWarehouse(target,q)});
 }catch(error){if(token!==warehouseRequest)return;warehouse.replaceChildren(new Option('Search again online',''));if(before)warehouse.dispatchEvent(new Event('change'));show(error.message,true);}
 finally{if(token===warehouseRequest)warehouse.disabled=false;}
}
window.addEventListener('apex:lookup-cache-invalidated',event=>{
 if(!warehouse || event.detail?.reason==='changed' && !event.detail?.datasets?.includes('receipt_warehouses'))return;
 warehouseRequest+=1;warehouse.disabled=false;
 warehouse.replaceChildren(new Option('Find Warehouse',''));warehouse.dispatchEvent(new Event('change'));
});
document.getElementById('localFindWarehouse')?.addEventListener('click',()=>findWarehouse());document.getElementById('localWarehouseSearch')?.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();findWarehouse();}});
function addLocation(row){const destination=document.createElement('div');destination.className='local-location-row';destination.innerHTML='<div class="remote-field"><input data-lr-location-id type="hidden"><input data-lr-location-search type="search" aria-label="Location" placeholder="Location" autocomplete="off"><button data-lr-location-find class="btn btn-secondary" type="button">Find</button><div data-lr-location-results class="lookup-results" hidden></div></div><input data-lr-location-qty type="text" aria-label="Quantity" inputmode="numeric" pattern="[0-9]*" maxlength="19" placeholder="Quantity"><button data-lr-location-remove type="button" class="btn btn-ghost" aria-label="Remove Location">×</button>';row.querySelector('[data-lr-locations]').append(destination);destination._picker=window.ApexLocationPicker.attach({input:destination.querySelector('[data-lr-location-search]'),hidden:destination.querySelector('[data-lr-location-id]'),results:destination.querySelector('[data-lr-location-results]'),findButton:destination.querySelector('[data-lr-location-find]'),endpoint:host.dataset.locationUrl,warehouseId:()=>warehouse?.value,warehouseElement:warehouse});destination.querySelector('[data-lr-location-remove]').onclick=()=>{destination._picker.destroy();destination.remove();updateAllocation(row);};}
function updateAllocation(row){
 const summary=row.querySelector('[data-lr-allocation-summary]');if(!summary)return;
 try{const good=qty(row.querySelector('[data-lr-good]').value),allocated=[...row.querySelectorAll('[data-lr-location-qty]')].reduce((sum,input)=>sum+qty(input.value),0n);
 const warning=allocated>good?'Allocation exceeds the available good quantity of '+good.toLocaleString()+'.':'';
 summary.textContent=warning||(allocated?allocated.toLocaleString()+' allocated':'');
 const feedback=row.querySelector('[data-lr-placement-error]');
 feedback.textContent=warning;feedback.hidden=!warning;
 }catch(_){
   summary.textContent='Enter valid whole quantities.';
   const feedback=row.querySelector('[data-lr-placement-error]');
   feedback.textContent=summary.textContent;feedback.hidden=false;
 }
}
rows?.addEventListener('input',event=>{const row=event.target.closest('[data-local-line]');if(row)updateAllocation(row);});
rows?.addEventListener('click',event=>{
 const row=event.target.closest('[data-local-line]');if(!row)return;
 if(event.target.closest('[data-lr-allocate]')){
  try{if(!warehouse.value)throw Error('Select a receiving Warehouse before allocating stock.');if(qty(row.querySelector('[data-lr-good]').value)<1n)throw Error('Enter a positive Good Quantity before allocating stock.');
   const panel=row.querySelector('.local-allocations');
   const [batch,mfg,exp]=['batch','mfg','exp'].map(k=>row.querySelector('[data-lr-'+k+']').value);
   if(!batch||!mfg||!exp)throw Error('Select the batch and verify MFG and EXP before placing goods.');
   const flavour=row.querySelector('[data-lr-flavour]');
   if(flavour&&!flavour.value)throw Error('Select the received flavour before allocating this batch.');
   panel.querySelector('[data-lr-identity]').textContent=(flavour?flavour.selectedOptions[0].textContent+' · ':'')+'Batch '+batch+' · MFG '+mfg+' · EXP '+exp;
   panel.querySelector('[data-lr-available]').textContent='Good quantity available '+qty(row.querySelector('[data-lr-good]').value).toLocaleString()+' · '+warehouse.selectedOptions[0].textContent;
   if(!panel.querySelector('.local-location-row'))addLocation(row);
   panel.showModal();
   panel.scrollIntoView({block:'nearest',inline:'center'});panel.querySelector('[data-lr-location-search]')?.focus();
  }catch(error){show(error.message,true);}
 }
 updateAllocation(row);
 if(event.target.closest('[data-lr-close]')&&row.querySelector('[data-lr-placement-error]').hidden)
  row.querySelector('.local-allocations').close();
});
function fillLot(row, refresh) {
 const choice=row.querySelector('[data-lr-lot]'), source=row.querySelector('[data-lr-dispatch]');
 if(!choice||!source)return;
 const lots=JSON.parse(source.selectedOptions[0]?.dataset.lots||'[]');
 if(refresh){
  choice.replaceChildren(new Option('Select batch',''));
  lots.forEach((lot,i)=>choice.add(new Option(lot.batch_number+' · '+lot.qty, String(i))));
  choice.hidden=lots.length===0;
  if(lots.length===1)choice.value="0";
 }
 const lot=choice.value!=='' ? lots[Number(choice.value)] : null;
 for(const [suffix, key] of [['batch','batch_number'],['mfg','mfg_date'],['exp','exp_date']]){
  const input=row.querySelector('[data-lr-'+suffix+']');
  if(input)input.value=lot?.[key]||'';
 }
}
rows?.querySelectorAll('[data-local-line]').forEach(row=>fillLot(row,true));
rows?.addEventListener('change',event=>{
 const row=event.target.closest('[data-local-line]');
 if(row&&event.target.matches('[data-lr-lot],[data-lr-dispatch]'))fillLot(row,event.target.matches('[data-lr-dispatch]'));
});
async function loadDispatches(row,page){
 const url=new URL(host.dataset.dispatchUrl,location.origin);url.searchParams.set('po_id',host.dataset.poId);url.searchParams.set('line_id',row.dataset.localLine);url.searchParams.set('page',page);
 try{const response=await fetch(url,{credentials:'same-origin',cache:'no-store'}),data=await response.json();if(!response.ok||!data.ok)throw Error(data.message||'Dispatch lookup failed.');const picker=row.querySelector('[data-lr-dispatch]');picker.replaceChildren(new Option('Select Dispatch',''));for(const value of data.results){const option=new Option(value.label,value.id);option.dataset.remaining=value.remaining_qty;option.dataset.lots=JSON.stringify(value.batches||[]);picker.add(option);}if(data.results.length===1&&!data.has_prev&&!data.has_next)picker.value=data.results[0].id;fillLot(row,true);const pager=row.querySelector('[data-lr-dispatch-pages]');window.ApexPagination.mount(pager,{page:data.page,pages:data.pages,total:data.total,recordLabel:'Dispatches',onPageChange:target=>loadDispatches(row,target)});}catch(error){show(error.message,true);}
}
rows?.addEventListener('click',event=>{const row=event.target.closest('[data-local-line]');if(!row)return;const dispatchPage=event.target.closest('[data-lr-dispatch-page]');if(dispatchPage){loadDispatches(row,Number(dispatchPage.dataset.lrDispatchPage));return;}if(event.target.closest('[data-lr-add-location]'))addLocation(row);if(event.target.closest('[data-lr-add-batch]')){const clone=row.cloneNode(true);const flavour=clone.querySelector('[data-lr-flavour]');if(flavour)flavour.value='';clone.querySelectorAll('input').forEach(input=>input.value='');clone.querySelector('[data-lr-locations]')?.replaceChildren();const button=clone.querySelector('[data-lr-add-batch]');button.removeAttribute('data-lr-add-batch');button.setAttribute('data-lr-remove-batch','');button.textContent='Remove Batch';row.insertAdjacentElement('afterend',clone);fillLot(clone,true);const clonedPager=clone.querySelector('[data-lr-dispatch-pages]');if(clonedPager?.dataset.page)window.ApexPagination.mount(clonedPager,{page:clonedPager.dataset.page,pages:clonedPager.dataset.pages,label:clonedPager.querySelector('.apex-pagination-status')?.textContent||undefined,onPageChange:target=>loadDispatches(clone,target)});clone.querySelector('.local-allocations')?.removeAttribute('open');updateAllocation(clone);}if(event.target.closest('[data-lr-remove-batch]')){row.querySelectorAll('.local-location-row').forEach(node=>node._picker?.destroy());row.remove();}});
function receiptData(){if(!warehouse.value)throw Error('Select a receiving Warehouse.');const sfda=document.getElementById('localSfda').value;if(!sfda)throw Error('Select SFDA Status.');const lines=[],totals=new Map(),dispatchTotals=new Map();for(const row of rows.querySelectorAll('[data-local-line]')){if(!row.querySelector('[data-lr-good]'))continue;const good=qty(row.querySelector('[data-lr-good]').value),damage=qty(row.querySelector('[data-lr-damage]').value);if(good+damage===0n)continue;const id=row.dataset.localLine,total=(totals.get(id)||0n)+good+damage;totals.set(id,total);if(total>BigInt(row.dataset.remaining))throw Error('Total received Batch quantities exceed the outstanding confirmed quantity.');const source=row.querySelector('[data-lr-dispatch]'),dispatchId=source?.value||null;if(row.dataset.dispatchRequired==='1'&&!dispatchId)throw Error('Select the actual Factory Dispatch for each received Batch.');if(dispatchId){const dispatchedTotal=(dispatchTotals.get(dispatchId)||0n)+good+damage;dispatchTotals.set(dispatchId,dispatchedTotal);if(dispatchedTotal>BigInt(source.selectedOptions[0].dataset.remaining))throw Error('Received Batch quantities exceed the selected Factory Dispatch balance.');}const batch=row.querySelector('[data-lr-batch]').value.trim(),mfg=row.querySelector('[data-lr-mfg]').value,exp=row.querySelector('[data-lr-exp]').value,reason=row.querySelector('[data-lr-damage-reason]').value.trim();if(!batch||!mfg||!exp)throw Error('Batch, MFG and EXP are required for every received Batch.');if(damage>0n&&!reason)throw Error('Enter a damage reason for Damaged Quantity.');const allocations=[];let allocated=0n;for(const destination of row.querySelectorAll('.local-location-row')){const locationId=destination.querySelector('[data-lr-location-id]').value,q=qty(destination.querySelector('[data-lr-location-qty]').value);if(!locationId&&q===0n)continue;if(!locationId||q===0n)throw Error('Choose a Location and positive Allocation Quantity.');allocated+=q;allocations.push({location_id:locationId,quantity:String(q)});}if(new Set(allocations.map(a=>a.location_id)).size!==allocations.length)throw Error('A Location cannot be entered twice for the same Batch.');if(allocated>good)throw Error('Allocated Quantity cannot exceed Good Quantity.');const flavour=row.querySelector('[data-lr-flavour]');if(good>0n&&flavour&&!flavour.value)throw Error('Choose the flavour for batch '+batch+'.');lines.push({...(good>0n&&flavour?{flavour_id:flavour.value}:{}),purchase_order_line_id:id,dispatch_line_id:dispatchId,batch,mfg_date:mfg,exp_date:exp,good_qty:String(good),damage_qty:String(damage),damage_remarks:reason,allocations});}if(!lines.length)throw Error('Enter at least one positive Good or Damaged Quantity.');
  return {warehouse_id:warehouse.value,sfda_status:sfda,lines,request_key:host.dataset.requestKey};
}
const confirm=document.getElementById('localConfirmReceipt');
if(confirm){
 const proof=window.ApexEvidence.workflow(document.getElementById('localEvidence'),confirm,'local',host.dataset.poId,receiptData,
   ()=>!busy&&!window.ApexFactoryReceipt.busy(),()=>Array.from(rows.querySelectorAll('[data-lr-damage]')).some(n=>Number(n.value)>0),msg=>show(msg,true));
 for(const event of ['change','input','click'])host.addEventListener(event,e=>{if(!e.target.closest('#localEvidence'))proof.sync()});
 confirm.addEventListener('click',async()=>{
   if(busy||confirm.disabled||window.ApexFactoryReceipt.busy())return;
   try{
     const values=proof.submit(),lines=values.lines;
     busy=true;confirm.disabled=true;
     const accepted=window.erpConfirm?await window.erpConfirm({title:'Confirm Local Receipt',message:`Receive ${lines.length} Batch row(s) for this PO? Good quantities enter Inventory and any unallocated balance remains in Pending Allocation.`,confirmText:'Confirm Receipt',cancelText:'Cancel'}):false;
     if(!accepted)return;
     if(JSON.stringify(receiptData())!==JSON.stringify(Object.fromEntries(Object.entries(values).filter(([k])=>k!=='evidence_id'))))throw Error('Review the changed quantities.');
     await window.ApexFactoryReceipt.save(host.dataset.poId,host.dataset.submitUrl,values);
   }catch(error){show(error.message,true)}finally{busy=false;proof.sync()}
 });
}
})();
