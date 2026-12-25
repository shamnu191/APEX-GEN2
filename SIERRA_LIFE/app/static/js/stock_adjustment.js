(() => {
  'use strict';
  // Only an authorized, committed event can trigger this refresh. It never
  // touches an in-progress proposal or silently resubmits a stale decision.
  const panel = document.getElementById('inventory-stock-adjustment');
  if (panel && ['detail','register'].includes(panel.dataset.view)) {
    let pending;
    window.addEventListener('apex:tab-activity', e => {
      if (!e.detail.active) pending?.abort();
    });
    window.addEventListener('apex:stock-adjustment', async event => {
      const id = String(event.detail?.id || '');
      if (!/^[1-9][0-9]*$/.test(id) || (panel.dataset.request && panel.dataset.request !== id)) return;
      if (document.getElementById('sa-bulk')?.dataset.posting === 'true') return;
      pending?.abort();
      const controller = pending = new AbortController();
      try {
        const response = await fetch(location.href, {
          cache:'no-store', credentials:'same-origin', signal:controller.signal, erpSkipLoading:true
        });
        if (!response.ok || response.redirected) return;
        const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
        const next = doc.getElementById(panel.id);
        if (!next || next.dataset.view !== panel.dataset.view || controller !== pending) return;
        if (panel.dataset.request) {
          if (next.dataset.request !== panel.dataset.request) return;
          panel.replaceChildren(...next.childNodes);
        } else {
          for (const selector of ['#sa-register.wf-table', 'nav[aria-label="Results"]']) {
            const old = panel.querySelector(selector);
            const fresh = next.querySelector(selector);
            if (old && fresh) old.replaceWith(fresh);
          }
        }
      } catch (_) { /* A normal navigation always obtains live data. */ }
    });
  }
  const form = document.getElementById('sa-entry');
  if (!form || form.dataset.bound) return;
  form.dataset.bound = 'true';
  const remarks = form.elements.remarks;
  const validateRemarks = () => remarks.setCustomValidity(remarks.value.trim() ? '' : 'Enter Remarks.');
  remarks.addEventListener('input', validateRemarks);
  form.addEventListener('submit', event => {
    validateRemarks();
    if (!remarks.reportValidity()) event.preventDefault();
  });
  const rows = Array.from(form.querySelectorAll('[data-position]'));
  const apply = row => {
    const input = row.querySelector('input[type="text"]');
    const output = row.querySelector('output');
    const value = input.value.trim();
    const scale = 1000000000n;
    const units = text => {
      const [whole, fraction = ''] = text.split('.');
      return BigInt(whole) * scale + BigInt(fraction.padEnd(9, '0'));
    };
    const display = n => {
      const suffix = String(n % scale).padStart(9, '0').replace(/0+$/, '');
      return String(n / scale) + (suffix ? '.' + suffix : '');
    };
    const decreasing = row.querySelector('select').value === 'DECREASE';
    const precision = Number(row.dataset.precision);
    let reason = '';
    output.value = row.dataset.before;
    if (value) {
      if (!/^\d{1,20}(?:\.\d{1,9})?$/.test(value) || !units(value)) {
        reason = 'Enter a positive quantity.';
      } else if (!precision && units(value) % scale) {
        reason = 'Enter whole units for this item.';
      } else if (decreasing && units(value) > units(row.dataset.free)) {
        reason = 'The decrease exceeds available stock.';
      } else {
        const after = units(row.dataset.before) + (decreasing ? -units(value) : units(value));
        output.value = display(after);
      }
    }
    if (reason) output.value = '—';
    input.setCustomValidity(reason);
    return !!value;
  };
  for (const row of rows) {
    row.addEventListener('input', () => apply(row));
    row.addEventListener('change', () => apply(row));
    apply(row);
  }
  form.addEventListener('submit', event => {
    const selected = rows.filter(apply);
    if (!selected.length) {
      event.preventDefault();
      const input = rows[0].querySelector('input[type="text"]');
      input.setCustomValidity('Enter a quantity at one or more locations.');
      input.reportValidity();
      input.setCustomValidity('');
    }
  });
  form.addEventListener('formdata', event => {
    for (const row of rows) {
      if (!row.querySelector('input[type="text"]').value.trim()) {
        for (const control of row.querySelectorAll('[name]')) event.formData.delete(control.name);
      }
    }
  });
})();
