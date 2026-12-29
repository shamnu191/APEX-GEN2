(() => {
  'use strict';
  const by = suffix => document.getElementById('asnClear' + suffix);
  const open = by('Open'), box = by('Dialog'), warning = by('Warning');
  if (!open || !box || !warning || open.dataset.mounted) return;
  open.dataset.mounted = '1';
  // Keep the picker outside the register form, card renderer and mobile split view.
  document.body.append(box, warning);
  const selected = new Map(), endpoints = box.dataset;
  const integer = new Intl.NumberFormat('en-US', {maximumFractionDigits: 0});
  const fmt = qty => integer.format(BigInt(qty));
  const countText = n => n + (n === 1 ? ' ASN' : ' ASNs');
  const amounts = entries => entries.map(v => fmt(v.qty) + ' ' + v.unit).join(' + ');
  const node = (tag, text, className) => {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (className) el.className = className;
    return el;
  };
  const editors = () => document.querySelector('#asnPreview [data-asn-editor]');
  const editing = editor => editor?.querySelector('#asnUnsaved:not([hidden])');
  let applied = {}, current = null, pending = null, reading = null, saving = false;
  let generation = 0;
  function report(message = '', kind = 'error') {
    by('Message').textContent = message;
    by('Message').hidden = !message;
    by('Message').dataset.kind = kind;
  }
  function sync() {
    const ready = !reading && !saving && !pending;
    const totals = new Map();
    for (const row of selected.values()) for (const part of row.totals) {
      totals.set(part.unit, (totals.get(part.unit) || 0n) + BigInt(part.qty));
    }
    by('Selected').textContent = countText(selected.size) + ' selected';
    by('Qty').textContent = amounts(Array.from(totals, ([unit, qty]) => ({unit, qty})));
    by('Review').disabled = !ready || !selected.size || !current;
    by('Prev').disabled = !ready || !current || current.page <= 1;
    by('Next').disabled = !ready || !current || current.page >= current.pages;
    by('Page').textContent = current ? 'Page ' + current.page + ' of ' + current.pages : '';
    by('Count').textContent = current ? countText(current.total) : '';
    by('Count').hidden = !current;
    const all = by('All');
    all.disabled = !ready || !current?.total;
    const full = Boolean(current?.total) && selected.size === current.total &&
      current.rows.every(r => selected.has(r.id));
    all.checked = full;
    all.indeterminate = !full && selected.size > 0;
    for (const input of by('Table').querySelectorAll('tbody input')) {
      input.disabled = !ready;
      input.checked = selected.has(input.value);
      input.closest('tbody').classList.toggle('ac-selected', input.checked);
    }
    for (const key of ['Item', 'Batch', 'Find', 'Reset']) by(key).disabled = !ready;
    for (const key of ['Close', 'WarningClose', 'Cancel', 'Confirm']) by(key).disabled = saving;
    box.setAttribute('aria-busy', String(!ready));
    by('Confirm').textContent = saving ? 'Clearing…' : 'Confirm Clear Allocation';
  }
  function draw(data) {
    current = data;
    const table = by('Table');
    for (const old of Array.from(table.tBodies)) old.remove();
    const fragment = document.createDocumentFragment();
    for (const group of data?.rows || []) {
      const body = node('tbody');
      body.id = 'asnClearGroup-' + group.id;
      for (const [i, lot] of group.lots.entries()) {
        const tr = body.insertRow();
        tr.dataset.receipt = lot.receipt;
        const cell = (title, value, cls, span) => {
          const td = node('td', value, cls);
          td.dataset.title = title;
          if (span) td.rowSpan = group.lots.length;
          tr.append(td);
          return td;
        };
        if (!i) {
          const check = node('input');
          check.type = 'checkbox';
          check.id = 'asnClearChoice-' + group.id;
          check.value = group.id;
          check.setAttribute('aria-label', 'Select ' + group.ref);
          cell('Select', null, 'ac-check', true).append(check);
          const name = node('label', group.ref);
          name.htmlFor = check.id;
          cell('ASN Number', null, 'ac-ref', true).append(name, node('small', group.state));
          const items = cell('Item Name', null, 'ac-item', true);
          for (const product of group.items) {
            items.append(node('strong', product.name), node('small', product.code));
          }
          cell('Booked Qty', amounts(group.booked), 'ac-number ac-booked', true);
          cell('Allocated Qty', amounts(group.totals), 'ac-number ac-allocated', true);
        }
        const batch = cell('Batch Number', null, 'ac-batch' + (lot.matched ? ' ac-hit' : ''));
        batch.append(node(lot.matched ? 'mark' : 'strong', lot.batch),
                     node('small', (group.items.length > 1 ? lot.item + ' · ' : '') + lot.reference));
        cell('Batch Qty', amounts([lot]), 'ac-number ac-bqty');
        cell('MFG', lot.mfg || '—', 'ac-date');
        cell('EXP', lot.exp || '—', 'ac-date');
      }
      fragment.append(body);
    }
    table.append(fragment);
    by('Scroll').scrollTop = by('Scroll').scrollLeft = 0;
    by('Empty').textContent = data ? 'No eligible allocations match these filters.' : 'Loading allocations…';
    by('Empty').hidden = Boolean(data?.rows.length);
    sync();
  }
  async function api(url, body, signal) {
    const options = {headers:{Accept:'application/json'}, signal, credentials:'same-origin', cache:'no-store', erpSkipLoading:true};
    if (body) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      options.headers['X-CSRFToken'] = document.querySelector('meta[name="csrf-token"]').content;
      options.body = JSON.stringify(body);
    }
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok || data.ok !== true) {
      const error = new Error(data.message || 'This request could not be completed.');
      error.notApplied = data.not_applied === true;
      throw error;
    }
    return data;
  }
  async function load(page, notice, kind) {
    const id = ++generation;
    reading?.abort();
    reading = new AbortController();
    report(notice, kind);
    draw(null);
    try {
      const data = await api(endpoints.list + '?' + new URLSearchParams({...applied, page}), null, reading.signal);
      if (box.open && generation === id) draw(data);
    } catch (error) {
      if (generation !== id) return;
      by('Empty').textContent = 'Use Search to try loading the list again.';
      report([notice, error.message].filter(Boolean).join(' '));
    } finally {
      if (generation === id) { reading = null; sync(); }
    }
  }
  function search(reset) {
    if (reading || saving || pending) return;
    if (reset) by('Item').value = by('Batch').value = '';
    const next = {item:by('Item').value.trim(), batch:by('Batch').value.trim()};
    if (reset || next.item !== applied.item || next.batch !== applied.batch) selected.clear();
    applied = next;
    void load(1);
  }
  function dismiss() {
    if (saving) return;
    ++generation;
    reading?.abort(); reading = null;
    pending = null;
    selected.clear();
    if (warning.open) warning.close();
    box.close();
  }
  open.addEventListener('click', () => {
    if (box.open) return;
    selected.clear();
    box.showModal();
    search(true);
  });
  box.addEventListener('cancel', event => { event.preventDefault(); dismiss(); });
  by('Close').onclick = dismiss;
  by('Find').onclick = () => search(false);
  by('Reset').onclick = () => search(true);
  for (const key of ['Item', 'Batch']) {
    by(key).onkeydown = event => {
      if (event.key === 'Enter' && !event.isComposing) {
        event.preventDefault();
        event.stopPropagation();
        search(false);
      }
    };
  }
  by('Prev').onclick = () => load(current.page - 1);
  by('Next').onclick = () => load(current.page + 1);
  by('Table').addEventListener('change', event => {
    const input = event.target;
    if (!input.matches('tbody input') || !current || reading) return;
    const group = current.rows.find(row => row.id === input.value);
    if (!group) return;
    if (input.checked) selected.set(group.id, group);
    else selected.delete(group.id);
    sync();
  });
  by('All').onchange = async () => {
    if (reading || !current) return;
    if (!by('All').checked) { selected.clear(); sync(); return; }
    const id = ++generation;
    reading = new AbortController();
    sync();
    report('Selecting all matching ASNs…', 'info');
    try {
      const result = await api(endpoints.all + '?' + new URLSearchParams(applied), null, reading.signal);
      if (generation !== id) return;
      selected.clear();
      for (const row of result.rows) selected.set(row.id, row);
      if (current.total !== result.total || current.rows.some(row => {
        const fresh = selected.get(row.id);
        return !fresh || fresh.ref !== row.ref || amounts(fresh.totals) !== amounts(row.totals);
      })) await load(current.page);
      else report();
    } catch (error) {
      if (id === generation) report(error.message);
    } finally {
      if (id === generation) { reading = null; sync(); }
    }
  };

  function cancelWarning() {
    if (saving) return;
    pending = null;
    warning.close();
    sync();
    by('Review').focus();
  }
  by('WarningClose').onclick = by('Cancel').onclick = cancelWarning;
  warning.addEventListener('cancel', event => { event.preventDefault(); cancelWarning(); });
  function showWarning(data) {
    const n = data.entries.length;
    by('WarningText').textContent = 'Clear all active batch allocations for ' + n + ' selected ' +
      (n === 1 ? 'ASN' : 'ASNs') + '? This will release ' + amounts(data.totals) +
      (n === 1 ? ' across all its batches' : ' across all their batches') +
      ', including batches outside your search. ' +
      (n === 1 ? 'The ASN will stay booked with its current quantity and status.' :
        'The ASNs will stay booked with their current quantities and statuses.');
    const refs = document.createDocumentFragment();
    for (const entry of data.entries) {
      const item = node('li');
      item.append(node('strong', entry.ref), node('span', amounts(entry.totals)));
      refs.append(item);
    }
    by('References').replaceChildren(refs);
    by('References').scrollTop = 0;
    by('Error').hidden = true;
    pending = {request_key:data.request_key, confirmation:data.confirmation, confirmed:true};
    warning.showModal();
    by('Cancel').focus();
  }
  by('Review').onclick = async () => {
    if (!selected.size || reading || pending || saving) return;
    const editor = editors();
    if (editing(editor) && selected.has(JSON.parse(editor.dataset.asnData).id)) {
      report('Finish or discard the unsaved edits on this ASN before clearing its allocations.');
      return;
    }
    const id = ++generation;
    reading = new AbortController();
    report('Checking selected reservations…', 'info');
    sync();
    try {
      const data = await api(endpoints.review, {tokens:[...selected.values()].map(row => row.token)}, reading.signal);
      if (generation !== id) return;
      report();
      showWarning(data);
    } catch (error) {
      if (generation !== id) return;
      if (error.notApplied) {
        selected.clear();
        await load(current.page, error.message, 'error');
      } else report(error.message);
    } finally {
      if (generation === id) { reading = null; sync(); }
    }
  };
  async function refreshRegister(ids) {
    const changed = new Set(ids);
    const queue = document.querySelector('[data-workflow="asn-list"] .wf-queue');
    if (!queue) return;
    const query = new URLSearchParams(location.search);
    query.delete('affected');
    const editor = editors();
    const active = editor && JSON.parse(editor.dataset.asnData).id;
    const updatePreview = active && changed.has(active) && !editing(editor) &&
      editor.querySelector('table[data-asn-remarks]') && window.ApexASNRefresh;
    const updates = [];
    if (updatePreview) updates.push(window.ApexASNRefresh(editor, {quantityEdit:true}));
    for (const card of queue.querySelectorAll('[data-asn-id]')) {
      const id = card.dataset.asnId;
      if (changed.has(id) && !(updatePreview && id === active)) query.append('affected', id);
    }
    if (query.has('affected')) updates.push((async () => {
      const url = location.href;
      const data = await api(endpoints.cards + '?' + query);
      if (url !== location.href || !queue.isConnected) return;
      const top = queue.scrollTop, left = queue.scrollLeft;
      for (const html of data.cards) {
        const fragment = node('template');
        fragment.innerHTML = html;
        const card = fragment.content.querySelector('[data-asn-id]');
        if (!card || fragment.content.querySelector('script') || !changed.has(card.dataset.asnId)) continue;
        const old = document.getElementById('asnCard_' + card.dataset.asnId);
        if (!old || !queue.contains(old)) continue;
        card.setAttribute('aria-pressed', old.getAttribute('aria-pressed') || 'false');
        card.classList.toggle('is-selected', old.classList.contains('is-selected'));
        old.replaceWith(card);
      }
      document.dispatchEvent(new Event('apex:queue-ready'));
      queue.scrollTop = top; queue.scrollLeft = left;
    })());
    await Promise.all(updates);
  }
  by('Confirm').onclick = async () => {
    if (!warning.open || !pending || saving) return;
    saving = true; sync();
    by('Error').hidden = true;
    let result;
    try {
      result = (await api(endpoints.confirm, pending)).result;
    } catch (error) {
      saving = false; sync();
      if (error.notApplied) {
        pending = null;
        warning.close();
        selected.clear();
        await load(current.page, error.message, 'error');
      } else {
        by('Error').textContent = 'Confirmation is uncertain. Retry the same confirmation to check the result.';
        by('Error').hidden = false;
        by('Confirm').textContent = 'Retry confirmation';
      }
      return;
    }
    const page = current.page;
    pending = null; saving = false;
    warning.close();
    selected.clear();
    const note = 'Released ' + amounts(result.totals) + ' from ' + countText(result.count) + '. Booked quantities and statuses are unchanged.';
    window.dispatchEvent(new CustomEvent('apex:business-saved', {detail:{source:'asn-booking', asnIds:result.ids}}));
    const list = load(page, note, 'success');
    const id = generation;
    try {
      await Promise.all([list, refreshRegister(result.ids)]);
    } catch {
      if (generation === id) report(note + ' Reopen the affected card to refresh its details.', 'info');
    }
  };
})();
