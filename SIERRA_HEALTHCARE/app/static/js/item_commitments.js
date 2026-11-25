(() => {
  'use strict';
  const host=document.getElementById('icPreview'),error=document.getElementById('icError');
  if(!host)return;
  let sequence=0,controller;
  document.querySelectorAll('.ic-card').forEach(card=>card.addEventListener('click',async()=>{
    const version=++sequence;controller?.abort();controller=new AbortController();error.hidden=true;
    host.setAttribute('aria-busy','true');
    try{
      const response=await fetch(card.dataset.previewUrl,{signal:controller.signal,credentials:'same-origin',headers:{'Accept':'text/html'}});
      if(!response.ok||response.headers.get('X-APEX-Workspace')!=='healthcare'||response.headers.get('X-APEX-Preview-Record')!=='item:'+card.dataset.itemId)throw new Error('This Item preview is unavailable. Refresh your authorized report.');
      const html=await response.text();if(sequence!==version)return;
      const template=document.createElement('template');template.innerHTML=html;
      if(template.content.querySelector('[data-item-preview]')?.dataset.itemPreview!==card.dataset.itemId)throw new Error('The preview identity could not be verified.');
      host.replaceChildren(template.content);
      document.querySelectorAll('.ic-card').forEach(c=>c.setAttribute('aria-pressed',String(c===card)));
    }catch(e){if(e.name!=='AbortError'&&sequence===version){error.textContent=e.message;error.hidden=false;}}
    finally{if(sequence===version)host.removeAttribute('aria-busy');}
  }));
})();
