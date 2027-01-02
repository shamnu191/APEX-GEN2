/* Receipt groups in desktop Summary and the phone folio. */
(()=>{
'use strict';
const esc=v=>String(v??'').replace(/[&<>"']/g,k=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[k]));
const qty=v=>BigInt(v||'0').toLocaleString();
const date=v=>v?v.split('-').reverse().join('-'):'—';
const sessions=new WeakMap();
async function api(path,signal,data){
 const url=new URL(path,location.href);
 if(url.origin!==location.origin)throw Error('Check the receipt address.');
 const headers={Accept:'application/json'};
 if(data){headers['Content-Type']='application/json';headers['X-CSRFToken']=document.querySelector('meta[name="csrf-token"]').content;}
 const res=await fetch(url,{method:data?'POST':'GET',signal,headers,body:data&&JSON.stringify(data),redirect:'error',credentials:'same-origin',cache:'no-store',erpSkipLoading:true});
 if(!res.headers.get('content-type')?.includes('application/json'))throw Error('Open this item again to verify your access.');
 const body=await res.json();
 if(!res.ok||!body.ok)throw Error(body.message||'Unable to verify this receipt.');
 return body;
}
window.ApexFlavourGroups=function(host,initial,signal){
 sessions.get(host)?.abort();
 const context=new AbortController();sessions.set(host,context);
 const alive=()=>host.isConnected&&!context.signal.aborted;
 const opened=new Map();
 let dialog,seq=0,revision=0;
 const id='stockFlavour-'+initial.item_id;
 const fresh=()=>{const url=new URL(initial.stock_url,location.href);url.searchParams.set('_stock','0');return url;};
 signal?.addEventListener('abort',()=>context.abort(),{once:true});
 context.signal.addEventListener('abort',()=>dialog?.remove(),{once:true});
 host.classList.add('stock-flavours');
 // A group is a read model. Ask for a specific authorized source before
 // opening the existing review, which rechecks live positions on confirmation.
 async function choose(row,notice,area,link=row.sources_url){
   const turn=String(Number(area.dataset.turn||0)+1);
   area.dataset.turn=turn;
   area.textContent='Loading receipts…';
   try{
    const page=await api(link,context.signal);
    if(!alive()||!area.isConnected||area.dataset.turn!==turn)return;
    if(page.hierarchy!=='sources'||page.batch_id!==row.receipt_id)throw Error('Refresh the selected batch.');
    area.textContent='Select a receipt to review its locations and assign a flavour.';
    for(const source of page.rows){
     const button=document.createElement('button');
     button.id=id+'-source-'+source.receipt_id;
     button.type='button';button.className='btn btn-secondary';
     button.textContent=[source.source_code,source.received,qty(source.qty)+' '+source.stock_uom].filter(Boolean).join(' · ');
     button.onclick=()=>assign(source,notice);
     area.append(button);
    }
    pager(area,page,url=>choose(row,notice,area,url));
   }catch(e){if(alive()&&area.dataset.turn===turn)area.textContent=e.message;}
 }
 async function assign(row,notice){
   if(dialog)return;
   const pop=document.createElement('dialog');dialog=pop;pop.className='stock-assignment';pop.id=id+'-assign-'+row.receipt_id;
   pop.setAttribute('aria-label','Assign Flavour');pop.dataset.enterManaged='true';
   document.body.append(pop);
   pop.innerHTML='<h3>Assign Flavour</h3><p>Checking the receipt…</p><button type="button" class="btn btn-secondary">Cancel</button>';
   pop.querySelector('button').onclick=()=>pop.close();
   pop.onclose=()=>{pop.remove();if(dialog===pop)dialog=null;};
   pop.showModal();
   try{
    const info=await api(row.assign_url,context.signal);
    if(dialog!==pop||!alive()||info.receipt!==row.receipt_id){pop.close();return;}
    pop.innerHTML='<h3>Assign Flavour</h3><b>'+esc(info.item)+' · '+esc(info.code)+'</b><p>Batch '+esc(info.batch)+' · '+qty(info.quantity)+' '+esc(info.unit)+'</p>'+
      info.locations.map(x=>'<div class="fg-line"><span>'+esc(x.warehouse)+' · '+esc(x.location)+'</span><b>'+qty(x.quantity)+' '+esc(info.unit)+'</b></div>').join('')+
      '<label>Flavour<select id="'+pop.id+'-choice"><option value="">Select a flavour</option>'+info.flavours.map(f=>'<option value="'+esc(f.id)+'">'+esc(f.name)+' · '+esc(f.code)+'</option>').join('')+
      '</select></label><p role="alert"></p><footer><button type="button" class="btn btn-secondary">Cancel</button><button type="button" class="btn btn-primary" disabled>Confirm</button></footer>';
    const [cancel,save]=pop.querySelectorAll('button'),choice=pop.querySelector('select');
    choice.onchange=()=>save.disabled=!choice.value;cancel.onclick=()=>pop.close();choice.focus();
    save.onclick=async()=>{
      if(!choice.value||save.disabled)return;
      save.disabled=cancel.disabled=choice.disabled=true;pop.oncancel=e=>e.preventDefault();
      try{
       const result=await api(row.assign_url,context.signal,{flavour_id:choice.value,review:info.review});
       pop.close(); if(!alive())return;
       if(!opened.has(result.assigned))opened.set(result.assigned,null);await reload(true);
      }catch(e){pop.querySelector('[role=alert]').textContent=e.message;cancel.disabled=false;pop.oncancel=null;}
    };
   }catch(e){if(dialog===pop){notice.textContent=e.message;pop.close();}}
 }
 async function reload(saved){
  const stamp=++seq;
  try{
   const payload=await api(fresh(),context.signal);
   if(stamp===seq&&alive())draw(payload,saved);
  }catch(e){
   if(!alive())return;
   const banner=host.querySelector('[data-fg-status]');
   banner.textContent=(saved?'Flavour saved. ':'')+e.message+' ';
   const retry=document.createElement('button');retry.type='button';retry.className='btn btn-secondary';retry.textContent='Refresh stock';
   retry.onclick=()=>reload(saved);banner.append(retry);
  }
 }
 function draw(data,saved=false){
  revision++;
  const rev=revision;
  const scroll=[];
  if(saved) for(let p=host;p;p=p.parentElement||p.getRootNode().host)if(p.scrollTop)scroll.push([p,p.scrollTop]);
  function restore(){for(const [node,y] of scroll)node.scrollTop=y;}
  host.replaceChildren();
  const status=document.createElement('div');status.dataset.fgStatus='';status.setAttribute('role','status');
  status.textContent=saved?'Flavour assigned.':'';host.append(status);
  if(data.other_stock_units || data.item?.other_stock_units){
   const warning=document.createElement('small');
   warning.textContent='Same-name stock in other units is excluded.';
   host.append(warning);
  }
  for(const group of data.flavour_groups||[]){
   const section=document.createElement('details');section.id=id+'-'+group.id;
   section.innerHTML='<summary><span>'+esc(group.name)+(group.code?' · '+esc(group.code):'')+'</span><b>'+qty(group.quantity)+' '+esc(group.unit)+'</b></summary><div class="fg-batches"></div>';
   host.append(section);
   const area=section.lastElementChild;
   let latest=0,loaded=false,reading;
   async function load(url){
    const turn=++latest;reading?.abort();reading=new AbortController();
    area.textContent='Loading stock…';
    try{
     const result=await api(url,reading.signal);
     if(!alive()||rev!==revision||turn!==latest)return;
     if(result.item_id!==data.item_id||String(result.flavour_id)!==group.id)throw Error('The selected item changed.');
     loaded=true;opened.set(group.id,url);
     area.innerHTML=result.rows.map(r=>'<article id="'+section.id+'-receipt-'+esc(r.receipt_id)+'"><div class="fg-line"><b>'+esc(r.batch)+'</b><b>'+qty(r.qty)+' '+esc(r.stock_uom||group.unit)+'</b></div>'+
      '<small>MFG '+date(r.mfg_date)+' · EXP '+date(r.exp_date)+'</small>'+
      '<div class="fg-line"><span>Available '+qty(r.available_qty)+' · Held '+qty(r.held_stock)+(r.booked_qty!=null?' · Booked '+qty(r.booked_qty):'')+'</span>'+
      (r.assign_url||r.sources_url?'<button class="btn btn-secondary" id="'+section.id+'-assign-'+esc(r.receipt_id)+'" type="button" data-fg-assign>Assign Flavour</button>':'')+'</div>'+
      '<div data-fg-sources></div><details><summary>Locations · '+qty(r.location_count)+'</summary><div></div></details></article>').join('')||'<p>No matching batches.</p>';
     result.rows.forEach(r=>{
      const card=area.querySelector('#'+section.id+'-receipt-'+CSS.escape(r.receipt_id)),places=card.querySelector('details');
      const action=card.querySelector('[data-fg-assign]');if(action)action.onclick=()=>r.sources_url?choose(r,status,card.querySelector('[data-fg-sources]')):assign(r,status);
      let fetched=false;
      async function locations(link){
       const out=places.lastElementChild;out.textContent='Loading locations…';
       try{
        const rows=await api(link,context.signal);
        if(!alive()||rows.batch_id!==r.receipt_id||!places.isConnected)return;
        out.innerHTML=rows.rows.map(p=>'<div class="fg-line"><span>'+esc(p.warehouse)+' · '+esc(p.location)+'</span><b>'+qty(p.qty)+' '+esc(p.stock_uom||group.unit)+'</b></div><small>Available '+qty(p.available_qty)+' · Held '+qty(p.held_stock)+(p.booked_qty!=null?' · Booked '+qty(p.booked_qty):'')+'</small>').join('');
        pager(out,rows,locations);
       }catch(e){out.textContent=e.message;fetched=false;}
      }
      places.ontoggle=()=>{if(places.open&&!fetched){fetched=true;locations(r.locations_url);}};
     });
     pager(area,result,load);if(turn===1)restore();
    }catch(e){if(turn===latest)area.textContent=e.message;}
   }
   section.ontoggle=()=>{
    if(section.open){if(!loaded)load(opened.get(group.id)||group.url);else opened.set(group.id,opened.get(group.id)||group.url);}
    else {opened.delete(group.id);if(!loaded){latest++;reading?.abort();}}
   };
   if(opened.has(group.id))section.open=true;
  }
  restore();
 }
 function pager(node,view,move){
  if(view.pages<2)return;
  const nav=document.createElement('div');nav.className='fg-line';
  for(const [caption,url] of [['Previous',view.previous_url],['Next',view.next_url]]){
   const b=document.createElement('button');b.type='button';b.className='btn btn-secondary';b.disabled=!url;b.textContent=caption;
   b.onclick=()=>move(url);nav.append(b);if(caption==='Previous')nav.append(' '+view.page+' / '+view.pages+' ');
  }
  node.append(nav);
 }
 draw(initial);
};
})();
