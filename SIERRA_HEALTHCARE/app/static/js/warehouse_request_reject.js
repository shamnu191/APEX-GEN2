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
    return [`apexWarehouseDraft:healthcare:${actor}:${id}:${version}`, `apexWarehouseDraft:${actor}:${id}:${version}`];
  };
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
    reason.value = '';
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
    if (!message) {
      showError('Please enter a reason for rejecting this Delivery Request.');
      reason.focus(); return;
    }
    if (message.length > 2000) { showError('Rejection Reason must be 2,000 characters or fewer.'); reason.focus(); return; }
    busy = true; confirm.disabled = true; cancel.disabled = true; reason.readOnly = true;
    try {
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      const response = await fetch(active.drqUrl, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
        body: JSON.stringify({ rejection_reason: message }),
      });
      const type = response.headers.get('content-type') || '';
      const payload = type.includes('application/json') ? await response.json().catch(() => null) : null;
      if (!response.ok || !payload || payload.ok !== true) {
        const fallback = response.status === 409 ? 'The request status changed. Reload to review the latest decision.'
          : response.status === 403 ? 'Your Warehouse permission or CSRF session is no longer valid. Reload and try again.'
          : response.status === 401 ? 'Please sign in again before rejecting this request.'
          : `The rejection failed (HTTP ${response.status}). No success was recorded in this view.`;
        throw new Error(payload?.error || fallback);
      }
      try { draftKeys.forEach(key => storage()?.removeItem(key)); } catch (_) { /* server status still blocks the old draft */ }
      dialog.close();
      window.erpPhase4?.toast?.(payload.message || 'Delivery Request rejected by Warehouse.');
      if (Array.isArray(payload.warnings) && payload.warnings.length) {
        window.erpPhase4?.toast?.(payload.warnings.join(' '), 'warning');
      }
      const queueRow = [...document.querySelectorAll('tr[data-drq-request-id]')]
        .find(row => row.dataset.drqRequestId === String(payload.request_id));
      if (queueRow) {
        const badge = queueRow.querySelector('.warehouse-status-action');
        if (badge) {
          badge.textContent = payload.status_label;
          badge.dataset.requestStatus = payload.status;
          badge.classList.remove('status-tone-info', 'status-tone-warning', 'status-tone-success', 'status-tone-neutral');
          badge.classList.add('status-tone-danger');
          badge.setAttribute('aria-label', `View request ${payload.request_ref}: ${payload.status_label}`);
        }
        queueRow.querySelector('[data-drq-reject-trigger]')?.remove();
        document.dispatchEvent(new CustomEvent('apex:warehouse-request-rejected', { detail: payload }));
      } else {
        // The full-width detail page is server-rendered and has no partial
        // detail update contract; reload it only after a confirmed commit.
        location.reload();
      }
    } catch (exc) {
      showError(exc?.message || 'Unable to reject this Delivery Request. Check the server status and try again.');
    } finally {
      busy = false; confirm.disabled = false; cancel.disabled = false; reason.readOnly = false;
    }
  });
})();
