/* Authorized table selection only. The designer uses sample rows; no business
 * records are downloaded for this screen. */
(() => {
  'use strict';
  const root=document.getElementById('personalTableManager');
  if(!root)return;
  const $=id=>document.getElementById(id);
  let catalog=JSON.parse($('personalTableCatalog').textContent||'[]'), selectedModule='', selectedTable='', reading=false;
  const openButton=$('personalCustomizeTable'), message=$('personalLayoutMessage');
  const scoped=url=>{const value=new URL(url,location.href);const workspace=document.documentElement.dataset.workspace;if(workspace)value.searchParams.set('workspace',workspace);return value;};
  const notice=(text,error=false)=>{message.textContent=text;message.classList.toggle('is-error',error);};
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
  const update=()=>{const tables=catalog.filter(def=>def.module===selectedModule);$('personalTableCount').textContent=catalog.length+' authorized tables';openButton.disabled=!selectedTable;tableInput.disabled=!selectedModule;tableInput.placeholder=selectedModule?'Search or choose a table':'Choose a module first';if(selectedModule)notice(tables.length+' table'+(tables.length===1?'':'s')+' in '+selectedModule+'. Choose a table to open the designer.');};
  const tableCombo=combo(tableInput,$('personalTableOptions'),()=>catalog.filter(def=>def.module===selectedModule).map(def=>({value:def.key,label:def.label})),value=>{selectedTable=value;openButton.disabled=!value;if(value){const def=catalog.find(item=>item.key===value);notice(def.label+' · '+def.columns.length+' authorized columns. Your preview uses sample values only.');}});
  const moduleCombo=combo(moduleInput,$('personalModuleOptions'),()=>[...new Set(catalog.map(def=>def.module))].sort().map(name=>({value:name,label:name})),value=>{if(value!==selectedModule){selectedModule=value;selectedTable='';tableInput.value='';tableCombo.close();}update();});
  openButton.addEventListener('click',()=>{if(!catalog.some(def=>def.key===selectedTable&&def.module===selectedModule))return;location.assign(scoped(root.dataset.designerBase+encodeURIComponent(selectedTable)));});
  async function revalidate(){
    if(document.hidden||reading)return;reading=true;
    try{const response=await fetch(scoped(root.dataset.personalBase+'/catalog'),{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});if(!response.ok||response.redirected)throw new Error('Your table access changed. Refresh this page to continue.');const data=await response.json();if(!data.ok)throw new Error(data.error||'Unable to refresh your authorized tables.');catalog=data.catalog||[];if(!catalog.some(def=>def.module===selectedModule)){selectedModule='';moduleInput.value='';}if(!catalog.some(def=>def.key===selectedTable&&def.module===selectedModule)){selectedTable='';tableInput.value='';}moduleCombo.close();tableCombo.close();update();}
    catch(error){catalog=[];selectedModule='';selectedTable='';moduleCombo.close();tableCombo.close();moduleInput.disabled=true;tableInput.disabled=true;openButton.disabled=true;notice(error.message,true);}finally{reading=false;}
  }
  window.addEventListener('focus',revalidate);document.addEventListener('visibilitychange',revalidate);document.addEventListener('apex:authorization-changed',revalidate);
  update();if(!catalog.length){moduleInput.disabled=true;notice('No customizable tables are available in your current authorization scope.');}
})();
