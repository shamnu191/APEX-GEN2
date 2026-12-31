/* Task files belong to a single desk, user, workspace and permanent saved task.
   An unsaved task only holds File objects. Changing the selection never
   retargets an upload or makes the new reader display its predecessor's files. */
(() => {
  'use strict';
  const paperclip='<svg class="i" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5 12 20.4a6 6 0 0 1-8.5-8.5l9.4-9.2a4 4 0 0 1 5.6 5.7l-9.4 9.2a2 2 0 0 1-2.8-2.8l8.4-8.3"/></svg>';
  const types={jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',pdf:'application/pdf'};
  const extension=file=>file.name.split('.').pop().toLowerCase();
  const requestId=()=>crypto.randomUUID?.() || '10000000-1000-4000-8000-100000000000'.replace(/[018]/g,n=>
    (Number(n)^crypto.getRandomValues(new Uint8Array(1))[0]&15>>Number(n)/4).toString(16));
  const el=(tag,cls,text)=>{
    const node=document.createElement(tag);
    node.className=cls;
    if(text!=null)node.textContent=text;
    return node;
  };
  function validate(file,slot){
    if(!file.size)return 'Choose a non-empty file.';
    if(!file.name.includes('.')||!slot.formats.includes(extension(file)))return 'Allowed formats: '+slot.formats.join(', ').toUpperCase()+'.';
    if(file.size>slot.limit*1048576)return 'Maximum file size is '+slot.limit+' MB.';
    if(file.type&&file.type!==types[extension(file)])return 'File type and extension do not match.';
    return '';
  }

  window.ApexTaskFiles=({storage,workspace,viewer})=>{
    const base=storage.replace(/\/settings$/,'');
    const documents=id=>window.ApexRecordDocuments.forRecord('tasks',id);
    const queues=new Map();
    let draft=null,opened=null;

    async function policy(signal){
      const response=await fetch(base+'/tasks/policy',{signal,cache:'no-store',credentials:'same-origin',
        redirect:'error',headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'}});
      const result=await response.json().catch(()=>null);
      if(!response.ok||!result?.slots)throw Error(result?.error||'Attachment settings unavailable.');
      return result;
    }

    function send(id,slot,entry,progress){
      return new Promise((resolve,reject)=>{
        const xhr=new XMLHttpRequest(),file=entry.file;
        xhr.open('POST',base+'/records/tasks/'+id+'/upload/'+slot.id);
        xhr.responseType='json';
        xhr.timeout=155000;
        xhr.setRequestHeader('X-CSRFToken',document.querySelector('meta[name="csrf-token"]')?.content||'');
        xhr.setRequestHeader('X-Requested-With','XMLHttpRequest');
        xhr.setRequestHeader('X-Task-Viewer',viewer);
        xhr.setRequestHeader('X-Task-Workspace',workspace);
        xhr.setRequestHeader('X-Document-Name',encodeURIComponent(file.name));
        xhr.setRequestHeader('X-Document-Request',entry.key);
        xhr.setRequestHeader('Content-Type',file.type||types[extension(file)]||'application/octet-stream');
        xhr.upload.onprogress=e=>{if(e.lengthComputable&&e.total)progress('Uploading',Math.floor(e.loaded*100/e.total))};
        xhr.upload.onload=()=>progress('Saving to OneDrive');
        xhr.onload=()=>{
          const saved=xhr.response;
          if(xhr.status===200&&saved?.id&&saved.file?.status==='active'&&String(saved.file.id)===String(saved.id)){
            resolve(saved.file);
          }else reject(Error(saved?.error||(xhr.status===413?'The file exceeds the size limit.':'Could not confirm this upload.')));
        };
        xhr.onerror=xhr.ontimeout=xhr.onabort=()=>reject(Error('No confirmation received. Retry to check this file.'));
        xhr.send(file);
      });
    }

    // One upload across the whole desk, including transfers for a task that
    // the operator has since left. Keep capacity free for metadata and previews.
    let transmitting=false;
    async function pump(){
      if(transmitting)return;
      transmitting=true;
      try{
        for(;;){
          let next;
          for(const panel of queues.values()){
            const entry=panel.entries.find(e=>e.state==='Ready to upload');
            if(entry){next={panel,entry};break}
          }
          if(!next)break;
          await next.panel.upload(next.entry);
        }
      }finally{transmitting=false}
    }

    class Panel {
      constructor(id){
        this.id=id;
        this.entries=[];
        this.saved=[];
        this.order=new Map();
        this.commits=new Map();
        this.version=0;
        this.info=null;
        this.error='';
      }
      mount(section){
        this.host=section;
        if(!this.scope)this.scope=new AbortController();
        section.className='taskFiles';
        section.innerHTML='<div class="sectionLine"><h3>Attachments <small>(optional)</small></h3>'+
          '<button type="button" class="mini" data-task-add>'+paperclip+'Add files</button></div>'+
          '<input type="file" hidden multiple aria-label="Add files">'+
          '<div class="taskFileRows"></div><div class="taskFileNote" role="status"></div>';
        const input=section.querySelector('input'),button=section.querySelector('[data-task-add]');
        button.id=section.id+'Add';input.id=section.id+'Picker';
        button.onclick=()=>{if(!button.disabled)input.click()};
        input.addEventListener('cancel',event=>{
          event.stopPropagation();
          if(button.isConnected)button.focus({preventScroll:true});
        });
        input.onchange=()=>{if(input.files.length)this.choose([...input.files]);input.value=''};
        section.ondragenter=section.ondragover=e=>{
          if(!Array.from(e.dataTransfer?.types||[]).includes('Files'))return;
          e.preventDefault();e.stopPropagation();
          e.dataTransfer.dropEffect=button.disabled?'none':'copy';
          section.classList.toggle('fileOver',!button.disabled);
        };
        section.ondragleave=e=>{if(!section.contains(e.relatedTarget))section.classList.remove('fileOver')};
        section.ondrop=e=>{
          e.preventDefault();e.stopPropagation();section.classList.remove('fileOver');
          if(!button.disabled&&e.dataTransfer?.files.length)this.choose([...e.dataTransfer.files]);
        };
        this.draw();
      }
      close(){
        this.version++;
        this.scope?.abort();
        this.scope=null;
        this.host=null;
        this.info=null;
        this.commits.clear();
        this.saved=[];
        this.order.clear();
        this.task=null;
        this.collect();
      }
      collect(){
        if(this.id&&!this.host&&!this.entries.length)queues.delete(this.id);
      }
      get slot(){return this.info?.slots?.[0]}
      get problem(){
        const s=this.slot;
        if(this.error)return this.error;
        if(!this.info)return 'Checking attachment settings…';
        if(!s)return this.info.message||'Attachments are unavailable for this account.';
        if(!s.enabled)return 'Task uploads are disabled.';
        if(!s.configured)return 'OneDrive destination for task attachments is not configured.';
        if(!this.info.active)return 'OneDrive transfers are unavailable in this workspace.';
        if(!s.upload)return 'You cannot add files to this task.';
        return '';
      }
      async refresh(){
        const ticket=++this.version,signal=this.scope.signal;
        this.error='';
        // Keep responses committed after this read began, even on task refresh.
        this.commits.clear();
        try{
          const info=await (this.id?documents(this.id).list(signal):policy(signal));
          if(ticket!==this.version)return;
          this.info=info;
          this.saved=(info.files||[]).filter(f=>!this.commits.has(f.id)).concat([...this.commits.values()]);
          // An interrupted response may already have committed. Reconcile only
          // the authenticated uploader's operation tokens, never filenames.
          const done=new Set(this.saved.filter(f=>f.status==='active').map(f=>f.request_id));
          this.entries=this.entries.filter(e=>!done.has(e.key));
        }catch(err){
          if(ticket!==this.version||signal.aborted)return;
          this.info=null;this.saved=[];
          this.error=err.message||'Unable to load attachments.';
        }
        this.draw();
        pump();
      }
      choose(files){
        if(this.problem||!this.host?.isConnected||this.host.closest('[inert]'))return;
        for(const file of files){
          const error=validate(file,this.slot);
          this.entries.push({key:requestId(),file,slot:this.slot,error,state:error?'Failed':'Ready to upload'});
        }
        this.draw();
        pump();
      }
      async upload(entry){
        Object.assign(entry,{sending:true,state:'Uploading',percent:null,error:''});
        this.draw();
        try{
          const file=await send(this.id,entry.slot,entry,(state,percent)=>{
            Object.assign(entry,{state,percent});
            this.progress(entry);
          });
          this.entries=this.entries.filter(e=>e!==entry);
          if(this.host){
            this.saved=this.saved.filter(f=>f.id!==file.id&&f.request_id!==entry.key);
            this.commits.set(file.id,file);
            this.saved.push(file);
          }
        }catch(err){
          Object.assign(entry,{state:'Failed',error:err.message||'Upload failed.'});
        }finally{
          entry.sending=false;
          this.draw();this.collect();
        }
      }
      progress(entry){
        const row=this.host?.querySelector('[data-task-file="'+entry.key+'"]');
        if(!row)return;
        const certain=Number.isFinite(entry.percent);
        const text=row.querySelector('.taskFileStatus'),bar=row.querySelector('progress');
        if(text)text.textContent=entry.state+(certain?' '+entry.percent+'%':'');
        if(bar){
          if(certain)bar.value=entry.percent;else bar.removeAttribute('value');
        }
      }

      async act(action,file){
        const api=documents(this.id),signal=this.scope.signal;
        if(action==='preview')return api.open(file,signal);
        if(action==='download')return api.download(file,signal);
        try{
          if(action==='remove'){
            const exact={...file,name:file.stored||file.name};
            if(!await api.confirmRemoval(exact,this.info.reference,'attachment',signal)||signal.aborted)return;
            await api.remove(file);
          }else await api.recovery(file,this.info.reference,action,signal);
        }finally{
          if(!signal.aborted)await this.refresh();
        }
      }
      button(action,label,run,extra=''){
        const button=el('button','link '+extra,label);
        button.type='button';button.dataset.action=action;
        button.onclick=async()=>{
          if(button.disabled||!button.isConnected)return;
          const signal=this.scope.signal;
          button.disabled=true;
          try{await run()}
          catch(err){
            if(!signal.aborted&&this.host)this.host.querySelector('.taskFileNote').textContent=err.message;
          }finally{button.disabled=false}
        };
        return button;
      }
      savedActions(node,file){
        const add=(k,label,cls='')=>node.append(this.button(k,label,()=>this.act(k,file),cls));
        if(file.preview)add('preview','Preview');
        if(file.download)add('download','Download');
        if(file.busy)return;
        if(file.admin&&file.status.startsWith('delet'))add('restore','Verify & Restore');
        if(file.remove)add('remove',file.status.startsWith('delet')?'Retry removal':'Remove','fileRemove');
        if(!file.admin||file.status.startsWith('delet'))return;
        if(file.status.startsWith('upload'))add('recover','Recover upload');
        const recovery=el('details','fileRecovery');
        recovery.append(el('summary','','Recovery'),this.button('missing','Verify missing',()=>this.act('missing',file)));
        node.append(recovery);
      }
      row(container,file,entry){
        const name=entry?entry.file.name:file.name;
        const row=el('div','taskFileRow'),detail=el('div','taskFileDetail'),actions=el('div','taskFileActions');
        const status=entry?entry.state:file.status==='active'?'Uploaded':file.status.startsWith('delet')?'Removal pending':
          file.busy?'Saving to OneDrive':'Failed';
        const fname=el('b','taskFileName',name);
        if(file?.stored)fname.title=file.stored;
        const state=el('span','taskFileStatus',status);
        state.setAttribute('role','status');
        row.dataset.taskFile=entry?entry.key:file.id;
        row.id=this.host.id+'-'+row.dataset.taskFile;
        row.dataset.state=status;
        row.setAttribute('role','group');row.setAttribute('aria-label',file?.stored||name);
        detail.append(fname,state);row.append(detail,actions);container.append(row);
        if(entry?.sending){
          const bar=el('progress','');bar.max=100;
          bar.setAttribute('aria-label','Uploading '+name);
          detail.append(bar);this.progress(entry);
        }
        const error=entry?.error||file?.message;
        if(error)detail.append(el('small','taskFileError',error));
        if(entry&&!entry.sending){
          if(this.id&&entry.state==='Failed'){
            actions.append(this.button('retry','Retry',async()=>{
              if(entry.checking)return;
              entry.checking=true;
              try{
                if(this.problem)await this.refresh();
                if(!this.entries.includes(entry)||!this.host)return;
                entry.error=this.problem||validate(entry.file,this.slot);
                if(!entry.error){
                  entry.slot=this.slot;
                  Object.assign(entry,{state:'Ready to upload',percent:null});
                }
                this.draw();pump();
              }finally{entry.checking=false}
            }));
          }
          if(!file&&(!this.id||entry.state==='Failed'))actions.append(this.button('discard',this.id?'Dismiss':'Remove',()=>{
            this.entries=this.entries.filter(e=>e!==entry);
            this.draw();
          },'fileRemove'));
        }
        if(file&&!entry?.sending)this.savedActions(actions,file);
      }
      draw(){
        const host=this.host;
        if(!host)return;
        const input=host.querySelector('input'),add=host.querySelector('[data-task-add]');
        const list=host.querySelector('.taskFileRows'),note=host.querySelector('.taskFileNote');
        const problem=this.problem;
        input.disabled=add.disabled=Boolean(problem);
        add.hidden=!!this.info&&!this.slot?.upload;
        input.accept=(this.slot?.formats||[]).map(x=>'.'+x).join(',');
        list.replaceChildren();
        const matched=new Map(this.entries.map(e=>[e.key,e]));
        // Keep the selected order through retries and metadata refreshes.
        const rows=new Map();
        for(const file of this.saved)rows.set(file.request_id||file.id,file);
        for(const key of [...rows.keys(),...matched.keys()]){
          if(!this.order.has(key))this.order.set(key,this.order.size);
        }
        for(const key of this.order.keys()){
          if(rows.has(key)||matched.has(key))this.row(list,rows.get(key),matched.get(key));
        }
        note.textContent=problem;
        if(this.error||this.slot?.enabled&&(!this.info.active||!this.slot.configured)){
          note.append(' ',this.button('reload','Retry',()=>this.refresh()));
        }
        if(!this.id&&problem&&(this.error||this.info))note.append(' You can create this task without files.');
      }
    }

    function close(){
      opened?.close();opened=null;
    }
    function discard(){
      draft?.close();draft=null;
    }
    return {
      close,discard,
      draft(section){
        discard();draft=new Panel(null);draft.mount(section);draft.refresh();
      },
      hasDraftFiles:()=>Boolean(draft?.entries.length),
      created(id,section){
        close();
        opened=draft;draft=null;
        opened.id=String(id);
        section.dataset.justCreated=opened.id;
        queues.set(opened.id,opened);
        opened.mount(section);
        pump();
      },
      open(section,task){
        const id=String(task.id);
        if(opened?.id!==id){
          close();
          opened=queues.get(id)||new Panel(id);
          queues.set(id,opened);
        }
        const fresh=opened.task!==task;
        opened.task=task;
        opened.mount(section);
        if(fresh)opened.refresh();
      }
    };
  };
})();

