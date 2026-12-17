(() => {
  'use strict';
  const root = document.getElementById('rawWorkspace');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = 'true';
  const form = root.querySelector('[data-transfer]');
  // Refresh only the visible tracking fragment. Never replace a draft pick,
  // post an action, or start a second poll while the previous one is pending.
  let watch = root.querySelector('#rawTracking');
  if (watch && !window.ApexTabActivity) {
    const refresh = async () => {
      if (!root.isConnected) return;
      if (document.hidden) { setTimeout(refresh, 15000); return; }
      try {
        const headers = {'X-Requested-With':'XMLHttpRequest', 'X-Raw-Revision':watch.dataset.revision};
        if (watch.querySelector('[data-sync]')) headers['X-Raw-Sync'] = '1';
        const response = await fetch(location.href, {headers, cache:'no-store', redirect:'error'});
        if ([401,403,404].includes(response.status)) return;
        if (response.status === 200) {
          const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
          const incoming = doc.getElementById('rawTracking');
          if (!incoming) return;
          for (const detail of watch.querySelectorAll('details[open]')) {
            const replacement = doc.getElementById(detail.id);
            if (replacement) replacement.open = true;
          }
          if (incoming.dataset.status && form) {
            form.querySelector('.rm-state').textContent = incoming.dataset.status;
          }
          for (const key of ['rawCount','rawPages']) {
            const replacement = doc.getElementById(key);
            const current = document.getElementById(key);
            if (replacement && current && !current.contains(document.activeElement)) current.replaceWith(replacement);
          }
          watch.replaceWith(incoming);
          watch = incoming;
        }
      } catch { /* Keep the last signed state while the connection recovers. */ }
      setTimeout(refresh, watch.querySelector('[data-sync]') ? 9000 : 25000);
    };
    setTimeout(refresh, watch.querySelector('[data-sync]') ? 7000 : 25000);
  }
  if (!form) return;
  const notice = root.querySelector('#rawNotice');
  const warn = message => {
    notice.textContent = message;
    notice.hidden = false;
    notice.scrollIntoView({block:'nearest'});
  };
  const all = form.querySelector('#rawSelectAll');
  const choices = () => [...form.querySelectorAll('input[name=selected]:enabled')];
  all?.addEventListener('change', () => {
    for (const box of choices()) {
      const qty = box.closest('[data-pick]').querySelector('input[type=number]');
      box.checked = all.checked && (!qty.value || (/^[0-9]+$/.test(qty.value) && BigInt(qty.value) > 0n));
    }
  });
  form.addEventListener('input', event => {
    const input = event.target;
    if (input === all) return;
    const box = input.closest('[data-pick]')?.querySelector('input[name=selected]');
    if (box && input.name.startsWith('qty_')) box.checked = input.value !== '' && input.value !== '0';
    if (all) all.checked = choices().every(c => c.checked);
    notice.hidden = true;
  });
  const warehouse = form.querySelector('#rawWarehouse');
  warehouse?.addEventListener('change', () => {
    form.querySelectorAll('[data-allocations]').forEach(node => node.replaceChildren());
  });
  let next = 0;
  form.addEventListener('click', event => {
    const button = event.target.closest('[data-place]');
    if (!button) return;
    if (!warehouse.value) {
      warn('Choose a receiving warehouse first.');
      warehouse.focus();
      return;
    }
    const id = button.dataset.place;
    const uid = id + '-' + (++next);
    const container = document.getElementById('rawAllocations-' + id);
    const row = document.createElement('div');
    row.className = 'rm-fields rm-location';
    row.id = 'rawPlacement-' + uid;
    row.innerHTML = '<input type="search" placeholder="Rack, level or aisle" aria-label="Find location"><button class="btn btn-ghost" type="button">Search</button><select required aria-label="Location"></select><label>Place<input type="number" inputmode="numeric" min="1" placeholder="0" required></label><button class="btn btn-ghost" type="button">Remove</button>';
    container.append(row);
    const [search, find, select, qty, remove] = row.querySelectorAll('input,button,select');
    [search, find, select, qty, remove].forEach((field, i) => field.id = 'rawPlacement-' + uid + '-' + i);
    select.name = 'location_' + id;
    qty.min='0.000000001';qty.step='any';
    qty.name = 'place_' + id;
    remove.onclick = () => row.remove();
    const lookup = async () => {
      select.replaceChildren(new Option('Loading…',''));
      find.disabled = true;
      const url = new URL(form.dataset.lookup, location.origin);
      url.searchParams.set('warehouse', warehouse.value);
      url.searchParams.set('q', search.value);
      try {
        const response = await fetch(url, {cache:'no-store',headers:{Accept:'application/json'}});
        if (!response.ok) throw Error();
        const {rows} = await response.json();
        select.replaceChildren(new Option(rows.length ? 'Select location' : 'No match',''),
          ...rows.map(r => new Option(r.label,r.id)));
      } catch {
        select.replaceChildren(new Option('Unavailable',''));
        warn('Could not load locations. Search again or remove this placement.');
      } finally { find.disabled = false; }
    };
    find.onclick = lookup;
    search.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); lookup(); } };
    lookup();
  });
  form.addEventListener('submit', e => {
    if (form.dataset.saving) { e.preventDefault(); return; }
    const checked = choices().filter(c => c.checked);
    if (form.id !== 'rawMapping' && !checked.length) {
      e.preventDefault();
      warn('Select at least one material or batch.');
      return;
    }
    for (const box of checked) {
      const row = box.closest('[data-pick]');
      const qty = row.querySelector('input[name^=qty_]');
      if (qty && !/^[1-9][0-9]*$/.test(qty.value)) {
        e.preventDefault();
        warn('Enter a positive whole number for each selected batch or material.');
        qty.focus();
        return;
      }
      if (warehouse) {
        const numbers = ['good','damage','missing'].map(key => row.querySelector('[name^=' + key + '_]'));
        const scaled=value=>{const [a,b='']=value.split('.');return BigInt(a+b.padEnd(9,'0'));};
        const places=[...row.querySelectorAll('input[name^=place_]')];
        if ([...numbers,...places].some(n => !/^[0-9]+(?:[.][0-9]{1,9})?$/.test(n.value || '0'))) { e.preventDefault(); warn('Check stock quantities.'); return; }
        const [good, damage, missing] = numbers.map(n => scaled(n.value || '0'));
        const placed = [...row.querySelectorAll('input[name^=place_]')].reduce((sum, n) => sum + scaled(n.value||'0'), 0n);
        if (!good && !damage && !missing || good + damage + missing > scaled(numbers[0].max) || placed > good) {
          e.preventDefault(); warn('Check the open quantity. Only good stock can be placed.'); return;
        }
        if ((damage || missing) && !row.querySelector('[name^=reason_]').value.trim()) {
          e.preventDefault(); warn('Enter a reason for shortage or damage.'); return;
        }
      }
    }
    form.dataset.saving = 'true';
    form.querySelector('[type=submit]').disabled = true;
  });
  window.addEventListener('pageshow', () => {
    delete form.dataset.saving;
    const submit = form.querySelector('[type=submit]');
    if (submit) submit.disabled = false;
  });
})();
