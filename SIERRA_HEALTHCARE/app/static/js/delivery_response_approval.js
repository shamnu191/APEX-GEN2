/* Warehouse response approval presentation. The owning backend determines the
   policy from the stock response; this control never grants an approval bypass. */
(() => {
  'use strict';
  const fingerprint = payload => {
    const value = {...payload};
    delete value.warehouse_reply_remarks;
    delete value.response_approval;
    return JSON.stringify(value);
  };
  window.ApexResponseApproval = Object.freeze({
    mount(config) {
      const root = document.getElementById('drqResponseApproval');
      if (!root) throw new Error('The response approval control is unavailable. Reload this page.');
      const checkbox = document.getElementById('drqApprovalRequired');
      const selected = document.getElementById('drqApprovalSelected');
      const reason = document.getElementById('drqApprovalReason');
      const selector = document.getElementById('drqSelectApprover');
      const retry = document.getElementById('drqRetryApproval');
      const dialog = document.getElementById('drqApproverDialog');
      const option = document.getElementById('drqOriginalRequesterOption');
      const submit = document.getElementById('submitGroupOffer');
      const owner = config.originalRequester || {};
      const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
      let sequence = 0, policy = null, validatedFingerprint = '', lastPayload = null, controller = null;

      function invalidate() {
        sequence++;
        controller?.abort(); controller = null;
        policy = null; validatedFingerprint = '';
        checkbox.checked = false; checkbox.indeterminate = false; checkbox.disabled = true;
        selected.hidden = true; selector.disabled = true; retry.hidden = true;
        root.dataset.approvalState = 'unvalidated';
        delete root.dataset.approvalMode; delete root.dataset.approverId;
        if (dialog.open) dialog.close();
        submit.disabled = true;
      }

      async function preview(payload) {
        invalidate();
        lastPayload = payload;
        const token = sequence;
        const expectedFingerprint = fingerprint(payload);
        controller = new AbortController();
        checkbox.indeterminate = true;
        reason.textContent = 'Checking response approval…';
        root.dataset.approvalState = 'checking';
        try {
          if (!config.approvalPreviewUrl) throw new Error('The response approval check is unavailable. Reload this page.');
          const response = await fetch(config.approvalPreviewUrl, {
            method: 'POST', credentials: 'same-origin', signal: controller.signal,
            headers: {'Accept':'application/json','Content-Type':'application/json','X-CSRFToken':csrf},
            body: JSON.stringify(payload)
          });
          if (!(response.headers.get('content-type') || '').includes('application/json')) throw new Error('Your session may have expired. Sign in again and retry.');
          const data = await response.json();
          if (!response.ok || data.ok === false) {
            if (data.line_errors?.length) document.dispatchEvent(new CustomEvent('apex:warehouse-context-error', {detail:data}));
            throw new Error(data.error || data.message || 'The response approval requirements could not be checked.');
          }
          if (token !== sequence) return false;
          const required = data.approval_required === true;
          if (typeof data.approval_required !== 'boolean' || !['REQUESTER','EXACT_ORIGINAL','UNABLE_ONLY'].includes(data.mode)) throw new Error('The response approval result is incomplete. Check again.');
          if (required && (!data.approver || String(data.approver.id) !== String(owner.id) || !data.approver.name || data.allowed_approvers?.length !== 1 || String(data.allowed_approvers[0].id) !== String(owner.id))) throw new Error('The original requester could not be confirmed. Reload this request.');
          policy = data; validatedFingerprint = expectedFingerprint;
          checkbox.indeterminate = false; checkbox.checked = required;
          root.dataset.approvalState = required ? 'required' : 'automatic';
          root.dataset.approvalMode = data.mode;
          reason.textContent = data.reason;
          if (required) {
            root.dataset.approverId = String(data.approver.id);
            document.querySelectorAll('[data-drq-selected-approver]').forEach(node => { node.textContent = data.approver.name; node.dataset.approverId = String(data.approver.id); });
            option.value = String(data.approver.id); option.checked = true;
            selected.hidden = false; selector.disabled = false;
          } else {
            delete root.dataset.approverId;
            selected.hidden = true; selector.disabled = true;
          }
          submit.disabled = false;
          return true;
        } catch (error) {
          if (token !== sequence || error.name === 'AbortError') return false;
          policy = null; validatedFingerprint = '';
          checkbox.indeterminate = false; checkbox.checked = false;
          selected.hidden = true; selector.disabled = true; submit.disabled = true;
          root.dataset.approvalState = 'error';
          reason.textContent = error.message;
          retry.hidden = false;
          return false;
        } finally {
          if (token === sequence) controller = null;
        }
      }

      selector.addEventListener('click', () => {
        if (!policy?.approval_required) return;
        option.checked = true;
        dialog.showModal();
      });
      document.getElementById('drqConfirmApprover').addEventListener('click', () => {
        if (!policy?.approval_required) return;
        option.checked = true;
        dialog.close('confirmed');
        selector.focus();
      });
      document.getElementById('drqCancelApprover').addEventListener('click', () => dialog.close('cancelled'));
      retry.addEventListener('click', () => { if (lastPayload) preview(lastPayload); });
      invalidate();
      return Object.freeze({
        preview, invalidate,
        coverage() { return policy?.coverage || null; },
        attach(payload) {
          if (!policy || validatedFingerprint !== fingerprint(payload)) throw new Error('Review this response to confirm its current approval requirements before sending.');
          return {...payload, response_approval:{approval_required:policy.approval_required, approver_user_id:policy.approval_required ? String(policy.approver.id) : null}};
        }
      });
    }
  });
})();
