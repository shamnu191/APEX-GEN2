/* UI-only anchoring. Keep nodes in their original DOM: delegated handlers, theme
 * inheritance and forms continue to work. No requests or preference storage. */
(() => {
  'use strict';
  if (!document.body.classList.contains('apex-ref-ui')) return;
  const known = new Map(), open = new Set(), bindings = new WeakMap();
  const explicit = {
    moduleLauncherPopover: '#moduleLauncherButton', notificationPanel: '#notificationBell',
    refModuleSearchResults: '.ref-search-field', invoiceColumnsPanel: '#invoiceColumnsButton',
    invoiceFilterColumnsPanel: '#invoiceFilterColumnsButton',
    opsColumnsPanel: '#opsColumnsButton', opsExportPanel: '#opsExportButton',
    opsBookingColumnsPanel: '#opsBookingColumnsButton'
  };
  const selector = Object.keys(explicit).map(id => '#' + id).concat(['.lookup-results','.hospital-lookup-results']).join(',');
  let pending = false;
  const style = (el, name, value) => { if (el.style.getPropertyValue(name) !== value) el.style.setProperty(name, value); };
  const anchorFor = el => {
    if (bindings.has(el)) return bindings.get(el).anchor;
    if (explicit[el.id]) return document.querySelector(explicit[el.id]);
    // A portal has no field in its parent. Never guess a page-wide control.
    const parent = el.parentElement;
    if (!parent || parent === document.body || parent === document.documentElement) return null;
    return parent.querySelector('input:not([type="hidden"]),select,button');
  };
  const wanted = (el, anchor) => !el.hidden && el.style.display !== 'none' && !el.classList.contains('hidden') &&
    !!anchor?.getClientRects().length &&
    (!anchor.closest('.erp-modal') || anchor.closest('.erp-modal').classList.contains('open')) &&
    (!anchor.closest('dialog') || anchor.closest('dialog').open);
  const hideLayer = el => { if (typeof el.showPopover === 'function' && el.matches(':popover-open')) el.hidePopover(); open.delete(el); };
  const dismiss = (el, anchor) => {
    el.hidden = true; hideLayer(el); anchor?.setAttribute('aria-expanded', 'false');
    el.dispatchEvent(new Event('workspace-overlay-dismiss'));
  };
  const anchorVisible = (anchor, rect) => {
    const visible = {left:0, top:0, right:innerWidth, bottom:innerHeight};
    for (let parent = anchor.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      const css = getComputedStyle(parent), box = parent.getBoundingClientRect();
      if (/auto|scroll|hidden|clip/.test(css.overflowX)) {
        visible.left = Math.max(visible.left, box.left); visible.right = Math.min(visible.right, box.right);
      }
      if (/auto|scroll|hidden|clip/.test(css.overflowY)) {
        visible.top = Math.max(visible.top, box.top); visible.bottom = Math.min(visible.bottom, box.bottom);
      }
    }
    return rect.bottom > visible.top && rect.top < visible.bottom && rect.right > visible.left && rect.left < visible.right;
  };
  const position = (el, anchor) => {
    const rect = anchor.getBoundingClientRect(), gutter = 10, gap = 6, options = bindings.get(el) || {};
    if (!anchorVisible(anchor, rect)) {dismiss(el, anchor); return;}
    const lookup = !explicit[el.id];
    const targetWidth = el.id === 'moduleLauncherPopover' ? 480 : el.id === 'notificationPanel' ? 390 :
      explicit[el.id] && /^(invoice|ops)/.test(el.id) ? 340 :
      options.width || (options.matchWidth ? rect.width : Math.max(rect.width, el.id === 'refModuleSearchResults' ? 350 : 240));
    const width = Math.min(targetWidth, innerWidth - gutter * 2);
    const rightAlign = ['notificationPanel','invoiceColumnsPanel','invoiceFilterColumnsPanel','opsColumnsPanel','opsExportPanel','opsBookingColumnsPanel'].includes(el.id);
    const left = Math.max(gutter, Math.min(innerWidth - width - gutter, rightAlign ? rect.right - width : rect.left));
    const below = innerHeight - rect.bottom - gap - gutter, above = rect.top - gap - gutter;
    const limit = options.maxHeight || (lookup ? 320 : innerHeight);
    const desired = Math.min(limit, el.scrollHeight || 180);
    const upward = lookup && below < Math.min(180, desired) && above > below;
    const available = Math.max(0, Math.min(limit, upward ? above : below));
    // Individual sides avoid an inset reset that repeatedly triggers our observer.
    style(el, 'width', width + 'px');style(el, 'min-width', '0px');
    style(el, 'left', left + 'px');style(el, 'right', 'auto');
    style(el, '--flyout-available', available + 'px');style(el, 'max-height', available + 'px');
    if (upward) {style(el,'top','auto');style(el,'bottom',Math.max(gutter, innerHeight - rect.top + 6) + 'px');}
    else {style(el,'bottom','auto');style(el,'top',Math.max(gutter,rect.bottom + 6) + 'px');}
  };
  const sync = () => {
    pending = false;
    for (const [el, previousAnchor] of known) {
      if (!el.isConnected) {known.delete(el);open.delete(el);continue;}
      const anchor = anchorFor(el);
      if (anchor !== previousAnchor) {known.set(el, anchor);if (anchor) resizeObserver?.observe(anchor);}
      if (!wanted(el, anchor)) {
        if (open.has(el) && !el.hidden) dismiss(el, anchor);else hideLayer(el);
        continue;
      }
      // Both relative and static result panels are intentional inline layouts
      // (for example Supplier Master and Hospital Codes with their own pagers).
      if (!explicit[el.id] && !bindings.has(el) && !el.classList.contains('workspace-flyout') &&
          ['relative','static'].includes(getComputedStyle(el).position)) continue;
      if (!el.classList.contains('workspace-flyout')) el.classList.add('workspace-flyout');
      position(el, anchor);
      if (!wanted(el, anchor)) continue;
      if (typeof el.showPopover === 'function') {
        if (!el.hasAttribute('popover')) el.setAttribute('popover','manual');
        if (!el.matches(':popover-open')) {try {el.showPopover();} catch (_) {/* fixed fallback */}}
      }
      open.add(el);
    }
  };
  const schedule = () => {if (!pending) {pending = true;requestAnimationFrame(sync);}};
  const resizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
  const register = el => {
    if (known.has(el)) return;
    const anchor = anchorFor(el);if (!anchor) return;
    known.set(el,anchor);resizeObserver?.observe(anchor);
    new MutationObserver(schedule).observe(el,{attributes:true,attributeFilter:['hidden','class','style'],childList:true});
  };
  // Explicit portal binding follows the active field. Pickers retain ownership
  // of visibility, selection, requests and keyboard events; no nodes are moved.
  window.ApexWorkspaceOverlays = Object.freeze({
    bind(el, anchor, options = {}) {
      if (!(el instanceof HTMLElement) || !(anchor instanceof HTMLElement)) return;
      bindings.set(el, {...options, anchor});register(el);resizeObserver?.observe(anchor);schedule();
    },
    refresh: schedule
  });
  // Filter disclosures use the same viewport/top-layer positioning as lookups.
  // Keep every control in its original form and retain native details semantics.
  const filterDisclosures = '.select-filters-picker,.ar-filter-options,.item-cycle-options';
  const disclosures = new WeakSet();
  const registerDisclosure = details => {
    if (disclosures.has(details)) return;
    const anchor=details.querySelector(':scope>summary'),panel=details.querySelector(':scope>div');
    if (!anchor || !panel) return;
    disclosures.add(details);
    const syncDisclosure=()=>{panel.hidden=!details.open;anchor.setAttribute('aria-expanded',String(details.open));schedule();};
    syncDisclosure();
    window.ApexWorkspaceOverlays.bind(panel,anchor,{width:details.matches('.ar-filter-options')?400:details.matches('.item-cycle-options')?350:280,maxHeight:420});
    details.addEventListener('toggle',syncDisclosure);
    panel.addEventListener('workspace-overlay-dismiss',()=>{details.open=false;});
    document.addEventListener('click',event=>{if(details.open&&!details.contains(event.target)){details.open=false;syncDisclosure();}});
    document.addEventListener('keydown',event=>{
      if(event.key!=='Escape'||event.defaultPrevented||!details.open)return;
      if(details.querySelector('details[open]'))return; // close the innermost disclosure first
      event.preventDefault();details.open=false;syncDisclosure();anchor.focus();
    });
  };
  const discover = root => {
    if(root.matches?.(selector))register(root);root.querySelectorAll?.(selector).forEach(register);
    if(root.matches?.(filterDisclosures))registerDisclosure(root);root.querySelectorAll?.(filterDisclosures).forEach(registerDisclosure);
  };
  discover(document);
  new MutationObserver(records => {
    for(const record of records){
      if(record.type === 'childList') record.addedNodes.forEach(n => {if(n instanceof HTMLElement)discover(n);});
      else if(record.target.matches?.('.erp-modal.open')){
        // Unrelated popovers must never remain interactive above a modal backdrop.
        for(const el of open) {
          const anchor = anchorFor(el);
          if(!record.target.contains(el) && !record.target.contains(anchor)) dismiss(el,anchor);
        }
      }
    }
    schedule();
  }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class']});
  document.addEventListener('scroll',()=>{if(open.size)schedule();}, {capture:true,passive:true});
  window.addEventListener('resize',schedule,{passive:true});
  // Let each module own Escape/close semantics; merely synchronize its visibility.
  schedule();
})();
