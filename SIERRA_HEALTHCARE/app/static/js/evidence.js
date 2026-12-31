(() => {
 'use strict';
 const by=id=>document.getElementById(id);
 const labels={issue_damage:'Damage Attachment',photo:'Product Photo',label:'Product Label',sfda:'Product SFDA',receipt:'Receipt attachment',damage:'Damage Attachment'};
 const policies=JSON.parse(by('proof-policy')?.textContent||'{}');
 const csrf=document.querySelector('meta[name="csrf-token"]')?.content;
 const active=new WeakMap();
 const views=new Map();
 function el(tag,text,cls){
   const n=document.createElement(tag); if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;
 }
 const icons={Preview:'M2 12Q12 -4 22 12Q12 28 2 12ZM15 12a3 3 0 1 1-6 0a3 3 0 1 1 6 0',
   Download:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',Delete:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7'};
 function button(title,action,icon=false){
    const b=el('button',title,'btn btn-secondary ev-action');b.type='button';b.dataset.enterManaged='true';
    if(icon){
      b.title=title;b.setAttribute('aria-label',title);b.classList.add('ev-icon');
      if(title==='Delete')b.classList.add('ev-danger');
      b.innerHTML='<svg width="16" height="16" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7" viewBox="0 0 24 24"><path d="'+icons[title]+'"/></svg>';
    }
    b.onclick=async e=>{e.preventDefault();e.stopPropagation();if(b.disabled||!b.isConnected)return;b.disabled=true;try{await action()}catch(e){if(b.isConnected)fail(b.parentNode,e.message,action)}finally{b.disabled=false}};
    return b;
 }
 function fail(box,note,retry){
    box.querySelector('.ev-error')?.remove();
    const message=el('div',note||'Could not verify the file.','ev-error');message.setAttribute('role','alert');
    if(retry)message.append(button('Retry',retry));box.append(message);
 }
 function uploadControl(box,config,field,save){
    const input=el('input');input.type='file';input.hidden=true;input.dataset.evFile=field;
    const formats=config.formats.filter(x=>field!=='photo'||x!=='pdf');
    input.accept=formats.map(x=>'.'+x).join(',');
    const choose=button(field==='signed'?'Upload Signed Copy':'Add Attachment',()=>input.click());choose.dataset.evAdd=field;
    box.append(input,choose,el('small',formats.join(', ').toUpperCase()+' · '+config.limit+' MB max'));
    window.ApexFileDrop?.(choose,input);
    input.onchange=()=>{
      const file=input.files[0];input.value='';if(!file)return;
      if(!formats.includes(file.name.split('.').pop().toLowerCase())||file.size<1||file.size>config.limit*1048576){
        fail(box,'Check the permitted file format and size.',()=>input.click());return;
      }
      save(file);
    };
 }
 async function upload(box,api,slot,file,uuid){
    const progress=el('progress'),cancel=el('button','Cancel upload','btn btn-ghost');
    cancel.type='button';progress.max=1;progress.value=0;
    box.append(el('span',file.name,'ev-name'),progress,cancel);
    await api.send(slot,file,uuid,progress,cancel);
 }
 function actions(box,api,file,label,ref,refresh,beforeRemove){
    box.append(el('span',file.name,'ev-name'));
    const control=(name,action,icon=false)=>{
      const b=button(name,action,icon);
      b.dataset.fileId=file.id;
      b.dataset.documentAction=name.toLowerCase().replace(/[^a-z]+/g,'-');
      if(box.id)b.id=box.id+'-'+file.id+'-'+b.dataset.documentAction;
      return b;
    };
    const allowed=file.remove && file.removal_token && !file.busy;
    const remove=async()=>{
      if(!allowed||!await api.confirmRemoval(file,ref,label)||!box.isConnected)return;
      beforeRemove?.();
      let failure;
      try{await api.remove(file)}catch(err){failure=err}
      await refresh();
      if(failure && box.isConnected)fail(box,failure.message,refresh);
    };
    if(file.status!=='active'){
      box.append(el('span',file.message||'Awaiting verification','ev-error'),control('Refresh',refresh));
      if(file.admin&&!file.busy&&file.status.startsWith('delet'))box.append(control('Verify & Restore',async()=>{
        try{await api.recovery(file,ref,'restore');await refresh();}catch(e){fail(box,e.message,refresh);}
      }));
      if(allowed)box.append(control('Retry removal',remove));
      if(file.admin&&!file.busy)box.append(control('Recovery',()=>api.manage('',undefined,undefined,refresh)));
      return;
    }
    if(file.preview)box.append(control('Preview',()=>api.open(file),true));
    if(file.download)box.append(control('Download',()=>api.download(file),true));
    if(allowed)box.append(control('Delete',remove,true));
 }
 function saved(host,code,id,only='',summary){
    if(!id)return;
    const api=ApexRecordDocuments.forRecord(code,String(id)),key=code+':'+id;
    const state={};active.set(host,state);let seq=0;
    const valid=()=>active.get(host)===state;
    const refresh=info=>update(key,info);
    const pending=new Map();
    async function load(info){
      if(!valid())return;
      const n=++seq;
      try{
        const model=await (info||api.list());if(!valid()||n!==seq)return;
        host.replaceChildren();host.classList.add('ev-files');
        if(code==='products' && host.id==='itemProductDocuments'){
          const hint=by('modalProductImagePlaceholder');
          const photo=model.slots.find(s=>s.field==='photo')?.file;
          if(hint && !hint.hidden)hint.textContent=photo?.status==='active'?
            (photo.preview?'Use Preview to view the product photo.':'Product photo saved'):'No product photo';
        }
        for(const slot of model.slots||model.files){
          if(only&&only!==slot.field&&!(only==='damage'&&slot.field==='issue_damage'))continue;
          const box=el('div',null,'ev-row');host.append(box);
          const field=slot.field,label=labels[field];
          box.append(el('strong',label+(slot.required?' *':'')));
          if(slot.file){
            pending.delete(field);actions(box,api,slot.file,label,model.reference,refresh);
          }else{
            if(slot.required&&slot.removed)box.append(el('span','Replacement required','ev-required'));
            if(model.files)box.append(button('Review',()=>load()));
            else if(slot.upload){
              const save=async file=>{
                if(pending.has(field))return;pending.set(field,true);
                try{box.replaceChildren(el('strong',label));await upload(box,api,slot,file,crypto.randomUUID());}
                catch(e){pending.delete(field);await refresh();if(valid())fail(host,e.message,()=>load());return}
                pending.delete(field);await refresh();
              };
              uploadControl(box,slot,field,save);
            }else box.append(el('small',!slot.configured||!model.active?'Check Document Storage Settings.':'Upload permission required.'));
          }
        }
        if(model.canConfirm && code==='products'){
          const confirm=button('Confirm documents',async()=>{
            await api.confirm();
            if(valid()&&n===seq)confirm.replaceWith(el('span','Documents confirmed','ev-ok'));
          });
          confirm.disabled=!model.complete;
          host.append(confirm);
        }
      }catch(e){if(valid()&&n===seq)fail(host,e.message,()=>load())}
    }
    const list=(views.get(key)||[]).filter(v=>v.live());list.push({load,api,live:()=>valid()&&host.isConnected});views.set(key,list);
    load(summary);
 }
 function update(key,info){
    const list=(views.get(key)||[]).filter(v=>v.live());views.set(key,list);
    if(!list.length)return Promise.resolve();
    // One physical receipt may be displayed against several batches.
    const shared=info||list[0].api.list();
    return Promise.all(list.map(v=>v.load(shared)));
 }
 document.addEventListener('apex:document-change',e=>{const {code,id,info}=e.detail;if(['physical','products'].includes(code))update(code+':'+id,info)});
 function history(root){
    root.querySelectorAll('[data-proof-info]').forEach(host=>{
      const info=JSON.parse(host.dataset.proofInfo);if(info)saved(host,'physical',info.id,'',info);
    });
    root.querySelectorAll('[data-saved-proof]').forEach(host=>saved(host,'physical',host.dataset.savedProof,host.dataset.only));
 }
 function workflow(host,confirm,kind,pk,collect,valid,hasDamage,report){
    if(!host)return;
    const state={};active.set(host,state);host.hidden=false;
    let draftId='',snapshot='',fields=[],verified=false,busy=false,version=0,info=null;
    const own=()=>active.get(host)===state;
    function gate(){
      if(!own())return;
      verified=fields.every(field=>{
        const slot=info?.slots.find(s=>s.field===field);
        return !(info?slot?.required:policies[field]?.required) || slot?.file?.status==='active';
      });
      if(info && !info.complete)verified=false;
      confirm.disabled=busy||!verified||!valid();
      if(kind==='issue')by('ds-evidence-id').value=verified?draftId:'';
    }
    function render(){
      host.replaceChildren();
      for(const field of fields){
        const label=labels[field],slot=info?.slots.find(s=>s.field===field),file=slot?.file;
        if(info?!slot:!policies[field])continue;
        const box=el('div',null,'ev-row');host.append(box);
        box.append(el('strong',label+((slot?.required??policies[field]?.required)?' *':' · Optional')));
        if(file){
          if(file.status==='active')box.append(el('span','✓ Verified','ev-ok'));
          const api=ApexRecordDocuments.forRecord('physical',draftId);
          actions(box,api,file,label,info.reference,()=>execute(),()=>{verified=false;gate()});
        }else if(info?!slot?.upload:!policies[field]?.ready){
          if(slot?.required??policies[field]?.required)fail(box,'Upload unavailable. Check Document Storage Settings, destination and upload access.');
          else box.append(el('small','Upload unavailable. You can continue without this file.'));
        }else{
          if(slot?.required&&slot.removed)box.append(el('span','Replacement required','ev-required'));
          uploadControl(box,slot||policies[field],field,file=>execute(field,file,crypto.randomUUID()));
        }
      }
      if(!busy)host.append(button('Refresh attachment settings',async()=>{
        try{
          if(draftId)return execute();
          const response=await fetch('/documents/receipt-policy',{cache:'no-store',credentials:'same-origin'});
          if(!response.ok)throw Error('Unable to refresh attachment settings.');
          const latest=await response.json();
          if(!own())return;
          for(const k of Object.keys(policies))delete policies[k];
          Object.assign(policies,latest);
          render();
        }catch(e){fail(host,e.message)}
      }));
      gate();
    }
    function sync(){
      if(!own())return;
      const need=kind==='issue'?['issue_damage']:hasDamage()?['receipt','damage']:['receipt'];
      let changed=false;
      if(snapshot){try{changed=JSON.stringify(collect())!==snapshot}catch{changed=true}}
      if(changed||need.join()!==fields.join()){
        version++;snapshot='';draftId='';fields=need;verified=false;busy=false;info=null;render();
      }
      gate();
    }
    async function execute(field,file,uuid){
      if(!own()||busy)return;
      const n=++version;
      const current=()=>own()&&version===n;
      try{
        const payload=collect();
        if(!valid())throw Error('Review quantities and complete all required receipt details first.');
        snapshot=JSON.stringify(payload);busy=true;verified=false;gate();
        host.replaceChildren(el('strong',file?'Uploading and verifying…':'Checking saved attachment…'));
        if(!draftId){
          const url=kind==='issue'?'/inventory/damage-samples/evidence/'+pk:'/warehouse-receipts/evidence/'+kind+'/'+pk;
          const res=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest'},body:snapshot});
          const d=await res.json();if(!current())return;
          if(!res.ok||!d.id)throw Error(d.message||'Cannot prepare evidence for this record.');
          draftId=d.id;
        }
        const api=ApexRecordDocuments.forRecord('physical',draftId);
        let next=await api.list();if(!current())return;
        const slot=next.slots.find(s=>s.field===field);
        if(file&&!slot?.file){
          if(!slot?.upload)throw Error('Upload is unavailable. Check permissions and Document Storage Settings.');
          await upload(host,api,slot,file,uuid);if(!current())return;
          next=await api.list();if(!current())return;
        }
        info=next;
        busy=false;sync();if(current())render();
      }catch(e){
        if(!current())return;
        busy=false;verified=false;render();gate();fail(host,e.message,()=>execute(field,file,uuid));
        report?.(e.message);
      }
    }
    const signals=e=>{if(!own()){document.removeEventListener('apex:document-change',signals);return}
      if(e.detail.code==='physical'&&e.detail.id===draftId)execute()};
    document.addEventListener('apex:document-change',signals);
    sync();
    return {sync,submit(){sync();if(!own()||confirm.disabled)throw Error('Verify the required attachments first.');return {...collect(),evidence_id:draftId}}};
 }
 window.ApexEvidence={workflow,history,saved,upload,actions,uploadControl};
 history(document);
 const issue=by('dsEvidence');
 if(issue){
   const form=by('ds-confirmation');
   workflow(issue,by('ds-confirm'),'issue',issue.dataset.item,()=>{
     const data=Object.fromEntries(new FormData(form));delete data.evidence_id;delete data.csrf_token;
     data.changes=Object.keys(data).filter(k=>k.startsWith('change_')).map(k=>({position:k.slice(7),quantity:data[k]}));return data;
   },()=>true,()=>true);
 }
})();
