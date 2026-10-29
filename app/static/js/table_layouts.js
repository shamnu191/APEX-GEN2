/* One shared, display-only table layout controller. No business cell is editable.
   Settings are read once per table/page, saved explicitly, and keyed by stable IDs. */
(() => {
  'use strict';
  const config = document.getElementById('apexTableLayouts');
  if (!config) return;
  const state = new WeakMap(), layouts = new Map(), definitions = new Map(), requested = new Set();
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  let canEdit = false, active = null, scheduled = false;
  const clone = value => JSON.parse(JSON.stringify(value || {}));
  const keyOf = cell => cell.dataset.layoutColumn || cell.dataset.opsColumn || cell.dataset.invoiceColumn || cell.dataset.bookingColumn || '';
  const ownedRows = table => [...table.querySelectorAll('tr')].filter(row => row.closest('table') === table);
  const headers = table => {
    const rows = [...(table.tHead?.rows || [])];
    const row = rows.find(r => !r.classList.contains('ops-column-filter-row') && [...r.cells].some(c => keyOf(c)));
    return row ? [...row.cells] : [];
  };
  const visible = element => getComputedStyle(element).display !== 'none';
  function message(text, error = false) {
    const target = active?.message || document.getElementById('tableLayoutManagerMessage');
    if (target) { target.textContent = text; target.classList.toggle('is-error', error); }
  }
  function remember(table) {
    if (state.has(table)) return state.get(table);
    const value = { tableStyle: table.getAttribute('style'), cells: new WeakMap(), cols: new WeakMap(), width: new Map(), button: null };
    headers(table).forEach(h => value.width.set(keyOf(h), Math.round(h.getBoundingClientRect().width) || 140));
    state.set(table, value); return value;
  }
  const PROPS = ['width','min-width','max-width','text-align','--ops-col-width','--booking-col-width'];
  function original(store, element) {
    if (!store.has(element)) store.set(element, PROPS.map(p => [p,element.style.getPropertyValue(p),element.style.getPropertyPriority(p)]));
    return store.get(element);
  }
  function restore(store, element) {
    for (const [p, v, priority] of original(store, element)) {
      if (v) element.style.setProperty(p, v, priority); else element.style.removeProperty(p);
    }
  }
  function apply(table, settings) {
    const readable= /^(operations|procurement|delivery_requests)\./.test(table.dataset.layoutKey||'');
    if(readable){settings=clone(settings);for(const [key,spec] of Object.entries(settings)){
      if(Number.isInteger(spec.width))spec.width=Math.max(spec.width,columnDef(table,key).min_width||100);
    }}
    requestAnimationFrame(()=>syncWarehousePinnedColumns(table));
    const requiredQueue = table.classList.contains('warehouse-request-status-table');
    if(requiredQueue) {
      settings=clone(settings);
      settings.status={...(settings.status||{}),width:Math.max(228,settings.status?.width||228)};
      settings.action={...(settings.action||{}),width:Math.max(168,settings.action?.width||168)};
    }
    const saved = remember(table), hs = headers(table);
    if (!hs.length) return;
    const cellsByKey = new Map(hs.map(h => [keyOf(h), []]));
    for (const row of ownedRows(table)) {
      // A colspan summary/empty row is not an ordinary business row.
      if ([...row.cells].some(c => c.colSpan !== 1)) continue;
      [...row.cells].forEach((cell, index) => {
        const key = keyOf(cell) || (row.cells.length === hs.length ? keyOf(hs[index]) : '');
        if (cellsByKey.has(key)) cellsByKey.get(key).push(cell);
      });
    }
    for (const [key, cells] of cellsByKey) {
      const spec = settings[key] || {};
      for (const cell of cells) {
        restore(saved.cells, cell);
        if (Number.isInteger(spec.width)) {
          for (const prop of ['width','min-width','max-width']) cell.style.setProperty(prop, spec.width + 'px', 'important');
          cell.style.setProperty('--ops-col-width', spec.width+'px');
          cell.style.setProperty('--booking-col-width', spec.width+'px');
        }
        const alignment = cell.tagName === 'TH' ? spec.header_alignment : spec.body_alignment;
        if (['left','center','right'].includes(alignment)) cell.style.setProperty('text-align', alignment, 'important');
      }
    }
    const cols = [...table.querySelectorAll(':scope > colgroup > col')];
    if (cols.length === hs.length) cols.forEach((col, i) => {
      restore(saved.cols, col);
      const spec = settings[keyOf(hs[i])] || {};
      if (Number.isInteger(spec.width)) for (const prop of ['width','min-width','max-width']) col.style.setProperty(prop, spec.width+'px','important');
    });
    const hasWidths = Object.values(settings).some(s => Number.isInteger(s.width));
    table.classList.toggle('apex-layout-configured', hasWidths || Object.keys(settings).length > 0);
    if (hasWidths) {
      const total = hs.filter(visible).reduce((sum, h) => sum + (settings[keyOf(h)]?.width || saved.width.get(keyOf(h)) || 140), 0);
      table.style.setProperty('width',total+'px','important');
      table.style.setProperty('min-width',total+'px','important');
      table.style.setProperty('table-layout',requiredQueue?'auto':'fixed','important');
      if(requiredQueue){table.style.setProperty('width',Math.max(1900,total)+'px','important');table.style.setProperty('min-width',Math.max(1900,total)+'px','important');}
    } else {
      // Preserve all unrelated table style values; only our three properties reset.
      const temp=document.createElement('table'); if(saved.tableStyle)temp.setAttribute('style',saved.tableStyle);
      for(const prop of ['width','min-width','table-layout']) {
        const v=temp.style.getPropertyValue(prop);
        if(v)table.style.setProperty(prop,v,temp.style.getPropertyPriority(prop));else table.style.removeProperty(prop);
      }
    }
  }
  function syncWarehousePinnedColumns(table) {
    if (!table.classList.contains('warehouse-request-status-table')) return;
    const action = table.querySelector('thead .action-head');
    if(action) table.style.setProperty('--warehouse-action-width',action.getBoundingClientRect().width+'px');
  }
  window.addEventListener('resize',()=>document.querySelectorAll('.warehouse-request-status-table').forEach(syncWarehousePinnedColumns));
  function definition(table) { return definitions.get(table.dataset.layoutKey); }
  function columnDef(table, key) { return definition(table)?.columns.find(c => c.key === key) || {key,label:key,min_width:48}; }
  function setWidth(table, key, width) {
    if (!active || active.table !== table) return;
    const bounded=Math.max(columnDef(table,key).min_width || 48,Math.min(900,Math.round(width)));
    active.draft[key]={...(active.draft[key]||{}),width:bounded};
    apply(table,active.draft);
    if(active.column.value===key) active.width.value=String(bounded);
    message('Preview only — Save Layout applies this default for all authorized users.');
  }
  function autofit(table,key) {
    const hs=headers(table), index=hs.findIndex(h=>keyOf(h)===key);
    if(index<0)return;
    // Only the rendered page is measured; never request or load the full dataset.
    const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');
    let width=80;
    for(const row of ownedRows(table)) {
      if(row.cells.length!==hs.length)continue;
      const cell=row.cells[index]; const css=getComputedStyle(cell);ctx.font=css.font;
      const text=(cell.innerText||'').replace(/\s+/g,' ').trim().slice(0,300);
      width=Math.max(width,ctx.measureText(text).width+parseFloat(css.paddingLeft||0)+parseFloat(css.paddingRight||0)+28);
    }
    setWidth(table,key,Math.min(600,width));
  }
  function removeHandles(table) {table.querySelectorAll('.apex-layout-resize').forEach(x=>x.remove());table.classList.remove('apex-layout-editing');table.querySelectorAll('.apex-layout-positioned').forEach(h=>h.classList.remove('apex-layout-positioned'));}
  function addHandles(table) {
    removeHandles(table); table.classList.add('apex-layout-editing');
    for(const h of headers(table)) {
      const key=keyOf(h); if(!key || !visible(h))continue;
      if(getComputedStyle(h).position==='static')h.classList.add('apex-layout-positioned');
      const handle=document.createElement('button');handle.type='button';handle.className='apex-layout-resize';
      handle.setAttribute('aria-label','Resize '+columnDef(table,key).label);handle.title='Drag to resize. Double-click Auto Fit. Arrow keys change width.';
      handle.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();});
      handle.addEventListener('dblclick',e=>{e.preventDefault();e.stopPropagation();autofit(table,key);});
      handle.addEventListener('keydown',e=>{
        if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
        e.preventDefault();e.stopPropagation();
        const old=active?.draft[key]?.width||h.getBoundingClientRect().width;
        setWidth(table,key,e.key==='Home' ? columnDef(table,key).min_width : e.key==='End'?600:old+(e.key==='ArrowRight'?10:-10));
      });
      handle.addEventListener('pointerdown',e=>{
        if(e.button!==0 || !active || active.table!==table)return;
        e.preventDefault();e.stopPropagation();
        const x=e.clientX,start=h.getBoundingClientRect().width; let latest=start,frame=0;
        active.column.value=key; syncControls();handle.setPointerCapture(e.pointerId);
        const move=event=>{latest=start+event.clientX-x;if(!frame)frame=requestAnimationFrame(()=>{frame=0;setWidth(table,key,latest);});};
        const end=()=>{handle.removeEventListener('pointermove',move);handle.removeEventListener('pointerup',end);handle.removeEventListener('pointercancel',end);if(frame)cancelAnimationFrame(frame);setWidth(table,key,latest);};
        handle.addEventListener('pointermove',move);handle.addEventListener('pointerup',end);handle.addEventListener('pointercancel',end);
      });
      h.append(handle);
    }
  }
  function finish(saved=false) {
    if(!active)return;
    const {table,bar,trigger}=active;
    if(!saved)apply(table,layouts.get(table.dataset.layoutKey)?.columns||{});
    removeHandles(table);bar.remove();active=null;trigger?.focus();
  }
  function syncControls() {
    if(!active)return;
    const spec=active.draft[active.column.value]||{};
    active.width.min=String(columnDef(active.table,active.column.value).min_width||48);
    active.width.value=spec.width??'';active.body.value=spec.body_alignment||'';active.header.value=spec.header_alignment||'';
  }
  function openEditor(table,trigger) {
    if(!canEdit)return;
    if(active?.table===table){active.column.focus();return;}
    if(active){message('Save or Cancel the current table layout before editing another table.',true);return;}
    const current=layouts.get(table.dataset.layoutKey)||{version:0,columns:{}};
    const bar=document.createElement('section');bar.className='apex-layout-editor';bar.setAttribute('aria-label','Table Layout editing mode');
    const title=document.createElement('strong');title.textContent='Table Layout · '+(definition(table)?.label||table.dataset.layoutKey);
    bar.append(title);
    const controls=document.createElement('div');controls.className='apex-layout-controls';bar.append(controls);
    const field=(label,element)=>{element.setAttribute('aria-label',label);const wrap=document.createElement('label');const span=document.createElement('span');span.textContent=label;wrap.append(span,element);controls.append(wrap);return element;};
    const column=field('Column',document.createElement('select'));
    for(const h of headers(table)){const key=keyOf(h);if(!key||!visible(h))continue;const opt=document.createElement('option');opt.value=key;opt.textContent=columnDef(table,key).label;column.append(opt);}
    const width=field('Width (px)',document.createElement('input'));width.type='number';width.max='900';width.step='1';width.placeholder='Default';
    const alignment=label=>{const select=field(label,document.createElement('select'));for(const [v,t] of [['','Default'],['left','Left'],['center','Center'],['right','Right']]){const o=document.createElement('option');o.value=v;o.textContent=t;select.append(o);}return select;};
    const body=alignment('Cell alignment'),header=alignment('Header alignment');
    const actions=document.createElement('div');actions.className='apex-layout-actions';bar.append(actions);
    const button=(text,fn,primary=false)=>{const b=document.createElement('button');b.type='button';b.className='btn btn-small '+(primary?'btn-primary':'btn-secondary');b.textContent=text;b.addEventListener('click',fn);actions.append(b);return b;};
    const msg=document.createElement('p');msg.className='apex-layout-message';msg.setAttribute('role','status');bar.append(msg);
    const wrapper=table.closest('.table-wrap')||table.parentElement;wrapper.parentElement.insertBefore(bar,wrapper);
    active={table,bar,trigger,column,width,body,header,message:msg,draft:clone(current.columns),version:current.version,saving:false};
    column.addEventListener('change',syncControls);
    width.addEventListener('change',()=>{
      if(!active)return;
      if(width.value===''){delete (active.draft[column.value]||{}).width;apply(table,active.draft);}
      else if(width.checkValidity())setWidth(table,column.value,Number(width.value)); else width.reportValidity();
    });
    for(const [control,key] of [[body,'body_alignment'],[header,'header_alignment']])control.addEventListener('change',()=>{
      if(!active)return;active.draft[column.value]={...(active.draft[column.value]||{}),[key]:control.value||null};apply(table,active.draft);
    });
    button('Auto Fit',()=>autofit(table,column.value));
    button('Reset Column',()=>{delete active.draft[column.value];apply(table,active.draft);syncControls();message('Default column preview. Save to apply globally.');});
    button('Reset Table',()=>{active.draft={};apply(table,{});syncControls();message('Default table preview. Save to reset globally.');});
    button('Cancel',()=>{if(!active?.saving)finish(false);});
    const save=button('Save Layout',async()=>{
      if(!active||active.saving)return;
      if(!width.checkValidity()){width.reportValidity();return;}
      active.saving=true;save.disabled=true;
      try{
        const response=await fetch(config.dataset.saveBase+encodeURIComponent(table.dataset.layoutKey),{
          method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},
          body:JSON.stringify({version:active.version,columns:active.draft})});
        const data=await response.json();if(!response.ok||!data.ok)throw new Error(data.error||'Layout was not saved.');
        layouts.set(table.dataset.layoutKey,data.layout);apply(table,data.layout.columns||{});finish(true);
        document.querySelectorAll('table[data-layout-key]').forEach(t=>{if(t.dataset.layoutKey===table.dataset.layoutKey)apply(t,data.layout.columns||{});});
        const notice=document.getElementById('tableLayoutManagerMessage');if(notice)notice.textContent='Saved globally. Other authorized users receive this layout on their next page load.';
      }catch(error){message(error.message||'Unable to save the global layout.',true);}finally{if(active)active.saving=false;save.disabled=false;}
    },true);
    syncControls();addHandles(table);message('Display-only preview. Business values, filtering, column visibility and exports are unchanged.');column.focus();
  }
  function attach(table) {
    const current=layouts.get(table.dataset.layoutKey);if(!current)return;
    const saved=remember(table);
    if(!active||active.table!==table)apply(table,current.columns||{});
    if(canEdit && document.body.classList.contains('module-table_layouts') && !saved.button){
      const button=document.createElement('button');button.type='button';button.className='btn btn-ghost btn-small apex-table-layout-trigger';
      button.textContent='Table Layout';button.title='Admin: column width and alignment only';button.addEventListener('click',()=>openEditor(table,button));
      const wrapper=table.closest('.table-wrap')||table.parentElement;
      const toolbar=document.createElement('div');toolbar.className='apex-table-layout-toolbar';toolbar.append(button);toolbar._layoutTable=table;wrapper.parentElement.insertBefore(toolbar,wrapper);saved.button=button;
    }
  }
  async function scan() {
    if(active && !active.table.isConnected && !active.saving)finish(false);
    document.querySelectorAll('.apex-table-layout-toolbar').forEach(bar=>{if(bar._layoutTable&&!bar._layoutTable.isConnected)bar.remove();});
    const tables=[...document.querySelectorAll('table[data-layout-key]')];
    const keys=[...new Set(tables.map(t=>t.dataset.layoutKey))].filter(k=>!requested.has(k));
    if(keys.length){
      keys.forEach(k=>requested.add(k));
      const url=new URL(config.dataset.configUrl,location.href);keys.forEach(k=>url.searchParams.append('key',k));
      try{
        const response=await fetch(url,{credentials:'same-origin',headers:{Accept:'application/json'}});const data=await response.json();
        if(!response.ok||!data.ok)throw new Error(data.error||'Unable to read global table layout.');
        canEdit=!!data.can_edit;
        Object.entries(data.layouts||{}).forEach(([k,v])=>layouts.set(k,v));
        Object.entries(data.definitions||{}).forEach(([k,v])=>definitions.set(k,v));
      }catch(error){const notice=document.getElementById('tableLayoutManagerMessage');if(notice)notice.textContent=error.message;}
    }
    tables.forEach(attach);
  }
  function schedule(){if(scheduled)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;scan();});}
  const observer=new MutationObserver(records=>{
    if(records.some(r=>[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches?.('table,tbody,tr,thead')||n.querySelector?.('table[data-layout-key]')))))schedule();
  });
  observer.observe(document.body,{childList:true,subtree:true});
  document.addEventListener('apex:invoice-results-updated',schedule);
  document.addEventListener('click',e=>{if(e.target.closest?.('#invoiceColumnsApply,#opsApplyColumns,#opsBookingApplyColumns'))schedule();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&active&&!active.saving){e.preventDefault();finish(false);}});
  window.addEventListener('beforeunload',e=>{if(active){e.preventDefault();e.returnValue='';}});
  const catalogNode=document.getElementById('tableLayoutCatalog');
  if(catalogNode){
    const catalog=JSON.parse(catalogNode.textContent),module=document.getElementById('layoutModule'),select=document.getElementById('layoutTable'),preview=document.getElementById('layoutSample');
    for(const name of [...new Set(catalog.map(x=>x.module))].sort()){const o=document.createElement('option');o.value=name;o.textContent=name;module.append(o);}
    function render(){
      if(active){message('Save or Cancel the current layout before changing tables.',true);select.value=active.table.dataset.layoutKey;return;}
      const def=catalog.find(x=>x.key===select.value);preview.replaceChildren();if(!def)return;
      definitions.set(def.key,def);
      const table=document.createElement('table');table.className='erp-table apex-layout-sample';table.dataset.layoutKey=def.key;
      const hr=table.createTHead().insertRow(),body=table.createTBody();
      def.columns.forEach(c=>{const th=document.createElement('th');th.dataset.layoutColumn=c.key;th.textContent=c.label;th.style.width=c.default_width+'px';if(['action','actions','edit_line'].includes(c.key))th.className='action-head';hr.append(th);});
      for(let n=0;n<3;n++){const row=body.insertRow();def.columns.forEach(c=>{const cell=row.insertCell();cell.textContent=/qty|price|value|amount|remaining/.test(c.key)?String((n+1)*125):['action','actions','edit_line'].includes(c.key)?'View':c.label==='Item Name'?'Example item — preview only':'Preview '+(n+1);if(['action','actions','edit_line'].includes(c.key))cell.className='action-cell';});}
      preview.append(table);schedule();
    }
    function chooseModule(){if(active){message('Save or Cancel before changing modules.',true);module.value=definition(active.table)?.module||module.value;return;}select.replaceChildren();catalog.filter(x=>x.module===module.value).forEach(d=>{const o=document.createElement('option');o.value=d.key;o.textContent=d.label;select.append(o);});render();}
    module.addEventListener('change',chooseModule);select.addEventListener('change',render);chooseModule();
  }
  schedule();
})();
