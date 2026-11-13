/* 0159: decorate only real empty right panes; never fetch operational data. */
(() => {
  'use strict';
  const script=document.querySelector('script[data-empty-preview-assets]');
  const main=document.getElementById('apexMainContent');
  if(!script || !main || window.ApexEmptyPreviews) return;
  const base=new URL(script.dataset.emptyPreviewAssets,location.href);
  const hosts=new Map(), staticCache=new Map();
  const map={shipments:['shipments','Shipment'],receipts:['receipts','Warehouse Receipt'],procurement:['procurement','Purchase Order'],open_orders:['procurement','Open Order'],order_requests:['order_requests','Order Request'],sales:['sales','Sales Order'],inventory:['inventory','Inventory Item'],summary:['inventory','Inventory Item'],allocation:['inventory','Pending Allocation'],analysis:['analysis','Item'],requests:['requests','Delivery Request'],factory:['factory','Factory Order'],tasks:['tasks','Task'],invoices:['invoices','Invoice'],ready:['ready','Ready-to-Ship Record'],transfer:['transfer','Transfer Out'],movement:['movement','Stock Movement'],holdings:['holdings','Stock Hold'],shortages:['shortages','Shortage Record'],damage:['damage','Damage Record']};
  const selector='.ar-detail > .ar-empty, [data-record-preview] > .aw-detail > .aw-empty';
  const eligible=host=>host.isConnected && host.matches(selector) && !host.parentElement.dataset.previewRecord && host.parentElement.getAttribute('aria-busy')!=='true';
  function kind(host){
    const path=location.pathname.toLowerCase();
    if(/\/factory(?:\/|$|-)/.test(path)) return map.factory;
    if(/ready[-_]to[-_]ship/.test(path)) return map.ready;
    const workspace=host.closest('.ar-workspace');
    if(workspace && map[workspace.dataset.kind]) return map[workspace.dataset.kind];
    if(path.includes('invoice')) return map.invoices;
    if(path.includes('ready')) return map.ready;
    if(path.includes('task')) return map.tasks;
    if(path.includes('operations')) return map.sales;
    return null; // Do not put generic artwork on unknown modules or workflow pages.
  }
  function paused(host,state){host.dataset.paused=String(document.hidden || !state.visible);}
  async function load(host,state){
    if(state.loaded || state.loading || !eligible(host) || !state.visible || document.hidden) return;
    state.loading=true;state.controller=new AbortController();
    try{
      let source=staticCache.get(state.key);
      if(!source){
        const url=new URL(state.key+'.svg',base);
        if(url.origin!==location.origin) throw Error('Static asset origin mismatch');
        const response=await fetch(url,{signal:state.controller.signal,credentials:'same-origin',redirect:'error',erpSkipLoading:true,headers:{Accept:'image/svg+xml'}});
        if(!response.ok || !(response.headers.get('content-type') || '').includes('svg')) throw Error('Illustration unavailable');
        source=await response.text();if(source.length>16000) throw Error('Illustration exceeds budget');staticCache.set(state.key,source);
      }
      if(!eligible(host) || hosts.get(host)!==state) return;
      const doc=new DOMParser().parseFromString(source,'image/svg+xml');const svg=doc.documentElement;
      if(svg.localName!=='svg' || doc.querySelector('parsererror,script,foreignObject,image,use,animate,animateTransform')) throw Error('Invalid illustration');
      // Packaged static SVG only. Reject event handlers or external references.
      for(const node of [svg,...svg.querySelectorAll('*')]) for(const attr of node.attributes) if(/^on/i.test(attr.name) || /href/i.test(attr.name)) throw Error('Unsafe illustration');
      const art=document.createElement('div');art.className='ae-art';art.setAttribute('aria-hidden','true');art.append(document.importNode(svg,true));host.prepend(art);state.loaded=true;
    }catch(error){ /* Decorative failures never replace useful text or trigger navigation/retry loops. */ }
    finally{state.loading=false;}
  }
  const io=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{for(const entry of entries){const state=hosts.get(entry.target);if(state){state.visible=entry.isIntersecting;paused(entry.target,state);if(state.visible)load(entry.target,state);}}},{threshold:0}):null;
  function scan(){
    for(const [host,state] of hosts){if(!eligible(host)){state.controller?.abort();io?.unobserve(host);hosts.delete(host);}}
    for(const host of main.querySelectorAll(selector)){
      if(hosts.has(host) || !eligible(host))continue;
      const selected=kind(host);if(!selected)continue;
      const [key,label]=selected;
      const state={key,label,visible:!io,loaded:false,loading:false,controller:null};hosts.set(host,state);
      host.classList.add('apex-empty-illustration');host.dataset.paused='true';host.replaceChildren();
      const title=document.createElement('strong');title.textContent='Select '+(/^[aeiou]/i.test(label)?'an ':'a ')+label;
      const text=document.createElement('p');text.textContent='Choose a record from the left to view its details.';host.append(title,text);
      if(io) io.observe(host);else{state.visible=Boolean(host.getClientRects().length);paused(host,state);load(host,state);}
    }
  }
  let queued=false;
  const observer=new MutationObserver(()=>{if(!queued){queued=true;queueMicrotask(()=>{queued=false;scan();});}});
  observer.observe(main,{childList:true,subtree:true});scan();
  document.addEventListener('visibilitychange',()=>{for(const [host,state] of hosts){paused(host,state);if(!document.hidden)load(host,state);}});
  window.addEventListener('pagehide',()=>{for(const [host,state] of hosts){state.controller?.abort();host.dataset.paused='true';}});
  window.addEventListener('pageshow',()=>{scan();for(const [host,state] of hosts){paused(host,state);load(host,state);}});
  window.ApexEmptyPreviews=Object.freeze({scan});
})();
