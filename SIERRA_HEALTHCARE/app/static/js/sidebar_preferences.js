// The initial class is server-rendered. Never load shell state from window.ApexWorkspaceStorage.local.
(() => {
  const body = document.body;
  const toggle = document.getElementById('sidebarToggle');
  const userId = body.dataset.sidebarUser;
  if (!toggle || !userId) return;
  let version = Number(body.dataset.sidebarVersion || 0);
  const cookieName = `apex_sidebar_${userId}`;
  const sync = () => {
    const collapsed = body.classList.contains('sidebar-collapsed');
    toggle.textContent = collapsed ? '›' : '‹';
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
    toggle.title = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
  };
  sync();
  toggle.addEventListener('click', () => {
    const collapsed = !body.classList.contains('sidebar-collapsed');
    body.classList.toggle('sidebar-collapsed', collapsed);
    sync();
    version += 1;
    const requestVersion = version;
    // This transient delivery cookie makes the next server-rendered page correct
    // even when navigation happens before the POST response arrives.
    document.cookie = `${cookieName}=${version}:${collapsed ? 1 : 0}; Path=/; Max-Age=120; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`;
    fetch(body.dataset.sidebarSaveUrl, {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: {'Content-Type':'application/json', 'Accept':'application/json',
                'X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content || ''},
      body: JSON.stringify({collapsed, version: requestVersion})
    }).then(async response => {
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.message || 'Sidebar preference was not saved.');
      if (version === requestVersion && Number(data.version) > version) {
        version = Number(data.version);
        body.classList.toggle('sidebar-collapsed', Boolean(data.collapsed));
        sync();
      }
      toggle.removeAttribute('data-save-failed');
    }).catch(() => {
      // The next authenticated navigation retries the cookie in PostgreSQL.
      // Expose failure; never falsely announce persistence.
      toggle.dataset.saveFailed = '1';
      toggle.title = 'Sidebar changed. Preference save will retry on the next page.';
    });
  });
})();
