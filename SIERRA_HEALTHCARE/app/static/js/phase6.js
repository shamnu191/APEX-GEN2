(() => {
  'use strict';

  const intValue = (value) => Number.parseInt(String(value ?? '').replace(/,/g, ''), 10) || 0;
  const formatQty = (value) => intValue(value).toLocaleString();
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const setText = (id, value) => { const el = document.getElementById(id); if (el) el.textContent = value ?? '—'; };
  const locationDisplay = (row) => {
    if (!row) return '—';
    const explicit = String(row.location || row.location_label || row.label || '').trim();
    if (explicit) return explicit;
    const code = String(row.warehouse_code || row.main_location || '').trim();
    const rack = String(row.rack || '').trim();
    const level = String(row.level || '').trim();
    return [code, rack, level].filter(Boolean).join(' - ') || '—';
  };
  const quantityCounter = window.erpQuantityCounter;

  const syncModalBodyState = () => {
    document.body.classList.toggle('modal-open', Boolean(document.querySelector('.erp-modal.open')));
  };
  const closeModal = (modal) => {
    if (!modal) return;
    modal.classList.remove('open');
    modal.setAttribute('aria-hidden', 'true');
    syncModalBodyState();
  };
  const openModal = (modal) => {
    if (!modal) return;
    modal.classList.add('open');
    modal.setAttribute('aria-hidden', 'false');
    syncModalBodyState();
  };
  const responsePayload = async (response) => {
    const raw = await response.text();
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try { return raw ? JSON.parse(raw) : {}; } catch (_) { return { message: 'The server returned invalid JSON.' }; }
    }
    if (!raw.trim()) return {};
    if (contentType.includes('text/html')) {
      try {
        const doc = new DOMParser().parseFromString(raw, 'text/html');
        const candidate = doc.querySelector('[role="alert"], .alert, .modal-error, .flash-message, main h1, body h1, title');
        const text = candidate?.textContent?.replace(/\s+/g, ' ').trim();
        return { ok: false, message: text || `Transfer Out request failed (HTTP ${response.status}).` };
      } catch (_) {
        return { ok: false, message: `Transfer Out request failed (HTTP ${response.status}).` };
      }
    }
    return { ok: false, message: raw.replace(/\s+/g, ' ').trim().slice(0, 400) };
  };
  const endpointFor = (template, id) => template.replace('/0/', `/${encodeURIComponent(id)}/`);

  function initTransferForm() {
    const form = document.getElementById('transferOutForm');
    if (!form || form.dataset.transferWizardBound === 'true') return;
    form.dataset.transferWizardBound = 'true';

    const itemLookupUrl = form.dataset.itemLookupUrl;
    const supplierLookupUrl = form.dataset.supplierLookupUrl;
    const originalPoLookupUrl = form.dataset.originalPoLookupUrl;
    const batchLookupUrl = form.dataset.batchLookupUrl;
    const batchLocationsUrl = form.dataset.batchLocationsUrl;
    const bookingDeliveryQty = Number(form.dataset.bookingDeliveryQty || 0);
    const bookingDeliveryMode = bookingDeliveryQty > 0;
    const bookingPreallocated = bookingDeliveryMode && form.dataset.bookingPreallocated === 'true';
    const bookingItemId = Number(form.dataset.bookingItemId || 0);
    const itemSearch = document.getElementById('transferItemSearch');
    const itemSearchButton = document.getElementById('transferItemSearchButton');
    const supplierFilter = document.getElementById('transferSupplierFilter');
    const supplierResults = document.getElementById('transferSupplierResults');
    const itemTypeFilter = document.getElementById('transferItemTypeFilter');
    const clearFilters = document.getElementById('transferClearFilters');
    const itemPrev = document.getElementById('transferItemPrev');
    const itemNext = document.getElementById('transferItemNext');
    const itemPageLabel = document.getElementById('transferItemPageLabel');
    const itemPager = document.getElementById('transferItemPager');
    const itemResults = document.getElementById('transferItemResults');
    const itemStatus = document.getElementById('transferItemSearchStatus');
    const selectedItemBox = document.getElementById('transferSelectedItem');
    const batchResults = document.getElementById('transferBatchResults');
    const selectedBatchCount = document.getElementById('transferSelectedBatchCount');
    const locationResults = document.getElementById('transferLocationResults');
    const stockMessage = document.getElementById('transferStockMessage');
    const formMessage = document.getElementById('transferFormMessage');
    const step2CartBox = document.getElementById('transferStep2Cart');
    const step2Selected = document.getElementById('transferStep2Selected');
    const step2SelectedMeta = document.getElementById('transferStep2SelectedMeta');
    const serialized = document.getElementById('transferSerializedLines');
    const prepare = document.getElementById('prepareTransferConfirmation');
    const initialNode = document.getElementById('transferInitialLines');
    const selectorCancel = document.getElementById('transferSelectorCancel');
    const detailsContinue = document.getElementById('transferDetailsContinue');
    const detailsMessage = document.getElementById('transferDetailsMessage');
    const itemsBack = document.getElementById('transferItemsBack');
    const addAnother = document.getElementById('transferAddAnother');
    const continueReview = document.getElementById('transferContinueReview');
    const addSelectedButton = document.getElementById('transferAddSelection');
    const reviewBack = document.getElementById('transferReviewBack');
    const continueConfirmation = document.getElementById('transferContinueConfirmation');
    const confirmBack = document.getElementById('transferConfirmBack');
    const finalReview = document.getElementById('transferFinalReview');
    const reviewItemList = document.getElementById('transferReviewItemList');
    const reviewDetail = document.getElementById('transferReviewDetail');
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
    const replacementOriginalStep = document.getElementById('transferReplacementOriginalStep');
    const originalSearch = document.getElementById('transferOriginalSearch');
    const originalSupplierFilter = document.getElementById('transferOriginalSupplierFilter');
    const originalSupplierResults = document.getElementById('transferOriginalSupplierResults');
    const originalItemTypeFilter = document.getElementById('transferOriginalItemTypeFilter');
    const originalClearFilters = document.getElementById('transferOriginalClearFilters');
    const originalResults = document.getElementById('transferOriginalResults');
    const originalStatus = document.getElementById('transferOriginalSearchStatus');
    const originalPrev = document.getElementById('transferOriginalPrev');
    const originalNext = document.getElementById('transferOriginalNext');
    const originalPageLabel = document.getElementById('transferOriginalPageLabel');
    const originalPager = document.getElementById('transferOriginalPager');
    const originalSelected = document.getElementById('transferOriginalSelected');
    const originalMessage = document.getElementById('transferOriginalMessage');
    const originalContinue = document.getElementById('transferOriginalContinue');
    const originalBack = document.getElementById('transferOriginalBack');
    const originalPayload = document.getElementById('transferReplacementOriginalPayload');
    const initialOriginalNode = document.getElementById('transferInitialReplacementOriginals');
    const replacementRadios = Array.from(form.querySelectorAll('[name="replacement_mode"]'));
    const destinationTypeField = form.querySelector('[name="destination_type"]');
    const destinationNameField = form.querySelector('[name="destination_name"]');
    const destinationNameWrap = document.getElementById('transferDestinationNameField');
    const replacementChoice = document.getElementById('transferReplacementChoice');
    const SPECIAL_DESTINATION = 'Expired or Damaged';

    let selectedItem = null;
    let batchOptions = new Map();
    let selectedBatchIds = new Set();
    let locationRowsByBatch = new Map();
    let tempSourceQtyByBatch = new Map();
    let sourceByAllocation = new Map();
    let editingItemId = null;
    let supplierController = null;
    let selectedSupplierName = '';
    let selectedSupplierId = 0;
    let itemPage = 1;
    let itemController = null;
    let locationController = null;
    let locationScroll = 0;
    locationResults?.addEventListener('focusin', ({target}) => {
      const group = target.closest('[data-batch-location-group]');
      if (!group) return;
      const field = target.getBoundingClientRect();
      const panel = locationResults.getBoundingClientRect();
      const offset = target.matches('[data-location-qty]') ? group.querySelector('.transfer-location-header').offsetHeight : 0;
      const top = panel.top + offset + 4;
      if (field.top < top) locationResults.scrollTop -= top - field.top;
      else if (field.bottom > panel.bottom - 8) locationResults.scrollTop += field.bottom - panel.bottom + 8;
    });
    let lastItemResults = [];
    let submitting = false;
    let validatingDetails = false;
    let detailsValidationShown = false;
    let validatedHeaderSignature = '';
    let currentWorkflowStep = 1;
    let selectedReviewItemId = null;
    let returnToReviewAfterEdit = false;
    let originalController = null;
    let originalSupplierController = null;
    let selectedOriginalSupplierName = '';
    let selectedOriginalSupplierId = 0;
    let originalPage = 1;
    let lastOriginalResults = [];
    const replacementOriginals = new Map(); // Item ID -> reference-only original selection
    const cart = new Map(); // inventory receipt / Batch ID -> exact source selection group

    const message = (text = '', isError = false) => {
      if (!stockMessage) return;
      stockMessage.textContent = text;
      stockMessage.hidden = !text;
      stockMessage.classList.toggle('error', Boolean(isError && text));
    };
    const pageMessage = (text = '', isError = false) => {
      if (!formMessage) return;
      formMessage.textContent = text;
      formMessage.hidden = !text;
      formMessage.classList.toggle('error', Boolean(isError && text));
    };

    const workflowSections = Array.from(form.querySelectorAll('[data-workflow-step]'));
    const workflowIndicators = Array.from(form.querySelectorAll('[data-workflow-indicator]'));
    const businessDateLabel = (value) => {
      if (!value) return '—';
      const date = new Date(`${value}T00:00:00`);
      return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' }).replace(',', '');
    };

    const batchLabel = row => (row.flavour ? [row.batch, row.flavour, row.physical_code || row.item_code].join(" · ") : row.batch);
    const groupsByItem = () => {
      const grouped = new Map();
      Array.from(cart.values()).forEach((group) => {
        const key = String(group.item_id);
        if (!grouped.has(key)) grouped.set(key, {
          item_id: group.item_id,
          item_code: group.item_code,
          nupco_code: group.nupco_code,
          item_name: group.item_name,
          batches: [],
        });
        grouped.get(key).batches.push(group);
      });
      grouped.forEach((item) => item.batches.sort((a, b) => String(a.exp_date || '').localeCompare(String(b.exp_date || '')) || String(a.batch || '').localeCompare(String(b.batch || ''))));
      return grouped;
    };

    const totals = () => {
      const groups = Array.from(cart.values());
      return {
        items: new Set(groups.map((group) => String(group.item_id))).size,
        batches: groups.length,
        locations: groups.reduce((sum, group) => sum + (group.sources || []).length, 0),
        total: groups.reduce((sum, group) => sum + intValue(group.quantity), 0),
      };
    };

    // The server supplies validated committed sources. Starting at Transfer
    // Details is a navigation choice, independent of their complete quantity.
    const approvedAllocationComplete = () => cart.size > 0 && totals().total === bookingDeliveryQty;

    const bookingDraftSelectedQty = () => {
      if (!bookingDeliveryMode) return totals().total;
      if (!selectedItem) return totals().total;
      const activeItemId = String(selectedItem.item_id || '');
      const otherDraftQty = Array.from(cart.values())
        .filter((group) => String(group.item_id) !== activeItemId)
        .reduce((sum, group) => sum + intValue(group.quantity), 0);
      let activeQty = 0;
      if (locationResults) {
        locationResults.querySelectorAll('[data-location-qty]').forEach((input) => { activeQty += intValue(input.value); });
      }
      return otherDraftQty + activeQty;
    };

    const syncBookingDeliveryCounter = () => {
      if (!bookingDeliveryMode) return;
      const selected = bookingDraftSelectedQty();
      const remaining = bookingDeliveryQty - selected;
      setText('bookingDeliveryBookedQty', formatQty(bookingDeliveryQty));
      setText('bookingDeliverySelectedQty', formatQty(selected));
      setText('bookingDeliveryRemainingQty', formatQty(Math.max(0, remaining)));
      const counter = document.getElementById('bookingDeliveryLiveCounter');
      const messageNode = document.getElementById('bookingDeliveryCounterMessage');
      counter?.classList.toggle('is-complete', remaining === 0);
      counter?.classList.toggle('is-over', remaining < 0);
      if (messageNode) {
        if (remaining > 0) messageNode.textContent = `${formatQty(remaining)} pcs still required.`;
        else if (remaining === 0) messageNode.textContent = 'Booked quantity fully selected.';
        else messageNode.textContent = `Selection exceeds Booking Quantity by ${formatQty(Math.abs(remaining))} pcs.`;
      }
      if (prepare) prepare.disabled = selected !== bookingDeliveryQty;
    };

    const isExpiredOrDamaged = () => (destinationTypeField?.value || '') === SPECIAL_DESTINATION;
    const replacementModeValue = () => isExpiredOrDamaged() ? '' : (form.querySelector('[name="replacement_mode"]:checked')?.value || '');
    const isReplacementMode = () => !isExpiredOrDamaged() && replacementModeValue() === 'replacement';
    const stockDestinationParam = () => destinationTypeField?.value || '';
    const replacementWizard = () => isReplacementMode() && !bookingPreallocated;
    const logicalStockStep = () => replacementWizard() ? 3 : 2;
    const logicalReviewStep = () => replacementWizard() ? 4 : 3;
    const logicalConfirmStep = () => replacementWizard() ? 5 : 4;

    const detailErrors = () => {
      const errors = {};
      const dateField = form.querySelector('[name="transfer_date"]');
      if (!destinationTypeField?.value || !destinationTypeField.checkValidity()) errors.destination_type = 'Destination Type is required.';
      if (!dateField?.value || !/^\d{4}-\d{2}-\d{2}$/.test(dateField.value) || !dateField.checkValidity()) errors.transfer_date = 'Enter a valid Transfer Date.';
      if (!isExpiredOrDamaged()) {
        if (!String(destinationNameField?.value || '').trim()) errors.destination_name = form.dataset.deliveryDetailsUrl ? 'Delivery Location is required.' : 'Destination Name is required.';
        else if (!destinationNameField.checkValidity()) errors.destination_name = 'Destination must be 255 characters or fewer.';
        if (!replacementModeValue()) errors.replacement_mode = 'Select Normal or Replacement.';
      }
      for (const [key, limit] of [['external_reference', 255], ['remarks', 2000]]) {
        const field = form.querySelector(`[name="${key}"]`);
        if (field && (field.value.length > limit || !field.checkValidity())) errors[key] = `${key === 'remarks' ? 'Remarks' : 'External Reference'} must be ${limit} characters or fewer.`;
      }
      return errors;
    };
    const detailsAreValid = () => Object.keys(detailErrors()).length === 0;
    const headerSignature = () => JSON.stringify(['destination_type','destination_name','external_reference','transfer_date','remarks'].map(key => form.querySelector(`[name="${key}"]`)?.value || '').concat(replacementModeValue()));
    const showDetailErrors = (errors, { focus = true } = {}) => {
      detailsValidationShown = true;
      form.querySelectorAll('[data-transfer-detail-error]').forEach(node => { node.hidden = true; node.textContent = ''; });
      form.querySelectorAll('[data-transfer-detail-invalid]').forEach(node => { node.removeAttribute('aria-invalid'); node.removeAttribute('data-transfer-detail-invalid'); });
      let first = null;
      for (const [name, text] of Object.entries(errors || {})) {
        const field = form.querySelector(`[name="${name}"]`);
        const wrap = name === 'replacement_mode' ? replacementChoice : field?.closest('.form-field');
        if (!field || !wrap) continue;
        field.setAttribute('aria-invalid','true'); field.setAttribute('data-transfer-detail-invalid','true');
        let error = wrap.querySelector('[data-transfer-detail-error]');
        if (!error) { error = document.createElement('small'); error.className = 'field-error'; error.dataset.transferDetailError = name; error.id = `transfer-detail-error-${name}`; error.setAttribute('role','alert'); wrap.appendChild(error); }
        error.textContent = text; error.hidden = false;
        field.setAttribute('aria-describedby', error.id);
        if (!first && !field.disabled) first = field;
      }
      if (detailsMessage) { detailsMessage.textContent = Object.keys(errors || {}).length ? 'Correct the highlighted Transfer Details before continuing.' : ''; detailsMessage.hidden = !detailsMessage.textContent; detailsMessage.classList.toggle('error', Boolean(detailsMessage.textContent)); }
      if (focus) first?.focus();
      return Object.keys(errors || {}).length === 0;
    };
    const validateDetails = (options) => showDetailErrors(detailErrors(), options);
    form.addEventListener('apex:transfer-details-validate', event => {
      if (!validateDetails()) event.preventDefault();
      else { validatedHeaderSignature = headerSignature(); form.dataset.step1Complete = 'true'; }
    });

    const syncSpecialDestinationFields = ({ resetDraft = false } = {}) => {
      const special = isExpiredOrDamaged();
      if (destinationNameWrap) destinationNameWrap.hidden = special;
      if (destinationNameField) {
        destinationNameField.required = !special;
        destinationNameField.disabled = special;
        if (special) destinationNameField.value = '';
      }
      if (replacementChoice) replacementChoice.hidden = special;
      const summaryTypeField = document.getElementById('transferSummaryTypeField');
      if (summaryTypeField) summaryTypeField.hidden = special;
      replacementRadios.forEach((radio) => {
        radio.required = !special;
        radio.disabled = special;
        if (special) radio.checked = false;
      });
      if (special && resetDraft && replacementOriginals.size) { replacementOriginals.clear(); renderOriginalSelections?.(); }
      syncProgressForMode?.();
      refreshDetailsContinue?.();
    };

    // Keep Continue usable so invalid fields produce precise inline feedback.
    const refreshDetailsContinue = () => {
      if (detailsContinue) detailsContinue.disabled = validatingDetails || submitting;
      if (detailsValidationShown) showDetailErrors(detailErrors(), { focus:false });
      form.dataset.step1Complete = String(detailsAreValid() && validatedHeaderSignature === headerSignature());
    };

    const refreshWorkflowSummaries = () => {
      const destinationType = form.querySelector('[name="destination_type"]')?.value || '';
      const destinationName = isExpiredOrDamaged() ? '' : (form.querySelector('[name="destination_name"]')?.value.trim() || '');
      const reference = form.querySelector('[name="external_reference"]')?.value.trim() || '';
      const transferDate = form.querySelector('[name="transfer_date"]')?.value || '';
      const t = totals();
      setText('transferDetailsSummaryText', [destinationType, destinationName, isExpiredOrDamaged() ? '' : (replacementModeValue() === 'replacement' ? 'Replacement Delivery' : (replacementModeValue() === 'normal' ? 'Normal' : '')), businessDateLabel(transferDate), reference].filter(Boolean).join(' · ') || '—');
      setText('transferStockSummaryText', `${t.items} item${t.items === 1 ? '' : 's'} · ${t.batches} batch${t.batches === 1 ? '' : 'es'} · ${t.locations} location${t.locations === 1 ? '' : 's'} · ${formatQty(t.total)} pcs`);
      setText('transferReviewSummaryText', `${t.items} item${t.items === 1 ? '' : 's'} · ${formatQty(t.total)} pcs`);
      if (step2SelectedMeta) step2SelectedMeta.textContent = `${t.items} item${t.items === 1 ? '' : 's'} · ${t.batches} batch${t.batches === 1 ? '' : 'es'} · ${formatQty(t.total)} pcs`;
    };

    const syncProgressForMode = () => {
      const replacement = replacementWizard();
      document.querySelectorAll('.replacement-progress-only').forEach((node) => { node.hidden = !replacement; });
      const labels = replacement
        ? { 1: 'Transfer Details', 2: 'Original Items', 3: 'Replacement Items', 4: 'Review', 5: 'Confirm' }
        : { 1: 'Transfer Details', 2: bookingPreallocated ? 'Allocated Stock' : 'Search Inventory', 3: 'Review', 4: 'Confirm', 5: 'Confirm' };
      Object.entries(labels).forEach(([number, label]) => {
        const node = form.querySelector(`[data-progress-label="${number}"]`);
        if (node) node.textContent = label;
      });
      setText('transferSummaryType', isReplacementMode() ? 'Replacement' : 'Normal');
      const stockEyebrow = document.getElementById('transferStockEyebrow');
      const stockTitle = document.getElementById('transferStockTitle');
      const stockDescription = document.getElementById('transferStockDescription');
      if (stockEyebrow) stockEyebrow.textContent = bookingDeliveryMode ? 'Booked Item Stock' : (replacement ? 'Replacement Delivery Items' : 'Search Transferable Inventory');
      if (stockTitle) stockTitle.textContent = bookingPreallocated ? 'Approved Stock, Batches & Locations' : bookingDeliveryMode ? 'Select Batch(es), Location(s) & Quantity' : (replacement ? 'Select Actual Replacement Stock' : 'Build Transfer Items');
      if (stockDescription) stockDescription.textContent = bookingPreallocated
        ? 'Review every approved batch and source location below. These committed quantities are locked; physical Inventory moves only after final confirmation.'
        : bookingDeliveryMode
        ? 'The booked Product is locked. Select the exact Batch(es), Location(s) and Quantity until Selected Quantity matches Booked Quantity.'
        : (replacement
          ? 'These are the Items physically delivered and deducted from Inventory. Select Item, Batch(es), Location(s) and Quantity.'
          : 'Select an Item, choose one or more Batches, then enter quantities from the exact Locations. Add each completed Item to the same Transfer draft.');
    };

    const goToWorkflowStep = (target, { scroll = true } = {}) => {
      const replacement = replacementWizard();
      const maxStep = replacement ? 5 : 4;
      const step = Math.min(maxStep, Math.max(1, Number(target) || 1));
      currentWorkflowStep = step;
      form.dataset.currentStep = String(step);
      syncProgressForMode();
      refreshWorkflowSummaries();

      // Preserve the exact existing normal Transfer Out workflow. Replacement mode
      // alone introduces the additional Original Item reference step.
      if (!replacement) {
        if (replacementOriginalStep) replacementOriginalStep.hidden = true;
        workflowSections.forEach((section) => {
          const number = Number(section.dataset.workflowStep);
          const content = section.querySelector(`[data-step-content="${number}"]`);
          const summary = section.querySelector(`[data-step-summary="${number}"]`);
          section.hidden = number > step;
          if (number <= step) {
            if (content) content.hidden = number !== step;
            if (summary) summary.hidden = number >= step;
          }
        });
        workflowIndicators.forEach((indicator) => {
          const number = Number(indicator.dataset.workflowIndicator);
          indicator.classList.toggle('active', number === step);
          indicator.classList.toggle('complete', number < step);
        });
        if (step === 3) renderReviewColumns();
        if (step === 4) renderFinalSummary();
        const normalSection = document.getElementById(`transferWorkflowStep${step}`);
        if (scroll && normalSection) normalSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
        return;
      }

      // Replacement mode has five logical steps but reuses the existing stock,
      // review and confirmation panels for the actual delivered Inventory.
      workflowSections.forEach((section) => {
        section.hidden = true;
        const number = Number(section.dataset.workflowStep);
        const content = section.querySelector(`[data-step-content="${number}"]`);
        const summary = section.querySelector(`[data-step-summary="${number}"]`);
        if (content) content.hidden = false;
        if (summary) summary.hidden = true;
      });
      if (replacementOriginalStep) replacementOriginalStep.hidden = true;

      let activeSection = null;
      if (step === 1) activeSection = document.getElementById('transferWorkflowStep1');
      else if (step === 2) activeSection = replacementOriginalStep;
      else if (step === 3) activeSection = document.getElementById('transferWorkflowStep2');
      else if (step === 4) activeSection = document.getElementById('transferWorkflowStep3');
      else if (step === 5) activeSection = document.getElementById('transferWorkflowStep4');
      if (activeSection) activeSection.hidden = false;

      workflowIndicators.forEach((indicator) => {
        const number = Number(indicator.dataset.workflowIndicator);
        indicator.classList.toggle('active', number === step);
        indicator.classList.toggle('complete', number < step);
      });
      if (step === 4) renderReviewColumns();
      if (step === 5) renderFinalSummary();
      if (step === 2) renderOriginalSelections();
      if (scroll && activeSection) activeSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    const serializeCart = () => {
      serialized.innerHTML = '';
      cart.forEach((group) => (group.sources || []).forEach((source) => {
        const sourceInput = document.createElement('input');
        sourceInput.type = 'hidden'; sourceInput.name = 'allocation_id'; sourceInput.value = String(source.allocation_id);
        const qtyInput = document.createElement('input');
        qtyInput.type = 'hidden'; qtyInput.name = 'transfer_qty'; qtyInput.value = String(source.quantity);
        serialized.append(sourceInput, qtyInput);
      }));
    };

    const sourceRowsHtml = (sources) => (sources || []).map((source) => `
      <div class="transfer-cart-source-row">
        <span><strong>${escapeHtml(locationDisplay(source))}</strong></span>
        <strong>${formatQty(source.quantity)} pcs</strong>
      </div>`).join('');

    const originalReferenceTotal = () => Array.from(replacementOriginals.values()).reduce((sum, row) => sum + intValue(row.reference_qty), 0);

    const serializeOriginalReferences = () => {
      if (!originalPayload) return;
      originalPayload.value = JSON.stringify(Array.from(replacementOriginals.values()).map((row) => ({
        purchase_order_id: row.purchase_order_id || null,
        purchase_order_line_id: row.purchase_order_line_id || null,
        item_id: row.item_id,
        reference_qty: intValue(row.reference_qty),
        po_ref: row.po_ref || null,
        item_code: row.item_code,
        nupco_code: row.nupco_code,
        item_name: row.item_name,
        item_type: row.item_type || 'NA',
      })));
    };

    const originalSelectionValid = () => replacementOriginals.size > 0 && Array.from(replacementOriginals.values()).every((row) => intValue(row.reference_qty) > 0);

    const renderOriginalResults = (results = lastOriginalResults) => {
      lastOriginalResults = results || [];
      if (!originalResults) return;
      const selectedIds = excludedOriginalItemIds();
      const visibleResults = lastOriginalResults.filter((row) => !selectedIds.has(String(row.item_id)));
      originalResults.innerHTML = '';
      if (!visibleResults.length) {
        originalResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>No active Items match these filters.</strong><span>Change Supplier, Item Type or Item search.</span></div>';
        return;
      }
      visibleResults.forEach((row) => {
        const key = String(row.item_id);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'transfer-threecol-item transfer-original-result-add transfer-reference-item';
        button.innerHTML = `<span class="transfer-threecol-item-copy"><strong>${escapeHtml(row.item_name)} <span class="transfer-item-separator">·</span> <span class="mono">${escapeHtml(row.item_code)}</span></strong><em>Reference only · ${escapeHtml(row.item_type || 'NA')}</em></span><span class="transfer-plus-action">+</span>`;
        button.addEventListener('click', () => {
          replacementOriginals.set(key, { ...row, reference_qty: '' });
          renderOriginalSelections();
          renderOriginalResults();
        });
        originalResults.appendChild(button);
      });
    };

    function renderOriginalSelections() {
      if (!originalSelected) return;
      const rows = Array.from(replacementOriginals.values());
      if (!rows.length) {
        originalSelected.innerHTML = '<div class="transfer-selector-empty compact"><strong>No Original Items selected.</strong><span>Use + on the left to add one or more Item Master records.</span></div>';
      } else {
        originalSelected.innerHTML = rows.map((row) => {
          const qty = intValue(row.reference_qty);
          return `<article class="transfer-original-selected-row" data-original-item="${escapeHtml(row.item_id)}">
            <div class="transfer-original-selected-head"><div><strong>${escapeHtml(row.item_name || 'Item')} <span class="transfer-item-separator">·</span> <span class="mono">${escapeHtml(row.item_code || '')}</span></strong><small>Reference only · ${escapeHtml(row.item_type || 'NA')}</small></div><button type="button" class="btn btn-ghost transfer-original-remove" data-remove-original="${escapeHtml(row.item_id)}">−</button></div>
            <div class="transfer-original-reference-entry"><div class="readonly-value"><span>Reference Source</span><strong>Item Master</strong></div><label><span>Reference Quantity</span><input type="text" inputmode="numeric" pattern="[0-9]*" data-original-qty="${escapeHtml(row.item_id)}" value="${qty || ''}" placeholder="0"></label></div>
            <small class="transfer-reference-note">Any positive whole-number quantity is valid. Inventory, Shipment and Batch availability do not limit this reference.</small>
          </article>`;
        }).join('');
        originalSelected.querySelectorAll('[data-remove-original]').forEach((button) => button.addEventListener('click', () => {
          replacementOriginals.delete(String(button.dataset.removeOriginal));
          renderOriginalSelections();
          if (appliedOriginal) renderOriginalResults();
        }));
        originalSelected.querySelectorAll('[data-original-qty]').forEach((input) => input.addEventListener('input', () => {
          input.value = input.value.replace(/[^0-9]/g, '');
          const row = replacementOriginals.get(String(input.dataset.originalQty));
          if (!row) return;
          row.reference_qty = input.value;
          syncOriginalState();
        }));
      }
      syncOriginalState();
    }

    const syncOriginalState = () => {
      setText('transferOriginalSelectedCount', `${replacementOriginals.size} selected`);
      setText('transferOriginalReferenceTotal', `${formatQty(originalReferenceTotal())} pcs`);
      if (originalContinue) originalContinue.disabled = !originalSelectionValid();
      serializeOriginalReferences();
      renderReplacementReferenceSections();
    };

    const renderOriginalPagination = (data = {}) => {
      originalPage = Number(data.page || originalPage || 1);
      const total = Number(data.total || 0);
      if (originalPrev) originalPrev.disabled = !data.has_prev;
      if (originalNext) originalNext.disabled = !data.has_next;
      if (originalPageLabel) originalPageLabel.textContent = total ? `Page ${originalPage}` : 'Page 1';
      if (originalPager) {originalPager.hidden = total <= Number(data.per_page || 10);window.ApexPagination.enhance(originalPager,{page:originalPage,pages:Math.max(1,Math.ceil(total/Number(data.per_page||10))),label:false,onPageChange:target=>searchOriginalPoItems(target)});}
      if (originalStatus) originalStatus.textContent = total
        ? `Showing ${data.start}–${data.end} of ${total} Items · Reference only`
        : 'No eligible items found.';
    };

    // Page the last successful search, even if fields now contain an unsubmitted draft.
    let appliedOriginal = null;
    const draftOriginal = () => { if (originalStatus) originalStatus.textContent = 'Search'; };
    const showInitialOriginalSearchState = () => {
      originalController?.abort();
      originalSupplierController?.abort();
      if (originalSupplierResults) originalSupplierResults.hidden = true;
      appliedOriginal = null;
      originalPage = 1;
      lastOriginalResults = [];
      if (originalResults) originalResults.innerHTML = '<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>Search transferable inventory</strong><span>Use Supplier, Item Type or Item Search to find eligible stock.</span></div>';
      if (originalStatus) originalStatus.textContent = 'Search';
      if (originalPager) originalPager.hidden = true;
      if (originalPrev) originalPrev.disabled = true;
      if (originalNext) originalNext.disabled = true;
      if (originalPageLabel) originalPageLabel.textContent = 'Page 1';
    };

    const searchOriginalSuppliers = () => {
      if (originalSupplierController) originalSupplierController.abort();
      const q = originalSupplierFilter?.value.trim() || '';
      if (!originalSupplierResults) return;
      if (!q) { originalSupplierResults.hidden = true; originalSupplierResults.innerHTML = ''; return; }
      (async () => {
        const controller = originalSupplierController = new AbortController();
        originalSupplierResults.hidden = true;
        try {
          const params = new URLSearchParams({ q, scope: 'reference' });
          const response = await fetch(`${supplierLookupUrl}?${params}`, { headers: { Accept: 'application/json' }, signal: controller.signal });
          const data = await responsePayload(response);
          if (controller.signal.aborted || !form.isConnected) return;
          if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to search Suppliers.');
          originalSupplierResults.innerHTML = '';
          (data.results || []).forEach((row) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'transfer-filter-option';
            button.innerHTML = `<strong>${escapeHtml(row.supplier_name)}</strong><small>${escapeHtml(row.supplier_email || '')}${row.item_count ? ` · ${row.item_count} Item${row.item_count === 1 ? '' : 's'}` : ''}</small>`;
            button.addEventListener('click', () => {
              selectedOriginalSupplierName = row.supplier_name || '';
              selectedOriginalSupplierId = Number(row.supplier_id || 0);
              if (originalSupplierFilter) originalSupplierFilter.value = selectedOriginalSupplierName;
              originalSupplierResults.hidden = true;
              originalSupplierResults.innerHTML = '';
              draftOriginal();
              originalSearch?.focus();
            });
            originalSupplierResults.appendChild(button);
          });
          originalSupplierResults.hidden = !(data.results || []).length;
        } catch (error) {
          if (controller.signal.aborted || error.name === 'AbortError') return;
          originalSupplierResults.hidden = true;
        }
      })();
    };

    const commitOriginal = () => {
      if (!originalPoLookupUrl || !isReplacementMode()) return;
      const q = originalSearch?.value.trim() || '';
      const supplierQuery = originalSupplierFilter?.value.trim() || selectedOriginalSupplierName;
      const itemTypeId = originalItemTypeFilter?.value || '';
      if (!q && !selectedOriginalSupplierId && !itemTypeId && !supplierQuery) return showInitialOriginalSearchState();
      const destination = isExpiredOrDamaged() ? '' : (form.querySelector('[name="destination_name"]')?.value.trim() || '');
      const criteria = new URLSearchParams({ q, destination_name: destination });
      if (selectedOriginalSupplierId > 0) criteria.set('supplier_id', String(selectedOriginalSupplierId));
      else if (supplierQuery) criteria.set('supplier', supplierQuery);
      if (itemTypeId) criteria.set('item_type_id', itemTypeId);
      return searchOriginalPoItems(1, criteria);
    };

    const searchOriginalPoItems = async (page, criteria = appliedOriginal) => {
      if (!criteria || !isReplacementMode()) return;
      originalController?.abort();
      const controller = originalController = new AbortController();
      if (originalStatus) originalStatus.textContent = 'Searching Item Master…';
      try {
        const params = new URLSearchParams(criteria);
        params.set('page', String(page));
        appendExcludedItemIds(params, excludedOriginalItemIds());
        const response = await fetch(originalPoLookupUrl + '?' + params, { headers: { Accept: 'application/json' }, signal: controller.signal });
        const data = await responsePayload(response);
        if (controller.signal.aborted || !form.isConnected) return;
        if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load Original Items.');
        appliedOriginal = criteria;
        renderOriginalResults(data.results || []);
        renderOriginalPagination(data);
      } catch (error) {
        if (controller.signal.aborted || error.name === 'AbortError') return;
        if (originalResults) originalResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Item Master search failed.</strong><span>' + escapeHtml(error.message || 'Try again.') + '</span></div>';
        if (originalStatus) originalStatus.textContent = 'Unable to load active Item Master records.';
      }
    };

    function renderReplacementReferenceSections() {
      const replacement = isReplacementMode();
      const originalRows = Array.from(replacementOriginals.values());
      const originalQty = originalReferenceTotal();
      const deliveryQty = totals().total;
      const difference = deliveryQty - originalQty;
      const html = originalRows.map((row) => `<article class="transfer-original-review-card"><div><b class="mono">${escapeHtml(row.po_ref || row.item_ref || 'ITEM MASTER')}</b><strong>${escapeHtml(row.item_name || 'Item')}</strong><small>${escapeHtml(row.item_code || '')}</small></div><span>Reference Quantity <strong>${formatQty(row.reference_qty)} pcs</strong></span></article>`).join('');
      const reviewSection = document.getElementById('transferReplacementReviewOriginal');
      const finalSection = document.getElementById('transferReplacementFinalOriginalSection');
      const diffSection = document.getElementById('transferReplacementDifference');
      const finalStockLabel = document.getElementById('transferReplacementFinalStockLabel');
      if (reviewSection) reviewSection.hidden = !replacement;
      if (finalSection) finalSection.hidden = !replacement;
      if (diffSection) diffSection.hidden = !replacement;
      if (finalStockLabel) finalStockLabel.hidden = !replacement;
      const reviewList = document.getElementById('transferReplacementReviewOriginalList');
      const finalList = document.getElementById('transferReplacementFinalOriginalList');
      if (reviewList) reviewList.innerHTML = html;
      if (finalList) finalList.innerHTML = html;
      setText('transferReplacementReviewOriginalTotal', `${formatQty(originalQty)} pcs`);
      setText('transferReplacementFinalOriginalTotal', `${formatQty(originalQty)} pcs`);
      setText('transferReplacementOriginalQtyReview', `${formatQty(originalQty)} pcs`);
      setText('transferReplacementDeliveryQtyReview', `${formatQty(deliveryQty)} pcs`);
      setText('transferReplacementDifferenceQty', `${difference > 0 ? '+' : ''}${difference.toLocaleString()} pcs`);
      serializeOriginalReferences();
    }

    const finalItemHtml = (item) => {
      const itemTotal = item.batches.reduce((sum, batch) => sum + intValue(batch.quantity), 0);
      const batches = item.batches.map((batch) => `
        <div class="transfer-final-batch-card">
          <div class="transfer-final-batch-head"><span><small>BATCH</small><strong class="mono">${escapeHtml(batchLabel(batch))}</strong></span><b>${formatQty(batch.quantity)} pcs</b></div>
          <small class="transfer-batch-dates">MFG ${escapeHtml(batch.mfg_date || '—')} · EXP ${escapeHtml(batch.exp_date || '—')}</small><div class="transfer-final-location-list">${sourceRowsHtml(batch.sources)}</div>
        </div>`).join('');
      return `<article class="transfer-final-item-card"><div class="transfer-final-item-head"><div><span class="transfer-cart-label">ITEM</span><strong>${escapeHtml(item.item_name)}</strong><small>${escapeHtml(item.item_code)}${item.nupco_code ? ` · NUPCO ${escapeHtml(item.nupco_code)}` : ''}</small></div><div><span>Total</span><strong>${formatQty(itemTotal)} pcs</strong></div></div><div class="transfer-final-batch-grid">${batches}</div></article>`;
    };

    const renderDraftItems = () => {
      const grouped = groupsByItem();
      const items = Array.from(grouped.values());
      if (step2Selected) step2Selected.hidden = items.length === 0;
      if (!step2CartBox) return;
      if (bookingPreallocated) {
        step2CartBox.innerHTML = '<div class="table-wrap" tabindex="0" aria-label="Approved allocated stock"><table class="erp-table" data-layout-key="transfer_out.stock_review" data-layout-defaults="source" data-layout-module="Warehouse" data-layout-label="Transfer Out · Stock Review" data-layout-permissions="transfer_out" data-layout-workspaces="healthcare" data-layout-context="{&quot;kind&quot;:&quot;full-page&quot;,&quot;template&quot;:&quot;transfer_out/new.html&quot;,&quot;blueprint&quot;:&quot;transfer_out&quot;,&quot;endpoint&quot;:&quot;transfer_out.new_transfer&quot;,&quot;label&quot;:&quot;Operational table&quot;,&quot;mount&quot;:&quot;#transferStep2Cart&quot;}" data-layout-access-rules="[[&quot;transfer_out&quot;,&quot;edit&quot;]]"><thead><tr><th data-layout-column="item" data-layout-label="Item" data-layout-required="true" data-layout-fixed="true">Item</th><th data-layout-column="batch" data-layout-label="Batch" data-layout-required="true" data-layout-fixed="true">Batch</th><th data-layout-column="mfg" data-layout-label="MFG" data-layout-required="true" data-layout-fixed="true">MFG</th><th data-layout-column="exp" data-layout-label="EXP" data-layout-required="true" data-layout-fixed="true">EXP</th><th data-layout-column="warehouse" data-layout-label="Warehouse" data-layout-required="true" data-layout-fixed="true">Warehouse</th><th data-layout-column="location" data-layout-label="Location" data-layout-required="true" data-layout-fixed="true">Location</th><th class="numeric-cell" data-layout-column="qty" data-layout-label="Quantity" data-layout-required="true" data-layout-fixed="true">Quantity</th><th data-layout-column="approved_allocation" data-layout-label="Approved Allocation" data-layout-required="true" data-layout-fixed="true">Approved Allocation</th></tr></thead><tbody>' + items.map(item => item.batches.map(batch => batch.sources.map(source => `<tr data-approved-transfer-source="${escapeHtml(source.allocation_id)}"><td class="transfer-approved-item">${escapeHtml(item.item_name)} - ${escapeHtml(item.item_code)}</td><td>${escapeHtml(batchLabel(batch))}</td><td>${escapeHtml(batch.mfg_date)}</td><td>${escapeHtml(batch.exp_date)}</td><td>${escapeHtml(source.warehouse_code || '—')}</td><td>${escapeHtml(source.location || source.main_location || '—')}</td><td class="numeric-cell">${formatQty(source.quantity)}</td><td class="transfer-approved-reference">${(source.allocation_references || []).map(ref => `${escapeHtml(ref.kind)} · ${escapeHtml(ref.booking_ref)} · ${formatQty(ref.quantity)}`).join('<br>') || 'Existing Booking Allocation'}</td></tr>`).join('')).join('')).join('') + '</tbody></table></div>';
        return;
      }
      step2CartBox.innerHTML = items.map((item) => {
        const total = item.batches.reduce((sum, batch) => sum + intValue(batch.quantity), 0);
        const batchSummary = item.batches.map((batch) => `<span><b class="mono">${escapeHtml(batchLabel(batch))}</b> ${formatQty(batch.quantity)}</span>`).join('');
        return `<article class="transfer-draft-item-card" data-draft-item="${escapeHtml(item.item_id)}">
          <div class="transfer-draft-item-main"><div><span class="transfer-cart-label">ITEM</span><strong>${escapeHtml(item.item_name)}</strong><small>${escapeHtml(item.item_code)} · ${item.batches.length} Batch${item.batches.length === 1 ? '' : 'es'}</small></div><div class="transfer-cart-qty"><span>Total Quantity</span><strong>${formatQty(total)} pcs</strong></div></div>
          <div class="transfer-draft-batch-chips">${batchSummary}</div>
          <div class="transfer-cart-actions"><button class="btn btn-ghost" type="button" data-edit-transfer-item="${escapeHtml(item.item_id)}">Edit</button><button class="btn btn-ghost" type="button" data-remove-transfer-item="${escapeHtml(item.item_id)}">Remove</button></div>
        </article>`;
      }).join('');

      step2CartBox.querySelectorAll('[data-edit-transfer-item]').forEach((button) => button.addEventListener('click', () => beginEditItem(button.dataset.editTransferItem, { returnToReview: false })));
      step2CartBox.querySelectorAll('[data-remove-transfer-item]').forEach((button) => button.addEventListener('click', () => removeDraftItem(button.dataset.removeTransferItem)));
    };

    const syncStep2Actions = () => {
      const hasDraftItems = cart.size > 0;
      const hasUnfinishedItem = Boolean(selectedItem);
      const bookingDraftComplete = !bookingDeliveryMode || approvedAllocationComplete();
      if (addAnother) addAnother.hidden = bookingDeliveryMode || !hasDraftItems || hasUnfinishedItem;
      if (continueReview) continueReview.disabled = !hasDraftItems || hasUnfinishedItem || !bookingDraftComplete;
      syncBookingDeliveryCounter();
    };

    const updateSummary = () => {
      const t = totals();
      const destination = isExpiredOrDamaged() ? SPECIAL_DESTINATION : (form.querySelector('[name="destination_name"]')?.value.trim() || '—');
      const transferDate = form.querySelector('[name="transfer_date"]')?.value || '';
      const reference = form.querySelector('[name="external_reference"]')?.value.trim() || '—';
      const remarks = form.querySelector('[name="remarks"]')?.value.trim() || '—';
      setText('transferSummaryDestination', destination);
      setText('transferSummaryItems', t.items.toLocaleString());
      setText('transferSummaryBatches', t.batches.toLocaleString());
      setText('transferSummaryLocations', t.locations.toLocaleString());
      setText('transferSummaryUnits', formatQty(t.total));
      setText('transferSummaryDate', transferDate ? businessDateLabel(transferDate) : '—');
      setText('transferSummaryReference', reference);
      setText('transferSummaryRemarks', remarks);
      setText('transferSummaryType', isExpiredOrDamaged() ? '' : (isReplacementMode() ? 'Replacement' : 'Normal'));
      setText('transferReviewTotalItems', t.items.toLocaleString());
      setText('transferReviewTotalBatches', t.batches.toLocaleString());
      setText('transferReviewTotalLocations', t.locations.toLocaleString());
      setText('transferReviewTotalQty', `${formatQty(t.total)} pcs`);
      renderDraftItems();
      syncStep2Actions();
      refreshWorkflowSummaries();
      serializeCart();
      renderReplacementReferenceSections();
    };

    const itemSelectedQtyInDraft = (itemId) => Array.from(cart.values()).filter((group) => String(group.item_id) === String(itemId)).reduce((sum, group) => sum + intValue(group.quantity), 0);
    const excludedInventoryItemIds = () => {
      const ids = new Set(Array.from(cart.values()).map((group) => String(group.item_id)));
      if (selectedItem?.item_id) ids.add(String(selectedItem.item_id));
      return ids;
    };
    const excludedOriginalItemIds = () => new Set(Array.from(replacementOriginals.keys()).map(String));
    const appendExcludedItemIds = (params, ids) => ids.forEach((id) => { if (intValue(id) > 0) params.append('exclude_item_id', String(intValue(id))); });
    const batchDraftQty = (inventoryId) => intValue(cart.get(String(inventoryId))?.quantity || 0);
    const batchTempQty = (inventoryId) => {
      const map = tempSourceQtyByBatch.get(String(inventoryId));
      return map ? Array.from(map.values()).reduce((sum, value) => sum + intValue(value), 0) : batchDraftQty(inventoryId);
    };

    const renderItemResults = (results = lastItemResults) => {
      lastItemResults = results || [];
      if (!itemResults) return;
      const excludedIds = excludedInventoryItemIds();
      const visibleResults = lastItemResults.filter((entry) => !excludedIds.has(String(entry.item_id)));
      itemResults.innerHTML = '';
      if (!visibleResults.length) {
        itemResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>No transferable Items match these filters.</strong><span>Change Supplier, Item Type or Item search.</span></div>';
        return;
      }
      visibleResults.forEach((entry) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'transfer-threecol-item';
        button.innerHTML = (window.ApexItemPickerCore||window.ApexReplacementSelectorCore)?.itemResultHtml(entry,{actionLabel:'+'}) || `<span class="transfer-threecol-item-copy"><strong>${escapeHtml(entry.item_name)} <span class="transfer-item-separator">·</span> <span class="mono">${escapeHtml(entry.item_code)}</span></strong><em>Available ${formatQty(entry.available_qty)} pcs · ${escapeHtml(entry.item_type || 'NA')}</em></span><span class="transfer-plus-action">+</span>`;
        button.addEventListener('click', () => chooseItem(entry));
        itemResults.appendChild(button);
      });
    };

    const renderItemPagination = (data = {}) => {
      itemPage = Number(data.page || itemPage || 1);
      const total = Number(data.total || 0);
      if (itemPrev) itemPrev.disabled = !data.has_prev;
      if (itemNext) itemNext.disabled = !data.has_next;
      if (itemPageLabel) itemPageLabel.textContent = total ? `Page ${itemPage}` : 'Page 1';
      if (itemPager) {itemPager.hidden = total <= Number(data.per_page || 10);window.ApexPagination.enhance(itemPager,{page:itemPage,pages:Math.max(1,Math.ceil(total/Number(data.per_page||10))),label:false,onPageChange:target=>searchItems(target)});}
      if (itemStatus) itemStatus.textContent = total ? `Showing ${data.start}–${data.end} of ${total} Items` : 'No eligible items found.';
    };

    const itemPickerCore = window.ApexItemPickerCore || window.ApexReplacementSelectorCore;
    let appliedItems = null;
    const draftItems = () => { if (itemStatus) itemStatus.textContent = 'Search'; };
    const showInitialItemSearchState = () => {
      itemController?.abort();
      supplierController?.abort();
      if (supplierResults) supplierResults.hidden = true;
      appliedItems = null;
      itemPage = 1;
      lastItemResults = [];
      if (itemPickerCore?.setInitialItemSearchState) {
        itemPickerCore.setInitialItemSearchState({ results: itemResults, status: itemStatus, pager: itemPager, prev: itemPrev, next: itemNext, pageLabel: itemPageLabel });
      } else {
        if (itemResults) itemResults.innerHTML = '<div class="transfer-selector-empty compact apex-item-picker-initial"><strong>Search transferable inventory</strong><span>Use Supplier, Item Type or Item Search to find eligible stock.</span></div>';
        if (itemStatus) itemStatus.textContent = 'Search';
        if (itemPager) itemPager.hidden = true;
        if (itemPrev) itemPrev.disabled = true;
        if (itemNext) itemNext.disabled = true;
        if (itemPageLabel) itemPageLabel.textContent = 'Page 1';
      }
    };

    const searchSuppliers = () => {
      if (supplierController) supplierController.abort();
      const q = supplierFilter?.value.trim() || '';
      if (!supplierResults) return;
      if (!q) { supplierResults.hidden = true; supplierResults.innerHTML = ''; return; }
      (async () => {
        const controller = supplierController = new AbortController();
        supplierResults.hidden = true;
        try {
          const response = await fetch(`${supplierLookupUrl}?q=${encodeURIComponent(q)}&destination_type=${encodeURIComponent(stockDestinationParam())}`, { headers: { Accept: 'application/json' }, signal: controller.signal });
          const data = await responsePayload(response);
          if (controller.signal.aborted || !form.isConnected) return;
          if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to search Suppliers.');
          supplierResults.innerHTML = '';
          (data.results || []).forEach((row) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'transfer-filter-option';
            button.innerHTML = `<strong>${escapeHtml(row.supplier_name)}</strong><small>${escapeHtml(row.supplier_email || '')}${row.item_count ? ` · ${row.item_count} Item${row.item_count === 1 ? '' : 's'}` : ''}</small>`;
            button.addEventListener('click', () => {
              selectedSupplierName = row.supplier_name || '';
              selectedSupplierId = Number(row.supplier_id || 0);
              if (supplierFilter) supplierFilter.value = selectedSupplierName;
              supplierResults.hidden = true;
              supplierResults.innerHTML = '';
              draftItems();
              itemSearch?.focus();
            });
            supplierResults.appendChild(button);
          });
          supplierResults.hidden = !(data.results || []).length;
        } catch (error) {
          if (controller.signal.aborted || error.name === 'AbortError') return;
          supplierResults.hidden = true;
        }
      })();
    };

    const commitItems = () => {
      const q = itemSearch?.value.trim() || '';
      const itemTypeId = itemTypeFilter?.value || '';
      if (!q && !selectedSupplierId && !itemTypeId) return showInitialItemSearchState();
      const criteria = new URLSearchParams({ q, destination_type: stockDestinationParam() });
      if (selectedSupplierId > 0) criteria.set('supplier_id', String(selectedSupplierId));
      if (itemTypeId) criteria.set('item_type_id', itemTypeId);
      return searchItems(1, criteria);
    };

    const searchItems = async (page, criteria = appliedItems) => {
      if (!criteria) return;
      itemController?.abort();
      const controller = itemController = new AbortController();
      if (itemStatus) itemStatus.textContent = 'Loading transferable Items…';
      try {
        const params = new URLSearchParams(criteria);
        params.set('page', String(page));
        appendExcludedItemIds(params, excludedInventoryItemIds());
        const response = await fetch(itemLookupUrl + '?' + params, { headers: { Accept: 'application/json' }, signal: controller.signal });
        const data = await responsePayload(response);
        if (controller.signal.aborted || !form.isConnected) return;
        if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to search Inventory.');
        appliedItems = criteria;
        renderItemResults(data.results || []);
        renderItemPagination(data);
      } catch (error) {
        if (controller.signal.aborted || error.name === 'AbortError') return;
        if (itemResults) itemResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Inventory search failed.</strong><span>' + escapeHtml(error.message || 'Refresh and try again.') + '</span></div>';
        if (itemStatus) itemStatus.textContent = 'Unable to search Inventory.';
      }
    };

    const resetActiveItem = ({ keepMessage = false } = {}) => {
      locationController?.abort();
      locationScroll = 0;
      selectedItem = null;
      batchOptions = new Map();
      selectedBatchIds = new Set();
      locationRowsByBatch = new Map();
      tempSourceQtyByBatch = new Map();
      sourceByAllocation = new Map();
      editingItemId = null;
      if (selectedItemBox) selectedItemBox.innerHTML = '<span>No Item selected</span><strong>Select an Item from Column 1</strong>';
      if (batchResults) batchResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Select an Item first.</strong><span>Its transferable Batches will appear here in FEFO order.</span></div>';
      if (locationResults) locationResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and available quantities will appear here.</span></div>';
      setText('transferSelectedBatchCount', '0 selected');
      setText('transferItemSummaryName', 'No Item Selected');
      setText('transferBatchAvailable', '0');
      setText('transferLocationSelectedQty', '0');
      setText('transferBatchRemainingQty', '0');
      setText('transferLocationSelectedCount', '0');
      if (addSelectedButton) { addSelectedButton.disabled = true; addSelectedButton.textContent = 'Add to Transfer'; }
      if (selectorCancel) selectorCancel.hidden = true;
      renderItemResults();
      syncStep2Actions();
      if (!keepMessage) message('');
    };

    const renderSelectedItemContext = () => {
      if (!selectedItem || !selectedItemBox) return;
      const available = intValue(selectedItem.available_qty || selectedItem.item_available_qty || 0);
      const inDraft = itemSelectedQtyInDraft(selectedItem.item_id);
      selectedItemBox.innerHTML = `<span>Selected Item</span><strong>${escapeHtml(selectedItem.item_name)} <span class="transfer-item-separator">·</span> <span class="mono">${escapeHtml(selectedItem.item_code)}</span></strong><small>Available ${formatQty(available)} pcs${inDraft ? ` · Draft ${formatQty(inDraft)} pcs` : ''}</small>`;
      setText('transferItemSummaryName', selectedItem.item_name);
      if (selectorCancel) selectorCancel.hidden = bookingDeliveryMode;
      if (addSelectedButton) addSelectedButton.textContent = editingItemId ? 'Update Transfer Item' : 'Add to Transfer';
      renderItemResults();
      syncStep2Actions();
    };

    const renderBatches = () => {
      if (!batchResults) return;
      const batches = Array.from(batchOptions.values());
      batchResults.innerHTML = '';
      if (!selectedItem) {
        batchResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Select an Item first.</strong><span>Its transferable Batches will appear here in FEFO order.</span></div>';
        return;
      }
      if (!batches.length) {
        batchResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>No transferable Batches remain.</strong><span>This Item has no current transferable stock.</span></div>';
        return;
      }
      batches.forEach((batch) => {
        const key = String(batch.inventory_id);
        const selected = selectedBatchIds.has(key);
        const selectedQty = selected ? batchTempQty(key) : 0;
        const remaining = intValue(batch.available_qty) - selectedQty;
        const card = document.createElement('button');
        card.type = 'button';
        card.className = `transfer-threecol-batch${selected ? ' selected' : ''}${batch.recommended ? ' recommended' : ''}`;
        card.innerHTML = `<span class="transfer-threecol-batch-top"><strong class="mono">${escapeHtml(batchLabel(batch))}</strong><span class="transfer-plus-action">${selected ? '✓' : '+'}</span></span><span class="transfer-threecol-batch-metrics"><b>Available ${formatQty(batch.available_qty)}</b><small>EXP ${escapeHtml(batch.exp_date || '—')}</small><small>MFG ${escapeHtml(batch.mfg_date || '—')}</small><em>Remaining ${formatQty(remaining)}</em></span>`;
        card.addEventListener('click', async () => {
          captureLocationInputs();
          if (selected) { selectedBatchIds.delete(key); tempSourceQtyByBatch.delete(key); locationRowsByBatch.delete(key); }
          else selectedBatchIds.add(key);
          renderBatches();
          await loadSelectedBatchLocations();
        });
        batchResults.appendChild(card);
      });
      setText('transferSelectedBatchCount', `${selectedBatchIds.size} selected`);
    };

    const loadBatches = async ({ restoreLocations = false } = {}) => {
      if (!selectedItem) return;
      batchResults.innerHTML = window.ApexModuleLoading?.localCard('Batches',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading Batches…</span></div>';
      try {
        const response = await fetch(`${endpointFor(batchLookupUrl, selectedItem.item_id)}?destination_type=${encodeURIComponent(stockDestinationParam())}`, { headers: { Accept: 'application/json' } });
        const data = await responsePayload(response);
        if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load Batches.');
        batchOptions = new Map((data.results || []).map((row) => [String(row.inventory_id), row]));
        selectedBatchIds = new Set(Array.from(selectedBatchIds).filter((key) => batchOptions.has(String(key))));
        renderBatches();
        if (restoreLocations && selectedBatchIds.size) await loadSelectedBatchLocations();
      } catch (error) {
        batchResults.innerHTML = `<div class="transfer-selector-empty compact"><strong>Unable to load Batches.</strong><span>${escapeHtml(error.message)}</span></div>`;
      }
    };

    const captureLocationInputs = () => {
      if (!locationResults) return;
      selectedBatchIds.forEach((inventoryId) => {
        const map = new Map();
        locationResults.querySelectorAll(`[data-batch-location-group="${CSS.escape(String(inventoryId))}"] [data-location-qty]`).forEach((input) => {
          const qty = intValue(input.value);
          if (qty > 0) map.set(String(input.dataset.allocationId), qty);
        });
        if (map.size) tempSourceQtyByBatch.set(String(inventoryId), map);
      });
    };

    const updateLocationTotals = () => {
      if (!selectedItem) return;
      let itemSelected = 0;
      let batchWithQty = 0;
      let hasOverage = false;
      selectedBatchIds.forEach((inventoryId) => {
        const batch = batchOptions.get(String(inventoryId));
        const group = locationResults.querySelector(`[data-batch-location-group="${CSS.escape(String(inventoryId))}"]`);
        const rows = Array.from(group?.querySelectorAll('[data-location-qty]') || []);
        const draft = new Map();
        let batchSelected = 0;
        let usedLocations = 0;
        rows.forEach((input) => {
          input.value = input.value.replace(/[^0-9]/g, '');
          const qty = intValue(input.value);
          const available = intValue(input.dataset.available);
          const locationCard = input.closest('.transfer-threecol-location-row');
          const remaining = available - qty;
          if (qty > 0) { draft.set(String(input.dataset.allocationId), qty); batchSelected += qty; usedLocations += 1; }
          input.classList.toggle('input-error', qty > available);
          locationCard?.classList.toggle('selected', qty > 0);
          const remainingNode = locationCard?.querySelector('[data-location-remaining]');
          const messageNode = locationCard?.querySelector('[data-location-overage]');
          if (remainingNode) {
            quantityCounter?.paint({ remaining, counter: remainingNode, container: locationCard, inputs: [input], message: messageNode, overageLabel: 'Location quantity exceeds available stock by' });
            if (!quantityCounter) remainingNode.textContent = formatQty(remaining);
          }
          if (remaining < 0) hasOverage = true;
        });
        tempSourceQtyByBatch.set(String(inventoryId), draft);
        itemSelected += batchSelected;
        if (batchSelected > 0) batchWithQty += 1;
        const batchRemaining = intValue(batch?.available_qty) - batchSelected;
        const batchRemainingNode = group?.querySelector('[data-batch-remaining-total]');
        if (group?.querySelector('[data-batch-selected-total]')) group.querySelector('[data-batch-selected-total]').textContent = formatQty(batchSelected);
        if (group?.querySelector('[data-batch-location-count]')) group.querySelector('[data-batch-location-count]').textContent = usedLocations.toLocaleString();
        if (batchRemainingNode) {
          quantityCounter?.paint({ remaining: batchRemaining, counter: batchRemainingNode, container: group, message: group.querySelector('[data-batch-overage]'), overageLabel: `Batch ${batch?.batch || ''} exceeds available stock by` });
          if (!quantityCounter) batchRemainingNode.textContent = formatQty(batchRemaining);
        }
        if (batchRemaining < 0) hasOverage = true;
      });
      const itemAvailable = intValue(selectedItem.available_qty || selectedItem.item_available_qty || 0);
      const itemRemaining = itemAvailable - itemSelected;
      setText('transferBatchAvailable', formatQty(itemAvailable));
      setText('transferLocationSelectedQty', formatQty(itemSelected));
      const itemRemainingNode = document.getElementById('transferBatchRemainingQty');
      if (itemRemainingNode) {
        quantityCounter?.paint({ remaining: itemRemaining, counter: itemRemainingNode, container: document.querySelector('[data-item-remaining-card]'), message: document.getElementById('transferItemOverage'), overageLabel: 'Item selection exceeds available stock by' });
        if (!quantityCounter) itemRemainingNode.textContent = formatQty(itemRemaining);
      }
      setText('transferLocationSelectedCount', selectedBatchIds.size.toLocaleString());
      if (itemRemaining < 0) hasOverage = true;
      const bookingSelected = bookingDeliveryMode ? bookingDraftSelectedQty() : 0;
      if (bookingDeliveryMode && bookingSelected > bookingDeliveryQty) {
        hasOverage = true;
        const allowed = Math.max(0, bookingDeliveryQty - (bookingSelected - itemSelected));
        message(`Only ${formatQty(allowed)} pcs remain to be selected for this booking.`, true);
      }
      if (addSelectedButton) addSelectedButton.disabled = selectedBatchIds.size === 0 || itemSelected <= 0 || batchWithQty !== selectedBatchIds.size || hasOverage;
      syncBookingDeliveryCounter();
      renderBatches();
    };

    const renderSelectedBatchLocations = () => {
      if (!locationResults) return;
      sourceByAllocation = new Map();
      if (!selectedBatchIds.size) {
        locationResults.innerHTML = '<div class="transfer-selector-empty compact"><strong>Select one or more Batches.</strong><span>Exact Locations and available quantities will appear here.</span></div>';
        updateLocationTotals();
        return;
      }
      locationResults.innerHTML = '';
      selectedBatchIds.forEach((inventoryId) => {
        const batch = batchOptions.get(String(inventoryId));
        const rows = locationRowsByBatch.get(String(inventoryId)) || [];
        const existing = cart.get(String(inventoryId));
        const existingBySource = new Map((existing?.sources || []).map((source) => [String(source.allocation_id), intValue(source.quantity)]));
        const temp = tempSourceQtyByBatch.get(String(inventoryId));
        const section = document.createElement('article');
        section.className = 'transfer-threecol-batch-location';
        section.dataset.batchLocationGroup = String(inventoryId);
        const locationHtml = rows.map((source) => {
          sourceByAllocation.set(String(source.allocation_id), source);
          // Once edited, a missing allocation in the draft means the operator cleared it.
          const qty = (temp ?? existingBySource).get(String(source.allocation_id)) || 0;
          return `<div class="transfer-threecol-location-row${qty ? ' selected' : ''}">
            <div class="transfer-threecol-location-name"><strong>${escapeHtml(locationDisplay(source))}</strong></div><span class="transfer-location-available">${formatQty(source.available_qty)}</span>
            <label class="transfer-threecol-location-input"><span>Quantity</span><input class="quantity-manual" type="text" inputmode="numeric" pattern="[0-9]*" id="transferLocationQty-${escapeHtml(source.allocation_id)}" aria-label="Quantity · ${escapeHtml(batch?.batch)} · ${escapeHtml(locationDisplay(source))}" data-location-qty data-allocation-id="${escapeHtml(source.allocation_id)}" data-available="${escapeHtml(source.available_qty)}" value="${qty || ''}" placeholder="0"></label>
            <div class="transfer-threecol-location-remaining"><span>Remaining</span><strong data-location-remaining>${formatQty(intValue(source.available_qty) - qty)}</strong></div>
            <small class="quantity-overage-message" data-location-overage hidden></small>
          </div>`;
        }).join('');
        section.innerHTML = `<div class="transfer-location-header"><div class="transfer-threecol-batch-location-head"><div><span>BATCH</span><strong class="mono">${escapeHtml(batch ? batchLabel(batch) : '—')}</strong><small>EXP ${escapeHtml(batch?.exp_date || '—')} · MFG ${escapeHtml(batch?.mfg_date || '—')}</small></div><button type="button" class="btn btn-ghost transfer-remove-selected-batch">Remove</button></div>
          <div class="transfer-threecol-batch-live"><div><span>Available</span><strong>${formatQty(batch?.available_qty || 0)}</strong></div><div><span>Selected</span><strong data-batch-selected-total>0</strong></div><div><span>Remaining</span><strong data-batch-remaining-total>${formatQty(batch?.available_qty || 0)}</strong></div><div><span>Locations</span><strong data-batch-location-count>0</strong></div></div>
          <div class="transfer-location-labels"><span>Location</span><span>Available</span><span>Quantity</span><span>Remaining</span></div>
          </div>
          <small class="quantity-overage-message" data-batch-overage hidden></small>
          <div class="transfer-threecol-location-list">${locationHtml || '<div class="transfer-selector-empty compact"><strong>No transferable Locations.</strong><span>Remove this Batch and choose another.</span></div>'}</div>`;
        section.querySelector('.transfer-remove-selected-batch')?.addEventListener('click', async () => {
          selectedBatchIds.delete(String(inventoryId));
          tempSourceQtyByBatch.delete(String(inventoryId));
          locationRowsByBatch.delete(String(inventoryId));
          renderBatches();
          await loadSelectedBatchLocations();
        });
        section.querySelectorAll('[data-location-qty]').forEach((input) => {
          input.addEventListener('input', updateLocationTotals);
        });
        locationResults.appendChild(section);
      });
      updateLocationTotals();
    };

    const loadSelectedBatchLocations = async () => {
      captureLocationInputs();
      locationController?.abort();
      if (locationResults.querySelector('[data-batch-location-group]')) locationScroll = locationResults.scrollTop;
      if (!selectedItem || !selectedBatchIds.size) {
        locationScroll = 0;
        locationRowsByBatch = new Map();
        renderSelectedBatchLocations();
        return;
      }
      const ids = Array.from(selectedBatchIds);
      locationResults.innerHTML = window.ApexModuleLoading?.localCard('Locations',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Loading exact Locations…</span></div>';
      const controller = locationController = new AbortController();
      if (addSelectedButton) addSelectedButton.disabled = true;
      try {
        // The existing lookup accepts up to 20 batch IDs per request, with all locations.
        const rows = new Map();
        for (let start = 0; start < ids.length; start += 20) {
          const chunk = ids.slice(start, start + 20);
          const response = await fetch(`${batchLocationsUrl}?inventory_ids=${encodeURIComponent(chunk.join(','))}&destination_type=${encodeURIComponent(stockDestinationParam())}`, { headers: { Accept: 'application/json' }, signal: controller.signal });
          const data = await responsePayload(response);
          if (controller.signal.aborted) return;
          if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load Locations.');
          chunk.forEach(id => rows.set(String(id), data.results?.[String(id)] || []));
        }
        locationRowsByBatch = rows;
        renderSelectedBatchLocations();
        locationResults.scrollTop = locationScroll;
      } catch (error) {
        if (controller.signal.aborted || error.name === 'AbortError') return;
        locationResults.innerHTML = `<div class="transfer-selector-empty compact"><strong>Unable to load Locations.</strong><span>${escapeHtml(error.message)}</span></div>`;
        if (addSelectedButton) addSelectedButton.disabled = true;
      }
    };

    const chooseItem = async (entry) => {
      if (selectedItem && String(selectedItem.item_id) !== String(entry.item_id)) {
        return message('Add or cancel the current Item before selecting another Item.', true);
      }
      selectedItem = entry;
      editingItemId = itemSelectedQtyInDraft(entry.item_id) > 0 ? String(entry.item_id) : null;
      selectedBatchIds = new Set(Array.from(cart.values()).filter((group) => String(group.item_id) === String(entry.item_id)).map((group) => String(group.inventory_id)));
      locationRowsByBatch = new Map();
      tempSourceQtyByBatch = new Map();
      sourceByAllocation = new Map();
      renderSelectedItemContext();
      if (!bookingDeliveryMode && appliedItems) renderItemResults();
      await loadBatches({ restoreLocations: selectedBatchIds.size > 0 });
      message('');
    };

    const beginEditItem = async (itemId, { returnToReview = false } = {}) => {
      const groups = Array.from(cart.values()).filter((group) => String(group.item_id) === String(itemId));
      if (!groups.length) return;
      returnToReviewAfterEdit = Boolean(returnToReview);
      const first = groups[0];
      goToWorkflowStep(logicalStockStep());
      selectedItem = {
        item_id: first.item_id,
        item_code: first.item_code,
        nupco_code: first.nupco_code,
        item_name: first.item_name,
        available_qty: first.item_available_qty || groups.reduce((sum, row) => sum + intValue(row.quantity), 0),
        item_available_qty: first.item_available_qty || groups.reduce((sum, row) => sum + intValue(row.quantity), 0),
      };
      editingItemId = String(first.item_id);
      selectedBatchIds = new Set(groups.map((group) => String(group.inventory_id)));
      tempSourceQtyByBatch = new Map(groups.map((group) => [String(group.inventory_id), new Map((group.sources || []).map((source) => [String(source.allocation_id), intValue(source.quantity)]))]));
      renderSelectedItemContext();
      await loadBatches({ restoreLocations: true });
      document.getElementById('transferThreeColumnSelector')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    const removeDraftItem = (itemId) => {
      Array.from(cart.entries()).forEach(([key, group]) => { if (String(group.item_id) === String(itemId)) cart.delete(key); });
      if (String(editingItemId || '') === String(itemId)) resetActiveItem();
      if (String(selectedReviewItemId || '') === String(itemId)) selectedReviewItemId = null;
      updateSummary();
      renderReviewColumns();
      if (!bookingDeliveryMode && appliedItems) renderItemResults();
      syncBookingDeliveryCounter();
      if (!cart.size && currentWorkflowStep > logicalStockStep()) goToWorkflowStep(logicalStockStep());
    };

    const addSelectedBatches = () => {
      if (!selectedItem || !selectedBatchIds.size) return message('Select at least one Batch first.', true);
      updateLocationTotals();
      if (addSelectedButton?.disabled) return message('Enter a valid quantity for every selected Batch and fix any negative Remaining values.', true);
      const newGroups = [];
      for (const inventoryId of selectedBatchIds) {
        const batch = batchOptions.get(String(inventoryId));
        const sourceQty = tempSourceQtyByBatch.get(String(inventoryId)) || new Map();
        const sources = [];
        sourceQty.forEach((qty, allocationId) => {
          const source = sourceByAllocation.get(String(allocationId)) || (locationRowsByBatch.get(String(inventoryId)) || []).find((row) => String(row.allocation_id) === String(allocationId));
          if (source && intValue(qty) > 0) sources.push({ ...source, quantity: intValue(qty) });
        });
        if (!sources.length) return message(`Batch ${batch?.batch || 'selected'}: enter Quantity for at least one Location.`, true);
        const quantity = sources.reduce((sum, source) => sum + intValue(source.quantity), 0);
        if (quantity > intValue(batch?.available_qty)) return message(`Batch ${batch?.batch || ''} exceeds its available quantity.`, true);
        newGroups.push({
          inventory_id: batch.inventory_id,
          inventory_ref: batch.inventory_ref,
          item_id: batch.item_id,
          item_code: selectedItem.item_code,
          flavour: batch.flavour, physical_code: batch.item_code,
          nupco_code: batch.nupco_code,
          item_name: selectedItem.item_name,
          item_available_qty: selectedItem.available_qty,
          batch: batch.batch,
          mfg_date: batch.mfg_date,
          exp_date: batch.exp_date,
          quantity,
          sources,
        });
      }
      const itemId = String(selectedItem.item_id);
      const itemName = selectedItem.item_name;
      const wasEditing = Boolean(editingItemId);
      const returnToReview = wasEditing && returnToReviewAfterEdit;
      Array.from(cart.entries()).forEach(([key, group]) => { if (String(group.item_id) === itemId) cart.delete(key); });
      newGroups.forEach((group) => cart.set(String(group.inventory_id), group));
      const total = newGroups.reduce((sum, group) => sum + intValue(group.quantity), 0);
      resetActiveItem({ keepMessage: true });
      returnToReviewAfterEdit = false;
      updateSummary();
      if (appliedItems) renderItemResults();
      message(`${itemName} ${wasEditing ? 'updated' : 'added'} in this Transfer draft: ${newGroups.length} Batch${newGroups.length === 1 ? '' : 'es'}, ${formatQty(total)} units. No Inventory has moved yet.`);
      if (returnToReview) {
        selectedReviewItemId = itemId;
        goToWorkflowStep(logicalReviewStep());
      } else {
        step2Selected?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    };

    const reviewBatchCardsHtml = (item) => item.batches.map((batch) => `<article class="transfer-review-batch-card"><div class="transfer-review-batch-head"><span><small>BATCH</small><strong class="mono">${escapeHtml(batchLabel(batch))}</strong></span><b>${formatQty(batch.quantity)} pcs</b></div><small class="transfer-batch-dates">MFG ${escapeHtml(batch.mfg_date || '—')} · EXP ${escapeHtml(batch.exp_date || '—')}</small><div class="transfer-review-location-list">${sourceRowsHtml(batch.sources)}</div></article>`).join('');

    function renderReviewColumns() {
      if (!reviewItemList || !reviewDetail) return;
      const grouped = groupsByItem();
      const items = Array.from(grouped.values());
      if (!items.length) {
        reviewItemList.innerHTML = '<div class="transfer-selector-empty compact"><strong>No Transfer Items.</strong><span>Return to Step 2 and add stock.</span></div>';
        reviewDetail.innerHTML = '<div class="transfer-selector-empty compact"><strong>Nothing to review.</strong></div>';
        setText('transferReviewItemCount', '0 Items');
        return;
      }
      if (!selectedReviewItemId || !grouped.has(String(selectedReviewItemId))) selectedReviewItemId = String(items[0].item_id);
      setText('transferReviewItemCount', `${items.length} Item${items.length === 1 ? '' : 's'}`);
      reviewItemList.innerHTML = items.map((item) => {
        const total = item.batches.reduce((sum, batch) => sum + intValue(batch.quantity), 0);
        const active = String(item.item_id) === String(selectedReviewItemId);
        return `<button type="button" class="transfer-review-item-option${active ? ' active' : ''}" data-review-item="${escapeHtml(item.item_id)}"><span><strong>${escapeHtml(item.item_name)}</strong><small>${escapeHtml(item.item_code)} · ${item.batches.length} Batch${item.batches.length === 1 ? '' : 'es'}</small></span><b>${formatQty(total)} pcs</b></button>`;
      }).join('');
      reviewItemList.querySelectorAll('[data-review-item]').forEach((button) => button.addEventListener('click', () => { selectedReviewItemId = String(button.dataset.reviewItem); renderReviewColumns(); }));
      const item = grouped.get(String(selectedReviewItemId));
      const itemTotal = item.batches.reduce((sum, batch) => sum + intValue(batch.quantity), 0);
      setText('transferReviewSelectedLabel', `${item.item_name} · ${formatQty(itemTotal)} pcs`);
      const reviewActions = bookingPreallocated ? '<div class="transfer-review-selected-actions"><span class="status-badge">Pre-allocated / Locked</span></div>' : '<div class="transfer-review-selected-actions"><button type="button" class="btn btn-ghost" data-review-edit>Edit</button><button type="button" class="btn btn-ghost" data-review-remove>Remove</button></div>';
      reviewDetail.innerHTML = `<div class="transfer-review-selected-head"><div><span class="transfer-cart-label">ITEM</span><strong>${escapeHtml(item.item_name)}</strong><small>${escapeHtml(item.item_code)}${item.nupco_code ? ` · NUPCO ${escapeHtml(item.nupco_code)}` : ''}</small></div>${reviewActions}</div><div class="transfer-review-batch-grid">${reviewBatchCardsHtml(item)}</div>`;
      if (!bookingPreallocated) {
        reviewDetail.querySelector('[data-review-edit]')?.addEventListener('click', () => beginEditItem(item.item_id, { returnToReview: true }));
        reviewDetail.querySelector('[data-review-remove]')?.addEventListener('click', () => removeDraftItem(item.item_id));
      }
      updateReviewTotalsOnly();
      renderReplacementReferenceSections();
    }

    const updateReviewTotalsOnly = () => {
      const t = totals();
      setText('transferReviewTotalItems', t.items.toLocaleString());
      setText('transferReviewTotalBatches', t.batches.toLocaleString());
      setText('transferReviewTotalLocations', t.locations.toLocaleString());
      setText('transferReviewTotalQty', `${formatQty(t.total)} pcs`);
    };

    function renderFinalSummary() {
      updateSummary();
      serializeCart();
      if (!bookingDeliveryMode) window.ApexTransferVerification?.review(document.getElementById('transferVerificationReview'),prepare,new FormData(form));
      if (finalReview) finalReview.innerHTML = Array.from(groupsByItem().values()).map(finalItemHtml).join('');
      renderReplacementReferenceSections();
    }

    const restoreInitialCart = () => {
      let rows = [];
      try { rows = JSON.parse(initialNode?.textContent || '[]'); } catch (_) { rows = []; }
      const groups = new Map();
      rows.forEach((row) => {
        if (!row.inventory_id || !row.allocation_id) return;
        const key = String(row.inventory_id);
        if (!groups.has(key)) groups.set(key, {
          inventory_id: row.inventory_id,
          inventory_ref: row.inventory_ref,
          item_id: row.item_id,
          item_code: row.base_code || row.item_code,
          flavour: row.flavour, physical_code: row.item_code,
          nupco_code: row.nupco_code,
          item_name: row.base_name || row.item_name,
          item_available_qty: row.item_available_qty,
          batch: row.batch,
          mfg_date: row.mfg_date,
          exp_date: row.exp_date,
          quantity: 0,
          sources: [],
        });
        const group = groups.get(key);
        const qty = intValue(row.quantity);
        group.quantity += qty;
        group.sources.push({
          allocation_id: row.allocation_id,
          inventory_id: row.inventory_id,
          location_id: row.location_id,
          main_location: row.main_location,
          warehouse_code: row.warehouse_code,
          rack: row.rack,
          level: row.level,
          location: row.location,
          available_qty: row.available_qty,
          allocation_references: row.allocation_references || [],
          quantity: qty,
        });
      });
      groups.forEach((group, key) => cart.set(key, group));
      updateSummary();
    };

    const restoreInitialOriginals = () => {
      let rows = [];
      try { rows = JSON.parse(initialOriginalNode?.textContent || '[]'); } catch (_) { rows = []; }
      rows.forEach((row) => {
        const itemId = intValue(row.item_id);
        if (itemId <= 0) return;
        replacementOriginals.set(String(itemId), {
          purchase_order_id: row.purchase_order_id || null,
          purchase_order_line_id: row.purchase_order_line_id || null,
          item_id: itemId,
          item_ref: row.item_ref || '',
          po_ref: row.po_ref || '',
          item_code: row.item_code || '',
          nupco_code: row.nupco_code || '',
          item_name: row.item_name || '',
          item_type: row.item_type || 'NA',
          reference_qty: row.reference_qty || '',
        });
      });
      renderOriginalSelections();
    };

    originalSearch?.addEventListener('input', draftOriginal);
    ApexEnter.bind(originalSearch, commitOriginal);
    ApexEnter.bind(originalSupplierFilter, searchOriginalSuppliers);
    ApexEnter.bind(originalItemTypeFilter, commitOriginal);
    originalItemTypeFilter?.addEventListener('change', draftOriginal);
    originalSupplierFilter?.addEventListener('input', () => {
      originalSupplierController?.abort();
      if (originalSupplierFilter.value.trim() !== selectedOriginalSupplierName) { selectedOriginalSupplierName = ''; selectedOriginalSupplierId = 0; }
      if(originalSupplierResults){originalSupplierResults.hidden=true;originalSupplierResults.innerHTML='';}
    });
    originalClearFilters?.addEventListener('click', () => {
      selectedOriginalSupplierName = '';
      selectedOriginalSupplierId = 0;
      if (originalSupplierFilter) originalSupplierFilter.value = '';
      if (originalItemTypeFilter) originalItemTypeFilter.value = '';
      if (originalSearch) originalSearch.value = '';
      if (originalSupplierResults) { originalSupplierResults.hidden = true; originalSupplierResults.innerHTML = ''; }
      originalPage = 1;
      showInitialOriginalSearchState();
    });
    originalPrev?.addEventListener('click', () => { if (originalPage > 1) searchOriginalPoItems(originalPage - 1); });
    originalNext?.addEventListener('click', () => { searchOriginalPoItems(originalPage + 1); });
    originalBack?.addEventListener('click', () => goToWorkflowStep(1));
    originalContinue?.addEventListener('click', () => {
      if (!originalSelectionValid()) {
        if (originalMessage) { originalMessage.textContent = 'Select at least one Original Item and enter a positive whole-number Reference Quantity for every selected Item.'; originalMessage.hidden = false; originalMessage.classList.add('error'); }
        return;
      }
      if (originalMessage) { originalMessage.hidden = true; originalMessage.textContent = ''; originalMessage.classList.remove('error'); }
      serializeOriginalReferences();
      goToWorkflowStep(3);
    });

    itemSearch?.addEventListener('input', draftItems);
    if (itemSearchButton) {itemSearchButton.hidden=false;itemSearchButton.dataset.enterProxy='';}
    ApexEnter.bind(itemSearch, commitItems);
    ApexEnter.bind(supplierFilter, searchSuppliers);
    ApexEnter.bind(itemTypeFilter, commitItems);
    itemTypeFilter?.addEventListener('change', draftItems);
    supplierFilter?.addEventListener('input', () => {
      supplierController?.abort();
      if (supplierFilter.value.trim() !== selectedSupplierName) { selectedSupplierName = ''; selectedSupplierId = 0; }
      if(supplierResults){supplierResults.hidden=true;supplierResults.innerHTML='';}
    });
    clearFilters?.addEventListener('click', () => {
      selectedSupplierName = '';
      selectedSupplierId = 0;
      if (supplierFilter) supplierFilter.value = '';
      if (itemTypeFilter) itemTypeFilter.value = '';
      if (itemSearch) itemSearch.value = '';
      if (supplierResults) { supplierResults.hidden = true; supplierResults.innerHTML = ''; }
      itemPage = 1;
      showInitialItemSearchState();
    });
    itemPrev?.addEventListener('click', () => { if (itemPage > 1) searchItems(itemPage - 1); });
    itemNext?.addEventListener('click', () => { searchItems(itemPage + 1); });
    selectorCancel?.addEventListener('click', () => { returnToReviewAfterEdit = false; resetActiveItem(); if (appliedItems) renderItemResults(); message('Current unfinished Item was cancelled. Existing Transfer Items are unchanged.'); });
    addSelectedButton?.addEventListener('click', addSelectedBatches);
    addAnother?.addEventListener('click', () => {
      if (selectedItem) return message('Add or cancel the current Item first.', true);
      if (itemSearch) itemSearch.value = '';
      showInitialItemSearchState();
      itemSearch?.focus();
      document.getElementById('transferThreeColumnSelector')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    const detailFields = [destinationTypeField, destinationNameField, form.querySelector('[name="transfer_date"]')].filter(Boolean);
    detailFields.forEach((field) => {
      field.addEventListener('input', () => { refreshDetailsContinue(); updateSummary(); });
      field.addEventListener('change', () => { refreshDetailsContinue(); updateSummary(); });
    });
    form.querySelector('[name="external_reference"]')?.addEventListener('input', updateSummary);
    form.querySelector('[name="remarks"]')?.addEventListener('input', updateSummary);

    let lastModeChoice = replacementModeValue();
    replacementRadios.forEach((radio) => radio.addEventListener('change', async () => {
      const nextMode = replacementModeValue();
      const hasDraft = cart.size > 0 || replacementOriginals.size > 0 || Boolean(selectedItem);
      if (lastModeChoice && nextMode !== lastModeChoice && hasDraft) {
        const ok = await window.erpConfirm({title:'Change Replacement Type?',message:'Changing Replacement type will clear the current Transfer Item / Original reference draft.',confirmText:'Change Type',cancelText:'Keep Current Type'});
        if (!ok) {
          replacementRadios.forEach((node) => { node.checked = node.value === lastModeChoice; });
          refreshDetailsContinue();
          syncProgressForMode();
          return;
        }
        cart.clear();
        replacementOriginals.clear();
        resetActiveItem({ keepMessage: true });
        selectedReviewItemId = null;
        renderOriginalSelections();
        updateSummary();
      }
      lastModeChoice = nextMode;
      refreshDetailsContinue();
      syncProgressForMode();
      updateSummary();
      if (currentWorkflowStep > 1) goToWorkflowStep(1, { scroll: false });
    }));


    let lastDestinationType = destinationTypeField?.value || '';
    destinationTypeField?.addEventListener('change', () => {
      const next = destinationTypeField.value || '';
      const specialChanged = (lastDestinationType === SPECIAL_DESTINATION) !== (next === SPECIAL_DESTINATION);
      if (specialChanged && (cart.size || selectedItem || replacementOriginals.size)) {
        cart.clear(); replacementOriginals.clear(); resetActiveItem({ keepMessage: true }); renderOriginalSelections(); updateSummary();
      }
      lastDestinationType = next;
      syncSpecialDestinationFields();
      showInitialOriginalSearchState();
      showInitialItemSearchState();
    });

    const continueDetails = async () => {
      if (validatingDetails) return;
      if (detailsMessage) { detailsMessage.hidden = true; detailsMessage.textContent = ''; detailsMessage.classList.remove('error'); }
      if (!validateDetails()) return;
      if (form.dataset.deliveryDetailsUrl && headerSignature() !== validatedHeaderSignature) {
        validatingDetails = true;
        if (detailsContinue) { detailsContinue.disabled = true; detailsContinue.textContent = 'Validating…'; }
        try {
          const response = await fetch(form.dataset.deliveryDetailsUrl, { method:'POST', credentials:'same-origin', cache:'no-store',
            headers:{ Accept:'application/json', 'X-Requested-With':'XMLHttpRequest', 'X-CSRFToken':csrfToken }, body:new FormData(form) });
          const data = await responsePayload(response);
          if (!response.ok || data.ok !== true || data.step !== 2 || !data.delivery_context) {
            if (data.field_errors) showDetailErrors(data.field_errors);
            throw new Error(data.message || `Transfer Details could not be validated (HTTP ${response.status}).`);
          }
          for (const [key,value] of Object.entries(data.values || {})) { const field = form.querySelector(`[name="${key}"]`); if (field && field.type !== 'radio') field.value = value; }
          form.querySelector('[name="delivery_context"]').value = data.delivery_context;
          const label = document.querySelector('[data-transfer-delivery-location]'); if (label) label.textContent = data.values.destination_name;
        } catch (error) {
          if (detailsMessage) { detailsMessage.hidden = false; detailsMessage.classList.add('error'); detailsMessage.textContent = error.message || 'Transfer draft could not be initialized. Your entries have been preserved.'; }
          return;
        } finally {
          validatingDetails = false;
          if (detailsContinue) { detailsContinue.disabled = false; detailsContinue.textContent = 'Continue'; }
        }
      }
      validatedHeaderSignature = headerSignature();
      form.dataset.step1Complete = 'true';
      if (bookingPreallocated) {
        if (!approvedAllocationComplete()) { if (detailsMessage) { detailsMessage.textContent = 'The linked Batch Allocation is incomplete. Return to the request and review its approved stock allocation.'; detailsMessage.hidden = false; detailsMessage.classList.add('error'); } return; }
        selectedReviewItemId = String(Array.from(groupsByItem().keys())[0]);
        goToWorkflowStep(2);
      } else if (isReplacementMode()) {
        setText('transferOriginalDestination', form.querySelector('[name="destination_name"]')?.value.trim() || '—');
        goToWorkflowStep(2);
      } else {
        goToWorkflowStep(2);
      }
    };
    detailsContinue?.addEventListener('click', continueDetails);
    itemsBack?.addEventListener('click', () => goToWorkflowStep(replacementWizard() ? 2 : 1));
    continueReview?.addEventListener('click', () => {
      if (selectedItem) return message('Add or cancel the current Item before continuing to Review.', true);
      if (!cart.size) return message('Add at least one Transfer Item before continuing.', true);
      message('');
      selectedReviewItemId = selectedReviewItemId && groupsByItem().has(String(selectedReviewItemId)) ? selectedReviewItemId : String(Array.from(groupsByItem().keys())[0]);
      goToWorkflowStep(logicalReviewStep());
    });
    reviewBack?.addEventListener('click', () => goToWorkflowStep(logicalStockStep()));
    continueConfirmation?.addEventListener('click', () => { if (!cart.size) return goToWorkflowStep(logicalStockStep()); goToWorkflowStep(logicalConfirmStep()); });
    confirmBack?.addEventListener('click', () => goToWorkflowStep(logicalReviewStep()));
    form.querySelectorAll('[data-edit-workflow-step]').forEach((button) => button.addEventListener('click', () => goToWorkflowStep(Number(button.dataset.editWorkflowStep || 1))));

    const confirmTransfer = async () => {
      if (submitting) return;
      if (currentWorkflowStep !== logicalConfirmStep() || prepare.disabled) return;
      pageMessage('');
      serializeCart();
      if (!detailsAreValid()) { goToWorkflowStep(1); validateDetails(); return; }
      if (form.dataset.deliveryDetailsUrl && headerSignature() !== validatedHeaderSignature) { goToWorkflowStep(1); return pageMessage('Transfer Details changed. Press Continue to validate them before confirmation.', true); }
      if (replacementWizard() && !originalSelectionValid()) { goToWorkflowStep(2); return pageMessage('Select at least one valid Original Item before confirming Replacement Delivery.', true); }
      serializeOriginalReferences();
      if (!cart.size) { goToWorkflowStep(logicalStockStep()); return pageMessage('At least one Transfer Item is required.', true); }
      const t = totals();
      if (t.total <= 0) return pageMessage('Transfer quantity must be greater than zero.', true);
      if (bookingDeliveryQty > 0 && t.total !== bookingDeliveryQty) {
        return pageMessage(`Transfer quantity must equal the required Delivery Quantity exactly (${formatQty(bookingDeliveryQty)} pcs).`, true);
      }
      const submission = new FormData(form);
      if(prepare.dataset.verificationKey) submission.set('verification_key', prepare.dataset.verificationKey);
      submitting = true;
      let committed = false;
      prepare.disabled = true;
      prepare.textContent = isReplacementMode() ? 'Confirming Replacement…' : 'Confirming…';
      try {
        const response = await fetch(form.action || window.location.href, {
          method: 'POST', credentials: 'same-origin', cache: 'no-store',
          headers: { Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': csrfToken },
          body: submission,
        });
        const contentType = response.headers.get('content-type') || '';
        const data = await responsePayload(response);
        if (!contentType.includes('application/json')) {
          throw new Error(data.message || `Transfer Out endpoint returned ${contentType || 'a non-JSON response'} (HTTP ${response.status}).`);
        }
        if (!response.ok || data.ok !== true) throw new Error(data.message || `Transfer Out could not be confirmed (HTTP ${response.status}).`);
        committed = true;
        pageMessage(data.message || 'Transfer Out confirmed successfully.');
        try { window.ApexWorkspaceStorage?.session?.setItem('erpTransferOutSuccess', data.message || 'Transfer Out confirmed successfully.'); } catch (_) { /* A toast cache cannot undo a committed delivery. */ }
        window.location.assign(data.redirect_url || form.action);
      } catch (error) {
        goToWorkflowStep(logicalConfirmStep(), { scroll: false });
        if (committed) pageMessage('Transfer Out was confirmed successfully. Use Back to return to the delivery list.');
        else pageMessage(error.message || 'Unable to create Transfer Out. No stock was deducted.', true);
        formMessage?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      } finally {
        submitting = committed;
        prepare.textContent = committed ? 'Transfer Out Confirmed' : bookingDeliveryQty > 0 ? 'Confirm Delivery / Transfer Out' : (isReplacementMode() ? 'Confirm Replacement Transfer Out' : 'Confirm Transfer Out');
        if (committed) prepare.disabled = true;
        else if (bookingDeliveryMode) syncBookingDeliveryCounter(); else if(!prepare.dataset.verificationKey) prepare.disabled = false;
      }
    };
    prepare?.addEventListener('click', confirmTransfer);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (currentWorkflowStep === 1) continueDetails();
      else if (currentWorkflowStep === logicalConfirmStep()) confirmTransfer();
      else pageMessage('Review the allocated stock and continue to the final Confirm step. Inventory has not moved.');
    });

    const loadBookingDeliveryItem = async () => {
      if (!bookingDeliveryMode || !itemLookupUrl) return;
      if (itemStatus) itemStatus.textContent = 'Loading booked Item stock…';
      try {
        const response = await fetch(itemLookupUrl, { headers: { Accept: 'application/json' } });
        const data = await responsePayload(response);
        if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load booked Item stock.');
        const entry = (data.results || []).find((row) => Number(row.item_id) === bookingItemId) || (data.results || [])[0];
        if (!entry) {
          message('No transferable stock is currently available for the booked Item.', true);
          syncBookingDeliveryCounter();
          return;
        }
        await chooseItem(entry);
        if (itemStatus) itemStatus.textContent = `Booked Item locked: ${entry.item_name}`;
      } catch (error) {
        message(error.message || 'Unable to load booked Item stock.', true);
      }
    };

    restoreInitialOriginals();
    restoreInitialCart();
    refreshDetailsContinue();
    syncSpecialDestinationFields();
    syncProgressForMode();
    resetActiveItem({ keepMessage: true });
    if (bookingPreallocated) {
      replacementRadios.forEach(radio => { radio.disabled = true; });
      const lockedMode = document.createElement('input'); lockedMode.type='hidden'; lockedMode.name='replacement_mode'; lockedMode.value=replacementModeValue(); form.appendChild(lockedMode);
      if (replacementChoice) replacementChoice.hidden = true;
      if (destinationTypeField) { const lockedDestination = document.createElement('input'); lockedDestination.type='hidden'; lockedDestination.name='destination_type'; lockedDestination.value=destinationTypeField.value; form.appendChild(lockedDestination); destinationTypeField.disabled=true; }
      if (destinationNameField) destinationNameField.readOnly = form.dataset.deliveryDestinationLocked !== 'false';
      const reference = form.querySelector('[name="external_reference"]'); if (reference) reference.readOnly=true;
      const selector = document.getElementById('transferThreeColumnSelector'); if (selector) selector.hidden=true;
      if (detailsAreValid() && approvedAllocationComplete() && form.dataset.bookingInitialStep === '2') {
        validatedHeaderSignature = headerSignature(); form.dataset.step1Complete = 'true'; goToWorkflowStep(2, { scroll: false });
      } else {
        goToWorkflowStep(1, { scroll: false });
        if (!detailsAreValid()) validateDetails({ focus:false });
        else if (!approvedAllocationComplete() && detailsMessage) { detailsMessage.hidden=false; detailsMessage.classList.add('error'); detailsMessage.textContent='The approved stock allocation is incomplete. Return to the request to correct its stock allocation.'; }
      }
    }
    else if (cart.size && detailsAreValid() && (!isReplacementMode() || originalSelectionValid())) goToWorkflowStep(logicalConfirmStep(), { scroll: false });
    else if (bookingDeliveryMode && form.dataset.bookingInitialStep === '2' && detailsAreValid()) goToWorkflowStep(2, { scroll: false });
    else goToWorkflowStep(1, { scroll: false });
    if (bookingDeliveryMode && !bookingPreallocated) loadBookingDeliveryItem(); else if (!bookingDeliveryMode) showInitialItemSearchState();
    syncBookingDeliveryCounter();
  }


  function initTransferReturn() {
    const form = document.getElementById('transferReturnForm');
    if (!form) return;

    const groupsNode = document.getElementById('transferReturnGroups');
    const payloadInput = document.getElementById('transferReturnPayload');
    const stockCards = document.getElementById('transferReturnStockCards');
    const stockMessage = document.getElementById('transferReturnStockMessage');
    const locationGroups = document.getElementById('transferReturnLocationGroups');
    const locationMessage = document.getElementById('transferReturnLocationMessage');
    const reviewList = document.getElementById('transferReturnReview');
    const reviewMessage = document.getElementById('transferReturnReviewMessage');
    const formMessage = document.getElementById('transferReturnFormMessage');
    const reasonInput = document.getElementById('transferReturnReason');
    const passwordInput = document.getElementById('transferReturnPassword');
    const passwordError = document.getElementById('transferReturnPasswordError');
    const coveragePayload = document.getElementById('transferReturnCoveragePayload');
    const coverageReason = document.getElementById('transferReturnCoverageReason');
    const coverageMessage = document.getElementById('transferReturnCoverageMessage');
    const coverageConfirm = document.getElementById('transferReturnCoverageConfirm');
    const coverageRows = [...form.querySelectorAll('[data-return-coverage-row]')];
    const continueLocations = document.getElementById('transferReturnContinueLocations');
    const locationsBack = document.getElementById('transferReturnLocationsBack');
    const continueReview = document.getElementById('transferReturnContinueReview');
    const reviewBack = document.getElementById('transferReturnReviewBack');
    const continueConfirm = document.getElementById('transferReturnContinueConfirm');
    const confirmBack = document.getElementById('transferReturnConfirmBack');
    const submit = document.getElementById('submitTransferReturn');
    const locationLookupUrl = form.dataset.locationLookupUrl;
    const authorizeUrl = form.dataset.authorizeUrl;
    const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
    const requestIdInput = document.getElementById('transferReturnRequestId');
    const requestStorageKey = form.dataset.requestStorageKey;
    try {
      const pending = JSON.parse(window.ApexWorkspaceStorage.session.getItem(requestStorageKey) || 'null');
      if(pending?.id){
        requestIdInput.value=pending.id;
        if(pending.payload)payloadInput.value=pending.payload;
        if(pending.reason)reasonInput.value=pending.reason;
        fetch(`${form.dataset.requestStatusUrl}?${new URLSearchParams({request_id:pending.id})}`, {credentials:'same-origin'})
          .then(r=>r.json()).then(data=>{if(data.ok && data.confirmed){
            window.ApexWorkspaceStorage.session.removeItem(requestStorageKey);
            window.ApexWorkspaceStorage.session.setItem('erpTransferOutSuccess', `${data.return_ref} was already confirmed. No duplicate Return was created.`);
            window.location.assign(data.redirect_url);
          }}).catch(()=>{});
      }
    }catch(error){submit.disabled=true;formMessage.hidden=false;formMessage.textContent='Return request recovery is unavailable. Resolve the saved request with Admin before repeating it.';return;}


    let baseGroups = [];
    try { baseGroups = JSON.parse(groupsNode?.textContent || '[]'); } catch (_) { baseGroups = []; }
    const baseById = new Map(baseGroups.map((group) => [Number(group.inventory_id), group]));
    const selections = new Map();
    let currentStep = 1;
    let submitting = false;
    let authorizing = false;
    let passwordAuthorized = false;

    const message = (element, text = '', isError = false) => {
      if (!element) return;
      element.textContent = text;
      element.hidden = !text;
      element.classList.toggle('error', Boolean(text && isError));
      element.classList.toggle('is-invalid', Boolean(text && isError));
      element.classList.toggle('is-valid', Boolean(text && !isError));
    };

    const setPasswordError = (text = '') => {
      if (passwordError) {
        passwordError.textContent = text;
        passwordError.hidden = !text;
      }
      passwordInput?.classList.toggle('input-error', Boolean(text));
      passwordInput?.setAttribute('aria-invalid', text ? 'true' : 'false');
    };

    const csrfValue = () => form.querySelector('input[name="csrf_token"]')?.value || csrfToken || '';

    // Optional original-coverage corrections are separate from physical return
    // quantities. Nothing is preselected or inferred from a return ratio.
    const coverageState = (report = false) => {
      const selected = [], errors = [];
      for (const row of coverageRows) {
        const checked = row.querySelector('[data-return-coverage-select]').checked;
        const input = row.querySelector('[data-return-coverage-qty]');
        const hint = row.querySelector('[data-return-coverage-error]');
        input.disabled = !checked;
        let error = '';
        if (checked) {
          const raw = input.value.trim(), maximum = BigInt(row.dataset.remaining || '0');
          if (!/^[0-9]+$/.test(raw) || BigInt(raw) < 1n || BigInt(raw) > maximum) {
            error = `Enter a whole original quantity from 1 to ${maximum.toLocaleString('en-US')}.`;
            errors.push(error);
          } else selected.push({row, quantity: BigInt(raw).toString(), identity: row.dataset.coverageId
              ? {coverage_id: row.dataset.coverageId} : {reconciliation_coverage_id: row.dataset.reconciliationCoverageId}});
        }
        input.setAttribute('aria-invalid', error ? 'true' : 'false');
        hint.textContent = error; hint.hidden = !error || !report;
      }
      const anySelected = coverageRows.some(row => row.querySelector('[data-return-coverage-select]').checked);
      if (coverageReason) coverageReason.required = anySelected;
      if (anySelected && !coverageReason?.value.trim()) errors.push('Enter the reason for the authorized original coverage correction.');
      if (coveragePayload) coveragePayload.value = JSON.stringify(selected.map(value => ({...value.identity, released_qty: value.quantity})));
      if (report) message(coverageMessage, errors.length ? errors.join(' ') : '', errors.length > 0);
      if (coverageConfirm) {
        coverageConfirm.replaceChildren();
        const title = document.createElement('strong');
        title.textContent = anySelected ? 'Original coverage corrections' : 'Original coverage: unchanged.';
        coverageConfirm.append(title);
        for (const value of selected) {
          const item = document.createElement('p');
          item.textContent = `${value.row.dataset.sourceRef} · ${value.row.dataset.itemName}: release ${BigInt(value.quantity).toLocaleString('en-US')} original units.`;
          coverageConfirm.append(item);
        }
        if (anySelected && coverageReason?.value.trim()) {
          const reason = document.createElement('p');reason.textContent = `Correction reason: ${coverageReason.value.trim()}`;coverageConfirm.append(reason);
        }
      }
      return errors.length === 0;
    };
    try {
      const restored = JSON.parse(coveragePayload?.value || '[]');
      for (const value of Array.isArray(restored) ? restored : []) {
        const row = coverageRows.find(row => value.coverage_id ? row.dataset.coverageId === String(value.coverage_id)
          : value.reconciliation_coverage_id && row.dataset.reconciliationCoverageId === String(value.reconciliation_coverage_id));
        if (row) {row.querySelector('[data-return-coverage-select]').checked = true;row.querySelector('[data-return-coverage-qty]').value = String(value.released_qty || '');}
      }
    } catch (_) { /* Invalid submitted values must be selected again. */ }
    for (const row of coverageRows) {
      row.querySelector('[data-return-coverage-select]').addEventListener('change', () => {coverageState(false);message(coverageMessage, '');});
      row.querySelector('[data-return-coverage-qty]').addEventListener('input', () => {coverageState(false);message(coverageMessage, '');});
    }
    coverageReason?.addEventListener('input', () => {coverageState(false);message(coverageMessage, '');});
    coverageState(false);

    const selectedGroups = () => Array.from(selections.values()).filter((group) => intValue(group.return_qty) > 0);
    const totalReturnQty = () => selectedGroups().reduce((sum, group) => sum + intValue(group.return_qty), 0);
    const selectedLocationCount = () => selectedGroups().reduce((sum, group) => sum + (group.locations || []).filter((row) => intValue(row.quantity) > 0).length, 0);
    const selectedItemCount = () => new Set(selectedGroups().map((group) => String(group.item_id))).size;

    const serializePayload = () => selectedGroups().map((group) => ({
      inventory_id: Number(group.inventory_id),
      return_qty: intValue(group.return_qty),
      locations: (group.locations || []).filter((row) => intValue(row.quantity) > 0).map((row) => ({
        location_id: Number(row.location_id),
        quantity: intValue(row.quantity),
      })),
    }));

    const syncPayload = () => {
      if (payloadInput) payloadInput.value = JSON.stringify(serializePayload());
    };

    const refreshSummaries = () => {
      const groups = selectedGroups();
      const total = totalReturnQty();
      const locations = selectedLocationCount();
      setText('transferReturnStockSummary', `${groups.length} batch${groups.length === 1 ? '' : 'es'} · ${formatQty(total)} pcs`);
      setText('transferReturnLocationSummary', `${locations} location${locations === 1 ? '' : 's'} · ${formatQty(total)} pcs allocated`);
      setText('transferReturnReviewSummary', `${selectedItemCount()} item${selectedItemCount() === 1 ? '' : 's'} · ${formatQty(total)} pcs`);
      setText('transferReturnConfirmQty', `${formatQty(total)} pcs`);
      setText('transferReturnConfirmItems', selectedItemCount());
      setText('transferReturnConfirmLocations', locations);
      setText('transferReturnConfirmReason', reasonInput?.value.trim() || '—');
      coverageState(false);
      syncPayload();
    };

    const goToStep = (target, { scroll = true } = {}) => {
      const step = Math.min(4, Math.max(1, Number(target) || 1));
      currentStep = step;
      refreshSummaries();
      form.querySelectorAll('[data-return-step]').forEach((section) => {
        const number = Number(section.dataset.returnStep);
        section.hidden = number > step;
        const content = section.querySelector(`[data-return-step-content="${number}"]`);
        const summary = section.querySelector(`[data-return-step-summary="${number}"]`);
        if (content) content.hidden = number !== step;
        if (summary) summary.hidden = number >= step;
      });
      form.querySelectorAll('[data-return-indicator]').forEach((indicator) => {
        const number = Number(indicator.dataset.returnIndicator);
        indicator.classList.toggle('active', number === step);
        indicator.classList.toggle('complete', number < step);
      });
      if (scroll) document.getElementById(`transferReturnStep${step}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    const renderStockCards = () => {
      stockCards.innerHTML = '';
      if (!baseGroups.length) {
        stockCards.innerHTML = '<div class="transfer-selector-empty"><strong>No stock is returnable.</strong><span>This Transfer Out has no remaining quantity eligible for return.</span></div>';
        continueLocations.disabled = true;
        return;
      }
      baseGroups.forEach((base) => {
        const inventoryId = Number(base.inventory_id);
        const state = selections.get(inventoryId) || { ...base, return_qty: 0, locations: [] };
        selections.set(inventoryId, state);
        const card = document.createElement('article');
        card.className = `return-stock-card${intValue(state.return_qty) > 0 ? ' selected' : ''}`;
        card.dataset.inventoryId = String(inventoryId);
        const stillOut = intValue(base.returnable_qty) - Math.max(0, intValue(state.return_qty));
        card.innerHTML = `
          <div class="return-stock-head">
            <div><span class="transfer-cart-label">ITEM / BATCH</span><strong>${escapeHtml(base.item_name)} — ${escapeHtml(base.item_code)}</strong><small>Batch <span class="mono">${escapeHtml(base.batch)}</span>${base.inventory_ref ? ` · ${escapeHtml(base.inventory_ref)}` : ''}</small></div>
            <div class="return-stock-input"><label>Return Now</label><input class="form-control return-qty-input" type="number" min="0" max="${intValue(base.returnable_qty)}" step="1" inputmode="numeric" value="${intValue(state.return_qty) || ''}" placeholder="0"></div>
          </div>
          <div class="return-stock-live">
            <div><span>Transferred</span><strong>${formatQty(base.transferred_qty)} pcs</strong></div>
            <div><span>Previously Returned</span><strong>${formatQty(base.returned_qty)} pcs</strong></div>
            <div><span>Returnable</span><strong>${formatQty(base.returnable_qty)} pcs</strong></div>
            <div><span>Still Out After</span><strong data-still-out>${formatQty(stillOut)} pcs</strong></div>
          </div>
          <small class="quantity-overage-message" data-return-stock-overage hidden></small>
          <div class="return-stock-meta"><span>MFG <strong>${escapeHtml(base.mfg_date || '—')}</strong></span><span>EXP <strong>${escapeHtml(base.exp_date || '—')}</strong></span></div>`;
        const input = card.querySelector('.return-qty-input');
        input.addEventListener('wheel', (event) => event.currentTarget.blur(), { passive: true });
        input.addEventListener('input', () => {
          const raw = input.value.trim();
          let qty = raw === '' ? 0 : Number(raw);
          const max = intValue(base.returnable_qty);
          const validInteger = Number.isInteger(qty) && qty >= 0;
          state.return_qty = validInteger ? qty : -1;
          const remainingReturnable = validInteger ? max - qty : max;
          if (!validInteger) {
            input.classList.add('input-error');
            message(stockMessage, `Return quantity for ${base.item_code} / Batch ${base.batch} must be a whole number zero or greater.`, true);
          } else {
            if (qty === 0) state.locations = [];
            card.classList.toggle('selected', qty > 0);
            const counter = card.querySelector('[data-still-out]');
            quantityCounter?.paint({
              remaining: remainingReturnable,
              counter,
              container: counter?.parentElement,
              inputs: [input],
              message: card.querySelector('[data-return-stock-overage]'),
              overageLabel: 'Return quantity exceeds remaining returnable quantity by',
            });
            if (!quantityCounter) counter.textContent = `${formatQty(remainingReturnable)} pcs`;
            if (remainingReturnable < 0) message(stockMessage, `Return quantity exceeds the remaining returnable quantity by ${formatQty(-remainingReturnable)}.`, true);
            else message(stockMessage, '');
          }
          continueLocations.disabled = !stockSelectionValid();
          refreshSummaries();
        });
        stockCards.appendChild(card);
      });
      continueLocations.disabled = !stockSelectionValid();
      refreshSummaries();
    };

    const stockSelectionValid = () => {
      if (stockCards?.querySelector('.return-qty-input.input-error')) return false;
      const groups = selectedGroups();
      if (!groups.length) return false;
      return groups.every((group) => {
        const qty = intValue(group.return_qty);
        return Number.isInteger(qty) && qty > 0 && qty <= intValue(group.returnable_qty);
      });
    };

    const findLocation = async (query) => {
      const url = new URL(locationLookupUrl, window.location.origin);
      if (query) url.searchParams.set('q', query);
      const response = await fetch(url.toString(), { headers: { Accept: 'application/json' } });
      const payload = await responsePayload(response);
      if (!response.ok || !payload.ok) throw new Error(payload.message || 'Unable to search Locations.');
      return payload.results || [];
    };

    const allocationsValid = () => selectedGroups().every((group) => {
      const rows = group.locations || [];
      if (!rows.length || rows.some((row) => intValue(row.quantity) <= 0)) return false;
      const ids = rows.map((row) => Number(row.location_id));
      if (new Set(ids).size !== ids.length) return false;
      return rows.reduce((sum, row) => sum + intValue(row.quantity), 0) === intValue(group.return_qty);
    });

    const renderLocationGroup = (group) => {
      const wrapper = document.createElement('article');
      wrapper.className = 'return-location-group';
      wrapper.dataset.inventoryId = String(group.inventory_id);
      wrapper.innerHTML = `
        <div class="return-location-group-head">
          <div><span class="transfer-cart-label">RETURN LOCATION ALLOCATION</span><strong>${escapeHtml(group.item_name)} — ${escapeHtml(group.item_code)}</strong><small>Batch <span class="mono">${escapeHtml(group.batch)}</span></small></div>
          <div class="transfer-cart-qty"><span>Return Quantity</span><strong>${formatQty(group.return_qty)} pcs</strong></div>
        </div>
        <div class="return-location-rows"></div>
        <div class="return-location-add">
          <div class="return-location-search-shell"><input class="form-control return-location-search" type="search" autocomplete="off" placeholder="Search Main Location or Rack"><div class="return-location-results" hidden></div></div>
          <button class="btn btn-secondary return-location-browse" type="button">+ Add Location</button>
        </div>
        <div class="return-allocation-totalbar"><div><span>Return Quantity</span><strong>${formatQty(group.return_qty)}</strong></div><div><span>Allocated</span><strong data-allocated>0</strong></div><div data-return-remaining-card><span>Remaining to Allocate</span><strong data-remaining>${formatQty(group.return_qty)}</strong></div></div>
        <small class="quantity-overage-message" data-return-allocation-overage hidden></small>`;
      const rowsBox = wrapper.querySelector('.return-location-rows');
      const search = wrapper.querySelector('.return-location-search');
      const results = wrapper.querySelector('.return-location-results');
      const browse = wrapper.querySelector('.return-location-browse');
      let controller = null;

      const updateTotals = () => {
        const allocated = (group.locations || []).reduce((sum, row) => sum + intValue(row.quantity), 0);
        const remaining = intValue(group.return_qty) - allocated;
        wrapper.querySelector('[data-allocated]').textContent = formatQty(allocated);
        const remainingNode = wrapper.querySelector('[data-remaining]');
        quantityCounter?.paint({
          remaining,
          counter: remainingNode,
          container: wrapper.querySelector('[data-return-remaining-card]'),
          inputs: [...wrapper.querySelectorAll('.return-location-qty input')],
          message: wrapper.querySelector('[data-return-allocation-overage]'),
          overageLabel: 'Return location allocation exceeds Return Quantity by',
        });
        if (!quantityCounter) remainingNode.textContent = formatQty(remaining);
        wrapper.classList.toggle('allocation-complete', remaining === 0 && allocated > 0);
        continueReview.disabled = !allocationsValid();
        refreshSummaries();
      };

      const renderRows = () => {
        rowsBox.innerHTML = '';
        (group.locations || []).forEach((row, index) => {
          const rowEl = document.createElement('div');
          rowEl.className = 'return-location-row';
          rowEl.innerHTML = `
            <div class="return-location-name"><strong>${escapeHtml(locationDisplay(row))}</strong><span>${escapeHtml(row.location_ref || '')}</span></div>
            <label class="return-location-qty"><span>Quantity</span><input class="form-control" type="number" min="1" step="1" inputmode="numeric" value="${intValue(row.quantity) || ''}" placeholder="0"></label>
            <button class="btn btn-ghost return-location-remove" type="button">Remove</button>`;
          const qtyInput = rowEl.querySelector('input');
          qtyInput.addEventListener('wheel', (event) => event.currentTarget.blur(), { passive: true });
          qtyInput.addEventListener('input', () => {
            const qty = Number(qtyInput.value);
            row.quantity = Number.isInteger(qty) && qty > 0 ? qty : 0;
            qtyInput.classList.toggle('input-error', !(Number.isInteger(qty) && qty > 0));
            updateTotals();
          });
          rowEl.querySelector('.return-location-remove').addEventListener('click', () => {
            group.locations.splice(index, 1);
            renderRows();
          });
          rowsBox.appendChild(rowEl);
        });
        updateTotals();
      };

      let locationSearch=0;
      const showResults = async (query = '') => {
        const turn=++locationSearch;
        results.hidden = false;
        results.innerHTML = window.ApexModuleLoading?.localCard('Locations',true).outerHTML || '<div class="transfer-selector-loading"><span class="loading-ring"></span><span>Searching Locations…</span></div>';
        try {
          const rows = await findLocation(query);
          if (turn!==locationSearch) return;
          const used = new Set((group.locations || []).map((row) => Number(row.location_id)));
          const available = rows.filter((row) => !used.has(Number(row.location_id)));
          if (!available.length) {
            results.innerHTML = '<div class="transfer-selector-empty"><strong>No additional Locations found.</strong><span>Try another Main Location or Rack.</span></div>';
            return;
          }
          results.innerHTML = '';
          available.forEach((row) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'return-location-option';
            button.innerHTML = `<span><strong>${escapeHtml(locationDisplay(row))}</strong><small>${row.location_ref ? escapeHtml(row.location_ref) : 'Active Location'}</small></span><span>Add</span>`;
            button.addEventListener('click', () => {
              group.locations.push({ ...row, quantity: 0 });
              results.hidden = true;
              search.value = '';
              renderRows();
            });
            results.appendChild(button);
          });
        } catch (exc) {
          if (turn !== locationSearch) return;
          results.innerHTML = `<div class="transfer-selector-empty"><strong>Location search failed.</strong><span>${escapeHtml(exc.message || 'Try again.')}</span></div>`;
        }
      };

      search.addEventListener('input', () => { ++locationSearch;results.hidden=true; });
      ApexEnter.bind(search,()=>showResults(search.value.trim()));
      browse.hidden=true;
      renderRows();
      return wrapper;
    };

    const renderLocations = () => {
      locationGroups.innerHTML = '';
      selectedGroups().forEach((group) => locationGroups.appendChild(renderLocationGroup(group)));
      continueReview.disabled = !allocationsValid();
      refreshSummaries();
    };

    const renderReview = () => {
      reviewList.innerHTML = '';
      selectedGroups().forEach((group) => {
        const card = document.createElement('article');
        card.className = 'return-review-card';
        const locations = (group.locations || []).filter((row) => intValue(row.quantity) > 0).map((row) => `
          <div class="transfer-cart-source-row"><span><strong>${escapeHtml(locationDisplay(row))}</strong>${row.location_ref ? `<small>${escapeHtml(row.location_ref)}</small>` : ''}</span><strong>${formatQty(row.quantity)} pcs</strong></div>`).join('');
        card.innerHTML = `
          <div class="transfer-cart-card-head"><div class="transfer-cart-item"><span class="transfer-cart-label">ITEM</span><strong>${escapeHtml(group.item_name)} — ${escapeHtml(group.item_code)}</strong><small>Batch ${escapeHtml(group.batch)} · ${escapeHtml(group.inventory_ref || '')}</small></div><div class="transfer-cart-qty"><span>Return Quantity</span><strong>${formatQty(group.return_qty)} pcs</strong></div></div>
          <div class="transfer-cart-lot-grid"><div><span>MFG</span><strong>${escapeHtml(group.mfg_date || '—')}</strong></div><div><span>EXP</span><strong>${escapeHtml(group.exp_date || '—')}</strong></div><div><span>Still Out After</span><strong>${formatQty(Math.max(0, intValue(group.returnable_qty) - intValue(group.return_qty)))} pcs</strong></div></div>
          <div class="transfer-cart-sources"><span class="transfer-cart-label">RETURN TO</span>${locations}</div>`;
        reviewList.appendChild(card);
      });
      refreshSummaries();
    };

    const restoreInitialPayload = () => {
      const raw = payloadInput?.value?.trim();
      if (!raw) return;
      try {
        const parsed = JSON.parse(raw);
        if (!Array.isArray(parsed)) return;
        parsed.forEach((row) => {
          const id = Number(row.inventory_id);
          const base = baseById.get(id);
          if (!base) return;
          selections.set(id, {
            ...base,
            return_qty: intValue(row.return_qty),
            locations: Array.isArray(row.locations) ? row.locations.map((loc) => ({
              location_id: Number(loc.location_id),
              quantity: intValue(loc.quantity),
              main_location: loc.main_location || `Location ${loc.location_id}`,
              rack: loc.rack || '',
              location_ref: loc.location_ref || '',
            })) : [],
          });
        });
      } catch (_) { /* AJAX keeps live state; invalid fallback payload is ignored here. */ }
    };

    continueLocations?.addEventListener('click', () => {
      if (!stockSelectionValid()) { message(stockMessage, 'Select at least one returnable Item/Batch quantity.', true); return; }
      message(stockMessage, '');
      renderLocations();
      goToStep(2);
    });
    locationsBack?.addEventListener('click', () => goToStep(1));
    continueReview?.addEventListener('click', () => {
      if (!allocationsValid()) { message(locationMessage, 'Allocate every selected Return quantity completely before continuing.', true); return; }
      message(locationMessage, '');
      renderReview();
      goToStep(3);
    });
    reviewBack?.addEventListener('click', () => { renderLocations(); goToStep(2); });
    continueConfirm?.addEventListener('click', async () => {
      if (authorizing) return;
      if (!coverageState(true)) {coverageMessage?.scrollIntoView({behavior:'smooth',block:'center'});return;}
      const reason = reasonInput?.value.trim() || '';
      const password = passwordInput?.value || '';
      if (!reason) {
        message(reviewMessage, 'Reason for Return / Cancellation is required.', true);
        reasonInput?.focus();
        return;
      }
      if (!password) {
        message(reviewMessage, '');
        setPasswordError('Current Password is required.');
        passwordInput?.focus();
        return;
      }
      if (!authorizeUrl) {
        message(reviewMessage, 'Unable to verify authorization for this Return. Please refresh and try again.', true);
        return;
      }

      authorizing = true;
      passwordAuthorized = false;
      const originalText = continueConfirm.textContent;
      continueConfirm.disabled = true;
      continueConfirm.textContent = 'Verifying…';
      message(reviewMessage, '');
      setPasswordError('');
      try {
        const body = new FormData();
        body.set('current_password', password);
        if (csrfValue()) body.set('csrf_token', csrfValue());
        const response = await fetch(authorizeUrl, {
          method: 'POST',
          body,
          headers: {
            Accept: 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
            ...(csrfToken ? { 'X-CSRFToken': csrfToken } : {}),
          },
          credentials: 'same-origin',
        });
        const payload = await responsePayload(response);
        if (!response.ok || !payload.ok) {
          const error = new Error(payload.message || `Password verification failed (HTTP ${response.status}).`);
          error.field = payload.field || '';
          throw error;
        }
        passwordAuthorized = true;
        refreshSummaries();
        goToStep(4);
      } catch (exc) {
        passwordAuthorized = false;
        if (exc.field === 'current_password' || /password/i.test(exc.message || '')) {
          setPasswordError(exc.message || 'Incorrect password. Please try again.');
          passwordInput?.focus();
          passwordInput?.select?.();
        } else {
          message(reviewMessage, exc.message || 'Unable to verify authorization. Please try again.', true);
        }
        goToStep(3, { scroll: false });
      } finally {
        authorizing = false;
        continueConfirm.disabled = false;
        continueConfirm.textContent = originalText;
      }
    });
    confirmBack?.addEventListener('click', () => { renderReview(); goToStep(3); });
    form.querySelectorAll('[data-edit-return-step]').forEach((button) => button.addEventListener('click', () => {
      const step = Number(button.dataset.editReturnStep) || 1;
      if (step === 2) renderLocations();
      if (step === 3) renderReview();
      goToStep(step);
    }));
    reasonInput?.addEventListener('input', () => { message(reviewMessage, ''); refreshSummaries(); });
    passwordInput?.addEventListener('input', () => {
      passwordAuthorized = false;
      setPasswordError('');
      message(reviewMessage, '');
    });
    document.addEventListener('click', (event) => {
      form.querySelectorAll('.return-location-results').forEach((box) => {
        if (!box.closest('.return-location-add')?.contains(event.target)) box.hidden = true;
      });
    });

    form.addEventListener('submit', (event) => event.preventDefault());
    submit?.addEventListener('click', async () => {
      if (submitting) return;
      if (!coverageState(true)) {goToStep(3);coverageMessage?.scrollIntoView({behavior:'smooth',block:'center'});return;}
      if (!stockSelectionValid() || !allocationsValid()) {
        message(formMessage, 'Return stock or Location allocation is no longer complete. Review the previous steps.', true);
        return;
      }
      if (!(reasonInput?.value.trim()) || !(passwordInput?.value) || !passwordAuthorized) {
        message(formMessage, 'Return authorization must be completed before final confirmation.', true);
        goToStep(3);
        if (!passwordInput?.value) setPasswordError('Current Password is required.');
        else if (!passwordAuthorized) setPasswordError('Please verify your current password before continuing.');
        passwordInput?.focus();
        return;
      }
      submitting = true;
      const originalText = submit.textContent;
      submit.disabled = true;
      submit.textContent = 'Confirming…';
      message(formMessage, '');
      syncPayload();
      try {
        // Persist identity before dispatch. Never store the current password.
        window.ApexWorkspaceStorage.session.setItem(requestStorageKey, JSON.stringify({id:requestIdInput.value,
          payload:payloadInput.value, reason:reasonInput.value}));
        const body = new FormData(form);
        const response = await fetch(form.action, {
          method: 'POST',
          body,
          headers: {
            Accept: 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
            ...(csrfToken ? { 'X-CSRFToken': csrfToken } : {}),
          },
          credentials: 'same-origin',
        });
        const payload = await responsePayload(response);
        if (!response.ok || !payload.ok) {
          const error = new Error(payload.message || `Transfer Return failed (HTTP ${response.status}).`);
          error.step = Number(payload.step) || 4;
          error.field = payload.field || '';
          throw error;
        }
        window.ApexWorkspaceStorage.session.removeItem(requestStorageKey);
        window.ApexWorkspaceStorage.session.setItem('erpTransferOutSuccess', payload.message || `${payload.return_ref || 'Transfer Return'} confirmed successfully.`);
        window.location.assign(payload.redirect_url || form.action);
      } catch (exc) {
        const targetStep = Number(exc.step) || (exc.field === 'current_password' ? 3 : 4);
        if (targetStep === 3 && exc.field === 'coverage_adjustments') {
          message(formMessage, '');message(coverageMessage, exc.message || 'Review the original coverage correction.', true);
          goToStep(3, {scroll: false});coverageMessage?.scrollIntoView({behavior:'smooth',block:'center'});
        } else if (targetStep === 3 || exc.field === 'current_password') {
          passwordAuthorized = false;
          message(formMessage, '');
          message(reviewMessage, '');
          setPasswordError(exc.message || 'Incorrect password. Please try again.');
          goToStep(3, { scroll: false });
          passwordInput?.focus();
          passwordInput?.select?.();
        } else if (targetStep === 2) {
          message(formMessage, '');
          message(locationMessage, exc.message || 'Return Location allocation is invalid.', true);
          renderLocations();
          goToStep(2, { scroll: false });
          locationMessage?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        } else if (targetStep === 1) {
          message(formMessage, '');
          message(stockMessage, exc.message || 'Return quantity is invalid.', true);
          goToStep(1, { scroll: false });
          stockMessage?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        } else {
          message(formMessage, exc.message || 'Unable to confirm Transfer Return. No Inventory balance was changed.', true);
          goToStep(4, { scroll: false });
          formMessage?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
      } finally {
        submitting = false;
        submit.disabled = false;
        submit.textContent = originalText;
      }
    });

    restoreInitialPayload();
    baseGroups.forEach((base) => {
      const id = Number(base.inventory_id);
      if (!selections.has(id)) selections.set(id, { ...base, return_qty: 0, locations: [] });
    });
    renderStockCards();
    goToStep(1, { scroll: false });
  }

  function initTransferView() {
    try {
      const successMessage = window.ApexWorkspaceStorage?.session?.getItem?.('erpTransferOutSuccess');
      if (successMessage) { window.ApexWorkspaceStorage?.session?.removeItem?.('erpTransferOutSuccess'); window.erpPhase4?.toast?.(successMessage); }
    } catch (_) { /* Optional persisted success toast; authoritative state is on the server. */ }
    const modal = document.getElementById('transferOutViewModal');
    const panel = document.getElementById('transferOutListPanel');
    if (!modal || !panel || modal.dataset.transferViewBound) return;
    modal.dataset.transferViewBound = '1';
    const loading = document.getElementById('troViewLoading');
    const content = document.getElementById('troViewContent');
    const error = document.getElementById('troViewError');
    const batches = document.getElementById('troViewBatches');

    // Presentation grouping uses the existing selected receipt/batch payload.
    // Every receipt and source remains visible inside its owning item card.
    const renderItemCard = (selectedBatches, index) => {
      const item = selectedBatches[0], card = document.createElement('article');
      card.className = 'transfer-view-batch-card transfer-view-item-card';
      const total = key => selectedBatches.reduce((sum, batch) => sum + BigInt(String(batch[key] ?? (key === 'still_out_qty' ? batch.quantity : 0))), 0n).toLocaleString();
      const detailId = `tro-item-details-${index}`;
      card.innerHTML = `<div class="transfer-view-batch-head"><div class="transfer-view-item-name"><span class="transfer-item-icon" aria-hidden="true">◇</span><div><strong>${escapeHtml(item.item_name)}</strong><small>${escapeHtml(item.item_code)}${item.nupco_code ? ` · NUPCO ${escapeHtml(item.nupco_code)}` : ''}</small></div></div><div class="transfer-view-batch-qty"><div><span>Original</span><strong>${total('quantity')} pcs</strong></div><div><span>Returned</span><strong>${total('returned_qty')} pcs</strong></div><div><span>Still Out</span><strong>${total('still_out_qty')} pcs</strong></div></div><button type="button" class="btn btn-ghost btn-small" data-transfer-details aria-expanded="false" aria-controls="${detailId}">View Details</button></div><div id="${detailId}" class="transfer-item-details" hidden></div>`;
      const details = card.querySelector('.transfer-item-details');
      selectedBatches.forEach(batch => {
        const block = document.createElement('section'); block.className = 'transfer-item-batch-detail';
        const sourceRows = (batch.sources || []).map(source => `<div class="transfer-view-source-row"><span><strong>${escapeHtml(locationDisplay(source))}</strong></span><span class="transfer-view-source-values"><small>Original ${escapeHtml(formatQty(source.quantity))}</small><small>Returned ${escapeHtml(formatQty(source.returned_qty || 0))}</small><strong>Still Out ${escapeHtml(formatQty(source.still_out_qty ?? source.quantity))} pcs</strong></span></div>`).join('');
        const procurement = [batch.po_ref, batch.shipment_ref, batch.warehouse_receipt_ref].filter(Boolean).join(' · ') || 'Manual / non-PO stock';
        block.innerHTML = `<div class="transfer-view-batch-meta"><div><span>Batch</span><strong class="mono">${escapeHtml(batch.batch)}</strong></div><div><span>Inventory</span><strong class="mono">${escapeHtml(batch.inventory_ref)}</strong></div><div><span>MFG</span><strong>${escapeHtml(batch.mfg_date)}</strong></div><div><span>EXP</span><strong>${escapeHtml(batch.exp_date)}</strong></div></div><div class="transfer-view-trace"><span>Procurement Trace</span><strong class="mono">${escapeHtml(procurement)}</strong></div><div class="transfer-view-sources"><span class="transfer-cart-label">LOCATION DEDUCTIONS</span>${sourceRows}</div>`;
        details.append(block);
      });
      const toggle = card.querySelector('[data-transfer-details]');
      toggle.onclick = () => {
        details.hidden = !details.hidden;
        toggle.setAttribute('aria-expanded', String(!details.hidden));
        toggle.textContent = details.hidden ? 'View Details' : 'Hide Details';
      };
      return card;
    };

    let active = null;
    const discard = () => {
      active?.controller.abort();
      active = null;
      for (const id of ['troPdfAction', 'troReturnAction']) {
        const link = document.getElementById(id);
        if (link) { link.hidden = true; link.removeAttribute('href'); }
      }
      setText('troViewRef', '—');
      content.hidden = true;
      error.hidden = true;
      loading.hidden = true;
      batches.replaceChildren();
    };
    const dismiss = () => {
      discard();
      closeModal(modal);
    };
    const loadTransfer = async (url, signal) => {
      const response = await fetch(url, { credentials:'same-origin', cache:'no-store', redirect:'error', signal,
        headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'} });
      if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('Unable to load Transfer Out details.');
      // Keep BIGINT identities exact on direct opens and retries as in the record preview.
      const data = JSON.parse((await response.text()).replace(/"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
        token => /^-?\d{16,}$/.test(token) ? JSON.stringify(token) : token));
      if (!response.ok || !data.ok) throw new Error(data.message || 'Unable to load Transfer Out details.');
      return data;
    };
    const openTransfer = async (button) => {
      const {transferId:id, detailsUrl:url} = button.dataset;
      if (!/^[1-9]\d{0,18}$/.test(id) || !url || button.disabled || button.selectionSignal?.aborted) return;
      if (active?.id === id && modal.classList.contains('open')) return;
      discard();
      const controller = new AbortController();
      const turn = active = {id, controller};
      button.selectionSignal?.addEventListener('abort', dismiss, {once:true, signal:controller.signal});
      const preview = button.transferPreview;
      delete button.transferPreview;
      loading.hidden = false;
      openModal(modal);
      try {
        const data = await (preview || loadTransfer(url, controller.signal));
        if (active !== turn || !modal.classList.contains('open')) return;
        const t = data.transfer;
        if (String(t?.id) !== id) throw new Error('The response did not match the selected transfer.');
        window.ApexInvoiceConnections?.mountTransfer(content,{...t,id});
        content.querySelectorAll('.apex-workflow').forEach(el=>el.remove());window.ApexWorkflow?.mount(content,data.workflow);
        setText('troViewRef', t.transfer_ref);
        const verification = document.getElementById('transferVerificationHistory');
        if (verification && t.verification_access) window.ApexTransferVerification?.saved(verification,id);
        else if (verification) verification.hidden=true;
        setText('troViewStatus', t.status);
        const statusBadge = document.getElementById('troViewStatus');
        if (statusBadge) {
          statusBadge.classList.remove('active', 'warning', 'inactive');
          statusBadge.classList.add(t.status === 'Confirmed' ? 'active' : (t.status === 'Partially Returned' ? 'warning' : 'inactive'));
        }
        const specialDestination = Boolean(t.is_expired_or_damaged);
        setText('troViewType', t.type_label || (t.replacement_mode ? 'Replacement' : 'Normal'));
        const typeField = document.getElementById('troViewTypeField');
        if (typeField) typeField.hidden = specialDestination;
        const typeBadge = document.getElementById('troViewType');
        if (typeBadge) {
          typeBadge.classList.remove('active', 'warning');
          typeBadge.classList.add(t.replacement_mode ? 'warning' : 'active');
        }
        setText('troViewArea', t.delivery_details?.area || '—');
        setText('troViewFacilityName', t.delivery_details?.facility_name || '—');
        setText('troViewDeliveryMode', t.delivery_details?.delivery_mode || '—');
        setText('troViewExternalRef', t.external_reference || '—');
        const opsBooking=t.operations_booking||null;
        const opsFields=['troViewOperationsIdField','troViewAsnField','troViewOperationsPoField'];
        opsFields.forEach(id=>{const el=document.getElementById(id);if(el)el.hidden=!opsBooking;});
        if(opsBooking){setText('troViewOperationsId', opsBooking.operations_id ?? '—');setText('troViewAsnRef', opsBooking.booking_ref || '—');setText('troViewOperationsPo', `PO: ${opsBooking.po_number || '—'}\nLine: ${opsBooking.line_number || '—'}`);}
        setText('troViewDate', t.transfer_date);
        ['troViewOriginalQtyField','troViewReturnedQtyField','troViewStillOutQtyField'].forEach(id=>{const field=document.getElementById(id);if(field)field.hidden=Boolean(t.replacement_mode);});
        setText('troViewTotal', `${formatQty(t.total_quantity)} pcs`);
        setText('troViewReturned', `${formatQty(t.returned_quantity)} pcs`);
        setText('troViewStillOut', `${formatQty(t.still_out_quantity)} pcs`);
        setText('troViewCounts', `${t.item_count} item${t.item_count === 1 ? '' : 's'} · ${t.batch_count} batch${t.batch_count === 1 ? '' : 'es'} · ${t.location_count} location${t.location_count === 1 ? '' : 's'}`);
        setText('troViewCreatedBy', t.created_by);
        setText('troViewCreatedAt', t.created_at);
        setText('troViewRemarks', t.remarks || '—');
        const originalSection = document.getElementById('troReplacementOriginalSection');
        const originalList = document.getElementById('troReplacementOriginalList');
        const originalRows = t.replacement_original_lines || [];
        if (originalSection) originalSection.hidden = !t.replacement_mode;
        if (originalList) {
          originalList.innerHTML = t.replacement_mode ? originalRows.map((row) => `<article class="transfer-original-review-card"><div><b class="mono">${escapeHtml(row.po_ref || 'ITEM MASTER')}</b><strong>${escapeHtml(row.item_name || 'Item')}</strong><small>${escapeHtml(row.item_code || '')}${row.nupco_code ? ` · NUPCO ${escapeHtml(row.nupco_code)}` : ''}</small></div><span>Original Quantity <strong>${formatQty(row.reference_qty)} pcs</strong></span>${row.replacement_item_id ? `<span class="transfer-pair-history-arrow">→</span><div><strong>${escapeHtml(row.replacement_item_name || 'Replacement Item')}</strong><small>${escapeHtml(row.replacement_item_code || '')}</small></div><span>Replacement Quantity <strong>${formatQty(row.replacement_qty)} pcs</strong></span>` : ''}</article>`).join('') : '';
        }
        setText('troTransferredStockSectionNo', t.replacement_mode ? '03' : '02');
        setText('troTransferredStockTitle', t.replacement_mode ? 'Replacement Items Delivered' : 'Transferred Stock');
        setText('troTransferredStockSubtitle', t.replacement_mode ? 'Actual Item, Batch and Location stock deductions' : 'Item, Batch, rack deductions and original procurement traceability');
        setText('troReturnSectionNo', t.replacement_mode ? '04' : '03');
        const items = new Map();
        (t.batches || []).forEach(batch => {
          const key = JSON.stringify([String(batch.item_id),batch.item_code]);
          if (!items.has(key)) items.set(key, []);
          items.get(key).push(batch);
        });
        [...items.values()].forEach((rows, index) => batches.appendChild(renderItemCard(rows, index)));

        const returnHistorySection = document.getElementById('troReturnHistorySection');
        const returnHistory = document.getElementById('troReturnHistory');
        if (returnHistory) {
          returnHistory.innerHTML = '';
          (t.returns || []).forEach((row) => {
            const card = document.createElement('article');
            card.className = 'transfer-return-history-row';
            card.innerHTML = `<div><span class="reference-chip mono">${escapeHtml(row.return_ref)}</span><small>${escapeHtml(row.date)} · ${row.location_count} location${row.location_count === 1 ? '' : 's'}</small></div><div><span>Returned</span><strong>${formatQty(row.quantity)} pcs</strong></div><div><span>Performed By</span><strong>${escapeHtml(row.performed_by)}</strong></div><div class="transfer-return-history-reason"><span>Reason</span><strong>${escapeHtml(row.reason || '—')}</strong></div>`;
            returnHistory.appendChild(card);
          });
        }
        if (returnHistorySection) returnHistorySection.hidden = !(t.returns || []).length;
        const pdfAction = document.getElementById('troPdfAction');
        if (pdfAction) {
          if (t.pdf_url) {
            pdfAction.href = t.pdf_url;
            pdfAction.hidden = false;
          } else {
            pdfAction.href = '#';
            pdfAction.hidden = true;
          }
        }
        const returnAction = document.getElementById('troReturnAction');
        if (returnAction) {
          if (t.return_action_url) {
            returnAction.href = t.return_action_url;
            returnAction.hidden = false;
          } else {
            returnAction.href = '#';
            returnAction.hidden = true;
          }
        }
        loading.hidden = true;
        content.hidden = false;
      } catch (exc) {
        if (active !== turn || !modal.classList.contains('open')) return;
        discard();
        error.textContent = exc.message || 'Unable to load Transfer Out.';
        error.hidden = false;
      }
    };

    // The queue and its right pane are rebuilt independently. Both live in
    // this module's document, including when its APEX tab resumes.
    document.addEventListener('click', event => {
      const button = event.target.closest?.('button.transfer-out-view-trigger');
      if (!button || !button.isConnected || event.defaultPrevented) return;
      const workspace = panel.closest('.ar-workspace[data-kind="transfer"]');
      if (!panel.contains(button) && !workspace?.querySelector('.ar-detail-footer')?.contains(button)) return;
      event.preventDefault();
      void openTransfer(button);
    });
    modal.addEventListener('click', event => {
      if (event.target.closest?.('[data-tro-view-close]')) dismiss();
    });
    document.addEventListener('apex:results-updated', event => {
      if (!event.detail?.cardsOnly && modal.classList.contains('open')) dismiss();
    });
    window.addEventListener('apex:workspace-access-revoked', dismiss);
    const autoId = document.getElementById('transferOutListPanel')?.dataset.autoOpen;
    if (autoId && document.getElementById('transferOutListPanel')?.dataset.auroraHistory !== 'true') {
      const button = document.querySelector(`.transfer-out-view-trigger[data-transfer-id="${CSS.escape(autoId)}"]`);
      if (button) openTransfer(button);
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    initTransferForm();
    initTransferReturn();
    initTransferView();
  });
})();
