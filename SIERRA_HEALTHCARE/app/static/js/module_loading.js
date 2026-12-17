/* 0129: presentation-only module readiness, native navigation and local reads.
 * No fetch interception, navigation router, request replay or business writes.
 * A caller completes an essential task only AFTER its response is rendered.
 */
(() => {
  'use strict';
  const cfg = window.APEX_MODULE_LOADING_CONFIG;
  const overlay = document.getElementById('apexModuleLoading');
  const content = document.getElementById('apexMainContent');
  if (!cfg || !overlay || !content) return;
  const html = document.documentElement;
  const title = document.getElementById('apexModuleLoadingTitle');
  const message = document.getElementById('apexModuleLoadingMessage');
  const retryButton = document.getElementById('apexModuleLoadingRetry');
  const returnButton = document.getElementById('apexModuleLoadingReturn');
  const loginLink = document.getElementById('apexModuleLoadingLogin');
  const artwork = overlay.querySelector('.apex-data-art');
  const tasks = new Map(), keys = new Map(), groups = new WeakMap();
  let serial = 0, domReady = false, initialComplete = false, navigation = null;
  let showTimer = null, initialTimer = null, navigationTimer = null, retry = null;
  let suspended = Boolean(html.dataset.workspaceTransition === 'pending');
  let priorInert = content.inert, blockedByUs = false;
  const label = value => String(value || cfg.label || 'ERP').replace(/\s+/g, ' ').trim().slice(0, 110);
  const dataLabel = value => /\bdata$/i.test(value) ? value : `${value} Data`;
  const emit = (name, detail = {}) => window.dispatchEvent(new CustomEvent('apex:module-' + name, {detail}));
  const workspaceBusy = () => suspended || html.dataset.workspaceTransition === 'pending' || document.body.classList.contains('workspace-transition-open');
  const activeEssential = () => [...tasks.values()].filter(task => task.essential && task.state !== 'cancelled' && task.state !== 'done');
  const header = document.querySelector('.topbar');
  const tabs = document.getElementById('apexWorkspaceTabs');
  const sizeHeader = () => {
    if (!header) return;
    const height = header.getBoundingClientRect().height + (tabs?.getBoundingClientRect().height || 0);
    document.querySelector('.main-area')?.style.setProperty('--apex-module-header-height', Math.ceil(height) + 'px');
  };
  sizeHeader();
  if (header && window.ResizeObserver) {
    const observer = new ResizeObserver(sizeHeader);
    observer.observe(header);
    if (tabs) observer.observe(tabs);
  }

  function setBlocked(value) {
    if (value && !blockedByUs) { priorInert = content.inert; content.inert = true; blockedByUs = true; }
    else if (!value && blockedByUs) { content.inert = priorInert; blockedByUs = false; }
    content.setAttribute('aria-busy', value ? 'true' : 'false');
  }
  function hide() {
    clearTimeout(showTimer); showTimer = null;
    clearTimeout(window.APEX_MODULE_LOADING_SHOW);
    overlay.hidden = true; overlay.classList.remove('is-error', 'is-navigating');
    delete html.dataset.moduleLoading; delete html.dataset.moduleLoadingLocal;
    setBlocked(false);
  }
  function showLoading(name, navigationMode = false) {
    if (workspaceBusy()) { hide(); return; }
    if(!navigationMode&&content.dataset.auroraRenderStage==='preparing'){hide();return;}
    const selected = label(name);
    title.textContent = `Preparing ${dataLabel(selected)}…`;
    message.textContent = navigationMode ? 'Loading the selected page. You can choose another module above.' : 'Loading the information needed for this page.';
    overlay.classList.remove('is-error'); overlay.classList.toggle('is-navigating', navigationMode); retry = null;
    retryButton.hidden = true; loginLink.hidden = true; returnButton.hidden = !navigationMode;
    overlay.hidden = false; html.dataset.moduleLoading = 'loading';
    setBlocked(true);
    emit('loading', {label: selected, navigation: navigationMode});
  }
  function failureInfo(error, name) {
    const status = Number(error?.status || 0);
    if (status === 401) return {title: 'Sign in to continue', message: 'Your session has expired. Sign in and reopen this page.', status};
    if (status === 403) return {title: 'Permission denied', message: `Your account does not currently have access to ${label(name)}. You can choose another authorized module.`, status};
    if (status >= 500) return {title: `Unable to load ${label(name)} data.`, message: 'The server could not finish this request. Retry when ready.', status};
    if (!navigator.onLine || error?.name === 'TypeError' || error?.code === 'NETWORK') return {title: `Unable to load ${label(name)} data.`, message: 'The connection was interrupted. Check your connection and retry.', status};
    return {title: `Unable to load ${label(name)} data.`, message: String(error?.message || 'The required information could not be loaded. Please retry.').slice(0, 500), status};
  }
  function showFailure(task) {
    if (workspaceBusy()) { hide(); return; }
    clearTimeout(showTimer); clearTimeout(window.APEX_MODULE_LOADING_SHOW);
    const info = failureInfo(task.error, task.label);
    title.textContent = info.title; message.textContent = info.message;
    overlay.hidden = false; overlay.classList.remove('is-navigating'); overlay.classList.add('is-error'); html.dataset.moduleLoading = 'loading';
    retry = typeof task.retry === 'function' ? task.retry : null;
    retryButton.hidden = !retry || info.status === 401 || info.status === 403;
    loginLink.hidden = info.status !== 401; loginLink.href = cfg.loginUrl;
    returnButton.hidden = !navigation;
    setBlocked(true); emit('failed', {label: task.label, status: info.status});
  }
  function refresh() {
    if (workspaceBusy()) { hide(); return; }
    if (navigation) {
      if (navigation.error) showFailure(navigation);
      return;
    }
    const required = activeEssential();
    const failed = required.find(task => task.state === 'failed');
    if (failed) { showFailure(failed); return; }
    if (!domReady || required.length) {
      // Interaction is gated immediately; the reveal threshold only decides
      // whether the visual indicator is needed for this particular load.
      setBlocked(content.dataset.auroraRenderStage!=='preparing');
      if (html.dataset.moduleLoading === 'loading') showLoading(cfg.label);
      else if (!showTimer) showTimer = setTimeout(() => {showTimer = null; if (!domReady || activeEssential().length) showLoading(cfg.label);}, Math.max(0, 120 - (performance.now() - (window.APEX_MODULE_LOADING_STARTED || 0))));
      return;
    }
    hide(); clearTimeout(initialTimer);
    if (!initialComplete) { initialComplete = true; emit('ready', {label: cfg.label, elapsed: performance.now() - (window.APEX_MODULE_LOADING_STARTED || performance.now())}); }
  }
  document.addEventListener('apex:register-ready',refresh);
  function hostFor(value) {
    let host = value instanceof Element ? value : null;
    const visible = node => node && node.getClientRects().length && !node.closest('[hidden]');
    const areas='[data-results-region],#aaResults,#invoiceListResults,.aw-index,.ar-queue,.schedule-queue,.table-wrap';
    if(!host || host===content || host.matches('body,.content-wrap,.aurora-workspace'))
      host=[...content.querySelectorAll(areas)].find(visible)||content;
    else if(host.matches('.panel'))host=[...host.querySelectorAll(areas)].find(visible)||host;
    if(host.matches('table,thead,tbody,tr'))host=host.closest('.table-wrap')||host.parentElement;
    return host||content;
  }
  function localGroup(host) {
    let group = groups.get(host);
    if (group) return group;
    const node = document.createElement('div'); node.className = 'apex-data-local'; node.hidden = true;
    node.setAttribute('role', 'status'); node.setAttribute('aria-live', 'polite');
    node.append(artwork.cloneNode(true));
    const copy = document.createElement('span'); copy.className = 'apex-data-local-copy'; node.append(copy);
    const button = document.createElement('button'); button.type = 'button'; button.className = 'btn btn-secondary'; button.textContent = 'Retry'; button.hidden = true; node.append(button);
    const table = host.matches('.table-wrap,[data-module-loading-table]');
    if (table) host.classList.add('apex-data-table-busy');
    const priorBusy = host.getAttribute('aria-busy');
    host.classList.add('apex-data-local-host');host.prepend(node); group = {node, copy, button, host, table, priorBusy, tasks: new Set(), retry: null}; groups.set(host, group);
    button.addEventListener('click', () => { if (group.retry) group.retry(); });
    return group;
  }
  function refreshGroup(group) {
    if (!group) return;
    const rows = [...group.tasks].filter(task => task.state === 'pending' || task.state === 'failed');
    const failed = rows.find(task => task.state === 'failed');
    if (!rows.length || workspaceBusy()) {
      group.node.hidden = true;
      group.node.classList.remove('apex-data-reveal');
      if (group.priorBusy === null) group.host.removeAttribute('aria-busy'); else group.host.setAttribute('aria-busy', group.priorBusy);
      return;
    }
    group.node.classList.toggle('is-error', Boolean(failed));
    group.host.setAttribute('aria-busy', failed ? 'false' : 'true');
    if (failed) {
      const info = failureInfo(failed.error, failed.label);
      group.copy.textContent = info.title + ' ' + info.message;
      group.retry = typeof failed.retry === 'function' && ![401, 403].includes(info.status) ? failed.retry : null;
      group.button.hidden = !group.retry; group.node.hidden = false;
    } else {
      group.copy.textContent = `${rows[rows.length - 1].updating ? 'Updating' : 'Preparing'} ${dataLabel(rows[rows.length - 1].label)}…`;
      group.button.hidden = true; group.retry = null;
      if (rows.some(task => performance.now() - task.started >= 120)) group.node.hidden = false;
    }
  }
  function begin(options = {}) {
    const key = options.key ? String(options.key) : null;
    if (key && keys.has(key)) keys.get(key).cancel();
    const id = ++serial;
    const task = {id, key, state: 'pending', label: label(options.label), essential: options.essential === true && !initialComplete,
      retry: options.retry, updating: Boolean(options.updating), started: performance.now(), group: null, error: null};
    let timer = null, visibleTimer = null;
    const finish = state => {
      if (task.state !== 'pending' && state !== 'cancelled') return;
      task.state = state; clearTimeout(timer); clearTimeout(visibleTimer);
      if (state === 'done' || state === 'cancelled') {
        task.group?.tasks.delete(task); tasks.delete(id);
        if (key && keys.get(key) === handle) keys.delete(key);
      }
      refreshGroup(task.group); refresh();
    };
    const handle = Object.freeze({
      done() { finish('done'); },
      cancel() { finish('cancelled'); },
      fail(error) {
        if (task.state !== 'pending') return;
        if (error?.name === 'AbortError') {finish('cancelled'); return;}
        task.error = error || new Error('Required data could not be loaded.'); finish('failed');
      },
      active() { return task.state === 'pending'; },
    });
    tasks.set(id, task); if (key) keys.set(key, handle);
    if (task.essential) {
      initialComplete = false;
      timer = setTimeout(() => {
        if (task.state !== 'pending') return;
        options.cancelRequest?.();
        handle.fail(new Error('This page is taking too long to load. Retry or choose another module.'));
      }, Math.max(1000, Number(options.timeoutMs) || 45000));
    } else {
      task.group = localGroup(hostFor(options.host)); task.group.tasks.add(task);
      if (options.immediate) {task.group.node.hidden = false;task.group.node.classList.add('apex-data-reveal');}
      visibleTimer = setTimeout(() => refreshGroup(task.group), 120);
    }
    refreshGroup(task.group); refresh();
    return handle;
  }
  const currentUrl = () => new URL(location.href);
  function sameOrigin(url) {
    try { const target = new URL(url, location.href); return target.origin === location.origin && ['http:', 'https:'].includes(target.protocol) ? target : null; } catch (_) {return null;}
  }
  function destinationLabel(url, node) {
    if (node?.dataset.moduleLabel) return label(node.dataset.moduleLabel);
    const matches = (cfg.destinations || []).filter(row => url.pathname === row.path);
    if (matches.length) return label(matches[0].label);
    if (url.pathname === location.pathname) return cfg.label;
    const parent = (cfg.destinations || []).filter(row => row.path !== '/' && url.pathname.startsWith(row.path.replace(/\/$/, '') + '/')).sort((a, b) => b.path.length - a.path.length)[0];
    if (parent) return label(parent.label);
    const text = node?.getAttribute('aria-label') || node?.getAttribute('title') || node?.textContent || '';
    if (text.trim() && !/^(view|edit|next|previous|back|cancel|open|\d+)\b/i.test(text.trim())) return label(text.replace(/\s*[↗→←]\s*/g, ' '));
    return 'ERP';
  }
  function endNavigation() {
    clearTimeout(navigationTimer); clearTimeout(showTimer); navigationTimer = null; showTimer = null; navigation = null; refresh();
  }
  function navigationError(error) {
    if (!navigation) return;
    clearTimeout(navigationTimer); clearTimeout(showTimer); showTimer = null;
    navigation.error = error; showFailure(navigation);
  }
  function startNavigation(url, name, local = false) {
    if (workspaceBusy()) return;
    navigation?.localTask?.cancel();
    clearTimeout(navigationTimer); clearTimeout(showTimer); showTimer = null; hide();
    const generation = ++serial;
    navigation = {url: url.href, label: name, generation, error: null,
      retry: () => { const destination = navigation?.url; if (!destination) return; startNavigation(new URL(destination), name, local); if (navigator.onLine) location.assign(destination); else navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'})); }};
    if (!navigator.onLine) {navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'})); return;}
    // Native navigation can pause JS timers while waiting for the document.
    // Mount synchronously, without delaying or issuing a second document
    // request. Destination rendering and optional read indicators still use
    // the short reveal threshold; neither has a minimum display duration.
    if (local) {
      html.dataset.moduleLoadingLocal = 'true';
      const host = content.querySelector('.table-wrap') || content;
      navigation.localTask = begin({host, label: name, key: 'native-page', updating: true, immediate: true});
    } else showLoading(name, true);
    navigationTimer = setTimeout(() => {
      if (navigation?.generation !== generation) return;
      // This deadline applies only to a pending safe GET document navigation.
      // It never cancels or retries a business POST.
      window.stop(); navigation.localTask?.cancel();
      navigationError(new Error('The page did not finish loading. Retry or choose another module.'));
    }, 45000);
  }
  // A new workspace tab fetches its own document. Only present the original
  // loader here. Its host owns the new visit and any request to stay here.
  function tabTransition(rawURL, name, stay) {
    const url = sameOrigin(rawURL);
    if (!url || navigation || workspaceBusy() || isDownloadDestination(url)) return;
    const selected = label(name || destinationLabel(url));
    if (!stay) return startNavigation(url, selected); // Explicit, same-frame GET reload.
    clearTimeout(showTimer); showTimer = null;
    clearTimeout(window.APEX_MODULE_LOADING_SHOW);
    const visit = {label: selected, stay};
    navigation = visit;
    showLoading(selected, true);
    navigationTimer = setTimeout(() => {
      if (navigation === visit) navigationError(new Error('The page did not finish loading. Choose another module or stay here.'));
    }, 45000);
    return () => { if (navigation === visit) endNavigation(); };
  }
  function isDownloadDestination(url) {
    return /\.(xlsx?|csv|pdf|zip|png|jpe?g|webp|svg|mp4|webm)$/i.test(url.pathname)
      || /\/(?:logout|export|download|template|pdf)(?:\/|$)|\/api\//i.test(url.pathname)
      || ['_erp_download_token', 'download', 'export'].some(key => url.searchParams.has(key))
      || /^(?:xlsx?|csv|pdf|zip)$/i.test(url.searchParams.get('format') || url.searchParams.get('output') || '');
  }
  function isDocumentLink(link, url) {
    if (!url || link.target && link.target !== '_self' || link.hasAttribute('download')) return false;
    if (link.matches('[data-module-loading="off"],[data-excel-download],[data-erp-download],[data-workspace-switch]')) return false;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return false;
    if (isDownloadDestination(url)) return false;
    return true;
  }
  window.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || workspaceBusy()) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.closest('#apexModuleLoading')) return;
    const url = sameOrigin(link.href); if (!isDocumentLink(link, url)) return;
    if (!navigator.onLine) event.preventDefault();
    const local = url.pathname === location.pathname && Boolean(link.closest('.pagination,.pager,[data-pagination]') || url.search !== location.search);
    startNavigation(url, destinationLabel(url, link), local);
  });
  window.addEventListener('submit', event => {
    const form = event.target;
    if (event.defaultPrevented || !(form instanceof HTMLFormElement) || (form.method || 'get').toLowerCase() !== 'get' || form.target && form.target !== '_self' || workspaceBusy()) return;
    const url = sameOrigin(event.submitter?.formAction || form.action || location.href); if (!url) return;
    if (form.matches('[data-module-loading="off"],[data-excel-download],[data-erp-download]')) return;
    url.search = new URLSearchParams(new FormData(form)).toString();
    if (event.submitter?.name) url.searchParams.set(event.submitter.name, event.submitter.value);
    if (isDownloadDestination(url)) return;
    if (!navigator.onLine) event.preventDefault();
    startNavigation(url, destinationLabel(url, form), url.pathname === location.pathname);
  });
  window.addEventListener('beforeunload', event => {
    // Keep existing dirty-form confirmations in charge. If a caller cancels
    // navigation, no loader is left over the form it just protected.
    setTimeout(() => {if ((event.defaultPrevented || event.returnValue) && navigation) {navigation.localTask?.cancel();endNavigation();}}, 0);
  });
  window.addEventListener('offline', () => {
    if (!navigation) return;
    if (!navigation.stay) window.stop();
    navigation.localTask?.cancel(); navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'}));
  });
  window.addEventListener('pagehide', () => {clearTimeout(navigationTimer); clearTimeout(showTimer);});
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    navigation?.localTask?.cancel(); endNavigation();
  });
  retryButton.addEventListener('click', () => {const action = retry; if (action) {showLoading(navigation?.label || cfg.label, Boolean(navigation));action();}});
  returnButton.addEventListener('click', () => {
    if (navigation?.stay) return navigation.stay();
    window.stop(); navigation?.localTask?.cancel(); endNavigation();
  });
  window.addEventListener('apex:workspace-transition-start', () => {
    suspended = true; navigation?.localTask?.cancel(); endNavigation(); hide();
    for (const task of tasks.values()) if (task.group) refreshGroup(task.group);
  });
  for (const name of ['return', 'complete']) window.addEventListener('apex:workspace-transition-' + name, () => {
    suspended = false; refresh(); for (const task of tasks.values()) if (task.group) refreshGroup(task.group);
  });
  window.addEventListener('apex:workspace-access-revoked', () => {suspended = true; hide();});
  window.ApexModuleLoading = Object.freeze({begin, tabTransition,
    ready() {return domReady && !activeEssential().length && !navigation;},
    getState() {return {label: navigation?.label || cfg.label, phase: navigation?.error || activeEssential().some(task => task.state === 'failed') ? 'failed' : (navigation || !domReady || activeEssential().length) ? 'loading' : 'ready', essential: activeEssential().map(task => ({key: task.key, state: task.state})), visible: !overlay.hidden, suspended: workspaceBusy()};},
  });
  const componentFailure = () => {
    if (!window.APEX_MODULE_LOADING_ERROR) return;
    const task = begin({key: 'module-component', essential: true, retry: cfg.method === 'GET' ? () => location.reload() : null});
    task.fail(new Error(window.APEX_MODULE_LOADING_ERROR));
  };
  window.addEventListener('apex:module-component-failed', componentFailure);
  componentFailure();
  const finishDom = () => {
    // Defer/module scripts and their synchronous initial renders finish before
    // DOMContentLoaded. Required async components register begin(essential:true).
    domReady = true; requestAnimationFrame(refresh);
  };
  // This script is deferred. "interactive" still permits later deferred
  // page scripts to be downloading/executing; it is not usable-page readiness.
  if (document.readyState === 'complete') finishDom();
  else document.addEventListener('DOMContentLoaded', finishDom, {once: true});
  initialTimer = setTimeout(() => {
    if (initialComplete || activeEssential().length || navigation) return;
    const task = begin({key: 'initial-document', essential: true, retry: cfg.method === 'GET' ? () => location.reload() : null});
    task.fail(new Error('The page components did not finish loading. Retry or choose another module.'));
  }, 45000);
  refresh();
})();
