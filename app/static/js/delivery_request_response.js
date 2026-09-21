(()=>{
  'use strict';
  const responseUrl=window.DELIVERY_OFFER_RESPONSE_URL||'';
  const cancelUrl=window.DELIVERY_REQUEST_CANCEL_URL||'';
  if(!responseUrl&&!cancelUrl)return;
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const headers={'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':csrf};
  const error=document.getElementById('deliveryOfferResponseError');
  const rejectForm=document.getElementById('deliveryOfferRejectForm');
  const rejectReason=document.getElementById('deliveryOfferRejectReason');
  const cancelForm=document.getElementById('deliveryRequestCancelForm');
  const cancelReason=document.getElementById('deliveryRequestCancelReason');
  const showError=(msg='')=>{if(error){error.textContent=msg;error.hidden=!msg;}};
  const post=async(url,payload,button,successFallback)=>{
    if(!url)return;
    showError('');
    button.disabled=true;
    try{
      const r=await fetch(url,{method:'POST',headers,credentials:'same-origin',body:JSON.stringify(payload)});
      const data=await r.json().catch(()=>({}));
      if(!r.ok||data.ok===false)throw new Error(data.error||'Unable to save this action.');
      window.erpPhase4?.toast?.(data.message||successFallback);
      location.reload();
    }catch(e){showError(e.message);button.disabled=false;}
  };
  document.getElementById('acceptDeliveryOffer')?.addEventListener('click',e=>post(responseUrl,{action:'ACCEPT',rejection_reason:null},e.currentTarget,'Warehouse response accepted.'));
  document.getElementById('rejectDeliveryOffer')?.addEventListener('click',()=>{if(rejectForm){rejectForm.hidden=false;rejectReason?.focus();}});
  document.getElementById('cancelRejectDeliveryOffer')?.addEventListener('click',()=>{if(rejectForm)rejectForm.hidden=true;if(rejectReason)rejectReason.value='';showError('');});
  document.getElementById('confirmRejectDeliveryOffer')?.addEventListener('click',e=>{
    const value=rejectReason?.value.trim()||'';
    if(!value){showError('Rejection Reason is required.');rejectReason?.focus();return;}
    post(responseUrl,{action:'REJECT',rejection_reason:value},e.currentTarget,'Warehouse response rejected.');
  });
  document.getElementById('cancelDeliveryRequest')?.addEventListener('click',()=>{if(cancelForm){cancelForm.hidden=false;cancelReason?.focus();}});
  document.getElementById('closeCancelDeliveryRequest')?.addEventListener('click',()=>{if(cancelForm)cancelForm.hidden=true;if(cancelReason)cancelReason.value='';showError('');});
  document.getElementById('confirmCancelDeliveryRequest')?.addEventListener('click',e=>{
    const value=cancelReason?.value.trim()||'';
    if(!value){showError('Cancellation Reason is required.');cancelReason?.focus();return;}
    post(cancelUrl,{cancellation_reason:value},e.currentTarget,'Delivery Request cancelled.');
  });
})();
