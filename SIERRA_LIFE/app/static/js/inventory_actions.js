/* One exact Inventory transaction dialog; fresh server quantities authorize each save. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const sameOrigin = value => { const url = new URL(value, location.href); if (url.origin !== location.origin) throw Error('Invalid stock action.'); return url; };
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  let active;
  async function open(options) {
    if (active?.busy) return;
    active?.close();
    const previousFocus = document.activeElement;
    const dialog = document.createElement('div');
    dialog.id = 'inventoryExactActionModal'; dialog.className = 'erp-modal open';
    dialog.setAttribute('role','dialog'); dialog.setAttribute('aria-modal','true'); dialog.setAttribute('aria-labelledby','inventoryExactActionTitle');
    dialog.innerHTML = `<div class="erp-modal-backdrop" data-stock-close></div><div class="erp-modal-card inventory-exact-action-card"><header class="erp-modal-header"><div><p class="eyebrow">Inventory · Exact stock control</p><h2 id="inventoryExactActionTitle">Batch action</h2></div><button type="button" class="modal-close-button" aria-label="Close stock action" data-stock-close>×</button></header><form id="inventoryExactActionForm"><div class="erp-modal-body"><p id="inventoryExactIdentity" class="ar-note">Checking current stock…</p><div id="inventoryExactError" class="modal-error" role="alert" hidden></div><label class="detail-field"><span>Action</span><select id="inventoryExactMode" disabled></select></label><p id="inventoryExactScope" class="ar-note"></p><label class="detail-field detail-wide"><span>Reason *</span><textarea id="inventoryExactReason" rows="3" maxlength="2000" required></textarea></label></div><footer class="erp-modal-footer"><span id="inventoryExactResult" role="status"></span><div class="modal-footer-actions"><button type="button" class="btn btn-ghost" data-stock-close>Cancel</button><button type="submit" class="btn btn-danger" id="inventoryExactSubmit" disabled>Confirm</button></div></footer></form></div>`;
    document.body.append(dialog); document.body.classList.add('modal-open');
    const get = id => dialog.querySelector(`#inventoryExact${id === 'Form' ? 'ActionForm' : id === 'Title' ? 'ActionTitle' : id}`);
    const lifecycleEvents=['apex:workspace-access-revoked','apex:workspace-transition-start','pagehide'];
    const state = {busy:false, retired:false, context:null, turn:0, controller:null, submitController:null, token:crypto.randomUUID(), close}; active = state;
    function close(force=false) { if(state.busy&&force!==true)return;state.retired=true;state.turn++;state.controller?.abort();if(force===true)state.submitController?.abort();state.context=null;dialog.remove();document.removeEventListener('keydown',keyHandler,true);lifecycleEvents.forEach(type=>window.removeEventListener(type,retire));if(!document.querySelector('.erp-modal.open'))document.body.classList.remove('modal-open');if(force!==true&&previousFocus?.isConnected)previousFocus.focus();if(active===state)active=null; }
    function retire(){close(true);}
    function error(message) { get('Error').textContent=message;get('Error').hidden=!message; }
    function modeChanged() {
      get('Scope').textContent='Applies to every position of this exact receipt. No stock quantity will change.';
      get('Title').textContent=get('Mode').value==='unflag'?'Unflag Batch':'Flag Batch';
      get('Submit').textContent='Confirm '+get('Title').textContent;
      get('Submit').disabled=state.busy || state.context.stock_removed;
    }
    async function load(page=1) {
      state.controller?.abort();state.controller=new AbortController();const turn=++state.turn;
      get('Submit').disabled=true;get('Mode').disabled=true;error('');
      try {
        const url=sameOrigin(options.url);url.searchParams.set('page',String(page));url.searchParams.set('per_page','1');
        if(options.positionId)url.searchParams.set('position_id',String(options.positionId));
        const response=await fetch(url.href,{credentials:'same-origin',cache:'no-store',signal:state.controller.signal,headers:{Accept:'application/json'},erpSkipLoading:true});
        if(active!==state || turn!==state.turn)return;
        if(response.redirected || [401,403].includes(response.status)){retire();window.erpPhase4?.toast?.('Access changed. Reopen Inventory after your permissions are verified.');return;}
        const data=await response.json();if(!response.ok || !data.ok)throw Error(data.message || `Stock action is unavailable (${response.status}).`);
        if(active!==state || turn!==state.turn)return;
        if(options.receiptId && String(data.receipt_id)!==String(options.receiptId))throw Error('The stock receipt does not match the selection.');
        state.context=data;
        get('Identity').textContent=`${data.item_code} · Batch ${data.batch} · Receipt #${data.receipt_id} (${data.inventory_ref}) · MFG ${data.mfg_date || '—'} · EXP ${data.exp_date || '—'}`;
        get('Mode').innerHTML=`<option value="${data.flagged?'unflag':'flag'}">${data.flagged?'Unflag Batch':'Flag Batch'}</option>`;
        get('Mode').disabled=false;
        modeChanged();get('Reason').focus();
      }catch(cause){if(cause.name!=='AbortError' && active===state)error(cause.message || 'Current stock could not be checked. Reopen this action.');}
    }
    async function submit(event) {
      event.preventDefault();if(state.busy || !state.context)return;
      error('');const mode=get('Mode').value, reason=get('Reason').value.trim();if(!reason)return error('A reason is required.');
      const data={reason,request_id:state.token};let url=state.context.flag_url;
      if(mode==='unflag'){data.remark=reason;url=state.context.unflag_url;}
      state.busy=true;get('Submit').disabled=true;get('Result').textContent='Saving…';
      const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),45000);state.submitController=controller;
      try{
        const response=await fetch(sameOrigin(url).href,{method:'POST',credentials:'same-origin',cache:'no-store',signal:controller.signal,headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrf()},body:JSON.stringify(data)});
        if(active!==state || state.retired)return;
        if(response.redirected || [401,403].includes(response.status)){retire();window.erpPhase4?.toast?.('Access changed. Reopen Inventory after your permissions are verified.');return;}
        const result=await response.json();if(!response.ok || !result.ok)throw Error(result.message || `Stock action failed (${response.status}).`);
        if(active!==state || state.retired)return;
        state.busy=false;close();
        window.erpPhase4?.toast?.(result.message);
        document.dispatchEvent(new CustomEvent('apex:inventory-updated',{detail:result}));
        try { await options.onUpdated?.(result); } catch { window.erpPhase4?.toast?.('Stock saved. Reopen the selected record to update its displayed Qty.'); }
      }catch(cause){if(active===state){get('Result').textContent='';error(cause.name==='AbortError'?'The result could not be confirmed. Retry the same action to safely check its result; your entries and original action identity are retained.':cause.message);}}
      finally{clearTimeout(timer);state.busy=false;if(state.submitController===controller)state.submitController=null;if(active===state)get('Submit').disabled=false;}
    }
    function keyHandler(event){if(active!==state)return;if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();close();}if(event.key==='Tab'){const nodes=[...dialog.querySelectorAll('button,input,select,textarea')].filter(node=>!node.disabled&&!node.closest('[hidden]'));const first=nodes[0],last=nodes.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus();}}}
    dialog.querySelectorAll('[data-stock-close]').forEach(button=>button.addEventListener('click',close));
    get('Mode').addEventListener('change',modeChanged);
    get('Form').addEventListener('submit',submit);document.addEventListener('keydown',keyHandler,true);
    lifecycleEvents.forEach(type=>window.addEventListener(type,retire));
    await load();
  }
  window.ApexInventoryActions={open};
})();
