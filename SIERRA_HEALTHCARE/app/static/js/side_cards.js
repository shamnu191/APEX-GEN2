/* Display-only compact queue labels. Canonical statuses remain available to
   assistive users, tooltips and the existing source records. */
(() => {
  'use strict';
  if(window.ApexCompactStatus)return;
  const selector='.sc-record > .sc-status,.schedule-record .schedule-status,.ar-record > .ar-pill,.aw-record > .aw-badge,.wf-card > .wf-badge,.osh-queue-card .osh-badge';
  const states=new WeakMap(),cards=new Map(),pending=new Set();
  const canvas=document.createElement('canvas'),context=canvas.getContext('2d');
  let frame=0;
  const label=value=>String(value??'').replace(/\s+/g,' ').trim();
  const labels=new Map(Object.entries({
    'pending warehouse review':'Warehouse Review','awaiting warehouse review':'Warehouse Review',
    'pending warehouse revision':'Warehouse Revision','awaiting warehouse revision':'Warehouse Revision',
    'pending warehouse response':'Warehouse Response','awaiting warehouse response':'Warehouse Response',
    'pending warehouse approval':'Warehouse Approval','awaiting warehouse approval':'Warehouse Approval',
    'awaiting supplier confirmation':'Waiting Confirmation','pending supplier confirmation':'Waiting Confirmation',
    'pending factory confirmation':'Factory Confirmation','awaiting factory confirmation':'Factory Confirmation',
    'awaiting requester decision':'Requester Decision','pending requester decision':'Requester Decision',
    'partially received':'Partial Receipt','partially confirmed':'Partial Confirmation',
    'partially returned':'Partial Return','pending delivery request approval':'Request Approval',
    'awaiting sales approval':'Sales Approval','awaiting factory review':'Factory Review',
    'awaiting requester confirmation':'Requester Confirmation','waiting for factory response':'Factory Response',
    'awaiting internal resubmission':'Awaiting Resubmission',
    'factory response changes requested':'Factory Changes Requested',
    'awaiting warehouse arrival':'Awaiting WH Arrival','arrived in warehouse':'Arrived in WH',
    'received in warehouse':'Received in WH','rejected by warehouse':'Rejected by WH'
  }));
  const compact=value=>{const full=label(value);return labels.get(full.toLowerCase())||full;};
  const abbreviate=value=>value.replace(/\bWarehouse\b/gi,'WH').replace(/\bConfirmation\b/gi,'Conf.').replace(/\bDepartment\b/gi,'Dept.').replace(/\bQuantity\b/gi,'Qty.');
  function balanced(value,measure){
    const words=value.split(' ');let best={lines:[value],width:measure(value)};
    if(words.length<2)return best;
    for(let i=1;i<words.length;i++){
      const lines=[words.slice(0,i).join(' '),words.slice(i).join(' ')],widths=lines.map(measure),width=Math.max(...widths);
      const score=width+Math.abs(widths[0]-widths[1])*.08;
      if(best.score===undefined||score<best.score)best={lines,width,score};
    }
    return best;
  }
  function clipped(value,width,measure){
    if(measure(value)<=width)return value;
    let end=value.length;while(end>1&&measure(value.slice(0,end)+'…')>width)end--;
    return value.slice(0,end).trimEnd()+'…';
  }
  const observer=typeof ResizeObserver==='function'?new ResizeObserver(entries=>{
    for(const {target} of entries){
      if(!target.isConnected){observer.unobserve(target);for(const node of cards.get(target)||[])pending.delete(node);cards.delete(target);continue;}
      for(const node of cards.get(target)||[])if(node.isConnected)pending.add(node);
    }
    schedule();
  }):null;
  function schedule(){if(!frame&&pending.size)frame=requestAnimationFrame(fit);}
  function fit(){
    frame=0;const batch=[...pending].filter(node=>node.isConnected&&states.has(node));pending.clear();
    // Each badge keeps its intrinsic compact size. The queue separately reserves
    // the largest of these sizes so every information column stays aligned.
    const fitted=[];
    for(const node of batch){
      const state=states.get(node),card=state.card;if(!card?.clientWidth)continue;
      const style=getComputedStyle(node),chrome=parseFloat(style.paddingLeft)+parseFloat(style.paddingRight)+parseFloat(style.borderLeftWidth)+parseFloat(style.borderRightWidth);
      context.font=style.font||`${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      const spacing=parseFloat(style.letterSpacing)||0,measure=text=>context.measureText(text).width+Math.max(0,text.length-1)*spacing;
      const cap=Math.min(120,Math.max(84,card.clientWidth*.27)),room=cap-chrome-2;
      // Delivery Schedule keeps its canonical display wording across all lifecycle tabs.
      const scheduleLabel=node.matches('.schedule-record .schedule-status')&&node.closest('#deliverySchedule');
      let shown=scheduleLabel?state.full:compact(state.full),result={lines:[shown],width:measure(shown)};
      if(result.width+chrome>78){
        result=balanced(shown,measure);
        if(result.width>room){shown=abbreviate(shown);result=balanced(shown,measure);}
      }
      const lines=result.lines.map(line=>clipped(line,room,measure)),width=Math.ceil(Math.max(...lines.map(measure))+chrome+2);
      fitted.push({node,state,shown:lines.join('\n'),width:Math.min(cap,width)});
    }
    for(const {node,state,shown,width} of fitted){
      state.shown=label(shown);if(node.textContent!==shown)node.textContent=shown;
      const size=width+'px';if(node.style.getPropertyValue('--sc-status-limit')!==size)node.style.setProperty('--sc-status-limit',size);
    }
    if(fitted.length)window.ApexSideCards?.reflow();
  }
  function set(node,full){
    if(!node?.matches(selector))return;
    const previous=states.get(node),current=label(node.textContent);
    full=label(full??(previous&&current===previous.shown?previous.full:current));if(!full)return;
    const card=node.closest('.sc-record,.schedule-record,.ar-record,.aw-record,.wf-card,.osh-queue-card');
    const state={full,shown:current,card};states.set(node,state);
    node.classList.add('apex-compact-status');node.dataset.fullStatus=full;node.title=full;node.setAttribute('aria-label',full);
    if(card){
      const oldDescription=card.dataset.compactStatusDescription;
      if(!card.hasAttribute('aria-description')||card.getAttribute('aria-description')===oldDescription){const description='Status: '+full;card.setAttribute('aria-description',description);card.dataset.compactStatusDescription=description;}
      if(previous?.full){const aria=card.getAttribute('aria-label');if(aria?.endsWith(previous.full))card.setAttribute('aria-label',aria.slice(0,-previous.full.length)+full);}
      let badges=cards.get(card);if(!badges){badges=new Set();cards.set(card,badges);observer?.observe(card);}badges.add(node);
    }
    pending.add(node);schedule();
  }
  function scan(root=document){if(root.nodeType!==1&&root.nodeType!==9)return;if(root.matches?.(selector))set(root);for(const node of root.querySelectorAll(selector))set(node);}
  function start(){
    scan();
    new MutationObserver(mutations=>{
      let removed=false;
      for(const mutation of mutations){
        const target=mutation.target.nodeType===1?mutation.target:mutation.target.parentElement;
        if(target?.matches(selector)){const state=states.get(target),current=label(target.textContent);if(!state||current!==state.shown)set(target,current);}
        for(const node of mutation.addedNodes)if(node.nodeType===1)scan(node);
        removed||=mutation.removedNodes.length>0;
      }
      if(removed){
        let detached=false;
        for(const [card,badges] of cards){
          if(!card.isConnected){observer?.unobserve(card);for(const node of badges)pending.delete(node);cards.delete(card);detached=true;continue;}
          for(const node of badges)if(!node.isConnected){badges.delete(node);pending.delete(node);}
        }
        if(detached)window.ApexSideCards?.reflow();
      }
    }).observe(document.body,{childList:true,subtree:true,characterData:true});
    const refit=()=>{for(const badges of cards.values())for(const node of badges)pending.add(node);schedule();};
    if(!observer)window.addEventListener('resize',refit,{passive:true});
    document.fonts?.ready.then(refit);
  }
  window.ApexCompactStatus=Object.freeze({set,scan,compact});
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();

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
      return [{element,val:k=>values[k],title:k=>titles[k]??values[k],statusText:element.dataset.cardStatus??badge?.dataset.fullStatus??text(badge),statusValue:badge?.dataset.status,statusClass:badge?.className||''}];
    }catch{return [];}
  });}
  function targets(){const main=document.getElementById('apexMainContent')||document;const split=main.querySelector('.aw-split,.wf-grid,.osh-list-layout,.ar-split');const list=split?.querySelector('.aw-index>.aw-card-list,.wf-queue,.sc-native-list,.ar-list');return {split,list};}
  const validWidths=(values,count=values?.length)=>Array.isArray(values)&&values.length===count&&Number.isInteger(count)&&count>=1&&count<=10&&values.every(v=>Number.isInteger(v)&&v>=30&&v<=360);
  const normalizedWidths=c=>validWidths(c.column_widths,c.fields.length)?c.column_widths:c.fields.map((_,i)=>i?100:140);
  function apply(split,list,config,hasStatus=true){
    if(config.left_percent){split.style.setProperty('--sc-left',config.left_percent+'%');split.classList.add('sc-personal-split');}
    else{split.style.removeProperty('--sc-left');split.classList.remove('sc-personal-split');}
    split.classList.add('sc-split');list.classList.add('sc-list','sc-asn-list');list.dataset.hasStatus=String(hasStatus);
    registerQueue(list);scheduleScroll();
  }
  function number(v){const value=String(v);const match=/^(-?)(\d+)(\.\d+)?$/.exec(value);return match?match[1]+BigInt(match[2]).toLocaleString('en-US')+(match[3]||''):value;}
  function value(record,key,config){
    const raw=record.val(key);if(!present(raw))return key==='delivery_date'&&config.layout==='asn'?'Not Scheduled':'—';
    const format=config.fields_available?.find(f=>f.id===key)?.format;
    if(format==='date'||key==='delivery_date'){
      const match=/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(raw));
      if(match)return window.ApexDates?.format(raw)||raw;
    }
    if(config.layout==='asn'&&key==='item_count')return number(raw)+(String(raw)==='1'?' item':' items');
    const label=config.layout==='asn'?{asn_qty:'ASN Qty',booked:'Booked',allocated:'Allocated',unallocated:'Unallocated'}[key]:config.value_labels?.[key];
    const shown=format==='number'||format==='money'?number(raw):String(raw);
    return label?label+' '+shown:shown;
  }
  // Saved widths remain preferences. One effective grid belongs to the queue,
  // including its status track, padding and readable column minima. Resizing
  // never writes a preference, changes a source record or sends a request.
  const fieldLayouts=new WeakMap(),measureCanvas=document.createElement('canvas'),measureContext=measureCanvas.getContext('2d');
  function fieldKind(key,format,shown,config){
    if(format==='date'||key==='delivery_date'||(/(?:date|eta|etd|exp|mfg|arrival)$/.test(key)&&/\d/.test(shown)))return 'date';
    if(format==='number'||format==='money'||/^[-+−]?[\d,]+(?:\.\d+)?$/.test(shown)||(/(?:qty|quantity|count|amount|value|products|line_number)/.test(key)&&/\d/.test(shown)))return 'number';
    if(key===config.reference||/(?:reference|(?:^|_)(?:ref|refs|code|nupco)$|^(?:po|asn|drq|shipment|inventory|holding|receipt|booking)(?:_|$))/.test(key))return 'reference';
    return 'text';
  }
  function shortDate(shown){
    return window.ApexDates?.display(String(shown))||shown;
  }
  function shortNumber(shown,key,config){
    const count=/^([-+−]?[\d,]+(?:\.\d+)?)\s+(?:products?|items?|lines?)$/i.exec(shown);
    if(count&&/(?:products|items|count|lines)/.test(key))return count[1];
    const prefix=config.value_labels?.[key]||(config.layout==='asn'?{asn_qty:'ASN Qty',booked:'Booked',allocated:'Allocated',unallocated:'Unallocated'}[key]:null);
    if(prefix&&shown.startsWith(prefix+' ')){const quantity=shown.slice(prefix.length+1);if(/^[-+−]?[\d,]+(?:\.\d+)?$/.test(quantity))return quantity;}
    return shown;
  }
  function fitFields(list){
    const cards=[...list.querySelectorAll(':scope > .sc-record')].filter(card=>card.getBoundingClientRect().width>0);
    const first=cards[0];if(!first)return;
    const rows=cards.map(card=>[...card.querySelectorAll('.sc-asn-field')].map(field=>({field,meta:fieldLayouts.get(field)})));
    const count=rows[0].length;if(!count||rows.some(row=>row.length!==count||row.some(cell=>!cell.meta)))return;
    const style=getComputedStyle(first),family=style.fontFamily;
    const statusWidth=list.dataset.hasStatus==='false'?0:Math.ceil(Math.max(0,...cards.map(card=>card.querySelector(':scope > .sc-status')?.getBoundingClientRect().width||0)));
    const gap=statusWidth?6:0;
    const available=first.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight)-statusWidth-gap;
    if(available<=0)return;
    const calculate=(padding,fontSize)=>Array.from({length:count},(_,index)=>{
      const cells=rows.map(row=>row[index]),preferred=cells[0].meta.preferred;
      // A missing value does not alter the numeric column's shared padding.
      const numeric=cells.every(({meta})=>meta.kind==='number'||meta.full==='—');
      const fieldPadding=numeric&&preferred<=50?Math.min(4,padding):padding;
      measureContext.font=`${index===0?700:400} ${fontSize}px ${family}`;
      const measured=new Map(),measure=value=>{if(!measured.has(value))measured.set(value,Math.ceil(measureContext.measureText(value).width)+2);return measured.get(value);};
      let minimum=30;
      const values=cells.map(({field,meta})=>{
        const chrome=(index?fieldPadding+1:0)+(index<count-1?fieldPadding:0)+(meta.icon?17:0);
        const full=measure(meta.full)+chrome,short=measure(meta.short)+chrome;
        const protectedValue=meta.kind==='date'||meta.kind==='number';
        const needed=protectedValue?Math.max(30,short):Math.min(preferred,Math.max(30,Math.min(full,meta.kind==='reference'?84:48)));
        minimum=Math.max(minimum,needed);return {field,meta,full,protectedValue};
      });
      return {values,minimum,preferred:Math.max(preferred,minimum),fieldPadding};
    });
    let padding=8,fontSize=11,columns=calculate(padding,fontSize);
    const total=key=>columns.reduce((sum,column)=>sum+column[key],0);
    if(total('preferred')>available){padding=4;columns=calculate(padding,fontSize);}
    if(total('minimum')>available){fontSize=10.5;columns=calculate(padding,fontSize);}
    const minimum=total('minimum'),preferred=total('preferred');
    const ratio=preferred>available&&preferred>minimum?Math.max(0,(available-minimum)/(preferred-minimum)):1;
    for(const column of columns)column.width=column.minimum+(column.preferred-column.minimum)*ratio;
    // On the default allocation card the receipt and quantity fit their
    // values. The remaining space belongs to the name. Saved widths win.
    const settings=rows[0][0].meta.config;
    if(list.closest('.ar-workspace[data-kind="allocation"]')){
      const defaultFields=!settings.version&&settings.fields.join(',')==='receipt,item,good_qty';
      if(defaultFields){
        columns[0].width=columns[0].minimum+6;
        columns[2].width=columns[2].minimum+4;
        columns[1].width=Math.max(columns[1].minimum,available-columns[0].width-columns[2].width);
      }
      // Wrap the name onto its own line when the three columns no longer fit.
      list.toggleAttribute('data-wrap-allocation',defaultFields&&columns[1].width<114);
    }
    // All rows inherit exactly the same tracks. Only the text inside a track
    // may use a short date/count label; that choice cannot move a separator.
    setStyle(list,'--sc-status-track',statusWidth+'px');setStyle(list,'--sc-card-gap',gap+'px');
    setStyle(list,'--sc-field-padding',padding+'px');setStyle(list,'--sc-card-font',fontSize+'px');
    setStyle(list,'--sc-field-columns',columns.map(column=>column.width.toFixed(2)+'px').join(' '));
    for(const column of columns)for(const {field,meta,full,protectedValue} of column.values){
      setStyle(field,'--sc-own-field-padding',column.fieldPadding+'px');
      const shown=protectedValue&&column.width+.5<full?meta.short:meta.full;
      meta.shown=shown;if(meta.content.textContent!==shown)meta.content.textContent=shown;
    }
  }
  function setStyle(node,key,value){if(node.style.getPropertyValue(key)!==value)node.style.setProperty(key,value);}

  function render(record,config,element=document.createElement('button')){
    records.set(element,record);element.classList.add('sc-record','sc-asn-card');if(element.tagName==='BUTTON')element.type='button';
    const viewport=document.createElement('span');viewport.className='sc-fields-viewport';
    const info=document.createElement('span');info.className='sc-asn-info';
    const widths=normalizedWidths(config);
    info.style.setProperty('--sc-preferred-columns',widths.map(width=>width+'px').join(' '));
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
      const format=config.fields_available?.find(f=>f.id===key)?.format,kind=fieldKind(key,format,content.textContent,config);
      field.dataset.cardKind=kind;
      const short=kind==='date'?shortDate(content.textContent):kind==='number'?shortNumber(content.textContent,key,config):content.textContent;
      fieldLayouts.set(field,{content,key,format,config,label,title:field.title,full:content.textContent,shown:content.textContent,short,kind,preferred:widths[index],icon:key==='delivery_date'});
      field.append(content);info.append(field);
    });
    viewport.append(info);element.replaceChildren(viewport);
    if(record.statusText){const badge=document.createElement('span');badge.className='sc-status '+(record.statusClass||'wf-badge');badge.dataset.status=record.statusValue||record.statusText;badge.textContent=record.statusText;badge.title=record.statusText;element.append(badge);window.ApexCompactStatus.set(badge,record.statusText);}
    // Keep the user's chosen fields, column widths and order. A saved allocation
    // layout may omit one or more pieces of the receipt's identifying details.
    const identity=[];
    const facility=record.row?.querySelector('[data-drq-facility]');
    element.classList.toggle('sc-request-facility',!!facility);
    if(facility){
      // Keep the caption out of the user's horizontally scrolling columns.
      // On touch layouts it belongs directly after the wrapping reference field.
      const caption=document.createElement('span');
      caption.className='sc-facility-caption';
      caption.title=facility.title;
      const name=document.createElement('span');
      name.textContent=facility.dataset.drqFacility;
      caption.append(name);
      if(Number(facility.dataset.more)>0){
        const more=document.createElement('span');more.className='sc-facility-more';
        more.textContent='+'+facility.dataset.more+' more';caption.append(more);
      }
      identity.push(facility.title);
      const ref=info.querySelector('[data-card-field=request_ref],[data-card-field=drq_number]');
      if(ref){
        ref.classList.add('sc-request-number');
        ref.after(caption.cloneNode(true));
      }
      element.append(caption);
    }
    if(record.row?.dataset?.allocationLine){
      element.id='pendingAllocationCard-'+record.row.dataset.allocationLine;
      for(const key of ['item','receipt','good_qty']){
        if(!config.fields.includes(key))identity.push(value(record,key,config));
      }
      if(identity.length){
        const line=document.createElement('span');line.className='sc-allocation-identity';
        line.textContent=identity.join(' · ');element.append(line);
      }
    }
    element.setAttribute('aria-label',[...config.fields.map(key=>value(record,key,config)),...identity,record.statusText].filter(Boolean).join(', '));
    element.dataset.cardReady='true';scheduleScroll();return element;
  }
  // One horizontal scrollbar controls the information columns across the queue.
  // The status track and vertical queue position never scroll horizontally.
  const queues=new Map(),pendingQueues=new Set();let scrollFrame=0;
  function scheduleScroll(list){
    if(list instanceof Element&&queues.has(list))pendingQueues.add(list);
    else for(const queue of queues.keys())pendingQueues.add(queue);
    if(!scrollFrame&&pendingQueues.size)scrollFrame=requestAnimationFrame(()=>{
      scrollFrame=0;const batch=[...pendingQueues];pendingQueues.clear();
      for(const queue of batch){
        const state=queues.get(queue);if(!state)continue;
        if(!queue.isConnected){state.resize?.disconnect();state.mutations.disconnect();queue.removeEventListener('wheel',state.wheel);state.rail.remove();queues.delete(queue);continue;}
        setupScroll(queue,state);
      }
    });
  }
  function registerQueue(list){
    if(!queues.has(list)){
      const rail=document.createElement('div');rail.className='sc-horizontal';rail.tabIndex=0;rail.setAttribute('role','region');rail.setAttribute('aria-label','Scroll card information horizontally');
      const track=document.createElement('div');track.className='sc-horizontal-track';rail.append(track);list.after(rail);
      rail.hidden=true;const state={rail,track,offset:0};queues.set(list,state);
      const move=()=>{state.offset=rail.scrollLeft;list.querySelectorAll('.sc-fields-viewport').forEach(e=>{e.scrollLeft=state.offset;});};
      rail.addEventListener('scroll',move,{passive:true});
      state.wheel=event=>{
        const dx=event.shiftKey?(event.deltaY||event.deltaX):event.deltaX;
        if(!dx||rail.hidden||(!event.shiftKey&&Math.abs(dx)<=Math.abs(event.deltaY)))return;
        const next=Math.max(0,Math.min(rail.scrollWidth-rail.clientWidth,state.offset+dx*(event.deltaMode===1?16:event.deltaMode===2?rail.clientWidth:1)));
        if(next!==state.offset){rail.scrollLeft=next;move();event.preventDefault();}
      };list.addEventListener('wheel',state.wheel,{passive:false});
      rail.addEventListener('keydown',event=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
        event.preventDefault();rail.scrollLeft=event.key==='Home'?0:event.key==='End'?rail.scrollWidth:state.offset+(event.key==='ArrowRight'?60:-60);move();
      });
      if(typeof ResizeObserver==='function'){state.resize=new ResizeObserver(()=>scheduleScroll(list));state.resize.observe(list);}
      state.mutations=new MutationObserver(changes=>{
        // Ignore our own compact field text and all computed style writes.
        // New/removed records, source text and badge updates reflow the queue
        // together, coalesced to one requestAnimationFrame.
        let changed=false;
        for(const change of changes){
          const target=change.target.nodeType===1?change.target:change.target.parentElement;
          const field=target?.closest('.sc-asn-field'),meta=field&&fieldLayouts.get(field);
          if(!meta){changed=true;continue;}
          const current=meta.content.textContent;if(current===meta.shown)continue;
          // Support a source updating the rendered value directly as well as
          // replacing the record through render(). Never restore stale text.
          meta.full=current;meta.shown=current;meta.kind=fieldKind(meta.key,meta.format,current,meta.config);
          meta.short=meta.kind==='date'?shortDate(current):meta.kind==='number'?shortNumber(current,meta.key,meta.config):current;
          field.dataset.cardKind=meta.kind;
          if(field.title===meta.title)field.title=meta.label+': '+current;
          meta.title=field.title;
          const card=field.closest('.sc-record');
          if(card)card.setAttribute('aria-label',[...card.querySelectorAll('.sc-asn-field')].map(node=>fieldLayouts.get(node)?.full||text(node)).concat(card.querySelector('.sc-status')?.dataset.fullStatus||'').filter(Boolean).join(', '));
          changed=true;
        }
        if(changed)scheduleScroll(list);
      });
      state.mutations.observe(list,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['class','data-full-status','data-has-status','hidden']});
    }
  }
  function setupScroll(list,state){
    fitFields(list);
    const viewports=[...list.querySelectorAll('.sc-fields-viewport')].filter(node=>node.clientWidth>0),viewport=viewports[0],{rail,track}=state;
    if(!rail.isConnected)list.after(rail);
    const widths=viewports.map(node=>node.clientWidth).filter(Boolean),width=widths.length?Math.min(...widths):0;
    const overflow=Math.max(0,...viewports.map(node=>node.scrollWidth-node.clientWidth)),total=width+overflow;
    const visible=width>0&&total>width+1;rail.hidden=!visible;
    if(visible){
      const parent=rail.parentElement.getBoundingClientRect(),rect=viewport.getBoundingClientRect();
      rail.style.width=width+'px';rail.style.marginLeft=Math.max(0,rect.left-parent.left)+'px';track.style.width=total+'px';
    }
    state.offset=Math.max(0,Math.min(state.offset,Math.max(0,total-width)));rail.scrollLeft=state.offset;
    viewports.forEach(e=>{e.scrollLeft=state.offset;});
  }

  function init(){const config=readConfig(document);if(!config)return;const {split,list}=targets();if(!list)return;const fresh=nativeRecords(list);apply(split,list,config,fresh.some(r=>r.statusText)||list.dataset.hasStatus==='true');fresh.forEach(r=>render(r,config,r.element));document.dispatchEvent(new Event('apex:side-cards-ready'));}
  function refresh(settings){const config=readConfig(document);if(!config)return;Object.assign(config,settings);const {split,list}=targets();if(!list)return;const scroll=list.scrollTop;const children=[...list.children].filter(e=>records.has(e));apply(split,list,config,children.some(e=>records.get(e).statusText));children.forEach(e=>render(records.get(e),config,e));list.scrollTop=scroll;scheduleScroll();}
  window.ApexSideCards={apply,render,tableRecords,nativeRecords,readConfig,validWidths,normalizedWidths,refresh,targets,value,reflow:scheduleScroll};
  document.fonts?.ready.then(scheduleScroll);
  window.addEventListener('resize',()=>scheduleScroll(),{passive:true});
  for(const event of ['apex:results-updated','apex:queue-ready','apex:invoice-results-updated'])document.addEventListener(event,init);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
