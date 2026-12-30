/* Explicit business delivery dates; date-only strings never use timezone conversion. */
(() => {
  'use strict';
  if (window.ApexDeliveryTiming) { window.ApexDeliveryTiming.init(); return; }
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
    const from=host?.querySelector('[data-timing-from]')?.value||'',to=host?.querySelector('[data-timing-to]')?.value||from;
    return {mode:from?(from===to?'SINGLE':'RANGE'):'',from,to};
  }

  function displayError(host, text) {
    const error = host?.querySelector('[data-timing-error]');
    if (error) { error.textContent = text || ''; error.hidden = !text; }
    host?.classList.toggle('is-invalid', Boolean(text));
  }
  function refresh(host) {
    const value=raw(host);host.querySelector('[name="requested_delivery_mode"]').value=value.mode;
    const widget=host.querySelector('.apex-date-range');
    if(widget){
      if(widget.dataset.dateRule!=='future')widget.dataset.minDate=window.ApexBusinessDates?.today()||'';
      window.apexDateRanges?.refresh(widget);
    }
    displayError(host,'');
  }

  function collect(root, {focus = true, report = true} = {}) {
    const host = find(root), value = raw(host);
    let message = '';
    if (!host) throw new Error('Requested delivery timing is unavailable. Reload the request form.');
    if (!['SINGLE', 'RANGE'].includes(value.mode)) message = 'Please select the requested delivery date or range.';
    else if (!validDate(value.from)) message = value.mode === 'SINGLE' ? 'Enter a valid Requested Delivery Date.' : 'Enter a valid Requested Delivery From date.';
    else if (value.mode === 'RANGE' && !validDate(value.to)) message = 'Enter a valid Requested Delivery To date.';
    else if (value.mode === 'RANGE' && value.from > value.to) message = 'Requested Delivery From must not be after Requested Delivery To.';
    else if(host.querySelector('[data-date-rule="future"]')) {
      const widget=host.querySelector('[data-date-rule="future"]');
      const earliest=window.apexDateRanges?.minimum?.(widget)||widget.dataset.minDate;
      if(!earliest || value.from<earliest || value.to<earliest)message='Select a date after today in Saudi Arabia.';
    }else if (value.from < (window.ApexBusinessDates?.today() || '')) message = 'Choose today or a future date (Saudi time).';
    if (report) displayError(host, message);
    if (message) {
      if(focus)host.querySelector('.apex-range-trigger')?.focus();
      throw new Error(message);
    }
    host.querySelector('[name="requested_delivery_mode"]').value=value.mode;
    return {mode: value.mode, from: value.from, to: value.mode === 'SINGLE' ? value.from : value.to};
  }
  function set(root, value = {}) {
    const host = find(root); if (!host) return;
    host.querySelector('[name="requested_delivery_mode"]').value=value.mode||'';
    host.querySelector('[data-timing-from]').value = value.from || '';
    host.querySelector('[data-timing-to]').value = value.to || '';
    refresh(host);
  }
  function init(root = document) {
    const hosts = root.matches?.('[data-requested-delivery-timing]') ? [root] : [...root.querySelectorAll('[data-requested-delivery-timing]')];
    for (const host of hosts) {
      if (host.dataset.timingReady) continue;
      host.dataset.timingReady = 'true';
      host.addEventListener('apex:date-selected',()=>refresh(host));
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
