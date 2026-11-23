/* Explicit business delivery dates; date-only strings never use timezone conversion. */
(() => {
  'use strict';
  const find = root => root?.matches?.('[data-requested-delivery-timing]') ? root : root?.querySelector?.('[data-requested-delivery-timing]');
  const validDate = value => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const [year, month, day] = value.split('-').map(Number);
    if (year < 1 || month < 1 || month > 12 || day < 1) return false;
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    return day <= [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  };
  function raw(root) {
    const host = find(root);
    return {mode: host?.querySelector('[name="requested_delivery_mode"]:checked')?.value || '',
      from: host?.querySelector('[data-timing-from]')?.value || '',
      to: host?.querySelector('[data-timing-to]')?.value || ''};
  }
  function displayError(host, text) {
    const error = host?.querySelector('[data-timing-error]');
    if (error) { error.textContent = text || ''; error.hidden = !text; }
    host?.classList.toggle('is-invalid', Boolean(text));
  }
  function refresh(host) {
    const value = raw(host), fields = host.querySelector('[data-timing-fields]');
    const from = host.querySelector('[data-timing-from]'), to = host.querySelector('[data-timing-to]');
    fields.hidden = !value.mode;
    from.disabled = !value.mode; from.required = Boolean(value.mode);
    to.disabled = value.mode !== 'RANGE'; to.required = value.mode === 'RANGE';
    host.querySelector('[data-timing-to-field]').hidden = value.mode !== 'RANGE';
    host.querySelector('[data-timing-from-label]').textContent = value.mode === 'RANGE' ? 'Requested Delivery From' : 'Requested Delivery Date';
    displayError(host, '');
  }
  function collect(root, {focus = true} = {}) {
    const host = find(root), value = raw(host);
    let message = '';
    if (!host) throw new Error('Requested delivery timing is unavailable. Reload the request form.');
    if (!['SINGLE', 'RANGE'].includes(value.mode)) message = 'Please select Single Date or Date Range for the requested delivery.';
    else if (!validDate(value.from)) message = value.mode === 'SINGLE' ? 'Enter a valid Requested Delivery Date.' : 'Enter a valid Requested Delivery From date.';
    else if (value.mode === 'RANGE' && !validDate(value.to)) message = 'Enter a valid Requested Delivery To date.';
    else if (value.mode === 'RANGE' && value.from > value.to) message = 'Requested Delivery From must not be after Requested Delivery To.';
    displayError(host, message);
    if (message) {
      if (focus) (host.querySelector(!value.mode ? '[name="requested_delivery_mode"]' : !validDate(value.from) ? '[data-timing-from]' : '[data-timing-to]'))?.focus();
      throw new Error(message);
    }
    return {mode: value.mode, from: value.from, to: value.mode === 'SINGLE' ? value.from : value.to};
  }
  function set(root, value = {}) {
    const host = find(root); if (!host) return;
    host.querySelectorAll('[name="requested_delivery_mode"]').forEach(input => { input.checked = input.value === value.mode; });
    host.querySelector('[data-timing-from]').value = value.from || '';
    host.querySelector('[data-timing-to]').value = value.to || '';
    refresh(host);
  }
  function init(root = document) {
    const hosts = root.matches?.('[data-requested-delivery-timing]') ? [root] : [...root.querySelectorAll('[data-requested-delivery-timing]')];
    for (const host of hosts) {
      if (host.dataset.timingReady) continue;
      host.dataset.timingReady = 'true';
      host.querySelectorAll('[name="requested_delivery_mode"]').forEach(input => input.addEventListener('change', () => refresh(host)));
      host.querySelectorAll('input[type=date]').forEach(input => input.addEventListener('input', () => displayError(host, '')));
      refresh(host);
      const form = host.closest('form');
      form?.addEventListener('submit', event => {
        try { collect(host); } catch (_) { event.preventDefault(); event.stopImmediatePropagation(); }
      }, true);
      form?.addEventListener('reset', () => queueMicrotask(() => refresh(host)));
    }
  }
  window.ApexDeliveryTiming = Object.freeze({init, raw, set, collect, validDate});
  init();
})();
