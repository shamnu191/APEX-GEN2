/* The browser sends the reviewed picks; only the server calculates the sheet. */
(() => {
  'use strict';
  const urls = document.currentScript.dataset;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  const node = (tag, text, cls='') => {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    el.className = cls;
    return el;
  };
  function action(label, run) {
    const b = node('button', label, 'btn btn-secondary ev-action');
    b.type='button';b.dataset.enterManaged='true';
    b.addEventListener('click', async () => {
      if (b.disabled) return;
      b.disabled=true;
      try { await run(); } finally { b.disabled=false; }
    });
    return b;
  }
  function warning(host, message, retry) {
    const alert=node('div',message || 'Verification unavailable. Try again.', 'ev-error');
    alert.setAttribute('role','alert');
    if (retry) alert.append(action('Retry',retry));
    host.append(alert);
  }
  async function post(url, body, signal) {
    const headers={'X-CSRFToken':csrf,'Accept':'application/json','X-Requested-With':'XMLHttpRequest'};
    if (typeof body==='string') headers['Content-Type']='application/json';
    const response=await fetch(url,{method:'POST',body,headers,signal,credentials:'same-origin',cache:'no-store'});
    const result=await response.json().catch(()=>({}));
    if(!response.ok||!result.sheets?.length) throw Error(result.error||result.message||'Unable to verify this transfer. Check the selected stock and your access.');
    return result.sheets;
  }
  const sessions=new WeakMap();
  const reviews=new Map();
  function begin(host, confirm, body, savedId) {
    if (!host) return;
    sessions.get(host)?.abort();
    const controller=new AbortController();
    sessions.set(host,controller);
    const {signal}=controller;
    const current=()=>!signal.aborted && host.isConnected;
    const saved=!!savedId;
    let key='';
    if(!saved){
      delete confirm.dataset.verificationKey;
      const isForm=body instanceof FormData;
      const values=isForm?[...body]:Object.entries(body);
      const signature=JSON.stringify(values.filter(([k])=>!['verification_key','remarks','csrf_token'].includes(k)));
      key=reviews.get(signature)||(crypto.randomUUID?.()||Array.from(crypto.getRandomValues(new Uint8Array(20)),v=>v.toString(16).padStart(2,'0')).join(''));
      reviews.set(signature,key);
      if(isForm)body.set('verification_key',key);
      else body=JSON.stringify({...body,verification_key:key});
      confirm.disabled=true;
      confirm.dataset.verificationKey=key;
    }
    const start=()=>begin(host,confirm,saved?null:(typeof body==='string'?JSON.parse(body):body),savedId);
    host.classList.add('ev-panel');
    host.hidden=false;
    const header=node('div',null,'ev-row');
    header.append(node('strong','Transfer Out Verification'));
    const loading=node('small','Preparing verification…');
    host.replaceChildren(header,loading);
    const url=saved?urls.saved.replace(/\/1$/, '/'+savedId):urls.review;
    post(url,body,signal).then(async sheets=>{
      if(!current())return;
      loading.remove();
      const ready=sheets.map(()=>false);
      const gate=()=>{if(confirm&&current())confirm.disabled=!ready.every(Boolean)};
      const tasks=[];
      for(const [i,sheet] of sheets.entries()){
        const part=node('div',null,'ev-files'), row=node('div',null,'ev-row');
        const download=node('a','Download Verification PDF','btn btn-secondary ev-action');
        download.href=sheet.pdf; download.download='';
        row.append(node('strong',sheet.reference),download);
        const fileBox=node('div',null,'ev-row');
        row.append(fileBox);
        part.append(row);
        if(sheets.length>1)part.append(node('small',sheet.sources+' · '+sheet.count+' location rows'));
        host.append(part);
        if(!sheet.id) {ready[i]=true;continue}
        const api=ApexRecordDocuments.forRecord('transfer_verification',sheet.id);
        let loadingFile=false;
        const pause=()=>{ready[i]=false;gate()};
        let initial=sheet.documents;
        async function refresh(){
          if(!current()||loadingFile)return;
          loadingFile=true;
          pause();
          try{
            const model=initial||await api.list(signal);
            initial=null;
            if(!current())return;
            fileBox.replaceChildren();
            const slot=model.slots.find(s=>s.field==='signed');
            ready[i]=model.complete;
            if(!slot){
              if(!model.complete)warning(fileBox,'A verified signed copy is required. Ask an authorized uploader.');
              return;
            }
            const file=slot.file;
            if(file){
              if(file.status==='active')fileBox.append(node('span','✓ Verified','ev-ok'));
              ApexEvidence.actions(fileBox,api,file,slot.label,sheet.reference,refresh,pause);
            }else{
              if(slot.required && slot.removed)fileBox.append(node('span','Replacement required','ev-required'));
              if(slot.upload){
                ApexEvidence.uploadControl(fileBox,slot,'signed',async selected=>{
                  if(loadingFile||!current()||!await api.confirmSigned(selected,sheet.reference,signal)||!current())return;
                  loadingFile=true;
                  pause();
                  fileBox.replaceChildren();
                  let error;
                  try{await ApexEvidence.upload(fileBox,api,slot,selected,crypto.randomUUID())}
                  catch(e){error=e}
                  finally{loadingFile=false}
                  await refresh();
                  if(error&&current()&&!fileBox.querySelector('.ev-ok'))warning(fileBox,error.message,refresh);
                });
              }else if(!saved||slot.required||model.canUpload){
                fileBox.append(node('small',!slot.configured||!model.active?'Signed upload unavailable. Check Document Storage Settings.':'Signed upload requires Edit access.'));
              }
              if(!saved)fileBox.append(node('span',slot.required?'Required *':'Optional',slot.required?'ev-required':''));
            }
          }catch(e){
            if(current()){fileBox.replaceChildren();warning(fileBox,e.message,refresh)}
          }finally{loadingFile=false;gate()}
        }
        tasks.push(refresh);
      }
      if(tasks.length)header.append(action('Refresh settings',async()=>{for(const refresh of tasks)await refresh()}));
      // Bound concurrent metadata reads when a booking has several physical owners.
      let next=0;
      const worker=async()=>{while(next<tasks.length&&current())await tasks[next++]()};
      await Promise.all([worker(),worker()]);
    }).catch(e=>{if(current()){loading.remove();warning(host,e.message,start)}});
  }
  window.ApexTransferVerification={
    review:(host,button,data)=>begin(host,button,data),
    saved:(host,id)=>begin(host,null,null,String(id))
  };
})();
