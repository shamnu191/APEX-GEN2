/* Authorized table selection only. The designer uses sample rows; no business
 * records are downloaded for this screen. */
(() => {
  'use strict';
  const root=document.getElementById('personalTableManager');
  if(!root)return;
  const $=id=>document.getElementById(id);
  let catalog=[], catalogReady=false, selectedModule='', selectedTable='', reading=false;
  const openButton=$('personalCustomizeTable'), message=$('personalLayoutMessage'), retryButton=$('personalReloadTables'), catalogStatus=$('personalCatalogStatus');
  const invoiceContext=$('personalInvoiceContext'),invoiceViewSelect=$('personalInvoiceView');
  let invoiceView=new URL(location.href).searchParams.get('invoice_view')||'all';
  function updateInvoiceContext(){
    const choices=catalog.find(def=>def.key===selectedTable)?.invoice_views||[];
    if(!invoiceContext||!invoiceViewSelect)return;
    invoiceContext.hidden=!choices.length;
    if(!choices.length)return;
    if(!choices.some(choice=>choice.id===invoiceView))invoiceView='all';
    invoiceViewSelect.replaceChildren(...choices.map(choice=>{const option=document.createElement('option');option.value=choice.id;option.textContent=choice.label;return option;}));
    invoiceViewSelect.value=invoiceView;invoiceViewSelect.disabled=reading;
  }
  invoiceViewSelect?.addEventListener('change',()=>{invoiceView=invoiceViewSelect.value;});
  const scoped=url=>{const value=new URL(url,location.href);const workspace=document.documentElement.dataset.workspace;if(workspace)value.searchParams.set('workspace',workspace);return value;};
  const notice=(text,error=false)=>{message.textContent=text;message.classList.toggle('is-error',error);};
  const tableLabel=def=>{const submodule=typeof def.submodule==='string'?def.submodule.trim():'';return submodule&&!def.label.toLocaleLowerCase().includes(submodule.toLocaleLowerCase())?submodule+' · '+def.label:def.label;};
  function currentCatalog(value){
    if(!Array.isArray(value)||value.some(def=>!def||typeof def.key!=='string'||typeof def.module!=='string'||typeof def.label!=='string'||!Array.isArray(def.columns)))throw new Error('The current table definitions could not be read. Retry loading tables.');
    return value;
  }
  function showStatus(value){
    if(!catalogStatus)return;
    const copy=catalogStatus.querySelector('[data-catalog-message]'),list=catalogStatus.querySelector('[data-catalog-issues]');
    const issues=Array.isArray(value?.issues)?value.issues:[];
    copy.textContent=value?.message||'';list.replaceChildren();
    for(const issue of issues){
      const row=document.createElement('li'),name=document.createElement('strong'),reason=document.createElement('span');
      row.dataset.tableKey=issue.table_key||'';
      name.textContent=[issue.module,issue.label||issue.table_key].filter(Boolean).join(' · ');
      reason.textContent=issue.reason||'This table is temporarily unavailable. Retry after its configuration is corrected.';
      row.append(name,reason);list.append(row);
    }
    list.hidden=!issues.length;catalogStatus.hidden=!copy.textContent&&!issues.length;
  }
  try{catalog=currentCatalog(JSON.parse($('personalTableCatalog').textContent));catalogReady=true;}catch(error){notice(error.message,true);}
  function combo(input,list,values,choose){
    let entries=[],index=-1;
    const close=()=>{list.hidden=true;input.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant');index=-1;};
    const highlight=()=>{[...list.children].forEach((option,i)=>option.classList.toggle('is-active',i===index));if(entries[index]){input.setAttribute('aria-activedescendant',list.children[index].id);list.children[index].scrollIntoView({block:'nearest'});}else input.removeAttribute('aria-activedescendant');};
    function render(all=false){
      const term=all?'':input.value.trim().toLocaleLowerCase();entries=values().filter(item=>item.label.toLocaleLowerCase().includes(term));list.replaceChildren();
      entries.forEach((entry,i)=>{const option=document.createElement('div');option.id=list.id+'-'+i;option.role='option';option.tabIndex=-1;option.textContent=entry.label;option.dataset.value=entry.value;option.addEventListener('pointerdown',event=>event.preventDefault());option.addEventListener('click',()=>select(i));list.append(option);});
      if(!entries.length){const empty=document.createElement('p');empty.className='designer-selector-empty';empty.textContent='No matching options';list.append(empty);}
      index=entries.length?0:-1;list.hidden=false;input.setAttribute('aria-expanded','true');highlight();
    }
    function select(i){if(!entries[i])return;input.value=entries[i].label;choose(entries[i].value);close();input.focus();}
    input.addEventListener('focus',()=>{if(!input.disabled)render(true);});
    input.addEventListener('click',()=>{if(!input.disabled&&list.hidden)render(true);});
    input.addEventListener('input',()=>{choose('');render();});
    input.addEventListener('keydown',event=>{
      if(['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();if(list.hidden)render(true);else{index=(index+(event.key==='ArrowDown'?1:-1)+entries.length)%Math.max(entries.length,1);highlight();}}
      else if(event.key==='Enter'&&!list.hidden){event.preventDefault();select(index);}
      else if(event.key==='Escape'&&!list.hidden){event.preventDefault();close();}
      else if(event.key==='Tab')close();
    });
    input.closest('.designer-combobox').addEventListener('focusout',event=>{if(!input.closest('.designer-combobox').contains(event.relatedTarget))close();});
    document.addEventListener('pointerdown',event=>{if(!input.closest('.designer-combobox').contains(event.target))close();});
    return {close,render};
  }
  const moduleInput=$('personalModuleSearch'),tableInput=$('personalTableSearch');
  const update=()=>{const tables=catalog.filter(def=>def.module===selectedModule);$('personalTableCount').textContent=catalogReady?catalog.length+' authorized tables':'Tables temporarily unavailable';moduleInput.disabled=reading||!catalogReady||!catalog.length;openButton.disabled=reading||!catalogReady||!selectedTable;tableInput.disabled=reading||!catalogReady||!selectedModule;tableInput.placeholder=selectedModule?'Search or choose a table':'Choose a module first';root.setAttribute('aria-busy',String(reading));if(retryButton)retryButton.disabled=reading;if(catalogReady&&!reading){if(!catalog.length)notice('No customizable tables are available in your current authorization scope.');else if(selectedTable){const def=catalog.find(item=>item.key===selectedTable);notice(tableLabel(def)+' · '+def.columns.length+' authorized columns. Your preview uses sample values only.');}else if(selectedModule)notice(tables.length+' table'+(tables.length===1?'':'s')+' in '+selectedModule+'. Choose a table to open the designer.');else notice('Choose an authorized module and table to customize your saved appearance.');}};
  const tableCombo=combo(tableInput,$('personalTableOptions'),()=>catalog.filter(def=>def.module===selectedModule).map(def=>({value:def.key,label:tableLabel(def)})),value=>{selectedTable=value;openButton.disabled=!value;updateInvoiceContext();if(value){const def=catalog.find(item=>item.key===value);notice(tableLabel(def)+' · '+def.columns.length+' authorized columns. Your preview uses sample values only.');}});
  const moduleCombo=combo(moduleInput,$('personalModuleOptions'),()=>[...new Set(catalog.map(def=>def.module))].sort().map(name=>({value:name,label:name})),value=>{if(value!==selectedModule){selectedModule=value;selectedTable='';tableInput.value='';tableCombo.close();}update();updateInvoiceContext();});
  openButton.addEventListener('click',()=>{if(!catalogReady||reading||!catalog.some(def=>def.key===selectedTable&&def.module===selectedModule))return;const url=scoped(root.dataset.designerBase+encodeURIComponent(selectedTable));if(catalog.find(def=>def.key===selectedTable)?.invoice_views&&invoiceView)url.searchParams.set('invoice_view',invoiceView);location.assign(url);});
  async function revalidate(){
    if(document.hidden||reading)return;reading=true;update();notice('Refreshing your authorized tables…');
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
    try{
      const response=await fetch(scoped(root.dataset.personalBase+'/catalog'),{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:controller.signal});
      if(response.status===401||response.status===403||response.redirected)throw Object.assign(new Error('Your session or table access changed. Sign in again or retry after access is restored.'),{status:response.redirected?401:response.status});
      if(!(response.headers.get('Content-Type')||'').includes('application/json'))throw Object.assign(new Error('The server did not return the current table definitions. Retry loading tables.'),{status:response.status});
      const data=await response.json();showStatus(data.catalog_status);
      if(!response.ok||!data.ok)throw Object.assign(new Error(data.error||'Unable to refresh your authorized tables. Retry Loading Tables when ready.'),{status:response.status});
      catalog=currentCatalog(data.catalog);catalogReady=true;
      if(!catalog.some(def=>def.module===selectedModule)){selectedModule='';moduleInput.value='';}
      if(!catalog.some(def=>def.key===selectedTable&&def.module===selectedModule)){selectedTable='';tableInput.value='';}
      moduleCombo.close();tableCombo.close();if(retryButton)retryButton.hidden=true;
    }catch(error){
      catalogReady=false;moduleCombo.close();tableCombo.close();
      if(error.status===401||error.status===403){catalog=[];selectedModule='';selectedTable='';moduleInput.value='';tableInput.value='';$('personalModuleOptions').replaceChildren();$('personalTableOptions').replaceChildren();}
      notice(error.name==='AbortError'?'Loading tables took too long. Retry when ready.':error.message,true);if(retryButton)retryButton.hidden=false;
    }finally{clearTimeout(timer);reading=false;update();updateInvoiceContext();}
  }
  retryButton?.addEventListener('click',revalidate);
  window.addEventListener('focus',revalidate);window.addEventListener('online',revalidate);document.addEventListener('visibilitychange',revalidate);document.addEventListener('apex:authorization-changed',revalidate);
  update();if(!catalogReady)revalidate();
})();
