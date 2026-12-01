(() => {
  'use strict';
  if (window.ApexDeliveryReopening) return;
  window.ApexDeliveryReopening = true;
  const find = (host, key) => host.querySelector(`[data-drq-reopen-${key}]`);
  function valid(dialog) {
    const reason = find(dialog, 'reason');
    const dates = find(dialog, 'dates');
    let ready = Boolean(reason?.value.trim());
    if (dates) {
      const range = find(dialog, 'date-mode').value === 'RANGE';
      const from = find(dialog, 'date-from');
      const to = find(dialog, 'date-to');
      find(dialog, 'to-label').hidden = !range;
      to.required = range;
      ready = ready && from.validity.valid && Boolean(from.value) && (!range || (to.validity.valid && Boolean(to.value) && to.value >= from.value));
    }
    find(dialog, 'confirm').disabled = !ready || dialog.dataset.saving === 'true';
    return ready;
  }
  function open(dialog) {
    if (!dialog || dialog.open) return;
    find(dialog, 'error').hidden = true;
    valid(dialog);
    dialog.showModal();
    find(dialog, 'reason').focus();
  }
  document.addEventListener('click', async event => {
    const trigger = event.target.closest('[data-drq-reopen-open]');
    if (trigger) { event.preventDefault(); open(document.getElementById(trigger.dataset.drqReopenOpen)); return; }
    const dialog = event.target.closest('.drq-reopen-dialog');
    if (!dialog) return;
    if (event.target.closest('[data-drq-reopen-close]')) {
      if (dialog.dataset.saving !== 'true') dialog.close();
      return;
    }
    if (!event.target.closest('[data-drq-reopen-confirm]') || !valid(dialog) || dialog.dataset.saving === 'true') return;
    const payload = {reason: find(dialog, 'reason').value.trim(), cycle: Number(dialog.dataset.cycle)};
    if (find(dialog, 'dates')) {
      const mode = find(dialog, 'date-mode').value;
      const from = find(dialog, 'date-from').value;
      payload.requested_delivery = {mode, from, to: mode === 'SINGLE' ? from : find(dialog, 'date-to').value};
    }
    dialog.dataset.saving = 'true'; valid(dialog);
    const error = find(dialog, 'error'); error.hidden = true;
    try {
      const response = await fetch(dialog.dataset.url, {method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {'Content-Type': 'application/json', 'Accept': 'application/json',
          'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''}, body: JSON.stringify(payload)});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || 'The request could not be reopened. Reload its current status before trying again.');
      document.dispatchEvent(new CustomEvent('apex:delivery-request-changed', {detail: {id: data.id}}));
      window.location.assign(data.redirect);
    } catch (failure) {
      error.textContent = failure.message; error.hidden = false;
      dialog.dataset.saving = 'false'; valid(dialog);
    }
  });
  document.addEventListener('input', event => { const dialog = event.target.closest('.drq-reopen-dialog'); if (dialog) valid(dialog); });
  document.addEventListener('change', event => { const dialog = event.target.closest('.drq-reopen-dialog'); if (dialog) valid(dialog); });
  document.addEventListener('cancel', event => { if (event.target.matches('.drq-reopen-dialog') && event.target.dataset.saving === 'true') event.preventDefault(); }, true);
  if (window.location.hash === '#reopenDeliveryRequest') open(document.getElementById('drqReopenDialog'));
})();
