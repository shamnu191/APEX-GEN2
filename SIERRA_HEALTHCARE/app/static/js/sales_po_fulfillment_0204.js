(() => {
  'use strict';
  const embedded = document.querySelector('#opsDetailModal #spfDoeDialog');
  const root = document.getElementById('salesPoFulfillment') || embedded?.closest('#opsDetailModal');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const fmt = value => value == null ? '—' : new Intl.NumberFormat(undefined, {maximumFractionDigits: 3}).format(value);
  const money = value => value == null ? '—' : new Intl.NumberFormat(undefined, {minimumFractionDigits: 3, maximumFractionDigits: 3}).format(value);
  const day = value => value ? String(value).slice(0, 10) : '—';
  const text = (node, value) => { node.textContent = value == null || value === '' ? '—' : String(value); return node; };
  const el = (tag, value, className) => { const node = document.createElement(tag); if (value != null) text(node, value); if (className) node.className = className; return node; };
  const endpoint = (template, id) => template.replace(/\/0(?=\/|$)/, `/${encodeURIComponent(String(id))}`);
  let current = null;
  const dialogs = [...root.querySelectorAll('dialog')];
  const states = new WeakMap();

  async function api(url, payload) {
    const response = await fetch(url, {method: payload ? 'POST' : 'GET', credentials: 'same-origin',
      headers: {'Accept': 'application/json', ...(payload ? {'Content-Type': 'application/json', 'X-CSRFToken': csrf} : {})},
      ...(payload ? {body: JSON.stringify(payload)} : {})});
    const isJson = (response.headers.get('Content-Type') || '').toLowerCase().includes('json');
    const result = isJson ? await response.json().catch(() => null) : null;
    if (!response.ok || !result || result.ok !== true) {
      const fallback = response.status === 401 ? 'Your session expired. Sign in again before saving.' :
        response.status === 403 ? 'Your account is not authorized for this action.' :
        response.status === 409 ? 'This line changed. Refresh the history and review the current quantity before trying again.' :
        `The request could not be completed (HTTP ${response.status}). Your entered values have been kept.`;
      throw new Error(typeof result?.error === 'string' ? result.error : typeof result?.message === 'string' ? result.message : fallback);
    }
    return result;
  }

  function setError(host, message) {
    const node = host === root ? $('spfPageError') : host.querySelector('[data-spf-error]');
    node.textContent = message || ''; node.hidden = !message;
  }

  function close(dialog) {
    if (states.get(dialog)?.busy) return;
    dialog.close();
  }

  function open(dialog, options = {}) {
    const form = dialog.querySelector('form');
    form.reset(); setError(dialog, '');
    states.set(dialog, {token: crypto.randomUUID(), busy: false, ...options});
    dialog.showModal();
    form.querySelector('input:not([readonly]),textarea')?.focus();
  }

  dialogs.forEach(dialog => {
    dialog.querySelectorAll('[data-spf-close]').forEach(button => button.addEventListener('click', () => close(dialog)));
    dialog.addEventListener('cancel', event => { if (states.get(dialog)?.busy) event.preventDefault(); });
  });

  function render(data) {
    current = data;
    const line = data.line, permissions = data.permissions || {};
    text($('spfRemaining'), fmt(line.remaining_qty));
    text($('spfDoeQty'), fmt(line.doe_qty));
    text($('spfDoeRate'), money(line.doe_unit_price_difference));
    text($('spfDoeValue'), money(line.doe_value));
    $('spfSummary').hidden = false;
    root.querySelectorAll('[data-doe-money]').forEach(node => { node.hidden = !permissions.view_doe_money; });
    $('spfRecordDoe').hidden = !permissions.post_doe || !line.doe_eligible;
    $('spfRecordDoe').disabled = Number(line.doe_balance) <= 0;
    $('spfAddPenalty').hidden = !permissions.manage_penalties;
    const tbody = $('spfDoeRows'); tbody.replaceChildren();
    for (const entry of data.doe_entries || []) {
      const row = el('tr');
      const identity = el('td'); identity.append(el('strong', entry.doe_reference), el('small', day(entry.effective_date)));
      const qty = el('td', fmt(entry.quantity), 'numeric-cell'); row.append(identity, qty);
      for (const value of [entry.unit_price_difference, entry.doe_value]) {
        const cell = el('td', money(value), 'numeric-cell'); cell.hidden = !permissions.view_doe_money; row.append(cell);
      }
      const notes = el('td'); notes.append(el('span', entry.status === 'REVERSED' ? 'Reversed' : 'Posted', 'status-badge'));
      if (entry.remarks) notes.append(el('p', entry.remarks, 'spf-note'));
      notes.append(el('small', `Recorded ${day(entry.created_at)}`));
      if (entry.reversal) notes.append(el('p', `Reversal: ${entry.reversal.reason}`, 'spf-note'), el('small', `Reversed ${day(entry.reversal.created_at)}`));
      row.append(notes);
      const action = el('td');
      if (permissions.reverse_doe && line.doe_eligible && entry.status === 'POSTED') {
        const button = el('button', 'Reverse', 'btn btn-secondary btn-small'); button.type = 'button';
        button.addEventListener('click', () => {
          open($('spfReverseDialog'), {entry});
          text($('spfReverseContext'), `${entry.doe_reference} · ${fmt(entry.quantity)} units`);
        }); action.append(button);
      }
      row.append(action); tbody.append(row);
    }
    if (!(data.doe_entries || []).length) { const row = el('tr'), cell = el('td', 'No DOE entries recorded.', 'spf-empty'); cell.colSpan = permissions.view_doe_money ? 6 : 4; row.append(cell); tbody.append(row); }
    const penalties = $('spfPenaltyRows'); penalties.replaceChildren();
    for (const record of data.penalties || []) {
      const card = el('article', null, 'spf-penalty'), heading = el('header'), identity = el('div');
      identity.append(el('strong', record.penalty_reference), el('small', `${record.scope === 'PO' ? 'Whole PO' : 'This Line'} · ${day(record.penalty_date)}`));
      heading.append(identity);
      if (permissions.manage_penalties) {
        const button = el('button', 'Correct', 'btn btn-secondary btn-small'); button.type = 'button';
        button.addEventListener('click', () => openPenalty(record)); heading.append(button);
      }
      card.append(heading, el('p', record.description, 'spf-note'));
      if (record.remarks) card.append(el('small', record.remarks, 'spf-note'));
      const details = el('details'), summary = el('summary', `View History (${(record.history || []).length})`); details.append(summary);
      for (const version of record.history || []) {
        const part = el('div'); part.append(el('strong', `Version ${version.version || 1} · ${day(version.created_at)}`), el('p', version.description, 'spf-note'));
        if (version.reason) part.append(el('small', `Reason: ${version.reason}`, 'spf-note'));
        if (version.remarks) part.append(el('small', version.remarks, 'spf-note'));
        details.append(part);
      }
      card.append(details); penalties.append(card);
    }
    if (!(data.penalties || []).length) penalties.append(el('p', 'No penalty descriptions recorded.', 'spf-empty'));
    $('spfPageStatus').textContent = ''; setError(root, '');
  }

  async function refresh() { const data = await api(root.dataset.historyUrl); render(data); return data; }

  $('spfRefresh')?.addEventListener('click', async event => {
    const button = event.currentTarget; button.disabled = true;
    try { await refresh(); }
    catch (error) { setError(root, error.message); }
    finally { button.disabled = false; }
  });

  async function save(dialog, url, payload, success) {
    const state = states.get(dialog);
    if (!state || state.busy) return;
    state.busy = true; dialog.setAttribute('aria-busy', 'true');
    const controls = [...dialog.querySelectorAll('button,input,select,textarea')];
    controls.forEach(node => { node.disabled = true; }); setError(dialog, '');
    try {
      const result = await api(url, {...payload, submission_token: state.token});
      // The write response is emitted only after the backend commit. A later
      // history refresh cannot turn that successful write into a false failure.
      state.busy = false; dialog.close();
      if (embedded) {
        current.onPosted(result);
        return;
      }
      if (result.line && result.permissions) render(result);
      else {
        try { await refresh(); }
        catch (error) { setError(root, `Saved successfully. History could not refresh: ${error.message}`); }
      }
      $('spfPageStatus').textContent = result.message || success;
      window.erpPhase4?.toast?.(result.message || success);
    } catch (error) { setError(dialog, error.message || 'Unable to save. Your entered values have been kept.'); }
    finally {
      state.busy = false; dialog.removeAttribute('aria-busy');
      controls.forEach(node => { node.disabled = false; });
    }
  }

  function recordDoe() {
    if (!current?.permissions.post_doe || !current.line.doe_eligible) return;
    open($('spfDoeDialog'));
    text($('spfDoeRemaining'), fmt(current.line.doe_balance));
    $('spfDoeForm').elements.quantity.max = String(current.line.doe_balance);
    $('spfEntryValue').textContent = '—';
  }
  $('spfRecordDoe')?.addEventListener('click', recordDoe);
  $('spfDoeForm').addEventListener('input', () => {
    const form = $('spfDoeForm'), quantity = form.elements.quantity.value, rate = form.elements.unit_price_difference.value;
    // Exact thousandths for the preview. Server Decimal validation is authoritative.
    if (!/^\d+$/.test(quantity) || !/^-?\d+(\.\d{1,3})?$/.test(rate)) { $('spfEntryValue').textContent = '—'; return; }
    const sign = rate.startsWith('-') ? -1n : 1n;
    const [whole, fraction = ''] = rate.replace('-', '').split('.');
    const value = BigInt(quantity) * sign * (BigInt(whole) * 1000n + BigInt(fraction.padEnd(3, '0')));
    const absolute = value < 0 ? -value : value;
    $('spfEntryValue').textContent = `${value < 0 ? '-' : ''}${(absolute / 1000n).toLocaleString()}.${String(absolute % 1000n).padStart(3, '0')}`;
  });
  $('spfDoeForm').addEventListener('submit', event => {
    event.preventDefault(); const form = event.currentTarget;
    if (!current?.permissions.post_doe || !form.reportValidity()) return;
    save($('spfDoeDialog'), current.postUrl || root.dataset.doeUrl, {
      quantity: form.elements.quantity.value, unit_price_difference: form.elements.unit_price_difference.value,
      effective_date: form.elements.effective_date.value, remarks: form.elements.remarks.value.trim(),
      updated_at: current.line.updated_at,
      reviewed_balance: String(current.line.doe_balance),
    }, 'DOE recorded successfully.');
  });
  if (embedded) {
    window.OpsRecordDoe = (details, onPosted) => {
      const line = details?.summary;
      if (embedded.open || !details?.post_url || !line?.doe_eligible || line.doe_post_reason) return;
      current = {line, postUrl:details.post_url, permissions:{post_doe:true}, onPosted};
      text(embedded.querySelector('.spf-dialog-context'),
        ['PO ' + line.po_number, 'Line ' + line.line_number, line.item_name, line.item_code].filter(Boolean).join(' · '));
      recordDoe();
    };
    return;
  }
  $('spfReverseForm').addEventListener('submit', event => {
    event.preventDefault(); const form = event.currentTarget, state = states.get($('spfReverseDialog'));
    if (!current?.permissions.reverse_doe || !current.line.doe_eligible || !state?.entry || !form.reportValidity()) return;
    save($('spfReverseDialog'), endpoint(root.dataset.reverseUrl, state.entry.id), {reason: form.elements.reason.value.trim()}, 'DOE reversed successfully.');
  });
  function openPenalty(record = null) {
    if (!current?.permissions.manage_penalties) return;
    open($('spfPenaltyDialog'), {record});
    const form = $('spfPenaltyForm');
    $('spfPenaltyTitle').textContent = record ? 'Correct Penalty' : 'Add Penalty';
    $('spfSavePenalty').textContent = record ? 'Save Correction' : 'Save Penalty';
    $('spfPenaltyScope').hidden = Boolean(record);
    $('spfPenaltyReason').hidden = !record; form.elements.reason.required = Boolean(record);
    if (record) for (const key of ['description', 'penalty_date', 'remarks']) form.elements[key].value = record[key] || '';
  }
  $('spfAddPenalty').addEventListener('click', () => openPenalty());
  $('spfPenaltyForm').addEventListener('submit', event => {
    event.preventDefault(); const form = event.currentTarget, state = states.get($('spfPenaltyDialog'));
    if (!current?.permissions.manage_penalties || !state || !form.reportValidity()) return;
    const payload = {description: form.elements.description.value.trim(), penalty_date: form.elements.penalty_date.value || null, remarks: form.elements.remarks.value.trim()};
    let url = root.dataset.penaltyUrl;
    if (state.record) {
      url = endpoint(root.dataset.correctUrl, state.record.id);
      payload.reason = form.elements.reason.value.trim(); payload.expected_version = state.record.version;
    } else payload.operations_order_line_id = form.elements.scope.value === 'line' ? root.dataset.lineId : null;
    save($('spfPenaltyDialog'), url, payload, state.record ? 'Penalty correction saved.' : 'Penalty recorded successfully.');
  });
  refresh().catch(error => { $('spfPageStatus').textContent = ''; setError(root, error.message); });
})();
