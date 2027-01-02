(()=>{
 const el=id=>document.getElementById(id), field=el('stockUnitField'), select=el('stockUnit'),
  term=el('stockTerm'), panel=el('stockSearchPanel'), results=el('stockResults'),
  chosen=el('stockSelected'), type=el('modalItemType')||el('item_type_id'),
  raw=new Set(JSON.parse(field.dataset.types));
 let saved='', seq=0;
 function show(code,label){
   if(code && !Array.from(select.options).some(o=>o.value===code)){
     const caption=code.startsWith('CUSTOM:')?code.slice(7)+' — Custom':label||code;
     select.add(new Option(caption,code),select.lastElementChild);
   }
   select.value=code;
   const unit=el('itemCapacityUnit');
   if(unit)unit.textContent=code?' · '+(code==='H87'?'PCS':select.selectedOptions[0]?.text||label||code)+' / pallet':' · Select Stock UOM'; panel.hidden=true;el('stockCustomPanel').hidden=true; ++seq;
 }
 const reset=()=>show(chosen.value||saved||(raw.has(type?.value)?'':'H87'));
 select.restore=item=>{
   for(const opt of Array.from(select.options))if(opt.value.startsWith('CUSTOM:'))opt.remove();
   el('stockCustom').value='';
   chosen.value=''; saved=item.stock_uom||'';
   show(item.stock_uom||'',item.stock_label);
 };
 function requirements(){
   const rawMaterial=raw.has(type?.value);
   if(el('trade-required'))el('trade-required').hidden=rawMaterial;
   if(el('stock-required'))el('stock-required').hidden=!rawMaterial;
   if(el('nupco_code'))el('nupco_code').required=!rawMaterial;
 }
 requirements();
 type?.addEventListener('change',()=>{requirements();reset()});
 async function search(){
   const n=++seq;
   results.replaceChildren();
   try {
     const res=await fetch(field.dataset.url+'?q='+encodeURIComponent(term.value));
     const data=await res.json();
     if(n!==seq)return;
     for(const [code,label] of data.rows)results.add(new Option(label,code));
     results.selectedIndex=-1;
     if(!data.rows.length)results.add(new Option('No matching units',''));
   }catch{if(n===seq)results.add(new Option('Lookup unavailable',''));}
 }
 select.onchange=()=>{
   if(select.value==='+'){reset(); el('stockCustomPanel').hidden=false;el('stockCustom').focus();return;}
   if(select.value==='?'){ reset();panel.hidden=false;term.value='';term.focus();results.replaceChildren();return; }
   chosen.value=select.value;reset();
 };
 el('stockApply').onclick=()=>{
   const name=el('stockCustom').value.trim();
   if(!name||select.disabled)return;
   show('CUSTOM:'+name,name);select.dispatchEvent(new Event('change',{bubbles:true}));
 };
 term.oninput=()=>{++seq;results.replaceChildren();};
 ApexEnter.bind(term,search);
 term.onkeydown=e=>{if(e.key==='ArrowDown'&&results.options.length){e.preventDefault();results.focus();results.selectedIndex=0;}};
 function pick(){
   if(!results.value||select.disabled)return;
   show(results.value,results.selectedOptions[0].text.split(' [')[0]);
   select.dispatchEvent(new Event('change',{bubbles:true}));select.focus();
 }
 results.onclick=pick;
 results.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pick();}};
 el('stockCancel').onclick=reset;
 panel.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();reset();select.focus();}});
 reset();
})();