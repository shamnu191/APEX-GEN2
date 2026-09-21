(() => {
  const bell = document.getElementById('notificationBell');
  const badge = document.getElementById('notificationBellCount');
  const panel = document.getElementById('notificationPanel');
  const list = document.getElementById('notificationPanelList');
  const allLink = document.getElementById('notificationViewAll');
  if (!bell || !badge || !panel || !list) return;
  let busy = false;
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
    if (busy || document.hidden) return;
    busy = true;
    try {
      const response = await fetch('/notifications/api/recent', {credentials:'same-origin', headers:{'Accept':'application/json'}, erpSkipLoading:true});
      if (!response.ok) return;
      const data = await response.json();
      const count = Number(data.unread_count || 0);
      badge.textContent = count > 99 ? '99+' : String(count);
      badge.hidden = count < 1;
      list.innerHTML = '';
      const rows = data.notifications || [];
      if (!rows.length) {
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
})();
