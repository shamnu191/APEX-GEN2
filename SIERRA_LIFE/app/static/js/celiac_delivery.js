(() => {
  'use strict';
  const configElement = document.getElementById('celiacConfig');
  if (!configElement) return;
  const cfg = JSON.parse(configElement.textContent || '{}');
  const byId = id => document.getElementById(id);
  const error = byId('celiacError');
  const positiveWhole = value => /^[1-9]\d*$/.test(String(value ?? '').trim());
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
  function lookup({prefix, endpoint, emptyMessage, onSelect, onClear, autoSingle = false, initial = null}) {
    const input = byId(`${prefix}Search`), button = byId(`${prefix}SearchButton`);
    const options = byId(`${prefix}Options`), status = byId(`${prefix}Status`), hidden = byId(`${prefix}Id`);
    let selectedText = '', selectedId = '', controller = null, committedQuery = '', page = 1;
    const close = () => { options.hidden = true; input.setAttribute('aria-expanded', 'false'); };
    function choose(row) {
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
      const url = new URL(endpoint, document.baseURI);
      url.searchParams.set('q', committedQuery); url.searchParams.set('page', String(nextPage));
      button.disabled = true;
      try {
        const data = await getData(url, controller.signal);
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
          if (row.po_number) {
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
        if (exc.name === 'AbortError') return;
        status.textContent = exc.message; showError(exc.message); close();
      } finally { if (controller === localController) button.disabled = false; }
    }
    input.addEventListener('input', () => {
      input.setCustomValidity('');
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
    else load(1, false, true);
    return {load, choose};
  }

  const requestForm = byId('celiacRequestForm');
  if(requestForm){requestForm.querySelectorAll('[name="replacement_allowed"]').forEach(el=>{el.checked=false;el.addEventListener('change',()=>{const inline=requestForm.querySelector('[data-replacement-error]');if(inline)inline.hidden=true;});});requestForm.addEventListener('invalid',event=>{if(event.target.name==='replacement_allowed'){const inline=requestForm.querySelector('[data-replacement-error]');if(inline)inline.hidden=false;}},true);}
  if (requestForm) {
    lookup({prefix: 'celiacArea', endpoint: cfg.areaUrl, initial: cfg.initialArea,
      emptyMessage: 'No authorized Celiac areas found. Your assigned Celiac Sales Orders must be available before submitting a request.'});
    let submitting = false;
    requestForm.addEventListener('submit', event => {
      showError('');
      let message = '';
      if (!positiveWhole(byId('celiacAreaId').value)) message = 'Choose an authorized Area from the search results.';
      else if (!byId('celiacHospital').value.trim()) message = 'Hospital Name is required.';
      else if (!positiveWhole(byId('celiacMeals').value)) message = 'Number of Meals must be a positive whole number.';
      else if (!requestForm.querySelector('input[name="replacement_allowed"]:checked')) message = 'Replacement Allowed is required. Choose Yes or No.';
      if (message || submitting) { event.preventDefault(); if (message) showError(message); return; }
      byId('celiacHospital').value = byId('celiacHospital').value.trim();
      submitting = true; byId('celiacSubmit').disabled = true; byId('celiacSubmit').textContent = 'Submitting…';
    });
    return;
  }

  const poForm = byId('celiacPoForm');
  if (!poForm) return;
  const selected = new Map((cfg.selectedLines || []).map(row => [String(row.id), String(row.requested_qty || '')]));
  let poId = '', lineController = null, linePage = 1, lineQuery = '', lineHasMore = false, submitting = false;
  const summary = byId('celiacSelectedPo'), linesSection = byId('celiacPoLinesSection'), body = byId('celiacPoLineBody');
  const continueButton = byId('celiacContinue');
  function syncSelection() {
    const count = selected.size;
    byId('celiacSelectionStatus').textContent = count ? `${count} PO item${count === 1 ? '' : 's'} selected. Enter a positive quantity for each selected item.` : 'No PO items selected.';
    continueButton.disabled = !poId || !count || [...selected.values()].some(value => !positiveWhole(value)) || submitting;
  }
  function resetPo() {
    lineController?.abort(); poId = ''; selected.clear(); body.replaceChildren();
    summary.hidden = true; linesSection.hidden = true; byId('celiacLineSearch').value = ''; lineQuery = ''; syncSelection();
  }
  function addMeta(label, value) {
    const cell = document.createElement('div'); cell.className = 'system-detail';
    const caption = document.createElement('span'); caption.textContent = label;
    const text = document.createElement('strong'); text.textContent = value || '—';
    cell.append(caption, text); summary.append(cell);
  }
  async function loadLines(page = 1) {
    if (!poId) return;
    lineController?.abort(); lineController = new AbortController();
    const expectedPo = poId, activeController = lineController;
    const url = new URL(cfg.lineUrl, document.baseURI);
    url.searchParams.set('po_id', poId); url.searchParams.set('page', String(page)); url.searchParams.set('q', lineQuery);
    byId('celiacLineStatus').textContent = 'Loading PO items…';
    try {
      const data = await getData(url, lineController.signal);
      if (poId !== expectedPo || lineController !== activeController) return;
      body.replaceChildren(); linePage = Number(data.page || page); lineHasMore = hasMore(data);
      const rows = resultRows(data);
      rows.forEach(line => {
        const id = String(line.id), tr = document.createElement('tr'); tr.dataset.poLineId = id;
        const selectCell = document.createElement('td'), check = document.createElement('input');
        check.type = 'checkbox'; check.checked = selected.has(id); check.setAttribute('aria-label', `Select ${line.item_name}`);
        check.disabled = !positiveWhole(line.remaining_qty);
        selectCell.append(check); tr.append(selectCell);
        const cell = (value, className = '') => { const td = document.createElement('td'); td.textContent = value == null || value === '' ? '—' : value; if (className) td.className = className; tr.append(td); return td; };
        cell(line.po_number, 'mono'); cell(line.line_number, 'mono');
        const itemCell = cell(line.item_code); const nupco = document.createElement('div'); nupco.className = 'cell-secondary'; nupco.textContent = line.nupco_code || ''; itemCell.append(nupco);
        cell(line.item_name); cell(displayQty(line.po_qty), 'quantity-cell'); cell(displayQty(line.remaining_qty), 'quantity-cell');
        cell(line.available_qty == null ? '—' : displayQty(line.available_qty), 'quantity-cell');
        const quantityCell = document.createElement('td'), quantity = document.createElement('input');
        quantity.type = 'text'; quantity.inputMode = 'numeric'; quantity.pattern = '[0-9]*'; quantity.dataset.celiacQty = '1';
        quantity.placeholder = 'Quantity'; quantity.setAttribute('aria-label', `Quantity to Prepare for ${line.item_name}`);
        quantity.value = selected.get(id) || ''; quantity.disabled = !check.checked;
        function validateQuantity() {
          quantity.setCustomValidity('');
          if (check.checked) {
            selected.set(id, quantity.value.trim());
            if (!positiveWhole(quantity.value)) quantity.setCustomValidity('Enter a positive whole quantity.');
            else if (BigInt(quantity.value) > BigInt(String(line.remaining_qty))) quantity.setCustomValidity('Quantity exceeds the remaining eligible PO quantity.');
          }
          syncSelection();
        }
        check.addEventListener('change', () => {
          quantity.disabled = !check.checked; quantity.required = check.checked;
          if (check.checked) { selected.set(id, quantity.value.trim()); quantity.focus(); }
          else { selected.delete(id); quantity.value = ''; quantity.setCustomValidity(''); }
          validateQuantity();
        });
        quantity.required = check.checked; quantity.addEventListener('input', validateQuantity);
        quantityCell.append(quantity); tr.append(quantityCell); body.append(tr);
        if (check.checked) validateQuantity();
      });
      if (!rows.length) { const tr = document.createElement('tr'), td = document.createElement('td'); td.colSpan = 9; td.textContent = 'No eligible item lines found for the selected Celiac PO.'; tr.append(td); body.append(tr); }
      byId('celiacLineStatus').textContent = data.total == null ? `${rows.length} item lines on this page` : `${displayQty(data.total)} matching PO item lines`;
      byId('celiacLinePager').hidden = linePage === 1 && !lineHasMore;
      byId('celiacLinePageStatus').textContent = `Page ${linePage}${data.pages ? ` of ${data.pages}` : ''}`;
      byId('celiacLinePrev').disabled = linePage <= 1; byId('celiacLineNext').disabled = !lineHasMore;
      window.ApexPagination.enhance(byId('celiacLinePager'),{page:linePage,pages:data.pages,total:data.total,recordLabel:'PO item lines',onPageChange:loadLines});
      syncSelection();
    } catch (exc) {
      if (exc.name === 'AbortError') return;
      body.replaceChildren(); byId('celiacLineStatus').textContent = 'Unable to load PO items.'; showError(exc.message);
    }
  }
  lookup({prefix: 'celiacPo', endpoint: cfg.poUrl, initial: cfg.selectedPo, autoSingle: true,
    emptyMessage: 'No eligible Celiac Purchase Order found for this Area.', onClear: resetPo,
    onSelect(row) {
      const nextId = String(row.id);
      if (poId && poId !== nextId) selected.clear();
      poId = nextId; summary.replaceChildren(); summary.hidden = false; linesSection.hidden = false;
      addMeta('PO Number', row.po_number || row.text); addMeta('PO Date', row.po_date); addMeta('Status', row.status); addMeta('Area', row.area_name);
      lineQuery = ''; byId('celiacLineSearch').value = ''; showError(''); loadLines(1); syncSelection();
    }});
  const searchLines = () => { lineQuery = byId('celiacLineSearch').value.trim(); loadLines(1); };
  byId('celiacLineSearchButton').addEventListener('click', searchLines);
  byId('celiacLineSearch').addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); searchLines(); } });
  byId('celiacLineClearButton').addEventListener('click', () => { byId('celiacLineSearch').value = ''; lineQuery = ''; loadLines(1); });
  byId('celiacLinePrev').addEventListener('click', () => loadLines(Math.max(1, linePage - 1)));
  byId('celiacLineNext').addEventListener('click', () => { if (lineHasMore) loadLines(linePage + 1); });
  poForm.addEventListener('submit', event => {
    showError('');
    if (submitting || !poId || !selected.size || [...selected.values()].some(value => !positiveWhole(value))) {
      event.preventDefault(); if (!submitting) showError('Select a Celiac PO and enter positive quantities for its selected items.'); return;
    }
    const inputs = byId('celiacSelectedInputs'); inputs.replaceChildren();
    selected.forEach((value, id) => {
      const input = document.createElement('input'); input.type = 'hidden'; input.name = `requested_qty[${id}]`; input.value = value; inputs.append(input);
    });
    // Selecting a different unsubmitted PO/item set invalidates any tab draft.
    // The server independently rejects stale line IDs and submitted PO changes.
    try { window.ApexWorkspaceStorage.session.removeItem(`apexWarehouseDraft:${cfg.actorId}:${cfg.requestId}:0`); } catch (_) {}
    submitting = true; continueButton.disabled = true; continueButton.textContent = 'Preparing Stock Response…';
  });
  syncSelection();
})();
