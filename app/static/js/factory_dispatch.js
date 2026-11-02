(() => {
'use strict';
const host=document.getElementById('factoryDispatch'),button=document.getElementById('factoryConfirmDispatch');
if(!host||!button)return;
let busy=false;
const box=document.getElementById('factoryDispatchMessage');
const show=(message,error=false)=>{box.hidden=false;box.textContent=message;box.className=`inline-message ${error?'is-error':'is-success'}`;};
button.addEventListener('click',async()=>{
 if(busy)return;
 try{
  const lines=[];
  for(const row of host.querySelectorAll('[data-dispatch-line]')){
   const input=row.querySelector('[data-dispatch-qty]');if(!input||!input.value.trim())continue;
   const raw=input.value.trim();
   if(!/^\d+$/.test(raw)||BigInt(raw)<=0n||BigInt(raw)>9223372036854775807n)throw Error('Dispatch Qty must be a positive whole number.');
   if(BigInt(raw)>BigInt(row.dataset.remaining))throw Error('Dispatch Qty exceeds the remaining confirmed quantity.');
   lines.push({purchase_order_line_id:row.dataset.dispatchLine,dispatched_qty:String(BigInt(raw))});
  }
  if(!lines.length)throw Error('Enter a positive Dispatch Qty for at least one line.');
  const dispatchDate=document.getElementById('factoryDispatchDate').value;
  if(!dispatchDate)throw Error('Enter the actual Dispatch Date.');
  const accepted=window.erpConfirm?await window.erpConfirm({title:'Confirm Factory Dispatch',message:`Record local dispatch for ${lines.length} PO line(s)? Warehouse will record the actual goods received separately.`,confirmText:'Confirm Dispatch',cancelText:'Cancel'}):window.confirm('Record this Factory dispatch?');
  if(!accepted)return;
  busy=true;button.disabled=true;
  const response=await fetch(host.dataset.submitUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content??''},body:JSON.stringify({lines,dispatch_date:dispatchDate,remarks:document.getElementById('factoryDispatchRemarks').value,request_key:host.dataset.requestKey,state_token:host.dataset.stateToken})});
  const data=await response.json();if(!response.ok||!data.ok)throw Error(data.message||'Dispatch was not saved.');
  show(data.message);window.location.assign(data.redirect_url||window.location.href);
 }catch(error){show(error.message,true);}finally{busy=false;button.disabled=false;}
});
})();
