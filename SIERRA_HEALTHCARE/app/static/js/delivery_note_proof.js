/* One immutable record scope per pane. Only the selected note reads local metadata. */
(() => {
  'use strict';
  let active;
  const sending=new Map();
  const element=(tag,text,cls)=>{
    const node=document.createElement(tag);
    if(text)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  };
  function clear(){active?.abort();active=null;}
  function mount(host, note){
    clear();
    const id=String(note.id);
    if(!host || host.dataset.proofNote!==id)return;
    active=new AbortController();
    const {signal}=active, live=()=>!signal.aborted && host.isConnected && host.dataset.proofNote===id;
    let selecting=false;
    const api=window.ApexRecordDocuments?.forRecord('delivery_notes',id);
    let version=0;
    let initial=note.proof_metadata;
    delete note.proof_metadata;
    const controls=element('div'),status=element('div'),bar=element('div');
    controls.style.cssText='display:flex;align-items:center;flex-wrap:wrap;gap:6px';
    status.id='dnProofStatus-'+id;status.role='status';status.style.cssText='overflow-wrap:anywhere;margin-top:5px';
    host.append(element('h3','Delivery Note Proof'), controls,status,bar);
    function tell(text,error=false){status.textContent=text;status.className=error?'dn-error':'dn-help';}
    function button(action,label,handler,danger=false){
      const b=element('button',label,'btn btn-small '+(danger?'btn-danger':'btn-secondary'));
      b.id='dnProof'+action+'-'+id;b.type='button';b.dataset.enterManaged='true';
      b.onclick=async()=>{
        if(!live()||b.disabled)return;
        b.disabled=true;
        try{await handler();}
        catch(e){if(live())tell(e.message,true);}
        finally{if(live()&&b.isConnected)b.disabled=false;}
      };
      controls.append(b);
      return b;
    }
    // Keep capture and normal selection independent. The OS alone opens the
    // camera. A cancelled/unsupported capture never alters the file picker.
    function addCamera(slot,seq){
      if(!slot.configured||!slot.upload||note.delivery_status!=='DELIVERED' ||
         !(navigator.maxTouchPoints>0 || matchMedia('(pointer:coarse)').matches) ||
         !slot.formats.some(ext=>['jpg','jpeg','png'].includes(ext)))return;
      const camera=element('input');
      camera.type='file';camera.hidden=true;camera.id='dnProofCamera-'+id;
      camera.accept='image/*';camera.setAttribute('capture','environment');
      controls.append(camera);
      const capture=button('Take','Take Photo',()=>{
        if(selecting||sending.has(id)||!current())return;
        selecting=true;
        try{
          // A fresh focus event also unlocks older pickers without a cancel event.
          window.addEventListener('focus',release,{once:true,signal});
          camera.click();
        }catch{
          release();
          tell('Camera unavailable. Use Upload Proof to choose a photo.',true);
        }
      });
      const current=()=>live()&&seq===version&&camera.isConnected;
      function release(){
        selecting=false;
        window.removeEventListener('focus',release);
      }
      const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
      svg.setAttribute('viewBox','0 0 24 24');
      svg.setAttribute('width','18');svg.setAttribute('height','18');
      svg.setAttribute('fill','none');svg.setAttribute('stroke','currentColor');
      svg.setAttribute('stroke-width','1.8');svg.setAttribute('aria-hidden','true');
      svg.innerHTML='<path d="M3 6.5h4l2-3h6l2 3h4a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-12a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="4"/>';
      capture.prepend(svg);capture.style.gap='6px';
      capture.title='Take a photo for '+note.note_ref;
      camera.oncancel=release;
      camera.onerror=()=>{
        release();
        if(current())tell('Camera unavailable. Use Upload Proof to choose a photo.',true);
      };
      camera.onchange=()=>{
        release();
        const file=camera.files[0];camera.value='';
        if(!current()||!file||sending.has(id))return;
        if(!/^image\/(jpeg|png)$/i.test(file.type)){
          tell('Choose an allowed image using Upload Proof.',true);
          return;
        }
        void upload(slot,file);
      };
    }
    async function upload(slot,file){
      if(!live()||!file||sending.has(id))return;
      const ext=file.name.split('.').pop().toLowerCase();
      if(!slot.formats.includes(ext)||!file.size||file.size>slot.limit*1024*1024){
        tell('Choose '+slot.formats.join(', ')+' up to '+slot.limit+' MB.',true);
        return;
      }
      const progress=element('progress'),cancel=element('button','Cancel upload','btn btn-secondary btn-small');
      progress.max=1;progress.value=0;progress.setAttribute('aria-label','Uploading proof');
      progress.id='dnProofProgress-'+id;cancel.id='dnProofCancel-'+id;cancel.type='button';
      controls.inert=true;bar.replaceChildren(progress,cancel);tell(file.name+' · Uploading and verifying…');
      const request=Promise.resolve().then(()=>api.send(slot,file,crypto.randomUUID(),progress,cancel));
      sending.set(id,request);
      let error='';
      try{await request;}catch(e){error=e.message;}
      finally{
        sending.delete(id);controls.inert=false;bar.replaceChildren();
        if(live())await read(error,error?file:null);
      }
    }
    async function read(error='',retry=null){
      const seq=++version;
      try{
        if(!api)throw Error('Reopen Delivery Notes to load document controls.');
        if(sending.has(id)){initial=null;await sending.get(id).catch(()=>{});}
        if(!live())return;
        const info=initial || await api.list(signal);
        initial=null;
        if(!live()||seq!==version)return;
        const slot=info.slots.find(s=>s.field==='proof'),file=slot?.file;
        host.hidden=!file && (note.delivery_status!=='DELIVERED'||!slot);
        controls.replaceChildren();
        if(host.hidden)return;
        if(!file){
          if(!slot.upload||note.delivery_status!=='DELIVERED'){
            tell(!slot.configured?'Storage destination not configured.':!info.active?'OneDrive is unavailable.':'No proof attached.');
            return;
          }
          const input=element('input');
          input.type='file';input.hidden=true;input.id='dnProofPicker-'+id;
          input.accept=slot.formats.map(x=>'.'+x).join(',');
          input.onchange=()=>{const f=input.files[0];input.value='';if(f&&seq===version&&input.isConnected)void upload(slot,f);};
          const b=button('Add','Upload Proof',()=>input.click());
          b.title='Upload proof for '+note.note_ref;
          controls.append(input);window.ApexFileDrop?.(b,input);
          addCamera(slot,seq);
          if(retry)button('Retry','Retry',()=>upload(slot,retry));
          tell(error?(retry?.name||note.note_ref)+' · '+error:'',!!error);
          return;
        }
        tell(file.name+' · '+(file.status==='active'?'Verified':file.message||file.status.replaceAll('_',' ')));
        if(file.preview)button('Preview','Preview',()=>api.open(file,signal));
        if(file.download)button('Download','Download',()=>api.download(file,signal));
        if(file.remove)button('Delete',file.status.startsWith('delet')?'Retry removal':'Remove',async()=>{
          if(!await api.confirmRemoval(file,note.note_ref,'Delivery Note Proof',signal)||!live())return;
          try{await api.remove(file);}finally{if(live())await read();}
        },true);
        if(file.admin&&!file.busy){
          for(const op of file.status.startsWith('upload')?['recover','missing']:file.status.startsWith('delet')?['restore']:['missing']){
            button(op,op==='restore'?'Verify & Restore':op==='recover'?'Recover upload':'Verify missing',async()=>{
              try{await api.recovery(file,note.note_ref,op,signal);}finally{if(live())await read();}
            });
          }
        }
        if(!file.preview&&!file.download)button('Reload','Refresh',()=>read());
      }catch(e){
        if(!live()||seq!==version)return;
        host.hidden=false;controls.replaceChildren();tell(e.message,true);
        button('Reload','Refresh',()=>read());
      }
    }
    void read();
  }
  window.ApexDeliveryNoteProof={clear,mount};
})();
