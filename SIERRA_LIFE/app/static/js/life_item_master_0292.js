/* Sierra Life Item Master. Canonical IDs stay strings across every UI boundary. */
(() => {
  'use strict';
  if (!document.querySelector('.life-item-master') || window.__lifeItemMaster0292) return;
  window.__lifeItemMaster0292 = true;

  const byId = id => document.getElementById(id);
  const unitCache = new Map();
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const optionText = row => row.text || row.label || row.display || row.name || '';
  const announceChange = root => root.dispatchEvent(new Event('change', {bubbles: true}));
  const setText = (id, value) => { const el = byId(id); if (el) el.textContent = value || '—'; };

  async function readJSON(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      const error = new Error(data.message || (response.status === 403 ? 'You do not have permission for this action.' : `Unable to complete this action (HTTP ${response.status}).`));
      error.choices = data.choices;
      throw error;
    }
    return data;
  }
  async function postJSON(url, payload, timeout = 20000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      return await readJSON(await fetch(url, {method: 'POST', credentials: 'same-origin',
        headers: {Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken},
        body: JSON.stringify(payload), signal: controller.signal}));
    } catch (error) {
      if (error.name === 'AbortError') throw new Error('The update could not be confirmed in time. Reopen Item details to check before retrying.');
      throw error;
    } finally { clearTimeout(timer); }
  }

  class UnitSelector {
    constructor(root) {
      this.root = root;
      this.prefix = root.dataset.prefix;
      this.input = root.querySelector('[data-unit-search]');
      this.id = root.querySelector('[data-unit-id]');
      this.openButton = root.querySelector('[data-unit-open]');
      this.options = root.querySelector('[data-unit-options]');
      // The Aurora panel and modal body clip their scroll content. Anchor the
      // dropdown at the field in a small floating surface outside those clips.
      this.portal = document.createElement('div');
      this.portal.id = `${this.prefix}Portal`;
      this.portal.className = 'life-item-master life-unit-portal';
      this.portal.append(this.options);
      document.body.append(this.portal);
      this.help = root.querySelector('[data-unit-help]');
      this.custom = root.querySelector('[data-custom-unit]');
      this.customName = root.querySelector('[data-custom-unit-name]');
      this.selectedText = this.input.value;
      this.controller = null;
      this.sequence = 0;
      this.active = -1;
      this.editable = !this.input.readOnly;
      window.ApexEnter.bind(this.input, event => this.keydown(event));
      this.input.enterKeyHint = 'search';
      this.input.title = this.openButton.title = 'Press Enter to search';
      this.openButton.addEventListener('click', () => {
        if (!this.options.hidden) this.close();
        this.input.focus();
        if (this.editable) this.help.textContent = 'Press Enter to search units.';
      });
      this.input.addEventListener('input', () => {
        if (!this.editable) return;
        if (this.input.value !== this.selectedText) {
          this.id.value = '';
          this.syncCustom();
        }
        this.close();
        this.help.textContent = 'Press Enter to search units.';
      });
      this.input.addEventListener('keydown', event => this.keydown(event));
      this.customName.addEventListener('input', () => this.customName.setCustomValidity(''));
      this.options.addEventListener('pointerdown', event => event.preventDefault());
      document.addEventListener('pointerdown', event => { if (!root.contains(event.target) && !this.options.contains(event.target)) this.close(); });
      window.addEventListener('resize', () => { if (!this.options.hidden) this.position(); });
      window.addEventListener('scroll', event => { if (!this.options.hidden && event.target !== this.options) this.position(); }, {capture: true, passive: true});
      this.syncCustom();
    }
    cancelRequest() { this.sequence += 1; this.controller?.abort(); this.controller = null; }
    close() {
      this.cancelRequest();
      this.options.hidden = true;
      this.input.setAttribute('aria-expanded', 'false');
      this.openButton.setAttribute('aria-expanded', 'false');
      this.input.removeAttribute('aria-activedescendant');
      this.active = -1;
    }
    position() {
      const anchor = this.input.parentElement.getBoundingClientRect();
      const bounds = byId('apexErpContainer')?.getBoundingClientRect();
      const leftEdge = Math.max(8, (bounds?.left || 0) + 8);
      const rightEdge = Math.min(window.innerWidth - 8, (bounds?.right || window.innerWidth) - 8);
      const topEdge = Math.max(8, (bounds?.top || 0) + 8);
      const bottomEdge = Math.min(window.innerHeight - 8, (bounds?.bottom || window.innerHeight) - 8);
      if (anchor.bottom <= topEdge || anchor.top >= bottomEdge) { this.close(); return; }
      const width = Math.min(Math.max(anchor.width, 240), rightEdge - leftEdge);
      this.options.style.width = `${width}px`;
      this.options.style.left = `${Math.max(leftEdge, Math.min(anchor.left, rightEdge - width))}px`;
      this.options.style.right = 'auto';
      const below = Math.max(0, bottomEdge - anchor.bottom - 4);
      const above = Math.max(0, anchor.top - topEdge - 4);
      const downward = below >= 220 || below >= above;
      const maximum = Math.max(32, Math.min(260, downward ? below : above));
      this.options.style.maxHeight = `${maximum}px`;
      const height = Math.min(maximum, this.options.scrollHeight + 2);
      this.options.style.top = `${downward ? anchor.bottom + 4 : Math.max(topEdge, anchor.top - 4 - height)}px`;
    }
    syncCustom() {
      const custom = this.id.value === 'custom';
      this.custom.hidden = !custom;
      this.customName.disabled = !custom || !this.editable;
      this.customName.required = custom && this.editable;
      this.customName.readOnly = !this.editable;
      if (!custom) this.customName.value = '';
    }
    setEditable(enabled) {
      this.editable = Boolean(enabled);
      this.input.readOnly = !this.editable;
      this.openButton.hidden = !this.editable;
      this.syncCustom();
      if (!enabled) this.close();
    }
    setItem(item) {
      this.close();
      this.id.value = item.uom_id == null ? '' : String(item.uom_id);
      this.input.value = item.uom_label || item.uom_display || item.uom_legacy_value || '';
      this.selectedText = this.input.value;
      this.customName.value = '';
      this.help.textContent = item.uom_correction_required ? `Review the existing unit${this.input.value ? ': ' + this.input.value : ''}. Select the applicable unit without changing recorded quantities.` : 'Press Enter to search units or choose + Custom Unit.';
      this.input.setCustomValidity('');
      this.syncCustom();
    }
    choose(row) {
      this.id.value = String(row.id);
      this.input.value = optionText(row);
      this.selectedText = this.input.value;
      this.input.setCustomValidity('');
      this.syncCustom();
      this.help.textContent = row.kind === 'CUSTOM' || row.is_custom ? 'Custom Unit selected.' : 'Unit selected.';
      this.close();
      announceChange(this.root);
    }
    chooseCustom() {
      this.id.value = 'custom';
      this.input.value = '+ Custom Unit';
      this.selectedText = this.input.value;
      this.input.setCustomValidity('');
      this.syncCustom();
      this.help.textContent = 'The Custom Unit will be saved with this Item.';
      this.close();
      this.customName.focus();
      announceChange(this.root);
    }
    render(rows, more = false, message = '') {
      if (!this.editable) return;
      this.options.replaceChildren();
      this.active = -1;
      this.input.removeAttribute('aria-activedescendant');
      if (message || !rows.length) {
        const empty = document.createElement('div');
        empty.className = 'life-unit-message';
        empty.textContent = message || 'No matching units. Search another name or choose Custom Unit.';
        const pending = message === 'Loading units…' || message === 'Searching…';
        this.options.append(pending && window.ApexModuleLoading ? window.ApexModuleLoading.localCard('Units', true) : empty);
      }
      rows.forEach(row => {
        const option = document.createElement('button');
        option.type = 'button';
        option.id = `${this.prefix}Option-${String(row.id)}`;
        option.className = 'life-unit-option';
        option.setAttribute('role', 'option');
        option.setAttribute('aria-selected', String(String(row.id) === this.id.value));
        option.tabIndex = -1;
        const title = document.createElement('span');
        title.textContent = optionText(row);
        option.append(title);
        if ((row.kind === 'CUSTOM' || row.is_custom) && !optionText(row).endsWith(' — Custom')) {
          const badge = document.createElement('small');
          badge.className = 'life-unit-kind';
          badge.textContent = 'Custom';
          option.append(badge);
        }
        option.addEventListener('click', () => this.choose(row));
        this.options.append(option);
      });
      if (more) {
        const hint = document.createElement('div');
        hint.className = 'life-unit-message';
        hint.textContent = 'Type more of the unit name or code to narrow the results.';
        this.options.append(hint);
      }
      const custom = document.createElement('button');
      custom.type = 'button';
      custom.id = `${this.prefix}OptionCustom`;
      custom.className = 'life-unit-option life-unit-option-custom';
      custom.setAttribute('role', 'option');
      custom.setAttribute('aria-selected', String(this.id.value === 'custom'));
      custom.tabIndex = -1;
      custom.textContent = '+ Custom Unit';
      custom.addEventListener('click', () => this.chooseCustom());
      this.options.append(custom);
      this.options.hidden = false;
      this.position();
      this.input.setAttribute('aria-expanded', 'true');
      this.openButton.setAttribute('aria-expanded', 'true');
    }
    async search(rawQuery) {
      if (!this.editable) return;
      const query = String(rawQuery || '').trim();
      const key = this.root.dataset.unitLookupUrl + '\n' + query;
      this.cancelRequest();
      const sequence = this.sequence;
      const cached = unitCache.get(key);
      if (cached && Date.now() - cached.at < 30000) return this.render(cached.data.results || [], cached.data.more);
      this.render([], false, 'Loading units…');
      this.controller = new AbortController();
      try {
        const url = new URL(this.root.dataset.unitLookupUrl, window.location.origin);
        url.searchParams.set('q', query);
        const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: this.controller.signal});
        const data = await readJSON(response);
        if (sequence !== this.sequence || !this.editable) return;
        if (unitCache.size > 40) unitCache.delete(unitCache.keys().next().value);
        unitCache.set(key, {at: Date.now(), data});
        this.render(data.results || [], Boolean(data.more));
      } catch (error) {
        if (error.name !== 'AbortError' && sequence === this.sequence) this.render([], false, error.message || 'Unable to load units. Try again.');
      }
    }
    showChoices(choices) {
      if (!Array.isArray(choices) || !choices.length) return;
      this.input.focus();
      this.cancelRequest();
      this.render(choices, false, 'Choose the applicable existing unit.');
    }
    keydown(event) {
      if (event.key === 'Enter' || event.key === 'Search' || event.key === 'Go') {
        event.preventDefault(); event.stopPropagation();
        if (event.repeat || event.isComposing || !this.editable) return;
        if (!this.options.hidden && this.active >= 0) this.options.querySelectorAll('[role="option"]')[this.active]?.click();
        else this.search(this.id.value ? '' : this.input.value);
        return;
      }
      if (!this.editable) return;
      const options = Array.from(this.options.querySelectorAll('[role="option"]'));
      if (event.key === 'Escape' && !this.options.hidden) { event.preventDefault(); event.stopPropagation(); this.close(); return; }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (this.options.hidden) { this.help.textContent = 'Press Enter to search units.'; return; }
        if (!options.length) return;
        this.active = event.key === 'ArrowDown' ? (this.active + 1) % options.length : (this.active <= 0 ? options.length - 1 : this.active - 1);
        options.forEach((option, index) => option.classList.toggle('is-active', index === this.active));
        this.input.setAttribute('aria-activedescendant', options[this.active].id);
        options[this.active].scrollIntoView({block: 'nearest'});
      } else if (event.key === 'Tab') this.close();
    }
    validate() {
      this.input.setCustomValidity(this.id.value ? '' : 'Select a Unit of Measurement from the dropdown.');
      if (!this.id.value) { this.input.reportValidity(); return false; }
      if (this.id.value === 'custom') {
        this.customName.value = this.customName.value.trim();
        this.customName.setCustomValidity(this.customName.value ? '' : 'Enter a Custom Unit Name.');
        return this.customName.reportValidity();
      }
      return true;
    }
  }

  class SupplierSelector {
    constructor(root) {
      this.root = root;
      this.input = root.querySelector('[data-supplier-search]');
      this.id = root.querySelector('[data-supplier-id]');
      this.button = root.querySelector('[data-supplier-find]');
      this.options = root.querySelector('[data-supplier-options]');
      this.help = root.querySelector('[data-supplier-help]');
      this.selectedText = this.input.value;
      this.editable = !this.input.readOnly;
      this.controller = null;
      this.sequence = 0;
      this.button.hidden = true;
      this.input.placeholder = 'Supplier · Press Enter to search';
      window.ApexEnter.bind(this.input, () => this.search());
      this.input.addEventListener('input', () => {
        if (this.input.value !== this.selectedText) this.id.value = '';
        this.input.setCustomValidity('');
        this.close();
      });
      document.addEventListener('pointerdown', event => { if (!root.contains(event.target)) this.close(); });
    }
    close() { this.sequence += 1; this.controller?.abort(); this.controller = null; this.options.hidden = true; }
    setEditable(enabled) { this.editable = Boolean(enabled); this.input.readOnly = !enabled; this.button.hidden = true; if (!enabled) this.close(); }
    setItem(item) {
      this.close();
      this.id.value = item.supplier_id == null ? '' : String(item.supplier_id);
      this.input.value = item.supplier_name || '';
      this.selectedText = this.input.value;
      this.input.setCustomValidity('');
    }
    async search() {
      if (!this.editable) return;
      this.close();
      const query = this.input.value.trim();
      if (!query) { this.help.textContent = 'Enter a Supplier name to search.'; this.input.focus(); return; }
      const sequence = this.sequence;
      this.controller = new AbortController();
      this.options.replaceChildren();
      this.options.replaceChildren(window.ApexModuleLoading?.localCard('Suppliers', true) || 'Searching Suppliers…');
      this.options.hidden = false;
      this.button.disabled = true;
      try {
        const url = new URL(this.root.dataset.supplierLookupUrl, window.location.origin);
        url.searchParams.set('q', query);
        const data = await readJSON(await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: this.controller.signal}));
        if (sequence !== this.sequence || !this.editable) return;
        this.options.replaceChildren();
        const rows = data.results || [];
        if (!rows.length) this.options.textContent = 'No active Suppliers match this search.';
        rows.forEach(row => {
          const button = document.createElement('button');
          button.type = 'button';
          button.id = `${this.root.dataset.prefix}Option-${String(row.supplier_id)}`;
          button.className = 'life-supplier-option';
          const name = document.createElement('strong');
          name.textContent = row.supplier_name;
          const detail = document.createElement('small');
          detail.textContent = [row.supplier_ref, row.supplier_email].filter(Boolean).join(' · ');
          button.append(name, detail);
          button.addEventListener('click', () => {
            this.setItem(row);
            this.help.textContent = 'Supplier selected.';
            announceChange(this.root);
          });
          this.options.append(button);
        });
      } catch (error) {
        if (error.name !== 'AbortError' && sequence === this.sequence) this.options.textContent = error.message;
      } finally { if (sequence === this.sequence || !this.controller) this.button.disabled = false; }
    }
    validate() {
      this.input.setCustomValidity(this.id.value ? '' : 'Select a Supplier from the Supplier Master search results.');
      if (!this.id.value) { this.input.reportValidity(); return false; }
      return true;
    }
  }

  const units = new Map(Array.from(document.querySelectorAll('[data-life-unit-field]'), root => [root, new UnitSelector(root)]));
  const suppliers = new Map(Array.from(document.querySelectorAll('[data-life-supplier-field]'), root => [root, new SupplierSelector(root)]));
  const unitFor = form => units.get(form.querySelector('[data-life-unit-field]'));
  const supplierFor = form => suppliers.get(form.querySelector('[data-life-supplier-field]'));
  const create = byId('lifeItemCreateForm');
  if (create) {
    let submitting = false;
    const serverChoices = byId('lifeItemUnitChoices');
    if (serverChoices) {
      try { unitFor(create).showChoices(JSON.parse(serverChoices.textContent)); } catch (_) { /* Server validation remains visible above the form. */ }
    }
    create.addEventListener('submit', event => {
      if (submitting || !unitFor(create).validate() || !supplierFor(create).validate() || !create.reportValidity()) { event.preventDefault(); return; }
      submitting = true;
      const button = byId('lifeItemSave');
      if (button) { button.disabled = true; button.textContent = 'Saving…'; }
    });
    window.addEventListener('pageshow', event => { if (event.persisted) { submitting = false; const button = byId('lifeItemSave'); if (button) { button.disabled = false; button.textContent = 'Save Item'; } } });
  }

  const modal = byId('lifeItemDetailsModal');
  if (!modal) return;
  const form = byId('lifeItemModalForm');
  const unit = unitFor(form);
  const supplier = supplierFor(form);
  const loading = byId('lifeItemModalLoading');
  const errorBox = byId('lifeItemModalError');
  const enableEdit = byId('lifeItemEnableEdit');
  const saveButton = byId('lifeItemSaveChanges');
  const cancelEdit = byId('lifeItemCancelEdit');
  const activeInput = byId('lifeItemIsActive');
  const reasonInput = byId('lifeItemEditReason');
  let original = null;
  let currentURLs = null;
  let detailsController = null;
  let dirty = false;
  let busy = false;
  let returnFocus = null;

  function clearError() { errorBox.hidden = true; errorBox.textContent = ''; }
  function showError(message) { errorBox.textContent = message || 'Unable to complete this action.'; errorBox.hidden = false; errorBox.scrollIntoView({block: 'nearest'}); }
  function hideRemoval() {
    const box = byId('lifeItemRemovalConfirm');
    if (box) box.hidden = true;
    if (byId('lifeItemRemovalReason')) byId('lifeItemRemovalReason').value = '';
    if (byId('lifeItemRemovalPassword')) byId('lifeItemRemovalPassword').value = '';
  }
  function setEdit(enabled) {
    const editing = Boolean(enabled && original?.can_edit);
    if (enableEdit) enableEdit.checked = editing;
    ['lifeModalItemCode', 'lifeModalItemName'].forEach(id => { byId(id).readOnly = !editing; });
    unit.setEditable(editing);
    supplier.setEditable(editing);
    ['lifeItemEditBadge', 'lifeItemCorrectionControls', 'lifeItemSaveChanges', 'lifeItemCancelEdit'].forEach(id => { const el = byId(id); if (el) el.hidden = !editing; });
    if (reasonInput) { reasonInput.required = editing; if (!editing) reasonInput.value = ''; }
    if (byId('lifeItemRemoveControls')) byId('lifeItemRemoveControls').hidden = editing || !original?.can_remove || !original?.is_active;
    if (editing) hideRemoval();
  }
  function fill(item) {
    byId('lifeModalItemCode').value = item.item_code || '';
    byId('lifeModalItemName').value = item.item_name || '';
    unit.setItem(item);
    supplier.setItem(item);
    setText('lifeItemModalRef', item.item_ref);
    setText('lifeItemCreated', item.created_at);
    setText('lifeItemUpdated', item.updated_at);
    const status = byId('lifeItemStatus');
    status.textContent = item.is_active ? 'Active' : 'Inactive';
    status.classList.toggle('active', Boolean(item.is_active));
    status.classList.toggle('inactive', !item.is_active);
    if (activeInput) activeInput.checked = Boolean(item.is_active);
    if (byId('lifeItemEditControls')) byId('lifeItemEditControls').hidden = !item.can_edit;
    setEdit(false);
    dirty = false;
  }
  function updateRow(item) {
    const row = byId(`lifeItemRow-${String(item.id)}`);
    if (!row) return;
    for (const key of ['item_code', 'item_name', 'uom_display', 'supplier_name']) {
      const cell = row.querySelector(`[data-row-field="${key}"]`);
      if (cell) cell.textContent = item[key] || '—';
    }
    row.classList.toggle('row-inactive', !item.is_active);
    row.querySelector('[data-row-status]').hidden = Boolean(item.is_active);
    row.querySelector('[data-row-uom-review]').hidden = !item.uom_correction_required;
  }
  async function close(force = false) {
    if (busy) return;
    if (!force && dirty && !(await window.erpDiscard('Discard unsaved Item changes?'))) return;
    detailsController?.abort();
    unit.close(); supplier.close();
    modal.classList.remove('open');
    modal.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('modal-open');
    form.hidden = true; loading.hidden = true;
    setEdit(false); hideRemoval(); clearError();
    original = null; currentURLs = null; dirty = false;
    returnFocus?.focus();
  }
  async function open(button) {
    returnFocus = button.element || document.activeElement;
    currentURLs = {details: button.detailsUrl, update: button.updateUrl, remove: button.removeUrl};
    original = null; dirty = false;
    clearError(); hideRemoval(); setEdit(false);
    form.hidden = true; loading.hidden = false;
    if (byId('lifeItemEditControls')) byId('lifeItemEditControls').hidden = true;
    modal.classList.add('open'); modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
    byId('lifeItemModalClose').focus();
    detailsController?.abort(); detailsController = new AbortController();
    const controller = detailsController;
    try {
      const data = await readJSON(await fetch(currentURLs.details, {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}, signal: controller.signal}));
      if (controller !== detailsController || !modal.classList.contains('open')) return;
      if (!data.item) throw new Error('The Item details could not be loaded.');
      original = data.item; fill(original); form.hidden = false;
    } catch (error) { if (error.name !== 'AbortError') showError(error.message); }
    finally { if (controller === detailsController) loading.hidden = true; }
  }
  function setBusy(value, text = '') {
    busy = value;
    form.inert = value;
    form.setAttribute('aria-busy', String(value));
    if (value) { unit.close(); supplier.close(); }
    if (saveButton) { saveButton.disabled = value; saveButton.textContent = value ? 'Saving…' : 'Save Changes'; }
    if (cancelEdit) cancelEdit.disabled = value;
    if (enableEdit) enableEdit.disabled = value;
    byId('lifeItemSaveState').textContent = text;
  }
  async function save(event) {
    event.preventDefault(); clearError();
    if (busy || !original?.can_edit || !enableEdit?.checked) return;
    if (!unit.validate() || !supplier.validate() || !form.reportValidity()) return;
    const payload = {
      item_code: byId('lifeModalItemCode').value,
      item_name: byId('lifeModalItemName').value,
      uom_id: unit.id.value,
      custom_unit_name: unit.id.value === 'custom' ? unit.customName.value.trim() : '',
      supplier_id: supplier.id.value,
      is_active: Boolean(activeInput.checked),
      edit_reason: reasonInput.value.trim(),
      edit_enabled: true
    };
    const custom = payload.uom_id === 'custom';
    setBusy(true, 'Saving changes…');
    try {
      const data = await postJSON(currentURLs.update, payload);
      if (!data.item) throw new Error('The updated Item could not be confirmed.');
      original = data.item; updateRow(original); fill(original);
      if (custom) unitCache.clear();
      void window.ApexBrowserCache?.invalidate(['sales_items', 'inventory_items']);
      setBusy(false); close(true);
      window.erpPhase4?.toast?.(data.message || 'Item updated successfully.');
    } catch (error) { setBusy(false); showError(error.message); unit.showChoices(error.choices); }
  }
  async function remove() {
    if (busy || !original?.can_remove || !original.is_active) return;
    clearError();
    const reason = byId('lifeItemRemovalReason').value.trim();
    const password = byId('lifeItemRemovalPassword').value;
    if (!reason) return showError('Reason for removal is required.');
    if (!password) return showError('Current Password is required.');
    setBusy(true, 'Removing Item…');
    const button = byId('lifeItemConfirmRemove'); button.disabled = true;
    try {
      const data = await postJSON(currentURLs.remove, {reason, password}, 12000);
      if (!data.item) throw new Error('The Item removal could not be confirmed.');
      updateRow(data.item);
      void window.ApexBrowserCache?.invalidate(['sales_items', 'inventory_items']);
      dirty = false; setBusy(false); close(true);
      window.erpPhase4?.toast?.(data.message || 'Item removed from future selection.');
    } catch (error) { setBusy(false); showError(error.message); }
    finally { button.disabled = false; byId('lifeItemRemovalPassword').value = ''; }
  }

  document.addEventListener('click', event => {
    const button = event.target.closest('.life-item-details-trigger');
    if (!button) return;
    event.preventDefault();
    open({element: button, detailsUrl: button.dataset.detailsUrl, updateUrl: button.dataset.updateUrl, removeUrl: button.dataset.removeUrl});
  });
  modal.querySelectorAll('[data-life-modal-close]').forEach(button => button.addEventListener('click', () => close()));
  enableEdit?.addEventListener('change', async () => {
    clearError();
    if (enableEdit.checked) { setEdit(true); byId('lifeModalItemCode').focus(); }
    else if (dirty && !(await window.erpDiscard('Discard unsaved Item changes?'))) enableEdit.checked = true;
    else { fill(original); dirty = false; }
  });
  cancelEdit?.addEventListener('click', async () => {
    if (dirty && !(await window.erpDiscard('Discard unsaved Item changes?'))) return;
    fill(original); clearError();
  });
  ['input', 'change'].forEach(name => form.addEventListener(name, () => { if (enableEdit?.checked) dirty = true; }));
  form.addEventListener('submit', save);
  byId('lifeItemRemove')?.addEventListener('click', () => { clearError(); setEdit(false); byId('lifeItemRemovalConfirm').hidden = false; byId('lifeItemRemovalReason').focus(); });
  byId('lifeItemCancelRemove')?.addEventListener('click', hideRemoval);
  byId('lifeItemConfirmRemove')?.addEventListener('click', remove);
  document.addEventListener('keydown', event => {
    if (!modal.classList.contains('open')) return;
    if (event.key === 'Escape') { event.preventDefault(); close(); }
    if (event.key !== 'Tab') return;
    const focusable = Array.from(modal.querySelectorAll('a[href],button,input,textarea,select,[tabindex="0"]')).filter(el => !el.disabled && el.type !== 'hidden' && el.getClientRects().length);
    if (!focusable.length) return;
    const first = focusable[0], last = focusable.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  const panel = byId('itemListPanel');
  const autoOpen = String(panel?.dataset.autoOpenItem || '');
  if (/^[1-9]\d*$/.test(autoOpen)) {
    const button = byId(`lifeItemOpen-${autoOpen}`);
    if (button) button.click();
    else {
      const base = panel.dataset.itemBaseUrl.replace(/\/$/, '');
      open({detailsUrl: `${base}/${autoOpen}/details`, updateUrl: `${base}/${autoOpen}/update`, removeUrl: `${base}/${autoOpen}/remove`});
    }
  }
})();
