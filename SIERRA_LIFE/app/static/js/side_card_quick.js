/* Full-width, explicit-save card preferences. No business pane is replaced. */
(() => {
 'use strict';
 function mount(){
  const api=window.ApexSideCards,config=api?.readConfig(document),split=api?.targets().split;
  if(!config||!split||document.querySelector('[data-card-customization]'))return;
  const box=document.createElement('details');box.className='sc-customization';box.dataset.cardCustomization=config.key;
  const heading=document.createElement('summary');heading.textContent='Card Customization';box.append(heading);
  const form=document.createElement('form');form.className='sc-customization-panel';form.method='post';form.action=config.save_url;form.noValidate=false;
  const referenceLabel=document.createElement('label');referenceLabel.className='sc-reference-control';
  const reference=document.createElement('input');reference.type='checkbox';reference.name='reference_visible';reference.checked=config.reference_visible!==false;
  referenceLabel.append(reference,document.createTextNode(config.reference_label||'Show Reference'));form.append(referenceLabel);
  const grid=document.createElement('div');grid.className='sc-customization-fields';const selects=[],widths=[];
  let fieldOrder=config.fields.slice();
  function distinct(changed){
   if(Number.isInteger(changed)){const duplicate=selects.findIndex((s,i)=>i!==changed&&s.value===selects[changed].value);if(duplicate>=0)selects[duplicate].value=fieldOrder[changed];}
   fieldOrder=selects.map(s=>s.value);
  }
  for(let i=0;i<3;i++){
   const column=document.createElement('div'),label=document.createElement('label'),select=document.createElement('select');column.className='sc-customization-column';
   label.textContent='Field '+(i+1);select.name='field_'+i;select.id='cardField'+i;label.htmlFor=select.id;select.required=true;
   for(const field of config.fields_available){const option=document.createElement('option');option.value=field.id;option.textContent=field.label;select.append(option);}select.value=config.fields[i];select.addEventListener('change',()=>distinct(i));selects.push(select);
   const widthLabel=document.createElement('label');widthLabel.textContent='Width (pixels)';const width=document.createElement('input');width.id='cardWidth'+i;widthLabel.htmlFor=width.id;width.name='width_'+i;width.type='number';width.step='1';width.min=config.min_column_width||60;width.max=config.max_column_width||360;width.required=true;width.value=config.column_widths[i];width.setAttribute('aria-label','Field '+(i+1)+' width (pixels)');widths.push(width);
   column.append(label,select,widthLabel,width);grid.append(column);
  }
  form.append(grid);const actions=document.createElement('div');actions.className='sc-customization-actions';const save=document.createElement('button');save.type='submit';save.className='btn btn-secondary';save.textContent='Save My Cards';
  const message=document.createElement('span');message.className='sc-customization-message';message.setAttribute('role','status');message.setAttribute('aria-live','polite');actions.append(save,message);form.append(actions);box.append(form);split.before(box);distinct();
  let busy=false;
  form.addEventListener('input',()=>{message.textContent='';message.classList.remove('is-error');});
  form.addEventListener('submit',async event=>{
   event.preventDefault();if(busy||!form.reportValidity())return;
   const fields=selects.map(s=>s.value),column_widths=widths.map(w=>Number(w.value));
   if(new Set(fields).size!==3||!api.validWidths(column_widths)){message.textContent='Choose three distinct fields and valid pixel widths.';message.classList.add('is-error');return;}
   busy=true;save.disabled=true;message.textContent='Saving…';
   try{
    const response=await fetch(config.save_url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',Accept:'application/json','X-CSRFToken':document.querySelector('meta[name="csrf-token"]')?.content},body:JSON.stringify({fields,column_widths,reference_visible:reference.checked,version:config.version})});
    const result=await response.json();if(!response.ok||result.ok===false)throw Error(result.message||result.error||'Your preferences could not be saved. Please try again.');
    api.refresh(result.configuration||result.result||result);message.classList.remove('is-error');message.textContent='Your card preferences have been saved.';
   }catch(error){message.classList.add('is-error');message.textContent=error.message;}
   finally{busy=false;save.disabled=false;}
  });
 }
 for(const event of ['DOMContentLoaded','apex:side-cards-ready','apex:queue-ready','apex:results-updated','apex:invoice-results-updated'])document.addEventListener(event,mount);
 mount();
})();
