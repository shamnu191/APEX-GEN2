/* APEX reference UI: local navigation search, rail tooltips and modal focus management.
   No network requests, database changes, business state, or form interception. */
(() => {
  'use strict';
  if (!document.body.classList.contains('apex-ref-ui')) return;
  const root = document.getElementById('refModuleSearch');
  const input = document.getElementById('refModuleSearchInput');
  const panel = document.getElementById('refModuleSearchResults');
  if (root && input && panel) {
    const options = [...panel.querySelectorAll('[data-ref-search]')];
    const empty = panel.querySelector('.ref-search-empty');
    const count = document.getElementById('refSearchCount');
    const normalize = value => String(value || '').normalize('NFKC').toLocaleLowerCase().trim();
    const catalog = options.map(element => ({element, terms: normalize(element.dataset.refSearch)}));
    let visible = [];
    const close = (restoreFocus = false) => {
      // Focusing from a result triggers the input focus handler. Hide last.
      if (restoreFocus) input.focus({preventScroll: true});
      panel.hidden = true;
      input.setAttribute('aria-expanded', 'false');
    };
    const show = () => {
      const words = normalize(input.value).split(/\s+/).filter(Boolean);
      visible = [];
      for (const {element, terms} of catalog) {
        element.hidden = !words.every(word => terms.includes(word));
        if (!element.hidden) visible.push(element);
      }
      empty.hidden = visible.length !== 0;
      count.textContent = `${visible.length} ${visible.length === 1 ? 'page' : 'pages'}`;
      panel.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    };
    input.addEventListener('focus', show);
    input.addEventListener('input', show);
    root.addEventListener('keydown', event => {
      if (event.key === 'Escape') { event.preventDefault(); close(true); return; }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (panel.hidden) show();
        if (!visible.length) return;
        const current = visible.indexOf(document.activeElement);
        const next = event.key === 'ArrowDown' ? (current + 1) % visible.length : (current <= 0 ? visible.length - 1 : current - 1);
        visible[next].focus({preventScroll: true});
        visible[next].scrollIntoView({block: 'nearest'});
      } else if (event.key === 'Enter' && event.target === input) {
        event.preventDefault();
        if (visible[0]) visible[0].click();
      }
    });
    document.addEventListener('keydown', event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !document.querySelector('.erp-modal.open')) {
        event.preventDefault(); input.focus(); show();
      }
    });
    document.addEventListener('pointerdown', event => { if (!root.contains(event.target)) close(); }, {passive: true});
    root.addEventListener('focusout', () => { requestAnimationFrame(() => { if (!root.contains(document.activeElement)) close(); }); });
  }
  // Tooltip lives outside the scrolling rail, so its label cannot be clipped.
  const sidebar = document.getElementById('sidebar');
  if (sidebar) {
    const tip = document.createElement('span');
    tip.id = 'refRailTooltip'; tip.className = 'ref-rail-tooltip'; tip.hidden = true;
    tip.setAttribute('role', 'tooltip'); document.body.appendChild(tip);
    let active = null;
    const hide = () => {
      if (active) active.removeAttribute('aria-describedby');
      active = null; tip.hidden = true;
    };
    const show = event => {
      const link = event.target.closest('.nav-main[data-tooltip]');
      if (!link || !(document.body.classList.contains('sidebar-collapsed') || matchMedia('(max-width:820px)').matches)) return;
      hide(); active = link; tip.textContent = link.dataset.tooltip;
      const box = link.getBoundingClientRect();
      tip.style.left = `${box.right + 12}px`;
      tip.style.top = `${Math.min(innerHeight - 42, Math.max(8, box.top + (box.height - 34) / 2))}px`;
      link.setAttribute('aria-describedby', tip.id); tip.hidden = false;
    };
    sidebar.addEventListener('pointerover', show);
    sidebar.addEventListener('focusin', show);
    sidebar.addEventListener('pointerout', event => { if (active && !active.contains(event.relatedTarget)) hide(); });
    sidebar.addEventListener('focusout', hide);
    sidebar.addEventListener('click', hide);
    sidebar.querySelector('.nav-list')?.addEventListener('scroll', hide, {passive:true});
    window.addEventListener('resize', hide, {passive:true});
    document.addEventListener('keydown', event => { if (event.key === 'Escape') hide(); });
  }
  // Presentation-only keyboard management. Existing modules still own opening,
  // closing, Escape behavior, validation, submission and nested-modal ordering.
  const registeredDialogs = new WeakSet();
  const topDialog = () => [...document.querySelectorAll('.erp-modal.open')]
    .sort((a,b) => Number(a.dataset.modalOpenSequence || 0) - Number(b.dataset.modalOpenSequence || 0)).pop();
  const focusable = dialog => [...dialog.querySelectorAll('a[href],button,input:not([type="hidden"]),select,textarea,[tabindex]')]
    .filter(el => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
  const focusDialog = dialog => {
    if (!dialog || dialog.contains(document.activeElement)) return;
    const target = focusable(dialog)[0] || dialog.querySelector('.erp-modal-card');
    if (target) { if (target.tabIndex < 0) target.tabIndex = -1; target.focus({preventScroll:true}); }
  };
  const registerDialog = dialog => {
    if (registeredDialogs.has(dialog)) return;
    registeredDialogs.add(dialog);
    let wasOpen = dialog.classList.contains('open');
    let opener = null;
    new MutationObserver(() => {
      const isOpen = dialog.classList.contains('open');
      if (isOpen && !wasOpen) {
        opener = document.activeElement;
        requestAnimationFrame(() => { if (dialog === topDialog()) focusDialog(dialog); });
      } else if (!isOpen && wasOpen) {
        requestAnimationFrame(() => {
          const activeDialog = topDialog();
          if (activeDialog) focusDialog(activeDialog);
          else if (opener?.isConnected && opener.getClientRects().length) opener.focus({preventScroll:true});
        });
      }
      wasOpen = isOpen;
    }).observe(dialog,{attributes:true,attributeFilter:['class']});
  };
  document.querySelectorAll('.erp-modal').forEach(registerDialog);
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (!(node instanceof HTMLElement)) continue;
      if (node.matches('.erp-modal')) registerDialog(node);
      node.querySelectorAll('.erp-modal').forEach(registerDialog);
    }
  }).observe(document.body,{childList:true,subtree:true});
  document.addEventListener('keydown',event => {
    if (event.key !== 'Tab' || event.defaultPrevented) return;
    const dialog = topDialog(); if (!dialog) return;
    const controls = focusable(dialog);
    if (!controls.length) { event.preventDefault(); focusDialog(dialog); return; }
    const first=controls[0],last=controls[controls.length-1],active=document.activeElement;
    if (!dialog.contains(active)) { event.preventDefault(); (event.shiftKey?last:first).focus(); }
    else if (event.shiftKey && active===first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && active===last) { event.preventDefault(); first.focus(); }
  });
})();
