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
  const validWidths=(values,count=3)=>Array.isArray(values)&&values.length===count&&count===3&&values.every(v=>Number.isInteger(v)&&v>=60&&v<=360);
  const normalizedWidths=c=>validWidths(c.column_widths)?c.column_widths:[140,100,100];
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
  function identity(record,config){
    const reference=record.val(config.reference)??record.ref;
    if(config.reference_visible!==false)return present(reference)?String(reference):'—';
    // Hiding an optional reference must leave an authorized business title.
    for(const key of ['item_name','item','facility_name','hospital','supplier','held_for','po_number','po','summary','customer_po_reference']){
      const title=record.val(key);if(present(title)&&title!=='—'&&String(title)!==String(reference))return String(title);
    }
    // Some registers have no separate title; their sole identity stays readable.
    return present(reference)?String(reference):'—';
  }
  function render(record,config,element=document.createElement('button')){
    records.set(element,record);element.classList.add('sc-record','sc-asn-card');if(element.tagName==='BUTTON')element.type='button';
    const top=document.createElement('span');top.className='sc-asn-top';
    const reference=document.createElement('strong');reference.className='sc-asn-reference';reference.textContent=identity(record,config);reference.title=reference.textContent;
    reference.dataset.referenceVisible=String(config.reference_visible!==false);
    if(config.layout==='asn'&&config.reference_visible!==false&&!/^asn(?:[\s-]|$)/i.test(reference.textContent)){const prefix=document.createElement('span');prefix.className='sc-asn-prefix';prefix.textContent='ASN ';reference.prepend(prefix);}
    top.append(reference);
    if(record.statusText){const badge=document.createElement('span');badge.className='sc-status '+(record.statusClass||'wf-badge');badge.dataset.status=record.statusValue||record.statusText;badge.textContent=record.statusText;badge.title=record.statusText;top.append(badge);}
    const info=document.createElement('span');info.className='sc-asn-info';const widths=normalizedWidths(config);
    config.fields.forEach((key,i)=>{
      const field=document.createElement('span');field.dataset.cardField=key;field.className='sc-asn-field';field.style.setProperty('--sc-field-width',widths[i]+'px');
      const label=config.fields_available?.find(f=>f.id===key)?.label||key;
      field.title=label+': '+(record.title?.(key)??value(record,key,config));
      if(key==='delivery_date'){
        const icon=document.createElementNS('http://www.w3.org/2000/svg','svg');icon.setAttribute('viewBox','0 0 24 24');icon.setAttribute('aria-hidden','true');icon.classList.add('sc-calendar');
        const path=document.createElementNS(icon.namespaceURI,'path');path.setAttribute('d','M8 2v4m8-4v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm2 10h2m4 0h2m-8 4h2m4 0h2');icon.append(path);field.append(icon);
      }
      const content=document.createElement('span');content.textContent=value(record,key,config);field.append(content);info.append(field);
    });
    element.replaceChildren(top,info);element.setAttribute('aria-label',[reference.textContent,record.statusText,...config.fields.map(k=>value(record,k,config))].filter(Boolean).join(', '));return element;
  }
  function init(){const config=readConfig(document);if(!config)return;const {split,list}=targets();if(!list)return;const fresh=nativeRecords(list);apply(split,list,config,fresh.some(r=>r.statusText)||list.dataset.hasStatus==='true');fresh.forEach(r=>render(r,config,r.element));document.dispatchEvent(new Event('apex:side-cards-ready'));}
  function refresh(settings){const config=readConfig(document);if(!config)return;Object.assign(config,settings);const {split,list}=targets();if(!list)return;const scroll=list.scrollTop;const children=[...list.children].filter(e=>records.has(e));apply(split,list,config,children.some(e=>records.get(e).statusText));children.forEach(e=>render(records.get(e),config,e));list.scrollTop=scroll;}
  window.ApexSideCards={apply,render,tableRecords,nativeRecords,readConfig,validWidths,normalizedWidths,refresh,targets,value};
  for(const event of ['apex:results-updated','apex:queue-ready','apex:invoice-results-updated'])document.addEventListener(event,init);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
