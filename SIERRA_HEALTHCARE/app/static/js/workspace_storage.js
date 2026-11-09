/* Browser state belongs to one workspace and authenticated shared identity. */
(() => {
  const body=document.body;
  const prefix=`apex153:${body.dataset.workspace || 'healthcare'}:${body.dataset.workspaceUserId || 'anonymous'}:`;
  const scope=kind=>({
    getItem:key=>window[kind].getItem(prefix+key),
    setItem:(key,value)=>window[kind].setItem(prefix+key,value),
    removeItem:key=>window[kind].removeItem(prefix+key)
  });
  window.ApexWorkspaceStorage=Object.freeze({local:scope('localStorage'),session:scope('sessionStorage')});
})();
