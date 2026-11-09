(() => {
 'use strict';
 const start=()=>{
  const button=document.getElementById('factoryDeleteDispatch'),dialog=document.getElementById('factoryDeleteDispatchDialog');
  const host=document.getElementById('factoryDispatchDetails'),form=document.getElementById('factoryDeleteDispatchForm');
  if(!button||!dialog||!host||!form)return;
  const reason=document.getElementById('factoryDeleteDispatchReason'),password=document.getElementById('factoryDeleteDispatchPassword');
  const submit=document.getElementById('factoryDeleteDispatchConfirm'),error=document.getElementById('factoryDeleteDispatchError');
  let busy=false;
  const close=()=>{if(busy)return;window.erpPhase4?.setModal(dialog,false);password.value='';button.focus();};
  button.addEventListener('click',()=>{error.hidden=true;reason.value='';password.value='';window.erpPhase4?.setModal(dialog,true);reason.focus();});
  dialog.querySelectorAll('[data-factory-delete-close]').forEach(node=>node.addEventListener('click',close));
  dialog.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close();}});
  form.addEventListener('submit',async event=>{
   event.preventDefault();if(busy||!form.reportValidity())return;
   busy=true;submit.disabled=true;error.hidden=true;
   try{
    const result=await window.erpPhase4.fetchJson(host.dataset.deleteUrl,{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({reason:reason.value,password:password.value})});
    password.value='';window.location.assign(result.redirect_url||window.location.href);
   }catch(exc){error.textContent=exc.message||'Dispatch was not cancelled.';error.hidden=false;}
   finally{busy=false;submit.disabled=false;}
  });
 };
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
