/* Sierra Healthcare Warehouse direct DRQ rejection (not requester offer rejection). */
(() => {
  'use strict';
  const dialog = document.getElementById('warehouseRequestRejectDialog');
  if (!dialog) return;
  const form = document.getElementById('warehouseRequestRejectForm');
  const reason = document.getElementById('drqRejectReason');
  const error = document.getElementById('drqRejectError');
  const warning = document.getElementById('drqRejectDraftWarning');
  const confirm = document.getElementById('drqRejectConfirm');
  const cancel = document.getElementById('drqRejectCancel');
  const set = (id, value) => { document.getElementById(id).textContent = value || '—'; };
  let active = null, busy = false, draftKeys = [];
  const storage = () => window.ApexWorkspaceStorage?.session || null;
  const showError = text => { error.textContent = text || ''; error.hidden = !text; };
  const makeKeys = info => {
    const actor = info.drqActor, id = info.drqId, version = info.drqVersion || '0';
    if (Number(info.drqCycle || 1) > 1) return [`apexWarehouseDraft:healthcare:${actor}:${id}:${version}:cycle-${info.drqCycle}`];
    return [`apexWarehouseDraft:healthcare:${actor}:${id}:${version}`, `apexWarehouseDraft:${actor}:${id}:${version}`];
  };
  const delivered = document.getElementById('drqDelivered');
  const fields = document.getElementById('drqDeliveredFields');
  const invoice = document.getElementById('drqDeliveryInvoice'), day=document.getElementById('drqActualDate');
  const remarks = document.getElementById('drqDeliveryRemarks');
  function updateMode(){
    const on=delivered.checked;
    set('warehouseRequestRejectTitle',on?'Mark as Delivered':'Reject Delivery Request');
    document.getElementById('drqRejectExplanation').hidden=on;
    document.getElementById('drqRejectReasonWrap').hidden=on;
    reason.disabled=on; reason.required=!on;
    fields.hidden=!on;
    for(const input of [invoice,day,remarks])input.disabled=!on;
    warning.textContent=on?'Confirming delivery discards this request’s unsent preparation draft.':
      'Rejecting this request will invalidate its unsent Warehouse preparation draft. No stock is reserved by the browser draft.';
    confirm.textContent=on?'Confirm Delivered':'Confirm Rejection';
    confirm.classList.toggle('btn-danger',!on);
    confirm.classList.toggle('btn-primary',on);
    showError('');
  }
  delivered.addEventListener('change',updateMode);
  function validDate(value){
    if(!/^[0-9]{2}-[0-9]{2}-[0-9]{4}$/.test(value))return false;
    const [d,m,y]=value.split('-').map(Number), test=new Date(0);
    test.setUTCFullYear(y,m-1,d);
    return y>0 && test.getUTCFullYear()===y && test.getUTCMonth()===m-1 && test.getUTCDate()===d;
  }
  function open(trigger) {
    if (busy) return;
    const info = trigger.dataset;
    if (!/^\d+$/.test(info.drqId || '') || !info.drqUrl) return;
    active = { ...info };
    draftKeys = makeKeys(info);
    set('drqRejectRef', info.drqRef);
    set('drqRejectType', info.drqType);
    set('drqRejectRequester', info.drqRequester);
    set('drqRejectPo', info.drqPo);
    set('drqRejectStatus', info.drqStatus);
    showError('');
    form.reset(); delivered.checked=false; updateMode();
    let hasDraft = false;
    try { hasDraft = draftKeys.some(key => Boolean(storage()?.getItem(key))); } catch (_) { /* no browser draft */ }
    warning.hidden = !hasDraft;
    dialog.showModal();
    reason.focus();
  }
  document.addEventListener('click', event => {
    const trigger = event.target.closest?.('[data-drq-reject-trigger]');
    if (trigger) { event.preventDefault(); open(trigger); }
  });
  cancel.addEventListener('click', () => { if (!busy) dialog.close(); });
  dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!active || busy) return;
    const message = reason.value.trim();
    showError('');
    const manual=delivered.checked;
    const action=manual?{action:'delivered',invoice_number:invoice.value.trim(),delivery_date:day.value.trim(),remarks:remarks.value.trim()}:{rejection_reason:message};
    if(manual && !(action.invoice_number || action.delivery_date || action.remarks)){
      showError('Enter an invoice number, a delivery date or remarks.');invoice.focus();return;
    }
    if(manual && action.delivery_date && !validDate(action.delivery_date)){
      showError('Enter a valid delivery date in DD-MM-YYYY format.');day.focus();return;
    }
    if (!manual && !message) {
      showError('Please enter a reason for rejecting this Delivery Request.');
      reason.focus(); return;
    }
    if (!manual && message.length > 2000) { showError('Rejection Reason must be 2,000 characters or fewer.'); reason.focus(); return; }
    delivered.disabled=true;
    for(const input of [invoice,day,remarks])input.readOnly=true;
    busy = true; confirm.disabled = true; cancel.disabled = true; reason.readOnly = true;
    try {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const response = await fetch(active.drqUrl, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify({ ...action, workflow_cycle: Number(active.drqCycle || 1) }),
      });
      const type = response.headers.get('content-type') || '';
      const payload = type.includes('application/json') ? await response.json().catch(() => null) : null;
      if (!response.ok || !payload || payload.ok !== true) {
        const fallback = response.status === 409 ? 'The request status changed. Reload to review the latest decision.'
          : response.status === 403 ? 'Your Warehouse permission or CSRF session is no longer valid. Reload and try again.'
          : response.status === 401 ? 'Please sign in again before responding.'
          : `The response failed (HTTP ${response.status}). No success was recorded in this view.`;
        throw new Error(payload?.error || fallback);
      }
      try { draftKeys.forEach(key => storage()?.removeItem(key)); } catch (_) { /* server status still blocks the old draft */ }
      window.ApexWorkspaceSwitch?.markClean(form);
      dialog.close();
      if(manual){
        window.erpPhase4?.toast?.(payload.message);
        document.dispatchEvent(new CustomEvent('apex:manual-delivery',{detail:payload}));
        return;
      }
      window.erpPhase4?.toast?.(payload.message || 'Delivery Request rejected by Warehouse.');
      if (Array.isArray(payload.warnings) && payload.warnings.length) {
        window.erpPhase4?.toast?.(payload.warnings.join(' '), 'warning');
      }
      const queueRow = [...document.querySelectorAll('tr[data-drq-request-id]')]
        .find(row => row.dataset.drqRequestId === String(payload.request_id));
      if (queueRow) {
        const badge = queueRow.querySelector('[data-layout-column="status"] .status-badge, .warehouse-status-action');
        if (badge) {
          window.ApexDeliveryStatus0208?.apply(badge, payload, 'Rejected by Warehouse');
          badge.dataset.requestStatus = payload.status;
        }
        queueRow.querySelector('[data-drq-reject-trigger]')?.remove();
        document.dispatchEvent(new CustomEvent('apex:warehouse-request-rejected', { detail: payload }));
      } else {
        // The full-width detail page is server-rendered and has no partial
        // detail update contract; reload it only after a confirmed commit.
        location.reload();
      }
    } catch (exc) {
      showError(exc?.message || 'Unable to save the Warehouse response. Check the server status and try again.');
    } finally {
      delivered.disabled=false;
      for(const input of [invoice,day,remarks])input.readOnly=false;
      busy = false; confirm.disabled = false; cancel.disabled = false; reason.readOnly = false;
    }
  });
})();
