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
  const host = window.frameElement?.id?.startsWith('apexView-') && parent.ApexTabHost;
  const prepare = (url,method,local=false) => {
    const token=host?.depart?.(window,document,url.href,method,local);
    if(token&&!local)html.dataset.hostedLoading='true';
    return token;
  };
  const dismiss = visit => {
    if(!visit?.hostTicket)return;
    if(host?.cancel?.(window,document,visit.hostTicket)!==false)
      delete html.dataset.hostedLoading;
  };
  const title = document.getElementById('apexModuleLoadingTitle');
  const message = document.getElementById('apexModuleLoadingMessage');
  const retryButton = document.getElementById('apexModuleLoadingRetry');
  const returnButton = document.getElementById('apexModuleLoadingReturn');
  const loginLink = document.getElementById('apexModuleLoadingLogin');
  const artwork = overlay.querySelector('.apex-data-art');
  const progress = overlay.querySelector('.apex-data-progress');
  clearTimeout(window.APEX_BOOT_DEADLINE);
  const tasks = new Map(), keys = new Map(), groups = new WeakMap();
  let serial = 0, domReady = false, initialComplete = false, navigation = null;
  let initialTimer = null, navigationTimer = null, retry = null;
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
  if(!html.dataset.hostedLoading)sizeHeader();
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
    overlay.hidden = true; overlay.classList.remove('is-error', 'is-navigating');
    delete html.dataset.moduleLoading; delete html.dataset.moduleLoadingLocal;
    setBlocked(false);
  }
  function showLoading(name, navigationMode = false) {
    if (workspaceBusy()) { hide(); return; }
    const selected = label(name);
    // The host owns the document cover. Keep the outgoing controls blocked
    // without also painting (or announcing) a second copy in this frame.
    if(navigationMode && navigation?.hostTicket && html.dataset.hostedLoading){
      retry=null;
      overlay.hidden=true;
      overlay.classList.remove('is-error','is-navigating');
      html.dataset.moduleLoading='loading';
      setBlocked(true);
      emit('loading',{label:selected,navigation:true});
      return;
    }
    title.textContent = `Preparing ${dataLabel(selected)}…`;
    message.textContent = navigationMode ? 'Loading the selected page. You can choose another module above.' : 'Loading the information needed for this page.';
    overlay.classList.remove('is-error'); overlay.classList.toggle('is-navigating', navigationMode); retry = null;
    retryButton.hidden = true; loginLink.hidden = true; returnButton.hidden = !navigationMode;
    overlay.hidden = false; html.dataset.moduleLoading = 'loading';
    returnButton.textContent = 'Stay Here';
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

    const info = failureInfo(task.error, task.label);
    title.textContent = info.title; message.textContent = info.message;
    overlay.hidden = false; overlay.classList.remove('is-navigating'); overlay.classList.add('is-error'); html.dataset.moduleLoading = 'loading';
    retry = typeof task.retry === 'function' ? task.retry : null;
    retryButton.hidden = !retry || info.status === 401 || info.status === 403;
    loginLink.hidden = info.status !== 401; loginLink.href = cfg.loginUrl;
    delete html.dataset.moduleLoadingLocal;
    returnButton.hidden = info.status === 401;
    returnButton.textContent = navigation && !navigation.write ? 'Stay Here' : 'Return to Home';
    window.ApexLoadingPhase?.('failed');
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
    if (window.APEX_VISIT_REPLACEMENT || !domReady || required.length ||
        content.dataset.auroraRenderStage === 'preparing') {
      if (overlay.hidden || overlay.classList.contains('is-error') || overlay.classList.contains('is-navigating')) showLoading(cfg.label);
      else setBlocked(true);
      return;
    }
    hide();
    clearTimeout(initialTimer);
    if (!initialComplete) {
      initialComplete = true;
      window.ApexLoadingPhase?.('ready');
      emit('ready', {label: cfg.label, elapsed: performance.now() - (window.APEX_MODULE_LOADING_STARTED || performance.now())});
    }
  }
  document.addEventListener('apex:register-ready', refresh);
  document.addEventListener('apex:register-failed', event => {
    const task = begin({key: 'register-layout', essential: true, retry: cfg.method === 'GET' ? () => location.reload() : null});
    task.fail(new Error(event.detail?.message || 'The register could not be prepared.'));
  });
  // Local cards use the same graphic and progress animation without duplicating
  // document IDs or blocking controls outside their own results area.
  function localCard(name, compact = false) {
    const node = document.createElement(compact ? 'span' : 'div');
    node.className = compact ? 'apex-data-panel apex-data-lookup' : 'apex-data-panel';
    node.setAttribute('role', 'status');
    const copy = document.createElement('span');
    copy.className = 'apex-preview-label';
    copy.textContent = 'Preparing ' + dataLabel(label(name)) + '…';
    node.append(artwork.cloneNode(true), copy, progress.cloneNode(true));
    return node;
  }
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
    if (group) {
      if (group.node.parentElement !== host) host.prepend(group.node);
      return group;
    }
    const node = document.createElement('div'); node.className = 'apex-data-local'; node.hidden = true;
    node.setAttribute('role', 'status'); node.setAttribute('aria-live', 'polite');
    node.append(artwork.cloneNode(true));
    const copy = document.createElement('span'); copy.className = 'apex-data-local-copy'; node.append(copy);
    node.append(progress.cloneNode(true));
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
      group.copy.textContent = 'Preparing ' + dataLabel(rows[rows.length - 1].label) + '…';
      group.button.hidden = true; group.retry = null;
      group.node.hidden = false;
    }
  }
  function begin(options = {}) {
    const key = options.key ? String(options.key) : null;
    if (key && keys.has(key)) keys.get(key).cancel();
    const id = ++serial;
    const task = {id, key, state: 'pending', label: label(options.label), essential: options.essential === true && !initialComplete,
      retry: options.retry, updating: Boolean(options.updating), started: performance.now(), group: null, error: null};
    let timer = null;
    const finish = state => {
      if (task.state !== 'pending' && state !== 'cancelled') return;
      task.state = state; clearTimeout(timer);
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
    }
    refreshGroup(task.group); refresh();
    return handle;
  }
  const currentUrl = () => new URL(location.href);
  function sameOrigin(url) {
    try { const target = new URL(url, location.href); return target.origin === location.origin && ['http:', 'https:'].includes(target.protocol) ? target : null; } catch (_) {return null;}
  }
  function destinationLabel(url, node) {
    // Labels come from the permitted registry, never a link caption or a search term.
    const matches = (cfg.destinations || []).filter(row => url.pathname === row.path);
    if (matches.length) return label(matches[0].label);
    if (url.pathname === location.pathname) return cfg.label;
    const parent = (cfg.destinations || []).filter(row => row.path !== '/' && url.pathname.startsWith(row.path.replace(/\/$/, '') + '/')).sort((a, b) => b.path.length - a.path.length)[0];
    if (parent) return label(parent.label);
    return 'APEX';
  }
  function endNavigation() {
    dismiss(navigation);
    clearTimeout(navigationTimer); navigationTimer = null; navigation = null;
    delete window.APEX_PENDING_METHOD; delete window.APEX_VISIT_REPLACEMENT;
    refresh();
  }
  function navigationError(error) {
    if (!navigation) return;
    clearTimeout(navigationTimer);
    dismiss(navigation);
    navigation.error = error; showFailure(navigation);
  }
  function startNavigation(url, name, local = false) {
    if (workspaceBusy()) return;
    navigation?.localTask?.cancel();
    clearTimeout(navigationTimer);
    if(local || !host)hide();
    else delete html.dataset.moduleLoadingLocal;
    window.APEX_PENDING_METHOD = 'GET';
    const opening = prepare(url,'GET',local);
    if(opening)name=opening.label;
    const generation = ++serial;
    navigation = {url: url.href, label: name, generation, hostTicket:opening?.id, error: null,
      retry: () => { const destination = navigation?.url; if (!destination) return; startNavigation(new URL(destination), name, local); if (navigator.onLine) location.assign(destination); else navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'})); }};
    if (!navigator.onLine) {navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'})); return;}
    // Native navigation can pause JS timers while waiting for the document.
    // Mount synchronously, without delaying or issuing a second document
    // request. There is no minimum display duration.
    if (local) {
      html.dataset.moduleLoadingLocal = 'true';
      const host = hostFor(content);
      navigation.localTask = begin({host, label: name, key: 'native-page', updating: true, immediate: true});
    } else showLoading(name, true);
    navigationTimer = setTimeout(() => {
      if (navigation?.generation !== generation) return;
      // This deadline applies only to a pending safe GET document navigation.
      // It never cancels or retries a business POST.
      const current=navigation;
      current.stayPending=true; window.stop(); current.localTask?.cancel();
      navigationError(new Error('The page did not finish loading. Retry or choose another module.'));
    }, 45000);
  }
  // A new workspace tab fetches its own document. Only present the original
  // loader here. Its host owns the new visit and any request to stay here.
  function tabTransition(rawURL, name, stay) {
    const url = sameOrigin(rawURL);
    if (!url || navigation?.write || navigation?.stay || workspaceBusy() || isDownloadDestination(url)) return;
    if(navigation?.url===url.href && !navigation.error)return true;
    const selected = label(name || destinationLabel(url));
    if (!stay){startNavigation(url,selected);return true;}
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
  // Observe native navigations, including script replacements, refresh and
  // history traversal. The browser retains control of the request and history.
  const observe = window.navigation;
  function submitting(url) {
    clearTimeout(navigationTimer);
    navigation?.localTask?.cancel();
    const opening=prepare(url,'POST');
    const visit = navigation = {label: opening?.label||cfg.label, hostTicket:opening?.id, write: true};
    window.APEX_PENDING_METHOD = 'POST';
    showLoading(visit.label, true);
    returnButton.hidden = true;
    message.textContent = 'Waiting for the server to confirm your submission.';
    navigationTimer = setTimeout(() => {
      if (navigation === visit) navigationError(new Error('Confirmation is delayed. Check the record before submitting again.'));
    }, 45000);
  }
  function cancelVisit(visit) {
    if (navigation !== visit || visit.stay || visit.stayPending) return;
    visit.localTask?.cancel();
    endNavigation();
  }
  function replacing(url) {
    const dest = sameOrigin(url);
    if (dest && !navigation && !isDownloadDestination(dest)) startNavigation(dest, destinationLabel(dest));
  }
  observe?.addEventListener('navigate', event => {
    // History updates by a late list/cache response abort the prior API
    // signal, but NOT the native document request. Relinquish that signal
    // only. Keep the accepted ticket, timeout and Stay Here action intact.
    if(event.destination.sameDocument && !event.hashChange &&
       ['replace','push'].includes(event.navigationType) && navigation?.signal?.aborted){
      navigation.signal=null;
      return;
    }
    if(event.defaultPrevented){
      if(navigation?.url===event.destination.url && !navigation.write)cancelVisit(navigation);
      return;
    }
    if (event.destination.sameDocument || event.downloadRequest != null ||
        event.hashChange || workspaceBusy() || navigation?.stay) return;
    const url = sameOrigin(event.destination.url);
    const source = event.sourceElement;
    if (!url || isDownloadDestination(url) ||
        source?.closest?.('[download],[data-module-loading="off"],[data-erp-download],[data-excel-download],[data-workspace-switch]')) return;
    const write = !!event.formData || (event.navigationType === 'reload' && cfg.method !== 'GET');
    if (write) submitting(url);
    else if (navigation?.url !== url.href || navigation.error) {
      const sameList = url.pathname === location.pathname && url.search !== location.search &&
        (source?.closest?.('form,.pagination,.pagination-row,.pager,[data-pagination]') ||
         [...url.searchParams.keys()].some(k => /^(?:page|per_page|q|search|sort|direction|filter|order)$/.test(k)));
      startNavigation(url, destinationLabel(url, source), Boolean(sameList));
    }
    const visit = navigation;
    if (!visit) return;
    visit.signal=event.signal;
    event.signal.addEventListener('abort', () => {
      // replaceState/pushState dispatch their same-document navigate event
      // synchronously after abort. Classify it before releasing the cover.
      queueMicrotask(()=>{if(visit.signal===event.signal)cancelVisit(visit);});
    }, {once:true});
    queueMicrotask(() => { if (event.defaultPrevented && visit.signal===event.signal) cancelVisit(visit); });
  });
  // Older browsers without a Navigation API retain ordinary click and form handling.

  window.addEventListener('click', event => {
    if (observe && navigator.onLine) return;
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || workspaceBusy()) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.closest('#apexModuleLoading')) return;
    const url = sameOrigin(link.href); if (!isDocumentLink(link, url)) return;
    if (!navigator.onLine) event.preventDefault();
    const local = url.pathname === location.pathname && Boolean(link.closest('.pagination,.pager,[data-pagination]') || url.search !== location.search);
    startNavigation(url, destinationLabel(url, link), local);
  });
  window.addEventListener('submit', event => {
    if (observe && navigator.onLine) return;
    const form = event.target;
    if (!event.defaultPrevented && form instanceof HTMLFormElement && form.method === 'post' && !workspaceBusy()
        && (!form.target || form.target === '_self') && !form.matches('[data-excel-download],[data-erp-download],[data-module-loading="off"]')) {
      const action = sameOrigin(form.action);
      if (action && !isDownloadDestination(action)) submitting(action);
      return;
    }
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
    const owner=navigation;
    if(owner)setTimeout(() => {if ((event.defaultPrevented || event.returnValue) && owner===navigation) cancelVisit(owner);}, 0);
  });
  window.addEventListener('offline', () => {
    if (!navigation) return;
    if (!navigation.stay && !navigation.write) {navigation.stayPending=true;window.stop();}
    navigation.localTask?.cancel(); navigationError(Object.assign(new Error('Network unavailable.'), {code: 'NETWORK'}));
  });
  window.addEventListener('pagehide', () => {clearTimeout(navigationTimer);});
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    navigation?.localTask?.cancel(); endNavigation();
  });
  retryButton.addEventListener('click', () => {const action = retry; if (action) {showLoading(navigation?.label || cfg.label, Boolean(navigation));action();}});
  function stayHere(){
    if(!navigation||navigation.write)return;
    if(navigation.stay)return navigation.stay();
    const visit=navigation;
    window.stop();
    if(navigation===visit){visit.localTask?.cancel();endNavigation();}
  }
  returnButton.addEventListener('click', () => {
    if (!navigation || navigation.write) { location.assign(cfg.homeUrl); return; }
    stayHere();
  });
  window.addEventListener('apex:workspace-transition-start', () => {
    suspended = true; navigation?.localTask?.cancel(); endNavigation(); hide();
    for (const task of tasks.values()) if (task.group) refreshGroup(task.group);
  });
  for (const name of ['return', 'complete']) window.addEventListener('apex:workspace-transition-' + name, () => {
    suspended = false; refresh(); for (const task of tasks.values()) if (task.group) refreshGroup(task.group);
  });
  window.addEventListener('apex:workspace-access-revoked', () => {suspended = true; hide();});
  window.ApexModuleLoading = Object.freeze({begin, tabTransition, localCard, replacing, stayHere,
    ready() {return initialComplete && !workspaceBusy() && !activeEssential().length && !navigation;},
    getState() {return {label: navigation?.label || cfg.label, phase: navigation?.error || activeEssential().some(task => task.state === 'failed') ? 'failed' : (navigation || !initialComplete || activeEssential().length) ? 'loading' : 'ready', essential: activeEssential().map(task => ({key: task.key, state: task.state})), visible: !overlay.hidden, suspended: workspaceBusy()};},
  });
  // Existing modal owners still control visibility, cancellation and errors.
  // Replace only their status contents and leave form controls untouched.
  for (const panel of content.querySelectorAll('.modal-loading[id$="Loading"],#deliveryConnectionsLoading,#opsLineEditorLoading,#invoiceFullDetailLoading,#shipmentCommentsLoading,#dnManageLoading,#warehouseMapLoading,#designerLoading')) {
    if (panel.querySelector('button,input,select,textarea,a')) continue;
    panel.dataset.apexReadPanel = '';
    panel.classList.remove('apex-preview-skeleton');
    panel.replaceChildren(localCard());
  }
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
    requestAnimationFrame(() => {
      domReady = true;
      refresh();
    });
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
