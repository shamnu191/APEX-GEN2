/* Aurora navigation: UI-only. Main modules always open their authorized hub URL. */
(() => {
  'use strict';
  if (!document.body.classList.contains('aurora-ui')) return;
  const trigger = document.getElementById('auroraLauncherTrigger');
  const dialog = document.getElementById('auroraLauncherDialog');
  const search = document.getElementById('auroraLauncherSearch');
  const closeButton = document.getElementById('auroraLauncherClose');
  const empty = document.getElementById('auroraLauncherEmpty');
  const count = document.getElementById('auroraLauncherCount');
  const normalize = value => String(value || '').normalize('NFKC').toLocaleLowerCase().trim();
  if (trigger && dialog && search && closeButton) {
    const items = [...dialog.querySelectorAll('[data-aurora-module]')];
    let opener = trigger;
    const controls = () => [...dialog.querySelectorAll('a[href],button,input')].filter(el => !el.disabled && el.getClientRects().length);
    const filter = () => {
      const terms = normalize(search.value).split(/\s+/).filter(Boolean);
      let matches = 0;
      items.forEach(item => { item.hidden = !terms.every(word => normalize(item.dataset.search).includes(word)); if (!item.hidden) matches += 1; });
      if (empty) empty.hidden = matches !== 0;
      if (count) count.textContent = `${matches} ${matches === 1 ? 'module' : 'modules'}`;
    };
    // Position only the modern launcher: its panel meets the curved shoulders
    // without moving the shared header, search, workspace switch, or profile.
    const positionLauncher = () => {
      if (!dialog.open || trigger.closest('[data-design="modern"]') === null) return;
      const shape = trigger.querySelector('.aurora-launcher-modern-shape');
      const header = trigger.closest('.topbar');
      if (!shape || !header) return;
      const buttonBounds = trigger.getBoundingClientRect();
      const shapeBounds = shape.getBoundingClientRect();
      const headerBounds = header.getBoundingClientRect();
      const viewportWidth = document.documentElement.clientWidth;
      const halfWidth = dialog.offsetWidth / 2;
      const margin = viewportWidth <= 620 ? 9 : 23;
      const center = Math.max(halfWidth + margin, Math.min(
        viewportWidth - halfWidth - margin,
        buttonBounds.left + buttonBounds.width / 2
      ));
      dialog.style.setProperty('--aurora-launcher-left', `${center}px`);
      dialog.style.setProperty('--aurora-launcher-top', `${Math.ceil(Math.max(shapeBounds.bottom, headerBounds.bottom))}px`);
    };
    const close = (restore = true) => {
      if (dialog.open) dialog.close();
      dialog.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
      if (restore && opener?.isConnected && opener.getClientRects().length) opener.focus({preventScroll: true});
    };
    const open = () => {
      if (dialog.open) return;
      if (typeof dialog.showModal !== 'function') {
        // Accessible progressive fallback: the existing authorized module page.
        const destination = dialog.querySelector('.aurora-launcher-foot a');
        if (destination) window.location.assign(destination.href);
        return;
      }
      opener = document.activeElement instanceof HTMLElement ? document.activeElement : trigger;
      for (const id of ['refModuleSearchResults', 'notificationPanel']) {
        const panel = document.getElementById(id);
        if (panel) { panel.hidden = true; panel.dispatchEvent(new Event('workspace-overlay-dismiss')); }
      }
      document.getElementById('refModuleSearchInput')?.setAttribute('aria-expanded', 'false');
      document.getElementById('notificationBell')?.setAttribute('aria-expanded', 'false');
      search.value = '';
      filter();
      dialog.hidden = false;
      dialog.showModal();
      trigger.setAttribute('aria-expanded', 'true');
      positionLauncher();
      search.focus({preventScroll: true});
    };
    trigger.addEventListener('click', () => dialog.open ? close() : open());
    closeButton.addEventListener('click', () => close());
    search.addEventListener('input', filter);
    search.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown') {
        const first = items.find(item => !item.hidden);
        if (first) {event.preventDefault(); first.focus();}
      } else if (event.key === 'Enter') {
        const first = items.find(item => !item.hidden);
        if (first) {event.preventDefault(); first.click();}
      }
    });
    dialog.addEventListener('cancel', event => {event.preventDefault(); close();});
    dialog.addEventListener('close', () => {if (!dialog.open) {dialog.hidden = true; trigger.setAttribute('aria-expanded', 'false');}});
    dialog.addEventListener('click', event => {
      if (event.target.closest('a[href]')) {close(false); return;}
      if (event.target !== dialog) return;
      const bounds = dialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) close();
    });
    dialog.addEventListener('keydown', event => {
      // Search inputs can consume Escape to clear their value before the native
      // dialog cancel event fires. One Escape always closes this launcher.
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      }
      if (event.key !== 'Tab') return;
      const available = controls();
      const first = available[0], last = available[available.length - 1];
      if (!first) {event.preventDefault(); return;}
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus();}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus();}
    });
    document.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !event.altKey && !event.isComposing) {
        event.preventDefault();
        // Existing module search also listens on document in bubble phase.
        event.stopImmediatePropagation();
        // Keep navigation from covering an active business form or native dialog.
        if (document.querySelector('.erp-modal.open, dialog[open]:not(#auroraLauncherDialog)')) return;
        dialog.open ? close() : open();
      }
    }, true);
    window.addEventListener('pageshow', () => close(false));
    window.addEventListener('resize', positionLauncher);
  }
  const hubSearch = document.getElementById('auroraHubSearch');
  if (hubSearch) {
    const cards = [...document.querySelectorAll('[data-aurora-submodule]')];
    const hubEmpty = document.getElementById('auroraHubEmpty');
    const hubCount = document.getElementById('auroraHubCount');
    const filterHub = () => {
      const terms = normalize(hubSearch.value).split(/\s+/).filter(Boolean);
      let matches = 0;
      cards.forEach(card => {card.hidden = !terms.every(word => normalize(card.dataset.search).includes(word)); if (!card.hidden) matches += 1;});
      if (hubEmpty) hubEmpty.hidden = matches !== 0;
      if (hubCount) hubCount.textContent = String(matches);
    };
    hubSearch.addEventListener('input', filterHub);
    document.querySelector('[data-aurora-clear-hub]')?.addEventListener('click', () => {hubSearch.value = ''; filterHub(); hubSearch.focus();});
  }
})();
