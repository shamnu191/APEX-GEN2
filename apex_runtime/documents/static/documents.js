(() => {
  'use strict';
  const root = document.currentScript.dataset.apexStorage.replace(/\/settings$/, '');
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  const page = document.getElementById('storage-settings');
  const el = (tag,cls,text) => {
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!=null)n.textContent=text;
    return n;
  };
  const row = (...items) => {const r=el('div','ds-row'); r.append(...items); return r;};
  const tag = (label,warn) => el('span','ds-tag'+(warn?' ds-warn':''),label);
  const btn = (label,run,cls='') => {
    const b=el('button','ds-btn '+cls,label);
    b.type='button'; b.dataset.enterManaged='true';
    b.addEventListener('click',async ev=>{
      ev.preventDefault();ev.stopPropagation();
      if(b.disabled)return;
      b.disabled=true;
      try{await run(b);}catch(e){report(b.closest('dialog, .ds-panel, .ds')?.querySelector('[role=status]'),e);}
      finally{b.disabled=false;}
    });
    return b;
  };
  const status = () => {const n=el('div');n.setAttribute('role','status');return n;};
  function report(n,v){
    if(!n)return;
    n.className=v instanceof Error?'ds-error':'ds-good';
    n.textContent=v instanceof Error?v.message:v;
  }
  function check(label,checked,change){
    const n=el('label','ds-check'),c=el('input');c.type='checkbox';c.checked=checked;
    c.onchange=()=>change(c.checked);n.append(c,label);return n;
  }
  function field(name,value,update,options){
    const n=el('label','',name),v=el(options?'select':'input');
    if(options)for(const [k,label] of Object.entries(options))v.add(new Option(label,k));
    else if(typeof value==='number'){v.type='number';v.min='0';v.step='1';}
    v.value=value;v.oninput=()=>update(v.type==='number'?v.valueAsNumber:v.value);
    n.append(v);return n;
  }
  function popup(title){
    const d=el('dialog','ds'),heading=el('h2','ds-grow',title),message=status(),area=el('div');
    d.setAttribute('aria-label',title);
    const close=btn('Close',()=>d.close());
    d.addEventListener('cancel',e=>{if(close.disabled)e.preventDefault();});
    d.addEventListener('close',()=>d.remove(),{once:true});
    d.append(row(heading,close),message,area);
    document.body.append(d);d.showModal();
    return {d,heading,area,message,close};
  }
  function ask(title,text,action,danger=false,signal){
    if(signal?.aborted)return Promise.resolve(false);
    return new Promise(resolve=>{
      const {d,area}=popup(title);
      const dismiss=()=>d.close();
      signal?.addEventListener('abort',dismiss,{once:true});
      d.onclose=()=>{signal?.removeEventListener('abort',dismiss);resolve(false);};
      area.append(el('p','',text),row(btn('Go back',()=>d.close()),btn(action,()=>{
        if(!d.open||signal?.aborted)return;
        resolve(true);d.close();
      },danger?'ds-danger':'ds-primary')));
    });
  }
  async function api(path,body,binary=false,signal){
    const res=await fetch(root+path,{method:body?'POST':'GET',credentials:'same-origin',cache:'no-store',
      signal,redirect:'error',headers:{'X-CSRFToken':csrf,'X-Requested-With':'XMLHttpRequest',...(body?{'Content-Type':'application/json'}:{})},
      body:body?JSON.stringify(body):undefined});
    if(binary && res.ok && /^(image\/(jpeg|png)|application\/pdf)\b/.test(res.headers.get('Content-Type')||''))return res.blob();
    const data=await res.json().catch(()=>null);
    if(!data || !res.ok || data.error || binary)throw new Error(data?.error||'Document request failed. Check your session and try again.');
    return data;
  }
  async function choose(group,slot,apply){
    const {d,message,area}=popup(slot?'Choose a destination':'Choose a base folder');
    async function show(folder,create){
      area.replaceChildren();report(message,'Reading OneDrive…');
      try{
        const x=await api('/settings/folders',{group:group.code,within:slot?group.base:null,folder,create,confirmed:!!create});
        if(!d.open)return;
        report(message,'');
        const list=el('div','ds-folders');
        for(const f of x.folders)list.append(btn(f.name+'   ›',()=>show(f.id)));
        if(!x.folders.length)list.append(el('p','','No child folders here.'));
        let name=slot?slot.label:group.title;
        const createBtn=btn('Create folder',async()=>{
          if(!name.trim())throw new Error('Enter a folder name.');
          if(await ask('Create in OneDrive?',x.path+'/'+name,'Create folder'))await show(x.id,name);
        });
        area.append(el('strong','',x.path),list,row(field('New folder ',name,v=>name=v),createBtn));
        const actions=row();
        if(x.parent)actions.append(btn('Up one level',()=>show(x.parent)));
        if(x.selectable)actions.append(btn('Select this folder',async()=>{
          if(await apply(x)!==false)d.close();
        },'ds-primary'));
        area.append(actions);
      }catch(e){report(message,e);area.append(btn('Reopen folder',()=>show(folder)));}
    }
    await show(null);
  }
  async function settings(){
    let data;
    const byId=id=>document.getElementById('ds-'+id);
    const connection=byId('connection'),result=byId('result'),test=byId('test'),approve=byId('approve');
    const outside=byId('outside'),confirmOutside=byId('confirm-outside');
    let confirmation=null;
    function resetConfirmation(){
      confirmation=null;
      confirmOutside.checked=false;
      confirmOutside.disabled=test.disabled || !approve.checked || !outside.value.trim() || !data?.connection.verification;
    }
    function changedTest(){
      resetConfirmation();
      report(result,'');
    }
    outside.addEventListener('input',changedTest);
    approve.addEventListener('change',changedTest);
    confirmOutside.addEventListener('change',()=>{
      confirmation=confirmOutside.checked && !confirmOutside.disabled
        ? {verified:true,folder_id:outside.value.trim(),context:data.connection.verification.context} : null;
    });
    function showConnection(c){
      connection.replaceChildren(row(el('strong','ds-grow',c.root),tag(c.message,!c.verified),
        tag(c.active?'Transfers enabled':'Transfers disabled',!c.active)));
      if(c.expires)connection.append(el('small','','Certificate expiry '+c.expires.split('-').reverse().join('-')));
      approve.checked=!!c.approved;
    }
    function render(group,open=false){
      const block=el('details','ds-panel');block.id='ds-group-'+group.code;block.open=open;
      const summary=el('summary'),body=el('div'),message=status();
      const refresh=()=>{
        const items=group.fields.flatMap(f=>f.items);
        const assigned=items.filter(t=>t.folder).length;
        summary.replaceChildren(el('span','ds-grow',group.title),tag(assigned+' of '+items.length+' mapped',assigned<items.length));
        body.replaceChildren();
        const base=btn(group.path||'Choose base folder',()=>choose(group,null,async x=>{
          if(group.base && group.base!==x.id && assigned){
            if(!await ask('Change the base folder?','Choose new destinations for this group before saving. Existing files will stay where they are.','Change base'))return false;
            for(const t of items){t.folder=null;t.path=null;}
          }
          group.base=x.id;group.path=x.path;refresh();
        }),'ds-choose ds-grow');
        body.append(row(el('strong','','Base folder'),base),
          el('p','',group.code==='shelf'?'Damage Proof accepts multiple photos and files. Destruction Form uses a separate file at clearance.':group.code==='delivery_notes'?'One optional proof per fully delivered note.':group.code==='tasks'?'Each task accepts multiple optional files. Stored names start with the task reference.':'Each option accepts one file per record. Requirements apply to new records from the time you enable them.'));
        for(const f of group.fields){
          const head=row(el('h3','ds-grow',f.label));
          body.append(head);
          if(f.generic)head.append(btn('+ Add document type',()=>{
            f.items.push({label:'',custom:true,order:10+(f.items.at(-1)?.order||0),enabled:true,
              policy:structuredClone(data.defaults),folder:null});refresh();
            body.querySelectorAll('input[data-new-type]').forEach(n=>n.focus());
          }));
          for(const t of f.items){
            const panel=el('section','ds-box'),p=t.policy;
            const name=t.custom?field('Type ',t.label,v=>t.label=v):el('strong','',t.label);
            name.classList.add('ds-grow');
            if(!t.id)name.querySelector('input').dataset.newType='1';
            const heading=row(name,tag(t.folder?'Configured':'Not configured',!t.folder),
              check('Enabled',t.enabled,v=>{t.enabled=v;if(!v)p.required=false;refresh()}),
              check('Required',t.enabled&&p.required,v=>p.required=t.enabled&&v));
            heading.querySelectorAll('input[type=checkbox]')[1].disabled=!t.enabled || ['tasks','delivery_notes'].includes(group.code);
            panel.append(el('small','','Applies to '+(t.governs||group.action)));
            if(!t.id)heading.append(btn('Discard',()=>{f.items.splice(f.items.indexOf(t),1);refresh();}));
            const destination=btn(t.path||'Choose destination',()=>choose(group,t,x=>{
              t.folder=x.id;t.path=x.path;refresh();
            }),'ds-grow ds-choose');
            destination.disabled=!group.base;
            const target=row(destination);
            if(t.folder)target.append(btn('Clear mapping',()=>{t.folder=null;t.path=null;refresh();}));
            const policy=el('details'),grid=el('div','ds-grid'),exts=row();
            grid.append(field('Display order',t.order,v=>t.order=v),field('Limit (MB)',p.limit,v=>p.limit=v),
              group.code==='delivery_notes'?el('small','','Stored filename · Note reference-Proof'):group.code==='tasks'?el('small','','Stored filename · Task reference - original filename'):field('Stored filename',p.naming,v=>p.naming=v,{reference_type:'Reference + type',reference:'Reference',
                reference_type_date:'Reference + type + date',original:'Original filename'}));
            for(const [ext,mime] of Object.entries(data.formats)){
              const c=check(ext.toUpperCase(),p.formats.includes(ext),v=>{
                p.formats=p.formats.filter(k=>k!==ext);if(v)p.formats.push(ext);
              });c.title=mime;exts.append(c);
            }
            for(const k of ['view','upload','preview','download'])grid.append(field(k[0].toUpperCase()+k.slice(1),
              p.access[k],v=>p.access[k]=v,{...(k==='upload'?{}:{view:'View access'}),edit:'Edit access',admin:'Administrators',off:'Off'}));
            policy.append(el('summary','','File rules and permissions'),grid,exts,
              el('small','','Record permissions still apply. Uploaders must have edit access.'));
            panel.append(heading,target,policy);body.append(panel);
          }
        }
        const save=btn('Save '+group.title,async()=>{
          report(message,'Validating…');
          const payload={group:group.code,base:group.base,version:group.version,
            items:group.fields.flatMap(f=>f.items.map(({id,label,version,order,policy,enabled,folder})=>
              ({id,label,version,order,policy,enabled,folder,field:f.key})))};
          body.inert=true;
          try{
            const updated=await api('/settings/save',payload);
            const fresh=render(updated.groups.find(x=>x.code===group.code),true);
            block.replaceWith(fresh);report(fresh.querySelector('[role=status]'),'Settings saved.');
          }catch(e){report(message,e);message.scrollIntoView({block:'nearest'});}
          finally{body.inert=false;}
        },'ds-primary');
        const reset=btn('Reload group',async()=>{
          if(!await ask('Reload settings?','Discard any unsaved changes in this group and read its current settings.','Reload'))return;
          const fresh=await api('/settings/data');
          block.replaceWith(render(fresh.groups.find(g=>g.code===group.code),true));
        });
        body.append(row(save,reset));
      };
      block.append(summary,message,body);refresh();return block;
    }
    test.onclick=async()=>{
      const folder=outside.value.trim();
      if(approve.checked && (!folder || !confirmOutside.checked || confirmation?.folder_id!==folder)){
        report(result,new Error('Enter the outside folder ID and confirm that you independently verified it in this drive.'));
        (folder?confirmOutside:outside).focus();
        return;
      }
      const payload={approve:approve.checked,outside_folder:folder,outside_confirmation:approve.checked?confirmation:null};
      test.disabled=approve.disabled=outside.disabled=confirmOutside.disabled=true;
      report(result,'Checking app-only access to Apex, the workspace folders and the boundary…');
      try{
        const c=await api('/settings/test',payload);showConnection(c);
        const boundary=c.boundary||{};
        const parent=boundary.parent_listing==='denied'?'Parent listing denied.':'No items outside Apex visible in the parent listing.';
        const extra=c.approved && boundary.outside_status===404 && boundary.outside_confirmed
          ? ' Microsoft returned 404 itemNotFound for the independently verified outside folder. Production approval saved.'
          : boundary.outside_denied?' Direct outside-folder access denied.':' Verify the outside folder before production approval.';
        report(result,'Apex and both workspace folders verified. '+parent+extra);
      }catch(e){report(result,e);showConnection({root:data.connection.root,message:'Test unsuccessful'});}
      finally{test.disabled=outside.disabled=false;approve.disabled=!data.connection.verification;resetConfirmation();}
    };
    try{
      data=await api('/settings/data');showConnection(data.connection);
      const summary=byId('recovery-summary'),recent=byId('recovery-recent');
      function drawRecovery(data){
        const r=data.counts;
        summary.replaceChildren(...[['Restored',r.restored],['Already removed',r.already_removed],
          ['Deferred',r.deferred],['Review required',r.review_required]].map(([name,n],i)=>tag(name+' · '+n,i>1&&n>0)));
        recent.replaceChildren();
        for(const item of data.recent){
          const line=el('p','',item.reference+' · '+item.label+' · '+item.outcome.replaceAll('_',' '));
          line.id='ds-recovery-event-'+item.id;
          if(item.detail)line.append(el('small','', ' — '+item.detail));
          recent.append(line);
        }
        if(!data.recent.length)recent.append(el('p','','No completed checks in this workspace.'));
      }
      drawRecovery(data.recovery);
      byId('recovery-refresh').onclick=async e=>{
        const b=e.currentTarget;b.disabled=true;
        try{drawRecovery(await api('/settings/recovery'));}catch(err){report(recent,err);}
        finally{b.disabled=false;}
      };
      const verification=data.connection.verification;
      byId('drive').textContent=verification?'Configured drive ending in '+verification.driveSuffix:'';
      approve.disabled=!verification;
      byId('groups').replaceChildren(...data.groups.map(g=>render(g)));test.disabled=false;
      resetConfirmation();
    }catch(e){report(result,e);}
  }
  function send(path,file,operation,progress,cancel){
    return new Promise((resolve,reject)=>{
      const xhr=new XMLHttpRequest();
      xhr.open('POST',root+path);xhr.responseType='json';xhr.timeout=155000;
      xhr.setRequestHeader('X-CSRFToken',csrf);xhr.setRequestHeader('X-Requested-With','XMLHttpRequest');
      xhr.setRequestHeader('X-Document-Name',encodeURIComponent(file.name));
      xhr.setRequestHeader('X-Document-Request',operation);
      const ext=file.name.split('.').pop().toLowerCase();
      xhr.setRequestHeader('Content-Type',file.type||({jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',pdf:'application/pdf'})[ext]||'application/octet-stream');
      xhr.upload.onprogress=e=>{if(e.lengthComputable)progress.value=e.loaded/e.total;};
      xhr.upload.onload=()=>{progress.removeAttribute('value');cancel.textContent='Stop transfer';};
      xhr.onload=()=>xhr.status===200 && xhr.response?.id?resolve():reject(new Error(xhr.response?.error||'Upload was not confirmed. Refresh Attachments.'));
      xhr.onerror=xhr.ontimeout=()=>reject(new Error('Upload outcome unknown. Refresh before retrying.'));
      xhr.onabort=()=>reject(new Error('Stop requested. The file may already have arrived. Refresh to check the slot.'));
      cancel.onclick=()=>xhr.abort();xhr.send(file);
    });
  }
  async function viewFile(path,file,op,signal){
    const blob=await api(path+'/'+op,null,true,signal);
    if(signal?.aborted)return;
    const url=URL.createObjectURL(blob);
    if(op==='download'){
      const link=el('a');link.href=url;link.download=file.name;document.body.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);return;
    }
    const {area,d,message}=popup(file.name);d.classList.add('ds-large');
    if(signal && file.download){
      area.append(btn('Download',async()=>{
        try{await viewFile(path,file,'download',signal);}catch(e){if(!signal.aborted)report(message,e);}
      }));
    }
    const viewer=el(blob.type==='application/pdf'?'iframe':'img');
    viewer.title=file.name;viewer.referrerPolicy='no-referrer';
    viewer.src=url;area.append(viewer);
    const dismiss=()=>d.close();
    signal?.addEventListener('abort',dismiss,{once:true});
    d.addEventListener('close',()=>{URL.revokeObjectURL(url);signal?.removeEventListener('abort',dismiss);},{once:true});
  }
  // The selected record and the existing dialog share the same endpoints.
  // A panel may cancel metadata reads, never an upload awaiting confirmation.
  window.ApexRecordDocuments=Object.freeze({
    forRecord(code,id){
      if(!/^[a-z][a-z0-9_.-]*$/.test(code)||!/^\d+$/.test(id))throw new Error('Invalid document record.');
      const path='/records/'+code+'/'+id;
      let approved=null;
      return {
        list:signal=>api(path,null,false,signal),
        confirm:()=>api(path+'/confirm',{}),
        confirmSigned:(file,reference,signal)=>ask('Upload signed copy?',
          'Confirm that '+file.name+' is signed and matches '+reference+', including the items, quantities and source locations.',
          'Upload Signed Copy',false,signal),
        send:(slot,file,operation,progress,cancel)=>send(path+'/upload/'+slot.id,file,operation,progress,cancel),
        open:(file,signal)=>viewFile(path+'/files/'+file.id,file,file.preview?'preview':'download',signal),
        download:(file,signal)=>viewFile(path+'/files/'+file.id,file,'download',signal),
        manage:(scope,signal,drop,changed)=>attachments(code,id,scope,signal,drop,changed),
        async confirmRemoval(file,reference,label,signal){
          approved=null;
          if(!file.remove||!file.removal_token||file.busy)return false;
          const yes=await ask('Delete '+label+'?',
          (code==='invoices'?'Invoice ':code==='tasks'?'Task ':'Record ')+reference+' · '+label+' · '+file.name+
          (code==='tasks'?'\nRemove this file from OneDrive? The task and its other attachments will stay unchanged.':code==='invoices'?'\nRemove this file from its original OneDrive folder? The invoice status and other documents will stay unchanged.':'\nRemove this file from OneDrive? The business record and stock will stay unchanged.'),
          'Delete '+label,true,signal);
          if(!yes||signal?.aborted)return false;
          approved={id:file.id,token:file.removal_token,signal};
          return true;
        },
        async recovery(file,reference,op,signal){
          if(!file.admin||file.busy||!['restore','recover','missing'].includes(op))throw Error('Refresh to check recovery access.');
          const title=op==='restore'?'Verify & Restore':op==='recover'?'Recover upload':'Verify missing';
          const reason=op==='restore'?'Check the original file without deleting it.':op==='recover'?'Verify the pending file and finish attaching it if it matches.':
            'Only continue after investigating a missing file or lost deletion response. This verifies absence before releasing this file.';
          if(await ask(title+'?',reference+' · '+file.name+'. '+reason,title,false,signal)&&!signal?.aborted){
            return api(path+'/files/'+file.id+'/'+op,{confirmation:file.admin});
          }
        },
        remove:file=>{
          const decision=approved;approved=null;
          if(!decision||decision.signal?.aborted||decision.id!==file.id||decision.token!==file.removal_token||
             !file.remove||!file.removal_token||file.busy)throw Error('Refresh the record to check removal access.');
          return api(path+'/files/'+file.id+'/remove',{confirmation:file.removal_token});
        }
      };
    }
  });
  let current;
  async function attachments(code,id,scope='',signal,drop,changed){
    if(current?.open || !/^\d+$/.test(id))return;
    const path='/records/'+encodeURIComponent(code)+'/'+id;
    const {d,heading,message,area,close}=popup('Attachments');current=d;
    const onlyReceipt=code==='invoices' && ['pod','gr'].includes(scope);
    const otherFiles=code==='invoices' && scope==='other';
    const dismiss=()=>d.close();
    signal?.addEventListener('abort',dismiss,{once:true});
    d.addEventListener('close',()=>signal?.removeEventListener('abort',dismiss),{once:true});
    const choices=new Map();
    let revision=0;
    async function reload(note,notify=false){
      const own=++revision;
      report(message,'Loading attachments…');area.replaceChildren();
      try{
        const info=await api(path);
        if(own!==revision || signal?.aborted)return;
        if(notify&&changed)await changed(info);
        if((notify||onlyReceipt) && ['invoices','physical','products'].includes(code))document.dispatchEvent(new CustomEvent('apex:document-change',{detail:{code,id,info}}));
        heading.textContent='Attachments · '+info.reference;
        const refresh=btn('Refresh',()=>reload(null,true));
        area.append(row(tag(info.active?'OneDrive enabled':'Transfers disabled',!info.active),el('span','ds-grow'),refresh));
        report(message,note||'');
        const groups=new Map();
        for(const s of info.slots){
          const receipt=s.field==='documents' && ['pod','gr'].includes(s.choice);
          if((onlyReceipt && (!receipt || scope!==s.choice)) || (otherFiles && receipt))continue;
          if(!groups.has(s.field))groups.set(s.field,[]);
          groups.get(s.field).push(s);
        }
        if(!groups.size)area.append(el('p','','No attachment types are available to this account.'));
        for (const [fieldKey,slots] of groups){
          const box=el('div','ds-box'),picker=onlyReceipt?null:el('select'),selected=el('div');
          const name=slots[0].group;
          if(picker){
            picker.setAttribute('aria-label',name);picker.className='ds-grow';
            for(const s of slots)picker.add(new Option(s.label+(s.file?' · Attached':s.required?' · Required':''),s.id));
            if(slots.some(x=>x.id===choices.get(fieldKey)))picker.value=choices.get(fieldKey);
          }
          const title=el('strong','ds-grow',onlyReceipt?scope.toUpperCase():name);
          box.append(onlyReceipt?row(title):row(title,picker),selected);area.append(box);
          const draw=()=>{
            const s=picker?slots.find(x=>x.id===picker.value):slots[0],file=s.file;
            choices.set(fieldKey,s.id);
            selected.replaceChildren(row(tag(s.required?'Required':'Optional',s.required&&!file),el('small','','One file')));
            if(file){
              const src=path+'/files/'+file.id;
              const showStored=code!=='invoices'||s.field!=='documents'||!['pod','gr'].includes(s.choice);
              selected.append(el('strong','',file.name),el('p','',(showStored?file.stored+' · ':'')+Math.ceil(file.size/1024)+' KB'),
                tag(file.status.replaceAll('_',' '),file.status!=='active'));
              if(file.message)selected.append(el('p','',file.message));
              const actions=row();selected.append(actions);
              for(const k of ['preview','download'])if(file[k])actions.append(btn(k==='preview'?'Preview':'Download',()=>viewFile(src,file,k)));
              if(file.busy)return;
              const operation=(op,title,explanation)=>{
                const confirmation=op==='remove'?file.removal_token:file.admin;
                if(!confirmation)return;
                const control=btn(title,async()=>{
                  if(!await ask(title+'?',info.reference+' · '+file.type+' · '+file.name+'. '+explanation,title,op==='remove'))return;
                  if(!d.open||signal?.aborted||!control.isConnected||own!==revision)return;
                  area.inert=true;close.disabled=true;
                  report(message,'Checking the original OneDrive location…');
                  try{const res=await api(src+'/'+op,{confirmation});await reload(res.detail?new Error(res.detail):res.outcome==='restored'?'File verified and restored.':
                    res.outcome==='already_removed'?'Earlier removal confirmed.':'Document status updated.',true);}
                  catch(e){await reload(e,true);}
                  finally{close.disabled=false;area.inert=false;}
                },op==='remove'?'ds-danger':'');
                control.id='doc-'+code+'-'+id+'-'+file.id+'-'+op;
                actions.append(control);
              };
              if(file.admin && file.status.startsWith('upload'))operation('recover','Recover upload','Verify the pending file and finish attaching it if it matches.');
              if(file.admin&&file.status.startsWith('delet'))operation('restore','Verify & Restore','Check the original file without deleting it.');
              if(file.remove)operation('remove',file.status.startsWith('delet')?'Retry removal':'Remove',
                'Delete this specific file from its original OneDrive folder and release the slot after confirmation. APEX retains the audit history.');
              if(!file.admin||file.status.startsWith('delet'))return;
              const extra=el('details'),exception=row();
              extra.append(el('summary','','Exception recovery'),exception);
              selected.append(extra);
              operation('missing','Verify missing','Only proceed after investigating a missing file or lost deletion response. If absence is verified, release this slot without deleting another file.');
              exception.append(actions.lastChild);return;
            }
            if(s.required&&s.removed)selected.append(tag('Replacement required',true));
            if(!s.configured)selected.append(el('p','','Storage destination not configured'));
            else if(!s.upload)selected.append(el('p','',info.active?'Upload is unavailable for this record or account.':'Transfers are disabled in this workspace.'));
            if(!s.upload)return;
            const input=el('input','ds-file');input.type='file';input.accept=s.formats.map(x=>'.'+x).join(',');
            input.setAttribute('aria-label','Choose '+s.label);
            let operation;
            const upload=btn('Upload',async()=>{
              const file=input.files[0];
              if(!file || !file.size || file.size>s.limit*1048576 || !s.formats.includes(file.name.split('.').pop().toLowerCase()))
                throw new Error('Choose one permitted document within the size limit.');
              const progress=el('progress'),cancel=el('button','ds-btn','Cancel upload');cancel.type='button';
              progress.max=1;progress.value=0;progress.setAttribute('aria-label','Sending document');
              const transfer=row(progress,cancel);
              area.inert=true;close.disabled=true;
              d.append(transfer);
              try{
                report(message,'Sending document and verifying the stored file…');
                await send(path+'/upload/'+s.id,file,operation,progress,cancel);
                await reload('Document attached.',true);
              }catch(e){
                if(code==='invoices' && s.field==='documents' && ['pod','gr'].includes(s.choice)){
                  await reload(e,true);
                }else{report(message,e);upload.textContent='Retry upload';}
              }finally{transfer.remove();area.inert=false;close.disabled=false;}
            },'ds-primary');
            upload.disabled=true;
            input.onchange=()=>{operation=crypto.randomUUID();upload.disabled=input.files.length!==1;upload.textContent='Upload';};
            selected.append(el('p','',s.formats.join(', ').toUpperCase()+' · up to '+s.limit+' MB'),input,row(upload));
            window.ApexFileDrop?.(input,input);
            if(drop && !signal?.aborted && onlyReceipt && s.choice===scope && String(s.id)===drop.slot){
              const transfer=new DataTransfer();transfer.items.add(drop.file);drop=null;
              input.files=transfer.files;input.dispatchEvent(new Event('change',{bubbles:true}));
            }
          };
          if(picker)picker.onchange=draw;
          draw();
        }
        if(info.canConfirm && !onlyReceipt){
          const confirm=btn(info.action,async()=>{await api(path+'/confirm',{});report(message,'Required documents confirmed.');},'ds-primary');
          confirm.disabled=!info.complete;area.append(confirm);
        }
      }catch(e){
        if(own!==revision||signal?.aborted)return;
        if(notify && ['invoices','physical','products'].includes(code))document.dispatchEvent(new CustomEvent('apex:document-change',{detail:{code,id}}));
        report(message,note instanceof Error?note:e);
        area.append(btn('Refresh',()=>reload(null,true)));
      }
    }
    await reload();
  }
  document.addEventListener('click',e=>{
    const b=e.target.closest('[data-doc-group][data-doc-id]');
    if(!b)return;
    e.preventDefault();e.stopPropagation();
    if(!b.disabled)void attachments(b.dataset.docGroup,b.dataset.docId,b.dataset.docScope);
  },true);
  if(page)void settings();
})();
