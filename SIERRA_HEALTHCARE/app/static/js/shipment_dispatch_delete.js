/* The existing Shipment detail supplies authorization and the exact target. */
(() => {
 'use strict';
 const start=()=>{
  const primary=document.getElementById('shipmentDetailsModal'), button=document.getElementById('shipmentDeleteDispatch');
  const dialog=document.getElementById('shipmentDeleteDispatchDialog'), form=document.getElementById('shipmentDeleteDispatchForm');
  if(!primary||!button||!dialog||!form)return;
  const reason=document.getElementById('shipmentDeleteReason'),password=document.getElementById('shipmentDeletePassword');
  const submit=document.getElementById('shipmentDeleteConfirm'),error=document.getElementById('shipmentDeleteError');
  let current=null,busy=false;
  const close=()=>{if(busy)return;window.erpPhase4?.setModal(dialog,false);password.value='';button.focus();};
  primary.addEventListener('apex:shipment-details',event=>{
   current=event.detail;button.hidden=!current?.can_delete_dispatch||!current?.delete_dispatch_url;
  });
  button.addEventListener('click',()=>{
   if(busy||!current?.can_delete_dispatch||!current?.delete_dispatch_url)return;
   reason.value='';password.value='';error.hidden=true;
   document.getElementById('shipmentDeleteSummary').textContent=`${current.dispatch_ref} · ${current.shipment_ref} · ${(current.po_refs||[]).join(' · ')}`;
   window.erpPhase4?.setModal(dialog,true);reason.focus();
  });
  dialog.querySelectorAll('[data-shipment-delete-close]').forEach(node=>node.addEventListener('click',close));
  dialog.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close();}});
  form.addEventListener('submit',async event=>{
   event.preventDefault();if(busy||!current?.delete_dispatch_url||!form.reportValidity())return;
   busy=true;submit.disabled=true;error.hidden=true;
   try{
    const result=await window.erpPhase4.fetchJson(current.delete_dispatch_url,{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({reason:reason.value,password:password.value})});
    password.value='';window.erpPhase4.setModal(dialog,false);window.erpPhase4.setModal(primary,false);
    window.erpPhase4.successReload(result.message);
   }catch(exc){error.textContent=exc.message||'Dispatch was not cancelled. Refresh and try again.';error.hidden=false;}
   finally{busy=false;submit.disabled=false;}
  });
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
