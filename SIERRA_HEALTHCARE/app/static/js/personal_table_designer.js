/* Visual, user-scoped table formatting. Samples are generated locally. Only
 * validated presentation preferences are sent to the existing preference API. */
(() => {
  'use strict';
  const root=document.getElementById('personalTableDesigner');
  if(!root)return;
  const $=id=>document.getElementById(id), clone=value=>JSON.parse(JSON.stringify(value||{}));
  const element=(tag,className,text)=>{const node=document.createElement(tag);if(className)node.className=className;if(text!==undefined)node.textContent=text;return node;};
  const key=root.dataset.tableKey,base=root.dataset.personalBase,preview=$('designerPreview'),columnList=$('designerColumnList'),editing=$('designerEditingArea');
  const invoiceViewSelect=$('designerInvoiceView');let invoiceView=root.dataset.invoiceView||'';
  const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
  const colors=[['','Existing / Inherit'],['surface','Surface'],['muted','Muted'],['accent','ERP Accent'],['info','Blue'],['success','Green'],['warning','Amber'],['danger','Red']];
  root.querySelectorAll('[data-designer-color]').forEach(select=>colors.forEach(([value,label])=>{const option=element('option','',label);option.value=value;select.append(option);}));
  let current=null,busy=false,dirty=false,generation=0,dragKey=null,coalesce=null,authReading=false;
  let previewFrame=null,previewSignature='',previewMetrics=null,previewContext='',previewResizeQueued=false,previewHandles=[];
  let previewState='idle',previewPending=null,previewCompletion=Promise.resolve(),previewTimer=null;
  const screenToolbar=$('designerScreenToolbar');let screenOpen=false;
  const previewTable=()=>previewFrame?.contentWindow?.ApexTablePreview?.table||null;
  const previewNodes=selector=>previewTable()?.querySelectorAll(selector)||[];
  let selection={kind:'table',all:true,keys:[],anchor:null},undo=[],redo=[];
  const scoped=url=>{const result=new URL(url,location.href);const workspace=document.documentElement.dataset.workspace;if(workspace)result.searchParams.set('workspace',workspace);if(invoiceViewSelect){if(invoiceView)result.searchParams.set('invoice_view',invoiceView);else result.searchParams.delete('invoice_view');}return result;};
  const scopePayload=()=>invoiceView?{shared_version:current?.saved.shared_version||0}:{};
  function updateInvoiceScopeHint(){
    if(!invoiceViewSelect)return;
    const label=invoiceViewSelect.selectedOptions[0]?.textContent||'this invoice view';
    $('designerInvoicePreferenceHint').textContent=!invoiceView?'Shared settings remain available to invoice views without their own design.':current?.saved.inherited_shared?'Using your shared settings. Save Design creates a separate design for '+label+'.':'This design is saved for '+label+'.';
    $('designerScopeDescription').textContent=invoiceView?'Your design applies to this table in '+label+'.':'Your shared design applies to invoice views without their own table design.';
  }
  function notice(text,error=false){$('designerMessage').textContent=text;$('designerMessage').classList.toggle('is-error',error);}
  function showCatalogStatus(value){
    const status=$('designerCatalogStatus');if(!status)return;
    const copy=status.querySelector('[data-catalog-message]'),list=status.querySelector('[data-catalog-issues]');
    const issues=Array.isArray(value?.issues)?value.issues:[];
    copy.textContent=value?.message||'';list.replaceChildren();
    for(const issue of issues){
      const row=element('li'),name=element('strong','',[issue.module,issue.label||issue.table_key].filter(Boolean).join(' · '));
      row.dataset.tableKey=issue.table_key||'';
      row.append(name,element('span','',issue.reason||'This table is temporarily unavailable. Retry after its configuration is corrected.'));list.append(row);
    }
    list.hidden=!issues.length;status.hidden=!copy.textContent&&!issues.length;
  }
  function tableUnavailableText(data){
    const issue=data.catalog_status?.issues?.find(item=>item.table_key===key);
    if(!issue&&!data.unavailable_keys?.includes(key))return '';
    return [issue?.label||current?.definition?.label||'This table',issue?.reason||'The current table configuration could not be loaded. Retry Loading when ready.'].join(' · ');
  }
  const column=columnKey=>current?.definition.columns.find(item=>item.key===columnKey);
  function setBusy(value){busy=value;editing.inert=value;root.setAttribute('aria-busy',String(value));$('designerReload').disabled=value;if(invoiceViewSelect)invoiceViewSelect.disabled=value;if(current)syncControls();}
  const blankDraft=()=>({columns:{},appearance:{borders:null,density:null,wrap_text:null}});
  function draftFrom(saved){return {columns:clone(saved.columns),appearance:clone(saved.appearance)};}
  function mark(){
    dirty=!!current&&JSON.stringify(current.draft)!==JSON.stringify(draftFrom(current.saved));
    root.dataset.workspaceDirty=String(dirty);
    const status=$('designerSaveStatus');status.textContent=busy?'Saving…':dirty?'Unsaved changes':'Saved design';status.classList.toggle('is-dirty',dirty);
    $('designerUndo').disabled=busy||!undo.length;$('designerRedo').disabled=busy||!redo.length;$('designerSave').disabled=busy||!current||previewState!=='ready';$('designerScreenPreview').disabled=previewState!=='ready';
  }
  function effective(){
    if(!current)return {columns:{},appearance:{}};
    const result=clone(current.defaults),cols=result.columns||(result.columns={});
    result.has_personal=Boolean(Object.keys(current.draft.columns).length||Object.values(current.draft.appearance||{}).some(value=>value!==null&&value!==undefined&&(typeof value!=='object'||Object.keys(value).length)));
    result.personal_columns=clone(current.draft.columns);
    current.definition.columns.forEach((c,i)=>{cols[c.key]={visible:c.default_visible!==false,position:i,...(cols[c.key]||{}),...(current.draft.columns[c.key]||{})};});
    const movable=current.definition.columns.filter(c=>!c.fixed_position).sort((a,b)=>{
      const ar=Number.isInteger(current.draft.columns[a.key]?.position)?0:1,br=Number.isInteger(current.draft.columns[b.key]?.position)?0:1;
      return ar-br||cols[a.key].position-cols[b.key].position||a.position-b.position;
    });
    current.definition.columns.forEach((c,i)=>{const target=c.fixed_position?c:movable.shift();cols[target.key].position=i;});
    result.appearance={...(result.appearance||{}),...(current.draft.appearance||{})};return result;
  }
  function order(){const values=effective().columns;return [...current.definition.columns].sort((a,b)=>(values[a.key]?.position??0)-(values[b.key]?.position??0));}
  function selectedKeys(){return selection.all?current.definition.columns.map(c=>c.key):selection.keys.filter(value=>column(value));}
  function sections(){return selection.kind==='table'?['header','body']:[selection.kind];}
  function prune(){
    for(const [columnKey,spec] of Object.entries(current.draft.columns)){
      if(!column(columnKey)){delete current.draft.columns[columnKey];continue;}
      for(const part of ['header','body'])if(spec.formatting?.[part]&&!Object.keys(spec.formatting[part]).length)delete spec.formatting[part];
      if(spec.formatting&&!Object.keys(spec.formatting).length)spec.formatting={};
      if(!Object.keys(spec).length)delete current.draft.columns[columnKey];
    }
    const format=current.draft.appearance.formatting;
    if(format)for(const part of ['table','header','body'])if(format[part]&&!Object.keys(format[part]).length)delete format[part];
  }
  function mutate(fn,group=null,{list=false}={}){
    if(!current||busy)return;
    const before=clone(current.draft),previous=JSON.stringify(before);fn();prune();
    if(previous===JSON.stringify(current.draft))return;
    if(!group||coalesce!==group){undo.push(before);if(undo.length>60)undo.shift();}
    coalesce=group;redo=[];mark();renderPreview();if(list)renderColumns();else markSelection();syncControls();notice('Preview updated. Choose Save Design to keep these settings.');
  }
  function appearanceSection(section){const format=current.draft.appearance.formatting||(current.draft.appearance.formatting={});return format[section]||(format[section]={});}
  function columnSection(columnKey,section){const spec=current.draft.columns[columnKey]||(current.draft.columns[columnKey]={});const format=spec.formatting||(spec.formatting={});return format[section]||(format[section]={});}
  const assign=(object,property,value)=>{if(value===null||value===undefined||value==='')delete object[property];else object[property]=value;};
  function formatSelected(property,value,group=null){
    mutate(()=>{
      let targets=sections();if(property==='numeric_format'||(property==='height'&&selection.kind==='table'))targets=['body'];
      if(selection.kind==='table'&&property.startsWith('border')){
        assign(appearanceSection('table'),property,value);
        for(const section of ['header','body']){
          if(current.draft.appearance.formatting?.[section])delete current.draft.appearance.formatting[section][property];
          for(const spec of Object.values(current.draft.columns))if(spec.formatting?.[section])delete spec.formatting[section][property];
        }
      }else for(const section of targets){
        if(selection.all){
          assign(appearanceSection(section),property,value);
          for(const spec of Object.values(current.draft.columns))if(spec.formatting?.[section])delete spec.formatting[section][property];
        }else for(const columnKey of selectedKeys())assign(columnSection(columnKey,section),property,value);
      }
      if(property==='wrap_text'&&selection.all&&selection.kind==='table')current.draft.appearance.wrap_text=null;
    },group);
  }
  function alignSelected(value){
    mutate(()=>{for(const section of sections()){
      const field=section==='header'?'header_alignment':'body_alignment';
      if(selection.all){assign(appearanceSection(section),'alignment',value);for(const spec of Object.values(current.draft.columns))delete spec[field];}
      else for(const columnKey of selectedKeys()){const spec=current.draft.columns[columnKey]||(current.draft.columns[columnKey]={});assign(spec,field,value);}
    }});
  }
  function common(values){return values.length&&values.every(value=>JSON.stringify(value)===JSON.stringify(values[0]))?values[0]:undefined;}
  function formatValues(property){
    const layout=effective(),format=layout.appearance?.formatting||{};
    if(selection.kind==='table'&&property.startsWith('border'))return [format.table?.[property]??null];
    let parts=sections();if(property==='numeric_format'||(property==='height'&&selection.kind==='table'))parts=['body'];
    return parts.flatMap(section=>selectedKeys().map(columnKey=>layout.columns[columnKey]?.formatting?.[section]?.[property]??format[section]?.[property]??null));
  }
  function syncControls(){
    if(!current)return;
    const layout=effective(),format=layout.appearance?.formatting||{};
    const alignments=sections().flatMap(section=>selectedKeys().map(columnKey=>{
      const field=section==='header'?'header_alignment':'body_alignment';return current.draft.columns[columnKey]?.[field]??format[section]?.alignment??layout.columns[columnKey]?.[field]??null;
    }));
    const alignment=common(alignments);root.querySelectorAll('[data-align]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.align===alignment)));
    for(const [id,property] of [['designerBold','bold'],['designerWrap','wrap_text']]){
      const value=common(formatValues(property));$(id).setAttribute('aria-pressed',value===undefined?'mixed':String(value===true));
    }
    for(const [id,property] of [['designerBorders','borders'],['designerBorderWidth','border_width'],['designerBorderColor','border_color'],['designerBackground','background_color'],['designerTextColor','text_color'],['designerHeight','height'],['designerNumeric','numeric_format']]){
      const input=$(id);if(document.activeElement!==input){const value=common(formatValues(property));input.value=value??(property==='numeric_format'?'source':'');input.title=value===undefined?'Selected columns have different settings':'';}
    }
    $('designerHeightLabel').textContent=selection.kind==='header'?'Heading height':'Row height';$('designerHeight').setAttribute('aria-label',selection.kind==='header'?'Heading height':'Row height');
    $('designerNumeric').disabled=selection.kind==='header'||busy;
    const width=$('designerColumnWidth'),keys=selectedKeys();width.min=String(Math.max(48,...keys.map(value=>column(value)?.min_width||48)));
    if(document.activeElement!==width){const value=common(keys.map(value=>current.draft.columns[value]?.width??null));width.value=value??'';width.placeholder=value===undefined?'Mixed / Auto':'Auto';}
    $('designerDensity').value=current.draft.appearance.density||'';
    const single=!selection.all&&keys.length===1&&!column(keys[0])?.fixed_position;
    const movable=order().filter(c=>!c.fixed_position).map(c=>c.key),index=movable.indexOf(keys[0]);
    $('designerMoveLeft').disabled=busy||!single||index<=0;$('designerMoveRight').disabled=busy||!single||index===movable.length-1;
    mark();
  }
  function select(kind,columnKey,event={}){
    if(!current||busy)return;coalesce=null;
    const keys=order().filter(c=>effective().columns[c.key]?.visible!==false||c.required).map(c=>c.key);
    if(event.shiftKey&&selection.anchor&&selection.kind===kind){const from=keys.indexOf(selection.anchor),to=keys.indexOf(columnKey);selection={kind,all:false,keys:keys.slice(Math.min(from,to),Math.max(from,to)+1),anchor:selection.anchor};}
    else if((event.ctrlKey||event.metaKey)&&!selection.all&&selection.kind===kind){const values=new Set(selection.keys);if(values.has(columnKey)&&values.size>1)values.delete(columnKey);else values.add(columnKey);selection={kind,all:false,keys:[...values],anchor:columnKey};}
    else selection={kind,all:false,keys:[columnKey],anchor:columnKey};
    markSelection();syncControls();
  }
  function markSelection(){
    if(!current)return;const keys=new Set(selectedKeys());
    previewNodes('[data-layout-column]').forEach(cell=>{
      const selected=keys.has(cell.dataset.layoutColumn)&&(selection.kind==='table'||(cell.tagName==='TH'?'header':'body')===selection.kind);
      cell.classList.toggle('designer-selected',selected);cell.setAttribute('aria-selected',String(selected));
      cell.tabIndex=selected&&cell.dataset.layoutColumn===(selection.anchor||selectedKeys()[0])&&(cell.tagName==='TH'||cell.parentElement?.rowIndex===1)?0:-1;
    });
    columnList.querySelectorAll('.designer-column-item').forEach(row=>row.classList.toggle('is-selected',!selection.all&&keys.has(row.dataset.columnKey)));
    root.querySelectorAll('[data-designer-scope]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.designerScope===selection.kind)));
    const name=selection.kind==='table'?'Entire table':selection.kind==='header'?'Headings':'Data columns';
    const description=selection.all?'all columns':selectedKeys().length===1?column(selectedKeys()[0]).label:selectedKeys().length+' columns';
    $('designerSelectionLabel').textContent=name+' · '+description;
  }
  function moveColumn(columnKey,targetKey){
    if(columnKey===targetKey||column(columnKey)?.fixed_position||column(targetKey)?.fixed_position)return;
    mutate(()=>{
      const before=order().map(c=>c.key),movable=before.filter(value=>!column(value).fixed_position),from=movable.indexOf(columnKey),to=movable.indexOf(targetKey);
      if(from<0||to<0)return;movable.splice(from,1);movable.splice(to,0,columnKey);
      const after=before.map(value=>column(value).fixed_position?value:movable.shift());
      after.forEach((value,index)=>{current.draft.columns[value]={...(current.draft.columns[value]||{}),position:index};});
    },null,{list:true});
  }
  function nudge(direction,columnKey=selectedKeys()[0]){const movable=order().filter(c=>!c.fixed_position).map(c=>c.key),index=movable.indexOf(columnKey);if(movable[index+direction])moveColumn(columnKey,movable[index+direction]);}
  function dragHandlers(node,c){
    node.draggable=!c.fixed_position;
    node.addEventListener('dragstart',event=>{if(c.fixed_position||event.target.closest('input,.designer-resize-handle')){event.preventDefault();return;}dragKey=c.key;event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',c.key);node.classList.add('is-dragging');});
    node.addEventListener('dragover',event=>{if(dragKey&&!c.fixed_position){event.preventDefault();event.dataTransfer.dropEffect='move';node.classList.add('is-drop-target');}});
    node.addEventListener('dragleave',()=>node.classList.remove('is-drop-target'));
    node.addEventListener('drop',event=>{event.preventDefault();if(dragKey)moveColumn(dragKey,c.key);dragKey=null;root.querySelectorAll('.is-dragging,.is-drop-target').forEach(value=>value.classList.remove('is-dragging','is-drop-target'));});
    node.addEventListener('dragend',()=>{dragKey=null;root.querySelectorAll('.is-dragging,.is-drop-target').forEach(value=>value.classList.remove('is-dragging','is-drop-target'));});
  }
  function renderColumns(){
    if(!current)return;const search=$('designerColumnSearch').value.trim().toLocaleLowerCase(),values=effective().columns;columnList.replaceChildren();
    for(const c of order().filter(value=>value.label.toLocaleLowerCase().includes(search))){
      const row=element('div','designer-column-item');row.dataset.columnKey=c.key;
      const handle=element('button','designer-column-handle',c.fixed_position?'·':'⠿');handle.type='button';handle.disabled=!!c.fixed_position;handle.setAttribute('aria-label','Move '+c.label);handle.title=c.fixed_position?'Required position':'Drag to arrange, or use Arrow Up / Arrow Down';
      handle.addEventListener('keydown',event=>{if(!['ArrowUp','ArrowDown'].includes(event.key))return;event.preventDefault();nudge(event.key==='ArrowUp'?-1:1,c.key);columnList.querySelector(`[data-column-key="${CSS.escape(c.key)}"] .designer-column-handle`)?.focus();});
      const check=element('input');check.type='checkbox';check.checked=!!c.required||values[c.key]?.visible!==false;check.disabled=!!c.required;check.setAttribute('aria-label','Show '+c.label);check.addEventListener('change',()=>{
        if(!check.checked&&order().filter(value=>values[value.key]?.visible!==false||value.required).length<=1){check.checked=true;notice('Keep at least one column visible.',true);return;}
        mutate(()=>{current.draft.columns[c.key]={...(current.draft.columns[c.key]||{}),visible:check.checked};},null,{list:true});
      });
      const label=element('button','',c.label);label.type='button';label.addEventListener('click',event=>{select(selection.kind==='header'?'header':'body',c.key,event);const cell=previewTable()?.querySelector(`${selection.kind==='header'?'th':'td'}[data-layout-column="${CSS.escape(c.key)}"]`);cell?.scrollIntoView({block:'nearest',inline:'nearest'});});if(c.required)label.append(element('small','','Required'));
      row.append(handle,check,label);dragHandlers(row,c);columnList.append(row);
    }
    markSelection();
  }
  function resizeHandle(th,c){
    const handle=element('button','designer-resize-handle');handle.type='button';handle.setAttribute('aria-label','Resize '+c.label);handle.title='Drag to resize. Double-click to fit. Arrow keys adjust width; Home restores Auto.';
    const resize=(value,group)=>mutate(()=>{current.draft.columns[c.key]={...(current.draft.columns[c.key]||{}),width:Math.max(c.min_width||48,Math.min(900,Math.round(value)))};},group);
    handle.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();});
    handle.addEventListener('dblclick',event=>{
      event.preventDefault();event.stopPropagation();const canvas=document.createElement('canvas'),context=canvas.getContext('2d');context.font=getComputedStyle(th).font;let width=c.min_width||48;
      for(const cell of previewNodes(`[data-layout-column="${CSS.escape(c.key)}"]`))width=Math.max(width,context.measureText((cell.innerText||'').trim().slice(0,220)).width+30);
      resize(width);select('header',c.key);
    });
    handle.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home'].includes(event.key))return;event.preventDefault();event.stopPropagation();select('header',c.key);if(event.key==='Home')mutate(()=>{if(current.draft.columns[c.key])delete current.draft.columns[c.key].width;});else resize(th.getBoundingClientRect().width+(event.key==='ArrowRight'?10:-10));});
    handle.addEventListener('pointerdown',event=>{
      if(event.button!==0||busy)return;event.preventDefault();event.stopPropagation();select('header',c.key);
      const x=event.clientX,start=th.getBoundingClientRect().width,group={};handle.setPointerCapture(event.pointerId);
      const move=next=>resize(start+next.clientX-x,group),end=()=>{handle.removeEventListener('pointermove',move);handle.removeEventListener('pointerup',end);handle.removeEventListener('pointercancel',end);coalesce=null;};
      handle.addEventListener('pointermove',move);handle.addEventListener('pointerup',end);handle.addEventListener('pointercancel',end);
    });(th.closest('dialog')||th.ownerDocument.body).append(handle);previewHandles.push({th,handle});
  }
  function positionResizeHandles(){
    for(const {th,handle} of previewHandles){
      const rect=th.getBoundingClientRect();handle.hidden=!rect.width||!rect.height;
      handle.style.left=(rect.right-9)+'px';handle.style.top=rect.top+'px';handle.style.height=rect.height+'px';
    }
  }
  function bindPreviewTable(table){
    previewHandles=[];
    table.setAttribute('role','grid');table.setAttribute('aria-label',current.definition.label+' sample design');
    for(const th of previewFrame.contentWindow.ApexTableLayouts.headers(table)){
      const c=column(th.dataset.layoutColumn);if(!c)continue;
      th.tabIndex=0;th.addEventListener('click',event=>{if(!event.target.closest('.designer-resize-handle'))select('header',c.key,event);});
      dragHandlers(th,c);resizeHandle(th,c);
    }
    for(const td of table.querySelectorAll('tbody [data-layout-column]')){
      if(td.closest('table')!==table)continue;td.setAttribute('role','gridcell');td.tabIndex=-1;
      td.addEventListener('click',event=>select('body',td.dataset.layoutColumn,event));
    }
    table.addEventListener('keydown',event=>{
      if(event.target.closest('.designer-resize-handle'))return;
      const cell=event.target.closest('[data-layout-column]');if(!cell)return;
      const ckey=cell.dataset.layoutColumn,kind=cell.tagName==='TH'?'header':'body';
      if(['Enter',' '].includes(event.key)){event.preventDefault();select(kind,ckey,event);return;}
      if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;
      event.preventDefault();const cols=order().filter(c=>effective().columns[c.key].visible!==false||c.required),index=cols.findIndex(c=>c.key===ckey);
      const next=cols[Math.max(0,Math.min(cols.length-1,index+(event.key==='ArrowLeft'?-1:event.key==='ArrowRight'?1:0)))];
      const nextKind=event.key==='ArrowUp'?'header':event.key==='ArrowDown'?'body':kind;select(nextKind,next.key,event);
      table.querySelector(`${nextKind==='header'?'th':'td'}[data-layout-column="${CSS.escape(next.key)}"]`)?.focus({preventScroll:true});
      table.querySelector(`${nextKind==='header'?'th':'td'}[data-layout-column="${CSS.escape(next.key)}"]`)?.scrollIntoView({block:'nearest',inline:'nearest'});
    });
    previewFrame.contentWindow.addEventListener('scroll',positionResizeHandles,true);
  }
  function viewportPreview(){
    previewResizeQueued=false;if(!previewFrame)return;
    const width=document.documentElement.clientWidth,height=window.innerHeight;
    if(previewFrame.style.width!==width+'px')previewFrame.style.width=width+'px';
    if(previewFrame.style.height!==height+'px')previewFrame.style.height=height+'px';
    cropPreview();
  }
  function cropPreview(){
    if(!previewFrame||!previewMetrics)return;
    const m=previewMetrics,screen=screenOpen;
    previewFrame.style.transform=screen?'none':`translate(${-m.left}px,${-m.top}px)`;
    const crop=$('designerPreviewCrop');if(crop){crop.style.width=Math.ceil(m.width)+'px';crop.style.height=Math.ceil(m.height)+'px';}
    const names={'right-panel':'Right-side record preview','full-page':'Full-width page',modal:'Dialog',nested:'Nested table'};
    $('designerContextSize').textContent=(names[m.kind]||'Operational table')+' · '+Math.round(m.available)+' px available · '+(m.scrollWidth>m.width+1?'horizontal scrolling':'fits available width');
    previewFrame.contentWindow?.ApexTablePreview?.setMode(screen?'screen':'live');
    positionResizeHandles();
  }
  function buildPreview(){
    const context=current.definition.render_context||{},choices=[{id:'',label:context.label||({'right-panel':'Record preview','full-page':'Full-width page',modal:'Dialog',nested:'Nested table'}[context.kind]||'Operational table')},...(context.alternates||[])];
    const selectContext=$('designerPreviewContext');selectContext.replaceChildren();
    for(const choice of choices){const option=element('option','',choice.label||choice.kind);option.value=choice.id||'';selectContext.append(option);}
    if(!choices.some(choice=>(choice.id||'')===previewContext))previewContext='';selectContext.value=previewContext;selectContext.hidden=choices.length<2;
    const signature=JSON.stringify([current.definition.columns,context,previewContext,invoiceView]);
    if(previewFrame&&signature===previewSignature&&previewState!=='failed'){renderPreview();return;}
    if(screenOpen)closeScreen();
    clearTimeout(previewTimer);if(previewPending){previewPending.reject(Object.assign(new Error('Preview changed.'),{name:'AbortError'}));previewPending=null;}
    previewState='loading';$('designerRetryPreview').hidden=true;$('designerContextSize').textContent='Loading the operational table context…';
    previewSignature=signature;previewMetrics=null;preview.replaceChildren(screenToolbar);
    const crop=element('div','designer-preview-crop');crop.id='designerPreviewCrop';
    previewFrame=element('iframe','designer-context-frame');previewFrame.title=current.definition.label+' operational sample';
    previewFrame.setAttribute('sandbox','allow-scripts allow-same-origin');
    const frame=previewFrame;
    previewCompletion=new Promise((resolve,reject)=>{previewPending={frame,resolve,reject};});
    // Context switches also load frames without load() awaiting them. Their
    // failures are shown by failPreview; this observer prevents a second,
    // unhandled promise error from incorrectly failing the whole module.
    previewCompletion.catch(()=>{});
    frame.addEventListener('load',()=>{if(frame===previewFrame&&previewState==='loading'&&!frame.contentWindow?.ApexTablePreview)failPreview(new Error('The operational preview could not load. Retry Preview to keep your current design.'));});
    frame.addEventListener('error',()=>{if(frame===previewFrame)failPreview(new Error('The operational preview could not be downloaded. Retry Preview when the connection is restored.'));});
    previewTimer=setTimeout(()=>{if(frame===previewFrame&&previewState==='loading')failPreview(new Error('The operational preview took too long to load. Retry Preview when ready.'));},30000);
    const url=scoped(base+'/preview/'+encodeURIComponent(key));if(previewContext)url.searchParams.set('context',previewContext);
    previewFrame.src=url;crop.append(previewFrame);preview.append(crop);viewportPreview();mark();
  }
  function failPreview(error){
    if(previewState==='failed')return;clearTimeout(previewTimer);previewState='failed';
    previewPending?.reject(error);previewPending=null;$('designerRetryPreview').hidden=false;
    $('designerContextSize').textContent='Operational preview unavailable.';notice(error.message,true);mark();
  }
  function renderPreview(){const bridge=previewFrame?.contentWindow?.ApexTablePreview;if(current&&bridge){bridge.apply(effective());markSelection();}}
  window.ApexTableDesignerBridge={
    ready(source,tableKey){if(source!==previewFrame?.contentWindow||tableKey!==key||!current)return;try{bindPreviewTable(source.ApexTablePreview.table);renderPreview();clearTimeout(previewTimer);previewState='ready';$('designerRetryPreview').hidden=true;previewPending?.resolve();previewPending=null;syncControls();}catch(error){failPreview(error);}},
    measure(source,tableKey,value){if(source!==previewFrame?.contentWindow||tableKey!==key)return;previewMetrics=value;cropPreview();},
    close(source,tableKey){if(source===previewFrame?.contentWindow&&tableKey===key)closeScreen();}
  };
  $('designerPreviewContext').addEventListener('change',event=>{previewContext=event.target.value;buildPreview();});
  $('designerRetryPreview').addEventListener('click',()=>{if(!current||busy)return;previewSignature='';buildPreview();notice('Reloading the operational preview. Your unsaved design is preserved.');});
  function closeScreen(){
    if(!screenOpen)return;screenOpen=false;if(preview.matches(':popover-open'))preview.hidePopover();preview.removeAttribute('popover');preview.classList.remove('is-screen');screenToolbar.hidden=true;cropPreview();$('designerScreenPreview').focus();
  }
  $('designerScreenPreview').addEventListener('click',()=>{
    if(!previewFrame?.contentWindow?.ApexTablePreview)return;screenOpen=true;preview.classList.add('is-screen');screenToolbar.hidden=false;
    if(preview.showPopover){preview.setAttribute('popover','manual');preview.showPopover();}cropPreview();$('designerScreenClose').focus();
  });
  $('designerScreenClose').addEventListener('click',closeScreen);
  window.addEventListener('keydown',event=>{if(event.key==='Escape'&&screenOpen){event.preventDefault();closeScreen();}});
  window.addEventListener('resize',()=>{if(!previewResizeQueued){previewResizeQueued=true;requestAnimationFrame(viewportPreview);}});
  window.visualViewport?.addEventListener('resize',()=>{if(!previewResizeQueued){previewResizeQueued=true;requestAnimationFrame(viewportPreview);}});
  function rebuild(){buildPreview();renderColumns();renderPreview();syncControls();}
  async function json(url,options={}){
    // Bound safe reads so a stalled connection leaves a usable Retry action.
    // Saves remain explicit transactions and are never aborted or replayed here.
    const reading=!options.method||options.method.toUpperCase()==='GET';
    const controller=reading&&!options.signal?new AbortController():null;
    const timer=controller?setTimeout(()=>controller.abort(),30000):null;
    try{
      const response=await fetch(scoped(url),{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json',...(options.method?{'Content-Type':'application/json','X-CSRFToken':csrf}:{})},...options,...(controller?{signal:controller.signal}:{})});
      if(response.status===401||response.status===403||response.redirected){editing.hidden=true;closeScreen();throw Object.assign(new Error('Your session or table access changed. Refresh this page to continue.'),{status:response.redirected?401:response.status});}
      if(!(response.headers.get('Content-Type')||'').includes('application/json'))throw Object.assign(new Error('The server could not load your table design. Please retry.'),{status:response.status});
      const data=await response.json();if(data.catalog_status)showCatalogStatus(data.catalog_status);
      if(!response.ok||!data.ok)throw Object.assign(new Error(data.error||(reading?'Unable to load your table design. Retry Loading when ready.':'Unable to save your table design.')),{status:response.status});return data;
    }catch(error){
      if(controller?.signal.aborted)throw new Error('Loading your table settings took too long. Retry Loading when the connection is ready.');
      throw error;
    }finally{if(timer)clearTimeout(timer);}
  }
  async function load(){
    const token=++generation;setBusy(true);notice('Loading your saved table design…');$('designerReload').hidden=true;
    const task=window.ApexModuleLoading?.begin({key:'personal-table-designer',host:root,label:'Table Designer',essential:!current,retry:load});
    try{
      const url=new URL(base+'/config',location.href);url.searchParams.append('key',key);const data=await json(url);
      if(token!==generation||(task&&!task.active()))return;
      if(!data.definitions?.[key]||!data.layouts?.[key])throw Object.assign(new Error(tableUnavailableText(data)||'This table is no longer in your authorized workspace.'),{status:tableUnavailableText(data)?503:403});
      current={key,definition:data.definitions[key],defaults:clone(data.defaults?.[key]),saved:clone(data.personal_layouts?.[key]||{version:0,...blankDraft()})};current.version=current.saved.version||0;current.draft=draftFrom(current.saved);
      selection={kind:'table',all:true,keys:[],anchor:null};undo=[];redo=[];coalesce=null;editing.hidden=false;updateInvoiceScopeHint();rebuild();await previewCompletion;
      if(token!==generation||(task&&!task.active()))return;
      $('designerRetryAccess').hidden=true;notice('Click a heading or a data column to format it. The preview contains sample values only.');task?.done();
    }catch(error){
      if(token!==generation)return;
      notice(error.message,true);$('designerReload').hidden=false;
      // Keep the selected table's details and retry action visible. A failed
      // read must not trap the whole customization page behind its loader.
      task?.cancel();
    }finally{if(token===generation)setBusy(false);}
  }
  async function discard(){return !dirty||(await window.erpDiscard('Discard the unsaved changes to this table design?'));}
  invoiceViewSelect?.addEventListener('change',async ()=>{
    if(busy||!(await discard())){invoiceViewSelect.value=invoiceView;return;}
    closeScreen();invoiceView=invoiceViewSelect.value;root.dataset.invoiceView=invoiceView;previewSignature='';
    current=null;editing.hidden=true;dirty=false;root.dataset.workspaceDirty='false';
    const url=scoped(location.href);window.history.replaceState(window.history.state,'',url);load();
  });
  async function cancel(event){event?.preventDefault();if(busy||!(await discard()))return;dirty=false;root.dataset.workspaceDirty='false';location.assign(invoiceViewSelect?scoped(root.dataset.returnUrl):root.dataset.returnUrl);}
  $('designerCancel').addEventListener('click',cancel);document.querySelectorAll('[data-designer-cancel]').forEach(link=>link.addEventListener('click',cancel));
  root.querySelectorAll('[data-designer-scope]').forEach(button=>button.addEventListener('click',()=>{selection={kind:button.dataset.designerScope,all:true,keys:[],anchor:null};coalesce=null;markSelection();syncControls();}));
  root.querySelectorAll('[data-align]').forEach(button=>button.addEventListener('click',()=>alignSelected(button.dataset.align)));
  $('designerBold').addEventListener('click',()=>formatSelected('bold',common(formatValues('bold'))!==true));
  $('designerWrap').addEventListener('click',()=>formatSelected('wrap_text',common(formatValues('wrap_text'))!==true));
  for(const [id,property] of [['designerBorders','borders'],['designerBorderWidth','border_width'],['designerBorderColor','border_color'],['designerBackground','background_color'],['designerTextColor','text_color'],['designerNumeric','numeric_format']])$(id).addEventListener('change',()=>{const value=$(id).value;formatSelected(property,value===''?null:property==='border_width'?Number(value):value);});
  for(const id of ['designerHeight','designerColumnWidth']){
    const input=$(id);let group=null;input.addEventListener('focus',()=>{group={};});input.addEventListener('blur',()=>{group=null;coalesce=null;syncControls();});
    input.addEventListener('input',()=>{if(input.value!==''&&!input.checkValidity())return;const value=input.value===''?null:Number(input.value);if(id==='designerHeight')formatSelected('height',value,group);else mutate(()=>{for(const ckey of selectedKeys()){const spec=current.draft.columns[ckey]||(current.draft.columns[ckey]={});assign(spec,'width',value);}},group);});
    input.addEventListener('change',()=>{if(!input.checkValidity())input.reportValidity();});
  }
  $('designerDensity').addEventListener('change',()=>mutate(()=>{current.draft.appearance.density=$('designerDensity').value||null;}));
  $('designerColumnSearch').addEventListener('input',renderColumns);
  $('designerMoveLeft').addEventListener('click',()=>nudge(-1));$('designerMoveRight').addEventListener('click',()=>nudge(1));
  $('designerClearFormatting').addEventListener('click',()=>mutate(()=>{
    if(selection.kind==='table'){current.draft.appearance={borders:null,density:null,wrap_text:null,formatting:{}};for(const spec of Object.values(current.draft.columns)){delete spec.header_alignment;delete spec.body_alignment;spec.formatting={};}}
    else for(const section of sections()){
      if(selection.all){if(current.draft.appearance.formatting)delete current.draft.appearance.formatting[section];}
      for(const ckey of selectedKeys()){const spec=current.draft.columns[ckey];if(!spec)continue;delete spec[section==='header'?'header_alignment':'body_alignment'];if(spec.formatting)delete spec.formatting[section];}
    }
  }));
  function history(backward){if(busy||!current)return;const from=backward?undo:redo,to=backward?redo:undo;if(!from.length)return;to.push(clone(current.draft));current.draft=from.pop();coalesce=null;renderColumns();renderPreview();syncControls();notice(backward?'Change undone.':'Change restored.');}
  $('designerUndo').addEventListener('click',()=>history(true));$('designerRedo').addEventListener('click',()=>history(false));
  root.addEventListener('keydown',event=>{if(!(event.ctrlKey||event.metaKey)||event.altKey||event.target.closest('input,textarea,[contenteditable="true"]'))return;if(event.key.toLowerCase()==='z'){event.preventDefault();history(!event.shiftKey);}else if(event.key.toLowerCase()==='y'){event.preventDefault();history(false);}});
  $('designerReload').addEventListener('click',async ()=>{if((await discard()))load();});
  $('designerSave').addEventListener('click',async()=>{
    if(!current||busy)return;for(const input of root.querySelectorAll('input[type="number"]'))if(!input.checkValidity()){input.reportValidity();return;}
    setBusy(true);notice('Saving your table design…');
    try{
      const columns=clone(current.draft.columns);
      if(Object.values(columns).some(spec=>Number.isInteger(spec.position))){const normalized=effective().columns;current.definition.columns.forEach(c=>{columns[c.key]={...(columns[c.key]||{}),position:normalized[c.key].position};});}
      const data=await json(base+'/'+encodeURIComponent(key),{method:'POST',body:JSON.stringify({version:current.version,columns,appearance:current.draft.appearance,...scopePayload()})});
      current.saved=clone(data.personal_layout);current.version=current.saved.version;current.draft=draftFrom(current.saved);current.definition=data.definition||current.definition;undo=[];redo=[];coalesce=null;
      window.ApexTableLayouts?.changed(key,data.layout,current.definition);updateInvoiceScopeHint();rebuild();$('designerReload').hidden=true;notice('Design saved for your account and workspace. It is applied automatically when you open this table.');
    }catch(error){notice(error.message,true);if(error.status===409)$('designerReload').hidden=false;}finally{setBusy(false);}
  });
  $('designerRestoreDefault').addEventListener('click',async()=>{
    if(!current||busy||!(await window.erpConfirm({title:"Restore Defaults",message:'Restore the default appearance for this table in your current workspace? Your other designs and business data stay unchanged.',confirmText:"Restore Defaults"})))return;
    setBusy(true);notice('Restoring this table’s default appearance…');
    try{const data=await json(base+'/'+encodeURIComponent(key)+'/reset',{method:'POST',body:JSON.stringify({version:current.version,...scopePayload()})});window.ApexTableLayouts?.changed(key,data.layout,current.definition);current.saved=clone(data.personal_layout);current.version=current.saved.version;current.draft=draftFrom(current.saved);undo=[];redo=[];coalesce=null;updateInvoiceScopeHint();rebuild();notice('Default restored for this table in your current workspace.');}catch(error){notice(error.message,true);if(error.status===409)$('designerReload').hidden=false;}finally{setBusy(false);}
  });
  async function revalidate(){
    if(document.hidden||busy||authReading||!current)return;authReading=true;
    try{const data=await json(base+'/catalog');if(!Array.isArray(data.catalog))throw new Error('The current authorized table definitions could not be read. Retry Loading.');const definition=data.catalog.find(item=>item.key===key);if(!definition){editing.hidden=true;closeScreen();$('designerRetryAccess').hidden=false;notice(tableUnavailableText(data)||'This table is no longer available in your authorized workspace.',true);return;}
      const changed=JSON.stringify([definition.columns,definition.render_context])!==JSON.stringify([current.definition.columns,current.definition.render_context]),recovering=editing.hidden;
      if(changed){current.definition=definition;prune();}
      editing.hidden=false;$('designerRetryAccess').hidden=true;
      if(changed||recovering){rebuild();notice(changed?'The authorized columns changed. The preview now uses your current permitted columns.':'Table access refreshed. Your current design is preserved.');}
    }catch(error){editing.hidden=true;closeScreen();$('designerRetryAccess').hidden=false;notice(error.message,true);}finally{authReading=false;}
  }
  $('designerRetryAccess').addEventListener('click',revalidate);
  // Explicit permission changes still revoke access; tab focus never replaces the working draft.
  document.addEventListener('apex:authorization-changed',revalidate);
  window.addEventListener('beforeunload',event=>{if(!window.ApexTabs && dirty){event.preventDefault();event.returnValue='';}});
  load();
})();
