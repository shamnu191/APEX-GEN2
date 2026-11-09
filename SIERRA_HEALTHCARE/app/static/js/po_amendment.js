(() => {
  'use strict';
  const root = document.getElementById('poAmendment');
  const form = document.getElementById('amendForm');
  if (!root || !form) return;
  const $ = id => document.getElementById(id);
  const selected = new Map();
  let page = 1, search = '', busy = false, sequence = 0, lastPayload = '', requestKey = null;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const error = message => { $('amendError').textContent = message || ''; $('amendError').hidden = !message; };

  function renderSelected() {
    $('amendCount').textContent = `${selected.size} ${selected.size === 1 ? 'Item' : 'Items'}`;
    $('amendSelected').innerHTML = selected.size ? [...selected.values()].map(item => `
      <div class="selected-order-item">
        <div><strong>${esc(item.item_code)}</strong><small class="cell-secondary">${esc(item.item_name)}</small><small class="cell-secondary mono">${esc(item.nupco_code)}</small></div>
        <label class="form-field"><span>Ordered Qty</span><input type="text" inputmode="numeric" pattern="[0-9]+" required maxlength="19" value="${esc(item.ordered_qty)}" data-qty="${esc(item.id)}" aria-label="Ordered Qty for ${esc(item.item_code)}"></label>
        <button class="btn btn-ghost btn-small" type="button" data-remove="${esc(item.id)}">Delete</button>
      </div>`).join('') : '<p class="lookup-empty">Choose an item using Add Item.</p>';
  }

  async function load() {
    const current = ++sequence;
    try {
      const url = new URL(root.dataset.itemsUrl, location.origin);
      url.searchParams.set('q', search);
      url.searchParams.set('page', String(page));
      const response = await fetch(url, {headers: {Accept: 'application/json'}});
      const data = await response.json();
      if (current !== sequence) return;
      if (!response.ok || data.ok === false) throw new Error(data.message || 'Unable to load items.');
      $('amendResults').replaceChildren();
      for (const item of data.items) {
        const row = document.createElement('div');
        row.className = 'available-product-row';
        row.innerHTML = `<div><strong>${esc(item.item_code)}</strong><small class="cell-secondary">${esc(item.item_name)}</small><small class="cell-secondary mono">${esc(item.nupco_code)}</small></div>`;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-secondary btn-small';
        button.textContent = selected.has(String(item.id)) ? 'Added' : 'Add Item';
        button.disabled = busy || selected.has(String(item.id));
        button.addEventListener('click', () => {
          if (busy) return;
          selected.set(String(item.id), {...item, ordered_qty: ''});
          renderSelected();
          $('amendSelected').querySelector(`[data-qty="${String(item.id)}"]`)?.focus();
          load();
        });
        row.append(button);
        $('amendResults').append(row);
      }
      if (!data.items.length) $('amendResults').textContent = 'No additional matching items.';
      $('amendItemPages').innerHTML = `<button type="button" class="btn btn-ghost btn-small" data-page="${data.page - 1}" ${data.page <= 1 ? 'disabled' : ''}>Prev</button><span>Page ${data.page} of ${Math.max(1, data.pages)} · ${data.total} items</span><button type="button" class="btn btn-ghost btn-small" data-page="${data.page + 1}" ${data.page >= data.pages ? 'disabled' : ''}>Next</button>`;
    } catch (exc) { if (current === sequence) error(exc.message); }
  }

  $('amendItemPages').addEventListener('click', event => {
    const button = event.target.closest('[data-page]');
    if (button && !button.disabled && !busy) { page = Number(button.dataset.page); load(); }
  });
  $('amendSelected').addEventListener('input', event => {
    if (event.target.dataset.qty && selected.has(event.target.dataset.qty)) selected.get(event.target.dataset.qty).ordered_qty = event.target.value;
  });
  $('amendSelected').addEventListener('click', event => {
    const button = event.target.closest('[data-remove]');
    if (button && !busy) { selected.delete(button.dataset.remove); renderSelected(); load(); }
  });
  const runSearch = () => { if (!busy) { page = 1; search = $('amendSearch').value.trim(); load(); } };
  $('amendSearchButton').addEventListener('click', runSearch);
  $('amendSearch').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); runSearch(); } });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    error('');
    if (!selected.size) { error('Add at least one new item.'); return; }
    const lines = [...selected.values()].map(item => ({item_id: String(item.id), ordered_qty: item.ordered_qty.trim()}));
    if (lines.some(line => !/^[0-9]+$/.test(line.ordered_qty) || BigInt(line.ordered_qty) < 1n || BigInt(line.ordered_qty) > 9223372036854775807n)) {
      error('Enter a positive whole-number Ordered Qty for each added item.'); return;
    }
    const serialized = JSON.stringify(lines);
    if (!requestKey || serialized !== lastPayload) { requestKey = crypto.randomUUID(); lastPayload = serialized; }
    const controls = [...form.querySelectorAll('input, button')].map(control => [control, control.disabled]);
    busy = true;
    controls.forEach(([control]) => { control.disabled = true; });
    $('amendSave').textContent = 'Saving…';
    try {
      const response = await fetch(root.dataset.saveUrl, {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''},
        body: JSON.stringify({lines, request_key: requestKey, state_token: root.dataset.stateToken})
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.message || 'Unable to save the amendment. Reload the PO before retrying.');
      window.location.assign(data.view_url);
    } catch (exc) {
      error(exc.message || 'Unable to save the amendment.');
      $('amendError').scrollIntoView({block: 'nearest'});
    } finally {
      busy = false;
      controls.forEach(([control, disabled]) => { control.disabled = disabled; });
      $('amendSave').textContent = 'Save Amendment';
    }
  });
  renderSelected();
  load();
})();
