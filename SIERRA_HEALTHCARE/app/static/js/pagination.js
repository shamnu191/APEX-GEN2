/* Responsive presentation for server-owned ERP pages. No records are prefetched. */
(() => {
  'use strict';
  const observed = new WeakSet();
  const positive = value => Math.max(1, Math.trunc(Number(value) || 1));
  function numbers(page, pages, size = 10) {
    pages = positive(pages); page = Math.min(positive(page), pages);
    size = Math.min(10, positive(size), pages);
    const start = Math.max(1, Math.min(page - Math.floor(size / 2), pages - size + 1));
    return Array.from({length: size}, (_, index) => start + index);
  }
  function fit(root) {
    if (!root.isConnected || root.hidden || !root.getClientRects().length) return;
    const controls = root.querySelector('[data-pagination-controls]');
    const choices = [...root.querySelectorAll('[data-page-number]')];
    if (!controls || !choices.length) return;
    // Compact list footers own their numeric rail; legacy fitting must not
    // enlarge buttons, hide links or count only First/Last against its width.
    if(root.classList.contains('apex-list-footer')){
      root.classList.remove('apex-pagination-compact');choices.forEach(choice=>{choice.hidden=false;});
      root.dataset.visiblePages=String(choices.length);return;
    }
    const width = controls.clientWidth;
    if (!width) return;
    root.classList.toggle('apex-pagination-compact', width < 460);
    const edges = [...controls.querySelectorAll('[data-page-boundary]')];
    const gap = parseFloat(getComputedStyle(controls).columnGap) || 0;
    choices.forEach(choice => { choice.hidden = false; });
    const choiceWidth = Math.max(...choices.map(choice => choice.getBoundingClientRect().width));
    const edgeWidth = edges.reduce((total, edge) => total + edge.getBoundingClientRect().width, 0);
    const available = width - edgeWidth - gap * edges.length;
    let count = Math.min(10, choices.length, Math.max(1, Math.floor((available + gap) / (choiceWidth + gap))));
    // Small touch screens keep larger targets and a short, readable window.
    if (matchMedia('(max-width: 600px)').matches) count = Math.min(count, 5);
    const wanted = new Set(numbers(root.dataset.page, root.dataset.pages, count));
    choices.forEach(choice => { choice.hidden = !wanted.has(Number(choice.dataset.pageNumber)); });
    root.dataset.visiblePages = String(count);
    if (root.contains(document.activeElement) && document.activeElement.hidden) {
      root.querySelector('[aria-current="page"]')?.focus({preventScroll: true});
    }
  }
  const pending = new Set(); let scheduled = false;
  function schedule(root) {
    pending.add(root);
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => { scheduled = false; const roots = [...pending]; pending.clear(); roots.forEach(fit); });
  }
  const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(entries => entries.forEach(entry => schedule(entry.target))) : null;
  function observe(root) {
    if (!observed.has(root)) {
      observed.add(root); root.dataset.apexPaginationObserved = '1'; observer?.observe(root);
    }
    schedule(root);
  }
  function edge(label, target, disabled, callback, boundary) {
    const button = document.createElement('button'); button.type = 'button';
    button.className = 'btn btn-ghost pagination-nav'; button.disabled = disabled;
    button.dataset.pageBoundary = boundary; button.dataset.targetPage = String(target);
    button.setAttribute('aria-label', label + ' page'); button.title = label + ' page';
    const text = document.createElement('span'); text.className = 'pagination-edge-label'; text.textContent = label;
    const icon = document.createElement('span'); icon.className = 'pagination-edge-icon'; icon.setAttribute('aria-hidden', 'true'); icon.textContent = boundary === 'first' ? '«' : '»';
    button.append(text, icon); button.addEventListener('click', () => { if (!button.disabled) callback(target); }); return button;
  }
  function mount(root, options = {}) {
    if (!root) return;
    const pages = positive(options.pages ?? Math.ceil(Number(options.total||0)/Number(options.perPage||options.per_page||10))), page = Math.min(positive(options.page), pages);
    root.classList.add('apex-pagination'); root.dataset.apexPagination = '';
    root.dataset.page = String(page); root.dataset.pages = String(pages);
    root.setAttribute('aria-label', options.ariaLabel || 'Pagination');
    const callback = target => {
      if (options.disabled || target === page || target < 1 || target > pages) return;
      options.onPageChange?.(target);
    };
    const fragment = document.createDocumentFragment();
    if (options.label !== false) {
      const label = document.createElement('span'); label.className = 'apex-pagination-status';
      label.textContent = options.label || `Page ${page} of ${pages}${options.total == null ? '' : ` · ${options.total} ${options.recordLabel || 'records'}`}`;
      label.setAttribute('role', 'status'); fragment.append(label);
    }
    const controls = document.createElement('nav'); controls.className = 'pagination-actions';
    controls.dataset.paginationControls = ''; controls.setAttribute('aria-label', options.ariaLabel || 'Pagination');
    controls.append(edge('First', 1, Boolean(options.disabled) || page <= 1, callback, 'first'));
    for (const number of numbers(page, pages)) {
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'pagination-page' + (number === page ? ' is-active' : '');
      button.textContent = String(number); button.dataset.pageNumber = String(number);
      button.setAttribute('aria-label', `Page ${number}`);
      if (number === page) button.setAttribute('aria-current', 'page');
      button.disabled = Boolean(options.disabled); button.addEventListener('click', () => callback(number)); controls.append(button);
    }
    controls.append(edge('Last', pages, Boolean(options.disabled) || page >= pages, callback, 'last'));
    fragment.append(controls); root.replaceChildren(fragment); observe(root);
  }
  function refresh(scope = document) {
    if (scope.matches?.('[data-apex-pagination]')) observe(scope);
    scope.querySelectorAll?.('[data-apex-pagination]').forEach(observe);
  }
  function enhance(root, options = {}) {
    if (!root) return;
    // Preserve existing field IDs and state hooks owned by the workflow. Only
    // their old visual controls are replaced, so loading/dirty guards survive.
    let host = [...root.children].find(child => child.dataset.paginationReplacement === '1');
    if (!host) {
      host = document.createElement('div'); host.dataset.paginationReplacement = '1';
      for (const child of options.legacy || [...root.children]) child?.setAttribute('data-pagination-legacy', '');
      root.append(host);
    }
    mount(host, options);
  }
  window.ApexPagination = Object.freeze({mount, enhance, numbers, refresh});
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => refresh(), {once: true}); else refresh();
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType === 1) refresh(node);
    }
  }).observe(document.documentElement, {childList: true, subtree: true});
  window.addEventListener('resize', () => refresh());
  window.addEventListener('pageshow', () => refresh());
})();
