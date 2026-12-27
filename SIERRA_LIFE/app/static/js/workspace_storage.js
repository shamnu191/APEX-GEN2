/* Browser state belongs to one workspace and authenticated shared identity. */
(() => {
  const body=document.body;
  const prefix=`apex153:${body.dataset.workspace || 'healthcare'}:${body.dataset.workspaceUserId || 'anonymous'}:`;
  // A list-to-detail return belongs to one live visit. It never survives a
  // host reload or shares its criteria with another tab for the same list.
  let visit;
  try {visit=parent.ApexTabHost?.visit(window);}catch{}
  const transient=(kind,key)=>visit && kind==='sessionStorage' &&
    /^(?:apex-list-workspace:|list-visit-|apex139RecordNavigation|apex141ListState:|sales-request-return:|apex\.invoice\.viewTransition\.)/.test(key);
  // Business drafts and replay protection keep their existing durable keys.
  const scope=kind=>({
    getItem:key=>transient(kind,key)?visit.get(key)??null:window[kind].getItem(prefix+key),
    setItem:(key,value)=>transient(kind,key)?visit.set(key,String(value)):window[kind].setItem(prefix+key,value),
    removeItem:key=>transient(kind,key)?visit.delete(key):window[kind].removeItem(prefix+key)
  });
  function purgePrivateState() {
    visit?.clear();
    for (const kind of ['localStorage', 'sessionStorage']) {
      try {
        const storage = window[kind];
        for (const key of Object.keys(storage)) {
          if (kind==="localStorage" && /^apex153:(healthcare|life):[a-f0-9]{32}:display-mode$/.test(key)) continue;
          if (/^apex(?:153:|[-_:])/i.test(key)) storage.removeItem(key);
        }
      } catch (_) { /* Server logout still invalidates credentials. */ }
    }
  }
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    try {
      if (['/logout', '/life/logout'].includes(new URL(form.action, location.href).pathname)) { form.target='_top'; top.ApexWeb?.preserve(); purgePrivateState(); }
    } catch (_) {}
  }, true);
  window.ApexWorkspaceStorage=Object.freeze({local:scope('localStorage'),session:scope('sessionStorage'),purge:purgePrivateState});
})();
