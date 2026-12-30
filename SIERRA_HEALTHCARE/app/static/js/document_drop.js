/* A document drop is a selection gesture on the existing control. The owning
   component still validates, confirms and uploads with its own record scope. */
(() => {
  'use strict';
  if (window.ApexFileDrop) return;
  const hasFiles = event => Array.from(event.dataTransfer?.types || []).includes('Files');
  // Prevent accidental navigation without intercepting native Excel imports.
  for (const name of ['dragover','drop']) document.addEventListener(name, event => {
    if (hasFiles(event) && !event.target.closest?.('input[type=file]')) event.preventDefault();
  }, true);

  function attach(control, input, onDrop) {
    if (!control || control.dataset.dropReady) return;
    control.dataset.dropReady='1';
    let busy=false, error;
    const clear=()=>{ error?.remove(); error=null; };
    const blocked=()=>busy || !control.isConnected || control.matches(':disabled,[aria-disabled=true]') ||
      control.closest('[inert],[hidden],[aria-disabled=true]') ||
      (input && (!input.isConnected || input.matches(':disabled,[readonly],[aria-disabled=true]')));
    const leave=()=>control.classList.remove('apx-file-over');
    for(const node of new Set([control,input].filter(Boolean))){
      for(const name of ['dragenter','dragover']) node.addEventListener(name,event=>{
        if(!hasFiles(event))return;
        event.stopPropagation();event.preventDefault();
        const accept=!blocked();
        event.dataTransfer.dropEffect=accept?'copy':'none';
        control.classList.toggle('apx-file-over',accept);
      });
      node.addEventListener('dragleave',leave);
      node.addEventListener('drop',async event=>{
        if(!hasFiles(event))return;
        event.preventDefault();event.stopPropagation();leave();
        if(blocked())return;
        clear();
        const files=event.dataTransfer.files;
        try{
          if(!files.length || (!input?.multiple && files.length!==1))throw Error('Choose one file for this document.');
          if(input?.files.length&&!input.multiple)throw Error('A file is already selected. Use the file picker to change it.');
          if(onDrop){
            busy=true;
            try{await onDrop(files[0]);}finally{busy=false;}
          }else{
            input.files=files;
            input.dispatchEvent(new Event('change',{bubbles:true}));
          }
        }catch(err){
          if(!control.isConnected)return;
          error=document.createElement('small');
          error.className='apx-drop-error';
          error.setAttribute('role','alert');
          error.textContent=err.message||'Choose a file using the file picker.';
          control.after(error);
        }
      });
    }
    input?.addEventListener('change',clear);
  }
  window.ApexFileDrop=attach;
  const install=()=>{
    document.querySelectorAll('input[data-product-file]').forEach(n=>attach(n,n));
    const files=document.getElementById('poEmailAttachmentInput');
    if(files)attach(document.getElementById('poEmailAddAttachments'),files);
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install);else install();
})();
