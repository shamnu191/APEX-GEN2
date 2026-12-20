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
  const functional = [
    'a','button','form','input','select','textarea','label','summary','details','nav','table','output',
    '[tabindex]','[contenteditable]','[data-compact-module-back]','[data-page-navigation]',
    '[role="button"]','[role="link"]','[role="tab"]','[role="tablist"]','[role="status"]','[aria-live]',
    '.badge','.status-badge','.summary-card','.metric-card','.kpi','.wf-stats','.aw-stats','.ar-kpis','.status-pill','[role=alert]','.ar-pill','.wf-badge','.summary','.workflow-stages','.apex-section-controls'
  ].join(',');
  // These are the top rows of registers. Detail headings, workflow sections,
  // queue titles, table captions and forms are deliberately outside this list.
  const hosts = [
    ':scope > .hero-strip', ':scope > .ar-detail-page > .hero-strip',
    ':scope > :is(#stockResponsePage,#celiacStockResponsePage) > .sr-page-head', ':scope > :is(.aurora-workspace,.ar-workspace,.operations-holdings-page,.osh-workspace) > .hero-strip',
    ':scope > .panel:not(.drq-po-context) > .panel-head',
    ':scope > :is(.aurora-workspace,.ar-workspace,.operations-holdings-page,.osh-workspace) > .panel > .panel-head',
    ':scope > .wf-page > .wf-top:not(footer)', '#glWorkspace > .gl-heading',
    '.ar-workspace > .ar-heading', '#invoiceWorkspace > .iv-heading', '#dnWorkspace > .iv-heading',
    '#invoiceWorkspace .invoice-workspace-controls > .invoice-workspace-head',
    '#oshApp > .osh-panel > .panel-head', '#oshApp > .panel > .panel-head', '#oshApp > .osh-top',
    '.aa-workspace > .page-heading','.aa298 .aa-heading > .aa-heading-main','#expiredReturnHeading',
    '#requestReportHeader', '#celiacNotes .panel-head:first-child'
  ].join(',');
  const copies = [
    '[data-page-info-part]', '.drq-workspace-context','[data-workspace-caption]',':scope > .workspace-caption',
    '.aw-workspace > .aw-page-caption', '.ar-heading-copy', '.wf-top > .wf-heading', '.wf-top > .wf-title'
  ].join(',');
  const label = 'h1,h2,.eyebrow,.phase-tag,.page-caption,.workspace-caption,.page-heading,.wf-title,.ar-heading-copy,.invoice-workspace-title,[data-page-info-part]';
  const marked = new Set();
  // Walk only the heading's text branches. Compact navigation can insert
  // Back inside an H1, so isolate its text without replacing the link.
  function collect(node, found, isCopy = false) {
    if (node.closest(excluded) || node.matches(functional)) return;
    const copy = isCopy || node.matches(label);
    if (!node.querySelector(functional) && !node.querySelector(excluded) && (copy ||
        (node.matches('div,header,section,span') && node.querySelector(label)))) {
      found.add(node);
      return;
    }
    const title = node.matches('h1,h2');
    if (title) {
      for (const text of [...node.childNodes]) {
        if (text.nodeType !== Node.TEXT_NODE || !text.textContent.trim()) continue;
        const span = document.createElement('span');
        span.dataset.pageInfoText = '';
        text.before(span);
        span.append(text);
      }
    }
    for (const child of node.children) {
      if (child.matches('script,style,template,svg,[hidden]')) continue;
      const description = child.matches('p,small,hr,.page-divider,.heading-divider') &&
        !child.matches('[role],.alert,.message,.wf-note,.status');
      if (child.matches(label) || description || title || child.hasAttribute('data-page-info-text') ||
          child.querySelector(label) || (node.matches('.hero-strip,.delivery-request-page-head') && child.matches('div') && child.querySelector('strong'))) {
        collect(child,found,title || description || child.matches('[data-page-info-text]') ||
          (node.matches('.hero-strip,.delivery-request-page-head') && !!child.querySelector('strong')));
      }
    }
  }
  function markRegions() {
    const found = new Set();
    for (const row of main.querySelectorAll(hosts)) {
      if (row.hidden || row.closest(excluded)) continue;
      // A row with only copy and empty action slots should leave no gap.
      if (row.querySelector(label) && !row.querySelector(functional) && !row.querySelector(excluded)) {
        found.add(row);
      } else collect(row, found);
    }
    for (const node of main.querySelectorAll(copies)) collect(node,found,true);
    for (const node of marked) if (!found.has(node)) {
      node.removeAttribute('data-page-info-region');
      marked.delete(node);
    }
    for (const node of found) {
      if (!node.hasAttribute('data-page-info-region')) node.setAttribute('data-page-info-region','');
      marked.add(node);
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
  toggle.title = 'Show or hide the page title and description';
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
    visible = !visible;
    sync();
    // The general section-change event can trigger filter lookups and lazy
    // data loads. A heading change only needs the existing layout pass.
    const top = main.scrollTop, left = main.scrollLeft;
    window.ApexScrollLayout?.layout();
    main.scrollTo({top,left,behavior:'instant'});
  });
  function place() {
    const native = main.querySelector('#invoiceCardsToggle,#dnCardsToggle,#requestReportCustomization');
    const rail = main.querySelector('.apex-section-controls');
    const card = main.querySelector('[data-card-customization],[data-invoice-card-customization]');
    const anchor = native || (rail ? rail.querySelector('#apex-section-cards-control') ||
      [...rail.children].find(node => node.querySelector('[aria-controls="' + CSS.escape(card?.id || '__none__') + '"]')) : card);
    if (anchor) {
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
        const first = main.querySelector('.aw-split,.ar-split,.wf-grid,.osh-list-layout,#invoiceWorkspace,.panel');
        if (first) first.before(strip);
        else main.append(strip);
      }
      if (control.parentElement !== strip) strip.append(control);
    }
    const empty = main.querySelector('#apexPageInfoStrip');
    if (empty && !empty.children.length) empty.remove();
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
      if (change.target.closest('[data-page-info-region],[data-compact-nav-host]') ||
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
