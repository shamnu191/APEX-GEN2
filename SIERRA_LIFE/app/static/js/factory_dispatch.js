(() => {
'use strict';
const host=document.getElementById('factoryDispatch'),button=document.getElementById('factoryConfirmDispatch');
if(!host||!button)return;
let busy=false;
const box=document.getElementById('factoryDispatchMessage'),batchHost=document.getElementById('factoryDispatchBatches');
const show=(message,error=false)=>{box.hidden=false;box.textContent=message;box.className=`inline-message ${error?'is-error':'is-success'}`;};
const cards=new Map();
const validQty=value=>/^\d+$/.test(value)&&BigInt(value)>0n&&BigInt(value)<=9223372036854775807n;
function updateTotal(card,row){
 let total=0n,invalid=false;
 for(const input of card.querySelectorAll('[data-batch-qty]')){const value=input.value.trim();if(!validQty(value)){invalid=true;continue;}total+=BigInt(value);}
 const target=row.querySelector('[data-dispatch-qty]').value.trim();
 const summary=card.querySelector('[data-batch-total]');
 summary.textContent=`Batch total: ${total.toLocaleString()} · Quantity to Dispatch: ${validQty(target)?BigInt(target).toLocaleString():'—'}`;
 summary.classList.toggle('is-error',invalid||!validQty(target)||total!==BigInt(target));
}
function addBatch(card,row,quantity=''){
 const body=card.querySelector('tbody');
 if(body.children.length>=100){show('Use at most 100 batches per Dispatch item.',true);return;}
 const tr=document.createElement('tr');
 /* apex-table-row: factory.dispatch_batch_entry */ tr.innerHTML='<td><input data-batch-number type="text" maxlength="128" aria-label="Batch Number" placeholder="Batch Number"></td><td><input data-batch-mfg type="date" aria-label="MFG Date"></td><td><input data-batch-exp type="date" aria-label="EXP Date"></td><td class="numeric"><input data-batch-qty type="text" inputmode="numeric" maxlength="19" aria-label="Batch Quantity" placeholder="Quantity"></td><td><button type="button" class="btn btn-ghost btn-small" data-remove-batch>Remove Batch</button></td>';
 tr.querySelector('[data-batch-qty]').value=quantity;
 tr.dataset.autoQty=quantity?'1':'0';
 tr.addEventListener('input',event=>{if(event.target.matches('[data-batch-qty]'))tr.dataset.autoQty='0';updateTotal(card,row);});
 tr.querySelector('[data-remove-batch]').addEventListener('click',()=>{tr.remove();updateTotal(card,row);});
 body.append(tr);updateTotal(card,row);
}
function syncBatchCard(row){
 if(!batchHost)return;
 const value=row.querySelector('[data-dispatch-qty]')?.value.trim()||'',id=row.dataset.dispatchLine;
 let card=cards.get(id);
 if(!value){if(card)card.hidden=true;return;}
 if(!card){
  card=document.createElement('section');card.className='factory-dispatch-batch-card';card.dataset.factoryBatchLine=id;
  const heading=document.createElement('h3');heading.textContent=row.querySelector('td strong')?.textContent||'Dispatch Item';
  card.append(heading);
  const wrapper=document.createElement('div');wrapper.className='table-wrap';
  wrapper.innerHTML='<table class="erp-table compact-table factory-batch-table" data-layout-key="factory.dispatch_batch_entry" data-layout-defaults="source" data-layout-module="Factory" data-layout-label="Factory Dispatch · Batch Entry" data-layout-permissions="factory_confirmed_orders" data-layout-workspaces="life" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;factory/dispatch.html&quot;,&quot;blueprint&quot;:&quot;factory_dispatch&quot;,&quot;endpoint&quot;:&quot;factory_dispatch.dispatch_form&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#factoryDispatchBatches&quot;,&quot;values&quot;:{&quot;can_dispatch&quot;:true},&quot;row_template&quot;:&quot;factory.dispatch_batch_entry&quot;}" data-layout-access-rules="[[&quot;factory_confirmed_orders&quot;,&quot;edit&quot;]]"><thead><tr><th data-layout-column="batch_number" data-layout-label="Batch Number" data-layout-required="true" data-layout-fixed="true">Batch Number</th><th data-layout-column="mfg" data-layout-label="MFG" data-layout-required="true" data-layout-fixed="true">MFG</th><th data-layout-column="exp" data-layout-label="EXP" data-layout-required="true" data-layout-fixed="true">EXP</th><th class="numeric" data-layout-column="batch_qty" data-layout-label="Batch Quantity" data-layout-required="true" data-layout-fixed="true">Batch Quantity</th><th data-layout-column="action" data-layout-label="Action" data-layout-required="true" data-layout-fixed="true">Action</th></tr></thead><tbody></tbody></table>';
  card.append(wrapper);
  const footer=document.createElement('div');footer.className='factory-batch-footer';
  footer.innerHTML='<span data-batch-total role="status" aria-live="polite"></span><button type="button" class="btn btn-secondary btn-small" data-add-batch>Add Another Batch</button>';
  card.append(footer);batchHost.append(card);cards.set(id,card);
  footer.querySelector('[data-add-batch]').addEventListener('click',()=>addBatch(card,row));
  addBatch(card,row,validQty(value)?value:'');
 }
 card.hidden=false;
 const single=card.querySelectorAll('tbody tr');
 if(single.length===1&&single[0].dataset.autoQty==='1'&&validQty(value))single[0].querySelector('[data-batch-qty]').value=value;
 updateTotal(card,row);
}
for(const row of host.querySelectorAll('[data-dispatch-line]'))row.querySelector('[data-dispatch-qty]')?.addEventListener('input',()=>syncBatchCard(row));
function collectBatches(row,quantity){
 syncBatchCard(row);
 const card=cards.get(row.dataset.dispatchLine),batches=[];
 if(!card)throw Error('Enter Batch Details for every selected Dispatch item.');
 let total=0n;
 for(const tr of card.querySelectorAll('tbody tr')){
  const number=tr.querySelector('[data-batch-number]').value.trim(),mfg=tr.querySelector('[data-batch-mfg]').value,exp=tr.querySelector('[data-batch-exp]').value,qty=tr.querySelector('[data-batch-qty]').value.trim();
  if(!number||!mfg||!exp||!validQty(qty))throw Error('Every batch needs its Batch Number, MFG, EXP and a positive whole Batch Quantity.');
  if(exp<=mfg)throw Error('EXP Date must be after MFG Date.');
  total+=BigInt(qty);batches.push({batch_number:number,mfg_date:mfg,exp_date:exp,qty:String(BigInt(qty))});
 }
 if(!batches.length||total!==BigInt(quantity))throw Error(`Batch total ${total.toLocaleString()} must equal Quantity to Dispatch ${BigInt(quantity).toLocaleString()}.`);
 return batches;
}
button.addEventListener('click',async()=>{
 if(busy)return;
 try{
  const lines=[];
  for(const row of host.querySelectorAll('[data-dispatch-line]')){
   const input=row.querySelector('[data-dispatch-qty]');if(!input||!input.value.trim())continue;
   const raw=input.value.trim();
   if(!validQty(raw))throw Error('Dispatch Quantity must be a positive whole number.');
   if(BigInt(raw)>BigInt(row.dataset.remaining))throw Error(BigInt(row.dataset.readyReserved||'0')>0n?'Dispatch Quantity exceeds the quantity available here. Dispatch staged quantities from Ready to Ship.':'Dispatch Quantity exceeds the remaining confirmed quantity.');
   lines.push({purchase_order_line_id:row.dataset.dispatchLine,dispatched_qty:String(BigInt(raw)),batches:collectBatches(row,raw)});
  }
  if(!lines.length)throw Error('Enter a positive Dispatch Quantity for at least one line.');
  const dispatchDate=document.getElementById('factoryDispatchDate').value;
  if(!dispatchDate)throw Error('Enter the actual Dispatch Date.');
  const accepted=window.erpConfirm?await window.erpConfirm({title:'Confirm Factory Dispatch',message:`Record local dispatch and Batch Details for ${lines.length} PO line(s)? Warehouse will record the actual goods received separately.`,confirmText:'Confirm Dispatch',cancelText:'Cancel'}):window.confirm('Record this Factory dispatch and its Batch Details?');
  if(!accepted)return;
  busy=true;button.disabled=true;
  const response=await fetch(host.dataset.submitUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content??''},body:JSON.stringify({lines,dispatch_date:dispatchDate,remarks:document.getElementById('factoryDispatchRemarks').value,request_key:host.dataset.requestKey,state_token:host.dataset.stateToken})});
  const data=await response.json();if(!response.ok||!data.ok)throw Error(data.message||'Dispatch was not saved.');
  show(data.message);window.location.assign(data.redirect_url||window.location.href);
 }catch(error){show(error.message,true);}finally{busy=false;button.disabled=false;}
});
})();
