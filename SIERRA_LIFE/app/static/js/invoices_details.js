(()=>{
  const page=document.getElementById('invoiceDetailPage');if(!page)return;
  const enable=document.getElementById('invoiceEnableEdit'),actions=document.getElementById('invoiceDetailEditActions'),save=document.getElementById('invoiceDetailSave'),cancel=document.getElementById('invoiceDetailCancel'),error=document.getElementById('invoiceDetailError');
  const receipt=document.getElementById('invoiceDetailReceipt'),asn=document.getElementById('invoiceDetailAsn'),gr=document.getElementById('invoiceDetailGr'),sus=document.getElementById('invoiceDetailSus'),paid=document.getElementById('invoiceDetailPaid'),payment=document.getElementById('invoiceDetailPaymentDate'),remarks=document.getElementById('invoiceDetailRemarks'),reason=document.getElementById('invoiceDetailEditReason');
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  let initial={};
  const snapshot=()=>({receipt:receipt?.value||'no',asn_number:asn?.value||'',gr_number:gr?.value||'',sus_number:sus?.value||'',paid:paid?.value||'no',payment_date:payment?.value||'',remarks:remarks?.value||''});
  const setEditing=on=>{[asn,gr,sus,payment,remarks].forEach(el=>{if(el)el.readOnly=!on;});[receipt,paid].forEach(el=>{if(el)el.disabled=!on;});if(actions)actions.hidden=!on;if(enable)enable.hidden=on;syncPayment(on);};
  const syncPayment=editing=>{const isPaid=paid?.value==='yes';if(payment){payment.disabled=!(editing&&isPaid);payment.readOnly=!(editing&&isPaid);if(!isPaid&&editing)payment.value='';}};
  const showError=msg=>{if(error){error.textContent=msg||'';error.hidden=!msg;}};
  initial=snapshot();setEditing(false);paid?.addEventListener('change',()=>syncPayment(true));
  enable?.addEventListener('click',()=>{initial=snapshot();setEditing(true);reason.value='';showError('');});
  cancel?.addEventListener('click',()=>{receipt.value=initial.receipt;asn.value=initial.asn_number;gr.value=initial.gr_number;sus.value=initial.sus_number;paid.value=initial.paid;payment.value=initial.payment_date;remarks.value=initial.remarks;setEditing(false);showError('');});
  save?.addEventListener('click',async()=>{showError('');const payload={...snapshot(),reason:reason?.value.trim()||''};save.disabled=true;try{const r=await fetch(page.dataset.updateUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json',...(csrf?{'X-CSRFToken':csrf}:{})},body:JSON.stringify(payload)});const data=await r.json().catch(()=>({}));if(!r.ok||data.ok===false)throw new Error(data.error||'Unable to update Invoice.');location.reload();}catch(e){showError(e.message);save.disabled=false;}});
})();
