/* Sales PO smart import, 0115. PostgreSQL owns the comparison and receipt.
 * The browser holds only the current ten source rows and advances bounded
 * comparison checkpoints. Only the final dialog sends confirm:true.
 */
(() => {
  'use strict';
  const root = document.getElementById('salesPoImportWorkspace');
  let submittedFilters = {q:'',status:''};
  const takeFilters = () => {submittedFilters = {q:$('poImportSearch').value.trim(),status:$('poImportStatus').value};};
  if (!root) return;
  const $ = id => document.getElementById(id);
  const base = root.dataset.root.replace(/\/$/, '');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const dialog = $('poImportConfirmDialog');
  const pendingKey = `apex.ops.smart-import.${root.dataset.user}.pending`;
  const validating = new Set(['DRAFT', 'VALIDATING']);
  const uncertainCodes = new Set(['NETWORK', 'OUTCOME_UNKNOWN', 'IN_FLIGHT']);
  const labels = {DRAFT: 'Comparing', VALIDATING: 'Comparing', VALID: 'Ready for confirmation',
    INVALID: 'Review required', COMMITTED: 'Update committed', FAILED: 'Comparison failed'};
  const rowLabels = {CHANGED: 'Ready to Update', NEW: 'New', UNCHANGED: 'No Change', INVALID: 'Invalid', CONFLICT: 'Conflict'};
  const changeLabels = {DELIVERED_UPDATED: 'Delivered Updated', LINE_CANCELLED: 'Line Cancelled', LINE_ACTIVATED: 'Line Activated', PO_STATUS_UPDATED: 'PO Status Updated', UPDATE_REQUIRED: 'Changed', CHANGED: 'Changed', UPDATE: 'Changed', NEW: 'New line',
    NEW_LINE: 'New line', NEW_REMARKS: 'New remarks', REMARKS_CHANGED: 'Remarks changed', CLEAR: 'Field cleared', CLEARED: 'Field cleared',
    REQUESTED_TARGET: 'Remaining Corrected', DERIVED_EFFECT: 'Calculated effect', DOE_RECORDED: 'DOE Recorded', DOE_CORRECTION: 'DOE Correction'};
  const changeHelp = {REQUESTED_TARGET: 'REMAINING QUANTITY requested in Excel',
    DERIVED_EFFECT: 'Recalculated from the proposed update'};
  let batch = null, token = null, uploadKey = null, page = 1, busy = false, confirming = false;
  let uncertain = false, confirmationUncertain = false, cancelRequested = false, epoch = 0;
  let pollTimer = null, dialogVersion = null, historyPage = 1, historyBusy = false, committedResult = null;
  let routingImpact = null;
  const routingPages = {orders: 0, lines: 0, invoices: 0};
  const controllers = new Set();
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]));
  const count = value => /^-?\d+$/.test(String(value ?? '')) ? BigInt(String(value)).toLocaleString('en-US') : String(value ?? '0');
  const number = value => Number(value || 0); // Row counts only; canonical IDs and Decimal values stay strings.
  const pathFor = suffix => `/batches/${encodeURIComponent(batch.id)}${suffix}`;
  const isCommitted = () => batch?.state === 'COMMITTED';
  const hasRemainingTarget = () => (batch?.summary?.update_columns || []).some(label => String(label).trim().toUpperCase().replace(/\bQTY\b/g, 'QUANTITY') === 'REMAINING QUANTITY');
  const isClosed = () => !!batch?.closed || batch?.state === 'CANCELLED';
  const hasPreview = () => !!batch && !validating.has(batch.state);
  const freshKey = () => crypto.randomUUID?.() || ([1e7] + -1e3 + -4e3 + -8e3 + -1e11).replace(/[018]/g,
    c => (Number(c) ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> Number(c) / 4).toString(16));

  function message(text, error = false, target = 'poImportMessage') {
    const el = $(target); el.textContent = text || ''; el.hidden = !text;
    el.className = `opening-message${error ? ' is-error' : ''}`;
  }
  function pending(value) {
    try { value ? window.ApexWorkspaceStorage.session.setItem(pendingKey, value) : window.ApexWorkspaceStorage.session.removeItem(pendingKey); } catch (_) {}
  }
  function rememberLocation() {
    const url = new URL(location.href);
    if (batch) url.searchParams.set('comparison', String(batch.id)); else url.searchParams.delete('comparison');
    for (const [key, value] of [['q', submittedFilters.q], ['status', submittedFilters.status], ['page', page > 1 ? String(page) : '']]) {
      if (value && batch) url.searchParams.set(key, value); else url.searchParams.delete(key);
    }
    history.replaceState(null, '', url);
  }
  function comparisonUrl(id) {
    const url = new URL(base + '/', location.origin); url.searchParams.set('comparison', String(id)); return url.pathname + url.search;
  }
  function businessTime(value) {
    if (!value) return '';
    const text = String(value), date = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(text) ? text : text + 'Z');
    if (Number.isNaN(date.getTime())) return text;
    return new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Riyadh', year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false}).format(date) + ' · Asia/Riyadh';
  }
  async function api(path, options = {}) {
    const generation = epoch, controller = new AbortController(); controllers.add(controller);
    const timer = setTimeout(() => controller.abort(), 35000);
    const headers = {Accept: 'application/json', ...(options.headers || {})};
    if (token) headers['X-Import-Token'] = token;
    if (options.body && !(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
    if ((options.method || 'GET') !== 'GET') headers['X-CSRFToken'] = csrf;
    try {
      const response = await fetch(base + path, {credentials: 'same-origin', cache: 'no-store', ...options, headers, signal: controller.signal});
      const data = await response.json().catch(() => null);
      if (generation !== epoch) throw Object.assign(new Error('Earlier workbook response ignored.'), {code: 'STALE'});
      if (!data || typeof data.ok !== 'boolean') {
        if (response.status === 403) throw Object.assign(new Error('Your account cannot access this import comparison.'), {code: 'ACCESS_DENIED', status: 403});
        if (response.status === 404) throw Object.assign(new Error('This saved import comparison is not available.'), {code: 'NOT_FOUND', status: 404});
        if (response.status===401 || response.redirected && /\/login(?:\?|$)/.test(response.url)) throw Object.assign(new Error('Your session expired. Sign in and reopen this saved comparison.'), {code: 'SESSION_EXPIRED',status:401});
        throw Object.assign(new Error('The current request could not be verified. Check the saved import status before retrying.'), {code: 'OUTCOME_UNKNOWN',status:response.status});
      }
      if (!response.ok || !data.ok) throw Object.assign(new Error(data.error || 'The import request failed.'), {code: data.code || 'REQUEST', status: response.status, data});
      return data;
    } catch (error) {
      if (generation !== epoch) throw Object.assign(new Error('Earlier workbook response ignored.'), {code: 'STALE'});
      if (error.code) throw error;
      throw Object.assign(new Error('Connection interrupted. Check the saved import status; a successful update has not been assumed.'), {code: 'NETWORK'});
    } finally { clearTimeout(timer); controllers.delete(controller); }
  }
  const post = (path, data = {}) => api(path, {method: 'POST', body: JSON.stringify(data)});
  async function task(fn) {
    if (busy) return;
    const generation = epoch; busy = true; root.setAttribute('aria-busy', 'true'); sync();
    try { await fn(); }
    catch (error) {
      if (generation !== epoch || error.code === 'STALE') return;
      if (uncertainCodes.has(error.code)) uncertain = true;
      message(error.message, true);
      if (confirmationUncertain) scheduleOutcomeCheck();
    } finally {
      if (generation === epoch) { busy = false; confirming = false; root.removeAttribute('aria-busy'); sync(); }
    }
  }
  function sync() {
    const running = validating.has(batch?.state), closed = isClosed(), committed = isCommitted();
    const complete = hasPreview(), blocked = busy || confirming || confirmationUncertain;
    $('poImportFile').disabled = blocked;
    $('poImportUploadButton').disabled = blocked || uncertain;
    $('poImportApplyFilter').disabled = busy || !complete;
    $('poImportClearFilter').disabled = busy || !complete;
    $('poImportFilters').hidden = !complete;
    $('poImportTableWrap').hidden = !complete;
    $('poImportPager').hidden = !complete;
    $('poImportPager').inert = busy;
    $('poImportConfirm').hidden = !complete || closed || committed;
    $('poImportConfirm').disabled = blocked || uncertain || batch?.state !== 'VALID' || number(batch?.summary?.invalid_rows) > 0 || number(batch?.summary?.conflict_rows) > 0;
    $('poImportConfirmApply').disabled = $('poImportConfirm').disabled;
    $('poImportCancel').hidden = !batch || committed || closed;
    $('poImportCancel').disabled = confirming || confirmationUncertain || (busy && !running) || cancelRequested;
    $('poImportCancel').textContent = cancelRequested ? 'Cancelling…' : 'Cancel Import';
    $('poImportRecompare').hidden = !complete || closed || committed;
    $('poImportRecompare').disabled = blocked || uncertain;
    $('poImportDownload').hidden = !batch || !['VALID', 'INVALID', 'COMMITTED'].includes(batch.state);
    $('poImportDownload').disabled = busy || confirming || confirmationUncertain;
    $('poImportCheck').hidden = !(uncertain || confirmationUncertain || (running && !busy));
    $('poImportCheck').disabled = busy;
    $('poImportRecoveryHelp').textContent = confirmationUncertain ? 'Checking the same confirmation until its database outcome is known.' : 'The comparison is saved. You can reopen this page or find it in My Import Comparisons.';
  }
  function renderBatch(value, result = null) {
    batch = value;
    if (result) committedResult = result;
    $('poImportPreview').hidden = false;
    $('poImportReference').textContent = `Excel Comparison Results · ${value.reference || value.id}`;
    $('poImportFilename').textContent = value.filename || '';
    const compared = businessTime(value.compared_at);
    $('poImportComparedAt').textContent = compared ? `Compared ${compared}` : '';
    const stateText = value.closed && value.state !== 'COMMITTED' ? 'Import cancelled' : labels[value.state] || value.state;
    $('poImportState').textContent = stateText;
    $('poImportState').className = `status-badge ${value.state === 'COMMITTED' ? 'success' : ['INVALID', 'FAILED'].includes(value.state) ? 'danger' : value.state === 'VALID' ? 'active' : 'neutral'}`;
    const fields = [['total_rows', 'Excel Rows Read'], ['existing_lines', 'Existing Lines Matched'], ['changed_lines', 'Lines With Changes'],
      ['new_lines', 'New Lines'], ['unchanged_lines', 'Unchanged Lines'], ['invalid_rows', 'Invalid Lines'], ['conflict_rows', 'Conflict Lines']];
    $('poImportSummary').innerHTML = fields.map(([key, label]) => `<div data-summary="${key}"${['invalid_rows', 'conflict_rows'].includes(key) && number(value.summary?.[key]) ? ' class="has-issues"' : ''}><dt>${label}</dt><dd>${esc(count(value.summary?.[key] ?? (key === 'total_rows' ? value.total_rows : 0)))}</dd></div>`).join('');
    const updateColumns = value.summary?.update_columns, referenceColumns = value.summary?.reference_columns;
    $('poImportColumns').hidden = !Array.isArray(updateColumns);
    $('poImportUpdateColumns').textContent = Array.isArray(updateColumns) && updateColumns.length ? updateColumns.join(' · ') : 'None';
    $('poImportReferenceColumnsRow').hidden = !Array.isArray(referenceColumns) || !referenceColumns.length;
    $('poImportReferenceColumns').textContent = Array.isArray(referenceColumns) ? referenceColumns.join(' · ') : '';
    $('poImportRemainingHelp').hidden = !hasRemainingTarget();
    $('poImportPhase').textContent = value.state === 'COMMITTED' ? stateText : confirmationUncertain || confirming ? 'Confirming the reviewed update' : stateText;
    $('poImportProgressText').textContent = validating.has(value.state) ? `${count(value.processed_rows)} / ${count(value.total_rows)} source rows compared. Sales Order data has not changed.` :
      value.state === 'COMMITTED' ? 'The database confirmed the complete update. This saved result can be reopened from import history.' :
      value.closed ? 'This import was cancelled. Its proposed changes were not applied.' :
      value.state === 'VALID' ? 'Review the field differences and download the comparison report before confirming.' :
      'Review the issues below. Correct the workbook or compare current data again before confirmation.';
    const bar = $('poImportProgressBar'); bar.hidden = !validating.has(value.state);
    if (!bar.hidden && number(value.total_rows) > 0) { bar.max = number(value.total_rows); bar.value = number(value.processed_rows); }
    else { bar.removeAttribute('value'); bar.removeAttribute('max'); }
    message(value.error || '', true, 'poImportError');
    const headerErrors = Array.isArray(value.summary?.header_errors) ? value.summary.header_errors : [];
    $('poImportHeaderErrors').hidden = !headerErrors.length;
    $('poImportHeaderErrorList').innerHTML = headerErrors.map(error => `<li>${esc([
      error.row ? `Header row ${error.row}` : '', error.column ? String(error.column) : '',
      error.reason || 'Check this workbook header.', error.value == null || error.value === '' ? '' : `Value: ${error.value}`
    ].filter(Boolean).join(' · '))}</li>`).join('');
    $('poImportResult').hidden = value.state !== 'COMMITTED';
    if (value.state === 'COMMITTED') {
      const stats = {...(value.summary || {}), ...(committedResult || {})};
      $('poImportResult').textContent = `Update committed: ${count(stats.updated_lines)} existing lines updated · ${count(stats.imported_lines)} new lines inserted · ${count(stats.unchanged_lines)} unchanged lines skipped · ${count(stats.failed_lines)} failed lines · ${count(stats.applied_changes)} approved differences recorded.`;
    }
    $('poImportCommitHelp').textContent = value.state === 'COMMITTED' ? 'The saved report retains the reviewed old and new values.' :
      isClosed() ? 'Start a new comparison to make further changes.' :
      value.state === 'VALID' ? 'Confirm & Apply Updates opens a final confirmation dialog.' :
      validating.has(value.state) ? 'Comparison uses saved server checkpoints. No business data changes in this stage.' :
      'Invalid or conflicting lines block the entire update. No rows are silently skipped.';
    rememberLocation(); sync();
  }
  function valueHtml(value, field) {
    if (value === null || value === '') return '<span class="po-import-blank">Blank</span>';
    if (value === undefined) return '<span class="po-import-blank">—</span>';
    const raw = String(value);
    const parts = field === 'schedule_date' && /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
    const text = parts ? `${parts[3]}-${parts[2]}-${parts[1]}` : raw;
    if (text.length > 180 || text.split('\n').length > 3) {
      return `<details class="po-import-value-details"><summary><b class="po-import-value-preview">${esc(text.slice(0, 135))}${text.length > 135 ? '…' : ''}</b><span>Show full value (${count(text.length)} characters)</span></summary><div class="po-import-value">${esc(text)}</div></details>`;
    }
    return `<div class="po-import-value">${esc(text)}</div>`;
  }
  function rowStatus(status) {
    const tone = status === 'INVALID' || status === 'CONFLICT' ? 'danger' : status === 'NEW' ? 'success' : status === 'CHANGED' ? 'warning' : 'neutral';
    return `<span class="status-badge ${tone}">${esc(rowLabels[status] || status)}</span>`;
  }
  function doeReviewHtml(row) {
    const d = row.review?.doe;
    if (!d) return '';
    const action = {ADD:'Record DOE',CORRECT:'Correct DOE',REVERSE:'Reverse DOE',UNCHANGED:'No Change'}[d.action] || '';
    const pairs = [
      ['quantity', 'DOE Quantity', d.old_quantity, d.quantity],
      ['unit_price_difference', 'DOE Unit Price Difference', d.old_unit_price_difference, d.unit_price_difference],
      ['value', 'Calculated DOE Value', d.old_value, d.value],
    ];
    return `<tr id="poImportDoeReview-${esc(row.id)}" class="po-import-source-review" data-source-row="${esc(row.id)}"><td colspan="8"><div class="po-import-review-grid"><strong>Delivery on Expense${action ? ` · ${esc(action)}` : ''}</strong>${pairs.map(([key,name,old,next]) => `<span id="poImportDoeReview-${esc(row.id)}-${key}"><b>${esc(name)}</b>: ${esc(old ?? '—')} → ${esc(next ?? '—')}</span>`).join('')}<span id="poImportDoeReview-${esc(row.id)}-difference"><b>DOE Quantity Difference</b>: ${esc(d.quantity_difference ?? '—')}</span>${d.message ? `<span id="poImportDoeReview-${esc(row.id)}-message">${esc(d.message)}</span>` : ''}${d.requires_reason ? `<span id="poImportDoeReview-${esc(row.id)}-reason">A correction reason is required at confirmation.</span>` : ''}</div></td></tr>`;
  }
  function reviewHtml(row) {
    const r = row.review;
    if (!r || r.ordered_qty === undefined) return doeReviewHtml(row);
    const pairs = [
      ['Ordered Qty', r.ordered_qty, r.proposed_ordered_qty],
      ['Invoiced Qty', r.old_invoiced, r.new_invoiced],
      ['DOE Qty', r.doe?.old_quantity ?? r.doe_qty, r.doe?.quantity ?? r.doe_qty],
      ['Historical Remaining', r.old_remaining, r.new_remaining],
      ['Line Status', r.old_line_status, r.new_line_status],
      ['PO Status', r.current_po_status, r.proposed_po_status]
    ];
    if(r.quantity_correction){const q=r.quantity_correction;pairs.push(['Automatically calculated Remaining',q.old_remaining,q.automatic_remaining]);if(q.explicit_remaining)pairs.push(['Explicit Remaining override',q.automatic_remaining,q.remaining]);if(q.old_adjustment!==q.adjustment)pairs.push(['Historical Remaining adjustment',q.old_adjustment,q.adjustment]);if(q.old_overlap!==q.overlap)pairs.push(['Reconciled historical delivery / invoice overlap',q.old_overlap,q.overlap]);}
    return `<tr id="poImportReview-${esc(row.id)}" class="po-import-source-review" data-source-row="${esc(row.id)}"><td colspan="8"><div class="po-import-review-grid"><strong>${r.ordered_changed ? 'Ordered Qty amendment supplied' : 'Ordered Qty: Unchanged'}</strong><span>Active Booked: ${esc(count(r.active_booked))} · Active Held: ${esc(count(r.active_held))}</span><span>Operational Remaining: ${esc(count(r.operational_remaining))}</span>${pairs.map(([name, old, next]) => `<span><b>${esc(name)}</b>: ${esc(old ?? '—')}${String(old??'')===String(next??'')?'':` → ${esc(next??'—')}`}</span>`).join('')}${r.remaining_message ? `<span>${esc(r.remaining_message)}</span>` : ''}</div></td></tr>` + doeReviewHtml(row);
  }
  function renderRows(rows) {
    $('poImportRows').innerHTML = rows.map(row => {
      const changes = row.changes?.length ? row.changes : [{label: row.status === 'UNCHANGED' ? 'No field changes' : row.status === 'NEW' ? 'New PO line' : 'Validation required'}];
      return changes.map((change, index) => {
        const first = index === 0, span = changes.length;
        const errors = (row.errors || []).map(error => typeof error === 'string' ? error : [error.column, error.reason || error.message, error.value == null ? '' : `Value: ${error.value}`].filter(Boolean).join(' · '));
        const type = changeLabels[change.change_type] || rowLabels[row.status] || change.change_type || row.status;
        const help = changeHelp[change.change_type];
        return `<tr id="poImportRow-${esc(row.id)}-${esc(change.field || 'status')}" data-source-row="${esc(row.id)}" data-operations-line-id="${esc(row.operations_line_id || '')}" data-field="${esc(change.field || '')}" data-change-type="${esc(change.change_type || '')}"${first ? ' class="po-import-source-start"' : ''}>` +
          (first ? `<td rowspan="${span}">${esc(count(row.excel_row))}</td><td rowspan="${span}"><strong class="mono">${esc(row.po_number)}</strong><small class="mono">Line ${esc(row.line_number)}</small></td><td rowspan="${span}">${esc(row.item_code || '—')}<small class="mono">${esc(row.nupco_code || '—')}</small><small>${esc(row.item_name || '')}</small></td>` : '') +
          `<td class="po-import-change-type"><span>${esc(type)}</span>${help ? `<small>${esc(help)}</small>` : ''}</td><td>${esc(change.label || change.field || '—')}</td><td class="po-import-old">${valueHtml(change.old_value, change.field)}</td><td class="po-import-new">${valueHtml(change.new_value, change.field)}</td>` +
          (first ? `<td rowspan="${span}">${rowStatus(row.status)}${errors.map(error => `<p class="po-import-validation-issue">${esc(error)}</p>`).join('')}</td>` : '') + '</tr>';
      }).join('') + reviewHtml(row);
    }).join('') || '<tr><td colspan="8"><div class="empty-state"><strong>No matching comparison rows</strong><span>Change the current search or result filter.</span></div></td></tr>';
  }
  function fallbackPager(data, label) {
    const current = number(data.page) || 1, pages = number(data.pages) || 1;
    const link = n => `<a href="?page=${n}" data-page="${n}" data-page-number="${n}" class="pagination-page${n===current?' is-active':''}" aria-label="Page ${n}"${n===current?' aria-current="page"':''}>${n}</a>`;
    const edge = (text,target,disabled,kind) => {
      const body=`<span class="pagination-edge-label">${text}</span><span class="pagination-edge-icon" aria-hidden="true">${kind==='first'?'«':'»'}</span>`;
      return disabled?`<span class="btn btn-ghost pagination-nav" data-page-boundary="${kind}" aria-label="${text} page" aria-disabled="true">${body}</span>`:`<a href="?page=${target}" data-page="${target}" class="btn btn-ghost pagination-nav" data-page-boundary="${kind}" aria-label="${text} page" title="${text} page">${body}</a>`;
    };
    return `<div class="pagination-row" data-apex-pagination data-page="${current}" data-pages="${pages}"><span>Page ${current} of ${pages} · ${count(data.total)} ${esc(label)}</span><nav class="pagination-actions" data-pagination-controls aria-label="Pagination">${edge('First',1,current<=1,'first')}${window.ApexPagination.numbers(current,pages).map(link).join('')}${edge('Last',pages,current>=pages,'last')}</nav></div>`;
  }
  async function loadPreview() {
    if (!batch) return;
    const params = new URLSearchParams({page: String(page), ...submittedFilters});
    const data = await api(pathFor('') + '?' + params);
    page = number(data.page) || 1; renderBatch(data.batch); renderRows(data.rows || []);
    // Only server-generated pagination markup is inserted; imported values are escaped above.
    $('poImportPager').innerHTML = data.pagination_html || fallbackPager(data, 'source lines');
    rememberLocation(); sync();
  }
  async function cancelImport() {
    cancelRequested = false;
    const data = await post(pathFor('/dismiss')); uncertain = false; confirmationUncertain = false;
    renderBatch(data.batch); message('Import cancelled. Its proposed Sales Order changes were not applied.');
    if ($('poImportHistory').open) await loadHistory();
  }
  async function compareCheckpoints() {
    while (batch && validating.has(batch.state)) {
      if (cancelRequested) { await cancelImport(); return; }
      const data = await post(pathFor('/step'), {version: batch.version, cursor: batch.cursor || 0});
      uncertain = false; renderBatch(data.batch);
    }
    if (cancelRequested) { await cancelImport(); return; }
    if (batch) await loadPreview();
    message(batch?.state === 'VALID' ? 'Comparison complete. Review the differences and download Changes Excel, then confirm the update.' :
      'Comparison complete with issues. All proposed updates remain blocked until the issues are resolved.', batch?.state !== 'VALID');
    if ($('poImportHistory').open) await loadHistory();
  }
  function scheduleOutcomeCheck() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(() => { if (confirmationUncertain && !busy) task(checkCurrent); else if (confirmationUncertain) scheduleOutcomeCheck(); }, 2000);
  }
  async function checkCurrent() {
    if (!batch && uploadKey) {
      const data = await api('/current?request_key=' + encodeURIComponent(uploadKey));
      if (data.acceptance_pending) { uncertain = true; message('The upload is still being accepted. Check Current Import again shortly.'); return; }
      if (!data.batch) { uncertain = false; pending(null); message('No accepted comparison was found for this upload. Select the workbook and upload it again.'); return; }
      token = data.token; renderBatch(data.batch); pending(null);
    }
    if (!batch) return;
    const data = await api(pathFor('/status')); renderBatch(data.batch);
    if (data.confirmation_in_progress) {
      confirmationUncertain = true; uncertain = true;
      message('The final database transaction is still running. This saved import is being checked until its outcome is confirmed.');
      scheduleOutcomeCheck(); return;
    }
    confirmationUncertain = false; uncertain = false; clearTimeout(pollTimer);
    if (validating.has(batch.state)) await compareCheckpoints();
    else {
      await loadPreview();
      message(isCommitted() ? 'Update committed successfully. The saved database result is shown below.' :
        isClosed() ? 'This import is cancelled. No proposed changes were applied.' :
        'Saved comparison status refreshed. Review this result before confirming.');
    }
  }
  async function loadHistory() {
    if (historyBusy) return;
    historyBusy = true;
    try {
      const data = await api('/history?page=' + historyPage); historyPage = number(data.page) || 1;
      $('poImportHistoryRows').innerHTML = (data.batches || []).map(row => `<tr><td class="mono">${esc(row.reference)}</td><td>${esc(row.filename)}</td><td>${esc(businessTime(row.compared_at || row.created_at))}</td><td><span class="status-badge ${row.state === 'COMMITTED' ? 'success' : row.state === 'INVALID' ? 'danger' : 'neutral'}">${esc(row.closed && row.state !== 'COMMITTED' ? 'Cancelled' : labels[row.state] || row.state)}</span></td><td>${esc(count(row.summary?.changed_lines))} / ${esc(count(row.summary?.new_lines))}</td><td><a class="btn btn-row-action" href="${esc(comparisonUrl(row.id))}">Open</a></td></tr>`).join('') || '<tr><td colspan="6">No saved comparisons for this user.</td></tr>';
      $('poImportHistoryPager').innerHTML = data.pagination_html || fallbackPager(data, 'comparisons');
      message('', false, 'poImportHistoryMessage');
    } catch (error) { if (error.code !== 'STALE') message(error.message, true, 'poImportHistoryMessage'); }
    finally { historyBusy = false; }
  }
  function reset() {
    epoch++; controllers.forEach(controller => controller.abort()); controllers.clear(); clearTimeout(pollTimer);
    batch = null; token = null; uploadKey = null; page = 1; uncertain = false; confirmationUncertain = false;
    cancelRequested = false; committedResult = null; busy = false; confirming = false;
    $('poImportPreview').hidden = true; $('poImportRows').replaceChildren(); $('poImportPager').replaceChildren();
    $('poImportSearch').value = ''; $('poImportStatus').value = ''; takeFilters(); message('');
    if (dialog.open) dialog.close(); pending(null); rememberLocation(); sync();
  }

  $('poImportFile').addEventListener('change', () => { if (!busy && !confirmationUncertain) { reset(); uploadKey = freshKey(); } });
  $('poImportUpload').addEventListener('submit', event => {
    event.preventDefault(); const file = $('poImportFile').files[0]; if (!file) return;
    // Selecting the same file again need not fire a native change event. An
    // explicit new upload after a known result gets its own idempotency key.
    if (batch && !busy && !uncertain && !confirmationUncertain) { reset(); uploadKey = freshKey(); }
    task(async () => {
      if (!/\.xlsx$/i.test(file.name)) throw new Error('Select an .xlsx Sales Orders workbook.');
      if (file.size > 50 * 1024 * 1024) throw new Error('Maximum workbook size is 50 MB.');
      if (!uploadKey) uploadKey = freshKey(); pending(uploadKey);
      message('Uploading and comparing the selected workbook. Sales Order data has not changed.');
      const form = new FormData(); form.append('file', file);
      const data = await api('/preview', {method: 'POST', body: form, headers: {'Idempotency-Key': uploadKey}});
      token = data.token; uncertain = false; page = 1; renderBatch(data.batch); pending(null);
      if (isCommitted()) await loadPreview(); else await compareCheckpoints();
    });
  });
  $('poImportCheck').addEventListener('click', () => task(checkCurrent));
  $('poImportFilters').addEventListener('submit', event => { event.preventDefault(); task(async () => { takeFilters(); page = 1; await loadPreview(); }); });
  $('poImportClearFilter').addEventListener('click', () => task(async () => { $('poImportSearch').value = ''; $('poImportStatus').value = ''; takeFilters(); page = 1; await loadPreview(); }));
  function pagerClick(event, isHistory) {
    const anchor = event.target.closest('a[href]'); if (!anchor) return; event.preventDefault();
    const url = new URL(anchor.href, location.href), next = number(anchor.dataset.page || url.searchParams.get('history_page') || url.searchParams.get('page'));
    if (next < 1 || !Number.isInteger(next)) return;
    if (isHistory) { if (!historyBusy) { historyPage = next; loadHistory(); } }
    else task(async () => { page = next; await loadPreview(); });
  }
  $('poImportPager').addEventListener('click', event => pagerClick(event, false));
  $('poImportPager').addEventListener('apex:list-size',event=>{event.preventDefault();task(async()=>{page=1;await loadPreview();});});
  $('poImportHistoryPager').addEventListener('click', event => pagerClick(event, true));
  $('poImportHistory').addEventListener('toggle', () => { if ($('poImportHistory').open) loadHistory(); });
  $('poImportCancel').addEventListener('click', () => {
    if (!batch || confirming || confirmationUncertain || isCommitted() || isClosed()) return;
    if (busy && validating.has(batch.state)) { cancelRequested = true; sync(); message('Cancelling after the current saved comparison checkpoint.'); }
    else task(cancelImport);
  });
  $('poImportRecompare').addEventListener('click', () => task(async () => {
    const data = await post(pathFor('/refresh')); page = 1; renderBatch(data.batch); await compareCheckpoints();
  }));
  $('poImportDownload').addEventListener('click', () => task(async () => {
    const response = await fetch(base + pathFor('/changes.xlsx'), {credentials: 'same-origin', cache: 'no-store', headers: {'X-Import-Token': token}});
    if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(data.error || 'Unable to download this saved comparison report.'); }
    const blob = await response.blob(), url = URL.createObjectURL(blob), anchor = document.createElement('a');
    const disposition = response.headers.get('Content-Disposition') || '';
    const supplied = disposition.match(/filename\*=UTF-8''([^;]+)/i) || disposition.match(/filename="?([^";]+)"?/i);
    let filename = `${batch.reference || 'sales_po_comparison'}_changes.xlsx`;
    if (supplied) { try { filename = decodeURIComponent(supplied[1]); } catch (_) { filename = supplied[1]; } }
    anchor.href = url; anchor.download = filename.replace(/[\\/\u0000-\u001f]/g, '_'); anchor.hidden = true;
    document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
    message('Changes Excel downloaded from this saved comparison. Review it before confirming the update.');
  }));
  function routingRows(kind) {
    if (kind === 'orders') return routingImpact?.orders || [];
    if (kind === 'lines') return routingImpact?.affected_lines || [];
    return [...(routingImpact?.eligible_invoices || []).map(row => ({...row, decision: 'Update workflow'})),
      ...(routingImpact?.retained_invoices || []).map(row => ({...row, decision: 'Retain established workflow'}))];
  }
  function renderRoutingTable(kind) {
    const rows = routingRows(kind), start = routingPages[kind] * 10;
    const headings = kind === 'orders' ? ['PO Number', 'Previous Workflow', 'New Invoices'] :
      kind === 'lines' ? ['PO / Line', 'Previous PO Type', 'Proposed PO Type', 'Workflow'] :
      ['Invoice', 'Previous Workflow', 'Proposed Workflow', 'Result'];
    const values = row => kind === 'orders' ? [row.po_number, row.previous_workflow, row.new_invoice_workflow] :
      kind === 'lines' ? [`${row.po_number} / ${row.po_line}`, row.previous_po_type, row.new_po_type,
        `${row.previous_workflow} → ${row.new_workflow}`] :
      [row.invoice_number, row.previous_workflow, row.new_workflow, `${row.decision}. ${row.reason || ''}`];
    const target = $(`poImportRouting-${kind}`);
    target.innerHTML = `<div class="po-import-routing-table"><table><thead><tr>${headings.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.slice(start, start + 10).map(row => `<tr id="poImportRouting-${kind}-${esc(row.id)}">${values(row).map(v => `<td>${esc(v || '—')}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="${headings.length}">No affected records.</td></tr>`}</tbody></table></div>` +
      (rows.length > 10 ? `<nav class="po-import-routing-pager" aria-label="${esc(kind)} workflow review pages"><button type="button" class="btn btn-ghost" id="poImportRouting-${kind}-previous" data-routing-kind="${kind}" data-routing-direction="-1" ${start === 0 ? 'disabled' : ''}>Previous</button><span>${start + 1}–${Math.min(start + 10, rows.length)} of ${count(rows.length)}</span><button type="button" class="btn btn-ghost" id="poImportRouting-${kind}-next" data-routing-kind="${kind}" data-routing-direction="1" ${start + 10 >= rows.length ? 'disabled' : ''}>Next</button></nav>` : '');
  }
  function renderRoutingImpact() {
    const target = $('poImportRoutingImpact');
    target.hidden = !routingImpact?.changed;
    if (target.hidden) { target.replaceChildren(); return; }
    target.innerHTML = `<h3 id="poImportRoutingTitle">Invoice workflow changes</h3><dl class="po-import-confirm-summary"><div><dt>Eligible invoices</dt><dd>${esc(count(routingImpact.eligible_count))}</dd></div><div><dt>Processed invoices retained</dt><dd>${esc(count(routingImpact.processed_count))}</dd></div></dl><p>New invoices use the proposed PO line classifications. Processed invoices shown below retain their established workflow and evidence.</p>` +
      [['orders', 'Sales POs'], ['lines', 'Changed PO Lines'], ['invoices', 'Affected Invoices']].map(([kind, label]) => `<details id="poImportRouting-${kind}-details"${kind === 'invoices' ? ' open' : ''}><summary id="poImportRouting-${kind}-heading">${label} (${count(routingRows(kind).length)})</summary><div id="poImportRouting-${kind}"></div></details>`).join('');
    for (const kind of ['orders', 'lines', 'invoices']) renderRoutingTable(kind);
  }
  $('poImportRoutingImpact').addEventListener('click', event => {
    const control = event.target.closest('button[data-routing-kind]');
    if (!control || control.disabled) return;
    const kind = control.dataset.routingKind;
    if (!Object.hasOwn(routingPages, kind)) return;
    routingPages[kind] = Math.max(0, Math.min(Math.ceil(routingRows(kind).length / 10) - 1,
      routingPages[kind] + Number(control.dataset.routingDirection)));
    renderRoutingTable(kind);
  });
  $('poImportConfirm').addEventListener('click', () => {
    if ($('poImportConfirm').disabled || !batch) return;
    task(async () => {
    routingImpact = null;
    for (const kind of Object.keys(routingPages)) routingPages[kind] = 0;
    if (number(batch.summary?.classification_changed_lines) > 0) {
      const data = await post(pathFor('/classification-preview'), {version: batch.version});
      routingImpact = data.classification_impact;
      renderBatch(data.batch);
    }
    dialogVersion = batch.version; $('poImportConfirmFile').textContent = `${batch.reference} · ${batch.filename}`;
    const fields = [['changed_lines', 'Existing Lines to Update'], ['new_lines', 'New Lines to Insert'], ['unchanged_lines', 'Unchanged Lines'], ['invalid_rows', 'Invalid Lines'], ['conflict_rows', 'Conflict Lines']];
    $('poImportConfirmSummary').innerHTML = fields.map(([key, label]) => `<div><dt>${label}</dt><dd>${esc(count(batch.summary?.[key]))}</dd></div>`).join('');
    $('poImportConfirmRemaining').hidden = !hasRemainingTarget();
    $('poImportReasonField').hidden=!routingImpact?.changed && !batch.summary?.doe_correction_requires_reason && !['quantity','invoiced_qty','remaining'].some(key=>(batch.summary?.uploaded_fields||[]).includes(key));
    $('poImportReasonError').hidden=true;
    renderRoutingImpact();
    dialog.showModal(); $('poImportConfirmBack').focus();
    });
  });
  $('poImportConfirmBack').addEventListener('click', () => dialog.close());
  $('poImportConfirmApply').addEventListener('click', () => {
    if (busy || !batch || $('poImportConfirmApply').disabled) return;
    const correctionReason=$('poImportCorrectionReason').value.trim();
    if(!$('poImportReasonField').hidden&&correctionReason.length<5){$('poImportReasonError').textContent='Enter a correction reason of at least 5 characters.';$('poImportReasonError').hidden=false;return;}
    dialog.close();
    task(async () => {
      confirming = true; sync(); message('Applying the reviewed changes in one database transaction. Waiting for the committed result.');
      try {
        const data = await post(pathFor('/confirm'), {version: dialogVersion, confirm: true, correction_reason: correctionReason});
        uncertain = false; confirmationUncertain = false; renderBatch(data.batch, data.result); await loadPreview();
        message(isCommitted() ? 'Update committed successfully. The actual saved result is shown below.' : 'The update result is pending. Check Current Import.');
        if (!isCommitted()) { confirmationUncertain = true; scheduleOutcomeCheck(); }
      } catch (error) {
        if (uncertainCodes.has(error.code)) { uncertain = true; confirmationUncertain = true; scheduleOutcomeCheck(); }
        else { try { const data = await api(pathFor('/status')); renderBatch(data.batch); if (!validating.has(batch.state)) await loadPreview(); } catch (_) {} }
        throw error;
      } finally { confirming = false; if ($('poImportHistory').open) await loadHistory(); sync(); }
    });
  });

  async function restore(id) {
    const data = await api(`/batches/${encodeURIComponent(id)}/access`); token = data.token; renderBatch(data.batch);
    // Probe the transactional receipt before offering another confirmation.
    await checkCurrent();
  }
  const initial = new URL(location.href);
  $('poImportSearch').value = initial.searchParams.get('q') || '';
  $('poImportStatus').value = initial.searchParams.get('status') || ''; takeFilters();
  page = Math.max(1, number(initial.searchParams.get('page')) || 1);
  sync();
  const restoreInitial = fn => task(async () => {
    const readiness = window.ApexModuleLoading?.begin({key:'sales-import-initial',label:'Sales Orders Import',essential:true,retry:()=>restoreInitial(fn)});
    try { await fn(); readiness?.done(); }
    catch(error) { readiness?.fail(error); throw error; }
  });
  if (/^\d+$/.test(initial.searchParams.get('comparison') || '')) restoreInitial(() => restore(initial.searchParams.get('comparison')));
  else {
    try { uploadKey = window.ApexWorkspaceStorage.session.getItem(pendingKey); } catch (_) {}
    if (uploadKey) { uncertain = true; restoreInitial(checkCurrent); }
  }
  window.addEventListener('pageshow', event => { if (event.persisted && batch && !busy) task(() => restore(batch.id)); });
})();
