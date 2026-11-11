/* Browser state belongs to one workspace and authenticated shared identity. */
(() => {
  const body=document.body;
  const prefix=`apex153:${body.dataset.workspace || 'healthcare'}:${body.dataset.workspaceUserId || 'anonymous'}:`;
  const scope=kind=>({
    getItem:key=>window[kind].getItem(prefix+key),
    setItem:(key,value)=>window[kind].setItem(prefix+key,value),
    removeItem:key=>window[kind].removeItem(prefix+key)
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
      if (['/logout', '/life/logout'].includes(new URL(form.action, location.href).pathname)) purgePrivateState();
    } catch (_) {}
  }, true);
  window.ApexWorkspaceStorage=Object.freeze({local:scope('localStorage'),session:scope('sessionStorage'),purge:purgePrivateState});
})();
