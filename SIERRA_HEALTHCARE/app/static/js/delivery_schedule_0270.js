/* Date correction and non-delivery review share the existing request identity. */
(() => {
  'use strict';
  if (window.ApexDeliverySchedule0270) return;
  window.ApexDeliverySchedule0270 = true;
  const get = (dialog, key) => dialog.querySelector(`[data-drq-schedule-${key}]`);
  document.addEventListener('click', event => {
    const trigger = event.target.closest('[data-drq-schedule-open]');
    if (trigger) {
      event.preventDefault();
      const dialog = document.getElementById(trigger.dataset.drqScheduleOpen);
      if (!dialog || dialog.open) return;
      window.ApexDeliveryTiming?.init(dialog);
      window.apexDateRanges?.mount();
      get(dialog, 'error').hidden = true;
      dialog.showModal();
      get(dialog, 'reason').focus();
      return;
    }
    const closer = event.target.closest('[data-drq-schedule-close]');
    const dialog = closer?.closest('[data-drq-schedule-dialog]');
    if (dialog && dialog.dataset.saving !== 'true') dialog.close();
  });
  document.addEventListener('cancel', event => {
    if (event.target.matches('[data-drq-schedule-dialog]') && event.target.dataset.saving === 'true') event.preventDefault();
  }, true);
  document.addEventListener('submit', async event => {
    const form = event.target;
    const dialog = form.closest('[data-drq-schedule-dialog]');
    if (!dialog) return;
    event.preventDefault();
    if (dialog.dataset.saving === 'true') return;
    const error = get(dialog, 'error'), reason = get(dialog, 'reason');
    error.hidden = true;
    const payload = {cycle: Number(dialog.dataset.cycle), version: Number(dialog.dataset.version)};
    try {
      if (!reason.value.trim()) throw Error(dialog.dataset.mode === 'review' ? 'Enter non-delivery remarks.' : 'Enter a reason for changing the delivery date.');
      if (dialog.dataset.mode === 'date') {
        payload.delivery = window.ApexDeliveryTiming.collect(dialog);
        payload.reason = reason.value.trim();
      } else payload.remarks = reason.value.trim();
      const endpoint = new URL(dialog.dataset.url, location.href);
      if (endpoint.origin !== location.origin) throw Error('Invalid correction address.');
      dialog.dataset.saving = 'true';
      form.querySelectorAll('button').forEach(button => button.disabled = true);
      reason.readOnly = true;
      const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin', cache: 'no-store',
        redirect: 'error', erpSkipLoading: true, headers: {'Content-Type': 'application/json', Accept: 'application/json',
          'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''}, body: JSON.stringify(payload)});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw Error(data.error || 'The delivery update could not be saved. Your entries have been kept.');
      const controls = dialog.closest('[data-drq-schedule-controls]');
      const article = controls.closest('[data-schedule-record],[data-drq-compact-preview],.ar-detail-page') || document;
      dialog.close();
      article.querySelectorAll('[data-delivery-status]').forEach(node => window.ApexDeliveryStatus0208?.apply(node, data, data.status_label));
      if (data.timing) article.querySelectorAll('[data-confirmed-delivery-label]').forEach(node => {node.textContent = data.timing.label;});
      if (typeof data.controls_html === 'string') {
        const template = document.createElement('template'); template.innerHTML = data.controls_html;
        const updated = template.content.querySelector('[data-drq-schedule-controls]');
        if (updated && updated.dataset.requestId === String(data.request_id) && !template.content.querySelector('script')) controls.replaceWith(updated);
      }
      document.dispatchEvent(new CustomEvent('apex:delivery-action-updated', {detail: data}));
      document.dispatchEvent(new CustomEvent('apex:delivery-request-changed', {detail: {id: data.request_id}}));
      window.erpPhase4?.toast?.(data.message);
    } catch (failure) {
      error.textContent = failure.message || 'The delivery update could not be saved.';
      error.hidden = false;
    } finally {
      dialog.dataset.saving = 'false';
      form.querySelectorAll('button').forEach(button => button.disabled = false);
      reason.readOnly = false;
    }
  });
})();
