(() => {
 'use strict';
 const root=document.getElementById('sideCardDesigner');if(!root)return;
 const catalog=JSON.parse(document.getElementById('sideCardCatalog').textContent),renderer=window.ApexSideCards;
 const module=document.getElementById('scModule'),sub=document.getElementById('scSubmodule'),size=document.getElementById('scSize'),fields=document.getElementById('scFields'),preview=document.getElementById('scPreview'),status=document.getElementById('scStatus'),save=document.getElementById('scSave'),reset=document.getElementById('scReset'),open=document.getElementById('scOpen'),retry=document.getElementById('scRetry');
 let config,draft,records=[],revision=0,controller,loaded=false,previewError=false;
 const option=(value,label)=>{const o=document.createElement('option');o.value=value;o.textContent=label;return o;};
 function redraw(){
  preview.dataset.module=config.module;preview.replaceChildren();
  const native=['operations.order_tracking','invoices.list_invoices'].includes(config.key);
  const split=document.createElement('div');split.className=native?'aw-split':'ar-split';
  const queue=document.createElement('section');queue.className=native?'aw-panel aw-index':'ar-queue';const h=document.createElement('div');h.className=native?'aw-panel-head':'ar-queue-head';h.textContent=config.label;const list=document.createElement('div');list.className=native?'aw-card-list':'ar-list';queue.append(h,list);
  const detail=document.createElement('section');detail.className=native?'aw-panel ar-detail':'ar-detail';const heading=document.createElement('h2');heading.textContent='Selected record';const facts=document.createElement('div');facts.className='ar-metadata';detail.append(heading,facts);split.append(queue,detail);preview.append(split);
  renderer.apply(split,list,draft,records.some(r=>r.statusText));
  function select(index){list.querySelectorAll('.sc-record').forEach((el,i)=>(el.setAttribute('aria-pressed',String(i===index)),el.classList.toggle('is-selected',i===index)));facts.replaceChildren();for(const field of config.fields_available){const entry=document.createElement('div');entry.className='ar-fact';const label=document.createElement('small');label.textContent=field.label;const value=document.createElement('strong');value.textContent=String(records[index].val(field.id)||'—');entry.append(label,value);facts.append(entry);}}
  records.forEach((r,i)=>{const b=renderer.render(r,draft);b.classList.add(native?'aw-record':'ar-record');b.onclick=()=>select(i);list.append(b);});
  if(records.length)select(0);else{const message=document.createElement('p');message.className='ar-empty';message.textContent=previewError?'Preview could not be loaded. Use Retry Preview below.':loaded?'No matching authorized records. Your layout can still be saved.':'Loading your records…';list.append(message);}
 }
 function fieldControls(){
  fields.replaceChildren();
  const ordered=[...draft.fields,...config.fields_available.map(f=>f.id).filter(k=>!draft.fields.includes(k))];
  ordered.forEach(key=>{const row=document.createElement('div');row.className='sc-field-choice';const label=document.createElement('label'),check=document.createElement('input');check.type='checkbox';check.value=key;check.checked=draft.fields.includes(key);check.disabled=(config.required_fields||[config.reference]).includes(key)||(!check.checked&&draft.fields.length>=3);label.append(check,document.createTextNode(config.fields_available.find(f=>f.id===key).label+((config.required_fields||[config.reference]).includes(key)?' · required':'')));row.append(label);
   check.onchange=()=>{draft.fields=check.checked?[...draft.fields,key]:draft.fields.filter(k=>k!==key);fieldControls();redraw();open.hidden=true;status.textContent='Unsaved changes';};
   if(check.checked){for(const [delta,title] of [[-1,'Move up'],[1,'Move down']]){const b=document.createElement('button');b.type='button';b.className='btn btn-secondary';b.textContent=delta<0?'↑':'↓';b.title=title;b.setAttribute('aria-label',title+' '+config.fields_available.find(f=>f.id===key).label);const pos=draft.fields.indexOf(key);b.disabled=pos+delta<0||pos+delta>=draft.fields.length;b.onclick=()=>{[draft.fields[pos],draft.fields[pos+delta]]=[draft.fields[pos+delta],draft.fields[pos]];fieldControls();redraw();open.hidden=true;status.textContent='Unsaved changes';};row.append(b);}}
   fields.append(row);
  });
 }
 async function choose(){
  config=catalog.find(c=>c.key===sub.value);if(!config)return;
  draft={...config,fields:[...config.fields]};size.value=config.left_percent||'';records=[];loaded=false;previewError=false;retry.hidden=true;status.textContent='';open.hidden=true;fieldControls();redraw();
  controller?.abort();controller=new AbortController();const ticket=++revision,activeController=controller;let timedOut=false;const timer=setTimeout(()=>{timedOut=true;activeController.abort();},30000);
  try{const r=await fetch(config.url,{credentials:'same-origin',cache:'no-store',signal:controller.signal,headers:{'X-Requested-With':'XMLHttpRequest'}});if(!r.ok||r.redirected&&new URL(r.url).pathname==='/login')throw Error('The authorized preview could not be loaded. Retry by selecting the submodule again.');const doc=new DOMParser().parseFromString(await r.text(),'text/html');if(ticket!==revision)return;const ar=doc.querySelector('[data-ar-config]');records=ar?renderer.tableRecords(doc.querySelector(JSON.parse(ar.textContent).table),JSON.parse(ar.textContent)):renderer.nativeRecords(doc);loaded=true;redraw();}
  catch(e){if(ticket!==revision||e.name==='AbortError'&&!timedOut)return;loaded=true;previewError=true;retry.hidden=false;redraw();status.textContent=timedOut?'The preview request timed out. Retry when the connection is available.':e.message;}finally{clearTimeout(timer);}
 }
 function modules(){sub.replaceChildren(...catalog.filter(c=>c.module===module.value).map(c=>option(c.key,c.label)));choose();}
 module.replaceChildren(...[...new Set(catalog.map(c=>c.module))].map(m=>option(m,m)));module.onchange=modules;sub.onchange=choose;
 size.onchange=()=>{draft.left_percent=size.value?Number(size.value):null;redraw();open.hidden=true;status.textContent='Unsaved changes';};
 async function persist(restore){
  if(!config)return;save.disabled=reset.disabled=true;const active=config.key;
  try{const url=root.dataset.saveBase.replace('__key__',encodeURIComponent(active));const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]').content},body:JSON.stringify({version:config.version,fields:draft.fields,left_percent:draft.left_percent,reset:restore})});const data=await r.json();if(!r.ok||!data.ok)throw Error(data.message||'Layout could not be saved.');const index=catalog.findIndex(c=>c.key===active);catalog[index]=data.configuration;if(config.key!==active)return;config=data.configuration;draft={...config,fields:[...config.fields]};size.value=config.left_percent||'';fieldControls();redraw();status.textContent=restore?'Default layout restored.':'Layout saved for your account.';open.href=config.url;open.hidden=false;}
  catch(e){status.textContent=e.message;}finally{save.disabled=reset.disabled=false;}
 }
 retry.onclick=choose;save.onclick=()=>persist(false);reset.onclick=()=>persist(true);
 if(catalog.length)modules();else{save.disabled=reset.disabled=true;status.textContent='No side-card submodules are available in your current workspace.';}
})();
