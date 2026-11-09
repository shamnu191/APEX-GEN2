/* First-stage decisions only. Permissions/version come from the scoped detail route. */
(()=>{
  'use strict';
  const node=(tag,css,text)=>{const n=document.createElement(tag);n.className=css||'';if(text)n.textContent=text;return n;};
  window.ApexDeliveryApprovalPreview={mount(detail,config,isCurrent){
    const footer=detail.querySelector('.ar-detail-footer');if(!footer)return;
    const full=footer.querySelector('a');if(full)full.className='btn btn-secondary';
    let busy=false;
    const error=node('div','ar-error');error.hidden=true;error.setAttribute('role','alert');footer.before(error);
    const controls=[];
    const fail=text=>{error.textContent=text;error.hidden=false;error.scrollIntoView({block:'nearest'});};
    const save=async(action,remarks='')=>{
      if(busy||!isCurrent())return;
      busy=true;controls.forEach(b=>b.disabled=true);error.hidden=true;
      try{
        const target=new URL(config.url,location.origin);if(target.origin!==location.origin)throw Error('Invalid approval endpoint.');
        const response=await fetch(target,{method:'POST',credentials:'same-origin',headers:{Accept:'application/json',
          'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]')?.content||''},
          body:JSON.stringify({version:config.version,action,remarks})});
        const data=await response.json().catch(()=>null);
        if(!response.ok||!data?.ok){
          if(response.status===409){
            fail(data?.error||'This request changed. Reload before making a decision.');
            const retry=node('button','btn btn-secondary','Reload Review');retry.type='button';retry.onclick=()=>location.reload();error.append(retry);
            return; // Keep stale decisions disabled until the authoritative version is reloaded.
          }
          throw Error(data?.error||'The decision was not saved. Retry after checking your connection.');
        }
        location.reload();
      }catch(exc){fail(exc.message);busy=false;controls.forEach(b=>b.disabled=false);}
    };
    const reject=()=>{
      if(busy||!isCurrent())return;
      const modal=node('div','erp-modal drq-preview-reject');modal.setAttribute('role','dialog');modal.setAttribute('aria-modal','true');modal.setAttribute('aria-labelledby','drqPreviewRejectTitle');
      modal.innerHTML='<div class="erp-modal-backdrop" data-close></div><div class="erp-modal-card"><header class="erp-modal-header"><h2 id="drqPreviewRejectTitle">Reject Original Request</h2><button type="button" class="modal-close-button" data-close aria-label="Close">×</button></header><form><div class="erp-modal-body"><p data-reference></p><label class="form-field"><span>Rejection Reason *</span><textarea name="remarks" rows="3" maxlength="2000" required></textarea></label></div><footer class="erp-modal-footer"><button type="button" class="btn btn-secondary" data-close>Cancel</button><button type="submit" class="btn btn-danger">Confirm Rejection</button></footer></form></div>';
      modal.querySelector('[data-reference]').textContent=detail.querySelector('h2')?.textContent||'';
      document.body.append(modal);
      const close=()=>{window.erpPhase4.setModal(modal,false);modal.remove();};
      modal.querySelectorAll('[data-close]').forEach(b=>b.onclick=close);
      modal.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();close();}});
      modal.querySelector('form').onsubmit=e=>{e.preventDefault();const input=modal.querySelector('textarea'),reason=input.value.trim();if(!reason){input.setCustomValidity('Enter a rejection reason.');input.reportValidity();return;}close();save('REJECT',reason);};
      modal.querySelector('textarea').oninput=e=>e.target.setCustomValidity('');
      window.erpPhase4.setModal(modal,true);modal.querySelector('textarea').focus();
    };
    for(const action of ['APPROVE','REJECT']){
      if(!config.actions.includes(action))continue;
      const button=node('button',`btn ${action==='APPROVE'?'btn-primary':'btn-danger'}`,action==='APPROVE'?'Approve':'Reject');button.type='button';button.dataset.previewApproval=action;controls.push(button);footer.insertBefore(button,full);
      button.onclick=async()=>{
        if(busy||!isCurrent())return;
        if(action==='REJECT'){reject();return;}
        const accepted=await window.erpConfirm({title:'Approve Original Request',message:`Approve ${detail.querySelector('h2')?.textContent||'this request'} for Warehouse preparation?`,confirmText:'Approve Request'});
        if(accepted&&isCurrent())save('APPROVE');
      };
    }
  }};
})();
