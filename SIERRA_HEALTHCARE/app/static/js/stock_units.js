(()=>{
 const el=id=>document.getElementById(id), field=el('stockUnitField'), select=el('stockUnit'),
  term=el('stockTerm'), panel=el('stockSearchPanel'), results=el('stockResults'),
  chosen=el('stockSelected'), type=el('modalItemType')||el('item_type_id'),
  raw=new Set(JSON.parse(field.dataset.types));
 let saved='', timer, seq=0;
 function show(code,label){
   if(code && !Array.from(select.options).some(o=>o.value===code)){
     const caption=code.startsWith('CUSTOM:')?code.slice(7)+' — Custom':(label||code)+' ['+code+']';
     select.add(new Option(caption,code),select.lastElementChild);
   }
   select.value=code; panel.hidden=true;el('stockCustomPanel').hidden=true; ++seq;
 }
 const reset=()=>show(chosen.value||saved||(raw.has(type?.value)?'':'H87'));
 select.restore=item=>{
   for(const opt of Array.from(select.options))if(opt.value.startsWith('CUSTOM:'))opt.remove();
   el('stockCustom').value='';
   chosen.value=''; saved=item.stock_confirmed?item.stock_uom:'';
   show(item.stock_uom||'',item.stock_label);
 };
 type?.addEventListener('change',reset);
 async function search(){
   const n=++seq;
   results.replaceChildren();
   try {
     const res=await fetch(field.dataset.url+'?q='+encodeURIComponent(term.value));
     const data=await res.json();
     if(n!==seq)return;
     for(const [code,label] of data.rows)results.add(new Option(label+' ['+code+']',code));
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