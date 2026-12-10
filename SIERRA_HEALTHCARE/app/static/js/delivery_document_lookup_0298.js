/* Bounded, read-only document checks. Callers own explicit Check/Connect actions. */
(() => {
  'use strict';
  const timeoutMessage='The document check took too long. Please try again. Your selected documents and prepared stock are preserved.';
  async function request(url,options={}){
    const {signal,timeoutMs=8000,...settings}=options,controller=new AbortController();
    let timedOut=false;
    const cancel=()=>controller.abort();
    if(signal?.aborted)cancel();else signal?.addEventListener('abort',cancel,{once:true});
    const timer=setTimeout(()=>{timedOut=true;controller.abort();},timeoutMs);
    try{
      const response=await fetch(url,{credentials:'same-origin',cache:'no-store',erpSkipLoading:true,...settings,
        signal:controller.signal,headers:{Accept:'application/json',...(settings.headers||{})}});
      const data=!response.redirected&&(response.headers.get('content-type')||'').includes('application/json')?await response.json():null;
      if(!response.ok||!data||data.ok===false)throw Error(data?.error||data?.message||'The document information could not be loaded. Please try again.');
      return data;
    }catch(exc){if(timedOut)throw Error(timeoutMessage);throw exc;}
    finally{clearTimeout(timer);signal?.removeEventListener('abort',cancel);}
  }
  window.ApexDocumentLookup=Object.freeze({request,timeoutMessage});
})();
