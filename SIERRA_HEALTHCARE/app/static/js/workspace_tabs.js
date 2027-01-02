/* Per-frame tab strip. The workspace host owns the live frames. */
(() => {
  'use strict';
  const node = document.getElementById('apexWorkspaceTabs');
  let host;
  try {
    host = parent.ApexTabHost;
  } catch {
    return;
  }
  if (!host || !node) return;
  const toggle = document.getElementById('apexTabsToggle');
  const count = document.getElementById('apexTabsCount');
  const cfg = window.ApexQuickModulesCache?.metadata || JSON.parse(document.getElementById('apexQuickModulesState').textContent);
  const root = node.attachShadow({ mode: 'open' });
  root.innerHTML = `<style>:host{--bg:#eff5f7;--surface:#fff;--ink:#1a364c;--muted:#758c9b;--sub:#49657a;--line:#dce7ed;--teal:#008b74;--deep:#006f5f;--violet:#7369c4;--shadow:0 12px 34px rgba(32,68,87,.06);font-family:Inter,"Segoe UI",Arial,sans-serif;color:var(--ink);font-size:13px}

*{box-sizing:border-box}
button,select,input{font:inherit;color:inherit}
button{cursor:pointer}
button:disabled{opacity:.35;cursor:not-allowed}
button:focus-visible,select:focus-visible,input:focus-visible,[role="tab"]:focus-visible{outline:2px solid var(--teal);outline-offset:2px}
button{border:0;background:none}
svg{display:block;stroke:currentColor;stroke-width:1.8;fill:none;stroke-linecap:round;stroke-linejoin:round}
h1,h2,h3,p{margin:0}
[hidden]{display:none!important}

:host{display:block;flex:none;width:100%;min-width:0;line-height:1.35;margin:0;padding:0}
:host([hidden]){display:none!important}
.tabdock{position:relative;z-index:12;display:flex;align-items:center;min-width:0;width:100%;padding:4px clamp(11px,1.45vw,27px);gap:5px;background:linear-gradient(108deg,#f5fbfa,#fafcfd 53%,#f6f7ff);border-bottom:1px solid #dbe7ec;box-shadow:0 2px 6px #22476405}
.dock-inner{min-width:0;flex:1}
.rail-shell,.tabs-rail,.module-tab,.tab-main,.dock-bar-settings{display:flex;align-items:center;min-width:0}
.rail-shell{gap:5px}
.rail-arrow{display:none;flex:none;place-items:center;width:22px;height:30px;border-radius:7px;padding:0;color:#607b90;background:#eff5f8}
.tabdock .has-overflow .rail-arrow{display:grid}
.rail-arrow:hover:not(:disabled){color:#007e70;background:#e0f0ef}
.rail-arrow svg{width:15px;height:15px}
.tabs-rail{flex:0 1 auto;gap:7px;padding:4px 2px 5px;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior:contain;scroll-padding-inline:2px}
.tabs-rail::-webkit-scrollbar{display:none}
.module-tab{flex:none;position:relative;max-width:min(255px,100%);gap:2px;padding:0 5px 0 7px;height:36px;border-radius:11px;border:1px solid #dfe9ef;background:#fff;color:#496276;box-shadow:0 1px 2px #244b6410;cursor:grab}
.module-tab:hover{border-color:#bbd3dc;background:#f9fcfd}
.module-tab.active{background:linear-gradient(113deg,#fff,#ecfaf4);border-color:#86cbba;box-shadow:0 2px 7px #00796816;color:var(--deep)}
.module-tab.active:after{content:"";position:absolute;bottom:-4px;left:13px;right:13px;height:3px;background:linear-gradient(90deg,#04967e,#91dac4);border-radius:5px}
.module-tab.dragging{opacity:.5}
.module-tab.drop-target{box-shadow:-3px 0 #827ac9}
.tab-main{height:100%;gap:7px;padding:0 6px 0 0;font-size:12px;font-weight:650;text-align:left}
.tab-main:focus-visible{outline-offset:-1px}
.tab-icon{display:grid;place-items:center;flex:none;width:24px;height:24px;background:color-mix(in srgb,var(--tone) 11%,white);color:var(--tone);border-radius:8px}
.tab-icon svg{width:15px;height:15px}
.tab-name,.tab-empty{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tab-empty{font-size:12px;font-weight:600;padding:7px;color:var(--sub)}
.tab-action,.dock-tool{padding:0;display:grid;place-items:center;flex:none;color:#708699;border-radius:6px;width:22px;height:25px}
.tab-action svg{width:14px;height:14px}
.tab-action:hover{background:#e6edf2}
.tab-reload{color:var(--teal)}
.tab-close:hover{background:#fdecef;color:#bd4155}
.dock-bar-settings{flex:none;gap:6px;padding-left:11px;border-left:1px solid var(--line);margin-left:5px}
.dock-tool{border-radius:8px;width:30px;height:28px;background:#e9f7f2;color:var(--deep);border:1px solid #c9e5dd}
.dock-tool svg{width:15px;height:15px}
.dock-tool:hover{background:#ddf4ec}
#apexTabAdd{font-size:21px;font-weight:500;line-height:1;width:30px;height:30px}
@media(max-width:720px){.tabdock{padding-inline:5px}.rail-arrow{width:17px}.module-tab{padding:0 3px}.tab-action{width:20px}.tab-main{font-size:11px;gap:4px}.tab-icon{width:18px;height:18px}.dock-bar-settings{margin-left:0;padding-left:4px}#hideTabsBtn{display:none}}
:host-context(html[data-theme=dark]){--surface:#192d3b;--ink:#ebf4fa;--sub:#b6ccda;--line:#3a5364;--teal:#71d9bb;--deep:#99e7d4}
:host-context(html[data-theme=dark]) .tabdock{background:#142632;border-color:var(--line)}
:host-context(html[data-theme=dark]) :is(.module-tab,.dock-tool,.rail-arrow,.tab-icon){color:var(--ink);border-color:var(--line);background:#213846}
:host-context(html[data-theme=dark]) .module-tab.active{background:#1e4944;color:#b3f8e1;border-color:#4d9e8a}
:host-context(html[data-theme=dark]) :is(.tab-action,.tab-main){color:inherit}
:host-context(html[data-theme=dark]) :is(.module-tab,.tab-action,.dock-tool):hover{background:#305165}
</style>
<nav class="tabdock" id="dock" aria-label="Open module tabs">
 <div class="dock-inner" id="moduleTabStrip">
  <div class="rail-shell"><button class="rail-arrow" id="railLeft" aria-label="Scroll tabs left"><svg viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg></button><div class="tabs-rail" id="tabsRail" role="tablist" aria-label="Switch between modules"></div><button class="rail-arrow" id="railRight" aria-label="Scroll tabs right"><svg viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></svg></button>
   <button type="button" class="dock-tool" id="apexTabAdd" title="New tab" aria-label="New tab">+</button>
  </div>
 </div>
 <div class="dock-bar-settings">
  <button class="dock-tool" type="button" id="hideTabsBtn" title="Hide tabs" aria-label="Hide tabs" aria-controls="moduleTabStrip">
   <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m6 15 6-6 6 6"/></svg>
  </button>
 </div>
</nav>`;
  const $ = id => root.getElementById(id);
  let state, api, modules=[], dragId, version=-1;
  const lookup = id => modules.find(m=>m.id===id);
  const tabs = () => state.open;
  const activeOn = id => api.choose(id);
  const closeTab = id => api.close(id);
  const ico = svg => svg || '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="m3 11 9-8 9 8v10h-7v-7h-4v7H3Z"/></svg>';
  const safe = (s) =>
    String(s ?? '').replace(
      /[&<>"']/g,
      (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
    );
  let motion, intentional=false, targetOpen;
  function slide(open) {
    if(targetOpen===open)return;
    const old=node.getBoundingClientRect().height;
    if(motion){motion.onfinish=null;motion.cancel();motion=null;}
    targetOpen=open;
    node.inert=!open;
    node.hidden=false;
    const height=node.getBoundingClientRect().height,to=open?height:0;
    if(!intentional||!node.animate||matchMedia('(prefers-reduced-motion:reduce)').matches||Math.abs(old-to)<1){
      node.hidden=!open;node.style.overflow='';return;
    }
    const fraction=height?old/height:0;
    node.style.overflow='clip';
    motion=node.animate([
      {height:old+'px',opacity:fraction,transform:'translateY('+(-4*(1-fraction))+'px)'},
      {height:to+'px',opacity:open?1:0,transform:open?'translateY(0)':'translateY(-4px)'}
    ],{duration:open?190:150,easing:open?'cubic-bezier(.22,.76,.32,1)':'cubic-bezier(.42,0,.58,1)',fill:'both'});
    motion.onfinish=()=>{node.hidden=!open;motion.cancel();motion=null;node.style.overflow='';};
  }
  function syncTabVisibility() {
    // Embedded detail pages can deliberately omit the application header.
    slide(!state.collapsed && !!toggle);
    if (!toggle) return;
    const label = state.collapsed ? 'Show tabs' : 'Hide tabs';
    const total = tabs().length;
    toggle.hidden = false;
    toggle.setAttribute('aria-expanded', String(!state.collapsed));
    toggle.setAttribute('aria-label', label + ' (' + total + ')');
    toggle.title = label + ' · Alt+Q to switch tabs';
    count.textContent = String(total);
  }
  function tabAction(kind, id, label, icon, pressed) {
    const text = safe(label);
    const status = pressed === undefined ? '' : ` aria-pressed="${pressed}"`;
    return `<button type="button" id="apexTab-${kind}-${safe(id)}" class="tab-action tab-${kind}" data-${kind}="${safe(id)}" title="${text}" aria-label="${text}"${status}>${icon}</button>`;
  }
  function renderTabs() {
    const active = tabs();
    syncTabVisibility();
    $('tabsRail').innerHTML =
      active
        .map((id) => {
          let m = lookup(id),
            on = state.active === id;
          const refresh = tabAction('reload', id, 'Reload ' + m.label, icoReload());
          const close = tabAction('close', id, 'Close ' + m.label + ' tab', icoClose());
          return `<div id="apexTab-${safe(id)}" class="module-tab ${on ? 'active' : ''}" draggable="true" role="tab" tabindex="${on ? 0 : -1}" aria-selected="${on}" aria-label="${safe(m.label)}" data-id="${safe(id)}" style="--tone:#008b74" title="Drag to reorder ${safe(m.label)}">
            <button type="button" class="tab-main" id="apexTab-select-${safe(id)}" data-switch="${safe(m.id)}" title="Open ${safe(m.label)}"><span class="tab-icon">${ico(m.icon)}</span><span class="tab-name">${safe(m.label)}</span></button>
            ${refresh}${close}
          </div>`;
        })
        .join('');
  }
  const icoReload = () => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6v6h-6M20 12a8 8 0 1 0-2 5.5"/></svg>';
  const icoClose = () => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
  function updateRailArrows() {
    if (node.hidden) return;
    const rail = $('tabsRail');
    const shell = root.querySelector('.rail-shell');
    const overflow = rail.scrollWidth + $('apexTabAdd').offsetWidth + 5 > shell.clientWidth + 1;
    shell.classList.toggle('has-overflow', overflow);
    $('railLeft').disabled = !overflow || rail.scrollLeft < 1;
    $('railRight').disabled = !overflow || rail.scrollLeft >= rail.scrollWidth - rail.clientWidth - 1;
  }
  function revealSelection() {
    if (node.hidden) return;
    updateRailArrows();
    const rail = $('tabsRail');
    const selected = rail.querySelector('.module-tab.active');
    if (!selected) return;
    // Move only the tab strip. Leave the module and its page scroll untouched.
    const bounds = rail.getBoundingClientRect();
    const item = selected.getBoundingClientRect();
      if (item.left < bounds.left) rail.scrollLeft += item.left - bounds.left - 2;
      else if (item.right > bounds.right) rail.scrollLeft += item.right - bounds.right + 2;
    updateRailArrows();
  }
  $('apexTabAdd').onclick = () => api.add();
  $('railLeft').onclick = () => $('tabsRail').scrollBy({ left: -320, behavior: 'smooth' });
  $('railRight').onclick = () => $('tabsRail').scrollBy({ left: 320, behavior: 'smooth' });
  $('tabsRail').addEventListener('scroll', updateRailArrows);
  window.addEventListener('resize', revealSelection);
  $('tabsRail').addEventListener('click', (e) => {
    const reload = e.target.closest('[data-reload]');
    if (reload) {api.reload(reload.dataset.reload);return;}
    let a = e.target.closest('[data-close]'),
      b = e.target.closest('[data-switch]');
    if (a) {
      closeTab(a.dataset.close);
      return;
    }
    if (b) activeOn(b.dataset.switch);
  });
  $('tabsRail').addEventListener('keydown', (e) => {
    let a = e.target.closest('.module-tab');
    if (!a) return;
    if (e.target === a && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      activeOn(a.dataset.id);
    }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      let ids = tabs(),
        idx = ids.indexOf(a.dataset.id);
      activeOn(ids[(idx + (e.key === 'ArrowRight' ? 1 : -1) + ids.length) % ids.length]);
    }
  });
  $('tabsRail').addEventListener('dragstart', (e) => {
    const a = e.target.closest('.module-tab');
    if (!a) return;
    dragId = a.dataset.id;
    a.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', dragId);
  });
  $('tabsRail').addEventListener('dragover', (e) => {
    let target = e.target.closest('.module-tab');
    if (!target || !dragId) return;
    e.preventDefault();
    target.classList.add('drop-target');
  });
  $('tabsRail').addEventListener('dragleave', (e) =>
    e.target.closest('.module-tab')?.classList.remove('drop-target'),
  );
  $('tabsRail').addEventListener('drop', (e) => {
    let t = e.target.closest('.module-tab');
    if (!t || !dragId) return;
    e.preventDefault();
    let from = dragId,
      to = t.dataset.id;
    dragId = null;
    if (from === to) return;
    const bucket = state.open.slice();
    let i = bucket.indexOf(from),
      j = bucket.indexOf(to);
    if (i < 0 || j < 0) return;
    bucket.splice(i, 1);
    bucket.splice(j, 0, from);
    api.arrange(bucket);
  });
  $('tabsRail').addEventListener('dragend', () => {
    dragId = null;
    $('tabsRail')
      .querySelectorAll('.module-tab')
      .forEach((x) => x.classList.remove('dragging', 'drop-target'));
  });
  function paint(data, items, stamp) {
    const changed = version !== stamp || state?.active !== data.active;
    version = stamp;
    state = data;
    modules = items;
    if (changed) renderTabs();
    else syncTabVisibility();
    if (!node.hidden) requestAnimationFrame(revealSelection);
  }
  function toggleTabs() {
    if (!api) return;
    intentional=true;
    try{api.toggle();}finally{intentional=false;}
    toggle?.focus({ preventScroll: true });
  }
  if (toggle) toggle.onclick = toggleTabs;
  $('hideTabsBtn').onclick = toggleTabs;
  function collapseOnEscape(e) {
    if (e.key === 'Escape' && !node.hidden) {
      e.stopPropagation();
      toggleTabs();
    }
  }
  toggle?.addEventListener('keydown', collapseOnEscape);
  $('dock').addEventListener('keydown', collapseOnEscape);
  function dirty(submitted = null) {
    const guard = window.ApexWorkspaceSwitch;
    return guard?.changedExcept?.(submitted) ?? guard?.hasUnsavedChanges?.() ??
      !!document.querySelector('[data-workspace-dirty=true]');
  }
  // Exempt only the form actually being posted, not another open editor.
  let submission;
  document.addEventListener('submit',event=>{ submission=event; },true);
  window.navigation?.addEventListener('navigate',event=>{
    if (!event.formData) submission=null;
    event.signal.addEventListener('abort',()=>{submission=null;},{once:true});
  });
  let confirmed=false;
  function permit() {
    confirmed=true;
    // A module may cancel a reload independently of the generic draft guard.
    window.navigation?.addEventListener('navigate',event=>{
      event.signal.addEventListener('abort',()=>{confirmed=false;},{once:true});
    },{once:true});
  }
  // For normal same-page POSTs, only ask about a *different* draft.
  // Wait for form-specific handlers first. A cancelled write is never sent.
  window.addEventListener('submit', event=>{
    const form=event.target, button=event.submitter;
    if (event.defaultPrevented || confirmed || host.leaving || !(form instanceof HTMLFormElement) ||
        form.method!=='post' || (form.target && form.target!=='_self') ||
        button?.hasAttribute('formtarget') || new URL(form.action,location.href).origin!==location.origin ||
        form.matches('[data-excel-download],[data-erp-download],[data-module-loading="off"]') ||
        !dirty(form)) return;
    event.preventDefault();
    if (asking) return;
    asking=true;
    window.erpDiscard('Submitting this form will leave other unsaved changes on this page behind.').then(ok=>{
      if (!ok || !api.active || host.leaving || !form.isConnected ||
          (button && (!button.isConnected || button.form!==form || button.disabled))) return;
      if (!form.noValidate && !button?.formNoValidate && !form.reportValidity()) return;
      // Native submit avoids re-invoking existing business event handlers.
      const original=new Map();
      for (const key of ['action','method','enctype']) if(button?.hasAttribute('form'+key)){
        original.set(key,form.getAttribute(key));form.setAttribute(key,button.getAttribute('form'+key));
      }
      const hidden=document.createElement('input');
      if (button?.name) {hidden.type='hidden'; hidden.name=button.name; hidden.value=button.value;form.append(hidden);}
      try { permit(); HTMLFormElement.prototype.submit.call(form); }
      finally {
        hidden.remove();
        for (const [key,value] of original) if (value===null) form.removeAttribute(key); else form.setAttribute(key,value);
        setTimeout(()=>{confirmed=false;},0);
      }
    }).finally(()=>{asking=false;});
  });
  // Resolve same-origin visits before the document unloads. A write is
  // never replayed by this navigation handler, even when a visit is cancelled.
  let asking=false;
  window.navigation?.addEventListener('navigate',event=>{
    if (event.defaultPrevented || !event.cancelable || confirmed || host.leaving ||
        event.destination.sameDocument || event.hashChange || event.formData ||
        !['push','replace'].includes(event.navigationType) || event.downloadRequest!=null ||
        window.ApexWorkspaceSwitch?.getState?.().phase==='navigating') return;
    const url=new URL(event.destination.url);
    if (url.origin!==location.origin || url.searchParams.has('download') || url.searchParams.has('export') ||
        /(?:[.](?:csv|xlsx|pdf|zip)|\/(?:download|export)\/?)$/i.test(url.pathname) ||
        event.sourceElement?.closest?.('[download],[data-erp-download],[data-excel-download],[data-workspace-switch]') ||
        !dirty()) return;
    event.preventDefault();
    if (asking) return;
    asking=true;
    window.erpDiscard().then(ok=>{
      if (!ok || !api.active || host.leaving) return;
      permit();
      if (event.navigationType==='replace') location.replace(url.href);
      else location.assign(url.href);
    }).finally(()=>{asking=false;});
  });
  window.addEventListener('beforeunload',event=>{
    if (host.leaving || confirmed || event.defaultPrevented ||
        window.ApexWorkspaceSwitch?.getState?.().phase==='navigating') return;
    const posting = !submission?.defaultPrevented && submission?.target?.method==='post' &&
      window.APEX_PENDING_METHOD==='POST';
    if (dirty(posting ? submission.target : null)) { event.preventDefault(); event.returnValue=true; }
  });
  const broadcast = (data) =>
    document.dispatchEvent(new CustomEvent('apex:notification-update', { detail: data }));
  api = host.attach(window, cfg, node, { paint, dirty, permit, notify: broadcast });
  if (!api) return;
  window.ApexTabs = api;
  // The initial hosted frame can be about:blank. Some browsers cannot
  // cancel that first visit via Navigation API, so check before assigning.
  window.ApexJumpNavigate = async (url, current) => {
    if (!api.active || host.leaving || asking || !current()) return;
    if (dirty()) {
      asking=true;
      try {
        if (!(await window.erpDiscard()) || !api.active || host.leaving || !current()) return;
        permit();
      } finally { asking=false; }
    }
    api.open(url);
  };
  document.addEventListener(
    'submit',
    (event) => {
      if (
        event.target.action &&
        new URL(event.target.action, location.href).pathname ===
          new URL(cfg.urls.logout, location.href).pathname
      ) {
        event.target.target = '_top';
        api.logout();
      }
    },
    true,
  );
  window.addEventListener('apex:workspace-access-revoked', (event) => {
    if ([401, 403].includes(Number(event.detail?.status))) api.revoke();
  });

  // Only module entry links are canonicalized. Forms, pagination, notifications,
  // record links and downloads retain their application handlers and parameters.
  document.addEventListener('click',e=>{
    const a=e.target.closest?.('a[href]');
    if (!a || e.defaultPrevented || e.button!==0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey ||
        (a.target && a.target!=='_self') || a.getAttribute('href').startsWith('#') ||
        a.matches('[download],[data-excel-download],[data-erp-download],[data-workspace-switch]')) return;
    if (a.closest('.aurora-brand,.aurora-launcher-item,.ref-search-option,.quick-module-shortcut,.nav-main,.apex-sidebar-child,#moduleGrid,#modulesGrid,#spotGrid,#auroraPageList,.aurora-hub') &&
        api.open(a.href,true)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  },true);
})();
