/* Explicit-save, variable-length presentation preferences; business panes stay mounted. */
(() => {
 'use strict';
 function mount(){
  const api=window.ApexSideCards,config=api?.readConfig(document),split=api?.targets().split;
  if(!config||!split||document.querySelector('[data-card-customization],[data-invoice-card-customization]'))return;
  const box=document.createElement('details');box.className='sc-customization';box.dataset.cardCustomization=config.key;
  const heading=document.createElement('summary');heading.textContent='Card Customization';box.append(heading);
  const nested=!!split.closest('form'),form=document.createElement(nested?'div':'form');
  form.className='sc-customization-panel';if(!nested){form.method='post';form.action=config.save_url;}
  const grid=document.createElement('div');grid.className='sc-customization-fields';
  const actions=document.createElement('div');actions.className='sc-customization-actions';
  const add=document.createElement('button');add.type='button';add.id='cardCustomizationAddField';add.className='btn btn-secondary sc-add-field';add.textContent='+ Add Field';
  const save=document.createElement('button');save.type=nested?'button':'submit';save.id='cardCustomizationSave';save.className='btn btn-secondary';save.textContent='Save My Cards';
  const message=document.createElement('span');message.className='sc-customization-message';message.setAttribute('role','status');message.setAttribute('aria-live','polite');
  const limits=document.createElement('div');limits.className='sc-customization-limits';
  const maximum=Math.min(10,config.max_fields||10,config.fields_available.length);
  const maxLabel=document.createElement('span');maxLabel.textContent='Up to '+maximum+' fields';
  const minLabel=document.createElement('span');minLabel.textContent='Minimum width: '+(config.min_column_width||30)+' px';
  const count=document.createElement('span');count.className='sc-field-count';count.setAttribute('aria-live','polite');limits.append(maxLabel,minLabel,count);
  actions.append(add,save,message,limits);form.append(grid,actions);box.append(form);split.before(box);
  let entries=[],sequence=0,busy=false;
  const clearMessage=()=>{message.textContent='';message.classList.remove('is-error');};
  function sync(){
   const chosen=new Set(entries.map(e=>e.select.value));
   entries.forEach((entry,index)=>{
    entry.label.textContent='Field '+(index+1);entry.width.setAttribute('aria-label','Field '+(index+1)+' width (pixels)');
    entry.remove.setAttribute('aria-label','Remove Field '+(index+1));entry.remove.title=entries.length===1?'At least one field is required':'Remove Field '+(index+1);
    entry.remove.disabled=busy||entries.length===1;entry.select.disabled=entry.width.disabled=busy;
    for(const option of entry.select.options)option.disabled=option.value!==entry.select.value&&chosen.has(option.value);
   });
   add.disabled=busy||entries.length>=maximum||chosen.size>=config.fields_available.length;
   add.title=entries.length>=maximum?'Maximum number of fields reached':'Add an unused field';
   save.disabled=busy;count.textContent=entries.length+' / '+maximum+' fields';
  }
  function append(field,pixels){
   const key=++sequence,column=document.createElement('div');column.className='sc-customization-column';column.dataset.fieldKey=String(key);
   const head=document.createElement('div');head.className='sc-field-heading';
   const label=document.createElement('label'),select=document.createElement('select'),remove=document.createElement('button');
   select.id='cardField'+key;label.htmlFor=select.id;select.required=true;remove.type='button';remove.id='cardRemoveField'+key;remove.className='sc-remove-field';remove.textContent='×';
   if(nested)select.setAttribute('form','apex-card-preferences');else select.name='field_'+key;
   for(const f of config.fields_available)select.append(new Option(f.label,f.id));select.value=field;
   const widthLabel=document.createElement('label');widthLabel.textContent='Width (pixels)';
   const width=document.createElement('input');width.id='cardWidth'+key;widthLabel.htmlFor=width.id;
   if(nested)width.setAttribute('form','apex-card-preferences');else width.name='width_'+key;
   width.type='number';width.step='1';width.min=config.min_column_width||30;width.max=config.max_column_width||360;width.required=true;width.value=pixels;
   const entry={key,column,label,select,width,remove,previous:field};entries.push(entry);
   select.addEventListener('change',()=>{
    if(entries.some(e=>e!==entry&&e.select.value===select.value))select.value=entry.previous;
    entry.previous=select.value;clearMessage();sync();
   });
   remove.addEventListener('click',()=>{
    if(busy||entries.length===1)return;
    const index=entries.indexOf(entry);entries=entries.filter(e=>e!==entry);column.remove();clearMessage();sync();entries[Math.min(index,entries.length-1)].select.focus();
   });
   head.append(label,remove);column.append(head,select,widthLabel,width);grid.append(column);sync();return entry;
  }
  config.fields.forEach((field,index)=>append(field,config.column_widths[index]));
  add.addEventListener('click',()=>{
   if(busy||entries.length>=maximum)return;
   const next=config.fields_available.find(f=>!entries.some(e=>e.select.value===f.id));if(!next)return;
   clearMessage();append(next.id,100).select.focus();
  });
  form.addEventListener('input',clearMessage);
  const savePreferences=async event=>{
   event.preventDefault();event.stopPropagation();if(busy||!entries.every(e=>e.select.reportValidity()&&e.width.reportValidity()))return;
   const fields=entries.map(e=>e.select.value),column_widths=entries.map(e=>Number(e.width.value));
   if(!fields.length||fields.length>maximum||new Set(fields).size!==fields.length||!api.validWidths(column_widths,fields.length)){message.textContent='Choose different fields and valid whole-number pixel widths.';message.classList.add('is-error');return;}
   busy=true;sync();message.textContent='Saving…';
   try{
    const response=await fetch(config.save_url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content},body:JSON.stringify({fields,column_widths,version:config.version})});
    const result=await response.json();if(!response.ok||result.ok===false)throw Error(result.message||result.error||'Your preferences could not be saved. Please try again.');
    const added=fields.filter(field=>!config.fields.includes(field));
    api.refresh(result.configuration||result.result||result);message.classList.remove('is-error');message.textContent='Your card preferences have been saved.';
    if(added.length){
      document.dispatchEvent(new CustomEvent('apex:card-fields-added',{detail:{fields:added,configuration:config}}));
      if(window.ApexResults?.supports())await window.ApexResults.refresh(location.href,{historyMode:'none',cardsOnly:true});
    }
   }catch(error){message.classList.add('is-error');message.textContent=error.message;}
   finally{busy=false;sync();}
  };
  if(nested){save.addEventListener('click',savePreferences);form.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.matches('input'))void savePreferences(event);});}
  else form.addEventListener('submit',savePreferences);
  document.dispatchEvent(new Event('apex:card-customization-ready'));
 }
 for(const event of ['DOMContentLoaded','apex:side-cards-ready','apex:queue-ready','apex:results-updated','apex:invoice-results-updated'])document.addEventListener(event,mount);
 mount();
})();
