/* Shared display-only table navigation. No data requests, row cloning or stored
 * preferences. The original THEAD retains filters, focus and layout handlers. */
(() => {
  'use strict';
  if (!document.body.classList.contains('apex-ref-ui')) return;
  const tables = new Map(), owners = new Map();
  const clipPattern = /^(auto|scroll|hidden|clip|overlay)$/;
  const scrollPattern = /^(auto|scroll|overlay)$/;
  const surfaceSelector = 'dialog[open], .erp-modal.open, .apex-drawer.open';
  const barHeight = 16;
  let pending = false, topologyDirty = true, rtlType, nextOwnerId = 0;
  const setStyle = (node, key, value) => {
    if (node.style.getPropertyValue(key) !== value) node.style.setProperty(key, value);
  };
  const setAttr = (node, key, value) => {
    if (node.getAttribute(key) !== value) node.setAttribute(key, value);
  };
  const schedule = (topology = false) => {
    if (topology === true) topologyDirty = true;
    if (!pending) { pending = true; requestAnimationFrame(update); }
  };
  const resizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(() => schedule(true)) : null;
  const rtlScrollType = () => {
    if (rtlType) return rtlType;
    const probe = document.createElement('div'), child = document.createElement('div');
    probe.style.cssText = 'position:absolute;left:-9999px;top:-9999px;width:4px;height:1px;overflow:scroll;direction:rtl;visibility:hidden';
    child.style.cssText = 'width:8px;height:1px';probe.append(child);document.body.append(probe);
    if (probe.scrollLeft > 0) rtlType = 'default';
    else { probe.scrollLeft = 1; rtlType = probe.scrollLeft === 0 ? 'negative' : 'reverse'; }
    probe.remove();return rtlType;
  };
  const logicalScroll = (node, direction, max) => direction !== 'rtl' ? node.scrollLeft :
    rtlScrollType() === 'negative' ? -node.scrollLeft :
      rtlScrollType() === 'default' ? max - node.scrollLeft : node.scrollLeft;
  const rawScroll = (value, direction, max) => direction !== 'rtl' ? value :
    rtlScrollType() === 'negative' ? -value : rtlScrollType() === 'default' ? max - value : value;
  const move = (state, value) => {
    const next = Math.max(0, Math.min(state.max, value));
    const raw = rawScroll(next, state.direction, state.max);
    if (Math.abs(state.node.scrollLeft - raw) > 0.5) state.node.scrollLeft = raw;
    schedule();
  };
  const focusedWithin = node => node === document.activeElement || node.contains(document.activeElement);
  const hideBar = state => {
    if (!state.visible) return;
    // A keyboard user remains at the same table when its native bar takes over.
    const surface = activeSurface();
    if (focusedWithin(state.bar) && state.node.isConnected && state.node.getClientRects().length &&
        (!surface || surface.contains(state.node))) {
      if (!state.node.hasAttribute('tabindex')) state.node.tabIndex = 0;
      state.node.focus({preventScroll:true});
    }
    if (typeof state.bar.hidePopover === 'function' && state.bar.matches(':popover-open')) state.bar.hidePopover();
    state.bar.hidden = true;state.visible = false;
  };
  const makeOwner = node => {
    if (owners.has(node)) return owners.get(node);
    const bar = document.createElement('div'), track = document.createElement('span');
    bar.className = 'apex-table-viewport-bar';bar.hidden = true;bar.tabIndex = 0;
    bar.setAttribute('role','scrollbar');bar.setAttribute('aria-orientation','horizontal');
    bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax','100');
    bar.setAttribute('aria-valuenow','0');bar.setAttribute('popover','manual');
    if (!node.id) node.id = 'apex-table-scroll-' + (++nextOwnerId);
    bar.setAttribute('aria-controls',node.id);
    const table = node.querySelector('table'), heading = table?.caption ||
      node.closest('section, .panel, .erp-modal-card, .apex-drawer')?.querySelector('h2,h3') ||
      document.querySelector('.topbar h1');
    const label = String(table?.getAttribute('aria-label') || heading?.textContent || 'table').replace(/\s+/g,' ').trim().slice(0,100);
    const name = 'Scroll ' + label + ' horizontally';
    bar.setAttribute('aria-label',name);bar.title = name;
    track.setAttribute('aria-hidden','true');bar.append(track);
    const surface = node.closest('dialog, .erp-modal, .apex-drawer');
    (surface || document.body).append(bar);
    const state = {node,bar,track,surface,visible:false,max:0,direction:'ltr',tables:new Set(),syncValue:null};
    owners.set(node,state);resizeObserver?.observe(node);
    bar.addEventListener('scroll', () => {
      if (!state.visible) return;
      const max = Math.max(0,bar.scrollWidth - bar.clientWidth);
      const value = logicalScroll(bar,state.direction,max);
      if (state.syncValue !== null && Math.abs(value - state.syncValue) <= 1) {state.syncValue = null;return;}
      state.syncValue = null;move(state, max ? value * state.max / max : 0);
    }, {passive:true});
    // The floating horizontal bar is portalled outside its table. Preserve the
    // table's vertical wheel chain while leaving horizontal/Shift gestures native.
    bar.addEventListener('wheel', event => {
      if(event.ctrlKey || event.shiftKey || Math.abs(event.deltaX)>Math.abs(event.deltaY) || !event.deltaY)return;
      for(let box=state.node;box && box!==document.body;box=box.parentElement){
        if(!/auto|scroll|overlay/.test(getComputedStyle(box).overflowY) || box.scrollHeight<=box.clientHeight+1)continue;
        const delta=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?box.clientHeight:1);
        const next=Math.max(0,Math.min(box.scrollHeight-box.clientHeight,box.scrollTop+delta));
        if(next!==box.scrollTop){box.scrollTop=next;event.preventDefault();break;}
      }
    },{passive:false});
    bar.addEventListener('keydown', event => {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      const current = logicalScroll(node,state.direction,state.max);
      const step = event.shiftKey ? node.clientWidth * 0.8 : 48;
      let next;
      if (event.key === 'ArrowRight') next = current + (state.direction === 'rtl' ? -step : step);
      else if (event.key === 'ArrowLeft') next = current + (state.direction === 'rtl' ? step : -step);
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = state.max;
      else if (event.key === 'PageDown') next = current + node.clientWidth * 0.8;
      else if (event.key === 'PageUp') next = current - node.clientWidth * 0.8;
      else return;
      event.preventDefault();move(state,next);
    });
    return state;
  };
  const topology = state => {
    state.clips = [];let owner = null;
    for (let node = state.table.parentElement; node && node !== document.documentElement; node = node.parentElement) {
      if (node === state.table.parentElement && node.classList.contains('apex-table-viewport-scroll') &&
          node.scrollWidth <= node.clientWidth + 1) node.classList.remove('apex-table-viewport-scroll');
      let css = getComputedStyle(node);
      if (node === state.table.parentElement && node.matches('.table-wrap, .table-scroll, .commercial-table-wrap') &&
          /^(hidden|clip)$/.test(css.overflowX) && node.scrollWidth > node.clientWidth + 1) {
        node.classList.add('apex-table-viewport-scroll');css = getComputedStyle(node);
      }
      const x = clipPattern.test(css.overflowX), y = clipPattern.test(css.overflowY);
      if (x || y) state.clips.push({node,x,y});
      if (!owner && scrollPattern.test(css.overflowX)) owner = node;
    }
    if (state.owner?.node !== owner) {
      state.owner?.tables.delete(state);
      state.owner = owner ? makeOwner(owner) : null;
      state.owner?.tables.add(state);
    }
    const first = [...state.head.rows].flatMap(row => [...row.cells]).find(cell => getComputedStyle(cell).display !== 'none');
    if (first) {
      const background = getComputedStyle(first).backgroundColor;
      if (background !== 'rgba(0, 0, 0, 0)' && background !== 'transparent')
        setStyle(state.head,'--apex-table-head-background',background);
    }
  };
  const register = table => {
    if (!(table instanceof HTMLTableElement) || tables.has(table) || !table.tHead ||
        table.getAttribute('role') === 'presentation' ||
        table.closest('[data-table-viewport="off"]')) return;
    const parentTable = table.parentElement?.closest('table');
    if (parentTable) {
      // Expanded Inventory positions are real nested data tables with their own
      // scroller. Decorative batch mini-tables share their enclosing table instead.
      let ownScroller = false;
      for (let node = table.parentElement; node && node !== parentTable; node = node.parentElement)
        if (scrollPattern.test(getComputedStyle(node).overflowX)) {ownScroller = true;break;}
      if (!ownScroller || (!table.dataset.layoutKey && !table.classList.contains('erp-table'))) return;
    }
    const state = {table,head:table.tHead,clips:[],owner:null,y:0,scale:1};
    tables.set(table,state);table.classList.add('apex-table-viewport');
    resizeObserver?.observe(table);resizeObserver?.observe(state.head);topologyDirty = true;
  };
  const discover = root => {
    if (root.matches?.('table')) register(root);
    root.querySelectorAll?.('table').forEach(register);
  };
  const viewport = () => {
    const visual = window.visualViewport;
    return {left:visual?.offsetLeft || 0,top:visual?.offsetTop || 0,
      right:(visual?.offsetLeft || 0) + (visual?.width || innerWidth),
      bottom:(visual?.offsetTop || 0) + (visual?.height || innerHeight)};
  };
  const activeSurface = () => [...document.querySelectorAll(surfaceSelector)]
    .filter(node => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden')
    .sort((a,b) => ((a.tagName === 'DIALOG' ? 100000 : parseInt(getComputedStyle(a).zIndex,10) || 0) -
                   (b.tagName === 'DIALOG' ? 100000 : parseInt(getComputedStyle(b).zIndex,10) || 0))).pop();
  const measure = (state, bounds, surface, rectFor, priorReads) => {
    const {table,head} = state;
    if (!table.isConnected || !table.getClientRects().length || getComputedStyle(table).visibility === 'hidden' ||
        (surface && !surface.contains(table))) return {state,y:0,visible:false};
    const visible = {...bounds}, nativeBounds = {...bounds}, tableBox = rectFor(table), headBox = rectFor(head);
    for (const clip of state.clips) {
      const box = rectFor(clip.node), scaleX = box.width / (clip.node.offsetWidth || box.width || 1),
        scaleY = box.height / (clip.node.offsetHeight || box.height || 1);
      const left = box.left + clip.node.clientLeft * scaleX, top = box.top + clip.node.clientTop * scaleY;
      if (clip.x) {visible.left = Math.max(visible.left,left);visible.right = Math.min(visible.right,left + clip.node.clientWidth * scaleX);}
      if (clip.y) {visible.top = Math.max(visible.top,top);visible.bottom = Math.min(visible.bottom,top + clip.node.clientHeight * scaleY);}
      if (clip.y && clip.node !== state.owner?.node) {
        nativeBounds.top = Math.max(nativeBounds.top,top);
        nativeBounds.bottom = Math.min(nativeBounds.bottom,top + clip.node.clientHeight * scaleY);
      }
    }
    // Pages that deliberately use document scrolling still respect a fixed or
    // stuck application header. Flex-workspace pages are already clipped below it.
    const topbar = document.querySelector('.topbar');
    if (topbar && !surface) {
      const position = getComputedStyle(topbar).position, box = rectFor(topbar);
      if ((position === 'fixed' || position === 'sticky') && box.bottom > visible.top && box.top <= visible.top)
        visible.top = Math.min(visible.bottom,box.bottom);
    }
    // An expanded detail table keeps its heading below its parent heading, with
    // both original DOM groups still bounded by their respective table ends.
    for (let parent = table.parentElement?.closest('table'); parent; parent = parent.parentElement?.closest('table')) {
      const parentRead = priorReads.get(parent);
      if (parentRead?.inView) visible.top = Math.max(visible.top,
        parentRead.naturalTop + parentRead.y * parentRead.scale + parentRead.headBox.height);
    }
    // offsetHeight rounds fractional row heights; using it as a scale causes
    // visible drift at ordinary zoom. Computed THEAD height retains subpixels.
    const scale = headBox.height / (parseFloat(getComputedStyle(head).height) || headBox.height || 1);
    const naturalTop = headBox.top - state.y * scale;
    const maxY = Math.max(0,tableBox.bottom - naturalTop - headBox.height);
    const y = Math.max(0,Math.min(visible.top - naturalTop,maxY)) / scale;
    const inView = visible.right - visible.left > 24 && visible.bottom - visible.top > headBox.height + barHeight &&
      tableBox.bottom > visible.top + headBox.height && tableBox.top < visible.bottom - barHeight;
    return {state,y,inView,visible,nativeBounds,tableBox,headBox,scale,naturalTop};
  };
  function update() {
    pending = false;
    for (const [table,state] of tables) {
      if (!table.isConnected || table.tHead !== state.head) {
        state.owner?.tables.delete(state);tables.delete(table);resizeObserver?.unobserve(table);resizeObserver?.unobserve(state.head);
        if (table.isConnected) register(table);
      } else if (topologyDirty) topology(state);
    }
    topologyDirty = false;
    for (const [node,state] of owners) if (!node.isConnected || !state.tables.size) {
      hideBar(state);state.bar.remove();resizeObserver?.unobserve(node);owners.delete(node);
    }
    const bounds = viewport(), surface = activeSurface(), rects = new Map();
    const rectFor = node => {if (!rects.has(node)) rects.set(node,node.getBoundingClientRect());return rects.get(node);};
    const priorReads = new Map(), readings = [];
    for (const state of tables.values()) {
      const read = measure(state,bounds,surface,rectFor,priorReads);
      readings.push(read);priorReads.set(state.table,read);
    }
    const byOwner = new Map();
    for (const read of readings) if (read.inView && read.state.owner) {
      const list = byOwner.get(read.state.owner) || [];list.push(read);byOwner.set(read.state.owner,list);
    }
    const barReadings = [];
    for (const state of owners.values()) {
      const read = byOwner.get(state)?.sort((a,b) => b.tableBox.bottom - a.tableBox.bottom)[0];
      if (!read) {barReadings.push({state,show:false});continue;}
      const node = state.node, box = rectFor(node), css = getComputedStyle(node),
        scale = box.width / (node.offsetWidth || box.width || 1), direction = css.direction;
      // Chromium reserves a stable vertical gutter even when no vertical bar is
      // needed, but counts that empty gutter as part of its horizontal viewport.
      // Account for it without probing/moving the live table to measure its end.
      const emptyGutter = css.scrollbarGutter.includes('stable') && css.overflowY !== 'scroll' &&
        node.scrollHeight <= node.clientHeight + 1 ? Math.max(0,node.offsetWidth - node.clientWidth -
          (parseFloat(css.borderLeftWidth) || 0) - (parseFloat(css.borderRightWidth) || 0)) : 0;
      const max = Math.max(0,node.scrollWidth - node.clientWidth - emptyGutter);
      const left = Math.max(read.visible.left,box.left + node.clientLeft * scale);
      const right = Math.min(read.visible.right,box.left + (node.clientLeft + node.clientWidth) * scale);
      const scaleY = box.height / (node.offsetHeight || box.height || 1);
      const nativeBottom = box.top + (node.clientTop + node.clientHeight) * scaleY;
      const nativeHeight = Math.max(0,node.offsetHeight - node.clientHeight - node.clientTop * 2) * scaleY;
      const nativeVisible = nativeBottom + nativeHeight <= read.nativeBounds.bottom + 2 && nativeBottom >= read.nativeBounds.top + barHeight;
      const bottom = Math.min(read.visible.bottom,read.tableBox.bottom);
      const show = max > 1 && right - left > 40 && !nativeVisible &&
        bottom - barHeight > Math.max(read.visible.top,read.headBox.top + read.headBox.height) + 12;
      barReadings.push({state,show,left,width:right-left,top:bottom-barHeight,max,direction,
        value:Math.max(0,Math.min(max,logicalScroll(node,direction,max)))});
    }
    // If an independently scrollable expanded table occupies the same visible
    // bottom edge, give it the reachable bar; the parent resumes outside it.
    for (const read of barReadings) if (read.show && barReadings.some(other => other.show && other !== read &&
        read.state.node.contains(other.state.node) && Math.abs(read.top - other.top) < barHeight &&
        read.left < other.left + other.width && other.left < read.left + read.width)) read.show = false;
    // Geometry above, mutations below: scroll work is constant per table, never per row.
    for (const read of readings) {
      const y = Number.isFinite(read.y) ? read.y : 0;
      if (Math.abs(y - read.state.y) > 0.05) {
        read.state.y = y;setStyle(read.state.head,'--apex-table-head-y',y.toFixed(3) + 'px');
      }
    }
    for (const read of barReadings) {
      const {state} = read;
      if (!read.show) {hideBar(state);continue;}
      const {bar,track} = state;
      state.max = read.max;state.direction = read.direction;
      setStyle(bar,'direction',read.direction);setStyle(bar,'left',read.left + 'px');
      setStyle(bar,'top',read.top + 'px');setStyle(bar,'width',read.width + 'px');
      setStyle(track,'width','calc(100% + ' + read.max + 'px)');
      setAttr(bar,'aria-valuenow',String(Math.round(read.value / read.max * 100)));
      if (!state.node.hasAttribute('tabindex')) state.node.tabIndex = 0;
      if (!state.visible) {
        bar.hidden = false;state.visible = true;
        if (typeof bar.showPopover === 'function') {try {bar.showPopover();} catch (_) {/* fixed fallback */}}
      }
      const raw = rawScroll(read.value,read.direction,read.max);
      if (Math.abs(bar.scrollLeft - raw) > 0.5) {state.syncValue = read.value;bar.scrollLeft = raw;}
    }
  }
  discover(document);
  new MutationObserver(records => {
    let changed = false;
    for (const record of records) {
      if (record.target.closest?.('.apex-table-viewport-bar')) continue;
      if (record.type === 'attributes' && record.target.tagName === 'THEAD' &&
          record.attributeName === 'style' && tables.has(record.target.parentElement)) continue;
      if (record.type === 'childList') {
        record.addedNodes.forEach(node => {if (node instanceof HTMLElement && !node.classList.contains('apex-table-viewport-bar')) discover(node);});
        // A THEAD can arrive after its enclosing AJAX table.
        const table = record.target.closest?.('table');if (table) register(table);
      }
      changed = true;
    }
    if (changed) schedule(true);
  }).observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style','hidden','open','dir']});
  new MutationObserver(() => schedule(true)).observe(document.documentElement,
    {attributes:true,attributeFilter:['class','style','data-theme','dir']});
  document.addEventListener('scroll',event => {
    if (!event.target.classList?.contains('apex-table-viewport-bar')) schedule();
  },{capture:true,passive:true});
  document.addEventListener('apex:layout-sections-changed',()=>schedule(true));
  document.addEventListener('apex:register-ready',()=>schedule(true));
  window.addEventListener('resize',() => schedule(true),{passive:true});
  window.visualViewport?.addEventListener('resize',() => schedule(),{passive:true});
  window.visualViewport?.addEventListener('scroll',() => schedule(),{passive:true});
  window.addEventListener('afterprint',() => schedule(true));
  document.fonts?.ready.then(() => schedule());
  window.ApexTableViewport = Object.freeze({refresh:() => {discover(document);schedule(true);}});
  schedule(true);
})();
