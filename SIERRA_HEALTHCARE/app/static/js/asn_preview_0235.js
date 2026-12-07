(() => {
  'use strict';
  const requestKey=()=>{const bytes=crypto.getRandomValues(new Uint8Array(16));return [...bytes].map(x=>x.toString(16).padStart(2,'0')).join('');};
  let mountedRoot=null;
  function mount(){if(mountedRoot&&!mountedRoot.isConnected){mountedRoot._asnAbort?.abort();mountedRoot._asnLineAbort?.abort();mountedRoot=null;}for(const root of document.querySelectorAll('[data-asn-editor]')){
    mountedRoot=root;window.ApexASNLinePagesMount?.(root);window.ApexASNReviewMount?.(root);window.ApexASNClosureMount?.(root);window.ApexASNEditorMount?.(root);window.ApexBusinessDates?.mount(root);
    if(root.dataset.reopenReady)continue;root.dataset.reopenReady='1';
    const button=root.querySelector('[data-asn-reopen]');if(!button)continue;
    const modal=root.querySelector('#asnReopenDialog'),reason=root.querySelector('#asnReopenReason'),status=root.querySelector('#asnReopenStatus'),date=root.querySelector('#asnReopenDate'),confirm=root.querySelector('#asnReopenConfirm'),error=root.querySelector('#asnReopenError');
    let busy=false,pending=null;const data=JSON.parse(root.dataset.asnData),key=`apex:asn-reopen:${root.dataset.actor}:${data.id}`;
    try{pending=JSON.parse(sessionStorage.getItem(key)||'null');}catch(_){}
    function controls(){confirm.disabled=busy||!['New','Approved'].includes(status.value)||!reason.value.trim()||!date.value||date.value<=window.ApexBusinessDates.today();status.disabled=busy||!!pending;reason.disabled=busy||!!pending;date.disabled=busy||!!pending;confirm.textContent=pending?'Retry Re-Open':'Confirm Re-Open';}
    button.onclick=()=>{status.value=pending?.status||'';reason.value=pending?.reason||'';date.value=pending?.delivery_date||'';error.hidden=true;controls();modal.showModal();reason.focus();};
    status.onchange=controls;reason.oninput=controls;date.oninput=controls;date.onchange=controls;
    modal.querySelector('[data-reopen-back]').onclick=()=>{if(!busy)modal.close();};modal.oncancel=e=>{if(busy)e.preventDefault();};
    confirm.onclick=async()=>{if(confirm.disabled)return;busy=true;
      pending=pending||{snapshot:data.snapshot,status:status.value,reason:reason.value.trim(),delivery_date:date.value,request_key:requestKey()};sessionStorage.setItem(key,JSON.stringify(pending));controls();
      try{const response=await fetch(root.dataset.base+'/reopen',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content},body:JSON.stringify(pending)});const value=await response.json();if(!response.ok||value.ok===false){if(value.not_applied){pending=null;sessionStorage.removeItem(key);}throw Error(value.message||'ASN could not be reopened.');}sessionStorage.removeItem(key);location.reload();}
      catch(e){error.textContent=e.message;error.hidden=false;}finally{busy=false;controls();}
    };
  }}
  window.ApexASNRefresh=async root=>{
    if(!root.hasAttribute('data-asn-quick')){location.reload();return;}
    const id=JSON.parse(root.dataset.asnData).id,container=root.closest('[data-schedule-record]').parentElement;
    if(root.closest('#deliverySchedule')&&window.ApexSchedule0271){
      if(!await window.ApexSchedule0271.refreshRecord('asn:'+id))throw Error('Saved successfully. Reload the selected schedule to see its current status.');
      return;
    }
    const response=await fetch(root.dataset.base+'/preview',{credentials:'same-origin',cache:'no-store'});
    if(!response.ok)throw Error('Saved successfully. Refresh the selected ASN to load its latest values.');
    const html=await response.text();if(!root.isConnected)return;
    const template=document.createElement('template');template.innerHTML=html;
    if(template.content.querySelector('script')||template.content.querySelector('[data-schedule-record]')?.dataset.scheduleRecord!=='asn:'+id)throw Error('Unexpected refreshed preview.');
    const scroll=container.scrollTop;container.replaceChildren(template.content);mount();container.scrollTop=scroll;
    // Refresh only server-rendered queue contents, retaining filters, page and selected preview.
    const page=await fetch(location.href,{credentials:'same-origin',cache:'no-store'});if(!page.ok)return;
    const doc=new DOMParser().parseFromString(await page.text(),'text/html');
    for(const selector of ['[data-workflow="asn-list"] .wf-queue','#scheduleRecords']){
      const old=document.querySelector(selector),fresh=doc.querySelector(selector);if(!old||!fresh)continue;
      old.replaceChildren(...fresh.childNodes);
      old.querySelectorAll('[data-asn-id],[data-schedule-id]').forEach(card=>{const active=(card.dataset.asnId===id||card.dataset.scheduleId==='asn:'+id);card.setAttribute('aria-pressed',String(active));card.classList.toggle('is-selected',active);});
    }
    for(const selector of ['.wf-queue-frame [data-apex-pagination]','#deliverySchedule [data-apex-pagination]','.schedule-queue-head .aw-badge','#opsBookingTable tbody','[data-asn-status-counts]']){
      const old=document.querySelector(selector),fresh=doc.querySelector(selector);if(old&&fresh)old.replaceWith(fresh);
    }
    document.dispatchEvent(new Event('apex:queue-ready'));
  };
  for(const e of ['DOMContentLoaded','apex:asn-preview-ready'])document.addEventListener(e,mount);mount();
})();

// Additional history batches stay local to the selected ASN disclosure.
document.addEventListener('click', event => {
 const button=event.target.closest('[data-asn-history-next]');if(!button)return;
 event.preventDefault();const target=document.createElement('div');
 target.id=button.id+'-page';target.dataset.apexLazyUrl=button.dataset.asnHistoryNext;
 target.dataset.apexLazyContext='none';button.replaceWith(target);window.ApexLazySections?.scan();
});
