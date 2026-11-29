window.ApexASNReviewMount=function(root){
  'use strict';
  if(root.dataset.reviewReady)return;root.dataset.reviewReady='1';
  const button=root.querySelector('[data-asn-review]');if(!button)return;
  const $=id=>root.querySelector('#'+id),dialog=$('asnReviewDialog'),reason=$('asnReviewReason'),confirm=$('asnReviewConfirm'),error=$('asnReviewError'),data=JSON.parse(root.dataset.asnData);
  const key=`apex:asn-review:${root.dataset.actor}:${data.id}`;let pending=null,busy=false;
  try{pending=JSON.parse(sessionStorage.getItem(key)||'null');}catch(_){}
  function controls(){confirm.disabled=busy||!reason.value.trim();reason.disabled=busy||!!pending;confirm.textContent=pending?'Retry Confirmation':'Confirm Not Delivered';}
  button.onclick=()=>{reason.value=pending?.reason||'';error.hidden=true;controls();dialog.showModal();reason.focus();};
  reason.oninput=controls;dialog.querySelector('[data-review-back]').onclick=()=>{if(!busy)dialog.close();};dialog.oncancel=e=>{if(busy)e.preventDefault();};
  confirm.onclick=async()=>{if(confirm.disabled)return;busy=true;
    pending=pending||{snapshot:data.snapshot,reason:reason.value.trim(),confirmed:true,request_key:[...crypto.getRandomValues(new Uint8Array(16))].map(x=>x.toString(16).padStart(2,'0')).join('')};
    sessionStorage.setItem(key,JSON.stringify(pending));controls();
    try{const response=await fetch(root.dataset.base+'/review',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content},body:JSON.stringify(pending)});
      const result=await response.json();if(!response.ok||result.ok===false){if(result.not_applied){pending=null;sessionStorage.removeItem(key);}throw Error(result.message||'Review could not be confirmed.');}
      sessionStorage.removeItem(key);pending=null;dialog.close();await window.ApexASNRefresh(root);
    }catch(e){error.textContent=e.message;error.hidden=false;}finally{busy=false;controls();}
  };
};
