/* One shared, display-only table layout controller. No business cell is editable.
   Settings are read once per table/page, saved explicitly, and keyed by stable IDs. */
(() => {
  'use strict';
  const config = document.getElementById('apexTableLayouts');
  if (!config) return;
  const state = new WeakMap(), layouts = new Map(), definitions = new Map(), requested = new Set(), pageVisibility = new Map(), renderings = new WeakMap(), readDispositions = new Map();
  const eligibleSelector='table[data-layout-key]:not([data-personal-preview]):not([data-layout-eligible="false"]):not([data-record-source="true"])';
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  let canEdit = false, active = null, scheduled = false, reading = false, lastRead = 0;
  const globalManager = !!document.getElementById('tableLayoutCatalog');
  const managerNotice=document.getElementById('tableLayoutManagerMessage'),managerNoticeDefault=managerNotice?.textContent||'';
  const invoiceTables=new Set(['invoices.invoice_list','invoices.operations_items','invoices.cancellation_lines']);
  const invoiceScope=table=>!globalManager&&invoiceTables.has(table.dataset.layoutKey)?table.dataset.invoiceView||'':'';
  const layoutIdentity=(key,scope='')=>scope?key+'@invoice:'+scope:key;
  const tableIdentity=table=>layoutIdentity(table.dataset.layoutKey,invoiceScope(table));
  const invalidate=(key,scope)=>{for(const identity of requested)if(identity===layoutIdentity(key,scope)||(!scope&&identity.startsWith(key+'@invoice:')))requested.delete(identity);};
  let rescanPending=false;
  let managerReady=false;
  function startManagerLoading(){return window.ApexModuleLoading?.begin({key:'table-layout-manager',label:'Table Layout Manager',essential:true,retry:()=>{managerLoading=startManagerLoading();scan(true);}});}
  let managerLoading=globalManager?startManagerLoading():null;
  const personalConfigUrl = config.dataset.personalConfigUrl || config.dataset.configUrl.replace(/\/config$/, '/personal/config');
  const configUrl = globalManager ? config.dataset.configUrl : personalConfigUrl;
  const clone = value => JSON.parse(JSON.stringify(value || {}));
  const keyOf = cell => cell.dataset.layoutColumn || cell.dataset.opsColumn || cell.dataset.invoiceColumn || cell.dataset.bookingColumn || '';
  const ownedRows = table => [...table.querySelectorAll('tr')].filter(row => row.closest('table') === table);
  const headers = table => {
    const rows = [...(table.tHead?.rows || [])];
    const row = rows.find(r => !r.classList.contains('ops-column-filter-row') && [...r.cells].some(c => keyOf(c)));
    return row ? [...row.cells] : [];
  };
  const visible = element => getComputedStyle(element).display !== 'none';
  const activatedTables = new WeakSet();
  const tableHostOpen = table => table.isConnected && table.getClientRects().length &&
    !table.closest('[hidden],[aria-hidden="true"],dialog:not([open]),details:not([open])');
  function message(text, error = false) {
    const target = active?.message || document.getElementById('tableLayoutManagerMessage');
    if (target) { target.textContent = text; target.classList.toggle('is-error', error); }
  }
  const readNotices=new WeakMap();
  function layoutReadNotice(table,text='',retryable=true){
    let notice=readNotices.get(table);
    if(!text){notice?.remove();readNotices.delete(table);table.dataset.layoutReadState='prepared';return;}
    table.dataset.layoutReadState='failed';
    if(!notice){
      notice=document.createElement('div');notice.className='apex-layout-read-notice';notice.setAttribute('role','status');notice._layoutTable=table;
      const copy=document.createElement('span'),retry=document.createElement('button');
      retry.type='button';retry.className='btn btn-secondary btn-small';retry.textContent='Retry Table Settings';
      retry.dataset.layoutAction='retry';retry.dataset.tableKey=table.dataset.layoutKey;
      if(table.dataset.invoiceView)retry.dataset.invoiceView=table.dataset.invoiceView;
      retry.addEventListener('click',async()=>{retry.disabled=true;try{await scan(true);}finally{retry.disabled=false;}});
      notice.append(copy,retry);readNotices.set(table,notice);
      table.parentElement?.insertBefore(notice,table);
    }
    notice.firstElementChild.textContent=text;notice.lastElementChild.hidden=!retryable;
  }
  async function readConfiguration(url){
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
    try{
      const response=await fetch(url,{credentials:'same-origin',cache:'no-cache',headers:{Accept:'application/json'},signal:controller.signal});
      const isJson=(response.headers.get('Content-Type')||'').includes('application/json');
      return {response,data:isJson&&!response.redirected&&![401,403].includes(response.status)?await response.json():null};
    }catch(error){
      if(controller.signal.aborted)throw new Error('Table settings took too long to load. Retry when the connection is ready.');
      throw error;
    }finally{clearTimeout(timer);}
  }
  function remember(table) {
    if (state.has(table)) return state.get(table);
    const value = { tableStyle: table.getAttribute('style'), cells: new WeakMap(), cols: new WeakMap(), visibility: new WeakMap(), originalKeys: headers(table).map(keyOf), spans: new WeakMap(), width: new Map(), button: null };
    headers(table).forEach(h => value.width.set(keyOf(h), Math.round(h.getBoundingClientRect().width) || 140));
    state.set(table, value); return value;
  }
  const PROPS = ['width','min-width','max-width','text-align','--ops-col-width','--booking-col-width',
    'background-color','color','font-weight','font-size','padding','line-height','white-space','overflow-wrap','word-break','height','min-height',
    'border-top','border-bottom','border-left','border-right','--personal-cell-alignment'];
  function original(store, element) {
    if (!store.has(element)) store.set(element, PROPS.map(p => [p,element.style.getPropertyValue(p),element.style.getPropertyPriority(p)]));
    return store.get(element);
  }
  function restore(store, element) {
    for (const [p, v, priority] of original(store, element)) {
      if (v) element.style.setProperty(p, v, priority); else element.style.removeProperty(p);
    }
  }
  function bindKeys(table) {
    const saved=remember(table);
    // Bind once in original server order, before moving nodes. New AJAX rows use
    // the same original keys, never the current personalized header positions.
    for(const row of ownedRows(table)) {
      if([...row.cells].some(c=>c.rowSpan!==1))continue;
      if([...row.cells].reduce((sum,c)=>sum+c.colSpan,0)!==saved.originalKeys.length)continue;
      let offset=0;for(const cell of row.cells){if(cell.colSpan===1&&!keyOf(cell))cell.dataset.layoutColumn=saved.originalKeys[offset];offset+=cell.colSpan;}
    }
    [...table.querySelectorAll(':scope > colgroup > col')].forEach((col,i)=>{
      if(!keyOf(col) && saved.originalKeys[i])col.dataset.layoutColumn=saved.originalKeys[i];
    });
    return saved;
  }
  function apply(table, settings, preserveFormatting=false) {
    bindKeys(table);
    const saved = remember(table), hs = headers(table);
    if (!hs.length) return;
    const hasWidths=Object.values(settings).some(spec=>Number.isFinite(spec.width)&&spec.width>0);
    const widthFor=key=>settings[key]?.width||Math.max(columnDef(table,key).min_width||48,saved.width.get(key)||140);
    const cellsByKey = new Map(hs.map(h => [keyOf(h), []]));
    for (const row of ownedRows(table)) {
      // A colspan summary/empty row is not an ordinary business row.
      [...row.cells].forEach((cell, index) => {
        if(cell.colSpan!==1 || cell.rowSpan!==1)return;
        const key = keyOf(cell) || (row.cells.length === hs.length ? keyOf(hs[index]) : '');
        if (cellsByKey.has(key)) cellsByKey.get(key).push(cell);
      });
    }
    for (const [key, cells] of cellsByKey) {
      const spec = settings[key] || {};
      for (const cell of cells) {
        if(!preserveFormatting)restore(saved.cells, cell);
        if (hasWidths) {
          const width=widthFor(key);
          for (const prop of ['width','min-width','max-width']) cell.style.setProperty(prop, 'var(--apex-flow-'+prop+', '+width+'px)', 'important');
          cell.style.setProperty('--ops-col-width', width+'px');
          cell.style.setProperty('--booking-col-width', width+'px');
        }
        const filterRow = cell.parentElement?.matches('.ops-column-filter-row,.invoice-column-filter-row,[data-column-filter-row]');
        const alignment = cell.tagName === 'TH' ? spec.header_alignment : spec.body_alignment;
        if (!filterRow && ['left','center','right'].includes(alignment)) cell.style.setProperty('text-align', 'var(--apex-flow-align, '+alignment+')', 'important');
      }
    }
    const cols = [...table.querySelectorAll(':scope > colgroup > col')];
    if (cols.length === hs.length) cols.forEach((col, i) => {
      if(!preserveFormatting)restore(saved.cols, col);
      const spec = settings[keyOf(hs[i])] || {};
      if (hasWidths) for (const prop of ['width','min-width','max-width']) col.style.setProperty(prop, widthFor(keyOf(hs[i]))+'px','important');
    });
    table.classList.toggle('apex-layout-configured', hasWidths || Object.values(settings).some(spec=>spec.body_alignment||spec.header_alignment));
    if (hasWidths) {
      const total = hs.filter(visible).reduce((sum, h) => sum + widthFor(keyOf(h)), 0);
      table.style.setProperty('width',total+'px','important');
      table.style.setProperty('min-width',total+'px','important');
      table.style.setProperty('table-layout','fixed','important');
    } else {
      // Preserve all unrelated table style values; only our three properties reset.
      const temp=document.createElement('table'); if(saved.tableStyle)temp.setAttribute('style',saved.tableStyle);
      for(const prop of ['width','min-width','table-layout']) {
        const v=temp.style.getPropertyValue(prop);
        if(v)table.style.setProperty(prop,v,temp.style.getPropertyPriority(prop));else table.style.removeProperty(prop);
      }
    }
  }
  function reorder(table, settings, enabled) {
    const saved=bindKeys(table), hs=headers(table), available=new Set(hs.map(keyOf));
    const original=saved.originalKeys.filter(key=>available.has(key));
    const proposed=enabled ? [...original].sort((a,b)=>(settings[a]?.position ?? original.indexOf(a))-(settings[b]?.position ?? original.indexOf(b))) : original;
    // Controls keep their exact DOM position even if a stale saved layout predates
    // a new required control. Only rearrange movable columns around those slots.
    const movable=proposed.filter(key=>!columnDef(table,key).fixed_position);
    const order=original.map(key=>columnDef(table,key).fixed_position?key:movable.shift());
    if(order.some(key=>!key))return;
    const rank=new Map(order.map((key,i)=>[key,i]));
    for(const row of ownedRows(table)) {
      const cells=[...row.cells];
      if(cells.some(c=>c.rowSpan!==1))continue;
      if(cells.length===1 && cells[0].colSpan>1)continue;
      if(cells.some(c=>c.colSpan!==1)) {
        // Keep a spanning workflow cell in place. The single-width cells before
        // it may reorder only within their existing group (e.g. receipt rows).
        let group=[];
        const flush=()=>{
          const positions=group.map(c=>rank.get(keyOf(c)));
          if(positions.some(v=>v===undefined)){group=[];return;}
          const sorted=[...group].sort((a,b)=>rank.get(keyOf(a))-rank.get(keyOf(b)));
          const anchor=group.at(-1)?.nextSibling;
          if(sorted.some((cell,i)=>cell!==group[i]))sorted.forEach(cell=>row.insertBefore(cell,anchor));
          group=[];
        };
        cells.forEach(cell=>{if(cell.colSpan!==1)flush();else group.push(cell);});flush();continue;
      }
      if(!cells.every(c=>rank.has(keyOf(c))))continue;
      const sorted=[...cells].sort((a,b)=>rank.get(keyOf(a))-rank.get(keyOf(b)));
      if(sorted.some((cell,i)=>cell!==cells[i])) sorted.forEach(cell=>row.append(cell));
    }
    const group=table.querySelector(':scope > colgroup');
    if(group){const cols=[...group.children];if(cols.every(c=>rank.has(keyOf(c)))){
      const sorted=[...cols].sort((a,b)=>rank.get(keyOf(a))-rank.get(keyOf(b)));
      if(sorted.some((c,i)=>c!==cols[i]))sorted.forEach(c=>group.append(c));
    }}
  }
  // Extended personal formatting is a strict display-only projection. All
  // values originate in the validated preference schema; no CSS text is accepted.
  const numericText = new WeakMap();
  const numberColumn = key => /(^|_)(qty|quantity|price|value|amount|remaining|ordered|booked|invoiced|requested|hold|count|total|coverage|shortfall|surplus|received|delivered|available|balance|meals|vat)(_|$)/.test(key)
    && !/(^|_)(id|number|code|ref|date|mfg|exp|eta)(_|$)/.test(key)
    && (!/(^|_)(item|product|description|remarks|reason|supplier|customer|facility|warehouse|location|title|label|details|name)(_|$)/.test(key)
      || /(^|_)(qty|quantity|count|amount|value|price|total)$/.test(key));
  const formatColor = (token, role) => {
    if (!token || token === 'default') return null;
    const backgrounds = {
      surface:'var(--apex-surface,var(--surface))',
      muted:'var(--apex-surface-2,var(--surface-2,var(--surface)))',
      accent:'color-mix(in srgb,var(--apex-primary,var(--primary,#12b79f)) 12%,var(--apex-surface,var(--surface)))',
      info:'var(--designer-info-fill)',success:'var(--designer-success-fill)',warning:'var(--designer-warning-fill)',danger:'var(--designer-danger-fill)'
    };
    const foregrounds = {
      surface:'var(--apex-text,var(--text))',muted:'var(--apex-text-muted,var(--muted))',
      accent:'var(--apex-primary,var(--primary,#12b79f))',info:'var(--designer-info-ink)',success:'var(--designer-success-ink)',warning:'var(--designer-warning-ink)',danger:'var(--designer-danger-ink)'
    };
    return (role==='background'?backgrounds:foregrounds)[token] || null;
  };
  function borderFormat(cell, format, region) {
    if (!format || typeof format !== 'object') return;
    const width=Number.isInteger(format.border_width)&&format.border_width>=1&&format.border_width<=4?format.border_width:1;
    const color=formatColor(format.border_color,'border')||'var(--apex-border-strong,var(--line))';
    const mode=format.borders;
    const edges={
      none:[false,false,false,false],all:[true,region.lastRow,true,region.lastColumn],
      outside:[region.firstRow,region.lastRow,region.firstColumn,region.lastColumn],
      inside:[!region.firstRow,false,!region.firstColumn,false],
      horizontal:[true,region.lastRow,false,false],vertical:[false,false,true,region.lastColumn],
      top:[region.firstRow,false,false,false],bottom:[false,region.lastRow,false,false],
      left:[false,false,region.firstColumn,false],right:[false,false,false,region.lastColumn]
    }[mode];
    ['top','bottom','left','right'].forEach((side,index)=>{
      if(edges)cell.style.setProperty('border-'+side,edges[index]?`${width}px solid ${color}`:'0 solid transparent','important');
      else {
        if(Number.isInteger(format.border_width))cell.style.setProperty('border-'+side+'-width',width+'px','important');
        if(formatColor(format.border_color,'border'))cell.style.setProperty('border-'+side+'-color',color,'important');
      }
    });
  }
  function exactNumberDisplay(cell, mode, key) {
    if(!numberColumn(key) || cell.querySelector('input,select,textarea,button,[contenteditable="true"],.status-badge'))return;
    const walker=document.createTreeWalker(cell,NodeFilter.SHOW_TEXT);
    let node;
    while((node=walker.nextNode())){
      if(node.parentElement?.closest('script,style,[aria-hidden="true"]'))continue;
      let saved=numericText.get(node);
      if(saved && node.nodeValue!==saved.rendered){saved={source:node.nodeValue,rendered:node.nodeValue};numericText.set(node,saved);}
      const source=saved?saved.source:node.nodeValue;
      // String operations preserve large integers, every decimal digit, signs
      // and whitespace. Identifiers, business controls and dates never enter here.
      const match=source.match(/^(\s*)([+-]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s*%?\s*)$/);
      if(!match)continue;
      if(!saved){saved={source,rendered:source};numericText.set(node,saved);}
      const digits=match[3].replace(/,/g,'');
      const integer=mode==='grouped'?digits.replace(/\B(?=(\d{3})+(?!\d))/g,','):digits;
      const value=['grouped','plain'].includes(mode)?match[1]+match[2]+integer+(match[4]||'')+match[5]:source;
      if(node.nodeValue!==value)node.nodeValue=value;
      saved.rendered=value;
    }
  }
  function applyFormatting(table,layout) {
    const formatting=layout.appearance?.formatting||{},settings=layout.columns||{},personal=layout.personal_columns||{},saved=remember(table);
    const visibleHeaders=headers(table).filter(visible),keys=visibleHeaders.map(keyOf);
    const rows=ownedRows(table).filter(row=>getComputedStyle(row).display!=='none');
    const dataRows=rows.filter(row=>row.parentElement?.tagName==='TBODY');
    const headingRow=visibleHeaders[0]?.parentElement;
    const region=(row,list,key,first=0,last=keys.length-1)=>({firstRow:list.indexOf(row)===0,lastRow:list.indexOf(row)===list.length-1,firstColumn:keys.indexOf(key)===first,lastColumn:keys.indexOf(key)===last});
    for(const row of ownedRows(table))for(const cell of row.cells){
      const key=keyOf(cell);
      if(!key||cell.colSpan!==1||cell.rowSpan!==1){
        // Summary, empty and expanded rows span real columns. Preserve their
        // content and geometry while retaining the table's outside bottom edge.
        restore(saved.cells,cell);
        const siblings=[...row.cells].filter(visible);
        borderFormat(cell,formatting.table,{firstRow:rows[0]===row,lastRow:rows.at(-1)===row,firstColumn:siblings[0]===cell,lastColumn:siblings.at(-1)===cell});
        continue;
      }
      delete cell.dataset.layoutHeadingAlignment;delete cell.dataset.layoutWrap;delete cell.dataset.layoutTextWeight;delete cell.dataset.layoutTextColor;delete cell.dataset.layoutDataAlignment;
      const isHeading=row===headingRow;
      const isBody=row.parentElement?.tagName==='TBODY';
      if(table.classList.contains('apex-shared-layout')){
        // Preview and production share a compact baseline. Module selectors
        // must not silently change the saved grid's text metrics or spacing.
        const compact=layout.appearance?.density==='compact';
        const compactItems=table.dataset.layoutMetrics==='compact-items';
        const blockPadding=compact?6:compactItems?10:11;
        const inlinePadding=compactItems?(numberColumn(key)?6:7):12;
        cell.style.setProperty('padding',`var(--apex-flow-padding, ${blockPadding}px ${inlinePadding}px)`,'important');
        cell.style.setProperty('font-size','var(--apex-flow-type, '+(isHeading?(compactItems?'10px':'11px'):(compactItems?'11px':'12.5px'))+')','important');
        cell.style.setProperty('line-height',compact?'1.35':'1.45','important');
        cell.style.setProperty('height',isHeading?'40px':'auto','important');
      }
      borderFormat(cell,formatting.table,region(row,rows,key));
      // Filter controls retain their established input typography. Their widths,
      // visibility and order still follow the same keyed heading and data column.
      if(!isHeading&&!isBody)continue;
      const area=isHeading?'header':'body',group=formatting[area]||{},column=settings[key]?.formatting?.[area]||{};
      const effective={...group,...column};
      const list=isHeading?[headingRow]:dataRows;
      borderFormat(cell,group,region(row,list,key));
      let first=keys.indexOf(key),last=first;
      if(['outside','inside'].includes(column.borders)){
        const signature=spec=>JSON.stringify([spec?.borders,spec?.border_width,spec?.border_color]);
        const same=other=>signature(settings[other]?.formatting?.[area])===signature(column);
        while(first>0&&same(keys[first-1]))first--;
        while(last<keys.length-1&&same(keys[last+1]))last++;
      }
      borderFormat(cell,column,region(row,list,key,first,last));
      const field=isHeading?'header_alignment':'body_alignment';
      const alignment=personal[key]?.[field]??group.alignment??settings[key]?.[field];
      if(['left','center','right'].includes(alignment)){
        cell.style.setProperty('text-align','var(--apex-flow-align, '+alignment+')','important');
        if(isHeading)cell.dataset.layoutHeadingAlignment=alignment;
        if(isBody){cell.dataset.layoutDataAlignment=alignment;cell.style.setProperty('--personal-cell-alignment',alignment);}
      }
      const background=formatColor(effective.background_color,'background'),color=formatColor(effective.text_color,'text');
      if(background)cell.style.setProperty('background-color',background,'important');
      if(color){cell.style.setProperty('color',color,'important');cell.dataset.layoutTextColor='1';}
      if(typeof effective.bold==='boolean'){cell.style.setProperty('font-weight',effective.bold?'700':'400','important');cell.dataset.layoutTextWeight='1';}
      if(typeof effective.wrap_text==='boolean'){
        cell.dataset.layoutWrap=String(effective.wrap_text);
        cell.style.setProperty('white-space',effective.wrap_text?'normal':'nowrap','important');
        cell.style.setProperty('overflow-wrap',effective.wrap_text&&columnDef(table,key).wrap_allowed?'break-word':'normal','important');
        cell.style.setProperty('word-break','normal','important');
      }
      if(Number.isInteger(effective.height)&&effective.height>=24&&effective.height<=160)cell.style.setProperty('height',effective.height+'px','important');
      if(isBody)exactNumberDisplay(cell,effective.numeric_format||'source',key);
    }
  }
  function applyLayout(table, layout={}, def=null) {
    if(def)definitions.set(table.dataset.layoutKey,def);
    const saved=bindKeys(table), settings=clone(layout.columns||{});
    const poEditor=table.matches('.ops-po-editor-grid[data-layout-key="operations.order_entry_lines"]');
    const editorMinimum=poEditor?table.style.getPropertyValue('--ops-editor-min-width'):'';
    renderings.set(table,{layout,def});
    if(definition(table)?.default_sizing==='source'){
      if(!saved.sourceBaseline)saved.sourceBaseline={style:table.getAttribute('style'),classes:new Set(table.classList),tableMinimum:getComputedStyle(table).minWidth,
        widths:new Map(headers(table).map(head=>[keyOf(head),head.getBoundingClientRect().width])),
        minima:new Map(headers(table).map(head=>[keyOf(head),parseFloat(getComputedStyle(head).minWidth)||0])),
        nodes:new Map([...ownedRows(table).flatMap(row=>[...row.cells]),...table.querySelectorAll(':scope > colgroup > col')].map(node=>[node,node.getAttribute('style')]))};
      const configured=layout.has_personal||Object.values(settings).some(spec=>Number.isInteger(spec.width)||spec.body_alignment||spec.header_alignment);
      if(!configured){
        // Source-owned tables keep their native column minima, typography and
        // auto-layout algorithm. Explicit designs use the shared grid below.
        if(saved.sourceCustomized){
          reorder(table,{},false);
          const baseline=saved.sourceBaseline;
          if(baseline.style===null)table.removeAttribute('style');else table.setAttribute('style',baseline.style);
          if(poEditor && editorMinimum)table.style.setProperty('--ops-editor-min-width',editorMinimum);
          for(const name of ['apex-shared-layout','apex-personal-layout','apex-layout-configured'])if(!baseline.classes.has(name))table.classList.remove(name);
          for(const [node,style] of baseline.nodes){
            if(style===null)node.removeAttribute('style');else node.setAttribute('style',style);
            node.classList.remove('apex-layout-wrap-allowed','apex-layout-atomic');
            for(const name of ['layoutHeadingAlignment','layoutWrap','layoutTextWeight','layoutTextColor','layoutDataAlignment','layoutPinned'])delete node.dataset[name];
            exactNumberDisplay(node,'source',keyOf(node));
          }
          for(const name of ['personalBorders','personalDensity','personalWrap'])delete table.dataset[name];
          saved.sourceCustomized=false;
        }
        const restricted=new Set(definition(table)?.restricted_columns||[]);
        for(const row of ownedRows(table))for(const cell of row.cells)if(restricted.has(keyOf(cell)))cell.style.setProperty('display','none','important');
        // Fit the native grid to its actual container. max-content needlessly
        // expands percentage filter controls; auto layout at 100% compresses
        // that surplus while preserving authored minima and nowrap content.
        const sourceMinimum=saved.sourceBaseline.tableMinimum;
        table.style.setProperty('width','100%','important');
        if(poEditor)table.style.setProperty('min-width','max(100%, var(--ops-editor-min-width, 790px))','important');
        else if(/^(?:\d+(?:\.\d+)?px|\d+(?:\.\d+)?%)$/.test(sourceMinimum))table.style.setProperty('min-width','max(100%, '+sourceMinimum+')','important');
        observeContainer(table);
        saved.sourceBaseline.widths=new Map(headers(table).map(head=>[keyOf(head),head.getBoundingClientRect().width]));
        saved.sourceBaseline.minima=new Map(headers(table).map(head=>[keyOf(head),parseFloat(getComputedStyle(head).minWidth)||0]));
        table.dataset.layoutVersion=String(layout.version||0);
        window.ApexTableBorders?.scan(table);
        return;
      }
      if(!saved.sourceCustomized){
        saved.sourceBaseline.widths=new Map(headers(table).map(head=>[keyOf(head),head.getBoundingClientRect().width]));
        saved.sourceBaseline.minima=new Map(headers(table).map(head=>[keyOf(head),parseFloat(getComputedStyle(head).minWidth)||0]));
      }
      saved.sourceCustomized=true;
    }
    table.classList.add('apex-shared-layout');
    observeContainer(table);
    // Registry defaults, persisted preferences and preview all pass through the
    // same width/alignment calculation. Module CSS is never a second grid.
    for(const column of (definition(table)?.columns||[])){
      const current=settings[column.key]||{};
      const numeric=numberColumn(column.key), action=/^(action|actions|edit_line)$/.test(column.key);
      const baseline=column.default_alignment||(numeric?'right':action?'center':'left');
      const sourceWidth=saved.sourceBaseline?.widths.get(column.key),sourceMinimum=saved.sourceBaseline?.minima.get(column.key)||0;
      settings[column.key]={...current,width:Math.max(column.min_width||48,sourceMinimum,current.width||sourceWidth||column.default_width||140),
        header_alignment:current.header_alignment||baseline,body_alignment:current.body_alignment||baseline};
    }
    table.classList.add('apex-table-viewport');
    const personal=layout.personal_columns||{};
    const pageChoice=pageVisibility.get(tableIdentity(table))||new Map();
    reorder(table,settings,!!layout.has_personal || table.hasAttribute('data-personal-preview'));
    if(table.dataset.layoutKey==='operations.order_tracking'){
      for(const row of ownedRows(table)){
        const action=[...row.cells].find(cell=>keyOf(cell)==='edit_line'&&cell.colSpan===1);
        if(action)row.append(action);
      }
    }
    const appearance=layout.appearance||{};
    for(const [attr,key] of [['personalBorders','borders'],['personalDensity','density'],['personalWrap','wrap_text']]){
      const value=appearance[key];
      if(value!==null && value!==undefined)table.dataset[attr]=String(value);else delete table.dataset[attr];
    }
    const preview=table.hasAttribute('data-personal-preview');
    const restrictedKeys=new Set(definition(table)?.restricted_columns||[]);
    const byKey=new Map(headers(table).map(h=>[keyOf(h),h]));
    const protectedKeys=new Set();
    for(const row of ownedRows(table))if(row.parentElement?.tagName==='TBODY')for(const cell of row.cells){
      if(cell.querySelector('input:not([type=hidden]):not(:disabled),select:not(:disabled),textarea:not(:disabled),button:not(:disabled)') || (preview && cell.querySelector('[data-preview-active-control="true"]')))protectedKeys.add(keyOf(cell));
    }
    for(const row of ownedRows(table))for(const cell of row.cells){
      const key=keyOf(cell);if(!byKey.has(key))continue;
      if(!saved.visibility.has(cell))saved.visibility.set(cell,[cell.style.getPropertyValue('display'),cell.style.getPropertyPriority('display')]);
      const [old,priority]=saved.visibility.get(cell);
      if(old)cell.style.setProperty('display',old,priority);else cell.style.removeProperty('display');
      const spec=settings[key]||{}, own=personal[key]||{}, c=columnDef(table,key);
      const chosen=pageChoice.has(key)?pageChoice.get(key):spec.visible;
      const visibilityRequested=preview || pageChoice.has(key) || (typeof own.visible==='boolean') || c.default_visible===false;
      if(visibilityRequested && typeof chosen==='boolean'){
        cell.style.setProperty('display',c.required || protectedKeys.has(key) || chosen?'table-cell':'none','important');
      }
      if(poEditor && cell.hasAttribute('data-class-column')){if(cell.hidden)cell.style.setProperty('display','none','important');else cell.style.removeProperty('display');}
      if(restrictedKeys.has(key))cell.style.setProperty('display','none','important');
      cell.classList.toggle('apex-layout-wrap-allowed',!!c.wrap_allowed);
      cell.classList.toggle('apex-layout-atomic',!c.wrap_allowed);
      if(appearance.wrap_text===false && c.wrap_allowed && !cell.title && !cell.querySelector('input,select,textarea,button')){
        // The existing full text is retained in the DOM and made available on hover.
        cell.title=(cell.textContent||'').trim();cell.dataset.layoutTitle='1';
      }else if(appearance.wrap_text!==false && cell.dataset.layoutTitle==='1'){
        cell.removeAttribute('title');delete cell.dataset.layoutTitle;
      }
    }
    const visibleCount=headers(table).filter(visible).length;
    for(const row of ownedRows(table))if(row.cells.length===1 && row.cells[0].colSpan>1){
      const cell=row.cells[0];if(!saved.spans.has(cell))saved.spans.set(cell,cell.colSpan);
      cell.colSpan=visibleCount||saved.spans.get(cell);
    }
    // A colgroup must follow the same explicit visibility as its actual cells.
    table.querySelectorAll(':scope > colgroup > col').forEach(col=>{
      const key=keyOf(col),own=personal[key]||{},spec=settings[key]||{};
      const chosen=pageChoice.has(key)?pageChoice.get(key):spec.visible;
      if(preview || pageChoice.has(key) || typeof own.visible==='boolean' || columnDef(table,key).default_visible===false)col.style.display=columnDef(table,key).required||protectedKeys.has(key)||chosen!==false?'':'none';
      else col.style.removeProperty('display');
      if(poEditor && col.hasAttribute('data-class-column')){if(col.hidden)col.style.setProperty('display','none','important');else col.style.removeProperty('display');}
      if(restrictedKeys.has(key))col.style.display='none';
    });
    table.classList.toggle('apex-personal-layout',!!layout.has_personal);
    apply(table,settings);
    applyFormatting(table,{...layout,columns:settings});
    // Measure the actual final font/padding, including personal formatting.
    // The fitted pass changes dimensions only, so that presentation is retained.
    if(fitColumns(table,settings,layout))apply(table,settings,true);
    table.dataset.layoutVersion=String(layout.version||0);
    requestAnimationFrame(()=>{syncWarehousePinnedColumns(table);syncPinnedColumns(table);window.ApexTableViewport?.refresh();});
  }
  function availableWidth(container){
    if(!container)return 0;
    const css=getComputedStyle(container);
    return Math.max(0,container.clientWidth-(parseFloat(css.paddingLeft)||0)-(parseFloat(css.paddingRight)||0));
  }
  function sizingRole(column){
    const key=column.key;
    if(/^(select|action|actions|edit_line)$/.test(key))return 'control';
    if(['number','money'].includes(column.format)||numberColumn(key))return 'number';
    if(column.format==='date'||/(^|_)(date|mfg|exp|eta)(_|$)|^(created|updated)$|_at$/.test(key))return 'date';
    if(/(^|_)(status|state|flag|type)(_|$)/.test(key))return 'status';
    // Short reference identities may support wrapping without being flexible
    // descriptive fields. Keep their preferred widths when surplus is available.
    if(/^(po|asn|gr|sus)$/.test(key))return 'reference';
    if(/(^|_)(id|code|ref|reference|number|line|sku|nupco|batch)(_|$)/.test(key)&&!/(details|description|name|location)/.test(key))return 'reference';
    if(column.wrap_allowed||/(item|product|description|remarks|reason|supplier|customer|facility|warehouse|location|title|label|details)/.test(key))return 'description';
    return 'other';
  }
  let measureContext=null;
  const measuredWords=new Map();
  function textWidth(text,css){
    const font=css.font||`${css.fontWeight} ${css.fontSize} ${css.fontFamily}`;
    const spacing=parseFloat(css.letterSpacing)||0,key=JSON.stringify([font,spacing,text]);
    if(measuredWords.has(key))return measuredWords.get(key);
    if(!measureContext)measureContext=document.createElement('canvas').getContext('2d');
    measureContext.font=font;
    const width=measureContext.measureText(text).width+Math.max(0,text.length-1)*spacing;
    if(measuredWords.size>=512)measuredWords.delete(measuredWords.keys().next().value);
    measuredWords.set(key,width);return width;
  }
  function numericMetrics(head,column,cells,preserveDigits=false){
    const css=getComputedStyle(head);
    let label=column.label||head.textContent||'';
    if(css.textTransform==='uppercase')label=label.toUpperCase();
    else if(css.textTransform==='lowercase')label=label.toLowerCase();
    else if(css.textTransform==='capitalize')label=label.replace(/\b\p{L}/gu,letter=>letter.toUpperCase());
    const word=Math.max(0,...label.trim().split(/[\s\u00ad]+/).map(value=>textWidth(value,css)));
    const body=cells.find(cell=>cell.parentElement?.parentElement?.tagName==='TBODY');
    const text=body?.querySelector('.ops-quantity,.ops-money,strong,input')||body||head;
    const bodyCss=getComputedStyle(text);
    // A stable number budget keeps actual and representative rows on one grid;
    // exceptional longer values still retain their source-defined minima.
    let digits=textWidth(column.format==='money'?'99,999.999':'999,999',bodyCss);
    // A source may require every quantity digit to stay visible, including
    // exceptional BIGINT values. This changes render minima, never saved widths.
    if(preserveDigits)for(const cell of cells){
      if(cell.parentElement?.parentElement?.tagName!=='TBODY')continue;
      const value=cell.querySelector(':scope > strong')||cell;
      const text=(value.textContent||'').trim();
      if(/^-?[\d,]+(?:\.\d+)?$/.test(text))digits=Math.max(digits,textWidth(text,getComputedStyle(value)));
    }
    const content=Math.ceil(Math.max(word,digits))+1;
    const border=(parseFloat(css.borderLeftWidth)||0)+(parseFloat(css.borderRightWidth)||0);
    const left=parseFloat(css.paddingLeft)||0,right=parseFloat(css.paddingRight)||0;
    const compactLeft=Math.min(left,6),compactRight=Math.min(right,6);
    return {content,border,left,right,compactLeft,compactRight,min:content+border+compactLeft+compactRight};
  }
  function fitColumns(table,settings,layout={}){
    const room=availableWidth(table.parentElement);
    if(room<=0)return false; // Closed dialogs are fitted by the observer when opened.
    const baseline=remember(table).sourceBaseline;
    const shown=headers(table).filter(visible);
    const preserveDigits=table.dataset.layoutPreserveDigits==='true';
    let total=shown.reduce((sum,head)=>sum+(settings[keyOf(head)]?.width||0),0);
    if(Math.abs(total-room)<.01&&!preserveDigits)return false;
    const cellsByKey=new Map();
    if(total>room||preserveDigits)for(const row of ownedRows(table))for(const cell of row.cells){
      const key=keyOf(cell);if(!key||cell.colSpan!==1||cell.rowSpan!==1)continue;
      if(!cellsByKey.has(key))cellsByKey.set(key,[]);cellsByKey.get(key).push(cell);
    }
    if(preserveDigits){
      for(const head of shown){const key=keyOf(head),column=columnDef(table,key),spec=settings[key];
        if(spec&&sizingRole(column)==='number')spec.width=Math.max(spec.width,numericMetrics(head,column,cellsByKey.get(key)||[],true).min);
      }
      total=shown.reduce((sum,head)=>sum+(settings[keyOf(head)]?.width||0),0);
    }
    const columns=shown.map(head=>{
      const key=keyOf(head),column=columnDef(table,key),spec=settings[key];
      if(!spec)return null;
      const role=sizingRole(column),preferred=spec.width;
      // An opt-in source default can reserve readable description space while
      // preserving every valid narrower width an Admin or user explicitly saved.
      const defaultMinimum=Number.isFinite(layout.columns?.[key]?.width)?0:(column.default_min_width||0);
      const authoredMinimum=Math.max(column.min_width||48,baseline?.minima.get(key)||0,defaultMinimum);
      // Source minima are authoritative. Generic definitions also retain a
      // modest readable floor; an explicitly narrower preferred width remains
      // valid. No cell text, progress row or record count controls this grid.
      const numeric=role==='number'&&(total>room||preserveDigits)?numericMetrics(head,column,cellsByKey.get(key)||[],preserveDigits):null;
      const readable=role==='description'?160:role==='date'?116:role==='reference'?96:numeric?numeric.min:role==='status'?84:role==='control'?preferred:96;
      return {key,role,preferred,width:preferred,numeric,min:Math.max(authoredMinimum,Math.min(preferred,readable))};
    }).filter(Boolean);
    if(!columns.length)return false;
    if(total<room){
      // Preferred widths are the baseline, never overwritten. Descriptions get
      // the surplus even when every column is personalized. Numeric-only grids
      // fill proportionally to their own preferred widths rather than equally.
      let grow=columns.filter(column=>column.role==='description');
      if(!grow.length)grow=columns.filter(column=>column.role==='reference'||column.role==='other');
      if(!grow.length)grow=columns.filter(column=>column.role!=='control');
      if(!grow.length)grow=columns;
      const weight=grow.reduce((sum,column)=>sum+column.preferred,0),extra=room-total;
      for(const column of grow)column.width+=extra*column.preferred/weight;
    }else if(total>room){
      let excess=total-room;
      // Compact quantities/references first. Item descriptions keep their
      // authored priority and shrink only if that compact grid still cannot fit.
      for(const group of [columns.filter(column=>column.role!=='description'),columns.filter(column=>column.role==='description')]){
        const capacity=group.reduce((sum,column)=>sum+Math.max(0,column.width-column.min),0);
        if(!capacity)continue;
        const reduction=Math.min(excess,capacity);
        for(const column of group)column.width-=reduction*Math.max(0,column.width-column.min)/capacity;
        excess-=reduction;if(excess<.01)break;
      }
      // Remaining excess is real horizontal overflow at readable minima, owned
      // by the existing local table viewport rather than the browser page.
    }
    const paddingWrites=[];
    for(const column of columns){
      settings[column.key].width=column.width;
      if(!column.numeric||(!preserveDigits&&column.width>=column.preferred-.01))continue;
      const measure=column.numeric;
      const padding=Math.max(0,(column.width-measure.content-measure.border)/2);
      // Only compressed numeric cells need less horizontal padding. Expansion
      // starts from the unchanged source/personal formatting on the next pass.
      for(const cell of cellsByKey.get(column.key)||[]){
        const css=getComputedStyle(cell),left=parseFloat(css.paddingLeft)||0,right=parseFloat(css.paddingRight)||0;
        const fittedLeft=Math.min(left,Math.max(Math.min(left,6),padding));
        const fittedRight=Math.min(right,Math.max(Math.min(right,6),padding));
        if(fittedLeft<left-.01||fittedRight<right-.01)paddingWrites.push([cell,`${css.paddingTop} ${fittedRight}px ${css.paddingBottom} ${fittedLeft}px`]);
      }
    }
    for(const [cell,padding] of paddingWrites)cell.style.setProperty('padding','var(--apex-flow-padding, '+padding+')','important');
    return true;
  }
  const containers=new WeakMap();
  const pendingFits=new Set();let fitFrame=0;
  function scheduleFit(table){
    pendingFits.add(table);if(fitFrame)return;
    fitFrame=requestAnimationFrame(()=>{fitFrame=0;const pending=[...pendingFits];pendingFits.clear();
      for(const target of pending){if(!target.isConnected)continue;const saved=renderings.get(target);if(saved)applyLayout(target,saved.layout,saved.def);}
    });
  }
  const containerObserver=typeof ResizeObserver==='undefined'?null:new ResizeObserver(entries=>{
    for(const entry of entries){const value=containers.get(entry.target),width=availableWidth(entry.target);if(!value||Math.abs(value.width-width)<.5)continue;value.width=width;
      for(const table of value.tables){if(!table.isConnected){value.tables.delete(table);continue;}scheduleFit(table);}
    }
  });
  function observeContainer(table){
    const parent=table.parentElement;if(!parent)return;
    let value=containers.get(parent);if(!value){value={width:availableWidth(parent),tables:new Set()};containers.set(parent,value);containerObserver?.observe(parent);}value.tables.add(table);
  }
  function refitLoadedFonts(){
    measuredWords.clear();
    document.querySelectorAll('table[data-layout-key]').forEach(table=>{if(renderings.has(table))scheduleFit(table);});
  }
  document.fonts?.ready.then(refitLoadedFonts);
  document.fonts?.addEventListener('loadingdone',refitLoadedFonts);
  function syncPinnedColumns(table){
    let offset=0;
    const pinned=headers(table).filter(h=>visible(h)&&columnDef(table,keyOf(h)).sticky_right).reverse();
    for(const head of pinned){const key=keyOf(head);for(const row of ownedRows(table))for(const cell of row.cells){if(keyOf(cell)!==key||cell.colSpan!==1)continue;
      cell.dataset.layoutPinned='right';cell.style.setProperty('position','sticky','important');cell.style.setProperty('right',offset+'px','important');cell.style.setProperty('z-index',cell.tagName==='TH'?'14':'4');
    }offset+=head.getBoundingClientRect().width;}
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
    if(!saved)applyLayout(table,layouts.get(tableIdentity(table))||{});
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
    const current=layouts.get(tableIdentity(table))||{version:0,columns:{}};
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
        const saveUrl=new URL(config.dataset.saveBase+encodeURIComponent(table.dataset.layoutKey),location.href);
        const workspace=document.documentElement.dataset.workspace;
        if(workspace)saveUrl.searchParams.set('workspace',workspace);
        const response=await fetch(saveUrl,{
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
    const identity=tableIdentity(table),disposition=readDispositions.get(identity),current=layouts.get(identity);
    if(disposition?.state==='denied'){table.hidden=true;table.dataset.layoutAccessRevoked='1';table.dataset.layoutReadState='denied';return;}
    if(!current){
      if(disposition?.state==='retired'||table.dataset.layoutReadState==='prepared')table.dataset.layoutReadState='ready';
      else if(disposition?.state==='unavailable')layoutReadNotice(table,disposition.message);
      return;
    }
    const saved=remember(table);
    if(!active||active.table!==table)applyLayout(table,current);
    if(!['failed','denied'].includes(table.dataset.layoutReadState))table.dataset.layoutReadState='ready';
    if(canEdit && globalManager && !saved.button){
      const button=document.createElement('button');button.type='button';button.className='btn btn-ghost btn-small apex-table-layout-trigger';
      button.textContent='Table Layout';button.title='Admin: column width and alignment only';button.addEventListener('click',()=>openEditor(table,button));
      const wrapper=table.closest('.table-wrap')||table.parentElement;
      const toolbar=document.createElement('div');toolbar.className='apex-table-layout-toolbar';toolbar.append(button);toolbar._layoutTable=table;wrapper.parentElement.insertBefore(toolbar,wrapper);saved.button=button;
    }
  }
  async function scan(force=false) {
    if(reading){rescanPending=true;return;}
    if(active && !active.table.isConnected && !active.saving)finish(false);
    document.querySelectorAll('.apex-table-layout-toolbar').forEach(bar=>{if(bar._layoutTable&&!bar._layoutTable.isConnected)bar.remove();});
    document.querySelectorAll('.apex-layout-read-notice').forEach(notice=>{if(!notice._layoutTable?.isConnected)notice.remove();});
    // Hidden history dialogs and collapsed sections have no live table yet.
    // Their saved appearance is requested when their actual host is opened.
    const tables=[...document.querySelectorAll(eligibleSelector)].filter(table=>tableHostOpen(table)||(force&&table.dataset.layoutAccessRevoked==='1'));
    const groups=new Map();
    for(const table of tables){
      const identity=tableIdentity(table);if(!force&&requested.has(identity))continue;
      const scope=invoiceScope(table);if(!groups.has(scope))groups.set(scope,new Set());
      groups.get(scope).add(table.dataset.layoutKey);
    }
    if(groups.size)reading=true;
    for(const [scope,keySet] of groups){
      const keys=[...keySet],scopedTables=tables.filter(table=>invoiceScope(table)===scope);
      keys.forEach(key=>requested.add(layoutIdentity(key,scope)));
      const url=new URL(configUrl,location.href);keys.forEach(k=>url.searchParams.append('key',k));
      if(scope)url.searchParams.set('invoice_view',scope);
      try{
        const {response,data}=await readConfiguration(url);
        if(response.status===401 || response.status===403){tables.forEach(t=>{t.hidden=true;});throw Object.assign(new Error('Your session or table access changed. Sign in or refresh the page.'),{status:response.status});}
        if(!response.ok && !(response.headers.get('Content-Type')||'').includes('application/json'))throw Object.assign(new Error('The server could not load your table layout. Please retry.'),{status:response.status});
        if(response.redirected || !(response.headers.get('Content-Type')||'').includes('application/json')){tables.forEach(t=>{t.hidden=true;});throw Object.assign(new Error('Your authenticated session changed. Refresh the page to continue.'),{status:401});}
        if(!response.ok||!data?.ok)throw Object.assign(new Error(data?.error||'Unable to read your table layout.'),{status:response.status});
        canEdit=globalManager&&!!data.can_edit;
        // Current server definitions always replace stale in-memory metadata.
        // Retired tables remain ordinary operational markup, without a phantom
        // customization entry or a stale saved layout applied to their columns.
        for(const key of keys)if(!data.definitions?.[key]){layouts.delete(layoutIdentity(key,scope));definitions.delete(key);}
        Object.entries(data.layouts||{}).forEach(([k,v])=>layouts.set(layoutIdentity(k,scope),v));
        Object.entries(data.definitions||{}).forEach(([k,v])=>definitions.set(k,v));
        for(const key of data.denied_keys||[]){layouts.delete(layoutIdentity(key,scope));definitions.delete(key);scopedTables.filter(t=>t.dataset.layoutKey===key).forEach(t=>{t.hidden=true;t.dataset.layoutAccessRevoked='1';});}
        scopedTables.forEach(t=>{if(data.layouts?.[t.dataset.layoutKey] && t.dataset.layoutAccessRevoked==='1'){t.hidden=false;delete t.dataset.layoutAccessRevoked;}});
        const unavailable=new Set(data.unavailable_keys||[]);
        // Keep the server's read outcome for later replacement tables as well.
        // A missing retired definition is a default-render fallback; denied keys
        // remain hidden and unavailable definitions keep their local Retry.
        for(const key of keys){
          const issue=data.catalog_status?.issues?.find(item=>item.table_key===key);
          const state=data.denied_keys?.includes(key)?'denied':unavailable.has(key)?'unavailable':data.layouts?.[key]?'ready':'retired';
          readDispositions.set(layoutIdentity(key,scope),{state,message:'This table’s saved appearance is unavailable. '+(issue?.reason||'Its current definition needs attention.')});
        }
        scopedTables.forEach(table=>{
          if(!keys.includes(table.dataset.layoutKey))return;
          const issue=data.catalog_status?.issues?.find(item=>item.table_key===table.dataset.layoutKey);
          if(unavailable.has(table.dataset.layoutKey))layoutReadNotice(table,'This table’s saved appearance is unavailable. '+(issue?.reason||'Its current definition needs attention.'));
          else if(data.denied_keys?.includes(table.dataset.layoutKey)){layoutReadNotice(table,globalManager?'Your account no longer has access to this table.':'',false);table.dataset.layoutReadState='denied';}
          else layoutReadNotice(table);
        });
        if(managerNotice&&!unavailable.size&&!data.denied_keys?.length){managerNotice.textContent=managerNoticeDefault;managerNotice.classList.remove('is-error');}
        lastRead=Date.now();
      }catch(error){
        keys.forEach(k=>requested.delete(layoutIdentity(k,scope)));
        const text=[401,403].includes(error.status)?error.message:'Saved table settings could not load. '+(error.message||'Retry when ready.');
        scopedTables.filter(table=>keys.includes(table.dataset.layoutKey)).forEach(table=>layoutReadNotice(table,text,![401,403].includes(error.status)));
        const notice=document.getElementById('tableLayoutManagerMessage');if(notice){notice.textContent=text;notice.classList.add('is-error');}
        if(globalManager&&!managerReady&&[401,403].includes(error.status))managerLoading?.fail(error);
      }
    }
    reading=false;
    tables.forEach(table=>{attach(table);activatedTables.add(table);});
    if(globalManager&&!managerReady){managerReady=true;managerLoading?.done();}
    if(rescanPending){rescanPending=false;schedule();}
  }
  function schedule(){if(scheduled)return;scheduled=true;requestAnimationFrame(()=>{scheduled=false;scan();});}
  const observer=new MutationObserver(records=>{
    if(records.some(r=>r.type==='attributes' ? (r.attributeName==='data-invoice-view' || (!r.target.closest?.('table') && [...r.target.querySelectorAll?.(eligibleSelector)||[]].some(table=>!activatedTables.has(table)&&tableHostOpen(table)))) : [...r.addedNodes].some(n=>n.nodeType===1&&(n.matches?.('table,tbody,tr,thead')||n.querySelector?.('table[data-layout-key]')))))schedule();
  });
  observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['data-invoice-view','hidden','open','aria-hidden','class','style']});
  document.addEventListener('apex:invoice-results-updated',schedule);
  document.addEventListener('apex:po-editor-columns-updated',schedule);
  // Existing page column choosers remain usable. Their explicit choices take
  // precedence for this page only; My Profile still owns the central layout.
  // Preserve each chooser's established export/persistence behavior unchanged.
  const choosers=[
    {open:'opsColumnsButton',apply:'opsApplyColumns',table:'#opsTable',choices:'#opsColumnList input[type=checkbox]'},
    {open:'invoiceColumnsButton',apply:'invoiceColumnsApply',table:'.invoice-list-table',choices:'#invoiceColumnList input[type=checkbox]'},
    {open:'opsBookingColumnsButton',apply:'opsBookingColumnsDone',table:'#opsBookingTable',choices:'[data-booking-column-choice]',booking:true}
  ];
  document.addEventListener('click',event=>{
    for(const chooser of choosers){
      const opening=event.target.closest?.('#'+chooser.open), applying=event.target.closest?.('#'+chooser.apply);
      if(!opening&&!applying)continue;
      const table=document.querySelector(chooser.table);if(!table)continue;
      const choiceKey=input=>input.dataset.bookingColumnChoice||input.value;
      if(opening)setTimeout(()=>{
        const byKey=new Map(headers(table).map(h=>[keyOf(h),h]));
        document.querySelectorAll(chooser.choices).forEach(input=>{
          const head=byKey.get(choiceKey(input));if(!head)return;
          const checked=input.disabled||visible(head);
          if(input.checked!==checked){input.checked=checked;if(chooser.booking)input.dispatchEvent(new Event('change',{bubbles:true}));}
        });
      });
      if(applying){
        pageVisibility.set(tableIdentity(table),new Map([...document.querySelectorAll(chooser.choices)].map(input=>[choiceKey(input),input.disabled||input.checked])));
        queueMicrotask(schedule);
      }
    }
  },true);
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&active&&!active.saving){e.preventDefault();finish(false);}});
  // Opening the table layout controls changes presentation only.
  let channel=null;
  try{if('BroadcastChannel' in window){channel=new BroadcastChannel('apex-personal-layouts');channel.onmessage=event=>{if(event.data?.type==='layout-saved'){invalidate(event.data.table_key,event.data.invoice_view||'');}};}}catch(_){/* Preferences remain on PostgreSQL. */}
  // An open table keeps its current layout until explicit navigation or a local edit.
  document.addEventListener('apex:authorization-changed',()=>scan(true));
  window.ApexTableLayouts=Object.freeze({
    apply:applyLayout,
    headers,
    definition:key=>definitions.get(key),
    refresh:()=>scan(true),
    changed:(key,layout,def)=>{
      const scope=layout.invoice_view||'',identity=layoutIdentity(key,scope);
      if(def)definitions.set(key,def);layouts.set(identity,layout);
      document.querySelectorAll(eligibleSelector).forEach(t=>{if(tableIdentity(t)===identity)applyLayout(t,layout);});
      invalidate(key,scope);schedule();
      try{channel?.postMessage({type:'layout-saved',table_key:key,invoice_view:scope});}catch(_){}
      document.dispatchEvent(new CustomEvent('apex:table-layout-saved',{detail:{table_key:key,invoice_view:scope}}));
    }
  });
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
