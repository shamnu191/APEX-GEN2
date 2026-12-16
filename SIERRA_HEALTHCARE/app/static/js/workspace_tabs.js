/* This component owns the tab trigger, inline section and settings drawer. The application still
 * renders the header and the complete authorized module in each live view. */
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
  const cfg = JSON.parse(document.getElementById('apexQuickModulesState').textContent);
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
.tabdock:not(.wrap-mode) .has-overflow .rail-arrow{display:grid}
.rail-arrow:hover:not(:disabled){color:#007e70;background:#e0f0ef}
.rail-arrow svg{width:15px;height:15px}
.tabs-rail{flex:1;gap:7px;padding:4px 2px 5px;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;overscroll-behavior:contain;scroll-padding-inline:2px}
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
.tab-pin[aria-pressed=true]{color:#7769b9}
.tab-pin[aria-pressed=true] svg{fill:#e4defb}
.tab-reload{color:var(--teal)}
.tab-close:hover{background:#fdecef;color:#bd4155}
.dock-bar-settings{flex:none;gap:6px;padding-left:11px;border-left:1px solid var(--line);margin-left:5px}
.dock-tool{border-radius:8px;width:30px;height:28px;background:#e9f7f2;color:var(--deep);border:1px solid #c9e5dd}
.dock-tool svg{width:15px;height:15px}
.dock-tool:hover{background:#ddf4ec}
.settings-button{width:34px;height:32px;color:#655aa4;border:1px solid #dbdff2;background:linear-gradient(145deg,#fff,#efeffe)}
.settings-button svg{width:18px;height:18px}
.settings-button:hover{border-color:#b4afde;background:#ecebff}
.compact-tabs{padding-block:1px}
.compact-tabs .module-tab{height:32px;border-radius:9px;max-width:min(205px,100%)}
.compact-tabs .tab-main{font-size:11.5px}
.compact-tabs .tab-icon{width:21px;height:21px}
.wrap-mode .tabs-rail{flex-wrap:wrap;row-gap:8px;max-height:clamp(49px,21dvh,142px);overflow:auto;scrollbar-width:thin;scrollbar-color:#c4d9e1 transparent}
.wrap-mode .tabs-rail::-webkit-scrollbar{display:block;width:5px}
.wrap-mode .dock-bar-settings{align-self:flex-start;margin-top:5px}
.wrap-mode.compact-tabs .dock-bar-settings{margin-top:4px}
.close-simple{width:27px;height:27px;border-radius:7px;display:grid;place-items:center;color:#7c92a2}
.close-simple:hover{background:#edf4f5}
.close-simple svg{width:16px;height:16px}
.searchbox{display:flex;align-items:center;gap:8px;border:1px solid #d9e6eb;border-radius:10px;padding:0 10px;background:#f9fbfc;height:40px}
.searchbox svg{height:16px;width:16px;color:#87a0af}
.searchbox input{width:100%;border:0;outline:none;background:transparent;font-size:12px;color:#28485d}
.overlay{position:fixed;inset:0;z-index:99;background:#183d525b;backdrop-filter:blur(3px);animation:fade .25s}
.drawer{position:fixed;right:0;top:0;bottom:0;z-index:100;width:min(490px,100vw);background:#fff;box-shadow:-25px 0 90px #1d435b3a;display:flex;flex-direction:column;animation:drawerEnter .36s cubic-bezier(.14,.86,.3,1)}
.drawer-head{padding:22px 24px 18px;background:radial-gradient(ellipse at 80% -30%,#eeeaff,transparent 80%),linear-gradient(125deg,#f2fbf8,#fff);border-bottom:1px solid #e0ecec}
.drawer-kicker{font-size:10px;letter-spacing:1.4px;font-weight:850;color:#008775}
.drawer-head-row{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:8px 0}
.drawer-head h2{font-size:23px;letter-spacing:-.65px}
.drawer-head p{font-size:12px;color:#7290a1;line-height:1.55}
.drawer-body{overflow-y:auto;padding:18px 24px 8px;flex:1}
.drawer-section{margin-bottom:25px}
.drawer-section-title{display:flex;justify-content:space-between;align-items:center;margin-bottom:11px}
.drawer-section-title h3{font-size:13px}
.drawer-section-title small{font-size:11px;color:#7e93a1}
.drawer-help{font-size:11px;color:#7992a0;line-height:1.5;margin:0 0 10px}
.saved-item{display:flex;align-items:center;gap:10px;padding:8px 9px;margin-bottom:6px;border:1px solid #dfe9ed;border-radius:10px;background:#fafcfd}
.saved-item .drag-hint{font-size:20px;color:#9fb3bb;cursor:grab}
.saved-item .saved-label{font-weight:700;flex:1;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.saved-item button{width:26px;height:26px;border-radius:7px;border:1px solid #e0e9e9;color:#7f929f;display:grid;place-items:center;font-size:12px}
.saved-item button:hover{background:#e8f6f2;color:#008975}
.saved-item button svg{width:13px;height:13px}
.setting-switches{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.setting-choice{border:1px solid #e0e8ec;border-radius:11px;padding:10px 11px;display:flex;align-items:flex-start;gap:9px;cursor:pointer;background:#fff;font-size:11px}
.setting-choice.selected{border-color:#96d4c5;background:#eef9f5}
.setting-choice input{accent-color:#008b74;margin-top:2px}
.setting-choice strong{display:block;font-size:12px}
.setting-choice small{display:block;color:#8196a4;font-size:10px;margin-top:4px;line-height:1.4}
.check-group{margin-top:11px}
.check-title{color:#849bab;font-size:10px;letter-spacing:1px;font-weight:800;text-transform:uppercase;margin:12px 3px 7px}
.check-row{display:flex;align-items:center;gap:10px;cursor:pointer;padding:9px;border-bottom:1px solid #edf2f4;border-radius:7px}
.check-row:hover{background:#f4faf8}
.check-row input{accent-color:#008b74;width:16px;height:16px}
.check-row b{font-size:12px;font-weight:670;flex:1}
.check-row small{font-size:10px;color:#879aa6}
.drawer-actions{display:flex;gap:9px;padding:14px 23px 18px;border-top:1px solid #dfe9ee;background:#fcfefe}
.simple-btn{border:1px solid #d8e6e7;border-radius:9px;background:#fff;padding:10px 13px;font-size:12px;font-weight:750}
.simple-btn:hover{background:#f0f7f5}
.simple-btn.save{flex:1;background:#008b74;color:white;border-color:#008b74;box-shadow:0 4px 15px #008b7422}
.simple-btn.save:hover{background:#007b68}
.draft-count{background:#e7f5ef;color:#008675;border-radius:7px;padding:4px 7px;font-size:10px;font-weight:800}

.switch-in{animation:contentIn .25s cubic-bezier(.23,.82,.28,1)}
.toast{position:fixed;right:25px;bottom:25px;z-index:120;background:#194a50;color:white;border:1px solid #45877e;border-radius:10px;box-shadow:0 12px 37px #152e393d;padding:12px 15px;display:flex;align-items:center;gap:9px;font-size:12px;animation:pop .2s}
.toast svg{height:17px;width:17px;color:#79edc8}

@keyframes pop{from{opacity:0;transform:translateY(-7px) scale(.98)}
to{opacity:1;transform:translateY(0) scale(1)}
}
@keyframes drawerEnter{from{transform:translateX(42px);opacity:.8}
to{transform:translateX(0);opacity:1}
}
@keyframes fade{from{opacity:0}
to{opacity:1}
}
.overlay{z-index:100000}
.drawer,.toast{z-index:100001}
@media(max-width:820px){
 .tabdock{padding-inline:7px;gap:3px}
 .rail-shell{gap:3px}
 .tabs-rail{gap:6px}
 .module-tab{padding:0 4px}
 .dock-bar-settings{padding-left:5px;margin-left:0}
 #hideTabsBtn{display:none}
 .rail-arrow{width:21px}
}
@media(max-width:700px){
 .drawer-head{padding:20px}
 .drawer-body{padding:17px}
 .drawer-actions{padding:12px}
 .setting-switches{grid-template-columns:1fr 1fr}
}
@media(max-width:480px){
 .tabdock{padding-inline:5px}
 .rail-arrow{width:18px}
 .tab-action{width:20px}
 .tab-main{font-size:11px;gap:5px;padding-right:2px}
 .tab-icon{height:20px;width:20px}
}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
</style>
<nav class="tabdock" id="dock" aria-label="Open module tabs">
 <div class="dock-inner" id="moduleTabStrip">
  <div class="rail-shell"><button class="rail-arrow" id="railLeft" aria-label="Scroll tabs left"><svg viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg></button><div class="tabs-rail" id="tabsRail" role="tablist" aria-label="Switch between modules"></div><button class="rail-arrow" id="railRight" aria-label="Scroll tabs right"><svg viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></svg></button></div>
 </div>
 <div class="dock-bar-settings">
  <button class="dock-tool" type="button" id="hideTabsBtn" title="Hide tabs" aria-label="Hide tabs" aria-controls="moduleTabStrip">
   <svg aria-hidden="true" viewBox="0 0 24 24"><path d="m6 15 6-6 6 6"/></svg>
  </button>
  <button class="dock-tool settings-button" type="button" id="customizeBtn" title="Tab settings" aria-label="Tab settings" aria-haspopup="dialog" aria-controls="drawer"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M10 3h4l.6 2.3 2.3 1.3 2.3-.6 2 3.5-1.7 1.6v2l1.7 1.6-2 3.5-2.3-.7-2.3 1.3L14 21h-4l-.6-2.2-2.3-1.3-2.3.7-2-3.5 1.7-1.6v-2L2.8 9.5l2-3.5 2.3.6 2.3-1.3L10 3ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0"/></svg></button>
 </div>
</nav>
<div class="overlay" id="drawerOverlay" hidden></div>
<aside class="drawer" id="drawer" hidden role="dialog" aria-label="Customize module tabs" aria-modal="true">
 <header class="drawer-head"><span class="drawer-kicker">PERSONAL WORKSPACE</span><div class="drawer-head-row"><h2>Customize your tabs</h2><button class="close-simple" id="closeDrawer" aria-label="Close customization"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button></div><p>Choose any number of module shortcuts. Arrange them in your order and keep your configuration for your workspace.</p></header>
 <div class="drawer-body"><section class="drawer-section"><div class="drawer-section-title"><h3>Tab layout</h3></div><div class="setting-switches"><label class="setting-choice" id="singleChoice"><input type="radio" name="tabLayout" value="single"/><span><strong>Single row</strong><small>Compact tabs with navigation arrows when needed.</small></span></label><label class="setting-choice" id="wrapChoice"><input type="radio" name="tabLayout" value="wrap"/><span><strong>Wrap rows</strong><small>Show more tabs without sideways scrolling.</small></span></label><label class="setting-choice" id="comfortChoice"><input type="radio" name="tabDensity" value="comfortable"/><span><strong>Comfortable</strong><small>Icons and readable labels.</small></span></label><label class="setting-choice" id="compactChoice"><input type="radio" name="tabDensity" value="compact"/><span><strong>Compact</strong><small>More modules visible at once.</small></span></label></div></section>
 <section class="drawer-section"><div class="drawer-section-title"><h3>My pinned modules</h3><span class="draft-count" id="draftCount">0 saved</span></div><p class="drawer-help">Your saved tabs are always available. Drag, or use the arrows, to change the order.</p><div id="savedList"></div></section>
 <section class="drawer-section"><div class="drawer-section-title"><h3>Available modules</h3><div style="display:flex;gap:8px"><button class="subtle-btn" id="selectAllModules">Select all</button><button class="subtle-btn" id="clearAllModules">Clear</button></div></div><label class="searchbox"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m16 16 4 4"/></svg><input id="settingSearch" type="search" placeholder="Search allowed modules..." autocomplete="off"/></label><div id="availableChecks"></div></section></div>
 <footer class="drawer-actions"><button class="simple-btn" id="resetTabs">Reset</button><button class="simple-btn" id="cancelTabs">Cancel</button><button class="simple-btn save" id="saveTabs">Save Tab Layout</button></footer>
</aside>
<div class="toast" id="toast" hidden><svg viewBox="0 0 24 24"><path d="M4 12 9 17 20 6"/></svg><span id="toastText"></span></div>`;
  const $ = (id) => root.getElementById(id);
  let state,
    api,
    modules = [],
    drawerDraft,
    drawerDragId,
    dragId,
    toastTimer,
    version = -1;
  const available = () => modules,
    lookup = (id) => modules.find((m) => m.id === id);
  const activeOn = (id) => api.choose(id),
    closeTab = (id) => api.close(id);
  const ico = (svg) =>
    svg === 'pin'
      ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16 3l5 5-3 1-1 4-3 1-4-4-4 4-1-1 4-4 1-3zM9 15l-6 6"/></svg>'
      : svg;
  const safe = (s) =>
    String(s ?? '').replace(
      /[&<>"']/g,
      (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
    );
  function tabs() {
    return [...new Set([...state.pinned, ...state.open])].filter((id) => !!lookup(id));
  }
  function notify(s) {
    clearTimeout(toastTimer);
    $('toastText').textContent = s;
    $('toast').hidden = false;
    toastTimer = setTimeout(() => ($('toast').hidden = true), 2600);
  }
  function syncTabVisibility() {
    // Embedded detail pages can deliberately omit the application header.
    node.hidden = state.collapsed || !toggle;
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
    return `<button type="button" class="tab-action tab-${kind}" data-${kind}="${safe(id)}" title="${text}" aria-label="${text}"${status}>${icon}</button>`;
  }
  function renderTabs() {
    const active = tabs();
    syncTabVisibility();
    $('dock').classList.toggle('wrap-mode', state.layout === 'wrap');
    $('tabsRail').innerHTML =
      active
        .map((id) => {
          let m = lookup(id),
            on = state.active === id,
            pinned = state.pinned.includes(id);
          const pin = tabAction('pin', id, (pinned ? 'Unpin ' : 'Pin ') + m.label, ico('pin'), pinned);
          const refresh = on ? tabAction('reload', id, 'Reload ' + m.label, icoReload()) : '';
          const close = pinned ? '' : tabAction('close', id, 'Close ' + m.label + ' tab', icoClose());
          return `<div class="module-tab ${on ? 'active' : ''}" draggable="true" role="tab" tabindex="${on ? 0 : -1}" aria-selected="${on}" aria-label="${safe(m.label)}" data-id="${safe(id)}" style="--tone:#008b74" title="Drag to reorder ${safe(m.label)}">
            <button type="button" class="tab-main" data-switch="${safe(m.id)}" title="Open ${safe(m.label)}"><span class="tab-icon">${ico(m.icon)}</span><span class="tab-name">${safe(m.label)}</span></button>
            ${pin}${refresh}${close}
          </div>`;
        })
        .join('') || '<span class="tab-empty">No tabs open · choose modules in Settings</span>';
    $('dock').classList.toggle('compact-tabs', state.density === 'compact');
  }
  const icoReload = () => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6v6h-6M20 12a8 8 0 1 0-2 5.5"/></svg>';
  const icoClose = () => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>';
  function updateRailArrows() {
    if (node.hidden) return;
    const rail = $('tabsRail');
    const shell = root.querySelector('.rail-shell');
    // Measure the available space without the two arrows, even after a resize.
    const width = shell.clientWidth - rail.clientWidth;
    const overflow = state.layout !== 'wrap' && rail.scrollWidth > rail.clientWidth + width + 1;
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
    if (state.layout === 'wrap') {
      if (item.top < bounds.top) rail.scrollTop += item.top - bounds.top - 4;
      else if (item.bottom > bounds.bottom) rail.scrollTop += item.bottom - bounds.bottom + 5;
    } else {
      if (item.left < bounds.left) rail.scrollLeft += item.left - bounds.left - 2;
      else if (item.right > bounds.right) rail.scrollLeft += item.right - bounds.right + 2;
    }
    updateRailArrows();
  }
  function openDrawer() {
    drawerDraft = { pinned: state.pinned.slice(), layout: state.layout, density: state.density };
    $('drawerOverlay').hidden = false;
    $('drawer').hidden = false;
    $('settingSearch').value = '';
    renderDrawer();
  }
  function closeDrawer(save = false) {
    $('drawerOverlay').hidden = true;
    $('drawer').hidden = true;
    drawerDraft = null;
    $('customizeBtn').focus({ preventScroll: true });
  }
  function renderDrawer() {
    if (!drawerDraft) return;
    let d = drawerDraft;
    $('draftCount').textContent = d.pinned.length + ' saved';
    $('savedList').innerHTML =
      d.pinned
        .map((id, i) => {
          let m = lookup(id);
          return m
            ? `<div class="saved-item" draggable="true" data-saved="${safe(id)}"><span class="drag-hint" aria-hidden="true">⠿</span><span class="saved-label">${safe(m.label)}</span><button data-up="${safe(id)}" title="Move up" aria-label="Move ${safe(m.label)} up">↑</button><button data-down="${safe(id)}" title="Move down" aria-label="Move ${safe(m.label)} down">↓</button><button data-remove-pin="${safe(id)}" title="Remove saved tab" aria-label="Remove ${safe(m.label)}">×</button></div>`
            : '';
        })
        .join('') || '<p class="drawer-help">No pinned tabs selected. Choose modules below.</p>';
    root.querySelectorAll('[name=tabLayout]').forEach((x) => (x.checked = x.value === d.layout));
    root.querySelectorAll('[name=tabDensity]').forEach((x) => (x.checked = x.value === d.density));
    root
      .querySelectorAll('.setting-choice')
      .forEach((x) => x.classList.toggle('selected', !!x.querySelector('input:checked')));
    renderChecks();
  }
  function renderChecks() {
    if (!drawerDraft) return;
    let q = $('settingSearch').value.trim().toLowerCase(),
      result = available().filter((m) => (m.label + ' ' + m.group).toLowerCase().includes(q)),
      groups = [...new Set(result.map((m) => m.group))];
    $('availableChecks').innerHTML =
      groups
        .map(
          (g) =>
            `<div class="check-group"><div class="check-title">${safe(g)}</div>${result
              .filter((m) => m.group === g)
              .map(
                (m) =>
                  `<label class="check-row"><input type="checkbox" data-check="${safe(m.id)}" ${drawerDraft.pinned.includes(m.id) ? 'checked' : ''}/><b>${safe(m.label)}</b><small>${safe(m.group)}</small></label>`,
              )
              .join('')}</div>`,
        )
        .join('') || '<p class="drawer-help" style="margin-top:16px">No matching module.</p>';
  }
  function movePin(id, delta) {
    let a = drawerDraft.pinned,
      i = a.indexOf(id),
      j = i + delta;
    if (i < 0 || j < 0 || j >= a.length) return;
    [a[i], a[j]] = [a[j], a[i]];
    renderDrawer();
  }
  $('railLeft').onclick = () => $('tabsRail').scrollBy({ left: -320, behavior: 'smooth' });
  $('railRight').onclick = () => $('tabsRail').scrollBy({ left: 320, behavior: 'smooth' });
  $('tabsRail').addEventListener('scroll', updateRailArrows);
  window.addEventListener('resize', revealSelection);
  $('tabsRail').addEventListener('click', (e) => {
    const pin = e.target.closest('[data-pin]');
    if (pin) {
      const id = pin.dataset.pin;
      const pinned = state.pinned.includes(id)
        ? state.pinned.filter((key) => key !== id)
        : [...state.pinned, id];
      api.arrange({ ...state, pinned }, state.open);
      return;
    }
    if (e.target.closest('[data-reload]')) {
      api.reload();
      return;
    }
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
    let fa = state.pinned.includes(from),
      ta = state.pinned.includes(to),
      bucket = fa && ta ? state.pinned : !fa && !ta ? state.open : null;
    if (!bucket) {
      notify('Reorder pinned and temporary tabs within their groups');
      renderTabs();
      return;
    }
    let i = bucket.indexOf(from),
      j = bucket.indexOf(to);
    if (i < 0 || j < 0) return;
    bucket.splice(i, 1);
    bucket.splice(j, 0, from);
    api.arrange(state, state.open);
    notify('Tab order updated');
  });
  $('tabsRail').addEventListener('dragend', () => {
    dragId = null;
    $('tabsRail')
      .querySelectorAll('.module-tab')
      .forEach((x) => x.classList.remove('dragging', 'drop-target'));
  });
  $('drawerOverlay').onclick = () => closeDrawer();
  $('closeDrawer').onclick = () => closeDrawer();
  $('cancelTabs').onclick = () => closeDrawer();
  $('saveTabs').onclick = saveDrawer;
  $('drawer').addEventListener('change', (e) => {
    if (!drawerDraft) return;
    if (e.target.matches('[name=tabLayout]')) drawerDraft.layout = e.target.value;
    if (e.target.matches('[name=tabDensity]')) drawerDraft.density = e.target.value;
    if (e.target.matches('[data-check]')) {
      let id = e.target.dataset.check;
      drawerDraft.pinned = drawerDraft.pinned.filter((x) => x !== id);
      if (e.target.checked) drawerDraft.pinned.push(id);
    }
    renderDrawer();
  });
  $('savedList').addEventListener('click', (e) => {
    let a = e.target.closest('[data-up]'),
      b = e.target.closest('[data-down]'),
      c = e.target.closest('[data-remove-pin]');
    if (a) movePin(a.dataset.up, -1);
    if (b) movePin(b.dataset.down, 1);
    if (c) {
      drawerDraft.pinned = drawerDraft.pinned.filter((id) => id !== c.dataset.removePin);
      renderDrawer();
    }
  });
  $('savedList').addEventListener('dragstart', (e) => {
    let a = e.target.closest('[data-saved]');
    if (!a) return;
    drawerDragId = a.dataset.saved;
    e.dataTransfer.setData('text/plain', drawerDragId);
    e.dataTransfer.effectAllowed = 'move';
  });
  $('savedList').addEventListener('dragover', (e) => {
    if (drawerDragId && e.target.closest('[data-saved]')) e.preventDefault();
  });
  $('savedList').addEventListener('drop', (e) => {
    let x = e.target.closest('[data-saved]');
    if (!x || !drawerDragId) return;
    e.preventDefault();
    let arr = drawerDraft.pinned,
      i = arr.indexOf(drawerDragId),
      j = arr.indexOf(x.dataset.saved);
    drawerDragId = null;
    if (i < 0 || j < 0 || i === j) return;
    let moving = arr.splice(i, 1)[0];
    arr.splice(j, 0, moving);
    renderDrawer();
  });
  $('savedList').addEventListener('dragend', () => {
    drawerDragId = null;
  });
  $('settingSearch').addEventListener('input', renderChecks);
  $('selectAllModules').onclick = () => {
    drawerDraft.pinned = available().map((m) => m.id);
    renderDrawer();
  };
  $('clearAllModules').onclick = () => {
    drawerDraft.pinned = [];
    renderDrawer();
  };
  $('resetTabs').onclick = () => {
    drawerDraft = { pinned: [], layout: 'single', density: 'comfortable' };
    renderDrawer();
  };
  function saveDrawer() {
    if (drawerDraft) {
      api.arrange(drawerDraft);
      closeDrawer();
    }
  }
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
    api.toggle();
    toggle?.focus({ preventScroll: true });
  }
  if (toggle) toggle.onclick = toggleTabs;
  $('hideTabsBtn').onclick = toggleTabs;
  function collapseOnEscape(e) {
    if (e.key === 'Escape' && !drawerDraft && !node.hidden) {
      e.stopPropagation();
      toggleTabs();
    }
  }
  toggle?.addEventListener('keydown', collapseOnEscape);
  $('dock').addEventListener('keydown', collapseOnEscape);
  $('customizeBtn').onclick = () => {
    openDrawer();
    $('closeDrawer').focus({ preventScroll: true });
  };
  root.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drawerDraft) {
      e.stopPropagation();
      closeDrawer();
    }
    if (e.key === 'Tab' && drawerDraft) {
      const fields = [...$('drawer').querySelectorAll('button,input')];
      if (e.shiftKey && root.activeElement === fields[0]) {
        e.preventDefault();
        fields.at(-1).focus();
      } else if (!e.shiftKey && root.activeElement === fields.at(-1)) {
        e.preventDefault();
        fields[0].focus();
      }
    }
  });
  function dirty() {
    return (
      window.ApexWorkspaceSwitch?.hasUnsavedChanges() ||
      !!document.querySelector('[data-workspace-dirty=true],#smartEditToolbar:not([hidden])')
    );
  }
  function canClose() {
    return !dirty() || window.confirm('Discard unsaved changes in this tab?');
  }
  function depart() {
    if (document.querySelector('#auroraLauncherDialog[open]'))
      document.getElementById('auroraLauncherClose')?.click();
    if (document.querySelector('#notificationBell[aria-expanded=true]'))
      document.getElementById('notificationBell').click();
    for (const el of document.querySelectorAll(
      '#refModuleSearchInput,#auroraLauncherSearch,#auroraHubSearch,#moduleSearchInput,#quickModuleSearch,#apexQuickModulesSearch,#subSearch,#moduleSearch',
    )) {
      if (el.value) {
        el.value = '';
        el.dispatchEvent(new Event('input', { bubbles: true }));
      }
    }
    document.dispatchEvent(new Event('apex:chooser-reset'));
  }
  const broadcast = (data) =>
    document.dispatchEvent(new CustomEvent('apex:notification-update', { detail: data }));
  api = host.attach(window, cfg, node, { paint, canClose, dirty, depart, notice: notify, notify: broadcast });
  if (!api) return;
  window.ApexTabs = api;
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
  // Only real registry destinations become tabs. Normal form submissions,
  // list pagination, downloads and within-module actions keep their handlers.
  document.addEventListener(
    'click',
    (e) => {
      const a = e.target.closest?.('a[href]');
      if (
        !a ||
        e.defaultPrevented ||
        e.button !== 0 ||
        e.ctrlKey ||
        e.metaKey ||
        e.shiftKey ||
        e.altKey ||
        a.hasAttribute('download') ||
        (a.target && a.target !== '_self') ||
        a.getAttribute('href').startsWith('#')
      )
        return;
      const chrome = !!a.closest(
        '.aurora-brand,.aurora-launcher-item,.ref-search-option,.quick-module-shortcut,.nav-main,.apex-sidebar-child,#moduleGrid,#modulesGrid,.aurora-hub',
      );
      if (
        a.matches('.apex-information-row,.notification-view-button') ||
        (!chrome && a.pathname === location.pathname)
      )
        return;
      if (
        !chrome &&
        a.closest(
          'form,.pagination-row,[data-record-preview],[data-ar-detail-back],[data-action-filter-clear]',
        )
      )
        return;
      if (api.open(a.href, chrome)) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    },
    true,
  );
  window.navigation?.addEventListener('navigate', (e) => {
    if (
      !e.cancelable ||
      e.defaultPrevented ||
      e.destination.sameDocument ||
      e.formData ||
      e.downloadRequest != null ||
      e.navigationType !== 'push' ||
      new URL(e.destination.url).pathname === location.pathname
    )
      return;
    if (api.open(e.destination.url)) e.preventDefault();
  });
})();
