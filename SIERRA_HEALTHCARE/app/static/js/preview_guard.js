/* 0159: fail closed for selection anchors even if late preview assets fail.
 * This early guard owns only same-list preview controls, never full-detail links.
 */
(() => {
  'use strict';
  if(window.ApexPreviewGuard)return;
  const script=document.currentScript, moduleURL=script?.dataset.previewModule;
  const tickets=new WeakMap();let modulePromise=null;
  function error(root,text,retry){
    const panel=root.querySelector(':scope > .aw-detail');if(!panel)return;
    delete panel.dataset.previewRecord;panel.setAttribute('aria-busy','false');
    const box=document.createElement('div');box.className='apex-preview-error';box.setAttribute('role','alert');
    const p=document.createElement('p');p.textContent=text;box.append(p);
    if(retry){const button=document.createElement('button');button.type='button';button.className='btn btn-secondary';button.textContent='Retry';button.onclick=retry;box.append(button);}
    panel.replaceChildren(box);
  }
  function ensure(){
    if(window.ApexPreview?.load)return Promise.resolve();
    if(modulePromise)return modulePromise;
    modulePromise=new Promise((resolve,reject)=>{
      if(!moduleURL){reject(Error('Preview asset configuration is missing.'));return;}
      const url=new URL(moduleURL,location.href);
      if(url.origin!==location.origin){reject(Error('Preview asset origin is invalid.'));return;}
      const loader=document.createElement('script');loader.src=url.href;
      loader.onload=()=>{loader.remove();window.ApexPreview?.load?resolve():reject(Error('Preview code did not initialize.'));};
      loader.onerror=()=>{loader.remove();reject(Error('Preview code could not be loaded. Check the deployed build and connection, then Retry.'));};
      document.head.append(loader);
    }).finally(()=>{modulePromise=null;});return modulePromise;
  }
  function select(root,href){
    const ticket=(tickets.get(root)||0)+1;tickets.set(root,ticket);
    const run=()=>{if(root.isConnected && tickets.get(root)===ticket)return window.ApexPreview.load(root,href);};
    if(window.ApexPreview?.load){Promise.resolve().then(run).catch(e=>error(root,e.message,()=>select(root,href)));return;}
    const panel=root.querySelector(':scope > .aw-detail');if(panel){delete panel.dataset.previewRecord;panel.setAttribute('aria-busy','true');panel.replaceChildren(window.ApexModuleLoading?.localCard() || 'Loading selected record…');}
    ensure().then(run).catch(e=>{if(tickets.get(root)===ticket)error(root,e.message,()=>select(root,href));});
  }
  window.addEventListener('click',event=>{
    if(event.defaultPrevented || event.button!==0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)return;
    const link=event.target.closest?.('a[href]'),root=link?.closest('[data-record-preview]');
    if(!root || link.hasAttribute('download') || (link.target && link.target!=='_self'))return;
    const selection=link.matches('.aw-card-list > a.aw-record') && link.closest('.aw-index');
    const paging=link.closest('.aw-detail .aw-pager');
    if(!selection && !paging)return;
    if(selection && window.ApexFolio?.select?.(event))return;
    // Never fall through to browser navigation merely because a preview URL is
    // misconfigured. The actual transport validates same-origin/workspace/path.
    event.preventDefault();event.stopImmediatePropagation();
    if(selection)root.querySelectorAll('.aw-card-list > a.aw-record').forEach(card=>{card.classList.toggle('is-selected',card===link);if(card===link)card.setAttribute('aria-current','true');else card.removeAttribute('aria-current');});
    select(root,link.href);
  },true);
  window.ApexPreviewGuard=Object.freeze({version:'0159',select});
  window.ApexPreviewDiagnostics=()=>({release:document.querySelector('meta[name="apex-release"]')?.content || null,
    workspace:document.body?.dataset.workspace || null,
    previewLoaded:Boolean(window.ApexPreview?.load),guardLoaded:true,
    assetPaths:[...document.scripts].filter(s=>/preview_loading|preview_guard|aurora_records|empty_previews/.test(s.src)).map(s=>new URL(s.src,location.href).pathname)});
})();
