(() => {
  'use strict';
  const configElement = document.getElementById('celiacConfig');
  if (!configElement) return;
  const cfg = JSON.parse(configElement.textContent || '{}');
  const byId = id => document.getElementById(id);
  const error = byId('celiacError');
  const positiveWhole = value => /^[1-9]\d*$/.test(String(value ?? '').trim());
  const nonnegativeWhole = value => /^\d+$/.test(String(value ?? '').trim()) && BigInt(String(value).trim()) <= 9223372036854775807n;
  const displayQty = value => {
    try { return BigInt(String(value ?? 0)).toLocaleString(); }
    catch (_) { return String(value ?? '—'); }
  };
  const showError = message => {
    error.textContent = message || '';
    error.hidden = !message;
    if (message) error.scrollIntoView({block: 'nearest'});
  };
  const resultRows = data => data.items || data.results || data.lines || [];
  const hasMore = data => Boolean(data.has_more || data.has_next || Number(data.page || 1) < Number(data.pages || 1));
  async function getData(url, signal) {
    const response = await fetch(url, {headers: {Accept: 'application/json'}, credentials: 'same-origin', cache: 'no-store', signal});
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'Unable to load the requested records. Refresh and try again.');
    return data;
  }

  // Uses the same compact input/result dropdown presentation as ERP lookups.
  // Canonical BIGINT keys remain strings throughout the browser interaction.
  function lookup({prefix, endpoint, emptyMessage, onSelect, onClear, autoSingle = false, initial = null, defer = false}) {
    const input = byId(`${prefix}Search`), button = byId(`${prefix}SearchButton`);
    const options = byId(`${prefix}Options`), status = byId(`${prefix}Status`), hidden = byId(`${prefix}Id`);
    let selectedText = '', selectedId = '', controller = null, committedQuery = '', page = 1;
    const close = () => { options.hidden = true; input.setAttribute('aria-expanded', 'false'); };
    function reset() {
      controller?.abort(); controller = null; selectedId = ''; selectedText = ''; committedQuery = '';
      hidden.value = ''; input.value = ''; button.disabled = input.disabled;
      options.replaceChildren(); close();
    }
    function choose(row) {
      controller?.abort(); controller = null; button.disabled = input.disabled;
      selectedId = String(row.id);
      selectedText = String(row.text || row.name || row.po_number || row.area_name || '');
      hidden.value = selectedId; input.value = selectedText; input.setCustomValidity('');
      status.textContent = `Selected: ${selectedText}`;
      close(); onSelect?.(row);
    }
    async function load(nextPage = 1, append = false, allowAuto = false, preserveQuery = false) {
      controller?.abort(); controller = new AbortController();
      const localController = controller;
      if (!append && !preserveQuery) committedQuery = input.value.trim();
      const url = new URL(typeof endpoint === 'function' ? endpoint() : endpoint, document.baseURI);
      url.searchParams.set('q', committedQuery); url.searchParams.set('page', String(nextPage));
      button.disabled = true;
      try {
        const data = await getData(url, localController.signal);
        if (controller !== localController || localController.signal.aborted) return;
        const rows = resultRows(data); page = Number(data.page || nextPage);
        if (!append) options.replaceChildren();
        options.querySelector('[data-more-options]')?.remove();
        rows.forEach(row => {
          const option = document.createElement('button'); option.type = 'button';
          option.className = 'lookup-option'; option.setAttribute('role', 'option');
          option.dataset.recordId = String(row.id);
          option.setAttribute('aria-selected', String(String(row.id) === selectedId));
          const title = document.createElement('strong'); title.textContent = row.text || row.name || row.po_number || row.area_name;
          option.append(title);
          if (row.po_number || row.area_name) {
            const detail = document.createElement('small');
            detail.textContent = [row.po_date, row.status, row.area_name, row.line_count == null ? '' : `${row.line_count} ${String(row.line_count) === '1' ? 'line' : 'lines'}`].filter(Boolean).join(' · ');
            option.append(detail);
          }
          option.addEventListener('click', () => choose(row)); options.append(option);
        });
        if (!rows.length && !append) {
          const empty = document.createElement('div'); empty.className = 'lookup-empty';
          empty.textContent = emptyMessage; options.append(empty); status.textContent = emptyMessage;
        } else status.textContent = selectedId ? `Selected: ${selectedText}` : 'Choose a record from the results.';
        if (Number(data.pages || 1) > 1) {
          const navigation = document.createElement('div');
          window.ApexPagination.mount(navigation,{page,pages:data.pages,total:data.total,recordLabel:'authorized records',label:false,onPageChange:target=>load(target,false,false,true)});
          options.append(navigation);
        }
        if (allowAuto && autoSingle && !selectedId && rows.length === 1 && !hasMore(data)) choose(rows[0]);
        else { options.hidden = false; input.setAttribute('aria-expanded', 'true'); }
      } catch (exc) {
        if (controller !== localController || exc.name === 'AbortError') return;
        status.textContent = exc.message; showError(exc.message); close();
      } finally { if (controller === localController) button.disabled = false; }
    }
    input.addEventListener('input', () => {
      input.setCustomValidity('');
      controller?.abort(); controller = null; button.disabled = input.disabled;
      if (input.value !== selectedText && selectedId) {
        selectedId = ''; hidden.value = ''; onClear?.();
        status.textContent = 'Search and choose a record from the authorized results.';
      }
      close();
    });
    input.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); load(1,false,autoSingle); }
      else if (event.key === 'Escape') close();
      else if (event.key === 'ArrowDown' && !options.hidden) { event.preventDefault(); options.querySelector('button')?.focus(); }
    });
    options.addEventListener('keydown', event => {
      const buttons = [...options.querySelectorAll('button')];
      const index = buttons.indexOf(document.activeElement);
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault(); const delta = event.key === 'ArrowDown' ? 1 : -1;
        buttons[Math.max(0, Math.min(buttons.length - 1, index + delta))]?.focus();
      } else if (event.key === 'Escape') { close(); input.focus(); }
    });
    button.addEventListener('click', () => load());
    input.closest('.celiac-lookup').addEventListener('focusout', () => setTimeout(() => {
      if (!input.closest('.celiac-lookup').contains(document.activeElement)) close();
    }, 0));
    if (initial && initial.id) choose(initial);
    else status.textContent='Press Enter to search';
    return {load, choose, reset};
  }

  const requestForm = byId('celiacRequestForm');
  if (requestForm) {
    // New requests require explicit choices; an unsuccessful POST keeps its own values.
    const restored = cfg.formValues || {};
    const choices = ['replacement_allowed', 'box_size','delivery_source'];
    const resetChoices = () => choices.forEach(name => requestForm.querySelectorAll(`[name="${name}"]`).forEach(input => { input.checked = input.value === String(restored[name] || ''); }));
    resetChoices();
    // BFCache restoration preserves the user's unfinished choices.
    for (const name of ['hospital_name', 'delivery_location', 'number_of_breads', 'number_of_meals', 'remarks']) {
      const input = requestForm.elements.namedItem(name);
      if (input && Object.prototype.hasOwnProperty.call(restored, name)) input.value = String(restored[name] ?? '');
    }
    choices.forEach(name => requestForm.querySelectorAll(`[name="${name}"]`).forEach(input => {
      input.addEventListener('change', () => {
        const inline = requestForm.querySelector(name === 'box_size' ? '[data-box-error]' : '[data-replacement-error]');
        if (inline) inline.hidden = true;
      });
    }));
    requestForm.addEventListener('invalid', event => {
      const selector = event.target.name === 'box_size' ? '[data-box-error]' : event.target.name === 'replacement_allowed' ? '[data-replacement-error]' : null;
      if (selector) requestForm.querySelector(selector).hidden = false;
    }, true);
    if (cfg.hospitalFirst) {
      const submit = byId('celiacSubmit'), token = byId('celiacPoChoice');
      const poSearch = byId('celiacSalesPoSearch'), poButton = byId('celiacSalesPoSearchButton');
      const hospital = byId('celiacHospital'), areaId = byId('celiacAreaId'), area = byId('celiacMappedArea');
      function syncSource(load=false){
        const invoice=requestForm.elements.delivery_source.value==='INVOICE';
        const note=requestForm.elements.delivery_source.value==='NOTE';
        const ready=!!hospital.value;
        const field=byId('celiacSalesPoField');
        field.hidden=!invoice;field.style.display=invoice?'':'none';
        poSearch.disabled=poButton.disabled=!invoice||!ready;
        poSearch.required=invoice;
        submit.disabled=!ready||!(note||(invoice&&token.value));
        byId('celiacSourceHelp').textContent=note?'Warehouse selects a matching note after approval.':invoice?'Choose the Sales PO above. This request does not issue an invoice.':'Choose one source.';
        if(load&&invoice&&ready&&!token.value){poSearch.focus();}
      }
      const clearChoice = () => { token.value = ''; syncSource(); };
      const orders = lookup({prefix: 'celiacSalesPo', defer: true,
        endpoint: () => {
          const url = new URL(cfg.orderUrl, document.baseURI);
          url.searchParams.set('hospital_id', byId('celiacHospitalId').value);
          return url;
        },
        emptyMessage: 'No matching open Celiac Sales PO in this area. Check the search or choose another hospital.',
        onClear: clearChoice,
        onSelect: row => { token.value = row.token; syncSource(); showError(''); }
      });
      function resetHospital() {
        clearChoice();
        areaId.value = ''; area.value = ''; hospital.value = ''; poSearch.disabled = true;
        orders.reset(); byId('celiacSalesPoStatus').textContent = 'Select a hospital first.';
      }
      lookup({prefix: 'celiacHospital', endpoint: cfg.hospitalUrl, defer: true,
        emptyMessage: 'No matching active hospital in your Sales Area.',
        onClear: resetHospital,
        onSelect: row => {
          resetHospital(); showError('');
          hospital.value = row.text; areaId.value = row.area_id; area.value = row.area_name;
          syncSource(true);
        }
      });
      // A rejected POST may refer to an inactivated hospital or closed PO.
      // Preserve the editable details and require a fresh authorized selection.
      resetHospital();syncSource();
      byId('celiacSourceChoice').addEventListener('change',()=>{
        if(requestForm.elements.delivery_source.value!=='INVOICE'){orders.reset();token.value='';byId('celiacSalesPoId').value='';}
        syncSource(true);
      });
    } else lookup({prefix: 'celiacArea', endpoint: cfg.areaUrl, initial: cfg.initialArea,
      emptyMessage: 'No authorized Celiac areas found. Your assigned Celiac Sales Orders must be available before submitting a request.'});
    const trackSelection = () => window.ApexWorkspaceSwitch?.trackDraft?.(requestForm, () => [
      requestForm.elements.delivery_source.value,byId('celiacAreaId').value, byId('celiacHospitalId')?.value || '',
      byId('celiacSalesPoId')?.value || '', byId('celiacSalesPoId')?.value ? byId('celiacSalesPoSearch').value : '',
      ...['requested_delivery_from', 'requested_delivery_to'].map(name => requestForm.elements.namedItem(name)?.value || '')
    ]);
    if (cfg.hospitalFirst) {
      if (document.readyState === 'complete') trackSelection();
      else window.addEventListener('DOMContentLoaded', trackSelection, {once:true});
    }
    byId('celiacCancel')?.addEventListener('click', event => {
      if (!event.ctrlKey && !event.metaKey && !event.shiftKey)
        window.ApexWorkspaceSwitch?.markClean(requestForm);
    });
    let submitting = false;
    requestForm.addEventListener('submit', event => {
      showError('');
      let message = '';
      if (cfg.hospitalFirst && !positiveWhole(byId('celiacHospitalId').value)) message = 'Select a hospital.';
      else if (cfg.hospitalFirst && requestForm.elements.delivery_source.value==='INVOICE' && !byId('celiacPoChoice').value) message = 'Select an open Sales PO.';
      else if (!positiveWhole(byId('celiacAreaId').value)) message = 'Choose an authorized Area from the search results.';
      else if (!byId('celiacHospital').value.trim()) message = 'Hospital Name is required.';
      else if (!nonnegativeWhole(byId('celiacBreads').value)) message = 'Number of Breads must be a whole number from 0 to 9,223,372,036,854,775,807.';
      else if (!nonnegativeWhole(byId('celiacMeals').value)) message = 'Number of Meals must be a whole number from 0 to 9,223,372,036,854,775,807.';
      else if (BigInt(byId('celiacBreads').value) === 0n && BigInt(byId('celiacMeals').value) === 0n) message = 'Enter a positive Number of Breads or Number of Meals.';
      else if (!requestForm.querySelector('input[name="box_size"]:checked')) message = 'Please select Big Box or Small Box.';
      else if (!requestForm.querySelector('input[name="replacement_allowed"]:checked')) message = 'Replacement Allowed is required. Choose Yes or No.';
      if (message || submitting) { event.preventDefault(); if (message) showError(message); return; }
      byId('celiacHospital').value = byId('celiacHospital').value.trim();
      submitting = true; byId('celiacSubmit').disabled = true; byId('celiacSubmit').textContent = 'Submitting…';
    });
    return;
  }

  const poForm = byId('celiacPoForm');
  if (!poForm) return;
  let poId = '', lineController = null, submitting = false, loading = false, allLines = [];
  const summary = byId('celiacSelectedPo'), linesSection = byId('celiacPoLinesSection'), body = byId('celiacPoLineBody');
  const continueButton = byId('celiacContinue'), validation = byId('celiacValidationSummary');
  const requiredLines = () => allLines.filter(line => line.is_required !== false);
  const invalidLines = () => allLines.filter(line => line.error || (line.is_required !== false && !positiveWhole(line.requested_qty)));
  function syncSelection() {
    if(window.ApexDeliveryCoverage){
      const coverage=window.ApexDeliveryCoverage.available(requiredLines().map(line=>({id:String(line.id),item_id:String(line.item_id),item_name:line.item_name,item_code:line.item_code,requested:line.requested_qty,available:line.available_qty,valid:!line.error})));
      window.ApexDeliveryCoverage.render(byId('celiacAvailableCoverage'),coverage,{showLines:true,note:coverage.message||(cfg.snapshotBased ? 'Requested Quantity remains the saved request calculation. Available stock is not prepared stock.' : 'Requested Quantity remains box denomination × number of meals. Available stock is not prepared stock.')});
    }
    const invalid = invalidLines(), required = requiredLines();
    continueButton.disabled = submitting || loading || !poId || !required.length || invalid.length > 0;
    byId('celiacSelectionStatus').textContent = `${required.length} required item${required.length === 1 ? '' : 's'} · ${allLines.length} PO lines displayed together.`;
    validation.replaceChildren(); validation.hidden = invalid.length === 0;
    if (invalid.length) {
      const title = document.createElement('strong');
      const exceeds = invalid.filter(line => positiveWhole(line.requested_qty) && BigInt(line.requested_qty) > BigInt(line.remaining_eligible_qty || line.remaining_qty || '0')).length;
      title.textContent = exceeds === invalid.length ? `${exceeds} requested item${exceeds === 1 ? '' : 's'} exceed${exceeds === 1 ? 's' : ''} their Remaining Eligible Quantity.` : `${invalid.length} requested item${invalid.length === 1 ? '' : 's'} require${invalid.length === 1 ? 's' : ''} correction before continuing.`;
      validation.append(title);
      const list = document.createElement('ul');
      invalid.forEach(line => {
        const item = document.createElement('li'), link = document.createElement('a');
        link.href = `#celiac-line-${line.id}`; link.textContent = `${line.item_name}: ${line.error || 'A valid denomination is required.'}`;
        link.addEventListener('click', event => { event.preventDefault(); const row = byId(`celiac-line-${line.id}`); row?.scrollIntoView({block: 'center'}); row?.focus({preventScroll: true}); });
        item.append(link); list.append(item);
      }); validation.append(list);
    }
  }
  function resetPo() {
    poId = ''; lineController?.abort(); allLines = []; body.replaceChildren(); summary.replaceChildren();
    summary.hidden = true; linesSection.hidden = true; showError(''); syncSelection();
  }
  function addMeta(label, value) {
    const cell = document.createElement('div'); cell.className = 'system-detail';
    const caption = document.createElement('span'); caption.textContent = label;
    const text = document.createElement('strong'); text.textContent = value || '—';
    cell.append(caption, text); summary.append(cell);
  }
  function renderLines() {
    body.replaceChildren();
    allLines.forEach(line => {
      const tr = document.createElement('tr'); tr.dataset.poLineId = String(line.id); tr.id = `celiac-line-${line.id}`; tr.tabIndex = -1;
      const invalid = Boolean(line.error || (line.is_required !== false && !positiveWhole(line.requested_qty)));
      tr.classList.toggle('celiac-line-invalid', invalid); tr.setAttribute('aria-invalid', String(invalid));
      const cell = (value, className = '') => { const td = document.createElement('td'); td.textContent = value == null || value === '' ? '—' : value; if (className) td.className = className; tr.append(td); return td; };
      const selectCell = cell('', 'celiac-select-cell'); selectCell.textContent = '';
      const check = document.createElement('input'); check.type = 'checkbox'; check.checked = line.is_required !== false; check.disabled = true;
      check.setAttribute('aria-label', `${line.item_name}: ${check.checked ? 'required by the selected box' : cfg.snapshotBased ? 'not required for this request' : 'explicitly configured as not required'}`); selectCell.append(check);
      cell(line.po_number, 'mono'); cell(line.line_number, 'mono');
      const code = cell(line.item_code); const nupco = document.createElement('div'); nupco.className = 'cell-secondary'; nupco.textContent = line.nupco_code || ''; code.append(nupco);
      const name = cell('', 'celiac-item-name'); name.textContent = ''; const title = document.createElement('strong'); title.textContent = line.item_name; name.append(title);
      const rule = document.createElement('small'); rule.className = 'cell-secondary'; rule.textContent = line.is_required === false ? (cfg.snapshotBased ? 'Not required for this request' : 'Not required — configured in the selected box master') : `${line.denomination == null ? 'Not configured' : line.denomination} ${line.unit_of_measure || 'PCS'} per ${cfg.snapshotBased && line.item_category === 'BREAD' ? 'bread' : 'meal'}`; name.append(rule);
      cell(displayQty(line.remaining_eligible_qty ?? line.remaining_qty), 'quantity-cell');
      cell(displayQty(line.available_qty), 'quantity-cell');
      const requested = cell(line.requested_qty == null ? 'Not configured' : displayQty(line.requested_qty), 'quantity-cell celiac-requested-cell');
      if (invalid) { const issue = document.createElement('small'); issue.className = 'celiac-line-error'; issue.textContent = line.error || 'A valid denomination is required.'; requested.append(issue); }
      const prepare = cell(line.is_required === false ? 'Not required' : 'Select batches next', 'quantity-cell celiac-prepare-cell');
      prepare.title = 'Actual Quantity to Prepare is derived from stock selections on the full request preparation page.';
      body.append(tr);
    });
    if (!allLines.length) { const tr = document.createElement('tr'), td = document.createElement('td'); td.colSpan = 9; td.textContent = 'No open Celiac PO lines found for this Area and Purchase Order.'; tr.append(td); body.append(tr); }
    byId('celiacLineStatus').textContent = `${allLines.length} PO item lines · all displayed`;
    syncSelection();
  }
  async function loadLines() {
    if (!poId) return;
    lineController?.abort(); lineController = new AbortController();
    const expectedPo = poId, activeController = lineController;
    const url = new URL(cfg.lineUrl, document.baseURI); url.searchParams.set('po_id', poId);
    loading = true; syncSelection(); byId('celiacLineStatus').textContent = 'Calculating all PO items…';
    try {
      const data = await getData(url, activeController.signal);
      if (poId !== expectedPo || lineController !== activeController) return;
      allLines = resultRows(data); renderLines();
    } catch (exc) {
      if (exc.name === 'AbortError') return;
      byId('celiacLineStatus').textContent = 'Unable to validate PO items.'; showError(exc.message);
      allLines = [];
    } finally { if (lineController === activeController) { loading = false; syncSelection(); } }
  }
  lookup({prefix: 'celiacPo', endpoint: cfg.poUrl, initial: cfg.selectedPo, autoSingle: true,
    emptyMessage: 'No eligible Celiac Purchase Order found for this Area.', onClear: resetPo,
    onSelect(row) {
      poId = String(row.id); allLines = []; body.replaceChildren(); summary.replaceChildren(); summary.hidden = false; linesSection.hidden = false;
      addMeta('PO Number', row.po_number || row.text); addMeta('PO Date', row.po_date); addMeta('Status', row.status); addMeta('Area', row.area_name);
      byId('celiacLineSearch').value = ''; showError(''); loadLines();
    }});
  const findLines = () => {
    const query = byId('celiacLineSearch').value.trim().toLocaleLowerCase(); let matches = 0, first = null;
    body.querySelectorAll('tr[data-po-line-id]').forEach(row => {
      const matched = Boolean(query && row.textContent.toLocaleLowerCase().includes(query));
      row.classList.toggle('celiac-line-match', matched); if (matched) { matches++; first ||= row; }
    });
    byId('celiacLineStatus').textContent = query ? `${matches} matches · all ${allLines.length} PO lines remain displayed` : `${allLines.length} PO item lines · all displayed`;
    first?.scrollIntoView({block: 'nearest'});
  };
  byId('celiacLineSearchButton').addEventListener('click', findLines);
  byId('celiacLineSearch').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); findLines(); } });
  byId('celiacLineClearButton').addEventListener('click', () => { byId('celiacLineSearch').value = ''; findLines(); });
  poForm.addEventListener('submit', async event => {
    event.preventDefault(); showError('');
    if (submitting || loading || !poId || !requiredLines().length || invalidLines().length) { if (!submitting) showError('Correct every requested item before preparing the stock response.'); return; }
    submitting = true; syncSelection(); continueButton.textContent = 'Preparing Stock Response…';
    const csrf = poForm.querySelector('[name="csrf_token"]')?.value || document.querySelector('meta[name="csrf-token"]')?.content || '';
    try {
      const response = await fetch(poForm.action, {method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: {'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf},
        body: JSON.stringify({operations_order_id: poId, lines: Object.fromEntries(requiredLines().map(line => [String(line.id), String(line.requested_qty)])), return_to: poForm.querySelector('[name="return_to"]')?.value || ''})});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) { await loadLines(); throw new Error(data.error || 'The quantities changed. Review the updated lines before continuing.'); }
      if (!data.redirect) throw new Error('The selection was saved, but no preparation link was returned. Open View Request.');
      window.location.assign(data.redirect);
    } catch (exc) { showError(exc.message); }
    finally { submitting = false; continueButton.textContent = 'Prepare All Requested Items →'; syncSelection(); }
  });
  syncSelection();
})();
