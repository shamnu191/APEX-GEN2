/* 0161: server-ordered queues; never sort only the visible browser page. */
(() => {
 'use strict';
 const configNode=document.getElementById('apexQueueSortConfig');
 if(!configNode)return;
 const config=JSON.parse(configNode.textContent);
 if(!config)return;
 let changing=false;
 // Send each change with the version returned by the preceding save. These
 // writes run independently of the server-side results refresh.
 let saving=Promise.resolve();
 async function saveOrder(order){
  try{
   const response=await fetch(config.save_url,{
    method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',erpSkipLoading:true,
    headers:{'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]')?.content||''},
    body:JSON.stringify({endpoint:config.endpoint,order,version:config.version}),signal:AbortSignal.timeout(8000)
   });
   if(!response.ok)return;
   const result=await response.json();
   if(result.ok&&Number.isSafeInteger(result.preference?.version))config.version=result.preference.version;
  }catch(_){ /* The selected URL still applies when preferences are unavailable. */ }
 }
 // Reset pagination only. An explicitly selected record/deep link stays intentional.
 const clearKeys=['page','po_page','invoice_page','item_page','invoice_item_page'];
 function nextURL(value){const u=new URL(location.href);u.searchParams.set('queue_order',value);clearKeys.forEach(k=>u.searchParams.delete(k));u.searchParams.set('page','1');return u;}
 function preserveForms(){document.querySelectorAll('#apexMainContent form[method=get]').forEach(form=>{let hidden=form.querySelector('input[name=queue_order]');if(!hidden){hidden=document.createElement('input');hidden.type='hidden';hidden.name='queue_order';form.append(hidden);}hidden.value=new URL(location.href).searchParams.get('queue_order')||config.order;if(config.order==='custom')hidden.remove();});}
 function mount(){
  const main=document.getElementById('apexMainContent');if(!main)return;
  const host=main.querySelector('.ar-queue-head,.aw-index-head,.aw-index-header,.aw-index > header,.aw-index > .aw-panel-head');
  const fallback=config.endpoint==='tasks.list_tasks'?main.querySelector('.task-filterbar,.panel-head,.toolbar,.hero-actions'):null;
  const target=host||fallback;if(!target||target.querySelector('[data-queue-order]'))return;target.classList.add('apex-queue-sort-head');
  const label=document.createElement('label');label.className='apex-queue-order';label.title='Sort by creation date; existing workflow priority is preserved';
  const select=document.createElement('select');select.dataset.queueOrder='true';select.setAttribute('aria-label','Record order');
  for(const [value,text] of [['newest','Newest'],['oldest','Oldest']]){const option=document.createElement('option');option.value=value;option.textContent=text;select.append(option);}if(config.order==='custom'){const custom=document.createElement('option');custom.value='';custom.textContent='Custom sort';custom.disabled=true;custom.hidden=true;select.prepend(custom);}select.value=new URL(location.href).searchParams.get('queue_order')||(config.order==='custom'?'':config.order);label.append(select);target.append(label);preserveForms();
  main.querySelectorAll('form[method=get] [name=sort]').forEach(input=>input.addEventListener('change',()=>{input.form?.querySelector('input[name=queue_order]')?.remove();}));
  select.addEventListener('change',async()=>{
   if(changing)return;changing=true;select.disabled=true;const order=select.value;
   saving=saving.then(()=>saveOrder(order));
   try{
    if(window.ApexResults?.supports()){
     const ok=await window.ApexResults.refresh(nextURL(order));
     if(ok){config.order=order;preserveForms();}else select.value=config.order;
    }else{
     await saving;
     location.assign(nextURL(order).href);
    }
   }finally{changing=false;select.disabled=false;}
  });
 }
 document.addEventListener('DOMContentLoaded',mount);
 document.addEventListener('apex:queue-ready',mount);
 document.addEventListener('apex:invoice-results-updated',mount);
 mount();
 window.ApexQueueSort=Object.freeze({mount});
})();
