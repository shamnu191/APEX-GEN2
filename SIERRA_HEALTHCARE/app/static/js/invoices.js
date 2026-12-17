/* Invoice creation and amendments. Preparation stays in memory; the server
 * validates quantities and calculates every financial review before commit. */
(() => {
  'use strict';
  const page = document.getElementById('invoiceAddPage');
  if (!page) return;
  const $ = id => document.getElementById(id);
  const amending = page.dataset.mode === 'amend';
  const embedded = amending && page.dataset.embedded === '1' && window.parent !== window;
  const moneyVisible = page.dataset.moneyHidden !== '1';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const sources = new Map(), prepared = new Map(), original = new Map(), finances = new Map();
  const standardAdded = $('invoiceAddedTable').cloneNode(true), standardReview = $('invoiceReviewTable').cloneNode(true);
  let order = null, invoice = null, step = amending ? 2 : 1;
  // The approved create screen selects exact booking lines inside the invoice,
  // not a separate Create Against Active Booking workflow.
  const lineSelections = new Map(); // canonical PO line -> booking ID -> {qty, max, ref}
  let linePicker = null;
  const entryMode = () => !amending && !direct() && !bookingMode();
  const selectedBookingSum = id => [...(lineSelections.get(String(id)) || new Map()).values()]
    .reduce((total, row) => total + row.qty, 0n);
  const clampFree = (source, credit = 0n) => {
    const base = whole(source.invoiceable_qty ?? '0') ?? 0n;
    const maximum = source.limit ?? 0n;
    const result = base + credit;
    return result > maximum ? maximum : result;
  };
  const entryLimit = source => clampFree(source, selectedBookingSum(source.operations_line_id));
  const entryError = (source, qty) => {
    const credit = selectedBookingSum(source.operations_line_id);
    if (qty === null || qty > maxBigint) return 'Enter a valid nonnegative whole Invoice Qty.';
    if (qty < credit) return 'Invoice Qty cannot be less than the selected Booking Qty.';
    if (qty > entryLimit(source)) return 'Invoice Qty exceeds Invoiceable Qty plus the selected exact Booking Qty.';
    return '';
  };
  let creationMethod = null, selectedBooking = null, bookingPage = 1, bookingPerPage = 10;
  let bookingController = null, bookingEpoch = 0, bookingLoading = false, bookingSearchTimer = null;
  let busy = false, searching = false, loading = false, committed = false;
  let editingId = null, editValue = '', editPrice = '', editVat = '', review = null, reviewedPayload = null, reviewToken = null;
  let requestKey = null, submittedValues = null, checkEpoch = 0, checkController = null;
  let sourceController = null, sourceEpoch = 0, searchTimer = null, sourcePage = 1, sourcePerPage = 10;
  let currentType = $('invoiceOperationType')?.value || '', tablesDirect = false;
  let normalCreationType = currentType, lastPdfBusy = false;
  let connections=null,bookingConnections=[],reconciliationChanges=null,canManualPrice=false,amendmentViewContext=null,amendmentDirty=false,amendmentPoTouched=false;
  const whole = value => /^\d{1,19}$/.test(String(value)) ? BigInt(value) : null;
  const quantityText = value => typeof value === 'bigint' ? value.toLocaleString('en-US') : exactText(value);
  const maxBigint = 9223372036854775807n;
  const direct = () => (invoice?.operation_type || currentType) === 'direct_customers';
  const noPo = () => direct() && !order && !(amending&&!amendmentPoTouched&&invoice?.po_numbers?.length);
  const bookingMode = () => !amending && creationMethod === 'booking';
  const bookingWithPo = () => bookingMode() && Boolean(selectedBooking && order);
  const directTables = () => direct() && !bookingWithPo();
  const sourceLabel = source => source.operations_line_id ? 'PO Line ' + source.line_number : source.item_name;
  const idKey = () => crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
  const el = (tag, className, text) => { const node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = String(text); return node; };
  function exactText(value, money = false) {
    const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value ?? ''));
    if (!match) return '—';
    const decimals = money ? (match[3] || '').padEnd(3, '0') : (match[3] || '').replace(/0+$/, '');
    return match[1] + BigInt(match[2]).toLocaleString('en-US') + (decimals ? '.' + decimals : '');
  }
  // Match the existing three-decimal half-up price rule without binary floats.
  // The final financial review always comes from the server's Decimal engine.
  function priceMilli(raw) {
    const value = String(raw ?? '').trim().replace(/,/g, ''), match = /^(\d+)(?:\.(\d*))?$/.exec(value);
    if (!match || value.length > 80) throw new Error('Enter a valid non-negative Unit Price.');
    const fraction = match[2] || '', scaled = BigInt(match[1]) * 1000n + BigInt(fraction.slice(0, 3).padEnd(3, '0'));
    const rounded = scaled + (fraction.length > 3 && fraction[3] >= '5' ? 1n : 0n);
    if (rounded > 999999999999999999n) throw new Error('Unit Price exceeds the supported monetary precision.');
    return rounded;
  }
  function milliText(value) { return (value / 1000n).toString() + '.' + (value % 1000n).toString().padStart(3, '0'); }
  function netAmountText(price, qty) {
    const match = /^(\d+)(?:\.(\d+))?$/.exec(String(price ?? '')); if (!match) return '—';
    const decimals = match[2] || '', scale = 10n ** BigInt(decimals.length), exact = (BigInt(match[1]) * scale + BigInt(decimals || '0')) * qty * 1000n;
    return exactText(milliText((exact + scale / 2n) / scale), true);
  }
  function normalizedRate(value){const text=String(value??'').trim(),match=/^(\d+)(?:\.(\d+))?$/.exec(text);if(!match)return text;const fraction=(match[2]||'').replace(/0+$/,'');return BigInt(match[1]).toString()+(fraction?'.'+fraction:'');}
  function financialValues(price, rate, source=null) {
    const scaled = priceMilli(price);
    const value=normalizedRate(rate),preserved=amending&&source?.invoice_line_id&&value===normalizedRate(source.vat_rate);
    if (!['0', '15'].includes(value)&&!preserved) throw new Error('Select the applicable VAT % for this item.');
    return {unit_price:milliText(scaled), vat_rate:value};
  }
  function showError(message, focus = false) {
    $('invoiceAddError').textContent = message || ''; $('invoiceAddError').hidden = !message;
    if (message && focus) $('invoiceAddError').focus({preventScroll:false});
  }
  function notice(message) { $('invoiceEntryNotice').textContent = message || ''; $('invoiceEntryNotice').hidden = !message; }
  function invalidateReview() { review = reviewedPayload = reviewToken = null; $('invoiceSave').disabled = true;if(amending&&invoice){amendmentDirty=true;if(embedded)window.parent.postMessage({type:'apex:invoice-amendment-dirty',invoice_id:String(invoice.id),dirty:true},location.origin);} }
  function changeStep(next, focus = true) {
    step = next;
    if (!amending) $('invoiceDetailsMethodBack').hidden = !bookingMode() || next === -1;
    page.querySelectorAll('[data-invoice-step]').forEach(section => { section.hidden = Number(section.dataset.invoiceStep) !== next && !(bookingMode() && next === -1 && section.id === 'invoiceInformation'); });
    $('invoiceStepper').hidden = next <= 0;
    for (const n of [1, 2, 3]) {
      const indicator = $('invoiceStepIndicator' + n); if (!indicator) continue;
      indicator.classList.toggle('is-current', n === next); indicator.classList.toggle('is-complete', n < next);
      if (n === next) indicator.setAttribute('aria-current', 'step'); else indicator.removeAttribute('aria-current');
    }
    showError(''); notice('');
    if (focus) $(next === 0 ? 'invoiceMethodTitle' : next === -1 ? 'invoiceBookingsTitle' : next === 1 ? 'invoiceDetailsTitle' : next === 2 ? 'invoiceItemsTitle' : 'invoiceReviewTitle')?.focus({preventScroll:false});
  }
  async function json(url, options = {}) {
    const response = await fetch(url, {credentials:'same-origin', cache:'no-store', erpSkipLoading:true, ...options,
      headers:{Accept:'application/json', ...(options.body ? {'Content-Type':'application/json', 'X-CSRFToken':csrf} : {}), ...(options.headers || {})}});
    if (!(response.headers.get('content-type') || '').includes('application/json')) {
      throw new Error(response.redirected || response.status === 401 ? 'Your session has expired. Sign in again to continue.' : 'The invoice service could not be reached. Your entered information is still here; please try again.');
    }
    const data = await response.json();
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'The request could not be completed. Try again.');
    return data;
  }
  const setBusy = value => {
    busy = value; page.setAttribute('aria-busy', String(value));
    page.querySelectorAll('input, textarea, button, select').forEach(control => { control.disabled = value; });
    updateControls();
  };
  function preparedTotals() {
    let count = 0, qty = 0n;
    for (const value of prepared.values()) if (value > 0n) { count++; qty += value; }
    return {count, qty};
  }
  function updateEntrySummary() {
    const panel = $('invoiceEntryFinancialPreview');
    if (!panel || !entryMode() || !order) { if (panel) panel.hidden = true; return; }
    let qty = 0n, net = 0n, vat = 0n, complete = moneyVisible;
    for (const [id, value] of prepared) {
      if (!value || value < 0n) continue;
      const source = sources.get(id); if (!source) continue;
      qty += value;
      if (!moneyVisible) continue;
      try {
        const price = priceMilli(source.net_unit_price ?? source.unit_price);
        const vatRaw = String(source.vat_rate ?? '');
        if (!/^\d+(?:\.\d+)?$/.test(vatRaw)) throw Error('Invalid VAT');
        const parts = vatRaw.split('.'), basis = BigInt(parts[0]) * 1000n + BigInt((parts[1] || '').slice(0, 3).padEnd(3, '0'));
        const lineNet = price * value;
        const lineVat = (lineNet * basis + 50000n) / 100000n;
        net += lineNet; vat += lineVat;
      } catch (_) { complete = false; }
    }
    panel.hidden = !qty && !prepared.size;
    const host = $('invoiceEntryFinanceMetrics'); host.replaceChildren();
    const financeText = cents => exactText(milliText(cents), true);
    const fields = [['Invoice Qty', quantityText(qty)],
      ['Net Amount · SAR', complete ? financeText(net) : '—'],
      ['VAT Amount · SAR', complete ? financeText(vat) : '—'],
      ['Grand Total · SAR', complete ? financeText(net + vat) : '—']];
    for (const [label, amount] of fields) {
      const field = el('div'); field.append(el('small', '', label), el('strong', '', amount)); host.append(field);
    }
  }
  function updateControls() {
    updateEntrySummary();
    const totals = preparedTotals(), sourceAvailable = Boolean(order || (noPo() && (moneyVisible || (amending && invoice))) || (amending&&invoice&&!amendmentPoTouched&&prepared.size));
    $('invoiceItemsContinue').disabled = busy || loading || totals.count < 1 || totals.count > 500 || !sourceAvailable || (entryMode() && [...prepared].some(([id, qty]) => { const src = sources.get(id); return src && (src.entryInvalid || entryError(src, qty)); }));
    $('invoiceSave').disabled = busy || !review || step !== 3;
    $('invoiceDraftCount').textContent = String(totals.count); $('invoiceDraftQuantity').textContent = quantityText(totals.qty);
    for (const id of ['invoicePoSearchButton','invoiceDirectPoSearchButton']) if ($(id)) $(id).disabled = busy || searching;
    if ($('invoiceOperationType')) $('invoiceOperationType').disabled = busy || bookingMode();
    if ($('invoiceChangePo')) { $('invoiceChangePo').hidden = !order || bookingMode(); $('invoiceChangePo').disabled = busy; }
    for (const id of ['invoiceClearPo','invoiceDirectClearPo']) if ($(id)) { $(id).hidden = !direct() || !order || bookingMode(); $(id).disabled = busy; }
    $('invoiceItemSearch').disabled = busy || bookingMode() || (!order&&!noPo()) || !sourceAvailable || (noPo() && !moneyVisible);
    $('invoiceSourcePagination').querySelectorAll('button,input').forEach(control => { control.disabled = busy || loading || control.dataset.unavailable === '1'; });
    if (!amending) {
      $('invoiceBookingSearchButton').disabled = busy || bookingLoading;
      $('invoiceBookingRows').querySelectorAll('button').forEach(control => { control.disabled = busy || bookingLoading; });
      $('invoiceBookingPagination').querySelectorAll('button,input').forEach(control => { control.disabled = busy || bookingLoading || control.dataset.unavailable === '1'; });
      $('invoiceDetailsContinue').disabled = busy || loading || (bookingMode() && !selectedBooking);
      $('invoiceLastDownload').disabled = busy || lastPdfBusy;
      $('invoiceChooseBookingMethod').setAttribute('aria-pressed', String(creationMethod === 'booking'));
      $('invoiceChooseDirectMethod').setAttribute('aria-pressed', String(creationMethod === 'direct'));
      $('invoiceHeaderContext').hidden = direct() || bookingMode() || !order;
      const chosen = [...prepared].filter(([,qty]) => qty > 0n).map(([id]) => sources.get(id)).filter(Boolean);
      $('invoiceHeaderFacility').textContent = [...new Set(chosen.map(source => source.facility_name || source.customer_name).filter(Boolean))].join(' / ') || '—';
      $('invoiceHeaderCity').textContent = [...new Set(chosen.map(source => source.city).filter(Boolean))].join(' / ') || '—';
    }
    for (const [id, source] of sources) {
      const selected = prepared.get(id) || 0n, left = source.limit > selected ? source.limit - selected : 0n;
      if (source.remainingCell) {
        const availableQty = whole(amending ? source.remaining_qty : source.invoiceable_qty ?? source.max_qty) ?? 0n;
        source.remainingCell.replaceChildren(el('span', '', quantityText(availableQty)));
        if (source.limit !== availableQty || selected > 0n) source.remainingCell.append(el('small', 'invoice-row-state', 'Available to add: ' + quantityText(left)));
      }
      if (source.input) source.input.disabled = busy || left === 0n || source.unavailable === true;
      if (source.addButton) source.addButton.disabled = busy || (entryMode() ? prepared.has(id) : left === 0n) || source.unavailable === true;
      if (source.priceInput) source.priceInput.disabled = busy || source.invoice_line_id != null || selected > 0n;
      if (source.vatInput) source.vatInput.disabled = busy || source.invoice_line_id != null || selected > 0n;
      if (source.availableNote) source.availableNote.textContent = selected > 0n ? quantityText(selected) + ' already added' : '';
    }
  }
  function button(id, text, callback, className = 'btn btn-secondary btn-small') {
    const node = el('button', className, text); node.id = id; node.type = 'button';
    node.addEventListener('click', callback); return node;
  }
  function identifyTable(table) { table.querySelectorAll('th[data-layout-column]').forEach(head => { head.id = table.id + '-' + head.dataset.layoutColumn; }); }
  function selectTables() {
    if (tablesDirect === directTables()) return;
    tablesDirect = directTables();
    const added = tablesDirect ? $('invoiceDirectSelectedTemplate').content.firstElementChild.cloneNode(true) : standardAdded.cloneNode(true);
    const summary = tablesDirect ? $('invoiceDirectReviewTemplate').content.firstElementChild.cloneNode(true) : standardReview.cloneNode(true);
    identifyTable(added); identifyTable(summary);
    $('invoiceAddedItems').querySelector('.table-wrap').replaceChildren(added); $('invoiceReviewTableHost').replaceChildren(summary);
  }
  function itemCell(source, key = 'item') {
    const td = el('td'); td.dataset.layoutColumn = key;
    td.append(el('strong', '', source.item_name));
    const codes = [source.item_code, source.nupco_code].filter(Boolean);
    if (codes.length) td.append(document.createElement('br'), el('small', 'cell-subtle', codes.join(' · ')));
    return td;
  }
  function cell(value, key, className = '') { const node = el('td', className, value); node.dataset.layoutColumn = key; return node; }
  function validateQty(raw, source, {total = false, zero = false} = {}) {
    const value = whole(raw);
    if (value === null || value > maxBigint || (!zero && value === 0n)) throw new Error(zero ? 'Enter a whole quantity of zero or more.' : 'Enter a whole positive Invoice Qty.');
    const previous = total ? 0n : (prepared.get(source.key) || 0n);
    if (value + previous > source.limit) throw new Error(source.operations_line_id ? 'PO Line ' + source.line_number + ': the total Invoice Qty cannot exceed ' + quantityText(source.limit) + '.' : 'Invoice Qty exceeds the supported range.');
    if(amending&&amendmentPoTouched&&value>0n&&String(source.operations_order_id||'')!==String(order?.operations_order_id||''))throw new Error('Select this item from the revised Sales PO. Return to the previous PO to restore its issued line.');
    if (source.unavailable && value > 0n) throw new Error(sourceLabel(source) + ' is no longer eligible. Remove it before continuing.');
    return value;
  }
  function priceControls(source, id, values, editing = false) {
    const wrap = el('div', 'invoice-price-controls'), price = el('input');
    price.id = (editing ? 'invoiceEditPrice-' : 'invoicePrice-') + id; price.type = 'text'; price.inputMode = 'decimal'; price.maxLength = 80; price.autocomplete = 'off'; price.placeholder = '0.000'; price.value = values?.unit_price ?? '';
    price.setAttribute('aria-label', 'Unit Price for ' + source.item_name);
    const label = el('label', '', 'VAT %'), select = el('select'); select.id = (editing ? 'invoiceEditVat-' : 'invoiceVat-') + id; label.htmlFor = select.id;
    [['','Select'],['0','0%'],['15','15%']].forEach(([value, text]) => { const option = el('option', '', text); option.value = value; select.append(option); });
    const issuedRate=normalizedRate(source.vat_rate);if(amending&&source.invoice_line_id&&/^\d+(?:\.\d+)?$/.test(issuedRate)&&!['0','15'].includes(issuedRate)){const preserved=el('option','','Preserve issued '+issuedRate+'%');preserved.value=issuedRate;select.append(preserved);}
    select.value = values?.vat_rate == null ? '' : normalizedRate(values.vat_rate); select.setAttribute('aria-label', 'VAT % for ' + source.item_name);
    wrap.append(price, label, select);
    if (editing) { price.addEventListener('input', () => { editPrice = price.value; }); select.addEventListener('change', () => { editVat = select.value; }); }
    if (!editing) {
      source.priceInput = price; source.vatInput = select;
      price.addEventListener('input', () => { source.priceDraft = price.value; price.setCustomValidity(''); invalidateReview(); });
      select.addEventListener('change', () => { source.vatDraft = select.value; invalidateReview(); });
    }
    return wrap;
  }
  function addItem(id) {
    if (busy) return;
    const source = sources.get(id); showError(''); notice('');
    try {
      const qty = validateQty(source.input.value.trim(), source);
      if (noPo() && !source.invoice_line_id && !prepared.has(id)) finances.set(id, financialValues(source.priceInput.value, source.vatInput.value));
      prepared.set(id, (prepared.get(id) || 0n) + qty); source.input.value = ''; source.qtyDraft = '';
      source.input.setCustomValidity(''); source.input.removeAttribute('aria-invalid');
      invalidateReview(); renderAdded(); updateControls();
      notice(source.item_name + ' added. Continue adding items or review the summary.');
    } catch (error) { source.input.setCustomValidity(error.message); source.input.setAttribute('aria-invalid', 'true'); source.input.reportValidity(); showError(error.message); }
  }
  function selectEntryLine(id) {
    const source = sources.get(id);
    if (!entryMode() || !order || !source?.operations_line_id || busy || prepared.has(id)) return;
    prepared.set(id, 0n);
    source.entryInvalid = false;
    invalidateReview(); renderAdded(); updateControls();
    notice('PO Line ' + source.line_number + ' selected. Enter Invoice Qty or choose an active booking on that line.');
  }
  function changeEntryQty(source, control) {
    const raw = control.value.trim();
    const qty = raw === '' ? 0n : whole(raw);
    source.entryInvalid = Boolean(entryError(source, qty));
    const error = source.entryInvalid ? entryError(source, qty) : '';
    control.setCustomValidity(error);
    control.setAttribute('aria-invalid', String(Boolean(error)));
    if (!error) prepared.set(source.key, qty);
    const amount = document.getElementById('invoiceEntryLimit-' + source.key);
    if (amount) amount.textContent = quantityText(entryLimit(source));
    invalidateReview(); updateControls();
  }

  function linePickerTotals() {
    if (!linePicker) return {credits:0n, remaining:0n};
    const credits = [...linePicker.working.values()].reduce((sum, a) => sum + a.qty, 0n);
    return {credits, remaining:clampFree(linePicker.source, credits)};
  }
  function redrawPickerSummary() {
    if (!linePicker) return;
    const totals = linePickerTotals();
    const raw = $('invoiceLineBookingInvoiceQty').value;
    const invoiceQty = raw === '' ? 0n : whole(raw);
    const invalidBookingInput = [...$('invoiceLineBookingRows').querySelectorAll('input[type="number"]')]
      .some(input => !input.disabled && !input.checkValidity());
    const error = invalidBookingInput ? 'Correct the selected Booking Use Qty before applying.' :
      invoiceQty === null ? 'Enter a whole nonnegative Invoice Qty.' :
      invoiceQty < totals.credits ? 'Invoice Qty is smaller than selected Booking Qty.' :
      invoiceQty > totals.remaining ? 'Invoice Qty exceeds the uncommitted balance plus selected active booking quantities.' : '';
    const status = $('invoiceLineBookingError'); status.hidden = !error; status.textContent = error;
    $('invoiceLineBookingApply').disabled = Boolean(error);
    $('invoiceLineBookingAvailable').textContent =
      'Uncommitted ' + quantityText(whole(linePicker.source.invoiceable_qty || '0') || 0n) +
      ' · Selected Booking ' + quantityText(totals.credits) +
      ' · Invoiceable after selection ' + quantityText(totals.remaining) +
      ' · Active On Hold ' + exactText(linePicker.source.on_hold_qty || '0');
  }
  function linePickerChange(id, newQty) {
    const picker = linePicker; if (!picker) return;
    const booking = picker.available.get(String(id)); if (!booking) return;
    const old = picker.working.get(String(id))?.qty || 0n;
    if (newQty <= 0n) picker.working.delete(String(id));
    else picker.working.set(String(id), {qty:newQty, max:whole(booking.remaining_qty), ref:booking.booking_ref});
    const field = $('invoiceLineBookingInvoiceQty');
    const current = whole(field.value) || 0n;
    const value = current + newQty - old;
    field.value = String(value < 0n ? 0n : value);
    redrawPickerSummary();
  }
  function drawLinePickerRows() {
    const tbody = $('invoiceLineBookingRows'); tbody.replaceChildren();
    if (!linePicker) return;
    for (const booking of linePicker.available.values()) {
      const id = String(booking.booking_id), previous = linePicker.working.get(id), tr = el('tr');
      const select = el('input'); select.type = 'checkbox'; select.checked = Boolean(previous); select.id = 'invoicePick-' + id;
      select.setAttribute('aria-label', 'Select exact active booking ' + booking.booking_ref);
      select.addEventListener('change', () => {
        linePickerChange(id, select.checked ? whole(booking.remaining_qty) : 0n);
        drawLinePickerRows();
      });
      const pick = cell('', 'pick'); pick.append(select);
      const reference = cell('', 'reference'); reference.append(el('strong', '', booking.booking_ref),
        el('small', 'invoice-row-state', 'Booking line #' + id));
      const status = cell('Active', 'status'), date = cell(booking.delivery_date || '—', 'date');
      const remaining = cell(exactText(booking.remaining_qty), 'remaining', 'quantity-cell');
      const use = cell('', 'use', 'quantity-cell'), quantity = el('input');
      quantity.type = 'number'; quantity.step = '1'; quantity.min = '1'; quantity.max = booking.remaining_qty;
      quantity.value = previous ? String(previous.qty) : ''; quantity.disabled = !previous;
      quantity.id = 'invoicePickQty-' + id;
      quantity.setAttribute('aria-label', 'Editable booking quantity ' + booking.booking_ref);
      quantity.addEventListener('input', () => {
        const n = whole(quantity.value);
        const maximum = whole(booking.remaining_qty);
        if (n === null || n < 1n || n > maximum) {
          quantity.setCustomValidity('Use Qty must be 1 to ' + booking.remaining_qty + '.');
          $('invoiceLineBookingApply').disabled = true;
        } else { quantity.setCustomValidity(''); linePickerChange(id, n); }
      });
      use.append(quantity); tr.append(pick, reference, status, date, remaining, use); tbody.append(tr);
    }
    if (!linePicker.available.size) {
      const row = tbody.insertRow(), value = row.insertCell(); value.colSpan = 6;
      value.textContent = 'No active booking with eligible quantity belongs to this exact Sales PO line.';
      value.className = 'invoice-booking-empty';
    }
  }
  async function openLineBooking(id) {
    const source = sources.get(id);
    if (!entryMode() || !source || !order || busy || !prepared.has(id)) return;
    const target = $('invoiceLineBookingDialog');
    linePicker = {source, available:new Map(), working:new Map(lineSelections.get(String(source.operations_line_id)) || [])};
    $('invoiceLineBookingSubtitle').textContent = 'PO ' + order.po_number + ' · Line ' + source.line_number + ' · ' + source.item_name;
    $('invoiceLineBookingRows').replaceChildren();
    $('invoiceLineBookingError').hidden = true;
    $('invoiceLineBookingInvoiceQty').value = String(prepared.get(id) || 0n);
    $('invoiceLineBookingMetrics').replaceChildren();
    $('invoiceLineBookingMetrics').append(...[
      ['Ordered', source.ordered_qty], ['Already Invoiced', source.invoiced_qty],
      ['Remaining Booked', source.booked_qty], ['On Hold', source.on_hold_qty],
      ['Invoiceable', source.invoiceable_qty]
    ].map(([label, val]) => { const box = el('div'); box.append(el('small', '', label),el('strong', '', exactText(val || '0'))); return box; }));
    target.showModal();
    const url = page.dataset.lineBookingsUrlTemplate.replace('/po/0/lines/0/',
      '/po/' + encodeURIComponent(order.operations_order_id) + '/lines/' + encodeURIComponent(source.operations_line_id) + '/');
    try {
      let pageNo = 1, count = 0;
      // Fetch each bounded page; identity and quantities are fully checked again at save.
      while (pageNo <= 100 && count <= 500) {
        const data = await json(url + '?' + new URLSearchParams({page:String(pageNo),per_page:'100'}));
        if (!linePicker || linePicker.source !== source || !target.open) return;
        if (String(data.operations_order_id) !== String(order.operations_order_id) ||
            String(data.operations_line_id) !== String(source.operations_line_id)) throw new Error('Booking PO Line mismatch. Please search again.');
        for (const booking of data.results || []) {
          if (String(booking.operations_line_id) !== String(source.operations_line_id))
            throw new Error('Booking belongs to a different PO Line.');
          linePicker.available.set(String(booking.booking_id), booking); count++;
        }
        if (pageNo >= data.pages) break;
        pageNo++;
      }
      for (const key of [...linePicker.working.keys()])
        if (!linePicker.available.has(key)) linePicker.working.delete(key);
      drawLinePickerRows(); redrawPickerSummary();
    } catch (error) {
      $('invoiceLineBookingError').hidden = false;
      $('invoiceLineBookingError').textContent = error.message;
      $('invoiceLineBookingApply').disabled = true;
    }
  }
  function closeLinePicker() { $('invoiceLineBookingDialog')?.close(); linePicker = null; }
  function applyLinePicker() {
    if (!linePicker || $('invoiceLineBookingApply').disabled) return;
    const invoiceQty = whole($('invoiceLineBookingInvoiceQty').value || '0');
    const {credits, remaining} = linePickerTotals();
    if (invoiceQty === null || invoiceQty < credits || invoiceQty > remaining) {
      redrawPickerSummary(); return;
    }
    const source = linePicker.source;
    if (linePicker.working.size) lineSelections.set(String(source.operations_line_id), new Map(linePicker.working));
    else lineSelections.delete(String(source.operations_line_id));
    prepared.set(source.key, invoiceQty);
    source.entryInvalid = false; source.entryInvalidRaw = null;
    closeLinePicker(); invalidateReview(); renderAdded(); updateControls();
  }

  function editItem(id) {
    if (busy) return;
    if (editingId && editingId !== id) { showError('Save or cancel the item currently being edited before editing another item.'); return; }
    editingId = id; editValue = String(prepared.get(id) || 0n); const values = sourceFinance(sources.get(id)); editPrice = values.unit_price ?? ''; editVat = values.vat_rate ?? ''; renderAdded(); $('invoiceEditQty-' + id)?.focus(); $('invoiceEditQty-' + id)?.select();
  }
  function saveItem(id) {
    if (busy) return;
    const source = sources.get(id), input = $('invoiceEditQty-' + id); showError('');
    try {
      const qty = validateQty(input.value.trim(), source, {total:true, zero:amending});
      if (noPo() && (!source.invoice_line_id || canManualPrice) && qty > 0n) {
        const finance = financialValues($('invoiceEditPrice-' + id).value, $('invoiceEditVat-' + id).value, source); finances.set(id, finance);
        source.priceDraft = finance.unit_price; source.vatDraft = finance.vat_rate;
        if (source.priceInput) source.priceInput.value = finance.unit_price;
        if (source.vatInput) source.vatInput.value = finance.vat_rate;
      }
      if (qty === 0n) prepared.delete(id); else prepared.set(id, qty);
      editingId = null; editValue = ''; invalidateReview(); renderAdded(); updateControls(); notice('Item updated: ' + sourceLabel(source) + '.');
    } catch (error) { input.setCustomValidity(error.message); input.reportValidity(); showError(error.message); }
  }
  function removeItem(id) {
    if (busy) return;
    if (entryMode()) lineSelections.delete(String(sources.get(id)?.operations_line_id));
    prepared.delete(id); if (editingId === id) { editingId = null; editValue = ''; }
    invalidateReview(); renderAdded(); updateControls(); showError(''); notice(sourceLabel(sources.get(id)) + (original.has(id) ? ' will be removed when the amendment is confirmed.' : ' removed from Added Items.'));
  }
  function sourceFinance(source) { return finances.get(source.key) || {unit_price:source.net_unit_price ?? source.unit_price, vat_rate:source.vat_rate}; }
  function renderAdded() {
    selectTables();
    const body = $(directTables() ? 'invoiceDirectAddedRows' : 'invoiceAddedRows'); body.replaceChildren();
    const ids = [...new Set([...original.keys(), ...prepared.keys()])]; $('invoiceAddedItems').hidden = !ids.length || bookingMode();
    ids.forEach(id => {
      const source = sources.get(id); if (!source) return;
      const qty = prepared.get(id) || 0n, before = original.get(id) || 0n;
      const tr = el('tr', qty === 0n && !entryMode() ? 'invoice-removed-row' : ''); tr.id = 'invoiceAddedLine-' + id;
      if (source.operations_line_id) tr.dataset.operationsLineId = source.operations_line_id;
      if (source.invoice_line_id) tr.dataset.invoiceLineId = source.invoice_line_id;
      if (source.item_id) tr.dataset.itemId = source.item_id;
      if (!directTables()) {const po=cell(source.line_number, 'po_line');if(amending&&source.po_number)po.append(el('small','invoice-row-state',source.po_number));tr.append(po);}
      tr.append(itemCell(source));
      if (entryMode() && source.operations_line_id) {
        const credit = selectedBookingSum(source.operations_line_id);
        const positive = (value) => exactText(value || '0');
        tr.append(cell(positive(source.ordered_qty),'ordered','quantity-cell'),
          cell(positive(source.invoiced_qty),'invoiced','quantity-cell'),
          cell(positive(source.booked_qty),'booked','quantity-cell'),
          cell(positive(source.on_hold_qty),'on_hold','quantity-cell'));
        const available = cell('', 'invoiceable', 'quantity-cell');
        const shown = el('strong', '', quantityText(entryLimit(source)));
        shown.id = 'invoiceEntryLimit-' + id; available.append(shown);
        if (credit) available.append(el('small','invoice-row-state','Includes ' + quantityText(credit) + ' selected booked'));
        tr.append(available);
      }
      if (amending) tr.append(cell(quantityText(before), 'existing_qty', 'quantity-cell'));
      const quantityCell = cell('', 'invoice_qty', 'quantity-cell');
      if (entryMode() && source.operations_line_id) {
        const input = el('input'); input.id = 'invoiceEntryQty-' + id;
        input.type = 'text'; input.inputMode = 'numeric'; input.maxLength = 19;
        input.value = source.entryInvalidRaw ?? String(qty);
        input.setAttribute('aria-label', 'Invoice Qty for PO Line ' + source.line_number);
        input.addEventListener('input', () => { source.entryInvalidRaw = input.value; changeEntryQty(source, input); });
        quantityCell.append(input);
        const used = selectedBookingSum(source.operations_line_id);
        if (used) quantityCell.append(el('small', 'invoice-row-state', quantityText(used) + ' selected booking qty'));
      } else if (editingId === id) {
        const input = el('input'); input.id = 'invoiceEditQty-' + id; input.type = 'text'; input.inputMode = 'numeric'; input.maxLength = 19; input.value = editValue;
        input.setAttribute('aria-label', 'Revised quantity for ' + sourceLabel(source));
        input.addEventListener('input', () => { editValue = input.value; input.setCustomValidity(''); });
        input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); saveItem(id); } if (event.key === 'Escape') { event.preventDefault(); editingId = null; renderAdded(); } });
        quantityCell.append(input); if (source.operations_line_id) quantityCell.append(el('small', 'invoice-quantity-help', 'Maximum ' + quantityText(source.limit)));
      } else {
        quantityCell.append(el('span', 'invoice-prepared-qty', quantityText(qty)));
        if (amending && qty !== before) quantityCell.append(el('small', 'invoice-row-state', qty === 0n ? 'Remove item' : before === 0n ? 'New item' : (qty > before ? '+' : '') + quantityText(qty - before)));
      }
      if (source.unavailable) quantityCell.append(el('small', 'invoice-row-state', 'No longer eligible'));
      tr.append(quantityCell);
      if (directTables() && moneyVisible) {
        const values = sourceFinance(source), price = cell('', 'unit_price', 'quantity-cell');
        if (editingId === id && noPo() && (!source.invoice_line_id||canManualPrice)) price.append(priceControls(source, id, {unit_price:editPrice,vat_rate:editVat}, true));
        else { price.append(el('span', '', exactText(values.unit_price, true)), el('small', 'invoice-row-state', 'VAT ' + exactText(values.vat_rate) + '%')); }
        const net = netAmountText(values.unit_price, qty);
        tr.append(price, cell(net, 'net_amount', 'quantity-cell'));
      }
      if(amending&&!direct()&&moneyVisible){const values=sourceFinance(source),price=cell(exactText(values.unit_price,true),'unit_price','quantity-cell');price.append(el('small','invoice-row-state','VAT '+exactText(values.vat_rate)+'%'));tr.append(price);}
      const actions = cell('', 'actions'), wrap = el('div', 'invoice-row-actions');
      if (entryMode() && source.operations_line_id) {
        wrap.append(button('invoiceSelectExactBooking-' + id, 'Select Booking', () => void openLineBooking(id), 'btn btn-secondary btn-small'));
        wrap.append(button('invoiceRemoveItem-' + id, 'Remove', () => removeItem(id), 'btn btn-ghost btn-small'));
      } else if (editingId === id) wrap.append(button('invoiceSaveQty-' + id, 'Save', () => saveItem(id), 'btn btn-primary btn-small'), button('invoiceCancelQty-' + id, 'Cancel', () => { editingId = null; editValue = ''; renderAdded(); }));
      else { wrap.append(button('invoiceEditItem-' + id, qty === 0n ? 'Restore / Edit' : 'Edit', () => editItem(id))); if (qty > 0n) wrap.append(button('invoiceRemoveItem-' + id, 'Remove', () => removeItem(id), 'btn btn-ghost btn-small')); }
      actions.append(wrap); tr.append(actions); body.append(tr);
    });
    document.dispatchEvent(new Event('apex:results-updated')); updateControls();
  }
  function contextText(rows) {
    return [['po_type', ''], ['delivery_mode', 'Delivery'], ['facility_name', 'Facility'], ['facility_type', 'Facility Type'], ['area', 'Area'], ['sales_rep', 'Sales Representative']].map(([key, label]) => {
      const values = [...new Set(rows.map(row => row[key]).filter(Boolean))]; return values.length ? (label ? label + ': ' : '') + values.join(', ') : '';
    }).filter(Boolean).join(' · ');
  }
  function sourceKey(raw) {
    if(amending){
      if(raw.invoice_line_id)return raw.key?String(raw.key):'line-'+String(raw.invoice_line_id);
      if(!raw.operations_line_id&&raw.item_id){const same=[...sources.values()].filter(source=>source.invoice_line_id&&!source.operations_line_id&&String(source.item_id)===String(raw.item_id));if(same.length===1)return same[0].key;}
      if(raw.key)return String(raw.key);
      return raw.operations_line_id?'po-'+raw.operations_line_id:'item-'+raw.item_id;
    }
    if (!noPo()) return String(raw.operations_line_id);
    if (raw.invoice_line_id) return 'line-' + raw.invoice_line_id;
    const existing = [...sources.values()].find(source => source.invoice_line_id && String(source.item_id) === String(raw.item_id));
    return existing?.key || 'item-' + raw.item_id;
  }
  function registerSource(raw, initial = false) {
    const id = sourceKey(raw), old = sources.get(id) || {}, limit = raw.operations_line_id || bookingMode() ? whole(raw.max_qty ?? raw.invoiceable_qty ?? raw.remaining_qty ?? maxBigint.toString()) : maxBigint;
    if (limit === null || id === 'undefined' || id === 'item-undefined') throw new Error('An eligible item identity or quantity is invalid. Reload the selected source and try again.');
    const immutable = noPo() && old.invoice_line_id && !raw.invoice_line_id;
    const source = {...old, ...raw, ...(immutable ? {invoice_line_id:old.invoice_line_id, net_unit_price:old.net_unit_price, unit_price:old.unit_price, vat_rate:old.vat_rate, source_fingerprint:old.source_fingerprint} : {}), key:id, limit, input:null, addButton:null, remainingCell:null, priceInput:null, vatInput:null, availableNote:null};
    if (source.operations_line_id != null) source.operations_line_id = String(source.operations_line_id);
    sources.set(id, source);
    if (amending && initial) {
      const current = whole(raw.existing_qty ?? raw.invoice_qty ?? '0'); if (current === null) throw new Error('An existing invoice quantity is invalid.');
      if (source.invoice_line_id || current > 0n) original.set(id, current); if (current > 0n) prepared.set(id, current);
    }
    return source;
  }
  function renderPagination(data) {
    const target = $('invoiceSourcePagination'); target.replaceChildren();
    const total = Number(data.total ?? (data.results || []).length), pages = Math.max(1, Number(data.pages || 1));
    sourcePage = Math.max(1, Number(data.page || 1)); sourcePerPage = Math.min(100, Math.max(1, Number(data.per_page || sourcePerPage)));
    target.hidden = !('total' in data); if (target.hidden) return;
    target.append(el('span', 'invoice-source-count', total ? ((sourcePage - 1) * sourcePerPage + 1) + '–' + Math.min(sourcePage * sourcePerPage, total) + ' of ' + total + ' items' : '0 items'));
    const choices = [['first', '«', 1], ['previous', '‹', sourcePage - 1]];
    const start = Math.max(1, Math.min(sourcePage - 2, pages - 4)); for (let n = start; n <= Math.min(pages, start + 4); n++) choices.push(['page-' + n, String(n), n]);
    choices.push(['next', '›', sourcePage + 1], ['last', '»', pages]);
    choices.forEach(([key, text, n]) => { const control = button('invoiceSource-' + key, text, () => { if (!busy && !loading) void fetchSources(n); }); control.dataset.unavailable = n < 1 || n > pages || n === sourcePage ? '1' : '0'; control.disabled = control.dataset.unavailable === '1'; if (n === sourcePage && key.startsWith('page-')) control.setAttribute('aria-current', 'page'); control.setAttribute('aria-label', key.startsWith('page-') ? 'Items page ' + n : key + ' items page'); target.append(control); });
    const size = el('label', 'invoice-source-size', 'Items per page'), input = el('input'); input.id = 'invoiceSourcePageSize'; input.type = 'number'; input.min = '1'; input.max = '100'; input.value = String(sourcePerPage); size.htmlFor = input.id;
    const apply = () => { const value = Number(input.value); if (!Number.isInteger(value) || value < 1 || value > 100) { input.setCustomValidity('Enter a whole page size from 1 to 100.'); input.reportValidity(); return; } input.setCustomValidity(''); if (value !== sourcePerPage) { sourcePerPage = value; void fetchSources(1); } };
    input.addEventListener('change', apply); input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); apply(); } }); size.append(input); target.append(size);
  }
  function renderSource(data, initial = false) {
    // Sources and entered drafts are keyed by actual record IDs across pages.
    for (const source of sources.values()) { source.input = source.addButton = source.remainingCell = source.priceInput = source.vatInput = source.availableNote = null; }
    const rows = data.results || [], element = $(noPo() ? 'invoiceDirectItemsTemplate' : 'invoicePoGroupTemplate').content.firstElementChild.cloneNode(true);
    element.id = noPo() ? 'invoiceDirectItemGroup' : 'invoicePoGroup-' + order.operations_order_id;
    const table = element.querySelector('table'); table.id = noPo() ? 'invoiceDirectItemsTable' : 'invoicePoTable-' + order.operations_order_id;
    if (amending) { table.dataset.layoutKey = noPo() ? 'invoices.amend.direct_items' : 'invoices.amend.items'; table.dataset.layoutLabel = 'Invoice Amendment · Available Items'; }
    identifyTable(table); element.querySelector('[data-po-title]').textContent = noPo() ? 'Item Master' : 'PO ' + order.po_number;
    element.querySelector('[data-po-context]').textContent = noPo() ? 'Enter Invoice Qty, Unit Price and the applicable VAT % for each item.' : contextText(rows);
    const problems = element.querySelector('[data-source-errors]'); problems.id = 'invoicePoSourceErrors'; problems.textContent = (data.source_errors || []).join(' '); problems.hidden = !problems.textContent;
    const body = element.querySelector('[data-po-lines]'); body.id = 'invoiceAvailableItemRows'; let eligibleRows = 0;
    rows.forEach(raw => {
      const source = registerSource(raw, initial), id = source.key; if (source.limit <= 0n) return; eligibleRows++;
      const tr = el('tr'); tr.id = 'invoiceLine-' + id; if (source.operations_line_id) tr.dataset.operationsLineId = source.operations_line_id; if (source.item_id) tr.dataset.itemId = source.item_id; if (source.invoice_line_id) tr.dataset.invoiceLineId = source.invoice_line_id;
      const entered = cell('', 'invoice_qty', 'quantity-cell'), input = el('input'); input.type = 'text'; input.inputMode = 'numeric'; input.pattern = '[0-9]*'; input.maxLength = 19;
      input.id = 'invoiceQty-' + id; input.placeholder = '0'; input.autocomplete = 'off'; input.value = source.qtyDraft || '';
      input.setAttribute('aria-label', 'Invoice Qty to add for ' + sourceLabel(source));
      input.addEventListener('input', () => { source.qtyDraft = input.value; input.setCustomValidity(''); input.removeAttribute('aria-invalid'); });
      input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); addItem(id); } });
      const note = el('small', 'invoice-quantity-help'); source.availableNote = note; source.input = input; entered.append(input, note);
      const action = cell('', 'action');
      source.addButton = entryMode() && source.operations_line_id
        ? button('invoiceAddItem-' + id, prepared.has(id) ? 'Selected' : '+ Select', () => selectEntryLine(id))
        : button('invoiceAddItem-' + id, '+ Add', () => addItem(id));
      action.append(source.addButton);
      if (noPo()) {
        const price = cell('', 'unit_price', 'quantity-cell'), saved = prepared.has(id) ? finances.get(id) : null;
        price.append(priceControls(source, id, saved || {unit_price:source.priceDraft ?? (source.invoice_line_id ? source.net_unit_price ?? source.unit_price : ''), vat_rate:source.vatDraft ?? (source.invoice_line_id ? source.vat_rate : '')}));
        tr.append(cell(source.item_code || '—', 'item_code'), itemCell(source), entered, price, action);
      } else { const remaining = cell('', 'remaining', 'quantity-cell'); source.remainingCell = remaining;
        if (entryMode()) {
          const bookingStatus = cell('', 'invoice_qty', 'quantity-cell');
          bookingStatus.append(el('span', '', exactText(source.booked_qty || '0')),
            el('small', 'invoice-row-state', 'On Hold ' + exactText(source.on_hold_qty || '0')));
          tr.append(cell(source.line_number, 'po_line'), itemCell(source), remaining, bookingStatus, action);
        } else tr.append(cell(source.line_number, 'po_line'), itemCell(source), remaining, entered, action); }
      body.append(tr);
    });
    if (!eligibleRows) { const tr = el('tr'), td = el('td', '', $('invoiceItemSearch').value.trim() ? 'No eligible items match this search.' : noPo() ? 'No authorized active items are available.' : 'This PO has no eligible items with a positive ' + (amending ? 'Remaining Qty.' : 'Invoiceable Qty.')); tr.id = 'invoiceAvailableItemsEmpty'; td.colSpan = 5; tr.append(td); body.append(tr); }
    $('invoiceLineResults').replaceChildren(element); renderPagination(data); renderAdded(); document.dispatchEvent(new Event('apex:results-updated')); updateControls();
  }
  function humanDate(value) {
    const text = String(value || '');
    return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text.slice(8) + '-' + text.slice(5, 7) + '-' + text.slice(0, 4) : text || '—';
  }
  function bookingIdentity(value) {
    if (!value || !['booking', 'request'].includes(value.kind) || !/^[1-9]\d{0,18}$/.test(String(value.id || '')) || BigInt(value.id) > maxBigint) throw new Error('The booking identity is invalid. Search for the booking again.');
    const result = {kind:value.kind, id:String(value.id)};
    if (value.operations_order_id != null) {
      if (!/^[1-9]\d{0,18}$/.test(String(value.operations_order_id)) || BigInt(value.operations_order_id) > maxBigint) throw new Error('The booked Sales PO identity is invalid. Search for the booking again.');
      result.operations_order_id = String(value.operations_order_id);
    }
    return result;
  }
  function renderBookingPagination(data) {
    const target = $('invoiceBookingPagination'); target.replaceChildren(); target.hidden = false;
    const total = Math.max(0, Number(data.total || 0)), pages = Math.max(1, Number(data.pages || 1));
    bookingPage = Math.max(1, Number(data.page || 1)); bookingPerPage = Math.min(100, Math.max(1, Number(data.per_page || bookingPerPage)));
    target.append(el('span', 'invoice-source-count', total ? ((bookingPage - 1) * bookingPerPage + 1) + '–' + Math.min(bookingPage * bookingPerPage, total) + ' of ' + total + ' bookings' : '0 bookings'));
    const choices = [['first', '«', 1], ['previous', '‹', bookingPage - 1]];
    const first = Math.max(1, Math.min(bookingPage - 2, pages - 4));
    for (let n = first; n <= Math.min(pages, first + 4); n++) choices.push(['page-' + n, String(n), n]);
    choices.push(['next', '›', bookingPage + 1], ['last', '»', pages]);
    choices.forEach(([key, text, n]) => {
      const control = button('invoiceBookings-' + key, text, () => { void fetchBookings(n); });
      control.dataset.unavailable = n < 1 || n > pages || n === bookingPage ? '1' : '0';
      if (n === bookingPage && key.startsWith('page-')) control.setAttribute('aria-current', 'page');
      control.setAttribute('aria-label', key.startsWith('page-') ? 'Booking page ' + n : key + ' booking page'); target.append(control);
    });
    const label = el('label', 'invoice-source-size', 'Rows per page'), input = el('input');
    input.id = 'invoiceBookingPageSize'; input.type = 'number'; input.min = '1'; input.max = '100'; input.value = String(bookingPerPage); label.htmlFor = input.id;
    const apply = () => {
      const value = Number(input.value);
      if (!Number.isInteger(value) || value < 1 || value > 100) { input.setCustomValidity('Enter a whole page size from 1 to 100.'); input.reportValidity(); return; }
      input.setCustomValidity(''); if (value !== bookingPerPage) { bookingPerPage = value; void fetchBookings(1); }
    };
    input.addEventListener('change', apply); input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); apply(); } });
    label.append(input); target.append(label);
  }
  function renderBookings(data) {
    if (!Array.isArray(data.results)) throw new Error('Active bookings could not be loaded. Search again.');
    const body = $('invoiceBookingRows'); body.replaceChildren();
    for (const row of data.results) {
      const identity = bookingIdentity(row), key = identity.kind + '-' + identity.id + (identity.operations_order_id ? '-po-' + identity.operations_order_id : ''), tr = el('tr');
      tr.id = 'invoiceBookingRow-' + key; tr.dataset.bookingKind = identity.kind; tr.dataset.bookingId = identity.id;
      const reference = el('td'); reference.append(button('invoiceSelectBooking-' + key, row.booking_ref || row.source_ref, () => { void selectBooking(identity); }, 'btn btn-ghost btn-small invoice-booking-reference'));
      if (row.source_ref && row.source_ref !== row.booking_ref) reference.append(el('small', 'invoice-row-state', row.source_ref));
      const customer = el('td', '', row.customer_name || row.facility_name || row.destination || '—');
      if (row.customer_name && row.facility_name && row.facility_name !== row.customer_name) customer.append(el('small', 'invoice-row-state', row.facility_name));
      const quantity = el('td', 'quantity-cell', exactText(row.booked_qty));
      if (row.eligible_qty != null && String(row.eligible_qty) !== String(row.booked_qty)) quantity.append(el('small', 'invoice-row-state', exactText(row.eligible_qty) + ' awaiting invoicing'));
      tr.append(reference, el('td', '', row.po_number || 'No PO'), customer, el('td', '', humanDate(row.delivery_date)), el('td', 'quantity-cell', exactText(row.item_count)), quantity); body.append(tr);
    }
    if (!data.results.length) {
      const tr = el('tr'), td = el('td', 'invoice-booking-empty', 'No eligible active bookings match this search. Only bookings awaiting physical delivery with quantities available for invoicing appear here.');
      tr.id = 'invoiceBookingsEmpty'; td.colSpan = 6; tr.append(td); body.append(tr);
    }
    renderBookingPagination(data); updateControls();
  }
  function abortBookings() { bookingEpoch++; bookingController?.abort(); bookingController = null; bookingLoading = false; clearTimeout(bookingSearchTimer); }
  async function fetchBookings(nextPage = 1) {
    if (busy || !bookingMode() || step !== -1) return;
    abortBookings(); const epoch = bookingEpoch, controller = new AbortController(); bookingController = controller; bookingLoading = true;
    showError(''); updateControls(); $('invoiceBookingTable').setAttribute('aria-busy', 'true');
    const params = new URLSearchParams({q:$('invoiceBookingSearch').value.trim(), page:String(nextPage), per_page:String(bookingPerPage)});
    try { const data = await json(page.dataset.bookingsUrl + '?' + params, {signal:controller.signal}); if (epoch === bookingEpoch) renderBookings(data); }
    catch (error) { if (error.name !== 'AbortError' && epoch === bookingEpoch) showError(error.message, true); }
    finally { if (epoch === bookingEpoch) { bookingController = null; bookingLoading = false; $('invoiceBookingTable').removeAttribute('aria-busy'); updateControls(); } }
  }
  function appendFacts(target, pairs, prefix) {
    target.replaceChildren();
    for (const [key, label, value] of pairs) {
      if (value == null || value === '') continue;
      const group = el('div'); group.id = prefix + key; group.append(el('dt', '', label), el('dd', '', value)); target.append(group);
    }
  }
  function renderSelectedBooking() {
    if (!selectedBooking) return;
    appendFacts($('invoiceSelectedBookingFacts'), [
      ['reference', 'Booking Reference', selectedBooking.booking_ref],
      ['asn', 'ASN Number', selectedBooking.asn_number],
      ['request', 'Delivery Request', selectedBooking.delivery_request_ref || (selectedBooking.kind === 'request' ? selectedBooking.source_ref : null)],
      ['source', 'Source Reference', selectedBooking.source_ref && ![selectedBooking.booking_ref, selectedBooking.asn_number, selectedBooking.delivery_request_ref].includes(selectedBooking.source_ref) ? selectedBooking.source_ref : null],
      ['po', 'PO Number', selectedBooking.po_number || 'No PO'],
      ['customer', 'Customer / Facility', selectedBooking.customer_name || selectedBooking.facility_name],
      ['destination', 'Destination', selectedBooking.destination],
      ['city', 'City', selectedBooking.city],
      ['date', 'Delivery Date', selectedBooking.delivery_date ? humanDate(selectedBooking.delivery_date) : null],
      ['type', 'Invoice Type', direct() ? 'Direct Customers' : selectedBooking.po_type || selectedBooking.operation_label],
      ['currency', 'Currency', 'SAR']
    ], 'invoiceBookingFact-');
  }
  function renderBookingPrices() {
    const target = $('invoiceBookingPriceRows'); target.replaceChildren();
    for (const [id, qty] of prepared) {
      const source = sources.get(id), tr = el('tr'); tr.id = 'invoiceBookingPriceLine-' + id; tr.dataset.itemId = String(source.item_id);
      const price = el('td', 'quantity-cell'), wrap = el('div', 'invoice-price-controls'), input = el('input');
      input.id = 'invoiceBookingPrice-' + id; input.type = 'text'; input.inputMode = 'decimal'; input.maxLength = 80; input.autocomplete = 'off'; input.placeholder = '0.000'; input.value = source.priceDraft ?? '';
      input.setAttribute('aria-label', 'Unit Price for ' + source.item_name); input.required = true;
      input.addEventListener('input', () => { source.priceDraft = input.value; input.setCustomValidity(''); finances.delete(id); invalidateReview(); });
      const label = el('label', '', 'VAT %'), vat = el('select'); vat.id = 'invoiceBookingVat-' + id; label.htmlFor = vat.id;
      for (const [value, label] of [['', 'Select'], ['0', '0%'], ['15', '15%']]) { const option = el('option', '', label); option.value = value; vat.append(option); }
      vat.value = source.vatDraft ?? normalizedRate(source.vat_rate ?? ''); vat.setAttribute('aria-label', 'VAT % for ' + source.item_name);
      vat.addEventListener('change', () => { source.vatDraft = vat.value; finances.delete(id); invalidateReview(); });
      source.priceDraft = input.value; source.vatDraft = vat.value; wrap.append(input, label, vat); price.append(wrap);
      tr.append(itemCell(source), cell(quantityText(qty), 'invoice_qty', 'quantity-cell'), price); target.append(tr);
    }
  }
  async function selectBooking(value) {
    if (busy || bookingLoading) return;
    const identity = bookingIdentity(value);
    const sameBooking = selectedBooking && selectedBooking.kind === identity.kind && String(selectedBooking.id) === identity.id && String(selectedBooking.operations_order_id || '') === String(identity.operations_order_id || '');
    if (selectedBooking && !sameBooking && noPo() && [...sources.values()].some(source => source.priceDraft?.trim()) && !(await window.erpConfirm({title:"Change Booking",message:'Changing the booking will clear the unit prices entered for this invoice. Continue?',confirmText:"Change Booking"}))) return;
    const retainedPrices = sameBooking ? new Map([...sources].map(([key, source]) => [key, {price:source.priceDraft, vat:source.vatDraft}])) : new Map();
    const retainedMetadata = sameBooking ? Object.fromEntries(['invoiceCustomerName', 'invoiceCity', 'invoiceCustomerReference'].map(id => [id, $(id).value])) : {};
    abortSources(); abortBookings(); setBusy(true); showError('');
    try {
      const url = page.dataset.bookingUrlTemplate.replace('/booking/0', '/' + identity.kind + '/' + encodeURIComponent(identity.id)) + (identity.operations_order_id ? '?' + new URLSearchParams({operations_order_id:identity.operations_order_id}) : '');
      const data = await json(url), booking = data.booking;
      if (!booking || !Array.isArray(booking.lines) || !booking.lines.length) throw new Error('This booking has no eligible quantities awaiting invoicing. Search for another booking or connect an existing invoice through the delivery workflow.');
      const actual = bookingIdentity(booking);
      if (actual.kind !== identity.kind || actual.id !== identity.id || (identity.operations_order_id && actual.operations_order_id !== identity.operations_order_id)) throw new Error('The selected booking information changed. Search for the booking again.');
      for (const row of booking.lines) {
        const qty = whole(row.invoice_qty), maximum = whole(row.max_qty ?? row.invoice_qty);
        if (!qty || maximum === null || qty > maximum || qty > maxBigint || (!row.operations_line_id && !row.item_id)) throw new Error('An eligible booked item or quantity is unavailable. Search for the booking again.');
      }
      clearSources(); selectedBooking = {...booking, ...actual}; currentType = booking.operations_order_id ? (booking.operation_type === 'direct_customers' ? 'direct_customers' : '') : 'direct_customers';
      order = booking.operations_order_id ? {operations_order_id:String(booking.operations_order_id), po_number:booking.po_number} : null;
      $('invoiceOperationType').value = currentType;
      for (const [id, key] of [['invoiceCustomerName','customer_name'],['invoiceCity','city'],['invoiceCustomerReference','customer_reference']]) $(id).value = booking[key] || retainedMetadata[id] || '';
      for (const raw of booking.lines) {
        const source = registerSource({...raw, max_qty:raw.max_qty ?? raw.invoice_qty});
        prepared.set(source.key, whole(raw.invoice_qty)); source.priceDraft = raw.net_unit_price ?? raw.unit_price ?? retainedPrices.get(source.key)?.price ?? ''; source.vatDraft = normalizedRate(raw.vat_rate ?? retainedPrices.get(source.key)?.vat ?? '');
      }
      refreshMode(); renderSelectedBooking(); if (!order) renderBookingPrices(); renderAdded(); changeStep(1);
    } catch (error) { showError(error.message, true); }
    finally { setBusy(false); }
  }
  async function chooseMethod(method) {
    if (busy || !['booking', 'direct'].includes(method)) return;
    if (creationMethod && creationMethod !== method && prepared.size && !(await window.erpConfirm({title:"Change Method",message:'Changing the creation method will clear the selected invoice items. Continue?',confirmText:"Change Method"}))) return;
    if (creationMethod !== method) { abortSources(); abortBookings(); selectedBooking = null; order = null; clearSources(); }
    creationMethod = method;
    if (!selectedBooking) { currentType = method === 'direct' ? normalCreationType : ''; $('invoiceOperationType').value = currentType; }
    refreshMode();
    if (method === 'booking') {
      if (!$('invoiceBookingSearch').value && page.dataset.suggestedBookingRef) $('invoiceBookingSearch').value = page.dataset.suggestedBookingRef;
      changeStep(-1); void fetchBookings(bookingPage);
    } else changeStep(1);
  }
  function clearSources() { lineSelections.clear(); $('invoiceLineResults').replaceChildren(); sources.clear(); prepared.clear(); original.clear(); finances.clear(); editingId = null; sourcePage = 1; $('invoiceItemSearch').value = ''; $('invoiceSourcePagination').hidden = true; invalidateReview(); renderAdded(); }
  function clearProposedSources(){
    $('invoiceLineResults').replaceChildren();prepared.clear();finances.clear();for(const [key,source]of sources){if(!original.has(key))sources.delete(key);else source.qtyDraft='';}editingId=null;sourcePage=1;$('invoiceItemSearch').value='';$('invoiceSourcePagination').hidden=true;reconciliationChanges=null;invalidateReview();renderAdded();renderConnections();
  }
  function abortSources() { sourceEpoch++; sourceController?.abort(); sourceController = null; loading = false; clearTimeout(searchTimer); }
  async function fetchSources(nextPage = 1) {
    if (busy || bookingMode() || (!order && !noPo())) return;
    if (noPo() && !moneyVisible) { showError('Direct invoicing without a PO requires permission to enter financial values. Choose an authorized Sales PO or ask authorized invoicing staff.'); return; }
    abortSources(); const epoch = sourceEpoch, controller = new AbortController(); sourceController = controller; loading = true; showError(''); updateControls(); $('invoiceLineResults').setAttribute('aria-busy', 'true');
    const url = amending?page.dataset.optionsUrl:noPo() ? page.dataset.itemsUrl : page.dataset.linesUrlTemplate.replace('/0/lines', '/' + encodeURIComponent(order.operations_order_id) + '/lines');
    const params = new URLSearchParams({q:$('invoiceItemSearch').value.trim(),page:String(nextPage),per_page:String(sourcePerPage)});
    if(amending)params.set('operations_order_id',order?.operations_order_id||'');
    try { const data = await json(url + '?' + params, {signal:controller.signal}); if (epoch !== sourceEpoch) return; if (!Array.isArray(data.results)) throw new Error('Invoice items could not be loaded. Try again.'); if (order && data.po_number) order.po_number = data.po_number; if (direct() && !amending && order) { const first = data.results[0] || {}; if (!$('invoiceCustomerName').value.trim()) $('invoiceCustomerName').value = first.customer_name || first.facility_name || ''; if (!$('invoiceCity').value.trim()) $('invoiceCity').value = first.city || ''; } renderSource(data); }
    catch (error) { if (error.name !== 'AbortError' && epoch === sourceEpoch) showError(error.message); }
    finally { if (epoch === sourceEpoch) { loading = false; sourceController = null; $('invoiceLineResults').removeAttribute('aria-busy'); updateControls(); } }
  }
  async function search(directDetails = false) {
    if (busy || searching) return;
    const input = $(directDetails ? 'invoiceDirectPoSearch' : 'invoicePoSearch'), query = input.value.trim(); if (!query) { input.focus(); return; }
    searching = true; showError(''); updateControls();
    try { const data = await json(page.dataset.poUrl + '?' + new URLSearchParams({q:query})), results = $(directDetails ? 'invoiceDirectPoResults' : 'invoicePoResults'); results.replaceChildren(); results.hidden = false;
      if (!Array.isArray(data.results)) throw new Error('Sales PO search could not be completed. Try again.'); if (!data.results.length) results.append(el('p', '', 'No eligible Sales POs matched your search.'));
      data.results.forEach(item => results.append(button((directDetails ? 'invoiceDirectChoosePo-' : 'invoiceChoosePo-') + item.operations_order_id, item.po_number, () => loadOrder(item), 'lookup-option invoice-po-option')));
    } catch (error) { showError(error.message); } finally { searching = false; updateControls(); }
  }
  async function loadOrder(selected) {
    if (busy || bookingMode()) return;
    const same = order && String(order.operations_order_id) === String(selected.operations_order_id);
    if (!same && (prepared.size || [...sources.values()].some(source => source.qtyDraft)) && !(await window.erpConfirm({title:"Replace Items",message:amending?'Replace the proposed invoice items with items from this Sales PO? Current issued lines remain visible as removals until you confirm.':'Changing the Sales PO will remove the items already entered for this invoice. Continue?',confirmText:"Replace Items"}))) return;
    abortSources(); if (!same) {if(amending){amendmentPoTouched=true;clearProposedSources();}else clearSources();} order = {operations_order_id:String(selected.operations_order_id),po_number:selected.po_number};
    for (const id of ['invoicePoSearch','invoiceDirectPoSearch']) if ($(id)) $(id).value = order.po_number || '';
    for (const id of ['invoicePoResults','invoiceDirectPoResults']) if ($(id)) $(id).hidden = true;
    invalidateReview(); refreshMode(); await fetchSources(same ? sourcePage : 1);
    if (same && !loading) notice('PO information refreshed. Review the current availability before confirming.');
  }
  async function clearOrder() {
    if (busy || bookingMode() || !direct()) return;
    if ((prepared.size || [...sources.values()].some(source => source.qtyDraft)) && !(await window.erpConfirm({title:"Remove PO",message:'Removing the Sales PO will clear the items entered for this invoice. Continue?',confirmText:"Remove PO"}))) return;
    abortSources(); order = null; if(amending){amendmentPoTouched=true;clearProposedSources();}else clearSources(); for (const id of ['invoicePoSearch','invoiceDirectPoSearch']) if ($(id)) $(id).value = '';
    refreshMode(); if (step === 2) await fetchSources(1);
  }
  function refreshMode() {
    selectTables(); if ($('invoiceDirectDetails')) $('invoiceDirectDetails').hidden = !direct();
    for (const id of ['invoiceCustomerName','invoiceCity']) if ($(id)) $(id).required = direct();
    $('invoicePoSearchLabel').textContent = direct() ? 'PO Number · Optional' : 'PO Number';
    $('invoiceItemSearch').placeholder = noPo() ? 'Item name, item code or NUPCO code' : 'Item name, code, NUPCO or PO line';
    $('invoiceSourceControls').hidden = bookingMode(); $('invoicePoSearchArea').hidden = bookingMode() || (!amending && direct()); $('invoiceLineResults').hidden = bookingMode();
    $('invoiceItemsSubtitle').textContent = amending ? invoice.invoice_number + (order ? ' · PO ' + order.po_number : invoice.po_number && !amendmentPoTouched ? ' · PO ' + invoice.po_number : ' · No PO') : bookingMode() ? 'The booked items and eligible quantities are already selected. Enter each Unit Price and confirm the applicable VAT.' : noPo() ? 'Add products from Item Master, with their quantities and prices.' : 'First select a Sales PO, search its available lines, then enter quantity and select matching active bookings.';
    if (!amending) {
      $('invoiceSelectedBooking').hidden = !bookingMode() || !selectedBooking;
      $('invoiceDirectPoSearchArea').hidden = bookingMode() || !direct();
      for (const [id, key] of [['invoiceCustomerName','customer_name'],['invoiceCity','city'],['invoiceCustomerReference','customer_reference']]) $(id).readOnly = bookingMode() && Boolean(selectedBooking?.[key]);
      $('invoiceBookingPriceEntry').hidden = !bookingMode() || !selectedBooking || Boolean(order);
      $('invoiceItemsTitle').textContent = bookingMode() ? 'Enter Unit Prices' : 'Add Items';
      $('invoiceDetailsContinue').textContent = bookingWithPo() ? 'Continue to Summary →' : bookingMode() ? 'Continue to Unit Prices →' : 'Continue to Select PO →';
      $('invoiceDetailsMethodBack').hidden = !bookingMode() || step === -1;
      $('invoiceDetailsMethodBack').textContent = 'Change Booking';
      $('invoiceHeaderPoPicker').hidden = !direct();
      $('invoiceBookingSearchArea').hidden = !bookingMode();
      $('invoiceStepIndicator2').hidden = bookingWithPo();
      $('invoiceStepItemsLabel').textContent = bookingMode() ? 'Unit Prices' : 'Select PO & Invoice Lines';
      $('invoiceStepReviewNumber').textContent = bookingWithPo() ? '2' : '3';
      $('invoiceReviewBack').textContent = bookingWithPo() ? '← Back to Invoice Details' : bookingMode() ? '← Back to Unit Prices' : '← Back to Add Items';
      if (bookingMode()) { $('invoiceSourcePagination').hidden = true; $('invoiceAddedItems').hidden = true; }
    }
    if (!order && !noPo()) { const empty = el('div', 'empty-state compact-empty-state'); empty.id = 'invoicePoEmpty'; empty.append(el('strong', '', 'Select a Sales PO'), el('span', '', 'Add multiple items from the selected PO to one invoice.')); $('invoiceLineResults').replaceChildren(empty); }
    if (noPo() && moneyVisible && !$('invoiceLineResults').children.length) { const empty = el('div', 'empty-state compact-empty-state'); empty.id = 'invoiceDirectItemsEmpty'; empty.append(el('strong', '', 'Search Item Master'), el('span', '', 'Select products and enter their quantities and prices.')); $('invoiceLineResults').append(empty); }
    if (noPo() && !moneyVisible) { const empty = el('div', 'empty-state compact-empty-state'); empty.id = 'invoiceDirectPermissionNotice'; empty.append(el('strong', '', amending ? 'Edit the issued quantities below' : 'Select an authorized Sales PO'), el('span', '', amending ? 'Adding manually priced items requires authorized invoicing staff.' : 'Manual prices require authorized invoicing staff. Direct Customers with a genuine PO uses its approved quantities and prices.')); $('invoiceLineResults').replaceChildren(empty); }
    if(amending&&invoice){$('invoicePreviousPo').textContent=invoice.po_number||'No PO';$('invoiceRevisedPo').textContent=order?.po_number||(!amendmentPoTouched?invoice.po_number:null)||'No PO';$('invoiceAmendCustomer').textContent=invoice.customer_name||invoice.facility_name||'—';if($('invoiceRestorePreviousPo'))$('invoiceRestorePreviousPo').hidden=!amendmentPoTouched;}
    updateControls();
  }
  function clearNumberCheck() {
    checkEpoch++; checkController?.abort(); checkController = null;
    $('invoiceNumberCheckResult').replaceChildren(); $('invoiceNumberCheckResult').hidden = true; delete $('invoiceNumberCheckResult').dataset.state;
    $('invoiceNumberCheck').textContent = 'Check'; $('invoiceNumberCheck').disabled = busy;
  }
  async function checkNumber() {
    if (busy || checkController) return;
    const input = $('invoiceNumber'); if (!input.reportValidity()) return;
    clearNumberCheck(); const epoch = checkEpoch, value = input.value, controller = new AbortController(); checkController = controller;
    const target = $('invoiceNumberCheckResult'), control = $('invoiceNumberCheck');
    control.disabled = true; control.textContent = 'Checking…'; target.textContent = 'Checking Invoice Number…'; target.hidden = false;
    try {
      const data = await json(page.dataset.checkUrl + '?' + new URLSearchParams({invoice_number:value,...(amending?{exclude_invoice_id:String(invoice?.id||page.dataset.invoiceId)}:{})}), {signal:controller.signal});
      if (epoch !== checkEpoch || input.value !== value) return;
      if (data.ok !== true || typeof data.exists !== 'boolean') throw new Error('Invoice Number could not be checked. Please try again.');
      target.dataset.state = data.exists ? 'exists' : 'available'; target.textContent = data.exists ? 'Invoice Number already exists.' : 'Invoice Number is available.';
      if (data.exists && data.existing_url) {
        const url = new URL(data.existing_url, location.origin);
        if (url.origin === location.origin) { const link = el('a', '', 'View existing invoice'); link.id = 'invoiceNumberExistingLink'; link.href = url.pathname + url.search; target.append(link); }
      }
    } catch (error) { if (error.name !== 'AbortError' && epoch === checkEpoch && input.value === value) { target.dataset.state = 'error'; target.textContent = error.message; } }
    finally { if (epoch === checkEpoch) { checkController = null; control.disabled = busy; control.textContent = 'Check'; } }
  }
  function validateDetails() {
    const reveal = input => { if (!amending && step !== 1 && step !== -1) changeStep(1, false); input.reportValidity(); return false; };
    const number = $('invoiceNumber'), electronic = $('invoiceEInvNumber');
    number.setCustomValidity(number.value.trim() ? '' : (amending ? 'Enter a Revised Invoice Number.' : 'Enter an Invoice Number.'));
    if (!number.checkValidity()) return reveal(number);
    const reference = electronic.value.trim();
    electronic.setCustomValidity(!reference || /^[0-9]{1,21}$/.test(reference) ? '' : 'E-Inv Number must contain 1 to 21 digits, or remain blank.');
    if (!electronic.checkValidity()) return reveal(electronic);
    if ($('invoiceNumberCheckResult').dataset.state === 'exists') {
      if (!amending && step !== 1) changeStep(1, false);
      showError(amending ? 'This Invoice Number belongs to another invoice. Enter an available Revised Invoice Number.' : 'This Invoice Number already exists. Enter a unique Invoice Number.'); number.focus(); return false;
    }
    if (amending) return true;
    if (!creationMethod || (bookingMode() && !selectedBooking)) { changeStep(bookingMode() ? -1 : 1, false); showError('Select the applicable booking before continuing.'); return false; }
    if (!$('invoiceDate').checkValidity()) return reveal($('invoiceDate'));
    if (direct()) for (const [id, label] of [['invoiceCustomerName','Customer Name'],['invoiceCity','City']]) {
      const input = $(id); input.setCustomValidity(input.value.trim() ? '' : 'Enter ' + label + '.'); if (!input.checkValidity()) return reveal(input);
    }
    return true;
  }
  function payload() {
    if (editingId) throw new Error('Save or cancel the item edit before continuing.');
    const totals = preparedTotals();
    if ((!order && !noPo() && !(amending&&!amendmentPoTouched)) || !totals.count) throw new Error('Add at least one invoice item before continuing.');
    if (totals.count > 500) throw new Error('One invoice supports up to 500 selected items.');
    for (const source of sources.values()) if (source.qtyDraft?.trim()) throw new Error('Click + Add for the entered quantity on ' + sourceLabel(source) + ', or clear it before continuing.');
    const ids = [...new Set([...prepared.keys(), ...original.keys()])], lines = [];
    for (const id of ids) {
      const source = sources.get(id), qty = prepared.get(id) || 0n;
      if (entryMode() && source?.operations_line_id) {
        const error = source.entryInvalid ? 'Review the entered Invoice Qty.' : entryError(source, qty);
        if (error) throw new Error('PO Line ' + source.line_number + ': ' + error);
        if (!qty) continue;
      }
      validateQty(String(qty), source, {total:true, zero:amending});
      if (bookingMode() && !order) {
        try { finances.set(id, financialValues(source.priceDraft, source.vatDraft, source)); }
        catch (error) { const control = $('invoiceBookingPrice-' + id); if (step === 2 && control) { control.setCustomValidity(error.message); control.reportValidity(); } throw new Error(source.item_name + ': ' + error.message); }
      }
      const line = {invoice_qty:String(qty),...(amending?{key:id}:{})};
      if (source.operations_line_id) line.operations_line_id = source.operations_line_id;
      if (!source.operations_line_id) { line.item_id = String(source.item_id);if(qty>0n&&(!source.invoice_line_id||finances.has(id)))Object.assign(line, financialValues(sourceFinance(source).unit_price, sourceFinance(source).vat_rate, source)); }
      if (source.source_fingerprint) line.source_fingerprint = source.source_fingerprint;
      if (amending && source.invoice_line_id) line.invoice_line_id = String(source.invoice_line_id); lines.push(line);
    }
    if (amending) { const reason = $('invoiceAmendReason').value.trim(); if (!reason) { $('invoiceAmendReason').focus(); throw new Error('Enter an Amendment Reason before continuing.'); } return {expected_version:invoice.version,invoice_number:$('invoiceNumber').value.trim(),e_inv_number:$('invoiceEInvNumber').value.trim(),reason,...(amendmentPoTouched?{operations_order_id:order?.operations_order_id||null}:{}),lines,...(reconciliationChanges?{reconciliation:reconciliationChanges}:{}),...(amendmentViewContext||{})}; }
    return {invoice_number:$('invoiceNumber').value.trim(), e_inv_number:$('invoiceEInvNumber').value.trim(), invoice_date:$('invoiceDate').value,
      ...(direct() ? {operation_type:'direct_customers',customer_name:$('invoiceCustomerName').value.trim(),city:$('invoiceCity').value.trim(),customer_reference:$('invoiceCustomerReference').value.trim(),operations_order_id:order?.operations_order_id || null} : {}),
      ...(bookingMode() ? {booking_source:bookingIdentity(selectedBooking)} : {}),
      ...(entryMode() ? {line_bookings:[...lineSelections.entries()].flatMap(([lineId, bookings]) =>
        [...bookings.entries()].map(([bookingId, data]) => ({operations_line_id:lineId,booking_id:bookingId,qty:String(data.qty)})))} : {}), lines};
  }
  function renderReview(value) {
    if (!value || !Array.isArray(value.lines) || !value.lines.length) throw new Error('The invoice review was incomplete. Please try again.');
    const reviewedTotals = value.totals || value;
    const decimalValue = raw => /^-?\d+(?:\.\d+)?$/.test(String(raw ?? ''));
    if (!decimalValue(reviewedTotals.total_qty) || (moneyVisible && ['net_amount','vat_amount','total_amount'].some(key => !decimalValue(reviewedTotals[key])))) throw new Error('The financial summary was incomplete. Please review again.');
    for (const line of value.lines) if (!decimalValue(line.revised_qty ?? line.invoice_qty) || (moneyVisible && ['net_amount','vat_rate','vat_amount','total_amount'].some(key => !decimalValue(line[key]))) || (moneyVisible && !decimalValue(line.net_unit_price ?? line.unit_price))) throw new Error('An invoice item review was incomplete. Please review again.');
    if (amending && (!value.previous_totals || !decimalValue(value.previous_totals.total_qty) || (moneyVisible && ['net_amount','vat_amount','total_amount'].some(key => !decimalValue(value.previous_totals[key]))))) throw new Error('The previous invoice totals could not be compared. Please review again.');
    const facts = $('invoiceReviewFacts'); facts.replaceChildren();
    const displayDate = String(value.invoice_date || invoice?.invoice_date || $('invoiceDate')?.value || '');
    const humanDate = /^\d{4}-\d{2}-\d{2}$/.test(displayDate) ? displayDate.slice(8) + '-' + displayDate.slice(5,7) + '-' + displayDate.slice(0,4) : displayDate;
    const totals = value.totals || value;
    const booking = value.booking || selectedBooking || {};
    const bookingFacts = bookingMode() ? [['Booking Reference', booking.booking_ref], ...(booking.asn_number ? [['ASN Number', booking.asn_number]] : []), ...(booking.delivery_request_ref ? [['Delivery Request', booking.delivery_request_ref]] : []), ...(booking.source_ref && ![booking.booking_ref, booking.asn_number, booking.delivery_request_ref].includes(booking.source_ref) ? [['Source Reference', booking.source_ref]] : []), ['Destination', booking.destination]] : [];
    const pairs = [['Invoice Number', value.invoice_number || invoice?.invoice_number], ['E-Inv Number', value.e_inv_number ?? $('invoiceEInvNumber').value.trim()], ['Invoice Date', humanDate], ...bookingFacts, ...(direct() ? [['Invoice Type','Direct Customers'],['Customer Name',value.customer_name || invoice?.customer_name || $('invoiceCustomerName')?.value],['City',value.city || invoice?.city || $('invoiceCity')?.value],['Reference',value.customer_reference || invoice?.customer_reference || $('invoiceCustomerReference')?.value]] : [['Customer / Facility',value.facility_name || value.facility || booking.customer_name || booking.facility_name],['City',value.city || booking.city],['Invoice Type',value.po_type || value.operation_label || booking.po_type || booking.operation_label]]), ...(!bookingMode() || order ? [['PO Number',value.po_number || order?.po_number || (direct() ? 'No PO' : '—')]] : []),['Currency',value.currency || 'SAR'],['Selected Items',value.line_count ?? value.lines.filter(row => (whole(row.revised_qty ?? row.invoice_qty) || 0n) > 0n).length]];
    if(amending){pairs.splice(0,1,['Previous Invoice Number',value.previous_invoice_number||invoice.invoice_number],['Revised Invoice Number',value.revised_invoice_number||value.invoice_number||$('invoiceNumber').value.trim()]);const electronicIndex=pairs.findIndex(([label])=>label==='E-Inv Number');if(electronicIndex>=0)pairs.splice(electronicIndex,1,['Previous E-Inv Number',value.previous_e_inv_number??invoice.e_inv_number],['Revised E-Inv Number',value.revised_e_inv_number??$('invoiceEInvNumber').value.trim()]);const index=pairs.findIndex(([label])=>label==='PO Number');if(index>=0)pairs.splice(index,1,['Previous PO Number',value.previous_po_number||invoice.po_number||'No PO'],['Revised PO Number',value.revised_po_number||order?.po_number||'No PO']);}
    const electronicFactIds = {'E-Inv Number':'invoiceReviewEInvNumber','Previous E-Inv Number':'invoiceReviewPreviousEInvNumber','Revised E-Inv Number':'invoiceReviewRevisedEInvNumber'}; let factIndex = 0;
    pairs.forEach(([label, content]) => { const div = el('div'); div.id = electronicFactIds[label] || 'invoiceReviewFact-' + factIndex++; div.append(el('dt', '', label), el('dd', '', content || '—')); facts.append(div); });
    selectTables(); const body = $(directTables() ? 'invoiceDirectReviewRows' : 'invoiceReviewRows'); body.replaceChildren();
    value.lines.forEach(line => {
      const id = sourceKey(line), source = sources.get(id) || {}, tr = el('tr'); tr.id = 'invoiceReviewLine-' + id;
      if (line.operations_line_id) tr.dataset.operationsLineId = line.operations_line_id; if (line.invoice_line_id) tr.dataset.invoiceLineId = line.invoice_line_id; if (line.item_id) tr.dataset.itemId = line.item_id;
      const qty = String(line.revised_qty ?? line.invoice_qty ?? ''), before = String(line.previous_qty ?? original.get(id) ?? '0');
      if (!directTables()) tr.append(cell(line.line_number ?? source.line_number, 'po_line')); tr.append(itemCell({...source, ...line}));
      if (amending) tr.append(cell(exactText(before), 'previous_qty', 'quantity-cell')); tr.append(cell(exactText(qty), 'invoice_qty', 'quantity-cell'));
      if (amending) { const difference = line.quantity_difference ?? ((whole(qty) || 0n) - (whole(before) || 0n)).toString(), formatted = exactText(difference); tr.append(cell(String(difference).startsWith('-') || String(difference) === '0' ? formatted : '+' + formatted, 'difference', 'quantity-cell' + (String(difference) !== '0' ? ' invoice-changed' : ''))); }
      if (moneyVisible) for (const [key, raw] of [['unit_price',line.net_unit_price ?? line.unit_price],['net_amount',line.net_amount],['vat_rate',line.vat_rate],['vat_amount',line.vat_amount],['total_amount',line.total_amount]]) tr.append(cell(exactText(raw, key !== 'vat_rate'), key, 'quantity-cell'));
      body.append(tr);
    });
    const container = $('invoiceFinancialSummary'); container.replaceChildren();
    const table = el('table'); table.id = 'invoiceReviewTotals'; table.dataset.layoutEligible = 'false';
    const previous = value.previous_totals;
    if (amending && previous) {
      const head = table.createTHead().insertRow();
      ['SAR', 'Previous', 'Revised'].forEach(title => head.append(el('th', '', title)));
    }
    const tbody = table.createTBody();
    const totalRows = [['Total Quantity', 'total_qty'], ...(moneyVisible ? [['Net Amount · SAR', 'net_amount'], ['VAT Amount · SAR', 'vat_amount'], ['Grand Total · SAR', 'total_amount']] : [])];
    totalRows.forEach(([label, key], index) => {
      const tr = tbody.insertRow(); if (key === 'total_amount') tr.className = 'invoice-grand-total';
      const heading = el('th', '', label); heading.scope = 'row'; tr.append(heading);
      if (amending && previous) tr.append(el('td', '', exactText(previous[key], key !== 'total_qty')));
      const td = el('td', '', exactText(totals[key], key !== 'total_qty')); td.id = 'invoiceReviewedTotal-' + key; tr.append(td);
    });
    container.append(table);
    if (entryMode()) {
      const connectionSummary = el('details', 'invoice-booking-review-details');
      const selected = Array.isArray(value.line_bookings) ? value.line_bookings : [];
      connectionSummary.append(el('summary', '', 'Booking & On Hold Reconciliation · ' + selected.length + ' selected booking lines'));
      const content = el('div', 'invoice-booking-review-list');
      if (!selected.length) content.append(el('p', '', 'No booking consumption selected. Active Booking and On Hold remain deducted.'));
      for (const link of selected) {
        const source = sources.get(String(link.operations_line_id));
        content.append(el('p', '', 'PO Line ' + (source?.line_number || link.operations_line_id) + ' · ' +
          link.booking_ref + ': ' + exactText(link.qty) + ' units to invoice against this booking.'));
      }
      connectionSummary.append(content); container.append(connectionSummary);
    }
    if (amending) {$('invoiceReviewReason').textContent = $('invoiceAmendReason').value.trim();renderConnectionReview(value.connections,value.booking_connections||[],value.booking_connection_changes||[]);}
    document.dispatchEvent(new Event('apex:results-updated'));
  }
  function amendmentTargetOptions(){return [...prepared].filter(([,qty])=>qty>0n).map(([key,qty])=>{const source=sources.get(key);return {key,invoice_line_id:source.invoice_line_id,invoice_id:invoice.id,invoice_number:invoice.invoice_number,operations_order_id:source.operations_order_id,operations_line_id:source.operations_line_id,po_number:source.po_number,item_id:source.item_id,item_name:source.item_name,item_code:source.item_code,line_number:source.line_number,invoice_qty:qty.toString()};});}
  function appendBookingConnections(target, rows, prefix, changes = []) {
    if (!Array.isArray(rows)) return;
    const revisions = new Map((Array.isArray(changes) ? changes : []).map(change => [String(change.connection_id), change]));
    rows = rows.filter(row => (whole(row.effective_qty) || 0n) > 0n || (whole(revisions.get(String(row.connection_id))?.revised_qty) || 0n) > 0n);
    if (!rows.length) return;
    const changed = rows.some(row => { const change = revisions.get(String(row.connection_id)); return change && whole(change.previous_qty) !== whole(change.revised_qty); });
    const heading = el('h4', '', changed ? 'Booking Coverage Changes' : 'Current Booking Connections'); heading.id = prefix + 'Title'; target.append(heading);
    for (const entry of rows) {
      const identity = String(entry.connection_id || entry.id || entry.connection_ref || '').replace(/[^A-Za-z0-9_-]/g, '-');
      const row = el('article', 'invoice-connection-summary'); row.id = prefix + identity;
      const source = [...sources.values()].find(value => String(value.invoice_line_id || '') === String(entry.invoice_line_id || ''));
      const method = String(entry.stored_fulfillment_method || '');
      const label = method === 'REPLACEMENT' ? 'Replacement' : ['NORMAL', 'ORIGINAL', 'ORIGINAL_ONLY'].includes(method) ? 'Original Item' : '';
      row.append(el('strong', '', (entry.source_reference || entry.booking_ref || entry.connection_ref || 'Booking') + (label ? ' · ' + label : '')));
      if (entry.booking_ref && entry.source_reference && entry.booking_ref !== entry.source_reference) row.append(el('small', 'invoice-row-state', entry.booking_ref));
      const change = revisions.get(String(entry.connection_id));
      const revised = change && whole(change.previous_qty) !== whole(change.revised_qty);
      row.append(el('p', '', (source?.item_name ? source.item_name + ' · ' : '') + (revised ? 'Current coverage ' + exactText(change.previous_qty) + ' → Revised coverage ' + exactText(change.revised_qty) : exactText(entry.effective_qty) + ' invoiced booking units')));
      if (revised) { row.dataset.previousCoverage = String(change.previous_qty); row.dataset.revisedCoverage = String(change.revised_qty); }
      if (change?.target_key) { row.dataset.targetKey = String(change.target_key); }
      if (entry.invoice_line_id) { row.dataset.invoiceLineId = String(entry.invoice_line_id); }
      if (entry.connection_ref) { row.dataset.connectionRef = String(entry.connection_ref); }
      if (entry.connection_id) { row.dataset.connectionId = String(entry.connection_id); }
      target.append(row);
    }
  }
  function renderConnections(){
    if(!amending||!$('invoiceAmendConnections'))return;const groups=connections?.groups||[];$('invoiceAmendConnections').hidden=!groups.length&&!bookingConnections.length;$('invoiceAmendReconciliation').hidden=!groups.length;
    const body=$('invoiceAmendConnectionSummary');body.replaceChildren();
    for(const group of groups){const row=el('article','invoice-connection-summary');row.id='invoiceAmendConnection-'+String(group.connection_key).replace(/[^A-Za-z0-9_-]/g,'-');row.append(el('strong','',(group.reference||'Delivery Connection')+' · '+(group.method==='ORIGINAL'?'Original Item':'Replacement')));const sources=[...new Set((group.sources||[]).map(source=>[source.transfer_ref,source.delivery_note_ref].filter(Boolean).join(' · ')))];row.append(el('small','invoice-row-state',sources.join(', ')));row.append(el('p','',(group.targets||[]).map(target=>(target.invoice_number||invoice.invoice_number)+' · '+target.item_name+': '+exactText(target.effective_covered_qty??target.covered_qty)+' covered').join(' · ')));body.append(row);}
    appendBookingConnections(body, bookingConnections, 'invoiceAmendBookingConnection-');
    $('invoiceAmendCorrectionNotice').hidden=!reconciliationChanges?.groups?.length;$('invoiceAmendCorrectionNotice').textContent=reconciliationChanges?.groups?.length?reconciliationChanges.groups.length+' explicit connection correction(s) will be reviewed with this amendment.':'';
  }
  function renderConnectionReview(plan, booked, changes=[]){const section=$('invoiceReviewConnections');if(!section)return;section.hidden=!(plan?.before?.length||plan?.after?.length||booked?.some(row=>(whole(row.effective_qty)||0n)>0n)||changes.some(change=>whole(change.previous_qty)!==whole(change.revised_qty)));const target=$('invoiceReviewConnectionRows');target.replaceChildren();if(!section.hidden){if(plan?.before?.length||plan?.after?.length)window.ApexInvoiceConnections?.renderPlan(target,plan);appendBookingConnections(target,booked,'invoiceReviewBookingConnection-',changes);}}
  async function prepareReview() {
    if (busy || loading) return;
    showError(''); notice('');
    if (!validateDetails()) return;
    let values; try { values = payload(); } catch (error) { showError(error.message, true); return; }
    setBusy(true); $('invoiceItemsContinue').textContent = 'Preparing Summary…'; invalidateReview();
    try {
      const data = await json(page.dataset.reviewUrl, {method:'POST', body:JSON.stringify(values)});
      const result = data.review; renderReview(result);
      review = result; reviewedPayload = values; reviewToken = data.review_token || result.review_token || null;
      if ((amending || bookingMode() || entryMode()) && !reviewToken) { invalidateReview(); throw new Error('The invoice review could not be validated. Please try again.'); }
      changeStep(3);
    } catch (error) { invalidateReview(); showError(error.message, true); }
    finally { setBusy(false); $('invoiceItemsContinue').textContent = 'Continue to Summary →'; }
  }
  function savedLink(raw) {
    if (!raw) return null;
    const url = new URL(raw, location.origin);
    if (url.origin !== location.origin || !['http:', 'https:'].includes(url.protocol)) return null;
    return url.pathname + url.search;
  }
  function readyForNextInvoice(result) {
    const identifier = String(result.invoice_id || ''), number = String(result.invoice_number || '');
    const detail = savedLink(result.detail_url || result.view_url || result.redirect), pdf = savedLink(result.pdf_url || result.download_url);
    if (!/^[1-9][0-9]*$/.test(identifier) || !number || !detail || !pdf) throw new Error('The invoice was saved, but its confirmation was incomplete. Retry this same confirmation to retrieve the saved invoice.');
    abortSources(); abortBookings(); clearNumberCheck();
    lineSelections.clear(); order = selectedBooking = null; currentType = bookingMode() ? '' : normalCreationType;
    $('invoiceOperationType').value = currentType;
    clearSources(); editingId = null; editValue = editPrice = editVat = '';
    requestKey = submittedValues = null;
    for (const id of ['invoiceNumber','invoiceEInvNumber','invoiceCustomerName','invoiceCity','invoiceCustomerReference','invoicePoSearch','invoiceDirectPoSearch','invoiceItemSearch','invoiceBookingSearch']) {
      const control = $(id); if (control) { control.value = ''; control.setCustomValidity(''); }
    }
    for (const id of ['invoicePoResults','invoiceDirectPoResults']) { $(id).replaceChildren(); $(id).hidden = true; }
    for (const id of ['invoiceReviewFacts','invoiceReviewRows','invoiceDirectReviewRows','invoiceFinancialSummary','invoiceSelectedBookingFacts','invoiceBookingPriceRows']) $(id)?.replaceChildren();
    const defaultDate = result.invoice_date_default || result.next_invoice_date || page.dataset.invoiceDateDefault;
    if (/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(defaultDate || '')) { $('invoiceDate').value = defaultDate; page.dataset.invoiceDateDefault = defaultDate; $('invoiceDate').dispatchEvent(new Event('change', {bubbles:true})); }
    bookingPage = 1; $('invoiceBookingPagination').replaceChildren(); $('invoiceBookingPagination').hidden = true;
    $('invoiceBookingRows').replaceChildren();
    const empty = el('tr'), hint = el('td', 'invoice-booking-empty', 'Search active bookings to select the next invoice.'); hint.colSpan = 6; empty.append(hint); $('invoiceBookingRows').append(empty);
    delete page.dataset.suggestedBookingRef;
    refreshMode(); changeStep(bookingMode() ? -1 : 1, false);
    const panel = $('invoiceLastCreated'); panel.dataset.invoiceId = identifier;
    $('invoiceLastCreatedMessage').textContent = 'Invoice ' + number + ' created successfully.';
    $('invoiceLastView').href = detail;
    $('invoiceLastDownload').dataset.invoicePdf = pdf; $('invoiceLastDownload').dataset.invoiceNumber = number;
    $('invoiceLastDownloadError').hidden = true; $('invoiceLastDownloadError').textContent = '';
    panel.hidden = false; committed = false;
    setBusy(false); $('invoiceSave').textContent = 'Confirm & Create Invoice';
    $('invoiceNumber').focus({preventScroll:false});
  }
  async function downloadLastInvoice() {
    const button = $('invoiceLastDownload'), error = $('invoiceLastDownloadError'), path = savedLink(button.dataset.invoicePdf), invoiceNumber = button.dataset.invoiceNumber;
    if (lastPdfBusy || !path) return;
    lastPdfBusy = true; button.disabled = true; button.textContent = 'Preparing PDF…'; error.hidden = true;
    try {
      const response = await fetch(path, {credentials:'same-origin',cache:'no-store',erpSkipLoading:true,headers:{Accept:'application/pdf'}});
      const type = response.headers.get('content-type') || '';
      if (!response.ok || !type.includes('application/pdf')) { const result = type.includes('application/json') ? await response.json() : {}; throw new Error(result.error || result.message || 'The invoice PDF could not be downloaded. Your next invoice draft is preserved.'); }
      const disposition = response.headers.get('content-disposition') || '', encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition), quoted = /filename="([^"]+)"/i.exec(disposition);
      let filename = invoiceNumber + '.pdf';
      if (encoded) { try { filename = decodeURIComponent(encoded[1]); } catch (_) {} } else if (quoted) filename = quoted[1];
      filename = filename.replace(/[\\/\x00-\x1f]/g, '_');
      const blob = await response.blob(), url = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = url; link.download = filename; link.hidden = true; document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (failure) { error.textContent = failure.message; error.hidden = false; }
    finally { lastPdfBusy = false; button.disabled = busy; button.textContent = 'Download Invoice'; }
  }
  async function confirm() {
    if (busy || loading || step !== 3 || !review || !reviewedPayload) return;
    showError(''); notice('');
    let current; try { current = payload(); } catch (error) { showError(error.message, true); return; }
    if (JSON.stringify(current) !== JSON.stringify(reviewedPayload)) { invalidateReview(); changeStep(bookingWithPo() ? 1 : 2); showError('The invoice items changed. Review the updated summary before confirming.'); return; }
    const values = JSON.stringify({...reviewedPayload, review_token:reviewToken});
    if (values !== submittedValues) { submittedValues = values; requestKey = idKey(); }
    const data = {...reviewedPayload, request_key:requestKey}; if (reviewToken) data.review_token = reviewToken;
    setBusy(true); $('invoiceSave').textContent = amending ? 'Confirming Amendment…' : 'Creating Invoice…';
    try {
      const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(page);
      const result = await json(page.dataset.saveUrl, {method:'POST', body:JSON.stringify(data)});
      acknowledge?.();
      if(embedded){committed=true;amendmentDirty=false;window.parent.postMessage({type:'apex:invoice-amended',invoice_id:String(invoice.id),result},location.origin);return;}
      if (!amending) { readyForNextInvoice(result); window.ApexWorkspaceSwitch?.markClean(page); return; }
      const url = result.redirect ? new URL(result.redirect, location.origin) : null;
      if (!url || url.origin !== location.origin) throw new Error('The invoice was saved but its detail link was unavailable. Use Back to Invoices to locate it before retrying.');
      committed = true; location.assign(url.pathname + url.search);
    } catch (error) { setBusy(false); $('invoiceSave').textContent = amending ? 'Confirm Amendment' : 'Confirm & Create Invoice'; showError(error.message, true); }
  }
  async function initializeAmendment() {
    loading = true; setBusy(true);
    try {
      const data = await json(page.dataset.optionsUrl); if (!data.invoice || !Array.isArray(data.results)) throw new Error('The invoice items could not be loaded.');
      invoice = data.invoice;$('invoiceExistingNumber').textContent=invoice.invoice_number;$('invoiceNumber').value=invoice.invoice_number;$('invoiceEInvNumber').value=invoice.e_inv_number||'';clearNumberCheck(); order = invoice.operations_order_id ? {operations_order_id:String(invoice.operations_order_id),po_number:invoice.po_number} : null;canManualPrice=data.can_manual_price===true;connections=data.connections||data.reconciliation_context||null;bookingConnections=Array.isArray(data.booking_connections)?data.booking_connections.filter(row=>(whole(row.effective_qty)||0n)>0n):[];
      (data.existing_lines||data.results).forEach(raw=>registerSource(raw,true));refreshMode();for(const id of ['invoicePoSearch','invoiceDirectPoSearch'])if($(id))$(id).value=order?.po_number||'';if((noPo()&&!moneyVisible)||(!order&&!noPo()))renderAdded();else renderSource(data,false);renderConnections();notice(data.message||'Revise the Invoice Number, Sales PO, items or quantities, then review the changes.');
    } catch (error) { showError(error.message, true); }
    finally { loading = false; setBusy(false); }
    if (noPo() && invoice && moneyVisible) await fetchSources(1);
  }
  page.addEventListener('submit', event => { event.preventDefault(); });
  $('invoiceNumberCheck').addEventListener('click',checkNumber);
  $('invoiceNumber').addEventListener('input',()=>{$('invoiceNumber').setCustomValidity('');clearNumberCheck();invalidateReview();});
  $('invoiceEInvNumber').addEventListener('input', () => { $('invoiceEInvNumber').setCustomValidity(''); invalidateReview(); });
  $('invoiceItemsContinue').addEventListener('click', prepareReview);
  $('invoiceReviewBack').addEventListener('click', () => { if (!busy) { changeStep(bookingWithPo() ? 1 : 2); invalidateReview(); } });
  $('invoiceSave').addEventListener('click', confirm);
  $('invoiceItemSearch').addEventListener('input', () => { abortSources(); updateControls(); searchTimer = setTimeout(() => { void fetchSources(1); }, 300); });
  $('invoiceItemSearch').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); clearTimeout(searchTimer); void fetchSources(1); } });
  if (!amending) {
    $('invoiceChooseBookingMethod').addEventListener('click', () => chooseMethod('booking'));
    $('invoiceChooseDirectMethod').addEventListener('click', () => chooseMethod('direct'));
    $('invoiceBookingMethodBack').addEventListener('click', () => chooseMethod('direct'));
    $('invoiceLastDownload').addEventListener('click', downloadLastInvoice);
    $('invoiceDetailsMethodBack').addEventListener('click', () => { if (!busy) { invalidateReview(); if (bookingMode()) { changeStep(-1); void fetchBookings(bookingPage); } else changeStep(0); } });
    $('invoiceBookingSearchButton').addEventListener('click', () => { if (busy) return; clearTimeout(bookingSearchTimer); if (step !== -1) changeStep(-1, false); void fetchBookings(1); });
    $('invoiceBookingSearch').addEventListener('input', () => { if (step !== -1) changeStep(-1, false); abortBookings(); updateControls(); bookingSearchTimer = setTimeout(() => { void fetchBookings(1); }, 300); });
    $('invoiceBookingSearch').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); clearTimeout(bookingSearchTimer); if (step !== -1) changeStep(-1, false); void fetchBookings(1); } });
    $('invoiceDetailsContinue').addEventListener('click', () => { showError(''); if (validateDetails()) { if (bookingWithPo()) { void prepareReview(); return; } changeStep(2); if (bookingMode()) { renderBookingPrices(); updateControls(); } else if (noPo() && !sources.size) void fetchSources(1); } });
    $('invoiceItemsBack').addEventListener('click', () => { if (!busy) { invalidateReview(); changeStep(1); } });
    $('invoiceDate').addEventListener('change', invalidateReview);
    for (const id of ['invoiceCustomerName','invoiceCity','invoiceCustomerReference']) $(id).addEventListener('input', () => { $(id).setCustomValidity(''); invalidateReview(); });
    $('invoiceOperationType').addEventListener('change', async () => {
      if (bookingMode()) return;
      const previous = currentType, next = $('invoiceOperationType').value;
      if ((prepared.size || [...sources.values()].some(source => source.qtyDraft)) && !(await window.erpConfirm({title:"Change Type",message:'Changing the Invoice Type will remove the items entered for this invoice. Continue?',confirmText:"Change Type"}))) { $('invoiceOperationType').value = previous; return; }
      abortSources(); currentType = normalCreationType = next; order = null; clearSources(); refreshMode();
    });
  } else $('invoiceAmendReason').addEventListener('input', invalidateReview);
  $('invoicePoSearchButton').addEventListener('click',()=>search(false));$('invoiceDirectPoSearchButton')?.addEventListener('click',()=>search(true));
  for(const [id,details]of [['invoicePoSearch',false],['invoiceDirectPoSearch',true]])$(id)?.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();void search(details);}});
  $('invoiceChangePo')?.addEventListener('click',()=>{if(busy)return;if(!amending)changeStep(1,false);$('invoiceSourceControls').hidden=false;const input=$(!amending&&direct()?'invoiceDirectPoSearch':'invoicePoSearch');$('invoicePoSearchArea').hidden=!amending&&direct();input.value=order?.po_number||'';input.focus();});
  $('invoiceClearPo').addEventListener('click',clearOrder);$('invoiceDirectClearPo')?.addEventListener('click',clearOrder);
  $('invoiceRestorePreviousPo')?.addEventListener('click',async()=>{if(busy||!(await window.erpConfirm({title:"Restore PO",message:'Restore the previous Sales PO and issued invoice items? Proposed item and connection changes will be cleared.',confirmText:"Restore PO"})))return;abortSources();clearProposedSources();amendmentPoTouched=false;order=invoice.operations_order_id?{operations_order_id:String(invoice.operations_order_id),po_number:invoice.po_number}:null;for(const [key,qty]of original)if(qty>0n)prepared.set(key,qty);for(const id of ['invoicePoSearch','invoiceDirectPoSearch'])if($(id))$(id).value=order?.po_number||'';refreshMode();renderAdded();if(order||(noPo()&&moneyVisible))await fetchSources(1);});
  $('invoiceAmendReconciliation')?.addEventListener('click',()=>{if(!connections)return;if(editingId){showError('Save or cancel the current item edit before reviewing connections.');return;}window.ApexInvoiceConnections?.editAmendment(connections,{invoice_number:invoice.invoice_number,reason:$('invoiceAmendReason').value,changes:reconciliationChanges,targets:amendmentTargetOptions,onApply:(changes,reason)=>{reconciliationChanges=changes;$('invoiceAmendReason').value=reason;invalidateReview();renderConnections();}});});
  if(embedded){window.addEventListener('message',event=>{if(event.origin!==location.origin||event.source!==window.parent||event.data?.type!=='apex:invoice-amendment-context'||String(event.data.invoice_id)!==String(page.dataset.invoiceId))return;amendmentViewContext={sublist:event.data.sublist||'all',view_filters:event.data.view_filters||{},visible_ids:event.data.visible_ids||[]};});window.parent.postMessage({type:'apex:invoice-amendment-ready',invoice_id:String(page.dataset.invoiceId)},location.origin);}
  if (!amending) {
    $('invoiceLineBookingCancel').addEventListener('click', closeLinePicker);
    $('invoiceLineBookingClose').addEventListener('click', closeLinePicker);
    $('invoiceLineBookingApply').addEventListener('click', applyLinePicker);
    $('invoiceLineBookingInvoiceQty').addEventListener('input', redrawPickerSummary);
    $('invoiceLineBookingDialog').addEventListener('close', () => { linePicker = null; });
  }
  window.addEventListener('pagehide', () => { checkController?.abort(); abortSources(); abortBookings(); });
  window.addEventListener('pageshow', event => { if (event.persisted && !committed) { invalidateReview(); if (step === 3) changeStep(bookingWithPo() ? 1 : 2); notice('Review the current invoice quantities again before confirming.'); } });
  if (!amending) { $('invoiceHeaderPoPicker').append($('invoiceDirectPoSearchArea')); $('invoiceInformation').after($('invoiceBookingSelection')); creationMethod = 'direct'; }
  changeStep(step, false); if (!amending) { refreshMode(); } updateControls(); if (amending) void initializeAmendment();
})();
