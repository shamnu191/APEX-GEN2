/* One renderer for authorized main queues and the profile's live preview. */
(() => {
  'use strict';
  const readText=e=>{if(!e)return '';const w=e.ownerDocument.createTreeWalker(e,NodeFilter.SHOW_TEXT),parts=[];let n;while((n=w.nextNode())){const s=n.textContent.replace(/\s+/g,' ').trim();if(s)parts.push(s);}return parts.join(' ');};
  const readConfig=doc=>{const el=doc.querySelector('#sideCardConfiguration');return el?JSON.parse(el.textContent):null;};
  const primary=e=>readText(e?.querySelector('.cell-primary,.reference-chip,strong,.table-clamp')||e);
  function tableRecords(source,config){
    const headers=[...source.querySelectorAll('thead tr:last-child th')].map((h,i)=>({key:h.dataset.layoutColumn||String(i),label:readText(h)}));
    return [...source.querySelectorAll(':scope>tbody>tr')].filter(r=>r.cells.length===headers.length&&!r.hidden&&!r.querySelector('.empty-state')).map(row=>{
      const fields={};headers.forEach((h,i)=>{const n=[...row.cells].find(c=>c.dataset.layoutColumn===h.key)||row.cells[i];fields[h.key]={label:h.label,node:n,value:readText(n)};});
      const val=k=>{if(k==='movement_amount'){const a=primary(fields.qty_in?.node),b=primary(fields.qty_out?.node);return a&&a!=='—'?`+${a}`:b&&b!=='—'?`−${b}`:primary(fields.move_qty?.node)||'—';}return primary(fields[k]?.node);};
      const status=fields[config.status]?.node.querySelector('.status-badge,.whh-status,.movement-state-badge')||fields[config.status]?.node;
      const classes=(status?.className||'').split(/\s+/).filter(c=>/^(status-|aw-|whh-status|movement-state-badge)/.test(c)||['active','warning','inactive','success','danger','neutral'].includes(c));
      return {row,fields,val,status,statusText:readText(status),statusClass:classes.join(' '),ref:val(config.queue[0])};
    });
  }
  function balancedWidths(count){
    if(!Number.isInteger(count)||count<1||count>3)return [];
    const widths=Array(count).fill(Math.floor(100/count));widths[count-1]+=100-widths.reduce((a,b)=>a+b,0);return widths;
  }
  function validWidths(widths,count){
    return Array.isArray(widths)&&widths.length===count&&count>=1&&count<=3&&widths.every(w=>Number.isInteger(w)&&w>=15&&w<=100)&&widths.reduce((a,b)=>a+b,0)===100;
  }
  function normalizedWidths(config){
    const count=config.fields.length,values=config.column_widths;
    // The editor may temporarily have a non-100 total while typing. Reflect
    // its proportions without allowing an invalid/zero-width saved layout.
    if(Array.isArray(values)&&values.length===count&&values.every(w=>Number.isFinite(w)&&w>=15&&w<=100)){
      const total=values.reduce((a,b)=>a+b,0);return values.map(w=>w*100/total);
    }
    return balancedWidths(count);
  }
  function apply(split,list,config,hasStatus=true){
    if(config.left_percent){split.style.setProperty('--sc-left',config.left_percent+'%');split.classList.add('sc-personal-split');}
    else{split.style.removeProperty('--sc-left');split.classList.remove('sc-personal-split');}
    split.classList.add('sc-split');list.classList.add('sc-list');
    // Reserve the badge track first. Information percentages share only the
    // remaining space, so a status is never a fourth configurable field.
    const tracks=normalizedWidths(config).map(w=>`minmax(0,${w}fr)`);
    if(hasStatus)tracks.push('clamp(62px,24%,106px)');
    list.style.setProperty('--sc-columns',tracks.join(' '));
    list.dataset.hasStatus=String(hasStatus);
  }
  function render(record,config,element=document.createElement('button')){
    element.classList.add('sc-record');element.replaceChildren();
    if(element.tagName==='BUTTON')element.type='button';
    for(const key of config.fields){
      const span=document.createElement('span');span.className='sc-cell'+(key===config.reference?' sc-identity':'')+(['item','item_name'].includes(key)?' sc-item-name':'');
      span.dataset.cardField=key;const value=String(record.val(key)??'')||'—';span.textContent=value;span.title=String(record.title?.(key)||value);element.append(span);
    }
    const badge=document.createElement('span');badge.className=[...new Set(['ar-pill','sc-status',...(record.statusClass||'').split(/\s+/).filter(Boolean)])].join(' ');badge.textContent=record.statusText||'';badge.title=record.statusText||'';element.append(badge);
    element.setAttribute('aria-label',config.fields.map(key=>record.title?.(key)||record.val(key)||'—').join(', ')+(record.statusText?', '+record.statusText:''));
    return element;
  }
  function nativeRecords(doc){return [...doc.querySelectorAll('.aw-index>.aw-card-list>.aw-record[data-card-values]')].map(el=>{const values=JSON.parse(el.dataset.cardValues),titles=JSON.parse(el.dataset.cardTitles||'{}'),badge=el.querySelector('.aw-badge,.sc-status');return {element:el,val:k=>values[k]??'',title:k=>titles[k]||values[k]||'',statusText:readText(badge),statusClass:badge?.className||''};});}
  function init(){
    const config=readConfig(document);if(!config)return;
    const split=document.querySelector('.aw-split'),list=split?.querySelector('.aw-index>.aw-card-list');if(!list)return;
    const records=nativeRecords(document);apply(split,list,config,records.some(r=>r.statusText));records.forEach(r=>render(r,config,r.element));
  }
  window.ApexSideCards={apply,render,tableRecords,nativeRecords,readConfig,balancedWidths,validWidths,normalizedWidths};
  // Search, pagination and sorting replace native queues without a page load.
  // Re-render those fresh anchors using the same saved profile configuration.
  document.addEventListener('apex:results-updated',init);
  document.addEventListener('apex:queue-ready',init);
  document.addEventListener('apex:invoice-results-updated',init);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
