(() => {
  'use strict';

  const picker = document.querySelector('[data-task-assignee-picker]');
  if (picker&&!picker.dataset.enterBound) {picker.dataset.enterBound='1';initAssigneePicker(picker);}

  function initAssigneePicker(picker) {
    const search = document.getElementById('taskAssigneeSearch');
    const results = document.getElementById('taskAssigneeResults');
    const chips = document.getElementById('taskAssigneeChips');
    const inputs = document.getElementById('taskAssigneeInputs');
    const count = document.getElementById('taskAssigneeSelected');
    const hint = document.getElementById('taskAssigneeHint');
    const errorBox = document.getElementById('taskAssigneeError');
    const mode = document.getElementById('taskAssignmentMode');
    const preview = document.getElementById('taskAssignmentPreview');
    const form = picker.closest('form');
    const submitButton = form.querySelector('button[type="submit"]');
    const resetButton = form.querySelector('button[type="reset"]');
    const originalSubmitText = submitButton.textContent;
    const maxAssignees = Number(picker.dataset.maxAssignees) || 100;
    const selected = new Map(), current = new Map();
    let controller = null, serial = 0, activeIndex = -1;
    let visibleRows = [], submitting = false;
    const label = row => row.display_name || row.username;
    const fullLabel = row => row.display_name && row.display_name !== row.username ? `${row.display_name} (${row.username})` : row.username;
    const action = () => mode ? mode.value : 'CREATE';
    const userRow = row => {
      // A rounded numeric BIGINT must never become a different selected user.
      if (!row || (typeof row.id !== 'string' && !Number.isSafeInteger(row.id)) || !/^[1-9]\d*$/.test(String(row.id)) || !row.username) {
        throw new Error('The user lookup returned an invalid user. Reload the page and try again.');
      }
      return {id:String(row.id), username:String(row.username), display_name:String(row.display_name || row.username)};
    };
    try {
      const initial = JSON.parse(document.getElementById('taskAssigneeData').textContent);
      (initial.current || []).map(userRow).forEach(row => current.set(row.id, row));
      (initial.selected || []).map(userRow).forEach(row => selected.set(row.id, row));
    } catch (_) {
      errorBox.textContent = 'Assigned users could not be loaded. Reload this page before saving.';
      errorBox.hidden = false;
      submitButton.disabled = true;
      return;
    }

    const clearError = () => {search.setCustomValidity('');errorBox.hidden = true;errorBox.textContent = '';};
    const showError = message => {
      search.focus();
      errorBox.textContent = message;errorBox.hidden = false;
      search.setCustomValidity(message);search.reportValidity();
    };
    const cancelLookup = () => {
      serial += 1;
      if (controller) controller.abort();controller = null;
      search.removeAttribute('aria-busy');
    };
    const close = () => {
      cancelLookup();results.hidden = true;results.replaceChildren();visibleRows = [];activeIndex = -1;
      search.setAttribute('aria-expanded', 'false');search.removeAttribute('aria-activedescendant');
    };
    const open = () => {
      window.ApexWorkspaceOverlays?.bind(results, search, {matchWidth:true, maxHeight:280});
      results.hidden = false;search.setAttribute('aria-expanded', 'true');
      window.ApexWorkspaceOverlays?.refresh();
    };
    const note = (message, isError = false) => {
      visibleRows = [];activeIndex = -1;search.removeAttribute('aria-activedescendant');
      const node = document.createElement('div');node.className = `task-user-lookup-note${isError ? ' is-error' : ''}`;
      node.setAttribute('role', 'status');node.textContent = message;results.replaceChildren(node);open();
    };
    const outcome = () => {
      if (action() === 'REPLACE' || action() === 'CREATE') return new Map(selected);
      const next = new Map(current);
      selected.forEach((row, id) => {if (action() === 'REMOVE') next.delete(id);else next.set(id, row);});
      return next;
    };
    const renderSelected = () => {
      chips.replaceChildren();inputs.replaceChildren();
      selected.forEach(row => {
        const chip = document.createElement('span');chip.className = 'task-assignee-chip';chip.dataset.userId = row.id;
        const copy = document.createElement('span');copy.className = 'task-assignee-chip-copy';
        const name = document.createElement('span');name.textContent = label(row);copy.appendChild(name);
        if (row.display_name !== row.username) {const username = document.createElement('small');username.textContent = row.username;copy.appendChild(username);}
        const remove = document.createElement('button');remove.type = 'button';remove.className = 'task-assignee-remove';remove.textContent = '×';
        remove.setAttribute('aria-label', `Remove ${fullLabel(row)} from selection`);
        remove.addEventListener('click', () => {selected.delete(row.id);close();clearError();renderSelected();search.focus();});
        chip.append(copy, remove);chips.appendChild(chip);
        const input = document.createElement('input');input.type = 'hidden';input.name = 'assigned_to_user_ids';input.value = row.id;inputs.appendChild(input);
      });
      count.textContent = selected.size ? `${selected.size} user${selected.size === 1 ? '' : 's'} selected` : 'No users selected';
      if (preview) preview.textContent = `Currently assigned: ${current.size}. After this ${action().toLowerCase()} action: ${outcome().size}. Changes are saved only after confirmation.`;
    };
    const choose = row => {
      if (submitting) return;
      if (action() !== 'REMOVE' && !outcome().has(row.id) && outcome().size >= maxAssignees) {
        close();showError(`A Task can have up to ${maxAssignees} assigned users. Remove a selected user before adding another.`);return;
      }
      selected.set(row.id, row);search.value = '';clearError();close();renderSelected();search.focus();
    };
    const activate = index => {
      if (!visibleRows.length) return;
      activeIndex = (index + visibleRows.length) % visibleRows.length;
      const options = [...results.querySelectorAll('[role="option"]')];
      options.forEach((option, n) => {option.classList.toggle('is-active', n === activeIndex);option.setAttribute('aria-selected', n === activeIndex ? 'true' : 'false');});
      search.setAttribute('aria-activedescendant', options[activeIndex].id);
      options[activeIndex].scrollIntoView({block:'nearest'});
    };
    const renderResults = rows => {
      const candidates = rows.map(userRow);
      visibleRows = candidates.filter(row => !selected.has(row.id) && !(action() === 'ADD' && current.has(row.id))).slice(0, 20);
      results.replaceChildren();activeIndex = -1;search.removeAttribute('aria-activedescendant');
      if (!visibleRows.length) {
        note(candidates.length ? 'Matching users are already selected or assigned.' : action() === 'REMOVE' ? 'No current assignees match this search.' : 'No active users match this search.');return;
      }
      visibleRows.forEach((row, index) => {
        const button = document.createElement('button');button.type = 'button';button.className = 'task-user-option';button.tabIndex = -1;
        button.id = `taskAssigneeOption${index}`;button.dataset.userId = row.id;button.setAttribute('role', 'option');button.setAttribute('aria-selected', 'false');
        const name = document.createElement('strong');name.textContent = label(row);
        const username = document.createElement('span');username.textContent = row.username;button.append(name, username);
        button.addEventListener('click', () => choose(row));results.appendChild(button);
      });
      open();
    };
    const isCurrent = (requestSerial, q, requestedAction) => serial === requestSerial && search.isConnected &&
      document.activeElement === search && search.value.trim() === q && action() === requestedAction && !submitting;
    const runLookup = async () => {
      cancelLookup();
      const q = search.value.trim(), requestedAction = action(), requestSerial = serial;
      if (requestedAction === 'REMOVE') {
        const folded = q.toLocaleLowerCase();
        renderResults([...current.values()].filter(row => `${row.display_name} ${row.username}`.toLocaleLowerCase().includes(folded)));return;
      }
      if (!q) {close();return;}
      controller = new AbortController();search.setAttribute('aria-busy', 'true');note('Searching active users…');
      try {
        const url = new URL(picker.dataset.lookupUrl, window.location.origin);url.searchParams.set('q', q);
        const response = await fetch(url, {credentials:'same-origin', headers:{Accept:'application/json'}, signal:controller.signal});
        if (!response.headers.get('content-type')?.includes('application/json')) {
          throw new Error(response.redirected || response.ok ? 'Your session may have expired. Sign in again, then reload this page.' : `Unable to load users (${response.status}). Reload the page and try again.`);
        }
        let data;
        try {data = await response.json();} catch (_) {throw new Error('The user lookup returned an invalid response. Please try again.');}
        if (!response.ok || data.ok === false) throw new Error(data.error || data.message || 'Unable to load users. Please try again.');
        if (!Array.isArray(data.results)) throw new Error('The user lookup returned an invalid response. Please try again.');
        if (isCurrent(requestSerial, q, requestedAction)) renderResults(data.results);
      } catch (error) {
        if (error.name !== 'AbortError' && isCurrent(requestSerial, q, requestedAction)) note(error.message || 'Unable to load users. Please try again.', true);
      } finally {
        if (serial === requestSerial) {controller = null;search.removeAttribute('aria-busy');}
      }
    };
    search.addEventListener('input', () => {close();clearError();});
    // Isolate the lookup from the task form even on mobile implicit submit.
    const lookup = document.createElement('form');
    lookup.id = 'taskAssigneeLookup';lookup.hidden = true;lookup.dataset.enterManaged='';
    document.body.appendChild(lookup);
    search.setAttribute('form',lookup.id);
    const searchOrSelect = () => {
      if (!results.hidden && activeIndex >= 0) choose(visibleRows[activeIndex]);else runLookup();
    };
    lookup.onsubmit = event => {event.preventDefault();searchOrSelect();};
    search.addEventListener('keydown', event => {
      if(event.isComposing)return;
      if (event.key === 'Escape') {event.preventDefault();close();}
      else if (event.key === 'Tab') close();
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!results.hidden && visibleRows.length) activate(activeIndex < 0 && event.key === 'ArrowUp' ? visibleRows.length - 1 : activeIndex + (event.key === 'ArrowDown' ? 1 : -1));
        // Arrows only navigate the last submitted results.
      } else if (event.key === 'Enter' || event.keyCode === 13) {
        event.preventDefault();event.stopPropagation();
        if(!event.repeat)searchOrSelect();
      }
    });
    search.addEventListener('blur', () => {window.setTimeout(() => {if (document.activeElement !== search && !results.contains(document.activeElement)) close();}, 0);});
    results.addEventListener('mousedown', event => event.preventDefault());
    results.addEventListener('workspace-overlay-dismiss', close);
    document.addEventListener('click', event => {if (event.target !== search && !results.contains(event.target)) close();});

    const resetSubmitState = () => {
      submitting = false;form.classList.remove('is-submitting');submitButton.disabled = false;submitButton.textContent = originalSubmitText;
      search.readOnly = false;if (mode) mode.disabled = false;if (resetButton) resetButton.disabled = false;
    };
    const setMode = () => {
      close();clearError();selected.clear();search.value = '';
      if (action() === 'REPLACE') current.forEach((row, id) => selected.set(id, row));
      const labels = {ADD:'Users to Add', REMOVE:'Users to Remove', REPLACE:'Complete Assignee Set'};
      const fieldLabel = picker.querySelector('label');const required = document.createElement('b');required.textContent = '*';
      fieldLabel.replaceChildren(document.createTextNode(`${labels[action()]} `), required);
      hint.textContent = action() === 'ADD' ? 'Add selected users; all current assignees stay.' : action() === 'REMOVE' ?
        'Select current assignees to remove. At least one assigned user must remain.' : 'These selected users become the complete assignee set. Remove chips or add users before confirming.';
      if (action() !== 'REMOVE') hint.textContent += ` Up to ${maxAssignees} assigned users.`;
      search.placeholder = action() === 'REMOVE' ? 'Search current assignees' : 'Search active users by name or username';renderSelected();
    };
    document.querySelector('[data-task-reassign-to]')?.addEventListener('click',()=>{
      if(submitting)return;
      mode.value='REPLACE';setMode();selected.clear();renderSelected();
      hint.textContent='Choose the new responsible user(s). These users replace all current assignees after confirmation.';
      search.focus();
    });
    if (mode) {
      mode.addEventListener('change', setMode);
      form.addEventListener('reset', () => window.setTimeout(() => {resetSubmitState();setMode();}, 0));
    }
    form.addEventListener('submit', async event => {
      if (submitting) {event.preventDefault();return;}
      clearError();
      if (!selected.size) {event.preventDefault();showError('Select at least one user.');return;}
      const next = outcome();
      if (!next.size) {event.preventDefault();showError('At least one assigned user must remain.');return;}
      if (!form.checkValidity()) {event.preventDefault();form.reportValidity();return;}
      if (!mode) {
        submitting = true;close();submitButton.disabled = true;submitButton.textContent = 'Creating Task…';return;
      }
      event.preventDefault();
      if (next.size === current.size && [...next.keys()].every(id => current.has(id))) {showError('The selected users match the current assignees. Change the selection or cancel.');return;}
      if (typeof window.erpConfirm !== 'function') {showError('Confirmation is unavailable. Reload this page and try again.');return;}
      close();submitting = true;form.classList.add('is-submitting');submitButton.disabled = true;resetButton.disabled = true;search.readOnly = true;mode.disabled = true;
      const title = action() === 'ADD' ? 'Confirm Adding Users' : action() === 'REMOVE' ? 'Confirm Removing Users' : 'Confirm Replacing Assignees';
      const message = action() === 'REPLACE' ? `Replace the complete assignee set with ${next.size} selected user${next.size === 1 ? '' : 's'}?` :
        `${action() === 'ADD' ? 'Add' : 'Remove'} ${selected.size} selected user${selected.size === 1 ? '' : 's'} ${action() === 'ADD' ? 'to' : 'from'} this Task?`;
      try {
        const confirmed = await window.erpConfirm({title, message,
          detail:`Current users: ${[...current.values()].map(fullLabel).join(', ')}. After saving: ${[...next.values()].map(fullLabel).join(', ')}. This Task keeps its shared status and conversation history.`,
          confirmText:'Confirm Reassignment', cancelText:'Cancel'});
        if (!confirmed) {resetSubmitState();return;}
        mode.disabled = false;submitButton.textContent = 'Saving assignees…';
        HTMLFormElement.prototype.submit.call(form);
      } catch (_) {resetSubmitState();showError('Confirmation could not be completed. Please try again.');}
    });
    window.addEventListener('pageshow', resetSubmitState);
    window.ApexWorkspaceOverlays?.bind(results, search, {matchWidth:true, maxHeight:280});
    renderSelected();
  }

  const replyForm = document.querySelector('.task-reply-form');
  if (replyForm) {
    const submitButton = replyForm.querySelector('button[type="submit"]');
    const originalText = submitButton ? submitButton.textContent : 'Send Reply';
    let submitting = false;
    const resetReplyState = () => {
      submitting = false;
      if (submitButton) { submitButton.disabled = false; submitButton.textContent = originalText; }
    };
    replyForm.addEventListener('submit', (event) => {
      if (submitting) {
        event.preventDefault();
        return;
      }
      if (!replyForm.checkValidity()) return;
      submitting = true;
      if (submitButton) {
        submitButton.disabled = true;
        submitButton.textContent = 'Sending...';
      }
    });
    window.addEventListener('pageshow', resetReplyState);
  }

  const bindStatusClasses=()=>document.querySelectorAll('[data-task-status-select]').forEach((select) => {
    if(select.dataset.statusClassBound)return;select.dataset.statusClassBound='1';
    const statusClasses = Array.from(select.options).map((option) => option.dataset.statusClass).filter(Boolean);
    const syncStatusClass = () => {
      statusClasses.forEach((name) => select.classList.remove(name));
      const selected = select.options[select.selectedIndex];
      if (selected?.dataset.statusClass) select.classList.add(selected.dataset.statusClass);
    };
    select.addEventListener('change', syncStatusClass);
    syncStatusClass();
  });
  bindStatusClasses();
  document.addEventListener('apex:results-updated',bindStatusClasses);
})();
