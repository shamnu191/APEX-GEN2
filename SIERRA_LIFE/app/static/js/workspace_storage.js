/* Browser state belongs to one workspace and authenticated shared identity. */
(() => {
  const body=document.body;
  const prefix=`apex153:${body.dataset.workspace || 'healthcare'}:${body.dataset.workspaceUserId || 'anonymous'}:`;
  let visit='';
  try {visit=parent.ApexTabHost?.scope(window)||'';}catch{}
  // Only list/navigation state is visit-specific. Preserve the existing
  // transaction draft and idempotency keys through redirects and reloads.
  const keyFor=(kind,key)=>prefix+(kind==='sessionStorage'&&
    /^(?:apex-list-workspace:|list-visit-|apex139RecordNavigation|apex141ListState:)/.test(key)?visit:'')+key;
  const scope=kind=>({
    getItem:key=>window[kind].getItem(keyFor(kind,key)),
    setItem:(key,value)=>window[kind].setItem(keyFor(kind,key),value),
    removeItem:key=>window[kind].removeItem(keyFor(kind,key))
  });
  function purgePrivateState() {
    for (const kind of ['localStorage', 'sessionStorage']) {
      try {
        const storage = window[kind];
        for (const key of Object.keys(storage)) {
          if (/^apex(?:153:|[-_:])/i.test(key)) storage.removeItem(key);
        }
      } catch (_) { /* Server logout still invalidates credentials. */ }
    }
  }
  document.addEventListener('submit', event => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    try {
      if (['/logout', '/life/logout'].includes(new URL(form.action, location.href).pathname)) { form.target='_top'; purgePrivateState(); }
    } catch (_) {}
  }, true);
  window.ApexWorkspaceStorage=Object.freeze({local:scope('localStorage'),session:scope('sessionStorage'),purge:purgePrivateState});
})();
