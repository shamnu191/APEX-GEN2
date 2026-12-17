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

  let submissionToken = typeof crypto.randomUUID === 'function' ? crypto.randomUUID()
    : Array.from(crypto.getRandomValues(new Uint8Array(20)),n=>n.toString(16).padStart(2,'0')).join('');
  let poAccepted = false;
  let existingPo = false;
  let loadedPo = null;
  const closedInput = document.getElementById('opsPoClosed');
  const poTypeInput = document.getElementById('opsMultiPOType');
  const asnPoInput = document.getElementById('opsMarketplaceAsnPo');
  const multipleMode = () => poTypeInput.value === 'multiple';
  const headerTypeChanged = () => existingPo && !salesRestricted && !multipleMode() &&
    existingRows().some(row => isProductLine(row) && row._original?.item_id && poTypeInput.value !== String(row._original?.po_type_id || ''));
  const asnPoChanged = () => existingPo && !salesRestricted && asnPoInput.checked !== Boolean(loadedPo?.marketplace_asn_po ?? loadedPo?.common?.marketplace_asn_po);
  const headerCurrencyChanged = () => existingPo && !salesRestricted && field('opsMultiCurrency').toUpperCase()!==String(loadedPo?.common?.currency||'');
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
    if (!response.ok || data.ok === false) { const error=new Error(data.error || data.message || `Request failed (HTTP ${response.status}).`);error.field=data.field;error.status=response.status;error.data=data;throw error; }
    return data;
  };
  const field = (id) => document.getElementById(id)?.value?.trim() || '';
  const rows = () => [...lineBody.querySelectorAll('[data-ops-multi-line]')];
  const existingRows = () => rows().filter((row) => row.dataset.existing === '1');
  const newRows = () => rows().filter((row) => row.dataset.existing !== '1');
  // One master snapshot for the complete editor. IDs remain strings, including BIGINTs.
  const poTypeOptions = [...poTypeInput.options].filter(option => option.value && option.value !== 'multiple');
  const activePoTypes = new Map(poTypeOptions.map(option => [option.value, option.textContent.trim()]));
  const marketplacePoTypeIds = new Set((cfg.marketplacePoTypeIds || []).map(String));
  const poTypeChoices = '<option value="">Select PO Type</option>' + poTypeOptions.map(option => `<option value="${esc(option.value)}">${esc(option.textContent)}</option>`).join('');
  const classDefs = [
    {key:'area',label:'Area',header:'opsMultiArea',mode:'opsMultiAreaMode',max:180,list:'opsAreaChoices'},
    {key:'po_type_id',label:'PO Type',header:'opsMultiPOType',column:'po_type'},
    {key:'facility_name',label:'Facility Name',header:'opsMultiFacilityName',mode:'opsMultiFacilityNameMode',max:200,list:'opsFacilityNameChoices'},
    {key:'facility_type_id',label:'Facility Type',header:'opsMultiFacilityType',column:'facility_type',name:'facility_type'},
    {key:'delivery_mode',label:'Delivery Mode',header:'opsMultiDeliveryMode'},
  ].map(def => ({...def, column:def.column || def.key, control:document.getElementById(def.header), modeControl:document.getElementById(def.mode || def.header)}));
  for (const def of classDefs) if (!def.mode) {
    def.options = new Map([...def.control.options].filter(o=>o.value && o.value!=='multiple').map(o=>[o.value,o.textContent.trim()]));
    def.choices = '<option value="">— Not Assigned —</option>' + [...def.options].map(([value,label])=>`<option value="${esc(value)}">${esc(label)}</option>`).join('');
  }
  const classIsMultiple = def => def.modeControl.value === 'multiple';
  const commonClassValue = def => classIsMultiple(def) ? '' : def.control.value.trim();
  const classInput = (row,def) => row.querySelector(def.key==='po_type_id' ? '[data-line-po-type]' : `[data-line-class="${def.key}"]`);
  const canEditClass = (row,def) => row.dataset.existing !== '1' || (row.dataset.editing==='1' && cfg.canEditExisting && !(salesRestricted && ['area','po_type_id'].includes(def.key)));
  const classValue = (row,def) => classIsMultiple(def) ? classInput(row,def).value.trim() : commonClassValue(def);
  const headerClassPayload = () => Object.fromEntries(classDefs.filter(def=>def.key!=='po_type_id').map(def=>[def.key,commonClassValue(def)||null]));
  const applicableStored = row => row._original?.line_type !== 'PENALTY' && Boolean(row._original?.item_id);
  // A common-value change is a reviewed bulk edit, not an implicit rewrite when the PO opens.
  const sharedClassChanges = () => {
    if (!existingPo || !cfg.canEditExisting) return [];
    return classDefs.filter(def=>def.key!=='po_type_id' && !classIsMultiple(def) && !(salesRestricted && def.key==='area')).flatMap(def=>{
      const value=commonClassValue(def);
      const affected=existingRows().filter(row=>applicableStored(row) && value!==String(row._original?.[def.key]??''));
      return affected.length ? [{def,value,affected}] : [];
    });
  };
  const mergeSharedClassChanges = (edits,changes) => {
    const byId=new Map(edits.map(edit=>[edit.operations_entry_id,edit]));
    for(const {def,value,affected} of changes) for(const row of affected){
      const id=row.dataset.operationsEntryId;
      if(!byId.has(id))byId.set(id,{operations_entry_id:id,updated_at:row.dataset.updatedAt,changes:{},reason:field('opsPoUpdateRemarks')});
      byId.get(id).changes[def.key]=value||null;
    }
    return [...byId.values()];
  };
  const textChoices = {area:new Set(),facility_name:new Set()};
  const seedTextChoices = lines => {
    for(const def of classDefs.filter(def=>def.list)){
      for(const line of lines||[]) if(line[def.key])textChoices[def.key].add(String(line[def.key]));
      document.getElementById(def.list).replaceChildren(...[...textChoices[def.key]].sort((a,b)=>a.localeCompare(b)).map(v=>new Option(v,v)));
    }
  };
  let classificationOptionsRequest;
  const loadClassificationOptions = () => {
    if(classificationOptionsRequest || !cfg.classificationOptionsUrl)return;
    const url=new URL(cfg.classificationOptionsUrl,location.origin);url.searchParams.set('editor_classifications','1');
    classificationOptionsRequest=api(url).then(data=>{
      for(const key of Object.keys(textChoices))for(const value of data.options?.[key]||[])textChoices[key].add(String(value));
      seedTextChoices(loadedPo?.lines||[]);
    }).catch(()=>{classificationOptionsRequest=null;});
  };
  // Populate shared suggestions only on demand; no individual dropdown request.
  document.addEventListener('focusin',event=>{if(event.target.matches?.('input[list="opsAreaChoices"],input[list="opsFacilityNameChoices"]'))loadClassificationOptions();});

  const normalizedType = value => String(value || '').trim().toLowerCase().replace(/[^a-z0-9]+/g, '');
  const isMarketplaceType = value => marketplacePoTypeIds.has(String(value)) ||
    (String(value || '') !== '' && String(value) === String(loadedPo?.common?.po_type_id || '') && Boolean(loadedPo?.has_marketplace_lines)) ||
    normalizedType(activePoTypes.get(String(value)) || poTypeInput.querySelector(`option[value="${CSS.escape(String(value || ''))}"]`)?.textContent?.replace(/\s*\(Historical\)$/, '')) === 'marketplace';
  const isProductLine = row => (row.querySelector('[data-line-type]')?.value || row._original?.line_type || 'NORMAL') !== 'PENALTY';
  const linePoType = row => row.querySelector('[data-line-po-type]')?.value || '';
  const isMarketplaceRow = row => isProductLine(row) && (isMarketplaceType(linePoType(row)) ||
    (linePoType(row) === String(row._original?.po_type_id || '') && row._original?.po_type_is_marketplace === true) ||
    normalizedType(row.querySelector('[data-line-po-type]')?.selectedOptions[0]?.textContent?.replace(/\s*\(Inactive\)$/, '')) === 'marketplace');
  const effectiveLinePoType = row => multipleMode() ? linePoType(row) : poTypeInput.value;
  const poTypeCell = (identity, existing, data = {}) => {
    const value = String(data.po_type_id || ''), name = data.po_type || activePoTypes.get(value) || '';
    const historical = value && !activePoTypes.has(value);
    const savedOption = `<option value="${esc(value)}" selected${historical ? ' disabled data-historical="1"' : ''}>${esc(value ? `${name || 'Historical PO Type'}${historical ? ' (Inactive)' : ''}` : 'Select PO Type')}</option>`;
    return `<td class="ops-po-line-type" data-layout-column="po_type" data-class-column="po_type_id" data-po-type-column ${multipleMode() ? '' : 'hidden'}><select id="opsLinePoType-${esc(identity)}" data-line-po-type data-po-options-ready="${existing ? '0' : '1'}" data-po-type-name="${esc(name)}" aria-label="PO Type for PO Line ${esc(data.line_number || identity)}" aria-describedby="opsLinePoTypeError-${esc(identity)}" ${existing ? 'disabled' : ''}>${existing ? savedOption : poTypeChoices}</select><small id="opsLinePoTypeError-${esc(identity)}" class="ops-field-error" data-line-po-type-error hidden></small></td>`;
  };
  const setLinePoType = (row, value, name = '') => {
    const select = row.querySelector('[data-line-po-type]');
    if (!select) return;
    const id = String(value || '');
    const typeName = name || activePoTypes.get(id) || '';
    if (select.dataset.poTypeName !== typeName) select.dataset.poTypeName = typeName;
    // A locked stored line needs its saved label only. Hydrate the cached active
    // choices once when Edit / More Details makes this particular row editable.
    if (select.dataset.poOptionsReady !== '1') {
      const historical = id && !activePoTypes.has(id);
      const label = id ? `${typeName || 'Historical PO Type'}${historical ? ' (Inactive)' : ''}` : 'Select PO Type';
      const saved = select.options[0];
      if (select.options.length !== 1 || saved.value !== id || saved.textContent !== label || saved.disabled !== Boolean(historical)) {
        const option = new Option(label, id, true, true); option.disabled = Boolean(historical);
        if (historical) option.dataset.historical = '1'; select.replaceChildren(option);
      }
    } else {
      select.querySelectorAll('[data-historical]').forEach(option => option.remove());
      if (id && !activePoTypes.has(id)) {
        const option = new Option(`${typeName || 'Historical PO Type'} (Inactive)`, id);
        option.disabled = true; option.dataset.historical = '1'; select.add(option);
      }
    }
    if (select.value !== id) select.value = id;
    const label = `PO Type for PO Line ${row.dataset.lineNumber}`;
    if (select.getAttribute('aria-label') !== label) select.setAttribute('aria-label', label);
    select.removeAttribute('aria-invalid');
    const error = row.querySelector('[data-line-po-type-error]'); if (!error.hidden) error.hidden = true;
  };
  const ensureLinePoTypeChoices = row => {
    const select = row.querySelector('[data-line-po-type]');
    if (!select || select.dataset.poOptionsReady === '1') return;
    const value = select.value, name = select.dataset.poTypeName;
    select.innerHTML = poTypeChoices; select.dataset.poOptionsReady = '1';
    setLinePoType(row, value, name);
  };
  const syncClassificationControls = () => {
    const currentRows = rows();
    let columnsChanged=false;
    for(const def of classDefs){
      const multiple=classIsMultiple(def);
      // Hide the text value itself when Multiple is selected; the mode remains accessible.
      if(def.mode && def.control.hidden!==multiple)def.control.hidden=multiple;
      const selector=`[data-class-column="${def.key}"]`;
      document.querySelectorAll(selector).forEach(element=>{if(element.hidden!==!multiple){element.hidden=!multiple;columnsChanged=true;}});
      for(const row of currentRows){
        const input=classInput(row,def);if(!input)continue;
        if(row.dataset.existing!=='1' && !multiple){
          if(def.key==='po_type_id')setLinePoType(row,commonClassValue(def),def.control.selectedOptions[0]?.textContent);
          else setLineClassValue(row,def,commonClassValue(def));
        }
        const enabled=multiple && (def.key!=='po_type_id' || isProductLine(row)) && canEditClass(row,def);
        if(enabled && def.key==='po_type_id')ensureLinePoTypeChoices(row);
        if(enabled && def.key!=='po_type_id' && !def.mode)ensureLineClassChoices(row,def);
        if(input.tagName==='SELECT')input.disabled=!enabled;
        else input.readOnly=!enabled;
        if(def.mode && input.title!==input.value)input.title=input.value;
      }
    }
    const table=lineBody.closest('table') || productSection.querySelector('table');
    const extras=classDefs.filter(classIsMultiple).reduce((sum,def)=>sum+({area:86,po_type_id:112,facility_name:140,facility_type_id:104,delivery_mode:102}[def.key]),0);
    const minimum=`${(salesRestricted?555:790)+extras}px`;
    if(table.style.getPropertyValue('--ops-editor-min-width')!==minimum){table.style.setProperty('--ops-editor-min-width',minimum);columnsChanged=true;}
    if(columnsChanged)document.dispatchEvent(new CustomEvent('apex:po-editor-columns-updated'));
    // Sales Accounts may stage new lines; existing PO Type edits are still Staff-only.
    poTypeInput.disabled = existingPo && (salesRestricted || !cfg.canEditExisting);
    const marketplace = multipleMode() ? currentRows.some(isMarketplaceRow) : isMarketplaceType(poTypeInput.value);
    document.getElementById('opsMarketplaceAsnWrap').hidden = !marketplace;
    document.getElementById('opsMarketplaceAsnHint').hidden = !marketplace;
    if (existingPo && salesRestricted) asnPoInput.checked=Boolean(loadedPo?.marketplace_asn_po ?? loadedPo?.common?.marketplace_asn_po);
    else if (!marketplace) asnPoInput.checked = false;
    asnPoInput.disabled = existingPo && (salesRestricted || !cfg.canEditExisting);
    document.getElementById('opsMarketplaceAsnHint').textContent = asnPoInput.checked ? 'Marketplace lines follow the ASN workflow.' : 'Marketplace lines follow the Marketplace workflow.';
    document.getElementById('opsPoTypeHint').textContent = multipleMode() ? 'Select the actual PO Type on each product line.' : existingPo ? 'Common type; changes to existing lines require review.' : 'New product lines use the selected PO Type.';
  };
  const validateLinePoType = (row, {existing = false} = {}) => {
    if (!isProductLine(row)) return '';
    const value = effectiveLinePoType(row);
    const unchangedHistorical = existing && value === String(row._original?.po_type_id || '');
    if ((multipleMode() && !value && !unchangedHistorical) || (value && !activePoTypes.has(value) && !unchangedHistorical)) {
      const message = `Line ${row.querySelector('[data-line-number]')?.value || row.dataset.lineNumber}: select an active PO Type.`;
      const select = row.querySelector('[data-line-po-type]');
      select.setAttribute('aria-invalid', 'true');
      const note = row.querySelector('[data-line-po-type-error]'); note.textContent = message; note.hidden = false;
      if (multipleMode()) select.focus({preventScroll:true});
      throw Object.assign(new Error(message), {field:'po_type_id'});
    }
    return value;
  };
  const syncSave = () => saveButtons.forEach((button) => { button.disabled = saving || !poAccepted || rows().length === 0; button.textContent=salesRestricted ? 'Submit for Approval' : 'Save Changes'; });
  const syncEmpty = () => { if (emptyState) emptyState.hidden = rows().length > 0; syncSave(); };

  const setStep = (step, {focus = true} = {}) => {
    currentStep = Math.max(1, Math.min(3, Number(step) || 1));
    closeItemOverlay();
    step1.hidden = false;
    productSection.hidden = !poAccepted;
    additionalSection.hidden = !poAccepted;
    document.getElementById('opsPoSaveBar').hidden=!poAccepted;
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
    row.querySelectorAll('input[data-line-class]').forEach(input=>input.addEventListener('input',()=>{input.title=input.value;}));
    row.querySelector('[data-line-price]')?.addEventListener('input', () => updatePrice(row));
    row.querySelectorAll('[data-line-vat]').forEach((radio) => radio.addEventListener('change', () => { updatePrice(row); markDirty(); }));
    row.querySelector('[data-line-po-type]')?.addEventListener('change', event => {
      event.target.removeAttribute('aria-invalid');
      row.querySelector('[data-line-po-type-error]').hidden = true;
      syncClassificationControls(); markDirty();
    });
  };

  const priceCells = (existing, data = {}) => salesRestricted ? '' : `
      <td data-layout-column="price_w_o_vat"><input aria-label="Unit Price Without VAT" type="number" data-line-price step="0.001" inputmode="decimal" placeholder="0.000" value="${esc(data.price_wo_vat ?? '')}" ${existing ? 'readonly' : ''}></td>
      <td data-layout-column="vat"><select aria-label="VAT %" data-line-vat ${existing ? 'disabled' : ''}><option value="" ${existing && data.vat_rate == null ? 'selected' : ''}>—</option><option value="15" ${(data.vat_rate == null ? !existing : Number(data.vat_rate) === 15) ? 'selected' : ''}>15%</option><option value="0" ${data.vat_rate != null && Number(data.vat_rate) === 0 ? 'selected' : ''}>0%</option></select></td>
      <td data-layout-column="price_w_vat"><input aria-label="Unit Price With VAT (calculated)" type="text" data-line-price-vat readonly class="readonly-faded" value="${esc(data.price_w_vat ?? '')}" placeholder="Calculated" tabindex="-1"></td>`;
  const openingCell = (existing, data={}) => salesRestricted ? '' : `<label class="form-field"><span>Historical Opening Remaining</span><input aria-label="Historical opening remaining" data-line-opening type="text" inputmode="numeric" placeholder="No opening" value="${esc(data.imported_remaining_qty ?? '')}" ${existing ? 'readonly' : ''}></label>`;
  const specialDetails = (existing, data={}) => salesRestricted ? '' : `
      <label class="form-field"><span>Line type</span><select data-line-type ${existing ? 'disabled' : ''}><option value="NORMAL" ${data.line_type !== 'PENALTY' ? 'selected' : ''}>Normal</option><option value="PENALTY" ${data.line_type === 'PENALTY' ? 'selected' : ''}>Penalty</option></select></label>
      <div data-penalty-fields ${data.line_type === 'PENALTY' ? '' : 'hidden'}><label class="form-field"><span>Penalty value</span><input data-line-penalty-value type="text" inputmode="decimal" placeholder="Negative value, e.g. -500" value="${esc(data.adjustment_value ?? '')}" ${existing ? 'readonly' : ''}></label>
      <label class="form-field"><span>Penalty description</span><input data-line-penalty-description maxlength="500" value="${esc(data.adjustment_description ?? '')}" ${existing ? 'readonly' : ''}></label>
      ${existing ? '' : '<button type="button" class="btn btn-ghost btn-small" data-penalty-po-level>PO-level: no item</button>'}</div>
      <label class="ops-po-opening-ack"><input type="checkbox" data-line-opening-ack ${existing ? 'disabled' : ''}> Reviewed existing bookings / holds for opening correction</label>
      <small class="ops-po-detail-note">Historical Opening is a saved opening balance. Blank leaves it unchanged; zero and negative values are valid. Penalties keep zero quantity and VAT.</small>`;
  const classCell = (def,existing,data,identity) => {
    if(def.key==='po_type_id')return poTypeCell(identity,existing,data);
    const value=String(data[def.key]??''), attrs=`data-line-class="${def.key}" id="opsLineClass-${def.column}-${esc(identity)}" aria-label="${esc(def.label)} for PO Line ${esc(data.line_number||identity)}"`;
    let control;
    if(def.mode)control=`<input type="text" ${attrs} maxlength="${def.max}" list="${def.list}" autocomplete="off" value="${esc(value)}" title="${esc(value)}" ${existing?'readonly':''}>`;
    else {
      const label=def.options.get(value)||data[def.name]||value||'— Not Assigned —';
      control=`<select ${attrs} data-class-ready="${existing?'0':'1'}" data-class-name="${esc(label)}" ${existing?'disabled':''}>${existing?`<option value="${esc(value)}" selected>${esc(label)}</option>`:def.choices}</select>`;
    }
    return `<td data-layout-column="${def.column}" data-class-column="${def.key}" ${classIsMultiple(def)?'':'hidden'}>${control}</td>`;
  };
  const setLineClassValue=(row,def,value,label='')=>{
    const input=classInput(row,def);if(!input)return;
    value=String(value??'');
    if(def.mode){if(input.value!==value)input.value=value;if(input.title!==value)input.title=value;return;}
    const name=def.options.get(value)||label||(value||'— Not Assigned —');
    if(input.dataset.classReady!=='1'){
      const option=input.options[0];
      if(input.options.length!==1 || option.value!==value || option.textContent!==name)input.replaceChildren(new Option(name,value));
    }else{
      // A preserved inactive historical value remains readable but is never a new option.
      const historical=[...input.querySelectorAll('[data-historical]')];
      historical.filter(o=>o.value!==value).forEach(o=>o.remove());
      if(value&&!def.options.has(value)&&![...input.options].some(o=>o.value===value)){
        const option=new Option(`${name} (Historical)`,value);option.disabled=true;option.dataset.historical='1';input.add(option);
      }
    }
    if(input.dataset.className!==name)input.dataset.className=name;if(input.value!==value)input.value=value;
  };
  const ensureLineClassChoices=(row,def)=>{
    const input=classInput(row,def);if(input.dataset.classReady==='1')return;
    const value=input.value,label=input.dataset.className;
    input.innerHTML=def.choices;input.dataset.classReady='1';setLineClassValue(row,def,value,label);
  };
  const applyClassifications=(row,data)=>{
    for(const def of classDefs)if(def.key!=='po_type_id')setLineClassValue(row,def,data[def.key],data[def.name]);
  };
  const classificationCells=(existing,data,identity)=>classDefs.map(def=>classCell(def,existing,data,identity)).join('');
  const productCell = (existing, data={}) => `<td class="remote-field ops-po-product" data-layout-column="product_nupco">
      <strong class="ops-po-product-name" data-product-display>${esc(data.product_name || 'Select a product')}</strong>
      <small class="ops-po-product-codes" data-product-codes>${esc([data.item_code,data.nupco_code].filter(Boolean).join(' · '))}</small>
      <div class="ops-po-lookup-fields" ${existing ? 'hidden' : ''}>
        <div class="ops-entry-item-search"><input type="search" data-line-product autocomplete="off" ${existing ? 'readonly' : ''}><button class="btn btn-ghost btn-small" type="button" data-item-search-button="name" ${existing ? 'disabled' : ''}>Search</button></div>
        <div class="ops-entry-item-search"><input type="search" data-line-nupco autocomplete="off" ${existing ? 'readonly' : ''}><button class="btn btn-ghost btn-small" type="button" data-item-search-button="nupco" ${existing ? 'disabled' : ''}>Find code</button></div>
        <small class="ops-entry-cell-meta" data-line-item-meta></small>
      </div>
      <div data-line-secondary hidden><div class="ops-po-detail-grid">
        ${openingCell(existing,data)}
        ${existing ? `<label class="form-field"><span>Delivery Type</span><input type="text" data-line-hospital maxlength="300" readonly></label><label class="form-field"><span>Delivery Location</span><input type="text" data-line-delivery-location maxlength="300" readonly></label>` : ''}
        ${existing ? ['remarks','tender','hospital_internal_po','moh_code','hospital_code'].map(key=>`<label class="form-field"><span>${esc(key.replaceAll('_',' '))}</span><input data-existing-extra="${key}" value="${esc(data[key]||'')}" readonly></label>`).join('') : ''}
        ${specialDetails(existing,data)}
        ${existing ? `<small class="ops-po-detail-note">Hold ${esc(data.on_hold||0)} · Booked ${esc(data.booked||0)} · Delivered ${esc(data.delivered||0)}</small>` : ''}
      </div></div></td>`;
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
      syncClassificationControls();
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
    tr.id = `opsEntryLine-new-${id}`;
    tr.innerHTML = `
      <td class="ops-entry-line-cell" data-layout-column="po_line"><input class="mono" data-line-number value="${number}" maxlength="80" aria-label="PO Line Number" required></td>
      ${productCell(false)}${classificationCells(false,{line_number:number},`new-${id}`)}<td data-layout-column="schedule_date"><input aria-label="Schedule date" type="date" data-line-schedule></td>
      <td data-layout-column="ordered_qty"><input aria-label="Ordered Quantity" type="text" data-line-quantity inputmode="numeric"></td>
      ${priceCells(false)}<td class="ops-po-cancel-cell" data-layout-column="line_status"><span class="ops-entry-row-badge is-new">New</span></td>
      <td class="ops-po-action-cell" data-layout-column="action"><button type="button" class="btn btn-secondary btn-small ops-po-more" data-line-more-details>More Details</button><button class="ops-entry-remove-link" type="button" data-line-remove>Remove</button></td>`;
    lineBody.append(tr);
    setLinePoType(tr, multipleMode() ? '' : poTypeInput.value, poTypeInput.selectedOptions[0]?.textContent);
    bindRow(tr); bindSpecial(tr);
    tr.querySelector('[data-line-more-details]').addEventListener('click', event => openLineModal(tr,event.currentTarget));
    tr.querySelector('[data-line-remove]').addEventListener('click', () => { if (overlayRow === tr) closeItemOverlay(); tr.remove(); syncEmpty(); syncClassificationControls(); markDirty(); });
    syncClassificationControls();
    syncEmpty();
    markDirty();
    tr.querySelector('[data-line-product]')?.focus();
  };

  const setExistingEditable = (row, enabled) => {
    if (!enabled && overlayRow === row) closeItemOverlay();
    row.dataset.editing = enabled ? '1' : '0';
    row.querySelector('.ops-po-lookup-fields').hidden = !enabled || salesRestricted;
    row.querySelectorAll('[data-existing-extra]').forEach(el=>{el.readOnly=!enabled;if(!enabled)el.value=row._original?.[el.dataset.existingExtra]||'';});
    row.querySelectorAll('[data-line-nupco],[data-line-product],[data-line-schedule],[data-line-quantity],[data-line-price],[data-line-hospital],[data-line-delivery-location],[data-line-facility-name]').forEach((el) => { el.readOnly = !enabled; });
    row.querySelectorAll('[data-item-search-button]').forEach((el) => { el.disabled = !enabled; });
    row.querySelectorAll('[data-line-vat]').forEach((el) => { el.disabled = !enabled; });
    for(const def of classDefs){const input=classInput(row,def);if(!input||def.key==='po_type_id')continue;const allowed=enabled&&classIsMultiple(def)&&canEditClass(row,def);if(input.tagName==='SELECT'){input.disabled=!allowed;if(allowed)ensureLineClassChoices(row,def);}else input.readOnly=!allowed;}
    row.querySelectorAll('[data-line-penalty-value],[data-line-penalty-description],[data-line-opening-reason]').forEach(el=>el.readOnly=!enabled);
    const opening=row.querySelector('[data-line-opening]'); if(opening)opening.readOnly=!enabled || (row._original?.opening_version!=null && !cfg.canCorrectOpening);
    const ack=row.querySelector('[data-line-opening-ack]'); if(ack)ack.disabled=!enabled || !cfg.canCorrectOpening;
    if(salesRestricted){row.querySelectorAll('[data-line-nupco],[data-line-product]').forEach(el=>el.readOnly=true);row.querySelectorAll('[data-item-search-button]').forEach(el=>el.disabled=true);}
    const reason = row.querySelector('[data-line-edit-reason-wrap]');
    if (reason) reason.hidden = !enabled;
    const button = row.querySelector('[data-line-enable-edit]');
    if (button) button.textContent = enabled ? 'Cancel Edit' : 'Edit';
    if (!enabled && row._original) applyExistingValues(row, row._original);
    const poType = row.querySelector('[data-line-po-type]');
    if (poType) {poType.disabled = !enabled || !multipleMode() || !isProductLine(row) || salesRestricted || !cfg.canEditExisting;if (!poType.disabled) ensureLinePoTypeChoices(row);}
  };

  const applyExistingValues = (row, data) => {
    applyClassifications(row,data);
    setLinePoType(row, data.po_type_id, data.po_type);
    row.dataset.itemId = String(data.item_id || '');
    row.querySelector('[data-product-display]').textContent=data.product_name||'PO-level penalty';
    row.querySelector('[data-product-codes]').textContent=[data.item_code,data.nupco_code].filter(Boolean).join(' · ');
    const cancelled=row.querySelector('[data-line-cancelled]'); if(cancelled)cancelled.checked=Boolean(data.line_cancelled);
    showLineState(row);
    row.querySelectorAll('[data-existing-extra]').forEach(el=>el.value=data[el.dataset.existingExtra] ?? '');
    const kind=row.querySelector('[data-line-type]');if(kind)kind.value=data.line_type||'NORMAL';
    const penalty=row.querySelector('[data-penalty-fields]');if(penalty)penalty.hidden=data.line_type!=='PENALTY';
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
    tr.id = `opsEntryLine-${data.operations_entry_id}`;
    tr._original = {...data};
    tr.innerHTML = `
      <td class="ops-entry-line-cell" data-layout-column="po_line"><strong class="mono" data-line-number>${esc(data.line_number)}</strong></td>
      ${productCell(true,data)}${classificationCells(true,data,String(data.operations_entry_id))}<td data-layout-column="schedule_date"><input aria-label="Schedule date" type="date" data-line-schedule readonly></td>
      <td data-layout-column="ordered_qty"><input aria-label="Ordered Quantity" type="text" data-line-quantity inputmode="numeric" readonly></td>
      ${priceCells(true,data)}<td class="ops-po-cancel-cell" data-layout-column="line_status"><span class="ops-entry-row-badge" data-line-status>Existing</span><label title="Cancel this PO Line"><input type="checkbox" data-line-cancelled aria-label="Line ${esc(data.line_number)} cancelled" ${salesRestricted && !cfg.canEditExisting ? 'disabled' : ''}> Cancelled</label></td>
      <td class="ops-po-action-cell" data-layout-column="action"><button class="btn btn-ghost btn-small" type="button" data-line-enable-edit>Edit</button><button type="button" class="btn btn-secondary btn-small ops-po-more" data-line-more-details>More Details</button></td>`;
    lineBody.append(tr);
    bindRow(tr); bindSpecial(tr);
    tr.querySelector('[data-line-more-details]').addEventListener('click', event => openLineModal(tr,event.currentTarget));
    applyExistingValues(tr, data);
    tr.querySelector('[data-line-cancelled]').addEventListener('change',()=>{showLineState(tr);markDirty();});
    tr.querySelector('[data-line-enable-edit]').hidden = salesRestricted && !cfg.canEditExisting;
    tr.querySelector('[data-line-enable-edit]').addEventListener('click', async () => {if(tr.dataset.editing==='1' && !(await window.erpConfirm({title:'Discard line edits?',message:'Discard unsaved quick edits on this line only?',confirmText:'Discard',cancelText:'Keep Editing'})))return;setExistingEditable(tr,tr.dataset.editing!=='1');syncClassificationControls();markDirty();});
  };

  const clearRows = () => { closeItemOverlay(); lineBody.replaceChildren(); rowSerial = 0; nextNewLineNumber = 10; syncEmpty(); };

  const applyHeaderClassValues=(lines,common={})=>{
    const applicable=(lines||[]).filter(line=>line.line_type!=='PENALTY'&&line.item_id);
    for(const def of classDefs){
      const values=[...new Set(applicable.map(line=>String(line[def.key]??'')))];
      const multiple=values.length>1, value=values.length===1?values[0]:String(common[def.key]??'');
      if(def.mode){def.modeControl.value=multiple?'multiple':'single';def.control.value=multiple?'':value;}
      else {
        if(!multiple && value && ![...def.control.options].some(o=>o.value===value)){
          const name=applicable.find(line=>String(line[def.key]??'')===value)?.[def.name||'po_type']||def.options.get(value)||value;
          const option=new Option(`${name} (Historical)`,value);option.disabled=true;option.dataset.historical='1';def.control.add(option);
        }
        def.control.value=multiple?'multiple':value;
      }
    }
  };
  const fillCommon = (common = {}) => {
    const mapping = {
      opsMultiCurrency:'currency', opsMultiHospitalInternalPo:'hospital_internal_po', opsMultiTender:'tender',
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
    for(const [id,key,label] of [['opsMultiPOType','po_type_id','po_type'],['opsMultiFacilityType','facility_type_id','facility_type'],['opsMultiDeliveryMode','delivery_mode','delivery_mode']]){const el=document.getElementById(id);el?.querySelectorAll('[data-historical]').forEach(o=>o.remove());const value=common[key];if(el&&value!=null&&!Array.from(el.options).some(o=>o.value===String(value))){const option=new Option(`${common[label]||common.type||value} (Historical)`,String(value));option.dataset.historical='1';option.disabled=true;el.add(option);}}
    Object.entries(mapping).forEach(([id,key]) => { const el=document.getElementById(id); if(el)el.value=common[key] == null ? '' : String(common[key]); });
    applyHeaderClassValues([],common);
  };

  const loadPoResult = async (data) => {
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
    applyHeaderClassValues(data.lines||[],data.common||{});
    seedTextChoices(data.lines||[]);
    asnPoInput.checked = Boolean(data.marketplace_asn_po ?? data.common?.marketplace_asn_po);
    if (existingPo) {
      // Initial stored-row setup only writes values and binds listeners; it
      // reads no connected geometry. Let the removal notification finish before
      // filling the same tbody, then attach the complete batch once. Without the
      // microtask, subtree observers still receive every detached-row mutation.
      const anchor = document.createComment('Sales PO line initialization');
      lineBody.replaceWith(anchor);
      try { await Promise.resolve(); (data.lines || []).forEach(addExistingLine); }
      finally { anchor.replaceWith(lineBody); }
      const numeric = (data.lines || []).map((line) => Number(line.line_number)).filter(Number.isFinite);
      nextNewLineNumber = numeric.length ? (Math.floor(Math.max(...numeric) / 10) + 1) * 10 : 10;
      if (poState) { poState.textContent = `Existing PO Loaded · ${(data.lines || []).length} Line(s)`; poState.className = 'ops-entry-po-state is-ok'; }
    } else {
      if (poState) { poState.textContent = 'New PO Number accepted'; poState.className = 'ops-entry-po-state is-ok'; }
    }
    poAccepted = true;
    if(!existingPo && !rows().length) addLine();
    syncClassificationControls();
    setStep(2,{focus:false});
    document.getElementById('opsPoCommonDetails').open = true;
    poInput.readOnly = true;
    addPoButton.hidden = true;
    changePoButton.hidden = false;
    if (orderContext) orderContext.hidden = false;
    syncEmpty();
    dirty = false; cleanOrder();
  };

  const validatePo = async () => {
    if(poAccepted || addPoButton.disabled)return false;
    showError('');
    const po = poInput.value.trim();
    if (!po) { showError('PO Number is required.'); return false; }
    addPoButton.disabled = true;poInput.readOnly=true;
    if (poState) { poState.textContent = 'Checking PostgreSQL…'; poState.className = 'ops-entry-po-state'; }
    try {
      const url = new URL(cfg.poCheckUrl, location.origin);
      url.searchParams.set('po_number', po);url.searchParams.set('compact','1');
      const data = await api(url);
      await loadPoResult(data);
      return true;
    } catch (error) {
      poAccepted = false;
      showError(error.message);
      if (poState) { poState.textContent = ''; poState.className = 'ops-entry-po-state'; }
      return false;
    } finally { addPoButton.disabled = false;poInput.readOnly=poAccepted; }
  };

  function wholeQuantity(raw, label='Quantity') {
    const text=String(raw ?? '').trim();
    if(!text)throw Object.assign(new Error(`${label} is required. Blank is not zero.`),{field:'quantity'});
    if(text.length>40 || !/^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.0{1,3})?$/.test(text))throw Object.assign(new Error(`${label}: enter a whole quantity, for example 1500 or 1,500. Fractional units are not supported.`),{field:'quantity'});
    const number=BigInt(text.replaceAll(',','').split('.')[0]);
    if(number>9223372036854775807n)throw Object.assign(new Error(`${label} exceeds the supported range.`),{field:'quantity'});
    return String(number);
  }
  const collectNewLine = (row) => {
    const lineNo = row.dataset.lineNumber;
    const itemId = String(row.dataset.itemId || '');
    const kind=row.querySelector('[data-line-type]')?.value || 'NORMAL';
    if (!itemId && kind !== 'PENALTY') throw new Error(`Line ${lineNo}: select a Product using NUPCO Code or Product Name.`);
    const schedule = row.querySelector('[data-line-schedule]').value;
    if (!schedule && kind !== 'PENALTY') throw new Error(`Line ${lineNo}: Schedule Date is required.`);
    const quantityText = wholeQuantity(row.querySelector('[data-line-quantity]').value, `Line ${lineNo} Quantity`);
    if (salesRestricted && BigInt(quantityText) === 0n) throw new Error(`Line ${lineNo}: Quantity must be positive.`);
    const lineNumber=(row.querySelector('[data-line-number]')?.value || lineNo || '').trim();
    if (!lineNumber || lineNumber.length > 80) throw new Error('Enter a PO Line Number of at most 80 characters.');
    const data = {line_number:lineNumber,item_id:itemId || null,schedule_date:schedule || null,quantity:quantityText};
    const selectedPoType = validateLinePoType(row);
    if (multipleMode()) data.po_type_id = selectedPoType || null;
    for(const def of classDefs.filter(def=>def.key!=='po_type_id')){
      const value=classValue(row,def);
      if(def.max && value.length>def.max)throw new Error(`Line ${lineNo}: ${def.label} must be at most ${def.max} characters.`);
      data[def.key]=value||null;
    }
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

  const collectExistingEdit = (row, options={}) => {
    const cancelled=Boolean(row.querySelector('[data-line-cancelled]')?.checked);
    if (row.dataset.editing !== '1' && cancelled===Boolean(row._original?.line_cancelled)) return null;
    if(salesRestricted && !cfg.canEditExisting) throw new Error('You may request new lines but cannot edit stored Sales Orders.');
    const original = row._original || {};
    const changes = {};
    if (!salesRestricted && multipleMode() && options.includeClassification !== false && isProductLine(row)) {
      const selectedPoType = validateLinePoType(row, {existing:true});
      if (selectedPoType !== String(original.po_type_id || '')) changes.po_type_id = selectedPoType || null;
    }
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
    for(const def of classDefs.filter(def=>def.key!=='po_type_id')){
      if(!classIsMultiple(def)||!canEditClass(row,def))continue;
      const value=classInput(row,def).value.trim();
      if(def.max&&value.length>def.max)throw new Error(`Line ${row.dataset.lineNumber}: ${def.label} must be at most ${def.max} characters.`);
      if(value!==String(original[def.key]??''))changes[def.key]=value||null;
    }
    const rawQty=row.querySelector('[data-line-quantity]').value;
    // A legacy NULL quantity left untouched is not a request to change it to zero.
    const quantityText=(rawQty==='' && (original.quantity==='' || original.quantity==null)) ? '' : wholeQuantity(rawQty, `Line ${row.dataset.lineNumber} Quantity`);
    if(quantityText!=='' && (original.quantity==='' || original.quantity==null || quantityText!==wholeQuantity(original.quantity)))changes.quantity=quantityText;
    if (!salesRestricted) {
      const price = row.querySelector('[data-line-price]').value.trim();
      const vat = row.querySelector('[data-line-vat]')?.value || '';
      Object.assign(changes,collectExistingPricing(price,vat,quantityText,original,row.dataset.lineNumber));
    }
    row.querySelectorAll('[data-existing-extra]').forEach(el=>{const key=el.dataset.existingExtra; if(el.value.trim()!==String(original[key]||''))changes[key]=el.value.trim()||null;});
    if(options.includeShared!==false && row.dataset.editing==='1' && !salesRestricted && document.getElementById('opsApplyShared')?.checked){
      const common=loadedPo?.common||{};
      const supervisor=document.getElementById('opsMultiSupervisorUser').value;
      const salesman=document.getElementById('opsMultiSalesmanUser').value;
      if(supervisor!==String(common.supervisor_user_id||'')||salesman!==String(common.salesman_user_id||'')){
        changes.supervisor_user_id=supervisor||null;changes.salesman_user_id=salesman||null;
      }
    }
    if(original.details_loaded !== false)collectSpecial(row,changes,original);
    if (!Object.keys(changes).length) return null;
    const reason = field('opsPoUpdateRemarks');
    if (Object.hasOwn(changes, 'po_type_id') && !reason) throw Object.assign(new Error(`Line ${row.dataset.lineNumber}: enter an update reason for the PO Type change.`), {field:'reason'});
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

  const workflowLabel = value => {
    if (Array.isArray(value)) return value.map(workflowLabel).join(' + ') || 'Unchanged';
    const labels = {asn:'ASN', rgr:'RGR', marketplace:'Marketplace', mp:'Marketplace', hospital:'Hospital', direct:'Direct', mixed:'Multiple workflows', review:'Review Required'};
    return labels[String(value || '').toLowerCase()] || String(value || 'Unchanged');
  };
  const classificationDialog = document.getElementById('opsClassificationConfirm');
  const showClassificationConfirmation = impact => new Promise(resolve => {
    const affected = impact.affected_lines || [];
    const eligible = impact.eligible_invoices || [];
    const retained = impact.retained_invoices || [];
    document.getElementById('opsClassificationConfirmSummary').textContent = `PO ${poInput.value}: review the affected lines and invoice workflows before saving.`;
    const invoiceList = (items, kind, title) => items.length ? `<details id="opsClassification-${kind}" class="ops-classification-list"><summary>${esc(title)}</summary><ul>${items.map(invoice => `<li id="opsClassificationInvoice-${kind}-${esc(invoice.id)}"><strong>${esc(invoice.invoice_number)}</strong><span>${esc(workflowLabel(invoice.previous_workflow))} → ${esc(workflowLabel(invoice.new_workflow))}</span>${invoice.reason ? `<small>${esc(invoice.reason)}</small>` : ''}</li>`).join('')}</ul></details>` : '';
    document.getElementById('opsClassificationImpact').innerHTML = `<dl class="ops-classification-summary"><div><dt>Previous Workflow</dt><dd>${esc(workflowLabel(impact.previous_workflow))}</dd></div><div><dt>Proposed Workflow</dt><dd>${esc(workflowLabel(impact.new_workflow))}</dd></div><div><dt>Existing Eligible Invoices</dt><dd>${esc(impact.eligible_count ?? eligible.length)}</dd></div><div><dt>Processed Invoices Retaining Workflow</dt><dd>${esc(impact.processed_count ?? retained.length)}</dd></div><div><dt>New Invoices</dt><dd>${esc(workflowLabel(impact.new_invoice_workflow))}</dd></div></dl>` +
      (affected.length ? `<details id="opsClassificationAffectedLines" class="ops-classification-list" open><summary>Affected PO Lines (${affected.length})</summary><div class="ops-classification-table-wrap"><table><thead><tr><th>PO Line</th><th>Previous PO Type</th><th>Proposed PO Type</th><th>Workflow</th></tr></thead><tbody>${affected.map(line => `<tr id="opsClassificationLine-${esc(line.id)}"><th scope="row">${esc(line.po_line)}</th><td>${esc(line.previous_po_type || 'Not Assigned')}</td><td>${esc(line.new_po_type || 'Not Assigned')}</td><td>${esc(workflowLabel(line.previous_workflow))} → ${esc(workflowLabel(line.new_workflow))}</td></tr>`).join('')}</tbody></table></div></details>` : '') +
      invoiceList(eligible, 'eligible', 'Invoices using the new workflow') + invoiceList(retained, 'retained', 'Processed invoices retaining their established workflow') +
      (retained.length ? '<p class="ops-classification-retained">Processed invoice references, approvals and payment history remain attached to their established workflow.</p>' : '');
    const cancelButtons = [...classificationDialog.querySelectorAll('[data-classification-cancel]')];
    const saveButton = document.getElementById('opsClassificationConfirmSave');
    const done = accepted => {
      classificationDialog.close();
      cancelButtons.forEach(button => button.removeEventListener('click', cancel));
      saveButton.removeEventListener('click', accept);
      classificationDialog.removeEventListener('cancel', escape);
      resolve(accepted);
    };
    const cancel = () => done(false), accept = () => done(true), escape = event => { event.preventDefault(); done(false); };
    cancelButtons.forEach(button => button.addEventListener('click', cancel));
    saveButton.addEventListener('click', accept); classificationDialog.addEventListener('cancel', escape);
    classificationDialog.showModal(); document.getElementById('opsClassificationConfirmCancel').focus();
  });
  const confirmClassificationPayload = async payload => {
    const result = await api(cfg.classificationPreviewUrl, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
    const impact = result.classification_impact || result.impact || result;
    const token = result.classification_confirmation_token || result.confirmation_token || impact.confirmation_token;
    const required = Boolean(impact.confirmation_required ?? result.confirmation_required);
    if (required && !(await showClassificationConfirmation(impact))) return false;
    if (required && !token) throw new Error('The workflow review expired. Save again to refresh the affected records before confirming.');
    if (token) payload.classification_confirmation_token = token;
    return true;
  };
  const acceptClassificationState = (data, {keepDraft = false} = {}) => {
    if (!loadedPo) return;
    const lines = (loadedPo.lines || []).filter(line => line.line_type !== 'PENALTY');
    const ids = [...new Set(lines.map(line => String(line.po_type_id || '')).filter(Boolean))];
    const mode = data.po_type_mode || (ids.length > 1 ? 'multiple' : 'single');
    const id = Object.hasOwn(data, 'po_type_id') ? String(data.po_type_id || '') : ids.length === 1 ? ids[0] : '';
    const name = activePoTypes.get(id) || lines.find(line => String(line.po_type_id || '') === id)?.po_type || '';
    loadedPo.common ||= {};
    loadedPo.po_type_mode = loadedPo.common.po_type_mode = mode;
    loadedPo.common.po_type_id = id || null; loadedPo.common.po_type = name;
    if (Object.hasOwn(data, 'marketplace_asn_po')) loadedPo.marketplace_asn_po = loadedPo.common.marketplace_asn_po = Boolean(data.marketplace_asn_po);
    if (data.order_updated_at) loadedPo.order_updated_at = data.order_updated_at;
    if (!keepDraft) {
      if (id && ![...poTypeInput.options].some(option => option.value === id)) {
        const option = new Option(`${name || 'Historical PO Type'} (Historical)`, id); option.disabled = true; option.dataset.historical = '1'; poTypeInput.add(option);
      }
      applyHeaderClassValues(loadedPo.lines||[],loadedPo.common||{});
      asnPoInput.checked = Boolean(loadedPo.marketplace_asn_po ?? loadedPo.common.marketplace_asn_po);
    }
    syncClassificationControls();
  };

  // One editable dialog, reused for the selected canonical line. No new page or inline expansion.
  const lineDialog=document.getElementById('opsLineEditor');
  const modalForm=document.getElementById('opsLineEditorForm');
  const modalFields=document.getElementById('opsLineEditorFields');
  const modalError=document.getElementById('opsLineEditorError');
  const modalSave=document.getElementById('opsLineEditorSave');
  const modalLoading=document.getElementById('opsLineEditorLoading');
  const modalReload=document.getElementById('opsLineEditorReload');
  let modalSession=null;
  const showSuccess=message=>{showError('');const box=document.getElementById('opsEditorSuccess');if(box){box.textContent=message;box.hidden=false;}window.erpPhase4?.toast?.(message);};
  const inputState=input=>({value:input.value,checked:input.checked});
  const restoreInput=(input,state)=>{input.value=state.value;if(input.type==='checkbox')input.checked=state.checked;};
  const acceptEditorRows=(data,onlyRow=null)=>{
    for(const fresh of data.editor_lines||[]){
      let row=existingRows().find(el=>el.dataset.operationsEntryId===String(fresh.operations_entry_id));
      if(onlyRow && row!==onlyRow)continue;
      if(!row){addExistingLine(fresh);row=existingRows().at(-1);}
      row._original={...fresh};row.dataset.updatedAt=String(fresh.updated_at||'');
      applyExistingValues(row,fresh);setExistingEditable(row,false);
      if(loadedPo){const index=(loadedPo.lines||[]).findIndex(line=>String(line.operations_entry_id)===String(fresh.operations_entry_id));if(index<0)(loadedPo.lines||=[]).push(fresh);else loadedPo.lines[index]=fresh;}
    }
  };
  const confirmInLineModal=(session,message,acceptText)=>new Promise(resolve=>{
    // Native dialog is the browser top layer; keep confirmations INSIDE it.
    if(session.confirmResolve){resolve(false);return;}
    const panel=document.createElement('div');panel.className='ops-inline-confirm';panel.setAttribute('role','alert');
    const text=document.createElement('p');text.textContent=message;panel.append(text);
    const keep=document.createElement('button');keep.type='button';keep.className='btn btn-ghost';keep.textContent='Keep Editing';
    const yes=document.createElement('button');yes.type='button';yes.className='btn btn-secondary';yes.textContent=acceptText;
    const done=value=>{panel.remove();session.confirmResolve=null;modalFields.inert=false;modalSave.disabled=false;resolve(value);};
    session.confirmResolve=done;keep.addEventListener('click',()=>done(false));yes.addEventListener('click',()=>done(true));
    panel.append(keep,yes);modalFields.inert=true;modalSave.disabled=true;modalError.after(panel);keep.focus();
  });
  const modalDirty=()=>modalSession?.pairs.some(({target,initial})=>JSON.stringify(inputState(target))!==JSON.stringify(initial));
  const closeLineModal=async(force=false)=>{
    if(!modalSession || modalSession.pending)return;
    if(modalSession.confirmResolve)return;
    if(!force && modalDirty() && !(await confirmInLineModal(modalSession,'Discard unsaved changes in this popup? Other PO line edits are kept.','Discard Changes')))return;
    const previous=modalSession;previous.controller?.abort();modalSession=null;
    lineDialog.close();modalFields.replaceChildren();previous.trigger?.focus({preventScroll:true});
  };
  const showModalError=error=>{
    const message=error?.message||String(error);
    modalError.textContent=message;modalError.hidden=false;
    modalFields.querySelectorAll('.ops-field-error').forEach(el=>el.remove());
    modalFields.querySelectorAll('[aria-invalid]').forEach(el=>el.removeAttribute('aria-invalid'));
    const key=error?.field || (/quantity|commitment|invoic|on.hold|booked/i.test(message)?'quantity':null);
    const input=key && modalFields.querySelector(`[data-po-modal-field="${key}"]`);
    if(input){input.setAttribute('aria-invalid','true');const note=document.createElement('small');note.className='ops-field-error';note.textContent=message;input.closest('label')?.append(note);input.focus({preventScroll:true});}
  };
  const bindModalInput=(source,target,session)=>{
    restoreInput(target,inputState(source));
    target.removeAttribute('id');target.removeAttribute('name');
    let key=source.dataset.existingExtra||source.dataset.lineClass;
    if(!key)for(const [attr,name] of [['data-line-po-type','po_type_id'],['data-line-quantity','quantity'],['data-line-schedule','schedule_date'],['data-line-price','price_wo_vat'],['data-line-vat','vat_rate'],['data-line-hospital','hospital'],['data-line-delivery-location','delivery_location']])if(source.hasAttribute(attr))key=name;
    if(key)target.dataset.poModalField=key;
    const existing=session.row.dataset.existing==='1';
    const isComputed=source.hasAttribute('data-line-price-vat');
    const restrictedOpening=existing && source.hasAttribute('data-line-opening') && session.row._original?.opening_version!=null && !cfg.canCorrectOpening;
    const fixedType=existing && source.hasAttribute('data-line-type');
    const lockedPoType=source.hasAttribute('data-line-po-type') && (!isProductLine(session.row) || (existing && salesRestricted));
    const readonly=isComputed||restrictedOpening||fixedType||lockedPoType||source.dataset.existingExtra==='type'||(existing&&!cfg.canEditExisting);
    target.readOnly=readonly;
    target.disabled=fixedType || lockedPoType || (source.hasAttribute('data-line-opening-ack')&&!cfg.canCorrectOpening) || (existing&&!cfg.canEditExisting);
    if (key === 'po_type_id') target.id = 'opsLineModalPoType';
    session.pairs.push({source,target,initial:inputState(target)});
  };
  const buildLineModal=session=>{
    const row=session.row,existing=row.dataset.existing==='1';modalFields.replaceChildren();session.pairs=[];
    for(const [selector,label,key] of [['[data-line-quantity]','Ordered Quantity','quantity'],['[data-line-schedule]','Schedule Date','schedule_date']]){
      const source=row.querySelector(selector),wrapper=document.createElement('label');wrapper.className='form-field';const title=document.createElement('span');title.textContent=label;wrapper.append(title);const clone=source.cloneNode(true);wrapper.append(clone);modalFields.append(wrapper);bindModalInput(source,clone,session);clone.dataset.poModalField=key;
    }
    // New penalty lines still need the existing zero price/VAT rule when applied from More Details.
    // Keep those values in a hidden staging group, never an alternative pricing editor.
    if(!existing && !salesRestricted){
      const hidden=document.createElement('div');hidden.hidden=true;
      for(const attr of ['price','vat','price-vat']){const source=row.querySelector(`[data-line-${attr}]`),target=source.cloneNode(true);hidden.append(target);bindModalInput(source,target,session);}
      modalFields.append(hidden);
    }
    const secondary=row.querySelector('.ops-po-detail-grid');
    if(secondary){const clone=secondary.cloneNode(true);const originalInputs=[...secondary.querySelectorAll('input,select,textarea')],newInputs=[...clone.querySelectorAll('input,select,textarea')];originalInputs.forEach((input,index)=>bindModalInput(input,newInputs[index],session));while(clone.firstChild)modalFields.append(clone.firstChild);}
    window.ApexFacilityPicker?.attach(modalFields);
    modalFields.querySelectorAll('[data-existing-extra="remarks"]').forEach(input=>{const textarea=document.createElement('textarea');for(const attr of input.attributes)textarea.setAttribute(attr.name,attr.value);textarea.value=input.value;textarea.readOnly=input.readOnly;textarea.rows=3;input.closest('label').classList.add('is-wide');input.replaceWith(textarea);session.pairs.find(pair=>pair.target===input).target=textarea;});
    // New-line penalty fields keep their existing explicit meaning.
    modalFields.querySelector('[data-line-type]')?.addEventListener('change',event=>{const penalty=event.target.value==='PENALTY';const fields=modalFields.querySelector('[data-penalty-fields]');if(fields)fields.hidden=!penalty;if(penalty)for(const attr of ['quantity','opening','price','vat','price-vat']){const input=modalFields.querySelector(`[data-line-${attr}]`);if(input)input.value='0';}});
    modalFields.querySelector('[data-penalty-po-level]')?.addEventListener('click',event=>{session.penaltyPoLevel=true;event.currentTarget.textContent='PO-level penalty selected';});
    const refreshPrice=()=>{const output=modalFields.querySelector('[data-line-price-vat]');if(output)output.value=decimalWithVat(modalFields.querySelector('[data-line-price]')?.value,modalFields.querySelector('[data-line-vat]')?.value);};
    modalFields.querySelector('[data-line-price]')?.addEventListener('input',refreshPrice);modalFields.querySelector('[data-line-vat]')?.addEventListener('change',refreshPrice);
    if(existing){
      const source=document.getElementById('opsPoUpdateRemarks');
      if(source){const label=document.createElement('label');label.className='form-field is-wide';const title=document.createElement('span');title.textContent=salesRestricted?'Change Reason (required)':'Change Reason (required for PO Type changes)';const input=document.createElement('textarea');input.rows=2;input.maxLength=1000;input.dataset.poModalField='reason';label.append(title,input);modalFields.append(label);bindModalInput(source,input,session);input.dataset.poModalField='reason';}
    }
    const data=row._original||{};
    document.getElementById('opsLineEditorContext').textContent=`PO ${poInput.value} · Line ${row.dataset.lineNumber} · ${row.querySelector('[data-product-display]')?.textContent||''} · NUPCO ${row._selectedItem?.nupco_code||row.querySelector('[data-line-nupco]')?.value||'—'}`;
    document.getElementById('opsLineEditorType').textContent=`PO Type: ${multipleMode() ? row.querySelector('[data-line-po-type]')?.selectedOptions[0]?.textContent || 'Not assigned' : poTypeInput.selectedOptions[0]?.textContent || data.po_type || 'Not assigned'}`;
    document.getElementById('opsLineEditorCommitments').textContent=existing?`Invoiced: ${data.invoiced_qty??'—'} · Booked: ${data.booked??'—'} · On Hold: ${data.on_hold??'—'} · Remaining: ${data.remaining??'—'}${data.po_closed?' · PO closed':''}${data.line_cancelled?' · Line cancelled':''}`:'';
    document.getElementById('opsLineEditorNote').textContent=existing?(salesRestricted?'Changes are submitted for Staff approval; effective quantities remain unchanged until approved.':'Save Changes saves this line only. Other unsaved line edits and PO-level settings are kept.'):'These values are staged on the new line. Use the page Save Changes to create the PO/line.';
    modalSave.textContent=existing?(salesRestricted?'Submit for Approval':'Save Changes'):'Apply to New Line';
    modalSave.disabled=existing&&!cfg.canEditExisting;modalLoading.hidden=true;session.ready=true;
    modalFields.querySelector('input:not([readonly]):not([disabled]),select:not([disabled]),textarea:not([readonly])')?.focus({preventScroll:true});
  };
  const openLineModal=async(row,trigger)=>{
    if(saving)return;
    if(modalSession){await closeLineModal();if(modalSession)return;}
    closeItemOverlay();const session={row,trigger,pairs:[],pending:false,ready:false,controller:new AbortController()};modalSession=session;
    modalError.hidden=true;modalReload.hidden=true;modalFields.replaceChildren();modalSave.disabled=true;modalLoading.hidden=false;
    document.getElementById('opsLineEditorContext').textContent=`PO ${poInput.value} · Line ${row.dataset.lineNumber}`;
    document.getElementById('opsLineEditorType').textContent='';document.getElementById('opsLineEditorCommitments').textContent='';document.getElementById('opsLineEditorNote').textContent='';
    lineDialog.showModal();
    if(row.dataset.existing!=='1'){buildLineModal(session);return;}
    try{
      const url=new URL(cfg.editorLineUrl,location.origin);url.pathname=url.pathname.replace(/\/0\/?$/,`/${encodeURIComponent(row.dataset.operationsEntryId)}`);
      const result=await api(url,{signal:session.controller.signal,cache:'no-store'});
      if(modalSession!==session)return;const fresh=result.line;
      if(!fresh || String(fresh.operations_entry_id)!==row.dataset.operationsEntryId)throw new Error('The returned line identity does not match. No edits were applied.');
      const hydrate=()=>{
        // Keep current quick edits, but refresh only secondary fields for the selected version.
        const quick=[...row.querySelectorAll('input,select')].filter(el=>!el.closest('[data-line-secondary]')).map(el=>[el,inputState(el)]);
        row._original={...fresh};row.dataset.updatedAt=String(fresh.updated_at||'');applyExistingValues(row,fresh);
        quick.forEach(([el,state])=>restoreInput(el,state));buildLineModal(session);
      };
      if(String(fresh.updated_at||'')!==row.dataset.updatedAt){
        showModalError(new Error('Another user updated this PO Line. Your unsaved values are kept. Reload this line and review the latest values before editing.'));
        modalReload.hidden=false;modalReload.onclick=async()=>{if(!(await confirmInLineModal(session,'Reload this line and discard its unsaved changes? Other lines are not changed.','Reload Line')))return;row._original={...fresh};row.dataset.updatedAt=String(fresh.updated_at||'');applyExistingValues(row,fresh);modalError.hidden=true;modalReload.hidden=true;buildLineModal(session);};
      }else hydrate();
    }catch(error){if(modalSession===session && error.name!=='AbortError')showModalError(error);}
    finally{if(modalSession===session)modalLoading.hidden=true;}
  };
  modalForm?.addEventListener('submit',async event=>{
    event.preventDefault();const session=modalSession;if(!session || session.pending || !session.ready || saving)return;
    const row=session.row,existing=row.dataset.existing==='1',saved=session.pairs.map(({source})=>[source,inputState(source)]),editing=row.dataset.editing;
    let change;
    try{
      session.pairs.forEach(({source,target})=>restoreInput(source,inputState(target)));
      if(existing){row.dataset.editing='1';change=collectExistingEdit(row,{includeShared:false});if(change&&salesRestricted&&!change.reason)throw Object.assign(new Error('Enter a change reason for Staff approval.'),{field:'reason'});}
      else {collectNewLine(row);if(session.penaltyPoLevel)row.querySelector('[data-penalty-po-level]')?.click();syncClassificationControls();markDirty();await closeLineModal(true);showSuccess('Line details applied. Use Save Changes to create the PO/line.');return;}
    }catch(error){showModalError(error);return;}
    finally{if(existing || modalSession===session){saved.forEach(([el,state])=>restoreInput(el,state));row.dataset.editing=editing;}}
    if(!change){await closeLineModal(true);showSuccess('No changes to save.');return;}
    session.pending=true;saving=true;modalSave.disabled=true;modalSave.textContent='Saving…';modalError.hidden=true;
    lineDialog.querySelectorAll('[data-line-modal-cancel]').forEach(button=>button.disabled=true);
    modalFields.inert=true;document.getElementById('opsMultiProductSection').inert=true;syncSave();
    try{
      const payload={po_number:poInput.value.trim(),existing_lines:[change],new_lines:[],submission_token:submissionToken,editor_response:true};
      const classificationChanged=Object.hasOwn(change.changes, 'po_type_id');
      if(classificationChanged){Object.assign(payload,{po_type_mode:'multiple',marketplace_asn_po:Boolean(loadedPo.marketplace_asn_po ?? loadedPo.common?.marketplace_asn_po),order_updated_at:loadedPo.order_updated_at,classification_reason:change.reason});if(!(await confirmClassificationPayload(payload)))return;}
      const data=await api(cfg.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if(data.mode==='pending_approval')setExistingEditable(row,false);
      else if(!data.editor_lines?.some(line=>String(line.operations_entry_id)===row.dataset.operationsEntryId))throw new Error('Save response did not include the refreshed PO Line. Reload this line before retrying; the save may already have completed.');
      else {acceptEditorRows(data,row);if(classificationChanged)acceptClassificationState(data,{keepDraft:true});else if(data.order_updated_at)loadedPo.order_updated_at=data.order_updated_at;}
      window.ApexWorkspaceSwitch?.markClean(row);
      session.pending=false;await closeLineModal(true);showSuccess(data.mode==='pending_approval'?data.message:(data.mode==='unchanged'?data.message:'PO Line Updated Successfully'));
      submissionToken=typeof crypto.randomUUID==='function'?crypto.randomUUID():`${Date.now()}-${Math.random()}`;
      dirty=newRows().length>0 || existingRows().some(el=>el.dataset.editing==='1') || closureChanged() || headerTypeChanged() || asnPoChanged() || headerCurrencyChanged() || sharedClassChanges().length>0;
    }catch(error){showModalError(error);}
    finally{session.pending=false;saving=false;modalFields.inert=false;document.getElementById('opsMultiProductSection').inert=false;lineDialog.querySelectorAll('[data-line-modal-cancel]').forEach(button=>button.disabled=false);modalSave.disabled=false;modalSave.textContent=salesRestricted?'Submit for Approval':'Save Changes';syncClassificationControls();syncSave();}
  });
  lineDialog?.querySelectorAll('[data-line-modal-cancel]').forEach(button=>button.addEventListener('click',()=>closeLineModal()));
  lineDialog?.addEventListener('cancel',event=>{event.preventDefault();void closeLineModal();});

  addPoButton?.addEventListener('click', validatePo);
  poInput?.addEventListener('input', () => { if (!poAccepted && poState) { poState.textContent=''; poState.className='ops-entry-po-state'; } });
  poInput?.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !poAccepted) { event.preventDefault(); validatePo(); } });
  changePoButton?.addEventListener('click', async () => {
    if (orderChanged() && !(await window.erpConfirm({title:'Change PO?',message:'Changing the PO will clear unsaved Line changes.',confirmText:'Change PO',cancelText:'Keep Current PO'}))) return;
    poAccepted = false; existingPo = false; loadedPo = null; clearRows(); fillCommon({}); asnPoInput.checked = false; syncClassificationControls();
    setStep(1); poInput.readOnly = false; addPoButton.hidden = false; changePoButton.hidden = true; poInput.focus();
    if (orderContext) orderContext.hidden = true;
    if (poState) { poState.textContent=''; poState.className='ops-entry-po-state'; }
    showError(''); dirty = false; cleanOrder();
  });
  addLineButton?.addEventListener('click', addLine);
  for(const def of classDefs){
    def.modeControl.addEventListener('change',()=>{syncClassificationControls();markDirty();});
    if(def.mode)def.control.addEventListener('change',()=>{syncClassificationControls();markDirty();});
  }
  asnPoInput.addEventListener('change', () => { syncClassificationControls(); markDirty(); });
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
    if (saving) return;
    showError('');
    if (!poAccepted) return showError('Load or validate the PO Number first.');
    let existing_lines, new_lines;
    const sharedChanges=sharedClassChanges();
    try {
      existing_lines = mergeSharedClassChanges(existingRows().map(row=>collectExistingEdit(row)).filter(Boolean),sharedChanges);
      new_lines = newRows().map(collectNewLine);
    } catch (error) { return showError(error.message); }
    if (existingPo && !existing_lines.length && !new_lines.length && !closureChanged() && !headerTypeChanged() && !asnPoChanged() && !headerCurrencyChanged()) return showSuccess('No changes to save.');
    const classificationChanged = existingPo && (headerTypeChanged() || asnPoChanged() || existing_lines.some(line => Object.hasOwn(line.changes, 'po_type_id')));
    if (classificationChanged && !field('opsPoUpdateRemarks')) return showError('Enter an update reason for the PO Type or ASN PO workflow change.');
    if(!salesRestricted && field('opsMultiCurrency') && !/^[A-Za-z]{3}$/.test(field('opsMultiCurrency')))return showError('PO Currency must be a three-letter currency code.');
    if(headerCurrencyChanged() && !field('opsPoUpdateRemarks'))return showError('Enter an update remark explaining the PO Currency change.');
    if (!existingPo && !new_lines.length) return showError('Add at least one Product line before saving.');
    const payload = {
      po_number:poInput.value.trim(), po_date:loadedPo?.common?.po_date||null, ...headerClassPayload(), po_type_mode:multipleMode()?'multiple':'single', po_type_id:multipleMode()?null:poTypeInput.value||null, marketplace_asn_po:asnPoInput.checked,
      hospital:loadedPo?.common?.hospital||null, delivery_location:loadedPo?.common?.delivery_location||null, hospital_internal_po:field('opsMultiHospitalInternalPo')||null,
      tender:field('opsMultiTender')||null, moh_code:field('opsMultiMohCode')||null, hospital_code:field('opsMultiHospitalCode')||null,
      supervisor_user_id:field('opsMultiSupervisorUser')||null, salesman_user_id:field('opsMultiSalesmanUser')||null,
      remarks:document.getElementById('opsMultiRemarks')?.value?.trim()||null,
      existing_lines, new_lines, submission_token:submissionToken, editor_response:true,
    };
    if (existingPo) {payload.order_updated_at=loadedPo.order_updated_at;payload.classification_reason=field('opsPoUpdateRemarks');}
    if(headerTypeChanged())payload.po_type_change={value:field('opsMultiPOType')||null,versions:Object.fromEntries(existingRows().map(row=>[row.dataset.operationsEntryId,row.dataset.updatedAt]))};
    if(!salesRestricted && !existingPo)payload.currency=field('opsMultiCurrency').toUpperCase()||null;
    if(headerCurrencyChanged())payload.currency_change={value:field('opsMultiCurrency').toUpperCase()||null,updated_at:loadedPo.order_updated_at,reason:field('opsPoUpdateRemarks')};
    if(closureChanged()) Object.assign(payload,{po_closed:closedInput.checked,closed_version:loadedPo.closed_version,
      closure_reason:field('opsPoUpdateRemarks'),anchor_updated_at:loadedPo.lines?.[0]?.updated_at});
    if(salesRestricted){delete payload.salesman_user_id;delete payload.supervisor_user_id;}
    saving = true;
    document.getElementById('opsMultiProductSection').inert=true;
    orderContext.inert=true; additionalSection.inert=true; document.getElementById('opsPoUpdateRemarks').readOnly=true;
    saveButtons.forEach((button)=>{button.disabled=true;button.dataset.originalText=button.textContent;button.textContent='Saving…';});
    try {
      const typeCollapse=headerTypeChanged() && new Set(existingRows().filter(applicableStored).map(row=>String(row._original?.po_type_id??''))).size>1;
      if(sharedChanges.length || typeCollapse){
        const reviewedChanges=typeCollapse?[...sharedChanges,{def:{label:'PO Type'},value:poTypeInput.selectedOptions[0]?.textContent||'',affected:existingRows().filter(applicableStored)}]:sharedChanges;
        const message=reviewedChanges.map(({def,affected,value})=>`${def.label}: ${value||'Not Assigned'} (${affected.length} existing line(s))`).join('; ');
        if(!(await window.erpConfirm({title:'Apply common PO classifications?',message:`${message}. ${salesRestricted?'Submit these changes for Staff approval?':'Apply these values to the affected existing lines?'} Existing bookings and invoices retain their own saved records.`,confirmText:salesRestricted?'Submit changes':'Apply & Save',cancelText:'Keep Editing'})))return;
      }
      if (classificationChanged && !(await confirmClassificationPayload(payload))) return;
      const data=await api(cfg.createUrl,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if(!existingPo){dirty=false;cleanOrder();location.assign(data.redirect_url || cfg.backUrl);return;}
      if(data.mode==='pending_approval'){existingRows().forEach(row=>setExistingEditable(row,false));applyHeaderClassValues(loadedPo.lines||[],loadedPo.common||{});syncClassificationControls();showSuccess(data.message);}
      else {newRows().forEach(row=>row.remove());acceptEditorRows(data);loadedPo.po_closed=data.po_closed;loadedPo.closed_version=data.closed_version;loadedPo.order_updated_at=data.order_updated_at;loadedPo.common.currency=data.currency;acceptClassificationState(data);showSuccess(data.message||'PO updated successfully.');}
      submissionToken=typeof crypto.randomUUID==='function'?crypto.randomUUID():`${Date.now()}-${Math.random()}`;
      dirty=false;saving=false;syncSave();syncEmpty();cleanOrder();
    } catch(error){saving=false;showError(error.message);syncSave();saveButtons.forEach((button)=>{button.textContent=button.dataset.originalText||'Save Entry';});}
    finally{saving=false;document.getElementById('opsMultiProductSection').inert=false;orderContext.inert=false;additionalSection.inert=false;document.getElementById('opsPoUpdateRemarks').readOnly=false;syncSave();}
  };

  saveButtons.forEach((button)=>button.addEventListener('click',save));
  backLinks.forEach((link)=>link.addEventListener('click',async(event)=>{if(!orderChanged()||saving)return;event.preventDefault();if(await window.erpConfirm({title:'Unsaved Changes',message:'Leaving this page will discard unsaved Sales Orders changes.',confirmText:'Discard Changes',cancelText:'Stay',danger:true})){cleanOrder();location.assign(link.href);}}));
  document.addEventListener('mousedown',(event)=>{if(itemOverlay&&!itemOverlay.hidden&&!itemOverlay.contains(event.target)&&!overlayAnchor?.contains(event.target))closeItemOverlay();});
  document.addEventListener('keydown',(event)=>{if(event.key==='Escape')closeItemOverlay();});

  if (salesRestricted) saveButtons.forEach(button=>button.textContent='Submit for Approval');
  poAccepted=false; existingPo=false; setStep(1,{focus:false}); syncEmpty();
  if(cfg.initialPoId) validatePo();
})();
