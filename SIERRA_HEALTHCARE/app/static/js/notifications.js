(() => {
  const bell = document.getElementById('notificationBell');
  const badge = document.getElementById('notificationBellCount');
  const panel = document.getElementById('notificationPanel');
  const list = document.getElementById('notificationPanelList');
  const allLink = document.getElementById('notificationViewAll');
  if (!bell || !badge || !panel || !list) return;
  const workspace = document.documentElement.dataset.workspace || 'healthcare';
  const userId = document.body.dataset.workspaceUserId || '';
  let busy = false, transitionPending = false, contextEpoch = 0;
  const clearPrivate = () => { list.replaceChildren(); badge.textContent='0'; badge.hidden=true; panel.hidden=true; bell.setAttribute('aria-expanded','false'); };
  const relative = (value) => {
    if (!value) return '';
    const seconds = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 1000));
    if (seconds < 60) return `${seconds}s ago`;
    if (seconds < 3600) return `${Math.floor(seconds/60)} min ago`;
    if (seconds < 86400) return `${Math.floor(seconds/3600)} hr ago`;
    return `${Math.floor(seconds/86400)} day${Math.floor(seconds/86400)===1?'':'s'} ago`;
  };
  const escapeHtml = (value) => { const div=document.createElement('div'); div.textContent=String(value ?? ''); return div.innerHTML; };
  async function refresh() {
    if (busy || document.hidden || transitionPending) return;
    busy = true;
    const started = contextEpoch;
    try {
      const response = await fetch('/notifications/api/recent', {credentials:'same-origin', cache:'no-store',
        headers:{'Accept':'application/json','X-APEX-Workspace':workspace}, erpSkipLoading:true});
      if (started!==contextEpoch || transitionPending) return;
      if (response.redirected && !(response.headers.get('content-type') || '').includes('application/json')) {
        clearPrivate();
        window.dispatchEvent(new CustomEvent('apex:workspace-access-revoked',{detail:{workspace,status:401}}));
        return;
      }
      if (!response.ok) {
        if ([401,403].includes(response.status)) {
          clearPrivate();
          window.dispatchEvent(new CustomEvent('apex:workspace-access-revoked',{detail:{workspace,status:response.status}}));
        }
        return;
      }
      const data = await response.json();
      if (started!==contextEpoch || transitionPending || data.workspace!==workspace) {clearPrivate();return;}
      if (userId && String(data.user_id || '')!==userId) {
        clearPrivate();
        window.dispatchEvent(new CustomEvent('apex:workspace-access-revoked',{detail:{workspace,status:401}}));
        return;
      }
      document.querySelectorAll('[data-workspace-switch]').forEach(button => {
        if (data.workspace_permissions && data.workspace_permissions[button.dataset.workspaceSwitch] !== true) {
          button.hidden = true;
          button.disabled = true;
        }
      });
      const count = Number(data.unread_count || 0);
      badge.textContent = count > 99 ? '99+' : String(count);
      badge.hidden = count < 1;
      list.innerHTML = '';
      const rows = data.notifications || [];
      const newPOs = data.new_po_group;
      document.querySelectorAll('[data-new-po-attention]').forEach(section => {
        section.hidden = !(newPOs && Number(newPOs.count) > 0);
        const number = section.querySelector('[data-new-po-count]');
        const message = section.querySelector('[data-new-po-message]');
        const target = section.querySelector('[data-new-po-group-link]');
        if (number) number.textContent = String(Number(newPOs?.count) || 0);
        if (message) message.textContent = newPOs?.message || '';
        if (target && newPOs?.url) target.href = newPOs.url;
      });
      if (newPOs && Number(newPOs.count) > 0) {
        const link = document.createElement('a');
        link.className = 'notification-panel-item is-unread notification-panel-new-po-group';
        link.href = newPOs.url;
        link.innerHTML = `<span class="notification-state-dot" aria-hidden="true"></span><span class="notification-panel-copy"><span class="new-po-eyebrow">Attention Required</span><strong>${escapeHtml(newPOs.title)}</strong><span>${escapeHtml(newPOs.message)}</span><small>View New POs · ${Number(newPOs.count)} New POs</small></span>`;
        list.appendChild(link);
      }
      if (!rows.length && !(newPOs && Number(newPOs.count) > 0)) {
        list.innerHTML = '<div class="notification-panel-empty">No notifications yet.</div>';
      } else {
        rows.forEach((row) => {
          const link = document.createElement('a');
          link.className = `notification-panel-item${row.is_read ? '' : ' is-unread'}`;
          link.href = row.open_url;
          const taskStatus = row.task_status_label && row.task_status_class ? `<span class="status-badge notification-task-status ${escapeHtml(row.task_status_class)}">${escapeHtml(row.task_status_label)}</span>` : '';
          link.innerHTML = `<span class="notification-state-dot" aria-hidden="true"></span><span class="notification-panel-copy"><strong><span class="notification-mini-icon tone-${escapeHtml(row.tone || 'neutral')}">${escapeHtml(row.icon || 'i')}</span>${escapeHtml(row.title)}</strong><span>${escapeHtml(row.message)}</span>${taskStatus}<small>${escapeHtml(row.category)}${row.reference ? ` · ${escapeHtml(row.reference)}` : ''} · ${relative(row.created_at)}</small></span>`;
          list.appendChild(link);
        });
      }
      if (allLink && data.all_url) allLink.href = data.all_url;
    } catch (_) { /* lightweight polling must never break ERP page */ }
    finally { busy = false; }
  }
  bell.addEventListener('click', (event) => {
    event.stopPropagation();
    const open = panel.hidden;
    panel.hidden = !open;
    bell.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) refresh();
  });
  document.addEventListener('click', (event) => {
    if (!panel.hidden && !panel.contains(event.target) && event.target !== bell) {
      panel.hidden = true; bell.setAttribute('aria-expanded','false');
    }
  });
  refresh();
  window.setInterval(refresh, 45000);
  window.addEventListener('focus', refresh);
  window.addEventListener('apex:notifications-refresh', refresh);
  window.addEventListener('apex:workspace-transition-start',()=>{transitionPending=true;contextEpoch+=1;clearPrivate();});
  window.addEventListener('apex:workspace-transition-return',()=>{transitionPending=false;contextEpoch+=1;void refresh();});
})();
