(() => {
  'use strict';
  const WORKSPACES = ['healthcare', 'life'];
  const LABELS = {healthcare: 'Sierra Healthcare', life: 'Sierra Life'};
  const controllers = new Map();
  const clone = value => JSON.parse(JSON.stringify(value));
  const uuid = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    return Array.from(bytes, (value, index) => ([4, 6, 8, 10].includes(index) ? '-' : '') + value.toString(16).padStart(2, '0')).join('');
  };
  class AccessMatrix {
    constructor(root) {
      this.root = root;
      this.snapshot = JSON.parse(document.getElementById(root.id + '-snapshot').textContent);
      this.editing = root.dataset.editing === '1';
      this.roleProtected = !!this.snapshot.protected_admin;
      this.busy = false;
      this.operationKey = null;
      this.changes = {healthcare: {}, life: {}};
      this.rows = Array.from(root.querySelectorAll('[data-access-row]'));
      this.dialog = root.querySelector('dialog');
      this.confirmAction = null;
      root.addEventListener('change', event => {
        const input = event.target;
        if (input.matches('[data-access-workspace]')) this.change(input);
        
      });
      this.appliedFilters = {};
      for(const control of root.querySelectorAll('[data-access-search],[data-access-workspace-filter],[data-access-grant-filter]')) ApexEnter.bind(control, () => this.filter(true));
      root.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || button.disabled) return;
        if (button.dataset.accessBulk) this.requestBulk(button.dataset.workspace, button.dataset.accessBulk);
        else if (button.hasAttribute('data-access-refresh')) {
          const refresh = () => this.root.dispatchEvent(new CustomEvent('uam:refresh', {bubbles: true}));
          if (this.isDirty()) this.confirm('Reload Saved Access', 'Reload the saved permissions and discard the unsaved permission changes in this matrix?', refresh, 'Reload Saved Access');
          else refresh();
        } else if (button.dataset.accessRetry) {
          const workspace = button.dataset.accessRetry;
          const retry = () => this.root.dispatchEvent(new CustomEvent('uam:retry', {bubbles: true, detail: {workspace, operationId: this.snapshot.workspaces[workspace]?.pending_operation_id}}));
          if (this.isDirty()) this.confirm('Retry Saved Access', 'Retry the previously saved permission change and reload its result? Unsaved permission changes in this matrix will be discarded.', retry, 'Retry Saved Access');
          else retry();
        }
      });
      this.dialog.addEventListener('close', () => {
        const action = this.confirmAction; this.confirmAction = null;
        if (this.dialog.returnValue === 'confirm' && action) action();
      });
      this.applySnapshot(this.snapshot);
    }
    state(workspace) { return this.snapshot.workspaces?.[workspace] || {}; }
    controls(row, workspace) {
      return {
        view: row.querySelector(`[data-access-workspace="${workspace}"][data-capability="view"]`),
        edit: row.querySelector(`[data-access-workspace="${workspace}"][data-capability="edit"]`)
      };
    }
    baseLevel(row, workspace) {
      const value = this.state(workspace).levels?.[row.dataset.accessRow];
      return value || {level: 'none', view: false, edit: false, mixed: false};
    }
    currentLevel(row, workspace) {
      const level = this.changes[workspace][row.dataset.accessRow];
      return level ? {level, view: level !== 'none', edit: level === 'edit', mixed: false} : this.baseLevel(row, workspace);
    }
    writable(workspace, row = null) {
      if (this.snapshot.can_edit === false || this.state(workspace).writable === false) return false;
      if (!this.roleProtected && !this.snapshot.protected_admin) return true;
      if (!this.roleProtected || !this.snapshot.protected_admin) return false;
      const allowed = this.snapshot.editable_admin_submodules?.[workspace] || [];
      return row ? allowed.includes(row.dataset.accessRow) : allowed.length > 0;
    }
    syncRow(row, workspace) {
      const {view, edit} = this.controls(row, workspace);
      if (!view || !edit) return;
      const level = this.currentLevel(row, workspace);
      edit.checked = !!level.edit; view.checked = !!level.view || edit.checked;
      edit.indeterminate = !!level.mixed;
      edit.disabled = this.busy || !this.editing || !this.writable(workspace, row);
      view.disabled = edit.disabled || edit.checked;
      const flag = row.querySelector(`[data-access-review="${workspace}"]`);
      if (flag) flag.hidden = !level.mixed;
    }
    record(row, workspace, level) {
      const base = this.baseLevel(row, workspace);
      if (!base.mixed && base.level === level) delete this.changes[workspace][row.dataset.accessRow];
      else this.changes[workspace][row.dataset.accessRow] = level;
      this.invalidateOperation(); this.syncRow(row, workspace); this.summarize(); this.filter();
      this.root.dispatchEvent(new CustomEvent('uam:changed', {bubbles: true, detail: {workspace, key: row.dataset.accessRow}}));
    }
    change(input) {
      const row = input.closest('[data-access-row]'), workspace = input.dataset.accessWorkspace;
      if (!row || !this.editing || !this.writable(workspace, row) || this.busy) return;
      const {view, edit} = this.controls(row, workspace);
      edit.indeterminate = false;
      if (edit.checked) view.checked = true;
      this.record(row, workspace, edit.checked ? 'edit' : view.checked ? 'view' : 'none');
    }
    setEditing(value) {
      this.editing = !!value; this.root.dataset.editing = value ? '1' : '0';
      this.root.querySelector('[data-access-bulk-bar]').hidden = !value;
      this.rows.forEach(row => WORKSPACES.forEach(workspace => this.syncRow(row, workspace)));
      this.root.querySelectorAll('[data-access-bulk]').forEach(button => { button.disabled = this.busy || !value || !this.writable(button.dataset.workspace); });
    }
    setBusy(value) {
      this.busy = !!value;
      this.setEditing(this.editing);
      this.root.querySelectorAll('[data-access-refresh],[data-access-retry]').forEach(button => { button.disabled = this.busy; });
    }
    setRoleProtected(value) {
      this.roleProtected = !!value;
      this.setEditing(this.editing);
      this.updateAdminNote();
    }
    updateAdminNote() {
      const note = this.root.querySelector('[data-access-admin-note]');
      note.hidden = !this.roleProtected && !this.snapshot.protected_admin;
      note.textContent = this.snapshot.protected_admin
        ? this.roleProtected ? 'Administrator role access remains protected. Stock Adjustment and Sierra Life Quarantine can be assigned separately.' : 'Save the Administrator role change before editing ordinary submodule grants. Existing saved grants remain preserved.'
        : 'Administrator is selected. Save Access to apply this role. Ordinary submodule editing is paused and existing saved grants remain preserved.';
    }
    invalidateOperation() { this.operationKey = null; }
    payload() {
      this.operationKey ||= uuid();
      return {review_token: this.snapshot.review_token, operation_key: this.operationKey, changes: clone(this.changes)};
    }
    isDirty() { return WORKSPACES.some(workspace => Object.keys(this.changes[workspace]).length); }
    catalogSignature(catalog) {
      return JSON.stringify((catalog || []).map(group => [group.key, group.label, (group.rows || []).map(row => [row.key, row.label, ...WORKSPACES.map(workspace => row[workspace]?.id || null)])]));
    }
    renderCatalog(catalog) {
      const element = (tag, className, text) => {
        const result = document.createElement(tag);
        if (className) result.className = className;
        if (text !== undefined) result.textContent = text;
        return result;
      };
      const fragment = document.createDocumentFragment(), prefix = this.root.id;
      (catalog || []).forEach(group => {
        const heading = element('tr', 'uam-group'); heading.id = `${prefix}-group-${group.key}`; heading.dataset.accessGroup = group.key;
        const title = element('th', '', group.label); title.colSpan = 5; title.scope = 'rowgroup'; heading.appendChild(title); fragment.appendChild(heading);
        (group.rows || []).forEach(definition => {
          const row = element('tr'); row.id = `${prefix}-row-${definition.key}`;
          row.dataset.accessRow = definition.key; row.dataset.accessGroupKey = group.key;
          row.dataset.accessSearchText = `${group.label} ${definition.label}`.toLocaleLowerCase();
          const name = element('th'); name.scope = 'row'; name.appendChild(element('span', 'uam-submodule-name', definition.label));
          const flags = element('span', 'uam-review-flags');
          WORKSPACES.forEach(workspace => {
            const flag = element('span', 'uam-review-flag', `${workspace === 'healthcare' ? 'Healthcare' : 'Life'} review`);
            flag.id = `${prefix}-${workspace}-review-${definition.key}`; flag.dataset.accessReview = workspace; flag.hidden = true;
            flag.title = 'Existing activity permissions remain unchanged until you choose View, Edit or No access.'; flags.appendChild(flag);
          });
          name.appendChild(flags); row.appendChild(name);
          WORKSPACES.forEach(workspace => ['view', 'edit'].forEach(capability => {
            const cell = element('td', 'uam-permission-cell' + (workspace === 'life' && capability === 'view' ? ' uam-life-boundary' : ''));
            if (definition[workspace]) {
              const label = element('label', 'uam-checkbox'), input = element('input');
              input.id = `${prefix}-${workspace}-${capability}-${definition.key}`; input.type = 'checkbox';
              input.dataset.accessWorkspace = workspace; input.dataset.capability = capability; input.dataset.definitionId = String(definition[workspace].id);
              const caption = capability === 'view' ? 'View' : 'Edit'; input.setAttribute('aria-label', `${LABELS[workspace]} ${caption} — ${definition.label}`);
              label.append(input, element('span', 'sr-only', caption)); cell.appendChild(label);
            }
            row.appendChild(cell);
          }));
          fragment.appendChild(row);
        });
      });
      const empty = element('tr', 'uam-empty'); empty.id = prefix + '-no-results'; empty.dataset.accessNoResults = ''; empty.hidden = true;
      const message = element('td', '', 'No submodules match these filters. Your selections are preserved.'); message.colSpan = 5; empty.appendChild(message); fragment.appendChild(empty);
      this.root.querySelector('tbody').replaceChildren(fragment);
      this.rows = Array.from(this.root.querySelectorAll('[data-access-row]'));
    }
    applySnapshot(snapshot, {preserveRejected = false} = {}) {
      if (!snapshot || !snapshot.workspaces) throw new Error('The saved permission snapshot is unavailable. Refresh Saved Access before continuing.');
      const scroller = this.root.querySelector('.uam-table-wrap'), scrollTop = scroller.scrollTop;
      if (this.catalogSignature(this.snapshot.catalog) !== this.catalogSignature(snapshot.catalog)) this.renderCatalog(snapshot.catalog);
      this.snapshot = clone(snapshot); this.changes = {healthcare: {}, life: {}}; this.operationKey = null;
      if (preserveRejected && this.state('life').status === 'FAILED') {
        const requested = this.state('life').rejected_changes || {};
        this.rows.forEach(row => {
          const key = row.dataset.accessRow, level = requested[key], base = this.baseLevel(row, 'life');
          if (this.controls(row, 'life').view && ['none','view','edit'].includes(level) && (base.mixed || base.level !== level)) this.changes.life[key] = level;
        });
      }
      this.updateAdminNote();
      this.setEditing(this.editing); this.summarize(); this.filter();
      WORKSPACES.forEach(workspace => {
        const state = this.state(workspace), status = this.root.querySelector(`[data-access-status="${workspace}"]`);
        const statusName = String(state.status || '').toLowerCase();
        status.textContent = state.error || state.message || (state.status ? String(state.status).toLowerCase().replaceAll('_', ' ').replace(/\b\w/g, letter => letter.toUpperCase()) : '');
        if (workspace === 'life' && preserveRejected && state.status === 'FAILED' && Object.keys(this.changes.life).length) status.textContent += ' Your requested selections are retained as an unsaved draft.';
        status.classList.toggle('is-pending', /pending|queued|sending/.test(statusName));
        status.classList.toggle('is-error', !!state.error || /failed|unavailable|conflict/.test(statusName));
        const retry = this.root.querySelector(`[data-access-retry="${workspace}"]`);
        retry.hidden = !state.retryable; retry.disabled = this.busy;
      });
      scroller.scrollTop = scrollTop;
    }
    markUnverified(eventId, message) {
      const state = this.snapshot.workspaces.life;
      if (eventId) {
        state.status = 'PENDING'; state.retryable = true; state.pending_operation_id = eventId;
        state.writable = false;
        const retry = this.root.querySelector('[data-access-retry="life"]'); retry.hidden = false;
      }
      const status = this.root.querySelector('[data-access-status="life"]');
      status.textContent = message || 'The access result is unverified. Reload Saved Access.'; status.classList.add('is-pending');
      this.setEditing(this.editing);
    }
    reset() { this.applySnapshot(this.snapshot); }
    summarize() {
      let mixed = false;
      WORKSPACES.forEach(workspace => {
        let enabled = 0;
        this.rows.forEach(row => {
          if (!this.controls(row, workspace).view) return;
          const level = this.currentLevel(row, workspace);
          if (level.level !== 'none' || level.view || level.edit || level.mixed) enabled++;
          mixed ||= !!level.mixed;
        });
        this.root.querySelector(`[data-access-count="${workspace}"]`).textContent = `${enabled} submodule${enabled === 1 ? '' : 's'} enabled`;
      });
      this.root.querySelector('[data-access-legacy-help]').hidden = !mixed;
    }
    filter(apply = false) {
      if (apply || !this.appliedFilters?.workspace) this.appliedFilters = {
        query:this.root.querySelector('[data-access-search]').value.trim().toLocaleLowerCase(),
        workspace:this.root.querySelector('[data-access-workspace-filter]').value,
        grant:this.root.querySelector('[data-access-grant-filter]').value
      };
      const {query,workspace,grant} = this.appliedFilters;
      const scopes = workspace === 'all' ? WORKSPACES : [workspace];
      const visibleGroups = new Set(); let visible = 0;
      this.rows.forEach(row => {
        const available = scopes.filter(scope => !!this.controls(row, scope).view);
        const levels = available.map(scope => this.currentLevel(row, scope));
        const enabled = level => level.level !== 'none' || level.view || level.edit || level.mixed;
        const accessMatches = grant === 'all' || (grant === 'granted' && levels.some(enabled)) || (grant === 'none' && levels.length > 0 && levels.every(level => !enabled(level))) || (grant === 'review' && levels.some(level => level.mixed));
        row.hidden = !available.length || !accessMatches || !row.dataset.accessSearchText.includes(query);
        if (!row.hidden) { visible++; visibleGroups.add(row.dataset.accessGroupKey); }
      });
      this.root.querySelectorAll('[data-access-group]').forEach(row => { row.hidden = !visibleGroups.has(row.dataset.accessGroup); });
      this.root.querySelector('[data-access-no-results]').hidden = visible !== 0;
    }
    confirm(title, message, action, label = 'Apply Changes') {
      this.confirmAction = action;
      this.root.querySelector('[data-access-confirm-title]').textContent = title;
      this.root.querySelector('[data-access-confirm-message]').textContent = message;
      this.root.querySelector('[data-access-confirm]').textContent = label;
      this.dialog.returnValue = ''; this.dialog.showModal();
    }
    requestBulk(workspace, mode) {
      if (!this.editing || !this.writable(workspace) || this.busy) return;
      const rows = this.rows.filter(row => !!this.controls(row, workspace).view && this.writable(workspace, row));
      const action = mode === 'clear' ? 'Clear access to' : mode === 'edit' ? 'Grant Edit access to' : 'Grant View access to';
      this.confirm(`${LABELS[workspace]} — ${mode === 'clear' ? 'Clear All' : mode === 'edit' ? 'Edit All' : 'View All'}`, `${action} all ${rows.length} available submodules in ${LABELS[workspace]}, including rows hidden by the current filter? The other workspace will remain unchanged. These changes are saved only when you select Save Access.`, () => {
        rows.forEach(row => {
          const current = this.currentLevel(row, workspace);
          const level = mode === 'clear' ? 'none' : mode === 'edit' || current.edit ? 'edit' : 'view';
          const base = this.baseLevel(row, workspace);
          if (!base.mixed && base.level === level) delete this.changes[workspace][row.dataset.accessRow];
          else this.changes[workspace][row.dataset.accessRow] = level;
          this.syncRow(row, workspace);
        });
        this.invalidateOperation(); this.summarize(); this.filter();
        this.root.dispatchEvent(new CustomEvent('uam:changed', {bubbles: true, detail: {workspace, bulk: mode}}));
      });
    }
  }
  document.querySelectorAll('[data-access-matrix]').forEach(root => {
    if (!controllers.has(root.id)) controllers.set(root.id, new AccessMatrix(root));
  });
  window.ApexAccessMatrix = {get: id => controllers.get(typeof id === 'string' ? id : id?.id)};
})();
