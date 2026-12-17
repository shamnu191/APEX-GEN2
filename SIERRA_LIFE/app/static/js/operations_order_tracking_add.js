(() => {
  'use strict';
  const cfg = window.OPS_MULTI_ENTRY_CONFIG || {};
  const salesRestricted = Boolean(cfg.salesRestricted);
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const errorBox = document.getElementById('opsMultiEntryError');
  const step1 = document.getElementById('opsOrderStep1');
  const poInput = document.getElementById('opsMultiPoNumber');
  const addPoButton = document.getElementById('opsMultiAddPo');
  const changePoButton = document.getElementById('opsMultiChangePo');
  const poState = document.getElementById('opsMultiPoState');
  const orderContext = document.getElementById('opsMultiOrderContext');
  const productSection = document.getElementById('opsMultiProductSection');
  const additionalSection = document.getElementById('opsMultiAdditionalSection');
  const lineBody = document.getElementById('opsMultiLineBody');
  const emptyState = document.getElementById('opsMultiLinesEmpty');
  const addLineButton = document.getElementById('opsMultiAddLine');
  const saveButtons = [...document.querySelectorAll('[data-ops-multi-save]')];
  const backLinks = [...document.querySelectorAll('[data-ops-entry-back]')];

  const submissionToken = typeof crypto.randomUUID === 'function' ? crypto.randomUUID()
    : Array.from(crypto.getRandomValues(new Uint8Array(20)),n=>n.toString(16).padStart(2,'0')).join('');
  let poAccepted = false;
  let existingPo = false;
  let loadedPo = null;
  const closedInput = document.getElementById('opsPoClosed');
  const closureChanged = () => existingPo && closedInput.checked !== Boolean(loadedPo?.po_closed);
  let rowSerial = 0;
  let dirty = false;
  let saving = false;
  let currentStep = 1;
  let itemOverlay = null;
  let overlayAnchor = null;
  let overlayRow = null;
  let itemSearchSerial = 0;
  let itemSearchController = null;
  let itemSearchTimer = null;
  let activeItemIndex = -1;
  let nextNewLineNumber = 10;

  document.body.classList.add('operations-entry-page');

  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));

  // Load, save and discard rebase only this PO. A saved line does not
  // acknowledge edits to a different line or the PO header.
  function cleanOrder() {
    document.querySelectorAll('[data-ops-entry-step],#opsPoSaveBar').forEach(
      section => window.ApexWorkspaceSwitch?.markClean(section));
  }
  function orderChanged() {
    return window.ApexWorkspaceSwitch?.hasUnsavedChanges() ?? dirty;
  }
  const markDirty = () => { if (!saving) dirty = true; };
  const showError = (message) => {
    if (!errorBox) return;
    errorBox.textContent = message || '';
    errorBox.hidden = !message;
    if (message) errorBox.scrollIntoView({block:'nearest'});
  };
  const api = async (url, options = {}) => {
    const headers = {...(options.headers || {}), Accept:'application/json'};
    if ((options.method || 'GET').toUpperCase() !== 'GET' && csrf) headers['X-CSRFToken'] = csrf;
    const response = await fetch(url, {...options, headers, credentials:'same-origin'});
    const type = String(response.headers.get('content-type') || '').toLowerCase();
    const text = await response.text();
    if (!type.includes('application/json')) {
      if (new URL(response.url, location.origin).pathname.includes('/login')) throw new Error('Your session has expired. Sign in again to search or save.');
      throw new Error(`The server returned an unexpected response (HTTP ${response.status}). Please try again.`);
    }
    let data;
    try { data = JSON.parse(text); }
    catch (_) { throw new Error('The server returned an invalid response. Please try again.'); }
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('The server returned an invalid response. Please try again.');
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || `Request failed (HTTP ${response.status}).`);
    return data;
  };
  const field = (id) => document.getElementById(id)?.value?.trim() || '';
  const rows = () => [...lineBody.querySelectorAll('[data-ops-multi-line]')];
  const existingRows = () => rows().filter((row) => row.dataset.existing === '1');
  const newRows = () => rows().filter((row) => row.dataset.existing !== '1');
  const syncSave = () => saveButtons.forEach((button) => { button.disabled = saving || !poAccepted || rows().length === 0; button.textContent=salesRestricted ? 'Submit for Approval' : 'Save Changes'; });
  const syncEmpty = () => { if (emptyState) emptyState.hidden = rows().length > 0; syncSave(); };

  const setStep = (step, {focus = true} = {}) => {
    currentStep = Math.max(1, Math.min(3, Number(step) || 1));
    closeItemOverlay();
    step1.hidden = false;
    productSection.hidden = !poAccepted;
    additionalSection.hidden = !poAccepted;
    if (focus && poAccepted) productSection.scrollIntoView({block:'nearest'});
  };

  const decimalWithVat = (raw, vat) => {
    const text = String(raw ?? '').trim();
    if (!/^-?\d+(?:\.\d{0,3})?$/.test(text) || !['0','15'].includes(String(vat))) return '';
    const negative = text.startsWith('-');
    const [whole, fraction=''] = text.replace(/^-/, '').split('.');
    const mills = BigInt(whole) * 1000n + BigInt((fraction + '000').slice(0,3));
    const result = String(vat) === '15' ? (mills * 115n + 50n) / 100n : mills;
    return `${negative && result !== 0n ? '-' : ''}${result / 1000n}.${String(result % 1000n).padStart(3,'0')}`;
  };

  const ensureOverlay = () => {
    if (itemOverlay) return itemOverlay;
    itemOverlay = document.createElement('div');
    itemOverlay.id = 'opsEntryItemResults';
    itemOverlay.className = 'lookup-results ops-entry-item-overlay';
    itemOverlay.setAttribute('role', 'listbox');
    itemOverlay.setAttribute('aria-label', 'Active Item results');
    itemOverlay.hidden = true;
    document.body.append(itemOverlay);
    // Keep keyboard focus on the combobox while a mouse/touch result is chosen.
    itemOverlay.addEventListener('mousedown', (event) => event.preventDefault());
    itemOverlay.addEventListener('workspace-overlay-dismiss', closeItemOverlay);
    return itemOverlay;
  };
  const closeItemOverlay = () => {
    clearTimeout(itemSearchTimer); itemSearchTimer = null;
    itemSearchController?.abort(); itemSearchController = null; itemSearchSerial += 1;
    if (overlayAnchor) {
      overlayAnchor.setAttribute('aria-expanded', 'false');
      overlayAnchor.removeAttribute('aria-activedescendant');
      overlayAnchor.removeAttribute('aria-busy');
    }
    activeItemIndex = -1;
    if (!itemOverlay) return;
    itemOverlay.hidden = true;
    itemOverlay.removeAttribute('aria-busy');
    itemOverlay.replaceChildren();
    overlayAnchor = null;
    overlayRow = null;
  };
  const setActiveItem = (index) => {
    const options = [...(itemOverlay?.querySelectorAll('.ops-entry-overlay-option') || [])];
    if (!options.length) return;
    activeItemIndex = (index + options.length) % options.length;
    options.forEach((option, at) => {
      option.classList.toggle('is-active', at === activeItemIndex);
      option.setAttribute('aria-selected', at === activeItemIndex ? 'true' : 'false');
    });
    const active = options[activeItemIndex];
    overlayAnchor?.setAttribute('aria-activedescendant', active.id);
    active.scrollIntoView({block:'nearest'});
  };
  const renderItemOverlay = (row, input, results, {message = '', loading = false, refreshing = false} = {}) => {
    const overlay = ensureOverlay();
    overlay.replaceChildren();
    if (overlayAnchor && overlayAnchor !== input) {
      overlayAnchor.setAttribute('aria-expanded', 'false');
      overlayAnchor.removeAttribute('aria-activedescendant');
      overlayAnchor.removeAttribute('aria-busy');
    }
    overlayAnchor = input;
    overlayRow = row;
    activeItemIndex = -1;
    input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-expanded', 'true');
    input.setAttribute('aria-busy', loading ? 'true' : 'false');
    overlay.setAttribute('aria-busy', loading ? 'true' : 'false');
    if (refreshing) {
      const status = document.createElement('div'); status.className = 'lookup-empty';
      status.setAttribute('role','status'); status.textContent = 'Refreshing saved lookup…'; overlay.append(status);
    }
    if (message || !results.length) {
      const status = document.createElement('div'); status.className = 'lookup-empty';
      status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
      status.textContent = message || 'No active items match. Try an Item Code, NUPCO Code or Product Name.';
      overlay.append(loading && window.ApexModuleLoading ? window.ApexModuleLoading.localCard('Item Master',true) : status);
    } else results.slice(0, 20).forEach((item, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.disabled = refreshing;
      button.tabIndex = -1;
      button.id = `opsEntryItemOption-${index}`;
      button.dataset.itemId = String(item.id);
      button.setAttribute('role', 'option'); button.setAttribute('aria-selected', 'false');
      button.className = 'lookup-option ops-item-option ops-entry-overlay-option';
      button.innerHTML = `<div><strong>${esc(item.nupco_code || '—')}</strong><b>${esc(item.item_name || '—')}</b></div><span>${esc(item.item_code || '')}${item.item_type ? ` · ${esc(item.item_type)}` : ''}</span>`;
      button.addEventListener('pointermove', () => { if (activeItemIndex !== index) setActiveItem(index); });
      button.addEventListener('click', () => selectItem(row, item));
      overlay.append(button);
    });
    // One positioning owner, with the actual input even though this is a portal.
    window.ApexWorkspaceOverlays.bind(overlay, input, {matchWidth:true, maxHeight:320});
    overlay.hidden = false;
  };
  const clearItemSelection = (row, source) => {
    if (row.dataset.existing === '1' && row.dataset.editing !== '1') return;
    const selected = row._selectedItem;
    if (!selected) return;
    const nupco = row.querySelector('[data-line-nupco]');
    const product = row.querySelector('[data-line-product]');
    const expected = source === 'nupco' ? selected.nupco_code : selected.item_name;
    const input = source === 'nupco' ? nupco : product;
    if ((input?.value || '') === String(expected || '')) return;
    row._selectedItem = null;
    row.dataset.itemId = '';
    if (source === 'nupco' && product) product.value = '';
    if (source === 'name' && nupco) nupco.value = '';
    const meta = row.querySelector('[data-line-item-meta]');
    if (meta) meta.textContent = 'Select one Item Master product.';
  };
  const selectItem = (row, item) => {
    const focus = overlayAnchor;
    row._selectedItem = item;
    row.dataset.itemId = String(item.id);
    row.querySelector('[data-product-display]').textContent=item.item_name || '';
    row.querySelector('[data-product-codes]').textContent=[item.item_code,item.nupco_code].filter(Boolean).join(' · ');
    row.querySelector('[data-line-nupco]').value = item.nupco_code || '';
    row.querySelector('[data-line-product]').value = item.item_name || '';
    row.querySelector('[data-line-item-meta]').textContent = [item.item_code, item.item_type].filter(Boolean).join(' · ') || 'Item Master linked';
    closeItemOverlay();
    focus?.focus({preventScroll:true});
    markDirty();
    showError('');
  };
  const runItemSearch = async (row, mode) => {
    if (row.dataset.existing === '1' && row.dataset.editing !== '1') return;
    const input = row.querySelector(mode === 'nupco' ? '[data-line-nupco]' : '[data-line-product]');
    if (!input || input.readOnly || !row.isConnected) return;
    const q = (input?.value || '').trim();
    closeItemOverlay();
    if (!q) return renderItemOverlay(row, input, [], {message:'Type an Item Code, NUPCO Code or Product Name.'});
    const run = itemSearchSerial;
    itemSearchController = new AbortController();
    renderItemOverlay(row, input, [], {message:'Searching active items…', loading:true});
    try {
      const url = new URL(cfg.itemLookupUrl, location.origin);
      url.searchParams.set('q', q);
      // The existing name mode searches all three canonical identification fields.
      url.searchParams.set('mode', 'name');
      const signal = itemSearchController.signal;
      const fallback = () => api(url, {signal});
      const data = window.ApexBrowserCache
        ? await window.ApexBrowserCache.lookup('sales_items',{q,mode:'name'},{signal,fallback,onCached:saved=>{
          if (run === itemSearchSerial && overlayAnchor === input && row.isConnected && q === input.value.trim() && !input.readOnly)
            renderItemOverlay(row,input,saved.results,{loading:true,refreshing:true});
        }}) : await fallback();
      if (run !== itemSearchSerial || overlayAnchor !== input || !row.isConnected ||
          q !== input.value.trim() || input.readOnly) return;
      if (!Array.isArray(data.results)) throw new Error('The server returned an invalid item search response. Please try again.');
      renderItemOverlay(row, input, data.results);
    } catch (error) {
      if (run === itemSearchSerial && error.name !== 'AbortError' && overlayAnchor === input &&
          row.isConnected && q === input.value.trim() && !input.readOnly) renderItemOverlay(row, input, [], {message:error.message});
    } finally {
      if (run === itemSearchSerial) itemSearchController = null;
    }
  };

  let refreshLookup = null;
  window.addEventListener('apex:lookup-cache-revalidating', () => {
    if (itemOverlay && !itemOverlay.hidden && overlayRow && overlayAnchor) {
      refreshLookup = {row:overlayRow, mode:overlayAnchor.matches('[data-line-nupco]')?'nupco':'name'};
      closeItemOverlay();
    }
  });
  window.addEventListener('apex:lookup-cache-refresh', () => {
    const saved = refreshLookup; refreshLookup = null;
    if (saved?.row.isConnected) void runItemSearch(saved.row,saved.mode);
  });
  window.addEventListener('apex:lookup-cache-invalidated', event => {
    if(event.detail?.datasets && !event.detail.datasets.includes('sales_items'))return;
    refreshLookup=null;closeItemOverlay();
  });

  const updatePrice = (row) => {
    if (salesRestricted) return;
    const price = row.querySelector('[data-line-price]')?.value || '';
    const vat = row.querySelector('[data-line-vat]')?.value || '';
    const output = row.querySelector('[data-line-price-vat]');
    if (output) output.value = decimalWithVat(price, vat);
  };

  const bindRow = (row) => {
    ['nupco','name'].forEach((mode) => {
      const input = row.querySelector(mode === 'nupco' ? '[data-line-nupco]' : '[data-line-product]');
      if (!input) return;
      const searchButton = row.querySelector(`[data-item-search-button="${mode}"]`);
      input.id = `opsEntryItem-${row.dataset.opsMultiLine}-${mode}`;
      input.placeholder = 'Code / NUPCO / Name';
      input.title = 'Search active items by Item Code, NUPCO Code or Product Name';
      input.setAttribute('aria-label', `${mode === 'nupco' ? 'NUPCO Code' : 'Product Name'} — search Item Code, NUPCO Code or Name`);
      input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list');
      input.setAttribute('aria-controls', 'opsEntryItemResults'); input.setAttribute('aria-expanded', 'false');
      const queueSearch = () => { clearTimeout(itemSearchTimer); itemSearchTimer = setTimeout(() => runItemSearch(row, mode), 300); };
      input.addEventListener('input', event => {
        clearItemSelection(row, mode); closeItemOverlay(); markDirty();
        if (!event.isComposing && input.value.trim()) queueSearch();
      });
      input.addEventListener('focus', () => {
        if (overlayAnchor && overlayAnchor !== input) closeItemOverlay();
        if (!input.readOnly && !row._selectedItem) {
          if (input.value.trim()) queueSearch();
          else renderItemOverlay(row, input, [], {message:'Type an Item Code, NUPCO Code or Product Name.'});
        }
      });
      input.addEventListener('click', () => {
        if (!input.readOnly && !row._selectedItem && (!itemOverlay || itemOverlay.hidden)) queueSearch();
      });
      input.addEventListener('keydown', event => {
        if (event.isComposing || input.readOnly) return;
        const visible = overlayAnchor === input && itemOverlay && !itemOverlay.hidden;
        const options = visible ? [...itemOverlay.querySelectorAll('.ops-entry-overlay-option')] : [];
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault();
          if (options.length) setActiveItem(event.key === 'ArrowDown' ? activeItemIndex + 1 : activeItemIndex < 0 ? options.length - 1 : activeItemIndex - 1);
          else runItemSearch(row, mode);
        } else if (event.key === 'Enter') {
          event.preventDefault();
          if (options.length) options[Math.max(0, activeItemIndex)].click(); else runItemSearch(row, mode);
        } else if (event.key === 'Escape') {
          event.preventDefault(); event.stopPropagation(); closeItemOverlay();
        } else if (event.key === 'Tab') closeItemOverlay();
      });
      input.addEventListener('blur', event => { if (event.relatedTarget !== searchButton) closeItemOverlay(); });
      searchButton?.addEventListener('click', () => { input.focus({preventScroll:true}); runItemSearch(row, mode); });
    });
    row.querySelectorAll('input,textarea,select').forEach((input) => {
      if (!input.matches('[data-line-nupco],[data-line-product]')) input.addEventListener('input', markDirty);
    });
    row.querySelector('[data-line-price]')?.addEventListener('input', () => updatePrice(row));
    row.querySelectorAll('[data-line-vat]').forEach((radio) => radio.addEventListener('change', () => { updatePrice(row); markDirty(); }));
  };

  const priceCells = (id, existing, data = {}) => salesRestricted ? '' : `
      <td><input aria-label="Price without VAT" type="number" data-line-price step="0.001" inputmode="decimal" placeholder="0.000" value="${esc(data.price_wo_vat ?? '')}" ${existing ? 'readonly' : ''}></td>
      <td><select aria-label="VAT" data-line-vat ${existing ? 'disabled' : ''}><option value="" ${existing && data.vat_rate == null ? 'selected' : ''}>—</option><option value="15" ${(data.vat_rate == null ? !existing : Number(data.vat_rate) === 15) ? 'selected' : ''}>15%</option><option value="0" ${data.vat_rate != null && Number(data.vat_rate) === 0 ? 'selected' : ''}>0%</option></select></td>`;
  const priceWithVatCell = (existing, data = {}) => salesRestricted ? '' : `<td><input aria-label="Price with VAT" type="text" data-line-price-vat readonly class="readonly-faded" value="${esc(data.price_w_vat ?? '')}" placeholder="Calculated" tabindex="-1"></td>`;
  const openingCell = (existing, data={}) => salesRestricted ? '' : `<td><input aria-label="Historical opening remaining" data-line-opening type="text" inputmode="numeric" placeholder="No opening" value="${esc(data.imported_remaining_qty ?? '')}" ${existing ? 'readonly' : ''}></td>`;
  const specialDetails = (existing, data={}) => salesRestricted ? '' : `
      <label class="form-field"><span>Line type</span><select data-line-type ${existing ? 'disabled' : ''}><option value="NORMAL" ${data.line_type !== 'PENALTY' ? 'selected' : ''}>Normal</option><option value="PENALTY" ${data.line_type === 'PENALTY' ? 'selected' : ''}>Penalty</option></select></label>
      <div data-penalty-fields ${data.line_type === 'PENALTY' ? '' : 'hidden'}><label class="form-field"><span>Penalty value</span><input data-line-penalty-value type="text" inputmode="decimal" placeholder="Negative value, e.g. -500" value="${esc(data.adjustment_value ?? '')}" ${existing ? 'readonly' : ''}></label>
      <label class="form-field"><span>Penalty description</span><input data-line-penalty-description maxlength="500" value="${esc(data.adjustment_description ?? '')}" ${existing ? 'readonly' : ''}></label>
      ${existing ? '' : '<button type="button" class="btn btn-ghost btn-small" data-penalty-po-level>PO-level: no item</button>'}</div>
      <label class="ops-po-opening-ack"><input type="checkbox" data-line-opening-ack ${existing ? 'disabled' : ''}> Reviewed existing bookings / holds for opening correction</label>
      <small class="ops-po-detail-note">Historical Opening is a saved opening balance. Blank leaves it unchanged; zero and negative values are valid. Penalties keep zero quantity and VAT.</small>`;
  const productCell = (existing, data={}) => `<td class="remote-field ops-po-product">
      <strong class="ops-po-product-name" data-product-display>${esc(data.product_name || 'Select a product')}</strong>
      <small class="ops-po-product-codes" data-product-codes>${esc([data.item_code,data.nupco_code].filter(Boolean).join(' · '))}</small>
      <div class="ops-po-lookup-fields" ${existing ? 'hidden' : ''}>
        <div class="ops-entry-item-search"><input type="search" data-line-product autocomplete="off" ${existing ? 'readonly' : ''}><button class="btn btn-ghost btn-small" type="button" data-item-search-button="name" ${existing ? 'disabled' : ''}>Search</button></div>
        <div class="ops-entry-item-search"><input type="search" data-line-nupco autocomplete="off" ${existing ? 'readonly' : ''}><button class="btn btn-ghost btn-small" type="button" data-item-search-button="nupco" ${existing ? 'disabled' : ''}>Find code</button></div>
        <small class="ops-entry-cell-meta" data-line-item-meta></small>
      </div>
      <details class="ops-po-details"><summary>More Details</summary><div class="ops-po-detail-grid">
        ${existing ? `<label class="form-field"><span>Delivery Type</span><input type="text" data-line-hospital maxlength="300" readonly></label><label class="form-field"><span>Delivery Location</span><input type="text" data-line-delivery-location maxlength="300" readonly></label>` : ''}
        ${existing ? (salesRestricted ? ['remarks','tender','hospital_internal_po','moh_code','hospital_code'] : ['area','type','remarks','tender','hospital_internal_po','moh_code','hospital_code']).map(key=>`<label class="form-field"><span>${esc(key.replaceAll('_',' '))}</span><input data-existing-extra="${key}" value="${esc(data[key]||'')}" readonly></label>`).join('') : ''}
        ${specialDetails(existing,data)}
        ${existing ? `<small class="ops-po-detail-note">Hold ${esc(data.on_hold||0)} · Booked ${esc(data.booked||0)} · Delivered ${esc(data.delivered||0)}</small>` : ''}
      </div></details></td>`;
  const showLineState = (row) => {
    const cancelled=Boolean(row.querySelector('[data-line-cancelled]')?.checked);
    row.classList.toggle('is-cancelled',cancelled);
    const badge=row.querySelector('[data-line-status]');
    if(badge){badge.textContent=cancelled?'Cancelled':'Existing';badge.classList.toggle('is-cancelled',cancelled);}
  };
  const bindSpecial = (row) => {
    if (salesRestricted) return;
    row.querySelector('[data-line-type]').addEventListener('change', () => {
      const penalty = row.querySelector('[data-line-type]').value === 'PENALTY';
      row.querySelector('[data-penalty-fields]').hidden = !penalty;
      if (penalty) {
        row.querySelector('[data-line-quantity]').value='0';
        row.querySelector('[data-line-opening]').value='0';
        row.querySelector('[data-line-price]').value='0';
        row.querySelector('[data-line-vat]').value='0';
        row.querySelector('[data-line-price-vat]').value='0.000';
      }
      markDirty();
    });
    row.querySelector('[data-penalty-po-level]')?.addEventListener('click', () => {
      row.dataset.itemId=''; row._selectedItem=null;
      row.querySelector('[data-line-nupco]').value=''; row.querySelector('[data-line-product]').value='';
      row.querySelector('[data-line-item-meta]').textContent='PO-level penalty: linked to this PO, no product stock.';markDirty();
    });
  };
  const collectSpecial = (row, data, original=null) => {
    if (salesRestricted) return;
    const kind=row.querySelector('[data-line-type]').value;
    if (!original) data.line_type=kind;
    if (kind==='PENALTY') {
      const amount=row.querySelector('[data-line-penalty-value]').value.trim();
      const description=row.querySelector('[data-line-penalty-description]').value.trim();
      if (!/^-[0-9]+(?:\.[0-9]{1,3})?$/.test(amount) || Number(amount)>=0) throw new Error('Explicit penalties require a negative value using up to 3 decimal places.');
      if (!description) throw new Error('A penalty description is required.');
      if (!original || amount!==String(original.adjustment_value ?? '')) data.adjustment_value=amount;
      if (!original || description!==String(original.adjustment_description ?? '')) data.adjustment_description=description;
    }
    const input=row.querySelector('[data-line-opening]').value.trim();
    const old=original?.imported_remaining_qty;
    if (input!=='' && (!original || old===null || old===undefined || input!==String(old))) {
      if (!/^-?\d+$/.test(input)) throw new Error('Historical opening Remaining must be a signed whole number.');
      data.imported_remaining_qty=input;
      data.opening_reason=field('opsPoUpdateRemarks') || 'Historical opening updated in PO editor.';
      if (original?.opening_version!=null) data.opening_version=Number(original.opening_version);
      data.acknowledge_commitments=row.querySelector('[data-line-opening-ack]').checked;
    }
  };
  const addLine = () => {
    const id = ++rowSerial;
    const number = String(nextNewLineNumber).padStart(5, '0');
    nextNewLineNumber += 10;
    const tr = document.createElement('tr');
    tr.dataset.opsMultiLine = String(id);
    tr.dataset.existing = '0';
    tr.dataset.lineNumber = number;
    tr.dataset.itemId = '';
    tr.innerHTML = `
      <td class="ops-entry-line-cell"><input class="mono" data-line-number value="${number}" maxlength="80" aria-label="PO Line Number" required><span class="ops-entry-row-badge is-new">New</span><button class="ops-entry-remove-link" type="button" data-line-remove>Remove</button></td>
      ${productCell(false)}<td><input aria-label="Schedule date" type="date" data-line-schedule></td>${priceCells(id,false)}
      <td><input aria-label="Quantity" type="text" data-line-quantity inputmode="numeric"></td>${openingCell(false)}${priceWithVatCell(false)}
      <td class="ops-po-cancel-cell"><span class="muted">Save line first</span></td>`;
    lineBody.append(tr);
    bindRow(tr); bindSpecial(tr);
    tr.querySelector('[data-line-remove]').addEventListener('click', () => { if (overlayRow === tr) closeItemOverlay(); tr.remove(); syncEmpty(); markDirty(); });
    syncEmpty();
    markDirty();
    tr.querySelector('[data-line-product]')?.focus();
  };

  const setExistingEditable = (row, enabled) => {
    if (!enabled && overlayRow === row) closeItemOverlay();
    row.dataset.editing = enabled ? '1' : '0';
    row.querySelector('.ops-po-lookup-fields').hidden = !enabled || salesRestricted;
    row.querySelectorAll('[data-existing-extra]').forEach(el=>{el.readOnly=!enabled;if(!enabled)el.value=row._original?.[el.dataset.existingExtra]||'';});
    row.querySelectorAll('[data-line-nupco],[data-line-product],[data-line-schedule],[data-line-quantity],[data-line-price],[data-line-hospital],[data-line-delivery-location]').forEach((el) => { el.readOnly = !enabled; });
    row.querySelectorAll('[data-item-search-button]').forEach((el) => { el.disabled = !enabled; });
    row.querySelectorAll('[data-line-vat]').forEach((el) => { el.disabled = !enabled; });
    row.querySelectorAll('[data-line-penalty-value],[data-line-penalty-description],[data-line-opening-reason]').forEach(el=>el.readOnly=!enabled);
    const opening=row.querySelector('[data-line-opening]'); if(opening)opening.readOnly=!enabled || (row._original?.opening_version!=null && !cfg.canCorrectOpening);
    const ack=row.querySelector('[data-line-opening-ack]'); if(ack)ack.disabled=!enabled || !cfg.canCorrectOpening;
    if(salesRestricted){row.querySelectorAll('[data-line-nupco],[data-line-product]').forEach(el=>el.readOnly=true);row.querySelectorAll('[data-item-search-button]').forEach(el=>el.disabled=true);}
    const reason = row.querySelector('[data-line-edit-reason-wrap]');
    if (reason) reason.hidden = !enabled;
    const button = row.querySelector('[data-line-enable-edit]');
    if (button) button.textContent = enabled ? 'Cancel Edit' : 'Edit';
    if (!enabled && row._original) applyExistingValues(row, row._original);
  };

  const applyExistingValues = (row, data) => {
    row.dataset.itemId = String(data.item_id || '');
    row.querySelector('[data-product-display]').textContent=data.product_name||'PO-level penalty';
    row.querySelector('[data-product-codes]').textContent=[data.item_code,data.nupco_code].filter(Boolean).join(' · ');
    const cancelled=row.querySelector('[data-line-cancelled]'); if(cancelled)cancelled.checked=Boolean(data.line_cancelled);
    showLineState(row);
    if (!salesRestricted) {
      const opening=row.querySelector('[data-line-opening]'); if(opening)opening.value=data.imported_remaining_qty ?? '';
      const pv=row.querySelector('[data-line-penalty-value]'); if(pv)pv.value=data.adjustment_value ?? '';
      const pd=row.querySelector('[data-line-penalty-description]'); if(pd)pd.value=data.adjustment_description ?? '';
      const reason=row.querySelector('[data-line-opening-reason]'); if(reason)reason.value='';
    }
    row._selectedItem = {id:data.item_id,nupco_code:data.nupco_code,item_code:data.item_code,item_name:data.product_name,item_type:data.item_type};
    const nupco=row.querySelector('[data-line-nupco]'); if(nupco)nupco.value=data.nupco_code||'';
    const product=row.querySelector('[data-line-product]'); if(product)product.value=data.product_name||'';
    const meta=row.querySelector('[data-line-item-meta]'); if(meta)meta.textContent=[data.item_code,data.item_type].filter(Boolean).join(' · ')||'Item Master linked';
    const schedule=row.querySelector('[data-line-schedule]'); if(schedule)schedule.value=data.schedule_date||'';
    const deliveryType=row.querySelector('[data-line-hospital]'); if(deliveryType)deliveryType.value=data.hospital||'';
    const deliveryLocation=row.querySelector('[data-line-delivery-location]'); if(deliveryLocation)deliveryLocation.value=data.delivery_location||'';
    const qty=row.querySelector('[data-line-quantity]'); if(qty)qty.value=String(data.quantity ?? '');
    if(!salesRestricted){
      const price=row.querySelector('[data-line-price]'); if(price)price.value=data.price_wo_vat??'';
      row.querySelector('[data-line-vat]').value=data.vat_rate==null?'':String(data.vat_rate);
      const pwv=row.querySelector('[data-line-price-vat]'); if(pwv)pwv.value=data.price_w_vat||decimalWithVat(data.price_wo_vat,data.vat_rate);
    }
  };

  const addExistingLine = (data) => {
    const id = ++rowSerial;
    const tr = document.createElement('tr');
    tr.dataset.opsMultiLine = String(id);
    tr.dataset.existing = '1';
    tr.dataset.editing = '0';
    tr.dataset.operationsEntryId = String(data.operations_entry_id);
    tr.dataset.lineNumber = String(data.line_number || '');
    tr.dataset.updatedAt = String(data.updated_at || '');
    tr._original = {...data};
    tr.innerHTML = `
      <td class="ops-entry-line-cell"><strong class="mono" data-line-number>${esc(data.line_number)}</strong><span class="ops-entry-row-badge" data-line-status>Existing</span><button class="btn btn-ghost btn-small" type="button" data-line-enable-edit>Edit</button></td>
      ${productCell(true,data)}<td><input aria-label="Schedule date" type="date" data-line-schedule readonly></td>${priceCells(id,true,data)}
      <td><input aria-label="Quantity" type="text" data-line-quantity inputmode="numeric" readonly></td>${openingCell(true,data)}${priceWithVatCell(true,data)}
      <td class="ops-po-cancel-cell"><label><input type="checkbox" data-line-cancelled aria-label="Line ${esc(data.line_number)} cancelled" ${salesRestricted && !cfg.canEditExisting ? 'disabled' : ''}> Line Cancelled</label></td>`;
    lineBody.append(tr);
    bindRow(tr); bindSpecial(tr);
    applyExistingValues(tr, data);
    tr.querySelector('[data-line-cancelled]').addEventListener('change',()=>{showLineState(tr);markDirty();});
    tr.querySelector('[data-line-enable-edit]').hidden = salesRestricted && !cfg.canEditExisting;
    tr.querySelector('[data-line-enable-edit]').addEventListener('click', () => { setExistingEditable(tr, tr.dataset.editing !== '1'); markDirty(); });
  };

  const clearRows = () => { closeItemOverlay(); lineBody.replaceChildren(); rowSerial = 0; nextNewLineNumber = 10; syncEmpty(); };

  const fillCommon = (common = {}) => {
    const mapping = {
      opsMultiPoDate:'po_date', opsMultiArea:'area', opsMultiPOType:'po_type_id', opsMultiHospital:'hospital', opsMultiDeliveryLocation:'delivery_location', opsMultiHospitalInternalPo:'hospital_internal_po', opsMultiTender:'tender',
      opsMultiMohCode:'moh_code', opsMultiHospitalCode:'hospital_code', opsMultiRemarks:'remarks', opsMultiSupervisorUser:'supervisor_user_id', opsMultiSalesmanUser:'salesman_user_id',
    };
    [['opsMultiSupervisorUser','supervisor_user_id','supervisor'],['opsMultiSalesmanUser','salesman_user_id','med_rep']].forEach(([id,key,label])=>{
      const el=document.getElementById(id), value=common[key];
      if(el&&value!=null&&!Array.from(el.options).some(o=>o.value===String(value))){
        const opt=new Option(common[label]||`Assigned account ${value}`,String(value));
        if(key==='salesman_user_id')opt.dataset.supervisorId=String(common.supervisor_user_id||'');
        el.add(opt);
      }
    });
    Object.entries(mapping).forEach(([id,key]) => { const el=document.getElementById(id); if(el)el.value=common[key] == null ? '' : String(common[key]); });
  };

  const loadPoResult = (data) => {
    clearRows();
    existingPo = Boolean(data.exists);
    loadedPo = data;
    closedInput.checked = Boolean(data.po_closed);
    closedInput.disabled = false;
    if(document.getElementById("opsApplySharedWrap"))document.getElementById("opsApplySharedWrap").hidden=!existingPo;
    if(document.getElementById("opsApplyShared"))document.getElementById("opsApplyShared").checked=false;
    document.getElementById('opsPoClosure').hidden = !existingPo;
    document.getElementById('opsPoUpdateRemarks').value = '';
    fillCommon(data.common || {});
    if (existingPo) {
      (data.lines || []).forEach(addExistingLine);
      const numeric = (data.lines || []).map((line) => Number(line.line_number)).filter(Number.isFinite);
      nextNewLineNumber = numeric.length ? (Math.floor(Math.max(...numeric) / 10) + 1) * 10 : 10;
      if (poState) { poState.textContent = `Existing PO Loaded · ${(data.lines || []).length} Line(s)`; poState.className = 'ops-entry-po-state is-ok'; }
    } else {
      if (poState) { poState.textContent = 'New PO Number accepted'; poState.className = 'ops-entry-po-state is-ok'; }
    }
    poAccepted = true;
    if(!existingPo && !rows().length) addLine();
    setStep(2,{focus:false});
    document.getElementById('opsPoCommonDetails').open = !existingPo;
    poInput.readOnly = true;
    addPoButton.hidden = true;
    changePoButton.hidden = false;
    if (orderContext) orderContext.hidden = false;
    syncEmpty();
    dirty = false; cleanOrder();
  };

  const validatePo = async () => {
    showError('');
    const po = poInput.value.trim();
    if (!po) { showError('PO Number is required.'); return false; }
    addPoButton.disabled = true;
    if (poState) { poState.textContent = 'Checking PostgreSQL…'; poState.className = 'ops-entry-po-state'; }
    try {
      const url = new URL(cfg.poCheckUrl, location.origin);
      url.searchParams.set('po_number', po);
      const data = await api(url);
      loadPoResult(data);
      return true;
    } catch (error) {
      poAccepted = false;
      showError(error.message);
      if (poState) { poState.textContent = ''; poState.className = 'ops-entry-po-state'; }
      return false;
    } finally { addPoButton.disabled = false; }
  };

  function wholeQuantity(raw, label) {
    const text = String(raw ?? '').trim();
    if (!/^[0-9]+$/.test(text) || BigInt(text) <= 0n || BigInt(text) > 9223372036854775807n) throw new Error(`${label}: enter a positive whole quantity.`);
    return text;
  }
  const collectNewLine = (row) => {
    const lineNo = row.dataset.lineNumber;
    const itemId = String(row.dataset.itemId || '');
    const kind=row.querySelector('[data-line-type]')?.value || 'NORMAL';
    if (!itemId && kind !== 'PENALTY') throw new Error(`Line ${lineNo}: select a Product using NUPCO Code or Product Name.`);
    const schedule = row.querySelector('[data-line-schedule]').value;
    if (!schedule && kind !== 'PENALTY') throw new Error(`Line ${lineNo}: Schedule Date is required.`);
    const quantityText = row.querySelector('[data-line-quantity]').value.trim();
    if (!/^\d+$/.test(quantityText) || Number(quantityText) < 0) throw new Error(`Line ${lineNo}: Quantity must be a whole number of zero or greater.`);
    if (BigInt(quantityText) > 9223372036854775807n) throw new Error(`Line ${lineNo}: Quantity exceeds the supported range.`);
    if (salesRestricted && BigInt(quantityText) === 0n) throw new Error(`Line ${lineNo}: Quantity must be positive.`);
    const lineNumber=(row.querySelector('[data-line-number]')?.value || lineNo || '').trim();
    if (!lineNumber || lineNumber.length > 80) throw new Error('Enter a PO Line Number of at most 80 characters.');
    const data = {line_number:lineNumber,item_id:itemId || null,schedule_date:schedule || null,quantity:quantityText};
    if (!salesRestricted) {
      const price = row.querySelector('[data-line-price]').value.trim();
      if ((!price && Number(quantityText) > 0) || (price && !/^-?\d+(?:\.\d{1,3})?$/.test(price))) throw new Error(`Line ${lineNo}: Price W/O VAT is required for positive quantities and may use up to 3 decimal places.`);
      const vat = row.querySelector('[data-line-vat]')?.value || '';
      if (!['0','15'].includes(vat)) throw new Error(`Line ${lineNo}: select VAT 15% or 0%.`);
      data.price_wo_vat = price || null; data.vat_rate = Number(vat);
    }
    collectSpecial(row,data);
    return data;
  };

  const collectExistingPricing = (price, vat, quantityText, original, lineNumber) => {
    const oldPrice=String(original.price_wo_vat??'');
    const oldVat=original.vat_rate==null?'':String(original.vat_rate);
    const changes={};
    if(price===oldPrice&&vat===oldVat)return changes;
    if((!price&&Number(quantityText)>0)||(price&&!/^-?\d+(?:\.\d{1,3})?$/.test(price)))throw new Error(`Line ${lineNumber}: Price W/O VAT is invalid.`);
    if(!['0','15'].includes(vat))throw new Error(`Line ${lineNumber}: select VAT 15% or 0% before changing pricing.`);
    if(price!==oldPrice)changes.price_wo_vat=price||null;
    if(vat!==oldVat)changes.vat_rate=Number(vat);
    return changes;
  };

  const collectExistingEdit = (row) => {
    const cancelled=Boolean(row.querySelector('[data-line-cancelled]')?.checked);
    if (row.dataset.editing !== '1' && cancelled===Boolean(row._original?.line_cancelled)) return null;
    if(salesRestricted && !cfg.canEditExisting) throw new Error('You may request new lines but cannot edit stored Sales Orders.');
    const original = row._original || {};
    const changes = {};
    if(cancelled!==Boolean(original.line_cancelled)) changes.line_cancelled=cancelled;
    const itemId = String(row.dataset.itemId || '');
    if (!itemId && original.line_type !== 'PENALTY') throw new Error(`Line ${row.dataset.lineNumber}: select a valid Product.`);
    if (itemId !== String(original.item_id || '')) changes.item_id = itemId;
    const schedule = row.querySelector('[data-line-schedule]').value;
    if (schedule !== String(original.schedule_date || '')) changes.schedule_date = schedule || null;
    for (const [key, selector] of [['hospital','[data-line-hospital]'],['delivery_location','[data-line-delivery-location]']]) {
      const raw = row.querySelector(selector).value;
      if (raw === String(original[key] ?? '')) continue;
      const value = raw.trim();
      if (value.length > 300) throw new Error(`Line ${row.dataset.lineNumber}: Delivery fields must be at most 300 characters.`);
      if (value !== String(original[key] || '')) changes[key] = value || null;
    }
    const quantityText = row.querySelector('[data-line-quantity]').value.trim();
    if (!/^\d+$/.test(quantityText) || Number(quantityText) < 0) throw new Error(`Line ${row.dataset.lineNumber}: Quantity must be a whole number of zero or greater.`);
    if (BigInt(quantityText) > 9223372036854775807n) throw new Error('Quantity exceeds the supported whole-number range.');
    if (BigInt(quantityText) !== BigInt(original.quantity || 0)) changes.quantity = quantityText;
    if (!salesRestricted) {
      const price = row.querySelector('[data-line-price]').value.trim();
      const vat = row.querySelector('[data-line-vat]')?.value || '';
      Object.assign(changes,collectExistingPricing(price,vat,quantityText,original,row.dataset.lineNumber));
    }
    row.querySelectorAll('[data-existing-extra]').forEach(el=>{const key=el.dataset.existingExtra; if(el.value.trim()!==String(original[key]||''))changes[key]=el.value.trim()||null;});
    if(row.dataset.editing==='1' && !salesRestricted && document.getElementById('opsApplyShared')?.checked){
      const common=loadedPo?.common||{};
      const poType=document.getElementById('opsMultiPOType').value;
      if(poType!==String(common.po_type_id||''))changes.po_type_id=poType||null;
      const supervisor=document.getElementById('opsMultiSupervisorUser').value;
      const salesman=document.getElementById('opsMultiSalesmanUser').value;
      if(supervisor!==String(common.supervisor_user_id||'')||salesman!==String(common.salesman_user_id||'')){
        changes.supervisor_user_id=supervisor||null;changes.salesman_user_id=salesman||null;
      }
    }
    collectSpecial(row,changes,original);
    if (!Object.keys(changes).length) return null;
    const reason = field('opsPoUpdateRemarks');
    return {operations_entry_id:String(row.dataset.operationsEntryId),updated_at:row.dataset.updatedAt,changes,reason};
  };

  const validateProductStep = () => {
    try {
      newRows().forEach(collectNewLine);
      existingRows().forEach(collectExistingEdit);
    } catch (error) { showError(error.message); return false; }
    showError('');
    return rows().length > 0;
  };

  addPoButton?.addEventListener('click', validatePo);
  poInput?.addEventListener('input', () => { if (!poAccepted && poState) { poState.textContent=''; poState.className='ops-entry-po-state'; } });
  poInput?.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !poAccepted) { event.preventDefault(); validatePo(); } });
  changePoButton?.addEventListener('click', async () => {
    if (orderChanged() && !(await window.erpConfirm({title:'Change PO?',message:'Changing the PO will clear unsaved Line changes.',confirmText:'Change PO',cancelText:'Keep Current PO'}))) return;
    poAccepted = false; existingPo = false; clearRows(); fillCommon({});
    setStep(1); poInput.readOnly = false; addPoButton.hidden = false; changePoButton.hidden = true; poInput.focus();
    if (orderContext) orderContext.hidden = true;
    if (poState) { poState.textContent=''; poState.className='ops-entry-po-state'; }
    showError(''); dirty = false; cleanOrder();
  });
  addLineButton?.addEventListener('click', addLine);
  document.querySelectorAll('#opsMultiOrderContext input,#opsMultiOrderContext select,#opsMultiAdditionalSection input,#opsMultiAdditionalSection textarea,#opsMultiAdditionalSection select').forEach((el) => el.addEventListener('input', markDirty));

  document.querySelector('[data-ops-section-next="2"]')?.addEventListener('click', async () => {
    const ok = poAccepted || await validatePo(); if (!ok) return;
    if (!existingPo && !rows().length) addLine();
    setStep(2);
  });
  document.querySelector('[data-ops-section-back="1"]')?.addEventListener('click', () => setStep(1));
  document.querySelector('[data-ops-section-next="3"]')?.addEventListener('click', () => { if (validateProductStep()) setStep(3); });
  document.querySelector('[data-ops-section-back="2"]')?.addEventListener('click', () => setStep(2));

  const supervisorSelect=document.getElementById('opsMultiSupervisorUser');
  const salesmanSelect=document.getElementById('opsMultiSalesmanUser');
  const syncSalesHierarchy=()=>{ const selected=salesmanSelect?.selectedOptions?.[0]; const supervisorId=selected?.dataset?.supervisorId||''; if(supervisorId&&supervisorSelect)supervisorSelect.value=supervisorId; };
  salesmanSelect?.addEventListener('change',()=>{syncSalesHierarchy();markDirty();});
  supervisorSelect?.addEventListener('change',()=>{const selected=salesmanSelect?.selectedOptions?.[0];if(selected?.value&&selected.dataset.supervisorId&&selected.dataset.supervisorId!==supervisorSelect.value)salesmanSelect.value='';markDirty();});

  const save = async () => {
    showError('');
    if (!poAccepted) return showError('Load or validate the PO Number first.');
    let existing_lines, new_lines;
    try {
      existing_lines = existingRows().map(collectExistingEdit).filter(Boolean);
      new_lines = newRows().map(collectNewLine);
    } catch (error) { return showError(error.message); }
    if (existingPo && !existing_lines.length && !new_lines.length && !closureChanged()) return showError('No Sales Orders changes were detected. Enable Edit on a stored Line or add a new Line.');
    if (!existingPo && !new_lines.length) return showError('Add at least one Product line before saving.');
    const payload = {
      po_number:poInput.value.trim(), po_date:field('opsMultiPoDate')||null, area:field('opsMultiArea')||null, po_type_id:field('opsMultiPOType')||null,
      hospital:field('opsMultiHospital')||null, delivery_location:field('opsMultiDeliveryLocation')||null, hospital_internal_po:field('opsMultiHospitalInternalPo')||null,
      tender:field('opsMultiTender')||null, moh_code:field('opsMultiMohCode')||null, hospital_code:field('opsMultiHospitalCode')||null,
      supervisor_user_id:field('opsMultiSupervisorUser')||null, salesman_user_id:field('opsMultiSalesmanUser')||null,
      remarks:document.getElementById('opsMultiRemarks')?.value?.trim()||null,
      existing_lines, new_lines, submission_token:submissionToken,
    };
    if(closureChanged()) Object.assign(payload,{po_closed:closedInput.checked,closed_version:loadedPo.closed_version,
      closure_reason:field('opsPoUpdateRemarks'),anchor_updated_at:loadedPo.lines?.[0]?.updated_at});
    if(salesRestricted){delete payload.salesman_user_id;delete payload.supervisor_user_id;}
    const snapshots=[...document.querySelectorAll('[data-ops-entry-step],#opsPoSaveBar')].map(
      section=>window.ApexWorkspaceSwitch?.captureSave?.(section));
    saving = true;
    saveButtons.forEach((button)=>{button.disabled=true;button.dataset.originalText=button.textContent;button.textContent='Saving…';});
    try {
      const data=await api(cfg.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      snapshots.forEach(acknowledge=>acknowledge?.());
      dirty=orderChanged();
      if (dirty) { saving=false;syncSave();showError('Saved. You have additional unsaved changes.');return; }
      window.ApexWorkspaceStorage.session.setItem('erpOpsOrderEntrySuccess',data.message||'Operations entry saved successfully.'); location.assign(data.redirect_url || cfg.backUrl);
    } catch(error){saving=false;showError(error.message);syncSave();saveButtons.forEach((button)=>{button.textContent=button.dataset.originalText||'Save Entry';});}
  };

  saveButtons.forEach((button)=>button.addEventListener('click',save));
  backLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(!orderChanged()||saving)return;event.preventDefault();if(await window.erpConfirm({title:'Unsaved Changes',message:'Leaving this page will discard unsaved Sales Orders changes.',confirmText:'Discard Changes',cancelText:'Stay',danger:true})){cleanOrder();location.assign(link.href);}}));
  document.addEventListener('mousedown',(event)=>{if(itemOverlay&&!itemOverlay.hidden&&!itemOverlay.contains(event.target)&&!overlayAnchor?.contains(event.target))closeItemOverlay();});
  document.addEventListener('keydown',(event)=>{if(event.key==='Escape')closeItemOverlay();});

  if (salesRestricted) saveButtons.forEach(button=>button.textContent='Submit for Approval');
  poAccepted=false; existingPo=false; setStep(1,{focus:false}); syncEmpty();
  if(cfg.initialPoId) validatePo();
})();
