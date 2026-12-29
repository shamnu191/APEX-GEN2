/* Per-document state. A suspended workspace tab owns its existing DOM and toggle. */
(() => {
  'use strict';
  const config = window.APEX_PAGE_INFO_CONFIG;
  const main = document.getElementById('apexMainContent');
  if (!config || !main) return;
  if (window.ApexPageInfo?.root === main) {
    window.ApexPageInfo.scan();
    return;
  }
  const factory = main.querySelector('#ff,#pq-workspace');
  if (factory) {
    window.ApexPageInfo = {root: main, scan: () => window.ApexFactoryControls?.refresh()};
    return;
  }
  const html = document.documentElement;
  const excluded = [
    '.ar-detail','.aw-detail','.iv-detail','#asnPreview','#commitmentPreview','#icPreview','.osh-preview',
    'dialog','.erp-modal','[role="dialog"]','[data-invoice-detail-page="true"]','[data-aurora-source-heading]',
    '.ar-source-panel','.drq-record-header','.ar-queue','.aw-queue','[data-record-header]','[data-page-info-keep]'
  ].join(',');
  // Only register-level headings belong to Page Info. Aurora may replace
  // the server hero with .ar-heading, moving the original actions with it.
  const hosts = [
    ':scope > .hero-strip', ':scope > .ar-detail-page > .hero-strip',
    ':scope > :is(#stockResponsePage,#celiacStockResponsePage) > .sr-page-head',
    ':scope > :is(.aurora-workspace,.ar-workspace,.operations-holdings-page,.osh-workspace) > .hero-strip',
    ':scope > .panel:not(.drq-po-context,#celiacNotes) > .panel-head:first-of-type',
    ':scope > :is(.aurora-workspace,.ar-workspace,.operations-holdings-page,.osh-workspace) > .panel > .panel-head:first-of-type',
    ':scope > .wf-page > .wf-top:not(footer)', '#glWorkspace > .gl-heading',
    ':scope > .ar-heading', '.ar-workspace > .ar-heading', ':scope > .iv-heading', '#invoiceWorkspace > .iv-heading', '#dnWorkspace > .iv-heading',
    '#invoiceWorkspace > .invoice-workspace-controls > .invoice-workspace-head',
    '#oshApp > .panel > .panel-head', '#oshApp > .osh-top',
    '.aa-workspace > .page-heading','.aa298 > .aa-heading','#expiredReturnHeading',
    '#requestReportHeader', '#celiacNotes > .panel-head:has([data-page-info-part])'
  ].join(',');
  // Some controllers install an action slot or caption outside the title.
  // Never infer module actions from generic buttons or their translated labels.
  const parts = [
    '[data-page-info-part]', '[data-page-info-actions]', '.drq-workspace-context',
    '[data-workspace-caption]', ':scope > .workspace-caption', '.aw-workspace > .aw-page-caption',
    '.ar-heading-copy', '.wf-top > .wf-heading', '.wf-top > .wf-title',
    '.operations-hero-actions', '.ops-booking-actions', '.ar-heading-actions', ':scope > .iv-toolbar',
    ':scope > .ops-title-action',
    '#invoiceWorkspace .invoice-list-actions', '#invoiceWorkspace .iv-toolbar', '#dnWorkspace .iv-toolbar',
    '.wf-page > .wf-toolbar', '.wf-page > .apex-visible-actions', '.aa298 > .aa-heading-actions', '#glWorkspace > .gl-actions',
    ':scope > .apex-visible-actions', '.panel > .apex-visible-actions', '.ar-workspace > .apex-visible-actions'
  ].join(',');
  const keep = [
    excluded, '#apexPageInfoControl', '[data-page-navigation]', '[data-compact-module-back]',
    '.apex-compact-back', '.ar-back', '.iv-back', '.ar-detail-nav', '.page-return-nav',
    ':is(.delivery-request-page-head,.delivery-type-page-head) > :first-child:has(a)', '[data-delivery-exit]', '[data-drq-editor-exit]',
    '#srLeave', '#cnBack', '#aa298BackModules', '.invoice-fullscreen-shell #invoiceFullViewButton',
    '.apex-section-strip', '.apex-section-controls', '.apex-section-control', '.iv-tools', '.iv-tools-bar',
    '[data-card-customization]', '[data-invoice-card-customization]', '#requestReportCustomization',
    '.rr-order', '.select-filters-picker', '.apex-filterbar', '.ar-filter', 'form', 'table',
    'nav', '[role="navigation"]', '[role="tablist"]', '.master-tabs', '.workflow-stages',
    '.aw-stats', '.wf-stats', '.ar-kpis', '.summary-strip', '.summary-card', '.metric-card'
  ].join(',');
  // A fragment can bring its own Back link when the original was already
  // moved out of the header. Keep one authoritative navigation landmark.
  function placeBack(back) {
    const rail = control.parentElement;
    const current = rail.querySelector('#apexPageNavigation');
    if (current === back) return;
    if (!current) rail.prepend(back);
    else if (current.isEqualNode(back)) back.remove();
    else current.replaceWith(back);
  }
  const marked = new Map();
  function markRegions() {
    const found = new Map();
    // A control strip may share the header. Keep its original nodes, focus,
    // forms and event handlers. Only split branches that actually contain it.
    function collect(node) {
      if (node.matches(keep) || found.has(node)) return;
      if (!node.querySelector(keep)) {
        found.set(node, 'region');
        return;
      }
      found.set(node, 'shell');
      for (const child of node.children) collect(child);
    }
    for (const row of main.querySelectorAll(hosts)) {
      if (row.closest(excluded)) continue;
      if (row.matches('.panel-head,.wf-top') && !row.querySelector('h1,h2,.eyebrow,.wf-title,[data-page-info-part]')) continue;
      // Compact navigation can inject Back even inside the heading's H1.
      // Reuse that exact link in the persistent strip, once per new header.
      const back = row.querySelector('#apexPageNavigation');
      if (back && !row.contains(control)) placeBack(back);
      collect(row);
    }
    for (const part of main.querySelectorAll(parts)) {
      if (!part.closest(excluded) && !part.parentElement.closest('form,table')) collect(part);
    }
    for (const [node,kind] of marked) {
      if (found.get(node) === kind) continue;
      node.removeAttribute('data-page-info-' + kind);
      marked.delete(node);
    }
    for (const [node,kind] of found) {
      if (!marked.has(node)) {
        // A cloned fragment may already carry its old, now stale grouping.
        node.removeAttribute(kind === 'region' ? 'data-page-info-shell' : 'data-page-info-region');
        node.setAttribute('data-page-info-' + kind, '');
      }
      marked.set(node, kind);
    }
  }

  const control = document.createElement('div');
  control.id = 'apexPageInfoControl';
  control.className = 'apex-page-info-control';
  const toggle = document.createElement('button');
  toggle.id = 'apexPageInfoToggle';
  toggle.type = 'button';
  toggle.className = 'apex-page-info-toggle';
  toggle.setAttribute('aria-controls','apexMainContent');
  toggle.title = 'Show or hide the module heading and actions';
  toggle.innerHTML = '<span class="apex-page-info-chevron" aria-hidden="true">▸</span>Page Info';
  control.append(toggle);
  let visible = html.dataset.pageInfoVisible === 'true';
  function sync() {
    config.visible = visible;
    const value = String(visible);
    if (html.dataset.pageInfoVisible !== value) html.dataset.pageInfoVisible = value;
    if (toggle.getAttribute('aria-expanded') !== value) toggle.setAttribute('aria-expanded',value);
  }
  toggle.addEventListener('click', () => {
    // Read these offsets before the browser anchors a changing header to
    // the first visible result. Keep the existing timing on other registers.
    const prior = main.querySelector('[data-page-info-last]')
      ? {top:main.scrollTop, left:main.scrollLeft} : null;
    visible = !visible;
    sync();
    // The general section-change event can trigger filter lookups and lazy
    // data loads. A heading change only needs the existing layout pass.
    const {top,left} = prior || {top:main.scrollTop, left:main.scrollLeft};
    window.ApexScrollLayout?.layout();
    main.scrollTo({top,left,behavior:'instant'});
  });
  function place() {
    const native = main.querySelector('#invoiceCardsToggle,#dnCardsToggle,#requestReportCustomization');
    const rail = main.querySelector('.apex-section-controls');
    const card = main.querySelector('[data-card-customization],[data-invoice-card-customization]');
    const anchor = native || (rail ? rail.querySelector('#apex-section-cards-control') ||
      [...rail.children].find(node => node.querySelector('[aria-controls="' + CSS.escape(card?.id || '__none__') + '"]')) : card);
    if (rail?.closest('[data-page-info-last]')) {
      // Back is inserted by the server. Filters and card settings can arrive
      // later, with their own flex orders. Keep visual and keyboard order equal.
      control.style.order = '100';
      if (rail.lastElementChild !== control) rail.append(control);
    } else if (anchor) {
      control.style.order = rail && !native ? String((Number(anchor.style.order) || 0) + 1) : '';
      if (control.previousElementSibling !== anchor) anchor.after(control);
    } else if (rail) {
      if (control.parentElement !== rail) rail.append(control);
    } else {
      let strip = main.querySelector('#apexPageInfoStrip');
      if (!strip) {
        strip = document.createElement('div');
        strip.id = 'apexPageInfoStrip';
        strip.className = 'apex-page-info-strip';
        const first = main.querySelector('.aw-split,.ar-split,.wf-grid,.osh-list-layout,#invoiceWorkspace,.panel') || main.querySelector(hosts);
        if (first) first.before(strip);
        else main.append(strip);
      }
      if (control.parentElement !== strip) strip.append(control);
    }
    const empty = main.querySelector('#apexPageInfoStrip');
    if (empty && control.parentElement !== empty) {
      const back = empty.querySelector('#apexPageNavigation');
      if (back) placeBack(back);
      if (!empty.children.length) empty.remove();
    }
  }
  let queued = false;
  function scan() {
    queued = false;
    const detailMode = !!main.querySelector('[data-invoice-detail-page="true"]');
    if (control.hidden !== detailMode) control.hidden = detailMode;
    if (html.dataset.pageInfoEnabled !== String(!detailMode)) html.dataset.pageInfoEnabled = String(!detailMode);
    if (detailMode) return;
    place();
    markRegions();
    sync();
  }
  function schedule() {
    if (queued) return;
    queued = true;
    queueMicrotask(() => { if (queued) scan(); });
  }
  for (const name of ['DOMContentLoaded','apex:queue-ready','apex:side-cards-ready','apex:card-customization-ready',
                      'apex:results-updated','apex:invoice-results-updated','apex:invoice-detail-mode']) {
    document.addEventListener(name,schedule);
  }
  const observer = new MutationObserver(changes => {
    if (!control.isConnected && !control.hidden) return schedule();
    for (const change of changes) {
      if (change.target.closest('tbody,.ar-detail,.aw-detail,.iv-detail,dialog,.erp-modal,.ar-queue,.wf-grid')) continue;
      if (change.target.closest('[data-page-info-region],[data-page-info-shell],[data-compact-nav-host]') ||
          [...change.addedNodes,...change.removedNodes].some(n => n.nodeType === 1 && n !== control)) {
        schedule();
        return;
      }
    }
  });
  observer.observe(main,{childList:true,subtree:true});
  window.ApexPageInfo = {root:main,scan};
  scan();
})();
