(() => {
'use strict';
const ICON_PATHS={home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',chart:'<path d="M3 3v18h18"/><path d="m6 16 5-5 4 3 5-8"/>',grid:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',list:'<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3 6h1M3 12h1M3 18h1"/>',pin:'<path d="m16 9 3-3-5-5-3 3m5 5-6 6-5 1 1-5 6-6M8 16l-5 5"/>',star:'<path d="m12 2 3.1 6.5 7.2.9-5.2 5 .9 7.1-6-3.4-6 3.4.9-7.1-5.2-5 7.2-.9Z"/>',arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>', 'arrow-left':'<path d="M19 12H5m6-6-6 6 6 6"/>',check:'<path d="m4 12 5 5 11-11"/>',search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',close:'<path d="M18 6 6 18M6 6l12 12"/>',shield:'<path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>', info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.3"/>',building:'<path d="M3 21V8l7 4V6l7 4V3h4v18ZM7 17h2m4 0h2"/>',package:'<path d="m3 7 9-4 9 4v10l-9 4-9-4V7Z"/><path d="m3 7 9 4 9-4M12 11v10"/>',workflow:'<rect x="2" y="2" width="6" height="6" rx="1"/><rect x="16" y="16" width="6" height="6" rx="1"/><path d="M8 5h7a4 4 0 0 1 4 4v7M2 19h10"/>',receipt:'<path d="M5 3h14v19l-3-2-4 2-4-2-3 2V3Z"/><path d="M9 8h6M9 12h6M9 16h4"/>',truck:'<path d="M3 6h12v11H3zM15 10h4l3 4v3h-7z"/><circle cx="7.5" cy="18" r="2"/><circle cx="18.5" cy="18" r="2"/>',database:'<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 4 18 4 18 0V5M3 12c0 4 18 4 18 0"/>',warehouse:'<path d="m2 9 10-6 10 6v12H2V9Z"/><path d="M2 10h20M7 21v-8h10v8M7 17h10"/>',box:'<path d="m12 2 9 5v10l-9 5-9-5V7l9-5ZM12 12 3 7m9 5 9-5m-9 5v10"/>', users:'<circle cx="9" cy="8" r="3"/><path d="M2 20v-2a6 6 0 0 1 12 0v2H2ZM17 6a3 3 0 0 1 0 6m0 3a5 5 0 0 1 5 5"/>',bell:'<path d="M18 8a6 6 0 0 0-12 0c0 6-3 7-3 9h18c0-2-3-3-3-9M10 21h4"/>',checklist:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 9h8m-8 4h8m-8 4h8"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>', layers:'<path d="m12 2 9 5-9 5-9-5 9-5Zm-9 10 9 5 9-5M3 17l9 5 9-5"/>', briefcase:'<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V4h8v3M3 13h18"/>',clipboard:'<rect x="5" y="4" width="14" height="18" rx="2"/><path d="M9 2h6v4H9zM9 11h6m-6 4h6"/>',factory:'<path d="M3 21V8l7 4V6l7 4V3h4v18Z"/><path d="M7 17h2m4 0h2"/>',shopping:'<path d="M3 3h2l2 12h12l2-9H6"/><circle cx="9" cy="20" r="1"/><circle cx="18" cy="20" r="1"/>',sparkles:'<path d="m12 2 2.3 6.7L21 11l-6.7 2.3L12 20l-2.3-6.7L3 11l6.7-2.3L12 2Z"/>',eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>'};
const ICONS={delivery_request_approval:'checklist',factory:'factory',tasks:'checklist',notifications:'bell',admin:'shield',master_data:'database',inventory:'package',warehouse:'warehouse',procurement:'shopping',operations:'workflow',invoices:'receipt',shipments:'truck',analytics:'chart',warehouse_3d:'box'};
const COLORS={delivery_request_approval:['#f2edff','#7764b2'],factory:['#e9f4ff','#4c88b6'],tasks:['#f0f3ff','#7778b8'],notifications:['#fff1e9','#a87049'],admin:['#eef2f5','#526e84'],master_data:['#f0edff','#786fb5'],inventory:['#ebf7ef','#2d9a7c'],warehouse:['#e9f3ff','#4b8cbb'],procurement:['#fff5e6','#c19043'],operations:['#e6f5f0','#168b74'],invoices:['#edf2ff','#6e86bd'],shipments:['#eaf6fb','#4b9eaf'],analytics:['#f4efff','#8872b8'],warehouse_3d:['#eaf4f7','#5e98ac']};
ICON_PATHS.chevronRight='<path d="m9 5 7 7-7 7"/>';
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic=name=>`<svg viewBox="0 0 24 24" aria-hidden="true">${ICON_PATHS[name]||ICON_PATHS.grid}</svg>`;
const root = $('apexHomeLauncher');
const dialog = $('bentoDialog');
const data = JSON.parse($('apexHomeData').textContent);
const meta = window.ApexQuickModulesCache?.metadata || JSON.parse($('apexQuickModulesState').textContent);
const hubs = new Map([...root.querySelectorAll('[data-home-hub]')].map(a=>[a.dataset.homeHub,a.href]));
const modules = data.modules.map(m=>({...m,links:meta.catalog.filter(l=>!l.alias_for&&l.parent_key===m.key)}));
const state = {group:'ALL',search:'',pinned:new Set(meta.pins),active:null};
const groupNames={OPERATIONS:'Operations',PROCUREMENT:'Supply & procurement',ADMINISTRATION:'Master Data',MANAGEMENT:'Management'};
// Apply the Bento presentation order only to already authorized cards.
if(!data.customOrder){
 const order=meta.workspace==='life'
  ? ['factory','warehouse','inventory','operations','master_data','invoices','procurement','shipments','warehouse_3d','tasks','notifications']
  : ['operations','warehouse','invoices','inventory','delivery_request_approval','procurement','master_data','warehouse_3d','shipments','tasks','notifications'];
 const rank=m=>order.includes(m.key)?order.indexOf(m.key):order.length;
 modules.sort((a,b)=>rank(a)-rank(b));
}
function filtered(){
 const q=state.search.trim().toLowerCase();
 return modules.filter(m=>(state.group==='PINNED'?state.pinned.has(m.key):state.group==='ALL'||m.group===state.group)
   && (!q||[m.name,m.description,...m.links.flatMap(l=>[l.name,l.page_name])].join(' ').toLowerCase().includes(q)))
   .sort((a,b)=>Number(state.pinned.has(b.key))-Number(state.pinned.has(a.key)));
}
function syncStar(){
 if(!state.active)return;
 const on=state.pinned.has(state.active.key);
 $('spotPin').classList.toggle('pinned',on);
 $('spotPin').setAttribute('aria-pressed',String(on));
 $('spotPin').title=on?'Remove favorite':'Add favorite';
 $('spotPin').setAttribute('aria-label',$('spotPin').title);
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
  if(!dialog.open) $('pin-'+key)?.focus({preventScroll:true});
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
function render(){syncStar();const mods=filtered();$('moduleCount').textContent=`${mods.length} main module${mods.length===1?'':'s'}`;$('moduleGrid').innerHTML=mods.length?mods.map((m,i)=>{const [tint,accent]=COLORS[m.key]||['#e8f7ef','#008f72'],featured=i===0,star=state.pinned.has(m.key),n=m.direct?0:m.links.length;
return `<article role="listitem" class="tile ${featured?'feature':''}" id="module-${esc(m.key)}" data-card="${esc(m.key)}" data-key="${esc(m.key)}" style="--tint:${tint};--accent:${accent};--index:${i}">
<button type="button" class="tile-open" id="open-${esc(m.key)}" data-open="${esc(m.key)}" aria-label="Open ${esc(m.name)}">
<div class="tile-top">
<span class="tile-icon">${ic(ICONS[m.key]||'grid')}</span>
<span class="tile-type">${featured?'FEATURED MODULE':groupNames[m.group]||'MODULE'}</span>
</div>
<div class="tile-copy">
<h3>${esc(m.name)}</h3>
<p>${esc(m.description)}</p>
</div>
<div class="tile-bottom">
<span class="pages">${ic('grid')} ${n?`${n} submodule${n===1?'':'s'}`:'Open main module'}</span>
${n?`<span class="tile-next">${ic('arrow')}</span>`:''}
</div>
</button>${featured?`<div class="feature-watermark">${ic(ICONS[m.key]||'grid')}</div>`:''}<button type="button" class="pin ${star?'on':''}" id="pin-${esc(m.key)}" aria-pressed="${star}" data-pin="${esc(m.key)}" title="${star?'Remove favorite':'Add favorite'}" aria-label="${star?'Remove':'Add'} favorite: ${esc(m.name)}">${ic('star')}</button>
</article>`}).join(''):`<div class="empty">${ic('search')}<h3>No modules found</h3>
<p>Try another search or choose All modules.</p>
<button type="button" id="clearView">Show all modules</button>
</div>`; root.querySelectorAll('#categories .chip').forEach(b=>{b.classList.toggle('active',b.dataset.group===state.group);b.setAttribute('aria-pressed',String(b.dataset.group===state.group))});}
function pages(){let m=state.active;if(!m)return;let q=$('subSearch').value.trim().toLowerCase(),list=m.links.filter(x=>!q||x.name.toLowerCase().includes(q));$('spotGrid').innerHTML=list.length?list.map((link,i)=>`<a href="${esc(link.url)}" id="page-${esc(link.key)}" class="spot-item" style="--n:${i}" data-sub="${i}" data-sub-name="${esc(link.name)}"><span class="spot-mini-icon">${ic('grid')}</span><span class="spot-item-copy"><strong>${esc(link.name)}</strong><small>${esc(link.description||'Open module page')}</small></span>${ic('chevronRight')}</a>`).join(''):`<div class="spot-no-results">${q?'No matching submodules.':'This module opens directly, without additional submodule pages.'}</div>`;}
$('spotPin').innerHTML=ic('star');
$('spotClose').innerHTML=ic('close');
let timer;
function openModule(key,trigger){
 const m=modules.find(row=>row.key===key);
 if(!m)return;
 if(m.direct){if(!window.ApexTabs?.open(m.direct))location.assign(m.direct);return;}
 const [tint,accent]=COLORS[key]||['#e8f7ef','#008f72'];
 state.active=m;
 $('spotBrand').style.cssText=`--tint:${tint};--accent:${accent}`;
 $('spotTitle').textContent=m.name;
 $('spotDescription').textContent=m.description;
 $('spotIcon').innerHTML=ic(ICONS[key]||'grid');
 $('spotPages').textContent=m.links.length+' accessible submodule'+(m.links.length===1?'':'s');
 $('spotSubtitle').textContent=m.name+' · '+(meta.workspace==='life'?'Sierra Life':'Sierra Healthcare');
 $('subSearch').value='';
 syncStar(); pages();
 clearTimeout(timer);
 dialog.showModal();
 const rect=$('spotlight').getBoundingClientRect(),a=trigger.getBoundingClientRect();
 $('spotlight').style.setProperty('--origin-x',(a.left+a.width/2-rect.left)+'px');
 $('spotlight').style.setProperty('--origin-y',(a.top+a.height/2-rect.top)+'px');
 $('spotGrid').scrollTop=0;
 dialog.classList.add('visible');
 $('spotClose').focus({preventScroll:true});
}
function closeModule(){
 if(!state.active)return;
 const key=state.active.key;
 state.active=null;
 dialog.classList.remove('visible');
 timer=setTimeout(()=>{
  dialog.close();
  ($('open-'+key)||$('moduleSearch')).focus({preventScroll:true});
 },matchMedia('(prefers-reduced-motion: reduce)').matches?0:320);
}
dialog.onkeydown=e=>{if(e.key==="Escape"){e.preventDefault();e.stopPropagation();closeModule()}};
dialog.oncancel=e=>{e.preventDefault();closeModule()};
dialog.onclick=e=>{if(e.target.closest('[data-close]'))closeModule()};
$('spotClose').onclick=closeModule;
$('spotOpen').onclick=()=>{const m=state.active;if(m&&!window.ApexTabs?.open(m.direct||hubs.get(m.key)))location.assign(m.direct||hubs.get(m.key))};
$('spotPin').onclick=()=>{if(state.active)togglePin(state.active.key)};
ApexEnter.bind($('subSearch'),pages);
$('categories').onclick=e=>{
 const b=e.target.closest('[data-group]');
 if(b){state.group=b.dataset.group;render()}
};
ApexEnter.bind($('moduleSearch'),e=>{state.search=e.target.value;render()});
$('moduleGrid').onclick=e=>{
 const pin=e.target.closest('[data-pin]');
 if(pin){togglePin(pin.dataset.pin);return}
 const tile=e.target.closest('[data-open]');
 if(tile)openModule(tile.dataset.open,tile);
 if(e.target.closest('#clearView')){
  state.group='ALL';state.search='';$('moduleSearch').value='';render();
 }
};
document.addEventListener('apex:chooser-reset',()=>{
 clearTimeout(timer);dialog.classList.remove('visible');if(dialog.open)dialog.close();
 state.active=null;state.group='ALL';state.search='';$('moduleSearch').value='';$('subSearch').value='';render();
});
window.addEventListener('keydown',e=>{
 if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName)&&!document.querySelector('dialog[open]')){
  e.preventDefault();$('moduleSearch').focus();
 }
});
render();
})();
