(() => {
 'use strict';
 const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
 const el=id=>document.getElementById(id);
 const toggle=(modal,on)=>{if(!modal)return;modal.classList.toggle('open',on);modal.setAttribute('aria-hidden',String(!on));document.body.classList.toggle('modal-open',on);};
 const error=(id,msg)=>{const node=el(id);if(node){node.textContent=msg||'';node.hidden=!msg;}};
 const json=async(url,options={})=>{const res=await fetch(url,{credentials:'same-origin',cache:'no-store',...options});const data=await res.json().catch(()=>({}));if(!res.ok||data.ok===false)throw Error(data.message||`Request failed (${res.status}).`);return data;};
 const send=(url,data)=>json(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},body:JSON.stringify(data)});
 const reload=()=>window.location.reload();
 const hModal=el('hospitalModal');
 if(hModal){
   const config=window.APEX_HOSPITAL_LIST_CONFIG||{};
   let currentId=null;
   const name=el('hospitalName'),active=el('hospitalActive'),save=el('hospitalSave');
   const close=()=>toggle(hModal,false);
   el('hospitalAdd')?.addEventListener('click',()=>{currentId=null;name.value='';active.value='true';el('hospitalModalTitle').textContent='Add Hospital';error('hospitalModalError','');toggle(hModal,true);name.focus();});
   document.querySelectorAll('.hospital-view').forEach(button=>button.addEventListener('click',async()=>{currentId=Number(button.dataset.id);error('hospitalModalError','');toggle(hModal,true);el('hospitalModalTitle').textContent='Hospital Details';try{const data=await json(button.dataset.url);name.value=data.hospital.name;active.value=String(data.hospital.is_active);}catch(e){error('hospitalModalError',e.message);}}));
   hModal.querySelectorAll('[data-hospital-close]').forEach(node=>node.addEventListener('click',close));
   save?.addEventListener('click',async()=>{if(!name.reportValidity())return;error('hospitalModalError','');save.disabled=true;try{await send(currentId?config.updatePrefix+currentId+'/update':config.createUrl,{name:name.value,is_active:active.value==='true'});close();reload();}catch(e){error('hospitalModalError',e.message);}finally{save.disabled=false;}});
   document.addEventListener('keydown',e=>{if(e.key==='Escape'&&hModal.classList.contains('open'))close();});
 }
 const cModal=el('hospitalCodeModal');
 if(cModal){
   const config=window.APEX_HOSPITAL_CODE_CONFIG||{};
   const hospital=el('codeHospital'),itemId=el('codeItemId'),itemSearch=el('codeItemSearch'),results=el('codeItemResults'),value=el('codeValue'),save=el('hospitalCodeSave');
   let mappingId=null,originalCode='',searchPage=1,lastSearch='',hospitalController,itemController;
   const close=()=>{hospitalController?.abort();itemController?.abort();toggle(cModal,false);};
   const open=(button)=>{mappingId=button?.dataset.mapping?Number(button.dataset.mapping):null;if(button?.dataset.hospital && !Array.from(hospital.options).some(o=>o.value===button.dataset.hospital)){
     const option=document.createElement('option');option.value=button.dataset.hospital;option.textContent=button.dataset.hospitalName||`Hospital #${option.value}`;hospital.append(option);
   }hospital.value=button?.dataset.hospital||'';itemId.value=button?.dataset.item||'';itemSearch.value=button?.dataset.itemName||'';value.value=button?.dataset.code||'';hospital.disabled=!!mappingId;itemSearch.disabled=!!mappingId;el('codeSearchButton').disabled=!!mappingId;results.replaceChildren();error('hospitalCodeError','');el('hospitalCodeTitle').textContent=mappingId?'Edit Hospital Code':'Add Hospital Code';toggle(cModal,true);if(!mappingId){itemSearch.focus();if(!hospital.value)searchHospitals().catch(e=>error('hospitalCodeError',e.message));}else value.focus();};
   el('hospitalCodeAdd')?.addEventListener('click',()=>open(null));
   document.querySelectorAll('.hospital-code-row').forEach(button=>button.addEventListener('click',()=>open(button)));
   cModal.querySelectorAll('[data-code-close]').forEach(node=>node.addEventListener('click',close));
   const hospitalLookup=el('codeHospitalLookup'), hospitalResults=el('codeHospitalResults');
   const searchHospitals=async(page=1,q=hospitalLookup.value.trim())=>{hospitalController?.abort();const turn=new AbortController();hospitalController=turn;let data;try{data=await json(config.hospitalLookupUrl+'?'+new URLSearchParams({q,page}),{signal:turn.signal});}catch(e){if(e.name==='AbortError')return;throw e;}if(turn!==hospitalController||!cModal.classList.contains('open'))return;hospitalResults.replaceChildren();for(const row of data.hospitals){const b=document.createElement('button');b.type='button';b.className='hospital-lookup-item';b.textContent=row.name;b.onclick=()=>{let option=Array.from(hospital.options).find(o=>o.value===String(row.id));if(!option){option=document.createElement('option');option.value=String(row.id);option.textContent=row.name;hospital.append(option);}hospital.value=String(row.id);hospitalLookup.value=row.name;hospitalResults.replaceChildren();};hospitalResults.append(b);}const nav=document.createElement('div');nav.className='hospital-lookup-nav';window.ApexPagination.mount(nav,{page:data.page,pages:data.pages,total:data.total,recordLabel:'Hospitals',onPageChange:target=>searchHospitals(target,q).catch(e=>error('hospitalCodeError',e.message))});hospitalResults.append(nav);};
   el('codeHospitalSearchButton')?.addEventListener('click',()=>searchHospitals().catch(e=>error('hospitalCodeError',e.message)));
   hospitalLookup?.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();searchHospitals().catch(err=>error('hospitalCodeError',err.message));}});
   const lookup=async(page=1,q=itemSearch.value.trim())=>{if(!q){error('hospitalCodeError','Enter Item Code, NUPCO or Name, then press Enter.');return;}lastSearch=q;searchPage=page;error('hospitalCodeError','');itemController?.abort();const turn=new AbortController();itemController=turn;let data;try{data=await json(config.lookupUrl+'?'+new URLSearchParams({q,page}),{signal:turn.signal});}catch(e){if(e.name==='AbortError')return;throw e;}if(turn!==itemController||!cModal.classList.contains('open'))return;results.replaceChildren();for(const item of data.items){const button=document.createElement('button');button.type='button';button.className='hospital-lookup-item';button.textContent=`${item.code} · ${item.nupco} · ${item.name}`;button.addEventListener('click',()=>{itemId.value=item.id;itemSearch.value=`${item.code} — ${item.name}`;results.replaceChildren();});results.append(button);}if(!data.items.length){const note=document.createElement('p');note.textContent='No Items found';results.append(note);}const nav=document.createElement('div');nav.className='hospital-lookup-nav';window.ApexPagination.mount(nav,{page:data.page,pages:data.pages,total:data.total,recordLabel:'Items',onPageChange:target=>lookup(target,q).catch(e=>error('hospitalCodeError',e.message))});results.append(nav);};
   el('codeSearchButton')?.addEventListener('click',()=>lookup(1).catch(e=>error('hospitalCodeError',e.message)));
   itemSearch.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();lookup(1).catch(e=>error('hospitalCodeError',e.message));}});
   itemSearch.addEventListener('input',()=>{itemController?.abort();itemController=null;itemId.value='';results.replaceChildren();});
   save?.addEventListener('click',async()=>{if(!hospital.value||!itemId.value||!value.reportValidity()){error('hospitalCodeError','Select a Hospital, Item and nonblank Hospital Code.');return;}save.disabled=true;error('hospitalCodeError','');try{await send(mappingId?config.detailPrefix+mappingId+'/update':config.createUrl,{hospital_id:Number(hospital.value),item_id:Number(itemId.value),hospital_code:value.value,expected_code:originalCode});close();reload();}catch(e){error('hospitalCodeError',e.message);}finally{save.disabled=false;}});
   document.addEventListener('keydown',e=>{if(e.key==='Escape'&&cModal.classList.contains('open'))close();});
 }
 const iModal=el('hospitalImportModal');
 if(iModal){
   const config=window.APEX_HOSPITAL_CODE_CONFIG||{};
   let fingerprint='',previewToken='',rowErrors=[];
   const file=el('hospitalImportFile'),counts=el('hospitalImportCounts'),commit=el('hospitalImportCommit'),preview=el('hospitalImportPreview');
   const close=()=>toggle(iModal,false);
   el('hospitalImportButton')?.addEventListener('click',()=>{fingerprint='';previewToken='';file.value='';counts.hidden=true;commit.hidden=true;error('hospitalImportError','');el('hospitalImportErrors').replaceChildren();toggle(iModal,true);});
   iModal.querySelectorAll('[data-import-close]').forEach(node=>node.addEventListener('click',close));
   file.addEventListener('change',()=>{fingerprint='';previewToken='';commit.hidden=true;counts.hidden=true;rowErrors=[];});
   const payload=()=>{const fd=new FormData();if(file.files[0])fd.append('file',file.files[0]);return fd;};
   const upload=async(url,fd)=>json(url,{method:'POST',headers:{'X-CSRFToken':csrf},body:fd});
   preview.addEventListener('click',async()=>{if(!file.files[0]){error('hospitalImportError','Select a generated XLSX template.');return;}preview.disabled=true;error('hospitalImportError','');commit.hidden=true;try{const data=await upload(config.previewUrl,payload());fingerprint=data.fingerprint;previewToken=data.preview_token;rowErrors=data.errors||[];counts.hidden=false;counts.textContent=`New ${data.counts.NEW} · Updated ${data.counts.UPDATE} · Unchanged ${data.counts.UNCHANGED} · Blank/skipped ${data.counts['SKIPPED BLANK']} · Errors ${data.error_count}`;const panel=el('hospitalImportErrors');panel.replaceChildren();for(const e of rowErrors.slice(0,15)){const p=document.createElement('p');p.textContent=`Row ${e.row}: ${e.message}`;panel.append(p);}el('hospitalImportErrorCsv').hidden=rowErrors.length===0;commit.hidden=!!data.error_count;}catch(e){error('hospitalImportError',e.message);}finally{preview.disabled=false;}});
   el('hospitalImportErrorCsv').addEventListener('click',()=>{const quote=v=>'"'+String(v).replaceAll('"','""')+'"';const csv='Row,Error\n'+rowErrors.map(e=>`${e.row},${quote(e.message)}`).join('\n');const blob=new Blob([csv],{type:'text/csv;charset=utf-8'});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='Hospital_Codes_Import_Errors.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),500);});
   commit.addEventListener('click',async()=>{if(!fingerprint)return;commit.disabled=true;error('hospitalImportError','');try{const fd=payload();fd.append('fingerprint',fingerprint);fd.append('preview_token',previewToken);const data=await upload(config.commitUrl,fd);counts.textContent=`Import saved · New ${data.counts.NEW} · Updated ${data.counts.UPDATE} · Unchanged ${data.counts.UNCHANGED} · Skipped ${data.counts['SKIPPED BLANK']}`;fingerprint='';previewToken='';commit.hidden=true;setTimeout(reload,650);}catch(e){error('hospitalImportError',e.message);}finally{commit.disabled=false;}});
   document.addEventListener('keydown',e=>{if(e.key==='Escape'&&iModal.classList.contains('open'))close();});
 }
})();
