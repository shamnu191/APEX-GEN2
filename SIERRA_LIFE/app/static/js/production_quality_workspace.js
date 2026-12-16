/* One Aurora workspace, two authorized live record views. No background polling. */
(() => {
  'use strict';
  const root=document.getElementById('pq-workspace');
  if(!root)return;
  const permissions=JSON.parse(document.getElementById('pq-permissions').textContent);
  const initial=JSON.parse(document.getElementById('pq-initial-data').textContent);
  const initialized={production:false,quality:false};
  let mode=root.dataset.mode;
  let switching=false;
  const error=document.getElementById('pq-load-error');
  const api=which=>which==='production'?window.ApexProductionWorkspace:window.ApexQuarantineWorkspace;
  const openDialog=()=>Boolean(root.querySelector('dialog[open]'));
  async function show(which, id, useInitial=false) {
    if(switching || !permissions[which] || (openDialog() && which!==mode))return;
    if(which!==mode && mode==='production' && api(mode).hasUnsaved?.()) {
      api(mode).notify('Save or close the current production action before switching.',true);return;
    }
    switching=true;error.hidden=true;
    try {
      mode=which;root.dataset.mode=which;
      document.getElementById('productionPage').hidden=which!=='production';
      document.getElementById('qualityPage').hidden=which!=='quality';
      for(const [name,buttonId] of [['production','navProduction'],['quality','navQuality']]) {
        const button=document.getElementById(buttonId);
        if(button){button.classList.toggle('active',which===name);button.setAttribute('aria-selected',String(which===name));}
      }
      const newlyOpened=!initialized[which];
      if(newlyOpened) {
        let seed=useInitial?initial:undefined;
        if(!useInitial) {
          const source=new URL(which==='production'?root.dataset.productionDataUrl:root.dataset.qualityDataUrl,location.href);
          if(id)source.searchParams.set('selected',String(id));
          const response=await fetch(source,{credentials:'same-origin',headers:{Accept:'application/json'},cache:'no-store'});
          if(!response.ok||response.redirected)throw Error('Unable to open this record. Review access and retry.');
          seed=await response.json();
        }
        await api(which).boot(root,seed);
        initialized[which]=true;
      }
      if(id && !newlyOpened)await api(which).open(String(id));
      else if(!useInitial && !newlyOpened)await api(which).refresh();
      window.ApexFactoryControls?.pq(document.getElementById(which==='production'?'productionPage':'qualityPage'),which==='production'?'flow.production':'flow.quality');
      const address=new URL(which==='production'?root.dataset.productionUrl:root.dataset.qualityUrl,location.href);
      if(id)address.searchParams.set(which==='quality'?'batch_id':'selected',id);
      if(!useInitial)history.replaceState(null,'',address.pathname+address.search);
    } catch(e) {error.textContent=e.message||'Unable to load this record.';error.hidden=false;}
    finally{switching=false;}
  }
  document.getElementById('navProduction')?.addEventListener('click',()=>{if(mode!=='production')show('production');});
  document.getElementById('navQuality')?.addEventListener('click',()=>{if(mode!=='quality')show('quality');});
  root.addEventListener('pq:open-quality',e=>show('quality',e.detail.batchId));
  root.addEventListener('pq:open-production',e=>show('production',e.detail.orderId));
  root.addEventListener('pq:production-selected',e=>{
    if(mode!=='production'||switching||!e.detail.orderId)return;
    const address=new URL(root.dataset.productionUrl,location.href);
    address.searchParams.set('selected',String(e.detail.orderId));
    history.replaceState(null,'',address.pathname+address.search);
  });
  root.addEventListener('pq:quality-selected',e=>{
    if(mode!=='quality'||switching||!e.detail.batchId)return;
    const address=new URL(root.dataset.qualityUrl,location.href);
    address.searchParams.set('batch_id',String(e.detail.batchId));
    if(e.detail.state)address.searchParams.set('state',e.detail.state);
    history.replaceState(null,'',address.pathname+address.search);
  });
  root.addEventListener('pq:quality-changed',()=>{
    if(mode==='production' && initialized.production && !openDialog())api('production').refresh();
  });
  // A commit, not browser focus or a tab switch, invalidates another
  // already-open register. No record IDs or quantities leave this view.
  let channel, pendingQuality=false;
  function completed(){
    if(mode!=='quality'||!initialized.quality)return;
    if(openDialog()||switching){pendingQuality=true;return;}
    pendingQuality=false;
    api('quality').refresh();
  }
  try{
    if(root.dataset.actor && typeof BroadcastChannel==='function'){
      channel=new BroadcastChannel('apex.life.production.'+root.dataset.actor);
      channel.onmessage=event=>{if(event.data==='completed')completed();};
    }
  }catch(_){ /* Browsers may disable messaging. Explicit refresh still works. */ }
  root.addEventListener('close',()=>{if(pendingQuality)completed();},true);
  root.addEventListener('pq:changed',event=>{
    if(event.detail?.action!=='complete')return;
    completed();
    channel?.postMessage('completed');
  });
  show(mode,null,true);
})();
