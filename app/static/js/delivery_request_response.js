(()=>{
  'use strict';
  const responseUrl=window.DELIVERY_OFFER_RESPONSE_URL||'';
  const cancelUrl=window.DELIVERY_REQUEST_CANCEL_URL||'';
  const changesUrl=window.DELIVERY_CHANGES_URL||'';
  if(!responseUrl&&!cancelUrl&&!changesUrl)return;
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const headers={'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':csrf};
  const error=document.getElementById('deliveryOfferResponseError');
  const changesForm=document.getElementById('warehouseChangesForm');
  const changesError=document.getElementById('warehouseChangesError');
  let busy=false;
  const rejectForm=document.getElementById('deliveryOfferRejectForm');
  const rejectReason=document.getElementById('deliveryOfferRejectReason');
  const cancelForm=document.getElementById('deliveryRequestCancelForm');
  const cancelReason=document.getElementById('deliveryRequestCancelReason');
  const showError=(msg='')=>{[error,changesError].filter(Boolean).forEach(node=>{node.textContent=msg;node.hidden=!msg;});};
  const post=async(url,payload,button,successFallback)=>{
    if(!url||busy)return;
    showError('');busy=true;
    const buttons=[...document.querySelectorAll('.request-response-section button,.request-cancel-section button,#requestWarehouseChanges,#warehouseChangesForm button')];
    const previous=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);
    try{
      const r=await fetch(url,{method:'POST',headers,credentials:'same-origin',body:JSON.stringify({...payload,version:window.DELIVERY_OFFER_VERSION})});
      const data=await r.json().catch(()=>({}));
      if(!r.ok||data.ok===false)throw new Error(data.error||'Unable to save this action.');
      window.erpPhase4?.toast?.(data.message||successFallback);
      location.reload();
    }catch(e){showError(e.message);}
    finally{busy=false;buttons.forEach((b,i)=>b.disabled=previous[i]);}
  };
  document.getElementById('requestWarehouseChanges')?.addEventListener('click',()=>{showError('');changesForm.showModal();document.getElementById('warehouseChangesRemarks').focus();});
  document.getElementById('closeWarehouseChanges')?.addEventListener('click',()=>{changesForm.close();showError('');});
  document.getElementById('sendWarehouseChanges')?.addEventListener('click',e=>{const remarks=document.getElementById('warehouseChangesRemarks').value.trim();if(!remarks)return showError('Requested Changes remarks are required.');post(changesUrl,{remarks},e.currentTarget,'Changes requested.');});
  document.getElementById('acceptDeliveryOffer')?.addEventListener('click',e=>{
    if(window.DELIVERY_HAS_SUGGESTIONS){
      if(!changesForm||!changesUrl)return showError('Request verified Warehouse stock before approval.');
      document.getElementById('warehouseChangesRemarks').value='Please verify the suggested alternatives, select eligible batches and locations, and resubmit the stock proposal. Suggested quantities are not approved for Booking until that stock is validated.';
      changesForm.showModal();document.getElementById('warehouseChangesRemarks').focus();return;
    }
    post(responseUrl,{action:'ACCEPT',rejection_reason:null},e.currentTarget,'Warehouse response accepted.');
  });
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
