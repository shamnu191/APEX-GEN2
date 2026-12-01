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
  const cancelForm=document.getElementById('deliveryRequestCancelForm');
  const cancelReason=document.getElementById('deliveryRequestCancelReason');
  const showError=(msg='')=>{[error,changesError,document.getElementById('warehouseRejectError')].filter(Boolean).forEach(node=>{node.textContent=msg;node.hidden=!msg;});};
  const post=async(url,payload,button,successFallback)=>{
    if(!url||busy)return;
    showError('');busy=true;
    const buttons=[...document.querySelectorAll('.request-response-section button,.request-cancel-section button,#requestWarehouseChanges,#warehouseChangesForm button')];
    const previous=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);
    try{
      const r=await fetch(url,{method:'POST',headers,credentials:'same-origin',body:JSON.stringify({...payload,version:window.DELIVERY_OFFER_VERSION,workflow_cycle:Number(window.DELIVERY_REQUEST_CYCLE||1)})});
      const data=await r.json().catch(()=>null);
      if(!data||!r.ok||data.ok===false)throw new Error(data?.error||'Unable to save this action. Reload to check your session and the current response.');
      window.erpPhase4?.toast?.(data.message||successFallback);
      location.reload();
    }catch(e){showError(e.message);}
    finally{busy=false;buttons.forEach((b,i)=>b.disabled=previous[i]);}
  };
  document.getElementById('requestWarehouseChanges')?.addEventListener('click',()=>{showError('');changesForm.showModal();document.getElementById('warehouseChangesRemarks').focus();});
  document.getElementById('closeWarehouseChanges')?.addEventListener('click',()=>{changesForm.close();showError('');});
  document.getElementById('sendWarehouseChanges')?.addEventListener('click',e=>{
    const field=document.getElementById('warehouseChangesRemarks');
    const remarks=field.value.trim();
    if(!remarks){showError('Remarks are required to request changes.');field.focus();return;}
    if(!field.checkValidity()){field.reportValidity();return;}
    post(changesUrl,{remarks},e.currentTarget,'Changes requested.');
  });
  document.getElementById('acceptDeliveryOffer')?.addEventListener('click',e=>{
    if(window.DELIVERY_HAS_SUGGESTIONS){
      showError('Request verified Warehouse stock and batch details before approving this response.');return;
    }
    post(responseUrl,{action:'ACCEPT'},e.currentTarget,'Warehouse response approved.');
  });
  const rejectForm=document.getElementById('warehouseRejectForm');
  document.getElementById('rejectDeliveryOffer')?.addEventListener('click',()=>{showError('');rejectForm.showModal();document.getElementById('warehouseRejectReason').focus();});
  document.getElementById('closeWarehouseReject')?.addEventListener('click',()=>rejectForm.close());
  document.getElementById('sendWarehouseReject')?.addEventListener('click',e=>{const field=document.getElementById('warehouseRejectReason');const reason=field.value.trim();if(!reason){showError('Rejection reason is required.');field.focus();return;}if(!field.checkValidity()){field.reportValidity();return;}post(responseUrl,{action:'REJECT',rejection_reason:reason},e.currentTarget,'Warehouse response rejected.');});
  document.getElementById('cancelDeliveryRequest')?.addEventListener('click',()=>{if(cancelForm){cancelForm.hidden=false;cancelReason?.focus();}});
  document.getElementById('closeCancelDeliveryRequest')?.addEventListener('click',()=>{if(cancelForm)cancelForm.hidden=true;if(cancelReason)cancelReason.value='';showError('');});
  document.getElementById('confirmCancelDeliveryRequest')?.addEventListener('click',e=>{
    const value=cancelReason?.value.trim()||'';
    if(!value){showError('Cancellation Reason is required.');cancelReason?.focus();return;}
    post(cancelUrl,{cancellation_reason:value},e.currentTarget,'Delivery Request cancelled.');
  });
})();
