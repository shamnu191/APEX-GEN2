/* First-stage decisions only. The scoped detail route supplies permissions/version. */
(()=>{
  'use strict';
  if(window.ApexDeliveryApprovalPreview)return;
  const node=(tag,css,text)=>{const n=document.createElement(tag);n.className=css||'';if(text)n.textContent=text;return n;};
  window.ApexDeliveryApprovalPreview={mount(detail,config,isCurrent,callbacks={}){
    const footer=detail.querySelector('.ar-detail-footer');if(!footer||footer.dataset.approvalMounted)return;
    footer.dataset.approvalMounted='true';
    const full=footer.querySelector('[data-approval-full],a');if(full)full.className='btn btn-secondary btn-small';
    let busy=false,stale=false;
    const error=node('div','ar-error');error.id='drqApprovalError-'+config.requestId;error.hidden=true;error.setAttribute('role','alert');footer.before(error);
    const controls=[];
    const setBusy=value=>{busy=value;controls.forEach(button=>button.disabled=value||stale);};
    const fail=text=>{if(!isCurrent())return;error.replaceChildren(document.createTextNode(text+' '));error.hidden=false;};
    const reload=()=>{
      stale=true;setBusy(false);
      const retry=node('button','btn btn-secondary btn-small','Reload Review');retry.id='drqApprovalReload-'+config.requestId;retry.type='button';
      retry.onclick=()=>{if(!isCurrent()||retry.disabled)return;retry.disabled=true;callbacks.reload?.();};error.append(retry);
    };
    const save=async(action,remarks='')=>{
      if(!isCurrent()){setBusy(false);return;}
      error.hidden=true;const controller=new AbortController();let timedOut=false;
      const timer=setTimeout(()=>{timedOut=true;controller.abort();},30000);
      try{
        const target=new URL(config.url,location.origin);if(target.origin!==location.origin)throw Error('Invalid approval endpoint.');
        const response=await fetch(target,{method:'POST',credentials:'same-origin',signal:controller.signal,erpSkipLoading:true,
          headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]')?.content||''},
          body:JSON.stringify({version:config.version,action,remarks})});
        const data=await response.json().catch(()=>null);
        if(!response.ok||!data?.ok){
          if(response.status===409){fail(data?.error||'This request changed. Reload Review before making a decision.');if(isCurrent())reload();return;}
          throw Error(data?.error||'The decision was not saved. Retry after checking your connection.');
        }
        stale=true;setBusy(false);
        await callbacks.saved?.(data);
        if(isCurrent())window.erpPhase4?.toast?.('Original request decision saved.');
      }catch(exc){
        fail(timedOut?'The decision result could not be confirmed. Reload Review to check its current status.':exc.message);
        if(timedOut&&isCurrent())reload();else setBusy(false);
      }finally{clearTimeout(timer);}
    };
    const reasonDialog=action=>{
      const reject=action==='REJECT';
      const modal=node('div','erp-modal drq-preview-reject');modal.id='drqApprovalReason-'+config.requestId;
      modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');modal.setAttribute('aria-labelledby','drqApprovalReasonTitle');
      modal.innerHTML='<div class="erp-modal-backdrop" data-close></div><div class="erp-modal-card"><header class="erp-modal-header"><h2 id="drqApprovalReasonTitle"></h2><button id="drqApprovalReasonClose" type="button" class="modal-close-button" data-close aria-label="Close">×</button></header><form id="drqApprovalReasonForm"><div class="erp-modal-body"><p data-reference></p><label class="form-field" for="drqApprovalReason"><span data-reason-label></span><textarea id="drqApprovalReason" name="remarks" rows="3" maxlength="2000" required></textarea></label></div><footer class="erp-modal-footer"><button id="drqApprovalReasonCancel" type="button" class="btn btn-secondary" data-close>Cancel</button><button id="drqApprovalReasonConfirm" type="submit" class="btn btn-danger"></button></footer></form></div>';
      modal.querySelector('h2').textContent=reject?'Reject Original Request':'Send Back for Edit';
      modal.querySelector('[data-reason-label]').textContent=reject?'Rejection Reason *':'Required Corrections *';
      modal.querySelector('[type=submit]').textContent=reject?'Confirm Rejection':'Send Back for Edit';
      modal.querySelector('[data-reference]').textContent=detail.querySelector('h2')?.textContent||'';document.body.append(modal);
      const close=(release=true)=>{window.erpPhase4.setModal(modal,false);modal.remove();if(release)setBusy(false);};
      modal.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>close());
      modal.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();close();}});
      modal.querySelector('form').onsubmit=event=>{event.preventDefault();if(!isCurrent()){close();return;}const input=modal.querySelector('textarea'),reason=input.value.trim();if(!reason){input.setCustomValidity('Enter a reason.');input.reportValidity();return;}close(false);void save(action,reason);};
      modal.querySelector('textarea').oninput=event=>event.target.setCustomValidity('');
      window.erpPhase4.setModal(modal,true);modal.querySelector('textarea').focus();
    };
    for(const action of ['APPROVE','REJECT','RETURN']){
      if(!config.actions.includes(action))continue;
      const button=node('button','btn btn-small '+(action==='APPROVE'?'btn-primary':action==='REJECT'?'btn-danger':'btn-secondary'),action==='APPROVE'?'Approve':action==='REJECT'?'Reject':'Send Back for Edit');
      button.id='drqApprovalAction-'+config.requestId+'-'+action;button.type='button';button.dataset.previewApproval=action;controls.push(button);footer.insertBefore(button,full);
      button.onclick=async()=>{
        if(busy||stale||!isCurrent())return;setBusy(true);
        if(action!=='APPROVE'){reasonDialog(action);return;}
        try{
          const accepted=await window.erpConfirm({title:'Approve Original Request',message:`Approve ${detail.querySelector('h2')?.textContent||'this request'} for Warehouse preparation?`,confirmText:'Approve Request'});
          if(accepted&&isCurrent())await save('APPROVE');else setBusy(false);
        }catch(exc){fail(exc.message);setBusy(false);}
      };
    }
  }};
})();
