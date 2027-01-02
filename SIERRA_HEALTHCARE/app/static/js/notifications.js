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
  const toast = $('apexCompactReminder');
  const title = $('apexCompactReminderTitle');

  if (!user || !bell || !badge || !panel || !toast) return;
  const valid = () => running &&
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

  const n = (tag, cls, value) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (value !== undefined) element.textContent = String(value);
    return element;
  };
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


  let running = false, summary, busy = false, waiters = [], subscription, panelRead, registerRead;
  let sequence = 0, panelPage = 1, pageRevision = 0, generation = 0, alarm;
  const access=(()=>{try{return window.ApexQuickModulesCache?.metadata || JSON.parse($('apexQuickModulesState')?.textContent||'null');}catch(_){return null;}})();
  const namespace=['apex','actions','0340',workspace,user,
    access?.cache_scope || 'session',access?.catalog_revision || ''].join(':');
  const endpoint = url(cfg.count_url);
  if (!endpoint) return;
  const register = $('notificationPageViews') && document.querySelector('.notification-page-panel');
  const clearButtons = [$('notificationMarkAll'), $('notificationPageClearAll')].filter(Boolean);
  const clearURL = url(cfg.mark_all_url);
  let clearing = false;
  function setButtons() {
    for (const button of clearButtons) {
      button.disabled = clearing || !clearURL || !summary?.bell_count || !summary?.as_of;
      button.textContent = clearing ? 'Clearing…' : 'Clear All';
    }
  }
  function emptyBell(ready) {
    panelPage = 1;
    list.replaceChildren(n('p','apex-activity-empty', !ready ? 'Preparing pending actions…' :
      summary?.pending_count ? 'Bell cleared. View all to see pending actions.' : 'No pending actions.'));
    list.setAttribute('aria-busy','false');
    $('notificationPanelPagination').hidden = true;
    $('notificationPanelStatus').textContent = (summary?.pending_count || 0).toLocaleString()+' pending';
  }
  async function clearAll() {
    if (!valid() || clearing || !clearURL || !summary?.bell_count || !summary.as_of) return;
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
    const epoch = generation;
    const {as_of,through_id} = summary;
    const status = panel.hidden ? $('notificationClearStatus') : $('notificationPanelStatus');
    clearing = true;
    setButtons();
    if(status)status.textContent='Clearing…';
    try {
      const response = await fetch(clearURL, {
        method:'POST', credentials:'same-origin', cache:'no-store', erpSkipLoading:true,
        headers:{Accept:'application/json','Content-Type':'application/json','X-CSRFToken':csrf || ''},
        body:JSON.stringify({user_id:user,workspace,through_id,as_of})
      });
      if(!response.ok || response.redirected)throw new Error();
      const result=await response.json();
      if(epoch!==generation || !valid())return;
      const {all_read,updated,unread_count,unread_version,...data}=context(result);
      if(!all_read || !data.ok || !count(data.bell_count))throw new Error();
      publish(data);
      if(status)status.textContent=updated.toLocaleString()+(updated===1?' notification cleared':' notifications cleared');
    } catch (_) {
      if(epoch!==generation || !valid())return;
      if(status)status.textContent='Could not confirm clearing. Check the bell and retry.';
      wake();
    } finally {
      if(epoch===generation) {clearing=false;setButtons();}
    }
  }
  for (const button of clearButtons) button.addEventListener('click',clearAll);
  const promiseDone = () => {
    busy=false;
    for (const cb of waiters.splice(0)) cb();
  };
  function closePanel(focus=false) {
    if (panel.hidden) return;
    panel.hidden = true;
    panelRead?.abort();
    sequence++;
    bell.setAttribute('aria-expanded','false');
    if (focus) bell.focus();
  }
  async function loadPanel(page=1, requested=false) {
    if (!valid() || panel.hidden) return;
    panelRead?.abort();
    panelRead = new AbortController();
    const seq=++sequence;
    const target=url(cfg.feed_url);
    target.searchParams.set('view','actions');
    target.searchParams.set('bell','1');
    target.searchParams.set('page',String(page));
    target.searchParams.set('per_page','10');
    if(requested && window.ApexModuleLoading)list.replaceChildren(window.ApexModuleLoading.localCard('Action Required'));
    list.setAttribute('aria-busy','true');
    try {
      const response=await fetch(target,{signal:panelRead.signal,erpSkipLoading:true,cache:'no-store',headers:{Accept:'application/json'}});
      if (!response.ok || response.redirected) throw new Error();
      const data=context(await response.json());
      if (seq!==sequence || !valid() || !Array.isArray(data.records)) return;
      panelPage = data.page;
      const scroll=list.scrollTop;
      list.replaceChildren();
      if (!data.records.length) {
        emptyBell(data.ready);
        return;
      }
      for (const row of data.records) {
        const href=url(row.url);
        if (!href || !row.pending) continue;
        const link=n('a','apex-information-row');
        link.id='apex-notification-'+row.id;
        link.href=href.href;
        link.dataset.notificationId=row.id;
        const copy=n('span'), side=n('span','apex-notification-row-meta');
        copy.append(n('strong','',row.title || 'Action required'));
        copy.append(n('p','',row.reference || row.message || ''));
        if(row.category) copy.append(n('small','apex-notification-category',row.category));
        side.append(n('span','apex-notification-pending','Pending'));
        const time=n('time','',age(row.created_at));
        time.title=fullDate(row.created_at);
        side.append(time);
        link.append(icon('action'),copy,side);
        list.append(link);
      }
      list.scrollTop=scroll;
      pagination($('notificationPanelPagination'),data.page,data.pages,data.total,'apexNotification',loadPanel);
      $('notificationPanelStatus').textContent=data.total.toLocaleString()+' in bell';
    } catch (_) {
      if (seq!==sequence) return;
      list.replaceChildren(n('p','apex-activity-empty','Pending actions unavailable.'));
      const retry=n('button','btn btn-secondary','Retry');
      retry.onclick=()=>loadPanel(page,true);
      list.append(retry);
      $('notificationPanelPagination').hidden=true;
    } finally {
      if(seq===sequence) list.setAttribute('aria-busy','false');
    }
  }
  // Refresh just the current filtered page when its pending projection changed.
  async function refreshRegister() {
    if (!register || !valid()) return;
    registerRead?.abort();
    registerRead = new AbortController();
    const rev=++pageRevision;
    try {
      const response=await fetch(location.href,{signal:registerRead.signal,erpSkipLoading:true,cache:'no-store',headers:{'X-Requested-With':'XMLHttpRequest'}});
      if(!response.ok || response.redirected) throw new Error();
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      if(rev!==pageRevision || !valid()) return;
      if(!doc.querySelector('.notification-page-panel') ||
         String(doc.body.dataset.workspaceUserId)!==user || doc.documentElement.dataset.workspace!==workspace) throw new Error();
      const dest=register.querySelector('tbody');
      dest.replaceChildren(...doc.querySelector('.notification-page-panel tbody').childNodes);
      register.querySelector('.table-wrap').nextElementSibling?.remove();
      const pager=doc.querySelector('.notification-page-panel .table-wrap').nextElementSibling;
      if(pager)register.append(pager);
      document.dispatchEvent(new CustomEvent('apex:results-updated'));
    } catch(_) {
      if(rev!==pageRevision) return;
      const row=n('tr'),td=n('td','', 'Actions changed. ');
      const reload=n('a','','Reload this page');
      reload.href=location.href;
      td.colSpan=6; td.append(reload); row.append(td);
      register.querySelector('tbody').replaceChildren(row);
    }
  }
  const alerts=[], seen=new Set();
  function showNext() {
    if(!valid() || !alerts.length || !toast.hidden || document.hidden || window.ApexTabs?.active===false) return;
    const item=alerts.shift();
    title.textContent='Delivery Request '+item.reference+' · '+item.status;
    position();
    toast.hidden=false;
    alarm=setTimeout(hideAlert,4600);
  }
  function hideAlert(){
    clearTimeout(alarm); toast.hidden=true; title.textContent='';
    showNext();
  }
  function present(item){
    if(!item?.id || seen.has(item.id) || !valid() || document.hidden || window.ApexTabs?.active===false) return;
    seen.add(item.id);
    if(seen.size>128)seen.delete(seen.values().next().value);
    const key=namespace+':delivery';
    const claim=()=>{
      if(!valid() || document.hidden || window.ApexTabs?.active===false)return;
      try{
        const recent=JSON.parse(localStorage.getItem(key)||'[]');
        if(recent.includes(item.id))return;
        localStorage.setItem(key,JSON.stringify(recent.slice(-63).concat(item.id)));
      }catch(_){}
      alerts.push(item);showNext();
    };
    if(navigator.locks) navigator.locks.request(key+':'+item.id,{ifAvailable:true},grant=>{ if(grant)claim(); }).catch(claim);
    else claim();
  }
  function paint(data,force=false,cached=false){
    if(!valid() || !data?.ok || !count(data.pending_count))return;
    context(data);
    const {alerts:items,adjustments,samples,changed_tasks,cancelled_requests,delivered_requests,asn_queue_changed,asn_changes,...minimal}=data;
    // A delayed count must not put acknowledged rows back in another tab.
    // Delivery alerts and operational events still have their own lifecycles.
    if (!summary?.as_of || (data.as_of || 0) >= summary.as_of) {
      const changed=summary && summary.revision!==data.revision;
      summary=minimal;
      if (count(data.task_count)) {
        window.apexInboxSummary={count:data.task_count,updated:data.task_updated};
        window.dispatchEvent(new CustomEvent('apex:inbox-summary',{detail:{...window.apexInboxSummary,
          ids:cached?[]:(changed_tasks||[]),force:!cached&&force,cached}}));
      }
      const unseen=count(data.bell_count) ? data.bell_count : data.pending_count;
      badge.textContent=unseen.toLocaleString();
      badge.hidden=unseen===0;
      bell.setAttribute('aria-label','Action Required, '+unseen+' in bell, '+data.pending_count+' pending');
      $('notificationActionTabCount').textContent=badge.textContent;
      setButtons();
      if(!cached && (changed || force)){
        if(changed && !clearing && $('notificationClearStatus'))$('notificationClearStatus').textContent='';
        if(!panel.hidden) {
          if(unseen===0) {sequence++;emptyBell(data.ready);}
          else void loadPanel(panelPage);
        }
        if(register)void refreshRegister();
      }
    }
    if(asn_queue_changed && !cached)document.dispatchEvent(new CustomEvent('apex:asn-queue-changed',{detail:asn_changes}));
    for(const id of delivered_requests||[]){
      document.dispatchEvent(new CustomEvent('apex:manual-delivery',{detail:{request_id:id,fromEvent:true}}));
    }
    for(const id of cancelled_requests||[]){
      if(!/^\d+$/.test(id))continue;
      const row=document.querySelector('[data-drq-request-id="'+id+'"]');
      const detail=document.querySelector('.ar-detail-page[data-request-id="'+id+'"]');
      if(!row&&!detail)continue;
      if(detail){
        detail.querySelectorAll('[data-delivery-start],[data-delivery-cancel],[data-drq-reject-trigger],a[href*="/prepare"]').forEach(n=>n.remove());
        detail.querySelectorAll('[data-delivery-status]').forEach(n=>window.ApexDeliveryStatus0208?.apply(n,{status:'CANCELLED'},'Cancelled'));
      }
      document.dispatchEvent(new CustomEvent('apex:delivery-action-updated',{detail:{
        request_id:id,status:'CANCELLED',status_label:'Cancelled',fromEvent:true}}));
    }
    for(const item of items||[])present(item);
    for(const id of samples||[])window.dispatchEvent(new CustomEvent('apex:damage-samples',{detail:{id}}));
    for(const id of adjustments||[])window.dispatchEvent(new CustomEvent('apex:stock-adjustment',{detail:{id}}));
    promiseDone();
  }
  const active = () => valid() && window.ApexTabActivity?.active !== false;
  function publish(data) { subscription?.publish(data); }
  function wake() { subscription?.wake(); }
  function start() {
    if (running) return;
    running=busy=true;
    if (!valid() || !window.ApexActionHub) { stop(); return; }
    subscription = window.ApexActionHub.join({namespace, endpoint:endpoint.href, user, workspace}, {
      active, paint, settle:promiseDone,
      revoked(status) {
        stop();
        window.dispatchEvent(new CustomEvent('apex:workspace-access-revoked',{detail:{workspace,status}}));
      }
    });
  }
  // Only the active view handles a delivery or stock event. On activation
  // restore the latest badge from host memory, never request a feed or replay alerts.
  window.addEventListener('apex:tab-activity', event => {
    if (event.detail.active) { subscription?.resume(); return; }
    alerts.length=0;
    hideAlert();
    closePanel();
    pageRevision++;
    registerRead?.abort();
  });
  function stop(reset=false){
    if (!running) return;
    running=false;
    generation++;
    subscription?.leave();
    if(reset) subscription?.revoke();
    subscription=null;
    registerRead?.abort();
    summary=null;
    clearing=false;
    setButtons();
    closePanel();
    list.replaceChildren();
    badge.hidden=true;
    alerts.length=0;
    hideAlert();
    promiseDone();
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

  // Tab navigation can consume the click before it bubbles to the panel.
  window.addEventListener('click', event => {
    if (event.target.closest?.('#notificationViewAll')) closePanel();
  }, true);
  window.addEventListener('apex:inbox-open',()=>closePanel());
  bell.addEventListener('click',()=>{
    if(!panel.hidden){closePanel();return;}
    panel.hidden=false;
    bell.setAttribute('aria-expanded','true');
    position();
    loadPanel(panelPage,true);
  });
  $('apexCompactReminderClose').addEventListener('click',hideAlert);
  document.addEventListener('click',event=>{
    const link=event.target.closest('a[href]');
    if(link && activeAction && !link.closest('#apexTaskPanel') && !link.hasAttribute('data-action-filter-clear')){
      const target=url(link.href);
      if(target && localPath(target.pathname)===pagePath)link.href=scoped(target).href;
    }
    if(!panel.contains(event.target) && !bell.contains(event.target))closePanel();
  });
  document.addEventListener('keydown',e=>{if(e.key==='Escape')closePanel(true);});
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden){alerts.length=0;hideAlert();closePanel();}
  });
  addEventListener('resize',position);
  addEventListener('apex:workspace-access-revoked',()=>stop(true));
  addEventListener('apex:workspace-transition-start',()=>stop());
  addEventListener('apex:workspace-transition-return',start);
  addEventListener('pagehide',()=>stop());
  addEventListener('pageshow',event=>{if(event.persisted)start();});
  window.ApexActivityCenter=Object.freeze({
    workspace,userId:user,refresh:()=>wake(),get counting(){return busy;},
    whenCountSettles(fn){if(busy)waiters.push(fn);else fn();}
  });
  start();
})();
