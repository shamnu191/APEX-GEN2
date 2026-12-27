/* One live, bounded confirmation for Ready stock and Healthcare Dispatch Requests. */
(() => {
  'use strict';
  const root = document.getElementById('ff');
  const config = document.getElementById('dispatch-confirm-config');
  if (!root || !config || root.dataset.compactDispatchBound) return;
  root.dataset.compactDispatchBound = '1';
  const byId = id => document.getElementById(id);
  const tr = (en, ar) => root.dir === 'rtl' ? ar : en;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[ch]));
  const MAX_QUANTITY = 9223372036854775807n;
  const selected = new Map();
  const openedRequestLinks = new Set();
  const dialog = byId('dispatch-confirm-dialog');
  let modal = null, readFlight = null, readSerial = 0;

  function whole(value, label = tr('Quantity', 'الكمية'), allowBlank = false) {
    const text = String(value ?? '').trim();
    if (allowBlank && !text) return 0n;
    if (!/^\d+$/.test(text)) throw Error(label + ': ' + tr('enter a whole, non-negative quantity.', 'أدخل كمية صحيحة غير سالبة.'));
    const number = BigInt(text);
    if (number > MAX_QUANTITY) throw Error(label + ': ' + tr('quantity is outside the supported range.', 'الكمية خارج النطاق المسموح.'));
    return number;
  }
  function identity(value) {
    if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value) || BigInt(value) > MAX_QUANTITY) {
      throw Error(tr('The stock identity is invalid. Reload the current records.', 'هوية المخزون غير صالحة. أعد تحميل السجلات الحالية.'));
    }
    return value;
  }
  function sourceKey(row) {
    const allocation = identity(row.allocation_id);
    const prepared = row.prepared_pick_id ? identity(row.prepared_pick_id) : null;
    const key = prepared ? 'prepared:' + prepared : 'allocation:' + allocation;
    if (row.source_key && row.source_key !== key) throw Error(tr('The selected stock reference changed.', 'تغير مرجع المخزون المحدد.'));
    return key;
  }
  const tag = key => key.replace(':', '-');
  const format = value => whole(value, '', true).toLocaleString();
  function localURL(value) {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin) throw Error(tr('The dispatch address is invalid.', 'عنوان الإرسال غير صالح.'));
    return url;
  }
  function token() {
    if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    const values = crypto.getRandomValues(new Uint8Array(24));
    return [...values].map(value => value.toString(16).padStart(2, '0')).join('');
  }
  function csrf() { return document.querySelector('meta[name="csrf-token"]')?.content || ''; }
  function error(message) {
    const node = byId('dispatch-confirm-error');
    node.textContent = message || '';
    node.hidden = !message;
  }
  function resultNotice(message, options = {}) {
    const notice = byId('dispatch-result');
    notice.replaceChildren(document.createTextNode(message));
    notice.hidden = false;
    notice.classList.toggle('ff-error', !!options.error);
    notice.classList.toggle('ff-ok', !options.error);
    if (options.retry) {
      const retry = document.createElement('button');
      retry.id = 'dispatch-result-retry';
      retry.type = 'button';
      retry.className = 'ff-secondary';
      retry.textContent = tr('Retry same confirmation', 'إعادة محاولة التأكيد نفسه');
      retry.addEventListener('click', () => { if (modal?.uncertain) { dialog.showModal(); syncControls(); } });
      notice.append(' ', retry);
    }
    if (options.history) {
      const link = document.createElement('a');
      link.id = 'dispatch-result-history';
      link.href = localURL(config.dataset.historyUrl).href;
      link.textContent = tr('View Dispatched', 'عرض المرسل');
      notice.append(' ', link);
    }
  }

  function rows() { return [...root.querySelectorAll('[data-ready-source]')]; }
  function readReadyRow(row) {
    const value = {
      allocation_id: identity(row.dataset.allocationId),
      prepared_pick_id: row.dataset.preparedPickId ? identity(row.dataset.preparedPickId) : null,
      source_key: row.dataset.readySource,
      work_id: identity(row.dataset.workId),
      available: String(whole(row.dataset.available)),
      item_name: row.dataset.item || '', uom: row.dataset.unit || '', reference: row.dataset.reference || ''
    };
    sourceKey(value);
    return value;
  }
  function updateSelectionSummary() {
    // Historic prepared/customer screens retain the same control IDs. Their
    // existing controller owns those controls after in-place stage navigation.
    if (!byId('ship-picks')?.matches('[data-compact-dispatch]')) return;
    const totals = new Map();
    let invalid = false;
    for (const pick of selected.values()) {
      try {
        const amount = whole(pick.qty);
        if (!amount || amount > whole(pick.available)) { invalid = true; continue; }
        totals.set(pick.uom, (totals.get(pick.uom) || 0n) + amount);
      } catch (_) { invalid = true; }
    }
    const summary = byId('ship-total');
    if (summary) summary.textContent = selected.size
      ? tr('Selected ', 'المحدد ') + selected.size + ' · ' + [...totals].map(([unit, amount]) => amount.toLocaleString() + ' ' + unit).join(' · ')
      : '';
    const submit = byId('ship-prepare');
    if (submit) submit.disabled = !selected.size || invalid || !!modal?.saving;
    const visible = rows().map(row => row.querySelector('[data-ready-check]')).filter(Boolean);
    const all = byId('ship-all');
    if (all) {
      const checked = visible.filter(input => input.checked).length;
      all.checked = !!visible.length && checked === visible.length;
      all.indeterminate = checked > 0 && checked < visible.length;
      all.disabled = !visible.length || !!modal?.saving;
    }
  }
  function paintReadyRow(row) {
    const input = row.querySelector('[data-ready-qty]'), check = row.querySelector('[data-ready-check]');
    if (!input || !check) return;
    const key = row.dataset.readySource, pick = selected.get(key);
    const current = readReadyRow(row);
    if (pick) Object.assign(pick, current);
    check.checked = !!pick;
    input.value = pick?.qty || '';
    let remaining = whole(current.available), problem = '';
    if (pick) {
      try {
        remaining -= whole(pick.qty);
        if (remaining < 0n) problem = tr('Exceeds current ready quantity.', 'تتجاوز الكمية الجاهزة الحالية.');
      } catch (failure) { problem = failure.message; }
    }
    input.setCustomValidity(problem);
    input.setAttribute('aria-invalid', String(!!problem));
    row.classList.toggle('is-selected', !!pick);
    const hint = row.querySelector('[data-ready-remaining]');
    if (hint) hint.textContent = problem || (pick
      ? remaining.toLocaleString() + ' ' + tr('remaining', 'متبقي')
      : tr('Not selected', 'غير محدد'));
  }
  function repaintReady() {
    try { rows().forEach(paintReadyRow); updateSelectionSummary(); }
    catch (failure) { resultNotice(failure.message, {error: true}); }
  }
  function changeReady(input, checking = false) {
    const row = input.closest('[data-ready-source]');
    if (!row) return;
    try {
      const current = readReadyRow(row), key = current.source_key;
      const quantity = row.querySelector('[data-ready-qty]');
      if (checking && !input.checked) selected.delete(key);
      else {
        const raw = checking ? quantity.value.trim() || current.available : quantity.value.trim();
        if (!raw || /^0+$/.test(raw)) selected.delete(key);
        else selected.set(key, {...current, qty: raw});
      }
      paintReadyRow(row); updateSelectionSummary();
    } catch (failure) { resultNotice(failure.message, {error: true}); }
  }

  function normaliseGroups(data) {
    if (!Array.isArray(data.groups)) throw Error(tr('The dispatch review was incomplete. Retry the current selection.', 'مراجعة الإرسال غير مكتملة. أعد محاولة الاختيار الحالي.'));
    const groups = new Map(), choices = new Map(), proposal = new Map();
    for (const value of data.groups) {
      const work = identity(value.work_id);
      if (groups.has(work)) throw Error(tr('A dispatch item was repeated. Reload the review.', 'تكرر صنف في الإرسال. أعد تحميل المراجعة.'));
      const group = {...value, work_id: work, po_id: identity(value.po_id), item_id: identity(value.item_id),
        limit_qty: String(whole(value.limit_qty)), requested_qty: value.requested_qty == null ? null : String(whole(value.requested_qty)), choices: []};
      for (const raw of value.choices || []) {
        const key = sourceKey(raw);
        if (choices.has(key)) throw Error(tr('A stock source was repeated. Reload the review.', 'تكرر مصدر مخزون. أعد تحميل المراجعة.'));
        const choice = {...raw, source_key: key, work_id: work, allocation_id: identity(raw.allocation_id),
          prepared_pick_id: raw.prepared_pick_id ? identity(raw.prepared_pick_id) : null, available: String(whole(raw.available))};
        choices.set(key, choice); group.choices.push(choice);
      }
      for (const raw of value.picks || []) {
        const key = sourceKey(raw), amount = whole(raw.qty);
        if (amount) proposal.set(key, String(amount));
      }
      groups.set(work, group);
    }
    for (const [key] of proposal) if (!choices.has(key)) throw Error(tr('An eligible suggested batch is missing. Refresh the review.', 'دفعة مقترحة مؤهلة غير موجودة. حدّث المراجعة.'));
    return {groups, choices, proposal};
  }
  function invalidateAttempt() {
    if (modal?.lastAttempt && !modal.uncertain && !modal.saving) {
      modal.requestKey = token(); modal.lastAttempt = null;
    }
  }
  function amounts() {
    const totals = new Map(), units = new Map();
    let problem = '', positive = 0;
    if (!modal) return {totals, units, problem, positive};
    for (const [key, raw] of modal.quantities) {
      const choice = modal.choices.get(key), group = choice && modal.groups.get(choice.work_id);
      try {
        const amount = whole(raw);
        if (!amount) continue;
        if (!choice || !group) throw Error(tr('A selected batch is no longer in this authorized review.', 'لم تعد دفعة محددة ضمن هذه المراجعة المصرح بها.'));
        if (amount > whole(choice.available)) throw Error(group.item_name + ': ' + tr('the dispatch quantity exceeds this batch’s available quantity.', 'كمية الإرسال تتجاوز الكمية المتاحة لهذه الدفعة.'));
        totals.set(choice.work_id, (totals.get(choice.work_id) || 0n) + amount);
        units.set(group.uom || '', (units.get(group.uom || '') || 0n) + amount); positive += 1;
      } catch (failure) { problem ||= failure.message; }
    }
    for (const [work, amount] of totals) {
      const group = modal.groups.get(work);
      if (amount > whole(group.limit_qty)) problem ||= group.item_name + ': ' + tr('selected quantities exceed the current request or order balance.', 'الكميات المحددة تتجاوز رصيد الطلب الحالي.');
    }
    return {totals, units, problem, positive};
  }
  function syncControls() {
    if (!modal) return;
    const totals = amounts(), locked = modal.saving || modal.uncertain || modal.loading;
    dialog.querySelectorAll('[data-dispatch-qty],[data-dispatch-choice]').forEach(input => { input.disabled = locked; });
    byId('dispatch-confirm-submit').disabled = modal.saving || modal.loading || (!modal.uncertain && (!modal.reviewed || !totals.positive || !!totals.problem));
    byId('dispatch-confirm-submit').textContent = modal.saving ? tr('Confirming…', 'جار التأكيد…')
      : modal.uncertain ? tr('Retry same confirmation', 'إعادة محاولة التأكيد نفسه') : modal.needsDocument ? tr('Prepare for document upload','تجهيز لرفع المستند') : tr('Confirm Dispatch', 'تأكيد الإرسال');
    byId('dispatch-confirm-back').disabled = modal.saving;
    byId('dispatch-confirm-close').disabled = modal.saving;
    byId('dispatch-confirm-fefo').disabled = locked;
    byId('dispatch-confirm-search').disabled = modal.saving || modal.uncertain;
    byId('dispatch-confirm-search-button').disabled = modal.saving || modal.uncertain;
    byId('dispatch-confirm-form').setAttribute('aria-busy', String(modal.saving || modal.loading));
    byId('dispatch-confirm-loading').hidden = !modal.loading;
    byId('dispatch-confirm-totals').textContent = totals.positive
      ? tr('Dispatch total · ', 'إجمالي الإرسال · ') + [...totals.units].map(([unit, amount]) => amount.toLocaleString() + ' ' + unit).join(' · ')
      : tr('Select a positive quantity to dispatch.', 'حدد كمية موجبة للإرسال.');
    for (const [work, group] of modal.groups) {
      const remaining = whole(group.limit_qty) - (totals.totals.get(work) || 0n);
      const target = byId('dispatch-group-balance-' + work);
      if (target) target.textContent = tr('Remaining after dispatch ', 'المتبقي بعد الإرسال ') + remaining.toLocaleString() + ' ' + (group.uom || '');
    }
    if (totals.problem && !modal.uncertain && !modal.loading) error(totals.problem);
    updateSelectionSummary();
  }
  function renderGroups() {
    const request = !!modal.requestId;
    const headers = [tr('Item Name', 'اسم الصنف'), request ? tr('Requested Qty', 'الكمية المطلوبة') : tr('Ready Qty', 'الكمية الجاهزة'),
      tr('Batch Number', 'رقم الدفعة'), 'MFG', 'EXP', tr('Available Qty', 'الكمية المتاحة'), tr('Dispatch Qty', 'كمية الإرسال')];
    let html = '';
    for (const group of modal.groups.values()) {
      const scope = group.choices;
      html += `<section class="dispatch-review-group" id="dispatch-group-${group.work_id}" data-dispatch-work="${group.work_id}">
        <div class="dispatch-group-heading"><strong>${esc(group.reference)}</strong><small id="dispatch-group-balance-${group.work_id}"></small></div>
        <div class="dispatch-review-scroll"><table id="dispatch-group-table-${group.work_id}" class="ff-table dispatch-review-table"><thead><tr>${headers.map((caption, index) => `<th id="dispatch-heading-${group.work_id}-${index}">${esc(caption)}</th>`).join('')}</tr></thead><tbody>`;
      for (const choice of scope) {
        const key = choice.source_key, suffix = tag(key), raw = modal.quantities.get(key) || '0';
        let positive = false; try { positive = whole(raw) > 0n; } catch (_) { /* Preserve invalid text for correction. */ }
        html += `<tr id="dispatch-choice-${suffix}" class="${positive ? 'is-selected' : ''}" data-dispatch-source="${esc(key)}">
          <td data-label="${esc(headers[0])}"><strong>${esc(group.item_name)}</strong><small>${esc(group.item_code)}${group.uom ? ' · ' + esc(group.uom) : ''}</small></td>
          <td data-label="${esc(headers[1])}" class="dispatch-number">${format(request ? group.requested_qty ?? group.limit_qty : group.limit_qty)}</td>
          <td data-label="${esc(headers[2])}"><label class="dispatch-batch-choice" for="dispatch-check-${suffix}"><input id="dispatch-check-${suffix}" type="checkbox" data-dispatch-choice="${esc(key)}" ${positive ? 'checked' : ''}><span>${esc(choice.batch)}</span></label>${choice.prepared_pick_id ? `<small>${tr('Prepared stock', 'مخزون مجهز')}</small>` : ''}</td>
          <td data-label="MFG">${esc(choice.mfg || '—')}</td><td data-label="EXP">${esc(choice.exp || '—')}</td>
          <td data-label="${esc(headers[5])}" class="dispatch-number">${format(choice.available)}</td>
          <td data-label="${esc(headers[6])}"><input id="dispatch-qty-${suffix}" data-dispatch-qty="${esc(key)}" type="text" inputmode="numeric" pattern="[0-9]+" maxlength="19" value="${esc(raw)}" aria-label="${esc(tr('Dispatch quantity for', 'كمية الإرسال للصنف'))} ${esc(group.item_name)} · ${esc(choice.batch)}"></td></tr>`;
      }
      if (!scope.length) html += `<tr><td colspan="7">${tr('No eligible batches currently match.', 'لا توجد دفعات مؤهلة مطابقة حاليًا.')}</td></tr>`;
      html += '</tbody></table></div></section>';
    }
    byId('dispatch-confirm-items').innerHTML = html || `<p class="ff-muted">${tr('No eligible stock is currently available for this selection.', 'لا يوجد مخزون مؤهل متاح حاليًا لهذا الاختيار.')}</p>`;
    byId('dispatch-confirm-fefo').hidden = !modal.groups.size;
    byId('dispatch-confirm-search-tools').hidden = !modal.canSearch;
    byId('dispatch-confirm-search-hint').textContent = modal.truncated
      ? tr('More eligible batches exist. Search by batch number to narrow the choices; selected batches remain included.', 'توجد دفعات مؤهلة إضافية. ابحث برقم الدفعة لتحديد الخيارات؛ تبقى الدفعات المحددة مشمولة.') : '';
    syncControls();
  }
  async function readResponse(response) {
    const data = response.headers.get('content-type')?.includes('json') ? await response.json().catch(() => null) : null;
    if (!response.ok || response.redirected || !data?.ok) {
      const failure = Error(data?.error || data?.message || ([401, 403].includes(response.status) || response.redirected
        ? tr('Your session or dispatch permission changed. Sign in again or refresh your access.', 'تغيرت الجلسة أو صلاحية الإرسال. سجّل الدخول مجددًا أو حدّث الصلاحيات.')
        : tr('Unable to complete the dispatch request. Review the current stock and retry.', 'تعذر إكمال طلب الإرسال. راجع المخزون الحالي وأعد المحاولة.')));
      failure.status = response.status; failure.data = data; failure.redirected = response.redirected;
      throw failure;
    }
    return data;
  }
  function readSelection() {
    const current = [];
    for (const [key, qty] of modal.quantities) {
      const choice = modal.choices.get(key);
      if (choice && /^\d+$/.test(qty) && whole(qty) > 0n) current.push({allocation_id: choice.allocation_id,
        prepared_pick_id: choice.prepared_pick_id, qty: String(whole(qty))});
    }
    return current.length ? current : modal.initialPicks;
  }
  async function loadReview(searching = false) {
    if (!modal || modal.saving || modal.uncertain) return;
    const state = modal, serial = ++readSerial;
    readFlight?.abort(); const controller = readFlight = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 20000);
    const oldQuantities = new Map(state.quantities);
    const loading=byId('dispatch-confirm-loading');
    if (window.ApexModuleLoading) loading.replaceChildren(window.ApexModuleLoading.localCard());
    state.loading = true; error(''); syncControls();
    try {
      const args = {allocation_id: state.allocations, prepared_pick_id: state.prepared,
        delivery_request_id: state.requestId, picks: readSelection(), q: state.q};
      const response = await fetch(localURL(config.dataset.reviewUrl), {method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf()}, body: JSON.stringify(args), signal: controller.signal});
      const data = await readResponse(response);
      if (modal !== state || serial !== readSerial || controller.signal.aborted) return;
      state.needsDocument = data.requires_dispatch_file;
      const reviewed = normaliseGroups(data);
      state.groups = reviewed.groups; state.choices = reviewed.choices; state.proposal = reviewed.proposal;
      state.quantities = searching ? oldQuantities : new Map(reviewed.proposal);
      if (!searching && state.initialPicks.length) {
        state.quantities.clear();
        for (const pick of state.initialPicks) state.quantities.set(sourceKey(pick), String(whole(pick.qty)));
      }
      for (const [key, value] of state.quantities) {
        if (!state.choices.has(key) && whole(value, '', true) > 0n) throw Error(tr('A selected batch is no longer eligible. Review the current selection before dispatch.', 'لم تعد دفعة محددة مؤهلة. راجع الاختيار الحالي قبل الإرسال.'));
      }
      state.truncated = !!data.choices_truncated || [...reviewed.groups.values()].some(group => group.choices_truncated);
      state.canSearch = state.canSearch || state.truncated || state.choices.size > 12;
      if (data.reference) byId('dispatch-confirm-reference').textContent = data.reference;
      state.loading = false; state.reviewed = true; renderGroups();
    } catch (failure) {
      if (modal !== state || serial !== readSerial) return;
      state.loading = false; state.reviewed = false;
      if (failure.redirected || [401, 403].includes(failure.status)) {
        state.groups.clear(); state.choices.clear(); state.quantities.clear();
        byId('dispatch-confirm-items').replaceChildren(); selected.clear(); repaintReady();
      }
      error(failure.name === 'AbortError' ? tr('Stock review took too long. Press Enter in batch search to retry.', 'استغرقت مراجعة المخزون وقتًا طويلاً. استخدم البحث لإعادة المحاولة.') : failure.message);
      state.canSearch = true; byId('dispatch-confirm-search-tools').hidden = false;
      syncControls(); byId('dispatch-confirm-submit').disabled = true;
    } finally {
      clearTimeout(timeout); if (readFlight === controller) readFlight = null;
    }
  }
  function open(requestId = null, reference = '') {
    if (modal?.saving) return;
    if (modal?.uncertain) { if (!dialog.open) dialog.showModal(); syncControls(); return; }
    const initial = requestId ? [] : [...selected.values()].map(pick => ({allocation_id: pick.allocation_id,
      prepared_pick_id: pick.prepared_pick_id, source_key: pick.source_key, qty: String(whole(pick.qty))}));
    if (!requestId && !initial.length) return;
    modal = {requestId: requestId ? identity(requestId) : null, requestKey: token(), initialPicks: initial,
      allocations: initial.filter(pick => !pick.prepared_pick_id).map(pick => pick.allocation_id),
      prepared: initial.filter(pick => pick.prepared_pick_id).map(pick => pick.prepared_pick_id),
      groups: new Map(), choices: new Map(), proposal: new Map(), quantities: new Map(),
      q: '', saving: false, loading: false, uncertain: false, reviewed: false, canSearch: false, truncated: false,
      lastAttempt: null, frozenBody: null};
    byId('dispatch-confirm-reference').textContent = reference || tr('Selected ready items', 'الأصناف الجاهزة المحددة');
    byId('dispatch-confirm-items').replaceChildren();
    byId('dispatch-confirm-search').value = '';
    byId('dispatch-confirm-search-tools').hidden = true;
    byId('dispatch-confirm-fefo').hidden = true;
    byId('dispatch-confirm-totals').textContent = '';
    error(''); if (!dialog.open) dialog.showModal(); void loadReview();
  }
  function close() {
    if (modal?.saving) return;
    readSerial += 1; readFlight?.abort(); readFlight = null;
    if (modal?.uncertain) resultNotice(tr('The confirmation outcome is not yet known. Retry the same confirmation or check Dispatched.',
      'لم تتضح نتيجة التأكيد بعد. أعد محاولة التأكيد نفسه أو تحقق من المرسل.'), {error: true, retry: true, history: true});
    else modal = null;
    dialog.close();
  }
  function updateChoice(input, checking = false) {
    if (!modal || modal.saving || modal.uncertain) return;
    const key = checking ? input.dataset.dispatchChoice : input.dataset.dispatchQty;
    const choice = modal.choices.get(key); if (!choice) return;
    invalidateAttempt();
    const field = byId('dispatch-qty-' + tag(key));
    const check = byId('dispatch-check-' + tag(key));
    let raw = field.value.trim();
    if (checking) {
      if (!input.checked) raw = '0';
      else if (!/^\d+$/.test(raw) || whole(raw) === 0n) {
        const totals = amounts(), group = modal.groups.get(choice.work_id);
        const remaining = whole(group.limit_qty) - (totals.totals.get(choice.work_id) || 0n);
        raw = String(remaining <= 0n ? 0n : remaining < whole(choice.available) ? remaining : whole(choice.available));
      }
    }
    modal.quantities.set(key, raw || '0');
    if (checking) field.value = raw;
    let amount = 0n, problem = '';
    try { amount = whole(raw, '', true); if (amount > whole(choice.available)) problem = tr('Exceeds available quantity.', 'تتجاوز الكمية المتاحة.'); }
    catch (failure) { problem = failure.message; }
    field.setCustomValidity(problem); field.setAttribute('aria-invalid', String(!!problem));
    check.checked = amount > 0n; field.closest('tr').classList.toggle('is-selected', amount > 0n);
    error(''); syncControls();
  }
  function payload() {
    const state = amounts();
    if (!modal?.reviewed || state.problem || !state.positive) throw Error(state.problem || tr('Review a positive eligible quantity before confirming.', 'راجع كمية موجبة مؤهلة قبل التأكيد.'));
    const picks = [];
    for (const [key, raw] of modal.quantities) {
      const amount = whole(raw); if (!amount) continue;
      const choice = modal.choices.get(key);
      picks.push({allocation_id: choice.allocation_id, ...(choice.prepared_pick_id ? {prepared_pick_id: choice.prepared_pick_id} : {}),
        qty: String(amount)});
    }
    return {request_key: modal.requestKey, picks, ...(modal.requestId ? {delivery_request_id: modal.requestId} : {})};
  }
  async function refreshWindow() {
    if (window.ApexLifeFlow?.refreshSaved) {
      const result = await window.ApexLifeFlow.refreshSaved();
      if (!result) throw Error(tr('The dispatch was saved; refresh the list to see its remaining quantities.', 'تم حفظ الإرسال؛ حدّث القائمة لرؤية الكميات المتبقية.'));
      return;
    }
    const current = byId('ff-watch');
    const response = await fetch(location.href, {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'text/html'}});
    if (!response.ok || response.redirected) throw Error();
    const page = new DOMParser().parseFromString(await response.text(), 'text/html'), next = page.getElementById('ff-watch');
    if (!next || next.dataset.owner !== root.dataset.owner || next.dataset.liveUrl !== current?.dataset.liveUrl) throw Error();
    next.querySelectorAll('script').forEach(node => node.remove());
    const positions = [...current.querySelectorAll('[data-ff-scroll][id]')].map(node => [node.id, node.scrollTop, node.scrollLeft]);
    current.replaceChildren(...next.childNodes); current.dataset.revision = next.dataset.revision;
    for (const [id, top, left] of positions) byId(id)?.scrollTo(left, top);
    document.dispatchEvent(new CustomEvent('ff:updated'));
  }
  async function submit(event) {
    event.preventDefault();
    const state = modal; if (!state || state.saving || state.loading) return;
    let body;
    try { body = state.uncertain ? state.frozenBody : JSON.stringify(payload()); }
    catch (failure) { error(failure.message); return; }
    if (!body) return;
    state.frozenBody = body; state.lastAttempt = body; state.saving = true;
    error(''); syncControls(); byId('ff-content').dataset.saving = '1';
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 45000);
    let saved = null;
    try {
      const response = await fetch(localURL(config.dataset.submitUrl), {method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf()}, body, signal: controller.signal});
      saved = await readResponse(response);
      state.uncertain = false; state.saving = false;
      selected.clear(); dialog.close(); modal = null;
      const defaults = ['flow.shipping', 'flow.dispatch_requests', 'flow.dispatched', 'flow.orders', 'flow.production',
        'inventory.inventory_summary', 'inventory.inventory_details', 'inventory.item_analysis', 'operations.order_tracking'];
      window.dispatchEvent(new CustomEvent('apex:business-saved', {detail: {datasets: Array.isArray(saved.datasets) ? saved.datasets : defaults}}));
      root.dispatchEvent(new CustomEvent('ff:dispatch-saved', {bubbles: true, detail: {confirmation_id: saved.confirmation_id, loads: saved.loads || []}}));
      const text = saved.message || (saved.sync_pending ? tr('Dispatch saved. Healthcare synchronization is pending; delivery will retry safely.',
        'تم حفظ الإرسال. مزامنة هيلث كير معلقة؛ ستُعاد محاولة التسليم بأمان.')
        : tr('Dispatch confirmed. Healthcare receipt is pending arrival.', 'تم تأكيد الإرسال. استلام هيلث كير بانتظار الوصول.'));
      if(saved.prepared){
        resultNotice(text);
        for(const load of saved.loads){
          const link=document.createElement('a');
          link.className='ff-secondary';link.href=localURL(load.url);link.textContent=load.reference;
          byId('dispatch-result').append(' ',link);
        }
        delete byId('ff-content').dataset.saving;
        try{await refreshWindow()}catch(_){/* Keep the saved links available. */}
        repaintReady();return;
      }
      resultNotice(text, {history: true});
      delete byId('ff-content').dataset.saving;
      try { await refreshWindow(); }
      catch (_) { resultNotice(text + ' ' + tr('Refresh this list to see the latest remaining quantities.', 'حدّث هذه القائمة لرؤية أحدث الكميات المتبقية.'), {history: true}); }
      repaintReady();
    } catch (failure) {
      if (saved) return;
      const definite = failure.data?.committed === false;
      state.uncertain = !definite;
      error(definite ? failure.message : tr('The confirmation result could not be verified. Retry uses the same operation and quantities, so an already saved dispatch will not be posted twice.',
        'تعذر التحقق من نتيجة التأكيد. تستخدم إعادة المحاولة العملية والكميات نفسها حتى لا يُسجّل الإرسال المحفوظ مرتين.'));
    } finally {
      clearTimeout(timeout); state.saving = false;
      delete byId('ff-content').dataset.saving;
      if (modal === state) syncControls();
    }
  }

  root.addEventListener('input', event => {
    if (event.target.matches('[data-ready-qty]')) changeReady(event.target);
    else if (event.target.matches('[data-dispatch-qty]')) updateChoice(event.target);
  });
  root.addEventListener('change', event => {
    if (event.target.matches('[data-ready-check]')) changeReady(event.target, true);
    else if (event.target.matches('[data-dispatch-choice]')) updateChoice(event.target, true);
    else if (event.target.id === 'ship-all') {
      const checked = event.target.checked;
      for (const row of rows()) { const box = row.querySelector('[data-ready-check]'); if (box && !box.disabled) { box.checked = checked; changeReady(box, true); } }
    }
  });
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-open-dispatch-request]');
    if (!button || button.disabled) return;
    event.preventDefault();
    try { open(button.dataset.openDispatchRequest, button.dataset.requestReference); }
    catch (failure) { resultNotice(failure.message, {error: true}); }
  });
  root.addEventListener('submit', event => {
    if (!event.target.matches('#ship-picks[data-compact-dispatch]')) return;
    event.preventDefault();
    try { open(); } catch (failure) { resultNotice(failure.message, {error: true}); }
  });
  byId('dispatch-confirm-form').addEventListener('submit', submit);
  byId('dispatch-confirm-close').addEventListener('click', close);
  byId('dispatch-confirm-back').addEventListener('click', close);
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  byId('dispatch-confirm-fefo').addEventListener('click', () => {
    if (!modal || modal.saving || modal.uncertain) return;
    invalidateAttempt(); modal.quantities = new Map(modal.proposal); error(''); renderGroups();
  });
  const search = () => {
    if (!modal || modal.saving || modal.uncertain) return;
    modal.q = byId('dispatch-confirm-search').value.trim(); void loadReview(true);
  };
  byId('dispatch-confirm-search-button').hidden = true;
  byId('dispatch-confirm-search').placeholder = tr('Batch · Press Enter to search', 'الدفعة · اضغط إدخال للبحث');
  window.ApexEnter.bind(byId('dispatch-confirm-search'), search);
  function openRequestLink() {
    const id = new URL(location.href).searchParams.get('selected');
    if (!id || !/^[1-9]\d*$/.test(id) || openedRequestLinks.has(id) || modal) return;
    // A notification link may open only the exact authorized pending row that
    // the server rendered. Unknown, revoked and completed records stay closed.
    const button = byId('dispatch-request-open-' + id);
    if (!button || button.disabled || button.dataset.openDispatchRequest !== id) return;
    openedRequestLinks.add(id);
    try { open(id, button.dataset.requestReference); }
    catch (failure) { resultNotice(failure.message, {error: true}); }
  }
  document.addEventListener('ff:updated', () => { repaintReady(); openRequestLink(); });
  window.addEventListener('apex:workspace-access-revoked', () => {
    readSerial += 1; readFlight?.abort(); selected.clear();
    if (modal && !modal.saving) { modal = null; dialog.close(); byId('dispatch-confirm-items').replaceChildren(); }
    repaintReady();
  });
  window.ApexDispatchUI = Object.freeze({
    beforeNavigate(url) {
      if (modal?.saving || modal?.uncertain) { if (!dialog.open) dialog.showModal(); return false; }
      const next = localURL(url), current = new URL(location.href);
      if (['q', 'stage', 'po_id', 'work_id', 'batch_id', 'delivery_request_id'].some(key => next.searchParams.get(key) !== current.searchParams.get(key))) selected.clear();
      if (dialog.open) close();
      return true;
    }
  });
  repaintReady();
  openRequestLink();
})();
