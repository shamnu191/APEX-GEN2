/* APEX shared data-entry navigation. Presentation only: no value changes,
 * submissions, clicks, requests, or business state. Module controls retain all
 * their existing non-Tab keyboard handlers and explicit Save/Confirm actions. */
(() => {
  'use strict';
  if (window.ApexKeyboardNavigation) return;

  const controls = 'input,select,textarea,button,a[href],summary,[tabindex],[contenteditable]';
  const fields = 'input,select,textarea,[contenteditable]';
  const excluded = 'dialog,.aurora-launcher,[data-keyboard-navigation="native"],[data-keyboard-navigation="off"]';
  const tables = new WeakSet();
  const scopes = new WeakSet();
  const readonlyTabs = new WeakMap();
  let entryIntent = null;
  let moving = false;

  const isField = el => el.matches('select,textarea') ||
    (el.matches('input') && !['hidden', 'button', 'submit', 'reset', 'image'].includes(el.type)) ||
    el.isContentEditable;
  const isReadonly = el => el.readOnly === true || el.getAttribute('aria-readonly') === 'true';
  const isExcluded = el => Boolean(el.closest(excluded));
  const isExposed = el => {
    if (!el.isConnected || el.closest('[hidden],[inert],[aria-hidden="true"]') || isExcluded(el)) return false;
    for (let parent = el.parentElement; parent; parent = parent.parentElement) {
      if (parent.matches('details:not([open])')) {
        const summary = [...parent.children].find(child => child.tagName === 'SUMMARY');
        if (!summary?.contains(el)) return false;
      }
    }
    const style = getComputedStyle(el);
    return el.getClientRects().length > 0 && style.visibility !== 'hidden' && style.visibility !== 'collapse';
  };
  const isEligible = el => {
    if (!(el instanceof HTMLElement) || !isExposed(el) || el.matches(':disabled') ||
        el.getAttribute('aria-disabled') === 'true' || (isField(el) && isReadonly(el))) return false;
    if (el.matches('input[type="hidden"]')) return false;
    if (el.tabIndex < 0) {
      // An outer contenteditable is natively tabbable without a tabindex attribute.
      if (!el.isContentEditable || el.hasAttribute('tabindex') || el.parentElement?.isContentEditable) return false;
    }
    return true;
  };
  const tabStops = root => {
    const eligible = [...root.querySelectorAll(controls)].filter(isEligible);
    // Keep native radio-group Tab behavior; arrow keys still belong to the radio.
    return eligible.filter(el => {
      if (!el.matches('input[type="radio"]') || !el.name) return true;
      const group = eligible.filter(other => other.matches('input[type="radio"]') &&
        other.name === el.name && other.form === el.form && other.getRootNode() === el.getRootNode());
      return el === (group.find(other => other.checked) || group[0]);
    });
  };
  const inBody = (el, table) => [...table.tBodies].some(body => body.contains(el));
  const hasOwnData = table => [...table.querySelectorAll(fields)].some(el =>
    el.closest('table') === table && inBody(el, table) && isField(el) && isEligible(el) &&
    !el.matches('input[type="checkbox"],input[type="radio"]'));
  const ownerTable = el => {
    let owner = el.closest('table');
    if (!owner) return null;
    for (let parent = owner.parentElement?.closest('table'); parent; parent = parent.parentElement?.closest('table')) {
      if (hasOwnData(parent)) owner = parent;
    }
    return owner;
  };
  const sequenceFor = table => {
    if (isExcluded(table) || table.getAttribute('role') === 'presentation') return null;
    const natural = tabStops(table).filter(el => inBody(el, table) && ownerTable(el) === table);
    const data = natural.filter(isField);
    // Selection-only report tables keep their browser-native order.
    if (!data.some(el => !el.matches('input[type="checkbox"],input[type="radio"]'))) return null;
    const actions = natural.filter(el => !isField(el));
    return {natural, ordered: [...data, ...actions]};
  };

  // Only readonly/ARIA-disabled data fields need a native-order correction in
  // ordinary forms. Restore the exact original tabindex when Edit is enabled.
  const syncReadonly = el => {
    if (!(el instanceof HTMLElement) || !el.matches(fields) || isExcluded(el)) return;
    const inactive = isReadonly(el) || el.getAttribute('aria-disabled') === 'true';
    if (inactive) {
      if (!readonlyTabs.has(el) || el.getAttribute('tabindex') !== '-1') {
        readonlyTabs.set(el, el.getAttribute('tabindex'));
      }
      if (el.getAttribute('tabindex') !== '-1') el.setAttribute('tabindex', '-1');
    } else if (readonlyTabs.has(el)) {
      const original = readonlyTabs.get(el);
      readonlyTabs.delete(el);
      if (el.getAttribute('tabindex') === '-1') {
        if (original === null) el.removeAttribute('tabindex');
        else el.setAttribute('tabindex', original);
      }
    }
  };

  const scrollable = (el, axis) => {
    const style = getComputedStyle(el);
    return /(auto|scroll|overlay|hidden)/.test(axis === 'x' ? style.overflowX : style.overflowY) &&
      (axis === 'x' ? el.scrollWidth > el.clientWidth + 1 : el.scrollHeight > el.clientHeight + 1);
  };
  const reveal = target => {
    if (!target.isConnected || !isExposed(target)) return;
    const pageX = window.scrollX;
    const table = target.closest('table');
    for (let box = target.parentElement; box && box !== document.body && box !== document.documentElement; box = box.parentElement) {
      if (scrollable(box, 'x')) {
        const bounds = box.getBoundingClientRect();
        let left = bounds.left + box.clientLeft + 8;
        let right = bounds.left + box.clientLeft + box.clientWidth - 8;
        // Do not reveal a field underneath sticky left/right Action cells.
        const row = target.closest('tr');
        if (row) for (const cell of row.cells) {
          if (cell.contains(target)) continue;
          const style = getComputedStyle(cell), rect = cell.getBoundingClientRect();
          if (style.position !== 'sticky') continue;
          if (style.left !== 'auto' && rect.left <= left) left = Math.max(left, rect.right + 8);
          if (style.right !== 'auto' && rect.right >= right) right = Math.min(right, rect.left - 8);
        }
        const rect = target.getBoundingClientRect();
        if (rect.width > right - left || rect.left < left) box.scrollLeft += rect.left - left;
        else if (rect.right > right) box.scrollLeft += rect.right - right;
      }
      if (scrollable(box, 'y')) {
        const bounds = box.getBoundingClientRect();
        const head = table?.tHead?.getBoundingClientRect();
        const top = Math.max(bounds.top + box.clientTop + 8,
          head && head.bottom > bounds.top && head.top < bounds.bottom ? head.bottom + 8 : bounds.top + 8);
        const bottom = bounds.top + box.clientTop + box.clientHeight - 8;
        const rect = target.getBoundingClientRect();
        if (rect.top < top) box.scrollTop += rect.top - top;
        else if (rect.bottom > bottom) box.scrollTop += rect.bottom - bottom;
      }
    }
    // Vertical page movement is allowed; horizontal page position is preserved.
    const head = table?.tHead?.getBoundingClientRect();
    const topbar = document.querySelector('.topbar')?.getBoundingClientRect();
    let top = topbar && topbar.top <= 0 && topbar.bottom > 0 ? topbar.bottom + 8 : 8;
    if (head && head.top <= top && head.bottom > top) top = head.bottom + 8;
    const rect = target.getBoundingClientRect();
    const delta = rect.top < top ? rect.top - top : rect.bottom > innerHeight - 8 ? rect.bottom - innerHeight + 8 : 0;
    if (delta || window.scrollX !== pageX) window.scrollTo({left: pageX, top: window.scrollY + delta, behavior: 'instant'});
  };
  const focus = target => {
    moving = true;
    target.focus({preventScroll: true});
    moving = false;
    reveal(target);
    // The existing table viewport synchronizes its sticky heading on scroll.
    requestAnimationFrame(() => { if (document.activeElement === target) reveal(target); });
    return document.activeElement === target;
  };

  const outsideTarget = (table, sequence, reverse) => {
    const dialog = table.closest('.erp-modal.open,[role="dialog"][aria-modal="true"]');
    const stops = tabStops(dialog || document);
    const outside = stops.filter(el => !inBody(el, table));
    const edge = reverse ? sequence.natural[0] : sequence.natural[sequence.natural.length - 1];
    const side = reverse ? Node.DOCUMENT_POSITION_PRECEDING : Node.DOCUMENT_POSITION_FOLLOWING;
    const adjacent = outside.filter(el => edge.compareDocumentPosition(el) & side);
    if (adjacent.length) return reverse ? adjacent[adjacent.length - 1] : adjacent[0];
    // Match the existing modal containment, without altering its own handler.
    if (dialog) return reverse ? (outside[outside.length - 1] || sequence.ordered.at(-1)) : (outside[0] || sequence.ordered[0]);
    return null;
  };
  const letBrowserExit = sequence => {
    // At the very end of a document, let the browser reach its own chrome. A
    // virtual action earlier in the DOM must not send Tab back into the data run.
    const saved = sequence.natural.map(el => [el, el.getAttribute('tabindex')]);
    for (const [el] of saved) el.setAttribute('tabindex', '-1');
    setTimeout(() => {
      for (const [el, value] of saved) if (el.isConnected && el.getAttribute('tabindex') === '-1') {
        if (value === null) el.removeAttribute('tabindex');
        else el.setAttribute('tabindex', value);
      }
    }, 0);
  };
  const onTableKeydown = (event, table) => {
    if (event.key !== 'Tab' || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
    const active = document.activeElement;
    if (!(active instanceof HTMLElement) || ownerTable(active) !== table || !inBody(active, table)) return;
    const sequence = sequenceFor(table);
    if (!sequence) return;
    const index = sequence.ordered.indexOf(active);
    if (index < 0) return;
    const next = sequence.ordered[index + (event.shiftKey ? -1 : 1)] || outsideTarget(table, sequence, event.shiftKey);
    if (!next) { letBrowserExit(sequence); return; }
    event.preventDefault();
    // Older module-specific modal traps do not all check defaultPrevented.
    // A handled table movement must not be processed a second time by them.
    event.stopPropagation();
    focus(next);
  };

  const registerScope = scope => {
    if (!scope || scopes.has(scope)) return;
    scopes.add(scope);
    // This observer records direction only. It never prevents a key, changes
    // focus, or intercepts Tab outside an editable table. It makes reverse entry
    // from a table's following Save/Cancel control match the virtual action run.
    scope.addEventListener('keydown', event => {
      if (event.key !== 'Tab' || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
      const intent = {event, source: document.activeElement, reverse: event.shiftKey};
      entryIntent = intent;
      setTimeout(() => { if (entryIntent === intent) entryIntent = null; }, 0);
    }, true);
    scope.addEventListener('pointerdown', () => { entryIntent = null; }, true);
  };
  const registerTable = table => {
    if (tables.has(table) || isExcluded(table)) return;
    tables.add(table);
    registerScope(table.closest('.erp-modal,[role="dialog"],#apexMainContent,form,.panel') || table.parentElement);
    // Observe the surrounding content for boundary entry as well as its form.
    registerScope(table.closest('.erp-modal,#apexMainContent'));
    table.addEventListener('keydown', event => onTableKeydown(event, table));
    table.addEventListener('focusin', event => {
      const target = event.target;
      if (!(target instanceof HTMLElement) || ownerTable(target) !== table || !inBody(target, table)) return;
      const intent = entryIntent;
      if (!moving && intent && !intent.event.defaultPrevented && !inBody(intent.source, table)) {
        const sequence = sequenceFor(table);
        const edge = intent.reverse ? sequence?.ordered.at(-1) : sequence?.ordered[0];
        entryIntent = null;
        if (edge && edge !== target) { focus(edge); return; }
      }
      if (isField(target) && isEligible(target)) requestAnimationFrame(() => {
        if (document.activeElement === target) reveal(target);
      });
    });
  };
  const discover = root => {
    if (!(root instanceof Element) && root !== document) return;
    if (root instanceof Element) {
      if (root.matches('table')) registerTable(root);
      if (root.matches(fields)) syncReadonly(root);
    }
    root.querySelectorAll('table').forEach(registerTable);
    root.querySelectorAll(fields).forEach(syncReadonly);
  };
  const start = () => {
    discover(document);
    new MutationObserver(records => {
      for (const record of records) {
        if (record.type === 'attributes') syncReadonly(record.target);
        else for (const node of record.addedNodes) if (node instanceof Element) discover(node);
      }
    }).observe(document.body, {childList: true, subtree: true, attributes: true,
      attributeFilter: ['readonly', 'aria-readonly', 'aria-disabled', 'tabindex']});
  };
  window.ApexKeyboardNavigation = Object.freeze({refresh: () => discover(document)});
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, {once: true});
  else start();
})();
