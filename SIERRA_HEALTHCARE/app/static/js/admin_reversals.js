/* Admin preview/confirmation only. No client-side business calculation or storage. */
(() => {
 'use strict';
 const root=document.getElementById('adminReversalReview');if(!root)return;
 const $=id=>document.getElementById(id),modal=$('adminReversalModal');
 let token=null,busy=false,expiresAt=0;
 const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!=null)e.textContent=String(text);if(cls)e.className=cls;return e;};
 const text=value=>value===null||value===undefined?'Not Set':typeof value==='boolean'?(value?'Yes':'No'):String(value);
 const error=message=>{$('adminReversalError').textContent=message||'';$('adminReversalError').hidden=!message;};
 const open=()=>{modal.classList.add('open');modal.setAttribute('aria-hidden','false');window.apexModalSystem?.sync();};
 const close=()=>{if(busy)return;modal.classList.remove('open');modal.setAttribute('aria-hidden','true');token=null;$('adminReversalPassword').value='';$('adminReversalAgreement').checked=false;window.apexModalSystem?.sync();};
 modal.querySelectorAll('[data-reversal-close]').forEach(el=>el.addEventListener('click',close));
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&modal.classList.contains('open')&&!busy){e.preventDefault();close();}});
 async function post(url,body){
  const response=await fetch(url,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','Accept':'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify(body)});
  let data;try{data=await response.json();}catch(_){throw new Error('The server response was unavailable. Review Action History before retrying.');}
  if(!response.ok||!data.ok){const e=new Error(data.message||'The operation was not completed.');e.refresh=!!data.refresh_preview;throw e;}return data;
 }
 function render(p){
  const box=$('adminReversalImpact');box.replaceChildren();
  const callout=node('div',undefined,'reversal-callout'),badge=node('span',p.state_label,'reversal-state');badge.dataset.state=p.state;callout.append(badge,node('p',p.message));box.append(callout);
  box.append(node('p',`${p.reference||'Selected record'} · ${p.summary||''}`,'reversal-note'));
  if(p.changes?.length){const wrap=node('div',undefined,'table-wrap'),table=node('table',undefined,'erp-table reversal-diff'),head=node('thead'),hr=node('tr');['Affected field / line','Current','Proposed'].forEach(x=>hr.append(node('th',x)));head.append(hr);table.append(head);const body=node('tbody');p.changes.forEach(c=>{const tr=node('tr');tr.append(node('td',c.label),node('td',text(c.current)),node('td',text(c.proposed)));body.append(tr);});table.append(body);wrap.append(table);box.append(wrap);}
  for(const effect of p.effects||[])box.append(node('p',effect,'reversal-note'));
  for(const dep of p.dependencies||[]){const row=node('p',`${dep.reference||'Related activity'} — ${dep.summary||''}`,'reversal-note');if(dep.url){const a=node('a',' View related action');a.href=dep.url;row.append(a);}box.append(row);}
  if(p.correction_url){const a=node('a','Open Existing Correction Workflow','btn btn-secondary');a.href=p.correction_url;box.append(a);}
  const ready=p.state==='can_revert'&&!!p.preview_token;token=ready?p.preview_token:null;expiresAt=Date.now()+Number(p.expires_in||300)*1000;
  $('adminReversalConfirmation').hidden=!ready;$('adminConfirmReversal').hidden=!ready;$('adminReversalConfirmation').reset();
 }
 $('adminPreviewReversal')?.addEventListener('click',async()=>{
  if(busy)return;busy=true;$('adminPreviewReversal').disabled=true;error('');
  try{const data=await post(root.dataset.previewUrl,{});render(data.preview);open();}
  catch(e){$('adminReversalNotice').hidden=false;$('adminReversalNotice').textContent=e.message;}
  finally{busy=false;$('adminPreviewReversal').disabled=false;}
 });
 $('adminConfirmReversal')?.addEventListener('click',async()=>{
  if(busy||!token)return;
  if(Date.now()>=expiresAt){error('Preview expired. Close this dialog and request a fresh preview.');token=null;return;}
  if(!$('adminReversalConfirmation').reportValidity())return;
  const payload={preview_token:token,reason:$('adminReversalReason').value,confirmed:$('adminReversalAgreement').checked,current_password:$('adminReversalPassword').value};
  busy=true;$('adminConfirmReversal').disabled=true;$('adminReversalProgress').textContent='Validating and applying…';error('');
  // Clear the DOM immediately. Do not persist password or preview in web storage.
  $('adminReversalPassword').value='';
  try{const data=await post(root.dataset.confirmUrl,payload);payload.current_password='';busy=false;close();$('adminReversalNotice').hidden=false;$('adminReversalNotice').textContent=data.message;const a=node('a',' Review updated history','btn btn-secondary');a.href=data.history_url;$('adminReversalNotice').append(a);$('adminPreviewReversal').disabled=true;}
  catch(e){payload.current_password='';error(e.message);if(e.refresh){token=null;$('adminConfirmReversal').disabled=true;}}
  finally{busy=false;$('adminConfirmReversal').disabled=!token;$('adminReversalProgress').textContent='';}
 });
})();
