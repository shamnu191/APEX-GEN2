(() => {
'use strict';
const ICON_PATHS={home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',chart:'<path d="M3 3v18h18"/><path d="m6 16 5-5 4 3 5-8"/>',grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',list:'<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3 6h1M3 12h1M3 18h1"/>',pin:'<path d="m16 9 3-3-5-5-3 3m5 5-6 6-5 1 1-5 6-6M8 16l-5 5"/>',star:'<path d="m12 2 3.1 6.5 7.2.9-5.2 5 .9 7.1-6-3.4-6 3.4.9-7.1-5.2-5 7.2-.9Z"/>',arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>', 'arrow-left':'<path d="M19 12H5m6-6-6 6 6 6"/>',check:'<path d="m4 12 5 5 11-11"/>',search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',close:'<path d="M18 6 6 18M6 6l12 12"/>',shield:'<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>', info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.3"/>',building:'<path d="M3 21V8l7 4V6l7 4V3h4v18ZM7 17h2m4 0h2"/>',package:'<path d="m3 7 9-4 9 4v10l-9 4-9-4V7Z"/><path d="m3 7 9 4 9-4M12 11v10"/>',workflow:'<rect x="2" y="2" width="6" height="6" rx="1"/><rect x="16" y="16" width="6" height="6" rx="1"/><path d="M8 5h7a4 4 0 0 1 4 4v7M2 19h10"/>',receipt:'<path d="M5 3h14v19l-3-2-4 2-4-2-3 2V3Z"/><path d="M9 8h6M9 12h6M9 16h4"/>',truck:'<path d="M3 6h12v11H3zM15 10h4l3 4v3h-7z"/><circle cx="7.5" cy="18" r="2"/><circle cx="18.5" cy="18" r="2"/>',database:'<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 4 18 4 18 0V5M3 12c0 4 18 4 18 0"/>',warehouse:'<path d="m2 9 10-6 10 6v12H2V9Z"/><path d="M2 10h20M7 21v-8h10v8M7 17h10"/>',box:'<path d="m12 2 9 5v10l-9 5-9-5V7l9-5ZM12 12 3 7m9 5 9-5m-9 5v10"/>', users:'<circle cx="9" cy="8" r="3"/><path d="M2 20v-2a6 6 0 0 1 12 0v2H2ZM17 6a3 3 0 0 1 0 6m0 3a5 5 0 0 1 5 5"/>',bell:'<path d="M18 8a6 6 0 0 0-12 0c0 6-3 7-3 9h18c0-2-3-3-3-9M10 21h4"/>',checklist:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 9h8m-8 4h8m-8 4h8"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', layers:'<path d="m12 2 9 5-9 5-9-5 9-5Zm-9 10 9 5 9-5M3 17l9 5 9-5"/>', briefcase:'<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V4h8v3M3 13h18"/>',clipboard:'<rect x="5" y="4" width="14" height="18" rx="2"/><path d="M9 2h6v4H9zM9 11h6m-6 4h6"/>',factory:'<path d="M3 21V8l7 4V6l7 4V3h4v18Z"/><path d="M7 17h2m4 0h2"/>',shopping:'<path d="M3 3h2l2 12h12l2-9H6"/><circle cx="9" cy="20" r="1"/><circle cx="18" cy="20" r="1"/>',sparkles:'<path d="m12 2 2.3 6.7L21 11l-6.7 2.3L12 20l-2.3-6.7L3 11l6.7-2.3L12 2Z"/>',eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>'};
const ICONS={delivery_request_approval:'checklist',factory:'factory',tasks:'checklist',notifications:'bell',admin:'shield',master_data:'database',inventory:'package',warehouse:'warehouse',procurement:'shopping',operations:'workflow',invoices:'receipt',shipments:'truck',analytics:'chart',warehouse_3d:'box'};
const COLORS={delivery_request_approval:['#f2edff','#7764b2'],factory:['#e9f4ff','#4c88b6'],tasks:['#f0f3ff','#7778b8'],notifications:['#fff1e9','#a87049'],admin:['#eef2f5','#526e84'],master_data:['#f0edff','#786fb5'],inventory:['#ebf7ef','#2d9a7c'],warehouse:['#e9f3ff','#4b8cbb'],procurement:['#fff5e6','#c19043'],operations:['#e6f5f0','#168b74'],invoices:['#edf2ff','#6e86bd'],shipments:['#eaf6fb','#4b9eaf'],analytics:['#f4efff','#8872b8'],warehouse_3d:['#eaf4f7','#5e98ac']};
ICON_PATHS.chevron='<path d="m6 9 6 6 6-6"/>';
const $=id=>document.getElementById(id),esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic=k=>`<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${ICON_PATHS[k]||ICON_PATHS.package}</svg>`;
function decorate(scope=document){scope.querySelectorAll('[data-icon]').forEach(e=>e.innerHTML=ic(e.dataset.icon))}
const data=JSON.parse($('apexHomeData').textContent);
const meta=JSON.parse($('apexQuickModulesState').textContent);
const modules=data.modules.map(m=>({...m,links:meta.catalog.filter(l=>l.parent_key===m.key)}));
const groups=[['OPERATIONS','Operations'],['PROCUREMENT','Procurement & Supply'],
              ['ADMINISTRATION','Master Data & Administration'],['MANAGEMENT','Management & Work']];
const state={search:'',group:'ALL',expanded:new Set(),pinned:new Set(meta.pins)};
const canExpand=m=>!m.direct || m.links.length>1;
const id=s=>encodeURIComponent(s);
function visibleModules(){
  return modules.filter(m=>(state.group==='ALL'||m.group===state.group) &&
    (!state.search || [m.name,m.description,...m.links.map(l=>l.name)].join(' ').toLowerCase().includes(state.search)))
    .sort((a,b)=>Number(state.pinned.has(b.key))-Number(state.pinned.has(a.key)));
}
function subEntry(sub,i){
  return `<a class="sub-entry" id="page-${id(sub.key)}" data-open-sub="${esc(sub.key)}" href="${esc(sub.url)}" style="--i:${Math.min(i,9)}">
    <span class="sub-icon">${ic(i%3===2?'layers':i%3===1?'package':'arrow')}</span>
    <span class="detail"><strong>${esc(sub.name)}</strong>${sub.description?'<small>'+esc(sub.description)+'</small>':''}</span>
    ${ic('arrow')}</a>`;
}
function card(m){
  const [bg,fg]=COLORS[m.key]||['#e7f8f1','#00866c'];
  const expanded=state.expanded.has(m.key), pinned=state.pinned.has(m.key), key=esc(m.key);
  const matched=m.links.filter(l=>l.name.toLowerCase().includes(state.search));
  const shown=state.search&&!m.name.toLowerCase().includes(state.search)&&matched.length?matched:m.links;
  const pages=m.links.length;
  const pinLabel=(pinned?'Unpin ':'Pin ')+esc(m.name);
  const expand=canExpand(m);
  const action=expand ?
    `<button class="expand-btn" id="expand-${key}" type="button" data-expand="${key}" aria-expanded="${expanded}" aria-controls="sub-${key}"><span>${expanded?'Hide Submodules':'View Submodules'}</span>${ic('chevron')}</button>` :
    `<a class="expand-btn" id="open-${key}" data-open-direct="${key}" href="${esc(m.direct)}" aria-label="Open ${esc(m.name)}">Open ${ic('arrow')}</a>`;
  return `<article class="main-card ${expanded?'expanded':''}" id="module-${key}" data-card="${key}" style="--tile-bg:${bg};--tile-color:${fg}">
   <div class="main-inner">
    <div class="main-upper"><span class="module-icon">${ic(ICONS[m.key])}</span>
     <button class="star ${pinned?'pinned':''}" id="pin-${key}" type="button" data-pin="${key}" title="${pinLabel}" aria-label="${pinLabel}" aria-pressed="${pinned}">${ic('star')}</button>
    </div>
    <h4 class="module-title" title="${esc(m.name)}">${expand&&m.direct?`<a id="open-${key}" data-open-direct="${key}" href="${esc(m.direct)}">${esc(m.name)}</a>`:esc(m.name)}</h4><p class="module-desc" title="${esc(m.description)}">${esc(m.description||'Open your authorized workspace tools.')}</p>
    <div class="card-footer"><span class="subcount">${expand?pages+(pages===1?' submodule':' submodules'):'1 page'}</span>${action}</div>
   </div>
   ${expand?`<div class="sub-panel" id="sub-${key}" ${expanded?'':'inert'}>
    <div class="sub-panel-in"><div class="sub-head"><span>Available submodules</span><small>${shown.length} ${shown.length===1?'page':'pages'}</small></div>
    <div class="sub-list">${shown.map(subEntry).join('')}</div></div></div>`:''}
  </article>`;
}
function render(){
  const visible=visibleModules();
  let html='';
  for(const [group,label] of groups){
    const items=visible.filter(m=>m.group===group);
    if(items.length)html+=`<section class="group" id="group-${group}">
      <div class="group-header"><h3>${esc(label)}</h3><span class="group-count">${items.length} ${items.length===1?'module':'modules'}</span></div>
      <div class="grid">${items.map(card).join('')}</div></section>`;
  }
  $('homeModules').innerHTML=html||`<div class="not-found">${ic('search')}<strong>No matching modules</strong>Try another search or category.</div>`;
  document.querySelectorAll('#categories .chip').forEach(c=>{
    const active=c.dataset.group===state.group;
    c.classList.toggle('active',active);
    c.setAttribute('aria-pressed',String(active));
  });
  syncExpandLabel();
}
function syncExpandLabel(){
  const rows=visibleModules().filter(canExpand);
  const all=rows.length>0&&rows.every(m=>state.expanded.has(m.key));
  $('expandAll').disabled=!rows.length;
  $('expandAll').dataset.expanded=String(all);
  $('expandAllText').textContent=all?'Collapse All':'Expand All';
}
function syncExpansion(){
  document.querySelectorAll('[data-expand]').forEach(btn=>{
    const key=btn.dataset.expand, open=state.expanded.has(key);
    $('module-'+key).classList.toggle('expanded',open);
    btn.setAttribute('aria-expanded',String(open));
    btn.querySelector('span').textContent=open?'Hide Submodules':'View Submodules';
    $('sub-'+key).inert=!open;
  });
  syncExpandLabel();
}
function toggleAll(){
  const visible=visibleModules().filter(canExpand);
  const collapse=visible.every(m=>state.expanded.has(m.key));
  visible.forEach(m=>collapse?state.expanded.delete(m.key):state.expanded.add(m.key));
  syncExpansion();
}
// Optimistic stars. Serialize repeated clicks on the same star only.
// A delayed response cannot undo a newer choice on this or another module.
const saving=new Set(), confirmed=new Set(meta.pins);
let notice;
function setPin(pins,key,enabled){
  if(enabled)pins.add(key);else pins.delete(key);
}
async function togglePin(key){
  setPin(state.pinned,key,!state.pinned.has(key));
  render();
  $('pin-'+key)?.focus({preventScroll:true});
  if(saving.has(key))return;
  saving.add(key);
  try{
    while(confirmed.has(key)!==state.pinned.has(key)){
      const pinned=state.pinned.has(key);
      const response=await fetch(data.pinUrl,{method:'POST',credentials:'same-origin',redirect:'error',keepalive:true,
        headers:{'Content-Type':'application/json','Accept':'application/json',
          'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content,'X-APEX-Quick-Modules-User':meta.user_id},
        body:JSON.stringify({key,pinned})});
      const result=await response.json();
      if(!response.ok||!result.ok||!Array.isArray(result.pins)||result.pins.includes(key)!==pinned)throw Error();
      setPin(confirmed,key,pinned);
    }
  }catch{
    setPin(state.pinned,key,confirmed.has(key));
    render();
    clearTimeout(notice);
    $('homePinNotice').textContent='Pin change could not be confirmed. Reopen Home to check your saved pins.';
    $('homePinNotice').hidden=false;
    notice=setTimeout(()=>$('homePinNotice').hidden=true,5500);
  }finally{saving.delete(key);}
}
$('moduleSearch').oninput=e=>{state.search=e.target.value.trim().toLowerCase();render()};
$('categories').onclick=e=>{
  const b=e.target.closest('[data-group]');
  if(b){state.group=b.dataset.group;render()}
};
$('expandAll').onclick=toggleAll;
$('homeModules').addEventListener('click',e=>{
  const pin=e.target.closest('[data-pin]');
  if(pin){void togglePin(pin.dataset.pin);return;}
  const button=e.target.closest('[data-expand]');
  if(button){
    const key=button.dataset.expand;
    state.expanded.has(key)?state.expanded.delete(key):state.expanded.add(key);
    syncExpansion();
  }
});
window.addEventListener('keydown',e=>{
  if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName)&&!document.querySelector('dialog[open]')){
    e.preventDefault();$('moduleSearch').focus();
  }
});
decorate($('apexHomeLauncher'));
render();
})();
