/* One lightweight coordinator. Operational pages are never refreshed here. */
(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const mount = $('apexActivityConfig');
  if (!mount || window.ApexActivityCenter) return;
  let cfg;
  try { cfg = JSON.parse(mount.textContent); } catch (_) { return; }

  const workspace = String(cfg.workspace);
  const user = String(cfg.user_id || '');
  const bell = $('notificationBell');
  const badge = $('notificationBellCount');
  const panel = $('notificationPanel');
  const list = $('notificationPanelList');
  const actionTab = $('notificationActionsTab');
  const activityTab = $('notificationActivityTab');
  const toast = $('apexCompactReminder');
  const title = $('apexCompactReminderTitle');
  const expand = $('apexCompactReminderExpand');
  const rows = $('apexCompactReminderList');
  const go = $('apexCompactReminderGo');
  const progress = $('apexCompactReminderProgress');
  if (!user || !bell || !badge || !panel || !actionTab || !activityTab || !toast) return;

  const POLL_MS = 120000;
  const VISIBLE_MS = 6000;
  const access=(()=>{try{return JSON.parse($('apexQuickModulesState')?.textContent||'null');}catch(_){return null;}})();
  const validOwnerScope=access?.workspace===workspace&&access.cache_scope&&access.catalog_revision;
  const namespace=['apex','notifications','0334',workspace,user,
    validOwnerScope?access.cache_scope:'session',validOwnerScope?access.catalog_revision:performance.timeOrigin].join(':');
  const owner = crypto.randomUUID?.() || Date.now() + '-' + Math.random();
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(namespace) : null;
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const controllers = new Set();
  const feedRequests = new Map();
  const candidates = new Map();
  const memory = new Map();
  let epoch = 0;
  let stopped = false;
  let changing = false;
  let summary = null;
  let available = false;
  let minutes;
  let lastCountAt = 0;
  let nextPollAt = Date.now() + POLL_MS;
  let countPromise = null;
  let countQueued = false;
  let timer;
  let refreshTimer;
  let view = 'actions';
  let panelPage = 1;
  let panelTotal = 0;
  let panelSequence = 0;
  let recordSequence = 0;
  let current = null;
  let presenting = false;
  let unlock;
  let frame;
  let entryTimer;
  let exitTimer;
  let keyboard = false;

  const n = (tag, cls, value) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (value !== undefined) element.textContent = String(value);
    return element;
  };
  const read = (key, fallback = null) => {
    try {
      const value = localStorage.getItem(namespace + ':' + key);
      return value ? JSON.parse(value) : memory.get(key) ?? fallback;
    } catch (_) { return memory.get(key) ?? fallback; }
  };
  const write = (key, value) => {
    memory.set(key, value);
    try { localStorage.setItem(namespace + ':' + key, JSON.stringify(value)); } catch (_) {}
  };
  const generation = () => String(read('generation', 'initial'));
  const valid = () => !stopped && !changing &&
    document.documentElement.dataset.workspace === workspace &&
    String(document.body.dataset.workspaceUserId || '') === user;
  const count = value => Number.isSafeInteger(value) && value >= 0;
  const url = value => {
    if (!(value instanceof URL) && (typeof value !== 'string' || !value.trim())) return null;
    try {
      const result = new URL(value instanceof URL ? value.href : value, location.href);
      return result.origin === location.origin && /^https?:$/.test(result.protocol) &&
        (!result.searchParams.has('workspace') || result.searchParams.get('workspace') === workspace) &&
        (workspace === 'life' ? /^\/life(?:\/|$)/.test(result.pathname) : !/^\/life(?:\/|$)/.test(result.pathname))
        ? result : null;
    } catch (_) { return null; }
  };
  const context = data => {
    if (String(data?.user_id || '') !== user || data.workspace !== workspace){
      if(data?.user_id && data?.workspace)window.ApexTabs?.revoke();
      throw new Error('Workspace context changed.');
    }
    return data;
  };
  const icon = kind => {
    const element = n('span', 'apex-activity-icon');
    element.setAttribute('aria-hidden', 'true');
    element.innerHTML = '<svg viewBox="0 0 24 24">' + (kind === 'check'
      ? '<path d="m5 12 4 4L19 6"/>'
      : '<rect x="4" y="3" width="16" height="18" rx="3"/><path d="m7 8 1 1 2-2M12 8h5m-10 6 1 1 2-2M12 14h5"/>') + '</svg>';
    return element;
  };
  const date = value => {
    if (!value) return null;
    const text = String(value);
    const result = new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(text) ? text : text + 'Z');
    return isNaN(result.getTime()) ? null : result;
  };
  const age = value => {
    const parsed = date(value);
    if (!parsed) return '';
    const seconds = Math.max(0, (Date.now() - parsed.getTime()) / 1000);
    return seconds < 60 ? 'Just now' : seconds < 3600 ? Math.floor(seconds / 60) + ' min ago' :
      seconds < 86400 ? Math.floor(seconds / 3600) + ' hr ago' : Math.floor(seconds / 86400) + ' days ago';
  };
  const fullDate = value => date(value) ? new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Riyadh', day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit'
  }).format(date(value)).replaceAll('/', '-') : '';

  async function api(target, options = {}, acknowledgement = false) {
    const endpoint = url(target);
    if (!endpoint || !valid()) throw new Error('This notification is unavailable in the selected workspace.');
    const started = epoch;
    const controller = new AbortController();
    controllers.add(controller);
    const timeout = setTimeout(() => controller.abort(), 20000);
    try {
      const response = await fetch(endpoint.href, {
        ...options, credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
        erpSkipLoading: true,
        headers: {
          Accept: 'application/json', 'X-APEX-Workspace': workspace,
          ...(options.body ? {
            'Content-Type': 'application/json',
            'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || ''
          } : {}),
          ...options.headers
        }
      });
      if (started !== epoch || !valid()) throw new DOMException('Workspace changed', 'AbortError');
      const isJson = String(response.headers.get('content-type')).includes('application/json');
      const data = isJson ? await response.json() : null;
      if (response.status === 401 || (response.redirected && !isJson) ||
          data?.code === 'workspace_access_revoked' ||
          (response.status === 403 && endpoint.pathname === url(cfg.count_url)?.pathname)) {
        changing = true;
        epoch++;
        controllers.forEach(item => item.abort());
        clearPrivate();
        dispatchEvent(new CustomEvent('apex:workspace-access-revoked', {detail: {workspace, status: response.status}}));
        throw new Error('Your access has changed.');
      }
      if (started !== epoch || !valid()) throw new DOMException('Workspace changed', 'AbortError');
      if (!response.ok || !data || data.ok === false) {
        const error = new Error(data?.message || data?.error || 'Unable to load current information. Please try again.');
        error.status = response.status;
        throw error;
      }
      return acknowledgement ? data : context(data);
    } finally {
      clearTimeout(timeout);
      controllers.delete(controller);
    }
  }

  function empty(host, heading, message, retry) {
    host.replaceChildren();
    const box = n('div', 'apex-activity-empty');
    if (heading === 'All Caught Up') box.append(icon('check'));
    if (heading) box.append(n('strong', '', heading));
    if (message) box.append(n('p', '', message));
    if (retry) {
      const button = n('button', 'apex-activity-retry', 'Try Again');
      button.id = host.id + 'Retry';
      button.type = 'button';
      button.addEventListener('click', retry);
      box.append(button);
    }
    host.append(box);
    host.setAttribute('aria-busy', 'false');
  }

  function position() {
    const top = Math.max(8, (document.querySelector('.topbar')?.getBoundingClientRect().bottom || 56) + 8);
    document.documentElement.style.setProperty('--apex-activity-top', top + 'px');
    if (!panel.hidden) {
      const bound = bell.getBoundingClientRect();
      const width = panel.getBoundingClientRect().width;
      panel.style.left = Math.max(10, Math.min(bound.right - width, innerWidth - width - 10)) + 'px';
      panel.style.right = 'auto';
    }
  }

  function closePanel(focus = false) {
    const wasOpen = !panel.hidden;
    panel.hidden = true;
    panelSequence++;
    bell.setAttribute('aria-expanded', 'false');
    if (focus && wasOpen) bell.focus();
    schedule();
  }

  // Reading a notification does not finish the underlying business action.
  // Read mutations carry the recipient's actual remaining count after flush.
  let unreadVersion=0;
  function unread(data){
    if(!count(data?.unread_count)||!Number.isSafeInteger(data?.unread_version)||data.unread_version<unreadVersion)return;
    unreadVersion=data.unread_version;
    const total=data.unread_count;
    for(const target of [badge,...document.querySelectorAll('[data-notification-unread-count]')]){
      target.hidden=total===0;
      target.textContent=total.toLocaleString();
    }
    bell.setAttribute('aria-label','Notifications, '+total+' unread');
    bell.title=total.toLocaleString()+' unread notifications';
    $('notificationMarkAll').disabled=total===0;
  }
  function renderBadge(data) {
    const ready = data?.ready !== false && count(data?.pending_count);
    if(!unreadVersion)badge.hidden=true;
    unread(data);
    $('notificationActionTabCount').textContent = ready ? data.pending_count.toLocaleString() : '—';
    bell.classList.toggle('is-unavailable', !unreadVersion);
  }

  let lastReadEvent=0, listRevision=0;
  async function refreshReadFilter(){
    const host=document.querySelector('.notification-page-panel[data-read-view]');
    if(!host||host.dataset.readView==='ALL')return;
    const revision=++listRevision;
    const at=location.href;
    try{
      const response=await fetch(at,{credentials:'same-origin',cache:'no-store',erpSkipLoading:true,
          headers:{'X-Requested-With':'XMLHttpRequest'}});
      if(!response.ok||response.redirected||!valid())return;
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      if(!valid()||at!==location.href||revision!==listRevision||!host.isConnected)return;
      for(const selector of ['.notification-table tbody','.pagination-row']){
        const next=doc.querySelector('.notification-page-panel '+selector);
        const old=host.querySelector(selector);
        if(old&&next)old.replaceWith(next);
      }
    }catch(_){ /* Acknowledgement has already committed. Never repost it. */ }
  }
  function receiveRead(data){
    if(!valid()||!count(data?.unread_count)||!Number.isSafeInteger(data.unread_version))return;
    if(lastReadEvent===data.unread_version)return;
    lastReadEvent=data.unread_version;
    unread(data);
    const affected=id=>data.all_read||String(id)===data.read_id;
    for(const row of list.querySelectorAll('[data-notification-id]')){
      if(!affected(row.dataset.notificationId)||row.dataset.individualOnly)continue;
      row.classList.remove('is-unread');
      row.querySelector('.apex-information-unread-dot')?.remove();
      row.closest('.apex-notice-entry')?.querySelector('[data-read-notice]')?.remove();
      row.setAttribute('aria-label',(row.getAttribute('aria-label')||'').replace(/^Unread:/,'Read:'));
    }
    for(const row of document.querySelectorAll('[data-notification-row]')){
      if(!affected(row.dataset.notificationRow)||!row.querySelector('[data-read-notice]'))continue;
      if(row.dataset.readFilter==='UNREAD'){row.remove();continue;}
      row.classList.replace('notification-unread-row','notification-read-row');
      const state=row.querySelector('[data-notification-state]');
      if(state){state.classList.replace('status-tone-info','status-tone-neutral');state.textContent='Read';}
      row.querySelector('[data-read-notice]')?.remove();
    }
    void refreshReadFilter();
    if(list.getAttribute('aria-busy')==='true'&&!panel.hidden)void loadPanel(panelPage);
  }
  async function acknowledge(target,button,opening=false){
    if(button.disabled)return;
    button.disabled=true;
    $('apexReadFailure')?.remove();
    try{
      const data=await api(target,opening?{}:{method:'POST',body:'{}'},true);
      if(opening){
        const destination=url(data.destination);
        if(!destination)throw Error();
        closePanel();
        if(!window.ApexTabs?.drill(destination.href))location.assign(destination.href);
        if(!data.read_id)return;
      }
      if(!count(data.unread_count)||!Number.isSafeInteger(data.unread_version))throw Error();
      // Retire pre-commit count responses, even in other live module views.
      const token=String(data.unread_version)+':read:'+owner;
      write('generation',token);
      receiveRead(data);
      window.ApexTabs?.notify(data);
      channel?.postMessage({type:'ack',data});
    }catch(_){
      if(!valid())return;
      const message='Could not mark as read. Please try again.';
      if(panel.contains(button))$('notificationPanelStatus').textContent=message;
      else{
        const error=n('span','is-error',message);error.id='apexReadFailure';error.setAttribute('role','alert');
        button.after(error);
      }
    }finally{button.disabled=button.id==='notificationMarkAll'&&unreadVersion>0&&badge.hidden;}
  }
  document.addEventListener('apex:notification-update',e=>receiveRead(e.detail));
  document.addEventListener('click',e=>{
    const viewLink=e.target.closest?.('#notificationPanelList a[data-notification-id],.notification-table .notification-view-button');
    if(viewLink&&e.button===0&&!e.defaultPrevented&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&!e.shiftKey){
      e.preventDefault();e.stopPropagation();
      void acknowledge(viewLink.href,viewLink,true);
      return;
    }
    const button=e.target.closest?.('[data-read-notice]');
    if(!button)return;
    e.preventDefault();e.stopPropagation();
    void acknowledge(button.dataset.readNotice,button);
  },true);
  $('apexReadAllForm')?.addEventListener('submit',e=>{
    e.preventDefault();void acknowledge(cfg.mark_all_url,e.target.querySelector('button'));
  });

  function validateCount(data) {
    context(data);
    if (!Array.isArray(data.groups)) throw new Error('Invalid notification summary.');
    if (data.ready === false) {
      if (data.pending_count !== null || data.groups.length) throw new Error('Invalid preparation status.');
      return data;
    }
    if (!count(data.pending_count)) throw new Error('Invalid pending notification count.');
    const ids = new Set();
    let total = 0;
    for (const group of data.groups) {
      if (typeof group.id !== 'string' || ids.has(group.id) || !count(group.count) || !group.count ||
          !url(group.url) || !url(group.records_url)) throw new Error('Invalid notification group.');
      ids.add(group.id);
      total += group.count;
    }
    if (total !== data.pending_count) throw new Error('Notification counts are being refreshed.');
    return data;
  }

  const interval = () => Number.isInteger(minutes) && minutes >= 1 && minutes <= 10 ? minutes * 60000 : 300000;
  function postpone() {
    const due = Date.now() + interval();
    write('due', due);
    channel?.postMessage({type: 'due', due});
  }
  function setPreference(value, version) {
    if (value !== null && (!Number.isInteger(value) || value < 1 || value > 10))
      throw new Error('Reminder interval unavailable.');
    const previous = read('preference');
    const incomingVersion = Number(version);
    if (!Number.isSafeInteger(incomingVersion) || incomingVersion < 0)
      throw new Error('Reminder preference version unavailable.');
    if (previous && Number(previous.version) > incomingVersion) {
      minutes = previous.minutes;
      return;
    }
    minutes = value;
    if (!previous || previous.minutes !== value || String(previous.version) !== String(version)) {
      write('preference', {minutes: value, version: String(version)});
      postpone();
    }
    if (!read('due')) postpone();
    if (value === null && current?.kind === 'pending') hide();
    schedule();
  }

  function detectChanges(data) {
    const previous = read('baseline');
    const old = new Map((previous?.groups || []).map(group => [group.id, group]));
    if (previous?.initialized) for (const group of data.groups) {
      const before = old.get(group.id);
      if (!before || group.count > before.count ||
          (group.count === before.count && String(group.revision) !== String(before.revision)))
        offer({kind: 'new', key: 'new:' + group.id + ':' + group.revision, groupId: group.id});
    }
    write('baseline', {initialized: true, groups: data.groups.map(group => ({
      id: group.id, count: group.count, revision: String(group.revision)
    }))});
  }

  function applyCount(data, at, detect = true) {
    validateCount(data);
    if (!valid() || at < lastCountAt) return;
    const previousRevision = summary?.revision;
    summary = data;
    available = data.ready !== false;
    lastCountAt = at;
    nextPollAt = at + POLL_MS;
    setPreference(data.interval_minutes, data.preference_version);
    renderBadge(data);
    updateFilter(data);
    if (available && detect) detectChanges(data);
    if (!available) hide();
    if (current) {
      const group = data.groups.find(item => item.id === current.groupId);
      if (!group) hide();
      else {
        const changed = String(group.revision) !== String(current.group.revision);
        current.group = group;
        reminderHeading();
        if (changed && current.expanded) void loadRows(current.page);
      }
    }
    if (!panel.hidden && view === 'actions' && previousRevision !== undefined &&
        String(previousRevision) !== String(data.revision)) void loadPanel(panelPage);
    flush();
    schedule();
  }

  function sharedCount() {
    const cached = read('count');
    if (!cached || cached.generation !== generation() || !Number.isFinite(cached.at) ||
        cached.at > Date.now() + 1000 || Date.now() - cached.at >= POLL_MS) return null;
    try { validateCount(cached.data); return cached; } catch (_) { return null; }
  }

  async function performCount(force) {
    const startedAt = Date.now();
    const startedEpoch = epoch;
    const perform = async () => {
      if (!valid() || document.hidden || startedEpoch !== epoch) return null;
      const cached = sharedCount();
      if (cached && (!force || Number(cached.requested_at) >= startedAt)) {
        applyCount(cached.data, cached.at);
        return cached.data;
      }
      const startedGeneration = generation();
      const requestedAt = Date.now();
      const data = validateCount(await api(cfg.count_url));
      if (!valid() || startedEpoch !== epoch) return null;
      if (startedGeneration !== generation()) {
        countQueued = true;
        return null;
      }
      const at = Date.now();
      write('count', {data, at, requested_at: requestedAt, generation: startedGeneration});
      applyCount(data, at);
      channel?.postMessage({type: 'count', data, at, generation: startedGeneration});
      return data;
    };
    if (navigator.locks?.request)
      return navigator.locks.request(namespace + ':count', perform);
    const lease = read('count-lease');
    if (lease && lease.owner !== owner && Number(lease.until) > Date.now()) {
      nextPollAt = Math.min(nextPollAt, Date.now() + 5000);
      return null;
    }
    write('count-lease', {owner, until: Date.now() + 25000});
    try { return await perform(); }
    finally { if (read('count-lease')?.owner === owner) write('count-lease', {owner, until: 0}); }
  }

  function refreshCount(force = false) {
    if (!valid() || document.hidden) return Promise.resolve(null);
    if (countPromise) {
      if (force) countQueued = true;
      return countPromise;
    }
    const started = epoch;
    countPromise = (async () => {
      let result = null;
      let first = true;
      do {
        countQueued = false;
        try { result = await performCount(first && force); }
        catch (error) {
          if (error.name !== 'AbortError' && valid()) {
            available = false;
            nextPollAt = Date.now() + POLL_MS;
            renderBadge(null);
            if (current && Date.now() - lastCountAt >= POLL_MS) hide();
          }
        }
        first = false;
      } while (countQueued && started === epoch && valid() && !document.hidden);
      return result;
    })().finally(() => {
      if (started === epoch) countPromise = null;
      schedule();
    });
    return countPromise;
  }

  function invalidate(broadcast = true) {
    if (!valid()) return;
    if (broadcast) {
      const token = Date.now() + ':' + owner + ':' + Math.random();
      write('generation', token);
      channel?.postMessage({type: 'invalidate', generation: token});
    }
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => {
      if (!valid() || document.hidden) return;
      // The changed generation makes the previous cache ineligible. Reuse a
      // count already refreshed for this same commit by another browser tab.
      void refreshCount().then(() => {
        if (!panel.hidden && view === 'activity') void loadPanel(panelPage);
      });
    }, 250);
  }

  async function feed(viewName, page, group) {
    const endpoint = url(cfg.feed_url);
    if (!endpoint) throw new Error('Notification records are unavailable.');
    endpoint.searchParams.set('view', viewName);
    endpoint.searchParams.set('page', String(page));
    endpoint.searchParams.set('per_page', '10');
    if (group) endpoint.searchParams.set('group', group);
    const key = endpoint.href + ':' + epoch + ':' + generation();
    if (!feedRequests.has(key)) {
      const request = api(endpoint.href).then(data => {
        if (data.view !== viewName || !count(data.total) || !Array.isArray(data.records) ||
            !Number.isInteger(data.page) || !Number.isInteger(data.pages))
          throw new Error('Invalid notification records.');
        return data;
      }).finally(() => feedRequests.delete(key));
      feedRequests.set(key, request);
    }
    return feedRequests.get(key);
  }

  function pagination(host, page, pages, total, prefix, navigate) {
    host.replaceChildren();
    host.hidden = pages <= 1;
    if (pages <= 1) return;
    const previous = n('button', '', '‹ Previous');
    const next = n('button', '', 'Next ›');
    previous.type = next.type = 'button';
    previous.id = prefix + 'Previous';
    next.id = prefix + 'Next';
    previous.disabled = page <= 1;
    next.disabled = page >= pages;
    previous.addEventListener('click', () => navigate(page - 1));
    next.addEventListener('click', () => navigate(page + 1));
    host.append(previous, n('span', '', page + ' / ' + pages + ' · ' + total.toLocaleString()), next);
  }

  function renderPanel(data) {
    panelTotal = data.total;
    const focused = document.activeElement?.id;
    const scroll = list.scrollTop;
    list.replaceChildren();
    list.setAttribute('aria-busy', 'false');
    if (!data.records.length) empty(list, view === 'actions' ? 'All Caught Up' : '',
      view === 'actions' ? 'No activities require your action.' : 'No activity updates yet.');
    for (const row of data.records) {
      const target = url(row.url);
      if (!target) continue;
      const link = n('a', 'apex-information-row' + (row.is_read ? '' : ' is-unread'));
      link.id = 'apex-notification-' + encodeURIComponent(String(row.id));
      link.href = target.href;
      link.dataset.notificationId = String(row.id);
      const copy = n('span');
      const heading = n('strong', '', row.title || (view === 'actions' ? 'Action required' : 'Recorded update'));
      if (!row.is_read) {
        const dot = n('span', 'apex-information-unread-dot');
        dot.setAttribute('aria-hidden', 'true');
        heading.prepend(dot);
      }
      copy.append(heading);
      const meta = [row.reference, row.actor_name].filter(Boolean);
      if (meta.length) copy.append(n('p', '', meta.join(' · ')));
      else if (row.message) copy.append(n('p', '', row.message));
      if (row.category) copy.append(n('small', 'apex-notification-category', row.category));
      const side = n('span', 'apex-notification-row-meta');
      if (view === 'actions') side.append(n('span', 'apex-notification-pending', 'Pending'));
      const time = n('time', '', age(row.created_at));
      time.title = fullDate(row.created_at);
      if (date(row.created_at)) time.dateTime = date(row.created_at).toISOString();
      side.append(time);
      link.append(icon(view === 'actions' ? 'action' : 'check'), copy, side);
      link.setAttribute('aria-label', (view === 'actions' ? 'Pending action: ' : row.is_read ? 'Read: ' : 'Unread: ') +
        (row.title || 'Recorded notification'));
      if(!row.read_url)link.dataset.individualOnly='true';
      if(!row.is_read&&row.read_url){
        const read=n('button','apex-activity-mark-read','Mark as read');
        read.type='button';read.id='apexReadPanel-'+String(row.id);read.dataset.readNotice=row.read_url;
        read.setAttribute('aria-label','Mark as read, '+row.title);
        const entry=n('div','apex-notice-entry');
        entry.append(link,read);
        list.append(entry);
      }else list.append(link);
    }
    list.scrollTop = scroll;
    if (focused && !panel.hidden) $(focused)?.focus({preventScroll: true});
    pagination($('notificationPanelPagination'), data.page, data.pages, data.total,
      'notificationPage', page => void loadPanel(page));
    $('notificationPanelStatus').textContent = view === 'actions'
      ? data.total.toLocaleString() + ' actions requiring attention'
      : data.total.toLocaleString() + ' activity updates';
    $('notificationMarkAll').hidden=false;
    $('notificationMarkAll').disabled = unreadVersion>0 && badge.hidden;
    const all = url(cfg.all_url);
    if (all) {
      all.searchParams.set('view', view);
      $('notificationViewAll').href = all.href;
    }
    position();
  }

  async function loadPanel(page = 1) {
    if (panel.hidden || !valid()) return;
    const sequence = ++panelSequence;
    const started = epoch;
    const selectedView = view;
    if (page !== panelPage) list.scrollTop = 0;
    panelPage = page;
    list.setAttribute('aria-busy', 'true');
    if (!list.childElementCount) empty(list, '', 'Loading notifications…');
    try {
      const data = await feed(selectedView, page);
      if (sequence !== panelSequence || started !== epoch || panel.hidden || view !== selectedView) return;
      if (selectedView === 'actions' && data.ready === false) {
        empty(list, 'Preparing notifications', 'Existing pending actions are being prepared. Your work has not been cleared.',
          () => { invalidate(); void loadPanel(1); });
        $('notificationPanelPagination').hidden = true;
        $('notificationPanelStatus').textContent = 'Preparing existing actions';
        return;
      }
      panelPage = data.page;
      renderPanel(data);
    } catch (error) {
      if (error.name !== 'AbortError' && sequence === panelSequence && valid() && !panel.hidden) {
        empty(list, 'Notifications unavailable', error.message, () => void loadPanel(panelPage));
        $('notificationPanelPagination').hidden = true;
        $('notificationPanelStatus').textContent = 'Unable to load this view';
      }
    }
  }

  function selectView(next, focus = false) {
    view = next;
    panelPage = 1;
    actionTab.setAttribute('aria-selected', String(view === 'actions'));
    activityTab.setAttribute('aria-selected', String(view === 'activity'));
    actionTab.tabIndex = view === 'actions' ? 0 : -1;
    activityTab.tabIndex = view === 'activity' ? 0 : -1;
    list.setAttribute('aria-labelledby', view === 'actions' ? actionTab.id : activityTab.id);
    $('notificationMarkAll').hidden = false;
    list.replaceChildren();
    $('notificationPanelPagination').hidden = true;
    if (focus) (view === 'actions' ? actionTab : activityTab).focus();
    void loadPanel(1);
  }

  const seen = key => (read('seen', []) || []).includes(key);
  function markSeen(key) {
    write('seen', [key, ...(read('seen', []) || []).filter(value => value !== key)].slice(0, 100));
    channel?.postMessage({type: 'seen', key});
  }
  function offer(item) {
    if (!item.key || seen(item.key) || current?.key === item.key) return;
    candidates.set(item.groupId, item);
    while (candidates.size > 3) candidates.delete(candidates.keys().next().value);
  }
  function blocked() {
    return [...document.querySelectorAll('dialog[open],[role="dialog"][aria-modal="true"]')]
      .some(element => element.getClientRects().length && getComputedStyle(element).visibility !== 'hidden');
  }
  const canShow = () => window.ApexTabs?.active !== false && valid() && !document.hidden && !current && !blocked() && panel.hidden;
  function lease() {
    const old = read('lease');
    if (old && old.owner !== owner && Number(old.until) > Date.now()) return false;
    write('lease', {owner, until: Date.now() + 180000});
    return read('lease')?.owner === owner;
  }
  function release() {
    if (read('lease')?.owner === owner) write('lease', {owner, until: 0});
    if (unlock) {
      const done = unlock;
      unlock = null;
      done();
    }
  }
  function flush() {
    if (!canShow() || presenting || !candidates.size) return;
    const [key, item] = candidates.entries().next().value;
    candidates.delete(key);
    void present(item);
  }

  async function present(item) {
    if (!canShow() || presenting || seen(item.key)) return false;
    presenting = true;
    const attempt = async () => {
      if (!canShow() || seen(item.key) || !available || !lease()) return false;
      const group = summary.groups.find(value => value.id === item.groupId);
      if (!group || !group.count || (item.kind === 'pending' && minutes === null)) {
        release();
        return false;
      }
      markSeen(item.key);
      write('last-group', item.groupId);
      postpone();
      show({...item, group});
      await new Promise(resolve => { unlock = resolve; });
      return true;
    };
    try {
      if (navigator.locks?.request)
        return await navigator.locks.request(namespace + ':reminder', {ifAvailable: true}, lock => lock ? attempt() : false);
      if (!lease()) return false;
      await new Promise(resolve => setTimeout(resolve, 50));
      if (read('lease')?.owner !== owner) return false;
      return await attempt();
    } finally {
      presenting = false;
      if (!current) release();
      schedule();
    }
  }

  function reminderHeading() {
    if (!current) return;
    const group = current.group;
    title.textContent = (current.kind === 'new' ? 'New · ' : '') +
      (group.label || group.module || 'Action Required') + ' (' + group.count.toLocaleString() + ')';
    go.href = url(group.url).href;
  }
  function advance(now) {
    if (!current || !current.started || current.paused) return;
    current.remaining = Math.max(0, current.remaining - (now - current.last));
    current.last = now;
    progress.style.transform = 'scaleX(' + current.remaining / VISIBLE_MS + ')';
  }
  function animate(now) {
    frame = null;
    if (!current || current.paused || !current.started) return;
    advance(now);
    if (current.remaining <= 0) hide(true);
    else frame = requestAnimationFrame(animate);
  }
  function pause() {
    if (!current) return;
    const now = performance.now();
    if (!current.paused) advance(now);
    current.paused = Boolean(current.hover || current.expanded || current.keyboardFocus || document.hidden);
    current.last = now;
    toast.classList.toggle('is-paused', current.paused);
    if (frame) cancelAnimationFrame(frame);
    frame = null;
    if (!current.paused && current.started) frame = requestAnimationFrame(animate);
  }
  function show(item) {
    position();
    recordSequence++;
    current = {...item, page: 1, expanded: false, hover: false, keyboardFocus: false,
      paused: false, started: false, remaining: VISIBLE_MS, last: performance.now()};
    toast.dataset.activityId = item.key;
    toast.dataset.kind = item.kind;
    toast.classList.toggle('is-information', item.kind === 'new');
    toast.classList.remove('is-leaving', 'is-expanded', 'is-paused');
    toast.classList.add('is-entering');
    toast.hidden = false;
    rows.hidden = true;
    rows.replaceChildren();
    expand.setAttribute('aria-expanded', 'false');
    expand.setAttribute('aria-label', 'Expand records');
    expand.title = 'Expand records';
    progress.style.transform = 'scaleX(1)';
    reminderHeading();
    clearTimeout(entryTimer);
    entryTimer = setTimeout(() => {
      if (!current) return;
      toast.classList.remove('is-entering');
      current.started = true;
      current.hover = toast.matches(':hover');
      current.last = performance.now();
      pause();
    }, motion.matches ? 0 : 160);
    schedule();
  }
  function hide(fade = false) {
    if (!current && toast.hidden) return;
    current = null;
    recordSequence++;
    clearTimeout(entryTimer);
    clearTimeout(exitTimer);
    if (frame) cancelAnimationFrame(frame);
    frame = null;
    const finish = () => {
      toast.hidden = true;
      toast.classList.remove('is-entering', 'is-leaving', 'is-expanded', 'is-paused');
      rows.hidden = true;
      rows.replaceChildren();
      expand.setAttribute('aria-expanded', 'false');
      toast.removeAttribute('data-activity-id');
      release();
      schedule();
    };
    if (fade && !motion.matches) {
      toast.classList.add('is-leaving');
      exitTimer = setTimeout(finish, 140);
    } else finish();
  }

  async function loadRows(page = 1) {
    if (!current || !current.expanded) return;
    const item = current;
    const sequence = ++recordSequence;
    const started = epoch;
    if (item.page !== page) rows.scrollTop = 0;
    item.page = page;
    rows.setAttribute('aria-busy', 'true');
    if (!rows.childElementCount) rows.append(n('div', 'apex-activity-empty', 'Loading records…'));
    try {
      const data = await feed('actions', page, item.groupId);
      if (sequence !== recordSequence || started !== epoch || current !== item || !item.expanded) return;
      if (!data.total) {
        hide();
        invalidate();
        return;
      }
      item.page = data.page;
      item.group = {...item.group, count: data.total, revision: data.revision};
      reminderHeading();
      const scroll = rows.scrollTop;
      const focused = document.activeElement?.id;
      rows.replaceChildren();
      rows.setAttribute('aria-busy', 'false');
      for (const row of data.records) {
        const target = url(row.url);
        if (!target) continue;
        const link = n('a', 'apex-compact-reminder-record');
        link.id = 'apex-reminder-record-' + encodeURIComponent(String(row.id));
        link.href = target.href;
        const copy = n('span');
        copy.append(n('strong', '', row.reference || row.title || 'Pending activity'));
        if (row.title && row.title !== row.reference) copy.append(n('small', '', row.title));
        link.append(copy, n('span', 'apex-compact-reminder-record-state', row.status || 'Pending'));
        rows.append(link);
      }
      const pager = n('div', 'apex-compact-reminder-pagination');
      pager.id = 'apexReminderPagination';
      pagination(pager, data.page, data.pages, data.total, 'apexReminderPage', value => void loadRows(value));
      rows.append(pager);
      rows.scrollTop = scroll;
      if (focused) $(focused)?.focus({preventScroll: true});
    } catch (error) {
      if (error.name !== 'AbortError' && current === item && sequence === recordSequence) {
        if ([403, 404].includes(error.status)) {
          hide();
          invalidate();
        } else empty(rows, '', error.message, () => void loadRows(item.page));
      }
    }
  }

  function recurring() {
    if (!canShow() || presenting || !available || minutes === undefined || minutes === null ||
        Number(read('due')) > Date.now()) return;
    if (!summary.groups.length) {
      postpone();
      return;
    }
    const previous = read('last-group');
    const index = summary.groups.findIndex(group => group.id === previous);
    const group = summary.groups[(index + 1) % summary.groups.length];
    void present({kind: 'pending', groupId: group.id,
      key: 'pending:' + group.id + ':' + (Number(read('due')) || Date.now())});
  }

  function schedule() {
    clearTimeout(timer);
    if (!valid() || document.hidden) return;
    const now = Date.now();
    let due = nextPollAt;
    if (canShow() && !presenting) {
      if (candidates.size) due = Math.min(due, now + 400);
      else if (available && minutes !== undefined && minutes !== null && summary?.pending_count)
        due = Math.min(due, Number(read('due')) || now + interval());
    }
    if (current && !navigator.locks?.request) due = Math.min(due, now + 60000);
    timer = setTimeout(tick, Math.max(200, due - now));
  }
  async function tick() {
    if (!valid() || document.hidden) return;
    if (current && !navigator.locks?.request) write('lease', {owner, until: Date.now() + 180000});
    if (Date.now() >= nextPollAt) {
      nextPollAt = Date.now() + POLL_MS;
      await refreshCount();
    }
    if (canShow()) {
      if (candidates.size) flush();
      else recurring();
    }
    schedule();
  }

  function clearPrivate() {
    hide();
    closePanel();
    candidates.clear();
    feedRequests.clear();
    summary = null;
    available = false;
    countQueued = false;
    countPromise = null;
    list.replaceChildren();
    $('notificationPanelPagination').hidden = true;
    badge.textContent = '—';
    badge.hidden = true;
    $('notificationActionTabCount').textContent = '—';
    clearTimeout(timer);
    clearTimeout(refreshTimer);
  }

  // Preserve an explicit module filter through ordinary links/forms only.
  // Module fetch helpers preserve their own filters; no fetch/XHR interception.
  let activeAction = new URL(location.href).searchParams.get('action_required');
  const localPath = path => path.replace(/^\/life(?=\/|$)/, '').replace(/\/+$/, '') || '/';
  const pagePath = localPath(location.pathname);
  const parts = pagePath.split('/').filter(Boolean);
  const modulePrefix = '/' + parts.slice(0, parts[0] === 'operations' && parts[1] === 'invoicing' ? 2 : 1).join('/');
  function filterTarget(target) {
    return activeAction && target && !target.searchParams.has('action_required') &&
      localPath(target.pathname) !== '/' &&
      (localPath(target.pathname) === modulePrefix || localPath(target.pathname).startsWith(modulePrefix + '/')) &&
      !/\/(?:static|notifications|login|logout|workspaces)(?:\/|$)/.test(localPath(target.pathname));
  }
  function scoped(target) {
    if (filterTarget(target)) target.searchParams.set('action_required', activeAction);
    return target;
  }
  function updateFilter(data) {
    activeAction = new URL(location.href).searchParams.get('action_required');
    let banner = $('apexActiveActionFilter');
    if (!activeAction) {
      banner?.remove();
      document.querySelectorAll('[data-apex-action-filter-field]').forEach(field => field.remove());
      return;
    }
    if (!banner) {
      const content = $('apexMainContent');
      if (!content) return;
      banner = n('div', 'apex-activity-filter');
      banner.id = 'apexActiveActionFilter';
      const copy = n('span');
      const clear = n('a', '', 'Clear filter');
      const target = new URL(location.href);
      copy.id = 'apexActiveActionFilterLabel';
      clear.id = 'apexActiveActionFilterClear';
      clear.dataset.actionFilterClear = 'true';
      target.searchParams.delete('action_required');
      target.searchParams.delete('page');
      clear.href = target.href;
      banner.append(copy, clear);
      content.prepend(banner);
    }
    const group = data?.groups?.find(item => item.id === activeAction);
    $('apexActiveActionFilterLabel').textContent = group
      ? 'Action Required: ' + group.label : 'Showing the requested pending-action filter';
  }
  function formFilter(form) {
    if (!(form instanceof HTMLFormElement) || String(form.method).toLowerCase() !== 'get' ||
        form.hasAttribute('data-action-filter-clear')) return;
    const target = url(form.action || location.href);
    if (!filterTarget(target) || form.querySelector('[name="action_required"]')) return;
    const field = n('input');
    field.type = 'hidden';
    field.name = 'action_required';
    field.dataset.apexActionFilterField = 'true';
    field.value = activeAction;
    form.append(field);
  }
  if (activeAction) {
    document.querySelectorAll('form').forEach(formFilter);
    updateFilter(null);
  }
  document.addEventListener('submit', event => formFilter(event.target), true);
  for (const eventName of ['apex:results-updated', 'apex:action-filter-changed']) {
    document.addEventListener(eventName, () => updateFilter(summary));
  }

  bell.addEventListener('click', () => {
    if (!panel.hidden) {
      closePanel();
      return;
    }
    hide();
    panel.hidden = false;
    bell.setAttribute('aria-expanded', 'true');
    position();
    void loadPanel(panelPage);
    if (keyboard) (view === 'actions' ? actionTab : activityTab).focus({preventScroll: true});
    schedule();
  });
  actionTab.addEventListener('click', () => selectView('actions'));
  activityTab.addEventListener('click', () => selectView('activity'));
  for (const tab of [actionTab, activityTab]) tab.addEventListener('keydown', event => {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      selectView(event.key === 'Home' ? 'actions' : event.key === 'End' ? 'activity' :
        view === 'actions' ? 'activity' : 'actions', true);
    }
  });
  document.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (link && activeAction && !link.hasAttribute('data-action-filter-clear')) {
      const target = url(link.href);
      if (target && localPath(target.pathname) === pagePath) link.href = scoped(target).href;
    }
    if (!panel.contains(event.target) && !bell.contains(event.target)) closePanel();
    // A normal user click can make room after an explicit business dialog closes.
    schedule();
  });
  $('notificationMarkAll').addEventListener('click',event=>{
    void acknowledge(cfg.mark_all_url,event.currentTarget);
  });

  expand.addEventListener('click', () => {
    if (!current) return;
    current.expanded = !current.expanded;
    toast.classList.toggle('is-expanded', current.expanded);
    rows.hidden = !current.expanded;
    expand.setAttribute('aria-expanded', String(current.expanded));
    expand.setAttribute('aria-label', current.expanded ? 'Collapse records' : 'Expand records');
    expand.title = current.expanded ? 'Collapse records' : 'Expand records';
    pause();
    if (current.expanded) void loadRows(current.page);
  });
  $('apexCompactReminderClose').addEventListener('click', () => hide());
  go.addEventListener('click', () => hide());
  rows.addEventListener('click', event => { if (event.target.closest('a[href]')) hide(); });
  toast.addEventListener('mouseenter', () => { if (current) { current.hover = true; pause(); } });
  toast.addEventListener('mouseleave', () => { if (current) { current.hover = false; pause(); } });
  function focusPause() {
    if (!current) return;
    current.keyboardFocus = toast.contains(document.activeElement) &&
      (keyboard || document.activeElement?.matches(':focus-visible'));
    pause();
  }
  toast.addEventListener('focusin', focusPause);
  toast.addEventListener('focusout', () => setTimeout(focusPause, 0));
  document.addEventListener('keydown', event => {
    if (event.key === 'Tab') { keyboard = true; focusPause(); }
    if (event.key === 'Escape') {
      if (!panel.hidden) { event.preventDefault(); closePanel(true); }
      else if (current && toast.contains(document.activeElement)) {
        event.preventDefault();
        hide();
        bell.focus();
      }
    }
  });
  document.addEventListener('pointerdown', () => {
    keyboard = false;
    if (current) { current.keyboardFocus = false; pause(); }
  }, true);
  addEventListener('resize', () => { if (!panel.hidden || current) position(); });

  // Only an actual committed notification-state change invalidates the count.
  addEventListener('apex:notifications-changed', () => invalidate(), true);
  addEventListener('apex:notifications-refresh', () => {
    invalidate();
    if (!panel.hidden && view === 'activity') void loadPanel(panelPage);
    channel?.postMessage({type: 'read'});
  }, true);
  channel?.addEventListener('message', event => {
    const data = event.data;
    if (!data || !valid()) return;
    if (data.type === 'count' && data.generation === generation() && Number.isFinite(data.at)) {
      try { applyCount(validateCount(data.data), data.at); } catch (_) {}
    } else if(data.type==='ack') receiveRead(data.data);
    else if (data.type === 'invalidate') invalidate(false);
    else if (data.type === 'read' && !panel.hidden && view === 'activity') void loadPanel(panelPage);
    else if (data.type === 'seen') {
      for (const [key, item] of candidates) if (item.key === data.key) candidates.delete(key);
    } else if (data.type === 'due' && Number.isFinite(data.due)) {
      write('due', Math.max(Number(read('due')) || 0, data.due));
      schedule();
    } else if (data.type === 'preference') {
      try { setPreference(data.minutes, data.version); } catch (_) {}
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      hide();
      closePanel();
      clearTimeout(timer);
    } else {
      // Resume the existing schedule; focus itself makes no network request.
      schedule();
    }
  });
  addEventListener('apex:workspace-transition-start', () => {
    changing = true;
    epoch++;
    controllers.forEach(controller => controller.abort());
    clearPrivate();
  });
  addEventListener('apex:workspace-transition-return', () => {
    changing = false;
    epoch++;
    countPromise = null;
    nextPollAt = Date.now() + POLL_MS;
    void refreshCount();
    schedule();
  });
  addEventListener('pagehide', () => {
    stopped = true;
    epoch++;
    controllers.forEach(controller => controller.abort());
    clearPrivate();
  });
  addEventListener('pageshow', event => {
    if (event.persisted) {
      stopped = changing = false;
      epoch++;
      countPromise = null;
      nextPollAt = Date.now() + POLL_MS;
      void refreshCount(true);
      schedule();
    }
  });

  async function loadPreference() {
    const form = $('activityReminderPreferenceForm');
    if (!form) return;
    const select = $('activityReminderInterval');
    const save = $('activityReminderPreferenceSave');
    const status = $('activityReminderPreferenceStatus');
    const reload = $('activityReminderPreferenceReload');
    select.disabled = save.disabled = true;
    reload.hidden = true;
    try {
      const data = await api(cfg.preferences_url);
      select.replaceChildren();
      for (let value = 1; value <= 10; value++) {
        const option = n('option', '', value + (value === 1 ? ' minute' : ' minutes'));
        option.value = String(value);
        select.append(option);
      }
      if (data.can_disable) {
        const option = n('option', '', 'Never');
        option.value = 'never';
        select.append(option);
      }
      select.value = data.minutes === null ? 'never' : String(data.minutes);
      $('activityReminderPreferenceVersion').value = String(data.version);
      status.textContent = 'Saved to your profile for this workspace.';
      status.classList.remove('is-error');
      select.disabled = save.disabled = false;
      setPreference(data.minutes, data.version);
    } catch (_) {
      status.textContent = 'Your saved reminder preference could not be loaded.';
      status.classList.add('is-error');
      reload.hidden = false;
    }
  }

  const preferenceForm = $('activityReminderPreferenceForm');
  if (preferenceForm) {
    $('activityReminderPreferenceReload').addEventListener('click', () => void loadPreference());
    preferenceForm.addEventListener('submit', async event => {
      event.preventDefault();
      const select = $('activityReminderInterval');
      const button = $('activityReminderPreferenceSave');
      const status = $('activityReminderPreferenceStatus');
      const reload = $('activityReminderPreferenceReload');
      if (button.disabled) return;
      button.disabled = true;
      try {
        const data = await api(cfg.preferences_url, {method: 'POST', body: JSON.stringify({
          minutes: select.value === 'never' ? 'never' : Number(select.value),
          expected_version: $('activityReminderPreferenceVersion').value
        })});
        $('activityReminderPreferenceVersion').value = String(data.version);
        setPreference(data.minutes, data.version);
        status.textContent = data.minutes === null ? 'Recurring pending reminders are disabled for your account.'
          : 'Reminder interval saved: ' + data.minutes + (data.minutes === 1 ? ' minute.' : ' minutes.');
        status.classList.remove('is-error');
        reload.hidden = true;
        // Invalidate only cached preferences, without another count request.
        const cached = read('count');
        if (cached?.data) {
          cached.data.interval_minutes = data.minutes;
          cached.data.preference_version = data.version;
          write('count', cached);
        }
        channel?.postMessage({type: 'preference', minutes: data.minutes, version: data.version});
      } catch (error) {
        status.textContent = error.status === 409
          ? 'This preference changed elsewhere. Reload the saved preference before saving again.' : error.message;
        status.classList.add('is-error');
        if (error.status === 409) reload.hidden = false;
      } finally { if (reload.hidden) button.disabled = false; }
    });
    void loadPreference();
  }

  window.ApexActivityCenter = Object.freeze({
    workspace, userId: user, refresh: () => invalidate(),
    // Capacity hint only. Never initiate a count or expose its response.
    get counting() { return countPromise !== null; },
    whenCountSettles(callback) {
      if (countPromise) countPromise.then(() => callback(), () => callback());
    }
  });
  renderBadge(null);
  // A handoff has just reauthorized this account and workspace. Only a
  // fresh empty badge can be reused. Positive counts and ordinary redirects
  // always load live to account for committed changes and time transitions.
  const recent=cfg.handoff&&validOwnerScope?sharedCount():null;
  if(recent?.data?.ready===true&&recent.data.unread_count===0&&recent.data.pending_count===0&&
      recent.data.groups.length===0&&Date.now()-recent.at<8000){
    applyCount(recent.data,recent.at);
    nextPollAt=Math.min(nextPollAt,recent.at+8000);
  }else void refreshCount(true);
  schedule();
})();
