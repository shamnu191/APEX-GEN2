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
  let rowSerial = 0;
  let dirty = false;
  let saving = false;
  let currentStep = 1;
  let itemOverlay = null;
  let overlayAnchor = null;
  let overlayRow = null;
  let nextNewLineNumber = 10;

  document.body.classList.add('operations-entry-page');

  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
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
    let data = {};
    if (type.includes('application/json')) { try { data = text ? JSON.parse(text) : {}; } catch (_) {} }
    if (!response.ok || data.ok === false) throw new Error(data.error || data.message || `Request failed (HTTP ${response.status}).`);
    return data;
  };
  const field = (id) => document.getElementById(id)?.value?.trim() || '';
  const rows = () => [...lineBody.querySelectorAll('[data-ops-multi-line]')];
  const existingRows = () => rows().filter((row) => row.dataset.existing === '1');
  const newRows = () => rows().filter((row) => row.dataset.existing !== '1');
  const syncSave = () => saveButtons.forEach((button) => { button.disabled = saving || !poAccepted || rows().length === 0; button.textContent=salesRestricted && (!cfg.canEditExisting || newRows().length) ? 'Submit for Approval' : 'Save Entry'; });
  const syncEmpty = () => { if (emptyState) emptyState.hidden = rows().length > 0; syncSave(); };

  const setStep = (step, {focus = true} = {}) => {
    currentStep = Math.max(1, Math.min(3, Number(step) || 1));
    closeItemOverlay();
    const target = currentStep === 1 ? step1 : currentStep === 2 ? productSection : additionalSection;
    [step1, productSection, additionalSection].forEach((section) => { if (section) section.hidden = section !== target; });
    if (focus && target) target.scrollIntoView({block:'start', behavior:'smooth'});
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
    itemOverlay.className = 'lookup-results ops-entry-item-overlay';
    itemOverlay.hidden = true;
    document.body.append(itemOverlay);
    itemOverlay.addEventListener('mousedown', (event) => event.stopPropagation());
    return itemOverlay;
  };
  const closeItemOverlay = () => {
    if (!itemOverlay) return;
    itemOverlay.hidden = true;
    itemOverlay.replaceChildren();
    overlayAnchor = null;
    overlayRow = null;
  };
  const positionItemOverlay = () => {
    if (!itemOverlay || itemOverlay.hidden || !overlayAnchor?.isConnected) return;
    const rect = overlayAnchor.getBoundingClientRect();
    const preferred = Math.max(360, Math.min(480, rect.width * 2.2));
    const width = Math.min(preferred, window.innerWidth - 24);
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - width - 12));
    const spaceBelow = window.innerHeight - rect.bottom;
    const estimatedHeight = Math.min(320, itemOverlay.scrollHeight || 260);
    const top = spaceBelow >= 230 ? rect.bottom + 6 : Math.max(12, rect.top - estimatedHeight - 6);
    Object.assign(itemOverlay.style, {left:`${left}px`, top:`${top}px`, width:`${width}px`});
  };
  const renderItemOverlay = (row, input, results, error = '') => {
    const overlay = ensureOverlay();
    overlay.replaceChildren();
    overlayAnchor = input;
    overlayRow = row;
    if (error) overlay.innerHTML = `<div class="lookup-empty">${esc(error)}</div>`;
    else if (!results.length) overlay.innerHTML = '<div class="lookup-empty">No active Item Master match.</div>';
    else results.forEach((item) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'lookup-option ops-item-option ops-entry-overlay-option';
      button.innerHTML = `<div><strong>${esc(item.nupco_code || '—')}</strong><b>${esc(item.item_name || '—')}</b></div><span>${esc(item.item_code || '')}${item.item_type ? ` · ${esc(item.item_type)}` : ''}</span>`;
      button.addEventListener('click', () => selectItem(row, item));
      overlay.append(button);
    });
    overlay.hidden = false;
    positionItemOverlay();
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
    row._selectedItem = item;
    row.dataset.itemId = String(item.id);
    row.querySelector('[data-line-nupco]').value = item.nupco_code || '';
    row.querySelector('[data-line-product]').value = item.item_name || '';
    row.querySelector('[data-line-item-meta]').textContent = [item.item_code, item.item_type].filter(Boolean).join(' · ') || 'Item Master linked';
    closeItemOverlay();
    markDirty();
    showError('');
  };
  const runItemSearch = async (row, mode) => {
    if (row.dataset.existing === '1' && row.dataset.editing !== '1') return;
    const input = row.querySelector(mode === 'nupco' ? '[data-line-nupco]' : '[data-line-product]');
    const q = (input?.value || '').trim();
    if (!q) return showError(`Line ${row.dataset.lineNumber}: enter ${mode === 'nupco' ? 'NUPCO Code' : 'Product Name'} and press Enter or Search.`);
    try {
      const url = new URL(cfg.itemLookupUrl, location.origin);
      url.searchParams.set('q', q);
      url.searchParams.set('mode', mode);
      const data = await api(url);
      renderItemOverlay(row, input, data.results || []);
    } catch (error) { renderItemOverlay(row, input, [], error.message); }
  };

  const updatePrice = (row) => {
    if (salesRestricted) return;
    const price = row.querySelector('[data-line-price]')?.value || '';
    const vat = row.querySelector('[data-line-vat]:checked')?.value || '';
    const output = row.querySelector('[data-line-price-vat]');
    if (output) output.value = decimalWithVat(price, vat);
  };

  const bindRow = (row) => {
    ['nupco','name'].forEach((mode) => {
      const input = row.querySelector(mode === 'nupco' ? '[data-line-nupco]' : '[data-line-product]');
      if (!input) return;
      input.addEventListener('input', () => { clearItemSelection(row, mode); if (overlayRow === row) closeItemOverlay(); markDirty(); });
      input.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); runItemSearch(row, mode); } });
      row.querySelector(`[data-item-search-button="${mode}"]`)?.addEventListener('click', () => runItemSearch(row, mode));
    });
    row.querySelectorAll('input,textarea,select').forEach((input) => {
      if (!input.matches('[data-line-nupco],[data-line-product]')) input.addEventListener('input', markDirty);
    });
    row.querySelector('[data-line-price]')?.addEventListener('input', () => updatePrice(row));
    row.querySelectorAll('[data-line-vat]').forEach((radio) => radio.addEventListener('change', () => { updatePrice(row); markDirty(); }));
  };

  const priceCells = (id, existing, data = {}) => salesRestricted ? '' : `
      <td><input type="number" data-line-price step="0.001" inputmode="decimal" placeholder="0.000" value="${esc(data.price_wo_vat || '')}" ${existing ? 'readonly' : ''}></td>
      <td><div class="ops-entry-vat-stack"><label><input type="radio" name="ops-multi-vat-${id}" value="15" data-line-vat ${Number(data.vat_rate ?? 15) === 15 ? 'checked' : ''} ${existing ? 'disabled' : ''}> 15%</label><label><input type="radio" name="ops-multi-vat-${id}" value="0" data-line-vat ${Number(data.vat_rate) === 0 ? 'checked' : ''} ${existing ? 'disabled' : ''}> 0%</label></div></td>`;
  const priceWithVatCell = (existing, data = {}) => salesRestricted ? '' : `<td><input type="text" data-line-price-vat readonly class="readonly-faded" value="${esc(data.price_w_vat || '')}" placeholder="Calculated"></td>`;

  const specialCells = (existing, data={}) => salesRestricted ? '' : `
      <td><select data-line-type ${existing ? 'disabled' : ''}><option value="NORMAL" ${data.line_type !== 'PENALTY' ? 'selected' : ''}>NORMAL</option><option value="PENALTY" ${data.line_type === 'PENALTY' ? 'selected' : ''}>PENALTY · zero quantity / VAT</option></select>
      <div data-penalty-fields ${data.line_type === 'PENALTY' ? '' : 'hidden'}><input data-line-penalty-value type="text" inputmode="decimal" placeholder="Negative value, e.g. -500" value="${esc(data.adjustment_value ?? '')}" ${existing ? 'readonly' : ''}>
      <input data-line-penalty-description maxlength="500" placeholder="Penalty description *" value="${esc(data.adjustment_description ?? '')}" ${existing ? 'readonly' : ''}>
      ${existing ? '' : '<button type="button" class="btn btn-ghost btn-small" data-penalty-po-level>PO-level: no item</button>'}</div></td>
      <td><input data-line-opening type="text" inputmode="numeric" placeholder="Optional opening Remaining" value="${esc(data.imported_remaining_qty ?? '')}" ${existing ? 'readonly' : ''}>
      <small>Blank: no opening. Zero and negative values are valid.</small><textarea data-line-opening-reason maxlength="1000" rows="2" placeholder="Opening reason (required when changed)" ${existing ? 'readonly' : ''}></textarea>
      <label><input type="checkbox" data-line-opening-ack ${existing ? 'disabled' : ''}>Reviewed existing bookings / holds (Admin correction)</label></td>`;
  const bindSpecial = (row) => {
    if (salesRestricted) return;
    row.querySelector('[data-line-type]').addEventListener('change', () => {
      const penalty = row.querySelector('[data-line-type]').value === 'PENALTY';
      row.querySelector('[data-penalty-fields]').hidden = !penalty;
      if (penalty) {
        row.querySelector('[data-line-quantity]').value='0';
        row.querySelector('[data-line-opening]').value='0';
        row.querySelector('[data-line-price]').value='0';
        row.querySelectorAll('[data-line-vat]').forEach(x=>x.checked=x.value==='0');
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
      data.opening_reason=row.querySelector('[data-line-opening-reason]').value.trim();
      if (data.opening_reason.length<5) throw new Error('Provide an opening audit reason of at least five characters.');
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
      <td class="remote-field"><div class="ops-entry-item-search"><input type="search" data-line-nupco autocomplete="off" placeholder="NUPCO"><button class="btn btn-ghost btn-small" type="button" data-item-search-button="nupco">Search</button></div></td>
      <td class="remote-field"><div class="ops-entry-item-search"><input type="search" data-line-product autocomplete="off" placeholder="Product"><button class="btn btn-ghost btn-small" type="button" data-item-search-button="name">Search</button></div><small class="ops-entry-cell-meta" data-line-item-meta>Select one Item Master product.</small></td>
      <td><input type="date" data-line-schedule></td>${priceCells(id, false)}
      <td><input type="number" data-line-quantity min="0" step="1" inputmode="numeric"></td>${specialCells(false)}${priceWithVatCell(false)}`;
    lineBody.append(tr);
    bindRow(tr); bindSpecial(tr);
    tr.querySelector('[data-line-remove]').addEventListener('click', () => { if (overlayRow === tr) closeItemOverlay(); tr.remove(); syncEmpty(); markDirty(); });
    syncEmpty();
    markDirty();
    tr.querySelector('[data-line-nupco]')?.focus();
  };

  const setExistingEditable = (row, enabled) => {
    row.dataset.editing = enabled ? '1' : '0';
    row.querySelectorAll('[data-line-nupco],[data-line-product],[data-line-schedule],[data-line-quantity],[data-line-price]').forEach((el) => { el.readOnly = !enabled; });
    row.querySelectorAll('[data-item-search-button]').forEach((el) => { el.disabled = !enabled; });
    row.querySelectorAll('[data-line-vat]').forEach((el) => { el.disabled = !enabled; });
    row.querySelectorAll('[data-line-penalty-value],[data-line-penalty-description],[data-line-opening-reason]').forEach(el=>el.readOnly=!enabled);
    const opening=row.querySelector('[data-line-opening]'); if(opening)opening.readOnly=!enabled || (row._original?.opening_version!=null && !cfg.canCorrectOpening);
    const ack=row.querySelector('[data-line-opening-ack]'); if(ack)ack.disabled=!enabled || !cfg.canCorrectOpening;
    const reason = row.querySelector('[data-line-edit-reason-wrap]');
    if (reason) reason.hidden = !enabled;
    const button = row.querySelector('[data-line-enable-edit]');
    if (button) button.textContent = enabled ? 'Cancel Edit' : 'Edit';
    if (!enabled && row._original) applyExistingValues(row, row._original);
  };

  const applyExistingValues = (row, data) => {
    row.dataset.itemId = String(data.item_id || '');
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
    const qty=row.querySelector('[data-line-quantity]'); if(qty)qty.value=String(data.quantity ?? '');
    if(!salesRestricted){
      const price=row.querySelector('[data-line-price]'); if(price)price.value=data.price_wo_vat||'';
      row.querySelectorAll('[data-line-vat]').forEach((radio)=>{radio.checked=Number(radio.value)===Number(data.vat_rate ?? 15);});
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
      <td class="ops-entry-line-cell"><strong class="mono" data-line-number>${esc(data.line_number)}</strong><span class="ops-entry-row-badge">Existing</span><button class="btn btn-ghost btn-small" type="button" data-line-enable-edit>Edit</button><label class="ops-entry-edit-reason" data-line-edit-reason-wrap hidden><span>Edit Reason *</span><textarea rows="2" maxlength="1000" data-line-edit-reason></textarea></label></td>
      <td class="remote-field"><div class="ops-entry-item-search"><input type="search" data-line-nupco autocomplete="off" readonly><button class="btn btn-ghost btn-small" type="button" data-item-search-button="nupco" disabled>Search</button></div></td>
      <td class="remote-field"><div class="ops-entry-item-search"><input type="search" data-line-product autocomplete="off" readonly><button class="btn btn-ghost btn-small" type="button" data-item-search-button="name" disabled>Search</button></div><small class="ops-entry-cell-meta" data-line-item-meta></small><small class="ops-entry-cell-meta">Committed: Hold ${Number(data.on_hold||0).toLocaleString()} · Booked ${Number(data.booked||0).toLocaleString()} · Delivered ${Number(data.delivered||0).toLocaleString()}</small></td>
      <td><input type="date" data-line-schedule readonly></td>${priceCells(id, true, data)}
      <td><input type="number" data-line-quantity min="0" step="1" inputmode="numeric" readonly></td>${specialCells(true,data)}${priceWithVatCell(true, data)}`;
    lineBody.append(tr);
    bindRow(tr); bindSpecial(tr);
    applyExistingValues(tr, data);
    tr.querySelector('[data-line-enable-edit]').hidden = salesRestricted && !cfg.canEditExisting;
    tr.querySelector('[data-line-enable-edit]').addEventListener('click', () => { setExistingEditable(tr, tr.dataset.editing !== '1'); markDirty(); });
  };

  const clearRows = () => { closeItemOverlay(); lineBody.replaceChildren(); rowSerial = 0; nextNewLineNumber = 10; syncEmpty(); };

  const fillCommon = (common = {}) => {
    const mapping = {
      opsMultiPoDate:'po_date', opsMultiArea:'area', opsMultiPOType:'po_type_id', opsMultiHospital:'hospital', opsMultiHospitalInternalPo:'hospital_internal_po', opsMultiTender:'tender',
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
    poInput.readOnly = true;
    addPoButton.hidden = true;
    changePoButton.hidden = false;
    if (orderContext) orderContext.hidden = false;
    syncEmpty();
    dirty = false;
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
      const vat = row.querySelector('[data-line-vat]:checked')?.value || '';
      if (!['0','15'].includes(vat)) throw new Error(`Line ${lineNo}: select VAT 15% or 0%.`);
      data.price_wo_vat = price || null; data.vat_rate = Number(vat);
    }
    collectSpecial(row,data);
    return data;
  };

  const collectExistingEdit = (row) => {
    if (row.dataset.editing !== '1') return null;
    if(salesRestricted && !cfg.canEditExisting) throw new Error('You may request new lines but cannot edit stored Sales Orders.');
    const original = row._original || {};
    const changes = {};
    const itemId = String(row.dataset.itemId || '');
    if (!itemId && original.line_type !== 'PENALTY') throw new Error(`Line ${row.dataset.lineNumber}: select a valid Product.`);
    if (itemId !== String(original.item_id || '')) changes.item_id = itemId;
    const schedule = row.querySelector('[data-line-schedule]').value;
    if (schedule !== String(original.schedule_date || '')) changes.schedule_date = schedule || null;
    const quantityText = row.querySelector('[data-line-quantity]').value.trim();
    if (!/^\d+$/.test(quantityText) || Number(quantityText) < 0) throw new Error(`Line ${row.dataset.lineNumber}: Quantity must be a whole number of zero or greater.`);
    if (BigInt(quantityText) > 9223372036854775807n) throw new Error('Quantity exceeds the supported whole-number range.');
    if (BigInt(quantityText) !== BigInt(original.quantity || 0)) changes.quantity = quantityText;
    if (!salesRestricted) {
      const price = row.querySelector('[data-line-price]').value.trim();
      if ((!price && Number(quantityText) > 0) || (price && !/^-?\d+(?:\.\d{1,3})?$/.test(price))) throw new Error(`Line ${row.dataset.lineNumber}: Price W/O VAT is invalid.`);
      if (String(price) !== String(original.price_wo_vat || '')) changes.price_wo_vat = price || null;
      const vat = Number(row.querySelector('[data-line-vat]:checked')?.value || 15);
      if (vat !== Number(original.vat_rate ?? 15)) changes.vat_rate = vat;
    }
    collectSpecial(row,changes,original);
    if (!Object.keys(changes).length) return null;
    const reason = row.querySelector('[data-line-edit-reason]')?.value?.trim() || '';
    if (!reason) throw new Error(`Line ${row.dataset.lineNumber}: Edit Reason is required for stored Line changes.`);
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
    if (dirty && !(await window.erpConfirm({title:'Change PO?',message:'Changing the PO will clear unsaved Line changes.',confirmText:'Change PO',cancelText:'Keep Current PO'}))) return;
    poAccepted = false; existingPo = false; clearRows(); fillCommon({});
    setStep(1); poInput.readOnly = false; addPoButton.hidden = false; changePoButton.hidden = true; poInput.focus();
    if (orderContext) orderContext.hidden = true;
    if (poState) { poState.textContent=''; poState.className='ops-entry-po-state'; }
    showError(''); dirty = false;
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
    if (existingPo && !existing_lines.length && !new_lines.length) return showError('No Sales Orders changes were detected. Enable Edit on a stored Line or add a new Line.');
    if (!existingPo && !new_lines.length) return showError('Add at least one Product line before saving.');
    const payload = {
      po_number:poInput.value.trim(), po_date:field('opsMultiPoDate')||null, area:field('opsMultiArea')||null, po_type_id:field('opsMultiPOType')||null,
      hospital:field('opsMultiHospital')||null, hospital_internal_po:field('opsMultiHospitalInternalPo')||null,
      tender:field('opsMultiTender')||null, moh_code:field('opsMultiMohCode')||null, hospital_code:field('opsMultiHospitalCode')||null,
      supervisor_user_id:field('opsMultiSupervisorUser')||null, salesman_user_id:field('opsMultiSalesmanUser')||null,
      remarks:document.getElementById('opsMultiRemarks')?.value?.trim()||null,
      existing_lines, new_lines, submission_token:submissionToken,
    };
    if(salesRestricted){delete payload.salesman_user_id;delete payload.supervisor_user_id;}
    saving = true;
    saveButtons.forEach((button)=>{button.disabled=true;button.dataset.originalText=button.textContent;button.textContent='Saving…';});
    try {
      const data=await api(cfg.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      dirty=false; sessionStorage.setItem('erpOpsOrderEntrySuccess',data.message||'Operations entry saved successfully.'); location.assign(data.redirect_url || cfg.backUrl);
    } catch(error){saving=false;showError(error.message);syncSave();saveButtons.forEach((button)=>{button.textContent=button.dataset.originalText||'Save Entry';});}
  };

  saveButtons.forEach((button)=>button.addEventListener('click',save));
  backLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(!dirty||saving)return;event.preventDefault();if(await window.erpConfirm({title:'Unsaved Changes',message:'Leaving this page will discard unsaved Sales Orders changes.',confirmText:'Discard & Continue',cancelText:'Stay Here',danger:true}))location.assign(link.href);}));
  // Internal ERP navigation uses the professional confirmation modal; no native beforeunload warning.
  document.addEventListener('mousedown',(event)=>{if(itemOverlay&&!itemOverlay.hidden&&!itemOverlay.contains(event.target)&&!overlayAnchor?.contains(event.target))closeItemOverlay();});
  document.addEventListener('keydown',(event)=>{if(event.key==='Escape')closeItemOverlay();});
  window.addEventListener('resize',positionItemOverlay); window.addEventListener('scroll',positionItemOverlay,true);

  if (salesRestricted) saveButtons.forEach(button=>button.textContent='Submit for Approval');
  poAccepted=false; existingPo=false; setStep(1,{focus:false}); syncEmpty();
})();
