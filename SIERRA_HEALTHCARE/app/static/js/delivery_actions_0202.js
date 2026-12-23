/* Shared Healthcare delivery cancellation UI; authoritative transitions stay on the server. */
(() => {
  'use strict';
  if(window.ApexDeliveryActions0202)return;
  window.ApexDeliveryActions0202=true;
  const dialog=document.getElementById('deliveryCancelDialog0202');
  if(!dialog)return;
  const form=dialog.querySelector('form'),reason=form.elements.reason,error=dialog.querySelector('[role="alert"]'),submit=form.querySelector('[type="submit"]');
  let source=null,busy=false;
  const address=value=>{const u=new URL(value,location.href);if(u.origin!==location.origin||!/^https?:$/.test(u.protocol))throw Error('The cancellation address is invalid.');return u.href;};
  const showError=message=>{error.textContent=message;error.hidden=false;};
  const exactJSON=raw=>JSON.parse(raw.replace(/"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,token=>/^-?\d{16,}$/.test(token)?JSON.stringify(token):token));
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-delivery-cancel]');
    if(button){event.preventDefault();if(busy)return;source=button;error.hidden=true;reason.value='';dialog.querySelector('[data-delivery-cancel-description]').textContent='Cancel '+(button.dataset.deliveryReference||'this delivery')+' and release its eligible stock commitments. This action requires a reason.';dialog.showModal();reason.focus();}
    if(event.target.closest('[data-delivery-cancel-close]')&&!busy)dialog.close();
  });
  dialog.addEventListener('close',()=>{if(!busy){reason.value='';window.ApexWorkspaceSwitch?.markClean(form);}});
  dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!source)return;
    const value=reason.value.trim();if(!value){showError('Enter a Cancellation Reason.');reason.focus();return;}
    error.hidden=true;busy=true;submit.disabled=true;submit.textContent='Cancelling…';reason.readOnly=true;
    try{
      const response=await fetch(address(source.dataset.deliveryCancelUrl),{method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({reason:value})});
      const type=response.headers.get('Content-Type')||'';
      if(!type.includes('application/json'))throw Error(response.status===401||response.status===403?'Your session expired or you do not have permission. Sign in again and retry.':'Cancellation could not be completed (HTTP '+response.status+'). Your reason has been kept.');
      const data=exactJSON(await response.text());
      if(!response.ok||data.ok!==true)throw Error(data.message||data.error||'Cancellation could not be completed (HTTP '+response.status+').');
      window.ApexWorkspaceSwitch?.markClean(form);
      dialog.close();
      const article=source.closest('[data-request-id],[data-schedule-record]');
      article?.querySelectorAll('[data-delivery-status]').forEach(node=>{window.ApexDeliveryStatus0208?.apply(node,data,'Cancelled');});
      article?.querySelectorAll('[data-delivery-start],[data-delivery-cancel]').forEach(node=>node.remove());
      // Full request details retain the committed reason alongside their history.
      if(article?.classList.contains('ar-detail-page')&&data.cancellation_reason){
        let saved=article.querySelector('[data-delivery-cancellation-result]');
        if(!saved){saved=document.createElement('section');saved.className='controlled-notice';saved.dataset.deliveryCancellationResult='';article.querySelector('.drq-summary-0202')?.after(saved);}
        const title=document.createElement('strong');title.textContent='Delivery Cancelled';
        const text=document.createElement('p');text.textContent=data.cancellation_reason;
        saved.replaceChildren(title,text);
        const history=article.querySelector('#warehouseMessages');
        if(history&&!history.querySelector('[data-delivery-cancel-history]')){
          const entry=document.createElement('p');entry.dataset.deliveryCancelHistory='';
          entry.textContent=['Delivery cancelled',data.cancelled_by,data.cancelled_at,data.cancellation_reason].filter(Boolean).join(' · ');const heading=history.querySelector('summary');if(heading)heading.after(entry);else history.append(entry);
        }
      }
      const notice=document.querySelector('[data-delivery-action-notice]');if(notice){notice.textContent=data.message||'Delivery cancelled.';notice.hidden=false;}
      document.dispatchEvent(new CustomEvent('apex:delivery-action-updated',{detail:data}));
    }catch(failure){showError(failure.message||'Cancellation failed. Your reason has been kept.');}
    finally{busy=false;submit.disabled=false;submit.textContent='Confirm Cancellation';reason.readOnly=false;}
  });
})();
