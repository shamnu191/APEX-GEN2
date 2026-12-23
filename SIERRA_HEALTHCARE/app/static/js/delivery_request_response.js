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
  const showError=(msg='')=>{[error,document.getElementById('deliveryRequestCancelError'),changesError,document.getElementById('warehouseRejectError')].filter(Boolean).forEach(node=>{node.textContent=msg;node.hidden=!msg;});};
  let committed=false;
  async function refreshRequest(id){
    const view=document.querySelector('[data-requester-view]');
    if(!view || view.dataset.requesterView!==id)return;
    const x=scrollX,y=scrollY;
    const open=new Set(Array.from(view.querySelectorAll('details[open][id]'),e=>e.id));
    const read=async()=>{
      const response=await fetch(location.href,{credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true});
      if(!response.ok)throw Error();
      const replacement=new DOMParser().parseFromString(await response.text(),'text/html').querySelector('[data-requester-view]');
      if(replacement?.dataset.requesterView!==id || replacement.dataset.requestState!=='CANCELLED')throw Error();
      // A stale/event-driven read must not discard a draft in another editor.
      for(const old of view.querySelectorAll('form[id],dialog[id]')){
        if(old===cancelForm || cancelForm?.contains(old))continue;
        const copy=replacement.querySelector('#'+CSS.escape(old.id));
        if(copy && old.querySelector('textarea,input,select'))copy.replaceWith(old);
      }
      for(const section of replacement.querySelectorAll('details[id]'))section.open=open.has(section.id);
      replacement.querySelectorAll('script').forEach(s=>s.remove());
      if(view.isConnected){view.replaceWith(replacement);window.scrollTo(x,y);}
    };
    try{await read();}catch(_){
      try{await read();}catch(_){
        const notice=document.createElement('p'),retry=document.createElement('button');
        notice.className='controlled-notice';notice.role='status';
        notice.textContent='Cancellation saved. Unable to refresh request details. ';
        retry.type='button';retry.className='btn btn-secondary';retry.textContent='Retry refresh';
        retry.onclick=()=>{notice.remove();refreshRequest(id);};
        notice.append(retry);view.prepend(notice);
      }
    }
  }
  const post=async(url,payload,button,successFallback)=>{
    if(!url||busy||committed)return;
    const cancelling=url===cancelUrl;
    if(cancelling)cancelReason.readOnly=true;
    showError('');busy=true;
    const buttons=[...document.querySelectorAll('.request-response-section button,.request-cancel-section button,#requestWarehouseChanges,#warehouseChangesForm button')];
    const previous=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);
    try{
      const r=await fetch(url,{method:'POST',headers,credentials:'same-origin',body:JSON.stringify({...payload,version:window.DELIVERY_OFFER_VERSION,workflow_cycle:Number(window.DELIVERY_REQUEST_CYCLE||1)})});
      const data=await r.json().catch(()=>null);
      if(!data||!r.ok||data.ok===false)throw new Error(data?.error||'Unable to save this action. Reload to check your session and the current response.');
      if(cancelling){
        committed=true;
        window.ApexWorkspaceSwitch?.markClean(cancelForm.querySelector('form'));
        cancelForm.close();
        const view=document.querySelector('[data-requester-view]');
        view?.querySelectorAll('.request-cancel-section,.request-response-section,[data-delivery-start],#requestWarehouseChanges').forEach(el=>el.hidden=true);
        view?.querySelectorAll('[data-delivery-status]').forEach(el=>window.ApexDeliveryStatus0208?.apply(el,data,'Cancelled'));
        window.erpPhase4?.toast?.(data.message||successFallback);
        const id=String(data.request_id||view.dataset.requesterView);
        document.dispatchEvent(new CustomEvent('apex:delivery-action-updated',{detail:{...data,request_id:id,status:'CANCELLED'}}));
        document.dispatchEvent(new CustomEvent('apex:delivery-request-changed',{detail:{id}}));
        await refreshRequest(id);
      }else{
        window.erpPhase4?.toast?.(data.message||successFallback);
        location.reload();
      }
    }catch(e){showError(e.message);}
    finally{busy=false;if(cancelling&&!committed)cancelReason.readOnly=false;if(!committed)buttons.forEach((b,i)=>b.disabled=previous[i]);}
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
  document.getElementById('cancelDeliveryRequest')?.addEventListener('click',()=>{if(cancelForm&&!committed){showError('');cancelForm.showModal();cancelReason.focus();}});
  document.getElementById('closeCancelDeliveryRequest')?.addEventListener('click',()=>{if(!busy)cancelForm.close();});
  cancelForm?.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
  cancelForm?.addEventListener('close',()=>{
    if(committed)return;
    cancelReason.value='';showError('');
    window.ApexWorkspaceSwitch?.markClean(cancelForm.querySelector('form'));
  });
  document.getElementById('deliveryRequestCancellation')?.addEventListener('submit',e=>{
    e.preventDefault();
    const value=cancelReason?.value.trim()||'';
    if(!value){showError('Cancellation Reason is required.');cancelReason?.focus();return;}
    post(cancelUrl,{cancellation_reason:value},e.currentTarget,'Delivery Request cancelled.');
  });
})();
