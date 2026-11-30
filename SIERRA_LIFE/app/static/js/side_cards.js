/* Authorized records remain the source of card values. Preferences store presentation only. */
(() => {
  'use strict';
  const configs=new WeakMap(),records=new WeakMap();
  const text=e=>{if(!e)return '';const walk=e.ownerDocument.createTreeWalker(e,NodeFilter.SHOW_TEXT),parts=[];let n;while((n=walk.nextNode())){const t=n.textContent.replace(/\s+/g,' ').trim();if(t)parts.push(t);}return parts.join(' ');};
  const present=v=>v!==null&&v!==undefined&&String(v).trim()!=='';
  const primary=e=>text(e?.querySelector('.cell-primary,.reference-chip,strong,.table-clamp')||e);
  function readConfig(doc){const el=doc.querySelector('#sideCardConfiguration');if(!el)return null;if(!configs.has(el)){try{configs.set(el,JSON.parse(el.textContent));}catch{return null;}}return configs.get(el);}
  function tableRecords(source,config){
    const header=[...source.querySelectorAll('thead tr')].find(r=>r.querySelector('th[data-layout-column]')&&!r.querySelector('input,select'))||source.tHead?.rows[0];
    const heads=[...(header?.cells||[])].map((h,i)=>({key:h.dataset.layoutColumn||String(i),label:text(h)}));
    return [...(source.tBodies[0]?.rows||[])].filter(r=>r.cells.length===heads.length&&!r.hidden&&!r.querySelector('.empty-state')).map(row=>{
      const fields={};heads.forEach((h,i)=>{const node=[...row.cells].find(c=>c.dataset.layoutColumn===h.key)||row.cells[i];fields[h.key]={label:h.label,node,value:text(node)};});
      let extra={};try{extra=JSON.parse(row.dataset.cardValues||'{}');}catch{}
      const val=k=>{if(Object.hasOwn(extra,k))return extra[k];if(k==='movement_amount'){const input=primary(fields.qty_in?.node),output=primary(fields.qty_out?.node);return input&&input!=='—'&&input!=='0'?`+${input}`:output&&output!=='—'&&output!=='0'?`−${output}`:primary(fields.move_qty?.node)||'0';}return primary(fields[k]?.node);};
      const badge=fields[config.status]?.node.querySelector('.status-badge,.whh-status,.movement-state-badge')||fields[config.status]?.node;
      const classes=(badge?.className||'').split(/\s+/).filter(c=>/^(status-|aw-|whh-status|movement-state-badge)/.test(c)||['active','warning','inactive','success','danger','neutral'].includes(c));
      return {row,fields,val,status:badge,statusText:text(badge),statusClass:classes.join(' '),ref:val(config.queue[0])};
    });
  }
  function nativeRecords(root){return [...root.querySelectorAll('[data-card-values]')].flatMap(element=>{
    try{
      const values=JSON.parse(element.dataset.cardValues),titles=JSON.parse(element.dataset.cardTitles||'{}');
      const badge=element.querySelector('.sc-status,.wf-badge,.aw-badge,.osh-badge,.sc-card-alert');
      return [{element,val:k=>values[k],title:k=>titles[k]??values[k],statusText:element.dataset.cardStatus??text(badge),statusValue:badge?.dataset.status,statusClass:badge?.className||''}];
    }catch{return [];}
  });}
  function targets(){const main=document.getElementById('apexMainContent')||document;const split=main.querySelector('.aw-split,.wf-grid,.osh-list-layout,.ar-split');const list=split?.querySelector('.aw-index>.aw-card-list,.wf-queue,.sc-native-list,.ar-list');return {split,list};}
  const validWidths=(values,count=values?.length)=>Array.isArray(values)&&values.length===count&&Number.isInteger(count)&&count>=1&&count<=10&&values.every(v=>Number.isInteger(v)&&v>=30&&v<=360);
  const normalizedWidths=c=>validWidths(c.column_widths,c.fields.length)?c.column_widths:c.fields.map((_,i)=>i?100:140);
  function apply(split,list,config,hasStatus=true){
    if(config.left_percent){split.style.setProperty('--sc-left',config.left_percent+'%');split.classList.add('sc-personal-split');}
    else{split.style.removeProperty('--sc-left');split.classList.remove('sc-personal-split');}
    split.classList.add('sc-split');list.classList.add('sc-list','sc-asn-list');list.dataset.hasStatus=String(hasStatus);
  }
  function number(v){const value=String(v);const match=/^(-?)(\d+)(\.\d+)?$/.exec(value);return match?match[1]+BigInt(match[2]).toLocaleString('en-US')+(match[3]||''):value;}
  function value(record,key,config){
    const raw=record.val(key);if(!present(raw))return key==='delivery_date'&&config.layout==='asn'?'Not Scheduled':'—';
    const format=config.fields_available?.find(f=>f.id===key)?.format;
    if(format==='date'||key==='delivery_date'){
      const match=/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(raw));
      if(match)return new Intl.DateTimeFormat('en-GB',{day:'2-digit',month:'short',year:'numeric',timeZone:'UTC'}).format(new Date(Date.UTC(+match[1],+match[2]-1,+match[3])));
    }
    if(config.layout==='asn'&&key==='item_count')return number(raw)+(String(raw)==='1'?' item':' items');
    const label=config.layout==='asn'?{asn_qty:'ASN Qty',booked:'Booked',allocated:'Allocated',unallocated:'Unallocated'}[key]:config.value_labels?.[key];
    const shown=format==='number'||format==='money'?number(raw):String(raw);
    return label?label+' '+shown:shown;
  }
  function render(record,config,element=document.createElement('button')){
    records.set(element,record);element.classList.add('sc-record','sc-asn-card');if(element.tagName==='BUTTON')element.type='button';
    const viewport=document.createElement('span');viewport.className='sc-fields-viewport';
    const info=document.createElement('span');info.className='sc-asn-info';
    const widths=normalizedWidths(config);
    config.fields.forEach((key,index)=>{
      const field=document.createElement('span');field.dataset.cardField=key;field.className='sc-asn-field'+(index===0?' sc-asn-reference':'');field.style.setProperty('--sc-field-width',widths[index]+'px');
      const shown=value(record,key,config),label=config.fields_available?.find(f=>f.id===key)?.label||key;
      field.title=label+': '+(record.title?.(key)??shown);
      const content=document.createElement('span');content.textContent=shown;
      if(config.layout==='asn'&&key===config.reference&&!/^asn(?:[\s-]|$)/i.test(shown))content.textContent='ASN '+shown;
      if(key==='delivery_date'){
        const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');icon.classList.add('sc-calendar');
        const path=document.createElementNS(icon.namespaceURI,'path');path.setAttribute('d','M8 2v4m8-4v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zm2 10h2m4 0h2m-8 4h2m4 0h2');icon.append(path);field.append(icon);
      }
      field.append(content);info.append(field);
    });
    viewport.append(info);element.replaceChildren(viewport);
    if(record.statusText){const badge=document.createElement('span');badge.className='sc-status '+(record.statusClass||'wf-badge');badge.dataset.status=record.statusValue||record.statusText;badge.textContent=record.statusText;badge.title=record.statusText;element.append(badge);}
    element.setAttribute('aria-label',[...config.fields.map(key=>value(record,key,config)),record.statusText].filter(Boolean).join(', '));
    scheduleScroll();return element;
  }
  // One horizontal scrollbar controls the information columns across the queue.
  // The status track and vertical queue position never scroll horizontally.
  const scrollers=new WeakMap();let scrollFrame=0,activeList=null;
  function scheduleScroll(){if(!scrollFrame)scrollFrame=requestAnimationFrame(()=>{scrollFrame=0;setupScroll();});}
  function setupScroll(){
    const {list}=targets();
    if(activeList&&activeList!==list){const old=scrollers.get(activeList);old?.observer?.disconnect();old?.rail.remove();}
    activeList=list;if(!list)return;
    let state=scrollers.get(list);
    if(!state){
      const rail=document.createElement('div');rail.className='sc-horizontal';rail.tabIndex=0;rail.setAttribute('role','region');rail.setAttribute('aria-label','Scroll card information horizontally');
      const track=document.createElement('div');track.className='sc-horizontal-track';rail.append(track);list.after(rail);
      state={rail,track,offset:0};scrollers.set(list,state);
      const move=()=>{state.offset=rail.scrollLeft;list.querySelectorAll('.sc-fields-viewport').forEach(e=>{e.scrollLeft=state.offset;});};
      rail.addEventListener('scroll',move,{passive:true});
      list.addEventListener('wheel',event=>{
        const dx=event.shiftKey?(event.deltaY||event.deltaX):event.deltaX;
        if(!dx||rail.hidden||(!event.shiftKey&&Math.abs(dx)<=Math.abs(event.deltaY)))return;
        const next=Math.max(0,Math.min(rail.scrollWidth-rail.clientWidth,state.offset+dx*(event.deltaMode===1?16:event.deltaMode===2?rail.clientWidth:1)));
        if(next!==state.offset){rail.scrollLeft=next;move();event.preventDefault();}
      },{passive:false});
      rail.addEventListener('keydown',event=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
        event.preventDefault();rail.scrollLeft=event.key==='Home'?0:event.key==='End'?rail.scrollWidth:state.offset+(event.key==='ArrowRight'?60:-60);move();
      });
      state.observer=new ResizeObserver(scheduleScroll);state.observer.observe(list);
    }
    const viewport=list.querySelector('.sc-fields-viewport'),{rail,track}=state;
    if(!rail.isConnected)list.after(rail);
    const width=viewport?.clientWidth||0,total=viewport?.scrollWidth||0;
    const visible=width>0&&total>width+1;rail.hidden=!visible;
    if(visible){
      const parent=rail.parentElement.getBoundingClientRect(),rect=viewport.getBoundingClientRect();
      rail.style.width=width+'px';rail.style.marginLeft=Math.max(0,rect.left-parent.left)+'px';track.style.width=total+'px';
    }
    state.offset=Math.max(0,Math.min(state.offset,Math.max(0,total-width)));rail.scrollLeft=state.offset;
    list.querySelectorAll('.sc-fields-viewport').forEach(e=>{e.scrollLeft=state.offset;});
  }

  function init(){const config=readConfig(document);if(!config)return;const {split,list}=targets();if(!list)return;const fresh=nativeRecords(list);apply(split,list,config,fresh.some(r=>r.statusText)||list.dataset.hasStatus==='true');fresh.forEach(r=>render(r,config,r.element));document.dispatchEvent(new Event('apex:side-cards-ready'));}
  function refresh(settings){const config=readConfig(document);if(!config)return;Object.assign(config,settings);const {split,list}=targets();if(!list)return;const scroll=list.scrollTop;const children=[...list.children].filter(e=>records.has(e));apply(split,list,config,children.some(e=>records.get(e).statusText));children.forEach(e=>render(records.get(e),config,e));list.scrollTop=scroll;scheduleScroll();}
  window.ApexSideCards={apply,render,tableRecords,nativeRecords,readConfig,validWidths,normalizedWidths,refresh,targets,value};
  for(const event of ['apex:results-updated','apex:queue-ready','apex:invoice-results-updated'])document.addEventListener(event,init);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
