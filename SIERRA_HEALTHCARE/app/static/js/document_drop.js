/* Drop is another selection gesture. Only the owning control performs an upload. */
(() => {
  'use strict';
  if (window.ApexFileDrop) return;
  const hasFiles = event => Array.from(event.dataTransfer?.types || []).includes('Files');
  // Prevent the browser from navigating to a dropped document. Do not consume
  // the event or intercept existing Excel import handlers.
  for (const name of ['dragover','drop']) document.addEventListener(name, event => {
    if (hasFiles(event) && !event.target.closest?.('input[type=file]')) event.preventDefault();
  }, true);

  function attach(control, input, onDrop) {
    if (!control || control.dataset.dropReady) return;
    control.dataset.dropReady='1';
    const zone=document.createElement('button');
    zone.type='button';zone.className='apx-file-drop';
    zone.textContent='Drag and drop a file here or browse';
    const label=control.title || input?.getAttribute('aria-label') || control.textContent || input?.id;
    if(label)zone.setAttribute('aria-label',zone.textContent+' · '+label);
    const error=document.createElement('small');error.role='alert';error.hidden=true;
    error.className='apx-drop-error';
    const blocked=()=>!control.isConnected||control.matches(':disabled,[aria-disabled=true]')||
      control.closest('[inert],[hidden]:not(input),[aria-disabled=true]')||input?.matches(':disabled,[readonly]')||
      zone.disabled;
    zone.onclick=event=>{event.preventDefault();if(!blocked())control.click();};
    const leave=()=>zone.classList.remove('is-over');
    for(const node of new Set([zone,control,input].filter(Boolean))){
      for(const name of ['dragenter','dragover']) node.addEventListener(name,event=>{
        if(!hasFiles(event))return;
        event.stopPropagation();event.preventDefault();
        event.dataTransfer.dropEffect=blocked()?'none':'copy';
        if(!blocked())zone.classList.add('is-over');
      });
      node.addEventListener('dragleave',leave);
      node.addEventListener('drop',async event=>{
        event.preventDefault();event.stopPropagation();leave();
        if(blocked())return;
        error.hidden=true;
        const files=event.dataTransfer?.files;
        try{
          if(!files?.length||(!input?.multiple && files.length!==1))throw Error('Drop one file for this document.');
          if(input?.files.length&&!input.multiple)throw Error('A file is already selected. Use Browse to change it.');
          if(onDrop){
            zone.disabled=true;
            try{await onDrop(files[0]);}finally{zone.disabled=false;}
          }else{
            input.files=files;
            input.dispatchEvent(new Event('change',{bubbles:true}));
          }
        }catch(err){error.textContent=err.message||'Choose the file with Browse.';error.hidden=false;}
      });
    }
    control.after(zone,error);
    input?.addEventListener('change',()=>{error.hidden=true;});
  }
  window.ApexFileDrop=attach;
  const install=()=>{
    document.querySelectorAll('input[data-product-file],#poEmailAttachmentInput').forEach(n=>attach(n,n));
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install);else install();
})();
