(() => {
  const wrap = document.getElementById('moduleLauncherWrap');
  const button = document.getElementById('moduleLauncherButton');
  const popover = document.getElementById('moduleLauncherPopover');
  if (wrap && button && popover) {
    const setOpen = (open, { restoreFocus = false } = {}) => {
      popover.hidden = !open;
      button.setAttribute('aria-expanded', open ? 'true' : 'false');
      wrap.classList.toggle('open', open);
      if (open) {
        requestAnimationFrame(() => popover.querySelector('[role="menuitem"]')?.focus({ preventScroll: true }));
      } else if (restoreFocus) {
        button.focus({ preventScroll: true });
      }
    };
    const isOpen = () => !popover.hidden;
    button.addEventListener('click', () => setOpen(!isOpen()));
    document.addEventListener('pointerdown', (event) => {
      if (isOpen() && !wrap.contains(event.target)) setOpen(false);
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && isOpen()) {
        event.preventDefault();
        setOpen(false, { restoreFocus: true });
      }
    });
    popover.addEventListener('click', (event) => {
      if (event.target.closest('a')) setOpen(false);
    });
  }

  document.querySelectorAll('[data-sidebar-expander]').forEach(button => {
    const panel = document.getElementById(button.getAttribute('aria-controls') || '');
    if (!panel) return;
    button.addEventListener('click', () => {
      const open = button.getAttribute('aria-expanded') !== 'true';
      button.setAttribute('aria-expanded', String(open));
      panel.hidden = !open;
    });
  });

  const search = document.getElementById('moduleSearchInput');
  const cards = Array.from(document.querySelectorAll('[data-module-card]'));
  const sections = Array.from(document.querySelectorAll('[data-module-section]'));
  const empty = document.getElementById('modulesFilterEmpty');
  if (search && cards.length) {
    const filter = () => {
      const term = String(search.value || '').trim().toLocaleLowerCase();
      let visible = 0;
      cards.forEach((card) => {
        const match = !term || String(card.dataset.search || '').includes(term);
        card.hidden = !match;
        if (match) visible += 1;
      });
      sections.forEach((section) => {
        const hasVisibleCard = Array.from(section.querySelectorAll('[data-module-card]')).some((card) => !card.hidden);
        section.hidden = !hasVisibleCard;
      });
      if (empty) empty.hidden = visible !== 0;
    };
    search.addEventListener('input', filter);
  }


  const quickForm = document.getElementById('quickModulePreferenceForm');
  const quickList = document.getElementById('quickModuleList');
  const selectedList = document.getElementById('quickModuleSelectedOrder');
  const quickCount = document.getElementById('quickModuleCount');
  const quickMessage = document.getElementById('quickModuleMessage');
  const quickSearch = document.getElementById('quickModuleSearch');
  const quickFilterEmpty = document.getElementById('quickModuleFilterEmpty');
  const quickLimitInput = document.getElementById('quickModuleLimit');
  const quickSelectedEmpty = document.getElementById('quickSelectedEmpty');
  if (quickForm && quickList && selectedList && quickLimitInput) {
    const authorizedCount = Math.max(1, Number(quickForm.dataset.authorizedCount || quickLimitInput.max || 1));
    const optionRows = () => Array.from(quickList.querySelectorAll('[data-quick-module-row]'));
    const selectedRows = () => Array.from(selectedList.querySelectorAll('[data-selected-key]'));
    const selectedKeys = () => selectedRows().map(row => String(row.dataset.selectedKey || ''));
    const currentLimit = () => Math.max(1, Math.min(authorizedCount, Number(quickLimitInput.value || 1)));
    const showQuickMessage = (text, tone = 'error') => {
      if (!quickMessage) return;
      quickMessage.hidden = !text;
      quickMessage.textContent = text || '';
      quickMessage.dataset.tone = tone;
    };

    const escapeQuickHtml = value => String(value).replace(/[&<>"']/g, ch => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]));
    const selectedRowHtml = option => {
      const key = String(option.dataset.destinationKey || '');
      const name = String(option.dataset.destinationName || 'Module');
      const parent = String(option.dataset.destinationParent || '');
      const kind = String(option.dataset.destinationKind || 'module');
      const icon = option.querySelector('.quick-module-option-icon')?.innerHTML || '';
      const suffix = kind === 'submodule' ? ' · Direct page' : ' · Main module';
      const safeKey = escapeQuickHtml(key);
      const safeName = escapeQuickHtml(name);
      const safeParent = escapeQuickHtml(parent);
      return `<div class="quick-selected-row" data-selected-key="${safeKey}" draggable="true">
        <input type="hidden" name="quick_module_key" value="${safeKey}">
        <button type="button" class="quick-drag-handle" data-quick-drag aria-label="Drag ${safeName} to reorder">⋮⋮</button>
        <span class="quick-module-option-icon">${icon}</span>
        <span class="quick-selected-copy"><strong>${safeName}</strong><small>${safeParent}${suffix}</small></span>
        <span class="quick-module-order-controls">
          <button type="button" class="btn btn-ghost btn-small" data-quick-module-up aria-label="Move ${safeName} up">↑</button>
          <button type="button" class="btn btn-ghost btn-small" data-quick-module-down aria-label="Move ${safeName} down">↓</button>
          <button type="button" class="btn btn-ghost btn-small" data-quick-module-remove aria-label="Remove ${safeName}">Remove</button>
        </span>
      </div>`;
    };

    const syncQuickModules = () => {
      const keys = new Set(selectedKeys());
      const limit = currentLimit();
      quickLimitInput.value = String(limit);
      if (quickCount) quickCount.textContent = `${keys.size} selected · max ${limit}`;
      if (quickSelectedEmpty) quickSelectedEmpty.hidden = keys.size !== 0;
      optionRows().forEach(row => {
        const key = String(row.dataset.destinationKey || '');
        const checkbox = row.querySelector('input[name="quick_module_choice"]');
        if (checkbox) checkbox.checked = keys.has(key);
        row.classList.toggle('selected', keys.has(key));
      });
      selectedRows().forEach((row, index, rows) => {
        const up = row.querySelector('[data-quick-module-up]');
        const down = row.querySelector('[data-quick-module-down]');
        if (up) up.disabled = index === 0;
        if (down) down.disabled = index === rows.length - 1;
      });
      if (keys.size > limit) showQuickMessage(`You have ${keys.size} selected. Reduce the selection to ${limit} before saving.`);
      else showQuickMessage('', 'info');
    };

    quickList.addEventListener('change', event => {
      const checkbox = event.target.closest('input[name="quick_module_choice"]');
      if (!checkbox) return;
      const option = checkbox.closest('[data-quick-module-row]');
      const key = String(option?.dataset.destinationKey || '');
      const existing = selectedList.querySelector(`[data-selected-key="${CSS.escape(key)}"]`);
      if (checkbox.checked) {
        if (!existing && selectedRows().length >= currentLimit()) {
          checkbox.checked = false;
          showQuickMessage(`Your current display count is ${currentLimit()}. Increase it or remove another shortcut first.`);
          syncQuickModules();
          return;
        }
        if (!existing && option) selectedList.insertAdjacentHTML('beforeend', selectedRowHtml(option));
      } else if (existing) existing.remove();
      syncQuickModules();
    });

    selectedList.addEventListener('click', event => {
      const button = event.target.closest('[data-quick-module-up],[data-quick-module-down],[data-quick-module-remove]');
      if (!button) return;
      const row = button.closest('[data-selected-key]');
      if (!row) return;
      if (button.matches('[data-quick-module-remove]')) {
        row.remove(); syncQuickModules(); return;
      }
      const rows = selectedRows();
      const index = rows.indexOf(row);
      if (button.matches('[data-quick-module-up]') && index > 0) selectedList.insertBefore(row, rows[index - 1]);
      else if (button.matches('[data-quick-module-down]') && index >= 0 && index < rows.length - 1) rows[index + 1].after(row);
      syncQuickModules();
    });

    let draggedQuick = null;
    selectedList.addEventListener('dragstart', event => {
      const row = event.target.closest('[data-selected-key]');
      if (!row) return;
      draggedQuick = row;
      row.classList.add('is-dragging');
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', String(row.dataset.selectedKey || ''));
    });
    selectedList.addEventListener('dragover', event => {
      if (!draggedQuick) return;
      const target = event.target.closest('[data-selected-key]');
      if (!target || target === draggedQuick) return;
      event.preventDefault();
      const rect = target.getBoundingClientRect();
      if (event.clientY < rect.top + rect.height / 2) selectedList.insertBefore(draggedQuick, target);
      else target.after(draggedQuick);
      syncQuickModules();
    });
    selectedList.addEventListener('drop', event => { if (draggedQuick) event.preventDefault(); });
    selectedList.addEventListener('dragend', () => {
      draggedQuick?.classList.remove('is-dragging'); draggedQuick = null; syncQuickModules();
    });

    if (quickSearch) {
      const filterQuickDestinations = () => {
        const term = String(quickSearch.value || '').trim().toLocaleLowerCase();
        let visible = 0;
        optionRows().forEach(row => {
          const match = !term || String(row.dataset.search || '').includes(term);
          row.hidden = !match; if (match) visible += 1;
        });
        quickList.querySelectorAll('[data-quick-module-group]').forEach(group => {
          group.hidden = !Array.from(group.querySelectorAll('[data-quick-module-row]')).some(row => !row.hidden);
        });
        if (quickFilterEmpty) quickFilterEmpty.hidden = visible !== 0;
      };
      quickSearch.addEventListener('input', filterQuickDestinations);
    }

    quickForm.querySelectorAll('[data-quick-limit-preset]').forEach(button => {
      button.addEventListener('click', () => { quickLimitInput.value = String(button.dataset.quickLimitPreset || '5'); syncQuickModules(); });
    });
    quickLimitInput.addEventListener('change', syncQuickModules);
    quickLimitInput.addEventListener('blur', syncQuickModules);

    quickForm.addEventListener('submit', event => {
      const count = selectedRows().length;
      const limit = currentLimit();
      if (count < 1 || count > limit) {
        event.preventDefault();
        showQuickMessage(count < 1 ? 'Choose at least one Quick Module.' : `Reduce the selected shortcuts to ${limit} before saving.`);
        quickMessage?.scrollIntoView({block:'nearest', behavior:'smooth'});
      }
    });
    syncQuickModules();
  }

})();
