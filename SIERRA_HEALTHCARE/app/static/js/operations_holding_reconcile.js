(() => {
  'use strict';
  const button=document.getElementById('oshReviewReconcile');if(!button)return;
  const cfg=JSON.parse(document.getElementById('oshConfig').textContent),$=id=>document.getElementById(id);
  const storage=window.ApexWorkspaceStorage?.session||sessionStorage,key=`holding-reconcile:${cfg.actor}:${cfg.holding_id}`;
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  let review=null,pending=null,busy=false;
  const token=()=>{const a=crypto.getRandomValues(new Uint8Array(16));a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128;const s=[...a].map(n=>n.toString(16).padStart(2,'0')).join('');return `${s.slice(0,8)}-${s.slice(8,12)}-${s.slice(12,16)}-${s.slice(16,20)}-${s.slice(20)}`;};
  async function api(path,body){const r=await fetch(`${cfg.base}/${cfg.holding_id}${path}`,{credentials:'same-origin',method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-CSRFToken':csrf}:{},...(body?{body:JSON.stringify(body)}:{})});const d=await r.json();if(!r.ok||!d.ok){const e=new Error(d.message||'Reconciliation could not be verified.');e.notApplied=d.not_applied;throw e;}return d;}
  const error=e=>$('oshReconcileError').textContent=e.message;
  button.onclick=async()=>{if(busy||pending)return;try{busy=true;const d=await api('/reconcile/preview');review=d.review;$('oshReconcileRows').replaceChildren();for(const row of review.rows){const tr=document.createElement('tr');for(const value of [row.item+' / '+row.batch,row.current_location,row.original_location,row.quantity,row.movement_reference]){const td=document.createElement('td');td.textContent=value;tr.append(td);}tr.children[3].className='osh-number';$('oshReconcileRows').append(tr);}$('oshReconcile').hidden=false;$('oshReconcileReason').disabled=false;$('oshReconcileVerified').disabled=false;$('oshReconcile').scrollIntoView({block:'center'});}catch(e){$('oshReconcile').hidden=false;error(e);}finally{busy=false;}};
  $('oshReconcileConfirm').onclick=async()=>{if(busy)return;try{
    if(!pending){if(!review)throw new Error('Review the current physical positions first.');if(!$('oshReconcileVerified').checked)throw new Error('Verify the physical return before confirmation.');const reason=$('oshReconcileReason').value.trim();if(!reason)throw new Error('A reconciliation reason is required.');pending={idempotency_key:token(),review_hash:review.review_hash,physical_return_verified:true,reason};storage.setItem(key,JSON.stringify(pending));}
    busy=true;$('oshReconcileConfirm').disabled=true;$('oshReconcileReason').disabled=true;$('oshReconcileVerified').disabled=true;
    await api('/reconcile',pending);storage.removeItem(key);pending=null;location.reload();
  }catch(e){if(e.notApplied){storage.removeItem(key);pending=null;review=null;$('oshReconcileConfirm').textContent='Confirm Physical Return';}else if(pending)$('oshReconcileConfirm').textContent='Retry Saved Reconciliation';error(e);}finally{busy=false;$('oshReconcileConfirm').disabled=false;}};
  try{pending=JSON.parse(storage.getItem(key)||'null');if(pending){$('oshReconcile').hidden=false;$('oshReconcileReason').value=pending.reason;$('oshReconcileReason').disabled=true;$('oshReconcileVerified').checked=true;$('oshReconcileVerified').disabled=true;$('oshReconcileConfirm').textContent='Retry Saved Reconciliation';}}catch(e){error(new Error('Saved reconciliation could not be read. Preserve this tab before another submission.'));$('oshReconcileConfirm').disabled=true;}
})();
