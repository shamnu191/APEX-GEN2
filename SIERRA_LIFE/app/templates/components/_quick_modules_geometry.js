/* One shell-relative frame for cached first paint and the interactive dock.
 * The existing ERP scrollport owns its scrollbar: no gutter or content padding
 * is created here, and nested records/tables never become docking references. */
(() => {
  'use strict';
  const instances = new WeakMap();
  const number = value => Number.parseFloat(value) || 0;
  function box(element) {
    const rect = element.getBoundingClientRect(), style = getComputedStyle(element);
    const borderLeft = number(style.borderLeftWidth), borderRight = number(style.borderRightWidth);
    const borderTop = number(style.borderTopWidth), borderBottom = number(style.borderBottomWidth);
    const extraWidth = style.boxSizing === 'border-box' ? 0 : borderLeft + borderRight + number(style.paddingLeft) + number(style.paddingRight);
    const extraHeight = style.boxSizing === 'border-box' ? 0 : borderTop + borderBottom + number(style.paddingTop) + number(style.paddingBottom);
    const scaleX = rect.width / (number(style.width) + extraWidth || element.offsetWidth || 1) || 1;
    const scaleY = rect.height / (number(style.height) + extraHeight || element.offsetHeight || 1) || 1;
    // clientLeft includes a real left-hand scrollbar (for example RTL). The
    // difference is zero for hidden/overlay scrollbars and non-overflow pages.
    const gutter = Math.max(0, element.offsetWidth - element.clientWidth - borderLeft - borderRight);
    const leftGutter = Math.min(gutter, Math.max(0, element.clientLeft - borderLeft));
    const rightGutter = gutter - leftGutter;
    return {rect, scaleX, scaleY, borderLeft, borderTop,
      left: rect.left + borderLeft * scaleX, right: rect.right - borderRight * scaleX,
      top: rect.top + borderTop * scaleY, bottom: rect.bottom - borderBottom * scaleY,
      leftGutter, rightGutter};
  }
  function attach(dock) {
    if (!dock) return null;
    if (instances.has(dock)) return instances.get(dock);
    const shell = document.getElementById('apexErpContainer');
    const scrollport = document.getElementById('apexMainContent');
    if (!shell || !scrollport) return null;
    // Keep the overlay on the main shell even when content is replaced in place.
    if (dock.parentElement !== shell) shell.append(dock);
    let queued = false, signature = '', overlaySignature = '', overlay = null, probe = null;
    function overlayTrack(content) {
      const style = getComputedStyle(scrollport);
      const key = [content.left, content.right, content.top, content.bottom,
        content.leftGutter, content.rightGutter, scrollport.scrollHeight, scrollport.clientHeight,
        style.overflowY, style.direction, style.scrollbarWidth,
        document.readyState, scrollport.dataset.auroraRenderStage || ''].join(':');
      if (key === overlaySignature) return;
      overlaySignature = key;
      overlay = null;
      dock.classList.remove('aqm-scrollbar-yield');
      if (content.leftGutter || content.rightGutter || scrollport.scrollHeight <= scrollport.clientHeight ||
          !/^(auto|scroll|overlay)$/.test(style.overflowY) || style.scrollbarWidth === 'none') return;
      const y = (Math.max(content.top, 0) + Math.min(content.bottom, window.innerHeight)) / 2;
      if (y <= content.top || y >= content.bottom || content.right <= content.left) return;
      if (!probe) {
        // Native overlay scrollbars expose no client-width gutter. A transparent
        // descendant lets native hit-testing distinguish their real interaction
        // track from the content behind it. It occupies no flow/scrolling space.
        probe = document.createElement('span');
        probe.id = 'apexQuickModulesScrollbarProbe';
        probe.setAttribute('aria-hidden', 'true');
        probe.style.setProperty('visibility', 'visible', 'important');
        scrollport.append(probe);
      }
      Object.assign(probe.style, {display: 'block', left: `${scrollport.scrollLeft}px`,
        top: `${scrollport.scrollTop + (y - content.top) / content.scaleY - 1}px`,
        width: `${scrollport.clientWidth}px`});
      dock.classList.add('aqm-scrollbar-yield');
      try {
        const hit = x => document.elementFromPoint(x, y);
        const center = (content.left + content.right) / 2;
        if (!scrollport.contains(hit(center))) return; // A dialog may be above us.
        function extent(edge, direction) {
          if (hit(edge + direction) !== scrollport) return 0;
          let near = 0, far = Math.abs(center - edge);
          while (far - near > .25) {
            const distance = (near + far) / 2;
            if (hit(edge + direction * distance) === scrollport) near = distance;
            else far = distance;
          }
          return near;
        }
        const left = extent(content.left, 1), right = extent(content.right, -1);
        if (left || right) overlay = {left, right, bounds: content};
      } finally {
        probe.style.display = 'none';
        dock.classList.remove('aqm-scrollbar-yield');
      }
    }
    function update() {
      queued = false;
      if (!shell.isConnected || !dock.isConnected) return;
      const frame = box(shell), content = box(scrollport);
      if (!frame.rect.width || !frame.rect.height) return;
      overlayTrack(content);
      const viewport = window.visualViewport;
      const visibleLeft = viewport?.offsetLeft || 0;
      const visibleRight = visibleLeft + (viewport?.width || window.innerWidth);
      const visibleTop = viewport?.offsetTop || 0;
      const visibleBottom = visibleTop + (viewport?.height || window.innerHeight);
      let left = Math.max(frame.left + frame.leftGutter * frame.scaleX, visibleLeft);
      let right = Math.min(frame.right - frame.rightGutter * frame.scaleX, visibleRight);
      if (scrollport.getClientRects().length) {
        if (content.leftGutter) left = Math.max(left, content.left + content.leftGutter * content.scaleX);
        if (content.rightGutter) right = Math.min(right, content.right - content.rightGutter * content.scaleX);
      }
      // Long legacy forms can extend the shell beyond the viewport. Use its
      // visible portion, without changing their native scrolling or saved ratio.
      const top = Math.max(frame.top, visibleTop), bottom = Math.max(top, Math.min(frame.bottom, visibleBottom));
      const values = {
        left: (left - frame.left) / frame.scaleX + shell.scrollLeft,
        top: (top - frame.top) / frame.scaleY + shell.scrollTop,
        width: Math.max(0, (right - left) / frame.scaleX),
        height: Math.max(0, (bottom - top) / frame.scaleY)
      };
      const next = Object.values(values).map(value => Math.round(value * 1000) / 1000).join(':');
      if (next === signature) return;
      signature = next;
      for (const [name, value] of Object.entries(values)) dock.style[name] = `${value}px`;
      dock.dispatchEvent(new Event('apex:quick-modules-geometry'));
    }
    function schedule() {
      if (!queued) { queued = true; requestAnimationFrame(update); }
    }
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(schedule);
      observer.observe(shell);
      observer.observe(scrollport);
    }
    // Watch only shell attributes. Inner table/card mutations and scrolling do
    // not scan the DOM or cause measurements; resize observation handles a real
    // scrollbar appearing/disappearing after their content changes.
    if (typeof MutationObserver !== 'undefined') {
      const observer = new MutationObserver(schedule);
      for (const node of [document.documentElement, document.body, shell, scrollport]) {
        observer.observe(node, {attributes: true, attributeFilter: ['class', 'style', 'dir', 'hidden', 'data-theme']});
      }
      // A theme or optional module stylesheet can change scrollbar presentation
      // without changing the overlay scrollport's zero-width gutter.
      observer.observe(document.head, {childList: true, subtree: true, characterData: true});
    }
    window.addEventListener('resize', schedule);
    window.addEventListener('pageshow', schedule);
    window.visualViewport?.addEventListener('resize', schedule);
    window.visualViewport?.addEventListener('scroll', schedule);
    document.addEventListener('fullscreenchange', schedule);
    document.addEventListener('apex:layout-sections-changed', schedule);
    document.addEventListener('apex:register-ready', schedule);
    document.addEventListener('toggle', schedule, true);
    document.addEventListener('scroll', event => {
      // Scrolling descendants cannot move this shell child. Only a scrolling
      // ancestor/document can change the visible shell rectangle.
      if (event.target === document || event.target === shell ||
          (event.target instanceof Element && event.target.contains(shell))) schedule();
    }, {capture: true, passive: true});
    document.addEventListener('pointermove', event => {
      // Keep the approved 32px visual flush to the border on overlay systems.
      // Yield only over the actual native scrollbar interaction track; pointer
      // movement elsewhere uses the normal controls. No guessed gutter is kept.
      const toggle = document.getElementById('apexQuickModulesToggle');
      if (toggle?.hasPointerCapture?.(event.pointerId)) return;
      if (!overlay) { dock.classList.remove('aqm-scrollbar-yield'); return; }
      const {bounds, left, right} = overlay;
      const onTrack = event.clientY >= bounds.top && event.clientY <= bounds.bottom &&
        ((left && event.clientX >= bounds.left && event.clientX < bounds.left + left) ||
         (right && event.clientX <= bounds.right && event.clientX > bounds.right - right));
      dock.classList.toggle('aqm-scrollbar-yield', Boolean(onTrack));
    }, {capture: true, passive: true});
    const instance = Object.freeze({update, schedule});
    instances.set(dock, instance);
    update();
    return instance;
  }
  window.ApexQuickModulesGeometry = Object.freeze({attach});
})();
