(() => {
  'use strict';
  const cfg = window.OPS_BOOKING_CONFIG || {};
  const storedSuccess = window.ApexWorkspaceStorage.session.getItem('erpOpsBookingSuccess');
  if (storedSuccess) { window.ApexWorkspaceStorage.session.removeItem('erpOpsBookingSuccess'); setTimeout(() => window.erpPhase4?.toast?.(storedSuccess), 80); }
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const stockLocationLabel=row=>String(row?.location||row?.location_label||'').trim()||[row?.warehouse_code||row?.main_location,row?.rack,row?.level].map(v=>String(v||'').trim()).filter(Boolean).join(' - ')||'—';
  const fmt = (v) => Number(v || 0).toLocaleString();
  const syncBody = () => document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open')));
  const open = (el) => { if (!el) return; el.classList.add('open'); el.setAttribute('aria-hidden', 'false'); syncBody(); };
  const close = (el) => { if (!el) return; el.classList.remove('open'); el.setAttribute('aria-hidden', 'true'); syncBody(); };
  const json = async (response) => { const text = await response.text(); try { return text ? JSON.parse(text) : {}; } catch (_) { return {ok:false,error:text || `HTTP ${response.status}`}; } };
  const api = async (url, options = {}) => {
    const headers = {...(options.headers || {}), Accept: 'application/json'};
    if ((options.method || 'GET').toUpperCase() !== 'GET' && csrf) headers['X-CSRFToken'] = csrf;
    const response = await fetch(url, {...options, headers});
    const data = await json(response);
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'Request failed.');
    return data;
  };
  const templateUrl = (tpl, id) => String(tpl || '').replace(/\/0(?=\/|$)/, `/${encodeURIComponent(id)}`);
  const templateIds = (tpl, ids) => ids.reduce((value, id) => value.replace(/\/0(?=\/|$)/, `/${encodeURIComponent(id)}`), String(tpl || ''));
  const setValue = (id, value) => { const el = document.getElementById(id); if (el) el.value = value ?? ''; };
  const setText = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value ?? ''; };

  // User-specific browser column preference. The chooser reuses the Order
  // Tracking popover/list pattern. Status is required, locked and always last.
  const columnsButton = document.getElementById('opsBookingColumnsButton');
  const columnsPanel = document.getElementById('opsBookingColumnsPanel');
  const columnChoices = [...document.querySelectorAll('[data-booking-column-choice]')];
  const defaultColumns = Array.isArray(cfg.defaultColumns) ? cfg.defaultColumns : [];
  const columnStorageKey = 'erp.operations.asn.columns.v1';
  const validChoiceKeys = new Set(columnChoices.map((el) => el.dataset.bookingColumnChoice));
  const loadColumns = () => {
    try {
      const parsed = JSON.parse(window.ApexWorkspaceStorage.local.getItem(columnStorageKey) || 'null');
      if (Array.isArray(parsed)) return parsed.filter((key) => validChoiceKeys.has(key) && key !== 'status');
    } catch (_) { /* invalid old preference: use defaults */ }
    return defaultColumns.filter((key) => validChoiceKeys.has(key) && key !== 'status');
  };
  let visibleColumns = new Set(loadColumns());
  visibleColumns.add('status');
  let draftColumns = new Set(visibleColumns);
  const syncColumnChoices = (source = visibleColumns) => {
    columnChoices.forEach((choice) => {
      const key = choice.dataset.bookingColumnChoice;
      choice.checked = key === 'status' || source.has(key);
    });
  };
  const applyColumns = () => {
    visibleColumns.add('status');
    document.querySelectorAll('[data-booking-column]').forEach((cell) => {
      cell.hidden = !visibleColumns.has(cell.dataset.bookingColumn);
    });
    syncColumnChoices();
  };
  const saveColumns = () => window.ApexWorkspaceStorage.local.setItem(columnStorageKey, JSON.stringify([...visibleColumns].filter((key) => key !== 'status')));
  const closeColumnsPanel = () => {
    if (!columnsPanel) return;
    columnsPanel.hidden = true;
    columnsButton?.setAttribute('aria-expanded', 'false');
  };
  const openColumnsPanel = () => {
    if (!columnsPanel) return;
    draftColumns = new Set(visibleColumns);
    draftColumns.add('status');
    syncColumnChoices(draftColumns);
    columnsPanel.hidden = false;
    columnsButton?.setAttribute('aria-expanded', 'true');
  };
  const clearHiddenColumnFilters = (selected) => {
    const url = new URL(location.href);
    let changed = false;
    document.querySelectorAll('[data-booking-column-filter]').forEach((control) => {
      const key = control.dataset.bookingColumnFilter;
      if (key === 'status' || selected.has(key) || !url.searchParams.has(control.dataset.queryParam||`cf_${key}`)) return;
      url.searchParams.delete(control.dataset.queryParam||`cf_${key}`);
      changed = true;
    });
    if (changed) {
      url.searchParams.set('page', '1');
      window.ApexResults?.supports()?window.ApexResults.refresh(url):location.assign(url.toString());
      return true;
    }
    return false;
  };
  applyColumns();
  columnsButton?.addEventListener('click', (event) => {
    event.stopPropagation();
    if (!columnsPanel) return;
    if (columnsPanel.hidden) openColumnsPanel(); else closeColumnsPanel();
  });
  columnChoices.forEach((choice) => choice.addEventListener('change', () => {
    const key = choice.dataset.bookingColumnChoice;
    if (key === 'status') { choice.checked = true; return; }
    if (choice.checked) draftColumns.add(key); else draftColumns.delete(key);
  }));
  document.getElementById('opsBookingColumnsDefault')?.addEventListener('click', () => {
    draftColumns = new Set(defaultColumns.filter((key) => validChoiceKeys.has(key)));
    draftColumns.add('status');
    syncColumnChoices(draftColumns);
  });
  document.getElementById('opsBookingColumnsDone')?.addEventListener('click', () => {
    visibleColumns = new Set([...draftColumns].filter((key) => validChoiceKeys.has(key)));
    visibleColumns.add('status');
    saveColumns();
    applyColumns();
    closeColumnsPanel();
    clearHiddenColumnFilters(visibleColumns);
  });
  document.addEventListener('click', (event) => {
    if (columnsPanel && !columnsPanel.hidden && !columnsPanel.contains(event.target) && event.target !== columnsButton) closeColumnsPanel();
  });

  // Committed filtering only: typing never triggers a database request.
  const bookingFilterPanel = document.getElementById('opsBookingFilterPanel');
  document.getElementById('opsBookingFiltersButton')?.addEventListener('click', () => { if (bookingFilterPanel) bookingFilterPanel.hidden = !bookingFilterPanel.hidden; });
  const applyColumnFilters = () => {
    if(!window.apexDateRanges?.validate(document))return;
    const url = new URL(location.href);
    document.querySelectorAll('[data-booking-column-filter]').forEach((control) => {
      const key = control.dataset.bookingColumnFilter;
      if (!visibleColumns.has(key) && key !== 'status') return;
      const value = String(control.value || '').trim();
      const parameter=control.dataset.queryParam||`cf_${key}`;
      if(control.dataset.queryParam)url.searchParams.delete(`cf_${key}`);
      if(value)url.searchParams.set(parameter,value);else url.searchParams.delete(parameter);
    });
    url.searchParams.set('page', '1'); window.ApexResults?.supports()?window.ApexResults.refresh(url):location.assign(url.toString());
  };
  document.addEventListener('keydown', event => {
    if (event.target.matches('[data-booking-column-filter]') && event.key === 'Enter') {
      event.preventDefault();applyColumnFilters();
    }
  });
  document.addEventListener('click', event => {
    if (event.target.closest('[data-apply-booking-filters]')) applyColumnFilters();
  });
  const registerContent = document.getElementById('scheduleRegisterContent');
  let registerPage = 1, registerLoader = null;
  function mountRegister() {
    if (!registerContent || registerLoader || !window.ApexLazySections) return;
    registerLoader = window.ApexLazySections.register(registerContent, {context:false, url:() => {
      const url = new URL(location.href);url.searchParams.set('_schedule_register','1');
      url.searchParams.set('register_page',String(registerPage));return url.href;
    }});
  }
  mountRegister();document.addEventListener('DOMContentLoaded',mountRegister);
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-schedule-register-page]');
    if (!button || button.disabled) return;event.preventDefault();
    registerPage = Math.max(1,Number(button.dataset.scheduleRegisterPage)||1);registerLoader?.refresh();
  });
  document.addEventListener('apex:section-loaded', event => {
    if (event.detail?.target !== registerContent) return;
    applyColumns();window.apexDateRanges?.mount?.(registerContent);window.ApexTableViewport?.refresh();
  });
  document.addEventListener('apex:results-updated', event => {
    if (!event.detail?.cardsOnly && registerPage !== 1) {
      registerPage=1;registerLoader?.invalidate();
    }
  });

  // Book Quantity popup: PO -> line. Server remains authoritative for quantities.
  const createModal = document.getElementById('opsBookingCreateModal');
  const createButton = document.getElementById('opsBookQtyButton');
  const poSearch = document.getElementById('opsBookingPoSearch');
  const poSearchButton = document.getElementById('opsBookingPoSearchButton');
  const poResults = document.getElementById('opsBookingPoResults');
  const poNumber = document.getElementById('opsBookingPoNumber');
  const lineSearch = document.getElementById('opsBookingLineSearch');
  const lineSearchButton = document.getElementById('opsBookingLineSearchButton');
  const lineResults = document.getElementById('opsBookingLineResults');
  const entryId = document.getElementById('opsBookingEntryId');
  const qtyInput = document.getElementById('opsBookingQty');
  const deliveryDateInput = document.getElementById('opsBookingDeliveryDate');
  const remarksInput = document.getElementById('opsBookingRemarks');
  const createError = document.getElementById('opsBookingCreateError');
  const createState = document.getElementById('opsBookingCreateState');
  const createConfirm = document.getElementById('opsBookingConfirmCreate');
  const contextMeta = document.getElementById('opsBookingContextMeta');
  let selectedPo = ''; let selectedLine = null;
  const setCreateError = (message) => { if (!createError) return; createError.textContent = message || ''; createError.hidden = !message; };
  const hideResults = (el) => { if (el) { el.hidden = true; el.replaceChildren(); } };
  const clearLineSelection = () => {
    selectedLine = null; if (entryId) entryId.value = ''; if (lineSearch) lineSearch.value = '';
    setValue('opsBookItem', ''); setValue('opsBookArea', ''); setValue('opsBookType', ''); setValue('opsBookRemaining', '0');
    if (contextMeta) contextMeta.hidden = true; if (qtyInput) { qtyInput.value = ''; qtyInput.removeAttribute('max'); }
    setText('opsBookConfirmAvailable', '0'); setText('opsBookConfirmQty', '0');
    const preview = document.getElementById('opsBookingConfirmPreview'); if (preview) preview.hidden = true; hideResults(lineResults);
  };
  const clearPoSelection = () => { selectedPo = ''; if (poNumber) poNumber.value = ''; clearLineSelection(); if (lineSearch) { lineSearch.disabled = true; lineSearch.placeholder = 'Select PO first'; } if (lineSearchButton) lineSearchButton.disabled = true; };
  // A network retry keeps its key. Editing the submission or opening a new
  // booking creates an independent action against the same PO.
  let bookingAttempt;
  const bookingBody = payload => {
    const values = JSON.stringify(payload);
    if (bookingAttempt?.values !== values) {
      const key = crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('');
      bookingAttempt = {values, key};
    }
    return JSON.stringify({...payload, request_key:bookingAttempt.key});
  };
  const resetCreate = () => { bookingAttempt = null; if (poSearch) poSearch.value = ''; if (remarksInput) remarksInput.value = ''; if (deliveryDateInput) deliveryDateInput.value = ''; hideResults(poResults); clearPoSelection(); if (createState) createState.textContent = ''; if (createConfirm) createConfirm.disabled = false; setCreateError(''); };
  const renderPoResults = (rows) => {
    if (!poResults) return; poResults.replaceChildren();
    if (!rows.length) { poResults.innerHTML = '<div class="lookup-empty">No open Operations PO matches this search.</div>'; poResults.hidden = false; return; }
    rows.forEach((row) => { const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'lookup-option ops-booking-line-option'; btn.innerHTML = `<strong>PO ${esc(row.po_number)}</strong><span>${esc(row.open_line_count)} open line${Number(row.open_line_count) === 1 ? '' : 's'}</span>`; btn.addEventListener('click', () => { selectedPo = String(row.po_number); if (poNumber) poNumber.value = selectedPo; if (poSearch) poSearch.value = selectedPo; hideResults(poResults); clearLineSelection(); if (lineSearch) { lineSearch.disabled = false; lineSearch.placeholder = 'Line number · Press Enter to search'; lineSearch.focus(); } if (lineSearchButton) lineSearchButton.disabled = false; setCreateError(''); }); poResults.append(btn); }); poResults.hidden = false;
  };
  let poGeneration=0,lineGeneration=0;
  const runPoSearch = async () => {const own=++poGeneration; setCreateError(''); const q = (poSearch?.value || '').trim(); if (!q) return setCreateError('Enter a PO Number or search term, then press Enter.'); poSearchButton.disabled = true; try { const url = new URL(cfg.poLookupUrl, location.origin); url.searchParams.set('q', q); const data = await api(url); if(own!==poGeneration)return;renderPoResults(data.results || []); } catch (e) { if(own===poGeneration)setCreateError(e.message); } finally { if(own===poGeneration)poSearchButton.disabled = false; } };
  poSearchButton?.addEventListener('click', runPoSearch); poSearch?.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); runPoSearch(); } }); poSearch?.addEventListener('input', () => { poGeneration++;lineGeneration++;poSearchButton.disabled=false;if (poSearch.value.trim() !== selectedPo) clearPoSelection(); hideResults(poResults); });
  const renderLineResults = (rows) => {
    if (!lineResults) return; lineResults.replaceChildren();
    if (!rows.length) { lineResults.innerHTML = '<div class="lookup-empty">No open line for this PO matches the committed search.</div>'; lineResults.hidden = false; return; }
    rows.forEach((row) => { const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'lookup-option ops-booking-line-option'; btn.innerHTML = `<strong>Line ${esc(row.line_number)} · ID ${esc(row.operations_id)}</strong><span>${esc(row.product_name)} · ${esc(row.nupco_code || row.item_code)}</span><small>Available to Book ${fmt(row.remaining)} pcs</small>`; btn.addEventListener('click', () => { selectedLine = row; if (entryId) entryId.value = row.operations_id; if (lineSearch) lineSearch.value = row.line_number; hideResults(lineResults); setValue('opsBookItem', row.product_name || ''); setValue('opsBookArea', row.area || ''); setValue('opsBookType', row.type || ''); setValue('opsBookRemaining', fmt(row.remaining)); setText('opsBookItemMeta', [row.nupco_code, row.item_code].filter(Boolean).join(' · ')); setText('opsBookOpsId', row.operations_id); if (contextMeta) contextMeta.hidden = false; if (qtyInput) { qtyInput.value = ''; qtyInput.max = String(row.remaining || 0); } setText('opsBookConfirmAvailable', fmt(row.remaining)); setText('opsBookConfirmQty', '0'); const preview = document.getElementById('opsBookingConfirmPreview'); if (preview) preview.hidden = false; setCreateError(''); }); lineResults.append(btn); }); lineResults.hidden = false;
  };
  const runLineSearch = async () => {const own=++lineGeneration; setCreateError(''); if (!selectedPo) return setCreateError('Select a PO Number first.'); lineSearchButton.disabled = true; try { const url = new URL(cfg.lineLookupUrl, location.origin); url.searchParams.set('po_number', selectedPo); const q = (lineSearch?.value || '').trim(); if (q) url.searchParams.set('q', q); const data = await api(url); if(own!==lineGeneration)return;renderLineResults(data.results || []); } catch (e) { if(own===lineGeneration)setCreateError(e.message); } finally { if(own===lineGeneration)lineSearchButton.disabled = false; } };
  lineSearchButton?.addEventListener('click', runLineSearch); lineSearch?.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); runLineSearch(); } }); lineSearch?.addEventListener('input', () => { lineGeneration++;lineSearchButton.disabled=false;selectedLine = null; if (entryId) entryId.value = ''; setValue('opsBookItem', ''); setValue('opsBookArea', ''); setValue('opsBookType', ''); setValue('opsBookRemaining', '0'); if (contextMeta) contextMeta.hidden = true; hideResults(lineResults); const preview = document.getElementById('opsBookingConfirmPreview'); if (preview) preview.hidden = true; });
  createButton?.addEventListener('click', () => { resetCreate(); open(createModal); poSearch?.focus(); }); document.querySelectorAll('[data-booking-create-close]').forEach((el) => el.addEventListener('click', () => close(createModal))); qtyInput?.addEventListener('input', () => setText('opsBookConfirmQty', fmt(qtyInput.value)));
  createConfirm?.addEventListener('click', async () => {
    setCreateError(''); if (!selectedPo) return setCreateError('Select a PO Number.'); if (!selectedLine || !entryId?.value) return setCreateError('Select a Line Number belonging to the selected PO.');
    const qty = Number.parseInt(qtyInput?.value || '0', 10); if (!Number.isInteger(qty) || qty <= 0) return setCreateError('Booked Quantity must be a positive whole number.'); if (qty > Number(selectedLine.remaining || 0)) return setCreateError(`Booked Quantity cannot exceed the current Available to Book Quantity of ${fmt(selectedLine.remaining)}.`); if (!(remarksInput?.value || '').trim()) return setCreateError('Remarks is required.');
    createConfirm.disabled = true; if (createState) createState.textContent = 'Creating booking…';
    try { const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(createModal); const data = await api(cfg.createUrl, {method:'POST',headers:{'Content-Type':'application/json'},body:bookingBody({operations_entry_id:Number(entryId.value),booked_qty:qty,delivery_date:deliveryDateInput?.value || null,remarks:remarksInput.value.trim()})}); window.ApexWorkspaceStorage.session.setItem('erpOpsBookingSuccess', data.message || 'Booking created successfully.'); acknowledge?.(); if (!window.ApexWorkspaceSwitch?.hasUnsavedChanges()) window.location.reload(); else window.erpPhase4?.toast?.(data.message || "Booking saved."); }
    catch (e) { setCreateError(e.message); if (createState) createState.textContent = ''; createConfirm.disabled = false; }
  });

  // Status popup.
  const detailModal = document.getElementById('opsBookingDetailModal');
  const detailLoading = document.getElementById('opsBookingDetailLoading'); const detailContent = document.getElementById('opsBookingDetailContent'); const detailError = document.getElementById('opsBookingDetailError');
  const orderGrid = document.getElementById('opsBookingOrderGrid'); const quantityCards = document.getElementById('opsBookingQuantityCards'); const infoGrid = document.getElementById('opsBookingInfoGrid'); const reservationBox = document.getElementById('opsBookingReservation'); const history = document.getElementById('opsBookingHistory');
  const detailRef = document.getElementById('opsBookingDetailRef'); const statusBadge = document.getElementById('opsBookingDetailStatusBadge'); const detailQty = document.getElementById('opsBookingDetailQty'); const detailDeliveryDate = document.getElementById('opsBookingDetailDeliveryDate'); const detailRemarks = document.getElementById('opsBookingDetailRemarks');
  const editControls = document.getElementById('opsBookingEditControls'); const editModeBar = document.getElementById('opsBookingEditModeBar'); const enableEdit = document.getElementById('opsBookingEnableEdit'); const editBadge = document.getElementById('opsBookingEditBadge'); const editModeLabel = document.getElementById('opsBookingEditModeLabel'); const editReasonWrap = document.getElementById('opsBookingEditReasonWrap'); const editReason = document.getElementById('opsBookingEditReason'); const editActions = document.getElementById('opsBookingEditActions'); const cancelEdit = document.getElementById('opsBookingCancelEdit'); const saveEdit = document.getElementById('opsBookingSaveEdit'); const editError = document.getElementById('opsBookingEditError');
  const workflowActions = document.getElementById('opsBookingWorkflowActions'); const detailCancel = document.getElementById('opsBookingDetailCancel'); const detailDeliver = document.getElementById('opsBookingDetailDeliver');
  const allocateButton = document.getElementById('opsBookingAllocateButton'); const viewAllocationButton = document.getElementById('opsBookingViewAllocationButton');
  const reallocationGroupsBox = document.getElementById('opsBookingReallocationGroups');
  let activeBooking = null; let activeCanEdit = false;
  const detailPair = (label, value) => `<div><span>${esc(label)}</span><strong>${esc(value || '—')}</strong></div>`;
  const allocationLinesHtml = (allocation) => (allocation?.lines || []).map((line) => `<div class="ops-allocation-history-line"><span><strong>${esc(line.item_name || activeBooking?.product_name || 'Product')}</strong><small>Batch: ${esc(line.batch || '—')} · Location: ${esc(stockLocationLabel(line))}</small><small>MFG: ${esc(line.mfg_date || '—')} · EXP: ${esc(line.exp_date || '—')}</small></span><b>${fmt(line.allocated_qty)} pcs</b></div>`).join('');
  const allocationGroupsHtml = (booking) => (booking?.allocations || (booking?.allocation ? [booking.allocation] : [])).map((allocation) => `<section class="ops-allocation-group-history"><div class="ops-booking-detail-grid">${detailPair('Allocation Ref',allocation.allocation_ref)}${detailPair('Physical Item',allocation.item_name || '—')}${detailPair('Batch Assigned Quantity',fmt(allocation.allocated_qty))}${detailPair('Allocation Status',allocation.status_label)}</div><div class="ops-allocation-history-list">${allocationLinesHtml(allocation)}</div></section>`).join('');
  const setEditMode = (enabled) => {
    if (!activeBooking) return;
    const allowed = Boolean(enabled && activeCanEdit && activeBooking.status === 'AWAITING_DELIVERY');
    const allocationActive = (activeBooking.allocations || (activeBooking.allocation ? [activeBooking.allocation] : [])).some((row) => row?.status === 'ACTIVE');
    detailQty.readOnly = !allowed || allocationActive || activeBooking.collective_fulfillment; detailDeliveryDate.readOnly = !allowed; detailRemarks.readOnly = !allowed;
    if (enableEdit) enableEdit.checked = allowed; if (editBadge) editBadge.hidden = !allowed; if (editModeLabel) editModeLabel.textContent = allowed ? 'Edit mode' : 'Read-only details';
    if (editControls) editControls.hidden = !activeCanEdit; editReasonWrap.hidden = !allowed; editActions.hidden = !allowed;
    if (!allowed) { detailQty.value = activeBooking.booked_qty || 0; detailDeliveryDate.value = activeBooking.delivery_date || ''; detailRemarks.value = activeBooking.remarks || ''; if (editReason) editReason.value = ''; }
    if (editError) { editError.hidden = true; editError.textContent = ''; }
  };
  const renderDetail = (data) => {
    const b = data.booking; activeBooking = b; activeCanEdit = Boolean(data.can_edit && b.status === 'AWAITING_DELIVERY');
    detailRef.textContent = b.booking_ref || '—';
    statusBadge.className = 'status-badge ops-booking-status-badge';
    window.ApexDeliveryStatus0208?.apply(statusBadge, b, b.status_label || 'Status unavailable');
    const identityRows = [['Booking Ref',b.booking_ref],['Operations ID',b.operations_id],['PO Number',b.po_number],['Line Number',b.line_number],['Delivery Type',b.delivery_type || 'Normal'],['Ordered Item',b.product_name],['NUPCO Code',b.nupco_code],['Item Code',b.item_code]]; if(b.source_request_ref) identityRows.push(['Source Request',b.source_request_ref]);
    if (b.celiac_note_reference) identityRows.push(['Internal PO Number',b.celiac_internal_po], ['Delivery Note Number',b.celiac_note_reference]);
    if (b.fulfillment_mode === 'REPLACEMENT') identityRows.push(['Replacement Item(s)',b.actual_delivery_items_summary || b.replacement_item_name || 'Multiple Replacement Items'],['Actual Delivery Quantity',fmt(b.actual_fulfillment_qty ?? b.booked_qty)]);
    if (b.collective_fulfillment) identityRows.push(['Collective proposal',b.fulfillment_owner_booking_id ? 'Physical stock is carried by the linked group owner; not allocated twice.' : 'Deliver or cancel the original lines together.']);
    identityRows.push(['Area',b.area],['Type',b.type]);
    orderGrid.innerHTML = identityRows.map(([k,v]) => detailPair(k,v)).join('');
    quantityCards.innerHTML = [
      ['Order Quantity',fmt(b.original_quantity)],
      ['This Booking Quantity',fmt(b.this_booking_qty ?? b.booked_qty)],
      ['Line Booked Quantity',fmt(b.line_booked_qty ?? b.booked_qty)],
      ['Line Delivered Quantity',fmt(b.line_delivered_qty ?? b.delivered_qty)],
      ['Available to Book',fmt(b.line_remaining_qty ?? b.remaining_quantity)],
      ['Batch Assigned Quantity',fmt(b.allocated_qty || 0)],
    ].map(([k,v]) => `<article><span>${esc(k)}</span><strong>${esc(v)}</strong></article>`).join('');
    detailQty.value = b.booked_qty || 0; detailDeliveryDate.value = b.delivery_date || ''; detailRemarks.value = b.remarks || '';
    infoGrid.innerHTML = [['Delivery Date',b.delivery_date_display || '-'],['Created By',b.created_by],['Created Date',b.created_date],['Current Status',b.status_label]].map(([k,v]) => detailPair(k,v)).join('');
    const allocationGroups = b.allocations || (b.allocation ? [b.allocation] : []);
    if (allocationGroups.length) reservationBox.innerHTML = allocationGroupsHtml(b);
    else if(b.fulfillment_owner_booking_id) reservationBox.innerHTML = '<div class="ops-booking-no-reservation"><strong>Collective stock allocation</strong><span>Stock belongs to the linked group owner. This line records original requirement coverage only.</span></div>';
    else reservationBox.innerHTML = '<div class="ops-booking-no-reservation"><strong>Not Allocated</strong><span>No Batch Allocation is linked to this booking.</span></div>';
    allocateButton && (allocateButton.hidden = !(activeCanEdit && b.can_allocate)); viewAllocationButton && (viewAllocationButton.hidden = !allocationGroups.length);
    if (reallocationGroupsBox) {
      reallocationGroupsBox.replaceChildren();
      const groups = activeCanEdit && Array.isArray(b.reallocation_groups) ? b.reallocation_groups : [];
      reallocationGroupsBox.hidden = !groups.length;
      for (const group of groups) {
        const url = new URL(group.url || '', location.href);
        if (url.origin !== location.origin || !group.url) continue;
        const link = document.createElement('a'); link.className = 'btn btn-secondary'; link.href = url.href;
        link.textContent = `Reselect stock · ${[group.item_name, group.item_code].filter(Boolean).join(' - ')} · ${fmt(group.quantity)} pcs`;
        reallocationGroupsBox.append(link);
      }
    }
    const returnRows=(b.returns||[]).map((row)=>`<div class="ops-booking-return-row"><span class="mono">${esc(row.return_ref||'—')}</span><strong>${fmt(row.returned_qty)} pcs</strong><small>${esc(row.return_date||'')}</small></div>`).join('');
    const transferReturn = b.transfer_ref ? `<div class="ops-booking-transfer-return"><div class="ops-booking-transfer-return-head"><strong>TRANSFER / RETURN</strong><span>${esc(b.return_status || b.status_label || '')}</span></div><div class="ops-booking-return-metrics">${detailPair('Transfer Out',b.transfer_ref)}${detailPair('Transferred',`${fmt(b.transferred_qty)} pcs`)}${detailPair('Returned',`${fmt(b.returned_qty)} pcs`)}${detailPair('Net',`${fmt(b.net_delivered_qty)} pcs`)}</div>${returnRows?`<div class="ops-booking-return-list">${returnRows}</div>`:''}</div>` : '';
    history.innerHTML = `<div><span>Cancellation</span><strong>${esc(b.cancellation_reason || '—')}</strong><small>${esc(b.cancelled_by || '')}${b.cancelled_date ? ` · ${esc(b.cancelled_date)}` : ''}</small></div><div><span>Delivery / Transfer Out</span><strong>${b.transfer_ref ? `<span class="mono">${esc(b.transfer_ref)}</span>` : '—'}</strong><small>${esc(b.delivered_by || '')}${b.delivered_date ? ` · ${esc(b.delivered_date)}` : ''}</small></div>${transferReturn}`;
    if (b.return_information_html) history.insertAdjacentHTML('beforeend', b.return_information_html);
    if (editModeBar) editModeBar.hidden = !activeCanEdit; setEditMode(false); workflowActions.hidden = !(activeCanEdit && b.status === 'AWAITING_DELIVERY');
    detailDeliver.href = templateUrl(cfg.deliveryTemplate, b.delivery_action_id || b.id); detailCancel.dataset.bookingId = String(b.id); detailCancel.dataset.bookingRef = b.booking_ref || '';
    detailDeliver.hidden = !b.can_deliver;
    detailLoading.hidden = true; detailContent.hidden = false;
  };
  const showDetail = async (url) => { if (!url) return; if (editModeBar) editModeBar.hidden = true; if (enableEdit) enableEdit.checked = false; if (editBadge) editBadge.hidden = true; open(detailModal); if (detailLoading) detailLoading.hidden = false; if (detailContent) detailContent.hidden = true; if (detailError) detailError.hidden = true; try { renderDetail(await api(url)); } catch (e) { detailLoading.hidden = true; detailError.textContent = e.message; detailError.hidden = false; } };
  document.addEventListener('click', (event) => {
    const action = event.target.closest('[data-schedule-booking-details]');
    if (!action) return;
    event.preventDefault(); showDetail(action.dataset.scheduleBookingDetails);
  });
  document.addEventListener('click',event=>{const row=event.target.closest('.ops-booking-row');if(row&&!event.target.closest('[data-no-row-open],button,a,input,select,textarea'))showDetail(row.dataset.bookingDetailsUrl);});
  document.addEventListener('keydown',event=>{const row=event.target.closest('.ops-booking-row');if(row&&event.target===row&&['Enter',' '].includes(event.key)){event.preventDefault();showDetail(row.dataset.bookingDetailsUrl);}});
  document.querySelectorAll('[data-booking-detail-close]').forEach((el) => el.addEventListener('click', () => close(detailModal))); enableEdit?.addEventListener('change', () => setEditMode(enableEdit.checked)); cancelEdit?.addEventListener('click', () => setEditMode(false));
  saveEdit?.addEventListener('click', async () => {
    if (!activeBooking) return; const qty = Number.parseInt(detailQty?.value || '0', 10); const remarks = (detailRemarks?.value || '').trim(); const reason = (editReason?.value || '').trim();
    if (!Number.isInteger(qty) || qty <= 0) { editError.textContent = 'Booked Quantity must be a positive whole number.'; editError.hidden = false; return; } if (!remarks) { editError.textContent = 'ASN / Remarks is required.'; editError.hidden = false; return; } if (!reason) { editError.textContent = 'Edit Reason is required.'; editError.hidden = false; return; }
    saveEdit.disabled = true; try { const data = await api(templateUrl(cfg.updateTemplate, activeBooking.id), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({booked_qty:qty,delivery_date:detailDeliveryDate?.value || null,remarks,edit_reason:reason})}); renderDetail({booking:data.booking,can_edit:true}); document.dispatchEvent(new CustomEvent('apex:booking-updated',{detail:{id:String(data.booking.id)}})); window.erpPhase4?.toast?.(data.message || 'Booking updated successfully.'); } catch (e) { editError.textContent = e.message; editError.hidden = false; } finally { saveEdit.disabled = false; }
  });

  // Batch Allocation modal. The browser selects sources; server locks and revalidates
  // all stock before one atomic allocation commit.
  const allocationModal = document.getElementById('opsBookingAllocationModal'); const allocationError = document.getElementById('opsBookingAllocationError'); const allocationBatchList = document.getElementById('opsAllocationBatchList'); const allocationSelectionList = document.getElementById('opsAllocationSelectionList'); const allocationConfirm = document.getElementById('opsBookingAllocationConfirm'); const allocationState = document.getElementById('opsBookingAllocationState'); const allocationTitle = document.getElementById('opsBookingAllocationTitle');
  let allocationSources = new Map(); let allocationReadOnly = false;
  const setAllocationError = (message) => { if (!allocationError) return; allocationError.textContent = message || ''; allocationError.hidden = !message; };
  const allocationTotal = () => [...allocationSources.values()].reduce((sum, row) => sum + Number(row.quantity || 0), 0);
  const syncAllocationCounter = () => {
    const total = allocationReadOnly ? Number(activeBooking?.allocated_qty || 0) : allocationTotal(); const target = Number(activeBooking?.physical_pending_qty ?? activeBooking?.physical_delivery_qty ?? activeBooking?.actual_fulfillment_qty ?? activeBooking?.booked_qty ?? 0); const remaining = Math.max(0, target - total);
    setText('opsAllocationBookedQty', fmt(target)); setText('opsAllocationSelectedQty', fmt(total)); setText('opsAllocationRemainingQty', fmt(remaining));
    if (allocationConfirm) allocationConfirm.disabled = allocationReadOnly || total !== target;
  };
  const renderAllocationSelection = () => {
    if (!allocationSelectionList) return;
    if (allocationReadOnly) { allocationSelectionList.innerHTML = allocationGroupsHtml(activeBooking) || '<div class="empty-state"><span>No allocation lines.</span></div>'; syncAllocationCounter(); return; }
    const rows = [...allocationSources.values()];
    if (!rows.length) { allocationSelectionList.innerHTML = '<div class="empty-state"><strong>No stock selected</strong><span>Choose one or more batches, then enter quantity against the required location(s).</span></div>'; syncAllocationCounter(); return; }
    allocationSelectionList.innerHTML = rows.map((row) => `<div class="ops-allocation-source" data-allocation-source="${row.allocation_id}"><div><strong>${esc(row.item_name || activeBooking?.product_name || 'Product')}</strong><small>Batch: ${esc(row.batch || '—')} · Location: ${esc(stockLocationLabel(row))} · EXP: ${esc(row.exp_date || '—')} · Available ${fmt(row.available_qty)}</small></div><label><span>Quantity</span><input type="number" min="0" max="${Number(row.available_qty)}" step="1" value="${Number(row.quantity || 0)}" data-allocation-qty="${row.allocation_id}"></label><button class="btn btn-ghost btn-small" type="button" data-allocation-remove="${row.allocation_id}">Remove</button></div>`).join('');
    allocationSelectionList.querySelectorAll('[data-allocation-qty]').forEach((input) => input.addEventListener('input', () => { const id = Number(input.dataset.allocationQty); const source = allocationSources.get(id); if (!source) return; let qty = Number.parseInt(input.value || '0', 10); if (!Number.isInteger(qty) || qty < 0) qty = 0; qty = Math.min(qty, Number(source.available_qty || 0)); source.quantity = qty; if (String(qty) !== input.value && input.value !== '') input.value = String(qty); const total = allocationTotal(); setAllocationError(total > Number(activeBooking.physical_pending_qty ?? activeBooking.physical_delivery_qty ?? activeBooking.actual_fulfillment_qty ?? activeBooking.booked_qty) ? 'Batch Assigned Quantity cannot exceed Actual Delivery Quantity.' : ''); syncAllocationCounter(); }));
    allocationSelectionList.querySelectorAll('[data-allocation-remove]').forEach((button) => button.addEventListener('click', () => { allocationSources.delete(Number(button.dataset.allocationRemove)); renderAllocationSelection(); })); syncAllocationCounter();
  };
  const renderBatchChoices = (rows) => {
    if (!allocationBatchList) return;
    if (!rows.length) { allocationBatchList.innerHTML = '<div class="empty-state"><strong>No Available stock</strong><span>This Item currently has no transferable unallocated stock.</span></div>'; return; }
    allocationBatchList.innerHTML = rows.map((row) => `<button class="ops-allocation-batch-card" type="button" data-allocation-source-id="${row.allocation_id}"><span><strong>${esc(row.item_name || activeBooking?.product_name || 'Product')}</strong><small>Batch: ${esc(row.batch || '—')} · EXP: ${esc(row.exp_date || '—')}</small><small>Location: ${esc(stockLocationLabel(row))}${row.inventory_ref ? ` · ${esc(row.inventory_ref)}` : ''}</small></span><b>${fmt(row.available_qty)} available</b></button>`).join('');
    allocationBatchList.querySelectorAll('[data-allocation-source-id]').forEach((button) => button.addEventListener('click', () => {
      const row = rows.find((item) => Number(item.allocation_id) === Number(button.dataset.allocationSourceId));
      if (!row) return;
      const key = Number(row.allocation_id);
      if (!allocationSources.has(key)) allocationSources.set(key, {...row, quantity:0});
      renderAllocationSelection();
    }));
  };
  const openNewAllocation = () => {
    if (!activeBooking?.can_allocate) return;
    const target = templateUrl(cfg.allocatePageTemplate, activeBooking.id);
    if (!target) return;
    location.assign(target);
  };
  const openAllocationHistory = () => { const allocationGroups = activeBooking?.allocations || (activeBooking?.allocation ? [activeBooking.allocation] : []); if (!allocationGroups.length) return; allocationReadOnly = true; allocationSources = new Map(); setAllocationError(''); allocationTitle.textContent = allocationGroups.length > 1 ? `${allocationGroups.length} Physical Allocation Groups` : `${allocationGroups[0].status_label} · ${allocationGroups[0].allocation_ref}`; allocationConfirm.hidden = true; allocationBatchList.hidden = true; renderAllocationSelection(); open(allocationModal); };
  allocateButton?.addEventListener('click', openNewAllocation); viewAllocationButton?.addEventListener('click', openAllocationHistory); document.querySelectorAll('[data-booking-allocation-close]').forEach((el) => el.addEventListener('click', () => close(allocationModal)));
  allocationConfirm?.addEventListener('click', async () => {
    if (!activeBooking || allocationReadOnly) return; setAllocationError(''); const lines = [...allocationSources.values()].filter((row) => Number(row.quantity || 0) > 0).map((row) => ({allocation_id:Number(row.allocation_id),quantity:Number(row.quantity)})); const total = lines.reduce((sum, row) => sum + row.quantity, 0);
    if (total !== Number(activeBooking.physical_pending_qty ?? activeBooking.physical_delivery_qty ?? activeBooking.actual_fulfillment_qty ?? activeBooking.booked_qty)) return setAllocationError(`Final Batch Assigned Quantity must exactly equal Actual Delivery Quantity (${fmt(activeBooking.physical_pending_qty ?? activeBooking.physical_delivery_qty ?? activeBooking.actual_fulfillment_qty ?? activeBooking.booked_qty)}).`);
    allocationConfirm.disabled = true; if (allocationState) allocationState.textContent = 'Confirming allocation…';
    try { const data = await api(templateUrl(cfg.allocateTemplate, activeBooking.id), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({lines})}); close(allocationModal); renderDetail({booking:data.booking,can_edit:true}); window.erpPhase4?.toast?.(data.message || 'Batch allocated successfully.'); }
    catch (e) { setAllocationError(e.message); allocationConfirm.disabled = false; if (allocationState) allocationState.textContent = ''; }
  });

  // Cancellation.
  const cancelModal = document.getElementById('opsBookingCancelModal'); let cancelId = null; const cancelError = document.getElementById('opsBookingCancelError'); const cancelReason = document.getElementById('opsBookingCancelReason'); const cancelConfirm = document.getElementById('opsBookingCancelConfirm');
  detailCancel?.addEventListener('click', () => { if (!activeBooking) return; cancelId = activeBooking.id; setText('opsBookingCancelRef', activeBooking.booking_ref || '—'); cancelReason.value = ''; cancelError.hidden = true; cancelConfirm.disabled = false; open(cancelModal); }); document.querySelectorAll('[data-booking-cancel-close]').forEach((el) => el.addEventListener('click', () => close(cancelModal)));
  cancelConfirm?.addEventListener('click', async () => { const reason = (cancelReason?.value || '').trim(); if (!reason) { cancelError.textContent = 'Cancellation Reason is required.'; cancelError.hidden = false; return; } cancelConfirm.disabled = true; try { const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(cancelModal); const data = await api(templateUrl(cfg.cancelTemplate, cancelId), {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reason})}); window.ApexWorkspaceStorage.session.setItem('erpOpsBookingSuccess', data.message || 'Booking cancelled. Quantity and allocation were released.'); acknowledge?.(); if (!window.ApexWorkspaceSwitch?.hasUnsavedChanges()) window.location.reload(); else window.erpPhase4?.toast?.(data.message || "Booking saved."); } catch (e) { cancelError.textContent = e.message; cancelError.hidden = false; cancelConfirm.disabled = false; } });

  const openBookingId = new URL(location.href).searchParams.get('open_booking'); if (openBookingId && !document.getElementById('deliverySchedule')) { const row = document.querySelector(`.ops-booking-row[data-booking-details-url*="/${CSS.escape(openBookingId)}"]`); if (row) setTimeout(() => showDetail(row.dataset.bookingDetailsUrl), 60); }

  // Excel upload validate -> confirm.
  const uploadModal = document.getElementById('opsBookingUploadModal'); const uploadBtn = document.getElementById('opsBookingUploadButton'); const file = document.getElementById('opsBookingUploadFile'); const validate = document.getElementById('opsBookingValidateUpload'); const confirm = document.getElementById('opsBookingConfirmUpload'); const status = document.getElementById('opsBookingUploadStatus'); const summary = document.getElementById('opsBookingUploadSummary'); const errorBox = document.getElementById('opsBookingUploadErrorBox'); const errorRows = document.getElementById('opsBookingUploadErrorRows');
  const resetUpload = () => { if (file) file.value = ''; setText('opsBookingUploadFileName', 'No file selected'); if (summary) summary.hidden = true; if (status) status.hidden = true; if (errorBox) errorBox.hidden = true; if (confirm) confirm.hidden = true; };
  uploadBtn?.addEventListener('click', () => { resetUpload(); open(uploadModal); }); document.querySelectorAll('[data-booking-upload-close]').forEach((el) => el.addEventListener('click', () => close(uploadModal))); file?.addEventListener('change', () => { setText('opsBookingUploadFileName', file.files?.[0]?.name || 'No file selected'); summary.hidden = true; status.hidden = true; errorBox.hidden = true; confirm.hidden = true; });
  const uploadRequest = async (url) => { if (!file?.files?.[0]) throw new Error('Choose an .xlsx file first.'); const body = new FormData(); body.append('file', file.files[0]); return api(url, {method:'POST',body}); };
  const showValidation = (data) => { summary.hidden = false; setText('opsBookingUploadRows', data.rows_found || 0); setText('opsBookingUploadValid', data.valid_rows || 0); setText('opsBookingUploadErrors', data.error_count || 0); status.textContent = data.message || ''; status.hidden = false; status.classList.toggle('is-valid', !!data.valid); status.classList.toggle('is-invalid', !data.valid); errorRows.innerHTML = ''; (data.errors || []).forEach((row) => { errorRows.insertAdjacentHTML('beforeend', `<tr><td>${esc(row.row)}</td><td>${esc(row.column)}</td><td>${esc(row.value)}</td><td>${esc(row.reason)}</td></tr>`); }); errorBox.hidden = !(data.errors || []).length; confirm.hidden = !data.valid; };
  validate?.addEventListener('click', async () => { validate.disabled = true; try { showValidation(await uploadRequest(cfg.validateUploadUrl)); } catch (e) { status.textContent = e.message; status.hidden = false; status.classList.add('is-invalid'); confirm.hidden = true; } finally { validate.disabled = false; } });
  confirm?.addEventListener('click', async () => { confirm.disabled = true; try { const acknowledge=window.ApexWorkspaceSwitch?.captureSave?.(uploadModal); const data = await uploadRequest(cfg.importUploadUrl); window.ApexWorkspaceStorage.session.setItem('erpOpsBookingSuccess', data.message || 'Bookings imported successfully.'); acknowledge?.(); if (!window.ApexWorkspaceSwitch?.hasUnsavedChanges()) window.location.reload(); else window.erpPhase4?.toast?.(data.message || "Booking saved."); } catch (e) { status.textContent = e.message; status.hidden = false; status.classList.add('is-invalid'); confirm.disabled = false; } });
})();
