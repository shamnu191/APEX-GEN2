/* One Admin selection, one reviewed item-level operation; no stock calculations. */
(() => {
  'use strict';
  const start = () => {
    const root = document.getElementById('adminInventoryRemoval');
    if (!root || root.dataset.bound === 'true') return;
    root.dataset.bound = 'true';
    const $ = id => document.getElementById(id);
    let config;
    try { config = JSON.parse($('airConfig').textContent); } catch { return; }
    const selected = new Map();
    const state = { rows: [], page: 1, pages: 1, total: 0, query: '', busy: false,
      loading: false, serial: 0, controller: null, preview: null, operation: null };
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
    const dialog = $('airConfirmDialog');
    const itemId = value => {
      if (typeof value === 'number' && !Number.isSafeInteger(value)) return null;
      const text = String(value ?? '');
      return /^[1-9][0-9]{0,18}$/.test(text) && BigInt(text) <= 9223372036854775807n ? text : null;
    };
    const quantity = value => {
      const text = String(value ?? '');
      if (!/^-?[0-9]+$/.test(text)) return '—';
      try { return BigInt(text).toLocaleString(); } catch { return '—'; }
    };
    const identity = row => [row.item_name || 'Item', row.item_code].filter(Boolean).join(' - ');
    const node = (tag, text, className) => {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = text;
      if (className) element.className = className;
      return element;
    };
    const error = (text, confirmation = false) => {
      const box = $(confirmation ? 'airConfirmError' : 'airError');
      box.textContent = text || '';
      box.hidden = !text;
    };
    const endpoint = value => {
      const url = new URL(value, window.location.href);
      if (url.origin !== window.location.origin) throw new Error('The inventory-removal destination is invalid. Reopen this Admin page.');
      return url;
    };
    const send = async (url, options = {}) => {
      let response;
      try { response = await fetch(endpoint(url), { credentials: 'same-origin', ...options }); }
      catch (exc) {
        if (exc.name === 'AbortError') throw exc;
        throw new Error('The server could not be reached. No removal has been confirmed. Retry this operation to check its saved result.');
      }
      const type = response.headers.get('Content-Type') || '';
      if (!/application\/(?:[\w.+-]+\+)?json/i.test(type)) {
        throw new Error(`The server returned an unexpected response (HTTP ${response.status}). No removal has been confirmed. Sign in again if your session expired, then retry.`);
      }
      let data;
      try { data = await response.json(); }
      catch { throw new Error('The server response could not be verified. Retry the same removal to check its saved result.'); }
      if (!response.ok || data?.ok !== true) {
        const exc = new Error(typeof data?.message === 'string' ? data.message : `This request could not be completed (HTTP ${response.status}).`);
        exc.status = response.status;
        exc.code = data?.code;
        throw exc;
      }
      return data;
    };
    const post = (url, value) => send(url, { method: 'POST', headers: {
      'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify(value) });
    const setBusy = value => {
      state.busy = value;
      for (const element of root.querySelectorAll('button, input, textarea')) element.disabled = value;
      $('airReview').textContent = value ? 'Preparing removal…' : 'Remove Selected Items';
      $('airConfirm').textContent = value ? 'Applying removal…' : 'Confirm Removal';
      syncSelection();
      if (!value) renderPager();
    };
    const syncSelection = () => {
      const count = selected.size;
      $('airSelectedCount').textContent = `${count} item${count === 1 ? '' : 's'} selected`;
      $('airClearSelection').disabled = state.busy || count === 0;
      $('airReview').disabled = state.busy || count === 0;
      let pageCount = 0;
      for (const row of state.rows) {
        const id = itemId(row.id);
        const checked = selected.has(id);
        if (checked) pageCount += 1;
        const box = root.querySelector(`[data-air-item="${id}"]`);
        if (box) {
          box.checked = checked;
          box.disabled = state.busy || state.loading;
          box.closest('tr').classList.toggle('is-selected', checked);
        }
      }
      $('airSelectPage').checked = state.rows.length > 0 && pageCount === state.rows.length;
      $('airSelectPage').indeterminate = pageCount > 0 && pageCount < state.rows.length;
      $('airSelectPage').disabled = state.busy || state.loading || state.rows.length === 0;
    };
    const invalidate = () => { state.preview = null; state.operation = null; error(''); };
    const renderRows = () => {
      const body = $('airItems'); body.replaceChildren();
      for (const row of state.rows) {
        const id = itemId(row.id);
        if (!id) throw new Error('An item identity could not be verified. Refresh the item list.');
        if (selected.has(id)) selected.set(id, row);
        const tr = node('tr');
        const cell = node('td', undefined, 'air-check');
        const box = node('input'); box.type = 'checkbox'; box.dataset.airItem = id;
        box.setAttribute('aria-label', `Select ${identity(row)}`);
        cell.append(box); tr.append(cell, node('td', identity(row), 'air-item-name'));
        for (const key of ['current_qty', 'available_qty', 'booked_qty', 'on_hold_qty']) tr.append(node('td', quantity(row[key]), 'numeric-cell'));
        body.append(tr);
      }
      if (!state.rows.length) {
        const tr = node('tr'), td = node('td', state.query ? 'No items match this search.' : 'No items are available.', 'air-empty');
        td.colSpan = 6; tr.append(td); body.append(tr);
      }
      syncSelection();
    };
    const renderPager = () => {
      const pager = $('airPagination'); pager.replaceChildren();
      const first = state.total ? (state.page - 1) * 10 + 1 : 0;
      const last = Math.min(state.page * 10, state.total);
      pager.append(node('span', `${first}–${last} of ${state.total} items`));
      const add = (label, page, disabled, current = false) => {
        const button = node('button', label, 'btn btn-ghost'); button.type = 'button';
        button.disabled = disabled || state.busy || state.loading;
        if (current) button.setAttribute('aria-current', 'page');
        button.dataset.airPage = String(page); pager.append(button);
      };
      add('First', 1, state.page <= 1); add('Previous', state.page - 1, state.page <= 1);
      const startPage = Math.max(1, Math.min(state.page - 4, state.pages - 9));
      for (let p = startPage; p <= Math.min(state.pages, startPage + 9); p += 1) add(String(p), p, p === state.page, p === state.page);
      add('Next', state.page + 1, state.page >= state.pages); add('Last', state.pages, state.page >= state.pages);
    };
    const load = async (query = state.query, page = state.page) => {
      const serial = ++state.serial;
      state.controller?.abort(); state.controller = new AbortController();
      state.loading = true; syncSelection(); renderPager();
      $('airListStatus').textContent = 'Loading current inventory…';
      $('airItems').closest('table').setAttribute('aria-busy', 'true');
      try {
        const url = endpoint(config.itemsUrl); url.searchParams.set('q', query); url.searchParams.set('page', String(page));
        const data = await send(url, { signal: state.controller.signal, headers: { Accept: 'application/json' } });
        if (serial !== state.serial) return;
        const pagination = data.pagination || {};
        if (!Array.isArray(data.items) || !Number.isInteger(pagination.page) || !Number.isInteger(pagination.pages) || !Number.isInteger(pagination.total)) throw new Error('The inventory list response could not be verified.');
        state.rows = data.items; state.page = pagination.page; state.pages = Math.max(1, pagination.pages);
        state.total = pagination.total; state.query = query;
        renderRows();
        $('airListStatus').textContent = 'Selections are kept when you search or change pages.';
      } catch (exc) {
        if (serial !== state.serial || exc.name === 'AbortError') return;
        error(exc.message); $('airListStatus').textContent = 'The item list could not be refreshed. Your selections are kept.';
      } finally {
        if (serial === state.serial) {
          state.loading = false; $('airItems').closest('table').setAttribute('aria-busy', 'false');
          syncSelection(); renderPager();
        }
      }
    };
    const validatePreview = (preview, ids) => {
      if (!preview || !Array.isArray(preview.items) || !/^[a-f0-9]{64}$/.test(preview.snapshot_digest || '')) throw new Error('The removal preview could not be verified. Review the selected items again.');
      const actual = new Set(preview.items.map(row => itemId(row.id ?? row.item_id)));
      if (actual.size !== ids.length || ids.some(id => !actual.has(id))) throw new Error('The preview does not match your selected items. Review the selection again.');
      if (preview.eligible !== true) {
        const blockers = Array.isArray(preview.blockers) ? preview.blockers : [];
        const reasons = blockers.slice(0, 5).map(entry => [entry.reference, entry.item, entry.reason].filter(Boolean).join(' — '));
        throw new Error(preview.message || (reasons.length ? `Removal requires reconciliation: ${reasons.join('; ')}` : 'The selected items have no current inventory to remove.'));
      }
    };
    const renderPreview = preview => {
      const body = $('airPreviewItems'); body.replaceChildren();
      for (const row of preview.items) {
        const tr = node('tr'); tr.append(node('td', identity(row), 'air-item-name'));
        tr.append(node('td', quantity(row.quantity_removed ?? row.removal_qty ?? row.current_qty), 'numeric-cell'));
        for (const key of ['booked_qty', 'on_hold_qty']) tr.append(node('td', quantity(row[key]), 'numeric-cell'));
        body.append(tr);
      }
      const commitments = Array.isArray(preview.commitments) ? preview.commitments : [];
      const list = $('airCommitmentList'); list.replaceChildren();
      for (const entry of commitments) {
        const parts = [entry.reference || entry.type || entry.kind || 'Stock commitment'];
        if (entry.item_name || entry.item_code) parts.push(identity(entry));
        if (entry.quantity !== undefined) parts.push(`Quantity ${quantity(entry.quantity)}`);
        if (entry.action || entry.reason) parts.push(entry.action || entry.reason);
        list.append(node('li', parts.join(' · ')));
      }
      $('airCommitments').hidden = commitments.length === 0;
      $('airCommitments').open = commitments.length > 0;
      $('airCommitmentsTitle').textContent = `Affected stock commitments (${commitments.length})`;
      $('airPreviewSummary').textContent = `${preview.items.length} selected item${preview.items.length === 1 ? '' : 's'} · ${commitments.length} affected stock commitment${commitments.length === 1 ? '' : 's'}. Quantities are not summed across different items.`;
      $('airPreviewRemarks').textContent = state.operation.remarks;
    };
    const openDialog = () => { if (!dialog.open) dialog.showModal(); $('airConfirm').focus(); };
    const closeDialog = () => { if (!state.busy) dialog.close(); };
    const review = async () => {
      if (state.busy) return;
      error(''); error('', true);
      const remarks = $('airRemarks').value.trim();
      if (!selected.size) { error('Select at least one item to remove.'); return; }
      if (!remarks) { error('Enter removal remarks before continuing.'); $('airRemarks').focus(); return; }
      const ids = [...selected.keys()].sort((a, b) => BigInt(a) < BigInt(b) ? -1 : BigInt(a) > BigInt(b) ? 1 : 0);
      setBusy(true);
      try {
        const response = await post(config.previewUrl, { item_ids: ids, remarks });
        validatePreview(response.preview, ids);
        state.preview = response.preview;
        state.operation = { item_ids: ids, remarks, snapshot_digest: response.preview.snapshot_digest,
          request_key: crypto.randomUUID(), origin_workspace: 'healthcare' };
        renderPreview(response.preview); openDialog();
      } catch (exc) { error(exc.message); }
      finally { setBusy(false); if (dialog.open) $('airConfirm').focus(); }
    };
    const execute = async () => {
      if (state.busy || !dialog.open || !state.preview || !state.operation) return;
      setBusy(true); error('', true);
      try {
        const response = await post(config.executeUrl, state.operation);
        const result = response.result;
        if (response.committed !== true || !result || !Array.isArray(result.items) || !result.removal_ref || !itemId(result.run_id)) throw new Error('The saved removal result could not be verified. Retry this same operation; your selections have been kept.');
        const done = new Set(result.items.map(row => itemId(row.id ?? row.item_id)));
        if (done.size !== state.operation.item_ids.length || state.operation.item_ids.some(id => !done.has(id))) throw new Error('The saved item result does not match the reviewed selection. Retry this operation to verify its status.');
        const count = state.operation.item_ids.length;
        selected.clear(); state.preview = null; state.operation = null; $('airRemarks').value = '';
        $('airSuccess').hidden = false;
        $('airSuccessDetail').textContent = `${result.removal_ref} · ${count} item${count === 1 ? '' : 's'} removed. The item masters and historical records are preserved.`;
        const pending = result.notification_status === 'pending' || result.notification_status === 'PENDING';
        $('airNotificationState').hidden = !pending;
        $('airNotificationState').textContent = pending ? 'Inventory changes are saved. Notification delivery is pending separately.' : '';
        dialog.close(); error('');
        await load();
        $('airSuccess').scrollIntoView?.({ block: 'nearest', behavior: 'auto' });
      } catch (exc) { error(exc.message, true); }
      finally { setBusy(false); }
    };
    $('airSearchForm').addEventListener('submit', event => { event.preventDefault(); if (!state.busy) load($('airQuery').value.trim(), 1); });
    $('airClearSearch').addEventListener('click', () => { if (!state.busy) { $('airQuery').value = ''; load('', 1); } });
    $('airPagination').addEventListener('click', event => { const button = event.target.closest('[data-air-page]'); if (button && !button.disabled && !state.busy) load(state.query, Number(button.dataset.airPage)); });
    $('airItems').addEventListener('change', event => {
      const id = event.target.dataset.airItem; if (!id || state.busy) return;
      const row = state.rows.find(item => itemId(item.id) === id);
      if (event.target.checked && row) selected.set(id, row); else selected.delete(id);
      invalidate(); syncSelection();
    });
    $('airSelectPage').addEventListener('change', event => {
      if (state.busy) return;
      for (const row of state.rows) { const id = itemId(row.id); if (event.target.checked) selected.set(id, row); else selected.delete(id); }
      invalidate(); syncSelection();
    });
    $('airClearSelection').addEventListener('click', () => { if (!state.busy) { selected.clear(); invalidate(); syncSelection(); } });
    $('airRemarks').addEventListener('input', invalidate);
    $('airReview').addEventListener('click', review); $('airConfirm').addEventListener('click', execute);
    $('airBack').addEventListener('click', closeDialog); $('airCloseDialog').addEventListener('click', closeDialog);
    dialog.addEventListener('cancel', event => { if (state.busy) event.preventDefault(); });
    load('', 1);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true }); else start();
})();
