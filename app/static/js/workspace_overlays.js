/* UI-only anchoring. Keep nodes in their original DOM: delegated handlers, theme
 * inheritance and forms continue to work. No requests or preference storage. */
(() => {
  'use strict';
  if (!document.body.classList.contains('apex-ref-ui')) return;
  const known = new Map(), open = new Set();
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
  const anchorFor = el => explicit[el.id] ? document.querySelector(explicit[el.id]) :
    el.parentElement?.querySelector('input:not([type="hidden"]),select,button');
  const wanted = (el, anchor) => !el.hidden && el.style.display !== 'none' && !el.classList.contains('hidden') &&
    !!anchor?.getClientRects().length && (!el.closest('.erp-modal') || el.closest('.erp-modal').classList.contains('open'));
  const hideLayer = el => { if (typeof el.showPopover === 'function' && el.matches(':popover-open')) el.hidePopover(); open.delete(el); };
  const position = (el, anchor) => {
    const rect = anchor.getBoundingClientRect(), gutter = 10;
    if (rect.bottom < 0 || rect.top > innerHeight || rect.right < 0 || rect.left > innerWidth) { el.hidden = true; hideLayer(el); return; }
    const targetWidth = el.id === 'moduleLauncherPopover' ? 480 : el.id === 'notificationPanel' ? 390 :
      /^(invoice|ops)/.test(el.id) ? 340 : Math.max(rect.width, el.id === 'refModuleSearchResults' ? 350 : 240);
    const width = Math.min(targetWidth, innerWidth - gutter * 2);
    const rightAlign = ['notificationPanel','invoiceColumnsPanel','invoiceFilterColumnsPanel','opsColumnsPanel','opsExportPanel','opsBookingColumnsPanel'].includes(el.id);
    const left = Math.max(gutter, Math.min(innerWidth - width - gutter, rightAlign ? rect.right - width : rect.left));
    const below = innerHeight - rect.bottom - 16, above = rect.top - 16;
    const upward = !explicit[el.id] && below < 180 && above > below;
    const available = Math.max(70, upward ? above : below);
    style(el, 'inset', 'auto'); style(el, 'width', width + 'px');style(el, 'min-width', '0px');
    style(el, 'left', left + 'px');style(el, 'right', 'auto');
    style(el, '--flyout-available', available + 'px');style(el, 'max-height', available + 'px');
    if (upward) {style(el,'top','auto');style(el,'bottom',Math.max(gutter, innerHeight - rect.top + 6) + 'px');}
    else {style(el,'bottom','auto');style(el,'top',Math.max(gutter,rect.bottom + 6) + 'px');}
  };
  const sync = () => {
    pending = false;
    for (const [el, anchor] of known) {
      if (!el.isConnected) {known.delete(el);open.delete(el);continue;}
      if (!wanted(el, anchor)) {hideLayer(el);continue;}
      // Do not promote inline result lists which were deliberately not dropdowns.
      if (!explicit[el.id] && !el.classList.contains('workspace-flyout') && getComputedStyle(el).position === 'relative') continue;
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
  const register = el => {
    if (known.has(el)) return;
    const anchor = anchorFor(el);if (!anchor) return;
    known.set(el,anchor);
    new MutationObserver(schedule).observe(el,{attributes:true,attributeFilter:['hidden','class','style'],childList:true});
  };
  const discover = root => {if(root.matches?.(selector))register(root);root.querySelectorAll?.(selector).forEach(register);};
  discover(document);
  new MutationObserver(records => {
    for(const record of records){
      if(record.type === 'childList') record.addedNodes.forEach(n => {if(n instanceof HTMLElement)discover(n);});
      else if(record.target.matches?.('.erp-modal.open')){
        // Unrelated popovers must never remain interactive above a modal backdrop.
        for(const el of open) if(!record.target.contains(el)){el.hidden=true;hideLayer(el);known.get(el)?.setAttribute('aria-expanded','false');}
      }
    }
    schedule();
  }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class']});
  document.addEventListener('scroll',()=>{if(open.size)schedule();}, {capture:true,passive:true});
  window.addEventListener('resize',schedule,{passive:true});
  // Let each module own Escape/close semantics; merely synchronize its visibility.
  schedule();
})();
