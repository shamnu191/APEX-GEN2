/* Each authenticated page receives the current profile setting in its HTML.
   Keep loaded documents in the same host synchronized without activating them. */
(() => {
  const html=document.documentElement, body=document.body;
  if(!body.dataset.workspaceUserId)return;
  const scope=body.dataset.workspace+':'+body.dataset.workspaceUserId;
  const key='apex153:'+scope+':appearance_theme';
  const button=document.getElementById('apexQuickAppearance');
  const isTheme=t=>['light','dark'].includes(t);
  let host=window;
  try{if(parent.location.origin===location.origin)host=parent}catch{}
  function paint(theme){
    if(!isTheme(theme))return;
    html.dataset.theme=theme;
    if(button){
      button.setAttribute('aria-pressed',String(theme==='dark'));
      button.title=theme==='dark'?'Switch to light mode':'Switch to dark mode'
    }
    for(const input of document.querySelectorAll('.profile-preferences-form [name=appearance_theme]')){
      input.checked=input.value===theme.toUpperCase()
    }
  }
  window.ApexAppearance=Object.freeze({scope,paint});
  function sync(theme,persist){
    paint(theme);
    if(persist)try{window.ApexWorkspaceStorage.local.setItem('appearance_theme',theme)}catch{}
    host.document.documentElement.dataset.theme=theme;
    for(const entry of host.document.querySelectorAll('body>iframe')){
      try{
        const peer=entry.contentWindow?.ApexAppearance;
        if(peer?.scope===scope&&peer!==window.ApexAppearance)peer.paint(theme)
      }catch{}
    }
  }
  if(host.__apexThemeUpdate?.scope===scope)paint(host.__apexThemeUpdate.theme);
  else if(isTheme(html.dataset.theme))sync(html.dataset.theme,true);
  window.addEventListener('storage',e=>{if(e.key===key&&isTheme(e.newValue))sync(e.newValue,false)});
  window.addEventListener('pageshow',e=>{
    if(e.persisted)try{paint(window.ApexWorkspaceStorage.local.getItem('appearance_theme'))}catch{}
  });
  button?.addEventListener('click',async e=>{
    e.stopPropagation();
    if(host.__apexThemeUpdate)return;
    const old=html.dataset.theme,theme=old==='dark'?'light':'dark';
    host.__apexThemeUpdate={scope,theme};button.disabled=true;sync(theme,false);
    try{
      const response=await fetch(button.dataset.save,{method:'POST',cache:'no-store',erpSkipLoading:true,
        headers:{'Content-Type':'application/json','Accept':'application/json',
          'X-CSRFToken':document.querySelector('meta[name=csrf-token]').content},
        body:JSON.stringify({theme:theme.toUpperCase()})});
      if(!response.ok||(await response.json()).theme!==theme.toUpperCase())throw Error();
      sync(theme,true)
    }catch{
      sync(old,false);
      const hint=document.createElement('span');
      hint.role='alert';hint.textContent='Could not save appearance. Try again.';
      button.closest('header').after(hint);setTimeout(()=>hint.remove(),5000)
    }finally{delete host.__apexThemeUpdate;button.disabled=false}
  })
})();
