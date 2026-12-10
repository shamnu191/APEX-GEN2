/* Initial navigation has a fresh Window and no application controllers yet.
 * Reuse only a live-authorized cached display, then initialize the ordinary full
 * page once. No SPA router, service worker, second cache or offline operation. */
(()=>{'use strict';
 const state=document.getElementById('apexCacheOpeningStatus'),preview=document.getElementById('apexCachePreview');
 const retry=document.getElementById('apexCacheOpeningRetry');
 const target=new URL(location.href);
 retry.onclick=()=>{target.searchParams.set('_apex_live','1');location.replace(target.href);};
 const controller=new AbortController();
 addEventListener('pagehide',()=>controller.abort(),{once:true});
 function show(html,info){
   if(typeof html!=='string' || controller.signal.aborted)return;
   const doc=new DOMParser().parseFromString(html,'text/html');
   const main=doc.getElementById('apexMainContent');if(!main)return;
   main.querySelectorAll('script,iframe,object,embed,meta,link').forEach(node=>node.remove());
   main.querySelectorAll('*').forEach(node=>{
     for(const attr of [...node.attributes])if(attr.name.startsWith('on'))node.removeAttribute(attr.name);
     if(node.matches('input,button,select,textarea'))node.disabled=true;
   });
   main.removeAttribute('data-aurora-render-stage');main.removeAttribute('aria-busy');
   preview.replaceChildren(main);preview.inert=true;
   state.textContent='Previously viewed records · synchronizing current data'+(info?.refreshed_at?' · '+new Date(info.refreshed_at).toLocaleTimeString():'');
 }
 async function open(){
   try{
     const response=await window.ApexBrowserCache.fetch(target.href,{credentials:'same-origin',cache:'no-store',
       headers:{Accept:'text/html','X-Requested-With':'XMLHttpRequest'},signal:controller.signal,onCached:show},true);
     if(!response.ok || !(response.headers.get('Content-Type')||'').includes('text/html'))throw Error('The current view could not be verified.');
     const html=await response.text();
     if(controller.signal.aborted)return;
     const checked=new DOMParser().parseFromString(html,'text/html');
     if(!checked.getElementById('apexMainContent') || checked.body.dataset.workspace!==document.body.dataset.workspace)throw Error('The current view did not match your workspace.');
     // This is the original server-approved page (with current CSRF hydrated),
     // before any application globals have been installed in this new Window.
     await window.ApexBrowserCache.releaseForNavigation();
     document.open();document.write(html);document.close();
   }catch(error){
     preview.replaceChildren();
     if(controller.signal.aborted)return;
     state.textContent='This view needs a current online response. Use Open online to retry.';
     retry.hidden=false;
   }
 }
 void open();
})();
