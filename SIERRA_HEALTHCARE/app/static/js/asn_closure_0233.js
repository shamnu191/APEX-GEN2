window.ApexASNClosureMount=function(root){
  'use strict';
  if(!root||root.dataset.ApexASNClosureMount)return;root.dataset.ApexASNClosureMount='1';
  const $=id=>root.querySelector('#'+id),base=root.dataset.base,data=JSON.parse(root.dataset.asnData);
  const key=`apex:asn-closure:${root.dataset.actor}:${data.id}`,csrf=document.querySelector('meta[name="csrf-token"]')?.content;
  try{const notice=sessionStorage.getItem(key+':notice');if(notice){$('asnNotice').textContent=notice;$('asnNotice').hidden=false;sessionStorage.removeItem(key+':notice');}}catch(_){}
  const modal=$('asnClosureModal');if(!modal)return;
  const names={Cancelled:['Confirm Cancellation','Reason for Cancellation','Enter the reason for cancelling this ASN...','Confirm Cancellation'],
    'Not Delivered':['Confirm Not Delivered Status','Reason for Non-Delivery','Enter the reason why this ASN was not delivered...','Confirm Not Delivered'],
    Rejected:['Confirm Rejection','Reason for Rejection','Enter the reason why this ASN was rejected...','Confirm Rejection']};
  let state=null,token=null,busy=false,pending=null;
  function controls(){
    $('asnClosureConfirm').disabled=busy||!token||!$('asnClosureReason').value.trim();
    $('asnClosureConfirm').textContent=busy?'Processing…':pending?'Retry Confirmation':(names[state]?.[3]||'Confirm');
    $('asnClosureReason').disabled=busy||!!pending;
    modal.querySelectorAll('[data-closure-back]').forEach(b=>b.disabled=busy);
  }
  function showError(text){$('asnClosureError').textContent=text;$('asnClosureError').hidden=false;}
  async function api(path,body){
    const response=await fetch(base+path,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(body)});
    let result;try{result=await response.json();}catch(_){throw Error('The result could not be confirmed. Retry Confirmation to check the same transaction.');}
    if(!response.ok||result.ok===false){const e=Error(result.message||'This ASN could not be closed.');e.notApplied=result.not_applied===true;throw e;}
    return result;
  }
  async function preview(){
    const result=await api('/closure-preview',{status:state});token=result.confirmation_token;
    for(const [id,k] of [['asnClosureQty','asn_qty'],['asnClosureStock','physical_qty'],['asnClosurePO','commitment_qty']])$(id).textContent=BigInt(String(result.impact[k])).toLocaleString();
  }
  function close(){
    if(busy)return;
    // A response may be lost after commit. Preserve only that exact confirmed
    // request for recovery; a dismissed, unconfirmed reason is never persisted.
    if(!pending)sessionStorage.removeItem(key);
    modal.close();token=null;state=null;$('asnClosureReason').value='';
    $('asnEditStatus').value=data.status;$('asnEditStatus').focus();
  }
  window.apexASNClosure={open:async status=>{
    state=status;token=null;pending=null;busy=true;$('asnClosureError').hidden=true;
    const n=names[state];$('asnClosureTitle').textContent=n[0];$('asnClosureQuestion').textContent=`Are you sure you want to mark this ASN as ${state}?`;
    $('asnClosureReasonLabel').textContent=n[1];$('asnClosureReason').placeholder=n[2];$('asnClosureReason').value='';
    for(const id of ['asnClosureQty','asnClosureStock','asnClosurePO'])$(id).textContent='…';
    try{const saved=JSON.parse(sessionStorage.getItem(key)||'null');if(saved&&saved.status===state){pending=saved;token=saved.confirmation_token;$('asnClosureReason').value=saved.reason;}}catch(_){}
    modal.showModal();controls();
    try{if(!pending)await preview();}catch(e){showError(e.message);}finally{busy=false;controls();$('asnClosureReason').focus();}
  }};
  modal.querySelectorAll('[data-closure-back]').forEach(b=>b.onclick=close);
  modal.addEventListener('cancel',e=>{e.preventDefault();close();});
  modal.addEventListener('click',e=>{if(e.target===modal){const r=modal.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close();}});
  $('asnClosureReason').oninput=controls;
  function requestKey(){const b=crypto.getRandomValues(new Uint8Array(16));const s=[...b].map(x=>x.toString(16).padStart(2,'0')).join('');return `${s.slice(0,8)}-${s.slice(8,12)}-${s.slice(12,16)}-${s.slice(16,20)}-${s.slice(20)}`;}
  $('asnClosureConfirm').onclick=async()=>{
    if(busy||$('asnClosureConfirm').disabled)return;
    if(!pending){pending={request_key:requestKey(),status:state,confirmed:true,confirmation_token:token,reason:$('asnClosureReason').value.trim()};sessionStorage.setItem(key,JSON.stringify(pending));}
    busy=true;controls();$('asnClosureError').hidden=true;
    try{
      const result=await api('/status',pending);sessionStorage.removeItem(key);sessionStorage.setItem(key+':notice',result.result.message);
      // Closure supersedes unsaved operational edits. They have not been posted.
      sessionStorage.removeItem(`apex:asn-update:${root.dataset.actor}:${data.id}`);
      window.dispatchEvent(new Event('apex:asn-closed'));await window.ApexASNRefresh(root);
    }catch(e){
      showError(e.message);
      if(e.notApplied){pending=null;sessionStorage.removeItem(key);token=null;
        try{await preview();showError(e.message+' Review the current quantities before confirming again.');}catch(refreshError){showError(refreshError.message);}
      }
    }finally{busy=false;controls();}
  };
};
