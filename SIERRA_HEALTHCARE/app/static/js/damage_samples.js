(() => {
  'use strict';
  const panel = document.getElementById('inventory-damage-samples');
  if (!panel || panel.dataset.bound) return;
  panel.dataset.bound = 'true';

  if (['detail', 'register'].includes(panel.dataset.view)) {
    let pending;
    window.addEventListener('apex:tab-activity', e => {
      if (!e.detail.active) pending?.abort();
    });
    window.addEventListener('apex:damage-samples', async event => {
      const id = String(event.detail?.id || '');
      if (!/^[1-9][0-9]*$/.test(id) || (panel.dataset.request && panel.dataset.request !== id)
          || window.ApexTabActivity?.active === false) return;
      pending?.abort();
      const controller = pending = new AbortController();
      try {
        const response = await fetch(location.href, {
          cache: 'no-store', credentials: 'same-origin', signal: controller.signal, erpSkipLoading: true
        });
        if (!response.ok || response.redirected) return;
        const next = new DOMParser().parseFromString(await response.text(), 'text/html').getElementById(panel.id);
        if (!next || next.dataset.view !== panel.dataset.view || pending !== controller) return;
        if (panel.dataset.request) {
          if (next.dataset.request === panel.dataset.request) panel.replaceChildren(...next.childNodes);
        } else {
          for (const selector of ['#ds-register', 'nav[aria-label="Results"]']) {
            const old = panel.querySelector(selector);
            const fresh = next.querySelector(selector);
            if (old && fresh) old.replaceWith(fresh);
          }
        }
      } catch (_) { /* Navigation and every posting always recheck the live record. */ }
    });
  }
  const form = document.getElementById('ds-entry');
  if (!form) return;
  const field = document.getElementById('ds-approver');
  let selected;
  if (field) {
    const choices = document.getElementById('ds-users');
    const state = document.getElementById('ds-lookup');
    const target = document.getElementById('ds-approver-id');
    selected = () => {
      const match = Array.from(choices.options).find(o => o.value === field.value);
      target.value = match?.dataset.id || '';
      field.setCustomValidity(match ? '' : 'Choose an authorized approval username from the list.');
      return !!match;
    };
    let timer, active;
    const find = async () => {
      active?.abort();
      const controller = active = new AbortController();
      const name = field.value;
      const url = new URL(field.dataset.url, location.href);
      url.searchParams.set('q', name.trim());
      try {
        const result = await fetch(url, {cache: 'no-store', credentials:'same-origin',
          signal: controller.signal, erpSkipLoading: true});
        if (!result.ok) throw new Error('Unavailable');
        const {users} = await result.json();
        if (controller !== active || name !== field.value) return;
        choices.replaceChildren(...users.map(user => {
          const option = document.createElement('option');
          option.value = user.username;
          option.dataset.id = user.id;
          return option;
        }));
        selected();
        state.textContent = users.length ? '' : 'No matching authorized approvers.';
      } catch (e) {
        if (e.name !== 'AbortError') state.textContent = 'Unable to search. Reopen this field to retry.';
      }
    };
    ApexEnter.bind(field, find);
    field.addEventListener('input', () => {
      clearTimeout(timer);
      active?.abort();
      if (!selected()) state.textContent = 'Press Enter to search';
    });
    field.addEventListener('change', selected);
    window.addEventListener('apex:tab-activity', e => {
      if (!e.detail.active) {clearTimeout(timer); active?.abort();}
    });
  }
  const rows = [...form.querySelectorAll('[data-position]')];
  function update(row) {
    const input = row.querySelector('input');
    const output = row.querySelector('output');
    const value = input.value.trim();
    const invalid = value && (!/^[0-9]{1,19}$/.test(value)
      || BigInt(value) <= 0n || BigInt(value) > BigInt(row.dataset.free));
    input.setCustomValidity(invalid ? 'Enter a positive quantity within the available stock.' : '');
    output.value = invalid ? '—' : String(BigInt(row.dataset.before) - BigInt(value || '0'));
    return invalid ? null : BigInt(value || '0');
  }
  const total = document.getElementById('ds-total');
  function recalculate() {
    let sum = 0n, valid = true;
    for (const row of rows) {
      const qty = update(row);
      if (qty === null) valid = false;
      else sum += qty;
    }
    total.value = valid ? String(sum) : '—';
    return valid ? sum : null;
  }
  document.getElementById('ds-positions').addEventListener('input', recalculate);
  recalculate();
  const required = [...form.querySelectorAll('textarea[required],#ds-serial')];
  const validate = input => input.setCustomValidity(input.value.trim() ? '' : 'Enter a value.');
  for (const input of required) input.addEventListener('input', () => validate(input));
  form.addEventListener('submit', event => {
    required.forEach(validate);
    selected?.();
    if (recalculate() === 0n) {
      const first = form.querySelector('[data-position] input:enabled');
      first?.setCustomValidity('Enter a quantity at one or more locations.');
      first?.reportValidity();
      first?.setCustomValidity('');
      event.preventDefault();
    } else if (!form.reportValidity()) {
      event.preventDefault();
    }
  });
})();
